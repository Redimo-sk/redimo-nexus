# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Explicit owner delivery of an independently authorized text export on one node."""
import hashlib
import json
from pathlib import Path

import agent_dispatch
import agent_readiness
import codex_adapter
import manager_bootstrap
import risk_consent
from l0_catalog import retired_api
from maria_owner import require_active_owner
from owner_setup import SetupConflict


def _result(thread, message, state, **values):
    return {"thread": thread, "message": message, "state": state, **values}


def _review(cur, thread, message):
    cur.execute("SELECT * FROM owner_manager_export_candidate WHERE thread=%s AND message=%s FOR UPDATE",
                (thread, message))
    row = cur.fetchone()
    if not row or retired_api(row["provider"], row["mode"], row["method"]):
        return None
    reviewed = dict(row, deadline=row["deadline"].isoformat())
    binding = json.dumps(reviewed, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    # The source fingerprint is only a binding. The browser only needs the reviewed bytes.
    reviewed.pop("source_sha256")
    reviewed.pop("export_sha256")
    return dict(reviewed, digest=hashlib.sha256(binding).hexdigest(), billable=row["mode"] == "api")


def _read(cur, thread, message):
    require_active_owner(cur)
    cur.execute("SELECT id FROM owner_console_messages WHERE thread_id=%s AND id=%s", (thread, message))
    if not cur.fetchone():
        raise SetupConflict("message_unavailable")
    cur.execute("SELECT reply FROM manager_message_effect WHERE message_id=%s", (message,))
    effect = cur.fetchone()
    if effect:
        return (_result(thread, message, "sent", reply=effect["reply"]) if effect["reply"] is not None
                else _result(thread, message, "uncertain"))
    review = _review(cur, thread, message)
    if review:
        return dict(review, state="needs_approval")
    return _result(thread, message, "saved_local")


def handle(onboarding, payload):
    if not isinstance(payload, dict):
        raise ValueError("invalid_manager_message")
    action = payload.get("action")
    fields = {"thread", "message", "action"}
    if action == "send":
        fields |= {"confirm", "digest", "connection_id", "accept_charges"}
    if (action not in ("preview", "send") or set(payload) != fields
            or any(type(payload[k]) is not int or not 1 <= payload[k] < 2**63 for k in ("thread", "message"))):
        raise ValueError("invalid_manager_message")
    thread, message = payload["thread"], payload["message"]
    store = onboarding.store
    with store.cursor() as cur:
        result = _read(cur, thread, message)
    if action == "preview" or result["state"] in ("sent", "uncertain"):
        return result

    def check(review):
        if (review["state"] != "needs_approval" or payload["confirm"] is not True
                or type(payload["accept_charges"]) is not bool
                or (review["billable"] and not payload["accept_charges"])
                or (payload["digest"], payload["connection_id"]) != (review["digest"], review["connection_id"])):
            raise SetupConflict("manager_export_review_changed")

    check(result)
    provider, mode, method, cid = (result[k] for k in ("provider", "mode", "method", "connection_id"))
    with store.provider_lock(provider):
        # manager_gate's operational roster is scoped to the main conversation. The
        # exact personal thread and project membership are independently required.
        with store.cursor() as cur:
            cur.execute("SELECT id FROM owner_console_threads WHERE thread_key='first'")
            main = cur.fetchone()["id"]
        onboarding.dispatch.require(main, provider, mode, method, onboarding.ready, expected=cid)
        with store.cursor() as cur:
            result = _read(cur, thread, message)
            if result["state"] in ("sent", "uncertain"):
                return result
            check(result)
            manager_bootstrap.require_current(cur, thread, provider, mode, method, cid)
            _, terms = risk_consent.terms(Path(__file__).with_name("START.md"))
            cur.execute("SELECT seq FROM risk_console_latest WHERE accepted=1 AND digest=%s FOR UPDATE", (terms,))
            if not cur.fetchone():
                raise SetupConflict("owner_consent_required")
            if agent_dispatch.first_plan_cluster(cur, provider, mode, method) is not None:
                raise SetupConflict("cluster_dispatch_unavailable")
            cur.execute("SELECT @@GLOBAL.innodb_flush_log_at_trx_commit AS durable")
            if cur.fetchone()["durable"] != 1:
                raise SetupConflict("durable_claim_required")
            gate = agent_readiness.manager_gate(cur, main, provider, mode, method, cid)
            if not gate or not gate["dispatchable"]:
                raise SetupConflict("agent_readiness_required")
            cur.execute("INSERT INTO manager_message_effect(message_id,approval) VALUES(%s,%s)", (message, result["digest"]))
        # The unique decision has now committed. Disconnect, failure, kill or loss
        # of the commit acknowledgement can never give another sender permission.
        try:
            answer = codex_adapter.plan(result["preview"], mode, single_attempt=True)
            if not isinstance(answer, str) or not 1 <= len(answer.strip()) <= 12000:
                raise ValueError("invalid_provider_response")
            with store.cursor() as cur:
                cur.execute("UPDATE manager_message_effect SET reply=%s WHERE message_id=%s AND approval=%s AND reply IS NULL",
                            (answer, message, result["digest"]))
                if cur.rowcount != 1:
                    raise RuntimeError("effect_state_changed")
        except Exception:
            return _result(thread, message, "uncertain")
        return _result(thread, message, "sent", reply=answer)
