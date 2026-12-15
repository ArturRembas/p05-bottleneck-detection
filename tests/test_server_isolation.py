"""Regression for shared application mutation (PR #25, REV-25-09)."""
import pytest
from fastapi.testclient import TestClient
from api.main import app as public_app
from api.experimental_workflow import app as workflow_app, create_experimental_app
from api.local_demo_server import app as demo_app, create_demo_app
from api.local_ai_server import app as ai_app, create_ai_app
from api.local_dashboard_server import app as dashboard_app, create_dashboard_app
from api.dependencies import get_analysis_service, get_trusted_context

FACTORIES = (create_experimental_app, create_demo_app, create_ai_app, create_dashboard_app)
DEMO_FACTORIES = FACTORIES[1:]
APPS = (public_app, workflow_app, demo_app, ai_app, dashboard_app)
DFG = '/experimental/v1/analyses/not-a-real-analysis/dfg'
QUERY = {'result_revision': 'not-a-real-revision'}
TOKEN = 'local-test-' + 'x' * 32
AI_PATHS = {
    '/experimental/v1/ai/datasets/{dataset_id}/mapping-suggestion',
    '/experimental/v1/ai/analyses/{analysis_id}/explanation',
}
DASHBOARD_PATHS = {
    '/experimental/v1/analyses/{analysis_id}/activity-performance',
    '/experimental/v1/analyses/{analysis_id}/cases',
    '/experimental/v1/analyses/{analysis_id}/cases/detail',
}


def test_module_application_identity_and_override_isolation():
    assert len({id(app) for app in APPS}) == len(APPS)
    assert len({id(app.router) for app in APPS}) == len(APPS)
    assert len({id(app.dependency_overrides) for app in APPS}) == len(APPS)


@pytest.mark.parametrize('factory', FACTORIES)
def test_factory_returns_fresh_application(factory):
    first, second = factory(), factory()
    assert first is not second
    assert first.router is not second.router
    assert first.dependency_overrides is not second.dependency_overrides
    first.dependency_overrides[get_analysis_service] = lambda: None
    assert get_analysis_service not in second.dependency_overrides
    assert first.openapi() is not second.openapi()


def test_route_and_openapi_isolation():
    public, workflow, demo, ai, dashboard = [set(app.openapi()['paths']) for app in APPS]
    assert not any(path.startswith('/experimental/') for path in public)
    assert '/api/v1/datasets/upload' in workflow
    assert '/experimental/v1/analyses/{analysis_id}/dfg' in workflow
    assert '/health' not in workflow
    assert not workflow & (AI_PATHS | DASHBOARD_PATHS)
    assert demo == workflow | {'/health'}
    assert ai == demo | AI_PATHS
    assert dashboard == ai | DASHBOARD_PATHS


def test_unconfigured_workflow_after_importing_all_servers(monkeypatch):
    monkeypatch.delenv('P05_DEMO_TOKEN', raising=False)
    with TestClient(workflow_app) as client:
        response = client.get(DFG, params=QUERY)
        assert response.status_code == 501
        assert response.json()['code'] == 'SERVICE_NOT_IMPLEMENTED'
        assert client.get('/health').status_code == 404
        assert client.get('/experimental/v1/analyses/a/cases').status_code == 404
        assert client.post('/experimental/v1/ai/analyses/a/explanation', json={}).status_code == 404


@pytest.mark.parametrize('factory', DEMO_FACTORIES)
@pytest.mark.parametrize('token', [None, 'short'])
def test_demo_startup_rejects_missing_or_short_token(factory, token, monkeypatch):
    if token is None:
        monkeypatch.delenv('P05_DEMO_TOKEN', raising=False)
    else:
        monkeypatch.setenv('P05_DEMO_TOKEN', token)
    with pytest.raises(RuntimeError, match='A local demo token of at least 32 characters is required'):
        with TestClient(factory()):
            pytest.fail('Unprotected demo must not start')


@pytest.mark.parametrize('factory', DEMO_FACTORIES)
def test_demo_authentication_and_lifespan_overrides(factory, monkeypatch):
    monkeypatch.setenv('P05_DEMO_TOKEN', TOKEN)
    app = factory()
    before = dict(workflow_app.dependency_overrides)
    with TestClient(app) as client:
        assert client.get('/health').status_code == 200
        assert client.get(DFG, params=QUERY).status_code == 401
        assert client.get(DFG, params=QUERY, headers={'Authorization': 'Bearer wrong'}).status_code == 401
        assert get_analysis_service in app.dependency_overrides
        assert get_trusted_context in app.dependency_overrides
        assert workflow_app.dependency_overrides == before
    assert get_analysis_service not in app.dependency_overrides
    assert get_trusted_context not in app.dependency_overrides
    assert workflow_app.dependency_overrides == before


def test_active_demo_lifespans_are_independent(monkeypatch):
    monkeypatch.setenv('P05_DEMO_TOKEN', TOKEN)
    first, second = create_demo_app(), create_dashboard_app()
    with TestClient(first):
        first_service = first.dependency_overrides[get_analysis_service]()
        with TestClient(second):
            second_service = second.dependency_overrides[get_analysis_service]()
            assert first_service is not second_service
            assert first.dependency_overrides[get_analysis_service]() is first_service
        assert first.dependency_overrides[get_analysis_service]() is first_service
        assert not second.dependency_overrides
    assert not first.dependency_overrides
