# SPDX-License-Identifier: AGPL-3.0-only
"""Read only the host vault adapter's public leases. No secret values enter Nexus."""
import json
import os
from pathlib import Path
import re
import stat
import time
import uuid

# Provisioned by the installation owner's independently operated vault adapter.
ROOT = Path('/run/redimo-nexus-claude-vault')
POLICY = Path('/etc/redimo-nexus/claude-accounts.d')

class Unavailable(RuntimeError):
    pass

def uuid_key(value):
    try:
        if type(value) is str and str(uuid.UUID(value)) == value:
            return value
    except ValueError:
        pass
    raise Unavailable('invalid_connection')

def trusted_dir(path):
    for p in (*reversed(path.parents), path):
        s = p.lstat()
        if s.st_uid != 0 or s.st_mode & 0o022 or not stat.S_ISDIR(s.st_mode):
            raise Unavailable('vault_authority_unavailable')

def _document(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        s = os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or s.st_uid or s.st_nlink!=1 or s.st_mode & 0o022 or not 1<=s.st_size<=4096:
            raise Unavailable('untrusted_lease')
        return json.loads(os.read(fd, 4097))
    finally:
        os.close(fd)

def roster(uid):
    """Persistent enablement: an offline vault never makes a configured holder use a legacy login."""
    try:
        trusted_dir(POLICY)
        rows=_document(POLICY/(str(uid)+'.json'))
    except FileNotFoundError:
        return None
    except (OSError,ValueError) as e:
        raise Unavailable('invalid_roster') from e
    if not isinstance(rows,dict) or not 1<=len(rows)<=16:
        raise Unavailable('invalid_roster')
    pins=set()
    for cid,entry in rows.items():
        uuid_key(cid)
        if not isinstance(entry,dict) or set(entry)!={'label','account_pin'}:
            raise Unavailable('invalid_roster')
        label,pin=entry['label'],entry['account_pin']
        if not isinstance(label,str) or not 0<len(label)<=60 or not label.isprintable():
            raise Unavailable('invalid_roster')
        if pin is not None:
            if not isinstance(pin,str) or not re.fullmatch('[a-f0-9]{64}',pin) or pin in pins:
                raise Unavailable('invalid_roster')
            pins.add(pin)
    return rows

def lease(cid, uid=None, *, stored=False):
    """Match a fresh, root-attested vault leaf to an actual private tmpfs mount."""
    cid=uuid_key(cid)
    uid=os.getuid() if uid is None else uid
    if type(uid) is not int or uid<=0:
        raise Unavailable('holder_required')
    directory=ROOT/str(uid)/cid
    try:
        trusted_dir(directory)
        rows=roster(uid)
        if rows is None or cid not in rows: raise Unavailable('unknown_connection')
        doc=_document(directory/'lease.json')
        key='claude/subscription/'+cid
        if not isinstance(doc,dict) or doc.get('label')!=rows[cid]['label'] or doc.get('account_pin')!=rows[cid]['account_pin'] or set(doc)!={'v','connection','uid','label','vault_ref','vault_version','mount_id','expires','account_pin'}:
            raise Unavailable('invalid_lease')
        if (type(doc['v']) is not int or doc['v']!=1 or type(doc['uid']) is not int or doc['uid']!=uid or doc['connection']!=cid
            or doc['vault_ref']!=key or type(doc['vault_version']) is not int or doc['vault_version']<0
            or type(doc['expires']) is not int or not 0 < doc['expires']-time.time() <=300
            or type(doc['mount_id']) is not int or doc['mount_id']<=0
            or not isinstance(doc['label'],str) or not 0<len(doc['label'])<=60 or not doc['label'].isprintable()
            or (doc['vault_version']==0 and doc['account_pin'] is not None)
            or (doc['vault_version']>0 and (not isinstance(doc['account_pin'],str) or not re.fullmatch('[a-f0-9]{64}',doc['account_pin'])))):
            raise Unavailable('invalid_lease')
        if stored and doc['vault_version']==0:
            raise Unavailable('vault_enrollment_required')
        path=directory/'config'
        s=path.lstat()
        if not stat.S_ISDIR(s.st_mode) or s.st_uid!=uid or stat.S_IMODE(s.st_mode)!=0o700:
            raise Unavailable('vault_mount_unavailable')
        # Refuse the containing tmpfs and an unmounted directory. Match the top mount actually opened.
        fd=os.open(path,os.O_PATH|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            fields=Path('/proc/self/fdinfo/'+str(fd)).read_text().splitlines()
            mid=int(next(l.split()[1] for l in fields if l.startswith('mnt_id:')))
        finally:
            os.close(fd)
        lines=Path('/proc/self/mountinfo').read_text().splitlines()
        if mid!=doc['mount_id'] or not any(l.split(' - ',1)[0].split()[0]==str(mid)
            and l.split(' - ',1)[0].split()[4]==str(path) and l.split(' - ',1)[1].split()[0]=='tmpfs' for l in lines):
            raise Unavailable('vault_mount_unavailable')
        return doc
    except (OSError,ValueError,TypeError,StopIteration,KeyError,IndexError) as e:
        raise Unavailable('vault_unavailable') from e

def choose(manage=False):
    """Only show this user's enrolled destinations. Explicit choice, even for one account."""
    rows=roster(os.getuid())
    if rows is None:
        return None
    keys=sorted(rows)
    for i,cid in enumerate(keys,1):
        try:
            label=lease(cid)['label']
        except Unavailable:
            label=rows[cid]['label']+' (nedostupné)'
        print(f'{i}. {label} [{cid}]')
    if not keys:
        raise Unavailable('no_enrolled_connections')
    try:
        prompt='Zadaj číslo účtu. Enter zruší výber.'
        if manage: prompt+=' Môžeš tiež zadať „odpojiť 1“ alebo „obnoviť 1“ pre zvolený účet.'
        raw=input(prompt+' ').strip()
        operation='sign-in'
        if manage and raw.startswith(('odpojiť ','obnoviť ')):
            verb,raw=raw.split(' ',1)
            operation='disconnect' if verb=='odpojiť' else 'reconnect'
        if not re.fullmatch(r'[1-9][0-9]{0,5}',raw) or not 1<=int(raw)<=len(keys):
            raise Unavailable('no_connection_selected')
        cid=keys[int(raw)-1]
        if operation!='disconnect': lease(cid)
        return (cid,operation) if manage else cid
    except (EOFError,KeyboardInterrupt) as e:
        raise Unavailable('no_connection_selected') from e


# Anthropic's native statusLine publishes these optional account-wide windows after
# ordinary usage. The caller supplies owner-authenticated local metadata, never a secret.
def usage_windows(native, now):
    if type(native) is not dict: return {}
    out={}
    for key in ('five_hour','seven_day'):
        src=native.get(key)
        if type(src) is not dict: continue
        pct=src.get('used_percentage');reset=src.get('resets_at')
        if pct is not None and (type(pct) not in (int,float) or not 0<=pct<=100): continue
        if pct is None and reset is None: continue
        if reset is not None and (type(reset) is not int or not now<reset<=253402300799): continue
        out[key]={'used_percentage':pct,'resets_at':reset}
    return out


def usage_binding(doc):
    import hashlib
    return hashlib.sha256(json.dumps([doc['uid'],doc['connection'],doc['account_pin'],
        doc['vault_version'],doc['mount_id']],separators=(',',':')).encode()).hexdigest()


def quota_service(cid,label,state,doc,sample,now,*,version=1):
    from datetime import datetime, timezone
    def iso(t): return datetime.fromtimestamp(t,timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    row={'provider_id':'claude','connection_id':uuid_key(cid),'connection_label':label,
         'service_id':'claude-code','service_label':'Claude Code','access_mode':'subscription','windows':[]}
    if version==2:row['connection_state']='connected' if state=='ready' and doc and doc.get('connection')==cid and doc.get('account_pin') else ('disconnected' if state in ('idle','expired') else 'unknown')
    def empty(status,why):
        row['windows']=[{'window_id':'service','label':'Predplatné Claude','status':status,'reason':why}]
        return row
    if state=='unavailable': return empty('unavailable','source_unavailable')
    if state!='ready':return empty('unknown','not_connected' if state in ('idle','expired') else 'ambiguous_profile')
    if not doc or doc.get('connection')!=cid or not doc.get('account_pin') or not doc.get('vault_version'):
        return empty('unknown','ambiguous_profile')
    if not isinstance(sample,dict):return empty('unavailable','not_reported')
    if sample.get('binding')!=usage_binding(doc):return empty('unknown','ambiguous_profile')
    t=sample.get('at')
    if type(t) is not int or t<1 or t>now or now>=t+60:return empty('stale','expired')
    if not isinstance(sample.get('evidence'),str) or not re.fullmatch('[a-f0-9]{32}',sample['evidence']):
        return empty('unavailable','source_unavailable')
    values=usage_windows(sample.get('windows'),now)
    if not values:return empty('unavailable','not_reported')
    for key,title in (('five_hour','5 hodín'),('seven_day','7 dní')):
        w={'window_id':key,'label':title}
        if key in values and (version==2 or values[key]['used_percentage'] is not None):
            v=values[key];w.update(
                scope={'kind':'connection','connection_id':cid,'evidence_ref':sample['evidence']},
                measured_at=iso(t),valid_until=iso(min(t+60,v['resets_at'] or t+60)))
            if v['used_percentage'] is None:w['status']='reset_only'
            else:w.update(status='measured',quantity='used',unit='percent',value=v['used_percentage'])
            if v['resets_at'] is not None:w['resets_at']=iso(v['resets_at'])
        else:w.update(status='unavailable',reason='not_reported')
        row['windows'].append(w)
    return row


# Only the fixed read-only /usage tab in a newly opened, non-attachable collector
# pane may supply this input. Do not feed transcripts, arbitrary terminal text
# or collector JSON into it. Unrecognized sections are explicit boundaries.
def usage_panel(text):
    import datetime as dt
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    if not isinstance(text,str) or len(text)>32768:return {}
    lines=[x.strip() for x in text.splitlines()]
    if not any(re.search(r'\bUsage\b',x) and re.search(r'\b(?:Stats|Status|Settings)\b',x) for x in lines):return {}
    titles={'current session':'five_hour','current week (all models)':'seven_day',
            'current week':'seven_day','extra usage':'extra','usage credits':'extra','limit resets':'manual'}
    for model in ('sonnet','opus','fable'):
        for variant in (model,model+' only'):
            titles['current week ('+variant+')']='seven_day_'+model
    rows={};section=None;duplicates=set()
    for x in lines:
        if not x:continue
        line=x.casefold()
        if line in titles:
            section=titles[line]
            if section in rows:duplicates.add(section)
            rows[section]={}
            continue
        if not section:continue
        v=rows[section]
        def put(k,val):
            if k in v and v[k]!=val:duplicates.add(section)
            v[k]=val
        if section=='manual':
            m=re.fullmatch(r'(no|0|[1-9][0-9]{0,2}) (?:limit )?resets? available',line)
            if m:put('available',0 if m[1]=='no' else int(m[1]));continue
        if section=='extra' and line in ('enabled','disabled','usage credits are enabled','usage credits are disabled'):
            put('enabled',line.endswith('enabled'));continue
        if section=='extra':
            m=re.fullmatch(r'(USD|EUR|GBP) ([0-9]{1,8}(?:\.[0-9]{1,2})?) / (?:\1 )?([0-9]{1,8}(?:\.[0-9]{1,2})?) spent',x)
            if m and float(m[2])<=float(m[3]):
                put('money',[m[1],float(m[2]),float(m[3])]);continue
        if section!='manual':
            m=re.fullmatch(r'[ ░▒▓█▏▎▍▌▋▊▉▕▐⠂⠒⣿─━]*(\d{1,3}(?:\.\d{1,2})?)% used',line)
            if m and float(m[1])<=100:put('pct',float(m[1]));continue
            if re.fullmatch(r'[ ░▒▓█▏▎▍▌▋▊▉▕▐⠂⠒⣿─━]+',line):continue
            m=re.fullmatch(r'resets? (?:at )?(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2}))',x,re.I)
            if m:
                try: stamp=int(dt.datetime.fromisoformat(m[1].upper().replace('Z','+00:00')).timestamp())
                except (ValueError,OverflowError,OSError):pass
                else:put('epoch',stamp)
                continue
            m=re.fullmatch(r'resets? in ((?:(?:[0-9]{1,3} *d(?:ays?)?|[0-9]{1,3} *h(?:ours?)?|[0-9]{1,3} *m(?:in(?:ute)?s?)?)(?: +|$)){1,3})',line)
            if m:put('display','in '+m[1].strip());continue
            # A clock, weekday or month/day without a year/offset has only display precision.
            month=r'(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)'
            date=r'(?:'+month+r' (?:[1-9]|[12][0-9]|3[01])|mon|tue|wed|thu|fri|sat|sun|today|tomorrow)'
            clock=r'(?:(?:0?[1-9]|1[0-2])(?::[0-5][0-9])? ?[ap]m|(?:[01]?[0-9]|2[0-3]):[0-5][0-9])'
            m=re.fullmatch(r'resets? (?:at )?('+date+r'(?:(?:,? | at )'+clock+r')?|'+clock+r'|\d{4}-\d{2}-\d{2})(?: \(([A-Za-z_]+(?:/[A-Za-z0-9_+-]+){0,2})\))?',x,re.I)
            if m:
                try:
                    if re.fullmatch(r'\d{4}-\d{2}-\d{2}',m[1]):dt.date.fromisoformat(m[1])
                    if m[2]:ZoneInfo(m[2])
                except (ValueError,ZoneInfoNotFoundError):continue
                put('display',m[1]+(' ('+m[2]+')' if m[2] else ''));continue
        # A heading not on our allowlist ends the group; never borrow the following values.
        section=None
    return {k:v for k,v in rows.items() if v and k not in duplicates}


def subscription_plan_name(value):
    if not isinstance(value, str):
        return None
    return {'pro':'Pro', 'max':'Max', 'team':'Team', 'enterprise':'Enterprise'}.get(value)


def quota_service_v2(cid,label,state,doc,sample,panel,now):
    from datetime import datetime,timezone
    def iso(t):return datetime.fromtimestamp(t,timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    row=quota_service(cid,label,state,doc,sample,now,version=2)
    if (row['connection_state']!='connected' or not doc.get('vault_version') or not isinstance(panel,dict)
            or panel.get('binding')!=usage_binding(doc) or type(panel.get('at')) is not int
            or not 0<panel['at']<=now<panel['at']+60
            or not isinstance(panel.get('evidence'),str) or not re.fullmatch('[a-f0-9]{32}',panel['evidence'])):return row
    if type(panel.get('rows')) is not dict:return row
    t=panel['at'];scope={'kind':'connection','connection_id':cid,'evidence_ref':panel['evidence']}
    context=dict(connection_id=cid,evidence_ref=panel['evidence'],measured_at=iso(t),valid_until=iso(t+60),
                 source_label='Claude Code /usage')
    rows={w['window_id']:w for w in row['windows'] if w['window_id']!='service'}
    facts=[]
    titles={'five_hour':'5 hodín','seven_day':'7 dní','extra':'Kredity nad rámec plánu',
            **{'seven_day_'+m:'7 dní · '+m.title() for m in ('sonnet','opus','fable')}}
    for key,title in titles.items():
        v=panel['rows'].get(key)
        if not isinstance(v,dict):continue
        # Revalidate normalized strings, numeric values and precision, including the read side.
        lines=['Settings Usage Stats',{'five_hour':'Current session','seven_day':'Current week (all models)',
               'extra':'Extra usage'}.get(key,'Current week ('+key.removeprefix('seven_day_')+' only)')]
        pct=v.get('pct');reset=v.get('epoch')
        if type(pct) in (float,int) and 0<=pct<=100:lines.append(f'{pct:g}% used')
        if type(reset) is int and now<reset<=253402300799:lines.append('Resets '+iso(reset))
        elif reset is not None:continue
        if isinstance(v.get('display'),str) and v['display'].isprintable() and len(v['display'])<=96:lines.append('Resets '+v['display'])
        vv=usage_panel('\n'.join(lines)).get(key,{})
        if 'display' in vv and vv['display']==v.get('display') and '\n' not in v['display']:
            facts.append({'id':key+'-reset-display','label':title+' · obnova podľa terminálu','value':vv['display']})
        if key=='extra' and type(v.get('enabled')) is bool:
            facts.append({'id':'extra-enabled','label':'Povolené kredity nad rámec plánu','value':v['enabled']})
        money=v.get('money')
        if key=='extra' and type(money) is list and len(money)==3 and money[0] in ('USD','EUR','GBP') and all(type(x) in (int,float) and 0<=x<1e8 for x in money[1:]) and money[1]<=money[2]:
            for kind,val,caption in [('spent',money[1],'Čerpané kredity'),('cap',money[2],'Limit kreditov')]:
                facts.append(dict(id='extra-'+kind,label=caption,value=val,unit=money[0]))
        if 'pct' not in vv and 'epoch' not in vv:continue
        w=dict(window_id=key,label=title,scope=scope,measured_at=iso(t),valid_until=iso(min(t+60,vv.get('epoch',t+60))))
        if 'pct' in vv:w.update(status='measured',quantity='used',unit='percent',value=vv['pct'])
        else:w['status']='reset_only'
        if 'epoch' in vv:w['resets_at']=iso(vv['epoch'])
        if key.startswith('seven_day_'):w['group_label']=key[10:].title()
        old=rows.get(key,{})
        if old.get('measured_at','')<=w['measured_at']:rows[key]=w
    manual=panel['rows'].get('manual')
    if type(manual) is dict and type(manual.get('available')) is int and 0<=manual['available']<=999:
        context['resets']={'available':manual['available']}
    plan = subscription_plan_name(panel.get('subscription_type'))
    if plan:
        context['plan'] = {'name': plan}
    if facts:context['facts']=facts
    if facts or 'resets' in context or plan or any(w.get('scope',{}).get('evidence_ref')==panel['evidence'] for w in rows.values()):row['context']=context
    if rows:row['windows']=list(rows.values())
    return row


def api_quota_service(cid,label,service,headers=None,*,pool=None,measured_at=None,valid_until=None,now=None):
    """For the K9 transport after a consented Messages call. A permission-filtered
    complete pool membership is a prerequisite. Never assign organization usage to a key.
    No provider call, Admin API privilege, quota estimation or subscription fallback.
    """
    from datetime import datetime,timezone
    identifier=re.compile(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}').fullmatch
    if not isinstance(cid,str) or not identifier(cid) or not isinstance(service,str) or not identifier(service):
        raise Unavailable('invalid_connection')
    if not isinstance(label,str) or not label.strip() or len(label)>128:raise Unavailable('invalid_label')
    def utc(t):return datetime.fromtimestamp(t,timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    def blank(reason):
        row['windows']=[{'window_id':'service','label':'Anthropic API','status':'unknown','reason':reason}]
        return row
    row={'provider_id':'claude','connection_id':cid,'connection_label':label,'service_id':service,
         'service_label':'Anthropic Messages API','access_mode':'api','windows':[]}
    if not isinstance(headers,dict):return blank('not_reported')
    if not isinstance(pool,dict) or set(pool)!={'kind','pool_id','evidence_ref','members'} or pool['kind']!='shared':
        return blank('ambiguous_profile')
    def ident(v):return isinstance(v,str) and identifier(v)
    members=pool['members']
    if (not ident(pool['pool_id']) or not ident(pool['evidence_ref']) or not isinstance(members,list)
            or not 2<=len(members)<=1024):return blank('ambiguous_profile')
    seen=set()
    for m in members:
        if (type(m) is not dict or set(m)!={'provider_id','connection_id','service_id','access_mode'}
                or m['provider_id']!='claude' or m['access_mode']!='api'
                or not ident(m['connection_id']) or not ident(m['service_id'])):return blank('ambiguous_profile')
        seen.add((m['connection_id'],m['service_id']))
    if len(seen)!=len(members) or (cid,service) not in seen:return blank('ambiguous_profile')
    if (not all(type(t) is int for t in (measured_at,valid_until,now))
            or not 0<measured_at<=now<valid_until<253402300800):return blank('expired')
    for key,title,unit in (('requests','Požiadavky','requests'),('input-tokens','Vstupné tokeny','tokens'),
                            ('output-tokens','Výstupné tokeny','tokens'),('tokens','Tokeny','tokens')):
        prefix='anthropic-ratelimit-'+key+'-'
        v=headers.get(prefix+'remaining');cap=headers.get(prefix+'limit');stamp=headers.get(prefix+'reset')
        if not isinstance(v,str) or not re.fullmatch('[0-9]{1,15}',v):continue
        w={'window_id':key,'label':title,'status':'measured','scope':pool,'quantity':'remaining',
           'unit':unit,'value':int(v),'measured_at':utc(measured_at),'valid_until':utc(valid_until)}
        if isinstance(cap,str) and re.fullmatch('[0-9]{1,15}',cap):
            if int(cap)<int(v):continue
            w['total']=int(cap)
        if stamp is not None:
            if not isinstance(stamp,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?(Z|[+-]\d{2}:\d{2})',stamp):continue
            try:reset=datetime.fromisoformat(stamp.replace('Z','+00:00')).astimezone(timezone.utc)
            except (ValueError,OverflowError):continue
            if reset.timestamp()<=now:continue
            w['resets_at']=reset.isoformat(timespec='milliseconds').replace('+00:00','Z')
        row['windows'].append(w)
    return row if row['windows'] else blank('not_reported')


def api_quota_service_v3(cid,label,service,headers,*,connection_state,request_generation,
                         current_generation,scopes,http_status,measured_at,valid_until,now):
    """Project allowlisted metadata of an already authorized Messages response.
    The transport supplies the current generation, observation time, and verified
    visibility and applicability of each limiter. This function never initiates a call.
    """
    from datetime import datetime,timezone
    def ident(x):return isinstance(x,str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}',x)
    if not ident(cid) or not ident(service) or not isinstance(label,str) or not label.strip() or len(label)>128:
        raise Unavailable('invalid_connection')
    state=connection_state if connection_state in ('connected','disconnected') else 'unknown'
    row={'provider_id':'claude','connection_id':cid,'connection_label':label,'service_id':service,
         'service_label':'Anthropic Messages API','access_mode':'api','connection_state':state,'windows':[]}
    if (state!='connected' or not ident(current_generation) or current_generation!=request_generation
            or type(headers) is not dict or type(scopes) is not dict or type(http_status) is not int
            or not (200<=http_status<300 or http_status==429)
            or not all(type(t) is int for t in (now,measured_at,valid_until))
            or not 0<measured_at<=now<valid_until<=253402300799):return row
    def scope_for(k):
        group=scopes.get(k)
        if not isinstance(group,dict) or set(group)!={'kind','pool_id','evidence_ref','members'}:return
        kind=group['kind']
        if kind not in ('organization','shared') or not ident(group['pool_id']) or not ident(group['evidence_ref']):return
        members=group['members']
        if type(members) is not list or not (1 if kind=='organization' else 2)<=len(members)<=1024:return
        seen=set()
        for m in members:
            if (type(m) is not dict or set(m)!={'provider_id','connection_id','service_id','access_mode'}
                    or m['provider_id']!='claude' or m['access_mode']!='api'
                    or not ident(m['connection_id']) or not ident(m['service_id'])):return
            seen.add((m['connection_id'],m['service_id']))
        if len(seen)==len(members) and (cid,service) in seen:return group
    def iso(t):return datetime.fromtimestamp(t,timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    def num(x):return int(x) if type(x) is str and re.fullmatch(r'[0-9]{1,15}',x) else None
    h={}
    for k,v in headers.items():
        if isinstance(k,str) and (k.lower().startswith(('anthropic-ratelimit-','anthropic-priority-')) or k.lower()=='retry-after'):
            name=k.lower()
            if name in h:return row
            h[name]=v
    for key,title in [('requests','Požiadavky'),('tokens','Tokeny'),('input-tokens','Vstupné tokeny'),
                      ('output-tokens','Výstupné tokeny'),('priority-input-tokens','Prednostné vstupné tokeny'),
                      ('priority-output-tokens','Prednostné výstupné tokeny')]:
        group=scope_for(key)
        if group is None:continue
        prefix='anthropic-'+('' if key.startswith('priority-') else 'ratelimit-')+key+'-'
        count=num(h.get(prefix+'remaining'));cap=num(h.get(prefix+'limit'));stamp=h.get(prefix+'reset')
        win=dict(window_id=key,label=title,scope=group,measured_at=iso(measured_at),valid_until=iso(valid_until))
        if stamp is not None:
            if type(stamp) is not str or not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)',stamp):continue
            try:reset=datetime.fromisoformat(stamp.replace('Z','+00:00')).astimezone(timezone.utc)
            except (ValueError,OverflowError):continue
            if reset.timestamp()<=now:continue
            if reset.microsecond%1000==0:
                win['resets_at']=reset.isoformat(timespec='milliseconds').replace('+00:00','Z')
                if reset.timestamp()<valid_until:win['valid_until']=win['resets_at']
            elif reset.timestamp()<valid_until:
                # The card accepts milliseconds. Expire early without inventing an exact reset.
                end=int(reset.timestamp())
                if end<=now:continue
                win['valid_until']=iso(end)
        unit='requests' if key=='requests' else 'tokens'
        if count is not None:
            win.update(status='measured',quantity='remaining',value=count,unit=unit,
                       precision='exact' if key=='requests' else 'approximate')
            if cap is not None and cap>=count:win['total']=cap
            elif cap is not None and key=='requests':continue
        elif cap is not None:win.update(status='capacity',value=cap,unit=unit)
        elif 'resets_at' in win:win['status']='reset_only'
        else:continue
        row['windows'].append(win)
    # Retry-After bounds this request only; it is not an entitlement or a quota reset.
    retry=num(h.get('retry-after'));ref=scopes.get('retry_evidence')
    if http_status==429 and ident(ref) and retry is not None and now<measured_at+retry<=253402300799:
        row['windows'].append(dict(window_id='request-retry',label='Opakovanie požiadavky',
            status='retry_only',scope=dict(kind='connection',connection_id=cid,evidence_ref=ref),
            retry_at=iso(measured_at+retry),measured_at=iso(measured_at),valid_until=iso(min(valid_until,measured_at+retry))))
    return row
