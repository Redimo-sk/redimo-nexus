#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""MCP stdio entry for an already authorized local work session; no enrollment or routing."""
import argparse
import os
import pwd
import re
import sys
import threading
import uuid

from nexus_mcp import Database, Server, ToolError, UUID_RE, _obj, lease_session


IDENTITY = {"type": "string", "minLength": 36, "maxLength": 36}
ID = {"type": "string", "pattern": "^[1-9][0-9]{0,19}$"}
CURSOR = {"type": "string", "minLength": 1, "maxLength": 57}
READ = {"connection_id": IDENTITY, "after_id": CURSOR}
ACK = {"message_id": ID, "connection_id": IDENTITY, "session_id": IDENTITY}
REPLY = {**ACK, "text": {"type": "string", "minLength": 1, "maxLength": 12000}}
MAX_ID = (1 << 64) - 1


class AddressedMessages:
    catalogue = (
        ("bridge_read", "Read one approved, explicitly addressed message. Start with after_id '0'.",
         _obj(READ, list(READ))),
        ("bridge_ack", "Confirm receipt of a previously read message.", _obj(ACK, list(ACK))),
        ("bridge_reply", "Record a text reply to an acknowledged message.", _obj(REPLY, list(REPLY))),
    )

    def __init__(self, database, session_id, connection_id):
        self.db = database
        self.session = session_id
        self.connection = connection_id
        self.shutdown = threading.Event()
        self.lock = threading.Lock()
        self.channel = database.connect()
        # A local launcher reads this non-secret descriptor from its private child pipe.
        # Only the independent registrar may authorize that exact live channel in SQL.
        self.incarnation = str(uuid.uuid4())
        try:
            row, = database.query(self.channel, "SELECT CONNECTION_ID() AS peer, GET_LOCK(%s,0) AS held",
                                  ("nexus.bridge." + self.incarnation,))
            if row["held"] != 1:
                raise ToolError("bridge_unavailable")
            self.peer = row["peer"]
        except BaseException:
            self.channel.close()
            raise

    def touch(self, name):
        pass  # Each procedure verifies the grant and current database caller in its own transaction.

    def call(self, operation, args, parameters):
        if args["connection_id"] != self.connection or args.get("session_id", self.session) != self.session:
            raise ToolError("bridge_unavailable")
        # MCP workers may run concurrently. A connection is never replaced on failure.
        with self.lock:
            return self.db.call(self.channel, operation, parameters)

    def bridge_read(self, args, cancel):
        cursor = args["after_id"]
        position = 0
        if cursor != "0":
            prefix, sep, ordinal = cursor.partition(":")
            if prefix != self.session or not sep or not re.fullmatch(r"[1-9][0-9]{0,19}", ordinal):
                raise ToolError("bridge_cursor_invalid")
            position = int(ordinal)
            if position > MAX_ID:
                raise ToolError("bridge_cursor_invalid")
        rows = self.call("bridge_read", args, (self.session, self.connection, position))
        if not rows:
            return {"message": None, "after_id": cursor}
        row, = rows
        return {"message": {"message_id": str(row["message_id"]), "text": row["text"]},
                "after_id": f"{self.session}:{row['position_id']}"}

    def record(self, name, args):
        raw = args["message_id"]
        if not re.fullmatch(r"[1-9][0-9]{0,19}", raw) or int(raw) > MAX_ID:
            raise ToolError("invalid_request")
        params = [int(raw), self.connection, self.session]
        if name == "bridge_reply":
            params.append(args["text"])
        row, = self.call(name, args, params)
        return {**row, "message_id": str(row["message_id"])}

    def bridge_ack(self, args, cancel):
        return self.record("bridge_ack", args)

    def bridge_reply(self, args, cancel):
        return self.record("bridge_reply", args)


class BridgeServer(Server):
    def initialize(self, params):
        result = super().initialize(params)
        result["instructions"] = ("Read, acknowledge and reply to manually addressed owner text in this "
                                  "authorized session. Use the returned after_id to continue reading.")
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", default="/run/mysqld/mysqld.sock")
    parser.add_argument("--connection-id", required=True)
    args = parser.parse_args()
    session = lease_session()
    if not session or not UUID_RE.fullmatch(args.connection_id) or os.getuid() == 0:
        return 2
    login = pwd.getpwuid(os.getuid()).pw_name
    tools = AddressedMessages(Database(args.socket, login), session, args.connection_id)
    print(f"bridge_peer {tools.peer} {tools.incarnation}", file=sys.stderr, flush=True)
    server = BridgeServer(tools)
    try:
        for line in sys.stdin.buffer:
            if line.strip():
                server.handle_line(line)
    finally:
        server.stop()
        with tools.lock:
            tools.channel.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
