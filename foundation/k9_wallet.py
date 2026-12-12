# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 (2001318): the two server-side hooks of owner_overview.private_vault_snapshot for the DeepSeek wallet.

nexus.py builds them for one request of /owner-limits or /owner-limits/scope (hooks()) from the paired owner's UID,
the owner principal of the session (AUDIT_ACTOR) and the request's own owner check. Nothing comes from the browser.

authorize_deepseek(key, binding) reads the current state on every call: the request's owner, the owner's current
selection (owner_limit_cards._bindings: thread, seat, agent, connection, generation, mode and method must equal the
key) and the K9 broker's wallet_check (active binding, ready account, its credential generation and the owner's one
valid, exclusive grant for this operation and connection). Only an exact True allows one balance read; any fault is
False. An API key, a successful probe, api_allowed or a single visible account is never a grant.

grant_revision() returns a non-secret revision of this owner's grants: the broker's wallet_revision mixed with the
owner. It contacts no provider. An inactive owner raises InactiveOwner. When the broker does not answer, it returns
the revision of the unavailable authority, which never equals a revision of valid grants: a page rendered with a
grant is never confirmed while K9 is down, and the limits page stays usable without the wallet instead of a 403 for
the whole route.
"""
from hashlib import sha256
import json
import re

import k9_protocol as wire

REVISION = re.compile(r'[0-9a-f]{64}')
SELECTED = ('deepseek', 'api', 'deepseek_vault_api')


def hooks(store, uid, actor, owner, *, socket_path=None, timeout=10):
    """(authorize_deepseek, grant_revision) for one request. owner() is the request's own check that the paired
    owner is still uid (nexus.py: self.owner_uid() == uid); actor is the owner principal of the session."""
    import deepseek_limits
    import owner_limit_cards as cards
    from maria_owner import InactiveOwner

    path = socket_path or wire.RUN / 'console.sock'

    def ask(message):
        return wire.rpc(path, message, timeout=timeout, expect_uid=wire.uid_of(wire.BROKER))

    def present():
        return type(uid) is int and uid > 0 and isinstance(actor, str) and bool(actor) and owner() is True

    def authorize_deepseek(key, binding):
        try:
            if (type(key) is not cards.Selection or type(binding) is not deepseek_limits.Binding
                    or key.uid != uid or (key.provider, key.mode, key.method) != SELECTED
                    or type(key.generation) is not int or key.generation <= 0
                    or (binding.connection_id, binding.generation, binding.method)
                    != (key.connection, key.generation, key.method) or not present()):
                return False
            with store.cursor(read_committed=True) as cur:  # the newest committed selection, like the cards
                thread, active = cards._bindings(cur, uid)
            if key.thread != thread or key not in active:
                return False
            answer = ask({'action': 'wallet_check', 'connection_id': key.connection, 'generation': key.generation,
                          'owner': actor})
            return answer == {'allowed': True} and present()
        except Exception:
            return False

    def grant_revision():
        if not present():
            raise InactiveOwner()
        try:
            answer = ask({'action': 'wallet_revision', 'owner': actor})
        except Exception:
            answer = None
        if (type(answer) is dict and set(answer) == {'revision'} and type(answer['revision']) is str
                and REVISION.fullmatch(answer['revision'])):
            state = ['k9', answer['revision']]
        else:
            state = ['k9-unavailable']
        return sha256(json.dumps([uid, actor, state]).encode()).hexdigest()

    return authorize_deepseek, grant_revision
