# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# B1 live negative tests (architect 2(d)), run as nexus-bridge-registrar inside an isolated container.
import ctypes, os, pwd, signal, socket, subprocess, sys, threading, time
sys.path.insert(0, '/opt/redimo-nexus/current')
import nexus_bridge_launcher as L
import bridge_launcher_seccomp as S
res = []
def ok(name, cond, detail=''):
    res.append(bool(cond)); print(('PASS ' if cond else 'FAIL ') + name + ((' ' + detail) if detail else ''), flush=True)
def status(pid='self'):
    out = {}
    for line in open(f'/proc/{pid}/status'):
        k, _, v = line.partition(':'); out[k] = v.strip()
    return out
st = status()
print('registrar Uid', st['Uid'], 'CapEff', st['CapEff'], 'CapAmb', st['CapAmb'], 'NoNewPrivs', st['NoNewPrivs'], flush=True)
ok('registrar_only_setuid_setgid_setpcap', int(st['CapEff'], 16) == 0x1c0 and int(st['CapPrm'], 16) == 0x1c0 and st['NoNewPrivs'] == '1', st['CapEff'])
cfg = L.Config.load(); lo, hi = cfg.range
S.install([e.pw_uid for e in cfg.holders.values()], sorted({e.pw_gid for e in cfg.holders.values()}), [(lo, hi)], [(lo, hi)])
print('seccomp installed', flush=True)
def infork(fn):
    pid = os.fork()
    if pid == 0:
        try:
            fn(); os._exit(0)
        except PermissionError:
            os._exit(1)
        except OSError:
            os._exit(2)
        except BaseException:
            os._exit(3)
    _, s = os.waitpid(pid, 0)
    return os.WEXITSTATUS(s) if os.WIFEXITED(s) else -os.WTERMSIG(s)
h = pwd.getpwnam('nx-holder'); w = pwd.getpwnam('nxbridge-7'); o = pwd.getpwnam('nx-other')
ok('setuid_0_eperm', infork(lambda: os.setuid(0)) == 1)
ok('setresuid_0_eperm', infork(lambda: os.setresuid(0, 0, 0)) == 1)
ok('setgid_0_eperm', infork(lambda: os.setgid(0)) == 1)
ok('setresuid_foreign_eperm', infork(lambda: os.setresuid(o.pw_uid, o.pw_uid, o.pw_uid)) == 1)
ok('setresgid_foreign_eperm', infork(lambda: os.setresgid(o.pw_gid, o.pw_gid, o.pw_gid)) == 1)
ok('setreuid_foreign_eperm', infork(lambda: os.setreuid(o.pw_uid, o.pw_uid)) == 1)
ok('setgroups_add_eperm', infork(lambda: os.setgroups([h.pw_gid])) == 1)
ok('setgroups_empty_allowed', infork(lambda: os.setgroups([])) == 0)
ok('holder_identity_allowed', infork(lambda: (os.setgroups([]), os.setresgid(h.pw_gid, h.pw_gid, h.pw_gid), os.setresuid(h.pw_uid, h.pw_uid, h.pw_uid))) == 0)
ok('worker_identity_allowed', infork(lambda: (os.setgroups([]), os.setresgid(w.pw_gid, w.pw_gid, w.pw_gid), os.setresuid(w.pw_uid, w.pw_uid, w.pw_uid))) == 0)
libc = ctypes.CDLL(None, use_errno=True)
ok('x32_setuid_killed', infork(lambda: libc.syscall(0x40000000 | 105, 0)) == -signal.SIGSYS)
for name, entry in (('holder', h), ('worker', w)):
    c = L.spawn(entry, ['/bin/sleep', '5'], dict(L.ENV_KEEP))
    time.sleep(0.4); s = status(c.pid)
    ok(f'child_{name}_same_pid_is_program', open(f'/proc/{c.pid}/cmdline','rb').read().split(b'\0')[0] == b'/bin/sleep')
    caps = [s[k] for k in ('CapInh', 'CapPrm', 'CapEff', 'CapBnd', 'CapAmb')]
    ok(f'child_{name}_caps_all_zero', all(int(x, 16) == 0 for x in caps), ' '.join(caps))
    ok(f'child_{name}_ids_no_groups', s['Uid'].split() == [str(entry.pw_uid)] * 4 and s['Gid'].split() == [str(entry.pw_gid)] * 4
       and s['Groups'] == '' and s['NoNewPrivs'] == '1', s['Uid'] + '|' + s['Gid'] + '|' + s['Groups'])
    L.stop(c)
    ok(f'stop_{name}_child_ended', c.returncode is not None, str(c.returncode))
    c = L.spawn(entry, ['/bin/sleep', '5'], dict(L.ENV_KEEP)); time.sleep(0.2)
    L._signal(c, signal.SIGTERM)  # helper path only: the life pipe stays open
    try:
        c.wait(5)
    except subprocess.TimeoutExpired:
        pass
    ok(f'signal_{name}_via_pidfd_helper', c.returncode == -signal.SIGTERM, str(c.returncode))
    L.stop(c)
    ok(f'stop_{name}_pidfd_closed', getattr(c, 'nexus_pidfd', 0) is None, str(getattr(c, 'nexus_pidfd', 0)))
    e = L.spawn(entry, ['/usr/bin/python3', '-I', '-c', 'import os,time;time.sleep(.3);print(",".join(sorted(os.environ)))'], dict(L.ENV_KEEP))
    keys = e.stdout.read().decode().strip(); e.wait(5)
    ok(f'child_{name}_env_allowlist', keys == ",".join(sorted(L.ENV_KEEP)), keys)
for name, entry in (('root', pwd.getpwnam('root')), ('foreign', o)):
    try:
        c = L.spawn(entry, ['/bin/sleep', '5'], dict(L.ENV_KEEP)); L.stop(c); ok(f'spawn_{name}_refused', False)
    except RuntimeError as e:
        ok(f'spawn_{name}_refused', str(e) == 'spawn_identity')
r, wfd = os.pipe(); pid = os.fork()
if pid == 0:
    c = L.spawn(h, ['/bin/sleep', '30'], dict(L.ENV_KEEP)); os.write(wfd, str(c.pid).encode()); time.sleep(30); os._exit(0)
cpid = int(os.read(r, 32)); os.kill(pid, signal.SIGKILL); os.waitpid(pid, 0)
gone = False
for _ in range(50):
    try:
        gone = status(cpid).get('State', 'Z').startswith(('Z', 'X'))
    except OSError:
        gone = True
    if gone:
        break
    time.sleep(0.1)
ok('child_ends_when_launcher_dies', gone)
wake = {n: threading.Event() for n in cfg.holders}
threading.Thread(target=L.listener, args=(cfg, wake), daemon=True).start()
for _ in range(50):
    if L.SOCKET.exists():
        break
    time.sleep(0.1)
CLIENT = 'import socket,time;time.sleep(.3);s=socket.socket(socket.AF_UNIX);s.connect("/run/redimo-nexus-bridge/launch.sock");print(s.recv(16).decode().strip())'
for name, entry, want in (('holder', h, 'ok'), ('worker_not_holder', w, 'denied')):
    c = L.spawn(entry, ['/usr/bin/python3', '-I', '-c', CLIENT], dict(L.ENV_KEEP))
    out = c.stdout.read().decode().strip(); c.wait(5)
    ok(f'peercred_{name}_{want}', out == want, out)
ok('holder_wake_set', wake['nx-holder'].is_set())
open('/run/redimo-nexus-bridge/ready', 'w').close()
for _ in range(200):
    if os.path.exists('/run/redimo-nexus-bridge/done'):
        break
    time.sleep(0.1)
print('RESULT ' + ('PASS' if all(res) else 'FAIL') + f' {sum(res)}/{len(res)}', flush=True)
sys.exit(0 if all(res) else 1)