"""API gateway: single public entry point. Routes /api/<service>/... to internal services, validates
JWTs, applies rate and size limits, adds correlation ids and the gateway.request span, serves the web UI."""
import os
import time
from collections import defaultdict

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from opentelemetry.propagate import inject
from prometheus_client import Counter

from shcommon import context
from shcommon.app import create_app
from shcommon.auth import decode_token
from shcommon.config import svc_url
from shcommon.logging import log
from shcommon.metrics import auth_failures
from shcommon.telemetry import tracer

UPSTREAMS = ["identity", "patient", "doctor-staff", "appointment", "emr", "lab", "pharmacy", "billing", "bed-ward",
             "notification", "agents"]
AGENTS_URL = os.environ.get("AGENTS_URL", "http://orchestrator:8000")
PUBLIC = {("identity", "/v1/auth/login"), ("identity", "/v1/auth/demo-users"), ("identity", "/v1/auth/public-key"),
          ("identity", "/v1/roles"), ("doctor-staff", "/v1/departments"), ("doctor-staff", "/v1/doctors")}
BLOCKED_PREFIXES = {("notification", "/v1/alerts/webhook")}
MAX_BODY = 1_000_000
RATE = float(os.environ.get("RATE_LIMIT_RPS", "30"))
BURST = float(os.environ.get("RATE_LIMIT_BURST", "60"))
WEB_DIR = os.environ.get("WEB_DIR", "/srv/web")

gw_requests = Counter("sh_gateway_requests_total", "Gateway requests", ["upstream", "status", "role"])
rate_limited = Counter("sh_gateway_rate_limited_total", "Requests rejected by rate limit", ["role"])
_buckets: dict = defaultdict(lambda: [BURST, time.monotonic()])
client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=3.0))


def _allow(key: str) -> bool:
    tokens, last = _buckets[key]
    now = time.monotonic()
    tokens = min(BURST, tokens + (now - last) * RATE)
    if tokens < 1:
        _buckets[key] = [tokens, now]
        return False
    _buckets[key] = [tokens - 1, now]
    return True


def _err(code: str, msg: str, status: int) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": msg, "correlation_id": context.correlation_id.get()}}, status_code=status)


router = APIRouter()


@router.get("/api/platform/health")
async def platform_health():
    out = {}
    for u in UPSTREAMS:
        base = AGENTS_URL if u == "agents" else svc_url(u)
        try:
            r = await client.get(base + "/ready", timeout=3)
            out[u] = "ready" if r.status_code == 200 else f"not ready ({r.status_code})"
        except Exception:
            out[u] = "unreachable"
    return {"services": out, "grafana_url": os.environ.get("GRAFANA_PUBLIC_URL", "")}


@router.api_route("/api/{upstream}/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def proxy(upstream: str, path: str, request: Request):
    path = "/" + path
    role = "anonymous"
    with tracer.start_as_current_span("gateway.request", attributes={"route": f"/api/{upstream}", "upstream": upstream}) as span:
        if upstream not in UPSTREAMS:
            return _err("NOT_FOUND", "unknown API", 404)
        if any(path.startswith(p) for u, p in BLOCKED_PREFIXES if u == upstream):
            return _err("AUTH_FORBIDDEN", "internal endpoint", 403)
        if int(request.headers.get("content-length") or 0) > MAX_BODY:
            return _err("VALIDATION_ERROR", "request too large", 413)
        auth = request.headers.get("authorization", "")
        if (upstream, path) not in PUBLIC:
            if not auth.lower().startswith("bearer "):
                auth_failures.labels(reason="missing_token", service="gateway", role="anonymous").inc()
                log("access.denied", 30, reason="missing_token", operation=f"{request.method} /api/{upstream}", status=401, audit=True)
                gw_requests.labels(upstream=upstream, status="401", role=role).inc()
                return _err("AUTH_INVALID", "missing bearer token", 401)
            try:
                claims = decode_token(auth[7:])
                role = claims.get("role", "unknown")
            except Exception as exc:
                reason = "expired_token" if "xpired" in type(exc).__name__ else "invalid_token"
                auth_failures.labels(reason=reason, service="gateway", role="anonymous").inc()
                log("access.denied", 30, reason=reason, operation=f"{request.method} /api/{upstream}", status=401, audit=True)
                gw_requests.labels(upstream=upstream, status="401", role=role).inc()
                return _err("AUTH_INVALID", "invalid or expired token", 401)
        span.set_attribute("role", role)
        client_key = f"{role}:{request.headers.get('x-forwarded-for', request.client.host if request.client else '-')}"
        if not _allow(client_key):
            rate_limited.labels(role=role).inc()
            gw_requests.labels(upstream=upstream, status="429", role=role).inc()
            return _err("RATE_LIMITED", "too many requests", 429)
        base = AGENTS_URL if upstream == "agents" else svc_url(upstream)
        headers = {k: v for k, v in request.headers.items() if k.lower() in ("authorization", "content-type", "accept")}
        headers["x-correlation-id"] = context.correlation_id.get()
        headers["x-forwarded-for"] = request.client.host if request.client else ""
        inject(headers)
        try:
            r = await client.request(request.method, base + path, params=request.query_params, content=await request.body(),
                                     headers=headers)
        except httpx.TimeoutException:
            gw_requests.labels(upstream=upstream, status="504", role=role).inc()
            return _err("DEP_TIMEOUT", f"{upstream} timed out", 504)
        except httpx.TransportError:
            gw_requests.labels(upstream=upstream, status="503", role=role).inc()
            return _err("DEP_UNAVAILABLE", f"{upstream} unavailable", 503)
        span.set_attribute("status", r.status_code)
        gw_requests.labels(upstream=upstream, status=str(r.status_code), role=role).inc()
        out_headers = {k: v for k, v in r.headers.items() if k.lower() in ("content-type", "content-disposition")}
        out_headers["x-correlation-id"] = context.correlation_id.get()
        return Response(r.content, status_code=r.status_code, headers=out_headers)


app = create_app("Smart Hospital API Gateway", [router], use_db=False)

if os.path.isdir(WEB_DIR):
    app.mount("/assets", StaticFiles(directory=WEB_DIR), name="assets")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(os.path.join(WEB_DIR, "index.html"))
