# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Local adapter for the explicitly enrolled recipient. Call received only after independent intake."""
import argparse
import json
import os
import pwd
import sys
import uuid

import maria_owner


def operations(socket, action, receipt):
    import pymysql
    if not maria_owner.ai_manager_messages_enabled():
        raise PermissionError("qa_messages_disabled")
    peer = pwd.getpwuid(os.getuid()).pw_name
    with pymysql.connect(unix_socket=socket, user=peer, charset="utf8mb4", autocommit=True,
                         connect_timeout=3, read_timeout=5, write_timeout=5,
                         cursorclass=pymysql.cursors.DictCursor) as con:
        with con.cursor() as cur:
            cur.execute("SET ROLE nexus_qa_receiver")
            cur.execute("USE nexus_qa")
            if action == "ready":
                cur.execute("CALL qa_receiver_ready()")
            elif action == "pickup":
                cur.execute("CALL qa_pickup()")
            elif action == "received":
                cur.execute("CALL qa_received(%s,%s,%s)",receipt)
            else:
                raise ValueError("invalid action")
            row = cur.fetchone()
            if row:
                row.pop("received_at", None)
            return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket",default="/run/mysqld/mysqld.sock")
    commands = parser.add_subparsers(dest="action",required=True)
    commands.add_parser("ready")
    commands.add_parser("pickup")
    confirm = commands.add_parser("received")
    confirm.add_argument("request_id",type=uuid.UUID)
    confirm.add_argument("recipient_id",type=uuid.UUID)
    confirm.add_argument("receipt_id",type=uuid.UUID)
    args = parser.parse_args()
    receipt = None
    if args.action == "received":
        values = (args.request_id,args.recipient_id,args.receipt_id)
        if any(value.version != 4 for value in values):
            parser.error("Expected UUIDv4 identifiers.")
        receipt = tuple(map(str,values))
    import pymysql
    try:
        row = operations(args.socket,args.action,receipt)
    except (OSError,pymysql.MySQLError):
        print("QA operation refused or unavailable.",file=sys.stderr)
        return 1
    print(json.dumps(row))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
