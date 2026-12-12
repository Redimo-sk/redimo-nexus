# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Console side of POST /api-key-account (inside nexus.py, UID nexus-console).

It forwards one parsed JSON body to the K9 broker and maps the safe code to an HTTP status. It never logs,
stores or echoes the credential; the answer never contains a key, a vault reference (bao:...) or a path.
For store and rotate it adds the owner principal of the session (actor) for the consent record, for wallet_grant
and wallet_revoke (2001318) for the grant record and for wallet_status for the owner's view of it; a body that names
an actor itself is refused. The grant checks
of /owner-limits (wallet_check, wallet_revision) are server-side hooks in k9_wallet and are not offered here."""
import k9_protocol as wire

ACTIONS = frozenset(('consent_text', 'methods', 'list', 'status', 'store', 'rotate', 'verify', 'remove', 'result',
                     'wallet_grant', 'wallet_revoke', 'wallet_status'))
CONSENTED = frozenset(('store', 'rotate', 'wallet_grant', 'wallet_revoke', 'wallet_status'))
STATUS = {'invalid_request': 400, 'unsupported_method': 400, 'consent_required': 400, 'label_invalid': 400,
          'not_found': 404, 'conflict': 409, 'busy': 409, 'consent_stale': 409, 'vault_locked': 423,
          'vault_unavailable': 424}


def handle(body, socket_path=None, actor=None, *, timeout=60):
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
            answer = wire.rpc(socket_path or wire.RUN / 'console.sock', body, timeout=timeout,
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
    if body.get('action') == 'list' and body.get('provider') == 'gemini':
        from gemini_limits import from_owner_list
        answer = dict(answer, provider_limits=from_owner_list(answer.get('accounts')))
    return 200, answer
