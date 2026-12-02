#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Probe the pinned application in a disposable home. Never display or approve a code."""
import argparse
import importlib.util
import os
from pathlib import Path
import re
import selectors
import signal
import subprocess
import tempfile
import time
import urllib.parse

module = Path(__file__).resolve().parents[1] / "foundation" / "meta_native.py"
spec = importlib.util.spec_from_file_location("meta_native", module)
meta = importlib.util.module_from_spec(spec)
spec.loader.exec_module(meta)


def challenge(binary, directory, env):
    proc = subprocess.Popen([binary, "login"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, cwd=directory, env=env, start_new_session=True)
    try:
        deadline = time.monotonic() + 30
        buffer = bytearray()
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)
            while time.monotonic() < deadline and len(buffer) < 8192:
                if not selector.select(max(0, deadline - time.monotonic())):
                    break
                block = os.read(proc.stdout.fileno(), 1024)
                if not block:
                    break
                buffer.extend(block)
                code = re.search(rb"(?m)^\s*([A-Z0-9]{4}-[A-Z0-9]{4})\s*$", buffer)
                url = re.search(rb"https://[^\s<>]+", buffer)
                if code and url:
                    address = urllib.parse.urlsplit(url[0].decode("ascii"))
                    params = urllib.parse.parse_qs(address.query, strict_parsing=True)
                    if (address.scheme == "https" and address.netloc == "auth.meta.com"
                            and not address.fragment and params == {"code": [code[1].decode("ascii")]}):
                        return
                    raise RuntimeError("Unexpected device challenge")
        raise RuntimeError("Missing complete native challenge")
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5)
        proc.stdout.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--device-challenge", action="store_true",
                        help="Initiate and immediately cancel an unapproved challenge at Meta")
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    with binary.open("rb") as file:
        if not meta._verified(file):
            raise RuntimeError("Unpinned executable")
    with tempfile.TemporaryDirectory(dir="/dev/shm") as directory:
        env = {"HOME": directory, "PATH": "/usr/bin:/bin", "TMPDIR": directory,
               "XDG_CONFIG_HOME": directory + "/cfg", "BROWSER": "/bin/false", "LANG": "C.UTF-8"}

        def run(*options):
            return subprocess.run([binary, *options], cwd=directory, env=env,
                                  stdin=subprocess.DEVNULL, capture_output=True, timeout=15)

        if run("--version").stdout.decode().strip() != "Muse Code 1.4.25 (" + meta.VERSION + ")":
            raise RuntimeError("Unexpected version")
        if args.device_challenge:
            challenge(binary, directory, env)
        if run("logout").returncode:
            raise RuntimeError("Local sign-out failed")
        status = run("usage", "--json")
        if not status.returncode or b"not logged in" not in status.stderr.lower():
            raise RuntimeError("Unexpected account state")
        job = run("exec", "--provider", "meta", "--preset", "empty", "--disable-shell",
                  "--disable-write", "--disable-web-tools", "--disable-reminders",
                  "--disable-request-user-input", "--no-foreign-personal-context", "--no-session-log",
                  "--max-model-steps", "1", "--approval-mode", "untrusted", "--approval-judge", "off",
                  "--contributor-mode", "off", "--sandbox-network", "restricted", "--json", "Test")
        if job.returncode != 1 or b"missing meta credentials" not in job.stderr.lower() or job.stdout:
            raise RuntimeError("Unexpected unauthenticated execution")
    print("Pinned binary, signed-out account and denied first task verified.")
    if args.device_challenge:
        print("Native browser challenge observed and cancelled without approval.")


if __name__ == "__main__":
    main()
