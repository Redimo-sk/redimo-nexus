# SPDX-License-Identifier: AGPL-3.0-only
"""Install the two K7a services for this Nexus only. Called by the existing root preparation entry."""
import hashlib
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import socket
import subprocess
import sys
import tarfile
import tempfile
from urllib.parse import urlsplit

SOURCE = Path(__file__).resolve().parent
USER = "redimo-nexus-brana"
# Bundle id = first 8 hex of sha256 over the sorted lines "<file> <sha256>" of FILES (test_grokbot_install checks it).
# 2001161 changed the gateway files, so this release installs them into a new directory; 6723a7d6 stays untouched.
BUNDLE = "81db6cde"
APP = Path("/opt/nexus-grokbot") / BUNDLE
CONF = Path("/etc/redimo-nexus-brana-boti/brana.env")
WHEELS = "94c0de56f01c8cf0372452ce979f94b59910fb45f134c007f62b89b7abbfa5e6"
UNITS = (
    ("most", "redimo-nexus-most.service", "ec54d80f1b575e7e35570c4c2c26e5e84f724fcf963de4d61fb337498f04076d"),
    ("gateway", "redimo-nexus-brana-boti.service", "c12c003448f44037f4fd7f2baf2a9e699ce5eb9857e9a63707c95ae47da5c417"),
)
# Units of the previous release (R5, bundle f46f452c): replaced by this release's units like any managed update.
# Units of bundle 6723a7d6 (B1, R6a3e..R6c2): replaced the same way by this release (2001161).
PREVIOUS = {"most": ("291f5ce51079826b0534bbd7de0abb090e0922c4e907325c90065fa83339dfba",
                     "16c36c023c0c144887f61bf02925e714174dad41d0b2decc48e1d9dad1cab753"),
            "gateway": ("97adc28ae61647a0a1a3a428334b94fb550316b55f9aa4c34a63edbdcbd1713b",
                        "15d1d3f842ec927ac7b14e0a6db051e3b1076b768a712d7dca87289012493c10")}
# B1 "Grok v Nexuse": the launcher runs from the active release (/opt/redimo-nexus/current) under its own account.
B1_USER = "nexus-grok-nexus"
B1_UNIT = "redimo-nexus-grok-nexus.service"
# Source of the B1 unit in the release; like grokbot-most.unit and grokbot-gateway.unit it is not a system file
# of the release (nexus_upgrade release_class): only this installer owns it and installs it as B1_UNIT.
B1_SOURCE = "grokbot-grok-nexus.unit"
B1_HOLDER = Path("/etc/redimo-nexus/bridge-launcher.json")
FILES = {n: "grokbot-k7-"+n for n in ("brana_boti.py","most.py","texty.py","ulozisko_brany.py")}
FILES["console-socket.py"] = "grokbot-console-socket.py"
CONF_MODE = 0o640   # brana.env: root 0640 (contract 2001161); an existing looser mode is tightened
CONFIG = b"# Instance-owned. Set the public HTTPS origin of this installation after configuring its reverse proxy.\nNEXUS_BRANA_URL=\nNEXUS_MOST_ULOZISKO=nexus\nNEXUS_BRANA_RESOURCE_POVINNY=1\n"
CONVERT = "grokbot-prevod-povoleny"
# Owner of this installation (2001161): the same record bind-risk-owner.sh binds the console to (root 0700 directory).
OWNER_DIR = Path("/var/lib/redimo-nexus-setup")
OWNER_FILE = OWNER_DIR / "owner"
OWNER_KEY = "NEXUS_BRANA_VLASTNIK_UID"
UID_LIST = re.compile(r"[0-9]+(?:,[0-9]+)*")
MANUAL = "/opt/redimo-nexus-brana-boti"
STEP_KEPT = ("Brána botov nainštalovaná pred týmto vydaním beží ďalej bez zmeny. Prevod na bránu vydania je samostatný "
             "krok správcu: po kontrole vytvorí /etc/redimo-nexus-brana-boti/"+CONVERT+" a zopakuje prípravu poskytovateľov.")
STEP = "Správca nastaví vlastný HTTPS vstup na miestnu bránu 127.0.0.1:8766, doplní NEXUS_BRANA_URL do /etc/redimo-nexus-brana-boti/brana.env a zopakuje prípravu poskytovateľov."
STEP_INTERNAL = ("Brána beží bez verejnej adresy (NEXUS_BRANA_BEZ_ADRESY=1): len boti Grok v Nexuse. Boti zvonku potrebujú "
                 "vlastný HTTPS vstup a NEXUS_BRANA_URL.")
PINNED = {"NEXUS_MOST_ULOZISKO":"nexus","NEXUS_BRANA_MOST":"http://127.0.0.1:8770","NEXUS_MOST_PORT":"8770",
          "NEXUS_BRANA_PORT":"8766","NEXUS_MOST_MARIADB_SOCKET":"/run/mysqld/mysqld.sock",
          "NEXUS_BRANA_VLASTNIK_SOCK":"/run/redimo-nexus-brana-boti/vlastnik.sock",
          "NEXUS_BRANA_MOST_TOKEN_SUBOR":"/run/redimo-nexus-brana-boti/most.token",
          "NEXUS_MOST_TOKEN_SUBOR":"/run/redimo-nexus-brana-boti/most.token",
          "NEXUS_BRANA_STAV":"/var/lib/redimo-nexus-brana-boti"}
class InstallError(Exception):
    pass

def need(ok, msg):
    if not ok:
        raise InstallError(msg)

def digest(b):
    return hashlib.sha256(b).hexdigest()

def origin(raw):
    if not raw:
        return ""
    # No credentials, port forwarding parameters, IP literal, userinfo, query or path.
    need(re.fullmatch(r"https://(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?::[0-9]{1,5})?/?", raw),
         "NEXUS_BRANA_URL vyžaduje vlastný názov HTTPS bez cesty alebo prihlasovacích údajov.")
    u = urlsplit(raw)
    try:
        port = u.port
    except ValueError:
        raise InstallError("Neplatný port HTTPS.") from None
    need(port is None or 0 < port < 65536, "Neplatný port HTTPS.")
    return "https://"+u.hostname.lower()+(":"+str(port) if port not in (443,None) else "")

def settings(b):
    need(len(b) <= 32768, "Konfigurácia potrebuje kontrolu správcu.")
    config = {}
    for line in b.decode("utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name, sep, val = line.partition("=")
        need(sep and re.fullmatch(r"NEXUS_(?:BRANA|MOST)_[A-Z_]+",name) and name not in config and
             not any(c in val for c in "\\\x22\x27\x00") and val==val.strip(),
             "Neštandardná konfigurácia potrebuje kontrolu vlastníka a zostala zachovaná.")
        config[name]=val
    need(config.get("NEXUS_MOST_ULOZISKO") == "nexus", "Zachované úložisko vyžaduje riadený prechod na miestne jadro Nexus.")
    for k,v in PINNED.items():
        need(k not in config or config[k] == v, "Neštandardná lokálna trasa vyžaduje kontrolu vlastníka.")
    need(not config.get("NEXUS_BRANA_KONZOLA_UID"), "Pevné UID konzoly vyžaduje overenie vlastníka.")
    need(config.get("NEXUS_BRANA_BEZ_ADRESY","") in ("","0","1"), "Neštandardná konfigurácia potrebuje kontrolu vlastníka a zostala zachovaná.")
    if OWNER_KEY in config:
        try:
            uid_zoznam(config[OWNER_KEY])
        except ValueError:
            need(False, "Neštandardná konfigurácia potrebuje kontrolu vlastníka a zostala zachovaná.")
    return config

def uid_zoznam(text):
    """NEXUS_BRANA_VLASTNIK_UID -> set of uids, the same function as in brana_boti.py (equality test): numbers separated by
    commas; surrounding spaces and tabs of an item and empty items are ignored; anything else raises ValueError."""
    out = set()
    for x in text.split(","):
        x = x.strip(" \t")
        if not x:
            continue
        if not (x.isascii() and x.isdigit()) or int(x) > 2147483647:
            raise ValueError("uid")
        out.add(int(x))
    return out

def with_owner(b, uid):
    """brana.env with the owner's uid in NEXUS_BRANA_VLASTNIK_UID: missing or empty -> "0,<uid>" (never without 0, as in
    brana.env.priklad); present without the uid -> the uid is appended, nothing is removed; present with it -> unchanged.
    Membership is numeric (the gateway's parser); the line keeps its own line ending."""
    settings(b)
    lines = b.decode("utf-8").splitlines(keepends=True)
    for i, line in enumerate(lines):
        body = line.rstrip("\r\n")
        end = line[len(body):] or "\n"
        name, sep, val = body.partition("=")
        if sep and name == OWNER_KEY:
            have = uid_zoznam(val)
            if uid in have:
                return b
            lines[i] = "%s=%s%s" % (OWNER_KEY, "%s,%d" % (val, uid) if have else "0,%d" % uid, end)
            return "".join(lines).encode("utf-8")
    text = "".join(lines)
    return (text + ("" if not text or text.endswith("\n") else "\n") + "%s=0,%d\n" % (OWNER_KEY, uid)).encode("utf-8")

def configuration(b):
    return origin(settings(b).get("NEXUS_BRANA_URL",""))

def internal(b):
    """NEXUS_BRANA_BEZ_ADRESY=1 without a public origin: the gateway runs only for B1 bots inside Nexus (no public
    HTTP, external bots refused with no_public_address). Only the owner sets it; the default configuration keeps
    the gateway off until a public HTTPS origin exists."""
    config=settings(b)
    return not origin(config.get("NEXUS_BRANA_URL","")) and config.get("NEXUS_BRANA_BEZ_ADRESY")=="1"

def checked(path, directory=False):
    st=path.lstat()
    need((stat.S_ISDIR if directory else stat.S_ISREG)(st.st_mode) and not st.st_uid and not st.st_mode & 0o022,
         "Cieľ nie je dôveryhodný. Existujúca inštalácia zostala zachovaná.")

def present(path):
    return path.exists() or path.is_symlink()

def put(path, data, mode=0o644, owner=None):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as t:
        temp=Path(t.name)
        try:
            t.write(data)
            t.flush()
            os.chmod(temp,mode)
            if owner is not None:
                os.chown(temp,*owner)
            os.fsync(t.fileno())
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp,path)
    finally:
        temp.unlink(missing_ok=True)

def wheels(source, dest):
    path=source/"grokbot-wheels.tar"
    need(digest(path.read_bytes())==WHEELS,"Balík závislostí nezodpovedá schválenému odtlačku.")
    lock=(source/"grokbot-wheels.lock").read_bytes()
    hashes=set(re.findall(rb"--hash=sha256:([a-f0-9]{64})",lock))
    with tarfile.open(path,"r:") as ar:
        seen=set()
        for member in ar:
            if member.isdir() or member.name in ("requirements.txt","requirements-zamknute.txt"):
                continue
            need(member.isfile() and re.fullmatch(r"wh/[A-Za-z0-9._+-]+\.whl",member.name),"Neplatná položka balíka.")
            data=ar.extractfile(member).read()
            h=digest(data).encode()
            need(h in hashes and h not in seen,"Neplatný odtlačok knižnice.")
            seen.add(h)
            (dest/Path(member.name).name).write_bytes(data)
        need(seen==hashes and bool(seen),"Chýbajú knižnice pre toto vydanie.")

class Linux:
    def run(self,*args,ok=True):
        return subprocess.run(list(map(str,args)),stdin=subprocess.DEVNULL,check=ok,stdout=subprocess.DEVNULL,
                              env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LANG":"C","HOME":"/nonexistent"})
    def guard(self,unit,exists):
        cmd=["/usr/bin/systemctl","show",unit,"-p","DropInPaths","-p","FragmentPath","-p","LoadState","--no-pager"]
        proc=subprocess.run(cmd,capture_output=True,text=True,timeout=10)
        props=dict(l.split("=",1) for l in proc.stdout.splitlines() if "=" in l)
        need(proc.returncode in (0,4) and props.get("LoadState") in ("not-found","loaded") and "FragmentPath" in props,
             "Správca služieb nepotvrdil stav jednotky.")
        need(not props.get("DropInPaths") and props.get("FragmentPath","") in ("","/etc/systemd/system/"+unit),
             "Jednotku už vlastní iná konfigurácia.")
        if not exists:
            need(not props.get("FragmentPath"),"Obsadená jednotka systemd.")
    def port(self,num,owned):
        if not owned:
            try:
                with socket.socket() as sock:
                    sock.bind(("127.0.0.1",num))
            except OSError:
                raise InstallError("Lokálny port je obsadený. Existujúca služba zostala zachovaná.") from None
    def account(self,existing):
        import grp, pwd
        try:
            p=pwd.getpwnam(USER)
        except KeyError:
            try: grp.getgrnam(USER)
            except KeyError: pass
            else: raise InstallError("Obsadená skupina brány.")
            self.run("/usr/sbin/useradd","--system","--user-group","--no-create-home","--home-dir","/nonexistent","--comment","Nexus GrokBot local gateway","--shell","/usr/sbin/nologin",USER)
            p=pwd.getpwnam(USER)
        else:
            need(existing,"Existujúci systémový účet bez vlastníckej väzby potrebuje kontrolu správcu.")
        need(0<p.pw_uid<1000 and grp.getgrgid(p.pw_gid).gr_name==USER and p.pw_shell in ("/usr/sbin/nologin","/bin/false"),
             "Nekompatibilný miestny účet brány.")
        pwd.getpwnam("nexus-console")
    def owner_uid(self):
        """uid of the owner bound to the console (bind-risk-owner.sh): the setup record, checked like a root file,
        and its principal unix:<uid>:<name> in risk_console_binding. No binding -> InstallError (never skipped silently)."""
        import pwd
        try:
            d=OWNER_DIR.lstat()
            f=OWNER_FILE.lstat()
        except OSError:
            raise InstallError("Záznam vlastníka inštalácie chýba. Brána zostala bez zmeny.") from None
        need(stat.S_ISDIR(d.st_mode) and not d.st_uid and stat.S_IMODE(d.st_mode)==0o700,"Záznam vlastníka inštalácie nie je dôveryhodný.")
        need(stat.S_ISREG(f.st_mode) and not f.st_uid and not f.st_mode & 0o022 and 0<f.st_size<=64,"Záznam vlastníka inštalácie nie je dôveryhodný.")
        try:
            name=OWNER_FILE.read_text("ascii").strip()
        except (OSError,UnicodeDecodeError):
            raise InstallError("Záznam vlastníka inštalácie nie je dôveryhodný.") from None
        need(re.fullmatch(r"[A-Za-z0-9._][A-Za-z0-9._-]{0,31}",name) is not None,"Záznam vlastníka inštalácie nie je dôveryhodný.")
        try:
            uid=pwd.getpwnam(name).pw_uid
        except KeyError:
            raise InstallError("Účet vlastníka inštalácie neexistuje. Brána zostala bez zmeny.") from None
        need(uid>0,"Vlastník inštalácie nemôže byť root.")
        key="unix:%d:%s"%(uid,name)
        out=subprocess.run(["/usr/bin/mariadb","--no-defaults","--protocol=socket","--socket=/run/mysqld/mysqld.sock","--user=root",
                            "--batch","--skip-column-names","nexus","-e",
                            "SELECT COUNT(*) FROM risk_console_binding WHERE BINARY principal=BINARY '%s'"%key],
                           stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=30,
                           env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LANG":"C","HOME":"/nonexistent"})
        need(out.returncode==0 and out.stdout.strip()=="1","Vlastník inštalácie nie je viazaný na konzolu Nexusu. Brána zostala bez zmeny.")
        return uid
    def b1_account(self):
        """The B1 launcher's system account (no home, no shell). True when it was created now."""
        import grp, pwd
        created=False
        try:
            p=pwd.getpwnam(B1_USER)
        except KeyError:
            try: grp.getgrnam(B1_USER)
            except KeyError: pass
            else: raise InstallError("Obsadená skupina spúšťača B1.")
            self.run("/usr/sbin/useradd","--system","--user-group","--no-create-home","--home-dir","/nonexistent","--comment","Nexus B1 Grok v Nexuse launcher","--shell","/usr/sbin/nologin",B1_USER)
            p=pwd.getpwnam(B1_USER)
            created=True
        need(0<p.pw_uid<1000 and grp.getgrgid(p.pw_gid).gr_name==B1_USER and p.pw_shell in ("/usr/sbin/nologin","/bin/false"),
             "Nekompatibilný miestny účet spúšťača B1.")
        return created
    def dependencies(self,stage,source):
        with tempfile.TemporaryDirectory(dir=stage) as tmp:
            tmp=Path(tmp)
            wheels(source,tmp)
            self.run("/usr/bin/python3","-Im","venv",stage/"venv")
            self.run(stage/"venv/bin/python","-Im","pip","--isolated","--disable-pip-version-check","install",
                     "--no-index","--no-cache-dir","--only-binary=:all:","--require-hashes","--find-links",tmp,"-r",source/"grokbot-wheels.lock")
        self.imports(stage)
    def imports(self,app,installed=False):
        prefix=("/usr/sbin/runuser","-u","nobody","--") if installed else ()
        self.run(*prefix,app/"venv/bin/python","-IBc","import mcp,httpx,pymysql,starlette,uvicorn")
    def activate(self,changes,public,inside=False):
        if any(changes.values()):
            self.run("/usr/bin/systemctl","daemon-reload")
        for key,name,_ in UNITS:
            if key=="gateway" and not public and not inside:
                need(self.run("/usr/bin/systemctl","is-active","--quiet",name,ok=False).returncode!=0,
                     "Aktívna brána bez vlastného HTTPS vyžaduje kontrolu správcu.")
                continue
            self.run("/usr/bin/systemctl","enable",name)
            self.run("/usr/bin/systemctl","restart" if changes[key] else "start",name)
            self.run("/usr/bin/systemctl","is-active","--quiet",name)
            if key=="most":
                self.run("/usr/bin/curl","--noproxy","*","--fail","--silent","--retry","6","--retry-connrefused","--retry-max-time","12","--max-time","2","http://127.0.0.1:8770/zdravie")
            else:
                self.run("/usr/sbin/runuser","-u","nexus-console","--","/usr/bin/test","-w","/run/redimo-nexus-brana-boti/vlastnik.sock")
        # B1 launcher: enabled always; it runs once the owner chose the Grok holder (ConditionPathExists in the unit).
        self.run("/usr/bin/systemctl","enable",B1_UNIT)
        self.run("/usr/bin/systemctl","restart" if changes.get("b1") else "start",B1_UNIT)
        if B1_HOLDER.exists():
            self.run("/usr/bin/systemctl","is-active","--quiet",B1_UNIT)

def install(root,source,ops,validate=checked):
    def p(path): return root/Path(path).as_posix().lstrip("/")
    conf=p(CONF)
    app=p(APP)
    sysd=p("/etc/systemd/system")
    for d in (p("/opt"),p("/etc"),p("/etc/systemd"),sysd):
        validate(d,True)
    if present(conf.parent): validate(conf.parent,True)
    if present(app.parent): validate(app.parent,True)
    # A gateway installed before this release (for example by hand) keeps running untouched. Taking it over is a
    # separate owner step: the owner creates CONVERT after reviewing it, then repeats the preparation.
    # The hand-installed gateway (VM 119) lives in MANUAL; its presence alone keeps preparation off it.
    predecessor=present(p(MANUAL))
    for key,name,_ in UNITS:
        path=sysd/name
        if present(path):
            validate(path)
            # Units of an earlier release point into /opt/nexus-grokbot/<bundle> and are upgraded as usual.
            predecessor|=b"/opt/nexus-grokbot/" not in path.read_bytes()
    if predecessor:
        allow=conf.parent/CONVERT
        if not present(allow):
            return "manual_gateway_kept"
        validate(allow)
    oldconf=present(conf)
    if oldconf: validate(conf)
    public=configuration(conf.read_bytes() if oldconf else CONFIG)
    inside=internal(conf.read_bytes() if oldconf else CONFIG)
    marker=conf.parent/"grokbot-origin.sha256"
    if present(marker):
        validate(marker)
        need(public and marker.read_text("ascii").strip()==digest(public.encode()),"Zmena pôvodu vyžaduje samostatný postup vlastníka. Väzby zostali zachované.")
    elif not public and not inside and ops.run("/usr/bin/systemctl","is-active","--quiet",UNITS[1][1],ok=False).returncode==0:
        raise InstallError("Aktívna brána bez vlastného HTTPS vyžaduje kontrolu správcu.")
    changed={}
    known=[]
    for key,name,oldhash in UNITS:
        path=sysd/name
        exists=present(path)
        ops.guard(name,exists)
        data=(source/("grokbot-"+key+".unit")).read_bytes()
        if exists:
            validate(path)
            prev=path.read_bytes()
            need(prev==data or digest(prev)==oldhash or digest(prev) in PREVIOUS[key],"Existujúca jednotka sa líši. Použite riadenú aktualizáciu.")
            known.append(name)
        ops.port(8770 if key=="most" else 8766,exists and ops.run("/usr/bin/systemctl","is-active","--quiet",name,ok=False).returncode==0)
        changed[key]=not exists or prev!=data
    b1unit=sysd/B1_UNIT
    b1data=(source/B1_SOURCE).read_bytes()
    b1exists=present(b1unit)
    ops.guard(B1_UNIT,b1exists)
    if b1exists:
        validate(b1unit)
        need(b1unit.read_bytes()==b1data,"Existujúca jednotka spúšťača B1 sa líši. Použite riadenú aktualizáciu.")
    changed["b1"]=not b1exists
    contract={dest:(source/src).read_bytes() for dest,src in FILES.items()}
    managed=present(app)
    if managed:
        validate(app,True)
        for dest,b in contract.items():
            validate(app/dest)
            need((app/dest).read_bytes()==b,"Nainštalovaný kód sa líši od vydania.")
        validate(app/"venv",True)
        validate(app/"venv/pyvenv.cfg")
        ops.imports(app,installed=True)
    # owner bound to the console, before anything changes (2001161); no binding stops the preparation here
    uid=ops.owner_uid()
    ops.account(bool(known))
    # The gateway opens b1.sock only for an existing launcher account (read at its start): a new account restarts it.
    if ops.b1_account():
        changed["gateway"]=True
    if not managed:
        app.parent.mkdir(mode=0o755,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=app.parent,prefix=".stage-") as work:
            stage=Path(work)/BUNDLE
            stage.mkdir(mode=0o755)
            for dest,b in contract.items():
                put(stage/dest,b)
            ops.dependencies(stage,source)
            stage.rename(app)
    if not oldconf:
        # new configuration in one write, already with the owner's uid (root 0640, contract 2001161)
        conf.parent.mkdir(mode=0o750,exist_ok=True)
        put(conf,with_owner(CONFIG,uid),CONF_MODE)
        changed["gateway"]=True
        print("GrokBot: vlastník brány doplnený do %s (uid %d)."%(OWNER_KEY,uid))
    # 2001161: the owner's uid in NEXUS_BRANA_VLASTNIK_UID (redirect_nastav accepts only that uid from the console).
    # Existing file: atomic, same owner and group, other lines untouched; the mode is kept unless it is looser than
    # 0640 (then 0640, recorded in the setup log); the gateway restarts in this step when the content changed.
    before=conf.read_bytes()
    after=with_owner(before,uid)
    st=conf.stat()
    mode=stat.S_IMODE(st.st_mode)
    newmode=mode if not mode & ~CONF_MODE else CONF_MODE
    if after!=before or newmode!=mode:
        put(conf,after,newmode,(st.st_uid,st.st_gid))
    if newmode!=mode:
        print("GrokBot: režim konfigurácie brány sprísnený z %04o na %04o."%(mode,newmode))
    if after!=before:
        changed["gateway"]=True
        print("GrokBot: vlastník brány doplnený do %s (uid %d)."%(OWNER_KEY,uid))
    # vždy, aj bez zmeny: preinstalacia-brany.sh podľa toho overí členstvo vlastníka číselne
    print("GrokBot: vlastník brány uid %d je v %s."%(uid,OWNER_KEY))
    pending=conf.parent/"grokbot-activate.pending"
    if present(pending):
        validate(pending)
        need(pending.read_bytes()==BUNDLE.encode(),"Nedokončená príprava inej verzie potrebuje kontrolu správcu.")
        changed={k:True for k in changed}
    elif any(changed.values()):
        put(pending,BUNDLE.encode(),0o600)
    for key,name,_ in UNITS:
        if changed[key]:
            put(sysd/name,(source/("grokbot-"+key+".unit")).read_bytes())
    if changed["b1"]:
        put(b1unit,b1data)
    ops.activate(changed,public,inside)
    if public and not present(marker):
        put(marker,(digest(public.encode())+"\n").encode(),0o600)
    pending.unlink(missing_ok=True)
    return "local_gateway_active" if public else "local_gateway_internal" if inside else "customer_https_origin_required"

def main():
    need(os.geteuid()==0 and platform.machine()=="x86_64" and sys.version_info[:2]==(3,12),"Vyžaduje Ubuntu 24.04 x86-64 a Python 3.12.")
    need(platform.freedesktop_os_release().get("ID")=="ubuntu" and platform.freedesktop_os_release().get("VERSION_ID")=="24.04","Vyžaduje Ubuntu 24.04.")
    need(Path("/opt/redimo-nexus/current").resolve(strict=True)==SOURCE,"Spustite z aktívneho vydania Nexusu.")
    os.umask(0o022)
    result=install(Path("/"),SOURCE,Linux())
    put(Path("/etc/redimo-nexus/grokbot-preparation"),(result+"\n").encode())
    print("GrokBot",result)
    if result=="customer_https_origin_required": print(STEP)
    if result=="local_gateway_internal": print(STEP_INTERNAL)
    if result=="manual_gateway_kept": print(STEP_KEPT)

if __name__=="__main__":
    try: main()
    except (OSError,ValueError,KeyError,subprocess.SubprocessError,InstallError) as e:
        print("GrokBot:",str(e) if isinstance(e,InstallError) else "Príprava lokálnej brány zlyhala. Skontrolujte vydanie a stav jednotiek.",file=sys.stderr)
        sys.exit(4)

