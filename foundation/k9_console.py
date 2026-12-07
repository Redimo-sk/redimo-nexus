# SPDX-License-Identifier: AGPL-3.0-only
"""Console side of the K9 boundary. No OpenBao credential or reference is returned."""
import uuid

import k9_protocol as wire


def invoke(provider, mode, method, data):
    action = data['action']
    fields = {
        'connect': {'request_id', 'connection_id', 'credential', 'model', 'api_consent', 'label'},
        'rotate': {'request_id', 'account_id', 'version', 'credential', 'model', 'api_consent'},
        'remove': {'request_id', 'account_id'},
        'list': set(),
        'status': {'account_id'},
    }
    allowed = fields[action]
    if set(data) - allowed - {'action', 'provider', 'mode', 'access_method'}:
        return {'ready': False, 'login_state': 'denied'}
    request = {key: data.pop(key) if key == 'credential' else data[key]
               for key in allowed if key in data}
    # The current UI predates request IDs. Explicit IDs make retried HTTP
    # operations idempotent. A legacy submission is a separate owner action.
    if action == 'connect':
        request.setdefault('request_id', str(uuid.uuid4()))
    try:
        result = wire.rpc('console', {'action': action, 'provider': provider, 'method': method,
                                      'mode': mode, **request})
    except wire.Refused as exc:
        result = {'error': str(exc)}
    if 'error' in result:
        return {'ready': False, 'login_state': result['error'] if result['error'] in wire.STATES else 'unavailable'}
    return result
