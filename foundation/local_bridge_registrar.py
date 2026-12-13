# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Internal hook for the trusted owner of BOTH original child handles. No listener or CLI.

The caller supplies context from the original authenticated gateway launch, never an MCP request,
remote PID, user-supplied subprocess, command, path, environment or connection descriptor.
No executable is launched by this component. The deployment has to provide this process boundary.
"""
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
import os
import pwd
import re
import select
import stat
import subprocess
import threading
import time
import uuid

REGISTRAR = "nexus-bridge-registrar"
GROK_REGISTRAR = "nexus-grok-bridge-registrar"
GROK_AUTHORITY = "selected-project-manager"
DB_SOCKET = "/run/mysqld/mysqld.sock"
PEER = re.compile(rb"bridge_peer ([1-9][0-9]{0,19}) ([a-f0-9-]{36})\n")
UID_RE = re.compile(r"Uid:\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)")
class Unavailable(Exception):
    pass

@dataclass(frozen=True)
class ApprovedStart:
    """Authenticated launch context from the trusted caller; this record is not an authenticator."""
    provider: str
    authority: str
    owner: int
    connection: str
    generation: int
    project: int
    thread: int
    holder: str
    worker: str
    session: str

def valid_uuid(text):
    try: return isinstance(text,str) and str(uuid.UUID(text))==text
    except (ValueError,TypeError): return False

def unavailable():
    raise Unavailable("bridge_unavailable")

def watch_child(stack,child,uid):
    if type(child) is not subprocess.Popen or child.poll() is not None:
        unavailable()
    fd=os.pidfd_open(child.pid)
    stack.callback(os.close,fd)
    with open(f"/proc/{child.pid}/status",encoding="ascii") as f:
        rows=f.read().splitlines()
    parent=next((x for x in rows if x.startswith("PPid:")),"")
    ids=next((UID_RE.fullmatch(x) for x in rows if x.startswith("Uid:")),None)
    if not ids or not all(int(n)==uid for n in ids.groups()) or parent.split()[-1:]!=[str(os.getpid())]:
        unavailable()
    if select.select([fd],[],[],0)[0]:
        unavailable()
    return fd

def handshake(child,deadline):
    if child.stderr is None or not stat.S_ISFIFO(os.fstat(child.stderr.fileno()).st_mode): unavailable()
    data=b""
    while len(data)<72:
        left=deadline-time.monotonic()
        if left<=0 or not select.select([child.stderr],[],[],left)[0]: unavailable()
        piece=os.read(child.stderr.fileno(),1)  # Leave all subsequent diagnostics to the launcher.
        if not piece: unavailable()
        data+=piece
        if b"\n" in data: break
    m=PEER.fullmatch(data)
    if not m: unavailable()
    inc=m[2].decode("ascii"); peer=int(m[1])
    if not valid_uuid(inc) or peer>2**64-1: unavailable()
    return peer,inc

def _connect(sock, user=REGISTRAR):
    import pymysql
    return pymysql.connect(unix_socket=sock,user=user,database="nexus",autocommit=True,
                           connect_timeout=3,read_timeout=4,write_timeout=4)


def binding_key(provider, holder):
    """DB binding login of a bridged provider: one Unix holder, one binding per provider.

    task_agent_binding.login_name is the primary key, so the holder's own Claude seat keeps the
    bare Unix login while a bridged provider of the same holder binds `<holder>-<provider>`.
    The Unix identity checks below always use the real holder account."""
    if provider not in ("grok", "codex") or not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", holder):
        unavailable()
    return f"{holder}-{provider}"


def grok_context(holder, connection, thread, provider="grok"):
    with _connect(DB_SOCKET, GROK_REGISTRAR) as db, db.cursor() as cur:
        cur.execute("CALL bridge_grok_context(%s,%s,%s)", (binding_key(provider, holder), connection, thread))
        rows = cur.fetchmany(2)
        while cur.nextset():
            pass
    if not rows:
        raise BindingGone("bridge_unavailable")
    if len(rows) != 1:
        unavailable()
    generation, owner, project, agent, mode = rows[0]
    return dict(v=1, session=str(uuid.uuid4()), connection=connection, generation=generation,
                owner=owner, project=project, thread=thread, agent=agent, mode=mode)


class BindingGone(Unavailable):
    """R6a-CX: the registrar answered and the pinned binding no longer exists (the owner ended it)."""


class HolderMismatch(Unavailable):
    """bridge_grok_holder names another holder (or none) than this launcher's /etc configuration."""


def grok_assignment(holder, provider="grok"):
    """R2-P132: the one current assignment of a holder without a pinned connection, or None.

    The holder itself always comes from the root-owned launcher configuration; the database only names the
    connection and the system thread. A different holder in bridge_grok_holder raises HolderMismatch."""
    import pymysql
    try:
        with _connect(DB_SOCKET, GROK_REGISTRAR) as db, db.cursor() as cur:
            cur.execute("CALL bridge_grok_context(%s,NULL,NULL)", (binding_key(provider, holder),))
            rows = cur.fetchmany(2)
            while cur.nextset():
                pass
    except pymysql.err.OperationalError as problem:  # SIGNAL SQLSTATE 45000 arrives as 1644
        if problem.args[:2] == (1644, "holder_mismatch"):
            raise HolderMismatch() from None
        raise
    if not rows:
        return None
    if len(rows) != 1:
        unavailable()
    generation, owner, project, agent, mode, connection, thread = rows[0]
    if not valid_uuid(connection) or type(thread) is not int or thread < 1:
        unavailable()
    return dict(v=1, session=str(uuid.uuid4()), connection=connection, generation=generation,
                owner=owner, project=project, thread=thread, agent=agent, mode=mode)


@contextmanager
def registered(start,provider,worker,*,_socket=DB_SOCKET,discard_worker_stderr=False):
    """Keep grant valid only inside the original issuer's lifetime and at most five minutes.

    With discard_worker_stderr=True the watcher drains stderr after the handshake.
    Otherwise the caller must drain it during the grant to avoid a full pipe.
    Never race the handshake or the watcher with a second reader.
    """
    if type(start) is not ApprovedStart:
        unavailable()
    if start.provider == "claude" and start.authority == "confirmed-project-lease":
        registrar, procedure = REGISTRAR, "bridge_register_local"
    elif start.provider in ("grok", "codex") and start.authority == GROK_AUTHORITY:
        registrar, procedure = GROK_REGISTRAR, "bridge_register_grok"
    else:
        unavailable()
    if not all(type(v) is int and v>0 for v in (start.owner,start.generation,start.project,start.thread)):
        unavailable()
    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}",start.holder) or not valid_uuid(start.connection) or not valid_uuid(start.session) or not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}",start.worker):
        unavailable()
    if os.getuid()==0 or os.getuid()!=os.geteuid() or pwd.getpwuid(os.getuid()).pw_name!=registrar:
        unavailable()
    try:
        uid=pwd.getpwnam(start.worker).pw_uid
        holder=pwd.getpwnam(start.holder).pw_uid
    except KeyError:
        unavailable()
    if holder in (0,uid,os.getuid()): unavailable()
    if uid in (0,os.getuid()) or provider is worker: unavailable()
    with ExitStack() as stack:
        fds=[watch_child(stack,provider,holder),watch_child(stack,worker,uid)]
        peer,inc=handshake(worker,time.monotonic()+3)
        closed=threading.Event()
        end=time.monotonic()+300
        db=_connect(_socket) if registrar == REGISTRAR else _connect(_socket, registrar)
        # Install deterministic cleanup before any additional fd allocation or thread startup.
        once=threading.Event()
        def close_db():
            if not once.is_set():
                once.set()
                db.close()
        stack.callback(close_db)
        if select.select(fds,[],[],0)[0]: unavailable()
        with db.cursor() as cur:
            cur.execute(f"CALL {procedure}(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (start.session,start.connection,start.generation,start.owner,start.project,start.thread,
                         binding_key(start.provider,start.holder) if registrar==GROK_REGISTRAR else start.holder,
                         start.worker,peer,inc))
            while cur.nextset(): pass
        if select.select(fds,[],[],0)[0]: unavailable()
        # The only channel holding the issuer lock belongs to this watch. No reconnection.
        r,w=os.pipe()
        stack.callback(os.close,r);stack.callback(os.close,w)
        def until_exit():
            try:
                stops=[*fds,r,db._sock]
                diagnostics=worker.stderr.fileno() if discard_worker_stderr else None
                while (remaining:=end-time.monotonic())>0:
                    ready=select.select(stops+([] if diagnostics is None else [diagnostics]),[],[],remaining)[0]
                    if not ready or any(fd in ready for fd in stops):
                        break
                    if diagnostics in ready and not os.read(diagnostics,65536):
                        diagnostics=None  # EOF on stderr need not mean that the worker has exited.
            finally:
                try: close_db()
                finally: closed.set()
        watcher=threading.Thread(target=until_exit,daemon=True)
        watcher.start()
        try:
            yield closed
        finally:
            os.write(w,b"x");watcher.join()
