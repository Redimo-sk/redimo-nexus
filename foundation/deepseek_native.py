# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run the pinned DeepSeek Harness headless profile for the public first task only."""
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import select
import signal
import stat
import subprocess
import tempfile
import threading
import time

VERSION = "0.2.2-rc.5"
MODEL = "deepseek-flash"
ROOT = Path("/opt/redimo-nexus/providers") / ("deepseek-harness-" + VERSION)
NODE = ROOT / "node/bin/node"
CLI = ROOT / "app/node_modules/@deepseek-ai/dsh/lib/bin.js"
TREE_HASH = "4104e190c9b21fbf81cdb999fec9eb87f0afbd7b4989a43aa25e43af9e34c965"
RUNTIME = Path("/run/redimo-nexus")
PROBE = "Reply only with the word OK."
CORE = "https://api.deepseek.com/anthropic"
# Fixed inventory of the pinned headless composition. The native executor is
# required by agent-loop. Removing its tools yields an empty registry.
DISABLED = (
    "tool-plugin-manager tool-working-directory tool-bash tool-pwsh tool-jobs tool-fs tool-fs-search "
    "tool-skill tool-agent-team tool-subagent-control tool-subagent tool-subagent-fork tool-workflow "
    "tool-todo tool-goal tool-web session-title-llm llm-pi-ai remote-access subagent agent-team "
    "agent-instructions skill-filesystem web-search-deepseek web-deepseek-api otel "
    "session-telemetry-otel llm-deepseek-account llm-retry workflow-ptc deepseek-llm-api-extensions"
).split()
_lock = threading.RLock()
_epoch = 0
_session = None
_child = None


class ProviderError(RuntimeError):
    pass


def tree_matches(root):
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix()):
        info = path.lstat()
        if info.st_uid or info.st_mode & 0o022:
            return False
        if stat.S_ISDIR(info.st_mode):
            continue
        if not stat.S_ISREG(info.st_mode):
            return False
        with path.open("rb") as file:
            checksum = hashlib.file_digest(file,"sha256").hexdigest()
        digest.update((path.relative_to(root).as_posix()+"\0"+checksum+"\n").encode())
    return digest.hexdigest() == TREE_HASH


@functools.lru_cache(maxsize=8)
def _entry_digest(path, device, inode, size, ctime):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns) != (device, inode, size, ctime):
            return None
        return hashlib.file_digest(stream, "sha256").hexdigest()


def available():
    # Revalidate entrypoints cheaply for the dashboard. Each key-bearing action
    # additionally checks all installed dependencies against the fixed release tree.
    try:
        for directory in set(NODE.parents) | set(CLI.parents):
            info = directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid or info.st_mode & 0o022:
                return False
        for path, digest in (
            (NODE, "20cde0b1c49e2e26eb1807a4db216f18b015dd4c94e7a04fcab6b1bbaed35ec7"),
            (CLI, "36f86742e0c3cc1c3b2dbaa6582ee00b0c37bc4f5a190f7531b5303bf3efb6d9"),
        ):
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_mode & 0o022:
                return False
            if _entry_digest(path,info.st_dev,info.st_ino,info.st_size,info.st_ctime_ns) != digest:
                return False
        return os.access(NODE, os.X_OK)
    except OSError:
        return False


def begin():
    if not available():
        raise ProviderError("Overená aplikácia DeepSeek Harness nie je nainštalovaná.")
    return {"url":"https://platform.deepseek.com/api_keys","credential":"api_key"}


def _stop(process):
    if process is not None and process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def disconnect():
    global _epoch, _session
    with _lock:
        _epoch += 1
        _session = None
        _stop(_child)


def ready():
    with _lock:
        return _session is not None and available()


def policy(cap):
    disabled = "".join(f"- id: {key}\n  disabled: true\n" for key in DISABLED)
    return disabled + (
        "- id: agent-default-model\n  config:\n    provider: deepseek-official\n"
        f"    model: {MODEL}\n- id: llm-deepseek\n  config:\n    baseURL: {CORE}\n"
        f"    maxTokens: {cap}\n    thinking: disabled\n    reasoningEffort: off\n")


def _runtime():
    info = RUNTIME.lstat()
    fs = subprocess.run(["/usr/bin/findmnt","-n","-o","FSTYPE","-T",str(RUNTIME)],
                        env={"PATH":"/usr/bin:/bin"},capture_output=True,timeout=5)
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o022
            or fs.returncode or fs.stdout.strip()!=b"tmpfs"):
        raise ProviderError("DeepSeek Harness vyžaduje súkromné dočasné úložisko v pamäti.")
    return tempfile.TemporaryDirectory(dir=RUNTIME,prefix="deepseek-")


def _environment(private, key=None):
    env = {"HOME":str(private),"TMPDIR":str(private),"DSH_HOME":str(private/".dsh"),
           "PATH":str(NODE.parent)+":/usr/bin:/bin","LANG":"C.UTF-8"}
    if key is not None:
        env["DEEPSEEK_API_KEY"] = key
    return env


def _result(raw,code):
    if code:
        raise ProviderError("DeepSeek Harness odmietol úlohu. Skontroluj účet a jeho limity.")
    try:
        frames = [json.loads(line) for line in raw.splitlines() if line.strip()]
        final = frames[-1]
        if (any(f.get("type") not in {"session","status","text","final"}
                or f.get("role") == "tool" or f.get("tool_calls") for f in frames)
                or sum(f["type"]=="final" for f in frames)!=1 or final.get("type")!="final"
                or final.get("reason",{}).get("kind")!="completed"):
            raise ValueError()
        steps = [f.get("step") for f in frames if f.get("phase") == "step_start"]
        if len(steps) > 1 or any(type(step) is not int or step != 1 for step in steps):
            raise ValueError()
        answer = final["text"].strip()
        if not 1<=len(answer)<=24000:
            raise ValueError()
        return answer
    except (ValueError,TypeError,KeyError,AttributeError,IndexError):
        raise ProviderError("Natívny DeepSeek neposkytol platný výsledok textového zadania.") from None


def _run(key,prompt,epoch,cap):
    global _child
    try:
        if not available() or not tree_matches(ROOT):
            raise ProviderError("Integrita aplikácie DeepSeek Harness nie je potvrdená.")
        with _runtime() as directory:
            private = Path(directory)
            work = private/"work"
            work.mkdir(mode=0o700)
            rules = private/"profile.yml"
            rules.write_text(policy(cap), encoding="utf-8")
            cmd=[str(NODE),str(CLI),"--profile","headless","--patch",str(rules),"--json","-"]
            with tempfile.TemporaryFile(dir=private) as source:
                source.write(prompt.encode());source.seek(0)
                with _lock:
                    if epoch!=_epoch or _child is not None:
                        raise ProviderError("Volanie DeepSeek bolo zrušené alebo aplikácia pracuje.")
                    process=subprocess.Popen(cmd,cwd=work,env=_environment(private,key),stdin=source,
                        stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,start_new_session=True)
                    _child=process
            try:
                limit=time.monotonic()+120
                raw=bytearray()
                while len(raw)<=262144:
                    remaining=limit-time.monotonic()
                    if remaining<=0 or not select.select([process.stdout],[],[],remaining)[0]:
                        raise ProviderError("Časový limit aplikácie DeepSeek vypršal.")
                    block=os.read(process.stdout.fileno(),8192)
                    if not block:
                        break
                    raw.extend(block)
                if len(raw)>262144:
                    raise ProviderError("Výstup DeepSeek prekročil povolenú veľkosť.")
                code=process.wait(timeout=max(0.1,limit-time.monotonic()))
                with _lock:
                    if epoch!=_epoch:
                        raise ProviderError("Pripojenie DeepSeek bolo zrušené.")
                return _result(raw,code)
            finally:
                _stop(process)
                process.wait(timeout=5)
                process.stdout.close()
                with _lock:
                    if _child is process:
                        _child=None
    except (OSError,subprocess.SubprocessError):
        raise ProviderError("Natívnu aplikáciu DeepSeek sa nepodarilo spustiť alebo ukončiť.") from None


def connect(key,model):
    global _session
    if not isinstance(key,str) or not re.fullmatch(r"sk-[A-Za-z0-9_-]{12,500}",key):
        raise ProviderError("Zadaj kľúč účtu na DeepSeek Platform.")
    if model!=MODEL:
        raise ProviderError("Pre tento textový profil vyber model deepseek-flash.")
    with _lock:
        disconnect()
        epoch=_epoch
    if _run(key,PROBE,epoch,64).strip(" .").upper()!="OK":
        raise ProviderError("DeepSeek Harness nepotvrdil skúšobné pripojenie.")
    with _lock:
        if epoch!=_epoch:
            raise ProviderError("Pripojenie DeepSeek bolo zrušené.")
        _session=key
    return {"model":MODEL}


def plan(prompt):
    from onboarding import BRIEF
    from manager_bootstrap import is_public_brief
    if prompt!=BRIEF and not is_public_brief(prompt):
        raise ProviderError("DeepSeek prijíma iba schválené prvé zadanie migrácie.")
    with _lock:
        if _session is None:
            raise ProviderError("Pripoj účet v aplikácii DeepSeek Harness.")
        key,epoch=_session,_epoch
    return _run(key,prompt,epoch,2048)


if __name__=="__main__":
    import sys
    if len(sys.argv)!=3 or sys.argv[1]!="--verify-tree":
        raise SystemExit(2)
    raise SystemExit(0 if tree_matches(Path(sys.argv[2])) else 1)
