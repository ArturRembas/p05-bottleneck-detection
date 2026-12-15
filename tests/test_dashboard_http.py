"""Real application runtime and committed synthetic results; no provider call."""
from pathlib import Path
import os
import pytest
from fastapi.testclient import TestClient
from test_experimental_workflow import review, approve, grant, execute, ok

@pytest.fixture
def client(monkeypatch):
    from api.local_dashboard_server import app
    token='dashboard-test-'+'x'*32
    monkeypatch.setenv('P05_DEMO_TOKEN',token)
    with TestClient(app,headers={'Authorization':'Bearer '+token}) as c:
        yield c

@pytest.fixture
def analysis(client):
    base,d=review(client)
    return execute(client,grant(client,base,approve(client,base,d)))

def url(s,suffix):
    return '/experimental/v1/analyses/'+s['analysis_id']+suffix

def get(client,s,suffix,**params):
    return client.get(url(s,suffix),params={'result_revision':s['result_revision'],**params})

def test_performance_real(client,analysis):
    s=analysis
    p=ok(get(client,s,'/activity-performance'))
    assert p['scope']['result']=={k:s[k] for k in ('analysis_id','result_revision')}
    for metric,expected in [('processing',{'Cutting':120,'Welding':180,'Inspection':1200,'Assembly':240,'Packaging':90}),('waiting',{'Cutting':0,'Welding':165,'Inspection':0,'Assembly':0,'Packaging':0})]:
        series=p[metric]
        assert {a['activity']:a['statistics']['mean_seconds'] for a in series['activities']}==expected
        assert series['provenance']['canonical_log_sha256']==s['canonical_log_sha256']
        assert all(a['statistics']['count']==12 for a in series['activities'])
    print('PASS: independent processing and queue statistics retrieved from committed mining results')

def test_case_pages(client,analysis):
    s=analysis
    p=ok(get(client,s,'/cases',limit=5)); q=ok(get(client,s,'/cases',offset=5,limit=5)); r=ok(get(client,s,'/cases',offset=10,limit=5))
    assert p['page']=={'offset':0,'limit':5,'total':12,'next_offset':5}
    assert r['page']['next_offset'] is None
    ids=[c['case_id'] for page in (p,q,r) for c in page['cases']]
    assert len(ids)==len(set(ids))==12 and ids==sorted(ids)
    assert not ok(get(client,s,'/cases',offset=100))['cases']

def test_case_detail(client,analysis):
    s=analysis; p=ok(get(client,s,'/cases'))
    cid=p['cases'][0]['case_id']
    d=ok(get(client,s,'/cases/detail',case_id=cid,event_limit=2,interval_limit=3))
    assert d['case']['case_id']==cid and d['case']['event_count']==5
    assert d['event_page']['total']==5 and len(d['events'])==2
    assert d['interval_page']['total']==10 and len(d['intervals'])==3
    full=ok(get(client,s,'/cases/detail',case_id=cid))
    assert {e['activity'] for e in full['events']}=={'Cutting','Welding','Inspection','Assembly','Packaging'}
    assert all(set(e)=={'source_event_index','activity','timestamp','lifecycle'} for e in full['events'])
    assert all(set(i)=={'metric','activity','source_event_indices','start','end','duration_microseconds','duration_seconds'} for i in full['intervals'])
    assert all(i['duration_microseconds']==round(i['duration_seconds']*1e6) for i in full['intervals'])

def test_query_errors(client,analysis):
    s=analysis
    for params in ({'limit':0},{'limit':201},{'offset':-1},{'limit':'true'}):
        assert get(client,s,'/cases',**params).status_code==422
    r=get(client,s,'/cases/detail',case_id='not-a-real-case'); assert r.status_code==404 and r.json()['code']=='CASE_NOT_FOUND'
    r=get(client,s,'/cases/detail',case_id='  '); assert r.status_code==422
    for suffix in ('/activity-performance','/cases','/cases/detail'):
        params={'result_revision':'wrong-revision','case_id':'MO001'}
        assert client.get(url(s,suffix),params=params).status_code==409
        assert client.get(url(s,suffix),params=params|{'result_revision':s['result_revision']},headers={'Authorization':'Bearer invalid'}).status_code==401

def test_opaque_case_id(client):
    data=(Path(os.environ['P05_DEMO_DATA'])/'event_log.csv').read_bytes()
    assert b'MO001' in data
    cid='MO/001 ?'
    base,d=review(client,data.replace(b'MO001',cid.encode()))
    s=execute(client,grant(client,base,approve(client,base,d)))
    assert ok(get(client,s,'/cases/detail',case_id=cid))['case']['case_id']==cid

def test_queries_do_not_reexecute(client,analysis,monkeypatch):
    from application import analysis_service
    def forbidden(*args,**kwargs): pytest.fail('Read query reexecuted analysis')
    monkeypatch.setattr(analysis_service,'run_mining',forbidden)
    monkeypatch.setattr(analysis_service,'run_detection',forbidden)
    s=analysis
    ok(get(client,s,'/activity-performance'))
    p=ok(get(client,s,'/cases'))
    ok(get(client,s,'/cases/detail',case_id=p['cases'][0]['case_id']))

def test_openapi(client):
    schema=ok(client.get('/openapi.json'))
    for path in ('/activity-performance','/cases','/cases/detail'):
        op=schema['paths']['/experimental/v1/analyses/{analysis_id}'+path]['get']
        assert '$ref' in op['responses']['200']['content']['application/json']['schema']
