# SPDX-License-Identifier: AGPL-3.0-only
"""Verify the actual public installer. The review inventory lives outside the ZIP."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import stat
import sys
import zipfile

from check_public import check_binary, check_text, load_deny, load_exact
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
from distribution_archive import distribution_bytes

INVENTORY = Path(__file__).with_name("public-foundation-files.txt")
NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*")
SHA = re.compile(r"[0-9a-f]{64}")
LIMIT = 32 * 1024 * 1024


def public_inventory(contents):
    allowed = {}
    for line in contents.splitlines():
        if not line or line.startswith("#"):
            continue
        fields = line.split()
        name = fields[0]
        if (len(fields) not in (1, 2) or not NAME.fullmatch(name) or name in allowed
                or (len(fields) == 2 and not SHA.fullmatch(fields[1]))):
            raise ValueError("Invalid public file inventory")
        allowed[name] = fields[1] if len(fields) == 2 else None
    return allowed


def archive_exact(exact):
    """Exact exceptions of the tree ({(path, line, rule): sha256}) under the flat names of the public ZIP."""
    return {(path[len("foundation/"):], no, rule): sha for (path, no, rule), sha in exact.items()
            if path.startswith("foundation/")}


def verify_archive(source, deny=(), inventory=INVENTORY, allow=None, exact=None):
    """allow: reviewed lines of tools/check-public-allow.txt ({sha256: path}); None reads the file next to this one.
    exact: its exact exceptions under ZIP names ({(name, line, rule): sha256}); None reads the same file."""
    if exact is None:
        exact = archive_exact(load_exact())
    if isinstance(inventory, Path):
        inventory = inventory.read_text(encoding="ascii")
    allowed = public_inventory(inventory)
    findings = []
    actual = {}
    binary_count = 0
    if isinstance(source, Path):
        with source.open("rb") as stream:
            return verify_archive(stream, deny, inventory, allow, exact)
    source.seek(0)
    original = source.read(LIMIT + 1)
    if len(original) > LIMIT:
        raise ValueError("Oversized public ZIP")
    files = {}
    with zipfile.ZipFile(io.BytesIO(original)) as archive:
        entries = archive.infolist()
        if (archive.comment or len(entries) > len(allowed)
                or sum(entry.file_size for entry in entries) > LIMIT):
            raise ValueError("Unexpected ZIP inventory, size or comment")
        manifest = b""
        for entry in entries:
            name = entry.filename
            if (name not in allowed or name in actual or entry.comment or entry.extra
                    or entry.flag_bits & 1 or not stat.S_ISREG(entry.external_attr >> 16)):
                raise ValueError("Unexpected or duplicate entry or metadata in the public ZIP")
            data = archive.read(entry)
            files[name] = data
            actual[name] = hashlib.sha256(data).hexdigest()
            if name.lower().endswith(".exe") or data.startswith(b"MZ"):
                if name != "NexusSshAskpass.exe" or not data.startswith(b"MZ") or not allowed[name]:
                    raise ValueError("Unexpected executable in public distribution: " + name)
            if allowed[name] and actual[name] != allowed[name]:
                raise ValueError("Changed reviewed source or media asset: " + name)
            if allowed[name] and name != "NexusSshAskpass.cpp":
                binary_count += 1
                if not data.startswith(b"MZ"):
                    check_binary(name, data, deny, findings)
            else:
                if b"\0" in data:
                    raise ValueError("Binary data in a public text entry: " + name)
                check_text(name, data.decode("utf-8-sig"), deny, findings, allow=allow, exact=exact,
                           file_sha=actual[name])
            if name == "SHA256SUMS":
                manifest = data
    if set(files) != set(allowed):
        raise ValueError("Missing files required by this release inventory")
    if "NexusSshAskpass.exe" in files:
        if (not allowed.get("NexusSshAskpass.cpp") or "NexusSshAskpass.cpp" not in files or
                actual["NexusSshAskpass.exe"].encode("ascii") not in files.get("NexusSshPasswordPrompt.ps1", b"")):
            raise ValueError("Windows SSH dialog lacks matching reviewed source or launcher pin")
    if original != distribution_bytes(files):
        raise ValueError("ZIP differs from the reproducible public format")
    expected = {}
    for line in manifest.decode("ascii").splitlines():
        digest, name = line.split("  ", 1)
        if not SHA.fullmatch(digest) or name in expected:
            raise ValueError("Invalid public ZIP checksums")
        expected[name] = digest
    if "SHA256SUMS" not in actual:
        raise ValueError("Missing public ZIP checksums")
    del actual["SHA256SUMS"]
    if expected != actual:
        raise ValueError("Public ZIP checksums do not match its contents")
    if findings:
        first = findings[0]
        raise ValueError(f"{len(findings)} privacy findings; first at {first['file']}:{first['line']} ({first['rule']})")
    return {"entries": len(entries), "text_scanned": len(entries) - binary_count,
            "media_hashes_verified": binary_count}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--deny-file", type=Path, action="append", default=[])
    args = parser.parse_args()
    try:
        print(json.dumps(verify_archive(args.archive, load_deny(args.deny_file))))
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
