# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The only registry of wake adapters used by the task book core service.

``ADAPTERS`` maps a ``task_agent_binding.wake_channel`` to a ``task_dispatcher.WakeAdapter``.
It is empty in this release: no application has an official wake route yet, and the service
never invents a delivery path of its own. A wake for a channel without an adapter is reported
as ``error/no_adapter`` and the database decides the retry (``task_outbox_apply``).

A binding without ``wake_channel`` wakes nothing: the agent's manager takes the task from its
own inbox (pull model). A real adapter is registered here, in one shared contract:
``wake(Wake) -> Receipt``, idempotent per ``wake.idempotency_key``, no task content read,
``delivered`` only after the target confirmed, a fixed error code only, and finished well
within the dispatcher's lease of the outbox row (45 s for a 60 s lease).
"""

ADAPTERS = {}
