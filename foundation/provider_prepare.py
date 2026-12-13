# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""A fixed request over a local systemd socket installs a pinned native app."""
import hashlib
import os
from pathlib import Path
import re
import socket
import stat
import struct
import subprocess
import tempfile

SOCKET = Path("/run/redimo-nexus-prepare.sock")
STATE = Path("/run/redimo-nexus-prepare")
RELEASE = Path(__file__).resolve().parent
APPS = {
    "dictation-sk": ("install-dictation.sh", "/opt/redimo-nexus/providers/speech-sk", "transcription", "managed_installed"),
    "codex": ("install-codex.sh", "/opt/redimo-nexus/providers/codex-0.173.0", "codex_adapter", "available"),
    "claude": ("install-claude-native.sh", "/opt/redimo-nexus-claude/claude", "claude_native", "installed"),
    "qwen": ("install-qwen.sh", "/opt/redimo-nexus-qwen/0.29.2", "qwen_native", "available"),
    "mistral": ("install-mistral.sh", "/opt/redimo-nexus/providers/mistral-vibe-3.2.0", "mistral_native", "installed"),
    "meta": ("install-meta.sh", "/opt/redimo-nexus/providers/muse-1.4.25-R9361.1", "meta_native", "installed"),
    "grok": ("install-grok.sh", "/opt/redimo-nexus/providers/grok-1.0.98", "grok_native", "available"),
    "kimi": ("install-kimi.sh", "/opt/redimo-nexus-kimi/kimi", "kimi_native", "available"),
    "deepseek": ("install-deepseek.sh", "/opt/redimo-nexus/providers/deepseek-harness-0.2.2-rc.5", "deepseek_native", "available"),
    "cerebras": ("install-cerebras.sh", "/opt/redimo-nexus/providers/cerebras-sdk-2.0.0", "cerebras_sdk", "installation_ready"),
    "groq": ("install-groq.sh", "/opt/redimo-nexus-groq/1.0.2", "groq_native", "installed"),
    "groq-chat": ("install-groq-chat.sh", "/opt/redimo-nexus-groq-chat/34da4ef1f97c362eff5f02d297cee3aece112fb0", "groq_chat", "available"),
    "mistral-chat": ("install-mistral-chat.sh", "/opt/redimo-nexus/providers/mistral-agents-1.1.3", "mistral_chat", "available"),
    "antigravity": ("install-antigravity.sh", "/opt/redimo-nexus/providers/antigravity-1.5.26", "antigravity_native", "installed"),
    "gemini": ("install-gemini.sh", "/opt/redimo-nexus/providers/gemini-cli", "gemini_native", "installed"),
}


def packaged(name):
    if not isinstance(name, str) or name not in APPS:
        return False
    script, _, module, _ = APPS[name]
    supporting = {
        "dictation-sk": ("speech-requirements.lock","speech-model.sha256","transcription.py","speech_worker.py"),
        "cerebras": (module + ".py", "install_cerebras.py", "cerebras-sdk-lock.json"),
        "groq-chat": (module + ".py", "install_groq_chat.py", "groq-chat-lock.json"),
        "mistral-chat": (module + ".py", "mistral-chat-requirements.lock"),
        "antigravity": (module + ".py", "antigravity-package.json"),
        "gemini": (module + ".py",),
    }
    return all((RELEASE / item).is_file() for item in (script, *supporting.get(name, ())))


def _supported(name):
    if not packaged(name):
        return False
    if name == "groq-chat":
        return all(os.access(path, os.X_OK) for path in ("/usr/bin/ld", "/usr/bin/objdump", "/usr/bin/dpkg-deb"))
    return True


def _process_start(pid):
    # Field 22, after the final parenthesis enclosing comm.
    return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]


def status(name):
    if not _supported(name) or not SOCKET.is_socket():
        return "unavailable"
    try:
        value = (STATE / name).read_text(encoding="ascii").strip()
    except FileNotFoundError:
        return "available"
    except OSError:
        return "unavailable"
    if value.startswith("pending "):
        try:
            _, pid, start = value.split()
            return "pending" if _process_start(int(pid)) == start else "failed"
        except FileNotFoundError:
            return "failed"
        except (OSError, ValueError, IndexError):
            return "unavailable"
    return "available" if value == "available" else "failed"


def request_install(name):
    if not _supported(name):
        return "unavailable"
    try:
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(8)
            conn.connect(str(SOCKET))
            conn.sendall(name.encode("ascii"))
            conn.shutdown(socket.SHUT_WR)
            with conn.makefile("rb") as reply:
                state = reply.readline(24).strip().decode("ascii")
        return state if state in ("available", "pending", "failed", "unavailable") else "failed"
    except (OSError, UnicodeError):
        return "unavailable"


def _write(name, value):
    with tempfile.NamedTemporaryFile(mode="w", dir=STATE, delete=False) as out:
        out.write(value + "\n")
        os.fchmod(out.fileno(), 0o644)
    os.replace(out.name, STATE / name)


def _verified_release():
    manifest = RELEASE / "SHA256SUMS"
    info = manifest.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_mode & 0o022:
        return False
    content = manifest.read_bytes()
    if hashlib.sha256(content).hexdigest() != RELEASE.name:
        return False
    files = set()
    for line in content.decode("ascii").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  ([A-Za-z0-9_-][A-Za-z0-9._-]*)", line)
        if not match or match[2] in files:
            return False
        files.add(match[2])
        path = RELEASE / match[2]
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_mode & 0o022:
            return False
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != match[1]:
                return False
    return files | {"SHA256SUMS"} == {p.name for p in RELEASE.iterdir()}


def _install(name):
    script, target, module, check = APPS[name]
    target = Path(target)
    for path in (RELEASE, *RELEASE.parents, RELEASE / script, *target.parents):
        info = path.lstat()
        if info.st_uid or info.st_mode & 0o022 or stat.S_ISLNK(info.st_mode):
            return False
    if not _verified_release():
        return False
    with tempfile.TemporaryDirectory() as work:
        env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": work, "TMPDIR": work, "LANG": "C.UTF-8"}
        def run(args):
            return subprocess.run(args, cwd=work, env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  check=False, timeout=1320 if name == "dictation-sk" else 900, umask=0o022).returncode == 0

        # Never pass a pre-existing directory, foreign binary or symlink to an installer.
        args = ["/bin/bash", str(RELEASE / script)]
        if name == "dictation-sk":
            args = ["/usr/bin/timeout", "--kill-after=15s", "20m", *args, "--enable", "--managed"]
        # A previous Gemini package may lack the managed defaults. Only the
        # verified release adapter can add them after checking the entire CLI.
        if name == "gemini" and os.path.lexists(target):
            return run(["/usr/bin/python3", "-IB", str(RELEASE / "gemini_native.py"), "--ensure-defaults"])
        if not os.path.lexists(target) and not run(args):
            return False
        verify = ("import importlib,sys;sys.path.insert(0,sys.argv[1]);"
                  "sys.exit(0 if getattr(importlib.import_module(sys.argv[2]),sys.argv[3])() else 1)")
        return not target.is_symlink() and run(["/usr/bin/python3", "-IB", "-c", verify, str(RELEASE), module, check])


def serve(conn):
    import fcntl
    import pwd
    if os.geteuid() != 0:
        return
    _, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if uid != pwd.getpwnam("nexus-console").pw_uid:
        return
    conn.settimeout(4)
    with conn.makefile("rb") as incoming:
        name = incoming.read(16).decode("ascii")
    if not _supported(name):
        conn.sendall(b"unavailable\n")
        return
    os.umask(0o077)
    with (STATE / (name + ".lock")).open("a") as job:
        os.fchmod(job.fileno(), 0o600)
        try:
            fcntl.flock(job, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            conn.sendall(b"pending\n")
            return
        pid = os.getpid()
        _write(name, f"pending {pid} {_process_start(pid)}")
        try:
            conn.sendall(b"pending\n")
            with (STATE / "install.lock").open("a") as lock:
                os.fchmod(lock.fileno(), 0o600)
                fcntl.flock(lock, fcntl.LOCK_EX)
                ok = _install(name)
        except (OSError, ValueError, subprocess.SubprocessError):
            ok = False
        _write(name, "available" if ok else "failed")


if __name__ == "__main__":
    with socket.socket(fileno=0) as connection:
        serve(connection)
