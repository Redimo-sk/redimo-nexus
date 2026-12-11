# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The dictation worker asks the model to skip silence and drops parts the model takes for silence.

A stand-in model records the call; the real model is not needed for this check.
"""
import io
import json
import sys
import types
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))
calls = []


class Segment:
    def __init__(self, text, no_speech_prob):
        self.text, self.no_speech_prob = text, no_speech_prob


class Model:
    def __init__(self, *args, **kwargs):
        pass

    def transcribe(self, samples, **kwargs):
        calls.append(kwargs)
        return iter(SEGMENTS), None


try:
    import numpy  # noqa: F401
except ImportError:
    # Only the conversion of the samples is used; the stand-in model does not read them.
    class Samples:
        def astype(self, kind):
            return self

        def __truediv__(self, other):
            return self
    numpy = types.ModuleType("numpy")
    numpy.frombuffer = lambda data, dtype=None: Samples()
    sys.modules["numpy"] = numpy
fake = types.ModuleType("faster_whisper")
fake.WhisperModel = Model
sys.modules["faster_whisper"] = fake
import speech_worker  # noqa: E402

speech_worker.disable_network = lambda: None


def run(segments):
    global SEGMENTS
    SEGMENTS = segments
    body = io.BytesIO()
    with wave.open(body, "wb") as wav:
        wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(16000)
        wav.writeframes(bytes(32000))
    sys.argv = ["speech_worker.py", "transcribe", "/nonexistent"]
    sys.stdin = types.SimpleNamespace(buffer=io.BytesIO(body.getvalue()))
    return speech_worker.run()


# Silence: the filter leaves nothing, so nothing is written into the message field.
assert run([]) == {"text": "", "language": "sk"}
assert calls[-1]["vad_filter"] is True and calls[-1]["language"] == "sk"
assert calls[-1]["condition_on_previous_text"] is False
# A part the model itself takes for silence is not written, a spoken part is.
assert run([Segment(" Ďakujem za pozornosť.", .7), Segment(" Pošli to Codexovi.", .05)])["text"] == "Pošli to Codexovi."
assert run([Segment(" Ďakujem za pozornosť.", .6)])["text"] == ""
print(json.dumps({"PASS": "dictation worker: silence filter on, silent parts dropped", "calls": len(calls)}, ensure_ascii=False))
