# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Console side of POST /api-key-account (inside nexus.py, UID nexus-console).

It forwards one parsed JSON body to the K9 broker and maps the safe code to an HTTP status. It never logs,
stores or echoes the credential; the answer never contains a key, a vault reference (bao:...) or a path.
For store and rotate it adds the owner principal of the session (actor) for the consent record; a body that
names an actor itself is refused."""
import filecmp
import grp
from pathlib import Path
import stat

import k9_protocol as wire

ACTIONS = frozenset(('consent_text', 'list', 'status', 'store', 'rotate', 'verify', 'remove', 'result'))
CONSENTED = frozenset(('store', 'rotate'))
STATUS = {'invalid_request': 400, 'unsupported_method': 400, 'consent_required': 400, 'label_invalid': 400,
          'not_found': 404, 'conflict': 409, 'busy': 409, 'consent_stale': 409, 'vault_locked': 423,
          'vault_unavailable': 424}


def kimi_installed():
    """Only installation metadata; this check does not open a vault or a provider session."""
    import kimi_native
    try:
        p = wire.ADAPTERS / 'kimi_vault_api'
        source = wire.HERE / 'k9-adapter-kimi_vault_api.py'
        for path in (wire.ADAPTERS, p):
            meta = path.lstat()
            if meta.st_uid != 0 or meta.st_mode & 0o022 or path.is_symlink():
                return False
        marker = Path('/etc/redimo-nexus/k9-kimi-device-id').lstat()
        return (kimi_native.available() and p.is_file() and bool(p.stat().st_mode & 0o111)
                and filecmp.cmp(source, p, shallow=False) and stat.S_ISREG(marker.st_mode) and not marker.st_uid
                and marker.st_gid == grp.getgrnam('nxv-kimi').gr_gid
                and stat.S_IMODE(marker.st_mode) == 0o440 and marker.st_size == 36)
    except (OSError, KeyError):
        return False


def kimi_choices(cur):
    """Use only the active owner's approved seats in the first thread. No provider I/O."""
    cur.execute("""SELECT DISTINCT s.connection_id, s.display_name AS name
                   FROM owner_readiness_scope s JOIN owner_console_threads t ON t.id=s.thread_id
                   WHERE t.thread_key='first' AND s.identity_ok=1 AND s.api_allowed=1
                   AND s.provider_key='kimi' AND s.access_mode='api' AND s.access_method='kimi_vault_api'
                   AND s.connection_id IS NOT NULL ORDER BY name,s.connection_id""")
    return cur.fetchall()


def handle(body, socket_path=None, actor=None):
    """body: the parsed JSON object of the request; actor: the owner principal that nexus.py guard_owner set
    for this request (AUDIT_ACTOR). Returns (http_status, answer)."""
    try:
        if not isinstance(body, dict) or body.get('action') not in ACTIONS or 'actor' in body:
            return 400, {'error': 'invalid_request'}
        if body['action'] in CONSENTED:
            if not isinstance(actor, str) or not actor:
                return 403, {}
            body['actor'] = actor
        try:
            answer = wire.rpc(socket_path or wire.RUN / 'console.sock', body, timeout=60,
                              expect_uid=wire.uid_of(wire.BROKER))
        except wire.Refused as exc:
            answer = {'error': exc.code}
    finally:
        if isinstance(body, dict):
            body.pop('credential', None)
    code = answer.get('error')
    if code is not None:
        code = code if code in STATUS else 'vault_unavailable'
        return STATUS[code], {'error': code}
    return 200, answer
