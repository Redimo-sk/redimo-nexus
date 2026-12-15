# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Explicit owner delivery of an independently authorized text export on one node."""
import re
import hashlib
import json
from uuid import UUID
from pathlib import Path

import agent_dispatch
import agent_readiness
import codex_adapter
import grok_account
import manager_bootstrap
import risk_consent
from l0_catalog import unavailable_manager_api
from maria_owner import ai_manager_messages_enabled, require_active_owner, single_codex_effects_available
from owner_setup import SetupConflict


def _result(thread, message, state, *, target=None, **values):
    if target is not None:
        values["connection_id"] = target
    return {"thread": thread, "message": message, "state": state, **values}


def _review(cur, thread, message, target=None, *, grok_pilot=False):
    if target is not None:
        cur.execute("SELECT * FROM owner_manager_pair_candidate WHERE thread=%s AND message=%s AND connection_id=%s FOR UPDATE",
                    (thread, message, target))
    else:
        cur.execute("SELECT * FROM owner_manager_export_candidate WHERE thread=%s AND message=%s FOR UPDATE",
                    (thread, message))
    row = cur.fetchone()
    if not row and target is not None and grok_pilot:
        cur.execute("SELECT * FROM owner_grok_k1_candidate WHERE thread=%s AND message=%s AND connection_id=%s FOR UPDATE",
                    (thread, message, target))
        row = cur.fetchone()
    if not row or unavailable_manager_api(row["provider"], row["mode"], row["method"]):
        return None
    reviewed = dict(row, deadline=row["deadline"].isoformat())
    if target is not None and row["provider"] == "codex" and manager_bootstrap.is_public_brief(reviewed["preview"]):
        cur.execute("SELECT task_id,assignment_id,attempt_no,lease_epoch FROM owner_codex_k1_pilot "
                    "WHERE thread=%s AND message=%s AND connection_id=%s FOR UPDATE", (thread,message,target))
        attempt = cur.fetchone()
        if not attempt:
            raise SetupConflict("codex_pilot_claim_required")
        reviewed.update(attempt)
    if row["provider"] == "grok":
        reviewed["native_envelope"] = grok_account.PILOT_DISCLOSURE
        reviewed["requires_allowance_confirmation"] = True
    if "assignment_id" in reviewed:
        cur.execute("SELECT message_id FROM manager_pair_effect WHERE task_assignment_id=%s", (reviewed["assignment_id"],))
        if cur.fetchone():
            raise SetupConflict("codex_pilot_attempt_consumed" if row["provider"] == "codex" else "grok_pilot_attempt_consumed")
    binding = json.dumps(reviewed, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    # The source fingerprint is only a binding. The browser only needs the reviewed bytes.
    reviewed.pop("source_sha256")
    reviewed.pop("export_sha256")
    return dict(reviewed, digest=hashlib.sha256(binding).hexdigest(), billable=row["mode"] == "api")


def _read(cur, thread, message, target=None, *, grok_pilot=False):
    require_active_owner(cur)
    cur.execute("SELECT id FROM owner_console_messages WHERE thread_id=%s AND id=%s", (thread, message))
    if not cur.fetchone():
        raise SetupConflict("message_unavailable")
    if target is None:
        cur.execute("SELECT reply FROM manager_message_effect WHERE message_id=%s", (message,))
    else:
        cur.execute("SELECT * FROM manager_pair_effect WHERE message_id=%s AND connection_id=%s", (message, target))
    effect = cur.fetchone()
    if effect:
        if target is not None:
            manual = _bridge_prior(cur,thread,message,target)
            if manual:
                return manual
        link = {"assignment_id": effect["task_assignment_id"]} if effect.get("task_assignment_id") else {}
        if effect.get("native_envelope"):
            link["accepted_envelope"] = effect["native_envelope"]
        return (_result(thread, message, "sent", target=target, reply=effect["reply"], **link) if effect["reply"] is not None
                else _result(thread, message, "uncertain", target=target, **link))
    review = _review(cur, thread, message, target, grok_pilot=grok_pilot)
    if review:
        return dict(review, state="needs_approval")
    return _result(thread, message, "saved_local", target=target)


def _bridge_prior(cur, thread, message, target):
    cur.execute("SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='owner_bridge_history'")
    if cur.fetchone() is None:
        return None
    cur.execute("SELECT state,task_id,connection_id,digest,reply FROM owner_bridge_history "
                "WHERE thread=%s AND message=%s AND connection_id=%s AND provider='codex'", (thread,message,target))
    old = cur.fetchone()
    return dict(old, thread=thread, message=message, provider="codex", transport="manual_work_session") if old else None


def _bridge_read(cur, thread, message, target, result):
    if result.get("transport") == "manual_work_session":
        return result
    cur.execute("SELECT 1 FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA=DATABASE() AND ROUTINE_NAME='owner_bridge_offer'")
    if cur.fetchone() is None:
        raise SetupConflict("manual_bridge_unavailable")
    if target is None or result.get("state") != "needs_approval" or result.get("provider") != "codex" or "assignment_id" in result:
        raise SetupConflict("manual_bridge_unavailable")
    cur.execute("CALL owner_bridge_offer(%s,%s,%s)", (thread, message, target))
    offers = cur.fetchall()
    if len(offers) != 1:
        raise SetupConflict("manual_bridge_unavailable")
    route = offers[0]["route_digest"]
    token = hashlib.sha256(("bridge-review-v1:" + result["digest"] + ":" + route).encode("ascii")).hexdigest()
    return dict(result, digest=token, base_decision=result["digest"], route_digest=route, task_id=offers[0]["task_id"],
                transport="manual_work_session")


def _missing_pickup_leases(cur, terms, *, message=None, thread=None, task=None, target=None):
    # Older, already reviewed pickup units lack this optional projection.
    cur.execute("""SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE()
                   AND TABLE_NAME='owner_public_pickup_missing_lease'""")
    if not cur.fetchone():
        return []
    query = "SELECT task_id,connection_id FROM owner_public_pickup_missing_lease WHERE terms=%s "
    if task is None:
        cur.execute(query + "AND thread=%s AND message=%s ORDER BY task_id", (terms,thread,message))
    else:
        cur.execute(query + "AND task_id=%s AND connection_id=%s", (terms,task,target))
    return cur.fetchall()


def _pickup(onboarding, payload):
    if getattr(onboarding, "public_pickup_enabled", False) is not True:
        raise SetupConflict("public_pickup_unavailable")
    approve = payload["action"] == "approve_pickup"
    fields = {"task", "target_connection_id", "action"}
    if approve:
        fields |= {"confirm", "digest"}
    if set(payload) != fields or type(payload["task"]) is not int or not 1 <= payload["task"] < 2**63:
        raise ValueError("invalid_public_pickup")
    cid = payload["target_connection_id"]
    if not isinstance(cid, str) or str(UUID(cid)) != cid:
        raise ValueError("invalid_manager_target")
    _, terms = risk_consent.terms(Path(__file__).with_name("START.md"))
    with onboarding.store.cursor() as cur:
        require_active_owner(cur)
        cur.execute("""SELECT task_id,thread,message,provider,connection_id,project,policy_revision,preview,approval
                       FROM owner_public_pickup_candidate WHERE task_id=%s AND connection_id=%s AND terms=%s""",
                    (payload["task"], cid, terms))
        row = cur.fetchone()
        if not row:
            if _missing_pickup_leases(cur, terms, task=payload["task"], target=cid):
                raise SetupConflict("public_pickup_project_lease_required")
            raise SetupConflict("public_pickup_unavailable")
        if not approve:
            return dict(row, state="needs_pickup_approval")
        if payload["confirm"] is not True or payload["digest"] != row["approval"]:
            raise SetupConflict("preview_changed")
        from pymysql.err import MySQLError
        try:
            cur.execute("CALL owner_approve_public_pickup(%s,%s,%s,%s,1)", (payload["task"], cid, row["approval"], terms))
        except MySQLError as exc:
            if exc.args and exc.args[0] in (1062, 1644):
                raise SetupConflict("public_pickup_unavailable") from None
            raise
        return {"task":payload["task"], "connection_id":cid, "state":"approved_for_pickup"}


def _ceo_text_installed(cur):
    cur.execute("""SELECT 1 FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA=DATABASE()
                   AND ROUTINE_NAME='owner_read_ceo_status'""")
    return bool(cur.fetchone())


def _ceo_pickup(onboarding, payload):
    approve = payload["action"] == "approve_ceo_pickup"
    fields = {"task", "target_connection_id", "action"}
    if approve:
        fields |= {"confirm", "digest"}
    tid, cid = payload.get("task"), payload.get("target_connection_id")
    if set(payload) != fields or type(tid) is not int or not 1 <= tid < 2**63:
        raise ValueError("invalid_ceo_pickup")
    if not isinstance(cid, str) or str(UUID(cid)) != cid:
        raise ValueError("invalid_manager_target")
    _, terms = risk_consent.terms(Path(__file__).with_name("START.md"))
    with onboarding.store.cursor() as cur:
        require_active_owner(cur)
        if not _ceo_text_installed(cur):
            raise SetupConflict("ceo_pickup_unavailable")
        cur.execute("CALL owner_read_ceo_offer(%s,%s,%s)",
                    (tid, cid, terms))
        row = cur.fetchone()
        if not row:
            raise SetupConflict("ceo_pickup_unavailable")
        if not approve:
            return dict(row, provider="claude", state="needs_ceo_approval")
        if payload["confirm"] is not True or payload["digest"] != row["approval"]:
            raise SetupConflict("preview_changed")
        from pymysql.err import MySQLError
        try:
            cur.execute("CALL owner_approve_ceo_text(%s,%s,%s,%s)", (tid,cid,row["approval"],terms))
        except MySQLError as err:
            if err.args and err.args[0] == 1644:
                raise SetupConflict("ceo_pickup_unavailable") from None
            raise
        return {"task_id":tid,"thread":row["thread"],"message":row["message"],"connection_id":cid,
                "project":row["project"],"policy_revision":row["policy_revision"],"provider":"claude","state":"ceo_approved"}


def _codex_receipts(cur, thread, message, target=None):
    cur.execute("""SELECT 1 FROM information_schema.TABLES
                   WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='owner_pair_dispatch_status'""")
    if not cur.fetchone():
        return []
    query = """SELECT s.assignment_id,s.connection_id,s.state,e.reply FROM owner_pair_dispatch_status s
               JOIN manager_pair_effect e ON e.message_id=s.message AND e.connection_id=s.connection_id
               WHERE s.thread=%s AND s.message=%s AND BINARY s.state IN ('uncertain','sent')"""
    if target is None:
        cur.execute(query + " ORDER BY s.connection_id", (thread, message))
    else:
        cur.execute(query + " AND s.connection_id=%s", (thread, message, target))
    return cur.fetchall()


def _grok_receipts(cur, thread, message, target=None):
    """Look up already committed effects independently of the optional activation unit."""
    cur.execute("""SELECT 1 FROM information_schema.TABLES
                   WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='owner_grok_k1_receipt'""")
    if not cur.fetchone():
        return []
    query = """SELECT s.task_id,s.assignment_id,s.connection_id,s.state,e.reply FROM owner_grok_k1_receipt s
               JOIN manager_pair_effect e ON e.message_id=s.message AND e.connection_id=s.connection_id
               WHERE s.thread=%s AND s.message=%s"""
    if target is None:
        cur.execute(query + " ORDER BY s.connection_id", (thread, message))
    else:
        cur.execute(query + " AND s.connection_id=%s", (thread, message, target))
    return cur.fetchall()


# 2001373 part 2 (contract 2001341 v3, point 5.5): a chat selection through K9 (the user's API key) keeps its state
# and answer on its own row (k9_chat_target, unit 0097 of K9) and is read only through owner_k9_chat_history, scoped
# like owner_bridge_history through owner_console_messages. Before that unit the view is absent and nothing is
# listed. Only the known selection states are shown; a reply only with answered and a code only with denied, failed
# and unknown (the console picks its catalogue sentence by the code and never shows an unknown code raw).
K9_CHAT_STATES = frozenset({"reserved", "denied", "calling", "answered", "failed", "unknown", "discarded_after_revoke"})
K9_CHAT_CODED = frozenset({"denied", "failed", "unknown"})


def _k9_chat_history(cur, thread, message, addressed):
    cur.execute("SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() "
                "AND TABLE_NAME='owner_k9_chat_history'")
    columns = {row["COLUMN_NAME"] for row in cur.fetchall()}
    if not {"thread", "message", "provider", "connection_id", "state", "reply"} <= columns:
        return []
    code = "code" if "code" in columns else "NULL AS code"
    cur.execute(f"SELECT provider,connection_id,state,{code},reply FROM owner_k9_chat_history "
                "WHERE thread=%s AND message=%s ORDER BY connection_id", (thread, message))
    rows = []
    for row in cur.fetchall():
        state = row["state"]
        if row["provider"] not in addressed or state not in K9_CHAT_STATES:
            continue
        entry = {"provider": row["provider"], "connection_id": row["connection_id"], "state": state,
                 "transport": "k9_api"}
        if (state in K9_CHAT_CODED and isinstance(row["code"], str)
                and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", row["code"])):
            entry["code"] = row["code"]
        if state == "answered" and isinstance(row["reply"], str) and row["reply"].strip():
            entry["reply"] = row["reply"]
        rows.append(entry)
    return rows


def _delivery_receipts(addressed, targets):
    """Report durable evidence separately from actions available on the current connection."""
    states = {"bridge_queued": "approved", "bridge_received": "received", "uncertain": "uncertain", "ceo_issued": "issued", "picked_up": "collected",
              "ceo_picked_up": "received", "sent": "answered", "answered": "answered"}
    deliveries = {provider: [] for provider in sorted(addressed)}
    for row in targets:
        provider, state = row["provider"], states.get(row["state"])
        if provider not in deliveries or state is None:
            continue
        reply = row.get("reply")
        if state == "answered" and not (isinstance(reply, str) and reply.strip()):
            # Answered only with a documented, non-empty reply of this addressee, also for older records;
            # otherwise the last documented step stays (a sent effect without a reply is uncertain and is
            # never sent again).
            state = "uncertain" if row["state"] == "sent" else "received"
        receipt = {key: row[key] for key in ("connection_id", "task_id", "assignment_id", "reply")
                   if row.get(key) is not None}
        deliveries[provider].append(dict(receipt, state=state))
    return deliveries


def _single_codex_installed(cur):
    cur.execute("""SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE()
                   AND TABLE_NAME='owner_codex_single_candidate'""")
    return cur.fetchone() is not None


def _team_targets(onboarding, payload):
    """List actions for the addressed message without reading previews or starting any app."""
    if set(payload) != {"action", "thread", "message"} or any(
        type(payload[k]) is not int or not 1 <= payload[k] < 2**63 for k in ("thread", "message")
    ):
        raise ValueError("invalid_manager_message")
    thread, message = payload["thread"], payload["message"]
    ordinary = getattr(onboarding, "ordinary_codex_pair_enabled", False) is True
    targets = []
    single_effects = []
    blocked = []
    with onboarding.store.cursor() as cur:
        require_active_owner(cur)
        cur.execute("SELECT id FROM owner_console_messages WHERE thread_id=%s AND id=%s", (thread, message))
        if not cur.fetchone():
            raise SetupConflict("message_unavailable")
        cur.execute("SELECT provider_key FROM owner_console_message_recipients WHERE message_id=%s", (message,))
        addressed = {entry["provider_key"] for entry in cur.fetchall()}
        if not addressed:
            cur.execute("SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() "
                        "AND TABLE_NAME='owner_console_bot_receipts'")
            if cur.fetchone():
                cur.execute("""SELECT provider,agent_id,connection_id,display_name,state,reply
                               FROM owner_console_bot_receipts WHERE thread_id=%s AND message_id=%s ORDER BY agent_id""",
                            (thread,message))
                bot_receipts = {}
                for row in cur.fetchall():
                    provider = row["provider"]
                    bot_receipts.setdefault(provider,[]).append(row)
                if bot_receipts:
                    return {"thread":thread,"message":message,"targets":[],"delivery_receipts":bot_receipts}
        if addressed == {"codex"} and single_codex_effects_available(cur):
            # The single-recipient sender records the approved message and effect, but no
            # connection ID. Never attribute old replies to the currently selected account.
            cur.execute("SELECT reply FROM manager_message_effect WHERE message_id=%s", (message,))
            effect = cur.fetchone()
            if effect:
                state = "sent" if effect["reply"] is not None else "uncertain"
                single_effects.append(dict(effect, provider="codex", state=state))
        if len(addressed) > 1 or (addressed == {"codex"} and not single_effects and _single_codex_installed(cur)):
            if "codex" in addressed and getattr(onboarding, "pair_export_enabled", False) is True:
                # The pair sender currently supports only Codex. Its receipt survives expiry
                # of a preview and prevents offering a second send after a lost response.
                cur.execute("""SELECT s.connection_id,s.state,s.assignment_id,e.reply FROM owner_pair_dispatch_status s
                               LEFT JOIN manager_pair_effect e ON s.state='sent' AND e.message_id=s.message AND e.connection_id=s.connection_id
                               WHERE s.thread=%s AND s.message=%s ORDER BY s.connection_id""", (thread, message))
                for row in cur.fetchall():
                    if (getattr(onboarding, "public_team_brief_only", False) and
                            row["state"] == "review" and row["assignment_id"] is None and not ordinary):
                        continue
                    if row["assignment_id"] is None:
                        del row["assignment_id"]
                    targets.append(dict(row, provider="codex"))
            elif "codex" in addressed:
                targets.extend(dict(row, provider="codex") for row in _codex_receipts(cur, thread, message))
            if "grok" in addressed:
                targets.extend(dict(row, provider="grok") for row in _grok_receipts(cur, thread, message))
            if "grok" in addressed and getattr(onboarding, "grok_pilot_enabled", False) is True:
                _, terms = risk_consent.terms(Path(__file__).with_name("START.md"))
                cur.execute("""SELECT task_id,assignment_id,connection_id,state FROM owner_grok_k1_status
                               WHERE thread=%s AND message=%s AND consent_digest=%s ORDER BY connection_id""",
                            (thread, message, terms))
                for row in cur.fetchall():
                    gate = agent_readiness.manager_gate(cur, thread, "grok", "subscription", "grok_device",
                                                        row["connection_id"])
                    if gate and gate["dispatchable"] and gate["quota"] == "positive":
                        targets.append(dict(row, provider="grok"))
        if "claude" in addressed:
            receipts = []
            if getattr(onboarding, "public_pickup_enabled", False) is True:
                _, terms = risk_consent.terms(Path(__file__).with_name("START.md"))
                cur.execute("""SELECT task_id,connection_id,state FROM owner_public_pickup_status
                               WHERE thread=%s AND message=%s AND (state='picked_up' OR terms=%s)
                               ORDER BY task_id""", (thread, message, terms))
                receipts = list(cur.fetchall())
                blocked = [dict(row, provider="claude", reason="public_pickup_project_lease_required")
                           for row in _missing_pickup_leases(cur, terms, thread=thread, message=message)]
            else:
                cur.execute("""SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE()
                               AND TABLE_NAME='owner_public_pickup_status'""")
                if cur.fetchone():
                    cur.execute("""SELECT task_id,connection_id,state FROM owner_public_pickup_status
                                   WHERE thread=%s AND message=%s AND state='picked_up' ORDER BY task_id""",
                                (thread, message))
                    receipts = list(cur.fetchall())
            # Earlier installations have no optional reply view. Completed replies remain
            # readable to their owner when the pilot is disabled or its generation changes.
            cur.execute("""SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE()
                           AND TABLE_NAME='owner_public_pickup_reply'""")
            if cur.fetchone():
                cur.execute("""SELECT task_id,connection_id,reply FROM owner_public_pickup_reply
                               WHERE thread=%s AND message=%s ORDER BY task_id""", (thread, message))
                replies = {row["task_id"]: dict(row, state="answered") for row in cur.fetchall()}
                receipts = [row for row in receipts if row["task_id"] not in replies]
                receipts.extend(replies.values())
            if _ceo_text_installed(cur):
                _, terms = risk_consent.terms(Path(__file__).with_name("START.md"))
                cur.execute("CALL owner_read_ceo_status(%s,%s,%s)", (thread,message,terms))
                receipts.extend({k:v for k,v in row.items() if k != "reply" or v is not None} for row in cur.fetchall())
            cur.execute("SELECT 1 FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA=DATABASE() AND ROUTINE_NAME='owner_p4_chat_history'")
            if cur.fetchone():
                cur.execute("CALL owner_p4_chat_history(%s,%s)",(thread,message))
                receipts.extend({k:v for k,v in row.items() if k != "reply" or v is not None} for row in cur.fetchall())
            targets.extend(dict(row, provider="claude") for row in receipts)
        cur.execute("SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='owner_bridge_history'")
        if cur.fetchone():
            cur.execute("SELECT provider,connection_id,task_id,state,reply FROM owner_bridge_history "
                        "WHERE thread=%s AND message=%s ORDER BY task_id", (thread,message))
            manual = [dict(row, transport="registered_grok" if row["provider"] == "grok" else "manual_work_session")
                      for row in cur.fetchall() if row["provider"] in addressed]
            delivered = {(row["provider"],row["connection_id"]) for row in manual}
            targets = [row for row in targets if (row["provider"],row.get("connection_id")) not in delivered] + manual
        k9 = _k9_chat_history(cur, thread, message, addressed)
        if k9:
            delivered = {(row["provider"],row["connection_id"]) for row in k9}
            targets = [row for row in targets if (row["provider"],row.get("connection_id")) not in delivered] + k9
    # Preserve the old shape for pending/uncertain rows. Only a completed effect has an answer.
    for row in targets:
        if row.get("reply") is None:
            row.pop("reply", None)
    result = {"thread": thread, "message": message, "targets": targets,
              "delivery_receipts": _delivery_receipts(addressed, targets + single_effects)}
    if blocked:
        result["blocked"] = blocked
    return result


# 2001373 (architect 12. 12., R6b): a Codex chatgpt_device holder is reached only through its work session (the
# holder bridge, transport manual_work_session). The direct branch would run codex_adapter.plan() in the shared
# console profile ROOT (another account, or uncertain once the effect is written), so it is refused at preview and
# again at send before any manager_pair_effect or manager_message_effect row: also without an addressee (target
# None) and for messages with assignment_id, which the bridge does not carry. Codex API, Codex chatgpt (the
# console's own login) and Grok are unchanged. The bound route for those messages belongs to part 2 (R6g).
CODEX_BRIDGE_ONLY = ("codex", "subscription", "chatgpt_device")


def _work_session_refusal(cur, thread):
    """Which refusal is true for this conversation (Konzola 13. 12.): the holder binds the work session only in the
    canonical manager thread (owner_canonical_project_thread, exposed as owner_console_coordination_threads), so in
    any other conversation "send again once the session is connected" would be false. Decided by the canonical
    thread's id, not its name; if no canonical thread is known (older schema, none installed) the general reason
    stays."""
    try:
        cur.execute("SELECT thread_id FROM owner_console_coordination_threads")
        canonical = {int(row["thread_id"]) for row in cur.fetchall()}
    except Exception:
        return "codex_work_session_required"
    return "codex_work_session_other_thread" if canonical and thread not in canonical else "codex_work_session_required"


def _require_work_session(result, bridge, cur=None, thread=None):
    if bridge and result.get("transport") == "manual_work_session":
        return
    if (result.get("state") == "needs_approval"
            and (result.get("provider"), result.get("mode"), result.get("method")) == CODEX_BRIDGE_ONLY):
        raise SetupConflict(_work_session_refusal(cur, thread) if cur is not None else "codex_work_session_required")


def handle(onboarding, payload):
    if not isinstance(payload, dict):
        raise ValueError("invalid_manager_message")
    action = payload.get("action")
    bridge = action in ("preview_bridge","approve_bridge")
    if bridge:
        if not payload.get("target_connection_id"):
            raise ValueError("invalid_manager_target")
        action = "preview" if action == "preview_bridge" else "send"
    if action == "team_targets":
        return _team_targets(onboarding, payload)
    # The administrator's switch: while it is off, no stored text is previewed for or handed to an AI manager.
    if not ai_manager_messages_enabled():
        raise SetupConflict("ai_messages_disabled")
    if action in ("preview_ceo_pickup", "approve_ceo_pickup"):
        return _ceo_pickup(onboarding, payload)
    if action in ("preview_pickup", "approve_pickup"):
        return _pickup(onboarding, payload)
    fields = {"thread", "message", "action"}
    target = payload.get("target_connection_id")
    grok_pilot = target is not None and getattr(onboarding, "grok_pilot_enabled", False) is True
    codex_pilot = target is not None and getattr(onboarding, "pair_export_enabled", False) is True
    if "target_connection_id" in payload:
        fields.add("target_connection_id")
        if not isinstance(target, str) or str(UUID(target)) != target:
            raise ValueError("invalid_manager_target")
        if not (codex_pilot or grok_pilot) and not (action == "preview" and hasattr(onboarding, "store")):
            raise SetupConflict("manager_pair_export_unavailable")
    if action == "send" and "accepted_envelope" in payload:
        fields.add("accepted_envelope")
        if not grok_pilot or payload["accepted_envelope"] != grok_account.PILOT_ENVELOPE:
            raise SetupConflict("grok_pilot_approval_changed")
    if action == "send" and "assignment_id" in payload:
        fields.add("assignment_id")
        if type(payload["assignment_id"]) is not int or not 1 <= payload["assignment_id"] < 2**63:
            raise ValueError("invalid_codex_pilot_assignment")
    if action == "send":
        fields |= {"confirm", "digest", "connection_id", "accept_charges"}
    if (action not in ("preview", "send") or set(payload) != fields
            or any(type(payload[k]) is not int or not 1 <= payload[k] < 2**63 for k in ("thread", "message"))):
        raise ValueError("invalid_manager_message")
    thread, message = payload["thread"], payload["message"]
    store = onboarding.store
    with store.cursor() as cur:
        if action == "preview" and target is not None and not codex_pilot:
            require_active_owner(cur)
            if _codex_receipts(cur, thread, message, target):
                return _read(cur, thread, message, target)
        if action == "preview" and target is not None and not grok_pilot:
            require_active_owner(cur)
            if _grok_receipts(cur, thread, message, target):
                return _read(cur, thread, message, target)
            if not codex_pilot:
                raise SetupConflict("manager_pair_export_unavailable")
        result = _read(cur, thread, message, target, grok_pilot=grok_pilot)
        if bridge:
            result = _bridge_read(cur,thread,message,target,result)
            if result["state"] != "needs_approval":
                if action == "send" and (payload.get("confirm") is not True or payload.get("digest") != result["digest"]
                                         or payload.get("connection_id") != target):
                    raise SetupConflict("manager_export_review_changed")
                return result
    if result.get("transport") == "manual_work_session" and result["state"] != "needs_approval":
        return result
    if target is not None and result["state"] != "saved_local":
        grok = result.get("provider") == "grok" or "accepted_envelope" in result
        if not (grok_pilot if grok else codex_pilot):
            raise SetupConflict("manager_pair_export_unavailable")
    if (target is not None and getattr(onboarding, "public_team_brief_only", False)
            and result["state"] == "needs_approval" and result.get("provider") == "codex"
            and not manager_bootstrap.is_public_brief(result["preview"])
            and getattr(onboarding, "ordinary_codex_pair_enabled", False) is not True):
        raise SetupConflict("public_team_brief_required")
    try:
        _require_work_session(result, bridge)
    except SetupConflict as refusal:
        # Only the wording of the refusal is decided here; a store that fails to open keeps the general reason
        # (R7 kolo 1: an error of the cursor must never replace the refusal).
        try:
            with store.cursor() as cur:
                _require_work_session(result, bridge, cur, thread)
        except SetupConflict:
            raise
        except Exception:
            raise refusal from None
        raise refusal
    if action == "preview":
        return {k:v for k,v in result.items() if k not in ("base_decision","route_digest")} if bridge else result
    if result["state"] in ("sent", "uncertain"):
        if payload.get("accepted_envelope") != result.get("accepted_envelope"):
            raise SetupConflict("grok_pilot_approval_changed")
        if payload.get("assignment_id") != result.get("assignment_id"):
            raise SetupConflict("grok_pilot_assignment_changed" if result.get("accepted_envelope") else "codex_pilot_assignment_changed")
        return result

    def check(review):
        if review.get("provider") == "grok":
            if payload.get("accepted_envelope") != grok_account.PILOT_ENVELOPE or payload["accept_charges"] is not True:
                raise SetupConflict("grok_pilot_approval_changed")
        elif "accepted_envelope" in payload:
            raise SetupConflict("grok_pilot_approval_changed")
        if payload.get("assignment_id") != review.get("assignment_id"):
            raise SetupConflict("grok_pilot_assignment_changed" if review.get("provider") == "grok" else "codex_pilot_assignment_changed")
        if (review["state"] != "needs_approval" or payload["confirm"] is not True
                or type(payload["accept_charges"]) is not bool
                or (review["billable"] and not payload["accept_charges"])
                or (payload["digest"], payload["connection_id"]) != (review["digest"], review["connection_id"])):
            raise SetupConflict("manager_export_review_changed")

    check(result)
    provider, mode, method, cid = (result[k] for k in ("provider", "mode", "method", "connection_id"))
    if provider != "codex" and not (provider == "grok" and grok_pilot):
        raise SetupConflict("manager_export_unavailable")
    with store.provider_lock(provider):
        # manager_gate's operational roster is scoped to the main conversation. The
        # exact personal thread and project membership are independently required.
        with store.cursor() as cur:
            cur.execute("SELECT id FROM owner_console_threads WHERE thread_key='first'")
            main = cur.fetchone()["id"]
        onboarding.dispatch.require(main, provider, mode, method, onboarding.ready, expected=cid)
        with store.cursor() as cur:
            result = _read(cur, thread, message, target, grok_pilot=grok_pilot)
            if bridge:
                result = _bridge_read(cur,thread,message,target,result)
                if result["state"] != "needs_approval":
                    if result["digest"] != payload["digest"]:
                        raise SetupConflict("manager_export_review_changed")
                    return result
            if result.get("transport") == "manual_work_session" and result["state"] != "needs_approval":
                return result
            if result["state"] in ("sent", "uncertain"):
                if payload.get("accepted_envelope") != result.get("accepted_envelope"):
                    raise SetupConflict("grok_pilot_approval_changed")
                if payload.get("assignment_id") != result.get("assignment_id"):
                    raise SetupConflict("grok_pilot_assignment_changed" if result.get("accepted_envelope") else "codex_pilot_assignment_changed")
                return result
            check(result)
            # Re-read under the lock: the selection may have changed since the first read.
            _require_work_session(result, bridge, cur, thread)
            if target is not None and provider == "codex" and getattr(onboarding, "public_team_brief_only", False):
                if not ai_manager_messages_enabled():
                    raise SetupConflict("ai_messages_disabled")
                if not manager_bootstrap.is_public_brief(result["preview"]):
                    if (mode, method) != ("subscription", "chatgpt_device"):
                        raise SetupConflict("unsupported_mode")
                    cur.execute("SELECT enabled FROM reviewed_codex_pair_setting WHERE singleton=1 LOCK IN SHARE MODE")
                    setting = cur.fetchone()
                    if not setting or not setting["enabled"]:
                        raise SetupConflict("public_team_brief_required")
            manager_bootstrap.require_current(cur, result.get("manager_thread", thread), provider, mode, method, cid)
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
            if target is not None:
                if thread != main:
                    if (provider != "codex" or result.get("recipients") != "codex" or
                            not _single_codex_installed(cur)):
                        raise SetupConflict("manager_pair_export_unavailable")
                    cur.execute("""SELECT message FROM owner_codex_single_candidate
                                   WHERE thread=%s AND message=%s AND connection_id=%s FOR UPDATE""",
                                (thread, message, cid))
                    if not cur.fetchone():
                        raise SetupConflict("manager_pair_export_unavailable")
                from pymysql.err import MySQLError
                try:
                    if provider == "grok":
                        cur.execute("INSERT INTO manager_pair_effect(message_id,connection_id,approval,task_assignment_id,native_envelope) "
                                    "VALUES(%s,%s,%s,%s,%s)", (message, target, result["digest"], result["assignment_id"], grok_account.PILOT_ENVELOPE))
                    elif "assignment_id" in result:
                        cur.execute("INSERT INTO manager_pair_effect(message_id,connection_id,approval,task_assignment_id) "
                                    "VALUES(%s,%s,%s,%s)", (message, target, result["digest"], result["assignment_id"]))
                    else:
                        cur.execute("INSERT INTO manager_pair_effect(message_id,connection_id,approval) VALUES(%s,%s,%s)",
                                    (message, target, result["digest"]))
                    if bridge:
                        cur.execute("CALL owner_bridge_commit(%s,%s,%s,%s,%s,%s)",
                                    (thread,message,cid,result["route_digest"],result["base_decision"],result["digest"]))
                        return _result(thread,message,"bridge_queued",target=cid,task_id=result["task_id"],
                                       provider=provider,transport="manual_work_session",digest=result["digest"])
                except MySQLError as exc:
                    if exc.args and exc.args[0] == 1644 and exc.args[1] == "manual_bridge_changed":
                        raise SetupConflict("manual_bridge_unavailable") from None
                    if exc.args and exc.args[0] == 1062:
                        raise SetupConflict("manager_pair_effect_exists") from None
                    if exc.args[:2] == (1644, "grok_pilot_approval_changed"):
                        raise SetupConflict("grok_pilot_approval_changed") from None
                    if exc.args[:2] == (1644, "codex_pilot_assignment_changed"):
                        raise SetupConflict("codex_pilot_assignment_changed") from None
                    raise
            else:
                cur.execute("INSERT INTO manager_message_effect(message_id,approval) VALUES(%s,%s)", (message, result["digest"]))
        link = {"assignment_id": result["assignment_id"]} if "assignment_id" in result else {}
        if provider == "grok":
            link["accepted_envelope"] = grok_account.PILOT_ENVELOPE
        # The unique decision has now committed. Disconnect, failure, kill or loss
        # of the commit acknowledgement can never give another sender permission.
        try:
            if provider == "grok":
                answer = grok_account.execute_public_pilot(result["preview"], mode, method)
            elif target is not None and manager_bootstrap.is_public_brief(result["preview"]):
                answer = codex_adapter.execute_public_pilot(result["preview"], mode, method)
            else:
                answer = codex_adapter.plan(result["preview"], mode, single_attempt=True)
            if not isinstance(answer, str) or not 1 <= len(answer.strip()) <= 12000:
                raise ValueError("invalid_provider_response")
            with store.cursor() as cur:
                if target is not None:
                    cur.execute("UPDATE manager_pair_effect SET reply=%s WHERE message_id=%s AND connection_id=%s AND approval=%s AND reply IS NULL",
                                (answer, message, target, result["digest"]))
                else:
                    cur.execute("UPDATE manager_message_effect SET reply=%s WHERE message_id=%s AND approval=%s AND reply IS NULL",
                                (answer, message, result["digest"]))
                if cur.rowcount != 1:
                    raise RuntimeError("effect_state_changed")
        except Exception:
            return _result(thread, message, "uncertain", target=target, **link)
        return _result(thread, message, "sent", target=target, reply=answer, **link)
