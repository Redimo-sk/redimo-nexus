#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Local bridge launcher: the trusted system gateway that owns both original bridge processes.

Each provider runs under its own registrar account with CAP_SETUID, CAP_SETGID and CAP_SETPCAP
(the last only to empty each child's bounding set). Before it reads any input it
loads bridge_launcher_seccomp: identity changes are possible only to the configured holders and to
the reserved nxbridge-* range; 0 and every other id end with EPERM.

One cycle for a holder named in /etc/redimo-nexus/bridge-launcher.json (an explicit owner decision
made at installation, see setup-ubuntu.sh --with-bridge-launcher):
1. start the configured provider program under the holder (setpriv: no capabilities, no groups,
   pdeathsig). Claude reports its attached lease. Grok receives a selected manager context from SQL;
2. start addressed_message_bridge.py under nxbridge-<agent id> the same way;
3. hand ApprovedStart and both original Popen handles to local_bridge_registrar via
   bridge_link.registered_stdio; the database verifies everything again (bridge_register_local);
4. while the grant lives (at most five minutes) read approved messages, acknowledge one, give its
   text to the provider application once and record its non-empty answer at the same message.
An uncertain outcome is never retried by sending the text again. Logs carry codes, ids and lengths.
The unix socket only wakes the loop of a configured holder (SO_PEERCRED); it never carries a decision.

Exception (R6a.2, Grok launcher only): a separate socket LOGIN_SOCKET (0660, group LOGIN_GROUP: the console
service and this registrar) serves the console's Grok device login and sign-in state of the configured holder's
persistent profile. Before anything is read, the peer must have exactly the uid of CONSOLE_ACCOUNT, resolved once
at start. One request per connection: one JSON line of at most 512 B within about 2 s, exactly {"op", "connection"}
with op "login", "stav", "kvota", "kvota_detail" (2001247) or Grok-only "kvota_plan" (kept one release for older
consoles, replaced by kvota_detail); anything else ends with {"error": "denied"}. The holder, account and owner_state come
only from this configuration; the request only has to name the configured connection exactly. The helper
R6a-CX: a holder object with "provider": "codex" is the Codex profile of the same holder (slot "<name>+codex"); it uses
the same registrar, starter (bridge_grok_start.py) and helper with the provider in their setup, and the database
binding "<holder>-codex". grok_profile_login.py runs under the holder through spawn(); only {url, code, seconds} or fixed codes reach this
process. This path uses no database, no transition and writes nothing. The wake socket above is unchanged.
A Grok holder with "work": false serves only this login path: no bridge cycle starts and no message is taken.

R2-P132: a Grok holder object may omit "connection" and "thread" (written so by the installation). The holder (its
uid, and with it the seccomp filter) still comes only from this root-owned file; each cycle asks the database for
the holder's one current assignment (bridge_grok_context with NULL connection and thread): the connection the owner
selected and bound in the console card, on the system thread "REDIMO Nexus". Without one the holder waits quietly
(no_assignment, holder_waiting is logged once); when bridge_grok_holder names another holder it takes no work and
logs holder_mismatch. The login path accepts only the connection currently assigned to that holder. A Grok launcher
with no Grok holder at all stays idle (launcher_idle) instead of exiting with config_empty.
Grok quota: only for the configured connection and only while its holder is OVERENE; at most one measurement
per holder (a concurrent request gets "prebieha"); the helper ends after QUOTA_SECONDS. The reply is exactly
{"window", "observed_at_ms", "end_ms"} (Codex holder: {"windows", "observed_at"}) or {"error": "nepripravene"|
"neplatne_spojenie"|"prebieha"|"vyprsalo"|"zlyhanie"}; the journal gets the code only, never a value.
"""
import grp
import hashlib
import json
import os
import pwd
import re
import select
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bridge_launcher_seccomp as seccomp  # noqa: E402
import local_bridge_registrar as reg  # noqa: E402

CONFIG = Path('/etc/redimo-nexus/bridge-launcher.json')
SOCKET = Path('/run/redimo-nexus-bridge/launch.sock')
GROK_SOCKET = Path('/run/redimo-nexus-grok-bridge/launch.sock')
LOGIN_SOCKET = Path('/run/redimo-nexus-grok-bridge/login.sock')
LOGIN_GROUP = 'nexus-grok-login'
CONSOLE_ACCOUNT = 'nexus-console'  # User= of redimo-nexus.service
LOGIN_REQUEST = 512
LOGIN_READ_SECONDS = 2
STATE_CACHE_SECONDS = 5
# A holder's own turn holds the profile lock for up to ANSWER_SECONDS and needs the sign-in; meanwhile a busy profile
# keeps the last verified state instead of reporting the holder as signed out (10. 12. 2026).
BUSY_KEEPS_VERIFIED_SECONDS = 360
# slot -> connection of its registered cycle in this launcher. The provider only starts with a valid sign-in, so a
# profile busy with that cycle's own turn is a signed-in profile (also right after a sign-in, before any "stav").
REGISTERED = {}
REGISTERED_LOCK = threading.Lock()
QUOTA_SECONDS = 20
QUOTA_ERRORS = ('nepripravene', 'neplatne_spojenie', 'prebieha', 'vyprsalo', 'zlyhanie')
REGISTRAR = reg.REGISTRAR
SETPRIV = '/usr/bin/setpriv'
PYTHON = '/usr/bin/python3'
WORKER_PREFIX = 'nxbridge-'
CONTEXT_SECONDS = 60
ANSWER_SECONDS = 300
POLL_SECONDS = 3
GRANT_SECONDS = 280
ENV_KEEP = {'LANG': 'C.UTF-8', 'PATH': '/usr/bin:/bin'}


def log(event, **fields):
    print(json.dumps({'event': event, **fields}, separators=(',', ':'), sort_keys=True), flush=True)


# The Claude and Grok starters exit with 75 after emitting exactly one of these complete lines.
# Nothing from model stderr or other programs is a launcher diagnostic.
START_CODES = {
    b'provider_start_identity\n': 'provider_start_identity',
    b'provider_start_signed_out\n': 'signed_out',
    b'provider_start_no_scope\n': 'no_scope',
    b'provider_start_terminal_open\n': 'terminal_open',
    b'provider_start_profile\n': 'profile',
    b'provider_start_not_attached\n': 'not_attached',
}
AUTH_BLOCKED = ('signed_out', 'no_scope')
AUTH_WAIT = 20
# R6a-CX: a registered Grok/Codex cycle checks its binding this often, also while waiting for an answer.
REVOKE_CHECK_SECONDS = 5


class ProviderStartError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def startup_code(child):
    if not getattr(child, 'nexus_start_codes', False):
        return None
    try:
        # EOF of stdout can narrowly precede process exit. Do not wait on an inherited writer.
        if child.wait(timeout=0.25) != 75:
            return None
        fd = child.stderr.fileno()
        os.set_blocking(fd, False)
        data = os.read(fd, max(map(len, START_CODES)) + 1)
        if data in START_CODES and os.read(fd, 1) == b'':
            return START_CODES[data]
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return None


def unix_login(slot):
    """The Unix login of a holder slot: the slot itself, or "<name>" of a Codex slot "<name>+codex" (R6a-CX)."""
    return slot.split('+', 1)[0]


class Config:
    def __init__(self, raw, provider='claude'):
        if not isinstance(raw, dict) or not isinstance(raw.get('holders'), list):
            raise ValueError('config')
        lo, hi = raw.get('worker_uid_range', [61000, 61999])
        if type(lo) is not int or type(hi) is not int or not 1000 <= lo <= hi < 65534:
            raise ValueError('config_range')
        self.range = (lo, hi)
        self.holders = {}
        self.grok = {}
        self.work = {}
        self.provider = provider
        self.socket = GROK_SOCKET if provider == 'grok' else SOCKET
        for item in raw['holders']:
            if isinstance(item, str):
                if provider != 'claude':
                    continue
                name = slot = item
            elif isinstance(item, dict) and item.get('provider') in ('grok', 'codex'):
                if provider != 'grok':
                    continue
                name = item.get('name')
                # R6a-CX: one Unix holder may hold one Grok and one Codex profile. The Grok entry keeps the bare
                # name as its slot; the Codex entry is "<name>+codex" ('+' never occurs in a Unix login).
                slot = name if item['provider'] == 'grok' or not isinstance(name, str) else f'{name}+codex'
                # Pinned (connection and thread written here) or assigned by the database (R2-P132: neither).
                pinned = 'connection' in item or 'thread' in item
                keys = {'name', 'provider', 'account', 'owner_state'} | ({'connection', 'thread'} if pinned else set())
                if (set(item) - {'work'} != keys or (not pinned and 'work' in item)
                        or type(item.get('work', True)) is not bool
                        or not isinstance(name, str) or not re.fullmatch(r'[a-z_][a-z0-9_-]{0,31}', name)
                        or (pinned and (not reg.valid_uuid(item['connection'])
                                        or type(item['thread']) is not int or not 1 <= item['thread'] <= 2**32-1))
                        or type(item.get('account')) is not int or item['account'] < 1
                        or not isinstance(item['owner_state'], str) or not Path(item['owner_state']).is_absolute()
                        or slot in self.grok):
                    raise ValueError('config_grok_holder')
                self.grok[slot] = dict(item, connection=item.get('connection'), thread=item.get('thread'))
            else:
                raise ValueError('config_holder')
            entry = pwd.getpwnam(name)
            if entry.pw_uid in (0, os.getuid()) or lo <= entry.pw_uid <= hi:
                raise ValueError('config_holder')
            if provider == 'grok' and (not entry.pw_gid or name in (reg.REGISTRAR, reg.GROK_REGISTRAR)
                                       or any(e.pw_uid == entry.pw_uid and unix_login(s) != name
                                              for s, e in self.holders.items())):
                raise ValueError('config_grok_holder')
            self.holders[slot] = entry
            # A missing flag keeps existing installations working (work = true).
            self.work[slot] = item.get('work', True) if isinstance(item, dict) else True
        # A Grok launcher without a Grok holder waits idle (main); every other empty configuration is an error.
        if not self.holders and provider != 'grok':
            raise ValueError('config_empty')

    @classmethod
    def load(cls, path=CONFIG, provider='claude'):
        st = path.stat()
        if st.st_uid != 0 or st.st_mode & 0o022:
            raise ValueError('config_owner')
        return cls(json.loads(path.read_text(encoding='utf-8')), provider)


def spawn(entry, argv, env):
    """Direct child under entry's uid/gid without groups or capabilities; dies with the launcher."""
    # Without CAP_KILL a parent-death signal is not delivered across uids, so bridge_child_guard.py (under
    # the child's own uid) ends the program when the launcher's end of this pipe closes. Same pid as before.
    life_r, life_w = os.pipe2(os.O_CLOEXEC)
    cmd = [SETPRIV, f'--reuid={entry.pw_uid}', f'--regid={entry.pw_gid}', '--clear-groups',
           '--inh-caps=-all', '--ambient-caps=-all', '--bounding-set=-all', '--no-new-privs',
           '--pdeathsig=SIGTERM', '--', PYTHON, '-I', '-B', str(HERE / 'bridge_child_guard.py'), str(life_r), '--', *argv]
    try:
        child = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 env=env, cwd='/', close_fds=True, pass_fds=(life_r,), bufsize=0)
    except BaseException:
        os.close(life_w)
        raise
    finally:
        os.close(life_r)
    child.nexus_start_codes = argv in ([PYTHON, '-I', '-B', str(HERE / 'bridge_provider_start.py')],
                                       [PYTHON, '-I', '-B', str(HERE / 'bridge_grok_start.py')])
    child.nexus_entry = entry
    child.nexus_life = life_w
    # A pidfd names this process, never a later one with the same pid (setpriv and the guard exec in place).
    try:
        child.nexus_pidfd = os.pidfd_open(child.pid)
    except OSError:
        child.nexus_pidfd = None
    deadline = time.monotonic() + 3
    want = str(entry.pw_uid)
    while time.monotonic() < deadline and child.poll() is None:
        try:
            with open(f'/proc/{child.pid}/status', encoding='ascii') as f:
                row = next((x for x in f.read().splitlines() if x.startswith('Uid:')), '')
            if row.split()[1:] == [want] * 4:
                return child
        except (OSError, IndexError):
            pass
        time.sleep(0.01)
    reason = startup_code(child) if child.poll() is not None else None
    stop(child)
    if reason is not None:
        raise ProviderStartError(reason)
    raise RuntimeError('spawn_identity')


def _signal(child, sig):
    """Signal a direct child through its pidfd, so a reused pid is never hit. The launcher has no CAP_KILL, so
    a child that already runs under its target uid is signalled by a short helper under that same uid (setpriv,
    as in spawn; seccomp allows that uid) which inherits the pidfd and uses pidfd_send_signal."""
    pidfd = getattr(child, 'nexus_pidfd', None)
    if pidfd is None:
        return
    try:
        signal.pidfd_send_signal(pidfd, sig)
        return
    except ProcessLookupError:
        return
    except PermissionError:
        pass
    entry = getattr(child, 'nexus_entry', None)
    if entry is None:
        return
    subprocess.run([SETPRIV, f'--reuid={entry.pw_uid}', f'--regid={entry.pw_gid}', '--clear-groups',
                    '--inh-caps=-all', '--ambient-caps=-all', '--bounding-set=-all', '--no-new-privs', '--',
                    PYTHON, '-I', '-c', 'import signal,sys\ntry:\n signal.pidfd_send_signal(int(sys.argv[1]),int(sys.argv[2]))'
                    '\nexcept ProcessLookupError:\n pass', str(pidfd), str(int(sig))],
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   env=dict(ENV_KEEP), cwd='/', close_fds=True, pass_fds=(pidfd,), timeout=10, check=False)


def stop(child):
    if child is None:
        return
    life = getattr(child, 'nexus_life', None)
    if life is not None:
        child.nexus_life = None
        os.close(life)  # the guard under the child's uid sends SIGTERM, then SIGKILL after 5 s
    try:
        if child.poll() is None:
            _signal(child, signal.SIGTERM)
            try:
                child.wait(5)
            except subprocess.TimeoutExpired:
                _signal(child, signal.SIGKILL); child.wait(5)
    finally:
        pidfd = getattr(child, 'nexus_pidfd', None)
        if pidfd is not None and getattr(child, "returncode", None) is not None:
            child.nexus_pidfd = None
            os.close(pidfd)
        for s in (child.stdin, child.stdout, child.stderr):
            try:
                s and s.close()
            except OSError:
                pass


def read_line(stream, seconds, limit=1 << 20):
    data, deadline, fd = b'', time.monotonic() + seconds, stream.fileno()
    while b'\n' not in data:
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([fd], [], [], left)[0]:
            raise TimeoutError
        piece = os.read(fd, 65536)
        if not piece:
            raise EOFError
        data += piece
        if len(data) > limit:
            raise ValueError('line')
    line, rest = data.split(b'\n', 1)
    return line, rest


class Provider:
    """The holder's application, with one question and one final answer per turn."""
    def __init__(self, child, rest, *, grok=False):
        self.child, self.buf = child, rest
        self.grok = grok

    def ask(self, text, seconds=ANSWER_SECONDS, alive=None):
        msg = {'type': 'user', 'message': {'role': 'user', 'content': [{'type': 'text', 'text': text}]}}
        payload = (json.dumps(msg, ensure_ascii=False) + '\n').encode()
        if self.grok:
            deadline = time.monotonic() + seconds
            write_all(self.child.stdin, payload, deadline)
        else:
            os.write(self.child.stdin.fileno(), payload)
            deadline = time.monotonic() + seconds
        checked = time.monotonic()
        while True:
            while b'\n' not in self.buf:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError
                # The binding is checked by time, also while the client keeps writing (R6a-CX, 10. 12.).
                if alive and time.monotonic() - checked >= REVOKE_CHECK_SECONDS:
                    if not alive():
                        raise Revoked()
                    checked = time.monotonic()
                if not select.select([self.child.stdout.fileno()], [], [],
                                     min(left, REVOKE_CHECK_SECONDS) if alive else left)[0]:
                    continue
                piece = os.read(self.child.stdout.fileno(), 65536)
                if not piece:
                    raise EOFError
                self.buf += piece
                if self.grok and len(self.buf) > (1 << 20):
                    raise ValueError('provider_answer')
            line, self.buf = self.buf.split(b'\n', 1)
            if alive and time.monotonic() - checked >= REVOKE_CHECK_SECONDS:
                if not alive():
                    raise Revoked()
                checked = time.monotonic()
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get('type') == 'result':
                answer = event.get('result')
                if event.get('is_error') or not isinstance(answer, str) or not answer.strip():
                    if self.grok and event.get('code') in ('provider_failed', 'provider_outcome_unknown'):
                        raise GrokResultError(event['code'], event.get('detail'))
                    raise ValueError('provider_answer')
                return answer


class GrokResultError(ValueError):
    def __init__(self, code, detail=None):
        super().__init__(code)
        # Only a fixed "acp_<step>:<code>" from the closed lists of bridge_grok_start reaches the log.
        self.fields = {'detail': detail} if isinstance(detail, str) and ACP_DETAIL.fullmatch(detail) else {}


ACP_DETAIL = re.compile(r'acp_(initialize|session_load|session_new|prompt):'
                        r'provider_(failed|invalid_output|timeout|output_too_large)')


class Revoked(Exception):
    """R6a-CX: the bridge binding of a registered cycle ended (selection, membership, binding or holder)."""


def binding_alive(login, ctx, extra):
    """The registered cycle's pinned context is still the database's one; any failure counts as ended."""
    try:
        now = reg.grok_context(login, ctx['connection'], ctx['thread'], *extra)
    except Exception:  # registrar unavailable or the row is gone: fail closed
        return False
    return all(now.get(key) == ctx.get(key) for key in ('generation', 'owner', 'project', 'agent', 'mode'))


def binding_ended(login, ctx, extra):
    """True only when the registrar answers that the pinned binding is gone or changed; an unavailable registrar
    is not an ended binding (the cycle then reports its own refusal)."""
    try:
        now = reg.grok_context(login, ctx['connection'], ctx['thread'], *extra)
    except reg.BindingGone:
        return True
    except Exception:
        return False
    return not all(now.get(key) == ctx.get(key) for key in ('generation', 'owner', 'project', 'agent', 'mode'))


def write_all(stream, payload, deadline):
    fd = stream.fileno()
    pending = memoryview(payload)
    while pending:
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([], [fd], [], left)[1]:
            raise TimeoutError
        # A ready blocking pipe can accept an atomic write from its only writer.
        pending = pending[os.write(fd, pending[:512]):]


def worker_command(grok):
    command = [PYTHON, '-I', '-B']
    if grok:
        # Isolated Python omits the script directory; import siblings from the fixed release path.
        command.extend(['-c', 'import os,runpy,sys\n'
                        'script=sys.argv.pop(1)\n'
                        'sys.path.insert(0,os.path.dirname(script))\n'
                        'runpy.run_path(script,run_name="__main__")'])
    return [*command, str(HERE / 'addressed_message_bridge.py')]


def cycle(cfg, holder):
    import bridge_link
    entry = cfg.holders[holder]
    grok = cfg.grok.get(holder)
    provider = worker = ctx = None
    try:
        # Only the preconfigured Claude transport uses Claude's profile policy.
        # An independently assigned Grok transport retains its own pinned context.
        if not grok:
            import claude_connection as seats
            try:
                if seats.roster(entry.pw_uid) is not None:
                    return 'personal_terminal_only'
            except (seats.Unavailable,OSError):
                return 'unavailable'
        login = unix_login(holder)
        env = dict(ENV_KEEP, HOME=entry.pw_dir, USER=login, LOGNAME=login)
        program = 'bridge_grok_start.py' if grok else 'bridge_provider_start.py'
        # Codex (R6a-CX) adds its provider to the registrar calls and the starter's setup; Grok calls stay as before.
        extra = () if not grok or grok.get('provider', 'grok') == 'grok' else (grok.get('provider', 'grok'),)
        if grok and grok['connection'] is None:
            expected = reg.grok_assignment(login, *extra)
            if expected is None:
                return 'no_assignment'
        elif grok:
            expected = reg.grok_context(login, grok['connection'], grok['thread'], *extra)
        provider = spawn(entry, [PYTHON, '-I', '-B', str(HERE / program)], env)
        if grok:
            setup = dict(context=expected, account=grok['account'], owner_state=grok['owner_state'],
                         **({'provider': extra[0]} if extra else {}))
            write_all(provider.stdin, (json.dumps(setup) + '\n').encode(), time.monotonic() + CONTEXT_SECONDS)
        try:
            line, rest = read_line(provider.stdout, CONTEXT_SECONDS)
        except EOFError:
            reason = startup_code(provider)
            if reason is not None:
                raise ProviderStartError(reason) from None
            raise
        ctx = json.loads(line)
        if grok and ctx != expected:
            raise ValueError('context')
        agent = ctx['agent']
        if type(agent) is not int or agent <= 0:
            raise ValueError('context')
        wentry = pwd.getpwnam(f'{WORKER_PREFIX}{agent}')
        lo, hi = cfg.range
        if not lo <= wentry.pw_uid <= hi or not lo <= wentry.pw_gid <= hi:
            raise ValueError('worker_range')
        wenv = dict(ENV_KEEP, HOME='/nonexistent', NEXUS_LEASE_SESSION=ctx['session'])
        worker = spawn(wentry, [*worker_command(grok), '--connection-id', ctx['connection']], wenv)
        source = (grok.get('provider', 'grok'), reg.GROK_AUTHORITY) if grok else ('claude', 'confirmed-project-lease')
        start = reg.ApprovedStart(*source, ctx['owner'], ctx['connection'],
                                  ctx['generation'], ctx['project'], ctx['thread'], login, wentry.pw_name,
                                  ctx['session'])
        app = Provider(provider, rest, grok=bool(grok))
        log('cycle_registering', holder=holder, connection=ctx['connection'], project=ctx['project'],
            thread=ctx['thread'])
        # R6a-CX: a watch checks the binding every REVOKE_CHECK_SECONDS for the whole registered cycle, also while
        # the worker waits for a message (its long poll lasts up to 30 s) or the client answers. When the binding
        # ends it ends the worker and the client; the cycle then reports cycle_revoked.
        revoked, done = threading.Event(), threading.Event()
        if grok:
            def watch():
                while not done.wait(REVOKE_CHECK_SECONDS):
                    if not binding_alive(login, ctx, extra):
                        revoked.set()
                        for child in (worker, provider):
                            try:
                                _signal(child, signal.SIGTERM)
                            except OSError:
                                pass
                        return
            threading.Thread(target=watch, daemon=True).start()
        alive = (lambda: not revoked.is_set()) if grok else None
        try:
            with bridge_link.registered_stdio(start, provider, worker, timeout=30, discard_worker_stderr=True) as link:
                log('cycle_registered', connection=ctx['connection'])
                with REGISTERED_LOCK:
                    REGISTERED[holder] = ctx['connection']
                cursor, end = '0', time.monotonic() + GRANT_SECONDS
                while time.monotonic() < end:
                    if revoked.is_set():
                        raise Revoked()
                    message, cursor = link.read(cursor)
                    if not message:
                        time.sleep(POLL_SECONDS)
                        continue
                    mid = str(message.get('message_id'))
                    receipt = link.ack(mid)
                    log('message_received', message_id=mid, state=receipt.get('state'),
                        length=len(message.get('text') or ''))
                    if receipt.get('state') not in ('received',):
                        continue  # already handled or not ours: never send the text a second time
                    try:
                        answer = app.ask(message.get('text') or '', alive=alive)
                    except (TimeoutError, EOFError, ValueError) as problem:
                        if revoked.is_set():
                            raise Revoked() from None
                        code = str(problem) if isinstance(problem, GrokResultError) else type(problem).__name__
                        log('provider_no_answer', message_id=mid, code=code, **getattr(problem, 'fields', {}))
                        return 'provider'
                    result = link.reply(mid, answer)
                    log('message_answered', message_id=mid, state=result.get('state'), length=len(answer))
        except Revoked:
            raise
        except Exception:
            # The registrar may end the registered session before the watch's next check: a refusal while the
            # binding is gone is the revocation, not a bridge failure.
            if revoked.is_set() or (grok and binding_ended(login, ctx, extra)):
                raise Revoked() from None
            raise
        finally:
            done.set()
        return 'ok'
    except reg.HolderMismatch:
        log('holder_mismatch', holder=holder)
        return 'holder_mismatch'
    except Revoked:
        log('cycle_revoked', holder=holder)
        return 'revoked'
    except ProviderStartError as problem:
        log('cycle_unavailable', holder=holder, code=problem.code)
        return problem.code if problem.code in AUTH_BLOCKED else 'unavailable'
    except (KeyError, ValueError, TimeoutError, EOFError, RuntimeError, OSError) as problem:
        log('cycle_unavailable', holder=holder, code=type(problem).__name__)
        return 'unavailable'
    except Exception as problem:  # registrar Unavailable, bridge errors: codes only
        log('cycle_refused', holder=holder, code=getattr(problem, 'code', None) or type(problem).__name__)
        return 'refused'
    finally:
        with REGISTERED_LOCK:
            if ctx is not None and REGISTERED.get(holder) == ctx.get('connection'):
                REGISTERED.pop(holder, None)  # every registered cycle, Claude's too
        stop(worker)
        stop(provider)


def peer_uid(conn):
    raw = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i'))
    return struct.unpack('3i', raw)[1]


def listener(cfg, wake, path=None):
    """Wake a holder's loop. Only a configured holder's own uid is accepted; nothing else is read."""
    path = SOCKET if path is None else path
    path.parent.mkdir(mode=0o755, exist_ok=True)
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(path)); os.chmod(path, 0o666); srv.listen(8)
    by_uid = {}
    for slot, e in cfg.holders.items():
        by_uid.setdefault(e.pw_uid, []).append(slot)  # Grok and Codex slots of one holder wake together
    while True:
        conn, _ = srv.accept()
        with conn:
            name = by_uid.get(peer_uid(conn))
            try:
                conn.sendall(b'ok\n' if name else b'denied\n')
            except OSError:
                pass
            for slot in name or ():
                wake[slot].set()
            log('wake' if name else 'wake_denied')


class LoginRefused(Exception):
    """A fixed code for the console; nothing else is ever sent back."""


QUOTA_OPS = ('kvota', 'kvota_plan', 'kvota_detail')
QUOTA_REPLY_LIMIT = 4096  # one console line (2001247)
# R7 2001247 kolo 1, nález 3: the helper's kvota_detail line carries a valid registration (an e-mail of up to 128
# characters, each up to 12 B as an ASCII JSON escape) and the allowlisted detail; its own limit, so that the console
# limit (QUOTA_REPLY_LIMIT) decides about the detail only after the helper line was read. Other ops keep 1024 B.
HELPER_LIMIT = 1024
QUOTA_DETAIL_HELPER_LIMIT = 4096
DETAIL_INTS = ('prepaidBalance', 'onDemandCap', 'onDemandUsed', 'monthlyLimit', 'used')
BINDING_KEYS = ('connection', 'generation', 'owner', 'project', 'thread', 'agent', 'mode')


def read_request(conn, seconds=LOGIN_READ_SECONDS, limit=LOGIN_REQUEST):
    """One JSON line, at most limit bytes, exactly {"op", "connection"}; any deviation is denied."""
    data, deadline = b'', time.monotonic() + seconds
    while b'\n' not in data:
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([conn], [], [], left)[0]:
            raise LoginRefused('denied')
        piece = conn.recv(limit + 1 - len(data))
        if not piece:
            raise LoginRefused('denied')
        data += piece
        if len(data) > limit:
            raise LoginRefused('denied')
    line, rest = data.split(b'\n', 1)
    try:
        request = json.loads(line.decode('ascii'))
    except (UnicodeError, ValueError):
        raise LoginRefused('denied') from None
    if (rest or not isinstance(request, dict) or set(request) != {'op', 'connection'}
            or request['op'] not in ('login', 'stav', *QUOTA_OPS) or not isinstance(request['connection'], str)
            or not reg.valid_uuid(request['connection'])):
        raise LoginRefused('denied')
    return request['op'], request['connection']


def helper_line(child, seconds, conn=None, limit=HELPER_LIMIT):
    """One JSON object from the helper, at most limit bytes; a readable console connection (EOF) cancels it."""
    buf, deadline, fd = b'', time.monotonic() + seconds, child.stdout.fileno()
    watch = [fd] + ([conn] if conn is not None else [])
    while b'\n' not in buf:
        left = deadline - time.monotonic()
        if left <= 0:
            raise LoginRefused('vyprsalo')
        ready = select.select(watch, [], [], left)[0]
        if conn is not None and conn in ready:
            raise LoginRefused('zrusene')
        if not ready:
            continue
        piece = os.read(fd, 1024)
        if not piece:
            raise LoginRefused('pomocnik_skoncil')
        buf += piece
        if len(buf) > limit:
            raise LoginRefused('pomocnik_vystup')
    try:
        event = json.loads(buf.split(b'\n', 1)[0])
    except ValueError:
        raise LoginRefused('pomocnik_vystup') from None
    if not isinstance(event, dict):
        raise LoginRefused('pomocnik_vystup')
    return event


class HolderLogin:
    """Grok device login and sign-in state for the console (see module docstring)."""
    HELPER = 'grok_profile_login.py'
    CHALLENGE_SECONDS = 25  # helper limit of 18 s plus process start
    STATE_SECONDS = 45

    def __init__(self, cfg, wake, console_uid):
        self.cfg, self.wake, self.console_uid = cfg, wake, console_uid
        self.lock = threading.Lock()
        self.helpers = {}   # holder -> running helper; at most one attempt per holder
        self.states = {}    # holder -> (monotonic time, reply)
        self.verified = {}  # holder -> monotonic time of the last real OVERENE from the helper
        self.measuring = set()  # holders with a running quota measurement (R6a3c)
        # R7 F6: holder -> number of the newest state check or sign-in of its profile; an older check that ends
        # later never overwrites what a newer one recorded (one profile per holder, whatever the connection).
        self.generation = {}
        # R7 N1: holder -> number of the newest sign-in; a sign-in that ends after a newer one began records
        # nothing (its verdict goes to its own caller only), whatever state checks ran meanwhile.
        self.attempt = {}

    def holder(self, cid):
        if self.cfg.provider != 'grok':
            raise LoginRefused('denied')  # the Claude launcher knows neither login nor state
        names = [name for name, item in self.cfg.grok.items() if item['connection'] == cid]
        for name, item in self.cfg.grok.items():
            if item['connection'] is None:
                try:
                    login = unix_login(name)
                    assigned = (reg.grok_assignment(login) if item.get('provider', 'grok') == 'grok'
                                else reg.grok_assignment(login, item.get('provider', 'grok')))
                except Exception:  # no database, holder_mismatch: not prepared, never another connection
                    assigned = None
                if assigned is not None and assigned['connection'] == cid:
                    names.append(name)
        if len(names) != 1:
            raise LoginRefused('nepripravene')
        name = names[0]
        if self.console_uid is None or self.cfg.holders[name].pw_uid == self.console_uid:
            raise LoginRefused('nepripravene_spolocne_uid')
        return name

    def start(self, name, op, cid):
        item, entry = self.cfg.grok[name], self.cfg.holders[name]
        env = dict(ENV_KEEP, HOME=entry.pw_dir, USER=unix_login(name), LOGNAME=unix_login(name))
        child = spawn(entry, [PYTHON, '-I', '-B', str(HERE / self.HELPER)], env)
        setup = dict(op=op, connection=cid, account=item['account'], owner_state=item['owner_state'])
        if item.get('provider', 'grok') != 'grok':
            setup['provider'] = item.get('provider', 'grok')
        write_all(child.stdin, (json.dumps(setup) + '\n').encode(), time.monotonic() + 5)
        return child

    def replace(self, name, child):
        with self.lock:
            previous = self.helpers.get(name)
            self.helpers[name] = child
        return previous

    def release(self, name, child):
        with self.lock:
            if self.helpers.get(name) is child:
                del self.helpers[name]
        stop(child)

    @staticmethod
    def registered(name, cid):
        """The slot's own registered cycle runs (for this connection, when one is given)."""
        with REGISTERED_LOCK:
            return name in REGISTERED and (cid is None or REGISTERED[name] == cid)

    def state(self, name, cid):
        with self.lock:
            cached = self.states.get((name, cid))
            if cached and time.monotonic() - cached[0] < STATE_CACHE_SECONDS:
                return cached[1]
            gen = self.generation[name] = self.generation.get(name, 0) + 1
        child = self.start(name, 'stav', cid)
        try:
            event = helper_line(child, self.STATE_SECONDS)
        finally:
            stop(child)
        reply = self.verdict(event)
        now = time.monotonic()
        busy = {'stav': 'NEOVERENE', 'dovod': 'profil_obsadeny'}
        with self.lock:
            # R7 F6: a newer check or a sign-in began meanwhile; this result goes to its caller only.
            current = self.generation.get(name) == gen
            last = self.verified.get((name, cid), -BUSY_KEEPS_VERIFIED_SECONDS - 1)
            cached_at = now
            if reply['stav'] == 'OVERENE':
                if current:
                    self.verified[(name, cid)] = now
            elif reply == busy and self.registered(name, cid):
                if current:
                    self.verified[(name, cid)] = now  # the own registered cycle runs only with a valid sign-in
                reply = {'stav': 'OVERENE', 'dovod': 'ok'}
            elif reply == busy and now - last <= BUSY_KEEPS_VERIFIED_SECONDS:
                reply = {'stav': 'OVERENE', 'dovod': 'ok'}
                # R7 F5: the kept verdict ends with its window, in the cache too.
                cached_at = min(now, last + BUSY_KEEPS_VERIFIED_SECONDS - STATE_CACHE_SECONDS)
            elif current:
                self.verified.pop((name, cid), None)
            if current:
                self.states[(name, cid)] = (cached_at, reply)
        return reply

    @staticmethod
    def plan_binding(name, cid):
        """Check the registrar's current durable assignment, even for pinned configurations."""
        try:
            item = reg.grok_assignment(unix_login(name))
        except Exception:
            return None
        if item is None:
            return None
        if item['connection'] != cid:
            raise LoginRefused('neplatne_spojenie')
        return item['mode'], item['generation'], item['owner'], item['project'], item['thread'], item['agent']

    def quota(self, cid, *, include_plan=False):
        """R6a3c: one live measurement of the holder's included Grok window; only allowlisted values leave."""
        try:
            name = self.holder(cid)
        except LoginRefused as refused:
            raise LoginRefused('neplatne_spojenie' if str(refused) == 'nepripravene' else str(refused)) from None
        provider = self.cfg.grok[name].get('provider', 'grok')
        if include_plan and provider != 'grok':
            raise LoginRefused('denied')
        binding = self.plan_binding(name, cid) if include_plan else None
        if include_plan and binding is None and self.cfg.grok[name]['connection'] != cid:
            # Dynamic holders have no quota authorization without a current assignment.
            raise LoginRefused('neplatne_spojenie')
        read_plan = binding is not None and binding[0] == 'subscription'
        with self.lock:
            attempt = self.attempt.get(name)
        try:
            signed_in = self.state(name, cid)['stav'] == 'OVERENE'
        except LoginRefused:
            signed_in = False
        if not signed_in:
            raise LoginRefused('nepripravene')
        with self.lock:
            if name in self.measuring:
                raise LoginRefused('prebieha')
            self.measuring.add(name)
        child = None
        try:
            child = self.start(name, 'kvota_plan' if read_plan else 'kvota', cid)
            try:
                event = helper_line(child, QUOTA_SECONDS)
            except LoginRefused as refused:
                raise LoginRefused('vyprsalo' if str(refused) == 'vyprsalo' else 'zlyhanie') from None
        finally:
            stop(child)
            with self.lock:
                self.measuring.discard(name)
        if include_plan:
            if self.plan_binding(name, cid) != binding:
                raise LoginRefused('neplatne_spojenie')
            with self.lock:
                if self.attempt.get(name) != attempt:
                    raise LoginRefused('nepripravene')
        return self.quota_reply(event, provider, include_plan=read_plan)

    @staticmethod
    def detail_binding(name, provider, cid, pinned_thread=None):
        """2001247: the holder slot's current durable binding for exactly this connection, or neplatne_spojenie.

        R7 2001247 kolo 1, nález 2: a pinned holder (connection and thread in the launcher configuration) bound only in
        its project thread has no canonical assignment. Its binding is the exact live context of the pinned
        connection and thread (bridge_grok_context, as binding_alive reads it); a dynamic holder keeps its one
        canonical assignment."""
        try:
            login = unix_login(name)
            extra = () if provider == 'grok' else (provider,)
            item = (reg.grok_context(login, cid, pinned_thread, *extra) if pinned_thread is not None
                    else reg.grok_assignment(login, *extra))
        except Exception:  # no database, binding gone, holder_mismatch: no binding, never another connection
            raise LoginRefused('neplatne_spojenie') from None
        if (item is None or item.get('connection') != cid or item.get('mode') != 'subscription'
                or not all(type(item.get(key)) is int and item[key] > 0
                           for key in ('generation', 'owner', 'project', 'thread', 'agent'))):
            raise LoginRefused('neplatne_spojenie')
        # R7 2001247 kolo 2, nález 2: an opaque reference of the holder (its DB binding login, as bridge_grok_launch
        # .login_name holds it), so that the console never confirms one holder's measurement with another holder's
        # binding of the same connection and context.
        return dict({key: item[key] for key in BINDING_KEYS},
                    holder=hashlib.sha256(('nexus-holder/' + reg.binding_key(provider, login)).encode()).hexdigest())

    def quota_detail(self, cid):
        """2001247 op "kvota_detail": one measurement bound to the holder's current subscription binding.

        The binding is read before and after the measurement: a change or a revocation drops the whole measurement
        (neplatne_spojenie), a sign-in that began meanwhile too (nepripravene). Only a refused or unreadable Grok
        detail costs nothing but the detail; the window stays. The console compares binding with its own snapshot."""
        try:
            name = self.holder(cid)
        except LoginRefused as refused:
            raise LoginRefused('neplatne_spojenie' if str(refused) == 'nepripravene' else str(refused)) from None
        slot = self.cfg.grok[name]
        provider = slot.get('provider', 'grok')
        pinned = slot.get('thread') if slot.get('connection') == cid else None
        binding = self.detail_binding(name, provider, cid, pinned)
        with self.lock:
            attempt = self.attempt.get(name, 0)
        try:
            signed_in = self.state(name, cid)['stav'] == 'OVERENE'
        except LoginRefused:
            signed_in = False
        if not signed_in:
            raise LoginRefused('nepripravene')
        with self.lock:
            if name in self.measuring:
                raise LoginRefused('prebieha')
            self.measuring.add(name)
        child = None
        try:
            child = self.start(name, 'kvota_detail' if provider == 'grok' else 'kvota', cid)
            try:
                event = helper_line(child, QUOTA_SECONDS, limit=QUOTA_DETAIL_HELPER_LIMIT)
            except LoginRefused as refused:
                raise LoginRefused('vyprsalo' if str(refused) == 'vyprsalo' else 'zlyhanie') from None
        finally:
            stop(child)
            with self.lock:
                self.measuring.discard(name)
        if self.detail_binding(name, provider, cid, pinned) != binding:
            raise LoginRefused('neplatne_spojenie')
        with self.lock:
            if self.attempt.get(name, 0) != attempt:
                raise LoginRefused('nepripravene')
        reply = self.quota_reply(event, provider, detail=provider == 'grok')
        reply.update(binding=binding, profile_generation=attempt)
        if len(json.dumps(reply)) + 1 > QUOTA_REPLY_LIMIT:
            reply.pop('detail', None)
            if len(json.dumps(reply)) + 1 > QUOTA_REPLY_LIMIT:
                raise LoginRefused('zlyhanie')
        return reply

    @staticmethod
    def checked_detail(raw):
        """2001247: the allowlisted Grok detail, or None when anything in it is unknown or out of range."""
        from grok_billing import PLAN_NAMES, _registration
        if not isinstance(raw, dict):
            return None
        out = {}
        for key, value in raw.items():
            if key == 'plan':
                good = isinstance(value, str) and value in PLAN_NAMES
            elif key in ('start_ms', 'end_ms'):
                good = type(value) is int and 0 < value < 253402300800000
            elif key == 'cycle':
                good = value in ('weekly', 'monthly')
            elif key in DETAIL_INTS:
                good = type(value) is int and 0 <= value <= 9007199254740991
            elif key in ('unified', 'on_demand_enabled'):
                good = type(value) is bool
            elif key == 'registration':
                good = (isinstance(value, dict) and set(value) == {'subject', 'email'}
                        and _registration({'methodId': 'cached_token', 'principalType': 'User',
                                           'principalId': value['subject'], 'email': value['email']})
                        == (value['subject'], value['email']))
                value = dict(value) if good else value
            else:
                good = False
            if not good:
                return None
            out[key] = value
        return out

    @staticmethod
    def quota_reply(event, provider='grok', *, include_plan=False, detail=False):
        if set(event) == {'error'}:
            raise LoginRefused('vyprsalo' if event['error'] == 'vyprsalo' else 'zlyhanie')
        if provider == 'codex':
            windows, at = event.get('windows'), event.get('observed_at')
            fields = {'window_key', 'used_percent', 'window_minutes', 'resets_at'}
            good = isinstance(windows, list) and len(windows) <= 2 and all(
                isinstance(w, dict) and set(w) == fields and w['window_key'] in ('primary', 'secondary')
                and type(w['used_percent']) is int and 0 <= w['used_percent'] <= 100
                and (w['window_minutes'] is None or (type(w['window_minutes']) is int and 0 < w['window_minutes'] <= 2147483647))
                and (w['resets_at'] is None or (type(w['resets_at']) is int and 0 < w['resets_at'] < 253402300800))
                for w in windows) and len({w['window_key'] for w in windows}) == len(windows)
            if set(event) != {'windows', 'observed_at'} or not good or type(at) is not int or not 0 < at < 253402300800:
                raise LoginRefused('zlyhanie')
            return {'windows': [dict(w) for w in windows], 'observed_at': at}
        window, ms, end = event.get('window'), event.get('observed_at_ms'), event.get('end_ms')
        good_window = window is None or (
            isinstance(window, dict) and set(window) == {'kind', 'used_pct', 'resets_at', 'source'}
            and window['kind'] == 'credits' and window['source'] == 'device_app'
            and type(window['used_pct']) in (int, float) and 0 <= window['used_pct'] <= 100
            and type(window['resets_at']) is int and 0 < window['resets_at'] < 253402300800)
        keys = {'window', 'observed_at_ms', 'end_ms'}
        if include_plan and 'plan' in event:
            keys.add('plan')
        if detail and 'detail' in event:
            keys.add('detail')
        if (set(event) != keys or not good_window
                or type(ms) is not int or not 0 < ms < 253402300800000
                or not (end is None or (type(end) is int and 0 < end < 253402300800000))):
            raise LoginRefused('zlyhanie')
        reply = {'window': window, 'observed_at_ms': ms, 'end_ms': end}
        if 'detail' in keys:
            checked = HolderLogin.checked_detail(event['detail'])
            if checked is not None:  # a foreign or unknown value drops the detail, never the window
                reply['detail'] = checked
        if 'plan' in keys:
            from grok_billing import subscription_plan
            plan = subscription_plan({'subscription_tier': event['plan']})
            if plan is not None:
                reply['plan'] = plan
        return reply

    @staticmethod
    def verdict(event):
        if set(event) == {'stav', 'dovod'} and event['stav'] in ('OVERENE', 'NEOVERENE') \
                and isinstance(event['dovod'], str) and re.fullmatch(r'[a-z_]{1,32}', event['dovod']):
            return {'stav': event['stav'], 'dovod': event['dovod']}
        if set(event) == {'error'} and isinstance(event['error'], str) and re.fullmatch(r'[a-z_]{1,32}', event['error']):
            raise LoginRefused(event['error'])
        raise LoginRefused('pomocnik_vystup')

    def login(self, name, cid, conn):
        import grok_device_challenge as gdc
        with self.lock:
            previous = self.helpers.pop(name, None)
            for key in [k for k in self.states if k[0] == name]:
                self.states.pop(key, None)
            for key in [k for k in self.verified if k[0] == name]:
                self.verified.pop(key, None)
            self.generation[name] = self.generation.get(name, 0) + 1
            mine = self.attempt[name] = self.attempt.get(name, 0) + 1
        stop(previous)  # a new attempt first ends the previous helper, which ends its CLI and lock
        child = self.start(name, 'login', cid)
        stop(self.replace(name, child))  # a concurrent request may have started one meanwhile
        reply = None
        try:
            event = helper_line(child, self.CHALLENGE_SECONDS, conn)
            if set(event) == {'error'}:
                self.verdict(event)
            if self.cfg.grok[name].get('provider', 'grok') == 'codex':
                import codex_device_challenge as cdc
                if not cdc.valid(event):
                    raise LoginRefused('challenge_neplatny')
                found, seconds = {'url': event['url'], 'code': event['code']}, event['seconds']
            else:
                found = gdc.challenge((event.get('url') or '').encode('ascii', 'replace'))
                seconds = event.get('seconds')
                if (set(event) != {'url', 'code', 'seconds'} or found != {'url': event['url'], 'code': event['code']}
                        or type(seconds) is not int or not 1 <= seconds <= gdc.ATTEMPT_SECONDS):
                    raise LoginRefused('challenge_neplatny')
            conn.sendall((json.dumps(dict(found, seconds=seconds)) + '\n').encode('ascii'))
            log('holder_login_challenge', holder=name, seconds=seconds)
            reply = self.verdict(helper_line(child, seconds + 45, conn))
        finally:
            self.release(name, child)
            # R7 N1 (R6c, round 1): also when the sign-in fails, checks begun during it are older; only the newest
            # attempt records its verdict and wakes the registered cycle, both under the lock that starts a newer one.
            with self.lock:
                self.generation[name] = self.generation.get(name, 0) + 1
                if reply is not None and self.attempt.get(name) == mine:
                    self.states[(name, cid)] = (time.monotonic(), reply)
                    if reply['stav'] == 'OVERENE':
                        self.verified[(name, cid)] = time.monotonic()  # a completed sign-in is a verification
                        self.wake[name].set()
        return reply

    def serve(self, conn):
        with conn:
            op = name = None
            try:
                if peer_uid(conn) != self.console_uid:
                    raise LoginRefused('denied')
                op, cid = read_request(conn)
                if op == 'kvota_detail':
                    reply = self.quota_detail(cid)
                elif op in ('kvota', 'kvota_plan'):
                    reply = self.quota(cid, include_plan=op == 'kvota_plan')
                else:
                    name = self.holder(cid)
                    reply = self.login(name, cid, conn) if op == 'login' else self.state(name, cid)
            except LoginRefused as refused:
                reply = {'error': str(refused)}
            except (ProviderStartError, RuntimeError, OSError, ValueError, KeyError) as problem:
                reply = {'error': 'zlyhanie' if op in QUOTA_OPS else 'nedostupne'}
                log('holder_login_unavailable', code=type(problem).__name__)
            # Codes and lengths only: never the link or the code.
            log('holder_login', op=op, holder=name,
                result=reply.get('stav') or reply.get('error') or ('ok' if op in QUOTA_OPS else None))
            try:
                conn.sendall((json.dumps(reply) + '\n').encode('ascii'))
            except OSError:
                pass


def login_server(path=LOGIN_SOCKET, group=LOGIN_GROUP):
    """Bind the login socket 0660 for one group before any thread starts (the umask is process-wide)."""
    gid = grp.getgrnam(group).gr_gid
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old = os.umask(0o177)
    try:
        srv.bind(str(path))
    finally:
        os.umask(old)
    os.chown(path, -1, gid)
    os.chmod(path, 0o660)
    srv.listen(8)
    return srv


def login_listener(handler, srv):
    """Each console connection runs in its own thread; accepting never waits for a login."""
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=handler.serve, args=(conn,), daemon=True).start()


def retry_base(outcome, previous, delay):
    """R6a-CX (obmedzenie 3): the registrar may refuse a registration that coincides with a short-lived helper of
    the same holder. The first refusal after any other outcome starts the back-off at 1 (a retry after about 2 s)
    instead of doubling a pause carried over from the sign-in wait (20 s, so about 40 s). Repeated refusals still
    double up to 120 s."""
    return 1 if outcome == 'refused' and previous != 'refused' else delay


def wait_cycle(outcome, delay, wake):
    if outcome in AUTH_BLOCKED:
        # Each holder has its own loop. Repeated wake notifications are coalesced during this pause.
        # A fixed short pause lets the manager start within about 25 s after the owner signs in on
        # the card; wakes still cannot shorten it (contract 1.1, 9. 12. 2026).
        delay = AUTH_WAIT
        time.sleep(delay)
    elif outcome in ('no_assignment', 'revoked'):
        # R2-P132: no bound connection yet; look again after the same short pause (a sign-in wake shortens it).
        delay = AUTH_WAIT
        wake.wait(delay)
    elif outcome == 'holder_mismatch':
        delay = 120
        wake.wait(delay)
    else:
        delay = 1 if outcome == 'ok' else min(delay * 2, 120)
        wake.wait(delay)
    wake.clear()
    return delay


def main():
    if os.getuid() == 0 or os.getuid() != os.geteuid():
        print('bridge_launcher_identity', file=sys.stderr); return 2
    login = pwd.getpwuid(os.getuid()).pw_name
    if login not in (REGISTRAR, reg.GROK_REGISTRAR):
        print('bridge_launcher_identity', file=sys.stderr); return 2
    cfg = Config.load(provider='grok' if login == reg.GROK_REGISTRAR else 'claude')
    if not cfg.holders:
        # R2-P132: Grok launcher installed before any Grok holder exists. It reads no input, binds no socket and
        # starts no child, so it waits instead of exiting into a restart loop (Restart=on-failure).
        log('launcher_idle', holders=0)
        serve_forever()
    lo, hi = cfg.range
    seccomp.install(sorted({e.pw_uid for e in cfg.holders.values()}), sorted({e.pw_gid for e in cfg.holders.values()}),
                    [(lo, hi)], [(lo, hi)])
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
    wake = {name: threading.Event() for name in cfg.holders}
    login = None
    if cfg.provider == 'grok':
        try:
            # Resolved once from the fixed service account, never from configuration or a request.
            console_uid = pwd.getpwnam(CONSOLE_ACCOUNT).pw_uid
            login = (HolderLogin(cfg, wake, console_uid), login_server())
        except (KeyError, OSError) as problem:
            log('holder_login_unavailable', code=type(problem).__name__)
    threading.Thread(target=listener, args=(cfg, wake, cfg.socket), daemon=True).start()
    if login is not None:
        threading.Thread(target=login_listener, args=login, daemon=True).start()
    log('launcher_ready', holders=len(cfg.holders))

    def loop(name):
        delay, last = 5, None
        while True:
            outcome = cycle(cfg, name)
            if outcome == 'no_assignment' and last != outcome:
                log('holder_waiting', holder=name)
            delay = retry_base(outcome, last, delay)
            last = outcome
            delay = wait_cycle(outcome, delay, wake[name])
    workers = [threading.Thread(target=loop, args=(n,), daemon=True) for n in cfg.holders if cfg.work[n]]
    for t in workers:
        t.start()
    for t in workers:
        t.join()
    if login is not None:  # "work": false for every holder: keep serving the login socket
        serve_forever()
    return 0


def serve_forever():
    while True:
        time.sleep(3600)


if __name__ == '__main__':
    sys.exit(main())
