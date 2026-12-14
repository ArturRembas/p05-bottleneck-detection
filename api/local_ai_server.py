"""Opt-in AI extension of the unchanged local deterministic server."""
from api.local_demo_server import app
from api.demo_ai_services import router
app.include_router(router)
