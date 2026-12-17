"""Resilient service-to-service HTTP: timeout, retry with backoff (idempotent calls only),
circuit breaker per target, and propagation of auth, correlation id and trace context."""
import threading
import time

import httpx
from opentelemetry.propagate import inject

from . import context
from .config import settings, svc_url
from .errors import AppError, DependencyError
from .logging import log
from .metrics import circuit_events, circuit_state, dep_calls, dep_duration


class CircuitBreaker:
    def __init__(self, target: str, threshold: int = 5, reset_after: float = 20.0):
        self.target, self.threshold, self.reset_after = target, threshold, reset_after
        self.failures, self.opened_at, self.lock = 0, 0.0, threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            if self.failures < self.threshold:
                return True
            if time.time() - self.opened_at > self.reset_after:  # half-open trial
                return True
            return False

    def success(self) -> None:
        with self.lock:
            if self.failures >= self.threshold:
                circuit_events.labels(service=settings().service_name, target=self.target, state="closed").inc()
                circuit_state.labels(service=settings().service_name, target=self.target).set(0)
            self.failures = 0

    def failure(self) -> None:
        with self.lock:
            self.failures += 1
            if self.failures == self.threshold or (self.failures > self.threshold and
                                                   time.time() - self.opened_at > self.reset_after):
                self.opened_at = time.time()
                circuit_events.labels(service=settings().service_name, target=self.target, state="open").inc()
                circuit_state.labels(service=settings().service_name, target=self.target).set(1)
                log("circuit.opened", 30, target=self.target)


_breakers: dict[str, CircuitBreaker] = {}
_client = httpx.Client(timeout=httpx.Timeout(5.0, connect=2.0))


def _breaker(target: str) -> CircuitBreaker:
    if target not in _breakers:
        _breakers[target] = CircuitBreaker(target)
    return _breakers[target]


def call(target: str, method: str, path: str, *, json=None, params=None, token: str | None = None,
         retries: int | None = None, timeout: float = 5.0):
    """Call another service. Returns parsed JSON. Raises AppError mapped from the response."""
    svc = settings().service_name
    br = _breaker(target)
    if not br.allow():
        dep_calls.labels(service=svc, target=target, outcome="circuit_open").inc()
        raise DependencyError(f"{target} unavailable (circuit open)", code="DEP_UNAVAILABLE")
    headers = {"x-correlation-id": context.correlation_id.get()}
    inject(headers)  # W3C traceparent, so the callee continues this trace
    auth = token or context.auth_header.get()
    if auth:
        headers["authorization"] = auth if auth.lower().startswith("bearer ") else f"Bearer {auth}"
    idempotent = method.upper() in ("GET", "PUT", "DELETE", "HEAD")
    attempts = (retries if retries is not None else (3 if idempotent else 1))
    last: Exception | None = None
    for i in range(attempts):
        start = time.perf_counter()
        try:
            r = _client.request(method, svc_url(target) + path, json=json, params=params, headers=headers, timeout=timeout)
            dep_duration.labels(service=svc, target=target).observe(time.perf_counter() - start)
            if r.status_code >= 500:
                raise httpx.HTTPStatusError("server error", request=r.request, response=r)
            br.success()
            dep_calls.labels(service=svc, target=target, outcome=str(r.status_code)).inc()
            if r.status_code >= 400:
                err = (r.json().get("error") or {}) if r.headers.get("content-type", "").startswith("application/json") else {}
                raise AppError(err.get("message", r.text[:200]), code=err.get("code", "DEP_ERROR"), status=r.status_code)
            return r.json() if r.content else None
        except AppError:
            raise
        except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError) as exc:
            last = exc
            br.failure()
            outcome = "timeout" if isinstance(exc, httpx.TimeoutException) else "error"
            dep_calls.labels(service=svc, target=target, outcome=outcome).inc()
            if i < attempts - 1:
                time.sleep(0.2 * (2 ** i))
    code = "DEP_TIMEOUT" if isinstance(last, httpx.TimeoutException) else "DEP_UNAVAILABLE"
    log("dependency.failed", 40, target=target, error_code=code)
    raise DependencyError(f"{target} call failed", code=code)


_svc_token = {"token": None, "exp": 0.0}


def service_token() -> str:
    """Token for background work (event-triggered agents/consumers) using the 'system' service account."""
    s = settings()
    if _svc_token["token"] and time.time() < _svc_token["exp"] - 60:
        return _svc_token["token"]
    r = _client.post(f"{s.identity_url}/v1/auth/login", json={"username": s.service_user, "password": s.service_password}, timeout=5)
    r.raise_for_status()
    body = r.json()
    _svc_token.update(token=body["access_token"], exp=time.time() + body.get("expires_in", 900))
    return _svc_token["token"]
