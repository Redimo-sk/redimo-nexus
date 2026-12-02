# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
import concurrent.futures
from datetime import date,timedelta
import sys
import uuid
from test_design_catalog import main


def scenario(req,key,work,maria):
    path='/subscription-calendar'
    assert req(path)[0]==req(path,key)[0]==req(path,key,{})[0]==403
    terms=req('/consent',key)[1]
    assert req('/consent',key,dict(version=terms['version'],sequence=terms['sequence'],decision='accept'))[0]==200
    def load():
        c,s=req(path,key)
        assert c==200,(c,s)
        return s
    initial=load()
    row,=initial['plans']
    assert row['basis']=='period_end' and row['last_charge']['confirmed'] and not row['manual']
    assert row['agents']==[{'key':'fixture-agent','name':'Fixture worker'}]
    due=(date.fromisoformat(initial['today'])+timedelta(days=5)).isoformat()
    def edit(row,price):
        return dict(id=row['id'],revision=row['revision'],request_id=str(uuid.uuid4()),provider=row['provider'],plan=row['plan'],
            price=price,cadence='monthly',currency='EUR',due=due,confirmed=True)
    data=edit(row,'12.30')
    assert req(path,key,dict(data,confirmed=False))[0]==400
    assert req(path,key,dict(data,price='-1.20'))[0]==400
    assert req(path,key,dict(data,provider='unregistered'))[0]==400
    assert req(path,key,dict(data,id=999999))[0]==409
    assert req(path,key,dict(data,payment_status='paid'))[0]==400
    with concurrent.futures.ThreadPoolExecutor(2) as workers:
        responses=list(workers.map(lambda _:req(path,key,data),range(2)))
    assert responses==[(200,{'id':row['id']})]*2,responses
    assert req(path,key,dict(data,price='12.31'))[0]==409
    assert req(path,key,dict(data,request_id=str(uuid.uuid4())))[0]==409
    current=load()['plans'][0]
    assert current['revision']!=row['revision'] and current['manual'] and current['basis']=='renewal'
    assert current['last_charge']==row['last_charge']
    new=dict(data,id=None,revision=None,request_id=str(uuid.uuid4()),plan='Second plan',currency='USD',price='8.65')
    assert req(path,key,new)[0]==200 and req(path,key,new)[0]==200
    assert req(path,key,dict(new,request_id=str(uuid.uuid4())))[0]==409
    state=load()
    assert state['totals']=={'EUR':'12.30','USD':'8.65'} and len(state['plans'])==2
    assert sum(len(p['agents']) for p in state['plans'])==1
    print('PASS owner calendar, date fallback, explicit approval, contention/replay, stale/scope rejection, separate currencies and preservation of charge evidence.')


if __name__=='__main__':main(sys.argv[1],scenario)
