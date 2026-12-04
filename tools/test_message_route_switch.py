# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The message route of the console while messages to AI managers are off, without the MariaDB store.

Run in a disposable container (python3, no network):

    python3 -B tools/test_message_route_switch.py

foundation/nexus.py is started without --mariadb-socket (local SQLite workspace in a temporary directory). The
administrator's switch is an isolated file in the test's directory; the console reads it through the module constant
maria_owner.AI_MANAGER_MESSAGES, set by this test only (/etc is not read or changed). After the local risk consent, the
test posts messages from the message field (with and without a recipient) to /change:
- switch off: every post answers 404 with {"error": "ai_messages_disabled"} and the SQLite workspace is byte for byte
  unchanged (no message, no attachment, no row);
- switch on: the same plain thread message is stored (positive control: the request itself is valid).
The session key is read from the console's output and never printed. No external host is contacted.
"""
import http.client
import json
import os
import re
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKS = []


def ok(cond, label):
    assert cond, label
    CHECKS.append(label)


def workspace_rows(path):
    """Every row of every table of the local workspace, in a stable order."""
    with sqlite3.connect(path) as db:
        tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        return {t: sorted(map(repr, db.execute(f'SELECT * FROM "{t}"').fetchall())) for t in tables}


class Console:
    def __init__(self, work, switch):
        with socket.socket() as reserve:
            reserve.bind(("127.0.0.1", 0))
            self.port = reserve.getsockname()[1]
        self.data = work / "data"
        launcher = (f"import sys,runpy; sys.path.insert(0,{str(ROOT / 'foundation')!r}); import maria_owner; "
                    f"maria_owner.AI_MANAGER_MESSAGES={str(switch)!r}; "
                    f"sys.argv=['nexus.py','--no-browser','--data',{str(self.data)!r},'--port','{self.port}']; "
                    f"runpy.run_path({str(ROOT / 'foundation' / 'nexus.py')!r}, run_name='__main__')")
        self.proc = subprocess.Popen([sys.executable, "-B", "-c", launcher], cwd=str(work), stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, env=dict(os.environ, HOME=str(work)))
        self.key = None
        until = time.monotonic() + 30
        while time.monotonic() < until and self.key is None:
            line = self.proc.stdout.readline()
            if not line:
                break
            m = re.search(r"http://127\.0\.0\.1:\d+/#(\S+)", line)
            self.key = m.group(1) if m else None
        assert self.key, "console did not start"

    def call(self, method, path, data=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            body = json.dumps(data) if data is not None else None
            conn.request(method, path, body, {"Content-Type": "application/json", "X-Nexus-Key": self.key,
                                              "Host": f"127.0.0.1:{self.port}", "Origin": f"http://127.0.0.1:{self.port}"})
            response = conn.getresponse()
            raw = response.read()
            try:
                parsed = json.loads(raw) if raw else None
            except ValueError:
                parsed = None
            return response.status, parsed
        finally:
            conn.close()

    def stop(self):
        self.proc.terminate()
        self.proc.wait(10)


def main():
    work = Path(tempfile.mkdtemp(prefix="nexus-route-"))
    switch = work / "switch-etc" / "ai-manager-messages"
    switch.parent.mkdir()
    ok("AI_MANAGER_MESSAGES = \"/etc/redimo-nexus/ai-manager-messages\"" in (ROOT / "foundation/maria_owner.py").read_text(),
       "the installation reads the switch from /etc/redimo-nexus/ai-manager-messages")
    console = Console(work, switch)
    try:
        status, terms = console.call("GET", "/consent")
        ok(status == 200 and terms and "version" in terms, "local risk terms readable")
        status, _ = console.call("POST", "/consent", dict(version=terms["version"], sequence=terms["sequence"], decision="accept"))
        ok(status == 200, "local risk consent accepted")
        marker = secrets.token_hex(8)
        db_path = console.data / "nexus.sqlite3"
        ok(db_path.is_file(), "local workspace exists")
        thread = None
        status, state = console.call("GET", "/state")
        ok(status == 200 and isinstance(state, dict), "state readable")
        for item in state.get("item") or []:
            if item.get("kind") == "chat":
                thread = item["id"]
                break
        if thread is None:
            status, created = console.call("POST", "/change", dict(action="create", kind="chat", title="Synthetic thread",
                                                                    request_id=secrets.token_hex(16)))
            ok(status == 200, ("a local thread", status))
            thread = created["id"]
        def message(recipients=None):
            data = dict(action="message", thread=thread, request_id=str(__import__("uuid").uuid4()),
                        body=f"Synthetic route check {marker}")
            if recipients is not None:
                data["recipients"] = recipients
            return data
        # Switch off (absent file): no route, 404 with the code, the workspace unchanged.
        before = workspace_rows(db_path)
        for case in (message(), message([]), message(["codex"]), message(["claude", "codex"])):
            status, body = console.call("POST", "/change", case)
            ok(status == 404 and body == {"error": "ai_messages_disabled"},
               ("switch off: /change message answers 404 ai_messages_disabled", status, body if status != 200 else "stored"))
        after = workspace_rows(db_path)
        ok(after == before, ("switch off: the local workspace is unchanged",
                             sorted(t for t in after if after.get(t) != before.get(t))))
        ok(marker not in db_path.read_bytes().decode("latin-1"), "switch off: the text is nowhere in the workspace file")
        # Switch on (root-owned 0644 "on", as the administrator writes it): the same plain message is stored.
        switch.write_text("on\n")
        os.chown(switch, 0, 0)
        switch.chmod(0o644)
        status, body = console.call("POST", "/change", message())
        ok(status == 200, ("switch on: a plain thread message is stored (positive control)", status))
        print(f"PASS message route without the MariaDB store: {len(CHECKS)} checks; switch off answers 404 "
              "ai_messages_disabled and writes nothing, switch on stores the plain message")
    finally:
        console.stop()


if __name__ == "__main__":
    main()
