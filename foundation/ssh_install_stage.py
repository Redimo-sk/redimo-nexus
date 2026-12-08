#!/usr/bin/python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Validated transfer for the Windows SSH installer. Inputs are never shell programs."""
import json
import time
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import zipfile


LIMIT = 64 * 1024 * 1024
MEMBER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,150}")
RECORD = re.compile(r"([0-9a-f]{64})  ([A-Za-z0-9][A-Za-z0-9._-]{0,150})")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verified_unpack(source, expected, target):
    require(hashlib.file_digest(source, "sha256").hexdigest() == expected, "ZIP checksum mismatch")
    with zipfile.ZipFile(source) as bundle:
        infos = bundle.infolist()
        names = {i.filename for i in infos}
        require(0 < len(infos) <= 512 and len(infos) == len(names)
                and {"setup-ubuntu.sh", "SHA256SUMS", "lan_tls_setup.py"} <= names, "incomplete ZIP")
        require(sum(i.file_size for i in infos) <= LIMIT, "expanded ZIP exceeds limit")
        for i in infos:
            require(MEMBER.fullmatch(i.orig_filename) and i.orig_filename == i.filename and not i.flag_bits & 1
                    and stat.S_IFMT(i.external_attr >> 16) in (0, stat.S_IFREG)
                    and i.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED), "invalid ZIP member")
        manifest = bundle.read("SHA256SUMS")
        hashes = {}
        for line in manifest.decode("ascii").splitlines():
            match = RECORD.fullmatch(line)
            require(match and match[2] not in hashes, "invalid manifest")
            hashes[match[2]] = match[1]
        require(names == set(hashes) | {"SHA256SUMS"} and "SHA256SUMS" not in hashes, "manifest inventory mismatch")
        for filename, digest in hashes.items():
            body = bundle.read(filename)
            require(hashlib.sha256(body).hexdigest() == digest, "manifest member mismatch")
            (target / filename).write_bytes(body)
        (target / "SHA256SUMS").write_bytes(manifest)
    return hashlib.sha256(manifest).hexdigest()


def verify_partial_setup(path, revision, started):
    # Preserve the browser handoff only after this setup published its own receipt.
    # An unrelated exit 4 or an old successful run must remain a hard failure.
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and not info.st_uid and not info.st_mode & 0o022 and
            info.st_ctime_ns >= started and 0 < info.st_size <= 32768, "invalid partial setup receipt")
    receipt = json.loads(path.read_bytes())
    summary = receipt.get("coverage", {})
    require(receipt.get("release") == revision and summary.get("outcome") == "incomplete" and
            summary.get("total") == 13 and isinstance(summary.get("incomplete"),list) and
            bool(summary["incomplete"]), "partial setup was not confirmed")


def install(upload, expected, owner, *options):
    require(options in ((), ('--without-claude',), ('--with-terminal',), ('--without-claude', '--with-terminal')), "invalid component option")
    import pwd
    require(os.geteuid() == 0, "root or passwordless sudo required")
    require(re.fullmatch(r"/tmp/redimo-nexus-ssh\.[A-Za-z0-9]{10}", upload)
            and re.fullmatch(r"[a-f0-9]{64}", expected)
            and re.fullmatch(r"[a-z_][a-z0-9_-]{0,30}", owner)
            and pwd.getpwnam(owner).pw_uid != 0, "invalid owner or staging")
    uploader = int(os.environ.get("SUDO_UID", "0"))
    os.umask(0o077)
    directory = os.open(upload, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(directory)
        require(info.st_uid == uploader and stat.S_IMODE(info.st_mode) == 0o700, "untrusted upload directory")
        fd = os.open("bundle.zip", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as source, tempfile.TemporaryDirectory(prefix="redimo-nexus-stage.", dir="/var/tmp") as tmp:
            info = os.fstat(source.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_uid == uploader and info.st_nlink == 1
                    and 0 < info.st_size <= LIMIT, "invalid upload")
            base = Path(tmp)
            # Copy into the elevated process's own private directory before hashing and use.
            with (base / "input.zip").open("xb+") as frozen:
                while block := source.read(1024 * 1024):
                    require(frozen.tell() + len(block) <= LIMIT, "ZIP exceeds limit")
                    frozen.write(block)
                frozen.seek(0)
                tree = base / "release"
                tree.mkdir(mode=0o700)
                revision = verified_unpack(frozen, expected, tree)
            started = time.time_ns()
            setup = subprocess.run(["/usr/bin/bash", str(tree / "setup-ubuntu.sh"), "--owner", owner, *options],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
            if setup.returncode == 4:
                verify_partial_setup(Path("/etc/redimo-nexus/provider-preparation.json"), revision, started)
                print("Nexus portal installed. Provider preparation is incomplete (4).", file=sys.stderr)
            else:
                setup.check_returncode()
            active = Path("/opt/redimo-nexus/current")
            require(active.is_symlink() and active.resolve(strict=True) == Path("/opt/redimo-nexus/releases") / revision,
                    "installed revision mismatch")
            for name in ("SHA256SUMS", "lan_tls_setup.py"):
                require((active / name).read_bytes() == (tree / name).read_bytes(), "installed status tool mismatch")
            lines = subprocess.check_output(["/usr/bin/python3", "-B", str(active / "lan_tls_setup.py"), "status"],
                                            stdin=subprocess.DEVNULL, timeout=20, text=True).splitlines()
            profiles = [line for line in lines if line.startswith("https://")]
            require(len(profiles) == 1, "verified browser address unavailable")
            return profiles[0]
    finally:
        os.close(directory)


if __name__ == "__main__":
    try:
        if len(sys.argv) not in (4, 5, 6):
            raise ValueError("invalid invocation")
        print(install(*sys.argv[1:]))
    except (OSError, KeyError, ValueError, UnicodeError, zipfile.BadZipFile, subprocess.SubprocessError) as err:
        print("Nexus: "+(str(err) if isinstance(err, ValueError) else type(err).__name__), file=sys.stderr)
        sys.exit(1)
