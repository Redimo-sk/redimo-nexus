# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Materialize an approved Studio pin into a new build directory. Never modify a running installation."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler
from studio_library import MANIFEST, verify_studio_library

MAX_FILE = 8 * 1024 * 1024

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None

def read_package(lock_path, registry, installed):
    lock = lock_path.read_bytes()
    pin = hashlib.sha256(lock).hexdigest()
    files = json.loads(lock)["files"]
    local = {MANIFEST:lock}
    if not registry:
        local.update({name:(installed/name).read_bytes() for name in safe_names(files)})
        verify_studio_library(local)
        return local, "bundled"
    parts = urlsplit(registry)
    remote = parts.scheme == "https"
    if remote and (parts.username or parts.password or parts.query or parts.fragment or not parts.hostname):
        raise ValueError("Invalid registry URL")
    if not remote and "://" in registry:
        raise ValueError("Registry must use HTTPS or a mounted export")
    opener = build_opener(NoRedirect)
    def read(name):
        if remote:
            with opener.open(registry.rstrip("/") + "/" + pin + "/" + name, timeout=6) as response:
                data = response.read(MAX_FILE+1)
        else:
            with (Path(registry)/pin/name).open("rb") as source:
                data = source.read(MAX_FILE+1)
        if len(data)>MAX_FILE: raise ValueError("Oversized asset")
        return data
    try:
        if read("manifest.json") != lock: raise ValueError("Registry manifest differs from approved pin")
        local.update({name:read(name) for name in safe_names(files)})
    except (OSError,URLError):
        return read_package(lock_path, None, installed)
    verify_studio_library(local)
    return local, "registry"

def safe_names(files):
    import re
    if not isinstance(files,dict) or not 1<=len(files)<=256:
        raise ValueError("Invalid file list")
    for name in files:
        if not re.fullmatch(r"[a-zA-Z0-9_-]+\.(?:js|css|webp|svg|woff2)",name):
            raise ValueError("Invalid Studio asset name")
    return files.keys()

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approved-lock",type=Path,required=True)
    parser.add_argument("--bundled",type=Path,required=True)
    parser.add_argument("--registry")
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    files,source=read_package(args.approved_lock,args.registry,args.bundled)
    if args.output.exists(): raise FileExistsError(args.output)
    tmp=Path(tempfile.mkdtemp(dir=args.output.parent))
    try:
        for name,data in files.items():(tmp/name).write_bytes(data)
        tmp.rename(args.output)
    finally:
        if tmp.exists():shutil.rmtree(tmp)
    print(source, *verify_studio_library(files))

if __name__=="__main__":main()
