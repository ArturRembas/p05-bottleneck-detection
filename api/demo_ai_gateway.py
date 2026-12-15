"""Bounded Gemini gateway for the explicitly authorized synthetic demonstration."""
import json
import logging
import os
from pathlib import Path
from urllib.request import Request, urlopen, HTTPRedirectHandler, build_opener
from urllib.error import HTTPError, URLError

ALLOWED_MODELS = frozenset({
    'gemini-3.8-flash',
    'gemini-3.6-flash',
    'gemini-3.5-flash-lite',
})

MODEL = os.environ.get(
    'P05_GEMINI_MODEL', 'gemini-3.8-flash'
)

if MODEL not in ALLOWED_MODELS:
    raise RuntimeError('Unsupported Gemini model configuration')

PROMPT_VERSION = 'p05-demo-ai-0.1.2'
logger = logging.getLogger('uvicorn.error')
MAX_RESPONSE = 128 * 1024

class ProviderError(Exception):
    def __init__(self, code, status):
        self.code, self.status = code, status
        super().__init__(code)

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def generate(instruction, context, *, response_schema=None):
    """One call, no automatic retries, no raw provider errors or credentials returned."""
    try:
        key = Path(os.environ.get('P05_GEMINI_KEY_FILE', '/run/secrets/p05-gemini.key')).read_text().strip()
    except OSError:
        raise ProviderError('AI_NOT_CONFIGURED', 503) from None
    if not key:
        raise ProviderError('AI_NOT_CONFIGURED', 503)
    payload = {'systemInstruction': {'parts': [{'text': instruction}]},
               'contents': [{'role': 'user', 'parts': [{'text': json.dumps(context, ensure_ascii=False, allow_nan=False)}]}],
               'generationConfig': {'temperature': 0.1, 'maxOutputTokens': 2048,
                                    'responseMimeType': 'application/json'}}
    if response_schema is not None:
        payload['generationConfig']['responseJsonSchema'] = response_schema
    raw = json.dumps(payload).encode('utf-8')
    if len(raw) > 32768:
        raise ProviderError('AI_CONTEXT_TOO_LARGE', 422)
    req = Request('https://generativelanguage.googleapis.com/v1beta/models/'+MODEL+':generateContent',
                  data=raw, headers={'Content-Type':'application/json','x-goog-api-key':key}, method='POST')
    try:
        with build_opener(NoRedirect()).open(req, timeout=60) as response:
            data = response.read(MAX_RESPONSE+1)
    except HTTPError as exc:
        logger.warning("Gemini provider HTTP status: %d", exc.code)
        raise ProviderError('AI_PROVIDER_RATE_LIMIT' if exc.code==429 else 'AI_PROVIDER_REQUEST_FAILED', 503 if exc.code==429 else 502) from None
    except (OSError, URLError, TimeoutError):
        raise ProviderError('AI_PROVIDER_UNAVAILABLE', 503) from None
    try:
        if len(data)>MAX_RESPONSE: raise ValueError()
        response=json.loads(data)
        candidates=response['candidates']
        if len(candidates)!=1 or candidates[0]['finishReason']!='STOP': raise ValueError()
        text=''.join(p.get('text','') for p in candidates[0]['content']['parts'] if not p.get('thought'))
        value=json.loads(text)
        version=response.get('modelVersion',MODEL)
        if not isinstance(version,str) or len(version)>128: raise ValueError()
        return value,version
    except (ValueError, KeyError, TypeError, AttributeError, IndexError):
        raise ProviderError('AI_INVALID_PROVIDER_RESPONSE',502) from None
