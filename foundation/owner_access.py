# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Issue short-lived, single-use browser tickets to members of the local owner group."""
import os
import secrets
import socketserver
import threading
import time

class OwnerAccess:
    def __init__(self, path):
        self.path = os.fspath(path)
        self.tickets = {}
        self.sessions = {}
        self.lock = threading.Lock()
        access = self

        class Issuer(socketserver.StreamRequestHandler):
            def handle(self):
                with access.lock:
                    access.prune()
                    if len(access.tickets) >= 128:
                        return
                    key = secrets.token_urlsafe(32)
                    access.tickets[key] = time.monotonic() + 60
                self.wfile.write((key+"\n").encode("ascii"))

        self.server = socketserver.UnixStreamServer(self.path, Issuer)
        os.chmod(self.path, 0o660)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def prune(self):
        now = time.monotonic()
        for table in (self.tickets,self.sessions):
            for key,expires in list(table.items()):
                if expires <= now:
                    del table[key]

    def exchange(self, ticket):
        with self.lock:
            self.prune()
            if self.tickets.pop(ticket,None) is None or len(self.sessions)>=128:
                return None
            key = secrets.token_urlsafe(32)
            self.sessions[key] = time.monotonic()+8*3600
            return key

    def valid(self,key):
        with self.lock:
            return self.sessions.get(key,0)>time.monotonic()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        os.unlink(self.path)

