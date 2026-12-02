# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Single-owner console transport over a local MariaDB Unix socket."""
import json
import os
import pwd
import uuid
from contextlib import contextmanager
from message_uploads import attach_metadata, message_input
from owner_setup import SetupConflict, SetupSchemaUnavailable

class DatabaseUnavailable(Exception):
    pass

class RequestConflict(Exception):
    pass

class OwnerStore:
    def __init__(self, socket):
        import pymysql
        self.driver = pymysql
        self.socket = os.fspath(socket)
        self.user = pwd.getpwuid(os.getuid()).pw_name
        if os.getuid() == 0:
            raise ValueError("Služba potrebuje vlastný neprivilegovaný účet systému.")

    @contextmanager
    def cursor(self):
        driver = self.driver
        try:
            connection = driver.connect(unix_socket=self.socket, user=self.user, database="nexus",
                                             charset="utf8mb4", autocommit=False, connect_timeout=3,
                                             read_timeout=8, write_timeout=8,
                                             cursorclass=driver.cursors.DictCursor)
            try:
                with connection.cursor() as cur:
                    cur.execute("SET ROLE nexus_owner_console")
                    yield cur
                connection.commit()
            finally:
                connection.close()
        except driver.MySQLError as err:
            if (err.args and err.args[0] in (1142,1146,1305,1370) and
                    any(name in str(err.args[1]) for name in ('owner_console_setup','owner_change_setup','owner_require_migration'))):
                raise SetupSchemaUnavailable from None
            if err.args and err.args[0] == 1644:
                if err.args[1] in ('setup_step_required','setup_migration_required'):
                    raise SetupConflict(err.args[1]) from None
                if err.args[1] == "request_conflict":
                    raise RequestConflict from None
                raise ValueError("Neplatná požiadavka") from None
            raise DatabaseUnavailable from None

    def state(self):
        with self.cursor() as cur:
            cur.execute("SELECT id,thread_key,title,project_name FROM owner_console_threads ORDER BY id")
            rows = cur.fetchall()
            first = next((r["id"] for r in rows if r["thread_key"] == "first"), None)
            if first is None:
                raise DatabaseUnavailable
            cur.execute("SELECT id,thread_id AS thread,body,submitted_at AS at FROM owner_console_messages ORDER BY id")
            messages = list(cur.fetchall())
            cur.execute("SELECT id,message_id,name,size,body_omitted FROM owner_console_uploads ORDER BY message_id,position")
            attach_metadata(messages,cur.fetchall())
        for msg in messages:
            msg["at"] = msg["at"].isoformat(sep=" ")
        return {"mode":"owner-mariadb","first":first,"kind":[{"code":"chat","label":"Rozhovory"},
                {"code":"project","label":"Projekty"}],
                "item":[{"id":r["id"],"kind":"chat","name":r["title"],"detail":r["project_name"] or "Osobný rozhovor CEO",
                         "project":r["project_name"] is not None} for r in rows],
                "message":messages,"link":[],"subscription":[]}

    def attachment(self, ident):
        with self.cursor() as cur:
            cur.execute("SELECT name,content FROM owner_console_download WHERE id=%s",(ident,))
            return cur.fetchone()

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

