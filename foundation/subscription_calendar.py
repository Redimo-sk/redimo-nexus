# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Owner calendar over the installation's subscription, seat and payment register."""
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
import re
import uuid

from design_catalog import unique_keys
from maria_owner import DatabaseUnavailable, InactiveOwner, RequestConflict, require_active_owner


def snapshot(cur):
    require_active_owner(cur)
    cur.execute("SELECT provider_key,display_name FROM owner_calendar_providers ORDER BY display_name")
    providers=list(cur.fetchall())
    cur.execute("SELECT subscription_id,agent_key,display_name FROM owner_calendar_agents ORDER BY display_name")
    agents=defaultdict(list)
    for row in cur.fetchall():
        agents[row['subscription_id']].append({'key':row['agent_key'],'name':row['display_name']})
    cur.execute("SELECT * FROM owner_calendar_charges")
    charges={}
    for row in cur.fetchall():
        charges[row['subscription_id']]=dict(date=row['occurred_at'].date().isoformat(),
            amount=str(row['amount']) if row['amount'] is not None else None,currency=row['currency'],
            confirmed=row['verified_at'] is not None and row['evidence_source'] in ('bank_statement','invoice','receipt','provider_portal'))
    cur.execute("SELECT * FROM owner_calendar_subscriptions ORDER BY COALESCE(renews_at,period_end) IS NULL,COALESCE(renews_at,period_end),id")
    today=datetime.now(timezone.utc).date()
    # Same next-date basis and charge evidence predicate as core/nexus_core.py.
    until=today+timedelta(days=30)
    amounts=defaultdict(Decimal)
    plans=[]
    for row in cur.fetchall():
        due=row['renews_at'] or row['period_end']
        upcoming=due is not None and today<=due<=until
        if upcoming and row['price_amount'] is not None and row['currency']:
            amounts[row['currency']]+=row['price_amount']
        plans.append(dict(id=row['id'],plan=row['plan_name'],provider=row['provider_key'],
            provider_name=row['provider'],price=str(row['price_amount']) if row['price_amount'] is not None else None,
            currency=row['currency'],cadence=row['cadence'],due=due.isoformat() if due else None,
            basis='renewal' if row['renews_at'] else 'period_end' if due else None,upcoming=upcoming,
            revision=row['revision'],agents=agents[row['id']],last_charge=charges.get(row['id']),
            manual=row['manual_event'] is not None,source=row['source'],
            plan_verified=bool(row['source'] and row['manual_event'] is None and row['status_checked_at']
                               and row['evidence_level'] in ('provider_live','document'))))
    return dict(plans=plans,providers=providers,totals={k:str(v) for k,v in sorted(amounts.items())},
                today=today.isoformat(),until=until.isoformat())


def save(cur,data):
    if (not isinstance(data,dict) or set(data)!={'id','revision','request_id','provider','plan','price','currency','due','cadence','confirmed'}
        or data['confirmed'] is not True):
        raise ValueError()
    sid,prior=data['id'],data['revision']
    if sid is None:
        if prior is not None:raise ValueError()
    elif type(sid) is not int or not 1<=sid<2**53 or not isinstance(prior,str) or not re.fullmatch('[a-f0-9]{64}',prior):
        raise ValueError()
    for field in ('request_id','provider','plan','price','currency','due','cadence'):
        if not isinstance(data[field],str):raise ValueError()
    plan=data['plan']
    if (not 1<=len(plan)<=120 or plan!=plan.strip() or not plan.isprintable()
        or not re.fullmatch('[a-z0-9][a-z0-9_-]{0,79}',data['provider'])
        or str(uuid.UUID(data['request_id']))!=data['request_id']
        or not re.fullmatch(r'(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,2})?',data['price'])
        or not re.fullmatch('[A-Z]{3}',data['currency'])
        or data['cadence'] not in ('monthly','annual','irregular')):
        raise ValueError()
    day=date.fromisoformat(data['due'])
    if day.isoformat()!=data['due'] or day.year<1000:raise ValueError()
    cur.execute("CALL owner_save_schedule(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (data['request_id'],sid,prior,data['provider'],plan,Decimal(data['price']),data['currency'],day,data['cadence']))
    return dict(cur.fetchone())


def handle(handler,store,write):
    try:
        if write:
            n=handler.headers.get_all('Content-Length',[])
            if ('Transfer-Encoding' in handler.headers or len(n)!=1 or not n[0].isdecimal() or not 0<int(n[0])<=4096
                or handler.headers.get_content_type()!='application/json'):
                raise ValueError()
            data=json.loads(handler.rfile.read(int(n[0])).decode('utf-8'),object_pairs_hook=unique_keys)
        with store.cursor() as cur:
            result=save(cur,data) if write else snapshot(cur)
    except InactiveOwner:return handler.respond(403,b'{}')
    except RequestConflict:return handler.respond(409,b'{"error":"calendar_conflict"}')
    except (ValueError,TypeError,RecursionError):return handler.respond(400,b'{"error":"invalid_schedule"}')
    except DatabaseUnavailable:return handler.respond(503,b'{"error":"calendar_unavailable"}')
    return handler.respond(200,json.dumps(result).encode())
