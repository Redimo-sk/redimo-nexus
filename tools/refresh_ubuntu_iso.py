#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
"""Rebuild the offline server-ISO list on Ubuntu from SHA256SUMS and its detached signature."""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

FINGERPRINT = "843938DF228D22F7B3742BC0D94AA3F0EFE21092"
KEYRING = "/usr/share/keyrings/ubuntu-archive-keyring.gpg"
SOURCE = "https://releases.ubuntu.com/24.04/SHA256SUMS"
IMAGE = re.compile(r"ubuntu-24[.]04(?:[.][0-9]+)*-live-server-amd64[.]iso")
OUTPUT = Path(__file__).resolve().parents[1] / "foundation" / "ubuntu-server-iso.json"


def catalogue(checksums, signature):
    with tempfile.TemporaryDirectory() as private:
        sig = Path(private) / "SHA256SUMS.gpg"
        sig.write_bytes(signature)
        verified = subprocess.run(["/usr/bin/gpgv","--homedir",private,"--keyring",KEYRING,
                                   "--status-fd","1",str(sig),"-"],input=checksums,
                                  capture_output=True,timeout=20,check=True)
    records = [line.split() for line in verified.stdout.decode("ascii").splitlines()]
    signers = [fields[2] for fields in records if fields[:2] == ["[GNUPG:]","VALIDSIG"]]
    if signers != [FINGERPRINT]:
        raise ValueError("Unexpected Ubuntu ISO signer")
    images = {}
    for line in checksums.decode("ascii").splitlines():
        match = re.fullmatch(r"([a-f0-9]{64}) [ *](.+)",line)
        if not match:
            raise ValueError("Malformed signed checksum list")
        digest, name = match.groups()
        if IMAGE.fullmatch(name):
            if name in images:
                raise ValueError("Duplicate Ubuntu ISO name")
            images[name] = digest
    if not images:
        raise ValueError("No matching Ubuntu server images")
    return {"source": SOURCE, "signer": FINGERPRINT, "images": dict(sorted(images.items()))}


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Usage: refresh_ubuntu_iso.py SHA256SUMS SHA256SUMS.gpg")
    data=catalogue(*(Path(arg).read_bytes() for arg in sys.argv[1:]))
    OUTPUT.write_bytes((json.dumps(data,indent=2)+"\n").encode("ascii"))
