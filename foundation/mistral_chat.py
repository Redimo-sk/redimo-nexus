# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The official Mistral agents console entry point, isolated to the approved text task."""
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

ROOT = Path("/opt/redimo-nexus/providers/mistral-agents-1.1.3")
LOCK = Path(__file__).with_name("mistral-chat-requirements.lock")
LOCK_HASH = "62cd2488c2f8eca1b49278044834340e81f51252c4cb6a21cf65edcf263d08d2"
TREE_HASH = "1ee7922669db37938b978174daaf779b2a0a99d4bf4f3eb64f2a4363753a21c3"
MODEL = "mistral-large-4-0"
RUNTIME = Path("/run/redimo-nexus")
PROBE = "Reply only with the word OK."
START = "[NEXUS-REPLY]"
END = "[NEXUS-END]"
CLI = ROOT / "mistralai/agents/_cli.py"
ENTRY_HASH = "f8da9f0c6761854918084af736a9ccfe4767506d48ab2483167d4eecd790d66f"
ENTRY = "import sys; sys.path.insert(0," + repr(str(ROOT)) + "); from mistralai.agents._cli import main; main()"
_lock = threading.RLock()
_account = None
_child = None
_epoch = 0
_operation = threading.Lock()


def verified_lock():
    raw = LOCK.read_bytes()
    if hashlib.sha256(raw).hexdigest() != LOCK_HASH:
        raise ValueError("Invalid wheel lock")
    return raw.decode("utf-8").splitlines()


def extract(wheels, target):
    expected = {line.rsplit("sha256:",1)[1] for line in verified_lock() if not line.startswith("#")}
    for path in sorted(wheels.glob("*.whl")):
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream,"sha256").hexdigest()
        if digest not in expected:
            raise ValueError("Unexpected wheel")
        expected.remove(digest)
        with zipfile.ZipFile(path) as wheel:
            for info in wheel.infolist():
                name = Path(info.filename)
                if name.is_absolute() or ".." in name.parts or stat.S_ISLNK(info.external_attr>>16):
                    raise ValueError("Invalid wheel path")
                if info.is_dir():
                    continue
                out = target / name
                out.parent.mkdir(parents=True,exist_ok=True)
                data = wheel.read(info)
                if out.exists() and out.read_bytes()!=data:
                    raise ValueError("Wheel collision")
                out.write_bytes(data)
    if expected:
        raise ValueError("Incomplete wheel set")


def tree(root):
    digest=hashlib.sha256()
    for path in sorted(root.rglob("*"),key=lambda p:p.relative_to(root).as_posix()):
        st=path.lstat()
        if st.st_uid or st.st_mode & 0o022:
            raise ValueError("Untrusted package permissions")
        if stat.S_ISDIR(st.st_mode):
            continue
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("Unexpected file type")
        with path.open("rb") as stream:
            checksum=hashlib.file_digest(stream,"sha256").hexdigest()
        digest.update((path.relative_to(root).as_posix()+"\0"+checksum+"\n").encode())
    return digest.hexdigest()


@functools.lru_cache(maxsize=4)
def _entry_hash(dev,ino,size,ctime):
    fd=os.open(CLI, os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(fd,"rb") as stream:
        st=os.fstat(stream.fileno())
        if (st.st_dev,st.st_ino,st.st_size,st.st_ctime_ns)!=(dev,ino,size,ctime):
            return None
        return hashlib.file_digest(stream,"sha256").hexdigest()


def available():
    try:
        for directory in CLI.parents:
            st=directory.lstat()
            if not stat.S_ISDIR(st.st_mode) or st.st_uid or st.st_mode & 0o022:
                return False
        st=CLI.lstat()
        return (stat.S_ISREG(st.st_mode) and not st.st_uid and not st.st_mode & 0o022
                and _entry_hash(st.st_dev,st.st_ino,st.st_size,st.st_ctime_ns)==ENTRY_HASH)
    except OSError:
        return False


def declaration(limit):
    return f"""from mistralai import agents
from mistralai.vibe.harness.runtime.completion.providers.mistral import MistralCompletionConfig
agent = agents.Agent(
    name="nexus", model={MODEL!r}, tools=[], permission_mode="deny", max_iterations=1,
    instructions="Answer in plain text. Place the whole answer on separate lines between {START} and {END}.",
    completion=MistralCompletionConfig(model={MODEL!r},max_tokens={limit},retry={{"max_attempts":1}}),
    first_output_timeout_seconds=300,
    builtins=agents.Builtins(skills=False,subagents=False,programmatic_tool_calling=False,background_processes=False),
)
"""


def environment(private,key):
    return {"HOME":str(private),"TMPDIR":str(private),"PATH":"/usr/bin:/bin","LANG":"C.UTF-8",
            "NO_COLOR":"1","MISTRAL_API_KEY":key,"OTEL_SDK_DISABLED":"true",
            "AGENTS_SDK_TELEMETRY_ENABLED":"false","AGENTS_SDK_STUDIO_TRACING_ENABLED":"false",
            "AGENTS_SDK_STUDIO_TRACING_INCLUDE_CONTENT":"false"}


def _answer(output):
    lines=output.decode("utf-8").strip().splitlines()
    if lines.count(START)!=1 or lines.count(END)!=1 or lines[-1]!=END:
        raise ValueError("Incomplete CLI reply")
    start=lines.index(START)
    if any(line.strip() and not line.startswith("Warning: the model catalogue at https://api.mistral.ai/") for line in lines[:start]):
        raise ValueError("Unexpected CLI output")
    answer="\n".join(lines[start+1:-1]).strip()
    if not 1<=len(answer)<=12000 or any(ord(c)<32 and c not in "\n\t" for c in answer):
        raise ValueError("Invalid text reply")
    return answer


def _run(key,prompt,limit,epoch):
    global _child
    if not available() or tree(ROOT)!=TREE_HASH:
        raise RuntimeError("mistral_chat_unavailable")
    st=RUNTIME.lstat()
    fs=subprocess.run(["/usr/bin/findmnt","-no","FSTYPE","-T",str(RUNTIME)],capture_output=True,timeout=4)
    if (not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o022
            or fs.returncode or fs.stdout.strip()!=b"tmpfs"):
        raise RuntimeError("mistral_chat_private_storage_required")
    try:
        with tempfile.TemporaryDirectory(dir=RUNTIME,prefix="mistral-") as directory:
            home=Path(directory)
            project=home/"agent"
            project.mkdir(mode=0o700)
            (project/"pyproject.toml").write_text('[project]\nname="nexus"\nversion="0.0.0"\n')
            (project/"main.py").write_text(declaration(limit))
            with _lock:
                if epoch!=_epoch:
                    raise RuntimeError("mistral_chat_disconnected")
                process=subprocess.Popen(["/usr/bin/python3","-IBS","-c",ENTRY,"chat","--path",str(project),"--message",prompt],
                        stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                        env=environment(home,key),cwd=project,start_new_session=True)
                _child=process
            deadline=time.monotonic()+80
            output=bytearray()
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout,selectors.EVENT_READ)
                    while len(output)<=100000:
                        if not selector.select(max(0,deadline-time.monotonic())) or time.monotonic()>=deadline:
                            raise TimeoutError()
                        block=os.read(process.stdout.fileno(),8192)
                        if not block:
                            break
                        output.extend(block)
                if len(output)>100000 or process.wait(timeout=max(0.1,deadline-time.monotonic())):
                    raise ValueError()
                with _lock:
                    if epoch!=_epoch:
                        raise RuntimeError("mistral_chat_disconnected")
                    return _answer(output)
            finally:
                try:
                    os.killpg(process.pid,signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait(timeout=5)
                process.stdout.close()
                with _lock:
                    if _child is process:
                        _child=None
    except (OSError,ValueError,subprocess.SubprocessError):
        raise RuntimeError("mistral_chat_call_failed") from None


def connect(key,model):
    global _account
    with _lock:
        disconnect()
        epoch=_epoch
    if not isinstance(key,str) or not re.fullmatch(r"[!-~]{12,512}",key) or model!=MODEL:
        raise ValueError("invalid_mistral_key_or_model")
    with _operation:
        if _run(key,PROBE,64,epoch).upper().strip(" .")!="OK":
            raise RuntimeError("mistral_chat_probe_failed")
        with _lock:
            if epoch!=_epoch:
                raise RuntimeError("mistral_chat_disconnected")
            _account=key


def ready():
    with _lock:
        return _account is not None and available()


def disconnect():
    global _account,_epoch
    with _lock:
        _account=None
        _epoch+=1
        if _child is not None and _child.poll() is None:
            try:
                os.killpg(_child.pid,signal.SIGKILL)
            except ProcessLookupError:
                pass


def plan(prompt):
    from onboarding import BRIEF
    from manager_bootstrap import is_public_brief
    if prompt != BRIEF and not is_public_brief(prompt):
        raise ValueError("unsupported_mistral_task")
    with _lock:
        if _account is None:
            raise RuntimeError("mistral_chat_disconnected")
        key,epoch=_account,_epoch
    with _operation:
        return _run(key,prompt,2048,epoch)


if __name__=="__main__":
    if sys.argv[1:] == ["--verify-lock"]:
        verified_lock()
    elif len(sys.argv)==4 and sys.argv[1]=="--extract":
        extract(Path(sys.argv[2]),Path(sys.argv[3]))
    elif len(sys.argv)==3 and sys.argv[1]=="--verify":
        sys.exit(0 if tree(Path(sys.argv[2]))==TREE_HASH else 1)
    else:
        sys.exit(2)
