# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""In-process owner native login handles. No identity lookup by provider, display name or ordinal."""
from threading import RLock
from provider_application import UUID
import meta_api_native
import meta_subscription

DEVICE = ('subscription','meta_device')
DIRECT = ('api','meta_api')
VAULT = ('api','meta_vault_api')


class Sessions:
    def __init__(self):
        self._lock = RLock()
        self._handles = {}
        self._wizard = None

    def get(self, cid, route, *, create=False):
        if not isinstance(cid,str) or not UUID.fullmatch(cid) or route not in (DEVICE,DIRECT):
            raise meta_api_native.ProviderError('meta_connection_unavailable')
        with self._lock:
            item = self._handles.get(cid)
            if item is None and create:
                session = meta_subscription.SubscriptionSession() if route == DEVICE else meta_api_native.ApiSession()
                item = self._handles[cid] = (route,session)
            if item is None or item[0] != route:
                raise meta_api_native.ProviderError('meta_connection_unavailable')
            return item[1]

    def acquire(self, cid, route):
        with self._lock:
            created = cid not in self._handles
            return self.get(cid, route, create=True), created

    def wizard(self, route):
        with self._lock:
            if self._wizard is None or self._wizard[1] != route:
                return None
            return self.get(*self._wizard)

    def select_wizard(self, cid, route):
        with self._lock:
            session = self.get(cid, route, create=True)
            self._wizard = (cid, route)
            return session

    def remove(self, cid, route, *, expected=None, keep_wizard=False):
        with self._lock:
            item = self._handles.get(cid)
            if (item is None or (expected is not None and item[1] is not expected)
                    or (keep_wizard and self._wizard == (cid, route))):
                return
            if item[0] != route:
                raise meta_api_native.ProviderError('meta_connection_unavailable')
            self._handles.pop(cid)
            if self._wizard == (cid, route):
                self._wizard = None
        item[1].disconnect()


sessions = Sessions()
