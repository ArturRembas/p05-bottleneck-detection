"""Opt-in AI extension; owns an independent local demo application."""
from fastapi import FastAPI
from api.local_demo_server import create_demo_app
from api.demo_ai_services import router


def create_ai_app() -> FastAPI:
    application = create_demo_app()
    application.include_router(router)
    return application


app = create_ai_app()
