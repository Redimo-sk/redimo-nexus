# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Owner's isolated, pay-as-you-go Meta Muse Code session."""
from functools import lru_cache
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

import meta_native

RUNTIME = Path("/run/redimo-nexus")
API = "https://api.meta.ai/v1"
STANDARD_TEXT_MODELS = {"muse-spark-1.1", "muse-spark-1.2", "muse-spark-1.3",
                        "muse-wonder", "muse-wonder-full", "muse-ember"}
_session = None


class TurnSlot:
    def __init__(self):
        self.lock = threading.RLock()
        self.epoch = 0
        self.process = None

    def cancel(self):
        with self.lock:
            self.epoch += 1
            _kill(self.process)


_slot = TurnSlot()


class ProviderError(RuntimeError):
    pass


@lru_cache(maxsize=1)
def _verified(path, dev, ino, size, ctime):
    return meta_native.installed()


def available():
    try:
        path = meta_native.BINARY
        for directory in path.parents:
            info = directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid or info.st_mode & 0o022:
                return False
        info = path.lstat()
        return _verified(path, info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns)
    except OSError:
        return False


def begin():
    if not available():
        raise ProviderError("Overená aplikácia Meta Muse Code nie je dostupná.")
    return {"url": "https://dev.meta.ai/docs/muse-code/auth", "credential": "api_key"}


def _kill(proc):
    if proc is not None and proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def disconnect():
    global _session
    with _slot.lock:
        _slot.cancel()
        _session = None


def ready():
    with _slot.lock:
        return _session is not None and available()


def _args(model, source, api_key):
    return [str(meta_native.BINARY), "exec", "--provider", "meta", *(["--base-url", API] if api_key else []),
            "--model", model, *(["--api-key-stdin"] if api_key else []), "--prompt-file", source,
            "--preset", "empty", "--disable-shell", "--disable-write", "--disable-web-tools",
            "--disable-reminders", "--disable-request-user-input", "--no-foreign-personal-context",
            "--no-session-log", "--max-model-steps", "1", "--approval-mode", "untrusted",
            "--approval-judge", "off", "--contributor-mode", "off", "--sandbox-network", "restricted"]


def _isolated_config(env, home):
    result = subprocess.run([str(meta_native.BINARY), "config", "status", "--json"], cwd=home, env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=8)
    if result.returncode or len(result.stdout) > 16000:
        return False
    report = json.loads(result.stdout)
    sources = report.get("sources")
    return (report.get("schema_version") == 1 and isinstance(sources, list) and len(sources) == 2
            and {(s.get("plane"), s.get("source_class"), s.get("state")) for s in sources}
            == {("defaults", "system_file", "absent"), ("policy", "system_file", "absent")})


def temporary_home(prefix):
    info = RUNTIME.lstat()
    fs = subprocess.run(["/usr/bin/findmnt", "-n", "-o", "FSTYPE", "-T", str(RUNTIME)],
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5,
                        env={"PATH": "/usr/bin:/bin"})
    if (fs.returncode or fs.stdout.strip() != b"tmpfs" or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid() or info.st_mode & 0o022):
        raise ProviderError("Muse Code vyžaduje súkromné pracovisko v pamäti.")
    return tempfile.TemporaryDirectory(prefix=prefix, dir=RUNTIME)


def environment(home, work):
    env = dict.fromkeys(("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR"), home)
    env.update(TMPDIR=work, PATH="/usr/bin:/bin", LANG="C.UTF-8")
    return env


def _run(key, model, prompt, epoch, *, slot=_slot, subscription_home=None):
    begin()
    try:
        with temporary_home("muse-turn-") as home:
            env = environment(subscription_home or home, home)
            if not _isolated_config(env, home):
                raise ProviderError("Skontroluj lokálnu konfiguráciu Muse Code.")
            prompt_file = Path(home) / "prompt"
            prompt_file.write_text(prompt, encoding="utf-8")
            with slot.lock:
                if epoch != slot.epoch or slot.process is not None:
                    raise ProviderError("Muse Code už pracuje alebo bolo volanie zrušené.")
                proc = subprocess.Popen(_args(model, str(prompt_file), key is not None), cwd=home, env=env,
                                        stdin=subprocess.PIPE if key else subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, start_new_session=True)
                slot.process = proc
            try:
                if key:
                    proc.stdin.write(key.encode("ascii") + b"\n")
                    proc.stdin.close()
                out = bytearray()
                deadline = time.monotonic() + 120
                while len(out) <= 96000:
                    left = deadline - time.monotonic()
                    if left <= 0 or not select.select([proc.stdout], [], [], left)[0]:
                        raise ProviderError("Vypršal časový limit Muse Code.")
                    chunk = os.read(proc.stdout.fileno(), 8192)
                    if not chunk:
                        break
                    out.extend(chunk)
                if len(out) > 96000 or proc.wait(timeout=max(0.1, deadline-time.monotonic())):
                    raise ProviderError("Muse Code nedokončil požiadavku. Over účet, model a limity.")
                text = out.decode("utf-8").strip()
                with slot.lock:
                    if epoch != slot.epoch or not 1 <= len(text) <= 24000 or (key and key in text):
                        raise ProviderError("Muse Code neposkytol platný text.")
                return text
            finally:
                _kill(proc)
                proc.wait(timeout=5)
                if proc.stdin:
                    proc.stdin.close()
                proc.stdout.close()
                with slot.lock:
                    if slot.process is proc:
                        slot.process = None
    except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError):
        raise ProviderError("Spustenie izolovanej aplikácie Muse Code zlyhalo.") from None


def finish(key, model, *, api_consent=False):
    global _session
    if api_consent is not True:
        raise ProviderError("Potvrď účtovanie v Meta Model API vrátane overovacieho volania.")
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9|._=+/:-]{16,512}", key):
        raise ProviderError("Zadaj platný kľúč Meta Model API.")
    if not isinstance(model, str) or model not in STANDARD_TEXT_MODELS:
        raise ProviderError("Vyber podporovaný štandardný textový model Muse, napríklad muse-spark-1.3.")
    with _slot.lock:
        disconnect()
        epoch = _slot.epoch
    answer = _run(key, model, "Reply only with the word OK.", epoch)
    with _slot.lock:
        if epoch != _slot.epoch or answer.upper().strip(" .") != "OK":
            raise ProviderError("Muse Code nepotvrdil skúšobné spojenie.")
        _session = (key, model)
    return {"model": model}


def plan(prompt):
    if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 12000:
        raise ProviderError("Neplatné zadanie pre Muse Code.")
    with _slot.lock:
        if _session is None:
            raise ProviderError("Pripoj účet v Meta Muse Code.")
        key, model = _session
        epoch = _slot.epoch
    return _run(key, model, prompt, epoch)
