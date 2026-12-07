# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Volatile browser pairing tied to the installed, personally logged-in console owner."""
import base64
import ctypes
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import subprocess
import sys
import threading
import time

CODE_TTL = 300
SESSION_TTL = 8 * 3600
SOCKET = "/run/redimo-nexus/owner.sock"
ALPHABET = re.compile(r"[A-Z2-7]{26}")
SESSION = re.compile(r"[A-Za-z0-9_-]{43}")


def elapsed():
    # Include suspended time. A service restart discards every browser capability.
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def logind_session(pid):
    library = ctypes.CDLL("libsystemd.so.0")
    result = ctypes.c_void_p()
    if library.sd_pid_get_session(pid, ctypes.byref(result)) < 0:
        return None
    try:
        session = ctypes.string_at(result).decode("ascii")
    finally:
        ctypes.CDLL(None).free(result)
    if not re.fullmatch(r"[a-zA-Z0-9]{1,32}", session):
        return None
    fields = ("User", "Type", "Class", "Remote", "Active", "TTY", "Leader", "Service", "RemoteHost")
    output = subprocess.run(
        ["/usr/bin/loginctl", "--no-pager", "show-session", session,
         *["--property=" + name for name in fields]],
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=2,
    ).stdout.decode("ascii")
    return dict(line.split("=", 1) for line in output.splitlines())


def local_owner_terminal(pid, uid):
    """Check kernel peer, logind/PAM session owner, foreground TTY and device."""
    try:
        if uid == 0:
            return False
        session = logind_session(pid)
        if not session or any(session.get(k) != v for k, v in
                {"User":str(uid), "Type":"tty", "Remote":"no", "Active":"yes", "Class":"user"}.items()):
            return False
        tty = session["TTY"]
        if not re.fullmatch(r"(?:tty[1-9][0-9]*|tty(?:S|AMA)[0-9]+|hvc[0-9]+)", tty):
            return False
        device = (Path("/sys/class/tty") / tty / "dev").read_text().strip()
        major, minor = map(int, device.split(":"))
        for candidate in (str(pid), session["Leader"]):
            if not candidate.isdecimal():
                return False
            proc = Path("/proc") / candidate
            fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
            if (proc / "loginuid").read_text().strip() != str(uid):
                return False
            if int(fields[4]) != os.makedev(major, minor):
                return False
            if candidate == str(pid) and (fields[2] != fields[5] or int(fields[5]) <= 0):
                return False
        return True
    except (OSError, KeyError, ValueError, UnicodeError, IndexError, subprocess.SubprocessError):
        return False


def ssh_owner_terminal(pid, uid):
    """Manual issue from the installed owner's interactive OpenSSH PAM session."""
    try:
        if uid <= 0:
            return False
        session = logind_session(pid)
        if not session or any(session.get(k) != v for k,v in
                {"Service":"sshd", "Remote":"yes", "Active":"yes",
                 "Class":"user", "User":str(uid)}.items()):
            return False
        if session["Type"] != "tty":
            return False
        cfg = json.loads(Path("/etc/redimo-nexus/lan.json").read_bytes())
        subnet = ipaddress.IPv4Network(cfg["clients"])
        private = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")  # check-public: allow private-ip (RFC 1918 address ranges)
        if (not any(subnet.subnet_of(ipaddress.IPv4Network(n)) for n in private)
                or ipaddress.ip_address(session["RemoteHost"]) not in subnet):
            return False
        leader = int(session["Leader"])
        proc = Path("/proc") / str(pid)
        fields = (proc/"stat").read_text().rsplit(")",1)[1].split()
        device = int(fields[4])
        major = os.major(device)
        if major not in range(136,144) or fields[2] != fields[5] or int(fields[5]) <= 0:
            return False
        number = (major-136)*256 + os.minor(device)
        tty = "pts/"+str(number)
        if session["TTY"] not in (tty, "/dev/"+tty):
            return False
        info = (Path("/dev")/tty).stat()
        if not stat.S_ISCHR(info.st_mode) or info.st_rdev != device or info.st_uid != uid:
            return False
        # Follow the real peer up to logind's PAM leader. All descendants must
        # keep the login identity. In particular a sudo/su intermediary is refused.
        seen = set()
        while pid > 1 and pid not in seen and len(seen) < 64:
            seen.add(pid)
            proc = Path("/proc")/str(pid)
            if (proc/"loginuid").read_text().strip() != str(uid):
                return False
            if pid == leader:
                return True
            status = (proc/"status").read_text()
            user_ids = re.search(r"^Uid:\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)$",status,re.M)
            if not user_ids or any(int(v) != uid for v in user_ids.groups()):
                return False
            fields = (proc/"stat").read_text().rsplit(")",1)[1].split()
            pid = int(fields[1])
        return False
    except (OSError, KeyError, TypeError, ValueError, UnicodeError, IndexError, subprocess.SubprocessError):
        return False


def eligible_terminal(pid, uid, manual_issue):
    return local_owner_terminal(pid,uid) or (manual_issue and ssh_owner_terminal(pid,uid))


def digest(value):
    return hashlib.sha256(value.encode("ascii")).digest()


class BrowserSessions:
    def __init__(self, owner_check, device_binding_check=None):
        self.owner_check = owner_check
        self.device_binding_check = device_binding_check
        self.device_bindings = {}
        self.lock = threading.Lock()
        self.pending = None
        self.sessions = {}
        self.setup_sessions = set()
        self.password_login_available = None
        self.setup_allowed = None
        self.remembered = None  # Installed by the database-backed personal device service.
        self.failures = 0
        self.window = 0

    def console_action(self, mode, pid, uid):
        if not eligible_terminal(pid, uid, mode == b"BROWSER_ISSUE\n") or not self.owner_check(uid):
            return None
        offer = mode == b"BROWSER_OFFER\n"
        use_password = offer and self.password_login_available and self.password_login_available()
        with self.lock:
            if mode == b"BROWSER_REVOKE\n":
                self.pending = None
                self.sessions.clear()
                self.device_bindings.clear()
                if self.remembered:
                    self.remembered.forget(uid, None)
                return "OK"
            if offer:
                now = elapsed()
                if ((self.pending and self.pending[1] > now)
                        or any(expiry > now for expiry, _ in self.sessions.values())
                        or (now - self.window < 60 and self.failures >= 15)):
                    return "SKIP"
                if use_password:
                    return "PASSWORD_LOGIN"
            elif mode != b"BROWSER_ISSUE\n":
                return None
            code = base64.b32encode(secrets.token_bytes(16)).decode("ascii").rstrip("=")
            self.pending = (digest(code), elapsed() + CODE_TTL, uid)
            if not offer:
                self.failures = 0
                self.window = elapsed()
            return code

    def exchange(self, code, enroll=None):
        with self.lock:
            now = elapsed()
            if now - self.window >= 60:
                self.window, self.failures = now, 0
            if self.failures >= 15:
                return None
            if not isinstance(code, str) or not ALPHABET.fullmatch(code) or not self.pending:
                self.failures += 1
                return None
            hashed, expiry, uid = self.pending
            if expiry <= now or not secrets.compare_digest(hashed, digest(code)):
                self.failures += 1
                return None
            self.pending = None
            if not self.owner_check(uid):
                return None
            binding = enroll(uid) if enroll else None
            return self._session(uid,now,binding)

    def device_session(self,uid,instance):
        with self.lock:
            return self._session(uid,elapsed(),instance)

    def setup_session(self,uid,instance):
        with self.lock:
            token = self._session(uid, elapsed(), instance)
            if token:
                self.setup_sessions.add(digest(token))
            return token

    def is_setup_session(self,token):
        with self.lock:
            return digest(token) in self.setup_sessions

    def _session(self,uid,now,instance=None):
        self.sessions = {key: pair for key,pair in self.sessions.items() if pair[0] > now}
        self.setup_sessions.intersection_update(self.sessions)
        self.device_bindings = {k:v for k,v in self.device_bindings.items() if k in self.sessions}
        if len(self.sessions) >= 16:
            return None
        token = secrets.token_urlsafe(32)
        key = digest(token)
        self.sessions[key] = (now + SESSION_TTL, uid)
        if instance is not None:
            self.device_bindings[key] = instance
        return token

    def uid(self, token, revoke=False):
        if not isinstance(token, str) or not SESSION.fullmatch(token):
            return None
        return self.uid_for_digest(digest(token), revoke=revoke)

    def remaining(self, key, uid):
        """Upper bound on a subordinate grant, measured on the session's own clock."""
        with self.lock:
            entry = self.sessions.get(key)
            return max(0, entry[0] - elapsed()) if entry and entry[1] == uid else 0

    def uid_for_digest(self, key, *, revoke=False, require_device=False):
        """Internal lease check; no secondary component needs the browser bearer.

        require_device: only a session issued with a device binding counts (the terminal);
        a session without one (console pairing code, instance=None) is refused."""
        with self.lock:
            entry = self.sessions.get(key)
            if entry is None:
                return None
            instance=self.device_bindings.get(key)
            bootstrap = key in self.setup_sessions
            if revoke or entry[0] <= elapsed():
                del self.sessions[key]
                self.device_bindings.pop(key,None)
                self.setup_sessions.discard(key)
            if revoke and entry[0]>elapsed() and isinstance(instance,tuple) and self.remembered:
                if not self.remembered.valid(entry[1],instance):
                    return None
                self.remembered.forget(entry[1],instance[1])
                return entry[1]
        if bootstrap and (not self.setup_allowed or not self.setup_allowed(entry[1],instance)):
            return None
        if require_device and not instance:
            return None
        if isinstance(instance,tuple):
            if not self.remembered or not self.remembered.valid(entry[1],instance):
                return None
            instance=instance[0]
        if instance and (not self.device_binding_check or not self.device_binding_check(entry[1],instance)):
            return None
        return entry[1] if entry[0] > elapsed() else None


def refresh_owner_group():
    # setup may have just added this personal account to nexus-owners. Consult NSS;
    # never request another group's password or rely on environment/user input.
    import grp
    import pwd
    group = grp.getgrnam("nexus-owners")
    user = pwd.getpwuid(os.getuid())
    actual = set(os.getgroups()) | {os.getegid()}
    if group.gr_gid not in actual and group.gr_gid in os.getgrouplist(user.pw_name, user.pw_gid):
        command = "/usr/bin/python3 -I -B /opt/redimo-nexus/current/browser_owner.py offer"
        os.execve("/usr/bin/sg", ["sg", group.gr_name, "-c", command],
                  {"PATH":"/usr/bin:/bin", "LC_ALL":"C.UTF-8"})


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in ("offer", "issue", "revoke"):
        raise SystemExit("Použitie: browser_owner.py offer | issue | revoke")
    action = sys.argv[1]
    offer = action == "offer"
    if (os.getuid() != os.geteuid() or not all(os.isatty(fd) for fd in (0, 1, 2))
            or not eligible_terminal(os.getpid(), os.getuid(), action == "issue")):
        if offer:
            return
        if action == "issue":
            raise SystemExit("Prihláste sa ako vlastník na konzole Ubuntu alebo do interaktívnej SSH relácie z povolenej siete.")
        raise SystemExit("Prihláste sa osobne na miestnej konzole Ubuntu ako vlastník inštalácie.")
    try:
        if offer:
            if not Path("/etc/redimo-nexus/lan.json").is_file():
                return
            refresh_owner_group()
        with open("/dev/tty", "w", encoding="utf-8") as terminal, socket.socket(socket.AF_UNIX) as client:
            client.settimeout(8)
            client.connect(SOCKET)
            client.sendall({"issue":b"BROWSER_ISSUE\n", "offer":b"BROWSER_OFFER\n",
                            "revoke":b"BROWSER_REVOKE\n"}[action])
            with client.makefile("rb") as wire:
                value = wire.readline(100).decode("ascii").strip()
            if offer and value == "PASSWORD_LOGIN":
                print("Nexus · V overenom prehliadači na notebooku zadajte používateľské meno vlastníka a jeho heslo Ubuntu.",
                      "Ak používate účet bez hesla, na tejto konzole si vyžiadajte kód príkazom nexus-pripojit.",
                      sep="\n", file=terminal)
            elif action != "revoke" and ALPHABET.fullmatch(value):
                print("Nexus · Do poľa Jednorazový párovací kód v prehliadači zadajte (platí 5 minút):",
                      value, file=terminal)
            elif action == "revoke" and value == "OK":
                print("Relácie prehliadača a párovací kód boli odvolané.", file=terminal)
            elif not offer:
                raise ValueError()
    except (OSError, ValueError, KeyError):
        if not offer:
            raise SystemExit("Vydanie alebo odvolanie odmietnuté. Overte lokálne prihlásenie vlastníka a službu Nexus.")


if __name__ == "__main__":
    main()
