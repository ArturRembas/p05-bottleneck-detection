"""Local provider-contract tests. No network or real credential required."""
import io
import json
from urllib.error import HTTPError
import pytest
from api import demo_ai_gateway as g

class Response(io.BytesIO):
    pass

def test_gateway_json_and_secret_header(monkeypatch,tmp_path):
    key=tmp_path/'key'; key.write_text('test-key')
    monkeypatch.setenv('P05_GEMINI_KEY_FILE',str(key))
    captured={}
    class Opener:
        def open(self,request,timeout):
            captured.update(url=request.full_url, headers=dict(request.header_items()),payload=json.loads(request.data),timeout=timeout)
            return Response(json.dumps({'modelVersion':g.MODEL,'candidates':[{'finishReason':'STOP','content':{'parts':[{'thought':True,'text':'ignored'},{'text':'{"fields": {}}'}]}}]}).encode())
    monkeypatch.setattr(g,'build_opener',lambda *args:Opener())
    result,model=g.generate('test instruction',{'columns':['activity']})
    assert result=={'fields':{}} and model==g.MODEL
    assert 'test-key' not in captured['url'] and 'test-key' not in json.dumps(captured['payload'])
    assert any(k.lower()=='x-goog-api-key' and v=='test-key' for k,v in captured['headers'].items())
    assert captured['timeout']==60

def test_missing_key(monkeypatch,tmp_path):
    monkeypatch.setenv('P05_GEMINI_KEY_FILE',str(tmp_path/'missing'))
    with pytest.raises(g.ProviderError,match='AI_NOT_CONFIGURED'): g.generate('test',{})

@pytest.mark.parametrize('status,code',[(429,'AI_PROVIDER_RATE_LIMIT'),(400,'AI_PROVIDER_REQUEST_FAILED')])
def test_provider_error(monkeypatch,tmp_path,status,code):
    key=tmp_path/'key'; key.write_text('test-key'); monkeypatch.setenv('P05_GEMINI_KEY_FILE',str(key))
    class Opener:
        def open(self,request,timeout): raise HTTPError(request.full_url,status,'secret detail',{},None)
    monkeypatch.setattr(g,'build_opener',lambda *args:Opener())
    with pytest.raises(g.ProviderError,match=code) as exc: g.generate('test',{})
    assert 'secret detail' not in str(exc.value)

def test_malformed_provider_output(monkeypatch,tmp_path):
    key=tmp_path/'key'; key.write_text('test-key'); monkeypatch.setenv('P05_GEMINI_KEY_FILE',str(key))
    class Opener:
        def open(self,request,timeout): return Response(b'{"candidates":[]}')
    monkeypatch.setattr(g,'build_opener',lambda *args:Opener())
    with pytest.raises(g.ProviderError,match='AI_INVALID_PROVIDER_RESPONSE'): g.generate('test',{})


def test_structured_schema_forwarded(monkeypatch,tmp_path):
    key=tmp_path/'key'; key.write_text('test-key')
    monkeypatch.setenv('P05_GEMINI_KEY_FILE',str(key))
    schema={'type':'object','properties':{'statements':{'type':'array','items':{'type':'string'}}},'required':['statements']}
    class Opener:
        def open(self,request,timeout):
            config=json.loads(request.data)['generationConfig']
            assert config['responseJsonSchema']==schema
            assert config['responseMimeType']=='application/json'
            return Response(json.dumps({'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':'{"statements": []}'}]}}]}).encode())
    monkeypatch.setattr(g,'build_opener',lambda *args:Opener())
    assert g.generate('test',{},response_schema=schema)[0]=={'statements':[]}
