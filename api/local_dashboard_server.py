"""Opt-in dashboard extension of the existing local AI server."""
from api.local_ai_server import app
from api.dashboard_queries import router
app.include_router(router)
