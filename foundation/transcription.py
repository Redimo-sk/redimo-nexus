# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Optional local Slovak recognizer for the paired owner's console."""
import io
import json
import os
from pathlib import Path
import queue
import struct
import subprocess
import shutil
import socket
import threading
import provider_prepare
import time
import wave

MAX_BYTES = 964096
MAX_SECONDS = 30
FILES = ("config.json","model.bin","tokenizer.json","vocabulary.json","preprocessor_config.json")


LEGACY = Path("/opt/redimo-nexus-speech")
MANAGED = Path("/opt/redimo-nexus/providers/speech-sk")
# P8 R6c (12. 12. 2026): the installed service reaches its recognizer only through this socket; systemd starts the
# worker with its own account, no supplementary groups, no capabilities and no network (redimo-nexus-speech@.service).
SOCKET = Path("/run/redimo-nexus-speech.sock")


# P8 R6c (12. 12. 2026): below this RAM the model is not offered for download (install-dictation.sh: same limit).
MIN_RAM_MIB = 5632


def total_ram_mib():
    try:
        with open("/proc/meminfo") as meminfo:
            for line in meminfo:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


class LowMemory(OSError):
    """The worker had too little free memory to load the model or to recognize; nothing was recognized."""


class SocketWorker:
    """One worker behind redimo-nexus-speech.socket, used like the earlier child process: the connection is its input
    and output, closing it ends the worker."""

    def __init__(self, path, deadline):
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            connection.settimeout(max(0.1, deadline-time.monotonic()))
            connection.connect(str(path))
            connection.settimeout(None)
        except BaseException:
            connection.close()
            raise
        self.connection = connection
        self.stdin = connection.makefile("wb")
        self.stdout = connection.makefile("rb")
        self.returncode = None

    def ended(self):
        if self.returncode is None:
            self.returncode = 0

    def poll(self):
        return self.returncode

    def kill(self):
        if self.returncode is None:
            self.returncode = -9
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def wait(self, timeout=None):
        self.connection.close()
        return self.returncode


def managed_installed():
    # The installer has already probed the model as nexus-console. This fixed
    # metadata check must never execute third-party model code as root.
    return any(not root.is_symlink() and (root/"venv/bin/python").is_file() and
               all((root/"model"/f).is_file() for f in FILES) for root in (LEGACY, MANAGED))


class Dictation:
    def __init__(self, runtime=None, model=None, socket_path=None):
        self.runtime, self.model = runtime, model
        # The service (no arguments) always uses the socket, never a child process. A given runtime without a socket
        # starts the worker directly (development and tests).
        self.socket = socket_path if socket_path is not None else (SOCKET if runtime is None else None)
        self.lock = threading.Lock()
        self.busy = threading.Lock()
        self.identity = None
        self.state = "absent"
        self.reason = None
        self.last = 0
        self.process = None
        self.replies = None
        self.limit = 90

    def paths(self):
        if self.runtime is not None and self.model is not None:
            return self.runtime,self.model
        root = LEGACY if os.path.lexists(LEGACY) else MANAGED
        return root/"venv/bin/python",root/"model"

    def stop(self):
        process, self.process = self.process, None
        if process is not None:
            try:
                process.kill()
            except OSError:
                pass
            process.wait()
            for stream in (process.stdin, process.stdout):
                try:
                    stream.close()
                except OSError:
                    pass

    def start(self, deadline):
        self.stop()
        if self.socket is not None:
            # R7 P8 round 1: MaxConnections=1. While the previous worker is still ending (it ends on the closed
            # connection at once), systemd closes a new connection before any reply: tried again, a few times.
            pause = .2
            for attempt in range(10):
                opened = time.monotonic()
                try:
                    self.spawned(SocketWorker(self.socket, deadline), deadline)
                    return
                except subprocess.TimeoutExpired:
                    raise
                except subprocess.SubprocessError:
                    if attempt == 9 or time.monotonic()-opened > 2 or time.monotonic()+pause >= deadline:
                        raise
                time.sleep(pause)
                pause = min(pause*2, 2)
        # No tokens or provider environment inherited by the worker.
        env = {k:os.environ[k] for k in ("PATH","SYSTEMROOT","WINDIR","TEMP","TMP","LANG") if k in os.environ}
        env.update(HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",HF_HUB_DISABLE_TELEMETRY="1",
                   OMP_NUM_THREADS="4",OPENBLAS_NUM_THREADS="1")
        runtime, model = self.paths()
        process = subprocess.Popen([str(runtime),"-I",str(Path(__file__).with_name("speech_worker.py")),
                                    "serve",str(model)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL,env=env,close_fds=True)
        self.spawned(process, deadline)

    def spawned(self, process, deadline):
        replies = queue.Queue()

        def read():
            try:
                for line in process.stdout:
                    replies.put(line)
            except (OSError,ValueError):
                pass
            getattr(process, "ended", lambda: None)()
            replies.put(None)
        threading.Thread(target=read,daemon=True).start()
        self.process, self.replies = process, replies
        try:
            ready = self.answer(deadline)
            if ready == {"error": "low_memory"}:
                raise LowMemory()
            if not isinstance(ready,dict) or ready.get("ready") is not True:
                raise ValueError()
        except BaseException:
            # Whatever went wrong before ready, no worker is left behind.
            self.stop()
            raise

    def answer(self, deadline):
        try:
            line = self.replies.get(timeout=max(0,deadline-time.monotonic()))
        except queue.Empty:
            self.stop()
            raise subprocess.TimeoutExpired("speech_worker",self.limit) from None
        if line is None:
            self.stop()
            raise subprocess.SubprocessError()
        try:
            return json.loads(line)
        except ValueError:
            self.stop()
            raise

    def send(self, frame, deadline):
        # Sending the recording and waiting for its text share one limit: a worker that stops reading is ended,
        # which also ends the blocked write, and the lock is released.
        process, failed = self.process, []

        def write():
            try:
                process.stdin.write(frame)
                process.stdin.flush()
            except (OSError,ValueError) as error:
                failed.append(error)
        writer = threading.Thread(target=write,daemon=True)
        writer.start()
        writer.join(max(0,deadline-time.monotonic()))
        if writer.is_alive():
            self.stop()
            writer.join(5)
            raise subprocess.TimeoutExpired("speech_worker",self.limit)
        if failed:
            self.stop()
            raise OSError() from failed[0]

    def worker(self, mode, body):
        # Owner's request of 8. 12.: dictation is fully active from the first press. The model is loaded once, when
        # the service starts or the model changes, and stays loaded; a worker that ended is started again.
        # Called only while self.busy is held.
        deadline = time.monotonic()+self.limit
        if mode == "probe" or self.process is None or self.process.poll() is not None:
            self.start(deadline)
        if mode == "probe":
            return {"ready": True}
        self.send(len(body).to_bytes(4,"big")+bytes(body),deadline)
        result = self.answer(deadline)
        if result == {"error": "low_memory"}:
            # Not recognized for lack of memory; the worker stays up with the model loaded.
            raise LowMemory()
        if result == {"error": "invalid_audio"}:
            # A recording the worker cannot read; the worker stays up with the model loaded.
            raise ValueError()
        if not isinstance(result,dict) or set(result) != {"text","language"} or not isinstance(result["text"],str):
            self.stop()
            raise ValueError()
        return result

    def probe(self, identity):
        reason = None
        try:
            with self.busy:
                usable = self.worker("probe",b"").get("ready") is True
        except LowMemory:
            usable, reason = False, "low_memory"
        except (OSError,ValueError,subprocess.SubprocessError):
            usable = False
        with self.lock:
            if self.identity == identity:
                self.state = "ready" if usable else "unavailable"
                self.reason = reason
                self.last = time.monotonic()

    def status(self):
        try:
            runtime, model = self.paths()
            fs = [p.stat() for p in (runtime,*(model/f for f in FILES))]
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

    def preparation(self):
        if self.state == "unavailable" and self.reason == "low_memory":
            return "low_memory"
        stage = provider_prepare.status("dictation-sk")
        if stage not in ("available","failed"):
            return stage
        if os.path.lexists(LEGACY) or os.path.lexists(MANAGED):
            return "installed"
        ram = total_ram_mib()
        if ram is not None and ram < MIN_RAM_MIB:
            return "low_memory"
        try:
            if shutil.disk_usage(MANAGED.parent).free < 3*1024**3:
                return "low_disk"
        except OSError:
            return "unavailable"
        return stage

    def handle(self, h, permitted, method):
        def reply(code,obj):
            return h.respond(code,json.dumps(obj).encode())
        if not permitted:
            return reply(403,{})
        if method=="GET":
            return reply(200,dict(self.status(),preparation=self.preparation()))
        if method=="PREPARE":
            sizes=h.headers.get_all("Content-Length",[])
            if (len(sizes)!=1 or not sizes[0].isdecimal() or not 1<=int(sizes[0])<=128 or
                    h.headers.get("Transfer-Encoding") is not None or h.headers.get_content_type()!="application/json"):
                return reply(400,{"error":"invalid_preparation"})
            try:
                from design_catalog import unique_keys
                data=json.loads(h.rfile.read(int(sizes[0])),object_pairs_hook=unique_keys)
            except (ValueError,UnicodeError):
                return reply(400,{"error":"invalid_preparation"})
            if not isinstance(data,dict) or set(data)!={"confirmed"} or data["confirmed"] is not True:
                return reply(400,{"error":"approval_required"})
            stage=self.preparation()
            if stage in ("available","failed"):
                stage=provider_prepare.request_install("dictation-sk")
            return reply(202 if stage in ("pending","available","installed") else 503,{"preparation":stage})
        if self.status()["state"]!="ready":
            return reply(503,{"error":"dictation_low_memory" if self.reason=="low_memory" else "dictation_unavailable"})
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
            except LowMemory:
                return reply(503,{"error":"dictation_low_memory"})
            except (ValueError,subprocess.SubprocessError,OSError):
                return reply(503,{"error":"dictation_unavailable"})
            return reply(200,result)
        finally:
            self.busy.release()
