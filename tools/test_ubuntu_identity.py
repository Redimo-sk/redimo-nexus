#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Exercise SSH public identity against an isolated OpenSSH host. Do not authenticate."""
import argparse
import contextlib
import io
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

foundation = Path(__file__).resolve().parents[1] / "foundation"
sys.path.insert(0, str(foundation))
import ubuntu_identity as identity


def verify(sshd):
    with tempfile.TemporaryDirectory(dir="/dev/shm") as temp:
        folder = Path(temp)
        for name in ("server", "other"):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", folder/name], check=True)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        host = subprocess.Popen([sshd, "-D", "-e", "-f", "/dev/null", "-p", str(port),
                                 "-h", folder/"server", "-o", "ListenAddress=127.0.0.1",
                                 "-o", "AuthenticationMethods=publickey", "-o", "AllowUsers=nobody"],
                                stderr=subprocess.DEVNULL)
        try:
            for _ in range(25):
                if host.poll() is not None:
                    raise RuntimeError("The isolated sshd requires its Ubuntu privsep user and /run/sshd")
                try:
                    actual = identity.public_fingerprint("127.0.0.1", port, folder/"server.pub")
                    break
                except subprocess.CalledProcessError:
                    time.sleep(.1)
            else:
                raise RuntimeError("Test SSH service did not start")
            expected = subprocess.check_output(["ssh-keygen", "-lf", folder/"server.pub"]).split()[1].decode()
            assert actual == expected
            try:
                identity.public_fingerprint("127.0.0.1", port, folder/"other.pub")
            except ValueError:
                pass
            else:
                raise AssertionError("Mismatching host accepted")
        finally:
            host.terminate()
            host.wait(5)
    buf = io.StringIO()
    with (contextlib.redirect_stdout(buf),
          patch.object(identity, "local_address", return_value="192.0.2.1"),
          patch.object(identity, "public_fingerprint", side_effect=FileNotFoundError)):
        identity.show()
    assert "SHA256:" not in buf.getvalue() and "SSH" in buf.getvalue()
    for flag in ([], ["--identita-servera"]):
        result = subprocess.run(["bash", foundation/"instalovat.sh", *flag], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5)
        assert result.returncode == 2
    print("PASS matching real SSH host fingerprint, wrong and unavailable host, noninteractive install/info denied")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sshd", default="/usr/sbin/sshd")
    verify(parser.parse_args().sshd)
