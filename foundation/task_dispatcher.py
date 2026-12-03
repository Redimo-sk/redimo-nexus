# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Task book outbox dispatcher (annex A.4.3 and A.4.4).

The dispatcher leases due outbox rows (FOR UPDATE SKIP LOCKED, then in_flight with
locked_until), hands each wake to the adapter of its channel and reports one delivery
row per attempt. Backoff, the five-attempt limit, the single repeat after an unknown
outcome and the assigned -> notified change are decided by the database, not here.
A wake carries the task number and the idempotency key only, never task content.
"""
from dataclasses import dataclass

RESULTS = ("delivered", "rejected", "timeout", "unknown", "error")


@dataclass(frozen=True)
class Wake:
    outbox_id: int
    task_id: int
    target_ref: int
    channel: str
    idempotency_key: str
    attempt_no: int


@dataclass(frozen=True)
class Receipt:
    result: str
    receipt_ref: str = None
    error_code: str = None


class WakeTimeout(Exception):
    """The channel did not answer in time; the wake may or may not have arrived."""


class WakeAdapter:
    """Official wake route of one application. Repeating the same key must be harmless."""

    def wake(self, wake):
        raise NotImplementedError


class Dispatcher:
    def __init__(self, core, adapters, batch=20, lock_seconds=60):
        self.core = core
        self.adapters = dict(adapters)
        self.batch = batch
        self.lock_seconds = lock_seconds

    def deliver(self, wake):
        adapter = self.adapters.get(wake.channel)
        if adapter is None:
            return Receipt("error", error_code="no_adapter")
        try:
            receipt = adapter.wake(wake)
        except WakeTimeout:
            return Receipt("timeout", error_code="timeout")
        except Exception:
            # Adapter details can contain account data; keep only a fixed code.
            return Receipt("error", error_code="adapter_error")
        if not isinstance(receipt, Receipt) or receipt.result not in RESULTS:
            return Receipt("unknown", error_code="invalid_receipt")
        return receipt

    def run_once(self):
        reports = []
        for row in self.core.outbox_claim(self.batch, self.lock_seconds):
            wake = Wake(int(row["outbox_id"]), int(row["task_id"]), int(row["target_ref"]), row["channel"],
                        row["idempotency_key"], int(row["attempt_no"]))
            receipt = self.deliver(wake)
            reports.append(self.core.outbox_report(wake.outbox_id, wake.attempt_no, receipt.result,
                                                   receipt.receipt_ref, receipt.error_code))
        return reports

    def sweep(self):
        return self.core.sweep()
