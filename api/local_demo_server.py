"""Single-user local integration server; not production authentication."""
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import os
import secrets
from uuid import uuid4

from fastapi import FastAPI, Header
from api.main import APIError
from api.experimental_workflow import create_experimental_app
from api.dependencies import get_analysis_service, get_trusted_context
from application.application_service import create_demo_runtime
from application.application_service_protocol import ActorContext
from application.authorization import Action, Session
from core.ingestion.source_reader import SourceReaderRegistry
from core.ingestion.csv_reader import CsvReader
from core.ingestion.xes_reader import XesReader
from core.models.common import SourceFormat

@asynccontextmanager
async def lifespan(app):
    token = os.environ.get('P05_DEMO_TOKEN', '')
    if len(token) < 32:
        raise RuntimeError('A local demo token of at least 32 characters is required.')
    runtime = create_demo_runtime(source_readers=SourceReaderRegistry({
        SourceFormat.CSV: CsvReader(), SourceFormat.XES: XesReader(),
    }), owner_provisioning=True)
    actor, session = 'local-demo-human', uuid4().hex
    runtime.administration.provision_session(Session(
        actor_ref=actor, actor_kind='human', authentication_ref=session,
        expires_at=datetime.now(timezone.utc)+timedelta(hours=8),
    ))
    runtime.administration.allow(actor, 'human', Action.REGISTER_DATASET, None)
    def trusted_context(authorization: str | None = Header(default=None)):
        expected = ('Bearer '+token).encode('utf-8')
        if not secrets.compare_digest((authorization or '').encode('utf-8'), expected):
            raise APIError(401, 'AUTHENTICATION_REQUIRED', 'Valid local demo credential required.')
        return ActorContext(actor_ref=actor, actor_kind='human',
                            authentication_ref=session, request_id=uuid4().hex)
    app.dependency_overrides[get_analysis_service] = lambda: runtime.service
    app.dependency_overrides[get_trusted_context] = trusted_context
    try:
        yield
    finally:
        app.dependency_overrides.pop(get_analysis_service, None)
        app.dependency_overrides.pop(get_trusted_context, None)

def health():
    return {'status': 'ok', 'component': 'p05-local-integration', 'mode': 'single-user-demo'}


def create_demo_app() -> FastAPI:
    """Create a fresh local demo with its own authenticated runtime."""
    application = create_experimental_app(lifespan=lifespan)
    application.add_api_route('/health', health, methods=['GET'])
    return application


app = create_demo_app()
