# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""First-use Ubuntu login. The normal device paths stay available after setup."""
import json
from pathlib import Path

from maria_owner import DatabaseUnavailable, InactiveOwner
from risk_consent import RiskOwnerRequired, unix_actor


SOCKET = Path("/run/redimo-nexus-owner-password.sock")


def read_fields(handler, fields, limit):
    sizes = handler.headers.get_all("Content-Length", [])
    if (handler.headers.get_content_type() != "application/json" or "Transfer-Encoding" in handler.headers
            or len(sizes) != 1 or not sizes[0].isascii() or not sizes[0].isdigit()
            or len(sizes[0]) > 5 or not 1 <= int(sizes[0]) <= limit):
        raise ValueError()
    value = json.loads(handler.rfile.read(int(sizes[0])).decode("utf-8"))
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError()
    return value


class BootstrapAccess:
    def __init__(self, store, sessions, consent=None, terminal=None):
        self.store = store
        self.sessions = sessions
        self.consent = consent
        self.terminal = terminal
        sessions.setup_allowed = self.allowed
        sessions.password_login_available = self.available

    def window(self):
        with self.store.cursor() as cur:
            cur.execute("SELECT instance_id,principal FROM browser_password_window")
            return cur.fetchone()

    def available(self):
        try:
            return SOCKET.is_socket() and bool(self.window())
        except (DatabaseUnavailable, InactiveOwner, OSError):
            return False

    def allowed(self, uid, instance):
        try:
            active = self.window()
            return bool(active and active["principal"] == unix_actor(uid) and active["instance_id"] == instance)
        except (DatabaseUnavailable, InactiveOwner, RiskOwnerRequired, OSError):
            return False

    def login(self, handler):
        from owner_password import verify_owner_login

        # lan_tls validates Host and Origin; the pinned desktop relay sets both.
        if not handler.https() or handler.headers.get_all("Origin") != ["https://" + handler.headers["Host"]]:
            return handler.respond(403, b"{}")
        pam = None
        try:
            active = self.window()
            if not active:
                return handler.respond(403, b"{}")
            data = read_fields(handler, {"username", "password"}, 8192)
            if not all(isinstance(v, str) and v and "\x00" not in v for v in data.values()):
                return handler.respond(400, b"{}")
            # A first-use login cannot start a second OS session ahead of personal consent.
            actor = active["principal"]
            cockpit = bool(self.terminal and self.consent and self.terminal.offered(handler)
                           and actor.rsplit(":", 1)[-1] == data["username"]
                           and self.consent.snapshot(actor)["accepted"])
            state, uid, pam = verify_owner_login(data["username"], data.pop("password"), cockpit=cockpit)
            if state == "rate_limited":
                return handler.respond(429, b"{}")
            if state == "unavailable":
                return handler.respond(503, b"{}")
            if state != "authenticated" or not uid or not self.allowed(uid, active["instance_id"]):
                return handler.respond(403, b"{}")
            token = self.sessions.setup_session(uid, active["instance_id"])
            if not token:
                return handler.respond(429, b"{}")
            if cockpit and pam:
                from browser_owner import digest
                key = digest(token)
                if self.sessions.uid_for_digest(key, require_device=True) == uid:
                    if self.terminal.bind_personal(key, uid, pam, self.sessions.remaining(key, uid)):
                        pam = None
            return handler.respond(200, json.dumps({"session": token}).encode("ascii"))
        except (ValueError, RecursionError):
            return handler.respond(400, b"{}")
        except (OSError, DatabaseUnavailable, InactiveOwner, RiskOwnerRequired):
            return handler.respond(503, b"{}")

        finally:
            if pam:
                from terminal_access import retire_personal
                retire_personal(pam)

    def manage(self, handler, finish):
        uid = handler.owner_uid()
        if uid is None:
            return handler.respond(403, b"{}")
        try:
            actor = unix_actor(uid)
            window = self.window()
            active = bool(window and window["principal"] == actor)
            verified = not handler.https() or not self.sessions.is_setup_session(handler.headers["X-Nexus-Key"])
            if finish:
                if read_fields(handler, {"confirm"}, 128)["confirm"] is not True:
                    return handler.respond(400, b"{}")
                if not verified:
                    return handler.respond(403, b"{}")
                if active:
                    with self.store.cursor() as cur:
                        cur.execute("CALL owner_finish_browser_setup(%s)", (actor,))
                        if not cur.fetchone()["closed"]:
                            return handler.respond(409, b"{}")
                active = False
            return handler.respond(200, json.dumps({"open": active, "verified_device": verified}).encode("ascii"))
        except (ValueError, RecursionError):
            return handler.respond(400, b"{}")
        except (OSError, DatabaseUnavailable, InactiveOwner, RiskOwnerRequired):
            return handler.respond(503, b"{}")
