# SPDX-License-Identifier: AGPL-3.0-only
"""Root-only, destructive to its disposable Ubuntu test guest. No credentials or external service.

Use an EMPTY Ubuntu systemd guest named nexus-repository-installer-qa, with git, python3-pymysql
and python3-cryptography installed. Usage: python3 -IB TEST OLD.zip NEW.zip VERIFIED.json
The test leaves its synthetic installation in that guest for inspection. Discard or revert the guest afterwards.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import zipfile

B = Path("/opt/redimo-nexus")
C = Path("/etc/redimo-nexus")
U = Path("/etc/systemd/system")
SOCKET = "redimo-nexus-github.socket"
S = Path("/run/redimo-nexus-github.sock")
D = Path("/var/lib/redimo-nexus-repositories")
NAMES = {"redimo-nexus.service":"redimo-nexus.service", SOCKET:SOCKET,
         "redimo-nexus-github-worker.service":"redimo-nexus-github@.service"}
evidence = []


def call(*args, ok=True, data=None):
    p = subprocess.run(list(map(str,args)), input=data, capture_output=True, timeout=100)
    if ok and p.returncode:
        raise RuntimeError(f"{args[0]} returned {p.returncode}: {p.stderr.decode(errors='replace')[-400:]}")
    return p


def emit(name, **facts):
    evidence.append(name)
    print(json.dumps({"check":name, **facts}, sort_keys=True), flush=True)


def verify(p, result):
    if not p:
        raise AssertionError(result)


def manifest_stage(archive):
    with zipfile.ZipFile(archive) as z:
        raw = z.read("SHA256SUMS")
        sums = {n:s for s,n in (ln.split("  ",1) for ln in raw.decode().splitlines())}
        verify(set(z.namelist()) == set(sums)|{"SHA256SUMS"} and len(z.namelist())==len(sums)+1, "archive inventory")
        destination = B/"releases"/hashlib.sha256(raw).hexdigest()
        destination.mkdir()
        for n in z.namelist():
            verify(Path(n).name==n and n not in (".",".."), "non-flat archive")
            data=z.read(n)
            verify(n=="SHA256SUMS" or hashlib.sha256(data).hexdigest()==sums[n], "manifest mismatch")
            (destination/n).write_bytes(data)
    return destination


def run(old_zip,new_zip,proof):
    verify(os.geteuid()==0 and Path("/proc/1/comm").read_text().strip()=="systemd"
           and socket.gethostname()=="nexus-repository-installer-qa","requires its own named, disposable systemd guest")
    verify(all(not os.path.lexists(p) for p in (B,C,S,D,*[U/n for n in NAMES.values()])), "pre-existing installation")
    for who in ("nxv-github","nexus-console"):
        verify(call("getent","passwd",who,ok=False).returncode,"pre-existing user")
    call("python3","-I","-c","import cryptography, pymysql")
    os.umask(0o022)
    (B/"releases").mkdir(parents=True)
    C.mkdir()
    call("groupadd","--system","nexus-owners")
    call("useradd","--system","--no-create-home","--home-dir","/nonexistent","--shell","/usr/sbin/nologin",
         "--gid","nexus-owners","nexus-console")
    drop=Path("/run/systemd/system/redimo-nexus.service.d")
    drop.mkdir()
    (drop/"qa-network.conf").write_text("[Service]\nPrivateNetwork=yes\n")
    old=manifest_stage(old_zip); new=manifest_stage(new_zip)
    verify(json.loads(proof.read_bytes())["manifest"]==new.name,"test proof does not match the candidate")
    current=B/"current"
    def point(release):
        nextlink=B/"qa-current"
        nextlink.symlink_to(release)
        os.replace(nextlink,current)
    def helper(*args,ok=True): return call("bash",new/"install-project-repository.sh",*args,ok=ok)
    def status(verb): return call("systemctl",verb,"--quiet",SOCKET,ok=False).returncode==0
    def clean_snapshot():
        return ({name: (p.read_bytes() if p.is_file() else "missing") for name in NAMES.values() for p in [U/name]},
                sorted(p.name for p in C.iterdir()), call("getent","passwd","nxv-github",ok=False).stdout,
                call("getent","group","nxv-github",ok=False).stdout, status("is-active"),status("is-enabled"),current.resolve())
    def rejected(name,*args):
        before=clean_snapshot()
        verify(helper(*args,ok=False).returncode!=0 and clean_snapshot()==before,name)
        emit(name, unchanged=True)
    def response(name):
        uid=int(call("id","-u","nexus-console").stdout)
        verify(status("is-active") and status("is-enabled") and S.is_socket() and
               S.stat().st_uid==uid and stat.S_IMODE(S.stat().st_mode)==0o600,"socket activation/mode")
        call("systemctl","start","redimo-nexus.service")
        src=None
        probe="import urllib.request,hashlib; r=urllib.request.urlopen('http://127.0.0.1:18745/source', timeout=2); print(hashlib.sha256(r.read()).hexdigest())"
        for _ in range(25):
            pid=call("systemctl","show","--property=MainPID","--value","redimo-nexus.service").stdout.strip()
            got=call("nsenter","--target",pid.decode(),"--net","python3","-I","-c",probe,ok=False)
            if got.returncode==0: src=got.stdout.decode().strip(); break
            time.sleep(.25)
        verify(src==hashlib.sha256(new_zip.read_bytes()).hexdigest(),"portal did not return exact release bytes")
        verify(D.stat().st_uid==uid and stat.S_IMODE(D.stat().st_mode)==0o700,"state directory permissions")
        client="""import socket,sys; s=socket.socket(socket.AF_UNIX); s.settimeout(8); s.connect('/run/redimo-nexus-github.sock')
s.sendall(sys.stdin.buffer.readline()); s.shutdown(socket.SHUT_WR); print(s.makefile().readline().strip())"""
        request=b'{"project":1,"repository":"example/example","action":"inspect","arguments":{}}\n'
        got=call("runuser","-u","nexus-console","--","python3","-I","-c",client,data=request)
        verify(json.loads(got.stdout)=={"ok": True,"result":None},"worker response")
        denied=call("runuser","-u","nobody","--","python3","-I","-c",client,data=request,ok=False)
        verify(denied.returncode and b"Permission denied" in denied.stderr,"other user connected")
        emit(name, socket="0600", state="0700", unrelated_uid="EACCES", source_sha256=src, worker="no configured policy")
    point(old)
    shutil.copyfile(old/"redimo-nexus.service",U/"redimo-nexus.service")
    (U/SOCKET).write_text("# local customization\n")
    rejected("customized_later_unit","--prepare",proof)
    (U/SOCKET).unlink()
    rejected("extra_argument","--prepare",proof,"extra")
    rejected("premature_activation","--activate",proof)
    with tempfile.TemporaryDirectory() as td:
        bad=Path(td)/"proof.json"
        bad.write_text(json.dumps({"commit":"1"*40,"manifest":"0"*64}))
        rejected("wrong_provenance","--prepare",bad)
    record_dir=C/"release-sources"
    record_dir.mkdir()
    existing=record_dir/(new.name+".json")
    existing.write_text("preexisting local content\n")
    rejected("conflicting_installed_provenance","--prepare",proof)
    verify(existing.read_text()=="preexisting local content\n","overwrote installed provenance")
    existing.unlink(); record_dir.rmdir()
    call("groupadd","--system","nxv-github")
    rejected("conflicting_worker_group","--prepare",proof)
    call("groupdel","nxv-github")
    tmp=new/"unexpected.py"
    tmp.write_text("# extra file\n")
    rejected("unexpected_release_file","--prepare",proof)
    tmp.unlink()
    # A previous installation invoking the helper with a proof and no flags also prepares only.
    helper(proof); helper("--prepare",proof)
    verify(current.resolve()==old and not status("is-active") and not status("is-enabled") and not S.exists(),
           "preparation activated a missing worker")
    for source,dest in NAMES.items(): verify((U/dest).read_bytes()==(new/source).read_bytes(),"prepared unit mismatch")
    script="""import sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);import nexus_upgrade as u
a,b=[u.parse_sums((Path(v)/'SHA256SUMS').read_bytes()) for v in sys.argv[2:4]]
print(u.system_refusal('/',a,b,True) or 'pass')"""
    gate=call("python3","-IB","-c",script,new,old,new).stdout.strip()
    verify(gate==b"pass","staged runner did not accept system files")
    emit("prepared", current=old.name, candidate=new.name, socket_active=False, candidate_system_file_gate="pass")
    rejected("activation_while_old_current","--activate",proof)
    point(new)
    helper("--activate",proof); helper("--activate",proof)
    response("upgrade")
    sentinel=D/"synthetic-uncommitted"
    call("runuser","-u","nexus-console","--","touch",sentinel)
    call("systemctl","restart","redimo-nexus.service")
    verify(sentinel.is_file(),"project storage lost")
    emit("project_storage_survives_restart")
    # Return only this synthetic guest to a clean, pre-helper setup state.
    call("systemctl","stop","redimo-nexus.service")
    call("systemctl","disable","--now",SOCKET)
    for n in NAMES.values(): (U/n).unlink()
    call("systemctl","daemon-reload")
    for p in (C/"github-projects",C/"release-sources",D): shutil.rmtree(p)
    call("userdel","nxv-github")
    # systemd accepts this valid condition during verification, then skips the start job.
    # The installer must undo changes already published before that runtime refusal.
    override=Path("/run/systemd/system")/(SOCKET+".d")
    override.mkdir()
    condition=override/"qa-condition.conf"
    condition.write_text("[Unit]\nConditionPathExists=/nonexistent-nexus-qa-condition\n")
    before=clean_snapshot()
    failed=helper(proof,ok=False)
    verify(failed.returncode!=0 and b"socket enablement or activation failed" in failed.stderr,"runtime refusal not exercised")
    verify(clean_snapshot()==before,"runtime rollback changed units, accounts or enablement")
    emit("activation_failure_rolled_back", units=True, accounts=True, configuration=True, enablement=True)
    condition.unlink()
    override.rmdir()
    call("systemctl","daemon-reload")
    helper()
    verify(not list((C/"release-sources").iterdir()),"invented Git provenance")
    response("fresh_without_proof")
    helper(proof); helper(proof)
    verify(json.loads((C/"release-sources"/(new.name+".json")).read_bytes())==json.loads(proof.read_bytes()),
           "provenance replay differs")
    emit("idempotent_provenance")
    call("systemctl","stop","redimo-nexus.service",SOCKET)


if __name__=="__main__":
    if len(sys.argv)!=4:
        sys.exit("usage: test_project_repository_installer_systemd.py OLD.zip NEW.zip VERIFIED.json")
    run(*(Path(v).resolve(strict=True) for v in sys.argv[1:]))
