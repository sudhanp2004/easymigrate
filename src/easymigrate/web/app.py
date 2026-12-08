"""The hosted app factory: `uvicorn easymigrate.web.app:create_web_app --factory`."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI

from easymigrate.core import registry
from easymigrate.web import background, errors, logging_setup, middleware, routes, static_site
from easymigrate.web.context import HEAVY_SLOT_TTL, AppContext, ScanSlots
from easymigrate.web.settings import WebSettings
from easymigrate.web.store import MemoryStore, PostgresStore, Store
from easymigrate.web.workspaces import WorkspaceManager

log = logging.getLogger("easymigrate.web")


def _store_for(settings: WebSettings) -> Store:
    if settings.database_url:
        return PostgresStore(settings.database_url)
    log.warning("DATABASE_URL is not set: workspaces live in memory only")
    return MemoryStore()


def build_context(
    settings: WebSettings, store: Store | None, source: Any, operator: Any
) -> AppContext:
    manager = WorkspaceManager(store if store is not None else _store_for(settings), settings)
    if operator is None and settings.gcp_master_key and settings.gcp_operator_project:
        operator = registry.gcp_operator(settings.gcp_master_key, settings.gcp_operator_project)
    if operator is not None:
        manager.on_delete = operator.delete_service_account
    return AppContext(
        settings=settings,
        manager=manager,
        source=source if source is not None else registry.source_for("aws"),
        slots=ScanSlots(settings.max_concurrent_scans),
        heavy=ScanSlots(1, HEAVY_SLOT_TTL),
        operator=operator,
    )


def create_web_app(
    settings: WebSettings | None = None,
    store: Store | None = None,
    source: Any = None,
    operator: Any = None,
) -> FastAPI:
    settings = settings or WebSettings.from_env()
    logging_setup.configure()
    ctx = build_context(settings, store, source, operator)
    app = FastAPI(
        title="EasyMigrate",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=background.lifespan(ctx),
    )
    app.state.ctx = ctx
    # Handy for tests and for operators poking at a running app.
    app.state.manager, app.state.slots = ctx.manager, ctx.slots
    app.state.heavy, app.state.operator = ctx.heavy, ctx.operator
    middleware.install(app, settings)
    errors.install(app)
    routes.register(app)
    if settings.static_dir is not None:
        static_site.install(app, settings.static_dir)
    return app
