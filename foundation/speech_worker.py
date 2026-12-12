# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Child of an authenticated Nexus offline dictation request. No audio files."""
import ctypes
import errno
import fcntl
import io
import json
import os
from pathlib import Path
import select
import signal
import stat
import struct
import sys
import wave


# P8 R6c (12. 12. 2026): the worker never pushes the machine into the out-of-memory killer. It loads the model only
# with room for the model and one recognition (8. 12.: 1704 MiB after start, 2147 MiB at the peak of a recognition),
# and recognizes only with room for that peak. Otherwise it answers {"error":"low_memory"}.
# R7 P8 round 1: a recognition needs 1024 MiB (measured growth 447 MiB, VM 119 peak 2203 MiB), both in the machine and
# in the ceiling of redimo-nexus-speech.slice; an unknown amount of memory counts as too little.
LOAD_MIB = 2560
DECODE_MIB = 1024


def available_mib():
    try:
        with open(os.environ.get("NEXUS_SPEECH_MEMINFO", "/proc/meminfo")) as meminfo:
            for line in meminfo:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def cgroup_room_mib():
    """Smallest room (memory.max - memory.current) in this process's cgroup and its parents; None only when the whole
    hierarchy was read and no level has a ceiling; 0 when anything cannot be read (R7 P8 round 2: unknown = no room)."""
    top = Path(os.environ.get("NEXUS_SPEECH_CGROUP_ROOT", "/sys/fs/cgroup"))
    try:
        with open(os.environ.get("NEXUS_SPEECH_PROC_CGROUP", "/proc/self/cgroup")) as own:
            path = next((line[3:].strip() for line in own if line.startswith("0::")), None)
    except OSError:
        return 0
    if path is None:
        return 0
    node, room = top / path.lstrip("/"), None
    while True:
        try:
            limit = (node / "memory.max").read_text().strip()
        except FileNotFoundError:
            limit = "max"
        except OSError:
            return 0
        if limit != "max":
            try:
                left = (int(limit) - int((node / "memory.current").read_text())) // 1048576
            except (OSError, ValueError):
                return 0
            room = left if room is None else min(room, left)
        if node == top or top not in node.parents:
            return room
        node = node.parent


def low_memory(need):
    free, room = available_mib(), cgroup_room_mib()
    if free is None or free < need or (room is not None and room < need):
        # stderr goes to the journal; stdout is the connection to the service.
        print("speech_worker: low_memory available=%s MiB cgroup_room=%s MiB need=%d MiB" % (free, room, need),
              file=sys.stderr, flush=True)
        return True
    return False


def end_on_hangup(on):
    # R7 P8 round 1: while the worker loads or recognizes it does not read its connection. When the console closes it
    # (restart, timeout, stop), the kernel sends SIGIO, whose default action ends the worker at once, also inside the
    # recognizer's native code. A new worker therefore never loads a second model next to a busy one (MaxConnections=1
    # lets it in only after this one ended). Off while waiting for a request: then a closed connection is a plain end.
    fd = sys.stdin.fileno()
    if not stat.S_ISSOCK(os.fstat(fd).st_mode):
        return
    flags = fcntl.fcntl(fd, fcntl.F_GETFL)
    if not on:
        fcntl.fcntl(fd, fcntl.F_SETFL, flags & ~os.O_ASYNC)
        return
    signal.signal(signal.SIGIO, signal.SIG_DFL)
    fcntl.fcntl(fd, fcntl.F_SETOWN, os.getpid())
    fcntl.fcntl(fd, fcntl.F_SETFL, flags | os.O_ASYNC)
    # The console sends nothing until it has the reply: anything readable now is a hang-up that came before O_ASYNC.
    if select.select([fd], [], [], 0)[0]:
        os._exit(0)


def disable_network():
    def audit(event, args):
        if event.startswith("socket.") and event != "socket.__new__":
            raise PermissionError("offline")
    sys.addaudithook(audit)
    if sys.platform != "linux":
        return
    # Native inference dependencies share the Linux worker's network denial.
    lib = ctypes.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_rule_add.argtypes = [ctypes.c_void_p,ctypes.c_uint32,ctypes.c_int,ctypes.c_uint]
    lib.seccomp_load.argtypes = [ctypes.c_void_p]
    lib.seccomp_release.argtypes = [ctypes.c_void_p]
    ctx = lib.seccomp_init(0x7fff0000)
    if not ctx:
        raise RuntimeError("offline")
    try:
        for name in (b"socket",b"socketpair",b"connect",b"sendto",b"sendmsg",b"sendmmsg",b"io_uring_setup"):
            number = lib.seccomp_syscall_resolve_name(name)
            if number < 0 or lib.seccomp_rule_add(ctx, 0x00050000 | errno.EPERM, number, 0):
                raise RuntimeError("offline")
        if lib.seccomp_load(ctx):
            raise RuntimeError("offline")
    finally:
        lib.seccomp_release(ctx)


def samples(body):
    import numpy as np
    with wave.open(io.BytesIO(body), "rb") as wav:
        if (wav.getframerate(),wav.getnchannels(),wav.getsampwidth(),wav.getcomptype()) != (16000,1,2,"NONE"):
            raise ValueError()
        count = wav.getnframes()
        data = wav.readframes(count)
    if not 4800 <= count <= 480000 or len(data) != count*2:
        raise ValueError()
    return np.frombuffer(data,dtype="<i2").astype("float32") / 32768


def transcribe(model, audio):
    # Owner's request of 8. 12.: silence never becomes text. The voice activity filter bundled with faster-whisper
    # (Silero, offline) keeps only parts with speech, and a part the model itself takes for silence is dropped.
    result, _ = model.transcribe(audio, language="sk", beam_size=1, condition_on_previous_text=False,
                                 vad_filter=True, vad_parameters={"min_silence_duration_ms": 500})
    text = " ".join(segment.text.strip() for segment in result if segment.no_speech_prob < .6).strip()
    if len(text)>4000:
        raise RuntimeError()
    return {"text":text,"language":"sk"}


def decode(model, body):
    return transcribe(model, samples(body))


def warm(model):
    # The voice activity filter is created only when it is first used. It runs once on a second of silence before
    # the worker says it is ready, so a missing or broken recognizer shows as not ready, not at the first press.
    import numpy as np
    transcribe(model, np.zeros(16000, dtype="float32"))


def serve(model):
    # Owner's request of 8. 12.: dictation is fully active from the first press, so the model is loaded once and stays
    # loaded. One request is a 4-byte length and a WAV body, one reply is one JSON line. A closed input ends the worker.
    source = sys.stdin.buffer
    # 0 (default, owner's request of 8. 12.): the model stays loaded. A positive number ends the worker after that many
    # seconds without a request; the service starts a new one, which loads the model again, for the next recording.
    idle = int(os.environ.get("NEXUS_SPEECH_IDLE_SECONDS", "0") or 0)
    end_on_hangup(False)
    print(json.dumps({"ready": True}), flush=True)
    while True:
        if idle > 0 and not select.select([source], [], [], idle)[0]:
            return None
        head = source.read(4)
        if not head:
            return None
        size = int.from_bytes(head, "big") if len(head) == 4 else 0
        body = source.read(size) if 44 <= size <= 964096 else b""
        if not body or len(body) != size:
            sys.exit(1)
        try:
            audio = samples(body)
        except (ValueError, EOFError, wave.Error, struct.error):
            reply = {"error": "invalid_audio"}
        else:
            # A failure of the recognizer itself ends the worker; the service starts a new one.
            end_on_hangup(True)
            reply = {"error": "low_memory"} if low_memory(DECODE_MIB) else transcribe(model, audio)
            # Off before the reply: the console sends the next request only after reading it.
            end_on_hangup(False)
        print(json.dumps(reply, ensure_ascii=True), flush=True)


def check(path):
    """Installer's check through the exact system unit, run as nexus-console: a cold start of a worker and two
    recognitions of a second of silence over one connection. Busy (the console holds the only connection): retried."""
    import socket
    import time
    body = io.BytesIO()
    with wave.open(body, "wb") as out:
        out.setnchannels(1); out.setsampwidth(2); out.setframerate(16000); out.writeframes(bytes(32000))
    frame = len(body.getvalue()).to_bytes(4, "big") + body.getvalue()
    end = time.monotonic() + 240
    while True:
        opened = time.monotonic()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(180)
            connection.connect(path)
            stream = connection.makefile("rwb")
            line = stream.readline()
            if not line and time.monotonic() - opened < 2 and time.monotonic() < end:
                time.sleep(1)
                continue
            ready = json.loads(line or b"null")
            if ready != {"ready": True}:
                return {"ready": False, "reply": ready}
            for _ in range(2):
                stream.write(frame); stream.flush()
                reply = json.loads(stream.readline() or b"null")
                if not isinstance(reply, dict) or not isinstance(reply.get("text"), str):
                    return {"ready": False, "reply": reply}
            return {"ready": True, "recognitions": 2, "seconds": round(time.monotonic() - opened, 1)}


def run():
    if sys.argv[1:2] == ["check"]:
        return check(sys.argv[2])
    if sys.argv[1:2] == ["serve"]:
        # A console that gave up while the model loads ends this worker too.
        end_on_hangup(True)
    disable_network()
    from faster_whisper import WhisperModel
    mode, directory = sys.argv[1:]
    if mode in ("probe", "serve") and low_memory(LOAD_MIB):
        return {"error": "low_memory"}
    model = WhisperModel(str(Path(directory)), device="cpu", compute_type="int8",
                         cpu_threads=4, local_files_only=True, num_workers=1)
    if mode == "probe":
        # R7 R6c: a direct trial says ready only after the voice filter ran, as the serving worker does.
        warm(model)
        return {"ready": True}
    if mode == "serve":
        warm(model)
        return serve(model)
    return decode(model, sys.stdin.buffer.read(964097))


if __name__ == "__main__":
    try:
        result = run()
        if result is not None:
            print(json.dumps(result,ensure_ascii=True))
    except Exception:
        sys.exit(1)
