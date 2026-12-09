# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Deliver owner messages of one connection to its native provider application.

The bridge is bridge_link.BridgeStdio (addressed_message_bridge.py over MCP stdio, one work
session) or bridge_link.MemoryBridge in tests. Both carry .session and .connection and offer
read(after_id) -> (message | None, after_id), ack(message_id) and reply(message_id, text).

One step = read one message -> ack -> run the application -> reply -> store the cursor. Steps of
one connection run under the profile lock of ProviderApplication, so two workers never run the
application twice for the same message. The cursor and a pending answer live in
<owner state>/provider-bridge/<connection id>/state.json (0600, directories 0700).
"""
from pathlib import Path
from threading import Event

import bridge_link
from provider_application import ProviderApplication, ProviderFailure, ProviderOutcomeUnknown, private_directory


class ProviderLink:
    @staticmethod
    def for_selection(provider_key, bridge, selection, owner_state, store):
        """Called by the authenticated owner dispatcher with its already registered K7 transport."""
        from provider_bridge_catalog import PROVIDERS
        descriptor = PROVIDERS.get(provider_key)
        if descriptor is None or descriptor.addressed_link is None:
            raise ValueError("addressed_provider_unavailable")
        return descriptor.addressed_link(bridge, selection, owner_state, store)

    def __init__(self, bridge, application: ProviderApplication, *, provider_session_id: str | None = None,
                 log=None):
        if bridge.connection != application.connection.id:
            raise ValueError("provider_bridge_connection_mismatch")
        self.bridge = bridge
        self.application = application
        self.provider_session_id = provider_session_id
        self.log = log
        self._link = None

    def _run(self, text: str) -> str:
        try:
            return self.application.reply(text, self.provider_session_id)
        except ProviderOutcomeUnknown as failure:
            raise bridge_link.ProviderOutcomeUnknown(str(failure)) from None
        except ProviderFailure as failure:
            raise bridge_link.ProviderFailure(str(failure)) from None

    def _state(self) -> Path:
        state = private_directory(self.application.owner_state / "provider-bridge")
        return private_directory(state / self.application.connection.id)

    def run_once(self, limit: int = 100) -> int:
        """Settle up to `limit` offers, including failures and uncertain effects without an answer.
        A saved answer can be retried at the bridge without calling the provider again."""
        settled = 0
        with self.application.locked_profile():
            if self._link is None:
                store = bridge_link.CursorStore(str(self._state()), self.bridge.session)
                self._link = bridge_link.Link(self.bridge, store, self._run, self.log)
            while settled < limit:
                if self._link.step() == "idle":
                    break
                settled += 1
        return settled

    def run(self, stop: Event, *, poll_interval: float = 2, max_wait: float = 30) -> None:
        wait = poll_interval
        while not stop.is_set():
            try:
                done = self.run_once()
            except bridge_link.BridgeError as err:
                if self.log:
                    self.log("bridge_error", code=err.code)
                if err.code in ("bridge_channel", "bridge_peer_missing"):
                    raise                      # the launcher starts a new approved session
                done = 0
            if done:
                wait = poll_interval
            else:
                stop.wait(wait)
                wait = min(max_wait, wait * 2)
