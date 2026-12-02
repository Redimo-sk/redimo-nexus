# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Token-free owner health channel. Clients never send a command or a credential."""
import os
from pathlib import Path
import socket
import sys
import time

CHANNEL='/run/redimo-nexus-vault-health.sock'
STATES=frozenset(('awaiting_owner','sealed','configure','ready','unavailable'))


def snapshot():
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(1.5)
            client.connect(CHANNEL)
            with client.makefile('rb') as stream:
                raw=stream.readline(32).decode('ascii')
            state=raw.removesuffix('\n')
            if raw.endswith('\n') and state in STATES:
                return {'state':state}
    except (OSError,ValueError):
        pass
    return {'state':'unavailable'}


def measure():
    # The console process has neither this socket's UID nor an OpenBao grant.
    from local_vault import call
    state=call('GET','sys/seal-status',timeout=.5)
    if state.get('initialized') is False and state.get('sealed') is True:
        return 'awaiting_owner'
    if state.get('initialized') is not True:
        return 'unavailable'
    if state.get('sealed') is True:
        return 'sealed'
    if state.get('sealed') is not False:
        return 'unavailable'
    public=call('GET','sys/internal/ui/mounts',timeout=.5)['data']['secret']
    mount=public.get('nexus/')
    if mount is None:
        return 'configure'
    if mount.get('type')=='kv' and mount.get('options',{}).get('version')=='2':
        return 'ready'
    return 'unavailable'


def serve():
    if os.environ.get('LISTEN_FDS')!='1' or os.environ.get('LISTEN_PID')!=str(os.getpid()):
        raise RuntimeError('systemd health socket required')
    with socket.socket(fileno=3) as listener:
        listener.settimeout(90)
        checked=-10
        state='unavailable'
        while True:
            try:
                peer,_=listener.accept()
            except TimeoutError:
                return
            with peer:
                if time.monotonic()-checked>=3:
                    try:
                        state=measure()
                    except Exception:
                        state='unavailable'
                    checked=time.monotonic()
                peer.settimeout(.3)
                try:
                    peer.sendall((state+'\n').encode('ascii'))
                except OSError:
                    pass


if __name__=='__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    serve()
