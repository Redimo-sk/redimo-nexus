# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Local adapter for the explicitly enrolled recipient. Call received only after independent intake.

The receipt identifier is created here, in the recipient's own process, never by the caller. It is stored
atomically under the recipient's home directory, so a repeated call for the same request reuses it."""
import argparse
import json
import os
import pwd
import stat
import sys
import uuid

import maria_owner

RECEIPT_SOURCE = "qa_receiver"


class ReceiptStoreError(Exception):
    """The local receipt store is missing, unsafe or holds an invalid value."""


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


RECEIPT_PATH = (".local", "state", "redimo-nexus-qa", "receipts")


def receipt_dir():
    """Receipt store of the effective user: <home>/.local/state/redimo-nexus-qa/receipts."""
    return os.path.join(pwd.getpwuid(os.getuid()).pw_dir, *RECEIPT_PATH)


def _private_dir(path):
    """Create the store below the home directory. Shared levels must not be writable by others, own levels are 0700."""
    uid = os.getuid()
    home = os.path.dirname(path)
    for _ in RECEIPT_PATH[1:]:
        home = os.path.dirname(home)
    current = home
    for depth, name in enumerate(RECEIPT_PATH):
        current = os.path.join(current, name)
        try:
            os.mkdir(current, 0o700)
        except FileExistsError:
            pass
        st = os.lstat(current)
        forbidden = 0o077 if depth >= 2 else 0o022
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != uid or st.st_mode & forbidden:
            raise ReceiptStoreError("receipt_store_unsafe")
    return path

def _canonical_v4(value):
    try:
        parsed = uuid.UUID(value)
    except (ValueError, TypeError, AttributeError):
        return False
    return parsed.version == 4 and str(parsed) == value


def stable_receipt(request_id, recipient_id):
    """Return (receipt_id, created). The first call creates an UUIDv4; later calls return the same value."""
    directory = _private_dir(receipt_dir())
    path = os.path.join(directory, f"{request_id}.{recipient_id}")
    candidate = str(uuid.uuid4())
    temporary = os.path.join(directory, f".{request_id}.{recipient_id}.{uuid.uuid4().hex}")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        try:
            os.write(fd, (candidate + "\n").encode("ascii"))
            os.fsync(fd)
        finally:
            os.close(fd)
        try:
            os.link(temporary, path)
            created = True
        except FileExistsError:
            created = False
    finally:
        os.unlink(temporary)
    if created:
        dirfd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(dirfd)
        finally:
            os.close(dirfd)
        return candidate, True
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ReceiptStoreError("receipt_store_unsafe")
        raw = os.read(fd, 64)
    finally:
        os.close(fd)
    value = raw.decode("ascii", "replace").strip()
    if not _canonical_v4(value):
        raise ReceiptStoreError("receipt_store_invalid")
    return value, False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket",default="/run/mysqld/mysqld.sock")
    commands = parser.add_subparsers(dest="action",required=True)
    commands.add_parser("ready")
    commands.add_parser("pickup")
    confirm = commands.add_parser("received")
    confirm.add_argument("request_id",type=uuid.UUID)
    confirm.add_argument("recipient_id",type=uuid.UUID)
    args = parser.parse_args()
    receipt = None
    created = None
    if args.action == "received":
        values = (args.request_id,args.recipient_id)
        if any(value.version != 4 for value in values):
            parser.error("Expected UUIDv4 identifiers.")
        request_id, recipient_id = map(str, values)
        try:
            receipt_id, created = stable_receipt(request_id, recipient_id)
        except (OSError, ReceiptStoreError):
            print("QA receipt store refused or unavailable.",file=sys.stderr)
            return 1
        receipt = (request_id, recipient_id, receipt_id)
    import pymysql
    try:
        row = operations(args.socket,args.action,receipt)
    except (OSError,pymysql.MySQLError):
        print("QA operation refused or unavailable.",file=sys.stderr)
        return 1
    if receipt is not None:
        if not row or (row.get("request_id"), row.get("recipient_id"), row.get("receipt_id")) != receipt:
            print("QA operation refused or unavailable.",file=sys.stderr)
            return 1
        row = dict(request_id=receipt[0], recipient_id=receipt[1], receipt_id=receipt[2],
                   receipt_source=RECEIPT_SOURCE, receipt_created=created)
    print(json.dumps(row))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())