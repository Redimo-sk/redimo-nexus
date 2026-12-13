# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 work client for provider adapters in the dispatch process (nexus.py and agent_dispatch, UID nexus-console).

work() never sees a key or a vault reference. The broker admits only the exact current readiness connection
bound to a verified account (state ready, current generation, flow vault_worker_api)."""
import k9_protocol as wire


def work(connection_id, generation, model, prompt, *, selection_id, consent_revision, socket_path=None):
    """Returns {'text': str} or {'error': code}. selection_id is the claimed K9 chat selection, a canonical lowercase
    UUID, and consent_revision the owner's chat consent revision claimed with it, an int >= 1; anything else is
    invalid_request and the broker is not called (contract 2001341 point 5a). Codes: not_found, conflict (stale
    generation or connection), api_not_allowed (the selection or the consent does not admit the call; the provider
    was not called), busy, vault_locked, vault_unavailable, unavailable, invalid_request and the adapter codes of
    k9_protocol.ADAPTER_ERRORS."""
    try:
        wire.chat_call(selection_id, consent_revision)
    except wire.Refused as exc:
        return {'error': exc.code}
    message = {'action': 'work', 'connection_id': connection_id, 'generation': generation, 'model': model or '',
               'prompt': prompt, 'selection_id': selection_id, 'consent_revision': consent_revision}
    try:
        answer = wire.rpc(socket_path or wire.RUN / 'console.sock', message, timeout=wire.TIMEOUT,
                          expect_uid=wire.uid_of(wire.BROKER))
    except wire.Refused as exc:
        return {'error': exc.code}
    if set(answer) == {'text'} and isinstance(answer['text'], str):
        return {'text': answer['text']}
    code = answer.get('error')
    return {'error': code if code in wire.ERRORS or code in wire.ADAPTER_ERRORS else 'unavailable'}



def deepseek_balance(connection_id, generation, *, socket_path=None):
    """Call the Console-only broker for an already authorized DeepSeek selection."""
    try:
        answer = wire.rpc(socket_path or wire.RUN / 'console.sock',
                          {'action': 'balance', 'connection_id': connection_id, 'generation': generation},
                          timeout=65, expect_uid=wire.uid_of(wire.BROKER))
    except wire.Refused:
        return None
    if set(answer) != {'balance'} or not isinstance(answer['balance'], dict):
        return None
    return answer['balance']
