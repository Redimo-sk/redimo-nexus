#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Offline regression: single Ubuntu, synthetic packages, real native worker/Unix credentials."""
import hashlib
import json
import os
from pathlib import Path
import pwd
import signal
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))
import provider_prepare as native
import provider_bootstrap as bootstrap


def fixture(d):
    src = d / "src"
    src.mkdir()
    packages = d / "packages"
    packages.mkdir()
    write = []
    target_map = {}
    for key in sorted(bootstrap.COMPONENTS - {"antigravity", bootstrap.LOCAL_BRIDGE}):
        dest = packages / key
        script = "install-" + key + ".sh"
        probe = "ok_" + key.replace("-", "_")
        target_map[key] = (script, str(dest), "fixture_checks", probe)
        write.append(f"def {probe}():\n    return Path({str(dest)!r}).read_bytes() == b'fixture' if Path({str(dest)!r}).is_file() else False\n")
        (src / script).write_text(
            "#!/bin/bash\nset -eu\n" + f"echo {key} >> {d}/calls\n" +
            (f"[[ -e {d}/qwen-available ]] || exit 6\n" if key == "qwen" else "") +
            f"printf fixture > {dest}\nchmod 0644 {dest}\n")
    (src / "fixture_checks.py").write_text("from pathlib import Path\n" + "".join(write))
    # Exercise the production supporting-file allow-list as well.
    for name in ("install_groq_chat.py", "groq-chat-lock.json", "mistral-chat-requirements.lock"):
        (src / name).write_text("# synthetic offline fixture\n")
    rows = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in sorted(src.iterdir()))
    (src / "SHA256SUMS").write_text(rows)
    release = d / hashlib.sha256(rows.encode()).hexdigest()
    src.rename(release)
    return release, target_map


def inside():
    assert os.geteuid() == 0
    assert os.stat("/proc/self/ns/mnt").st_ino != os.stat("/proc/1/ns/mnt").st_ino
    assert os.stat("/proc/self/ns/net").st_ino != os.stat("/proc/1/ns/net").st_ino
    subprocess.run(["mount", "--make-rprivate", "/"], check=True)
    subprocess.run(["mount", "-t", "tmpfs", "-o", "size=16M,mode=755", "tmpfs", "/opt"], check=True)
    os.umask(0o022)
    with tempfile.TemporaryDirectory(dir="/opt") as tmp:
        d = Path(tmp)
        d.chmod(0o755)
        release, targets = fixture(d)
        sys.path.insert(0, str(release))
        native.APPS = targets
        native.RELEASE = release
        native.STATE = d / "state"
        native.STATE.mkdir()
        native.SOCKET = d / "prepare.sock"
        bootstrap.RELEASE = release
        bootstrap.REPORT = d / "report.json"
        nobody = pwd.getpwnam("nobody")
        real_lookup = pwd.getpwnam
        # The temporary socket accepts the sandbox UID in place of the production service UID.
        pwd.getpwnam = lambda name: nobody if name == "nexus-console" else real_lookup(name)
        listener = socket.socket(socket.AF_UNIX)
        listener.bind(str(native.SOCKET))
        os.chown(native.SOCKET, nobody.pw_uid, nobody.pw_gid)
        native.SOCKET.chmod(0o600)
        listener.listen()
        pid = os.fork()
        if pid == 0:
            try:
                while True:
                    conn, _ = listener.accept()
                    with conn:
                        native.serve(conn)
            finally:
                os._exit(0)
        listener.close()

        def run_child(install=True, skip=()):
            r, w = os.pipe()
            cp = os.fork()
            if cp == 0:
                try:
                    os.close(r)
                    os.setgroups([]); os.setgid(nobody.pw_gid); os.setuid(nobody.pw_uid)
                    out = bootstrap.run(install,skip,sleep=lambda _: time.sleep(0.01))
                    os.write(w,json.dumps(out).encode())
                    os._exit(0)
                finally:
                    os._exit(5)
            os.close(w)
            with os.fdopen(r) as f:
                out = json.load(f)
            assert os.waitpid(cp,0)[1] == 0
            return out

        try:
            baseline = bootstrap.snapshot()
            assert len(baseline["providers"]) == 13 and baseline["observed_at"] is None
            initial = run_child(False)
            assert initial["providers"]["codex"]["state"] == "not_prepared" and not (d/"calls").exists()
            first = run_child()
            for key, row in first["providers"].items():
                assert row["state"] == ({"qwen":"failed","grokbot":"unavailable","antigravity":"unavailable"}.get(key,"verified")), (key,row)
            assert first["providers"]["grokbot"]["reason"] == "external_gateway_required"
            assert first["providers"]["antigravity"]["reason"] == "component_or_worker_unavailable"
            calls = (d/"calls").read_text().splitlines()
            assert len(calls) == len(set(calls)) == 13
            (d/"qwen-available").touch()
            second = run_child()
            assert second["providers"]["qwen"]["state"] == "verified"
            assert (d/"calls").read_text().splitlines() == calls + ["qwen"]
            third = run_child()
            assert second["providers"] == third["providers"] and (d/"calls").read_text().splitlines() == calls + ["qwen"]
            assert run_child(skip={"claude"})["providers"]["claude"]["state"] == "skipped"
            bootstrap.REPORT.write_text(json.dumps(third))
            projected = {k:v for k,v in third.items() if k != "generations"}
            assert bootstrap.snapshot() == projected
            # The GET path cannot import/run a verifier, request a package or traverse directory trees.
            from unittest.mock import patch
            with patch.object(bootstrap, "_installed", side_effect=AssertionError), patch.object(native, "request_install", side_effect=AssertionError), patch("os.scandir",side_effect=AssertionError), patch.object(Path,"lstat",autospec=True,side_effect=Path.lstat) as ops:
                assert bootstrap.snapshot() == projected
                assert ops.call_count <= 1 + 4*len(targets), ops.call_count
                print("PASS hot snapshot has one bounded report read, %d lstat calls, zero tree walks, account lookups or CLI starts" % ops.call_count)
            Path(targets["qwen"][1]).write_text("changed")
            assert bootstrap.snapshot()["providers"]["qwen"]["state"] == "not_prepared"
            assert bootstrap.snapshot()["providers"]["grok"]["state"] == "verified"
            bootstrap.REPORT.write_text(json.dumps(dict(third,observed_at="2020-01-01T00:00:00Z")))
            assert bootstrap.snapshot()["observed_at"] is None
            bootstrap.REPORT.write_text(json.dumps(dict(third,release="old-release")))
            assert bootstrap.snapshot()["observed_at"] is None
            bootstrap.REPORT.write_text("invalid json")
            assert bootstrap.snapshot()["observed_at"] is None
            print("PASS 13-provider clean inventory, 13 real worker requests, zero logins/network, one isolated failure, one retry, idempotent rerun, opt-out, current/stale/damaged status")
        finally:
            os.kill(pid,signal.SIGTERM)
            os.waitpid(pid,0)


if __name__ == "__main__":
    if sys.argv[1:] == ["--inside"]:
        inside()
    else:
        subprocess.run(["unshare","--mount","--net","--fork",sys.executable,"-B",__file__,"--inside"],check=True)
