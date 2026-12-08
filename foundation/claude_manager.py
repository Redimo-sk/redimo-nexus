# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The manager's own interactive Claude Code profile of the signed-in Ubuntu user. No brokered login."""
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import signal
import stat
import subprocess
import sys
import threading
import uuid

import claude_native

# Below the owner's own home directory from the account database, never from environment variables.
STATE = ('.local', 'state', 'redimo-nexus')
NAME = 'nexus-claude-manager'
# Persistent local disks only (`stat --file-system --format=%T`). Memory, network, FUSE and overlay are refused.
DURABLE = frozenset(('ext2/ext3', 'xfs', 'btrfs', 'zfs'))
BOOT_ID = Path('/proc/sys/kernel/random/boot_id')
BINDING = 'binding.json'
# Prepared by the installer: owned by root, group of the web service, sticky, no access for others.
REPORTS = Path('/run/redimo-nexus/manager-status')
REPORT_INTERVAL = 15
REPORT_FRESH = 60
COMMAND = 'bash /opt/redimo-nexus/current/claude-manager.sh'
STATUS_TIMEOUT = 15
THREAD_KEY = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}')
INSTANT = re.compile(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z')
LOGIN_STATES = ('idle', 'ready', 'expired', 'unverified', 'unknown', 'unavailable')
ACTIONS = ('sign-in', 'open', 'new', 'status', 'confirm-account')
NO_THREAD = {'exists': False, 'started': False, 'resets': 0}


class ProfileError(RuntimeError):
    pass


def _filesystem(path):
    kind = subprocess.run(['/usr/bin/stat', '--file-system', '--format=%T', '--', str(path)], capture_output=True,
                          timeout=5, env={'PATH': '/usr/bin:/bin'})
    return kind.stdout.strip().decode('ascii', 'replace') if kind.returncode == 0 else None


def _durable(path):
    return _filesystem(path) in DURABLE


def _home():
    return Path(pwd.getpwuid(os.getuid()).pw_dir)


def _owned(path, mask):
    """A real directory (lstat, never a link) of this account without the masked permission bits."""
    info = path.lstat()
    return stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & mask


def _private(path):
    return _owned(path, 0o077)


def _boot():
    try:
        value = BOOT_ID.read_text(encoding='ascii').strip()
        return value if str(uuid.UUID(value)) == value else None
    except (OSError, ValueError):
        return None


def _instant(value):
    return datetime.fromisoformat(value[:-1] + '+00:00')


def _now():
    return datetime.now(timezone.utc)


class Profile:
    """One profile per Ubuntu user: apart from the web service, the personal launcher and other managers."""
    def __init__(self):
        self.home = _home()
        self.base = self.home.joinpath(*STATE)
        self.root = self.base / NAME
        self.config = self.root / 'config'
        self.work = self.root / 'work'
        self.tmp = self.root / 'tmp'
        self.state = self.root / 'thread.json'

    def _path(self):
        """(directory, forbidden bits): the home and its parents of the profile, then the private parts."""
        upper = [self.home.joinpath(*STATE[:count]) for count in range(len(STATE))]
        return [(part, 0o022) for part in upper] + [(part, 0o077) for part in
                                                    (self.base, self.root, self.config, self.work, self.tmp)]

    def _on_disk(self):
        """Every level, including the directory passed as CLAUDE_CONFIG_DIR, is on a persistent local disk.

        A separately mounted config/, work/ or tmp/ (memory, network or FUSE) is refused as well.
        """
        return all(_durable(part) for part, _ in self._path())

    def usable(self):
        try:
            return (os.geteuid() != 0 and self.home.is_absolute()
                    and all(_owned(part, mask) for part, mask in self._path()) and self._on_disk())
        except (OSError, subprocess.SubprocessError):
            return False

    def prepare(self):
        """Create or check the persistent profile in the owner's home directory, fail closed.

        The official application keeps its own sign-in in `config/`. Nexus only creates that
        directory, checks its owner and mode and passes it as CLAUDE_CONFIG_DIR. It never opens,
        lists, hashes, copies, backs up, moves or removes anything inside it.
        """
        if os.geteuid() == 0:
            raise ProfileError('Open this command in your personal, non-root Ubuntu terminal.')
        try:
            durable = self.home.is_absolute() and _durable(self.home)
        except (OSError, subprocess.SubprocessError):
            durable = False
        if not durable:
            raise ProfileError('The home directory of this Ubuntu account must be on a persistent local disk.')
        try:
            for part, mask in self._path():
                if part != self.home:
                    try:
                        part.mkdir(mode=0o700)
                    except FileExistsError:
                        pass
                if not _owned(part, mask):
                    raise ProfileError('The manager profile has an unexpected owner, type or mode.')
            durable = self._on_disk()
        except (OSError, subprocess.SubprocessError):
            raise ProfileError('The manager profile cannot be prepared.') from None
        if not durable:
            raise ProfileError('The home directory of this Ubuntu account must be on a persistent local disk.')
        return self

    def environment(self, term=None):
        """Built from nothing: no inherited API key, token, cloud provider or endpoint can replace the sign-in."""
        env = {'HOME': str(self.root), 'CLAUDE_CONFIG_DIR': str(self.config), 'TMPDIR': str(self.tmp),
               'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'DISABLE_UPDATES': '1'}
        if term:
            env['TERM'] = term
        return env


def _stop(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _sign_in(profile, *, binding=False):
    """Ask the unmodified application. The sign-in notice uses only the login flag and expiry."""
    if not profile.usable():
        return 'idle', None
    try:
        process = subprocess.Popen([str(claude_native.BINARY), 'auth', 'status'], cwd=profile.work,
                                   env=profile.environment(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, start_new_session=True, umask=0o077)
        try:
            raw = process.communicate(timeout=STATUS_TIMEOUT)[0]
        finally:
            if process.returncode is None:
                _stop(process)
            process.wait(timeout=5)
            process.stdout.close()
        report = json.loads(raw) if len(raw) <= 65536 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return 'unknown', None
    if not isinstance(report, dict) or type(report.get('loggedIn')) is not bool:
        return 'unknown', None
    if not report['loggedIn']:
        return 'idle', None
    if binding:
        import claude_manager_scope
        return (claude_manager_scope.account_pin(report) if process.returncode == 0 else None), None
    ends = report.get('loginExpiresAt')
    if not isinstance(ends, str) or not INSTANT.fullmatch(ends):
        return 'ready', None
    try:
        return ('expired' if _instant(ends) <= _now() else 'ready'), ends
    except ValueError:
        return 'ready', None


def automatic_calls():
    """Nexus sends nothing to this application. Unattended calls need a separate, explicit owner decision."""
    return False


def measure(profile=None):
    """In the owner's own session: verified application, personal sign-in, permission for automatic calls.

    A connected L0+ manager is none of these. The foundation grants that state only after a live
    connection with Nexus and a confirmed task in the right thread.
    """
    application = claude_native.installed()
    profile = profile or Profile()
    login, ends = _sign_in(profile) if application else ('unavailable', None)
    return {'application': application, 'login_state': login, 'login_expires_at': ends,
            'automatic_calls': automatic_calls(), 'profile': 'persistent', 'thread': thread(profile)}


def _read(profile):
    try:
        info = profile.state.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_size > 4096:
            raise ProfileError('The manager thread record is not a private regular file.')
        record = json.loads(profile.state.read_text(encoding='ascii'))
        session = record['session']
        if (record.get('version') != 1 or str(uuid.UUID(session)) != session or type(record['resets']) is not int
                or record['resets'] < 0 or not INSTANT.fullmatch(record['created'])
                or not (record['key'] is None or THREAD_KEY.fullmatch(record['key']))):
            raise ValueError()
        return record
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise ProfileError('The manager thread record is unreadable. Start a new thread.') from None


def _replace(target, record, mode):
    draft = target.with_name(target.name + '.new')
    try:
        draft.unlink()
    except FileNotFoundError:
        pass
    descriptor = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    with os.fdopen(descriptor, 'w', encoding='ascii') as output:
        os.fchmod(descriptor, mode)
        json.dump(record, output, separators=(',', ':'))
        output.write('\n')
    os.replace(draft, target)
    return record


def _started(profile, session):
    # Existence only. The vendor names the folder; transcripts are never opened here.
    return any(path.is_file() for path in profile.config.glob('projects/*/' + session + '.jsonl'))


def thread(profile=None):
    """State for the console without the session identifier."""
    profile = profile or Profile()
    try:
        record = _read(profile) if profile.usable() else None
    except ProfileError:
        return {'exists': False, 'unreadable': True}
    if record is None:
        return {'exists': False}
    return {'exists': True, 'created': record['created'], 'resets': record['resets'],
            'started': _started(profile, record['session'])}


def bind(profile, key=None, renew=False):
    """Keep one session per thread key. A new key or an explicit renewal starts a new session.

    The key is the foundation's opaque name of the manager conversation, for example its
    connection and epoch. Earlier transcripts are left where the application wrote them.
    """
    if key is not None and (not isinstance(key, str) or not THREAD_KEY.fullmatch(key)):
        raise ProfileError('Invalid manager thread key.')
    try:
        record = _read(profile)
    except ProfileError:
        if not renew:
            raise
        record = None
    if record and not renew:
        if key is None or key == record['key']:
            return record
        if record['key'] is None:
            # The first key adopts the conversation that the owner has already opened.
            return _replace(profile.state, dict(record, key=key), 0o600)
    return _replace(profile.state, {
        'version': 1, 'session': str(uuid.uuid4()), 'created': _now().strftime('%Y-%m-%dT%H:%M:%SZ'),
        'resets': record['resets'] + 1 if record else 0, 'key': key}, 0o600)


def command(profile, record):
    """The unmodified interactive application in the manager thread. Never print mode, never bare mode."""
    session = record['session']
    return [str(claude_native.BINARY), '--resume' if _started(profile, session) else '--session-id', session]


def _notice(uid):
    return REPORTS / ('claude.%d.json' % uid)


def reporting():
    try:
        return stat.S_ISDIR(REPORTS.lstat().st_mode) and os.access(REPORTS, os.W_OK | os.X_OK)
    except OSError:
        return False


def write_report(profile, running):
    """One-way notice to the web service. No account, session identifier or credential ever enters it."""
    seen = measure(profile)
    conversation = seen['thread']
    record = {'version': 1, 'time': _now().strftime('%Y-%m-%dT%H:%M:%SZ'), 'application': seen['application'],
              'login_state': seen['login_state'], 'login_expires_at': seen['login_expires_at'],
              'automatic_calls': False, 'session_running': bool(running),
              'thread': {'exists': conversation['exists'], 'started': conversation.get('started', False),
                         'resets': conversation.get('resets', 0)}}
    try:
        if not stat.S_ISDIR(REPORTS.lstat().st_mode):
            return False
        _replace(_notice(os.getuid()), record, 0o644)
        return True
    except OSError:
        return False


def read_report(uid, now=None):
    """Service side: the latest notice written by that Ubuntu user, or None.

    The file must be a single regular file owned by the user, small, not writable by anyone
    else and exactly of the known shape. An old notice is returned as not fresh.
    """
    if type(uid) is not int or uid <= 0:
        return None
    try:
        if not stat.S_ISDIR(REPORTS.lstat().st_mode):
            return None
        descriptor = os.open(_notice(uid), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_nlink != 1
                or info.st_mode & 0o022 or not 0 < info.st_size <= 1024):
            return None
        raw = os.read(descriptor, 1025)
    except OSError:
        return None
    finally:
        os.close(descriptor)
    try:
        record = json.loads(raw.decode('ascii'))
        conversation = record['thread']
        ends = record['login_expires_at']
        if (set(record) != {'version', 'time', 'application', 'login_state', 'login_expires_at',
                            'automatic_calls', 'session_running', 'thread'}
                or type(record['version']) is not int or record['version'] != 1
                or type(record['application']) is not bool or type(record['session_running']) is not bool
                or record['automatic_calls'] is not False or record['login_state'] not in LOGIN_STATES
                or not (ends is None or (isinstance(ends, str) and INSTANT.fullmatch(ends)))
                or set(conversation) != set(NO_THREAD) or type(conversation['exists']) is not bool
                or type(conversation['started']) is not bool or type(conversation['resets']) is not int
                or not 0 <= conversation['resets'] <= 1000000 or not INSTANT.fullmatch(record['time'])):
            return None
        age = ((now or _now()) - _instant(record['time'])).total_seconds()
        if ends is not None:
            _instant(ends)
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    if age < -30:
        return None
    record.update(age_seconds=max(0, int(age)), fresh=age <= REPORT_FRESH)
    return record


def begin():
    """The step for the web: the owner opens the official application in the personal terminal.

    There is no link and no code to show. Both exist only at the application's own prompt.
    Nothing is started, stored or changed here, so a cancelled sign-in needs no cleanup.
    """
    if not claude_native.installed():
        raise claude_native.ProviderError('Overená aplikácia Claude Code nie je dostupná.')
    return {'flow': 'official_terminal', 'command': COMMAND, 'profile': 'persistent'}


def status(uid):
    """For the web service: separate marks from the owner's notice. Never a connected L0+ state."""
    application = claude_native.installed()
    seen = read_report(uid)
    login, ends, running, conversation = 'idle', None, False, dict(NO_THREAD)
    if not application:
        login = 'unavailable'
    elif seen is None:
        if not REPORTS.is_dir():
            login = 'unknown'
    elif not seen['fresh']:
        login = 'unknown'
    else:
        login, ends, running, conversation = (seen['login_state'], seen['login_expires_at'],
                                              seen['session_running'], seen['thread'])
        if login == 'ready' and ends is not None and _instant(ends) <= _now():
            login = 'expired'
    return {'application': application, 'login_state': login, 'login_expires_at': ends,
            'session_running': running, 'automatic_calls': False, 'thread': conversation,
            'reported_at': seen['time'] if seen else None}


def _single(profile):
    descriptor = os.open(profile.root / 'open.lock', os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(descriptor)
        return None
    return descriptor


def _foreground(launch, profile, shared):
    """Keep the application in the foreground of this terminal and renew the notice beside it."""
    leaving, running = [], []

    def leave(*unused):
        leaving.append(1)
        for process in running:
            process.terminate()
    for number in (signal.SIGINT, signal.SIGQUIT):
        signal.signal(number, lambda *unused: None)  # The application owns the keyboard.
    for number in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(number, leave)
    argv, extra = launch
    child = subprocess.Popen(argv, cwd=profile.work, env={**profile.environment(os.environ.get('TERM', 'xterm')), **extra})
    running.append(child)
    ended = threading.Event()

    def reap():
        child.wait()
        ended.set()
    threading.Thread(target=reap, daemon=True).start()
    while not ended.is_set():
        if leaving:
            child.terminate()
            if not ended.wait(5):
                child.kill()
                ended.wait(5)
            break
        if shared:
            write_report(profile, True)
        ended.wait(REPORT_INTERVAL)
    if shared:
        write_report(profile, False)
    code = child.poll()
    return 1 if code is None else code if code >= 0 else 128 - code


def _pin(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None


def _seal_of(pin, generation):
    return {'version': 1, 'boot': _boot(), 'generation': generation,
            'account': hashlib.sha256(('nexus-binding-v1\0' + pin).encode('ascii')).hexdigest()}


def _sealed(profile):
    """The owner's recorded confirmation in its exact shape, or None when missing or damaged."""
    target = profile.root / BINDING
    try:
        info = target.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
                or info.st_size > 1024):
            return None
        seal = json.loads(target.read_text(encoding='ascii'))
        if (not isinstance(seal, dict) or set(seal) != {'version', 'boot', 'generation', 'account'}
                or type(seal['version']) is not int or seal['version'] != 1
                or str(uuid.UUID(seal['boot'])) != seal['boot'] or not _pin(seal['account'])
                or str(uuid.UUID(seal['generation'])) != seal['generation']):
            return None
        return seal
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def binding(profile, pin, generation):
    """G6: 'verified' when the live account and the database generation match the owner's confirmation.

    The pin comes from the live 'auth status' of the official application and the generation from
    the authorized database scope. If both match the owner's last confirmation, the binding is
    'verified' also after a restart or an update of the computer (another boot_id), so the owner
    neither confirms nor signs in again. Another account, another generation, an unknown boot or a
    missing or damaged confirmation is 'unverified' and needs the owner's confirmation; there is
    no silent return.
    """
    if not _pin(pin) or _boot() is None:
        return 'unverified'
    seal = _sealed(profile)
    expected = _seal_of(pin, generation)
    if seal is None or seal['generation'] != expected['generation'] or seal['account'] != expected['account']:
        return 'unverified'
    return 'verified'


def _seal(profile, pin, generation):
    """Record the owner's confirmation for this boot. Without a known boot nothing is recorded."""
    if not _pin(pin) or _boot() is None:
        return False
    _replace(profile.root / BINDING, _seal_of(pin, generation), 0o600)
    return True


CONFIRMED, REFUSED, NO_BOOT, UNRECORDED, NO_SCOPE = 'confirmed', 'refused', 'no_boot', 'unrecorded', 'no_scope'


def _confirm(profile, generation, observed):
    """The existing database confirmation, then the local record. Never a database change without a boot.

    'unrecorded' means the database has confirmed the binding but binding.json could not be written;
    the confirmation is idempotent, so running it again records it.
    """
    import claude_manager_scope as bridge
    if not _pin(observed):
        return REFUSED
    if _boot() is None:
        return NO_BOOT
    if not bridge.confirm_account(generation, observed):
        return REFUSED
    try:
        recorded = _seal(profile, observed, generation)
    except OSError:
        recorded = False
    return CONFIRMED if recorded else UNRECORDED


def _explain(result):
    print({NO_BOOT: 'Chýba identifikátor štartu systému (boot_id). Nič sa nepotvrdilo ani nezmenilo.',
           UNRECORDED: 'Databáza väzbu potvrdila, ale lokálne potvrdenie (binding.json) sa nepodarilo uložiť. '
                       'Projekt sa neotvorí. Over priečinok profilu a spusti potvrdenie znova.',
           NO_SCOPE: 'Databáza väzbu potvrdila, ale pre potvrdenú generáciu teraz nie je platný rozsah projektu. '
                     'Projekt sa neotvorí. Správca musí overiť priradenie; potvrdenie netreba opakovať.',
           REFUSED: 'Väzbu sa nepodarilo potvrdiť.'}[result], file=sys.stderr, flush=True)


def _verified_scope(profile, scope, pin):
    import claude_manager_scope as bridge
    if binding(profile, pin, scope[1]) == 'verified':
        seal = _sealed(profile)
        if seal is not None and seal['boot'] != _boot():
            # Restart or update with the same live account and generation: continue by itself and
            # record the boot of this automatic check. A failed record does not change the decision.
            print('Po reštarte počítača: ten istý účet a tá istá generácia sú overené, väzba pokračuje.', flush=True)
            try:
                _seal(profile, pin, scope[1])
            except OSError:
                pass
        return scope
    print('Väzba manažéra nie je overená (unverified): zmenil sa účet alebo generácia, overenie zlyhalo '
          'alebo chýba údaj. Sama sa neobnoví.', flush=True)
    try:
        accepted = input('Potvrdiť ten istý osobný účet a túto generáciu? Napíš YES. Samotný Enter ponechá '
                         'osobnú aplikáciu bez projektu: ') == 'YES'
    except (EOFError, KeyboardInterrupt):
        return None
    if accepted:
        current, _ = _sign_in(profile, binding=True)
        result = _confirm(profile, scope[1], current) if current == pin else REFUSED
        if result == CONFIRMED:
            # The assignment or its validity may have changed while the owner answered: use only a
            # freshly read scope of the same generation, never the one read before the question.
            fresh = bridge.read_scope(current)
            if fresh and fresh[1] == scope[1]:
                return fresh
            # Confirmed in the database and recorded locally, but no valid scope for this generation now.
            result = NO_SCOPE
        _explain(result)
        print('Otvorí sa osobná aplikácia bez projektu.', flush=True)
    return None


def _authorized_scope(profile, pin=None):
    import claude_manager_scope as bridge
    if pin is None:
        pin, _ = _sign_in(profile, binding=True)
    if not _pin(pin):
        return None
    scope = bridge.read_scope(pin)
    if scope:
        return _verified_scope(profile, scope, pin)
    offer = bridge.nominated_project()
    if not offer:
        print('Osobný účet je prihlásený. Správca môže overiť priradenie miesta a projektu; zatiaľ sa otvorí osobná aplikácia.',flush=True)
        return None
    print(f'Pripojiť tento osobný účet Claude k projektu „{offer[4]}“ ako manažéra?')
    try:
        accepted = input('Stlač A a Enter pre pripojenie. Samotný Enter ponechá osobnú aplikáciu: ').strip().lower() == 'a'
    except (EOFError,KeyboardInterrupt):
        return None
    if accepted:
        current, _ = _sign_in(profile, binding=True)
        if _boot() is None:
            _explain(NO_BOOT)
            return None
        if current == pin and bridge.accept_nomination(offer,pin):
            scope = bridge.read_scope(pin)
            # Only the generation the owner has just accepted is recorded and used (offer[0]).
            if not scope or scope[1] != offer[0]:
                # The database accepted the nomination; only the scope for that generation is missing now.
                _explain(NO_SCOPE)
                return None
            try:
                recorded = _seal(profile, pin, scope[1])
            except OSError:
                recorded = False
            if recorded:
                return scope
            _explain(UNRECORDED)
    return None


def _launch_args(profile, scope, key, renew):
    if scope is None and key is None and (profile.root / 'mcp-thread.json').exists():
        # A previous manager conversation exists. Without a fresh scope start the ordinary
        # vendor sign-in UI without resuming either that transcript or an unrelated personal one.
        return [str(claude_native.BINARY)], {}
    if scope:
        import claude_manager_scope
        thread_id,generation,epoch,_ = scope
        key = f'm7:{thread_id}:{generation}:{epoch}'
        profile.state = profile.root / 'mcp-thread.json'
    record = bind(profile,key,renew=renew)
    argv = command(profile,record)
    if scope:
        argv.extend(claude_manager_scope.arguments(scope))
        return argv, claude_manager_scope.environment(scope)
    return argv, {}


def main(arguments):
    action = arguments[0] if arguments else 'open'
    key = arguments[1] if len(arguments) == 2 else None
    if action not in ACTIONS or len(arguments) > 2 or (action in ('status', 'sign-in') and key is not None):
        print('Usage: claude-manager.sh [sign-in|open|new|status|confirm-account] [THREAD_OR_GENERATION]', file=sys.stderr)
        return 2
    if os.geteuid() == 0:
        print('Open this command in your personal, non-root Ubuntu terminal.', file=sys.stderr)
        return 2
    os.umask(0o077)
    if action == 'status':
        profile = Profile()
        print(json.dumps(measure(profile), separators=(',', ':')))
        lock = _single(profile) if profile.usable() else None
        if lock is not None:
            # No application is open, so this one measurement is the current notice.
            write_report(profile, False)
            os.close(lock)
        return 0
    if not os.isatty(0) or not os.isatty(1):
        print('Open this command in your personal, non-root Ubuntu terminal.', file=sys.stderr)
        return 2
    if not claude_native.installed():
        print('The verified Claude Code installation is unavailable.', file=sys.stderr)
        return 1
    try:
        profile = Profile().prepare()
        if action == 'confirm-account':
            if not key or not re.fullmatch(r'[0-9a-f-]{36}', key):
                return 2
            print('Confirm this generation only if it matches the assignment you accepted: ' + key)
            try:
                answer = input('Bind the currently signed-in personal Claude account to it? Type YES: ')
            except (EOFError, KeyboardInterrupt):
                answer = ''  # a closed or interrupted input is a refusal, as for the nomination
            if answer != 'YES':
                return 1
            observed, _ = _sign_in(profile, binding=True)
            result = _confirm(profile, key, observed)
            if result == CONFIRMED:
                print('Confirmed for this connection. The project still requires a valid work lease.')
                return 0
            if result == REFUSED:
                print('No matching assignment or verified personal sign-in.',file=sys.stderr)
                return 1
            _explain(result)
            return 3 if result == UNRECORDED else 1
        lock = _single(profile)
        if lock is None:
            print('Claude Code is already open with this manager profile in another terminal.', file=sys.stderr)
            return 1
        if action == 'sign-in':
            shared = reporting()
            if not shared:
                print('Sign-in status is unavailable in Nexus.', flush=True)
            return _foreground(([str(claude_native.BINARY)], {}), profile, shared)
        pin = _sign_in(profile, binding=True)[0] if key is None else None
        signed_out_at_open = key is None and (not isinstance(pin,str) or not re.fullmatch('[0-9a-f]{64}',pin))
        scope = _authorized_scope(profile,pin) if key is None and not signed_out_at_open else None
        launch = _launch_args(profile, scope, key, action == 'new')
        sealed = _sealed(profile) if signed_out_at_open else None
        if sealed:
            import claude_manager_scope
            launch[0].extend(claude_manager_scope.waiting_arguments(sealed['generation']))
    except (ProfileError, OSError) as problem:
        print(problem if isinstance(problem, ProfileError) else 'The manager profile cannot be prepared.',
              file=sys.stderr)
        return 1
    shared = reporting()
    # The unmodified app owns this terminal, its sign-in choices and its credentials.
    print('Claude Code opens with the private manager profile of this Ubuntu account.\n'
          'Sign in inside the application (/login).\n'
          'The application keeps the sign-in in this private profile of your Ubuntu account, also\n'
          'after a restart. Nexus never reads it. After a restart the manager binding continues by\n'
          'itself when the same account and generation are confirmed; otherwise Nexus asks you.'
          + ('' if shared else '\nNexus will not show this sign-in state: its shared status directory is unavailable.'),
          flush=True)
    if signed_out_at_open and sealed:
        print('Po prihlásení v tomto okne môže pridelený manažér vyžiadať úlohu v prvom rozhovore.',flush=True)
    elif signed_out_at_open:
        print('Po osobnom prihlásení zavri Claude Code. V tomto termináli potom môžeš potvrdiť pridelený projekt.',flush=True)
    result = _foreground(launch, profile, shared)
    if result == 0 and signed_out_at_open:
        try:
            scope = _authorized_scope(profile)
            launch = _launch_args(profile,scope,None,False) if scope else None
        except (ProfileError, OSError) as problem:
            print(problem if isinstance(problem, ProfileError) else 'The manager profile cannot be prepared.',
                  file=sys.stderr)
            return 1
        if launch:
            return _foreground(launch,profile,shared)
    return result
