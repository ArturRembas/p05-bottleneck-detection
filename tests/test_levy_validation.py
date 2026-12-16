"""Levy source admission, real profile and mapping review; no network."""
import csv
import hashlib
import os
from pathlib import Path
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from api import demo_ai_gateway as gateway
from api.demo_ai_services import FIELDS, LEVY_SHA, LEVY_COLUMNS, check_source, check_mapping_source
from api.main import APIError
from core.ingestion.timestamp_rules import normalize_timestamp
from test_experimental_workflow import ok

FORMAT = '%Y/%m/%d %H:%M:%S.%f'
EXPECTED = {'case_id':'Case ID','activity':'Activity','timestamp':'Complete Timestamp',
            'resource_id':'Resource','start_timestamp':'Start Timestamp'}

@pytest.fixture(scope='module')
def levy():
    raw=Path(os.environ['P05_LEVY_CSV']).read_bytes()
    assert hashlib.sha256(raw).hexdigest()==LEVY_SHA
    return raw

@pytest.fixture
def client(monkeypatch):
    from api.local_dashboard_server import app
    token='levy-test-'+'x'*32
    monkeypatch.setenv('P05_DEMO_TOKEN',token)
    with TestClient(app,headers={'Authorization':'Bearer '+token}) as c:
        yield c

def register(client,raw):
    return ok(client.post('/api/v1/datasets/upload',files={'file':('Production_Data.csv',raw,'text/csv')}))

def suggestion(client,p):
    return client.post('/experimental/v1/ai/datasets/'+p['dataset_id']+'/mapping-suggestion',json={
        'dataset':{k:p[k] for k in ('dataset_id','input_sha256')},'allow_external_provider':True})

def test_levy_source_and_timestamp_format(levy):
    rows=list(csv.DictReader(levy.decode('ascii').splitlines()))
    assert len(rows)==4543 and len({r['Case ID'] for r in rows})==225
    assert set(rows[0])==LEVY_COLUMNS
    for row in rows:
        start=normalize_timestamp(row['Start Timestamp'],timestamp_format=FORMAT,source_timezone='UTC')
        end=normalize_timestamp(row['Complete Timestamp'],timestamp_format=FORMAT,source_timezone='UTC')
        assert start<=end
    check_mapping_source(LEVY_SHA)
    with pytest.raises(APIError): check_source(LEVY_SHA)

def test_levy_mapping_only(client,levy,monkeypatch):
    p=register(client,levy)
    expected={k:EXPECTED.get(k) for k in FIELDS}
    def fake(prompt,context):
        assert set(context)=={'columns','canonical_fields'}
        assert set(context['columns'])==LEVY_COLUMNS
        assert 'Prefer a work-cell resource' in prompt
        return {'fields':expected},'mock-model'
    monkeypatch.setattr(gateway,'generate',fake)
    assert ok(suggestion(client,p))['fields']==expected

def test_changed_levy_denied(client,levy,monkeypatch):
    monkeypatch.setattr(gateway,'generate',lambda *a,**k:pytest.fail('Unapproved source reached model'))
    p=register(client,levy.replace(b'Case 1,',b'Case X,',1))
    r=suggestion(client,p)
    assert r.status_code==403 and r.json()['code']=='AI_SOURCE_NOT_ALLOWED'

def test_levy_real_mapping_review(client,levy):
    p=register(client,levy)
    mapping={'schema_version':'0.1.0','mapping_id':'mapping-'+uuid4().hex,'mapping_version':1,
        'input_sha256':p['input_sha256'],'source_format':'csv','case_notion':'production order',
        'timestamp_semantics':'completion','source_timezone':'UTC',
        'field_mapping':{k:{'scope':'csv_column','name':v} for k,v in EXPECTED.items()},
        'transformations':{'timestamp_format':FORMAT,'identifier_policy':'preserve_string',
            'null_policy':'empty_or_blank','ordering':'timestamp_then_source_event_index',
            'resource_role':'station','csv':{'encoding':'utf-8','delimiter':',','quotechar':'"','header':True}},
        'approval':{'status':'proposed'}}
    r=ok(client.post('/experimental/v1/datasets/'+p['dataset_id']+'/mapping/documents',json={
        'dataset':{k:p[k] for k in ('dataset_id','input_sha256')},'mapping':mapping}))
    assert r['mapping']['approval']=={'status':'proposed'}
    assert not any(i['severity']=='error' for i in r['diagnostics']['issues'])
