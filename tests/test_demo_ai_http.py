"""Actual deterministic service + mock model transport. Run separately from baseline tests."""
import os
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from api import demo_ai_gateway as gateway
from api.demo_ai_services import FIELDS
from test_experimental_workflow import review,approve,grant,execute,ok

@pytest.fixture
def client(monkeypatch):
    from api.local_ai_server import app
    monkeypatch.setenv('P05_DEMO_TOKEN','test-token-'+'x'*32)
    with TestClient(app,headers={'Authorization':'Bearer test-token-'+'x'*32}) as c:
        yield c

@pytest.fixture
def analysis(client):
    base,d=review(client)
    return execute(client,grant(client,base,approve(client,base,d)))

def mapping_body(p):
    return {'dataset':{k:p[k] for k in ('dataset_id','input_sha256')},'allow_external_provider':True}

def mapping_url(p): return '/experimental/v1/ai/datasets/'+p['dataset_id']+'/mapping-suggestion'
def upload(client,data=None):
    if data is None: data=(Path(os.environ['P05_DEMO_DATA'])/'event_log.csv').read_bytes()
    return ok(client.post('/api/v1/datasets/upload',files={'file':('event_log.csv',data)}))

def test_mapping_suggestion_is_read_only(client,monkeypatch):
    p=upload(client)
    def fake(prompt,context):
        assert set(context)=={'columns','canonical_fields'}
        assert 'timestamp' in context['columns']
        return {'fields':{k:k if k in context['columns'] else None for k in FIELDS}},'mock-model'
    monkeypatch.setattr(gateway,'generate',fake)
    r=ok(client.post(mapping_url(p),json=mapping_body(p)))
    assert r['status']=='suggestion_only' and r['fields']['event_id'] is None
    assert 'approval_ref' not in r and 'mapping_id' not in r

def test_mapping_rejects_duplicate(client,monkeypatch):
    p=upload(client)
    monkeypatch.setattr(gateway,'generate',lambda *args, **kwargs:({'fields':dict.fromkeys(FIELDS,'case_id')},'mock-model'))
    assert client.post(mapping_url(p),json=mapping_body(p)).status_code==502

def test_consent_and_source_gate(client,monkeypatch):
    def unexpected(*args): pytest.fail('Provider must not be called')
    monkeypatch.setattr(gateway,'generate',unexpected)
    p=upload(client)
    assert client.post(mapping_url(p),json={'dataset':mapping_body(p)['dataset']}).status_code==422
    raw=(Path(os.environ['P05_DEMO_DATA'])/'event_log.csv').read_bytes()
    other=upload(client,raw.replace(b'Welding',b'Joining'))
    assert client.post(mapping_url(other),json=mapping_body(other)).status_code==403

def url(s): return '/experimental/v1/ai/analyses/'+s['analysis_id']+'/explanation'
def body(s): return {'result_revision':s['result_revision'],'question':'comparison','allow_external_provider':True}

def test_grounded_explanation(client,analysis,monkeypatch):
    s=analysis
    def fake(prompt,context,*,response_schema):
        assert response_schema['required']==['statements']
        assert response_schema['properties']['statements']['items']['required']==['text','fact_ids']
        assert set(context)=={'question','facts'}
        assert all('evidence_ids' not in f for f in context['facts'])
        a=next(f for f in context['facts'] if f.get('target')=='Welding' and f['level']=='L2')
        b=next(f for f in context['facts'] if f.get('target')=='Welding → Inspection' and f['level']=='L1')
        assert a['mean_seconds']==165 and b['mean_seconds']==1200
        return {'statements':[{'text':'Welding has queue waiting evidence; the transition to Inspection is a separate delay hotspot.','fact_ids':[a['id'],b['id']]}]},'mock-model'
    monkeypatch.setattr(gateway,'generate',fake)
    r=ok(client.post(url(s),json=body(s)))
    assert r['status']=='ai_interpretation' and r['result_revision']==s['result_revision']
    assert r['model']=='mock-model'
    assert any(f['evidence_ids'] for f in r['facts'])
    assert ok(client.get('/experimental/v1/analyses/'+s['analysis_id']+'/bottlenecks',params={'result_revision':s['result_revision']}))['detection']['l2']['targets']

@pytest.mark.parametrize('text,ids',[('Invalid reference.',['invented']),('There are 999 minutes.',['METHOD'])])
def test_invalid_explanation(client,analysis,monkeypatch,text,ids):
    monkeypatch.setattr(gateway,'generate',lambda *args, **kwargs:({'statements':[{'text':text,'fact_ids':ids}]},'mock-model'))
    assert client.post(url(analysis),json=body(analysis)).status_code==502

def test_wrong_revision_and_provider_failure(client,analysis,monkeypatch):
    def fail(*args, **kwargs): pytest.fail('Wrong revision must not invoke provider')
    monkeypatch.setattr(gateway,'generate',fail)
    assert client.post(url(analysis),json=body(analysis)|{'result_revision':'wrong-revision'}).status_code==409
    def offline(*args, **kwargs): raise gateway.ProviderError('AI_PROVIDER_UNAVAILABLE',503)
    monkeypatch.setattr(gateway,'generate',offline)
    assert client.post(url(analysis),json=body(analysis)).status_code==503
    assert client.get('/experimental/v1/analyses/'+analysis['analysis_id']+'/dfg',params={'result_revision':analysis['result_revision']}).status_code==200


def test_wrong_explanation_structure_rejected(client,analysis,monkeypatch):
    monkeypatch.setattr(gateway,'generate',lambda *args, **kwargs:({'explanation':'wrong schema'},'mock-model'))
    r=client.post(url(analysis),json=body(analysis))
    assert r.status_code==502 and r.json()['code']=='AI_INVALID_OUTPUT'



def test_custom_question_uses_revision_bound_evidence(client,analysis,monkeypatch):
    question='Why is Welding a queue candidate?'
    def fake(prompt,context,*,response_schema):
        assert question not in prompt
        assert context['question']==question
        assert 'untrusted data' in prompt
        assert set(context)=={'question','facts'}
        assert all('evidence_ids' not in f for f in context['facts'])
        a=next(f for f in context['facts'] if f.get('target')=='Welding' and f['level']=='L2')
        assert a['mean_seconds']==165
        return {'statements':[{'text':'Welding has positive observed queue waiting evidence.','fact_ids':[a['id']]}]},'mock-model'
    monkeypatch.setattr(gateway,'generate',fake)
    r=ok(client.post(url(analysis),json=body(analysis)|{'question':'custom','question_text':question}))
    assert r['result_revision']==analysis['result_revision']
    assert r['status']=='ai_interpretation'
    assert r['model']=='mock-model'
    assert any(f['id'] in r['statements'][0]['fact_ids'] and f['evidence_ids'] for f in r['facts'])


@pytest.mark.parametrize('changes',[
    {'question':'custom'},
    {'question':'custom','question_text':'   '},
    {'question':'custom','question_text':'x'*301},
    {'question':'custom','question_text':'line one\nline two'},
    {'question':'overview','question_text':'Unexpected custom text'},
    {'question':'custom','question_text':'Explain Welding','allow_external_provider':False},
    {'question':'custom','question_text':'Explain Welding','execute':True},
])
def test_invalid_custom_questions_never_invoke_provider(client,monkeypatch,changes):
    def fail(*args,**kwargs): pytest.fail('Invalid request must not invoke provider')
    monkeypatch.setattr(gateway,'generate',fail)
    request={'result_revision':'unused-revision','question':'comparison','allow_external_provider':True}|changes
    r=client.post('/experimental/v1/ai/analyses/unused-analysis/explanation',json=request)
    assert r.status_code==422



def test_performance_context_real(client,analysis,monkeypatch):
    def fake(prompt,context,*,response_schema):
        facts=context['facts']
        assert all('evidence_ids' not in f for f in facts)
        assert all('case_id' not in f and 'resource_id' not in f for f in facts)
        p=next(f for f in facts if f.get('metric')=='processing_duration' and f.get('target')=='Inspection')
        q=next(f for f in facts if f.get('metric')=='queue_waiting_time' and f.get('target')=='Welding')
        z=next(f for f in facts if f.get('metric')=='queue_waiting_time' and f.get('target')=='Inspection')
        assert p['mean_seconds']==1200 and p['observations']==12
        assert q['mean_seconds']==165 and q['positive_count']==11
        assert z['mean_seconds']==0 and z['zero_count']==12
        assert all('rank' not in f for f in (p,q,z))
        return {'statements':[{'text':'Inspection has longer observed processing duration, while Welding has positive queue waiting evidence.','fact_ids':[p['id'],q['id']]}]},'mock-model'
    monkeypatch.setattr(gateway,'generate',fake)
    r=ok(client.post(url(analysis),json=body(analysis)))
    referenced={f['id']:f for f in r['facts'] if f['id'] in r['statements'][0]['fact_ids']}
    assert len(referenced)==2 and all(f['evidence_ids'] for f in referenced.values())


def test_performance_wrong_scope_never_calls_provider(client,analysis,monkeypatch):
    from dataclasses import replace
    from application.application_service import ApplicationService
    original=ApplicationService.get_activity_performance
    def wrong(self, *args, **kwargs):
        view=original(self,*args,**kwargs)
        return replace(view,scope=replace(view.scope,result=replace(view.scope.result,result_revision='wrong')))
    monkeypatch.setattr(ApplicationService,'get_activity_performance',wrong)
    monkeypatch.setattr(gateway,'generate',lambda *a,**k:pytest.fail('Mismatched revision must not invoke provider'))
    assert client.post(url(analysis),json=body(analysis)).status_code==409


def test_performance_bad_mining_evidence_never_calls_provider(client,analysis,monkeypatch):
    from dataclasses import replace
    from application.application_service import ApplicationService
    original=ApplicationService.get_activity_performance
    def wrong(self,*args,**kwargs):
        view=original(self,*args,**kwargs)
        return replace(view,processing=replace(view.processing,outcome=replace(view.processing.outcome,mining_evidence_id='missing-evidence')))
    monkeypatch.setattr(ApplicationService,'get_activity_performance',wrong)
    monkeypatch.setattr(gateway,'generate',lambda *a,**k:pytest.fail('Invalid evidence must not invoke provider'))
    assert client.post(url(analysis),json=body(analysis)).status_code in (404,409)


def test_performance_missing_statistics_stays_null(client,analysis,monkeypatch):
    from dataclasses import replace
    from application.application_service import ApplicationService
    original=ApplicationService.get_activity_performance
    def unavailable(self,*args,**kwargs):
        view=original(self,*args,**kwargs)
        row=view.processing.activities[0]
        return replace(view,processing=replace(view.processing,activities=(replace(row,statistics=None),)))
    monkeypatch.setattr(ApplicationService,'get_activity_performance',unavailable)
    def fake(prompt,context,*,response_schema):
        row=next(f for f in context['facts'] if f.get('metric')=='processing_duration' and 'target' in f)
        assert row['mean_seconds'] is None and row['zero_count'] is None and row['positive_count'] is None
        return {'statements':[{'text':'Processing duration is unavailable for this activity.','fact_ids':[row['id']]}]},'mock-model'
    monkeypatch.setattr(gateway,'generate',fake)
    assert client.post(url(analysis),json=body(analysis)).status_code==200


# Header-only controlled experiment: same observations, non-canonical schema.
ALIASES = {'case_id': 'production_order', 'activity': 'operation_name', 'timestamp': 'finished_at', 'activity_instance_id': 'operation_instance', 'resource_id': 'machine_code', 'start_timestamp': 'started_at', 'queue_entry': 'queued_at'}


def alias_fixture():
    import hashlib
    from api.demo_ai_services import SYNTHETIC_SHA, SYNTHETIC_ALIAS_SHA
    raw = (Path(os.environ['P05_DEMO_DATA'])/'event_log.csv').read_bytes()
    assert hashlib.sha256(raw).hexdigest() == SYNTHETIC_SHA
    header, sep, rows = raw.partition(b'\n')
    assert header.decode().split(',') == list(ALIASES)
    variant = ','.join(ALIASES.values()).encode()+sep+rows
    assert hashlib.sha256(variant).hexdigest() == SYNTHETIC_ALIAS_SHA
    assert variant.partition(b'\n')[2] == rows
    return variant


def test_alias_mapping_suggestion(client, monkeypatch):
    p = upload(client, alias_fixture())
    expected = {k: ALIASES.get(k) for k in FIELDS}
    def fake(prompt, context):
        assert set(context) == {'columns', 'canonical_fields'}
        assert set(context['columns']) == set(ALIASES.values())
        assert not set(context['columns']) & set(FIELDS)
        return {'fields': expected}, 'mock-model'
    monkeypatch.setattr(gateway, 'generate', fake)
    r = ok(client.post(mapping_url(p), json=mapping_body(p)))
    assert r['fields'] == expected and r['status'] == 'suggestion_only'
    assert 'approval_ref' not in r and 'mapping_id' not in r


def test_alias_mutated_source_denied(client, monkeypatch):
    monkeypatch.setattr(gateway, 'generate', lambda *a, **k: pytest.fail('Unapproved source must not reach provider'))
    raw = alias_fixture()
    for changed in (raw.replace(b'Welding', b'Joining'), raw.replace(b'operation_name', b'operation_label', 1)):
        p = upload(client, changed)
        r = client.post(mapping_url(p), json=mapping_body(p))
        assert r.status_code == 403 and r.json()['code'] == 'AI_SOURCE_NOT_ALLOWED'


def test_alias_real_analysis_and_explanation(client, monkeypatch):
    import json
    from uuid import uuid4
    p = upload(client, alias_fixture())
    mapping = json.loads((Path(os.environ['P05_DEMO_DATA'])/'mapping.csv.json').read_text())
    mapping.update(input_sha256=p['input_sha256'], mapping_id='mapping-'+uuid4().hex, approval={'status':'proposed'})
    for key, spec in mapping['field_mapping'].items():
        spec['name'] = ALIASES[key]
    base = '/experimental/v1/datasets/'+p['dataset_id']
    d = ok(client.post(base+'/mapping/documents', json={'dataset':mapping_body(p)['dataset'], 'mapping':mapping}))
    s = execute(client, grant(client, base, approve(client, base, d)))
    assert (s['case_count'], s['event_count'], s['execution_status']) == (12,60,'completed')
    root = '/experimental/v1/analyses/'+s['analysis_id']
    q = {'result_revision':s['result_revision']}
    graph = ok(client.get(root+'/dfg', params=q))['dfg']
    assert {(e['source_activity'],e['target_activity'],e['count']) for e in graph['transitions']} == {('Cutting','Welding',12),('Welding','Inspection',12),('Inspection','Assembly',12),('Assembly','Packaging',12)}
    def fake(prompt, context, *, response_schema):
        facts = context['facts']
        p = next(f for f in facts if f.get('metric')=='processing_duration' and f.get('target')=='Inspection')
        q = next(f for f in facts if f.get('metric')=='queue_waiting_time' and f.get('target')=='Welding')
        assert p['mean_seconds']==1200 and q['mean_seconds']==165 and q['positive_count']==11
        l1 = next(f for f in facts if f.get('level')=='L1' and f.get('target')=='Welding → Inspection')
        l2 = next(f for f in facts if f.get('level')=='L2' and f.get('target')=='Welding')
        assert l1['mean_seconds']==1200 and l2['mean_seconds']==165
        assert all('evidence_ids' not in f for f in facts)
        return {'statements':[{'text':'Inspection has longer observed processing duration, while Welding has positive queue waiting evidence.','fact_ids':[p['id'],q['id']]}]}, 'mock-model'
    monkeypatch.setattr(gateway, 'generate', fake)
    r = ok(client.post(url(s), json=body(s)))
    assert r['result_revision']==s['result_revision'] and r['status']=='ai_interpretation'
