"""Application factory: wires settings, database, middleware and routes together."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.middleware.sessions import SessionMiddleware

from . import __version__, api, services, web
from .config import Settings
from .db import Base, ensure_sqlite_dir, make_engine, make_session_factory
from .deps import AdminRequired, LoginRequired
from .observability import ObservabilityMiddleware, metrics_response
from .security import TokenService
from .seed import seed_demo_data

log = logging.getLogger("eonify")

DESCRIPTION = """
Inventory and sales API for team **Eonify**.

1. Click **Authorize** and sign in with a username and password to get a token.
2. Cashiers can record sales. Admins also manage products, suppliers and stock.

Stock can never go below zero: every change runs as one atomic database update.
"""


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    engine = make_engine(settings.database_url)
    session_factory = make_session_factory(engine)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        ensure_sqlite_dir(settings.database_url)
        Base.metadata.create_all(engine)
        with session_factory() as db:
            services.ensure_users(db, settings)
            if settings.seed_demo_data and seed_demo_data(db, settings.tz):
                log.info("Loaded demo data: suppliers, products and a week of sales")
        log.info(
            "Eonify warehouse %s started on %s", __version__, engine.url.get_backend_name()
        )
        yield
        engine.dispose()

    app = FastAPI(
        title="Eonify Warehouse & Sales",
        version=__version__,
        description=DESCRIPTION,
        lifespan=lifespan,
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.tokens = TokenService(settings.secret_key, settings.token_ttl_minutes)

    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="eonify_session",
        max_age=settings.token_ttl_minutes * 60,
        same_site="lax",  # blocks cross-site form posts (CSRF) in modern browsers
        https_only=settings.secure_cookies,
    )
    app.add_middleware(ObservabilityMiddleware)  # added last = outermost, sees every request

    @app.exception_handler(services.DomainError)
    async def domain_error(_: Request, exc: services.DomainError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=exc.status_code)

    @app.exception_handler(LoginRequired)
    async def login_required(request: Request, _: LoginRequired) -> RedirectResponse:
        target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        return RedirectResponse(f"/login?next={quote(target)}", status_code=303)

    @app.exception_handler(AdminRequired)
    async def admin_required(request: Request, exc: AdminRequired) -> Response:
        return web.render(
            request,
            "error.html",
            status_code=403,
            user=exc.user,
            title="Admins only",
            message="Ask an admin to do this, or sign in with an admin account.",
        )

    @app.get("/health", tags=["ops"], summary="Liveness: the process is up")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/ready", tags=["ops"], summary="Readiness: the database answers")
    def ready() -> JSONResponse:
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except Exception:
            log.exception("Readiness check failed: database unreachable")
            return JSONResponse({"status": "unavailable", "database": "down"}, status_code=503)
        return JSONResponse({"status": "ok", "database": "up"})

    @app.get("/metrics", include_in_schema=False)
    def metrics() -> Response:
        return metrics_response()

    app.include_router(api.router)
    app.include_router(web.router)
    app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
    return app


app = create_app()
