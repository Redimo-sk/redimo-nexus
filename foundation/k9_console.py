# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Console side of POST /api-key-account (inside nexus.py, UID nexus-console).

It forwards one parsed JSON body to the K9 broker and maps the safe code to an HTTP status. It never logs,
stores or echoes the credential; the answer never contains a key, a vault reference (bao:...) or a path.
For store and rotate it adds the owner principal of the session (actor) for the consent record, for wallet_grant
and wallet_revoke (2001318) for the grant record, for wallet_status for the owner's view of it and for model_preview
and model_apply for the audit row of a model change; a body that names an actor itself is refused. The grant checks
of /owner-limits (wallet_check, wallet_revision) are server-side hooks in k9_wallet and are not offered here. A
refusal passes on only its code, and for stale_revision, stale_model and model_unconfirmed the public fields of the
contract K3 point 5 (record, revision, models, selectable); nothing else of the broker's answer."""
import k9_protocol as wire

ACTIONS = frozenset(('consent_text', 'methods', 'list', 'status', 'store', 'rotate', 'verify', 'remove', 'result',
                     'wallet_grant', 'wallet_revoke', 'wallet_status', 'model_preview', 'model_apply',
                     'connect', 'identity_text'))
CONSENTED = frozenset(('store', 'rotate', 'wallet_grant', 'wallet_revoke', 'wallet_status'))
# The owner principal also names who looked at and who changed a model (k9_model_change.actor, contract K3 point 5).
WITH_ACTOR = CONSENTED | frozenset(('model_preview', 'model_apply', 'connect'))
STATUS = {'invalid_request': 400, 'unsupported_method': 400, 'consent_required': 400, 'label_invalid': 400,
          'model_unsupported': 400, 'no_change': 400, 'not_found': 404, 'conflict': 409, 'busy': 409,
          'consent_stale': 409, 'stale_target': 409, 'stale_revision': 409, 'stale_model': 409,
          'model_unconfirmed': 409, 'request_mismatch': 409, 'vault_locked': 423, 'vault_unavailable': 424,
          # dedicated K9 place (interface 2001367 V2 point 1.7)
          'instance_changed': 409, 'not_connected': 409, 'api_not_allowed': 409,
          'identity_confirm_required': 400, 'identity_confirm_stale': 409}
# The fields a refusal passes on with its code (contract K3 point 5); every other refusal is {"error"} only.
PASSED = {'stale_revision': ('record', 'revision', 'models', 'selectable'), 'stale_model': ('record',),
          'model_unconfirmed': ('record',)}


def handle(body, socket_path=None, actor=None, *, timeout=60):
    """body: the parsed JSON object of the request; actor: the owner principal that nexus.py guard_owner set
    for this request (AUDIT_ACTOR). Returns (http_status, answer)."""
    try:
        if not isinstance(body, dict) or body.get('action') not in ACTIONS or 'actor' in body:
            return 400, {'error': 'invalid_request'}
        if body['action'] in WITH_ACTOR:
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
        return STATUS[code], dict({name: answer[name] for name in PASSED.get(code, ()) if name in answer}, error=code)
    if body.get('action') == 'list' and body.get('provider') == 'gemini':
        from gemini_limits import from_owner_list
        answer = dict(answer, provider_limits=from_owner_list(answer.get('accounts')))
    return 200, answer
