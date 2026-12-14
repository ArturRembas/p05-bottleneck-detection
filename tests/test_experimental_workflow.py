"""Real service, synthetic dataset, HTTP TestClient; no mocked analytical outputs."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
import json
import hashlib
import os
import pytest
from fastapi.testclient import TestClient
from api.experimental_workflow import app
from api.dependencies import get_analysis_service, get_trusted_context
from application.application_service import create_demo_runtime
from application.application_service_protocol import ActorContext
from application.authorization import Action, Session
from core.ingestion.source_reader import SourceReaderRegistry
from core.ingestion.csv_reader import CsvReader
from core.ingestion.xes_reader import XesReader
from core.models.common import SourceFormat

@pytest.fixture
def client():
    r = create_demo_runtime(source_readers=SourceReaderRegistry({SourceFormat.CSV:CsvReader(),SourceFormat.XES:XesReader()}),owner_provisioning=True)
    actor='http-integration-human'; session=uuid4().hex
    r.administration.provision_session(Session(actor_ref=actor,actor_kind='human',authentication_ref=session,
        expires_at=datetime.now(timezone.utc)+timedelta(hours=1)))
    r.administration.allow(actor,'human',Action.REGISTER_DATASET,None)
    app.dependency_overrides[get_analysis_service]=lambda:r.service
    app.dependency_overrides[get_trusted_context]=lambda:ActorContext(actor_ref=actor,actor_kind='human',authentication_ref=session,request_id=uuid4().hex)
    try:
        with TestClient(app) as c: yield c
    finally:
        app.dependency_overrides.clear()

def ok(r):
    assert r.status_code==200, r.text
    return r.json()

def review(client, data=None):
    root=Path(os.environ.get('P05_DEMO_DATA','/demo'))
    raw=(root/'event_log.csv').read_bytes() if data is None else data
    p=ok(client.post('/api/v1/datasets/upload',files={'file':('event_log.csv',raw)}))
    assert p['input_sha256']==hashlib.sha256(raw).hexdigest()
    mapping=json.loads((root/'mapping.csv.json').read_text())
    # Never reuse the fixture's historical synthetic approval.
    mapping.update(input_sha256=p['input_sha256'],mapping_id='mapping-'+uuid4().hex,approval={'status':'proposed'})
    base='/experimental/v1/datasets/'+p['dataset_id']
    body={'dataset':{'dataset_id':p['dataset_id'],'input_sha256':p['input_sha256']},'mapping':mapping}
    d=ok(client.post(base+'/mapping/documents',json=body))
    assert d['mapping']['approval']=={'status':'proposed'}
    return base,d

def approve(client,base,d):
    return ok(client.post(base+'/mapping/confirm',json={k:d[k] for k in ('revision','mapping_document_ref','revision_fingerprint')}|{'confirmed':True}))

def grant(client,base,a):
    return ok(client.post(base+'/ingestion-authorizations',json={'revision':a['revision'],'approval_ref':a['approval_ref'],'authorized':True}))

def execute(client,g):
    return ok(client.post('/experimental/v1/analyses',json={k:g[k] for k in ('revision','approval_ref','ingestion_authorization_ref')}))

def test_manufacturing_http_workflow(client):
    base,d=review(client)
    a=approve(client,base,d); g=grant(client,base,a)
    assert a['approval_ref']!=g['ingestion_authorization_ref']
    s=execute(client,g)
    assert (s['event_count'],s['case_count'],s['execution_status'])==(60,12,'completed')
    url='/experimental/v1/analyses/'+s['analysis_id']; q={'result_revision':s['result_revision']}
    b=ok(client.get(url+'/bottlenecks',params=q)); f=ok(client.get(url+'/dfg',params=q))
    assert b['result_revision']==f['result_revision']==s['result_revision']
    graph=f['dfg']; assert graph['event_count']==60 and graph['case_count']==12
    assert {(e['source_activity'],e['target_activity'],e['count']) for e in graph['transitions']}=={('Cutting','Welding',12),('Welding','Inspection',12),('Inspection','Assembly',12),('Assembly','Packaging',12)}
    det=b['detection']; l1=[t for t in det['l1']['targets'] if t['rank']==1]; l2=[t for t in det['l2']['targets'] if t['rank']==1]
    assert len(l1)==len(l2)==1
    assert l1[0]['target']['source_activity']=='Welding' and l1[0]['target']['target_activity']=='Inspection'
    assert l1[0]['statistics']['mean_seconds']==1200
    assert l2[0]['target']['activity']=='Welding' and l2[0]['statistics']['mean_seconds']==165
    assert l2[0]['statistics']['positive_count']==11
    assert det['l3']['execution_status']=='skipped_not_implemented'
    assert b['bindings'] and b['evidence']
    assert client.get(url+'/dfg',params={'result_revision':'wrong-revision'}).status_code==409
    print('PASS: HTTP upload -> review -> confirmation -> grant -> real analysis -> results')
    print('PASS: 60 events, 12 orders, 4 expected transitions; L1=1200s; L2=165s; L3 not assessed')

def test_wrong_review_fingerprint(client):
    base,d=review(client)
    r=client.post(base+'/mapping/confirm',json={'revision':d['revision'],'mapping_document_ref':d['mapping_document_ref'],'revision_fingerprint':'0'*64,'confirmed':True})
    assert r.status_code==409

def test_missing_or_forged_grant(client):
    base,d=review(client); a=approve(client,base,d)
    body={'revision':a['revision'],'approval_ref':a['approval_ref']}
    assert client.post('/experimental/v1/analyses',json=body).status_code==422
    r=client.post('/experimental/v1/analyses',json=body|{'ingestion_authorization_ref':'invented'})
    assert r.status_code in (403,409),r.text

def test_explicit_decisions_required(client):
    base,d=review(client)
    body={k:d[k] for k in ('revision','mapping_document_ref','revision_fingerprint')}
    assert client.post(base+'/mapping/confirm',json=body).status_code==422
    a=approve(client,base,d)
    assert client.post(base+'/ingestion-authorizations',json={'revision':a['revision'],'approval_ref':a['approval_ref']}).status_code==422

def test_changed_queue_observations_change_detection(client):
    import csv
    import io
    root=Path(os.environ.get('P05_DEMO_DATA','/demo'))
    reader=csv.DictReader(io.StringIO((root/'event_log.csv').read_text()))
    rows=list(reader)
    for row in rows:
        if row['activity']=='Welding':
            row['queue_entry']=row['start_timestamp']
    output=io.StringIO(newline='')
    writer=csv.DictWriter(output,fieldnames=reader.fieldnames)
    writer.writeheader(); writer.writerows(rows)
    base,d=review(client,output.getvalue().encode('utf-8'))
    s=execute(client,grant(client,base,approve(client,base,d)))
    b=ok(client.get('/experimental/v1/analyses/'+s['analysis_id']+'/bottlenecks',params={'result_revision':s['result_revision']}))
    target=next(t for t in b['detection']['l2']['targets'] if t['target']['activity']=='Welding')
    assert target['statistics']['mean_seconds']==0
    assert target['ranking_status']=='no_positive_signal' and target['rank'] is None
    assert not any(t['rank'] is not None for t in b['detection']['l2']['targets'])
    print('PASS: changed source queue observations produce different live detection')

def test_no_service_by_default():
    with TestClient(app) as c:
        r=c.get('/experimental/v1/analyses/not-a-real-analysis/dfg',params={'result_revision':'not-a-real-revision'})
    assert r.status_code==501
