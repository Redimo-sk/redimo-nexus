# SPDX-License-Identifier: AGPL-3.0-only
"""Start a native process from the authenticated provider worker."""
from contextlib import contextmanager
import os
from pathlib import Path
import pwd
import signal
import stat
import subprocess
import threading

import k9_protocol as wire
import local_vault


def terminate(proc):
    try:
        # The approved native program and its children remain in this session.
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait(timeout=5)


class Runtime:
    def __init__(self):
        self.principal = pwd.getpwuid(os.getuid()).pw_name
        self.locks = [threading.Lock() for _ in range(64)]
        self.children = [dict() for _ in self.locks]

    def stripe(self, cid):
        return int(cid.replace('-', ''), 16) % len(self.locks)

    @contextmanager
    def spawn_with_api_key(self, connection_id, generation, argv, *, probe=None):
        """Yield the tracked process. Its only externally visible result is an exit status."""
        cid = wire.identifier(connection_id)
        wire.require(type(generation) is int and generation > 0)
        index = self.stripe(cid)
        args = {'connection_id': cid, 'generation': generation}
        if probe is not None:
            args['probe'] = wire.identifier(probe)
        with self.locks[index]:
            wire.require(cid not in self.children[index], 'busy')
            lease = wire.rpc('readers', {'action': 'lease', **args})
            if 'error' in lease:
                raise wire.Refused(lease['error'])
            try:
                method = lease['method']
                ref = lease['ref']
                _, _, worker, provider, bound_method, _ = ref.split(':')
                wire.require(worker == self.principal and method == bound_method)
                env_name = wire.method_for(provider, method)['env']
                key = local_vault.read_lease(ref)
            finally:
                # The root helper removes the file. The broker revokes the token
                # before spawn, including when a local read fails.
                result = wire.rpc('readers', {'action': 'consume', 'connection_id': cid, 'generation': generation,
                                              'lease_id': lease['lease_id']})
                if 'error' in result:
                    raise wire.Refused(result['error'])
                wire.require(result.get('released') is True)
            wire.require(isinstance(key, str) and key and all(key not in arg for arg in argv))
            env = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'HOME': '/nonexistent'}
            if env_name:
                env[env_name] = key
            try:
                proc = subprocess.Popen(argv, env=env, start_new_session=True,
                                        stdin=subprocess.DEVNULL if env_name else subprocess.PIPE,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.children[index][cid] = proc
            finally:
                if env_name:
                    env.pop(env_name, None)
        try:
            if not env_name:
                with proc.stdin:
                    proc.stdin.write(key.encode('utf-8') + b'\n')
            del key
            yield proc
        finally:
            with self.locks[index]:
                if self.children[index].get(cid) is proc:
                    terminate(proc)
                    del self.children[index][cid]

    def stop(self, cid):
        index = self.stripe(cid)
        with self.locks[index]:
            proc = self.children[index].get(cid)
            if proc:
                terminate(proc)
                del self.children[index][cid]


def adapter(method):
    path = wire.ADAPTERS / method
    try:
        info = path.lstat()
    except OSError:
        raise wire.Refused('adapter_unavailable') from None
    wire.require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022
                 and os.access(path, os.X_OK), 'adapter_unavailable')
    return str(path)


def serve(provider):
    from k9_broker import uid

    runtime = Runtime()
    wire.require(wire.principal(provider) == runtime.principal)
    broker_uid = uid(wire.BROKER)

    def invoke(_, data):
        cid = wire.identifier(data.get('connection_id'))
        if data.get('action') == 'stop':
            runtime.stop(cid)
            return {'stopped': True}
        action = data.get('action')
        wire.require(action in ('probe', 'work'))
        # The broker obtains the method from the approved binding.
        method = data['method']
        wire.method_for(provider, method)
        probe = wire.identifier(data['request_id']) if action == 'probe' else None
        argv = [adapter(method), action, data['model']]
        try:
            with runtime.spawn_with_api_key(cid, data['generation'], argv, probe=probe) as proc:
                return {'state': 'ready' if proc.wait(timeout=60) == 0 else 'rejected'}
        except wire.Refused as exc:
            return {'state': str(exc)}
        except local_vault.VaultError as exc:
            if exc.status in (503, 'sealed or wrong installation'):
                return {'state': 'vault_locked'}
            return {'state': 'unavailable'}
        except (OSError, subprocess.SubprocessError):
            return {'state': 'unavailable'}

    wire.Server(wire.activated()['worker'], invoke, lambda peer: peer == broker_uid).serve_forever()


if __name__ == '__main__':
    import sys
    serve(sys.argv[1])
