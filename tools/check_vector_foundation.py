# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Offline synthetic wire, isolation and collection snapshot replay."""
import contextlib
import json
import multiprocessing
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
from vector_client import send
from vector_index import COLLECTION, Index, serve

binary, model_dir, group_fixture = map(Path, sys.argv[1:])


@contextlib.contextmanager
def database(directory, snapshot=None):
    directory.mkdir()
    cmd = [binary, "--disable-telemetry"]
    if snapshot:
        cmd.extend(["--snapshot", f"{snapshot}:{COLLECTION}"])
    env = {"PATH": "/usr/bin:/bin", "QDRANT__SERVICE__HOST": "127.0.0.1",
           "QDRANT__STORAGE__PERFORMANCE__MAX_SEARCH_THREADS": "2",
           "QDRANT__STORAGE__OPTIMIZERS__MAX_OPTIMIZATION_THREADS": "1"}
    with open(directory / "process.log", "wb") as out:
        proc = subprocess.Popen(cmd, cwd=directory, env=env, stdout=out, stderr=out)
        try:
            index = Index(models=model_dir)
            for _ in range(150):
                if proc.poll() is not None:
                    raise RuntimeError("qdrant exited: " + (directory / "process.log").read_text()[-600:])
                try:
                    index.call("GET", "/collections")
                    break
                except OSError:
                    time.sleep(.1)
            index.initialize()
            index.initialize()
            yield index
        finally:
            proc.terminate()
            try:
                proc.wait(12)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


@contextlib.contextmanager
def gateway(index, d):
    path = str(d / "fixture.sock")
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(path)
        os.chmod(path, 0o666)
        listener.listen(4)
        proc = multiprocessing.Process(target=serve, args=(index, listener))
        proc.start()
        try:
            yield path
        finally:
            proc.terminate()
            proc.join(3)
            if proc.is_alive():
                proc.kill()
                proc.join()
            os.unlink(path)


def as_uid(uid, path, msg):
    read, write = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(read)
        try:
            os.setgroups([])
            os.setgid(uid)
            os.setuid(uid)
            with os.fdopen(write, "w") as pipe:
                json.dump(send(path, msg), pipe)
            os._exit(0)
        except Exception:
            os._exit(2)
    os.close(write)
    with os.fdopen(read) as pipe:
        response = pipe.read()
    assert os.waitpid(pid, 0)[1] == 0
    return json.loads(response)


def put(project, ref, text):
    return {"op": "put", "project": project, "source": ref, "section": "s1", "text": text}


def search(project):
    return {"op": "search", "project": project, "text": "How do I restore the database backup?"}


if __name__ == "__main__":
    started = time.monotonic()
    with tempfile.TemporaryDirectory() as work:
        d = Path(work)
        d.chmod(0o711)
        first = d / "first"
        with database(first) as index, gateway(index, d) as path:
            def call(uid, msg):
                return as_uid(uid, path, msg)
            assert call(0, {"op": "health"})["result"]["stored_sections"] == 0
            backup = put(11, "a7", "Záložnú kópiu databázy obnovíte zo snímky na prázdnom serveri.")
            second = put(11, "b8", "Jahodový koláč sa pečie s múkou, cukrom a vajcami.")
            foreign = put(22, "a7", "A database backup is an independent copy of the stored data.")
            for uid, msg in [(53101, backup), (53101, second), (53103, foreign), (53101, backup)]:
                assert call(uid, msg)["ok"]
            assert call(0, {"op": "health"})["result"]["stored_sections"] == 3
            hits = call(53102, search(11))["result"]
            assert [h["source"] for h in hits] == ["a7", "b8"] and hits[0]["score"] > hits[1]["score"]
            assert len(call(53103, search(22))["result"]) == 1
            for uid,msg in [(53102, backup), (53103, search(11)), (53101, search(22))]:
                assert call(uid, msg)["error"] == "project_access_denied"
            assert call(53101, put(11, "long", "svet " * 300))["error"] == "section_too_long"
            assert not call(53101, search(11) | {"filter": {}})["ok"]
            assert call(53102, {"op":"health"})["error"] == "project_access_denied"
            group_fixture.write_text(group_fixture.read_text().replace("53202:reader", "53202:"))
            assert call(53102, search(11))["error"] == "project_access_denied"
            info = index.call("POST", "/collections/" + COLLECTION + "/snapshots")
            snapshot = first / "snapshots" / COLLECTION / info["name"]
            assert snapshot.is_file()
        with database(d / "restored", snapshot) as other, gateway(other, d) as path:
            restored = as_uid(53101, path, search(11))["result"]
            assert hits == restored
            assert as_uid(53102, path, search(11))["error"] == "project_access_denied"
            remove = {"op": "remove", "project": 11, "source":"a7", "section":"s1"}
            assert as_uid(53101, path, remove)["ok"]
            assert as_uid(53101, path, remove)["ok"]
            assert len(as_uid(53101, path, search(11))["result"]) == 1
            assert len(as_uid(53103, path, search(22))["result"]) == 1
        print(json.dumps({"empty": 0, "points_after_four_writes": 3, "ranks": [h["score"] for h in hits],
              "restored_exactly": True, "revocation_persisted": True, "snapshot_bytes": snapshot.stat().st_size,
              "elapsed_s": round(time.monotonic()-started, 2)}))
