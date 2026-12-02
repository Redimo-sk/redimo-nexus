# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Optional local Slovak recognizer for the paired owner's console."""
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import threading
import time
import wave

MAX_BYTES = 964096
MAX_SECONDS = 30
FILES = ("config.json","model.bin","tokenizer.json","vocabulary.json","preprocessor_config.json")


class Dictation:
    def __init__(self, runtime=Path("/opt/redimo-nexus-speech/venv/bin/python"),
                 model=Path("/opt/redimo-nexus-speech/model")):
        self.runtime, self.model = runtime, model
        self.lock = threading.Lock()
        self.busy = threading.Lock()
        self.identity = None
        self.state = "absent"
        self.last = 0

    def worker(self, mode, body):
        # No tokens or provider environment inherited by the worker.
        env = {k:os.environ[k] for k in ("PATH","SYSTEMROOT","WINDIR","TEMP","TMP","LANG") if k in os.environ}
        env.update(HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",HF_HUB_DISABLE_TELEMETRY="1",
                   OMP_NUM_THREADS="4",OPENBLAS_NUM_THREADS="1")
        result = subprocess.run([str(self.runtime),"-I",str(Path(__file__).with_name("speech_worker.py")),
                                 mode,str(self.model)],input=body,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                                timeout=90,check=True,env=env,close_fds=True)
        return json.loads(result.stdout)

    def probe(self, identity):
        try:
            with self.busy:
                usable = self.worker("probe",b"").get("ready") is True
        except (OSError,ValueError,subprocess.SubprocessError):
            usable = False
        with self.lock:
            if self.identity == identity:
                self.state = "ready" if usable else "unavailable"
                self.last = time.monotonic()

    def status(self):
        try:
            fs = [p.stat() for p in (self.runtime,*(self.model/f for f in FILES))]
            identity = tuple((s.st_ino,s.st_size,s.st_mtime_ns) for s in fs)
        except OSError:
            identity = None
        with self.lock:
            if identity is None:
                self.identity,self.state = None,"absent"
            elif identity!=self.identity or (self.state=="unavailable" and time.monotonic()-self.last>60):
                self.identity,self.state = identity,"checking"
                threading.Thread(target=self.probe,args=(identity,),daemon=True).start()
            return {"available":self.state=="ready","state":self.state,"language":"sk",
                    "max_seconds":MAX_SECONDS,"max_bytes":MAX_BYTES,"format":"wav-pcm16-mono-16000"}

    def handle(self, h, permitted, method):
        def reply(code,obj):
            return h.respond(code,json.dumps(obj).encode())
        if not permitted:
            return reply(403,{})
        if method=="GET":
            return reply(200,self.status())
        if self.status()["state"]!="ready":
            return reply(503,{"error":"dictation_unavailable"})
        if h.headers.get("Transfer-Encoding") is not None or len(h.headers.get_all("Content-Length",[]))!=1:
            return reply(411,{"error":"length_required"})
        if h.headers.get_content_type()!="audio/wav":
            return reply(415,{"error":"wav_required"})
        try:
            size=int(h.headers["Content-Length"])
        except ValueError:
            return reply(400,{"error":"invalid_length"})
        if not 44 <= size <= MAX_BYTES:
            return reply(413,{"error":"invalid_size"})
        if not self.busy.acquire(False):
            return reply(429,{"error":"dictation_busy"})
        try:
            old_timeout=h.connection.gettimeout()
            try:
                payload=bytearray()
                deadline=time.monotonic()+12
                while len(payload)<size:
                    remaining=deadline-time.monotonic()
                    if remaining<=0:
                        raise TimeoutError()
                    h.connection.settimeout(remaining)
                    chunk=h.rfile.read1(min(size-len(payload),65536))
                    if not chunk:
                        return reply(400,{"error":"incomplete_audio"})
                    payload.extend(chunk)
            except TimeoutError:
                return reply(408,{"error":"upload_timeout"})
            finally:
                h.connection.settimeout(old_timeout)
            try:
                if payload[:4]!=b"RIFF" or int.from_bytes(payload[4:8],"little")+8!=size:
                    raise ValueError()
                with wave.open(io.BytesIO(payload),"rb") as wav:
                    count=wav.getnframes()
                    if ((wav.getframerate(),wav.getnchannels(),wav.getsampwidth(),wav.getcomptype()) != (16000,1,2,"NONE")
                            or not 4800<=count<=480000 or len(wav.readframes(count))!=count*2):
                        raise ValueError()
            except (ValueError,EOFError,wave.Error,struct.error):
                return reply(422,{"error":"invalid_audio"})
            try:
                result=self.worker("decode",payload)
            except subprocess.TimeoutExpired:
                return reply(504,{"error":"dictation_timeout"})
            except (ValueError,subprocess.SubprocessError,OSError):
                return reply(503,{"error":"dictation_unavailable"})
            return reply(200,result)
        finally:
            self.busy.release()
