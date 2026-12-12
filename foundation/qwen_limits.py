# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Provider input for Nexus limits. No credential, cache, portal or login access.

Call only for connection metadata already authorized in the current instance/view.
The six current Nexus Qwen transports do not publish authoritative per-account quota
measurements to this module. A successful turn or stored credential is not a measurement.
"""
from uuid import UUID

SERVICES = {
    'qwen_account': ('subscription', 'Qwen Plus/Pro'),
    'qwen_cloud_intl_standard': ('api', 'QwenCloud Standard API · International'),
    'qwen_cloud_cn_standard': ('api', 'QwenCloud Standard API · Beijing'),
    'qwen_qianwen_cn_standard': ('api', 'Qianwen (千问AI平台) · Standard API'),
    'qwen_cloud_intl_token': ('subscription', 'QwenCloud Token Plan · International'),
    'qwen_vault_api': ('api', 'QwenCloud Standard API · Singapore · Nexus vault'),
}
_STATES = {
    'ready': ('unknown', 'not_reported'),
    'disconnected': ('unavailable', 'not_connected'),
    'source_unavailable': ('unavailable', 'source_unavailable'),
    'ambiguous': ('unknown', 'ambiguous_profile'),
}
_K9 = {'key_saved': 'ambiguous', 'verifying': 'ambiguous', 'ready': 'ready', 'removed': 'disconnected',
       'failed': 'source_unavailable', 'vault_locked': 'source_unavailable', 'vault_unavailable': 'source_unavailable'}


def _local_uuid(value):
    try:
        if not isinstance(value, str) or str(UUID(value)) != value:
            raise ValueError
    except ValueError:
        raise ValueError('invalid Qwen connection binding') from None
    return value


def service(connection_id, access_method, *, state):
    """Project one authorized local connection. 'ambiguous' means its provider identity is unconfirmed."""
    connection_id = _local_uuid(connection_id)
    if access_method not in SERVICES or state not in _STATES:
        raise ValueError('unknown Qwen method or binding state')
    mode, label = SERVICES[access_method]
    status, reason = _STATES[state]
    return {'provider_id': 'qwen', 'connection_id': connection_id, 'service_id': access_method,
            'access_mode': mode, 'connection_label': 'Qwen · ' + connection_id[-8:], 'service_label': label,
            'windows': [{'window_id': 'service', 'label': 'Kvóta', 'status': status, 'reason': reason}]}


def from_k9_accounts(accounts, *, studio=False):
    """Convert the current authorized K9 list(provider='qwen') response. Replace the previous view.

    Entries without a bound readiness connection cannot be published with an invented ID.
    Reject inconsistent inputs as a whole; the collector must invalidate a previous snapshot on failure.
    Never pass account UUIDs, owner-supplied labels, timestamps of login or free-form provider data to the UI.
    """
    if not isinstance(accounts, dict) or set(accounts) != {'accounts'} or not isinstance(accounts['accounts'], list):
        raise ValueError('Qwen account list unavailable')
    services, seen, owners = [], set(), set()
    for row in accounts['accounts']:
        if (not isinstance(row, dict) or row.get('provider') != 'qwen' or row.get('access_method') != 'qwen_vault_api'
                or row.get('state') not in _K9 or type(row.get('generation')) is not int or row['generation'] < 1):
            raise ValueError('invalid Qwen account list')
        account = _local_uuid(row.get('account_id'))
        if account in owners:
            raise ValueError('ambiguous Qwen account binding')
        owners.add(account)
        cid = row.get('connection_id')
        if cid is None:
            continue
        entry = service(cid, 'qwen_vault_api', state=_K9[row['state']])
        if cid in seen:
            raise ValueError('ambiguous Qwen connection binding')
        seen.add(cid)
        if row['state'] != 'removed':
            if studio:
                # The broker generation is the credential generation. Console
                # separately attaches and revalidates the readiness generation.
                entry['connection_state'] = 'connected' if row['state'] == 'ready' else 'unknown'
            services.append(entry)
    return {'version': 3 if studio else 1, 'services': services}


def _collect_vault(owner_account_route, *, studio):
    """Use the existing list route from an owner-authorized console context.
    Pass the route callable for this view. A failed read must invalidate any prior snapshot in the caller.
    """
    status, body = owner_account_route({'action': 'list', 'provider': 'qwen'})
    if status != 200:
        raise ValueError('Qwen account list unavailable')
    return from_k9_accounts(body, studio=studio)


def collect_vault_v1(owner_account_route):
    return _collect_vault(owner_account_route, studio=False)


def collect_vault_v3(owner_account_route):
    return _collect_vault(owner_account_route, studio=True)
