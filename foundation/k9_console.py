# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Console side of POST /api-key-account (inside nexus.py, UID nexus-console).

It forwards one parsed JSON body to the K9 broker and maps the safe code to an HTTP status. It never logs,
stores or echoes the credential; the answer never contains a key, a vault reference (bao:...) or a path."""
import k9_protocol as wire

ACTIONS = frozenset(('list', 'status', 'store', 'rotate', 'verify', 'remove', 'result'))
STATUS = {'invalid_request': 400, 'unsupported_method': 400, 'consent_required': 400, 'label_invalid': 400,
          'not_found': 404, 'conflict': 409, 'busy': 409, 'vault_locked': 423, 'vault_unavailable': 424}


def handle(body, socket_path=None):
    """body: the parsed JSON object of the request. Returns (http_status, answer)."""
    try:
        if not isinstance(body, dict) or body.get('action') not in ACTIONS:
            return 400, {'error': 'invalid_request'}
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
