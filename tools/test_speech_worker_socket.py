# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""P8 R6c (12. 12. 2026): the service reaches its recognizer only through redimo-nexus-speech.socket.

A stand-in for systemd (Accept=yes) starts one worker per connection with the connection as its input and output, as
redimo-nexus-speech@.service does; a stand-in faster_whisper records model loads and recognitions. The unit files are
checked as text: own temporary account, no supplementary groups, empty capability bounding set, no network.
What a PASS does not show: that systemd on the target applies the unit (that is the start on the target and P8).
Linux only (the worker's network denial uses seccomp).
"""
import io
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import signal
import tempfile
import threading
import time
import wave

ROOT = Path(__file__).resolve().parents[1]
F = ROOT / "foundation"
sys.path.insert(0, str(F))
import nexus_upgrade  # noqa: E402
import transcription  # noqa: E402
from transcription import Dictation, FILES, SOCKET  # noqa: E402

NL = chr(10)
STAND_IN = NL.join([
    "import os",
    "class Segment:",
    "    def __init__(self, text, no_speech_prob):",
    "        self.text, self.no_speech_prob = text, no_speech_prob",
    "class WhisperModel:",
    "    def __init__(self, path, **kwargs):",
    "        self.path = path",
    "        with open(os.path.join(path, 'loads'), 'a') as log:",
    "            log.write('load' + os.linesep)",
    "    def transcribe(self, samples, **kwargs):",
    "        assert kwargs['vad_filter'] is True",
    "        with open(os.path.join(self.path, 'calls'), 'a') as log:",
    "            log.write('call' + os.linesep)",
    "        if os.path.exists(os.path.join(self.path, 'slow')):",
    "            import ctypes",
    "            ctypes.PyDLL(None).sleep(30)",
    "        if os.path.exists(os.path.join(self.path, 'broken')):",
    "            raise RuntimeError('recognizer failed')",
    "        return iter([Segment(' Pošli to Codexovi.', .05)]), None",
    ""])
NUMPY = NL.join([
    "class Samples:",
    "    def astype(self, kind):",
    "        return self",
    "    def __truediv__(self, other):",
    "        return self",
    "def frombuffer(data, dtype=None):",
    "    return Samples()",
    "def zeros(count, dtype=None):",
    "    return Samples()",
    ""])


def wav():
    body = io.BytesIO()
    with wave.open(body, "wb") as out:
        out.setnchannels(1); out.setsampwidth(2); out.setframerate(16000)
        out.writeframes(bytes(32000))
    return body.getvalue()


def count(model, name):
    path = model / name
    return len(path.read_text().splitlines()) if path.exists() else 0


def refused(call, kind):
    try:
        call()
    except kind:
        return
    raise AssertionError("expected " + kind.__name__)


def wait_for(check, limit=30):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(.05)
    return False


class FakeSystemd:
    """Accept=yes: every connection gets its own worker whose input and output are that connection."""

    def __init__(self, path, command, env=None, limit=None):
        self.path, self.command, self.env, self.workers = path, command, env, []
        # limit: MaxConnections; a further connection is accepted and closed at once, as systemd does.
        self.limit, self.refused = limit, 0
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(str(path)); self.listener.listen(4)
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                connection, _ = self.listener.accept()
            except OSError:
                return
            with connection:
                if self.limit is not None and sum(w.poll() is None for w in self.workers) >= self.limit:
                    self.refused += 1
                    continue
                self.workers.append(subprocess.Popen(self.command, stdin=connection.fileno(),
                                                     stdout=connection.fileno(), stderr=subprocess.DEVNULL,
                                                     env=self.env))

    def close(self):
        self.listener.close()
        for worker in self.workers:
            if worker.poll() is None:
                worker.kill()
            worker.wait()


def unit(name):
    values = {}
    for line in (F / name).read_text().splitlines():
        if line and not line.startswith(("#", "[")):
            key, _, value = line.partition("=")
            values.setdefault(key, []).append(value)
    return values


# The unit files: the worker never shares the console's account, groups or capabilities and has no network.
service, sock = unit("redimo-nexus-speech-worker.service"), unit("redimo-nexus-speech.socket")
for key, value in (("DynamicUser", "yes"), ("CapabilityBoundingSet", ""), ("AmbientCapabilities", ""),
                   ("NoNewPrivileges", "yes"), ("PrivateNetwork", "yes"), ("RestrictAddressFamilies", "none"),
                   ("StandardInput", "socket"), ("StandardOutput", "socket"), ("StandardError", "journal"),
                   ("UMask", "0077"), ("Slice", "redimo-nexus-speech.slice"),
                   ("SystemCallFilter", "@system-service"), ("SystemCallArchitectures", "native"),
                   ("ProtectHome", "yes"), ("PrivateTmp", "yes"), ("ProtectKernelTunables", "yes"),
                   ("ProtectKernelModules", "yes"), ("ProtectKernelLogs", "yes"), ("ProtectControlGroups", "yes"),
                   ("RestrictNamespaces", "yes"), ("LockPersonality", "yes")):
    assert value in service.get(key, []), (key, service.get(key))
assert service.get("CollectMode") == ["inactive-or-failed"] and service.get("SuccessExitStatus") == ["SIGIO"]
assert service["Environment"][-1] == "NEXUS_SPEECH_IDLE_SECONDS=0", "the model stays loaded (owner, 8. 12.)"
slice_ = unit("redimo-nexus-speech.slice")
assert slice_.get("MemoryMax") == ["3G"] and slice_.get("MemorySwapMax") == ["0"] and "MemoryMax" not in service
for key in ("User", "Group", "SupplementaryGroups"):
    assert key not in service, key
assert service["ExecStart"] == ["/bin/sh /opt/redimo-nexus/current/nexus-speech-worker"]
for key, value in (("ListenStream", str(SOCKET)), ("SocketUser", "nexus-console"), ("SocketMode", "0600"),
                   ("Accept", "yes"), ("MaxConnections", "1")):
    assert sock.get(key) == [value], (key, sock.get(key))
launcher = (F / "nexus-speech-worker").read_text()
assert 'root=/opt/redimo-nexus-speech' in launcher and 'root=/opt/redimo-nexus/providers/speech-sk' in launcher
assert 'exec "$root/venv/bin/python" -I /opt/redimo-nexus/current/speech_worker.py serve "$root/model"' in launcher
assert transcription.LEGACY == Path("/opt/redimo-nexus-speech")
assert transcription.MANAGED == Path("/opt/redimo-nexus/providers/speech-sk")
# Installed under the template name and enabled by the installer; the service itself starts no worker.
assert nexus_upgrade.INSTALLED_AS["redimo-nexus-speech-worker.service"] == "etc/systemd/system/redimo-nexus-speech@.service"
setup = (F / "setup-ubuntu.sh").read_text()
assert 'install -m 0644 "$target/redimo-nexus-speech.socket" /etc/systemd/system/redimo-nexus-speech.socket' in setup
assert 'install -m 0644 "$target/redimo-nexus-speech-worker.service" /etc/systemd/system/redimo-nexus-speech@.service' in setup
assert 'install -m 0644 "$target/redimo-nexus-speech.slice" /etc/systemd/system/redimo-nexus-speech.slice' in setup
# The exact unit is checked (cold start, two recognitions) before the console takes the single connection.
speech_on = setup.index("systemctl enable --now redimo-nexus-speech.socket\n")
unit_check = setup.index('python3 -B -I "$target/speech_worker.py" check /run/redimo-nexus-speech.sock')
console_on = setup.index("systemctl enable --now redimo-nexus-prepare.socket redimo-nexus.service")
assert speech_on < unit_check < console_on
dictation_installer = (F / "install-dictation.sh").read_text()
assert dictation_installer.count("through_unit || unit_failed") == 2
assert '-o \\( ! -type d ! -perm -0004 \\)' in dictation_installer
# open_to_all() itself: a recognizer readable for everyone passes, one closed directory or file stops it.
opener = dictation_installer[dictation_installer.index("open_to_all() {"):]
opener = opener[:opener.index("\n}\n") + 3]
with tempfile.TemporaryDirectory() as tree:
    tree = Path(tree)
    (tree / "venv" / "bin").mkdir(parents=True); (tree / "model").mkdir()
    (tree / "model" / "model.bin").write_text("x")
    os.symlink(sys.executable, tree / "venv" / "bin" / "python")
    for path in (tree, tree / "venv", tree / "venv" / "bin", tree / "model"):
        path.chmod(0o755)
    (tree / "model" / "model.bin").chmod(0o644)

    def opened():
        return subprocess.run(["bash", "-c", opener + 'open_to_all "$1"', "x", str(tree)]).returncode == 0
    assert opened()
    (tree / "model" / "model.bin").chmod(0o600)
    assert not opened()
    (tree / "model" / "model.bin").chmod(0o644); (tree / "model").chmod(0o750)
    assert not opened()
    (tree / "model").chmod(0o755)
    assert opened()
    # R7 P8 round 2: an executable file needs o+x too (Python 0744 refused), and every directory above the
    # recognizer must be searchable (a parent 0710 refused).
    (tree / "venv" / "bin" / "python").unlink()
    (tree / "venv" / "bin" / "python").write_text("#!/bin/sh\n")
    (tree / "venv" / "bin" / "python").chmod(0o744)
    assert not opened()
    (tree / "venv" / "bin" / "python").chmod(0o755)
    assert opened()
    inner = tree / "outer" / "recognizer"
    inner.mkdir(parents=True)
    inner.chmod(0o755); (tree / "outer").chmod(0o710)
    assert subprocess.run(["bash", "-c", opener + 'open_to_all "$1"', "x", str(inner)]).returncode != 0
    (tree / "outer").chmod(0o755)
    assert subprocess.run(["bash", "-c", opener + 'open_to_all "$1"', "x", str(inner)]).returncode == 0
assert "    dictation = Dictation()\n" in (F / "nexus.py").read_text()
assert Dictation().socket == SOCKET and Dictation(Path("/x"), Path("/y")).socket is None

with tempfile.TemporaryDirectory() as work:
    work = Path(work)
    stub, model = work / "stub", work / "model"
    stub.mkdir(); model.mkdir()
    (stub / "faster_whisper.py").write_text(STAND_IN)
    (stub / "numpy.py").write_text(NUMPY)
    for name in FILES:
        (model / name).write_text("")
    loader = ("import sys,runpy;sys.path.insert(0," + json.dumps(str(stub)) + ");worker=sys.argv[1];"
              "sys.argv=sys.argv[1:];runpy.run_path(worker,run_name='__main__')")
    command = [sys.executable, "-I", "-c", loader, str(F / "speech_worker.py"), "serve", str(model)]
    systemd = FakeSystemd(work / "speech.sock", command)
    runtime = work / "python"
    runtime.write_text("#!/bin/sh\nexit 9\n"); runtime.chmod(runtime.stat().st_mode | stat.S_IXUSR)
    # The runtime is only the identity of the installation; with a socket no child process is started.
    dictation = Dictation(runtime, model, socket_path=work / "speech.sock")
    assert dictation.status()["state"] == "checking"
    assert wait_for(lambda: dictation.status()["state"] != "checking")
    assert dictation.status()["state"] == "ready", dictation.status()
    assert len(systemd.workers) == 1 and count(model, "loads") == 1 and count(model, "calls") == 1
    assert isinstance(dictation.process, transcription.SocketWorker)
    # Every message reuses the loaded model over the same connection.
    for _ in range(3):
        with dictation.busy:
            assert dictation.worker("decode", wav()) == {"text": "Pošli to Codexovi.", "language": "sk"}
    assert len(systemd.workers) == 1 and count(model, "loads") == 1
    with dictation.busy:
        refused(lambda: dictation.worker("decode", b"RIFF" + bytes(60)), ValueError)
        assert dictation.worker("decode", wav())["text"] == "Pošli to Codexovi."
    assert len(systemd.workers) == 1
    # A failure of the recognizer ends that worker; the next message opens a new connection.
    (model / "broken").write_text("")
    with dictation.busy:
        refused(lambda: dictation.worker("decode", wav()), subprocess.SubprocessError)
        assert dictation.process is None
        (model / "broken").unlink()
        assert dictation.worker("decode", wav())["text"] == "Pošli to Codexovi."
    assert len(systemd.workers) == 2 and systemd.workers[0].wait(timeout=10) is not None
    # A worker that ended on its own is noticed and a new connection is opened for the next message.
    systemd.workers[1].kill(); systemd.workers[1].wait()
    assert wait_for(lambda: dictation.process.poll() is not None, 10)
    with dictation.busy:
        assert dictation.worker("decode", wav())["text"] == "Pošli to Codexovi."
    assert len(systemd.workers) == 3
    # Closing the connection ends the worker on its own.
    dictation.stop()
    assert systemd.workers[2].wait(timeout=10) == 0
    # No socket (unit not installed): not ready, and no child process is started instead.
    lacking = Dictation(runtime, model, socket_path=work / "missing.sock")
    assert lacking.status()["state"] == "checking"
    assert wait_for(lambda: lacking.status()["state"] != "checking")
    assert lacking.status()["state"] == "unavailable" and lacking.process is None
    assert len(systemd.workers) == 3
    systemd.close()

    # From inside the worker no socket can be opened or connected, also not by native code (seccomp), while the
    # recognition itself keeps working (above). A listening stand-in for owner.sock is open to everyone.
    owner = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    owner.bind(str(work / "owner.sock")); owner.listen(1); os.chmod(work / "owner.sock", 0o666)
    probe = NL.join([
        "import ctypes,errno,socket,sys",
        "sys.path.insert(0," + json.dumps(str(F)) + ")",
        "import speech_worker,struct",
        "pre=socket.socket(socket.AF_UNIX)",
        "speech_worker.disable_network()",
        "libc=ctypes.CDLL(None,use_errno=True)",
        "addr=struct.pack('H108s',socket.AF_UNIX,sys.argv[1].encode())",
        "print('native_connect', libc.connect(pre.fileno(),addr,len(addr)), ctypes.get_errno()==errno.EPERM)",
        "try:",
        "    s=socket.socket(socket.AF_UNIX);s.connect(sys.argv[1]);print('connected')",
        "except PermissionError:",
        "    print('refused')",
        "fd=libc.socket(1,1,0)",
        "print('native', fd, ctypes.get_errno()==errno.EPERM)",
        ""])
    seen = subprocess.run([sys.executable, "-I", "-c", probe, str(work / "owner.sock")], capture_output=True,
                          text=True, timeout=30)
    assert seen.stdout.split() == ["native_connect", "-1", "True", "refused", "native", "-1", "True"], (
        seen.stdout, seen.stderr[-400:])
    owner.close()

    # Too little free memory: the model is not loaded, the state says why, nothing is killed.
    def meminfo(mib):
        path = work / ("meminfo-%d" % mib)
        path.write_text("MemTotal:  8000000 kB" + NL + "MemAvailable: %d kB" % (mib * 1024) + NL)
        return str(path)
    env = dict(os.environ, NEXUS_SPEECH_MEMINFO=meminfo(1500))
    tight = FakeSystemd(work / "tight.sock", command, env)
    loads = count(model, "loads")
    short = Dictation(runtime, model, socket_path=work / "tight.sock")
    short.status()
    assert wait_for(lambda: short.status()["state"] != "checking")
    assert short.status()["state"] == "unavailable" and short.preparation() == "low_memory"
    assert count(model, "loads") == loads and short.process is None
    tight.close()
    # Room to load (3000 MiB) but not for a recognition (600 MiB later): refused, worker and model kept.
    room = work / "room"
    room.write_text(open(meminfo(3000)).read())
    env = dict(os.environ, NEXUS_SPEECH_MEMINFO=str(room))
    roomy = FakeSystemd(work / "room.sock", command, env)
    later = Dictation(runtime, model, socket_path=work / "room.sock")
    later.status()
    assert wait_for(lambda: later.status()["state"] != "checking") and later.status()["state"] == "ready"
    room.write_text(open(meminfo(600)).read())
    calls = count(model, "calls")
    with later.busy:
        refused(lambda: later.worker("decode", wav()), transcription.LowMemory)
        assert later.process is not None and later.process.poll() is None
    assert count(model, "calls") == calls
    room.write_text(open(meminfo(3000)).read())
    with later.busy:
        assert later.worker("decode", wav())["text"] == "Pošli to Codexovi."
    assert len(roomy.workers) == 1
    later.stop(); roomy.close()

    # Below 6 GiB of RAM the chat does not offer the download; it says that the server lacks memory.
    saved = (transcription.total_ram_mib, transcription.provider_prepare.status, transcription.LEGACY,
             transcription.MANAGED)
    try:
        transcription.provider_prepare.status = lambda name: "available"
        transcription.LEGACY = transcription.MANAGED = work / "no-recognizer"
        offer = Dictation(runtime, model, socket_path=work / "none.sock")
        transcription.total_ram_mib = lambda: 3823
        assert offer.preparation() == "low_memory"
        transcription.total_ram_mib = lambda: 7800
        assert offer.preparation() in ("available", "low_disk")
    finally:
        (transcription.total_ram_mib, transcription.provider_prepare.status, transcription.LEGACY,
         transcription.MANAGED) = saved

    # Optional idle release (NEXUS_SPEECH_IDLE_SECONDS > 0): the worker ends and frees the model; the next
    # recording opens a new connection and loads it again.
    env = dict(os.environ, NEXUS_SPEECH_IDLE_SECONDS="1")
    idle = FakeSystemd(work / "idle.sock", command, env)
    resting = Dictation(runtime, model, socket_path=work / "idle.sock")
    resting.status()
    assert wait_for(lambda: resting.status()["state"] != "checking") and resting.status()["state"] == "ready"
    loads = count(model, "loads")
    assert idle.workers[0].wait(timeout=10) == 0
    with resting.busy:
        assert resting.worker("decode", wav())["text"] == "Pošli to Codexovi."
    assert len(idle.workers) == 2 and count(model, "loads") == loads + 1
    resting.stop(); idle.close()

    # R7 P8 round 1: one worker at a time (MaxConnections=1). A console that closes its connection during a
    # recognition ends that worker at once (SIGIO), here while native code holds the interpreter for 30 s.
    single = FakeSystemd(work / "single.sock", command, limit=1)
    first = Dictation(runtime, model, socket_path=work / "single.sock")
    first.status()
    assert wait_for(lambda: first.status()["state"] != "checking") and first.status()["state"] == "ready"
    # O_ASYNC is on only while loading or recognizing: two requests in a row on the same connection are answered
    # by the same worker, not ended by the readiness of the next request.
    for _ in range(2):
        with first.busy:
            assert first.worker("decode", wav())["text"] == "Pošli to Codexovi."
    assert len(single.workers) == 1 and single.workers[0].poll() is None
    calls, failures = count(model, "calls"), []
    (model / "slow").write_text("")

    def recognize():
        try:
            with first.busy:
                first.worker("decode", wav())
        except Exception as error:
            failures.append(type(error).__name__)
    talking = threading.Thread(target=recognize)
    talking.start()
    assert wait_for(lambda: count(model, "calls") > calls, 10)
    old, closed = single.workers[0], time.monotonic()
    first.process.kill()
    assert old.wait(timeout=5) == -signal.SIGIO and time.monotonic() - closed < 2, old.returncode
    talking.join(10)
    assert failures == ["SubprocessError"], failures
    (model / "slow").unlink()
    # The next console's connection is closed by systemd while the previous worker still holds the only place;
    # it is tried again and gets its worker as soon as the place is free.
    holder = Dictation(runtime, model, socket_path=work / "single.sock")
    holder.status()
    assert wait_for(lambda: holder.status()["state"] != "checking") and holder.status()["state"] == "ready"
    successor = Dictation(runtime, model, socket_path=work / "single.sock")
    successor.status()
    assert wait_for(lambda: single.refused > 0, 10)
    holder.stop()
    assert wait_for(lambda: successor.status()["state"] != "checking", 20)
    assert successor.status()["state"] == "ready", successor.status()
    with successor.busy:
        assert successor.worker("decode", wav())["text"] == "Pošli to Codexovi."
    assert sum(w.poll() is None for w in single.workers) == 1
    # The installer's check through the unit: retried while the place is taken, then a cold start and two
    # recognitions over one connection.
    checker = [sys.executable, "-I", "-c", loader, str(F / "speech_worker.py"), "check", str(work / "single.sock")]
    threading.Timer(1.5, successor.stop).start()
    checked = subprocess.run(checker, capture_output=True, text=True, timeout=60)
    result = json.loads(checked.stdout)
    assert result["ready"] is True and result["recognitions"] == 2, (checked.stdout, checked.stderr[-300:])
    single.close()

    # An unknown amount of free memory counts as too little: nothing is loaded.
    env = dict(os.environ, NEXUS_SPEECH_MEMINFO=str(work / "no-meminfo"))
    blind = FakeSystemd(work / "blind.sock", command, env)
    unsure = Dictation(runtime, model, socket_path=work / "blind.sock")
    unsure.status()
    assert wait_for(lambda: unsure.status()["state"] != "checking")
    assert unsure.status()["state"] == "unavailable" and unsure.preparation() == "low_memory"
    blind.close()

    # The ceiling of the slice counts as well as the machine's free memory (8000 MiB here).
    tree = work / "cgroup"
    slice_dir = tree / "redimo-nexus-speech.slice"
    (slice_dir / "w.service").mkdir(parents=True)
    (slice_dir / "memory.max").write_text(str(3 * 1024 ** 3))
    (slice_dir / "w.service" / "memory.max").write_text("max")
    (tree / "own").write_text("0::/redimo-nexus-speech.slice/w.service" + NL)
    used = slice_dir / "memory.current"
    env = dict(os.environ, NEXUS_SPEECH_MEMINFO=meminfo(8000), NEXUS_SPEECH_CGROUP_ROOT=str(tree),
               NEXUS_SPEECH_PROC_CGROUP=str(tree / "own"))
    used.write_text(str(2500 * 1024 ** 2))
    capped = FakeSystemd(work / "capped.sock", command, env)
    loads = count(model, "loads")
    within = Dictation(runtime, model, socket_path=work / "capped.sock")
    within.status()
    assert wait_for(lambda: within.status()["state"] != "checking")
    assert within.status()["state"] == "unavailable" and count(model, "loads") == loads
    used.write_text(str(100 * 1024 ** 2))
    within.last = 0
    within.status()
    assert wait_for(lambda: within.status()["state"] != "checking") and within.status()["state"] == "ready"
    used.write_text(str(2300 * 1024 ** 2))
    with within.busy:
        refused(lambda: within.worker("decode", wav()), transcription.LowMemory)
        assert within.process.poll() is None
    within.stop(); capped.close()
    saved_env = dict(os.environ)
    try:
        os.environ.update(NEXUS_SPEECH_CGROUP_ROOT=str(tree), NEXUS_SPEECH_PROC_CGROUP=str(tree / "own"))
        sys.path.insert(0, str(F))
        import speech_worker
        used.write_text(str(1024 ** 3))
        assert speech_worker.cgroup_room_mib() == 2048
        (slice_dir / "w.service" / "memory.max").unlink()
        (slice_dir / "w.service" / "memory.max").mkdir()
        assert speech_worker.cgroup_room_mib() == 0, "an unreadable ceiling counts as no room"
        # R7 P8 round 2: an unreadable own cgroup, or one without the unified line, is no room either.
        os.environ["NEXUS_SPEECH_PROC_CGROUP"] = str(tree / "missing")
        assert speech_worker.cgroup_room_mib() == 0
        (tree / "v1").write_text("12:memory:/x" + NL)
        os.environ["NEXUS_SPEECH_PROC_CGROUP"] = str(tree / "v1")
        assert speech_worker.cgroup_room_mib() == 0
        # The whole hierarchy read and no ceiling anywhere: no limit from cgroups.
        free = tree / "free"
        (free / "a.service").mkdir(parents=True)
        (free / "a.service" / "memory.max").write_text("max")
        (tree / "own-free").write_text("0::/a.service" + NL)
        os.environ.update(NEXUS_SPEECH_CGROUP_ROOT=str(free), NEXUS_SPEECH_PROC_CGROUP=str(tree / "own-free"))
        assert speech_worker.cgroup_room_mib() is None
    finally:
        os.environ.clear(); os.environ.update(saved_env)
print(json.dumps({"PASS": "dictation worker through its own socket unit: one connection per worker, model kept, "
                  "no fallback child, no socket from the worker, low memory refused, no download offer below 6 GiB, "
                  "optional idle release, one worker at a time, worker ends on hang-up, unknown memory refused, "
                  "slice ceiling counted, installer check through the unit, "
                  "minimal-rights unit text"}, ensure_ascii=False))
