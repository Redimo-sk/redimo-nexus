# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""DB-first worker observations. Gate immediately before an already authorized dispatch.

snapshot/gate expect an owner-role PyMySQL DictCursor. report expects a *separate*
unix_socket-authenticated reporter cursor; its caller commits the entire report or rolls it
back. Configure the reporter and one immutable connection UUID as administrator. On an
account, application, access-method, or policy change mint a new UUID and select it for
the agent. Never reuse an earlier selected UUID. No credential belongs in this module.

A worker administrator registers a new readiness_connection using this agent_id, seat_id,
app_id, access_mode, access_method, a dedicated local unix_socket login, expected windows
and a newly generated non-secret UUID. Select that UUID in readiness_selected for the
same agent. Grant only nexus_readiness_reporter to the collector account (never the
owner/console role or direct table writes). Run as that account, for example:

    python3 agent_readiness.py --import-report < observation.json

Report fields: connection_id, measured_at (UTC, YYYY-MM-DDTHH:MM:SS.fffZ), authenticated
(boolean), availability (ready/busy/offline), evidence (official_app/official_api),
windows (list of kind, used_pct and/or remaining, resets_at, source device_app or
provider_portal, optional absent/error), last_ack_at and last_reply_at (optional UTC).
Submit the whole current set of measured windows, even when some are exhausted.
A zero/unknown window never authorizes positive availability. unpublished_verified is
an explicitly approved nonnumeric API policy plus a fresh successful provider response,
not a measured remaining balance or a guarantee of success. Recheck under the dispatch
transport's reservation immediately before sending. None of these probes reserves a seat.
"""
from datetime import datetime
import uuid

FRESH_SECONDS = 120
WINDOW_KINDS = {"five_hour", "weekly", "monthly", "daily", "credits"}


def _time(value):
    return value.isoformat(timespec="milliseconds")+"Z" if value is not None else None


def _age(now, value):
    return (now-value).total_seconds() if value is not None else None


def _fresh(age, limit):
    return age is not None and 0 <= age <= limit


def _decision(row, records, expected, *, own_request_id=None):
    now = row["now_utc"]
    cid = row["connection_id"]
    limit = row["fresh_seconds"] or FRESH_SECONDS
    measured = row["measured_at"]
    age = _age(now, measured)
    required = row["required_windows"] or set()
    if isinstance(required,str):
        required = set(filter(None,required.split(",")))
    windows = []
    reasons = []
    if not cid or not row["identity_ok"]:
        reasons.append("identity_unverified")
    if expected is not None and expected != cid:
        reasons.append("connection_changed")
    if measured is None:
        reasons.append("not_measured")
    elif not _fresh(age,limit) or not _fresh(_age(now,row["received_at"]),limit):
        reasons.append("stale")
    if not row["authenticated"]:
        reasons.append("authentication_unknown")
    availability = row["availability"]
    if row["busy_count"] and not (row["busy_count"] == 1 and own_request_id
                                  and own_request_id == row.get("busy_request_id")):
        availability = "busy"
    if availability != "ready":
        reasons.append(availability or "availability_unknown")
    by_kind = {record["window_kind"]:record for record in records}
    for kind in sorted(set(required) | set(by_kind)):
        w = by_kind.get(kind)
        source_time = (w.get("native_at") or w["measured_at"]) if w else None
        wa = _age(now,source_time)
        status = "unknown"
        if w and w["bound_evidence"]:
            if not _fresh(wa,limit) or w["measured_at"] != measured or (w["resets_at"] and w["resets_at"]<=now):
                status="stale"
            elif w.get("native_at") and w["error_code"] == "native_over_quota":
                status="exhausted"
            elif not w["error_code"]:
                if w["window_absent"]:
                    contradicts = w["remaining_amount"] is not None or w["used_pct"] is not None
                    status="unknown" if kind in required or contradicts else "not_applicable"
                elif ((w["remaining_amount"] is not None and w["remaining_amount"]<=0)
                      or (w["used_pct"] is not None and w["used_pct"]>=100)):
                    status="exhausted"
                elif w["remaining_amount"] is not None or w["used_pct"] is not None:
                    status="positive"
        windows.append(dict(kind=kind,state=status,age_seconds=wa,source=w["source"] if w else None,
                            measured_at=_time(source_time),resets_at=_time(w["resets_at"]) if w else None,
                            used_pct=str(w["used_pct"]) if w and w["used_pct"] is not None else None,
                            remaining=str(w["remaining_amount"]) if w and w["remaining_amount"] is not None else None))
    blockers={w["state"] for w in windows if w["state"] in {"exhausted","stale","unknown"}}
    api_allowed = row.get("api_allowed") == 1
    if blockers:
        quota=next(s for s in ("exhausted","stale","unknown") if s in blockers)
    elif any(w["state"]=="positive" for w in windows):
        quota="positive"
    elif (row["quota_policy"]=="official_api_unpublished" and row["access_mode"]=="api" and api_allowed
          and row["authenticated"] and row["evidence"]=="official_api" and _fresh(age,limit)
          and _fresh(_age(now,row["last_reply_at"]),limit)
          and row["bound_at"] <= row["last_reply_at"] <= measured):
        quota="unpublished_verified"
    else:
        quota="unknown"
    if quota not in ("positive","unpublished_verified"):
        reasons.append("quota_"+quota)
    elif row["access_mode"]=="api" and not api_allowed:
        # A measured balance is not permission to dispatch an API worker.
        reasons.append("api_not_allowed")
    return dict(agent=row["agent_key"],name=row["display_name"],seat=row["seat_key"],seat_id=row["seat_id"],local_manager=bool(row["local_manager"]),device=row["device"],provider=row["provider_key"],
                connection_id=cid,access_method=row["access_method"],access_mode=row["access_mode"],quota=quota,
                state=reasons[0] if reasons else "ready",dispatchable=not reasons,reasons=reasons,windows=windows,
                worker_recent=any(stamp and row["bound_at"] and row["bound_at"]<=stamp<=measured and _fresh(_age(now,stamp),limit)
                                  for stamp in (row["last_reply_at"],row["last_ack_at"])) if measured else False,
                authenticated=bool(row["authenticated"]),availability=availability,source=row["evidence"],
                measured_at=_time(measured),age_seconds=age,last_ack_at=_time(row["last_ack_at"]),last_reply_at=_time(row["last_reply_at"]))


def snapshot(cur, thread_id, agent_key, *, connection_id=None, own_request_id=None):
    cur.execute("SELECT s.*,UTC_TIMESTAMP(3) AS now_utc FROM owner_readiness_scope s "
                "WHERE thread_id=%s AND BINARY agent_key=BINARY %s",(thread_id,agent_key))
    row=cur.fetchone()
    if not row:
        return None
    cur.execute("SELECT * FROM owner_readiness_windows WHERE thread_id=%s AND BINARY agent_key=BINARY %s "
                "AND connection_id=%s",(thread_id,agent_key,row["connection_id"]))
    return _decision(row,cur.fetchall(),connection_id,own_request_id=own_request_id)


def gate(cur, thread_id, agent_key, connection_id, *, own_request_id=None):
    if not isinstance(connection_id,str) or not connection_id:
        return None
    return snapshot(cur,thread_id,agent_key,connection_id=connection_id,own_request_id=own_request_id)


def report(cur, connection_id, measured_at, *, authenticated, availability, evidence, windows,
           last_ack_at=None, last_reply_at=None):
    """Submit observations as a scoped reporter in a caller-owned transaction."""
    return _report(cur,(),connection_id,measured_at,authenticated,availability,evidence,windows,last_ack_at,last_reply_at)


def bind_selected_managers(cur):
    cur.execute("CALL readiness_bind_selected_managers()")


def transition(cur,provider,mode,method,cid):
    """Use a fresh trusted runtime UUID, or None to revoke only. Never accept it from a form."""
    cur.execute("CALL readiness_personal_transition(%s,%s,%s,%s)",(provider,mode,method,cid))
    row=cur.fetchone()
    return bool(row and row["bound"])


def change_selection(cur,provider,mode,method,expected,cid):
    """R6a.3: transition only while the selection is still `expected` (None = nothing selected).
    The check and the write run in one transaction under owner_setup_lock; None means it moved, nothing changed."""
    cur.execute("CALL readiness_selection_change(%s,%s,%s,%s,%s)",(provider,mode,method,expected,cid))
    row=cur.fetchone()
    if not row or row.get("conflict"):
        return None
    return bool(row["bound"])


BRIDGE_BIND={'grok':'owner_grok_bridge_bind','codex':'owner_codex_bridge_bind'}


def bridge_bind(cur,cid,provider='grok'):
    """R2-P132: bind exactly the selected device connection of the provider (grok_device, codex chatgpt_device)
    to the bridge holder (owner_grok_bridge_bind, owner_codex_bridge_bind; one fixed name per provider).
    The procedure opens and commits its own transaction under owner_setup_lock; call it as the console account
    (reporter = USER()) in its own cursor after the selection is committed. Returns 'bound', 'conflict',
    'holder_missing' or 'thread_missing'; any other error is the driver's (1305: older schema)."""
    cur.execute(f"CALL {BRIDGE_BIND[provider]}(%s)",(cid,))
    row=cur.fetchone()
    while cur.nextset():
        pass
    return row["result"] if row else None


def report_local(cur,provider,mode,method,cid,measured_at,*,authenticated,availability,evidence,windows,
                 last_ack_at=None,last_reply_at=None):
    """Caller confirms a native result for this captured runtime generation. No HTTP self-report."""
    return _report(cur,(provider,mode,method),cid,measured_at,authenticated,availability,evidence,windows,last_ack_at,last_reply_at)


def _report(cur,local,connection_id,measured_at,authenticated,availability,evidence,windows,last_ack_at,last_reply_at):
    if str(uuid.UUID(connection_id))!=connection_id or type(authenticated) is not bool:
        raise ValueError("invalid connection or authentication result")
    if not isinstance(measured_at,datetime) or measured_at.tzinfo is not None:
        raise ValueError("provide a naive UTC observation timestamp")
    if not isinstance(windows,list) or len(windows)>len(WINDOW_KINDS):
        raise ValueError("invalid limit windows")
    seen=set()
    for w in windows:
        if local == ("meta","subscription","meta_device") and set(w) == {"kind","used_pct","resets_at","source","native_at"}:
            if w["kind"] not in {"five_hour","weekly"}-seen or w["source"] != "device_app":
                raise ValueError("invalid native Meta window")
            seen.add(w["kind"])
            cur.execute("CALL readiness_meta_window(%s,%s,%s,%s,%s,%s)",
                        (connection_id,measured_at,w["native_at"],w["kind"],w["used_pct"],w["resets_at"]))
            continue
        if w["kind"] not in WINDOW_KINDS-seen or set(w)-{"kind","used_pct","remaining","resets_at","source","absent","error"}:
            raise ValueError("invalid limit window")
        seen.add(w["kind"])
        if local == ("grok","subscription","grok_device"):
            if set(w) != {"kind","used_pct","resets_at","source"} or w["kind"] != "credits" or w["source"] != "device_app":
                raise ValueError("invalid native Grok window")
            cur.execute("CALL readiness_grok_window(%s,%s,%s,%s)",
                        (connection_id,measured_at,w["used_pct"],w["resets_at"]))
            continue
        proc="readiness_local_window" if local else "readiness_put_window"
        cur.execute("CALL "+proc+"("+",".join(["%s"]*(len(local)+9))+")",
                    (*local,connection_id,measured_at,w["kind"],w.get("used_pct"),w.get("remaining"),w.get("resets_at"),
                     w["source"],int(w.get("absent",False)),w.get("error")))
    proc="readiness_local_report" if local else "readiness_put_report"
    cur.execute("CALL "+proc+"("+",".join(["%s"]*(len(local)+7))+")",
                (*local,connection_id,measured_at,int(authenticated),availability,evidence,last_ack_at,last_reply_at))

def roster(cur, thread_id=None):
    if thread_id is None:
        cur.execute("SELECT id FROM owner_console_threads WHERE thread_key='first'")
        first=cur.fetchone()
        thread_id=first["id"] if first else None
    cur.execute("SELECT s.*,UTC_TIMESTAMP(3) AS now_utc FROM owner_readiness_scope s WHERE thread_id=%s ORDER BY agent_key",(thread_id,))
    agents=cur.fetchall()
    cur.execute("SELECT * FROM owner_readiness_windows WHERE thread_id=%s ORDER BY agent_key,window_kind",(thread_id,))
    windows={}
    for w in cur.fetchall():
        windows.setdefault((w["agent_key"],w["connection_id"]),[]).append(w)
    cur.execute("SELECT provider_key,agent_key,local_manager FROM owner_readiness_managers WHERE thread_id=%s ORDER BY provider_key",(thread_id,))
    slots=[dict(provider=r["provider_key"],agent=r["agent_key"],identity_bound=bool(r["agent_key"]),local_manager=bool(r["local_manager"])) for r in cur.fetchall()]
    return dict(agents=[_decision(a,windows.get((a["agent_key"],a["connection_id"]),[]),None) for a in agents],manager_slots=slots)


def roster_l0(cur,thread_id):
    """Read an explicitly delegated thread as the manager's own local DB login.

    The dedicated nexus_readiness_reader role cannot read underlying owner views,
    report readiness, dispatch, or see another account's connection generation.
    """
    cur.execute("SELECT thread_id FROM l0_readiness_threads WHERE thread_id=%s",(thread_id,))
    if cur.fetchone() is None:
        return None
    cur.execute("SELECT a.*,UTC_TIMESTAMP(3) AS now_utc FROM l0_readiness_agents a WHERE thread_id=%s ORDER BY agent_key",(thread_id,))
    agents=cur.fetchall()
    cur.execute("SELECT * FROM l0_readiness_windows WHERE thread_id=%s ORDER BY agent_key,window_kind",(thread_id,))
    windows={}
    for w in cur.fetchall():
        windows.setdefault(w["agent_key"],[]).append(w)
    result=[]
    for row in agents:
        # The evaluator only needs the binding's presence here. Never expose a generation.
        status=_decision(dict(row,connection_id=True if row["bound"] else None,seat_id=None),
                         windows.get(row["agent_key"],[]),None)
        for key in ("connection_id","seat_id","dispatchable"):
            status.pop(key)
        # Free-form labels can embed a personal mailbox, including quoted or UTF-8 addresses.
        # Keep the separate routing key intact; a delegated reader does not need the label.
        if "@" in status["name"]:
            status["name"] = status["provider"]
        if status["device"] and "@" in status["device"]:
            status["device"] = None
        result.append(status)
    return {"agents":result}


def route_gate(cur,thread_id,agent_key,provider,mode,method,generation,*,own_request_id=None):
    """Check one already authorized ecosystem route. Its identity comes from the task grant."""
    status=gate(cur,thread_id,agent_key,generation,own_request_id=own_request_id)
    if not status or (status["provider"],status["access_mode"],status["access_method"])!=(provider,mode,method):
        return None
    return status


def select_ecosystem_route(cur,thread_id,authorized_routes,*,own_request_id=None):
    """Find a ready route in the recorded task preference order. Never broaden recipients.

    Each tuple comes from an immutable task authorization: agent, provider, mode, method
    and connection generation. Selection is advisory until rechecked under its lease.
    No provider application in the installed text-only planner offers delegated execution.
    """
    for route in authorized_routes:
        status=route_gate(cur,thread_id,*route,own_request_id=own_request_id)
        if status and status["dispatchable"]:
            return status
    return None


def manager_gate(cur,thread_id,provider_key,mode,access_method,connection_id,*,own_request_id=None,ready_only=False):
    cur.execute("SELECT agent_key FROM owner_readiness_managers WHERE thread_id=%s AND BINARY provider_key=BINARY %s",(thread_id,provider_key))
    manager=cur.fetchone()
    if not manager or not manager["agent_key"]:
        return None
    route=(manager["agent_key"],provider_key,mode,access_method,connection_id)
    if ready_only:
        return select_ecosystem_route(cur,thread_id,[route],own_request_id=own_request_id)
    return route_gate(cur,thread_id,*route,own_request_id=own_request_id)


def _recover_l0():
    """Run as the separately granted L0 Unix account, optionally polling one thread."""
    import argparse
    import os
    import pwd
    import time
    import pymysql
    parser=argparse.ArgumentParser(description="Maintain expired shadow leases for one authorized thread.")
    parser.add_argument("--recover-thread",type=int,required=True)
    parser.add_argument("--watch",action="store_true",help="Check once per 30 seconds until stopped.")
    parser.add_argument("--socket",default="/run/mysqld/mysqld.sock")
    args=parser.parse_args()
    if args.recover_thread<1 or os.getuid()==0:
        raise ValueError("use the manager's own login and a valid thread")
    while True:
        with pymysql.connect(unix_socket=args.socket,user=pwd.getpwuid(os.getuid()).pw_name,database="nexus",
                             autocommit=True,connect_timeout=3,read_timeout=8,write_timeout=5) as conn:
            with conn.cursor() as cur:
                cur.execute("SET ROLE nexus_m3_recovery")
                cur.execute("SET SESSION innodb_lock_wait_timeout=3")
                try:
                    cur.execute("CALL m3_recover_peer(%s)",(args.recover_thread,))
                    print(cur.fetchone()[0],flush=True)
                except pymysql.MySQLError as err:
                    if not args.watch or err.args not in ((1644,"recovery_not_ready"),(1205,"Lock wait timeout exceeded; try restarting transaction")):
                        raise
        if not args.watch:
            break
        time.sleep(30)


def _view_l0():
    """Example: python3 agent_readiness.py --view-thread 1 (manager's own Unix account).

    Administrator creates that login IDENTIFIED VIA unix_socket, grants only
    nexus_readiness_reader and adds readiness_l0_grant(login_name,viewer_agent_id,thread_id).
    Remove the row to revoke. For rotation replace the login grant in one transaction
    and revoke the obsolete DB role/account via its usual lifecycle.
    """
    import argparse
    import json
    import os
    import pwd
    import pymysql
    parser=argparse.ArgumentParser(description="Read authorized thread readiness as its assigned manager.")
    parser.add_argument("--view-thread",type=int,required=True)
    parser.add_argument("--socket",default="/run/mysqld/mysqld.sock")
    args=parser.parse_args()
    if args.view_thread<1 or os.getuid()==0:
        raise ValueError("use the manager's own login and a valid thread")
    with pymysql.connect(unix_socket=args.socket,user=pwd.getpwuid(os.getuid()).pw_name,database="nexus",
                         charset="utf8mb4",cursorclass=pymysql.cursors.DictCursor) as conn:
        with conn.cursor() as cur:
            cur.execute("SET ROLE nexus_readiness_reader")
            result=roster_l0(cur,args.view_thread)
            if result is None:
                raise ValueError("thread unavailable")
            print(json.dumps(result,ensure_ascii=False))


def _import():
    # The administrator first creates the named unix_socket DB login for the real local
    # collector account, grants nexus_readiness_reporter and makes it the default role.
    # Run as that account: python3 agent_readiness.py --import-report < observation.json
    import argparse
    import json
    import os
    import pwd
    import sys
    import pymysql
    parser=argparse.ArgumentParser(description="Import one readiness report from standard input as its assigned local reporter.")
    parser.add_argument("--import-report",action="store_true",required=True)
    parser.add_argument("--socket",default="/run/mysqld/mysqld.sock")
    args=parser.parse_args()
    raw=sys.stdin.buffer.read(16385)
    if len(raw)>16384 or os.getuid()==0:
        raise ValueError("use a scoped local reporter and bounded JSON")
    data=json.loads(raw)
    if not isinstance(data,dict):
        raise ValueError("invalid report")
    for k in ("measured_at","last_ack_at","last_reply_at"):
        if data.get(k):
            data[k]=datetime.strptime(data[k],"%Y-%m-%dT%H:%M:%S.%fZ")
    for w in data["windows"]:
        if w.get("resets_at"):
            w["resets_at"]=datetime.strptime(w["resets_at"],"%Y-%m-%dT%H:%M:%S.%fZ")
    with pymysql.connect(unix_socket=args.socket,user=pwd.getpwuid(os.getuid()).pw_name,database="nexus",charset="utf8mb4") as conn:
        with conn.cursor() as cur:
            cur.execute("SET ROLE nexus_readiness_reporter")
            report(cur,**data)
        conn.commit()


if __name__=="__main__":
    try:
        import sys
        if "--recover-thread" in sys.argv:
            _recover_l0()
        elif "--view-thread" in sys.argv:
            _view_l0()
        else:
            _import()
    except Exception:
        raise SystemExit("Readiness operation rejected; check the scoped account, grant and input.") from None
