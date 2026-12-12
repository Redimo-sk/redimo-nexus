# SPDX-License-Identifier: AGPL-3.0-only
"""Project an authorized Muse Code allowance sample into a private Studio card."""
from types import SimpleNamespace

from meta_bridge import UUID, _utc_ms, _windows
from provider_limits_schema import valid_service


def services(connection_id, generation, sample, now_ms, fresh_seconds):
    """Project a sample supplied by the existing holder for this exact lease.

    The caller checks the owner, lease, and generation before and after the
    holder read. This function only validates and maps the supplied observation.
    """
    if (not isinstance(connection_id, str) or not UUID.fullmatch(connection_id)
            or type(generation) is not int or generation <= 0
            or type(now_ms) is not int or now_ms <= 0
            or type(fresh_seconds) is not int or fresh_seconds <= 0
            or not isinstance(sample, dict)):
        return []
    at = sample.get('observed_at_ms')
    ttl_ms = min(fresh_seconds, 300) * 1000
    if type(at) is not int or at <= 0 or not 0 <= now_ms - at < ttl_ms:
        return []

    selection = SimpleNamespace(mode='subscription', connection_id=connection_id)
    card = {}
    try:
        windows = _windows(selection, sample, now_ms, card, version=3)
        cap = _utc_ms(at + ttl_ms)
    except (OSError, OverflowError, TypeError, ValueError):
        return []
    if 'context' not in card:
        return []
    for item in (card['context'], *windows):
        if 'valid_until' in item:
            item['valid_until'] = min(item['valid_until'], cap)

    row = dict(provider_id='meta', connection_id=connection_id, generation=generation,
               connection_label='Muse ' + connection_id, access_mode='subscription',
               service_id='muse-code', service_label='Muse Code', windows=windows, **card)
    return [row] if valid_service(row) else []
