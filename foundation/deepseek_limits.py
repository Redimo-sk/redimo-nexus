# SPDX-License-Identifier: AGPL-3.0-only
"""Producer for Nexus limits v1 and v2. No credential lookup, HTTP client, global cache, or model call.

The authorized caller builds a fresh Binding for its current view and generation. Supply a
BalanceRead only from that same operation with independently confirmed scope. K9 probe/work
and the native headless API presently supply no such read. Neither path implies a quota.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import re
from uuid import UUID, uuid4

METHODS = {'deepseek_headless_api': 'DeepSeek Harness API', 'deepseek_vault_api': 'DeepSeek API (K9)'}
AMOUNT = re.compile(r'(?:0|[1-9][0-9]{0,15})(?:\.[0-9]{1,12})?')


@dataclass(frozen=True)
class Binding:
    connection_id: str
    generation: int
    method: str

    def __post_init__(self):
        if (str(UUID(self.connection_id)) != self.connection_id or type(self.generation) is not int
                or self.generation < 1 or self.method not in METHODS):
            raise ValueError('invalid DeepSeek binding')

    def service(self):
        return dict(provider_id='deepseek', connection_id=self.connection_id,
                    service_id=self.method, access_mode='api')


@dataclass(frozen=True)
class BalanceRead:
    binding: Binding
    evidence_ref: str
    measured_at: datetime
    valid_until: datetime
    # True only with positive evidence that connection-level attribution is appropriate.
    # An API key, the balance response or presence of just one visible row cannot prove that.
    connection_scope_confirmed: bool
    response: dict


def _utc(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError()
    utc = value.astimezone(timezone.utc)
    return utc.replace(microsecond=utc.microsecond // 1000 * 1000)


def _stamp(value):
    return value.isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def _evidence(binding, balance, now):
    if not isinstance(balance, BalanceRead) or balance.binding != binding or balance.connection_scope_confirmed is not True:
        return 'unknown', 'ambiguous_profile'
    try:
        if str(UUID(balance.evidence_ref)) != balance.evidence_ref:
            raise ValueError()
        measured, until = _utc(balance.measured_at), _utc(balance.valid_until)
        clock = _utc(now if now is not None else datetime.now(timezone.utc))
        if until <= measured or measured > clock:
            raise ValueError()
        if clock >= until:
            return 'stale', 'expired'
        return dict(connection_id=binding.connection_id, evidence_ref=balance.evidence_ref,
                    measured_at=_stamp(measured), valid_until=_stamp(until))
    except (ValueError, TypeError, AttributeError, OverflowError):
        return 'unavailable', 'source_unavailable'


def _amount(raw):
    if not isinstance(raw, str) or not AMOUNT.fullmatch(raw):
        raise ValueError()
    amount = Decimal(raw)
    value = float(amount)
    if amount > 9007199254740991 or Decimal(str(value)) != amount:
        raise ValueError()
    return value


def service(binding, *, connected, balance=None, now=None):
    """Return one row for an explicitly authorized Binding. Caller omits unauthorized rows.
    A known shared or ambiguous account is status-only until a separately proven complete pool exists.
    No balance, capacity or utilization is inferred from documentation, a probe, or an HTTP 429.
    """
    base = dict(binding.service(), service_label=METHODS[binding.method], connection_label='DeepSeek ' + binding.connection_id[-8:])

    def state(status, reason):
        return dict(base, windows=[dict(window_id='service', label='DeepSeek API', status=status, reason=reason)])

    if connected is not True:
        return state('unavailable', 'not_connected')
    if balance is None:
        return state('unavailable', 'source_unavailable')
    proof = _evidence(binding, balance, now)
    if isinstance(proof, tuple):
        return state(*proof)
    try:
        doc = balance.response
        if not isinstance(doc, dict) or type(doc.get('is_available')) is not bool:
            raise ValueError()
        infos = doc['balance_infos']
        if not isinstance(infos, list) or not 1 <= len(infos) <= 2:
            raise ValueError()
        windows, currencies = [], set()
        for row in infos:
            currency, raw = row['currency'], row['total_balance']
            if currency not in ('USD', 'CNY') or currency in currencies:
                raise ValueError()
            value = _amount(raw)
            currencies.add(currency)
            windows.append(dict(window_id='balance-' + currency.lower(), label='Zostatok ' + currency,
                                status='measured', scope=dict(kind='connection', connection_id=binding.connection_id,
                                evidence_ref=balance.evidence_ref), quantity='remaining', unit=currency,
                                value=value, measured_at=proof['measured_at'], valid_until=proof['valid_until']))
        return dict(base, windows=windows)
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return state('unavailable', 'source_unavailable')


def service_v2(binding, *, connected, balance=None, now=None):
    """Add the balance breakdown as secondary facts, without summing it with the total.
    Caller supplies the selected connection's state. Missing evidence never supplies facts.
    """
    asof = now if now is not None else datetime.now(timezone.utc)
    row = service(binding, connected=connected, now=asof)
    row['connection_state'] = 'connected' if connected is True else 'disconnected' if connected is False else 'unknown'
    status = row['windows'][0]
    if connected is not True:
        if connected is not False:
            status.update(status='unknown', reason='ambiguous_profile')
        return row
    if balance is None:
        return row
    proof = _evidence(binding, balance, asof)
    if isinstance(proof, tuple):
        status.update(status=proof[0], reason=proof[1])
        return row
    doc = balance.response
    if not isinstance(doc, dict) or type(doc.get('is_available')) is not bool:
        return row
    infos = doc.get('balance_infos')
    if not isinstance(infos, list) or len(infos) > 2:
        return row
    codes = [item.get('currency') if isinstance(item, dict) else None for item in infos]
    if any(code not in ('CNY', 'USD') for code in codes) or len(set(codes)) != len(codes):
        return row
    facts = [dict(id='balance-sufficient', label='Zostatok postačuje na API volania',
                  value=doc['is_available'], secondary=True)]
    windows = []
    for currency, item in zip(codes, infos):
        for field, label in [('total_balance', 'Zostatok'), ('granted_balance', 'Darovaný kredit'),
                             ('topped_up_balance', 'Dobitý kredit')]:
            raw = item.get(field)
            fact = dict(id=field.replace('_', '-') + '-' + currency.lower(), label=label + ' ' + currency,
                        secondary=True)
            try:
                value = _amount(raw)
            except ValueError:
                # A signed or high-precision decimal cannot be a numeric quota. Preserve it as bounded
                # text in its own currency. Arbitrary upstream strings are never sent to the card.
                if (isinstance(raw, str) and len(raw) <= 64
                        and re.fullmatch(r'-?(?:0|[1-9][0-9]*)(?:[.][0-9]+)?', raw)):
                    facts.append(dict(fact, value=raw + ' ' + currency))
                continue
            if field == 'total_balance':
                windows.append(dict(window_id='balance-' + currency.lower(), label=label + ' ' + currency,
                                    status='measured', scope=dict(kind='connection', connection_id=binding.connection_id,
                                    evidence_ref=balance.evidence_ref), quantity='remaining', unit=currency,
                                    value=value, measured_at=proof['measured_at'], valid_until=proof['valid_until']))
            else:
                facts.append(dict(fact, unit=currency, value=value))
    if windows:
        row['windows'] = windows
    else:
        status.update(status='unknown', reason='not_reported')
    row['context'] = dict(proof, facts=facts)
    return row


def read_selected_v2(binding, *, connected, authorized_balance_reader=None, now=None):
    """Call only the selected account owner's optional, operation-specific GET /user/balance reader.
    The trusted reader checks permission and generation, including revocation, and returns BalanceRead.
    No CLI credentials, login grant, browser session, K9 probe or model call are used as fallback.
    """
    balance = None
    if connected is True and authorized_balance_reader is not None:
        try:
            balance = authorized_balance_reader(binding, method='GET', url='https://api.deepseek.com/user/balance',
                                                allow_redirects=False)
        except Exception:
            # The caller may raise a transport-specific exception containing an upstream body. Never return it.
            balance = None
    return service_v2(binding, connected=connected, balance=balance, now=now)



def read_selected_k9_v3(binding, *, connected, authorize, socket_path=None, clock=None):
    """Read through K9 after Console proves the selected connection and wallet attribution.

    The caller checks its current owner/operation grant, generation and wallet scope each
    time authorize is invoked. No verified grant means no broker request or visible row.
    """
    if binding.method != 'deepseek_vault_api' or connected is not True:
        return None
    if authorize is None or authorize(binding) is not True:
        return None
    import k9_client
    clock = clock or (lambda: datetime.now(timezone.utc))
    value = k9_client.deepseek_balance(binding.connection_id, binding.generation, socket_path=socket_path)
    if authorize(binding) is not True:
        return None
    measured = clock()
    proof = (BalanceRead(binding, str(uuid4()), measured, measured + timedelta(seconds=60), True, value)
             if value is not None else None)
    return dict(service_v2(binding, connected=True, balance=proof, now=measured), generation=binding.generation)
