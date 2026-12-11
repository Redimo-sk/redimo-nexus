# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Dictation keeps one worker with the model loaded: the service loads it once, every message reuses it.

A stand-in faster_whisper records each model load and each recognition in the model folder; the real model is not
needed. Linux only (the worker's network denial uses seccomp).
"""
import io
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))
from transcription import Dictation, FILES  # noqa: E402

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


def executable(path, lines):
    path.write_text(NL.join(lines) + NL)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def refused(call, kind):
    try:
        call()
    except kind:
        return
    raise AssertionError("expected " + kind.__name__)


with tempfile.TemporaryDirectory() as work:
    work = Path(work)
    stub, model = work / "stub", work / "model"
    stub.mkdir(); model.mkdir()
    (stub / "faster_whisper.py").write_text(STAND_IN)
    (stub / "numpy.py").write_text(NUMPY)
    for name in FILES:
        (model / name).write_text("")
    # The service runs the worker as "<python> -I speech_worker.py serve <model>"; this runtime adds the stand-ins.
    loader = "import sys,runpy;sys.path.insert(0,'" + str(stub) + "');worker=sys.argv[1];sys.argv=sys.argv[1:];runpy.run_path(worker,run_name='__main__')"
    runtime = executable(work / "python", ["#!/bin/sh", "shift", "exec " + sys.executable + ' -I -c "' + loader + '" "$@"'])
    dictation = Dictation(runtime, model)
    # The service start asks for the state once; that alone loads the model and runs the recognizer once.
    assert dictation.status()["state"] == "checking"
    for _ in range(200):
        if dictation.status()["state"] != "checking":
            break
        time.sleep(.05)
    assert dictation.status()["state"] == "ready", dictation.status()
    assert count(model, "loads") == 1 and count(model, "calls") == 1, "the voice filter is tried before ready"
    first = dictation.process.pid
    # Every message reuses the loaded model in the same worker.
    for _ in range(3):
        with dictation.busy:
            assert dictation.worker("decode", wav()) == {"text": "Pošli to Codexovi.", "language": "sk"}
    assert count(model, "loads") == 1 and dictation.process.pid == first
    # A recording the worker cannot read is refused and the worker stays up with the model loaded.
    with dictation.busy:
        refused(lambda: dictation.worker("decode", b"RIFF" + bytes(60)), ValueError)
        assert dictation.process.pid == first
        assert dictation.worker("decode", wav())["text"] == "Pošli to Codexovi."
    assert count(model, "loads") == 1
    # A failure of the recognizer itself ends the worker; the next message gets a new one.
    (model / "broken").write_text("")
    with dictation.busy:
        refused(lambda: dictation.worker("decode", wav()), subprocess.SubprocessError)
        assert dictation.process is None
        # A recognizer that fails already on its trial run never says it is ready.
        refused(lambda: dictation.worker("probe", b""), subprocess.SubprocessError)
        assert dictation.process is None
        (model / "broken").unlink()
        assert dictation.worker("decode", wav())["text"] == "Pošli to Codexovi."
    second = dictation.process.pid
    assert second != first
    # A worker that ended is started again for the next message.
    dictation.process.kill(); dictation.process.wait()
    with dictation.busy:
        assert dictation.worker("decode", wav())["text"] == "Pošli to Codexovi."
    assert dictation.process.pid != second
    # Closing the input ends the worker on its own.
    process = dictation.process
    process.stdin.close()
    assert process.wait(timeout=10) == 0
    dictation.stop()

    # Workers that misbehave: each is ended within the limit and nothing is left behind.
    def broken(name, program):
        path = executable(work / name, ["#!/bin/sh", "exec " + sys.executable + " -I -c " + json.dumps(program)])
        other = Dictation(path, model)
        other.limit = 2
        return other
    ready = "import json,sys,time;print(json.dumps({'ready':True}),flush=True);"
    # It says ready and then stops reading: the large recording cannot be written, the wait still ends.
    deaf = broken("deaf", ready + "time.sleep(60)")
    with deaf.busy:
        began = time.monotonic()
        refused(lambda: deaf.worker("decode", wav() + bytes(900000)), subprocess.TimeoutExpired)
        assert time.monotonic() - began < 10 and deaf.process is None
    # Its greeting is valid JSON of another kind.
    for greeting in ("[]", "null", "{}"):
        odd = broken("odd", "print(" + json.dumps(greeting) + ",flush=True);import time;time.sleep(60)")
        with odd.busy:
            refused(lambda: odd.worker("probe", b""), ValueError)
            assert odd.process is None
    # It answers a recording with something that is not a transcript.
    garbled = broken("garbled", ready + "n=int.from_bytes(sys.stdin.buffer.read(4),'big');sys.stdin.buffer.read(n);print('[1]',flush=True);time.sleep(60)")
    with garbled.busy:
        refused(lambda: garbled.worker("decode", wav()), ValueError)
        assert garbled.process is None
    # R7 R6c: it reads the whole recording and never answers; the wait ends within the limit.
    silent = broken("silent", ready + "n=int.from_bytes(sys.stdin.buffer.read(4),'big');sys.stdin.buffer.read(n);time.sleep(60)")
    with silent.busy:
        began = time.monotonic()
        refused(lambda: silent.worker("decode", wav()), subprocess.TimeoutExpired)
        assert time.monotonic() - began < 10 and silent.process is None
    # R7 R6c: a missing or incomplete model is reported at once, without starting a worker, so the service start
    # is not held up.
    empty, partial = work / "empty", work / "partial"
    empty.mkdir(); partial.mkdir()
    for name in FILES[1:]:
        (partial / name).write_text("")
    for folder in (work / "missing", empty, partial):
        began = time.monotonic()
        lacking = Dictation(runtime, folder)
        assert lacking.status()["state"] == "absent" and lacking.process is None
        assert time.monotonic() - began < 1
    # R7 R6c: the direct trial run also runs the voice filter before it says ready.
    calls = count(model, "calls")
    trial = subprocess.run([str(runtime), "-I", str(Path(__file__).resolve().parents[1] / "foundation" / "speech_worker.py"),
                            "probe", str(model)], capture_output=True, text=True, timeout=30)
    assert trial.stdout.strip() and json.loads(trial.stdout) == {"ready": True}, (trial.returncode, trial.stdout, trial.stderr[-600:])
    assert count(model, "calls") == calls + 1, "the direct trial runs the voice filter"
print(json.dumps({"PASS": "dictation worker: model and voice filter loaded once at start, reused, misbehaving workers ended"}, ensure_ascii=False))
