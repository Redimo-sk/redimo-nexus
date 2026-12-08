# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Dictation keeps one worker with the model loaded: the service loads it once, every message reuses it.

A stand-in faster_whisper records each model load in the model folder; the real model is not needed.
Linux only (the worker's network denial uses seccomp).
"""
import io
import json
import os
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

STAND_IN = '''
import os
class Segment:
    def __init__(self, text, no_speech_prob):
        self.text, self.no_speech_prob = text, no_speech_prob
class WhisperModel:
    def __init__(self, path, **kwargs):
        self.path = path
        with open(os.path.join(path, "loads"), "a") as log:
            log.write("load" + os.linesep)
    def transcribe(self, samples, **kwargs):
        assert kwargs["vad_filter"] is True
        return iter([Segment(" Pošli to Codexovi.", .05)]), None
'''
NUMPY = '''
class Samples:
    def astype(self, kind):
        return self
    def __truediv__(self, other):
        return self
def frombuffer(data, dtype=None):
    return Samples()
'''


def wav():
    body = io.BytesIO()
    with wave.open(body, "wb") as out:
        out.setnchannels(1); out.setsampwidth(2); out.setframerate(16000)
        out.writeframes(bytes(32000))
    return body.getvalue()


def loads(model):
    path = model / "loads"
    return len(path.read_text().splitlines()) if path.exists() else 0


with tempfile.TemporaryDirectory() as work:
    work = Path(work)
    stub, model = work / "stub", work / "model"
    stub.mkdir(); model.mkdir()
    (stub / "faster_whisper.py").write_text(STAND_IN)
    (stub / "numpy.py").write_text(NUMPY)
    for name in FILES:
        (model / name).write_text("")
    # The service runs the worker as "<python> -I speech_worker.py serve <model>"; this runtime adds the stand-ins.
    runtime = work / "python"
    runtime.write_text("#!/bin/sh\nshift\nexec " + sys.executable + " -I -c \"import sys,runpy;sys.path.insert(0,'"
                       + str(stub) + "');worker=sys.argv[1];sys.argv=sys.argv[1:];runpy.run_path(worker,run_name='__main__')\" \"$@\"\n")
    runtime.chmod(runtime.stat().st_mode | stat.S_IXUSR)
    dictation = Dictation(runtime, model)
    # The service start asks for the state once; that alone loads the model.
    assert dictation.status()["state"] == "checking"
    for _ in range(200):
        if dictation.status()["state"] != "checking":
            break
        time.sleep(.05)
    assert dictation.status()["state"] == "ready", dictation.status()
    assert loads(model) == 1
    first = dictation.process.pid
    # Every message reuses the loaded model in the same worker.
    for _ in range(3):
        with dictation.busy:
            assert dictation.worker("decode", wav()) == {"text": "Pošli to Codexovi.", "language": "sk"}
    assert loads(model) == 1 and dictation.process.pid == first
    # A recording the worker cannot read is refused and the worker stays up with the model loaded.
    with dictation.busy:
        try:
            dictation.worker("decode", b"RIFF" + bytes(60))
            raise AssertionError("unreadable audio was accepted")
        except ValueError:
            pass
        assert dictation.worker("decode", wav())["text"] == "Pošli to Codexovi."
    assert loads(model) == 1 and dictation.process.pid == first
    # A worker that ended is started again for the next message.
    dictation.process.kill(); dictation.process.wait()
    with dictation.busy:
        assert dictation.worker("decode", wav())["text"] == "Pošli to Codexovi."
    assert loads(model) == 2 and dictation.process.pid != first
    # Closing the input ends the worker on its own; no worker is left behind.
    process = dictation.process
    process.stdin.close()
    assert process.wait(timeout=10) == 0
    dictation.stop()
print(json.dumps({"PASS": "dictation worker: model loaded once at start, reused, restarted after an end"}, ensure_ascii=False))
