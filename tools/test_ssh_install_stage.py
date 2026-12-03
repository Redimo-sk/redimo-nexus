#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
"""Validate the remote release boundary and fixed handoff in an isolated Ubuntu namespace."""
import hashlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

CODE=Path(__file__).resolve().parents[1]/"foundation"
sys.path.insert(0,str(CODE))
from ssh_install_stage import install, verified_unpack


def package(wrong=False, extra=False, options=()):
    files={
        "setup-ubuntu.sh": b"""set -eu
test "$(id -u)" = 0 && test "$1" = --owner && test "$2" = nobody
cd "$(dirname "$0")"
sha256sum --strict -c SHA256SUMS >/dev/null
pin=$(sha256sum SHA256SUMS)
target=/opt/redimo-nexus/releases/${pin%% *}
mkdir -p "$target"
cp -- ./* "$target/"
ln -s "$target" /opt/redimo-nexus/current
""",
        "lan_tls_setup.py":b"import sys\nassert sys.argv[1:]==['status']\nprint('https://192.0.2.1:8443/#sha256='+'0'*64)\n",
        "ssh_install_stage.py":(CODE/"ssh_install_stage.py").read_bytes(),
    }
    files["setup-ubuntu.sh"] += ('shift 2\ntest "$*" = "' + " ".join(options) + '"\n').encode()
    manifest="".join(hashlib.sha256(body).hexdigest()+"  "+name+"\n" for name,body in files.items()).encode()
    files["SHA256SUMS"]=manifest
    if wrong:files["setup-ubuntu.sh"]+=b"\n"
    if extra:files["../invalid"]=b""
    archive=io.BytesIO()
    with zipfile.ZipFile(archive,"w") as store:
        for name,value in files.items():store.writestr(name,value)
    return archive.getvalue()


def inside():
    assert os.geteuid()==0
    assert os.stat('/proc/self/ns/mnt').st_ino!=os.stat('/proc/1/ns/mnt').st_ino
    subprocess.run(["mount","--make-rprivate","/"],check=True)
    subprocess.run(["mount","-t","tmpfs","none","/opt"],check=True)
    with tempfile.TemporaryDirectory() as work:
        for data,expected in [(package(), "0"*64),(package(wrong=True), None),(package(extra=True),None)]:
            try:verified_unpack(io.BytesIO(data),expected or hashlib.sha256(data).hexdigest(),Path(work))
            except ValueError:pass
            else:raise AssertionError("invalid input accepted")
    stage=Path(subprocess.check_output(["mktemp","-d","/tmp/redimo-nexus-ssh.XXXXXXXXXX"],text=True).strip())
    try:
        raw=package()
        (stage/"bundle.zip").write_bytes(raw)
        profile=install(str(stage),hashlib.sha256(raw).hexdigest(),"nobody")
        assert profile=="https://192.0.2.1:8443/#sha256="+"0"*64
        for options in [("--without-claude",), ("--with-terminal",), ("--without-claude", "--with-terminal")]:
            Path("/opt/redimo-nexus/current").unlink()
            raw=package(options=options)
            (stage/"bundle.zip").write_bytes(raw)
            digest=hashlib.sha256(raw).hexdigest()
            assert install(str(stage),digest,"nobody",*options)==profile
        for invalid in [("--unrecognized",), ("--with-terminal","--with-terminal"), ("--with-terminal","--without-claude")]:
            try:
                install(str(stage),digest,"nobody",*invalid)
            except ValueError as exc:
                assert str(exc)=="invalid component option"
            else:
                raise AssertionError("unapproved setup option accepted")
        print("PASS default and explicit component omission; isolated Linux: invalid ZIP SHA, member SHA and extra paths refused; valid ZIP, explicit owner, ordinary setup invocation, current-release and status handoff")
    finally:
        (stage/"bundle.zip").unlink();stage.rmdir()


if __name__=="__main__":
    if len(sys.argv)==3 and sys.argv[1]=="--fixture":
        Path(sys.argv[2]).write_bytes(package())
    elif sys.argv[1:]==["--inside"]:
        inside()
    else:
        subprocess.run(["unshare","--mount","--net","--fork",sys.executable,"-B",__file__,"--inside"],check=True)
