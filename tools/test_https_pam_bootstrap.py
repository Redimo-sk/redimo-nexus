#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Integrated clean Ubuntu login. Disposable tmpfs accounts, MariaDB and loopback-only netns."""
import argparse
import configparser
import contextlib
import hashlib
import errno
import fcntl
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import ssl
import subprocess as sp
import sys
import termios
import time
import uuid

parser=argparse.ArgumentParser()
parser.add_argument("--mariadb-prefix",type=Path,default=Path("/usr"))
parser.add_argument("--pamtester",type=Path,default=Path("/usr/bin/pamtester"))
parser.add_argument("--firefox-prefix",type=Path,help="Unpacked Firefox/NSS test tools for a browser-only first-use scenario")
parser.add_argument("--previous-foundation",type=Path,help="Initialize the isolated DB using this prior release before applying the candidate")
parser.add_argument("--inside",action="store_true")
args=parser.parse_args()
if not args.inside:
    os.execvp("unshare",["unshare","--mount","--net","--pid","--fork","--mount-proc","--",sys.executable,
                         __file__,"--inside","--mariadb-prefix",str(args.mariadb_prefix.resolve()),
                         "--pamtester",str(args.pamtester.resolve()),
                         *(["--previous-foundation",str(args.previous_foundation.resolve())] if args.previous_foundation else []),
                         *(["--firefox-prefix",str(args.firefox_prefix.resolve())] if args.firefox_prefix else [])])
assert os.geteuid()==0
src=Path(__file__).resolve().parents[1]/"foundation"
prefix=args.mariadb_prefix
pw=secrets.token_urlsafe(27)
def run(*argv,**kwargs):
    return sp.run(argv,check=True,**kwargs)
def later(predicate, seconds=15):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        if predicate(): return
        time.sleep(.08)
    raise RuntimeError("fixture readiness timed out")
def stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try: proc.wait(8)
        except sp.TimeoutExpired:
            proc.kill();proc.wait()
run("mount","--make-rprivate","/")
with contextlib.ExitStack() as clean:
    savedfiles={n:Path(n).read_bytes() for n in ("/etc/ssl/openssl.cnf","/etc/pam.d/common-auth","/etc/pam.d/common-account","/etc/login.defs")}
    program=args.pamtester.read_bytes()
    for path in ("/etc","/run","/var/lib","/opt"):
        run("mount","-t","tmpfs","-o","mode=755","tmpfs",path)
    tmp=Path("/run/fixture")
    tmp.mkdir(mode=0o755)
    upper,tmpwork=tmp/"upper",tmp/"work"
    upper.mkdir();tmpwork.mkdir()
    run("mount","-t","overlay","overlay","-o",f"lowerdir=/usr/bin,upperdir={upper},workdir={tmpwork}","/usr/bin")
    # The migration runner uses the installation's absolute MariaDB client path.
    # This /usr/bin is a private overlay inside the test mount namespace.
    local_client = Path("/usr/bin/mariadb")
    if prefix != Path("/usr") and not local_client.exists():
        local_client.symlink_to(prefix / "bin/mariadb")
    exe=Path("/usr/bin/pamtester")
    exe.write_bytes(program);exe.chmod(0o755)
    for name,value in savedfiles.items():
        dest=Path(name);dest.parent.mkdir(exist_ok=True,parents=True);dest.write_bytes(value)
    Path("/etc/nsswitch.conf").write_text("passwd: files\nshadow: files\ngroup: files\n")
    identities={"root":0,"nexus-console":21001,"synthetic-owner":21002,"other-person":21003,"nexus-update":21004,"qa-fixture":21006,"qa-receiver":21007}
    Path("/etc/passwd").write_text("".join(f"{n}:x:{u}:{u}::/nonexistent:/bin/sh\n" for n,u in identities.items()))
    Path("/etc/group").write_text("".join(f"{n}:x:{u}:\n" for n,u in identities.items())+"nexus-owners:x:21005:synthetic-owner,nexus-console\n")
    hashed=run("openssl","passwd","-6","-stdin",input=(pw+"\n").encode(),capture_output=True).stdout.strip().decode()
    qa_password=secrets.token_urlsafe(27)
    qa_hash=run("openssl","passwd","-6","-stdin",input=(qa_password+"\n").encode(),capture_output=True).stdout.strip().decode()
    shadow=Path("/etc/shadow");shadow.write_text("".join(f"{n}:{qa_hash if n=='qa-fixture' else hashed if n in ('synthetic-owner','other-person') else '!'}:{int(time.time()//86400)}:0:99999:7:::\n" for n in identities));shadow.chmod(0o600)
    app=Path("/opt/redimo-nexus/current")
    release=app.parent/"releases"/("a"*64)
    shutil.copytree(src,release,ignore=shutil.ignore_patterns("__pycache__"))
    app.symlink_to(release)
    for p in release.iterdir():
        if p.is_file():p.chmod(0o644)
    release.chmod(0o755)
    # This fixture runs a development source revision; verify its exact local files during SQL init.
    entries=[p for p in sorted(app.iterdir()) if p.is_file() and p.name!="SHA256SUMS"]
    (app/"SHA256SUMS").write_text("".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in entries))
    shutil.copyfile(app/"redimo-nexus-owner.pam","/etc/pam.d/redimo-nexus-owner")
    setup=Path("/var/lib/redimo-nexus-setup");setup.mkdir(mode=0o700)
    (setup/"owner").write_text("synthetic-owner\n")
    (setup/"vault-bootstrap-owner").write_text("synthetic-owner 21002\n")
    Path("/run/redimo-nexus-owner-password").mkdir(mode=0o700)
    for name in ("redimo-nexus-lan","redimo-nexus"):
        folder=Path("/run")/name; folder.mkdir(mode=0o750);os.chown(folder,21001,21005)
    conf=Path("/etc/redimo-nexus");conf.mkdir()
    ip="10.218.147.11"  # check-public: allow private-ip (isolated test netns only)
    run("ip","link","set","lo","up")
    run("ip","addr","add",ip+"/32","dev","lo")
    assert [row["ifname"] for row in json.loads(run("ip","-j","link",capture_output=True).stdout)]==["lo"]
    (conf/"lan.json").write_text(json.dumps({"mode":"temporary","address":ip,"clients":ip+"/32"}))
    env=dict(HOME="/nonexistent",LC_ALL="C.UTF-8",PATH=str(prefix/"bin")+":"+os.defpath+":/usr/sbin:/sbin",
             LD_LIBRARY_PATH=str(prefix/"lib/x86_64-linux-gnu"),
             PYTHONPATH=str(app)+":"+str(prefix/"lib/python3/dist-packages"))
    dbsock=str(tmp/"db.sock")
    datadir=tmp/"db"
    run(prefix/"bin/mariadb-install-db","--force","--no-defaults","--user=root","--basedir="+str(prefix),"--datadir="+str(datadir),
        "--auth-root-authentication-method=normal",env=env,stdout=sp.DEVNULL,stderr=sp.DEVNULL)
    def start_db():
        db=sp.Popen([prefix/"sbin/mariadbd","--no-defaults","--skip-networking","--user=root","--basedir="+str(prefix),
                     "--datadir="+str(datadir),"--socket="+dbsock,"--pid-file="+str(tmp/"db.pid")],env=env,
                    stdout=sp.DEVNULL,stderr=sp.DEVNULL)
        clean.callback(stop,db)
        later(lambda: sp.run([prefix/"bin/mariadb","--no-defaults","--socket="+dbsock,"--user=root","-e","SELECT 1"],
                             env=env,stdout=sp.DEVNULL,stderr=sp.DEVNULL).returncode==0)
        return db
    db=start_db()
    previous=args.previous_foundation or app
    run("/bin/sh",previous/"init-owner-db.sh",dbsock,"nexus-console",env=env,stdout=sp.DEVNULL)
    run("/bin/sh",app/"bind-risk-owner.sh",dbsock,env=env,stdout=sp.DEVNULL)
    def count(query):
        return run(prefix/"bin/mariadb","--no-defaults","--socket="+dbsock,"--user=root","-Ns","nexus","-e",query,
                   capture_output=True,env=env).stdout.strip()
    if args.previous_foundation:
        query="SELECT unit_id,sha256,state FROM schema_migration ORDER BY seq"
        before=count(query)
        assert len(before.splitlines())==57 and (previous/"schema-migrations.json").read_bytes()==(app/"schema-migrations.json").read_bytes()
        run("/usr/bin/python3","-I","-B",app/"nexus_migrate.py","apply","--socket",dbsock,"--release",hashlib.sha256((app/"SHA256SUMS").read_bytes()).hexdigest(),env=env,stdout=sp.DEVNULL)
        assert count(query)==before and count("SELECT COUNT(*) FROM information_schema.schemata WHERE schema_name='nexus_qa'")==b"0"
        print("PASS 57 original migration receipts unchanged after candidate apply; QA database absent until enrollment.")
    unit=configparser.ConfigParser();unit.read(app/"redimo-nexus-owner-password.socket")
    service=configparser.ConfigParser();service.read(app/"redimo-nexus-owner-password-worker.service")
    sock=Path(unit["Socket"]["ListenStream"])
    assert unit["Socket"]["Accept"]=="yes" and service["Service"]["StandardInput"]=="socket"
    # Real systemd file-descriptor activation, without starting units in the host PID 1.
    activator=sp.Popen(["systemd-socket-activate","--accept","--inetd","--listen="+str(sock),
                        *service["Service"]["ExecStart"].split()],stdout=sp.DEVNULL,stderr=sp.DEVNULL)
    clean.callback(stop,activator)
    later(sock.is_socket);os.chown(sock,21001,0);sock.chmod(0o600)
    owner_socket=Path("/run/redimo-nexus/owner.sock")
    receipt=Path("/run/redimo-nexus-lan/public.json")
    # Isolated PID1 is this fixture. It has no logind (and no host system bus).
    # Simulate ONLY logind's trusted record for one synthetic tty leader; verify the real
    # uid, loginuid, foreground process group, controlling pts and socket peer in production code.
    driver=tmp/"tty-fixture.py"
    driver.write_text("""
import json,os,sys
from pathlib import Path
import browser_owner
def isolated_record(pid):
    path=Path('/run/fixture/tty-session.json')
    if not path.is_file(): return None
    row=json.loads(path.read_bytes())
    return row if row['Leader']==str(pid) else None
browser_owner.logind_session=isolated_record
if sys.argv[1]=='issue':
    browser_owner.main()
else:
    import nexus
    nexus.main()
""")
    def personal_code():
        master,slave=os.openpty()
        tty=os.ttyname(slave)
        os.chown(tty,21002,21002)
        def personal_session():
            os.setsid()
            fcntl.ioctl(0,termios.TIOCSCTTY,0)
            Path("/proc/self/loginuid").write_text("21002")
            (tmp/"tty-session.json").write_text(json.dumps(dict(Leader=str(os.getpid()),User="21002",
                Type="tty",Remote="yes",Active="yes",Class="user",Service="sshd",RemoteHost=ip,TTY=tty)))
            os.setgroups([21005]);os.setgid(21002);os.setuid(21002)
        issuer=sp.Popen(["/usr/bin/python3","-B",driver,"issue"],env=env,stdin=slave,stdout=slave,stderr=slave,
                        preexec_fn=personal_session)
        os.close(slave)
        try:
            rc=issuer.wait(10)
            buffer=bytearray()
            while len(buffer)<4096:
                try: packet=os.read(master,4096)
                except OSError as err:
                    if err.errno==errno.EIO: break
                    raise
                if not packet: break
                buffer.extend(packet)
            found=re.findall(rb"(?<![A-Z2-7])[A-Z2-7]{26}(?![A-Z2-7])",buffer)
            assert rc==0 and len(found)==1,("terminal issuance",rc,len(found))
            return found[0].decode("ascii")
        finally:
            os.close(master)
            (tmp/"tty-session.json").unlink(missing_ok=True)
    if args.firefox_prefix:
        from test_direct_browser_pam import prepare_tls, exercise
        prepare_tls(tmp,conf,ip,driver)
    def start_app():
        receipt.unlink(missing_ok=True)
        proc=sp.Popen(["/usr/bin/python3","-B",driver,"--mariadb-socket",dbsock,
                       "--owner-socket",owner_socket,"--port","18745"],env=env,user=21001,group=21005,extra_groups=(),
                      stdout=sp.DEVNULL,stderr=sp.DEVNULL)
        clean.callback(stop,proc)
        later(lambda:receipt.is_file() and owner_socket.is_socket() and proc.poll() is None)
        return proc,json.loads(receipt.read_bytes())["sha256"]
    app_process,pin=start_app()
    authority=ip+":8443"
    def api(path,body=None,token="",expected=200,secure=True):
        if secure:
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT);ctx.check_hostname=False;ctx.verify_mode=ssl.CERT_NONE
            con=http.client.HTTPSConnection(ip,8443,context=ctx,timeout=12);con.connect()
            assert hashlib.sha256(con.sock.getpeercert(binary_form=True)).hexdigest()==pin
        else: con=http.client.HTTPConnection("127.0.0.1",18745,timeout=5)
        try:
            con.request("GET" if body is None else "POST",path,body=json.dumps(body) if body is not None else None,
                        headers={"Origin":"https://"+authority if secure else "http://127.0.0.1:18745",
                                 "Content-Type":"application/json","X-Nexus-Key":token})
            res=con.getresponse();data=res.read();assert res.status==expected,(path,res.status,expected)
            return json.loads(data)
        finally: con.close()
    if args.firefox_prefix:
        exercise(args.firefox_prefix,tmp,ip,pw,count)
        sys.exit(0)
    assert api("/browser/status")["ubuntu_login"]
    assert api("/browser/status")["qa_login"] is False
    api("/browser/login",{"username":"other-person","password":pw},expected=403)
    api("/browser/login",{"username":"synthetic-owner","password":pw+"x"},expected=403)
    api("/browser/login",{"username":"synthetic-owner","password":"synthetic-placeholder"},expected=403,secure=False)
    bootstrap=api("/browser/login",{"username":"synthetic-owner","password":pw})["session"]
    assert count("SELECT COUNT(*) FROM risk_owner_decision")==b"0"
    assert api("/setup",token=bootstrap,expected=403)["error"]=="risk_consent_required"
    assert count("SELECT COUNT(*) FROM browser_first_approval")==b"0"
    risk=api("/consent",token=bootstrap)
    assert not risk["accepted"]
    api("/consent",{"version":risk["version"],"sequence":risk["sequence"],"decision":"accept"},bootstrap)
    api("/bootstrap-access",{"confirm":True},bootstrap,403)
    paired=api("/browser/pair",{"code":personal_code()})["session"]
    api("/bootstrap-access",{"confirm":True},paired,409)
    api("/browser/logout",{},paired)
    def choice(step,value,**extra):
        state=api("/setup",token=bootstrap)
        api("/setup",dict(request_id=str(uuid.uuid4()),expected_revision=state["revision"],step=step,value=value,**extra),bootstrap)
    assert api("/handbook",token=bootstrap)
    choice("manager_count",1);choice("manager_slot",1,provider="codex");choice("nodes",1);choice("path","new")
    api("/bootstrap-access",{"confirm":True},bootstrap,403)
    code=personal_code()
    normal=api("/browser/pair",{"code":code})["session"]
    api("/browser/pair",{"code":code},expected=403)
    assert normal!=bootstrap and normal!=paired
    assert api("/bootstrap-access",token=normal)=={"open":True,"verified_device":True}
    assert not api("/bootstrap-access",{"confirm":True},normal)["open"]
    api("/setup",token=bootstrap,expected=403)
    assert api("/setup",token=normal)["path"]=="new"
    assert not api("/browser/status")["ubuntu_login"]
    stop(app_process);stop(db);db=start_db()
    app_process,pin=start_app()
    assert not api("/browser/status")["ubuntu_login"]
    api("/browser/login",{"username":"synthetic-owner","password":pw},expected=403)
    api("/setup",token=bootstrap,expected=403)
    api("/setup",token=normal,expected=403)
    assert count("SELECT COUNT(*) FROM risk_owner_decision")==b"1"
    print("PASS real pinned HTTPS/PAM/MariaDB, identity checks, independent consent, post-consent code on synthetic logind + real foreground PTY, replay rejected, bootstrap revocation and durable closure after application and DB restarts.")


    # Exercise the separate QA enrollment with the owner's first-use login already closed.
    registration, recipient = (str(uuid.uuid4()) for _ in range(2))
    sql_cli = [prefix/"bin/mariadb","--no-defaults","--socket="+dbsock,"--user=root"]
    run(*sql_cli,input=(app/"qa-workspace.sql").read_bytes(),env=env,stdout=sp.DEVNULL)
    run(*sql_cli,input=(f"""
        CREATE USER 'qa-receiver'@'localhost' IDENTIFIED VIA unix_socket;
        GRANT nexus_qa_receiver TO 'qa-receiver'@'localhost';
        GRANT nexus_qa_console TO 'nexus-console'@'localhost';
        USE nexus_qa;
        INSERT INTO enrollment VALUES ('{registration}',21006,'qa-fixture',1);
        INSERT INTO qa_consent(enrollment_id) VALUES ('{registration}');
        INSERT INTO qa_thread(enrollment_id,title) VALUES ('{registration}','Alpha'),('{registration}','Beta');
        INSERT INTO recipient(id,enrollment_id,provider,display_name,db_login,enabled)
          VALUES ('{recipient}','{registration}','codex','Fixture target','qa-receiver',1);
    """).encode(),env=env,stdout=sp.DEVNULL)
    (conf/"qa-account.json").write_text(json.dumps({"username":"qa-fixture","uid":21006,"enrollment":registration}))
    (conf/"ai-manager-messages").write_text("on\n")
    assert api("/browser/status")["qa_login"]
    api("/browser/login",{"username":"synthetic-owner","password":pw},expected=403)
    api("/browser/login",{"username":"qa-fixture","password":qa_password,"first_consent":{}},expected=403)
    qa_token=api("/browser/login",{"username":"qa-fixture","password":qa_password})["session"]
    qa_terms=api("/consent",token=qa_token)
    api("/consent",{"version":qa_terms["version"],"sequence":qa_terms["sequence"],"decision":"accept"},qa_token)
    def receiver(*args):
        process=run("/usr/bin/python3","-B",app/"qa_receiver.py","--socket",dbsock,*args,
                    env=env,user=21007,group=21007,extra_groups=(),capture_output=True)
        return json.loads(process.stdout)
    assert receiver("ready")["recipient_id"]==recipient
    for path in ("/checklists?thread=1","/terminal/status","/setup"):
        api(path,token=qa_token,expected=403)
    api("/terminal/open",{},qa_token,403)
    state=api("/state",token=qa_token)
    assert state["principal"]=={"role":"qa","enrollment":registration}
    assert [row["recipient_id"] for row in state["l0_providers"]]==[recipient]
    first, other = (item["id"] for item in state["item"])
    request_id=str(uuid.uuid4())
    marker="NEXUS-QA-"+str(uuid.uuid4())
    saved=api("/change",{"action":"message","thread":first,"request_id":request_id,
                         "body":marker,"recipients":[recipient]},qa_token)
    assert saved["recipient_id"]==recipient and not saved["agent_received"]
    picked=receiver("pickup")
    assert (picked["request_id"],picked["recipient_id"],picked["body"])==(request_id,recipient,marker)
    receipt=str(uuid.uuid4())
    assert receiver("received",request_id,recipient,receipt)["receipt_id"]==receipt
    api("/browser/logout",{},qa_token)
    qa_token=api("/browser/login",{"username":"qa-fixture","password":qa_password})["session"]
    history=api("/state",token=qa_token)["message"]
    assert len(history)==1 and history[0]["body"]==marker and history[0]["thread"]==first!=other
    assert history[0]["qa_delivery"]=={"state":"received","recipient_id":recipient,"receipt_id":receipt}
    assert count("SELECT COUNT(*) FROM risk_owner_decision")==b"1"
    print("PASS isolated HTTPS QA login, registered receiver pickup and receipt, message persisted across logout and new login.")
