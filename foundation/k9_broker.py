# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 broker (UID nexus-k9): API-key accounts whose value lives only in the Nexus OpenBao.

Console socket (peer nexus-console only): consent_text, methods, list, status, store, rotate, verify, remove,
result, wallet_grant, wallet_revoke, wallet_status, model_preview and model_apply for the route
/api-key-account, work for k9_client, balance, wallet_check and wallet_revision for the owner card (2001318).
Readers socket (peers nxv-<provider> only): lease and consume of one broker ticket. A key arrives only in store or
rotate; it is written to OpenBao with CAS and dropped. It is never logged, put in the database, returned or passed
on. The broker token comes only from
$CREDENTIALS_DIRECTORY/k9-broker-token; its policy has no read on any value."""
import argparse
from contextlib import contextmanager
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
import uuid

# The units run python3 -I, which keeps the script directory off sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import k9_protocol as wire
import k9_vault
import local_vault

TICKET_SECONDS = 30
LEASE_SECONDS = 10
# Renewals of the broker token tried 1 s apart after the vault answers ready, before the 30 s retry (incident 4.1).
RENEW_QUICK = 3
PROBE_TIMEOUT = 90
WORK_TIMEOUT = 330
# K9 alive (interface 2001367 V2 point 4, decision A of the architect, row 2001386): the place of a ready account
# with a current active binding and api_allowed=1 is checked every ALIVE_EVERY seconds, half of fresh_seconds
# (120 s) of unit 0096; not within ALIVE_EVERY after a successful work answer (the work reported itself) and not
# for ALIVE_QUIET after a no-credit answer of work, until a work or a verify succeeds. ALIVE_REJECTED rejected keys
# in a row fail the account without a report. At most ALIVE_PARALLEL checks run at once; each waits ALIVE_TIMEOUT
# for the worker, whose runtime gives the adapter 20 s. A round starts every ALIVE_TICK seconds.
ALIVE_EVERY = 60
ALIVE_QUIET = 900
ALIVE_REJECTED = 2
ALIVE_PARALLEL = 4
ALIVE_TIMEOUT = 40
ALIVE_TICK = 5
# The adapters' answer for no credit or no quota (402, 429 insufficient_quota or a spending limit). Proposed, not
# yet in ADAPTER_ERRORS: until the protocol, the adapters and the chat route carry it, no answer has it.
NO_CREDIT = frozenset(('provider_no_credit',))
# model_apply (contract K3 v4 point 3): the account fence is awaited at most 30 s and a row lock at most 10 s, together
# less than the 60 s the console waits, so a change is never written after the console gave its answer up.
APPLY_FENCE_SECONDS = 30
APPLY_LOCK_SECONDS = 10
MAX_PROMPT = 600000
KEY_TEXT = re.compile(r'[!-~]{8,16384}')
TOKEN_TEXT = re.compile(r'[A-Za-z0-9._-]{1,4096}')
# Consent record (route contract with Konzola, RSaK): the version and language of the sentence shown at the click
# and the owner principal that the console takes from the session (nexus.py guard_owner, AUDIT_ACTOR).
CONSENT_VERSION = re.compile(r'[a-z0-9][a-z0-9.-]{0,39}')
CONSENT_LANG = re.compile(r'[a-z]{2,3}(?:-[A-Z]{2})?')
CONSENT_SHA = re.compile(r'[0-9a-f]{64}')
ACTOR_TEXT = re.compile(r'(?:unix:[0-9]{1,10}:|windows:S-1-)[!-~]{1,160}')
# The consent text the wizard shows right above "Pripojiť". The console takes it from consent_text and shows exactly
# this text; store and rotate send back its version, language and SHA-256 of the UTF-8 text. Anything other than the
# current entry is consent_stale (409): the owner saw another wording, so the broker records no consent and stores
# no key. A new wording is a new version here; an old version stays listed, so its records keep naming its wording.
# k9-pripojit-3 (architect, 8. 12.) is empty: the CEO did not order the k9-pripojit-2 sentence (a recommendation of
# quality management), so nothing is shown above "Pripojiť" and the click itself is the consent.
CONSENT_TEXTS = {
    'k9-pripojit-2': ('sk', 'Kliknutím na Pripojiť súhlasíš, aby Nexus týmto kľúčom volal poskytovateľa. Volania '
                            'vrátane overenia môže poskytovateľ účtovať na tvoj účet. Kľúč sa uloží do trezoru a '
                            'spojenie sa hneď overí.'),
    'k9-pripojit-3': ('sk', ''),
}
CONSENT_CURRENT = 'k9-pripojit-3'
FIELDS = {
    'consent_text': ({'action'}, set()),
    'methods': ({'action'}, set()),
    'list': ({'action'}, {'provider'}),
    'status': ({'action', 'account_id'}, set()),
    'store': ({'action', 'provider', 'access_method', 'label', 'credential', 'request_id', 'actor'},
              {'api_consent', 'consent_version', 'consent_lang', 'consent_sha256', 'model', 'expected_model',
               'identity_confirm'}),
    'rotate': ({'action', 'account_id', 'credential', 'expected_generation', 'request_id', 'actor'},
               {'api_consent', 'consent_version', 'consent_lang', 'consent_sha256', 'model', 'expected_model',
               'identity_confirm'}),
    'verify': ({'action', 'account_id', 'expected_generation', 'request_id'},
               {'model', 'expected_model', 'expected_revision'}),
    'remove': ({'action', 'account_id', 'expected_generation', 'request_id'}, {'confirm'}),
    'connect': ({'action', 'account_id', 'expected_generation', 'request_id', 'actor'}, {'identity_confirm'}),
    'identity_text': ({'action'}, set()),
    'result': ({'action', 'request_id'}, set()),
    'work': ({'action', 'connection_id', 'generation', 'model', 'prompt', 'selection_id', 'consent_revision'}, set()),
    'balance': ({'action', 'connection_id', 'generation'}, set()),
    'wallet_grant': ({'action', 'connection_id', 'generation', 'expected_generation', 'wallet_scope', 'request_id',
                      'actor'}, {'expires_in_days'}),
    'wallet_revoke': ({'action', 'connection_id', 'actor'}, set()),
    'wallet_status': ({'action', 'connection_id', 'actor'}, set()),
    'wallet_check': ({'action', 'connection_id', 'generation', 'owner'}, set()),
    'wallet_revision': ({'action', 'owner'}, set()),
    # The model of an account changed on the agent card (contract K3 v4 point 5); the console adds the actor.
    'model_preview': ({'action', 'agent_id', 'connection_id', 'generation', 'actor'}, {'model'}),
    'model_apply': ({'action', 'agent_id', 'connection_id', 'generation', 'expected_revision', 'model', 'request_id',
                     'actor'}, set()),
}
# Wallet grants (2001318, k9-wallet-grant.sql): the owner's explicit grant of one K9 operation for one connection.
# wallet_grant, wallet_revoke and wallet_status come from the owner through /api-key-account (the console adds the
# actor);
# wallet_check and wallet_revision are the server-side hooks of /owner-limits (k9_wallet), never browser input.
GRANT_METHOD = ('deepseek', 'deepseek_vault_api')
GRANT_DAYS = 90
GRANT_DAYS_MAX = 366
VALID_GRANTS = """SELECT grant_id, actor, account_id, account_generation, connection_id, connection_generation,
    wallet_scope, expires_at FROM k9_grant WHERE operation='deepseek_balance' AND revoked_at IS NULL
    AND expires_at > UTC_TIMESTAMP(3) AND """
ACCOUNT = """SELECT k.*, b.connection_id FROM k9_account k
    LEFT JOIN k9_connection b ON b.account_id=k.account_id AND b.state='active' """
# list and status (D1): the same row with the target of the active binding read through k9_work_scope. Never with FOR
# UPDATE: a locking read through the view would lock readiness rows, which K9 does not lock (contract K3 point 3).
LISTED = """SELECT k.*, b.connection_id, w.agent_id AS target_agent, w.connection_generation AS target_generation
    FROM k9_account k
    LEFT JOIN k9_connection b ON b.account_id=k.account_id AND b.state='active'
    LEFT JOIN k9_work_scope w ON w.connection_id=b.connection_id """
OPERATIONS = ('model_preview', 'model_apply')


def shape(data):
    required, optional = FIELDS.get(data.get('action'), (None, None))
    wire.require(required is not None and required <= set(data) <= required | optional)


def fingerprint(data):
    fields = {k: v for k, v in data.items() if k != 'credential'}
    return hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=True,
                                     separators=(',', ':')).encode('ascii')).hexdigest()


def key_text(value):
    wire.require(isinstance(value, str))
    value = value.strip(' \t\r\n')
    wire.require(KEY_TEXT.fullmatch(value) is not None)
    return value


def label_ok(label, key):
    return (isinstance(label, str) and 1 <= len(label) <= 60 and label.isprintable() and label.strip() == label
            and key not in label and not (len(label) >= 8 and label in key))


def model_of(value, key=None):
    if value is None or value == '':
        return None
    wire.require(isinstance(value, str) and wire.MODEL.fullmatch(value) is not None
                 and (key is None or key not in value))
    return value


def expected_of(data, key=None):
    """expected_model (contract K3 point 7 step 4): None when absent, else '' (a confirmed unknown model) or an id of
    the shape of k9_protocol.MODEL. It is part of the request fingerprint like every other field."""
    if 'expected_model' not in data:
        return None
    value = data['expected_model']
    wire.require(isinstance(value, str) and (value == '' or (wire.MODEL.fullmatch(value) is not None
                                                             and (key is None or key not in value))))
    return value


# The account row a work or balance lease and a returned work answer stay bound to (Codex 2001341, c611ec60): the
# account, its key (generation, version, reference), the method and the provider. Not the model: it is fixed when the
# call is admitted, and a change written while the call runs leaves the running call and its answer alone; the next
# call gets the new model (contract K3 v4 point 7, measurement M-4).
GRANT_FIELDS = ('account_id', 'generation', 'kv_version', 'secret_ref', 'access_method', 'provider')
# The owner's rule for the API worker of a connection (unit 0096), read with a lock at the admission and at the lease
# of a work call (contract 2001341, freshness of the decision): the view joins seat and provider_rule in its main
# block, so this read sees the rule as committed also after an earlier consistent read of the same transaction, and a
# change of the rule waits for this transaction's commit. No change of the isolation level, no new grant.
API_RULE = 'SELECT api_allowed FROM k9_work_api_rule WHERE connection_id=%s LOCK IN SHARE MODE'
# The places the alive loop checks (V2 point 4), read without a lock: each check admits its place again.
ALIVE_PLACES = """SELECT w.connection_id,w.connection_generation,w.account_id FROM k9_work_scope w
                  JOIN k9_account k ON k.account_id=w.account_id
                  WHERE w.binding_state='active' AND w.is_current=1 AND w.is_active=1 AND w.access_mode='api'
                  AND k.state='ready' AND k.generation=w.account_generation AND k.access_method IN (%s)
                  ORDER BY w.connection_id"""


def revision_of(data):
    """expected_revision of verify (POSUDOK K3 point 4): None when absent, else the model revision of the account the
    caller saw in list or status, a whole number as model_apply takes it. It is part of the request fingerprint."""
    if 'expected_revision' not in data:
        return None
    value = data['expected_revision']
    wire.require(type(value) is int and 0 < value < 2 ** 32)
    return value


def catalog_of(spec):
    """{'state', 'revision'} of the model list of a method (k9_protocol.model_list); without the field 'missing'."""
    catalog = (spec or {}).get('catalog')
    return dict(catalog) if catalog else {'state': 'missing', 'revision': None}


def models_of(spec):
    """The items of a valid list in file order with all their keys; [] without a list and for a broken one."""
    return [dict(item) for item in spec['models']] if catalog_of(spec)['state'] == 'valid' else []


def listed_ids(spec):
    return [item['id'] for item in models_of(spec)]


def default_id(spec):
    return next((item['id'] for item in models_of(spec) if item.get('default') is True), None)


def effective(model, spec):
    """(E, origin) of an account (contract K3 point 7 step 2): the pinned model, else the default item of a valid
    list, else '' (unknown: the adapter decides). No default model is written in code."""
    if model:
        return model, 'pinned'
    chosen = default_id(spec)
    return (chosen, 'default') if chosen else ('', 'adapter')


def selectable(model, spec):
    """The ids the owner may choose on the card (contract K3 point 5), in file order; one function for model_preview
    and model_apply. A listed pinned model drops out, a retired one leaves the whole list; a null account chooses from
    two or more items and from a single item only when it is not the default (choosing it would change nothing)."""
    ids = listed_ids(spec)
    if not ids:
        return []
    if model:
        return [i for i in ids if i != model]
    if len(ids) >= 2:
        return ids
    return [] if default_id(spec) else ids


def served(chosen, origin, requested, spec):
    """(S, origin) the worker gets (contract K3 point 7 step 3). '' from the caller takes E. A pinned or default E
    admits only itself; a null account with a valid list without default admits no model of the caller (only the
    account or the list decides); only a method without a list takes the caller's model, as in release 5."""
    if requested == '':
        return chosen, origin
    if origin in ('pinned', 'default'):
        wire.require(requested == chosen, 'conflict')
        return chosen, origin
    wire.require(catalog_of(spec)['state'] == 'missing', 'conflict')
    return requested, 'caller'


def model_check(chosen, pinned, expected, confirmed, paid):
    """The confirmed model (contract K3 point 7 step 4): (code, confirm). With expected_model a pinned account that
    differs is conflict and an unpinned one stale_model, and a match confirms E now. Without it only paid calls (verify,
    work) of an unpinned account compare: nothing confirmed is model_unconfirmed, another model stale_model."""
    if expected is not None:
        if expected != chosen:
            return ('conflict' if pinned else 'stale_model'), False
        return None, True
    if paid and not pinned:
        if confirmed is None:
            return 'model_unconfirmed', False
        if confirmed != chosen:
            return 'stale_model', False
    return None, False


def target_of(row):
    """D1: {agent_id, connection_id, generation} of the visible active binding of an account, or None."""
    if not row.get('connection_id') or row.get('target_agent') is None or row.get('target_generation') is None:
        return None
    return {'agent_id': int(row['target_agent']), 'connection_id': row['connection_id'],
            'generation': int(row['target_generation'])}


def change_target(data):
    """(agent_id, connection_id, generation) of a model change (contract K3 point 3)."""
    agent, generation = data['agent_id'], data['generation']
    wire.require(type(agent) is int and 0 < agent < 2 ** 63 and type(generation) is int and 0 < generation < 2 ** 63)
    return agent, wire.identifier(data['connection_id']), generation


def change_fingerprint(data):
    """SHA-256 of the canonical JSON of the fields of a model change (contract K3 point 4)."""
    fields = {name: data[name] for name in ('action', 'actor', 'agent_id', 'connection_id', 'generation',
                                            'expected_revision', 'model')}
    return hashlib.sha256(wire.canonical(fields).encode('utf-8')).hexdigest()


def actor_of(data):
    actor = data['actor']
    wire.require(isinstance(actor, str) and ACTOR_TEXT.fullmatch(actor) is not None)
    return actor


def refusal_answer(refused):
    """The stored answer of a request that a model check ended (contract K3 point 7 step 4)."""
    return dict(refused.extra, error=refused.code)


def running_model(stored):
    """model and model_origin kept with a running verification at its admission (contract K3 point 5); {} for a
    request admitted before R6, whose model is not known."""
    try:
        doc = json.loads(stored) if stored else {}
    except ValueError:
        return {}
    if not isinstance(doc, dict) or doc.get('model_origin') not in ('pinned', 'default', 'caller', 'adapter'):
        return {}
    model = doc.get('model')
    out = {'model': model if isinstance(model, str) and model else None, 'model_origin': doc['model_origin']}
    # The model revision of the admission (POSUDOK K3 point 4); a request admitted before it has none.
    if type(doc.get('revision')) is int:
        out['revision'] = doc['revision']
    return out


# The owner's explicit confirmation that they may use an xAI key and that it becomes their own Grok API software
# agent (interface 2001367 V2 point 2.1): a sentence of its own, apart from the K9 consent. Version 2 is the final
# wording after the legal and the psychological review (13. 12. 2026); a new wording, for example one that mentions
# disconnecting the key, needs a new review and a new version. Version 1 is kept for the approvals recorded under it
# and is never offered again (identity_of accepts the current version only).
IDENTITY_TEXTS = {
    'k9-xai-identita-1': ('sk', 'Potvrdzujem, že tento kľúč xAI patrí mne a Nexus z neho vytvorí samostatného '
                                'pracovníka Grok API, ktorý patrí mne.'),
    'k9-xai-identita-2': ('sk', 'Potvrdzujem, že tento kľúč xAI smiem používať (je môj alebo mi ho na to poskytla '
                                'firma, za ktorú konám). Nexus z neho vytvorí softvérového agenta Grok API, ktorý bude '
                                'konať len na môj pokyn a pod mojou správou. Kľúč nikomu inému nedávam k dispozícii. '
                                'Volania s týmto kľúčom účtuje xAI na účet, ku ktorému kľúč patrí, a kľúč používam len '
                                'v rozsahu, v akom ho smiem používať.'),
}
IDENTITY_CURRENT = 'k9-xai-identita-2'
XAI = ('grok', 'xai_vault_api')
# Refusals SIGNALled by the procedures of unit 0095 and their console codes (interface V2 point 1.7).
SLOT_CODES = {'k9_slot_consent_required': 'consent_required', 'k9_slot_existing_binding': 'conflict',
              'k9_slot_retired_generation': 'conflict', 'k9_slot_selection_changed': 'conflict',
              'k9_slot_account_changed': 'conflict', 'k9_slot_release_conflict': 'conflict',
              'k9_slot_instance_changed': 'instance_changed', 'k9_slot_unavailable': 'unavailable',
              'k9_slot_invalid_request': 'invalid_request', 'k9_slot_transaction_required': 'unavailable'}


def identity_text():
    """The current identity sentence for grok/xai_vault_api: {version, lang, text, sha256}, as consent_text."""
    lang, text = IDENTITY_TEXTS[IDENTITY_CURRENT]
    return {'version': IDENTITY_CURRENT, 'lang': lang, 'text': text,
            'sha256': hashlib.sha256(text.encode('utf-8')).hexdigest()}


def identity_of(data, key=None, required=False):
    """identity_confirm {version, lang, sha256} sent with an xAI store, rotate or connect. None when it is absent
    (the key is then stored without a binding); connect needs it (identity_confirm_required). A well-formed one that
    is not the current sentence is identity_confirm_stale and nothing is recorded, as consent_stale."""
    confirm = data.get('identity_confirm')
    if confirm is None:
        wire.require(not required, 'identity_confirm_required')
        return None
    wire.require(isinstance(confirm, dict) and set(confirm) == {'version', 'lang', 'sha256'})
    version, lang, digest = confirm['version'], confirm['lang'], confirm['sha256']
    wire.require(isinstance(version, str) and CONSENT_VERSION.fullmatch(version) is not None
                 and (key is None or key not in version))
    wire.require(isinstance(lang, str) and CONSENT_LANG.fullmatch(lang) is not None)
    wire.require(isinstance(digest, str) and CONSENT_SHA.fullmatch(digest) is not None)
    current = identity_text()
    wire.require((version, lang, digest) == (current['version'], current['lang'], current['sha256']),
                 'identity_confirm_stale')
    return version, lang, digest


def slot_code(exc):
    """The console code of a k9_slot_* refusal of a 0095 procedure; None for any other database error."""
    args = getattr(exc, 'args', ())
    if len(args) >= 2 and args[0] == 1644 and isinstance(args[1], str):
        return SLOT_CODES.get(args[1])
    return None


def utc_now():
    """UTC now in milliseconds, the precision of DATETIME(3) that unit 0096 compares with bound_at."""
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    return now.replace(microsecond=now.microsecond // 1000 * 1000)


def note(event, code):
    """One journal line of a refused binding or readiness report: the event and the code, never a request field."""
    print('k9 %s refused: %s' % (event, code), file=sys.stderr, flush=True)


class RequestTaken(Exception):
    """INSERT k9_model_change met a request_id that another transaction committed first (model_apply)."""


def consent_text():
    """The current consent sentence: {version, lang, text, sha256}; sha256 is the lowercase hex SHA-256 of the
    UTF-8 bytes of text."""
    lang, text = CONSENT_TEXTS[CONSENT_CURRENT]
    return {'version': CONSENT_CURRENT, 'lang': lang, 'text': text,
            'sha256': hashlib.sha256(text.encode('utf-8')).hexdigest()}


def consent_of(data, key):
    """The owner's consent to provider calls with this key: api_consent true plus the version, language and SHA-256
    of the sentence shown at the click. A missing part is consent_required, a malformed one invalid_request, and a
    well-formed one that is not the current sentence consent_stale. The actor is the session's owner principal added
    by the console; no part of the key may appear in a recorded value."""
    wire.require(data.get('api_consent') is True and 'consent_version' in data and 'consent_lang' in data
                 and 'consent_sha256' in data, 'consent_required')
    version, lang, digest = data['consent_version'], data['consent_lang'], data['consent_sha256']
    actor = data['actor']
    wire.require(isinstance(version, str) and CONSENT_VERSION.fullmatch(version) is not None and key not in version)
    wire.require(isinstance(lang, str) and CONSENT_LANG.fullmatch(lang) is not None)
    wire.require(isinstance(digest, str) and CONSENT_SHA.fullmatch(digest) is not None)
    wire.require(isinstance(actor, str) and ACTOR_TEXT.fullmatch(actor) is not None and key not in actor)
    current = consent_text()
    wire.require((version, lang, digest) == (current['version'], current['lang'], current['sha256']),
                 'consent_stale')
    return actor, version, lang, digest


def generation_of(value):
    wire.require(type(value) is int and 0 < value < 2 ** 31)
    return value


class Database:
    def __init__(self, socket_path, user=wire.BROKER):
        self.socket_path = socket_path
        self.user = user

    @contextmanager
    def transaction(self, contended=False):
        """contended (model_apply, contract K3 point 5): after the rollback a deadlock or an exceeded lock wait ends as
        busy and a duplicate key as RequestTaken, so nothing is written."""
        import pymysql
        try:
            conn = pymysql.connect(unix_socket=self.socket_path, user=self.user, database='nexus', charset='utf8mb4',
                                   cursorclass=pymysql.cursors.DictCursor, connect_timeout=5, read_timeout=60,
                                   write_timeout=60, autocommit=False)
        except pymysql.MySQLError:
            raise wire.Refused('unavailable') from None
        try:
            with conn.cursor() as cur:
                cur.execute('SET ROLE nexus_k9')
                yield cur
            conn.commit()
        except pymysql.err.IntegrityError as exc:
            conn.rollback()
            if contended and exc.args[:1] == (1062,):
                raise RequestTaken() from None
            raise wire.Refused('conflict') from None
        except pymysql.MySQLError as exc:
            conn.rollback()
            if contended and exc.args[:1] in ((1205,), (1213,)):
                raise wire.Refused('busy') from None
            raise wire.Refused('unavailable') from None
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()


class Broker:
    # Accounts the last reconcile skipped (Codex, posudok 24.6 v2): no work until a later reconcile covers them. A new
    # frozenset replaces it at each reconcile, so a reader never sees it change under its hands.
    unreconciled = frozenset()
    # sha256 of the k9-methods.json the model lists came from (confirmed_source_of), computed on first use.
    source = None

    # The xAI switch: off unless the unit gives --xai-issue (see __init__), also for a broker made without __init__.
    xai_issue = False

    def __init__(self, db, vault, table=None, run=None, adapters=None, xai_issue=False):
        self.db = db
        self.vault = vault
        # The xAI switch (k9_xai_slot_approve, k9_xai_slot_issue) is off unless the unit gives --xai-issue. Off, no
        # xAI identity approval is recorded and no xAI place is issued or bound (conditions N2 and N3 of the R7 of
        # unit 0095 v2): a store or rotate keeps the key saved without a binding, connect is unsupported_method.
        self.xai_issue = xai_issue is True
        self.methods = wire.methods() if table is None else table
        self.run_dir = Path(run or wire.RUN)
        # The adapters the workers run (k9_runtime.Worker.adapter): the console takes no key for a vault method whose
        # adapter file this installation does not have.
        self.adapters = Path(adapters or wire.ADAPTERS)
        self.workers = {}
        for provider in sorted({spec['provider'] for spec in self.methods.values()}):
            try:
                self.workers[wire.uid_of(wire.principal(provider))] = wire.principal(provider)
            except wire.Refused:
                pass
        self.worker_uids = {name: uid for uid, name in self.workers.items()}
        for method in sorted(self.methods):
            if catalog_of(self.methods[method])['state'] == 'invalid':
                # The method stays closed for store, rotate, verify, work and model_apply; the list is never quoted.
                print('k9-broker: the model list of method=%s is broken, the method is closed' % method,
                      file=sys.stderr, flush=True)
        self.fences = [threading.RLock() for _ in range(64)]
        self.guard = threading.Condition()
        self.tickets = {}
        self.redeemed = set()
        self.gate_refused = set()   # work tickets whose lease the chat gate refused (contract 2001341 point 5a)
        self.leases = {}
        # Last journal line about lease files not removed (at most one a minute while the retries go on).
        self.reported = float('-inf')
        # Whether MariaDB and OpenBao were reconciled since the vault last answered ready (recover, housekeeping).
        self.reconciled = False
        # K9 alive: per account the monotonic time of its next check and its rejected keys in a row; the
        # connections whose check runs.
        self.alive = {}
        self.alive_running = set()

    def fence(self, account):
        return self.fences[uuid.UUID(account).int % len(self.fences)]

    def confirmed_source(self):
        """confirmed_source of every model the broker computes (contract K3 point 4): the sha256 of the k9-methods.json
        the lists were read from. A table without it (unit tests) gets the hash of its canonical JSON."""
        if self.source is None:
            sources = {spec.get('source') for spec in self.methods.values()}
            self.source = (sources.pop() if len(sources) == 1 and None not in sources
                           else hashlib.sha256(wire.canonical(self.methods).encode('utf-8')).hexdigest())
        return self.source

    def account(self, cur, account, lock=False, listed=False):
        """listed: the row of list and status with the target columns (D1); never locked."""
        query = LISTED if listed and not lock else ACCOUNT
        cur.execute(query + 'WHERE k.account_id=%s' + (' FOR UPDATE' if lock else ''), (account,))
        if query is LISTED:
            rows = cur.fetchall()
            row = self.single_binding(rows)[0] if rows else None
        else:
            row = cur.fetchone()
        wire.require(row is not None and row['state'] not in ('removed', 'storing'), 'not_found')
        return row

    def view(self, row, overlay=None):
        # An account the last reconcile skipped is not shown as ready or verified to its owner while its vault leaf
        # is unchecked (Codex R7 07c0c52, F6): list and status say vault_unavailable until a reconcile covers it.
        if overlay is None and row['account_id'] in self.unreconciled:
            overlay = 'vault_unavailable'
        out = {'account_id': row['account_id'], 'provider': row['provider'], 'access_method': row['access_method'],
               'label': row['label'], 'state': overlay or row['state'],
               'state_changed_at': wire.stamp(row['state_changed_at']), 'key_saved_at': wire.stamp(row['key_saved_at']),
               'generation': int(row['generation'])}
        if row['reason'] and not overlay:
            out['reason'] = row['reason']
        for name in ('access_granted_at', 'verified_at'):
            if row[name] is not None:
                out[name] = wire.stamp(row[name])
        if row.get('connection_id'):
            out['connection_id'] = row['connection_id']
        # The model of the account and the exact target of a model change (contract K3 point 8 and D1).
        out.update(self.model_fields(row))
        out['target'] = target_of(row)
        # The model revision of the account (POSUDOK K3 point 4): verify takes it back as expected_revision.
        if row.get('model_revision') is not None:
            out['revision'] = int(row['model_revision'])
        return out

    def model_fields(self, row):
        """The model fields of list, status and record (contract K3 point 8)."""
        spec = self.methods.get(row['access_method'])
        chosen, origin = effective(row['model'], spec)
        catalog = catalog_of(spec)
        pinned = origin == 'pinned'
        confirmed = row.get('confirmed_model')
        listed = (chosen in listed_ids(spec)) if chosen and catalog['state'] == 'valid' else None
        return {'model': row['model'], 'effective_model': {'id': chosen or None, 'origin': origin, 'listed': listed},
                'confirmed_model': confirmed, 'confirmed_origin': row.get('confirmed_origin'),
                'model_stale': not pinned and confirmed is not None and confirmed != chosen,
                'model_unconfirmed': not pinned and confirmed is None, 'catalog': catalog}

    def record(self, row, overlay=None):
        """record of model_preview, model_apply and of the refusals that carry it (contract K3 point 8): the target,
        the account, its model fields, the state as view shows it (without asking the vault), the account generation
        and the model revision. Never secret_ref, kv_version, worker, a key or consent data."""
        if overlay is None and row['account_id'] in self.unreconciled:
            overlay = 'vault_unavailable'
        target = target_of(row) or {}
        out = {'agent_id': target.get('agent_id'), 'connection_id': target.get('connection_id'),
               'generation': target.get('generation'), 'account_id': row['account_id'], 'provider': row['provider'],
               'access_method': row['access_method'], 'label': row['label']}
        out.update(self.model_fields(row))
        out['state'] = overlay or row['state']
        if row['reason'] and not overlay:
            out['reason'] = row['reason']
        out['account_generation'] = int(row['generation'])
        out['revision'] = int(row['model_revision'])
        return out

    def targeted(self, cur, row):
        """row with the target columns of its visible active binding (D1), read without locks."""
        row = self.visible_binding(cur, row)
        agent = generation = None
        if row.get('connection_id'):
            cur.execute('SELECT agent_id, connection_generation FROM k9_work_scope WHERE connection_id=%s',
                        (row['connection_id'],))
            scope = cur.fetchone()
            if scope is not None:
                agent, generation = scope['agent_id'], scope['connection_generation']
        return dict(row, target_agent=agent, target_generation=generation)

    def refusal(self, cur, row, code):
        """Refused(code); stale_model and model_unconfirmed carry the record of the account (contract K3 point 5)."""
        if code not in ('stale_model', 'model_unconfirmed'):
            return wire.Refused(code)
        return wire.Refused(code, {'record': self.record(self.targeted(cur, row))})

    def admitted(self, action, account, model, origin, spec, rid=None, selection=None):
        """The journal line of an admitted verify or work (contract K3 point 7 step 5): the model the worker gets, its
        origin and the catalogue revision. Never a prompt, a key, anything derived from one, an answer or consent."""
        line = 'k9-broker: admit action=%s account=%s model=%s origin=%s catalog=%s' % (
            action, account, model or 'unknown', origin, catalog_of(spec)['revision'] or '-')
        if rid is not None:
            line += ' request=%s' % rid
        if selection is not None:
            line += ' selection=%s' % selection
        print(line, file=sys.stderr, flush=True)

    @staticmethod
    def chat_refused(selection, code):
        """The journal of a refused chat call: only the selection and the code (contract 2001341 point 5a)."""
        print('k9-broker: refuse action=work selection=%s code=%s' % (selection, code), file=sys.stderr, flush=True)

    def chat_gate(self, cur, selection, connection, generation, revision, admit):
        """Contract 2001341 point 5a, unit 0097: the claimed K9 chat selection admits this call. k9_chat_work_gate checks
        the selection (calling, this connection and generation, admitted when leasing) and the owner's current chat
        consent revision; k9_chat_work_admit also marks the selection admitted, exactly once. The broker has EXECUTE
        on both and no right on the tables. The gate reads what decides as committed, with locking reads held to the
        commit of this transaction. Any database refusal counts as no; a lock wait or a deadlock is no answer of the
        gate: the transaction ends as unavailable and writes nothing, never as api_not_allowed."""
        import pymysql
        try:
            if admit:
                cur.execute('CALL k9_chat_work_admit(%s,%s,%s,%s,@k9_chat_ok)', (selection, connection, generation,
                                                                                 revision))
                cur.execute('SELECT @k9_chat_ok AS ok')
            else:
                cur.execute('SELECT k9_chat_work_gate(%s,%s,%s,%s,1) AS ok', (selection, connection, generation,
                                                                             revision))
            row = cur.fetchone()
        except pymysql.MySQLError as exc:
            if exc.args[:1] in ((1205,), (1213,)):
                raise
            return False
        return row is not None and row['ok'] is not None and int(row['ok']) == 1

    def overlay(self):
        state = self.vault.state()
        return None if state == 'ready' else state

    @staticmethod
    def visible_binding(cur, row):
        if (row['provider'], row['access_method']) != ('grok', 'xai_vault_api'):
            return row
        if row.get('connection_id'):
            cur.execute('SELECT connection_id FROM xai_k9_account_target WHERE account_id=%s AND connection_id=%s',
                        (row['account_id'], row['connection_id']))
            if cur.fetchone():
                return row
        # D1.1: a hidden binding drops the target columns joined with it too, not only connection_id.
        return dict(row, connection_id=None, access_granted_at=None, target_agent=None, target_generation=None,
                    state='key_saved' if row['state']=='ready' else row['state'])

    @staticmethod
    def single_binding(rows):
        """D1.1: one row per account in list and status, in the order of the query. An account with more than one
        active binding keeps none of them (no connection_id and no target), so the card leaves its model read-only."""
        seen = {}
        for row in rows:
            first = seen.get(row['account_id'])
            seen[row['account_id']] = row if first is None else dict(first, connection_id=None, target_agent=None,
                                                                      target_generation=None)
        return list(seen.values())

    @staticmethod
    def prior(cur, rid, action, fp):
        cur.execute('SELECT * FROM k9_request WHERE request_id=%s FOR UPDATE', (rid,))
        row = cur.fetchone()
        if row is not None:
            wire.require(row['action'] == action and row['fingerprint'] == fp, 'conflict')
        return row

    @staticmethod
    def begin(cur, rid, action, fp, account, phase='pending'):
        cur.execute("""INSERT INTO k9_request(request_id,action,fingerprint,account_id,phase,created_at)
                       VALUES (%s,%s,%s,%s,%s,UTC_TIMESTAMP(3))""", (rid, action, fp, account, phase))

    @staticmethod
    def finish(cur, rid, answer):
        cur.execute("""UPDATE k9_request SET phase='done',response=%s,finished_at=UTC_TIMESTAMP(3)
                       WHERE request_id=%s""", (json.dumps(answer, ensure_ascii=False, separators=(',', ':')), rid))

    @staticmethod
    def consent(cur, rid, account, action, generation, provider, method, consent):
        """The consent record (RSaK): who agreed, to which account, key generation, provider and method, with which
        wording version, language and SHA-256 of the shown text, at what UTC time; written with the request record,
        once per request_id. Never the key or any part of it. The broker may insert and read the table, never change
        or delete it."""
        actor, version, lang, digest = consent
        cur.execute("""INSERT INTO k9_consent(request_id,account_id,action,generation,provider,access_method,actor,
                       consent_version,consent_lang,consent_sha256,consented_at)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,UTC_TIMESTAMP(3))""",
                    (rid, account, action, generation, provider, method, actor, version, lang, digest))

    @staticmethod
    def drain(cur):
        row = cur.fetchone()
        while cur.nextset():
            pass
        return row

    def is_current(self, cur, connection):
        if not connection:
            return False
        cur.execute('SELECT is_current FROM k9_work_scope WHERE connection_id=%s', (connection,))
        row = cur.fetchone()
        return bool(row and row['is_current'] == 1)

    @staticmethod
    def call(cur, sql, args):
        """CALL of a 0095 procedure: a k9_slot_* refusal ends with its console code (interface V2 point 1.7) and
        the caller's transaction is rolled back; any other database error as before."""
        import pymysql
        try:
            cur.execute(sql, args)
        except pymysql.MySQLError as exc:
            code = slot_code(exc)
            if code is None:
                raise
            raise wire.Refused(code) from None
        return Broker.drain(cur)

    def approve(self, cur, account, generation, consent_rid, approval_rid, actor, identity):
        """The owner's identity approval of an xAI key generation (V2 point 2.2), recorded by the procedure with the
        request that carried it: the store or rotate itself, or the connect click."""
        row = self.call(cur, 'CALL k9_xai_slot_approve(%s,%s,%s,%s,%s,%s,%s,%s)',
                        (account, generation, consent_rid, approval_rid, actor) + tuple(identity))
        wire.require(row is not None and int(row.get('approved') or 0) == 1, 'conflict')

    def bind_slot(self, cur, account, generation, provider, method, consent_rid, approval_rid=None, keep=True):
        """The dedicated K9 place of a saved key (contract 2001357, unit 0095) in the caller's transaction under the
        fence. The broker proposes the readiness connection (uuid4); the procedures' answer counts. For
        grok/xai_vault_api the target is issued first and only on the owner's identity approval (approval_rid) with
        the xAI switch on (--xai-issue).
        keep=True (store, rotate): a k9_slot_* refusal undoes this step only (savepoint) and the key stays saved
        without a binding, its code goes to the journal. keep=False (connect): the refusal ends the transaction with
        its code. An unbound answer without a refusal (issued=0 or bound=0: an unavailable target) is the refusal
        conflict and takes the same way back (R7 of unit 0095 v2, R2-6): a procedure may have written before it
        answered, and connect never records a request that bound nothing. readiness_personal_transition is never
        called. Returns the bound connection id or None."""
        if (provider, method) == XAI and (approval_rid is None or not self.xai_issue):
            return None
        proposed = str(uuid.uuid4())
        cur.execute('SAVEPOINT k9_slot')
        try:
            if (provider, method) == XAI:
                issued = self.call(cur, 'CALL k9_xai_slot_issue(%s,%s,%s,%s,%s)',
                                   (account, generation, consent_rid, approval_rid, proposed))
                wire.require(bool(issued) and int(issued.get('issued') or 0) == 1
                             and bool(issued.get('connection_id')), 'conflict')
                proposed = issued['connection_id']
            bound = self.call(cur, 'CALL k9_api_slot_bind(%s,%s,%s,%s,%s,%s,%s)',
                              (account, generation, provider, method, self.vault.cluster_id, proposed, consent_rid))
            wire.require(bool(bound) and int(bound.get('bound') or 0) == 1 and bool(bound.get('connection_id')),
                         'conflict')
        except wire.Refused as exc:
            if not keep:
                raise
            cur.execute('ROLLBACK TO SAVEPOINT k9_slot')
            note('binding', exc.code)
            return None
        return bound['connection_id']

    @staticmethod
    def xai_connected(cur, account, generation, connection):
        """The current active binding of this xAI generation with its valid 0077 target (V2 point 1.5)."""
        if not connection:
            return False
        cur.execute("""SELECT 1 FROM k9_work_scope w JOIN xai_k9_account_target t
                       ON t.account_id=w.account_id AND t.connection_id=w.connection_id
                       WHERE w.connection_id=%s AND w.account_id=%s AND w.account_generation=%s
                       AND w.binding_state='active' AND w.is_current=1""", (connection, account, generation))
        return cur.fetchone() is not None

    def report(self, account, generation, reply, *, alive_binding=None):
        """The readiness report of the place (unit 0096) after a successful probe, work answer or alive check, in a
        transaction of its own, only for the current active binding of this generation. A refused report changes
        nothing (V2 point 3.5) and goes to the journal by its code only."""
        try:
            with self.db.transaction() as cur:
                cur.execute("""SELECT connection_id,connection_generation FROM k9_work_scope WHERE account_id=%s
                               AND account_generation=%s AND binding_state='active' AND is_current=1""",
                            (account, generation))
                rows = cur.fetchall()
                if len(rows) != 1:
                    return False
                binding = (rows[0]['connection_id'], rows[0]['connection_generation'])
                if alive_binding is not None:
                    if binding != alive_binding:
                        return False
                    self.api_rule(cur, alive_binding[0])
                cur.execute('CALL k9_readiness_report(%s,%s,%s,%s,%s)',
                            (binding[0], account, generation, binding[1], reply))
                self.drain(cur)
            return True
        except wire.Refused as exc:
            note('readiness report', exc.code)
            return False

    @staticmethod
    def written(cur, row):
        """The request id of the one finished store or rotate that saved this generation's key under the matching
        consent (V2 point 1.3); a gap, two of them or only pending ones are consent_required."""
        cur.execute("""SELECT r.request_id,r.phase,r.response FROM k9_consent c JOIN k9_request r
                       ON r.request_id=c.request_id AND r.action=c.action AND r.account_id=c.account_id
                       WHERE c.account_id=%s AND c.generation=%s AND c.action IN ('store','rotate')
                       AND c.provider=%s AND c.access_method=%s""",
                    (row['account_id'], row['generation'], row['provider'], row['access_method']))
        done = []
        for found in cur.fetchall():
            try:
                answer = json.loads(found['response']) if found['phase'] == 'done' else None
            except (TypeError, ValueError):
                answer = None
            if (isinstance(answer, dict) and answer.get('state') == 'key_saved'
                    and answer.get('generation') == row['generation']):
                done.append(found['request_id'])
        wire.require(len(done) == 1, 'consent_required')
        return done[0]

    def connect(self, data):
        """Console action connect (V2 point 1.3): the owner's explicit choice to bind a saved account of this
        generation that has no binding, on the consent of its one finished store or rotate; for xAI with the
        identity confirmation of this click. One transaction: a refusal writes nothing. Never run at start, by a
        list or by a migration; a verify request id is never a consent."""
        shape(data)
        account = wire.identifier(data['account_id'])
        expected = generation_of(data['expected_generation'])
        rid = wire.identifier(data['request_id'])
        actor = data['actor']
        wire.require(isinstance(actor, str) and ACTOR_TEXT.fullmatch(actor) is not None)
        fp = fingerprint(data)
        with self.fence(account), self.db.transaction() as cur:
            prior = self.prior(cur, rid, 'connect', fp)
            if prior is not None:
                wire.require(prior['phase'] == 'done', 'conflict')
                return json.loads(prior['response'])
            row = self.account(cur, account, lock=True)
            wire.require(row is not None and row['state'] != 'removed', 'not_found')
            wire.require(row['generation'] == expected, 'conflict')
            wire.require(row['state'] in ('key_saved', 'failed', 'ready'), 'busy')
            wire.require(not row['connection_id'], 'conflict')
            xai = (row['provider'], row['access_method']) == XAI
            wire.require(xai or 'identity_confirm' not in data)
            # With the xAI switch off connect binds nothing and records nothing, before the identity confirmation is
            # asked: unsupported_method as the adapter guard answers for a suspended method (the console turns a code
            # outside its table into vault_unavailable, which would mislead the owner).
            wire.require(not xai or self.xai_issue, 'unsupported_method')
            identity = identity_of(data, required=True) if xai else None
            consent_rid = self.written(cur, row)
            self.begin(cur, rid, 'connect', fp, account)
            if identity is not None:
                self.approve(cur, account, expected, consent_rid, rid, actor, identity)
            connection = self.bind_slot(cur, account, expected, row['provider'], row['access_method'], consent_rid,
                                        rid if identity is not None else None, keep=False)
            if connection:
                cur.execute('UPDATE k9_account SET access_granted_at=UTC_TIMESTAMP(3) WHERE account_id=%s',
                            (account,))
            answer = {'account_id': account, 'generation': expected, 'state': self.account(cur, account)['state'],
                      'bound': connection is not None}
            self.finish(cur, rid, answer)
        return answer

    def put(self, ref, key, expected, retry):
        current, versions = self.vault.versions(ref)
        if current == expected:
            return self.vault.write(ref, key, expected)
        # A vault restored from a snapshot older than the last store or rotation holds a lower version (Codex
        # condition 3): the owner's new key goes over it with CAS and a rotation prunes the older versions after.
        if current < expected:
            return self.vault.write(ref, key, current)
        # A stop between the vault write and the database update left the next version behind. The same request
        # (retry) owns it; a new request writes its own key over it and the abandoned version is pruned.
        entry = versions.get(str(current)) or {}
        wire.require(current == expected + 1 and not entry.get('destroyed') and not entry.get('deletion_time'),
                     'conflict')
        return current if retry else self.vault.write(ref, key, current)

    def vault_differs(self, row):
        """True when OpenBao does not hold the account's key as MariaDB records it: kv_version is not the current
        live version (a restore of either side, or a write stopped between the vault and the database). A sealed or
        unreachable vault raises Refused."""
        current, versions = self.vault.versions(row['secret_ref'])
        meta = versions.get(str(row['kv_version'])) or {}
        return current != row['kv_version'] or bool(meta.get('destroyed')) or bool(meta.get('deletion_time'))

    @staticmethod
    def hold(cur, account, generation):
        """The account waits as failed/vault_unavailable until its owner verifies it or enters the key again: what
        the vault holds differs from what the database records, so it is never shown as ready meanwhile."""
        cur.execute("""UPDATE k9_account SET state='failed',reason='vault_unavailable',state_changed_at=UTC_TIMESTAMP(3)
                       WHERE account_id=%s AND generation=%s AND state IN ('key_saved','ready','failed')
                       AND NOT (state='failed' AND reason<=>'vault_unavailable')""", (account, generation))
        return cur.rowcount

    def worker_socket(self, row):
        return self.run_dir / ('worker-%s.sock' % row['provider'])

    def worker_uid(self, row):
        uid = self.worker_uids.get(row['worker'])
        wire.require(uid is not None, 'unavailable')
        return uid

    def stop(self, row):
        try:
            wire.rpc(self.worker_socket(row), {'action': 'stop', 'account_id': row['account_id']}, timeout=10,
                     expect_uid=self.worker_uid(row))
        except wire.Refused:
            pass

    # ---- console actions (route /api-key-account) ----------------------------------------------------------
    def identity_text(self, data):
        shape(data)
        return identity_text()

    def console(self, uid, data):
        handler = {'consent_text': self.consent_text, 'methods': self.method_list, 'list': self.list,
                   'status': self.status, 'store': self.store, 'rotate': self.rotate, 'verify': self.verify,
                   'remove': self.remove, 'result': self.result, 'work': self.work,
                   'connect': self.connect, 'identity_text': self.identity_text,
                   'balance': self.balance, 'wallet_grant': self.wallet_grant, 'wallet_revoke': self.wallet_revoke,
                   'wallet_status': self.wallet_status, 'wallet_check': self.wallet_check,
                   'wallet_revision': self.wallet_revision, 'model_preview': self.model_preview,
                   'model_apply': self.model_apply}.get(data.get('action'))
        wire.require(handler is not None)
        # A vault method without its adapter would take the key and end as failed/provider_unreachable ("Poskytovateľ
        # nie je dostupný."): store, rotate and verify answer unsupported_method before the key reaches the vault and
        # before a worker is asked (architect 9. 12. 05:07Z, variant A; rotate since R6, 2000951). The handler is not
        # called, so no request, account or consent row is written.
        wire.require(not self.adapter_guard(data), 'unsupported_method')
        return handler(data)

    def adapter_guard(self, data):
        """True when a console store, rotate or verify names a vault method whose adapter file is missing. Any other
        error of the check itself leaves the request to its handler as before and goes to the journal (variant A); the
        line names the action and the error class, never a field of the request."""
        try:
            method = self.console_method(data)
            return method is not None and self.adapter_missing(method)
        except Exception as error:
            print('k9-broker: adapter check failed action=%s error=%s, the request goes on unchanged'
                  % (data.get('action'), type(error).__name__), file=sys.stderr, flush=True)
            return False

    def console_method(self, data):
        """The vault method a console store, rotate or verify would use, or None where the handler judges the request
        on its own: any other action, a malformed field, a method outside the table or of another provider, an account
        that is unknown, removed or still storing, and a database fault, which the journal records."""
        action = data.get('action')
        if action == 'store':
            provider, method = data.get('provider'), data.get('access_method')
        elif action in ('verify', 'rotate'):
            try:
                account = wire.identifier(data.get('account_id'))
                with self.db.transaction() as cur:
                    row = self.account(cur, account)
            except wire.Refused as exc:
                if exc.code == 'unavailable':  # the database did not answer the check; the handler reads it again
                    print('k9-broker: adapter check skipped action=%s code=unavailable' % action, file=sys.stderr,
                          flush=True)
                return None
            provider, method = row['provider'], row['access_method']
        else:
            return None
        spec = self.methods.get(method) if isinstance(method, str) else None
        return method if spec is not None and spec['provider'] == provider else None

    def adapter_missing(self, method):
        """True only when the adapter file the worker would run (k9_runtime.Worker.adapter: <adapters>/<method>) does
        not exist. Any other outcome of the check (an adapter the worker would refuse, a path the broker may not read)
        changes nothing: the worker judges it as before, and an error of the check itself goes to the journal."""
        return self.adapter_present(method) is False

    def adapter_present(self, method):
        """The broker's one adapter check, read by the store, rotate and verify guard (adapter_missing) and by the
        action methods: False when the adapter file the worker would run (<adapters>/<method>) does not exist, True
        when it does (the worker still judges its type, mode and owner), None when the check itself fails; the journal
        then names the method and the errno."""
        try:
            (self.adapters / method).lstat()
        except FileNotFoundError:
            return False
        except OSError as error:
            print('k9-broker: adapter check method=%s errno=%s, the worker judges the request as before'
                  % (method, error.errno), file=sys.stderr, flush=True)
            return None
        return True

    @staticmethod
    def consent_text(data):
        """The sentence the wizard shows above "Pripojiť"; no database or vault is read, so it answers even while
        the vault is sealed."""
        shape(data)
        return consent_text()

    def method_list(self, data):
        """Action methods (route contract version 2, Konzola 2000938): every vault_worker_api method of the table
        (the methods store accepts), sorted, each with adapter_present, the check of the store, rotate and verify
        guard: true, false, or null when the check fails. No database or vault is read, so it answers even while the
        vault is sealed; the answer names no account, reference, path or key."""
        shape(data)
        listed = []
        for method in sorted(self.methods):
            try:
                adapter = self.adapter_present(method)
            except Exception as error:
                print('k9-broker: adapter check failed method=%s error=%s, methods answers null'
                      % (method, type(error).__name__), file=sys.stderr, flush=True)
                adapter = None
            listed.append({'id': method, 'adapter': adapter})
        return {'methods': listed}

    def list(self, data):
        shape(data)
        provider = data.get('provider')
        wire.require(provider is None or (isinstance(provider, str)
                     and any(s['provider'] == provider for s in self.methods.values())), 'unsupported_method')
        with self.db.transaction() as cur:
            cur.execute(LISTED + """WHERE k.state NOT IN ('removed','storing') AND (%s IS NULL OR k.provider=%s)
                                    ORDER BY k.created_at, k.account_id""", (provider, provider))
            rows = [self.visible_binding(cur, row) for row in self.single_binding(cur.fetchall())]
        overlay = self.overlay()
        answer = {'accounts': [self.view(row, overlay) for row in rows]}
        # operations (contract K3 point 6, D1.7): only in the list without a provider filter; a filtered list answers
        # exactly as in release 5. The card offers a model change only while the server names the operations.
        if provider is None:
            answer['operations'] = list(OPERATIONS)
        return answer

    def status(self, data):
        shape(data)
        account = wire.identifier(data['account_id'])
        with self.db.transaction() as cur:
            row = self.visible_binding(cur, self.account(cur, account, listed=True))
        return self.view(row, self.overlay())

    def store(self, data):
        shape(data)
        key = key_text(data.pop('credential'))
        provider, method = data['provider'], data['access_method']
        wire.require(isinstance(provider, str) and isinstance(method, str))
        wire.method_for(provider, method, self.methods)
        wire.require(wire.principal(provider) in self.worker_uids, 'unsupported_method')
        spec = self.methods[method]
        wire.require(catalog_of(spec)['state'] != 'invalid', 'unsupported_method')
        consent = consent_of(data, key)
        wire.require((provider, method) == XAI or 'identity_confirm' not in data)
        identity = identity_of(data, key) if (provider, method) == XAI else None
        if not self.xai_issue:
            identity = None  # checked above; with the xAI switch off it records no approval and binds nothing
        wire.require(label_ok(data['label'], key), 'label_invalid')
        model = model_of(data.get('model'), key)
        wire.require(model is None or catalog_of(spec)['state'] == 'missing' or model in listed_ids(spec),
                     'model_unsupported')
        expected_model = expected_of(data, key)
        # The model the new account gets and its confirmation (contract K3 point 7 step 4), judged before the first
        # transaction: a refusal writes no account, request or consent row and nothing reaches the vault.
        chosen, origin = effective(model, spec)
        refused, confirm = model_check(chosen, origin == 'pinned', expected_model, None, False)
        confirmed = (chosen, 'owner', self.confirmed_source()) if confirm or model is not None else (None, None, None)
        rid = wire.identifier(data['request_id'])
        fp = fingerprint(data)
        with self.db.transaction() as cur:
            prior = self.prior(cur, rid, 'store', fp)
        if prior is not None and prior['phase'] == 'done':
            return json.loads(prior['response'])
        if refused is not None:
            if prior is not None:
                # A retry of a recorded request ends with this answer; the storing account waits for the sweep.
                with self.fence(prior['account_id']), self.db.transaction() as cur:
                    again = self.prior(cur, rid, 'store', fp)
                    if again['phase'] == 'done':
                        return json.loads(again['response'])
                    self.finish(cur, rid, {'error': refused})
            raise wire.Refused(refused)
        self.vault.ready()
        if prior is None:
            account = str(uuid.uuid4())
            ref = local_vault.reference(self.vault.cluster_id, wire.principal(provider), provider, method, account)
            with self.db.transaction() as cur:
                self.begin(cur, rid, 'store', fp, account)
                cur.execute("""INSERT INTO k9_account(account_id,provider,access_method,worker,secret_ref,label,model,
                               state,generation,kv_version,created_at,state_changed_at) VALUES
                               (%s,%s,%s,%s,%s,%s,%s,'storing',1,0,UTC_TIMESTAMP(3),UTC_TIMESTAMP(3))""",
                            (account, provider, method, wire.principal(provider), ref, data['label'], model))
                self.consent(cur, rid, account, 'store', 1, provider, method, consent)
                if identity is not None:
                    self.approve(cur, account, 1, rid, rid, consent[0], identity)
        else:
            account = prior['account_id']
        with self.fence(account):
            with self.db.transaction() as cur:
                cur.execute('SELECT * FROM k9_account WHERE account_id=%s FOR UPDATE', (account,))
                row = cur.fetchone()
            wire.require(row is not None and row['state'] == 'storing', 'conflict')
            version = self.put(row['secret_ref'], key, 0, prior is not None)
            del key
            with self.db.transaction() as cur:
                # V2 point 1.1: the key is saved first, as the place binds only a saved key; a refused binding
                # leaves it saved without one (deferred binding, access_granted_at NULL), never storing.
                cur.execute("""UPDATE k9_account SET state='key_saved',kv_version=%s,key_saved_at=UTC_TIMESTAMP(3),
                               state_changed_at=UTC_TIMESTAMP(3),access_granted_at=NULL,
                               confirmed_model=%s,confirmed_origin=%s,confirmed_source=%s
                               WHERE account_id=%s AND state='storing'""",
                            (version,) + confirmed + (account,))
                if self.bind_slot(cur, account, 1, provider, method, rid, rid if identity is not None else None):
                    cur.execute('UPDATE k9_account SET access_granted_at=UTC_TIMESTAMP(3) WHERE account_id=%s',
                                (account,))
                row = self.account(cur, account)
                answer = {'account_id': account, 'provider': provider, 'access_method': method,
                          'label': row['label'], 'state': 'key_saved', 'key_saved_at': wire.stamp(row['key_saved_at']),
                          'generation': 1}
                self.finish(cur, rid, answer)
        return answer

    def rotate(self, data):
        shape(data)
        key = key_text(data.pop('credential'))
        account = wire.identifier(data['account_id'])
        expected = generation_of(data['expected_generation'])
        consent = consent_of(data, key)
        model = model_of(data.get('model'), key)
        expected_model = expected_of(data, key)
        rid = wire.identifier(data['request_id'])
        fp = fingerprint(data)
        with self.db.transaction() as cur:
            prior = self.prior(cur, rid, 'rotate', fp)
        if prior is not None and prior['phase'] == 'done':
            return json.loads(prior['response'])
        self.vault.ready()
        with self.fence(account):
            with self.db.transaction() as cur:
                row = self.account(cur, account, lock=True)
                xai = (row['provider'], row['access_method']) == XAI
                wire.require(xai or 'identity_confirm' not in data)
                identity = identity_of(data, key) if xai else None
                if not self.xai_issue:
                    identity = None  # checked above; with the xAI switch off no approval, no binding
                wire.require(row['generation'] == expected, 'conflict')
                wire.require(row['state'] != 'verifying', 'busy')
                # Preliminary comparison of the model (contract K3 point 7 step 4), before the request and consent
                # rows: a usual mismatch writes nothing. A retry of a recorded request ends with this answer.
                refused = self.rotation_refusal(cur, row, model, expected_model)
                if refused is not None and prior is not None:
                    self.finish(cur, rid, refusal_answer(refused))
                elif refused is None and prior is None:
                    self.begin(cur, rid, 'rotate', fp, account)
                    self.consent(cur, rid, account, 'rotate', expected + 1, row['provider'], row['access_method'],
                                 consent)
                    if identity is not None:
                        self.approve(cur, account, expected + 1, rid, rid, consent[0], identity)
            if refused is not None:
                raise refused
            self.checkpoint('rotate-between')
            written = False
            try:
                with self.db.transaction() as cur:
                    # Binding comparison: the row is locked before the vault write and stays locked until the commit
                    # that records it, so E cannot change in between (model_apply waits on the fence or the row). A
                    # refusal before the vault write keeps the request open for a retry, as a refused write in R5.
                    row = self.account(cur, account, lock=True)
                    wire.require(row['generation'] == expected, 'conflict')
                    refused = self.rotation_refusal(cur, row, model, expected_model)
                    if refused is not None:
                        del key
                        self.finish(cur, rid, refusal_answer(refused))
                    else:
                        self.checkpoint('rotate-locked')
                        version = self.put(row['secret_ref'], key, row['kv_version'], prior is not None)
                        del key
                        written = True
                        self.checkpoint('rotate-written')
                        cur.execute("""UPDATE k9_connection SET state='superseded',ended_at=UTC_TIMESTAMP(3)
                                       WHERE account_id=%s AND state='active'""", (account,))
                        # model_revision counts real changes of the model only (contract K3 point 4), computed here
                        # from the locked row, not by the order of assignments in UPDATE. The model stays a property
                        # of the account unless the owner names one; a named one (or expected_model) confirms E.
                        new_model = model if model is not None else row['model']
                        revision = int(row['model_revision']) + (1 if new_model != row['model'] else 0)
                        chosen, _ = effective(new_model, self.methods.get(row['access_method']))
                        named = expected_model is not None or model is not None
                        confirmed = ((chosen, 'owner', self.confirmed_source()) if named
                                     else (row['confirmed_model'], row['confirmed_origin'], row['confirmed_source']))
                        cur.execute("""UPDATE k9_account SET generation=%s,kv_version=%s,state='key_saved',
                                       reason=NULL,verified_at=NULL,model=%s,model_revision=%s,confirmed_model=%s,
                                       confirmed_origin=%s,confirmed_source=%s,key_saved_at=UTC_TIMESTAMP(3),
                                       state_changed_at=UTC_TIMESTAMP(3),access_granted_at=NULL
                                       WHERE account_id=%s""",
                                    (expected + 1, version, new_model, revision) + confirmed + (account,))
                        # V2 point 1.2: the new generation binds its own place on this rotation's consent (an
                        # explicit act of the holder); xAI only with the identity approval of this generation. A
                        # refusal leaves it saved without a binding. The next generation is never asked ahead.
                        if self.bind_slot(cur, account, expected + 1, row['provider'], row['access_method'], rid,
                                          rid if identity is not None else None):
                            cur.execute('UPDATE k9_account SET access_granted_at=UTC_TIMESTAMP(3) '
                                        'WHERE account_id=%s', (account,))
                        row = self.account(cur, account)
                        answer = {'account_id': account, 'state': 'key_saved',
                                  'key_saved_at': wire.stamp(row['key_saved_at']), 'generation': expected + 1}
                        self.finish(cur, rid, answer)
                if refused is not None:
                    raise refused
            except wire.Refused:
                if written:
                    # The vault already holds the new version, the database did not record it: the account waits as
                    # failed/vault_unavailable (never ready on the replaced key) until the same request comes again
                    # or the owner enters a key again. A database that is down too leaves it to the next reconcile.
                    try:
                        with self.db.transaction() as cur:
                            self.hold(cur, account, expected)
                    except wire.Refused:
                        pass
                raise
        try:
            self.vault.prune(row['secret_ref'], row['kv_version'])
        except wire.Refused:
            pass
        self.stop(row)
        return answer

    def verify(self, data):
        shape(data)
        account = wire.identifier(data['account_id'])
        expected = generation_of(data['expected_generation'])
        requested = model_of(data.get('model')) or ''
        expected_model = expected_of(data)
        expected_revision = revision_of(data)
        rid = wire.identifier(data['request_id'])
        fp = fingerprint(data)
        with self.db.transaction() as cur:
            prior = self.prior(cur, rid, 'verify', fp)
        if prior is not None:
            if prior['phase'] == 'done':
                return json.loads(prior['response'])
            return {'account_id': account, 'state': 'verifying'}
        self.vault.ready()
        with self.fence(account):
            with self.db.transaction() as cur:
                row = self.account(cur, account, lock=True)
                wire.require(row['generation'] == expected, 'conflict')
                wire.require(row['state'] in ('key_saved', 'ready', 'failed'), 'busy')
                if expected_revision is not None and int(row['model_revision']) != expected_revision:
                    # The model setting changed since the caller looked, also when it came back (A -> B -> A,
                    # POSUDOK K3 point 4): refused under the fence and the row lock, nothing written, no worker.
                    raise self.stale_revision(self.targeted(cur, row))
                wire.require(row['worker'] in self.worker_uids, 'unsupported_method')
                # The model of the probe (contract K3 point 7 steps 1-4), judged in the admission transaction under
                # the fence and the row lock: a refusal writes nothing and asks no worker.
                spec = self.methods.get(row['access_method'])
                wire.require(catalog_of(spec)['state'] != 'invalid', 'unsupported_method')
                chosen, origin = effective(row['model'], spec)
                model, model_origin = served(chosen, origin, requested, spec)
                refused, confirm = model_check(chosen, origin == 'pinned', expected_model, row['confirmed_model'],
                                               True)
                if refused is not None:
                    raise self.refusal(cur, row, refused)
                if (row['provider'], row['access_method']) == XAI:
                    # Verify never binds (V2 point 1.5): the billable xAI probe runs only on the current place of
                    # this generation with its 0077 target; otherwise the card offers Connect.
                    wire.require(self.xai_connected(cur, account, expected, row['connection_id']), 'not_connected')
                self.begin(cur, rid, 'verify', fp, account, 'running')
                # The model of this probe is fixed now (contract K3 point 5). The running request keeps it, so that
                # a verification cut by a restart ends with the same model and origin (recover()).
                cur.execute('UPDATE k9_request SET response=%s WHERE request_id=%s',
                            (json.dumps({'model': model or None, 'model_origin': model_origin,
                                         'revision': int(row['model_revision'])}, separators=(',', ':')), rid))
                cur.execute("""UPDATE k9_account SET state='verifying',reason=NULL,state_changed_at=UTC_TIMESTAMP(3)
                               WHERE account_id=%s""", (account,))
                if confirm:
                    # The owner confirmed the model shown to them (expected_model = E), in the same transaction.
                    cur.execute("""UPDATE k9_account SET confirmed_model=%s,confirmed_origin='owner',confirmed_source=%s
                                   WHERE account_id=%s""", (chosen, self.confirmed_source(), account))
                row = dict(row, state='verifying')
            ticket = self.ticket(row, 'probe')
        self.admitted('verify', account, model, model_origin, spec, rid)
        threading.Thread(target=self.probe, args=(row, rid, ticket, model, model_origin), daemon=True).start()
        return {'account_id': account, 'state': 'verifying'}

    def probe(self, row, rid, ticket, model, model_origin='adapter'):
        account = row['account_id']
        try:
            answer = wire.rpc(self.worker_socket(row), {'action': 'probe', 'ticket': ticket, 'account_id': account,
                                                        'model': model},
                              timeout=PROBE_TIMEOUT, expect_uid=self.worker_uid(row))
        except wire.Refused:
            answer = {'error': 'unavailable'}
        finally:
            redeemed = self.drop_ticket(ticket)
        code = answer.get('error')
        reply = utc_now()
        # Success counts only when the account's worker UID redeemed this very ticket.
        if code is None and isinstance(answer.get('text'), str) and redeemed:
            state, reason = 'ready', None
        elif code in ('provider_rejected_key', 'model_unavailable', 'vault_locked', 'vault_unavailable'):
            state, reason = 'failed', code
        else:
            state, reason = 'failed', 'provider_unreachable'
            # A lease refused because the vault does not hold the recorded version (a restore of either side, a
            # write stopped between the vault and the database) is the vault's state, not the provider's.
            try:
                if self.vault_differs(row):
                    reason = 'vault_unavailable'
            except wire.Refused:
                pass
        recorded = False
        try:
            with self.fence(account), self.db.transaction() as cur:
                cur.execute("""UPDATE k9_account SET state=%s,reason=%s,state_changed_at=UTC_TIMESTAMP(3),
                               verified_at=IF(%s='ready',UTC_TIMESTAMP(3),verified_at)
                               WHERE account_id=%s AND state='verifying' AND generation=%s""",
                            (state, reason, state, account, row['generation']))
                if cur.rowcount != 1:
                    state, reason = 'failed', 'provider_unreachable'
                result = {'account_id': account, 'state': state}
                if reason:
                    result['reason'] = reason
                # The model the probe got (null = unknown, the adapter chose) and its origin (contract K3 point 7).
                result['model'] = model or None
                result['model_origin'] = model_origin
                # The model revision of the admission (POSUDOK K3 point 4): compared with the revision of list or
                # status it shows a model change during the probe, also one that came back (A -> B -> A).
                result['revision'] = int(row['model_revision'])
                self.finish(cur, rid, result)
                recorded = state == 'ready'
        except wire.Refused:
            pass
        if recorded:
            # V2 point 3.5: a successful probe reports the place's readiness (unit 0096) on its own.
            self.report(account, row['generation'], reply)
            # A verified key: the next alive check in ALIVE_EVERY, also after a no-credit pause, none rejected.
            self.alive_next(account, ALIVE_EVERY, rejected=0)

    def remove(self, data):
        shape(data)
        account = wire.identifier(data['account_id'])
        expected = generation_of(data['expected_generation'])
        wire.require(data.get('confirm') is True)
        rid = wire.identifier(data['request_id'])
        fp = fingerprint(data)
        with self.db.transaction() as cur:
            prior = self.prior(cur, rid, 'remove', fp)
        if prior is not None and prior['phase'] == 'done':
            return json.loads(prior['response'])
        self.vault.ready()
        with self.fence(account):
            with self.db.transaction() as cur:
                # Read again under the fence (2000965): a retry that waited here while the first attempt or the
                # sweep finished this removal answers as that one did instead of repeating the vault step.
                prior = self.prior(cur, rid, 'remove', fp)
                if prior is not None and prior['phase'] == 'done':
                    return json.loads(prior['response'])
                cur.execute('SELECT * FROM k9_account WHERE account_id=%s FOR UPDATE', (account,))
                row = cur.fetchone()
                wire.require(row is not None and row['state'] != 'storing', 'not_found')
                if prior is None:
                    wire.require(row['state'] != 'removed', 'not_found')
                    wire.require(row['generation'] == expected, 'conflict')
                    self.begin(cur, rid, 'remove', fp, account)
                    cur.execute("""SELECT connection_id FROM k9_connection WHERE account_id=%s
                                   AND account_generation=%s AND state='active'""", (account, row['generation']))
                    active = cur.fetchone()
                    cur.execute("""UPDATE k9_connection SET state='removed',ended_at=UTC_TIMESTAMP(3)
                                   WHERE account_id=%s AND state='active'""", (account,))
                    cur.execute("""UPDATE k9_account SET state='removed',removed_at=UTC_TIMESTAMP(3),
                                   state_changed_at=UTC_TIMESTAMP(3) WHERE account_id=%s""", (account,))
                    released = self.call(cur, 'CALL k9_api_slot_release(%s,%s,%s)',
                                         (account, row['generation'], active['connection_id'] if active else None))
                    wire.require(released is not None and int(released.get('released') or 0) == 1, 'conflict')
                # The owner's chat consent of the account ends with it (contract 2001341 point 8.3), also when a
                # removal is retried after its release.
                self.call(cur, 'CALL k9_chat_consent_revoke(%s,%s,@k9_chat_revision)', (account, 'remove'))
            self.stop(row)
            self.release(account=account)
            self.vault.remove(row['secret_ref'])
            answer = {'account_id': account, 'state': 'removed'}
            with self.db.transaction() as cur:
                self.finish(cur, rid, answer)
        return answer

    def result(self, data):
        shape(data)
        rid = wire.identifier(data['request_id'])
        with self.db.transaction() as cur:
            cur.execute('SELECT * FROM k9_request WHERE request_id=%s', (rid,))
            row = cur.fetchone()
            if row is None:
                # The stored receipt of a model change (contract K3 point 5, D1.6), the same as a retry of the apply.
                cur.execute('SELECT response FROM k9_model_change WHERE request_id=%s', (rid,))
                change = cur.fetchone()
                if change is not None:
                    return self.replayed(cur, json.loads(change['response']))
        if row is not None and row['phase'] == 'done':
            return json.loads(row['response'])
        if row is not None and row['action'] == 'verify':
            return {'account_id': row['account_id'], 'state': 'verifying'}
        return {'state': 'unknown'}

    # ---- model of an account (contract K3 v4, route /api-key-account) ---------------------------------------
    def checkpoint(self, point):
        """Test seam of the measurement suite (tools/k9-model-change-qa.py), which replaces it to pause at a named
        point and order a model change against a rotation, a revocation or a readiness change. A no-op here."""

    def rotation_refusal(self, cur, row, model, expected_model):
        """The model check of rotate on the locked row (contract K3 point 7 step 4). A broken list closes the method
        and a model outside a valid list is model_unsupported (both raised). A mismatch of expected_model is returned as
        the Refused that ends the request: conflict for a pinned account, stale_model with the record otherwise."""
        spec = self.methods.get(row['access_method'])
        wire.require(catalog_of(spec)['state'] != 'invalid', 'unsupported_method')
        wire.require(model is None or catalog_of(spec)['state'] == 'missing' or model in listed_ids(spec),
                     'model_unsupported')
        chosen, origin = effective(model if model is not None else row['model'], spec)
        code, _ = model_check(chosen, origin == 'pinned', expected_model, row['confirmed_model'], False)
        return None if code is None else self.refusal(cur, row, code)

    def check_target(self, cur, row, agent, connection, generation):
        """The target of a model change (contract K3 point 3) once the account row is read: exactly one active binding,
        the target connection, and its k9_work_scope row current, active, api, of the same agent, connection generation,
        provider, method and account generation. verifying is busy, anything else stale_target. Returns the row with
        the target columns."""
        wire.require(row is not None and row['state'] not in ('removed', 'storing'), 'stale_target')
        cur.execute("SELECT connection_id FROM k9_connection WHERE account_id=%s AND state='active'",
                    (row['account_id'],))
        wire.require([found['connection_id'] for found in cur.fetchall()] == [connection], 'stale_target')
        cur.execute('SELECT * FROM k9_work_scope WHERE connection_id=%s', (connection,))
        scope = cur.fetchone()
        wire.require(scope is not None and scope['binding_state'] == 'active' and scope['is_current'] == 1
                     and scope['is_active'] == 1 and scope['access_mode'] == 'api'
                     and scope['agent_id'] is not None and int(scope['agent_id']) == agent
                     and int(scope['connection_generation']) == generation
                     and scope['provider_key'] == row['provider'] and scope['access_method'] == row['access_method']
                     and scope['account_generation'] == row['generation'], 'stale_target')
        if (row['provider'], row['access_method']) == ('grok', 'xai_vault_api'):
            cur.execute('SELECT connection_id FROM xai_k9_account_target WHERE account_id=%s AND connection_id=%s',
                        (row['account_id'], connection))
            wire.require(cur.fetchone() is not None, 'stale_target')
        wire.require(row['state'] != 'verifying', 'busy')
        wire.require(row['state'] in ('key_saved', 'ready', 'failed'), 'stale_target')
        return dict(row, connection_id=connection, target_agent=agent, target_generation=generation)

    @staticmethod
    def change_prior(cur, rid, fp):
        """The stored answer of a model change with this request_id, or None; other content is request_mismatch."""
        cur.execute('SELECT fingerprint, response FROM k9_model_change WHERE request_id=%s', (rid,))
        row = cur.fetchone()
        if row is None:
            return None
        wire.require(row['fingerprint'] == fp, 'request_mismatch')
        return json.loads(row['response'])

    def replayed(self, cur, answer):
        """D1.6: the stored receipt of a model change with "replay": true. It is a historical record of what was
        written, under which target and revision, not the current state or a current authorisation: nothing is written
        and the target is not judged again. Only a target hidden now (an xai account whose connection is no longer in
        xai_k9_account_target, or a removed account) is left out: target null, and no agent, connection or connection
        generation in record."""
        out = dict(answer, replay=True)
        record = answer.get('record')
        if not isinstance(record, dict):
            return out
        cur.execute('SELECT state, provider, access_method FROM k9_account WHERE account_id=%s',
                    (record.get('account_id'),))
        account = cur.fetchone()
        hidden = account is None or account['state'] == 'removed'
        if not hidden and (account['provider'], account['access_method']) == ('grok', 'xai_vault_api'):
            cur.execute('SELECT connection_id FROM xai_k9_account_target WHERE account_id=%s AND connection_id=%s',
                        (record.get('account_id'), record.get('connection_id')))
            hidden = cur.fetchone() is None
        if hidden:
            out['target'] = None
            out['record'] = dict(record, agent_id=None, connection_id=None, generation=None)
        return out

    def stale_revision(self, row):
        spec = self.methods.get(row['access_method'])
        return wire.Refused('stale_revision', {'record': self.record(row), 'revision': int(row['model_revision']),
                                               'models': models_of(spec), 'selectable': selectable(row['model'], spec)})

    def model_preview(self, data):
        """What a model change of the target would do (contract K3 point 5): no lock, no write, no vault, no worker."""
        shape(data)
        actor_of(data)
        agent, connection, generation = change_target(data)
        model = data.get('model')
        wire.require(model is None or isinstance(model, str))
        with self.db.transaction() as cur:
            cur.execute("SELECT account_id FROM k9_connection WHERE connection_id=%s AND state='active'",
                        (connection,))
            bound = cur.fetchone()
            wire.require(bound is not None, 'stale_target')
            cur.execute(ACCOUNT + 'WHERE k.account_id=%s', (bound['account_id'],))
            rows = cur.fetchall()
            # D1.5: the target is judged at every call in this transaction; a preview is no authorisation for an apply.
            row = self.check_target(cur, rows[0] if rows else None, agent, connection, generation)
        spec = self.methods.get(row['access_method'])
        choices = selectable(row['model'], spec)
        changes = []
        if model is not None:
            wire.require(model in listed_ids(spec), 'model_unsupported')
            wire.require(model in choices, 'no_change')
            changes = [{'field': 'model', 'from': row['model'], 'to': model}]
        return {'target': target_of(row), 'record': self.record(row), 'revision': int(row['model_revision']),
                'models': models_of(spec), 'selectable': choices, 'model_change': bool(choices), 'changes': changes}

    def model_apply(self, data):
        """One write: the model of the target account (contract K3 points 3 and 5). Transaction A reads without locks;
        the account fence (at most 30 s) and transaction B, which starts with the row lock (at most 10 s), follow."""
        shape(data)
        actor = actor_of(data)
        agent, connection, generation = change_target(data)
        revision = data['expected_revision']
        wire.require(type(revision) is int and 0 < revision < 2 ** 32)
        model = data['model']
        wire.require(isinstance(model, str))
        rid = wire.identifier(data['request_id'])
        fp = change_fingerprint(data)
        with self.db.transaction() as cur:
            stored = self.change_prior(cur, rid, fp)
            if stored is not None:
                return self.replayed(cur, stored)
            cur.execute("SELECT account_id FROM k9_connection WHERE connection_id=%s AND state='active'",
                        (connection,))
            bound = cur.fetchone()
        wire.require(bound is not None, 'stale_target')
        account = bound['account_id']
        fence = self.fence(account)
        wire.require(fence.acquire(timeout=APPLY_FENCE_SECONDS), 'busy')
        try:
            try:
                return self.apply_locked(account, agent, connection, generation, revision, model, rid, fp, actor)
            except RequestTaken:
                # The same request_id committed first on another account: answered as step 1 (a replay, D1.6).
                with self.db.transaction() as cur:
                    stored = self.change_prior(cur, rid, fp)
                    wire.require(stored is not None, 'busy')
                    return self.replayed(cur, stored)
        finally:
            fence.release()

    def apply_locked(self, account, agent, connection, generation, revision, model, rid, fp, actor):
        """Transaction B of model_apply under the account fence (contract K3 point 3 steps 3-5, point 5 steps 1-6)."""
        with self.db.transaction(contended=True) as cur:
            cur.execute('SET SESSION innodb_lock_wait_timeout=%d' % APPLY_LOCK_SECONDS)
            cur.execute(ACCOUNT + 'WHERE k.account_id=%s FOR UPDATE', (account,))
            rows = cur.fetchall()
            self.checkpoint('apply-locked')
            # Reads after the lock: the snapshot of this transaction starts here.
            stored = self.change_prior(cur, rid, fp)
            if stored is not None:
                return self.replayed(cur, stored)
            row = self.check_target(cur, rows[0] if rows else None, agent, connection, generation)
            if int(row['model_revision']) != revision:
                raise self.stale_revision(row)
            spec = self.methods.get(row['access_method'])
            wire.require(catalog_of(spec)['state'] != 'invalid', 'unsupported_method')
            wire.require(model in listed_ids(spec), 'model_unsupported')
            wire.require(model in selectable(row['model'], spec), 'no_change')
            self.checkpoint('apply-checked')
            cur.execute("""UPDATE k9_account SET model=%s,model_revision=model_revision+1,confirmed_model=%s,
                           confirmed_origin='owner',confirmed_source=%s
                           WHERE account_id=%s AND generation=%s AND model_revision=%s""",
                        (model, model, self.confirmed_source(), account, row['generation'], revision))
            changed = cur.rowcount
            cur.execute(ACCOUNT + 'WHERE k.account_id=%s', (account,))
            fresh = dict(cur.fetchone(), connection_id=connection, target_agent=agent, target_generation=generation)
            if changed != 1:
                raise self.stale_revision(fresh)
            answer = {'request_id': rid, 'target': target_of(fresh), 'record': self.record(fresh),
                      'revision': revision + 1, 'changes': [{'field': 'model', 'from': row['model'], 'to': model}]}
            cur.execute("""INSERT INTO k9_model_change(request_id,fingerprint,actor,agent_id,connection_id,
                           connection_generation,account_id,account_generation,from_model,to_model,from_revision,
                           to_revision,response,created_at)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,UTC_TIMESTAMP(3))""",
                        (rid, fp, actor, agent, connection, generation, account, row['generation'], row['model'],
                         model, revision, revision + 1, json.dumps(answer, ensure_ascii=False, separators=(',', ':'))))
        self.checkpoint('apply-committed')
        return answer

    # ---- work (k9_client in the dispatch process) ----------------------------------------------------------
    @staticmethod
    def check_xai_target(cur, account, connection):
        wire.require(connection is not None, 'conflict')
        cur.execute('SELECT connection_id FROM xai_k9_account_target WHERE account_id=%s AND connection_id=%s',
                    (account, connection))
        wire.require(cur.fetchone() is not None, 'conflict')

    def admit(self, cur, connection, generation):
        """The exact current readiness row behind an active binding of a verified account (contract d8201d30)."""
        cur.execute('SELECT * FROM k9_work_scope WHERE connection_id=%s', (connection,))
        scope = cur.fetchone()
        wire.require(scope is not None, 'not_found')
        cur.execute('SELECT * FROM k9_account WHERE account_id=%s', (scope['account_id'],))
        row = cur.fetchone()
        wire.require(row is not None and row['state'] != 'removed' and scope['binding_state'] == 'active',
                     'not_found')
        wire.require(int(scope['connection_generation']) == generation and scope['is_current'] == 1
                     and scope['is_active'] == 1 and scope['access_mode'] == 'api'
                     and scope['access_method'] == row['access_method'] and scope['provider_key'] == row['provider']
                     and scope['account_generation'] == row['generation'] and row['state'] == 'ready', 'conflict')
        wire.method_for(row['provider'], row['access_method'], self.methods)
        wire.require(row['account_id'] not in self.unreconciled, 'vault_unavailable')
        if (row['provider'], row['access_method']) == ('grok', 'xai_vault_api'):
            self.check_xai_target(cur, row['account_id'], connection)
        return row

    @staticmethod
    def api_rule(cur, connection):
        """The owner's rule for the API worker of this connection (api_allowed of unit 0096) as committed, held to
        the commit of this transaction: the admission and the lease of a work call. Not allowed is api_not_allowed:
        no ticket at the admission, no key at the lease, no provider call."""
        cur.execute(API_RULE, (connection,))
        rule = cur.fetchone()
        wire.require(rule is not None and int(rule['api_allowed']) == 1, 'api_not_allowed')

    def work_model(self, row, requested):
        """(S, origin, spec) of an admitted work (contract K3 point 7 steps 1-4), in the admission transaction: a broken
        list closes the method, a model of the caller other than E is conflict, an unpinned account with nothing or
        another model confirmed is model_unconfirmed or stale_model. work never changes confirmed_model."""
        spec = self.methods.get(row['access_method'])
        wire.require(catalog_of(spec)['state'] != 'invalid', 'unsupported_method')
        chosen, origin = effective(row['model'], spec)
        model, model_origin = served(chosen, origin, requested, spec)
        refused, _ = model_check(chosen, origin == 'pinned', None, row.get('confirmed_model'), True)
        wire.require(refused is None, refused or 'conflict')
        return model, model_origin, spec

    def work(self, data):
        shape(data)
        connection = wire.identifier(data['connection_id'])
        generation = data['generation']
        wire.require(type(generation) is int and generation > 0)
        model = data['model']
        wire.require(model == '' or (isinstance(model, str) and wire.MODEL.fullmatch(model) is not None))
        prompt = data['prompt']
        wire.require(isinstance(prompt, str) and 1 <= len(prompt) <= MAX_PROMPT)
        selection, revision = wire.chat_call(data['selection_id'], data['consent_revision'])
        self.vault.ready()
        with self.db.transaction() as cur:
            row = self.admit(cur, connection, generation)
            self.api_rule(cur, connection)
            # Contract 2001341 point 5a: the claimed chat selection admits this call, once, in this transaction.
            if not self.chat_gate(cur, selection, connection, generation, revision, admit=True):
                self.chat_refused(selection, 'api_not_allowed')
                raise wire.Refused('api_not_allowed')
            model, model_origin, spec = self.work_model(row, model)
        ticket = self.ticket(row, 'work', connection, generation, chat=(selection, revision))
        self.admitted('work', row['account_id'], model, model_origin, spec, selection=selection)
        try:
            answer = wire.rpc(self.worker_socket(row), {'action': 'work', 'ticket': ticket,
                                                        'account_id': row['account_id'], 'connection_id': connection,
                                                        'model': model, 'prompt': prompt},
                              timeout=WORK_TIMEOUT, expect_uid=self.worker_uid(row))
        except wire.Refused as exc:
            answer = {'error': exc.code}
        finally:
            redeemed = self.drop_ticket(ticket)
            with self.guard:
                gated = ticket in self.gate_refused
                self.gate_refused.discard(ticket)
        if gated:
            # The chat gate refused the lease: no key was read and the provider was not called.
            return {'error': 'api_not_allowed'}
        reply = utc_now()
        if set(answer) == {'text'} and isinstance(answer['text'], str) and redeemed:
            # 2001341: a grant revoked or changed between the worker's answer and this return withholds the text. The
            # provider was called by then, so this ends as unavailable (unknown for the chat), never as a refusal
            # before the adapter. A consent revoked meanwhile is k9_chat_finish's to discard.
            try:
                with self.db.transaction() as cur:
                    current = self.admit(cur, connection, generation)
                held = all(current[k] == row[k] for k in GRANT_FIELDS)
            except wire.Refused:
                held = False
            if not held:
                return {'error': 'unavailable'}
            self.report(row['account_id'], row['generation'], reply)
            # The work reported the place: no alive check for ALIVE_EVERY, also after a no-credit pause.
            self.alive_next(row['account_id'], ALIVE_EVERY)
            return {'text': answer['text']}
        code = answer.get('error')
        if code in NO_CREDIT:
            # No credit or no quota: no alive check for ALIVE_QUIET or until a work or a verify succeeds, so the
            # report goes stale and the place is no longer dispatched (V2 point 4).
            self.alive_next(row['account_id'], ALIVE_QUIET)
        return {'error': code if code in wire.ERRORS or code in wire.ADAPTER_ERRORS else 'unavailable'}

    def balance(self, data):
        """One DeepSeek wallet read of an admitted selection. The owner's valid wallet grant (2001318) is required in
        the same transaction as the admission, before the ticket, again when the worker leases the key (reader) and
        again after the read, each time the very grant admitted: a grant revoked, expired or replaced by another grant
        before the lease leases no key and makes no wallet request; after the lease it discards the answer
        (consent_required)."""
        shape(data)
        connection = wire.identifier(data['connection_id'])
        generation = data['generation']
        wire.require(type(generation) is int and generation > 0)
        with self.db.transaction() as cur:
            row = self.admit(cur, connection, generation)
            wire.require((row['provider'], row['access_method']) == GRANT_METHOD, 'unsupported_method')
            grant = self.grant_of(cur, row, connection, generation)
            wire.require(grant is not None, 'consent_required')
        self.vault.ready()
        # The ticket's row names the admitted grant: the reader leases the key only while that very grant still holds.
        ticket = self.ticket(dict(row, grant_id=grant['grant_id']), 'balance', connection, generation)
        try:
            answer = wire.rpc(self.worker_socket(row), {'action': 'balance', 'ticket': ticket,
                              'account_id': row['account_id'], 'connection_id': connection, 'model': ''},
                              timeout=60, expect_uid=self.worker_uid(row))
        finally:
            redeemed = self.drop_ticket(ticket)
        if set(answer) != {'text'} or not isinstance(answer['text'], str) or not redeemed:
            code = answer.get('error')
            return {'error': code if isinstance(code, str) and
                    (code in wire.ERRORS or code in wire.ADAPTER_ERRORS) else 'unavailable'}
        with self.db.transaction() as cur:
            current = self.admit(cur, connection, generation)
            still = self.same_grant(cur, current, connection, generation, grant['grant_id'])
        wire.require(all(current[k] == row[k] for k in ('account_id', 'generation', 'kv_version', 'secret_ref')),
                     'conflict')
        wire.require(still, 'consent_required')
        try:
            value = json.loads(answer['text'])
        except (ValueError, RecursionError):
            return {'error': 'provider_invalid_output'}
        if not isinstance(value, dict) or set(value) != {'is_available', 'balance_infos'}:
            return {'error': 'provider_invalid_output'}
        return {'balance': value}

    # ---- wallet grants (2001318) -------------------------------------------------------------------------------
    def granted(self, cur, row, connection, generation, owner=None):
        """True for the one valid wallet grant behind an admitted row (grant_of)."""
        return self.grant_of(cur, row, connection, generation, owner) is not None

    def same_grant(self, cur, row, connection, generation, grant_id):
        """Whether the grant admitted with a wallet read is still the one valid grant behind the admitted row. Revoked,
        expired or replaced by another grant (another grant_id) is not; a read admitted without a grant never is."""
        held = self.grant_of(cur, row, connection, generation)
        return grant_id is not None and held is not None and held['grant_id'] == grant_id

    def grant_of(self, cur, row, connection, generation, owner=None):
        """The one valid wallet grant behind an admitted row, else None: not revoked, not expired, for exactly this
        connection, its readiness generation and the account's current credential generation, with the exclusive
        wallet scope, made by this owner when one is named. A shared or unclear wallet is refused: another valid grant
        of the account or on the connection, or not exactly one active binding of the account. An API key, a probe or
        api_allowed is never a grant."""
        if (row['provider'], row['access_method']) != GRANT_METHOD:
            return None
        cur.execute(VALID_GRANTS + '(account_id=%s OR connection_id=%s)', (row['account_id'], connection))
        grants = cur.fetchall()
        cur.execute("SELECT COUNT(*) AS n FROM k9_connection WHERE account_id=%s AND state='active'",
                    (row['account_id'],))
        bindings = cur.fetchone()
        if len(grants) != 1 or bindings is None or int(bindings['n']) != 1:
            return None
        grant, = grants
        held = (grant['account_id'] == row['account_id'] and grant['connection_id'] == connection
                and int(grant['connection_generation']) == generation
                and int(grant['account_generation']) == int(row['generation'])
                and grant['wallet_scope'] == 'connection_exclusive' and (owner is None or grant['actor'] == owner))
        return grant if held else None

    def grant_effective(self, cur, grant, owner):
        """Whether a listed valid grant is in effect now: its selection is admitted and granted() holds."""
        try:
            row = self.admit(cur, grant['connection_id'], int(grant['connection_generation']))
        except wire.Refused:
            return False
        return self.granted(cur, row, grant['connection_id'], int(grant['connection_generation']), owner) is True

    @staticmethod
    def grant_view(row):
        return {'grant_id': row['grant_id'], 'connection_id': row['connection_id'],
                'expires_at': wire.stamp(row['expires_at']), 'revoked': row['revoked_at'] is not None}

    def wallet_grant(self, data):
        """The owner grants the DeepSeek wallet read behind exactly one selected connection and attests that the whole
        wallet belongs to it (wallet_scope connection_exclusive). Refused (conflict) for another credential generation
        than expected and for not exactly one active binding of the account (shared or unclear wallet). Every valid
        grant of the account or on this connection is replaced: the one of this connection, stale ones of a connection
        the account is no longer bound to and stale ones of an account that was bound to this connection before (a
        replaced key) are revoked, then the new one is recorded, each with its event. The same request_id again
        answers its recorded grant."""
        shape(data)
        connection = wire.identifier(data['connection_id'])
        rid = wire.identifier(data['request_id'])
        generation, expected = data['generation'], data['expected_generation']
        wire.require(type(generation) is int and generation > 0 and type(expected) is int and expected > 0)
        wire.require(data['wallet_scope'] == 'connection_exclusive')
        days = data.get('expires_in_days', GRANT_DAYS)
        wire.require(type(days) is int and 1 <= days <= GRANT_DAYS_MAX)
        actor = data['actor']
        wire.require(isinstance(actor, str) and ACTOR_TEXT.fullmatch(actor) is not None)
        with self.db.transaction() as cur:
            cur.execute('SELECT * FROM k9_grant WHERE grant_id=%s', (rid,))
            prior = cur.fetchone()
            if prior is not None:
                wire.require(prior['connection_id'] == connection and prior['actor'] == actor
                             and int(prior['connection_generation']) == generation
                             and int(prior['account_generation']) == expected, 'conflict')
                return self.grant_view(prior)
            row = self.admit(cur, connection, generation)
            wire.require((row['provider'], row['access_method']) == GRANT_METHOD, 'unsupported_method')
            wire.require(int(row['generation']) == expected, 'conflict')
            cur.execute('SELECT account_id FROM k9_account WHERE account_id=%s FOR UPDATE', (row['account_id'],))
            cur.execute("SELECT COUNT(*) AS n FROM k9_connection WHERE account_id=%s AND state='active'",
                        (row['account_id'],))
            wire.require(int(cur.fetchone()['n']) == 1, 'conflict')
            cur.execute(VALID_GRANTS + '(account_id=%s OR connection_id=%s) FOR UPDATE',
                        (row['account_id'], connection))
            current = cur.fetchall()
            # The account has exactly one active binding, this connection, and connection_id is the primary key of
            # k9_connection, so the admitted row names the only account bound to it: a grant of this account on another
            # connection or of another account on this connection is stale.
            for g in current:
                self.grant_event(cur, g['grant_id'], 'revoked', actor)
            cur.execute("""INSERT INTO k9_grant(grant_id,operation,account_id,account_generation,connection_id,
                connection_generation,wallet_scope,actor,granted_at,expires_at) VALUES (%s,'deepseek_balance',%s,%s,%s,
                %s,'connection_exclusive',%s,UTC_TIMESTAMP(3),UTC_TIMESTAMP(3) + INTERVAL %s DAY)""",
                        (rid, row['account_id'], expected, connection, generation, actor, days))
            self.grant_event(cur, rid, 'granted', actor)
            cur.execute('SELECT * FROM k9_grant WHERE grant_id=%s', (rid,))
            return self.grant_view(cur.fetchone())

    @staticmethod
    def grant_event(cur, grant, kind, actor):
        """A revocation ends the grant first; every grant and revocation appends its event (revision counter)."""
        if kind == 'revoked':
            cur.execute('UPDATE k9_grant SET revoked_at=UTC_TIMESTAMP(3) WHERE grant_id=%s AND revoked_at IS NULL',
                        (grant,))
        cur.execute('INSERT INTO k9_grant_event(grant_id,kind,actor,at) VALUES (%s,%s,%s,UTC_TIMESTAMP(3))',
                    (grant, kind, actor))

    def wallet_revoke(self, data):
        """The owner revokes every unrevoked wallet grant of one connection, expired ones included, each with its
        event. Needs no current binding; nothing to revoke answers revoked 0."""
        shape(data)
        connection = wire.identifier(data['connection_id'])
        actor = data['actor']
        wire.require(isinstance(actor, str) and ACTOR_TEXT.fullmatch(actor) is not None)
        with self.db.transaction() as cur:
            cur.execute('SELECT grant_id FROM k9_grant WHERE connection_id=%s AND revoked_at IS NULL FOR UPDATE',
                        (connection,))
            grants = [g['grant_id'] for g in cur.fetchall()]
            for grant in grants:
                self.grant_event(cur, grant, 'revoked', actor)
        return {'revoked': len(grants)}

    def wallet_status(self, data):
        """The owner card's view of one connection's wallet grant: the newest valid grant on the connection (not
        revoked, not expired) or null, and effective, whether the broker reads the wallet behind it for this owner now
        (the check of wallet_check and balance). Nothing is written, no provider is asked and no value is read."""
        shape(data)
        connection = wire.identifier(data['connection_id'])
        actor = data['actor']
        wire.require(isinstance(actor, str) and ACTOR_TEXT.fullmatch(actor) is not None)
        with self.db.transaction() as cur:
            cur.execute(VALID_GRANTS + 'connection_id=%s ORDER BY granted_at DESC, grant_id LIMIT 1', (connection,))
            grant = cur.fetchone()
            if grant is None:
                return {'grant': None, 'effective': False}
            return {'grant': self.grant_view(dict(grant, revoked_at=None)),
                    'effective': self.grant_effective(cur, grant, actor)}

    def wallet_check(self, data):
        """Whether this owner may read the wallet behind exactly this selection now (hook of /owner-limits). Reads the
        current state on every call; anything not admitted or not granted answers allowed false."""
        shape(data)
        connection = wire.identifier(data['connection_id'])
        generation = data['generation']
        wire.require(type(generation) is int and generation > 0)
        owner = data['owner']
        wire.require(isinstance(owner, str) and ACTOR_TEXT.fullmatch(owner) is not None)
        with self.db.transaction() as cur:
            try:
                row = self.admit(cur, connection, generation)
            except wire.Refused:
                return {'allowed': False}
            return {'allowed': self.granted(cur, row, connection, generation, owner) is True}

    def wallet_revision(self, data):
        """A non-secret local revision of this owner's valid grants (hook of /owner-limits and /owner-limits/scope):
        the release, the grant event counter and every unrevoked, unexpired grant of the owner with whether it is in
        effect now. It changes on a grant, revocation, expiry, rotation, reassignment and a new release, also after a
        revocation and a new grant that restore the same grants. No provider is asked; a fault raises, never an old
        revision."""
        shape(data)
        owner = data['owner']
        wire.require(isinstance(owner, str) and ACTOR_TEXT.fullmatch(owner) is not None)
        try:
            release = hashlib.sha256((Path(__file__).resolve().parent / 'SHA256SUMS').read_bytes()).hexdigest()
        except OSError:
            raise wire.Refused('unavailable') from None
        with self.db.transaction() as cur:
            cur.execute('SELECT COALESCE(MAX(event_id), 0) AS seq FROM k9_grant_event')
            seq = int(cur.fetchone()['seq'])
            cur.execute(VALID_GRANTS + 'actor=%s ORDER BY grant_id', (owner,))
            material = [[g['grant_id'], g['account_id'], int(g['account_generation']), g['connection_id'],
                         int(g['connection_generation']), wire.stamp(g['expires_at'])] for g in cur.fetchall()]
            for item in material:
                grant = dict(grant_id=item[0], account_id=item[1], connection_id=item[3], connection_generation=item[4])
                item.append(self.grant_effective(cur, grant, owner))
        return {'revision': hashlib.sha256(json.dumps([release, seq, material]).encode()).hexdigest()}

    # ---- alive (interface 2001367 V2 point 4, row 2001386) ---------------------------------------------------
    def alive_next(self, account, seconds, rejected=None):
        """The account's next alive check this many seconds from now; rejected, when given, sets its rejected keys
        in a row."""
        with self.guard:
            state = self.alive.setdefault(account, {'due': 0.0, 'rejected': 0})
            state['due'] = time.monotonic() + seconds
            if rejected is not None:
                state['rejected'] = rejected

    def alive_count(self, account, rejected):
        """The rejected keys in a row of the account after an alive answer: one more for a rejected key, none after
        any other answer."""
        with self.guard:
            state = self.alive.setdefault(account, {'due': 0.0, 'rejected': 0})
            state['rejected'] = state['rejected'] + 1 if rejected else 0
            return state['rejected']

    def alive_loop(self, stop=None):
        """The broker's alive thread: a round every ALIVE_TICK seconds. A failed round goes to the journal by its kind
        only and the loop goes on."""
        while stop is None or not stop.is_set():
            try:
                self.alive_round()
            except Exception as exc:
                note('alive round', type(exc).__name__)
            time.sleep(ALIVE_TICK)

    def alive_round(self):
        """Start the alive checks that are due, at most ALIVE_PARALLEL at once, one per connection. A vault that is
        not ready is unverified: no check, no report, no change of state (V2 point 3.5). The places are read without
        a lock; each check admits its place again. Returns the connections whose check started."""
        methods = sorted(m for m in wire.ALIVE_METHODS if m in self.methods)
        if not methods or self.vault.state() != 'ready':
            return []
        with self.db.transaction() as cur:
            cur.execute(ALIVE_PLACES % ','.join(['%s'] * len(methods)), methods)
            places = cur.fetchall()
        now, started = time.monotonic(), []
        with self.guard:
            for place in places:
                if len(self.alive_running) >= ALIVE_PARALLEL:
                    break
                state = self.alive.setdefault(place['account_id'], {'due': 0.0, 'rejected': 0})
                if place['connection_id'] in self.alive_running or state['due'] > now:
                    continue
                state['due'] = now + ALIVE_EVERY
                self.alive_running.add(place['connection_id'])
                started.append(place)
        for place in started:
            threading.Thread(target=self.alive_one, args=(place['connection_id'], int(place['connection_generation'])),
                             daemon=True).start()
        return [place['connection_id'] for place in started]

    def alive_one(self, connection, generation):
        """One alive check of a place, admitted like a work call (the place, the account and the owner's rule as
        committed) and leased only with the rule again. The worker's alive answer OK reports the place (unit 0096);
        provider_rejected_key ALIVE_REJECTED times in a row fails the account without a report; any other answer
        changes nothing. Never a prompt, a model or an answer text. Returns the outcome (journal, tests)."""
        account = None
        try:
            with self.db.transaction() as cur:
                row = self.admit(cur, connection, generation)
                self.api_rule(cur, connection)
            account = row['account_id']
            wire.require(row['access_method'] in wire.ALIVE_METHODS, 'unsupported_method')
            ticket = self.ticket(row, 'alive', connection, generation)
            try:
                answer = wire.rpc(self.worker_socket(row), {'action': 'alive', 'ticket': ticket, 'account_id': account,
                                                            'connection_id': connection, 'model': ''},
                                  timeout=ALIVE_TIMEOUT, expect_uid=self.worker_uid(row))
            except wire.Refused as exc:
                answer = {'error': exc.code}
            finally:
                redeemed = self.drop_ticket(ticket)
            reply = utc_now()
            if answer == {'text': 'OK'} and redeemed:
                # A key changed, removed or released between the answer and now reports nothing (as work).
                with self.db.transaction() as cur:
                    current = self.admit(cur, connection, generation)
                wire.require(all(current[k] == row[k] for k in GRANT_FIELDS), 'conflict')
                self.alive_count(account, False)
                reported = self.report(account, row['generation'], reply, alive_binding=(connection, generation))
                return 'reported' if reported else 'not_reported'
            code = answer.get('error')
            if self.alive_count(account, code == 'provider_rejected_key') >= ALIVE_REJECTED:
                return 'failed' if self.alive_fail(row) else 'provider_rejected_key'
            known = isinstance(code, str) and (code in wire.ERRORS or code in wire.ADAPTER_ERRORS)
            return code if known else 'unavailable'
        except wire.Refused as exc:
            if account is not None:
                self.alive_count(account, False)
            return exc.code
        finally:
            with self.guard:
                self.alive_running.discard(connection)

    def alive_fail(self, row):
        """ALIVE_REJECTED rejected keys in a row (V2 point 4, P4): the account fails with provider_rejected_key and
        nothing is reported, only while it is still ready with this credential generation and key version. The
        owner enters the key again or rotates it; a successful verify makes the account ready again."""
        account = row['account_id']
        with self.fence(account), self.db.transaction() as cur:
            cur.execute("""UPDATE k9_account SET state='failed',reason='provider_rejected_key',
                           state_changed_at=UTC_TIMESTAMP(3) WHERE account_id=%s AND state='ready'
                           AND generation=%s AND kv_version=%s""", (account, row['generation'], row['kv_version']))
            changed = cur.rowcount == 1
        if changed:
            print('k9-broker: alive account=%s failed reason=provider_rejected_key' % account, file=sys.stderr,
                  flush=True)
        return changed

    # ---- tickets and leases (readers socket) ---------------------------------------------------------------
    def ticket(self, row, purpose, connection=None, generation=None, chat=None):
        value = str(uuid.uuid4())
        with self.guard:
            self.tickets[value] = {'row': dict(row), 'purpose': purpose, 'connection': connection,
                                   'generation': generation, 'chat': chat,
                                   'expires': time.monotonic() + TICKET_SECONDS}
        return value

    def drop_ticket(self, ticket):
        """Forget the ticket and its lease. Returns whether the account's worker redeemed it."""
        with self.guard:
            self.tickets.pop(ticket, None)
            redeemed = ticket in self.redeemed
            self.redeemed.discard(ticket)
        self.release(ticket=ticket)
        return redeemed

    def acquire(self, account, ticket, ref, uid):
        deadline = time.monotonic() + LEASE_SECONDS
        with self.guard:
            while account in self.leases:
                left = deadline - time.monotonic()
                wire.require(left > 0, 'busy')
                self.guard.wait(left)
            self.leases[account] = {'ticket': ticket, 'ref': ref, 'uid': uid,
                                    'deadline': time.monotonic() + LEASE_SECONDS}

    def delete_lease_file(self, ref):
        """True only when the lease-files service answers that the file is gone."""
        try:
            answer = wire.rpc(self.run_dir / 'lease-files.sock', {'action': 'delete', 'ref': ref}, timeout=10,
                              expect_uid=0)
        except wire.Refused:
            return False
        return answer.get('deleted') is True

    def release(self, ticket=None, account=None):
        """Delete the lease files of the matching leases (Codex R7 24e4ac10, finding 2). A lease is forgotten only
        after the lease-files service confirms its file is gone. Otherwise it stays: its account gets no new lease
        (acquire waits, then busy), housekeeping retries every second and the journal shows the count of files not
        removed (no reference, no path). Returns True when no matching lease is left."""
        with self.guard:
            found = [(a, e) for a, e in self.leases.items() if a == account or (ticket and e['ticket'] == ticket)]
        left = 0
        for name, entry in found:
            deleted = self.delete_lease_file(entry['ref'])
            with self.guard:
                if deleted:
                    if self.leases.get(name) is entry:
                        del self.leases[name]
                else:
                    entry['deadline'] = min(entry['deadline'], time.monotonic())
                    entry['failed'] = True
                    left += 1
                self.guard.notify_all()
            if deleted and entry.get('failed'):
                print('k9-broker: lease file removed after a retry', file=sys.stderr, flush=True)
        if left and time.monotonic() >= self.reported + 60:
            self.reported = time.monotonic()
            print('k9-broker: lease files not removed=%d, retried every second' % left, file=sys.stderr, flush=True)
        return left == 0

    def reader(self, uid, data):
        action, ticket = data.get('action'), data.get('ticket')
        # Only the ticket names what is leased: a request that also names an account, a reference or a connection
        # is refused (Codex condition 1), so no changed UUID can point a lease at another account.
        wire.require(set(data) == {'action', 'ticket'} and action in ('lease', 'consume') and isinstance(ticket, str))
        if action == 'consume':
            # Only the worker UID that holds this ticket's lease may end it, and released means the file is gone
            # (Codex R7 24e4ac10, finding 2). A foreign or unknown ticket is not_found and deletes nothing.
            with self.guard:
                held = [e for e in self.leases.values() if e['ticket'] == ticket]
            wire.require(len(held) == 1 and held[0]['uid'] == uid, 'not_found')
            wire.require(self.release(ticket=ticket), 'unavailable')
            return {'released': True}
        with self.guard:
            entry = self.tickets.pop(ticket, None)
        wire.require(entry is not None and entry['expires'] > time.monotonic(), 'not_found')
        row = entry['row']
        wire.require(self.workers.get(uid) == row['worker'], 'not_found')
        self.vault.ready()
        account = row['account_id']
        self.acquire(account, ticket, row['secret_ref'], uid)
        try:
            with self.db.transaction() as cur:
                current = self.account(cur, account)
                wire.require(current['generation'] == row['generation'] and current['kv_version'] == row['kv_version'],
                             'conflict')
                if entry['purpose'] == 'probe':
                    wire.require(current['state'] == 'verifying', 'conflict')
                    if (current['provider'], current['access_method']) == ('grok', 'xai_vault_api'):
                        wire.require(current['connection_id'] == row['connection_id'], 'conflict')
                        self.check_xai_target(cur, account, current['connection_id'])
                else:
                    admitted = self.admit(cur, entry['connection'], entry['generation'])
                    if entry['purpose'] in ('work', 'alive'):
                        # The rule again at the lease: a rule withdrawn after the admission leases no key, to a
                        # work call or an alive check.
                        self.api_rule(cur, entry['connection'])
                    wire.require(all(admitted[k] == row[k] for k in GRANT_FIELDS), 'conflict')
                    if entry['purpose'] == 'balance':
                        # The wallet grant again at the lease (2001318, Codex): only the grant admitted with the
                        # ticket, still valid for this exact binding, leases the key. Revoked, expired or replaced
                        # before the lease: no key and no wallet request.
                        wire.require(self.same_grant(cur, admitted, entry['connection'], entry['generation'],
                                                     row.get('grant_id')), 'consent_required')
                    chat = entry.get('chat')
                    if chat is not None and not self.chat_gate(cur, chat[0], entry['connection'],
                                                               entry['generation'], chat[1], admit=False):
                        # Contract 2001341 point 5a: checked again at the lease; the work call returns api_not_allowed.
                        with self.guard:
                            self.gate_refused.add(ticket)
                        self.chat_refused(chat[0], 'api_not_allowed')
                        raise wire.Refused('api_not_allowed')
            version, versions = self.vault.versions(row['secret_ref'])
            meta = versions.get(str(version)) or {}
            # Below the database the vault lost the owner's key in a restore (Codex condition 3): the older restored
            # key is never leased; the account fails with vault_unavailable until the owner enters the key again.
            wire.require(version >= row['kv_version'], 'vault_unavailable')
            wire.require(version == row['kv_version'] and not meta.get('destroyed') and not meta.get('deletion_time'),
                         'conflict')
            token = self.vault.issue(row['access_method'], account)
            answer = wire.rpc(self.run_dir / 'lease-files.sock', {'action': 'put', 'ref': row['secret_ref'],
                                                                  'token': token}, timeout=10, expect_uid=0)
            del token
            wire.require(answer.get('written') is True, 'vault_unavailable')
            with self.guard:
                self.redeemed.add(ticket)
            return {'ref': row['secret_ref']}
        except BaseException:
            self.release(ticket=ticket)
            raise

    # ---- service -------------------------------------------------------------------------------------------
    def recover(self):
        """Verifications interrupted by a restart end as failed/provider_unreachable, never silently ready; stale
        lease files go. With the vault ready the broker reconciles at once, else when the vault becomes ready (after
        the unseal of a reboot), before housekeeping does anything else."""
        with self.db.transaction() as cur:
            cur.execute("SELECT request_id,account_id,response FROM k9_request WHERE phase='running' FOR UPDATE")
            for row in cur.fetchall():
                self.finish(cur, row['request_id'], dict(running_model(row['response']), account_id=row['account_id'],
                                                         state='failed', reason='provider_unreachable'))
            cur.execute("""UPDATE k9_account SET state='failed',reason='provider_unreachable',
                           state_changed_at=UTC_TIMESTAMP(3) WHERE state='verifying'""")
            cur.execute("""SELECT account_id,secret_ref FROM k9_account
                           WHERE state<>'removed' OR removed_at > UTC_TIMESTAMP(3) - INTERVAL 1 DAY""")
            accounts = cur.fetchall()
        # Lease files of an earlier broker process are deleted before any new lease is issued. A file that is not
        # confirmed gone stays a lease without a ticket: its account gets no lease until housekeeping removes it.
        cleared = failed = 0
        for row in accounts:
            if self.delete_lease_file(row['secret_ref']):
                cleared += 1
                continue
            failed += 1
            with self.guard:
                self.leases[row['account_id']] = {'ticket': None, 'ref': row['secret_ref'], 'uid': None,
                                                  'deadline': 0.0, 'failed': True}
        print('k9-broker: start lease files cleared=%d not removed=%d' % (cleared, failed), file=sys.stderr,
              flush=True)
        self.reconciled = False
        try:
            if self.vault.state() == 'ready':
                # Done only with no account skipped (Codex, posudok 24.6 v2); else housekeeping tries again.
                self.reconciled = self.reconcile()['skipped'] == 0
        except wire.Refused:
            pass

    def reconcile(self):
        """MariaDB against OpenBao (posudok r4, point 6), at a start with the vault ready and again whenever the
        vault becomes ready: replaced versions a stop left behind are destroyed; an account whose key the vault does
        not hold as recorded (a restore of either side, a write stopped between them) waits as failed/
        vault_unavailable at once; what a restored vault brought back for a removed account is destroyed;
        unfinished removals and abandoned stores are finished (sweep). The journal gets the counts and, for each
        account the vault refused, its UUID and code (never a value); such an account is not reconciled: it gets no
        work until a later reconcile covers it, and the pass is not done while one is skipped (Codex, posudok 24.6
        v2)."""
        with self.db.transaction() as cur:
            cur.execute("""SELECT account_id FROM k9_account WHERE state IN ('key_saved','ready','failed','removed')
                           ORDER BY account_id""")
            accounts = [row['account_id'] for row in cur.fetchall()]
        counts = {'held': 0, 'destroyed': 0, 'skipped': 0}
        skipped = {}
        for account in accounts:
            try:
                with self.fence(account), self.db.transaction() as cur:
                    cur.execute("""SELECT account_id,state,reason,generation,kv_version,secret_ref FROM k9_account
                                   WHERE account_id=%s FOR UPDATE""", (account,))
                    row = cur.fetchone()
                    if row is None or row['state'] not in ('key_saved', 'ready', 'failed', 'removed'):
                        continue
                    if row['state'] == 'removed':
                        _, versions = self.vault.versions(row['secret_ref'])
                        if versions:
                            live = [n for n, v in versions.items() if not v.get('destroyed')]
                            self.vault.remove(row['secret_ref'])
                            counts['destroyed'] += 1 if live else 0
                        continue
                    if row['kv_version'] > 1:
                        self.vault.prune(row['secret_ref'], row['kv_version'])
                    if self.vault_differs(row):
                        counts['held'] += self.hold(cur, account, row['generation'])
            except wire.Refused as exc:
                counts['skipped'] += 1
                skipped[account] = exc.code
        self.unreconciled = frozenset(skipped)
        for account, code in sorted(skipped.items()):
            print('k9-broker: reconcile skipped account=%s code=%s' % (account, code), file=sys.stderr, flush=True)
        self.sweep()
        print('k9-broker: reconcile held=%(held)d destroyed=%(destroyed)d skipped=%(skipped)d' % counts,
              file=sys.stderr, flush=True)
        return counts

    def sweep(self):
        """Finish removals stopped after their database step and drop stores abandoned for over an hour. The
        candidates are read without a fence; each is read again under its account's fence before the vault is
        touched, because a removal or store still running holds that fence and is finished once it lets it go
        (2000965: a removal that finished while the sweep waited for its fence was repeated in the vault)."""
        with self.db.transaction() as cur:
            cur.execute("""SELECT r.request_id, k.account_id, k.secret_ref FROM k9_request r
                           JOIN k9_account k ON k.account_id=r.account_id
                           WHERE r.action='remove' AND r.phase='pending' AND k.state='removed'""")
            removals = cur.fetchall()
            cur.execute("""SELECT account_id, secret_ref FROM k9_account
                           WHERE state='storing' AND created_at < UTC_TIMESTAMP(3) - INTERVAL 1 HOUR""")
            abandoned = cur.fetchall()
        for row in removals:
            with self.fence(row['account_id']):
                with self.db.transaction() as cur:
                    cur.execute('SELECT phase FROM k9_request WHERE request_id=%s FOR UPDATE', (row['request_id'],))
                    request = cur.fetchone()
                if request is None or request['phase'] != 'pending':
                    continue
                self.vault.remove(row['secret_ref'])
                with self.db.transaction() as cur:
                    self.finish(cur, row['request_id'], {'account_id': row['account_id'], 'state': 'removed'})
        for row in abandoned:
            with self.fence(row['account_id']):
                with self.db.transaction() as cur:
                    cur.execute('SELECT state FROM k9_account WHERE account_id=%s FOR UPDATE', (row['account_id'],))
                    account = cur.fetchone()
                if account is None or account['state'] != 'storing':
                    continue
                self.vault.remove(row['secret_ref'])
                with self.db.transaction() as cur:
                    cur.execute("""UPDATE k9_account SET state='removed',removed_at=UTC_TIMESTAMP(3),
                                   state_changed_at=UTC_TIMESTAMP(3) WHERE account_id=%s AND state='storing'""",
                                (row['account_id'],))

    def housekeeping(self, stop=None):
        retry = 0.0
        sweep_at = time.monotonic() + 60
        while stop is None or not stop.is_set():
            now = time.monotonic()
            if now >= sweep_at:
                sweep_at = now + 60
                try:
                    if self.vault.state() == 'ready':
                        self.sweep()
                except wire.Refused:
                    pass
            with self.guard:
                for ticket in [t for t, e in self.tickets.items() if e['expires'] <= now]:
                    del self.tickets[ticket]
                late = [a for a, e in self.leases.items() if e['deadline'] <= now]
            for account in late:
                self.release(account=account)
            if now >= retry:
                try:
                    ready = self.vault.state() == 'ready'
                    # The first time the vault answers ready after a start with it sealed, an unseal or a vault
                    # restart, MariaDB and OpenBao are reconciled before anything else (posudok r4, point 6).
                    if ready and not self.reconciled:
                        self.reconciled = self.reconcile()['skipped'] == 0
                        if not self.reconciled:
                            retry = now + 30
                except wire.Refused:
                    ready = False
                    retry = now + 30
                if not ready:
                    self.reconciled = False
                    # The renewal is due at once when the vault answers ready again (2000924): an unseal or a vault
                    # restart without a broker restart no longer waits up to RENEW_EVERY for it.
                    self.vault.due()
                else:
                    try:
                        self.vault.renew()
                    except wire.Refused:
                        # The first RENEW_QUICK refusals after the vault answered ready are retried 1 s apart,
                        # later ones after 30 s (incident 4.1, architect 8. 12. 2026); the vault logs each.
                        retry = max(retry, now + (1 if self.vault.refused < RENEW_QUICK else 30))
            time.sleep(1)


def credential(directory):
    """(token, cluster_id) from $CREDENTIALS_DIRECTORY/k9-broker-token, else None. Never echoes the file. The
    cluster_id is required: without it the credential is invalid (exit 78); the broker never takes the identity of
    the first vault that answers (Codex, posudok 24.6 v2)."""
    try:
        doc = json.loads((Path(directory) / wire.CREDENTIAL).read_bytes().decode('ascii'))
        token, cluster = doc['token'], doc['cluster_id']
        if not (isinstance(token, str) and TOKEN_TEXT.fullmatch(token)):
            return None
        wire.identifier(cluster, 'unavailable')
        return token, cluster
    except Exception:
        return None


def main(argv=None):
    parser = argparse.ArgumentParser(prog='k9_broker.py')
    parser.add_argument('--mariadb-socket', default='/run/mysqld/mysqld.sock')
    # K9 alive runs unless this flag is given. The unit never gives it; the K9 integration does, for the scenarios
    # that count every reader token, lease and provider call exactly.
    parser.add_argument('--no-alive', action='store_true')
    # The xAI place is issued only with this flag. The unit does not give it until the fix of conditions N2 and N3
    # of the R7 of unit 0095 v2 (ownership of a binding across generations, release of an issued target that was
    # never bound) is in the release.
    parser.add_argument('--xai-issue', action='store_true')
    args = parser.parse_args(argv)
    directory = os.environ.get('CREDENTIALS_DIRECTORY')
    found = credential(directory) if directory else None
    if found is None:
        print('k9-broker: credential %s is missing or invalid' % wire.CREDENTIAL, file=sys.stderr)
        return 78
    vault = k9_vault.Vault(*found)
    broker = Broker(Database(args.mariadb_socket), vault, xai_issue=args.xai_issue)
    sockets = wire.activated(('console', 'readers'))
    console_uid = wire.uid_of(wire.CONSOLE)
    broker.recover()
    readers = wire.Server(sockets['readers'], broker.reader, lambda uid: uid in broker.workers)
    threading.Thread(target=readers.serve_forever, daemon=True).start()
    threading.Thread(target=broker.housekeeping, daemon=True).start()
    if not args.no_alive:
        threading.Thread(target=broker.alive_loop, daemon=True).start()
    wire.Server(sockets['console'], broker.console, lambda uid: uid == console_uid).serve_forever()
    return 0


if __name__ == '__main__':
    sys.exit(main())
