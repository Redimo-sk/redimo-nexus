# SPDX-License-Identifier: AGPL-3.0-only
"""Personal terminal window metadata. The per-UID tmux service owns the actual processes."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import stat
import struct
import unicodedata

WINDOW_ID = re.compile(r"[0-9a-f]{32}")
ATTACH_HELPER = "/usr/lib/redimo-nexus/attach-personal-terminal.py"
MAX_WINDOWS = 6


class WorkspaceError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


def valid_id(value):
    return isinstance(value, str) and WINDOW_ID.fullmatch(value) is not None


def check_uid(uid):
    if type(uid) is not int or not 1000 <= uid < 2**32 - 1:
        raise WorkspaceError(403, "personal_owner_required")


class ControllerClient:
    """One bounded request to an installed, systemd-owned socket for this exact Unix account."""
    def __init__(self, directory=Path("/run/redimo-nexus-pty-control")):
        self.directory = Path(directory)

    def enrolled(self, uid):
        check_uid(uid)
        try:
            parent = self.directory.lstat()
            endpoint = (self.directory / f"{uid}.sock").lstat()
        except FileNotFoundError:
            return False
        if not (stat.S_ISDIR(parent.st_mode) and parent.st_uid == 0 and not parent.st_mode & 0o022
                and stat.S_ISSOCK(endpoint.st_mode) and endpoint.st_uid == os.geteuid()
                and endpoint.st_gid == os.getegid()
                and stat.S_IMODE(endpoint.st_mode) == 0o660):
            raise WorkspaceError(503, "terminal_service_unavailable")
        return True

    def request(self, uid, op, **args):
        if not self.enrolled(uid):
            raise WorkspaceError(503, "terminal_service_unavailable")
        with socket.socket(socket.AF_UNIX) as peer:
            peer.settimeout(8)
            peer.connect(str(self.directory / f"{uid}.sock"))
            credentials = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if credentials[1] != 0:
                raise WorkspaceError(503, "terminal_service_unavailable")
            data = json.dumps(dict(op=op, **args), separators=(",", ":")).encode("ascii")
            peer.sendall(data + b"\n")
            with peer.makefile("rb") as stream:
                raw = stream.readline(4097)
        if len(raw) > 4096 or not raw.endswith(b"\n"):
            raise WorkspaceError(503, "terminal_service_unavailable")
        try:
            result = json.loads(raw)
        except (ValueError, UnicodeError):
            raise WorkspaceError(503, "terminal_service_unavailable") from None
        if not isinstance(result, dict):
            raise WorkspaceError(503, "terminal_service_unavailable")
        if result.get("ok") is not True:
            code = result.get("error")
            if code in ("window_ended", "unknown_window", "purpose_mismatch", "window_capacity"):
                raise WorkspaceError(409, code)
            raise WorkspaceError(503, "terminal_service_unavailable")
        return result


class WorkspaceStore:
    """Private, boot-local layout. No credentials, PTY data or provider links enter this store."""
    def __init__(self, directory=Path("/run/redimo-nexus/personal-terminals"), controller=None):
        self.directory = Path(directory)
        self.codex_allowed = None
        self.agy_allowed = None
        self.controller = ControllerClient() if controller is None else controller

    def available(self, uid):
        check_uid(uid)
        if self.controller.enrolled(uid):
            return True
        if (self.directory / f"{uid}.sqlite").exists():
            # Never silently replace existing personal windows with disposable shells.
            raise WorkspaceError(503, "terminal_service_unavailable")
        return False

    @contextmanager
    def transaction(self, uid):
        check_uid(uid)
        self.directory.mkdir(mode=0o700, exist_ok=True)
        meta = self.directory.lstat()
        if (not stat.S_ISDIR(meta.st_mode) or meta.st_uid != os.geteuid()
                or stat.S_IMODE(meta.st_mode) != 0o700):
            raise WorkspaceError(503, "terminal_service_unavailable")
        db = sqlite3.connect(self.directory / f"{uid}.sqlite", timeout=10)
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("CREATE TABLE IF NOT EXISTS layout (slot INTEGER PRIMARY KEY CHECK(slot=1), "
                           "active TEXT, visible INTEGER NOT NULL, revision INTEGER NOT NULL)")
                db.execute("CREATE TABLE IF NOT EXISTS codex_windows (id TEXT PRIMARY KEY,generation TEXT NOT NULL,profile TEXT NOT NULL,command TEXT NOT NULL)")
                db.execute("CREATE TABLE IF NOT EXISTS agy_windows (id TEXT PRIMARY KEY,generation TEXT NOT NULL,profile TEXT NOT NULL,command TEXT NOT NULL,attempt TEXT NOT NULL)")
                # Closed IDs remain consumed. Their labels and purposes are removed.
                db.execute("CREATE TABLE IF NOT EXISTS windows (id TEXT UNIQUE NOT NULL, purpose TEXT, "
                           "title TEXT NOT NULL DEFAULT '', started INTEGER NOT NULL DEFAULT 0, "
                           "closed INTEGER NOT NULL DEFAULT 0)")
                if db.execute("SELECT 1 FROM layout").fetchone() is None:
                    # An explicit web service stop may clear its runtime directory while the
                    # independently managed personal PTYs continue. Reconcile from the same UID.
                    reply = self.controller.request(uid, "enumerate")
                    windows = reply.get("windows")
                    if not isinstance(windows, list) or len(windows) > MAX_WINDOWS:
                        raise WorkspaceError(503, "terminal_service_unavailable")
                    for window in windows:
                        if (not isinstance(window, dict) or not valid_id(window.get("id"))
                                or window.get("purpose") not in ("shell", "claude_manager", "claude_subscription", "codex_account", "agy_account")):
                            raise WorkspaceError(503, "terminal_service_unavailable")
                        purpose = None if window["purpose"] == "shell" else window["purpose"]
                        db.execute("INSERT INTO windows (id,purpose,started) VALUES (?,?,1)", (window["id"],purpose))
                    active = windows[0]["id"] if windows else None
                    db.execute("INSERT INTO layout VALUES (1,?,0,?)", (active,int(bool(windows))))
                yield db
        finally:
            db.close()

    @staticmethod
    def snapshot(db):
        active, visible, revision = db.execute("SELECT active, visible, revision FROM layout").fetchone()
        rows = db.execute("SELECT id,purpose,title FROM windows WHERE closed=0 ORDER BY rowid")
        return {"windows": [{"id": ident, "purpose": purpose, "title": title} for ident, purpose, title in rows],
                "active": active, "visible": bool(visible), "revision": revision}

    def read(self, uid):
        with self.transaction(uid) as db:
            return self.snapshot(db)

    @staticmethod
    def entry(db, ident):
        if not valid_id(ident):
            raise WorkspaceError(400, "invalid_window")
        row = db.execute("SELECT purpose,started FROM windows WHERE id=? AND closed=0", (ident,)).fetchone()
        if row is None:
            raise WorkspaceError(409, "unknown_window")
        return row

    def purpose(self, uid, ident):
        with self.transaction(uid) as db:
            return self.entry(db, ident)[0]

    def prepare_codex(self,uid,generation,profile,command,request_id):
        # Idempotent per explicit click. A reused/closed window never becomes a new login.
        ident=hashlib.sha256(("codex:"+str(uid)+":"+generation+":"+profile+":"+command+":"+request_id).encode("ascii")).hexdigest()[:32]
        if not self.available(uid):
            raise WorkspaceError(503,"terminal_service_unavailable")
        with self.transaction(uid) as db:
            existing=db.execute("SELECT purpose,closed FROM windows WHERE id=?",(ident,)).fetchone()
            if existing is None:
                if len(self.snapshot(db)["windows"])>=MAX_WINDOWS:
                    raise WorkspaceError(429,"window_capacity")
                db.execute("INSERT INTO windows (id,purpose) VALUES (?,'codex_account')",(ident,))
                db.execute("INSERT INTO codex_windows VALUES (?,?,?,?)",(ident,generation,profile,command))
            elif existing!=("codex_account",0):
                raise WorkspaceError(409,"window_id_used")
            db.execute("UPDATE layout SET active=?,visible=1,revision=revision+1 WHERE active IS NOT ? OR visible=0",(ident,ident))
            return {"workspace_id":ident,"workspace":self.snapshot(db)}

    def prepare_agy(self,uid,generation,profile,command,request_id,attempt):
        import uuid
        for key in (generation,profile,request_id,attempt):
            if not isinstance(key,str) or str(uuid.UUID(key))!=key: raise WorkspaceError(422,"invalid_profile_reference")
        if command not in ("login","logout"):raise WorkspaceError(422,"invalid_action")
        ident=hashlib.sha256(("agy:"+str(uid)+":"+generation+":"+profile+":"+command+":"+request_id).encode("ascii")).hexdigest()[:32]
        if not self.available(uid):raise WorkspaceError(503,"terminal_service_unavailable")
        with self.transaction(uid) as db:
            existing=db.execute("SELECT purpose,closed FROM windows WHERE id=?",(ident,)).fetchone()
            if existing is None:
                if len(self.snapshot(db)["windows"])>=MAX_WINDOWS:raise WorkspaceError(429,"window_capacity")
                db.execute("INSERT INTO windows (id,purpose) VALUES (?,'agy_account')",(ident,))
                db.execute("INSERT INTO agy_windows VALUES (?,?,?,?,?)",(ident,generation,profile,command,attempt))
            elif existing!=("agy_account",0):raise WorkspaceError(409,"window_id_used")
            db.execute("UPDATE layout SET active=?,visible=1,revision=revision+1 WHERE active IS NOT ? OR visible=0",(ident,ident))
            return {"workspace_id":ident,"workspace":self.snapshot(db)}

    def close_agy(self,uid,generation):
        with self.transaction(uid) as db:
            rows=db.execute("SELECT w.id,w.started FROM windows w JOIN agy_windows a ON a.id=w.id WHERE a.generation=? AND w.closed=0",(generation,)).fetchall()
            for ident,started in rows:
                if started:
                    try:self.controller.request(uid,"close",id=ident)
                    except WorkspaceError as denied:
                        if denied.code not in ("window_ended","unknown_window"):raise
                db.execute("UPDATE windows SET closed=1,purpose=NULL,title='' WHERE id=?",(ident,))
                db.execute("UPDATE layout SET active=(SELECT id FROM windows WHERE closed=0 ORDER BY rowid LIMIT 1),revision=revision+1 WHERE active=?",(ident,))

    def attach(self, uid, ident, expected_purpose):
        # Called only by the authenticated Cockpit WebSocket upon a valid PTY channel open.
        with self.transaction(uid) as db:
            purpose, started = self.entry(db, ident)
            if purpose != expected_purpose:
                raise WorkspaceError(409, "purpose_mismatch")
            target = purpose or "shell"
            if target=="codex_account":
                args=db.execute("SELECT generation,profile,command FROM codex_windows WHERE id=?",(ident,)).fetchone()
                if not args or not self.codex_allowed or not self.codex_allowed(uid,*args):
                    raise WorkspaceError(403,"personal_scope_unavailable")
            if target=="agy_account":
                args=db.execute("SELECT generation,profile,command,attempt FROM agy_windows WHERE id=?",(ident,)).fetchone()
                if not args or not self.agy_allowed or not self.agy_allowed(uid,*args,existing=bool(started)):raise WorkspaceError(403,"personal_scope_unavailable")
            if not started:
                if target=="agy_account":
                    result=self.controller.request(uid,"agy-window",id=ident,generation=args[0],profile=args[1],command=args[2],attempt=args[3])
                elif target=="codex_account":
                    result=self.controller.request(uid,"codex-window",id=ident,generation=args[0],profile=args[1],command=args[2])
                else:
                    result = self.controller.request(uid, "create", id=ident, purpose=target)
                if (result.get("id") != ident or result.get("purpose") != target
                        or result.get("state") not in ("created", "existing")):
                    raise WorkspaceError(503, "terminal_service_unavailable")
                db.execute("UPDATE windows SET started=1 WHERE id=?", (ident,))
        return ["/usr/bin/python3", "-I", ATTACH_HELPER, "attach-existing", ident, str(uid)]

    def change(self, uid, data):
        if not isinstance(data, dict):
            raise WorkspaceError(400, "invalid_window_action")
        action = data.get("action")
        shapes = {"create": {"id", "purpose"}, "rename": {"id", "title"}, "select": {"id"},
                  "close": {"id"}, "visibility": {"visible"}}
        if (not isinstance(action, str) or action not in shapes or set(data) != shapes[action] | {"action","revision"}
                or type(data["revision"]) is not int or data["revision"] < 0):
            raise WorkspaceError(400, "invalid_window_action")
        ident = data.get("id")
        if action != "visibility" and not valid_id(ident):
            raise WorkspaceError(400, "invalid_window")
        with self.transaction(uid) as db:
            state = self.snapshot(db)
            if state["revision"] != data["revision"]:
                raise WorkspaceError(409, "workspace_changed")
            if action == "create":
                if data["purpose"] not in (None, "claude_manager", "claude_subscription"):
                    raise WorkspaceError(400, "invalid_window_action")
                if len(state["windows"]) >= MAX_WINDOWS:
                    raise WorkspaceError(429, "window_capacity")
                if db.execute("SELECT 1 FROM windows WHERE id=?", (ident,)).fetchone():
                    raise WorkspaceError(409, "window_id_used")
                db.execute("INSERT INTO windows (id,purpose) VALUES (?,?)", (ident, data["purpose"]))
                db.execute("UPDATE layout SET active=?", (ident,))
            elif action == "visibility":
                if type(data["visible"]) is not bool or data["visible"] and not state["windows"]:
                    raise WorkspaceError(400, "invalid_window_action")
                db.execute("UPDATE layout SET visible=?", (data["visible"],))
            else:
                self.entry(db, ident)
                if action == "rename":
                    title = data["title"]
                    if (not isinstance(title, str) or len(title) > 80
                            or any(unicodedata.category(char) in ("Cc","Cf","Cs","Zl","Zp") for char in title)):
                        raise WorkspaceError(400, "invalid_window_title")
                    db.execute("UPDATE windows SET title=? WHERE id=?", (title, ident))
                elif action == "select":
                    db.execute("UPDATE layout SET active=?", (ident,))
                else:
                    # An interrupted create may have reached tmux before SQLite committed.
                    try:
                        result = self.controller.request(uid, "close", id=ident)
                        if result.get("state") != "closed" or result.get("id") != ident:
                            raise WorkspaceError(503, "terminal_service_unavailable")
                    except WorkspaceError as denied:
                        if denied.code != "unknown_window":
                            raise
                    db.execute("UPDATE windows SET closed=1,purpose=NULL,title='' WHERE id=?", (ident,))
                    if state["active"] == ident:
                        db.execute("UPDATE layout SET active=(SELECT id FROM windows WHERE closed=0 ORDER BY rowid LIMIT 1)")
                    db.execute("UPDATE layout SET visible=0 WHERE active IS NULL")
            db.execute("UPDATE layout SET revision=revision+1")
            return self.snapshot(db)
