#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Ubuntu integration. Pass the pinned release archive for positive installation coverage."""
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = Path(__file__).resolve().parents[1] / "foundation"
DEST = Path("/opt/redimo-nexus/providers/codex-0.173.0")
ARTIFACT_SIZE = 119950327


def run(*cmd, **opts):
    return subprocess.run(cmd, check=True, **opts)


class Vendor(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        state = self.server.state
        self.server.hits += 1
        if self.headers["Host"] == "github.com" and state in ("ok", "redirect", "other", "loop"):
            self.send_response(302)
            next_url = {"ok":"https://release-assets.githubusercontent.com/package","redirect":"http://github.com/x",
                        "other":"https://unrelated.invalid/x", "loop":"https://github.com/x"}[state]
            self.send_header("Location", next_url)
            self.end_headers()
        elif state in ("ok", "digest", "short", "large", "overflow"):
            self.send_response(200)
            if state != "overflow":
                self.send_header("Content-Length", str(ARTIFACT_SIZE + (state == "large")))
            self.end_headers()
            try:
                if state == "ok":
                    with self.server.archive.open("rb") as stream:
                        shutil.copyfileobj(stream, self.wfile)
                elif state in ("digest","overflow"):
                    remaining = ARTIFACT_SIZE + (state == "overflow")
                    zeros = bytes(1024 * 1024)
                    while remaining:
                        n = min(len(zeros), remaining)
                        self.wfile.write(zeros[:n])
                        remaining -= n
                else:
                    self.wfile.write(b"x")
            except (OSError, ssl.SSLError):
                pass
        elif state == "timeout":
            # Stay connected until the real downloader's read timeout.
            self.server.release.wait(24)
        else:
            self.send_response(int(state))
            self.end_headers()


def main():
    if not sys.argv[1:] or sys.argv[1] != "--private":
        if os.getuid() != 0:
            raise SystemExit("Run on disposable Ubuntu as root (mount/network namespaces).")
        argv = [str(Path(arg).resolve(strict=True)) for arg in sys.argv[1:]]
        assert len(argv) <= 1
        os.execvp("unshare", ["unshare","--mount","--net","--fork","--propagation","private",
                              sys.executable,"-B",str(Path(__file__).resolve()),"--private",*argv])
    assert {name for _,name in socket.if_nameindex()} == {"lo"}
    run("ip","link","set","lo","up")
    run("mount","-t","tmpfs","-o","mode=755,size=550m","tmpfs","/opt")
    with tempfile.TemporaryDirectory(dir="/dev/shm") as tmp:
        work = Path(tmp)
        hosts = work/"hosts"
        hosts.write_text("127.0.0.1 localhost github.com release-assets.githubusercontent.com unrelated.invalid\n")
        run("mount","--bind",hosts,"/etc/hosts")
        cert, key = work/"ca.pem",work/"test.key"
        run("openssl","req","-newkey","rsa:2048","-nodes","-x509","-days","1","-subj","/CN=github.com",
            "-addext","subjectAltName=DNS:github.com,DNS:release-assets.githubusercontent.com",
            "-keyout",key,"-out",cert,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        env = dict(PATH="/usr/bin:/bin", HOME=tmp, LANG="C.UTF-8", SSL_CERT_FILE=str(cert))
        setup = (BASE/"setup-ubuntu.sh").read_text()
        steps = [line for line in setup.splitlines() if 'bash "$target/install-codex.sh"' in line]
        assert len(steps) == 1
        server = ThreadingHTTPServer(("127.0.0.1",443),Vendor)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert,key)
        server.socket = context.wrap_socket(server.socket,server_side=True)
        server.release = threading.Event()
        server.archive = Path(sys.argv[2]) if len(sys.argv)==3 else None
        server.hits = 0
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        def step(expected, startup=True, trust=True):
            flags = dict(env)
            if not trust:del flags["SSL_CERT_FILE"]
            if startup:
                cmd = ["bash","-eu","-c",'target=$1\n'+steps[0]+'\nprintf "CORE_CONTINUED\\n"',"_",str(BASE)]
            else:
                cmd = ["bash",str(BASE/"install-codex.sh")]
            proc = subprocess.run(cmd,env=flags,capture_output=True,timeout=140)
            assert proc.returncode == expected,(server.state,expected,proc.returncode,proc.stderr[-180:])
            assert (b"CORE_CONTINUED" in proc.stdout) == (expected == 0 and startup)
            assert not list(DEST.parent.glob(".codex.*"))
        try:
            for status in ("408","429","500","503"):
                server.state=status
                step(0)
                step(75,False)
                assert not DEST.exists()
            for state in ("401","403","404","redirect","other","loop","short","large","overflow","digest"):
                server.state=state
                step(1)
                assert not DEST.exists()
            server.state="503"
            step(1,trust=False)
            server.state="timeout"
            step(0)
            server.release.set()
            # Unsafe or corrupted existing target stops installation before any network request.
            hits=server.hits
            DEST.symlink_to(work/"missing")
            step(1)
            DEST.unlink()
            os.mkfifo(DEST)
            step(1)
            DEST.unlink()
            DEST.write_bytes(b"damaged")
            DEST.chmod(0o755)
            step(1)
            DEST.chmod(0o777)
            step(1)
            DEST.unlink()
            assert server.hits == hits
            if server.archive:
                assert server.archive.stat().st_size==ARTIFACT_SIZE
                server.state="ok"
                step(0)
                assert DEST.is_file()
                hits=server.hits
                step(0,False)
                assert hits==server.hits
                DEST.unlink()
        finally:
            server.release.set()
            server.shutdown()
            worker.join()
            server.server_close()
        # A listener that cannot negotiate TLS is a hard failure even during startup.
        with socket.socket() as plain:
            plain.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            plain.bind(("127.0.0.1",443))
            plain.listen(1)
            def invalid_tls():
                conn,_ = plain.accept()
                with conn:
                    conn.recv(2048)
                    conn.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
            responder = threading.Thread(target=invalid_tls)
            responder.start()
            step(1)
            responder.join(timeout=3)
            assert not responder.is_alive()
        server.state="refused"
        step(0)
        step(75,False)
        print("PASS: core continuation vs explicit retry, HTTPS trust and redirects, finite sizes, bad hash,"
              " local target checks, response and connection failures."
              + (" Verified artifact installed and reused." if server.archive else ""))

if __name__=="__main__":
    main()
