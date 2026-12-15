"""Opt-in dashboard extension; owns an independent AI-enabled application."""
from fastapi import FastAPI
from api.local_ai_server import create_ai_app
from api.dashboard_queries import router


def create_dashboard_app() -> FastAPI:
    application = create_ai_app()
    application.include_router(router)
    return application


app = create_dashboard_app()
