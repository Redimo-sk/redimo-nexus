# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Prepare metadata for a release signer and verify its response before publication."""
import argparse
import base64
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from update_checker import feed_endpoint, object_fields, version as parse_version, verify
from zipfile import BadZipFile, ZipFile

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


def release(archive):
    with ZipFile(archive) as package:
        members = package.namelist()
        sums = package.read("SHA256SUMS")
        hashes = {}
        for line in sums.decode("ascii").splitlines():
            match = re.fullmatch(r"([0-9a-f]{64})  ([A-Za-z0-9_-][A-Za-z0-9._-]*)", line)
            if not match or match[2] in hashes or match[2] == "SHA256SUMS":
                raise ValueError("Invalid release inventory")
            hashes[match[2]] = match[1]
        if len(set(members)) != len(members) or set(members) != set(hashes) | {"SHA256SUMS"}:
            raise ValueError("Archive differs from the release inventory")
        for name, digest in hashes.items():
            if hashlib.sha256(package.read(name)).hexdigest() != digest:
                raise ValueError(f"Checksum mismatch: {name}")
        version = package.read("VERSION").decode("ascii").strip()
        if parse_version(version) == (0, 0, 0):
            raise ValueError("A published release requires an assigned version")
        config = object_fields(package.read("updates.json"), ("feed_url",))
        feed_endpoint(config["feed_url"])
        public_key = package.read("publisher-ed25519.pem")
        key = serialization.load_pem_public_key(public_key)
        if not isinstance(key, Ed25519PublicKey):
            raise ValueError("The installer must pin the publisher Ed25519 key")
        return {"product": "redimo-nexus", "channel": "stable", "version": version,
                "manifest_sha256": hashlib.sha256(sums).hexdigest()}, public_key


def timestamp(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def encode(document):
    return (json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode("ascii")


def publish(args):
    record, public_key = release(args.archive)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    if args.command == "prepare":
        result = encode({**record, "issued_at": timestamp(now), "expires_at": timestamp(now + timedelta(days=args.days))})
    else:
        raw = args.payload.read_bytes()
        signed = json.loads(raw)
        issued = datetime.strptime(signed["issued_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        expiry = datetime.strptime(signed["expires_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        expected = encode({**record, "issued_at": timestamp(issued), "expires_at": timestamp(expiry)})
        if raw != expected or not issued <= now < expiry or expiry - issued > timedelta(days=30):
            raise ValueError("Signed release must match this installer and validity window")
        signature = args.signature.read_bytes()
        result = encode({"payload": base64.b64encode(raw).decode("ascii"),
                         "signature": base64.b64encode(signature).decode("ascii")})
        verify(result, public_key, now)
    with args.output.open("xb") as target:
        target.write(result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare", "envelope"):
        command = commands.add_parser(name)
        command.add_argument("archive", type=Path)
        command.add_argument("output", type=Path)
        if name == "prepare":
            command.add_argument("--days", type=int, choices=range(1, 31), default=14)
        else:
            command.add_argument("--payload", type=Path, required=True)
            command.add_argument("--signature", type=Path, required=True,
                                 help="64-byte raw Ed25519 signature from the publisher's signer")
    try:
        publish(parser.parse_args())
    except (OSError, KeyError, ValueError, TypeError, BadZipFile) as error:
        parser.exit(1, f"Could not prepare release: {error}\n")
