# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Single-owner console transport over a local MariaDB Unix socket."""
from l0_catalog import catalogue
# Optional until the installer that publishes the version-bound pre-provisioning receipt is integrated.
try:
    from provider_bootstrap import snapshot as _provider_bootstrap
except ModuleNotFoundError as e:
    if e.name != "provider_bootstrap":
        raise
    _provider_bootstrap = None
import json
import hashlib
from dataclasses import dataclass
import os
import pwd
import re
import stat
import subprocess
import threading
import time
import uuid
from contextlib import contextmanager
import contextvars
from message_uploads import attach_metadata, message_input
from owner_setup import SetupConflict, SetupSchemaUnavailable

class InactiveOwner(PermissionError):
    pass


# Principal recorded by the audit triggers (audit-triggers.sql) for writes of the current request.
# Without it the audit row names the service account. Values never go to the audit row, only names.
AUDIT_ACTOR = contextvars.ContextVar("nexus_audit_actor", default=None)


@dataclass(frozen=True)
class OwnerChatInput:
    """Authenticated ingress for one unmodified text-only message in owner_manager_chat."""
    principal: str
    thread: int
    request_id: str
    recipients: tuple
    source_sha: bytes

    @classmethod
    def from_request(cls, principal, data, *, grok=False, bridge=None):
        # bridge="codex" (R6a-CX): like grok=True for the Codex holder bridge (primary preference allowed).
        if bridge not in (None, "codex") or (grok and bridge):
            return None
        fields = {"action", "thread", "request_id", "recipients", "body", "attachments"}
        if grok or bridge:
            fields.add("primary_preference")
        if (not principal or principal != AUDIT_ACTOR.get() or data.get("action") != "message"
                or set(data) - fields
                or data.get("attachments", []) != []):
            return None
        thread, rid = data.get("thread"), data.get("request_id")
        text, targets = data.get("body"), data.get("recipients")
        if (type(thread) is not int or thread <= 0 or not isinstance(rid, str)
                or not isinstance(text, str) or not text.strip() or len(text.strip()) > 12000
                or not isinstance(targets, list) or not 1 <= len(targets) <= 3
                or any(not isinstance(k, str) or not re.fullmatch(r"[a-z][a-z0-9]{0,15}", k) for k in targets)
                or len(set(targets)) != len(targets)):
            return None
        if grok or bridge:
            if (bridge or "grok") not in targets:
                return None
        elif set(targets) - {"claude", "codex", "grok"} or not {"claude", "codex"}.intersection(targets):
            return None
        return cls(principal, thread, rid, tuple(targets), hashlib.sha256(text.encode("utf-8")).digest())


@contextmanager
def audit_actor(principal):
    token = AUDIT_ACTOR.set(principal)
    try:
        yield
    finally:
        AUDIT_ACTOR.reset(token)


def require_active_owner(cur):
    # This first-thread view is scoped to the currently active foundation owner.
    cur.execute("SELECT id FROM owner_console_threads WHERE thread_key='first' LOCK IN SHARE MODE")
    owner = cur.fetchone()
    if owner is None:
        raise InactiveOwner()
    return owner["id"]


def connected_recipients(slots):
    # Read the same account/method predicate that gates the approved first task.
    from onboarding import Onboarding
    connected = set()
    for slot in slots:
        key = slot["provider_key"]
        for method in slot["access"].get("methods", ()):
            mode = method.get("nexus_mode")
            if mode not in slot["modes"]:
                continue
            try:
                if Onboarding.ready(key, mode, method["id"]):
                    connected.add(key)
                    break
            except (OSError, RuntimeError, subprocess.SubprocessError):
                continue
    return connected


# Messages from the owner's message field to AI managers are off unless the installation's administrator turns them
# on: a regular file owned by root, not writable by group or others, containing "on". Neither the console account nor
# an AI manager can create or change it. While off, no text for an AI manager is stored or handed over.
AI_MANAGER_MESSAGES = "/etc/redimo-nexus/ai-manager-messages"
# Contract 2001341 v5, point 5.1: the session variables of the K9 trigger, cleared after every message.
K9_CLEAR = "SET @nexus_k9_request=NULL, @nexus_k9_model=NULL"


def ai_manager_messages_enabled(path=None):
    path = AI_MANAGER_MESSAGES if path is None else path  # read at call time; a test may point it elsewhere
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return False
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            return False
        value = os.read(fd, 17)
        return len(value) <= 16 and value.strip() == b"on"
    except OSError:
        return False
    finally:
        os.close(fd)


class DatabaseUnavailable(Exception):
    pass

class RecipientUnavailable(Exception):
    pass

class RequestConflict(Exception):
    pass

class SchemaNotVerified(DatabaseUnavailable):
    """The schema register does not show that the database matches this release, so the service neither
    reads nor writes. state is the decision of OwnerStore.schema_status() ('unavailable', 'unverifiable',
    'unregistered', 'upgrade_pending' or 'incompatible')."""
    def __init__(self, state):
        super().__init__(state["state"])
        self.state = state


# Seconds between two full comparisons of the schema register with this release: while the service is closed
# it looks again soon. There is no window while it is open: every operation first compares, on its own
# connection, the database identity and a digest of the register with the ones of the last successful check
# (schema_fingerprint), so another database or a changed or missing register closes the store at once.
SCHEMA_RETRY = 5.0
SCHEMA_REFRESH = 60.0
# One statement reads the identity of the database behind a connection and every row of its schema register,
# so both come from one read view at every isolation level (R7 V3 cielená kontrola, blokujúci 2). The explicit
# LIMIT overrides sql_select_limit, and the count in the same statement proves that no row was left out
# (blokujúci 1). The digest is computed here from all rows (register_digest), not with GROUP_CONCAT, whose
# result group_concat_max_len may cut (zmiešané-1 finding 1).
SCHEMA_CHECK = ("SELECT i.instance_uuid AS instance, DATABASE() AS db, @@server_id AS server, @@datadir AS datadir,"
                " (SELECT COUNT(*) FROM schema_migration) AS units,"
                " m.unit_id, m.seq, m.file_name, m.sha256, m.kind, m.state"
                " FROM schema_migration m LEFT JOIN instance_identity i ON i.singleton=1"
                " ORDER BY m.seq, m.unit_id LIMIT 18446744073709551615")
IDENTITY_COLUMNS = ("instance", "db", "server", "datadir")
REGISTER_COLUMNS = ("unit_id", "seq", "file_name", "sha256", "kind", "state")


def register_digest(rows):
    """SHA-256 over every row and column of the register, unambiguously serialised. None without rows."""
    import hashlib
    rows = sorted(rows, key=lambda r: (int(r["seq"]), str(r["unit_id"])))
    if not rows:
        return None
    data = [[None if r[c] is None else str(r[c]) for c in REGISTER_COLUMNS] for r in rows]
    return hashlib.sha256(json.dumps(data, ensure_ascii=True, separators=(",", ":")).encode("ascii")).hexdigest()


def register_complete(rows):
    """True when the read returned as many rows as the same statement counted in the register."""
    return bool(rows) and all(r.get("units") is not None and int(r["units"]) == len(rows) for r in rows)


def fingerprint_of(rows):
    """Identity and register digest of one SCHEMA_CHECK result; None when it is empty, incomplete or mixed."""
    if not register_complete(rows):
        return None
    identities = {tuple(None if r.get(k) is None else str(r[k]) for k in IDENTITY_COLUMNS) for r in rows}
    if len(identities) != 1:
        return None
    identity = identities.pop()
    return None if None in identity else identity + (register_digest(rows),)


def schema_fingerprint(cur, rows=None):
    """Identity of the database behind this connection and a digest of its whole schema register, from one
    statement. With rows (a SCHEMA_CHECK result, the one compare() approved), from exactly these rows."""
    if rows is None:
        cur.execute(SCHEMA_CHECK)
        rows = list(cur.fetchall())
    return fingerprint_of(rows)


def single_codex_effects_available(cur):
    cur.execute("""SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE()
                   AND TABLE_NAME='manager_message_effect'""")
    return cur.fetchone() is not None


def codex_capture_skips(cur):
    """2000786: the owner's count of skipped Codex captures (owner_bridge_capture_health of unit 0101).

    Only the total and the last time; the reasons stay technical. None without the unit or without a skip."""
    cur.execute("""SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE()
                   AND TABLE_NAME='owner_bridge_capture_health'""")
    if cur.fetchone() is None:
        return None
    cur.execute("SELECT skipped,last_skipped_at FROM owner_bridge_capture_health")
    row = cur.fetchone()
    if not row or not row["skipped"] or row["last_skipped_at"] is None:
        return None
    return {"skipped": int(row["skipped"]),
            "last_skipped_at": row["last_skipped_at"].isoformat(timespec="milliseconds") + "Z"}


class OwnerStore:
    def __init__(self, socket):
        import pymysql
        self.driver = pymysql
        self.socket = os.fspath(socket)
        self.user = pwd.getpwuid(os.getuid()).pw_name
        if os.getuid() == 0:
            raise ValueError("Služba potrebuje vlastný neprivilegovaný účet systému.")
        self._schema = {"state": "unavailable", "reasons": ["schema register not checked yet"]}
        self._schema_at = None
        self._schema_lock = threading.Lock()

    def schema_status(self):
        """The service's decision on the database: only 'ok' opens reads and writes. Every other state keeps
        them closed: a database that cannot be reached ('unavailable'), a register this account cannot read
        ('unverifiable'), a schema without a register ('unregistered', made before the runner), missing units
        ('upgrade_pending') or a register that contradicts this release ('incompatible')."""
        with self._schema_lock:
            now = time.monotonic()
            wait = SCHEMA_REFRESH if self._schema["state"] == "ok" else SCHEMA_RETRY
            if self._schema_at is None or now - self._schema_at >= wait:
                try:
                    self._schema = self.schema_state()
                except DatabaseUnavailable:
                    self._schema = {"state": "unavailable", "reasons": ["database not reachable"]}
                except Exception as problem:  # any other failure of the check keeps the store closed (503, not 500)
                    self._schema = {"state": "unavailable", "reasons": ["schema check failed: " + type(problem).__name__]}
                if self._schema["state"] == "ok" and not self._schema.get("fingerprint"):
                    self._schema = {"state": "unavailable", "reasons": ["database identity not readable"]}
                self._schema_at = time.monotonic()
            return {"state": self._schema["state"], "reasons": list(self._schema["reasons"])}

    def require_schema(self):
        state = self.schema_status()
        if state["state"] != "ok":
            raise SchemaNotVerified(state)

    @contextmanager
    def cursor(self, *, read_committed=False):
        self.require_schema()
        with self._schema_lock:
            verified = self._schema.get("fingerprint")
        with self._session() as cur:
            if read_committed:
                # Set this before the first transactional read, including the schema register.
                cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            try:
                current = schema_fingerprint(cur)
            except self.driver.MySQLError:
                current = None
            if current is None or current != verified:
                # Another database or a changed or missing register: close now and check fully on the next request.
                state = {"state": "unavailable", "reasons": ["database or schema register changed since the last check"]}
                with self._schema_lock:
                    self._schema, self._schema_at = state, None
                raise SchemaNotVerified(dict(state))
            yield cur

    @contextmanager
    def _session(self):
        driver = self.driver
        try:
            connection = driver.connect(unix_socket=self.socket, user=self.user, database="nexus",
                                             charset="utf8mb4", autocommit=False, connect_timeout=3,
                                             read_timeout=8, write_timeout=8,
                                             cursorclass=driver.cursors.DictCursor)
            try:
                with connection.cursor() as cur:
                    # The collation of the nexus database and of the runner that installs its units
                    # (foundation-mariadb.sql, nexus_migrate.Database); the driver's default would differ, and
                    # literals of views and of these queries could not be compared.
                    cur.execute("SET NAMES utf8mb4 COLLATE utf8mb4_unicode_ci")
                    cur.execute("SET ROLE nexus_owner_console")
                    # one request id per transaction: all audit rows of this write share it
                    cur.execute("SET @nexus_origin='console', @nexus_actor=%s, @nexus_request_id=%s",
                                (AUDIT_ACTOR.get() or "unix:" + self.user, uuid.uuid4().hex))
                    yield cur
                connection.commit()
            finally:
                connection.close()
        except driver.MySQLError as err:
            if len(err.args)>1 and err.args[0]==1644:
                from risk_consent import RiskOwnerRequired, RiskStale
                if err.args[1]=="risk_owner_required":
                    raise RiskOwnerRequired() from None
                if err.args[1]=="risk_stale":
                    raise RiskStale() from None
            if (err.args and err.args[0] in (1142,1146,1305,1370) and
                    any(name in str(err.args[1]) for name in ('owner_console_setup','owner_change_setup','owner_require_migration'))):
                raise SetupSchemaUnavailable from None
            if err.args and err.args[0] == 1644:
                if err.args[1] in ('setup_step_required','setup_migration_required','provider_not_selected',
                                   'manager_thread_archived','manager_thread_changed','manager_connection_inactive'):
                    raise SetupConflict(err.args[1]) from None
                if err.args[1] == "primary_owner_required":
                    raise InactiveOwner from None
                if err.args[1] == "recipient_unavailable":
                    raise RecipientUnavailable from None
                if err.args[1] == "request_conflict":
                    raise RequestConflict from None
                raise ValueError("Neplatná požiadavka") from None
            raise DatabaseUnavailable from None

    def schema_state(self):
        """Compare the schema register with the units of this release (nexus_migrate.py). A register that
        this account may not read (1142) is 'unverifiable'. MariaDB gives the same answer for a table the account
        has no grant on even when it does not exist, so an installation made before the runner is 'unverifiable'
        too; 'unregistered' (1146) appears only when the account may read a register that is missing. None of them
        proves a schema this release supports. Raises DatabaseUnavailable when the database cannot be reached."""
        import nexus_migrate
        with self._session() as cur:
            try:
                cur.execute(SCHEMA_CHECK)
            except self.driver.MySQLError as err:
                if err.args and err.args[0] == 1142:
                    return {"state": "unverifiable", "reasons": ["schema register not readable by this account"]}
                if err.args and err.args[0] == 1146:
                    return {"state": "unregistered", "reasons": ["schema register missing: adopt the installation"]}
                raise
            rows = list(cur.fetchall())
        if rows and not register_complete(rows):
            return {"state": "unavailable", "reasons": ["schema register read incomplete"]}
        # The digest of the very rows compare() decides on below (R7 V3 zmiešané-1 finding 2): a register changed
        # after this read cannot be stored as verified, whatever the server's isolation level.
        fingerprint = schema_fingerprint(None, rows)
        doc, _ = nexus_migrate.load_manifest()
        reg = {r["unit_id"]: {"seq": int(r["seq"]), "file": r["file_name"], "sha256": r["sha256"],
                              "kind": r["kind"], "state": r["state"]} for r in rows}
        missing, problems = nexus_migrate.compare(doc, reg)
        if problems:
            return {"state": "incompatible", "reasons": problems}
        if missing:
            return {"state": "upgrade_pending", "reasons": ["missing unit " + u["id"] for u in missing]}
        return {"state": "ok", "reasons": [], "fingerprint": fingerprint}

    @contextmanager
    def provider_lock(self, name, *, optional=False):
        # One MariaDB session owns the lock until the native call finishes.
        # All local login, disconnect, assign and retry paths share it.
        lock_name = 'nexus.owner.provider.' + name
        with self.cursor() as cur:
            cur.execute("SELECT GET_LOCK(%s,0) AS acquired",(lock_name,))
            acquired = cur.fetchone()["acquired"] == 1
            if not acquired and not optional:
                raise SetupConflict("agent_busy")
            try:
                yield acquired
            finally:
                if acquired:
                    cur.execute("SELECT RELEASE_LOCK(%s)",(lock_name,))

    def terminal_address(self, cur, thread):
        found=set()
        for routine in ("owner_first_terminal_scope","owner_p4_terminal_address"):
            try:
                cur.execute(f"CALL {routine}(%s)",(thread,))
                row=cur.fetchone()
                while cur.nextset():
                    pass
                if row and row.get("connection_id"):
                    found.add(row["connection_id"])
            except self.driver.MySQLError as exc:
                if exc.args[0] not in (1142,1146,1305,1356,1370):
                    raise
        return (found.pop(),None) if len(found)==1 else (None,"terminal_project_session_required")

    def state(self, participants=False):
        with self.cursor() as cur:
            cur.execute("SELECT id,thread_key,title,project_name,detail FROM owner_console_threads ORDER BY id")
            rows = cur.fetchall()
            # An older schema or role has no visible coordination projection.
            cur.execute("SELECT 1 FROM information_schema.tables WHERE table_schema=DATABASE() "
                        "AND table_name='owner_console_coordination_threads' AND table_type='VIEW'")
            coordination = set()
            if cur.fetchone():
                cur.execute("SELECT thread_id FROM owner_console_coordination_threads")
                coordination = {row["thread_id"] for row in cur.fetchall()}
            live_managers = set()
            if any(row["thread_key"].startswith("mgr-") for row in rows):
                cur.execute("SELECT thread_id FROM owner_manager_thread_live")
                live_managers = {row["thread_id"] for row in cur.fetchall()}
            parents = {}
            if any(row["thread_key"].startswith("import-") for row in rows):
                cur.execute("SELECT thread_id,parent_thread FROM owner_console_project_import WHERE parent_thread IS NOT NULL")
                parents = {r["thread_id"]:r["parent_thread"] for r in cur.fetchall()}
            first = next((r["id"] for r in rows if r["thread_key"] == "first"), None)
            if first is None:
                raise DatabaseUnavailable
            view = "SELECT id,thread_id AS thread,body,submitted_at AS at,draft_for FROM owner_console_messages ORDER BY id"
            try:
                cur.execute(view)
            except self.driver.OperationalError as err:
                if err.args[0]!=1054 or 'draft_for' not in err.args[1]: raise
                cur.execute(view.replace('draft_for','NULL AS draft_for'))
            messages = list(cur.fetchall())
            cur.execute("SELECT id,message_id,name,size,body_omitted FROM owner_console_uploads ORDER BY message_id,position")
            attach_metadata(messages,cur.fetchall())
            slots = catalogue(cur)
            members = {}
            receipts = {}
            bridged_messages = {}
            capture_skips = None
            if participants:
                cur.execute("SELECT thread_id,provider_key,display_name FROM owner_console_thread_members ORDER BY thread_id,provider_key")
                rows_by_thread = cur.fetchall()
                eligible = {entry["provider_key"] for entry in rows_by_thread}
                grok_threads = self.grok_bridge_threads(cur) if "grok" in eligible else set()
                codex_threads = self.grok_bridge_threads(cur, "codex") if "codex" in eligible else set()
                capture_skips = codex_capture_skips(cur) if "codex" in eligible else None
                connected = connected_recipients([slot for slot in slots if slot["provider_key"] in eligible])
                terminal_id = self.terminal_address(cur, first)[0] if "claude" in eligible else None
                for entry in rows_by_thread:
                    if entry["thread_id"] == first and entry["provider_key"] == "claude":
                        if terminal_id is None:
                            continue
                    elif (entry["provider_key"] not in connected
                          and not (entry["provider_key"] == "grok" and entry["thread_id"] in grok_threads)
                          and not (entry["provider_key"] == "codex" and entry["thread_id"] in codex_threads)):
                        continue
                    member = {"provider_key":entry["provider_key"],"display_name":entry["display_name"]}
                    # R6a-CX: the history of a message to this manager shows the bridge's own states and answer.
                    if ((entry["provider_key"] == "grok" and entry["thread_id"] in grok_threads)
                            or (entry["provider_key"] == "codex" and entry["thread_id"] in codex_threads)):
                        member["bridge"] = True
                    members.setdefault(entry["thread_id"], []).append(member)
                cur.execute("SELECT message_id,provider_key FROM owner_console_message_recipients ORDER BY message_id,provider_key")
                for row in cur.fetchall():
                    receipts.setdefault(row["message_id"], []).append(row["provider_key"])
                # R7 F7: a message handed to a manager over the holder bridge keeps its bridge history for good. The
                # mark comes from that message's own delivery (task_id NULL: bridge_grok_delivery), never from whether
                # the thread still has the bridge today.
                for message_id, provider in self.bridge_deliveries(cur).items():
                    if receipts.get(message_id) == [provider]:
                        bridged_messages[message_id] = provider
            bot_threads = {r["id"] for r in rows if r["thread_key"] == "k7-skuska"}
            if participants and bot_threads:
                cur.execute("SELECT * FROM owner_console_bot_members ORDER BY thread_id, agent_id")
                for member in cur.fetchall():
                    thread = member.pop("thread_id")
                    member["selectable"] = bool(member["selectable"])
                    members.setdefault(thread, []).append(member)
                cur.execute("""SELECT message_id,agent_id,connection_id,provider,display_name,state
                               FROM owner_console_bot_receipts ORDER BY message_id,agent_id""")
                for row in cur.fetchall():
                    receipts.setdefault(row.pop("message_id"), []).append(row)
                cur.execute("SELECT * FROM owner_console_bot_messages")
                origins = {r.pop("id"): r for r in cur.fetchall()}
                for msg in messages:
                    if msg["id"] in origins:
                        origin = origins[msg["id"]]
                        msg["body"] = origin.pop("body")
                        msg["origin"] = origin
            if ["codex"] in receipts.values() and single_codex_effects_available(cur):
                cur.execute("""SELECT e.message_id,e.reply FROM manager_message_effect e
                               JOIN owner_console_messages visible ON visible.id=e.message_id
                               JOIN owner_console_message_recipients r ON r.message_id=e.message_id
                                   AND r.provider_key='codex'
                               WHERE NOT EXISTS (SELECT 1 FROM owner_console_message_recipients other
                                   WHERE other.message_id=e.message_id AND other.provider_key<>'codex')""")
                effects = cur.fetchall()
                delivered = {r["message_id"]:({"state":"sent","reply":r["reply"]} if r["reply"] is not None
                                               else {"state":"uncertain"}) for r in effects}
                for msg in messages:
                    if msg["id"] in delivered:
                        msg["manager_delivery"] = delivered[msg["id"]]
        for msg in messages:
            msg["recipients"] = receipts.get(msg["id"], [])
            if msg["id"] in bridged_messages:
                msg["bridge_delivery"] = bridged_messages[msg["id"]]
            msg["at"] = msg["at"].isoformat(sep=" ")
        return {"mode":"owner-mariadb","l0_providers":slots,
                **({"provider_bootstrap":_provider_bootstrap()} if _provider_bootstrap is not None else {}),"first":first,"ai_manager_messages":ai_manager_messages_enabled(),
                **({"codex_capture_skips":capture_skips} if capture_skips else {}),
                "kind":[{"code":"chat","label":"Rozhovory"},
                {"code":"project","label":"Projekty"}],
                "item":[{"id":r["id"],"kind":"chat","is_system_coordination":r["id"] in coordination,"name":r["title"],"detail":r["detail"] or r["project_name"] or "Osobný rozhovor CEO",
                         **({"archived":r["id"] not in live_managers} if r["thread_key"].startswith("mgr-") else {}),
                         **({"parent":parents[r["id"]]} if r["id"] in parents else {}),
                         **({"bot_gateway":True} if participants and r["id"] in bot_threads else {}),
                         "recipients":members.get(r["id"],[]),"project":r["project_name"] is not None} for r in rows],
                "message":messages,"link":[],"subscription":[]}

    def attachment(self, ident):
        with self.cursor() as cur:
            cur.execute("SELECT name,content FROM owner_console_download WHERE id=%s",(ident,))
            return cur.fetchone()

    def save_agent_draft(self, data):
        if set(data)-{"request_id","thread","provider","body","attachments"}:
            raise ValueError("invalid_draft")
        if not ai_manager_messages_enabled():
            raise SetupConflict("ai_messages_disabled")  # nothing is read, stored or logged
        rid = str(uuid.UUID(data["request_id"]))
        dest, provider = data["thread"], data["provider"]
        body, _ = message_input(data)
        if type(dest) is not int or not 1<=dest<=4294967295 or not isinstance(provider,str):
            raise ValueError("invalid_draft")
        with self.cursor() as cur:
            if provider not in {slot["provider_key"] for slot in catalogue(cur)}:
                raise ValueError("invalid_draft_provider")
            files = json.dumps(data.get("attachments",[]),ensure_ascii=False,separators=(",",":"))
            cur.execute("CALL owner_save_local_agent_draft(%s,%s,%s,%s,%s)",(dest,rid,body,files,provider))
            mid = cur.fetchone()["message_id"]
        return {"message_id":mid,"provider":provider,"delivery_state":"local_draft","agent_received":False}

    def thread_primary(self, thread, data=None):
        if type(thread) is not int or not 1 <= thread <= 4294967295:
            raise ValueError("invalid_thread")
        with self.cursor() as cur:
            require_active_owner(cur)
            if data is not None:
                if set(data) != {"thread","expected_revision","confirm","preferred","request_id"} or data["confirm"] is not True:
                    raise ValueError("invalid_preference")
                revision = data["expected_revision"]
                if type(revision) is not int or not 0 <= revision < 2**63:
                    raise ValueError("invalid_revision")
                provider, cid = self.primary_identity(data["preferred"]) if data["preferred"] is not None else (None,None)
                cur.execute("CALL owner_thread_primary_choose(%s,%s,%s,%s,%s,1)",
                            (thread,revision,str(uuid.UUID(str(data["request_id"]))),provider,cid))
            cur.execute("CALL owner_thread_primary_read(%s)",(thread,))
            saved = cur.fetchone()
            cur.nextset()
            choices = [{"provider":row["provider_key"],"connection_id":row["connection_id"]} for row in cur.fetchall()]
            preferred = {"provider":saved["provider_key"],"connection_id":saved["connection_id"]} if saved and saved["provider_key"] else None
            return {"thread":thread,"revision":saved["revision"] if saved else 0,"preferred":preferred,
                    "state":("available" if preferred in choices else "unavailable") if preferred else "unset","choices":choices}

    @staticmethod
    def primary_identity(target):
        if not isinstance(target,dict) or set(target)!={"provider","connection_id"}:
            raise ValueError("invalid_preference")
        provider = target["provider"]
        if not isinstance(provider,str) or not provider.isascii() or not provider.isalnum() or len(provider)>16:
            raise ValueError("invalid_provider")
        if not isinstance(target["connection_id"],str):
            raise ValueError("invalid_connection")
        return provider,str(uuid.UUID(target["connection_id"]))

    def bridge_deliveries(self, cur):
        """message id -> provider of the messages handed over the holder bridge (R7 F7). Without the view: none."""
        cur.execute("SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() "
                    "AND TABLE_NAME='owner_bridge_history'")
        if not cur.fetchone():
            return {}
        cur.execute("SELECT DISTINCT message,provider FROM owner_bridge_history "
                    "WHERE task_id IS NULL AND provider IN ('grok','codex')")
        found = {}
        for row in cur.fetchall():
            found[row["message"]] = None if row["message"] in found else row["provider"]
        return {message: provider for message, provider in found.items() if provider is not None}

    def grok_bridge_threads(self, cur, provider="grok"):
        """Threads where the provider answers through the holder bridge (Grok 0075; Codex R6a-CX, same column)."""
        try:
            if provider == "grok":
                cur.execute("SELECT thread_id FROM owner_console_thread_members WHERE provider_key='grok' AND grok_bridge_ready")
            else:
                cur.execute("SELECT thread_id FROM owner_console_thread_members WHERE provider_key=%s AND grok_bridge_ready",
                            (provider,))
            return {row["thread_id"] for row in cur.fetchall()}
        except self.driver.OperationalError as err:
            if err.args[0] != 1054 or "grok_bridge_ready" not in str(err.args[1]):
                raise
            return set()  # Pre-0075 schema.

    def post_addressed(self, data, *, owner_input=None):
        if set(data)-{"action","request_id","thread","body","attachments","recipients","primary_preference"} or data.get("action")!="message":
            raise ValueError("invalid_message")
        targets = data["recipients"]
        dest = data["thread"]
        if type(dest) is not int or not 1<=dest<=4294967295 or not isinstance(targets,list) or len(targets)>3:
            raise ValueError("invalid_recipients")
        if any(isinstance(target,dict) for target in targets):
            return self.post_bot_message(data, dest, targets)
        if (any(not isinstance(key,str) or not key.isascii() or not key.isalnum() or len(key)>16 for key in targets)
                or len(set(targets))!=len(targets)):
            raise ValueError("invalid_recipients")
        if targets and not ai_manager_messages_enabled():
            raise SetupConflict("ai_messages_disabled")  # before any database access: nothing is stored or logged
        rid = str(uuid.UUID(data["request_id"]))
        body, _ = message_input(data)
        files = json.dumps(data.get("attachments",[]),ensure_ascii=False,separators=(",",":"))
        with self.cursor() as cur:
            require_active_owner(cur)
            slots = [slot for slot in catalogue(cur) if slot["provider_key"] in targets] if targets else []
            # This context originates at the personal HTTP boundary and cannot be supplied in JSON.
            # Only a new recipient INSERT on this connection can consume the marker.
            direct = (type(owner_input) is OwnerChatInput
                      and owner_input == OwnerChatInput.from_request(AUDIT_ACTOR.get(), data)
                      and body == data["body"].strip())
            grok_direct = (type(owner_input) is OwnerChatInput
                           and owner_input == OwnerChatInput.from_request(AUDIT_ACTOR.get(), data, grok=True)
                           and body == data["body"].strip())
            grok_bridge = grok_direct and dest in self.grok_bridge_threads(cur)
            # R6a-CX: Codex through the same holder bridge. One bridged answer per message (0075 key), so Codex
            # takes the bridge only when Grok does not; otherwise it keeps its existing route.
            codex_bridge = (not grok_bridge and "codex" in targets and type(owner_input) is OwnerChatInput
                            and owner_input == OwnerChatInput.from_request(AUDIT_ACTOR.get(), data, bridge="codex")
                            and body == data["body"].strip() and dest in self.grok_bridge_threads(cur, "codex"))
            bridged = "grok" if grok_bridge else "codex" if codex_bridge else None
            online = sorted(connected_recipients([slot for slot in slots
                                                 if not (bridged and slot["provider_key"] == bridged)]))
            if bridged:
                online.append(bridged)
            # A Codex message through the holder bridge is never also captured for the reviewed route A.
            p4 = direct and not (codex_bridge and "claude" not in targets)
            cur.execute("SET @p4_direct_request=%s",(rid if p4 else None,))
            if direct and "claude" in targets and "claude" not in online and self.terminal_address(cur,dest)[0]:
                online.append("claude")
            # Contract 2001341 v5, point 5.1a: an addressee whose chat route through the owner's API key is on and
            # whose K9 place is ready may receive the message; which recipient actually goes through K9 the database
            # decides (trigger k9_chat_capture, unit 0097).
            for key in sorted(self.k9_chat_ready(cur) & set(targets)):
                if key not in online:
                    online.append(key)
            # Point 5.1: the trigger acts only for this request. The owner names no model in a message today, so the
            # account's confirmed model applies (NULL). Both are cleared after the CALL, also after an error, so a
            # connection carries nothing to the next message.
            cur.execute("SET @nexus_k9_request=%s, @nexus_k9_model=NULL", (rid,))
            try:
                if "primary_preference" in data:
                    guard=data["primary_preference"]
                    if not isinstance(guard,dict) or set(guard)!={"revision","connection_id","provider"}:
                        raise ValueError("invalid_preference")
                    provider,cid=self.primary_identity({key:guard[key] for key in ("provider","connection_id")})
                    rev=guard["revision"]
                    if targets!=[provider] or type(rev) is not int or not 1<=rev<2**63:
                        raise ValueError("invalid_preference")
                    # The confirmed terminal account is checked inside the INSERT transaction by thread-primary (0054).
                    if provider=="claude":
                        online=[provider]
                    if bridged:
                        cur.execute("SET @nexus_grok_request=%s, @nexus_grok_connection=%s", (rid, cid))
                    cur.execute("CALL owner_post_primary(%s,%s,%s,%s,%s,%s,%s,%s)",
                                (dest,rid,body,files,provider,cid,rev,json.dumps(online)))
                else:
                    if bridged:
                        cur.execute("SET @nexus_grok_request=%s", (rid,))
                    cur.execute("CALL owner_post_addressed(%s,%s,%s,%s,%s,%s)",
                                (dest,rid,body,files,json.dumps(sorted(targets)),json.dumps(online)))
                mid = cur.fetchone()["message_id"]
            except BaseException:
                # The original error stays the one the console maps; a failed clearing does not replace it.
                try:
                    cur.execute(K9_CLEAR)
                except self.driver.MySQLError:
                    pass
                raise
            cur.execute(K9_CLEAR)
        return {"id":dest,"message_id":mid,"recipients":sorted(targets),
                "delivery_state":"local_receipt" if targets else "thread_local","agent_received":False}

    def k9_chat_ready(self, cur):
        """Providers whose chat route through an API key is on (owner_api_chat_consent_state.enabled, unit 0097) and
        whose K9 place is active (owner_k9_api_slots.is_active). Before unit 0097, or without the grant, the view is
        not visible to this role and no provider is added."""
        cur.execute("SELECT COUNT(*) AS n FROM information_schema.VIEWS WHERE TABLE_SCHEMA=DATABASE() "
                    "AND TABLE_NAME IN ('owner_api_chat_consent_state','owner_k9_api_slots')")
        if cur.fetchone()["n"] != 2:
            return set()
        cur.execute("SELECT DISTINCT s.provider_key FROM owner_api_chat_consent_state c "
                    "JOIN owner_k9_api_slots s ON BINARY s.account_id=BINARY c.account_id "
                    "AND BINARY s.provider_key=BINARY c.provider_key WHERE c.enabled=1 AND s.is_active=1")
        return {row["provider_key"] for row in cur.fetchall() if isinstance(row["provider_key"], str)}

    def post_bot_message(self, data, dest, targets):
        for target in targets:
            if (not isinstance(target,dict) or set(target)!={"agent_id","connection_id"}
                    or not isinstance(target["agent_id"],str) or not re.fullmatch(r"idt_[0-9a-f]{16}",target["agent_id"])
                    or not isinstance(target["connection_id"],str) or not re.fullmatch(r"con_[0-9a-f]{16}",target["connection_id"])):
                raise ValueError("invalid_recipients")
        if len({target["agent_id"] for target in targets})!=len(targets) or "primary_preference" in data:
            raise ValueError("invalid_recipients")
        if not ai_manager_messages_enabled():
            raise SetupConflict("ai_messages_disabled")
        if data.get("attachments",[]) != []:
            raise SetupConflict("bot_attachments_unavailable")
        rid = str(uuid.UUID(data["request_id"]))
        body, _ = message_input(data)
        targets = sorted(targets,key=lambda target: target["agent_id"])
        with self.cursor() as cur:
            require_active_owner(cur)
            cur.execute("CALL owner_post_bot_message(%s,%s,%s,%s)",(dest,rid,body,json.dumps(targets)))
            mid = cur.fetchone()["message_id"]
        return {"id":dest,"message_id":mid,"recipients":targets,
                "delivery_state":"local_receipt","agent_received":False}

    def change(self, data):
        rid = str(uuid.UUID(data["request_id"]))
        with self.cursor() as cur:
            if data["action"] == "message":
                body, _ = message_input(data)
                dest = int(data["thread"])
                if not 0 < dest <= 4294967295:
                    raise ValueError("Vyber rozhovor")
                files = json.dumps(data.get("attachments",[]),ensure_ascii=False,separators=(",",":"))
                cur.execute("CALL owner_post_files(%s,%s,%s,%s)",(dest,rid,body,files))
                return dest
            if data["action"] == "create" and data.get("kind") == "project":
                title = data["name"].strip()
                if not 1 <= len(title) <= 160:
                    raise ValueError("Neplatný názov projektu")
                cur.execute("CALL owner_create_project(%s,%s)",(rid,title))
                cur.execute("SELECT id FROM owner_console_threads WHERE thread_key=%s",(rid,))
                row = cur.fetchone()
                if row is None:
                    raise DatabaseUnavailable
                return row["id"]
            raise ValueError("Nepodporovaná operácia")

