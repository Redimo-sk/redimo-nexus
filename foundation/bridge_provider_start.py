#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Provider start for the local bridge launcher. Runs under the nominated holder (never root).

The bridge launcher starts this fixed program as its direct child through setpriv. It opens the
holder's own verified manager scope exactly as claude-manager.sh does (same profile, same lease,
same MCP arguments), but never asks a question: an unverified binding or missing scope ends with
exit 75. It starts the unmodified Claude Code application headless (stream-json) with hooks off,
waits until the application's own nexus MCP has attached the lease, writes ONE JSON line with that
lease context to stdout and from then on only relays the application's stdin and stdout.
No message text is logged; stderr carries fixed codes only.
"""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

UNAVAILABLE = 75
ATTACH_SECONDS = 45
HEADLESS = ['-p', '--input-format', 'stream-json', '--output-format', 'stream-json', '--verbose',
            '--settings', '{"disableAllHooks":true}']


def code(text):
    print(text, file=sys.stderr, flush=True)


def context(lease):
    import pymysql
    import pwd
    with pymysql.connect(unix_socket='/run/mysqld/mysqld.sock', user=pwd.getpwuid(os.getuid()).pw_name,
                         database='nexus', autocommit=True, connect_timeout=2, read_timeout=3,
                         write_timeout=3) as db, db.cursor() as cur:
        cur.execute('CALL bridge_launch_context(%s)', (lease,))
        rows = cur.fetchmany(2)
        while cur.nextset():
            pass
    if len(rows) != 1:
        return None
    cid, generation, owner, project, thread, agent = rows[0]
    if not all(type(v) is int and v > 0 for v in (generation, owner, project, thread, agent)):
        return None
    return {'v': 1, 'session': lease, 'connection': str(cid), 'generation': generation, 'owner': owner,
            'project': project, 'thread': thread, 'agent': agent}


def pump(src, dst, after=None):
    try:
        while True:
            chunk = os.read(src, 65536)
            if not chunk:
                break
            os.write(dst, chunk)
    except OSError:
        pass
    finally:
        try:
            os.close(dst)
        except OSError:
            pass
        if after:
            after()


def main(connection=None):
    if os.geteuid() == 0 or os.getuid() != os.geteuid():
        code('provider_start_identity'); return UNAVAILABLE
    # Interactive personal subscriptions cannot be used as Nexus chat transports.
    # An unqualified legacy launcher for an enrolled holder must also refuse.
    import claude_connection as seats
    try:
        if connection is not None or seats.roster(os.getuid()) is not None:
            code('provider_start_personal_terminal_only'); return UNAVAILABLE
    except (OSError, seats.Unavailable):
        code('provider_start_profile'); return UNAVAILABLE
    import claude_manager as cm
    import claude_manager_scope as scope_mod
    try:
        profile = cm.Profile().prepare()
        pin, _ = cm._sign_in(profile, binding=True)
        if not cm._pin(pin):
            code('provider_start_signed_out'); return UNAVAILABLE
        scope = scope_mod.read_scope(pin)
        if not scope or cm.binding(profile, pin, scope[1]) != 'verified':
            code('provider_start_no_scope'); return UNAVAILABLE
        lock = cm._single(profile)  # never beside the owner's interactive manager terminal
        if lock is None:
            code('provider_start_terminal_open'); return UNAVAILABLE
        argv, extra = cm._launch_args(profile, scope, None, False)
    except (cm.ProfileError, OSError):
        code('provider_start_profile'); return UNAVAILABLE
    lease = scope[3]
    app = subprocess.Popen(argv + HEADLESS, cwd=profile.work, env={**profile.environment(), **extra},
                           stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           close_fds=True, bufsize=0)
    found, deadline = None, time.monotonic() + ATTACH_SECONDS
    while found is None and app.poll() is None and time.monotonic() < deadline:
        try:
            found = context(lease)
        except Exception:  # the database answer is only a hint; any failure means not yet
            found = None
        if found is None:
            time.sleep(0.5)
    if found is None:
        app.terminate()
        try:
            app.wait(5)
        except subprocess.TimeoutExpired:
            app.kill()
        code('provider_start_not_attached'); return UNAVAILABLE
    os.write(1, (json.dumps(found, separators=(',', ':')) + '\n').encode())
    done = threading.Event()
    up = threading.Thread(target=pump, args=(0, app.stdin.fileno()), daemon=True)
    down = threading.Thread(target=pump, args=(app.stdout.fileno(), 1, done.set), daemon=True)
    up.start(); down.start()
    code_ = app.wait()
    done.wait(5)
    return 0 if code_ == 0 else 1


if __name__ == '__main__':
    args=sys.argv[1:]
    if args and (len(args)!=2 or args[0]!='--connection'): sys.exit(UNAVAILABLE)
    sys.exit(main(args[1] if args else None))