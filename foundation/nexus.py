# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Additional terms in ADDITIONAL-TERMS.md.
"""Local single-owner catalogue. Python 3.10+."""
import maria_owner
import codex_enrollment
import antigravity_enrollment
import owner_checklists
from maria_owner import AUDIT_ACTOR, DatabaseUnavailable, InactiveOwner, OwnerStore, RecipientUnavailable, RequestConflict, SchemaNotVerified, require_active_owner
import vault_health
from owner_access import OwnerAccess
from browser_owner import BrowserSessions
import qa_workspace
from bootstrap_access import BootstrapAccess
from first_device import FirstDevice
from notifications import Notifications
from chat_goal import ChatGoal, GoalSchemaUnavailable
from owner_setup import OwnerSetup, SetupConflict, SetupSchemaUnavailable
import l0_decisions
import re
import argparse
from distribution_archive import installed_distribution
from console_assets import ASSET_LINK, public_assets, versioned_html
import datetime
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote
import provider_requests
import message_uploads
import attachment_reader
import vector_documents
import owner_overview
import subscription_calendar
import design_catalog
import project_import
import risk_consent
import terminal_access

SOURCE = Path(__file__).resolve().parent

def console_csp(terminal_origin=None):
    framing=f"frame-src {terminal_origin}; form-action {terminal_origin}" if terminal_origin else "form-action 'none'"
    return ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; "
            "media-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "+framing)

# Versioned public assets. The version of a shipped asset is the first 12 hex digits of its SHA256SUMS
# digest. Console HTML links an asset as name?v=<version>; that exact URL never changes its content and is
# cached for a year (immutable). Any other request of the asset (no v, another v, a dynamic import, fetch or
# CSS url() inside an asset) is revalidated: no-cache with the version as ETag and 304 on a match. Assets are
# never rewritten; only the HTML documents get the ?v= links. Everything else stays no-store.
ASSET_IMMUTABLE = "public, max-age=31536000, immutable"
ASSET_REVALIDATE = "no-cache"

def etag_matches(header, etag):
    if not header:
        return False
    for candidate in header.split(","):
        candidate = candidate.strip()
        if candidate == "*" or candidate.removeprefix("W/") == etag:
            return True
    return False

def asset_headers(query, digest):
    """Cache-Control and ETag of a versioned asset requested with `query` (the part after '?')."""
    version = digest[:12]
    exact = [part for part in query.split("&") if part.startswith("v=")] == ["v=" + version]
    return (ASSET_IMMUTABLE if exact else ASSET_REVALIDATE), '"' + version + '"'

def open_db(folder):
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(folder / "nexus.sqlite3")
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("BEGIN IMMEDIATE")
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            statement = ""
            for line in (SOURCE / "schema.sql").read_text(encoding="utf-8-sig").splitlines(True):
                statement += line
                if sqlite3.complete_statement(statement):
                    db.execute(statement)
                    statement = ""
        elif version != 1:
            raise ValueError("Nepodporovaná verzia databázy")
        message_uploads.sqlite_schema(db)
        attachment_reader.sqlite_schema(db)
        design_catalog.sqlite_schema(db)
        project_import.sqlite_schema(db)
        risk_consent.sqlite_schema(db,risk_consent.local_actor())
        db.commit()
    except Exception:
        db.rollback()
        raise
    return db

def connect_items(db, left, right):
    db.execute("INSERT INTO link VALUES(?,?) ON CONFLICT DO NOTHING", sorted((left,right)))

def change(db, data):
    action = data["action"]
    with db:
        if action == "message":
            return message_uploads.sqlite_post(db,data,RequestConflict)
        if action == "link":
            left, right = int(data["id"]), int(data["target"])
            connect_items(db, left, right)
            return left
        if action != "create":
            raise ValueError("Neznáma operácia")
        kind, name = data["kind"], data["name"].strip()
        parent = int(data["parent"]) if data.get("parent") else None
        if parent and (kind != "project" or not db.execute("SELECT 1 FROM item WHERE id=? AND kind='project'", (parent,)).fetchone()):
            raise ValueError("Nadradený projekt musí existovať")
        cur = db.execute("INSERT INTO item(kind,name,parent,detail) VALUES(?,?,?,?)",
                         (kind,name,parent,data.get("detail","").strip()))
        item = cur.lastrowid
        if kind == "agent":
            for related in (1,2,3):
                connect_items(db,item,related)
        if kind == "subscription":
            due = datetime.date.fromisoformat(data["due"]).isoformat()
            currency = data["currency"].strip().upper()
            if not currency.isascii() or not currency.isalpha():
                raise ValueError("Neplatná mena")
            db.execute("INSERT INTO subscription VALUES(?,?,?,?)",(item,due,int(data["minor_units"]),currency))
        return item

def state(db):
    result = {}
    for table in ("kind","item","link","message","subscription"):
        result[table] = [dict(row) for row in db.execute("SELECT * FROM "+table)]
    rows=db.execute("SELECT id,message_id,name,length(content) AS size,body_omitted FROM message_upload ORDER BY message_id,position")
    message_uploads.attach_metadata(result["message"],rows)
    return result

def prepare_manager_reports(directory):
    """Prepare the personal notices under the directory provisioned by systemd."""
    import stat
    from owner_access import tmpfs
    uid, gid = os.geteuid(), os.getegid()
    if uid == 0:
        raise PermissionError("manager status requires the console service account")
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    root = os.open(directory, flags)
    try:
        opened = Path(os.readlink(f'/proc/self/fd/{root}'))
        parent = os.fstat(root)
        if (not tmpfs(opened) or (parent.st_uid, parent.st_gid) != (uid, gid)
                or stat.S_IMODE(parent.st_mode) != 0o750):
            raise PermissionError("unsafe manager status runtime")
        try:
            os.mkdir('manager-status', 0o700, dir_fd=root)
        except FileExistsError:
            pass
        child = os.open('manager-status', flags, dir_fd=root)
        try:
            info = os.fstat(child)
            def mount_id(fd):
                fields = Path(f'/proc/self/fdinfo/{fd}').read_text(encoding='ascii').splitlines()
                return next(int(line.split()[1]) for line in fields if line.startswith('mnt_id:'))
            if (info.st_dev != parent.st_dev or mount_id(child) != mount_id(root)
                    or (info.st_uid, info.st_gid) != (uid, gid)):
                raise PermissionError("unexpected manager status directory owner or device")
            mode = stat.S_IMODE(info.st_mode)
            if mode == 0o700 and not os.listdir(child):
                # mkdir and fchmod are separate. A previous service process may have died here.
                os.fchmod(child, 0o1730)
            elif mode != 0o1730:
                raise PermissionError("unexpected manager status directory permissions")
        finally:
            os.close(child)
    finally:
        os.close(root)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=Path.home()/".local/share/nexus-foundation")
    parser.add_argument("--no-browser",action="store_true")
    parser.add_argument("--mariadb-socket", type=Path, help="Local socket for the MariaDB owner workspace")
    parser.add_argument("--owner-socket", type=Path, help="Local socket for SSH owner pairing")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    if args.owner_socket and not args.mariadb_socket:
        parser.error("--owner-socket requires --mariadb-socket")
    # R7 R6c: the mask is set before the first worker is started, so the worker never runs with a looser one.
    os.umask(0o077)
    from transcription import Dictation
    dictation = Dictation()
    # Owner's request of 8. 12.: the installed model is loaded when the service starts, not on the first press.
    dictation.status()
    access = None
    if args.owner_socket == Path('/run/redimo-nexus/owner.sock'):
        prepare_manager_reports(args.owner_socket.parent)
    store = OwnerStore(args.mariadb_socket) if args.mariadb_socket else None
    if store:
        # Reads and writes stay closed until the schema register shows that the database matches this
        # release (OwnerStore.require_schema). The service keeps running closed, tells the owner why, and
        # checks again, so a database that comes up later or an upgrade that finishes later opens it.
        schema = store.schema_status()
        if schema["state"] != "ok":
            print("Databáza nie je overená pre toto vydanie (" + schema["state"] + "): čítanie aj zápis sú zastavené. "
                  + "; ".join(schema["reasons"][:3]), file=sys.stderr, flush=True)
    onboarding = None
    if store and args.owner_socket:
        from onboarding import Onboarding
        onboarding = Onboarding(store)
        try:
            onboarding.dispatch.restart()
        except (DatabaseUnavailable,InactiveOwner,SetupConflict):
            # Legacy or temporarily unavailable schema: local notes remain usable.
            # No retained generation is permitted by a fresh dispatch object.
            pass
    db = None if store else open_db(args.data)
    goal = ChatGoal(onboarding) if onboarding else None
    setup = OwnerSetup(store, onboarding.dispatch) if onboarding else None
    notifications = Notifications(store, db, onboarding)
    catalog = design_catalog.Catalog(store,db)
    consent = risk_consent.Consent(SOURCE / 'START.md',store,db)
    def installed_owner(uid):
        try:
            consent.snapshot(risk_consent.unix_actor(uid))
            return True
        except (risk_consent.RiskOwnerRequired, DatabaseUnavailable, InactiveOwner, OSError, ValueError):
            return False
    def device_binding(uid,instance):
        try:
            with store.cursor() as cur:
                cur.execute("SELECT instance_id FROM risk_console_binding WHERE BINARY principal=BINARY %s",
                            (risk_consent.unix_actor(uid),))
                return (cur.fetchone() or {}).get("instance_id")==instance
        except (DatabaseUnavailable,InactiveOwner,risk_consent.RiskOwnerRequired,OSError):
            return False
    browser_sessions = BrowserSessions(installed_owner,device_binding)
    def terminal_authorized(session_digest):
        try:
            # The terminal accepts only device-bound sessions (every other path is refused).
            uid=browser_sessions.uid_for_digest(session_digest,require_device=True)
            if not store or uid is None:
                return False
            with store.cursor() as cur:
                require_active_owner(cur)
            return consent.snapshot(risk_consent.unix_actor(uid))["accepted"]
        except (DatabaseUnavailable,InactiveOwner,risk_consent.RiskOwnerRequired,OSError):
            return False
    terminal=terminal_access.Terminal(terminal_authorized,
        session_uid=lambda key: browser_sessions.uid_for_digest(key,require_device=True))
    if store:
        terminal.workspace.agy_allowed=antigravity_enrollment.Host(store).permitted_launch
        terminal.workspace.codex_allowed=lambda uid,g,p,c: codex_enrollment.permitted_launch(store,uid,g,p,c)
    qa = qa_workspace.Workspace(args.mariadb_socket) if store and args.owner_socket else None
    bootstrap = BootstrapAccess(store,browser_sessions,consent,terminal,qa=qa) if store else None
    first_device = FirstDevice(store,browser_sessions) if store else None
    local_principal = None if store else risk_consent.local_actor()
    key = secrets.token_urlsafe(32)
    files, asset_digests = public_assets((SOURCE / "SHA256SUMS").read_bytes())
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def respond(self,status,body,mime="application/json",download_name=None,cache="no-store",etag=None):
            self.send_response(status)
            self.send_header("Content-Type",mime + ("; charset=utf-8" if mime.startswith("text/") or mime=="application/json" else ""))
            if status!=304:
                self.send_header("Content-Length",str(len(body)))
            if download_name is not None:
                self.send_header("Content-Disposition","attachment; filename=download; filename*=UTF-8''"+quote(download_name,safe=""))
            self.send_header("Cache-Control",cache)
            if etag is not None:
                self.send_header("ETag",etag)
            # Console documents send their origin with the terminal entry POST (a
            # non-GET request under no-referrer carries Origin: null). The terminal
            # port keeps no-referrer.
            terminal_port=getattr(self.server,"nexus_terminal_port",False) is True
            self.send_header("Referrer-Policy","no-referrer" if terminal_port else "strict-origin")
            self.send_header("X-Content-Type-Options","nosniff")
            term=getattr(self.server,"terminal_origin",None) if self.path=="/" and self.local_host() else None
            self.send_header("Content-Security-Policy",console_csp(term))
            self.end_headers()
            self.wfile.write(body)
        def https(self):
            return getattr(self.server, "nexus_https", False)
        def owner_uid(self):
            authority = browser_sessions if self.https() else access
            return authority.uid(self.headers.get("X-Nexus-Key", "")) if authority else None
        def local_host(self):
            if self.https():
                # lan_tls validates Host, Origin and source network before dispatch.
                return True
            if access:
                return re.fullmatch(r"127[.]0[.]0[.]1:[0-9]{1,5}",self.headers.get("Host","")) is not None
            return self.headers.get("Host")==host
        def permitted(self):
            if access:
                return self.local_host() and self.owner_uid() is not None
            return self.headers.get("Host")==host and secrets.compare_digest(
                self.headers.get("X-Nexus-Key","").encode(),key.encode())
        def guard_owner(self, method):
            AUDIT_ACTOR.set(None)  # HTTPServer may reuse this thread for the next request
            if not self.local_host():
                self.respond(403,b'{}')
                return True
            path=self.path.partition("?")[0]
            if method=="GET" and (path in files or self.path in ("/source", "/guide-source.html")):
                return False
            # A QA bearer can only use the QA workspace. The owner session registry
            # never issues or validates its token, including on the terminal origin.
            if qa and qa.http(self,method):
                return True
            if store and not (self.path == "/browser/status" and method == "GET"):
                schema = store.schema_status()
                if schema["state"] != "ok":
                    # closed until the schema register matches this release; the console names the reason
                    self.respond(503, json.dumps({"error": "schema_unverified", "state": schema["state"]}).encode("ascii"))
                    return True
            if self.path.startswith("/browser/"):
                if not self.https() or not access:
                    self.respond(403, b"{}")
                elif self.path == "/browser/status" and method == "GET":
                    login = bool(bootstrap and bootstrap.available())
                    qa_login = bool(qa and qa.available())
                    self.respond(200, json.dumps({"available":True,"transport":"https",
                                 "first_consent":bootstrap.first_consent_offer(self) if login else None,
                                 "ubuntu_login":login or qa_login,"qa_login":qa_login}).encode("ascii"))
                elif self.path == "/browser/login" and method == "POST" and bootstrap:
                    bootstrap.login(self)
                elif self.path in ("/browser/device/request","/browser/device/claim") and method == "POST" and first_device:
                    try:
                        first_device.http(self)
                    except (DatabaseUnavailable,InactiveOwner):
                        self.respond(503,b'{"error":"device_enrollment_unavailable"}')
                elif self.path == "/browser/pair" and method == "POST":
                    try:
                        sizes = self.headers.get_all("Content-Length", [])
                        if len(sizes) != 1 or not sizes[0].isdecimal() or not 1 <= int(sizes[0]) <= 128:
                            raise ValueError()
                        if self.headers.get_content_type() != "application/json" or "Transfer-Encoding" in self.headers:
                            raise ValueError()
                        data = json.loads(self.rfile.read(int(sizes[0])))
                        if not isinstance(data, dict) or set(data) != {"code"}:
                            raise ValueError()
                        token = browser_sessions.exchange(data["code"])
                    except (ValueError, RecursionError, UnicodeError):
                        self.respond(400, b"{}")
                        return True
                    if token:
                        self.respond(200, json.dumps({"session":token}).encode())
                    else:
                        self.respond(403, b'{"error":"pairing_denied"}')
                elif self.path == "/browser/logout" and method == "POST":
                    bearer=self.headers.get("X-Nexus-Key","")
                    revoked = browser_sessions.uid(bearer, revoke=True)
                    if revoked is not None:
                        terminal.discard(terminal_access.sha(bearer),uid=revoked)
                    self.respond(200 if revoked is not None else 403, b"{}")
                else:
                    self.respond(404, b"{}")
                return True
            if self.https() and self.path == "/pair":
                self.respond(403, b"{}")
                return True
            if method=="POST" and self.path=="/pair":
                return False
            try:
                if access:
                    uid=self.owner_uid()
                    actor=risk_consent.unix_actor(uid) if uid is not None else None
                else:
                    actor=local_principal if self.permitted() else None
                if not actor:
                    raise risk_consent.RiskOwnerRequired()
                AUDIT_ACTOR.set(actor)  # audit rows of this request name the owner principal
                if self.path=="/consent" and method=="POST":
                    size=int(self.headers.get("Content-Length","0"))
                    if self.headers.get_content_type()!="application/json" or not 1<=size<=1024:
                        raise ValueError("invalid_consent")
                    state=consent.decide(actor,json.loads(self.rfile.read(size)))
                else:
                    state=consent.snapshot(actor)
                if self.path=="/consent":
                    self.respond(200,json.dumps(state).encode())
                elif not state["accepted"]:
                    self.respond(403,b'{"error":"risk_consent_required"}')
                else:
                    return False
            except risk_consent.RiskOwnerRequired:
                self.respond(403,b'{"error":"personal_owner_required"}')
            except risk_consent.RiskStale:
                self.respond(409,b'{"error":"risk_consent_stale"}')
            except (OSError,DatabaseUnavailable,sqlite3.Error):
                self.respond(503,b'{"error":"risk_store_unavailable"}')
            except (ValueError,TypeError):
                self.respond(400,b'{"error":"risk_consent_unavailable"}')
            return True

        def do_GET(self):
            if self.guard_owner("GET"):
                return
            if self.path.partition("?")[0] == "/project-repository":
                return self.repository_request("GET")
            if self.path.startswith("/terminal/"):
                return self.terminal_control()
            if self.path == "/bootstrap-access" and bootstrap:
                return bootstrap.manage(self,False)
            if self.path == "/design-catalog":
                try:
                    return catalog.handle(self,False)
                except (DatabaseUnavailable,sqlite3.Error):
                    return self.respond(503,b'{"error":"catalog_unavailable"}')
            if self.path == "/transcribe/status":
                return dictation.handle(self, bool(access and self.permitted()), "GET")
            if self.path.partition("?")[0] == "/bot-connect":
                # Bots the owner connects in the console (bot_connect.py). Same guard as /setup.
                if not access or not store or not self.permitted():
                    return self.respond(403,b"{}")
                import bot_connect
                return bot_connect.handle(self,store,self.owner_uid(),"GET")
            if not self.local_host():
                return self.respond(403,b"{}")
            if self.path.partition("?")[0] == "/checklists":
                if not access or not store or not self.permitted():
                    return self.respond(403,b"{}")
                status,result=owner_checklists.response(store,self.path.partition("?")[2])
                return self.respond(status,json.dumps(result).encode())
            if self.path == "/organization":
                if not access or not store or not self.permitted():
                    return self.respond(403,b"{}")
                try:
                    with store.cursor() as cur:
                        require_active_owner(cur)
                        cur.execute("SELECT kind,id,parent,label,thread_id FROM owner_console_organization ORDER BY kind,label,id")
                        rows=cur.fetchall()
                        for row in rows:
                            if row['thread_id'] is not None:
                                row['thread_id']=int(row['thread_id'])
                    return self.respond(200,json.dumps(rows).encode())
                except InactiveOwner:
                    return self.respond(403,b"{}")
                except DatabaseUnavailable:
                    return self.respond(503,b'{"error":"organization_unavailable"}')
            if self.path == "/l0-decisions":
                # Read-only list of L0+ proposals awaiting the owner. Decisions use owner_l0_decide.
                if not access or not store or not self.permitted():return self.respond(403,b"{}")
                try:
                    with store.cursor() as cur:
                        require_active_owner(cur)
                        pending=l0_decisions.owner_pending(cur)
                    return self.respond(200,json.dumps(pending).encode())
                except InactiveOwner:return self.respond(403,b"{}")
                except DatabaseUnavailable:return self.respond(503,b'{"error":"decisions_unavailable"}')
            if self.path in ("/owner-limits", "/owner-limits/scope"):
                if not access or not store or not onboarding or not self.permitted():
                    return self.respond(403, b"{}")
                import k9_console, k9_wallet
                uid = self.owner_uid()
                try:
                    # K9 (2001318): wallet hooks of this request; K9 checks the owner's grant on every read.
                    authorize_deepseek, grant_revision = k9_wallet.hooks(store, uid, AUDIT_ACTOR.get(),
                                                                         lambda: self.owner_uid() == uid)
                    data = owner_overview.private_vault_snapshot(store, uid, onboarding,
                        lambda: self.owner_uid() == uid, check_only=self.path.endswith("/scope"),
                        list_accounts=lambda: k9_console.handle({"action":"list"}, actor=AUDIT_ACTOR.get()),
                        authorize_deepseek=authorize_deepseek, grant_revision=grant_revision)
                    if self.owner_uid() != uid:
                        raise InactiveOwner()
                    return self.respond(200, json.dumps(data, allow_nan=False).encode())
                except InactiveOwner:
                    return self.respond(403, b"{}")
                except DatabaseUnavailable:
                    return self.respond(503, b'{"error":"database_unavailable"}')
            if self.path == "/owner-overview":
                if not access or not store or not self.permitted():return self.respond(403,b"{}")
                try:
                    data = owner_overview.snapshot(store, self.owner_uid())
                    if onboarding:
                        data["private_cards"] = True
                    return self.respond(200,json.dumps(data).encode())
                except InactiveOwner:return self.respond(403,b"{}")
                except DatabaseUnavailable:return self.respond(503,b'{"error":"database_unavailable"}')
            if self.path == "/subscription-calendar":
                if not access or not store or not self.permitted():return self.respond(403,b"{}")
                return subscription_calendar.handle(self,store,False)
            if self.path.startswith("/thread-primary?"):
                if not access or not store or not self.permitted():return self.respond(403,b"{}")
                import re
                match=re.fullmatch(r"/thread-primary\?thread=([1-9][0-9]{0,9})",self.path)
                if not match:return self.respond(400,b"{}")
                try:return self.respond(200,json.dumps(store.thread_primary(int(match[1]))).encode())
                except ValueError:return self.respond(400,b"{}")
                except InactiveOwner:return self.respond(403,b"{}")
                except SchemaNotVerified as closed:  # the check on the operation's own connection closed the store
                    return self.respond(503,json.dumps({"error":"schema_unverified","state":closed.state["state"]}).encode("ascii"))
                except DatabaseUnavailable:return self.respond(503,b'{"error":"database_unavailable"}')
            if self.path == "/manager-thread":
                if not access or not store or not self.permitted():return self.respond(403,b"{}")
                import manager_bootstrap
                try:return self.respond(200,json.dumps(manager_bootstrap.threads(store)).encode())
                except InactiveOwner:return self.respond(403,b"{}")
                except DatabaseUnavailable:return self.respond(503,b"{}")
            if self.path == "/agent-readiness":
                if not access or not onboarding or not self.permitted():
                    return self.respond(403,b"{}")
                try:
                    return self.respond(200,json.dumps(onboarding.roster()).encode())
                except InactiveOwner:
                    return self.respond(403,b"{}")
                except (DatabaseUnavailable,SetupConflict):
                    return self.respond(503,b'{"error":"readiness_unavailable"}')
            if self.path == "/vault/status":
                if not access or not store or not self.permitted():
                    return self.respond(403,b"{}")
                try:
                    with store.cursor() as cur:
                        require_active_owner(cur)
                    return self.respond(200,json.dumps(vault_health.snapshot()).encode())
                except InactiveOwner:
                    return self.respond(403,b"{}")
                except DatabaseUnavailable:
                    return self.respond(503,b'{"error":"database_unavailable"}')
            if self.path.partition("?")[0] == "/attachment":
                if not self.permitted():
                    return self.respond(403,b"{}")
                match=re.fullmatch(r"/attachment[?]id=([1-9][0-9]{0,18})",self.path)
                if not match or int(match[1])>9223372036854775807:
                    return self.respond(400,b"{}")
                try:
                    ident=int(match[1])
                    row=store.attachment(ident) if store else message_uploads.sqlite_file(db,ident)
                    if row is None:
                        return self.respond(404,b"{}")
                    return self.respond(200,row["content"],"application/octet-stream",row["name"])
                except DatabaseUnavailable:
                    return self.respond(503,b'{"error":"database_unavailable"}')
            if self.path in ("/source", "/guide-source.html"):
                try:
                    source_zip = installed_distribution(SOURCE)
                except (OSError, ValueError):
                    return self.respond(503, b'{"error":"release_source_unavailable"}')
                return self.respond(200, source_zip, "application/zip")
            asset_path = self.path.partition("?")[0]
            if asset_path in files:
                name,mime=files[asset_path]
                body=(SOURCE/name).read_bytes()
                digest=asset_digests.get(asset_path)
                if mime=="text/html":
                    # Console documents stay no-store; only their asset links gain ?v=.
                    return self.respond(200,versioned_html(body,asset_digests),mime)
                if digest is None or hashlib.sha256(body).hexdigest()!=digest:
                    # Not a shipped asset or not the released bytes: never cached.
                    return self.respond(200,body,mime)
                cache,etag=asset_headers(self.path.partition("?")[2],digest)
                if etag_matches(self.headers.get("If-None-Match"),etag):
                    return self.respond(304,b"",mime,cache=cache,etag=etag)
                return self.respond(200,body,mime,cache=cache,etag=etag)
            if asset_path == "/notifications" and self.permitted():
                try:
                    snapshot = notifications.snapshot(self.path.partition("?")[2])
                    return self.respond(200,json.dumps(snapshot).encode())
                except ValueError:
                    return self.respond(400,b"{}")
                except DatabaseUnavailable:
                    return self.respond(503,b'{"error":"database_unavailable"}')
            if self.path == "/provider-requests" and access and store and self.permitted():
                try:
                    return self.respond(200,json.dumps(provider_requests.proposals(store)).encode())
                except provider_requests.InactiveOwner:
                    return self.respond(403,b"{}")
                except DatabaseUnavailable:
                    return self.respond(503,b'{"error":"database_unavailable"}')
            if self.path == "/setup" and setup and self.permitted():
                try:
                    return self.respond(200,json.dumps(setup.snapshot()).encode())
                except SetupSchemaUnavailable:
                    return self.respond(503,b'{"error":"setup_schema_unavailable"}')
                except DatabaseUnavailable:
                    return self.respond(503,b'{"error":"database_unavailable"}')
            if self.path == "/goal" and goal and self.permitted():
                try:
                    return self.respond(200,json.dumps(goal.snapshot()).encode())
                except GoalSchemaUnavailable:
                    return self.respond(503,b'{"error":"goal_schema_unavailable"}')
                except DatabaseUnavailable:
                    return self.respond(503,b'{"error":"database_unavailable"}')
            if self.path == "/handbook" and onboarding and self.permitted():
                try:
                    return self.respond(200,json.dumps(onboarding.start_topics()).encode())
                except InactiveOwner:
                    return self.respond(403,b'{}')
                except DatabaseUnavailable:
                    return self.respond(503,b'{"error":"database_unavailable"}')
            if self.path == "/onboarding" and onboarding and self.permitted():
                try:
                    return self.respond(200,json.dumps(onboarding.status()).encode())
                except InactiveOwner:
                    return self.respond(403,b'{}')
                except SetupConflict as err:
                    return self.respond(409,json.dumps({"error":str(err)}).encode())
                except DatabaseUnavailable:
                    return self.respond(503,b'{"error":"database_unavailable"}')
            if self.path=="/state" and self.permitted():
                try:
                    snapshot = store.state(participants=bool(access and onboarding)) if store else state(db)
                    if onboarding:
                        snapshot['onboarding'] = True
                except DatabaseUnavailable:
                    return self.respond(503,b'{"error":"database_unavailable"}')
                return self.respond(200,json.dumps(snapshot).encode())
            self.respond(403,b"{}")
        def terminal_request(self,parent,origin):
            return terminal.serve(self,parent,origin)

        def terminal_control(self):
            if not self.https() or not access or not store:
                return self.respond(403,b"{}")
            if not terminal_authorized(terminal_access.sha(self.headers.get("X-Nexus-Key",""))):
                return self.respond(403,b"{}")
            return terminal.control(self)

        def repository_request(self, method):
            if not access or not store or not self.permitted():
                return self.respond(403,b'{"error":"personal_owner_required"}')
            import project_repository
            return project_repository.handle(self, method, store, SOURCE)

        def do_POST(self):
            if self.guard_owner('POST'):
                return
            if self.path.partition("?")[0] == "/project-repository":
                return self.repository_request("POST")
            if self.path.startswith("/terminal/"):
                return self.terminal_control()
            if self.path == "/bootstrap-access" and bootstrap:
                return bootstrap.manage(self,True)
            if self.path == "/project-import":
                return project_import.handle(self,catalog)
            if self.path == "/design-catalog":
                try:
                    return catalog.handle(self,True)
                except (DatabaseUnavailable,sqlite3.Error):
                    return self.respond(503,b'{"error":"catalog_unavailable"}')
            if self.path == "/subscription-calendar":
                if not access or not store or not self.permitted():return self.respond(403,b"{}")
                return subscription_calendar.handle(self,store,True)
            if self.path == "/api-key-account":
                # K9: the owner's API-key accounts. The key goes only to the K9 broker socket; it is never
                # logged, answered or stored outside the Nexus vault (k9_console.py, k9-api-key-vault.md).
                if not access or not store or not self.permitted():return self.respond(403,b"{}")
                import k9_console
                try:
                    size=int(self.headers.get("Content-Length","0"))
                except ValueError:
                    size=-1
                if not 0<size<=32000:
                    return self.respond(413,b"{}")
                try:
                    body=json.loads(self.rfile.read(size))
                except (ValueError,RecursionError):
                    body=None
                status,answer=k9_console.handle(body,actor=AUDIT_ACTOR.get())
                body=None
                return self.respond(status,json.dumps(answer,ensure_ascii=False).encode())
            if self.path == "/bot-connect":
                # The one-time address and texts exist only in this response body (bot_connect.py).
                if not access or not store or not self.permitted():
                    return self.respond(403,b"{}")
                import bot_connect
                return bot_connect.handle(self,store,self.owner_uid(),"POST")
            if self.path == "/transcribe/prepare":
                return dictation.handle(self, bool(access and self.permitted()), "PREPARE")
            if self.path == "/transcribe":
                return dictation.handle(self, bool(access and self.permitted()), "POST")
            if self.path=="/pair" and access and self.local_host():
                session=access.exchange(self.headers.get("X-Nexus-Key",""))
                if not session:
                    return self.respond(403,b"{}")
                return self.respond(200,json.dumps({"session":session}).encode())
            if self.path not in ("/antigravity-profile","/codex-profile","/change","/thread-primary","/first-assignment/prepare","/project-membership","/manager-message","/manager-thread","/vector-documents","/provider","/provider-requests","/notifications/read","/goal","/setup","/agent-draft","/attachment/inspect","/attachment/decision") or not self.permitted():
                return self.respond(403,b"{}")
            try:
                size=int(self.headers.get("Content-Length","0"))
                limit=message_uploads.MAX_REQUEST if self.path in ("/change","/agent-draft") else 32000
                if not 0<size<=limit:
                    return self.respond(413,b"{}")
                payload=json.loads(self.rfile.read(size))
                if not isinstance(payload,dict):
                    raise ValueError("Neplatná požiadavka")
                # Capture the owner's original field before routing or any server enrichment.
                owner_input = None
                if self.path == "/change" and access and store and payload.get("action") == "message":
                    uid = self.owner_uid()
                    if uid is not None:
                        principal = risk_consent.unix_actor(uid)
                        owner_input = (maria_owner.OwnerChatInput.from_request(principal, payload)
                                       or maria_owner.OwnerChatInput.from_request(principal, payload, grok=True)
                                       or maria_owner.OwnerChatInput.from_request(principal, payload, bridge="codex"))
                if size>32000 and self.path!="/agent-draft" and (self.path!="/change" or payload.get("action")!="message"):
                    return self.respond(413,b"{}")
                if self.path in ("/attachment/inspect","/attachment/decision"):
                    inspection=attachment_reader.route(store,db,self.path,payload)
                    return self.respond(200,json.dumps(inspection).encode())
                if self.path == "/antigravity-profile":
                    resume_scope = None
                    if self.https() and payload.get("action") == "list":
                        digest = terminal_access.sha(self.headers.get("X-Nexus-Key", ""))
                        if terminal_authorized(digest):
                            resume_scope = hmac.new(terminal.seed, b"antigravity-resume\0" + digest, "sha256").hexdigest()
                    return antigravity_enrollment.owner_http(self,onboarding,access,terminal.workspace if terminal else None,
                                                           payload,resume_scope=resume_scope)
                if self.path == "/codex-profile":
                    if not access or not onboarding:
                        return self.respond(403,b'{}')
                    code,result=codex_enrollment.route(onboarding,self.owner_uid(),payload,
                        terminal.workspace if payload.get("action") in ("launch_login","launch_logout") and terminal.offered(self) else None)
                    return self.respond(code,json.dumps(result).encode())
                if self.path == "/vector-documents":
                    if not access or not store:
                        return self.respond(403,b"{}")
                    try:
                        result = vector_documents.route(store,payload)
                    except (UnicodeError, ValueError) as exc:
                        code = "section_too_long" if str(exc)=="section_too_long" else "invalid_document_request"
                        return self.respond(422,json.dumps({"error":code}).encode())
                    except vector_documents.VectorUnavailable:
                        return self.respond(503,b'{"error":"index_unavailable"}')
                    return self.respond(200,json.dumps(result).encode())
                if self.path == "/agent-draft":
                    if not access or not store:
                        return self.respond(403,b"{}")
                    return self.respond(200,json.dumps(store.save_agent_draft(payload)).encode())
                if self.path == "/provider-requests":
                    if not access or not store:
                        return self.respond(403,b"{}")
                    try:
                        result=provider_requests.proposals(store,payload)
                    except provider_requests.InactiveOwner:
                        return self.respond(403,b"{}")
                    except provider_requests.InvalidProposal as exc:
                        return self.respond(422,json.dumps({"error":str(exc)}).encode())
                    return self.respond(200,json.dumps(result).encode())
                if self.path == "/setup":
                    if not setup:
                        return self.respond(403,b"{}")
                    return self.respond(200,json.dumps(setup.change(payload)).encode())
                if self.path == "/project-membership":
                    if not access or not onboarding or not store:
                        return self.respond(403,b"{}")
                    import project_membership
                    return self.respond(200,json.dumps(project_membership.handle(onboarding,payload)).encode())
                if self.path == "/first-assignment/prepare":
                    if not access or not onboarding or not store:
                        return self.respond(403,b"{}")
                    return self.respond(200,json.dumps(onboarding.prepare_first_team(payload)).encode())
                if self.path == "/thread-primary":
                    if not access or not store:return self.respond(403,b"{}")
                    return self.respond(200,json.dumps(store.thread_primary(payload.get("thread"),payload)).encode())
                if self.path == "/manager-message":
                    if not access or not onboarding or not store:
                        return self.respond(403,b"{}")
                    import manager_message
                    return self.respond(200,json.dumps(manager_message.handle(onboarding,payload)).encode())
                if self.path == "/manager-thread":
                    if not access or not store:return self.respond(403,b"{}")
                    import manager_bootstrap
                    return self.respond(200,json.dumps(manager_bootstrap.threads(store,payload)).encode())
                if self.path == "/goal":
                    if not goal:
                        return self.respond(403,b"{}")
                    return self.respond(200,json.dumps(goal.change(payload)).encode())
                if self.path == "/notifications/read":
                    return self.respond(200,json.dumps(notifications.mark_read(payload)).encode())
                if self.path == "/provider":
                    if not onboarding or not isinstance(payload,dict):
                        return self.respond(403,b"{}")
                    try:
                        # The Grok device challenge is bound to this owner session (digest of its key, memory only).
                        owner_session = hashlib.sha256(self.headers.get("X-Nexus-Key","").encode()).hexdigest()
                        result = onboarding.invoke(payload, owner_session=owner_session)
                    except provider_requests.InactiveOwner:
                        return self.respond(403,b'{}')
                    except (RuntimeError, OSError):
                        return self.respond(502,b'{"error":"provider_unavailable"}')
                    return self.respond(200,json.dumps(result).encode())
                # While messages to AI managers are off, the message field has no route: nothing is written, 404.
                # This holds with and without the MariaDB store; the code tells the console why.
                if self.path=="/change" and payload.get("action")=="message" and not maria_owner.ai_manager_messages_enabled():
                    return self.respond(404,b'{"error":"ai_messages_disabled"}')
                if self.path=="/change" and "primary_preference" in payload and ("recipients" not in payload or not store):
                    return self.respond(400,b'{"error":"invalid_preference"}')
                if "recipients" in payload and (payload.get("recipients")!=[] or store):
                    if not access or not onboarding:
                        return self.respond(403,b"{}")
                    # Disconnect and local delivery share the lifecycle lock. A retry of
                    # an already stored UUID compares its receipt without dispatching.
                    with onboarding.lock:
                        uid=self.owner_uid()
                        if uid is None:
                            return self.respond(403,b'{}')
                        if owner_input and owner_input.principal != risk_consent.unix_actor(uid):
                            return self.respond(403,b'{}')
                        saved=store.post_addressed(payload,owner_input=owner_input)
                    return self.respond(200,json.dumps(saved).encode())
                item=store.change(payload) if store else change(db,payload)
            except SetupSchemaUnavailable:
                return self.respond(503,b'{"error":"setup_schema_unavailable"}')
            except attachment_reader.MissingAttachment:
                return self.respond(404,b'{}')
            except attachment_reader.Conflict:
                return self.respond(409,b'{"error":"reader_request_conflict"}')
            except SetupConflict as err:
                # 'code' repeats the reason for clients that read it there (R324); 'error' stays.
                detail={'error':str(err),'code':str(err)}
                if getattr(err,'review_id',None):
                    detail['review_id']=err.review_id
                return self.respond(409,json.dumps(detail).encode())
            except GoalSchemaUnavailable:
                return self.respond(503,b'{"error":"goal_schema_unavailable"}')
            except DatabaseUnavailable:
                return self.respond(503,b'{"error":"database_unavailable"}')
            except InactiveOwner:
                return self.respond(403,b'{}')
            except RecipientUnavailable:
                return self.respond(409,b'{"error":"recipient_unavailable"}')
            except RequestConflict:
                return self.respond(409,b'{"error":"request_conflict"}')
            except (ValueError,TypeError,KeyError,AttributeError,sqlite3.IntegrityError,OverflowError):
                return self.respond(400,json.dumps({"error":"Skontroluj údaje, väzby a jedinečnosť názvu."}).encode())
            self.respond(200,json.dumps({"id":item}).encode())
    server_class = ThreadingHTTPServer if onboarding else HTTPServer
    with server_class(("127.0.0.1",args.port),Handler) as server:
        host="127.0.0.1:"+str(server.server_port)
        url="http://"+host+"/#"+key
        if args.owner_socket:
            access=OwnerAccess(args.owner_socket, browser_sessions, first_device)
        elif args.no_browser or not webbrowser.open(url):
            print("Otvor lokálne v prehliadači:",url,flush=True)
        try:
            import lan_tls
            from contextlib import nullcontext
            observer = nullcontext()
            if onboarding is not None:
                from agent_dispatch import maintenance
                observer = maintenance(onboarding)
            with lan_tls.listener(Handler, enabled=bool(access)), observer:
                server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if access is not None:
                access.close()
            if db is not None:
                db.close()
if __name__=="__main__":
    main()
