"""App factory: every service gets the same middleware, health, readiness, metrics and error model."""
import threading
import time
import uuid
from typing import Callable

from fastapi import FastAPI, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from . import context
from .config import settings
from .db import check_db, init_db, pool_stats

# kind -> fn(session, FailedWork) used by POST /v1/failed-work/{id}/redrive; services register their own kinds
REDRIVE: dict = {}
from .errors import install_handlers
from .events import start_event_workers
from .logging import log, setup_logging
from .metrics import http_duration, http_inflight, http_requests
from .telemetry import instrument_app, setup_telemetry

SKIP = {"/health", "/ready", "/metrics"}


def create_app(title: str, routers: list, handlers: dict | None = None, produce_events: bool = True,
               on_startup: list[Callable] | None = None, use_db: bool = True,
               extra_ready: list[Callable] | None = None) -> FastAPI:
    s = settings()
    setup_logging(s.service_name, s.log_level)
    setup_telemetry(s.service_name)
    app = FastAPI(title=title, version="1.0.0", docs_url="/docs", openapi_url="/openapi.json")
    install_handlers(app)

    @app.middleware("http")
    async def correlation_and_red(request: Request, call_next):
        cid = request.headers.get("x-correlation-id") or "c-" + uuid.uuid4().hex[:10]
        context.correlation_id.set(cid)
        context.auth_header.set(request.headers.get("authorization", ""))  # visible to threadpool endpoints
        path = request.url.path
        if path in SKIP:
            return await call_next(request)
        start = time.perf_counter()
        http_inflight.labels(service=s.service_name).inc()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["x-correlation-id"] = cid
            return response
        finally:
            route = request.scope.get("route")
            rpath = getattr(route, "path", "unmatched")
            dur = time.perf_counter() - start
            http_inflight.labels(service=s.service_name).dec()
            http_requests.labels(service=s.service_name, route=rpath, method=request.method, status=str(status)).inc()
            http_duration.labels(service=s.service_name, route=rpath, method=request.method).observe(dur)
            log("http.request", operation=f"{request.method} {rpath}", status=status,
                duration_ms=round(dur * 1000, 1), user_role=context.user_role.get() or None)

    @app.get("/health", include_in_schema=False)
    def health():
        return {"status": "ok", "service": s.service_name}

    @app.get("/ready", include_in_schema=False)
    def ready():
        checks = {}
        if use_db:
            check_db()
            checks["database"] = "ok"
        for fn in extra_ready or []:
            checks[fn.__name__] = fn()
        return {"status": "ready", "checks": checks}

    if use_db:
        from fastapi import Depends
        from sqlalchemy import select
        from .auth import current_user, require_role
        from .db import FailedWork, Outbox, get_session, session_scope
        from .errors import NotFound, ValidationFailed

        @app.get("/v1/failed-work", tags=["operations"], summary="Open follow-up items (dead letters, failed notifications, expired approvals)")
        def list_failed_work(include_resolved: bool = False, user=Depends(require_role("administrator", "sre"))):
            with session_scope() as db:
                q = select(FailedWork).order_by(FailedWork.id.desc()).limit(200)
                if not include_resolved:
                    q = q.where(FailedWork.resolved.is_(False))
                return [{"id": f.id, "kind": f.kind, "reference": f.reference, "error_code": f.error_code,
                         "resolved": f.resolved, "created_at": f.created_at.isoformat()} for f in db.execute(q).scalars()]

        @app.post("/v1/failed-work/{fid}/redrive", tags=["operations"], summary="Re-drive a failed item and mark it resolved")
        def redrive_failed_work(fid: int, user=Depends(require_role("administrator", "sre"))):
            with session_scope() as db:
                f = db.get(FailedWork, fid)
                if not f:
                    raise NotFound(f"failed work {fid} not found")
                if f.kind == "dead_letter":
                    env = f.payload or {}
                    if not env.get("event_id") or not env.get("event_type"):
                        raise ValidationFailed("malformed message cannot be replayed; fix the producer")
                    # back through the outbox: other subscribers skip it (idempotent), this one processes it again
                    if not db.get(Outbox, env["event_id"]):
                        db.add(Outbox(event_id=env["event_id"], event_type=env["event_type"], payload=env))
                elif f.kind in REDRIVE:
                    REDRIVE[f.kind](db, f)
                f.resolved = True
                log("failed_work.redriven", operation=f.kind, status="resolved")
                return {"id": f.id, "kind": f.kind, "resolved": True}

    @app.get("/metrics", include_in_schema=False)
    def metrics():
        pool_stats()
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    for r in routers:
        app.include_router(r)
    instrument_app(app)

    @app.on_event("startup")
    def _startup():
        if use_db:
            init_db()
        for fn in on_startup or []:
            fn()
        if use_db:
            start_event_workers(handlers, produce=produce_events)
        log("service.started")

    return app


def background(fn: Callable, interval: float, name: str) -> None:
    """Run fn every `interval` seconds in a daemon thread (schedulers, gauges)."""
    def loop():
        while True:
            try:
                fn()
            except Exception as exc:
                log("background.failed", 40, operation=name, exception=type(exc).__name__)
            time.sleep(interval)
    threading.Thread(target=loop, name=name, daemon=True).start()
