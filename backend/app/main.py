from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.api import (
    routes_auth,
    routes_campaigns,
    routes_dashboard,
    routes_drafts,
    routes_icps,
    routes_lists,
    routes_opportunities,
    routes_reference,
    routes_replies,
    routes_sending,
)
from app.core.config import get_settings
from app.core.db import dispose_engines, system_session
from app.core.logging import configure_logging


@asynccontextmanager
async def lifespan(_: FastAPI):
    s = get_settings()
    configure_logging(s.log_level, json=s.env == "prod")
    yield
    await dispose_engines()


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(
        title="WIND ERP – Prospecting module",
        version="0.1.0",
        description="ICP-driven prospect search, enrichment, scoring and lead lists.",
        lifespan=lifespan,
        openapi_url="/api/openapi.json",
        docs_url="/api/docs",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=s.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    for r in (
        routes_auth,
        routes_campaigns,
        routes_dashboard,
        routes_reference,
        routes_replies,
        routes_opportunities,
        routes_icps,
        routes_lists,
        routes_drafts,
        routes_sending,
    ):
        app.include_router(r.router, prefix="/api/v1")

    @app.get("/healthz", tags=["ops"])
    async def healthz() -> dict:
        return {"status": "ok"}

    @app.get("/readyz", tags=["ops"])
    async def readyz() -> dict:
        async with system_session() as session:
            await session.execute(text("SELECT 1"))
        return {"status": "ready"}

    return app


app = create_app()
