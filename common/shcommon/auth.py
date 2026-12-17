"""JWT validation and role checks (defence in depth: every service enforces the role matrix)."""
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime

import httpx
import jwt
from fastapi import Depends, Request

from . import context
from .config import settings
from .errors import Forbidden, Unauthorized
from .logging import log
from .metrics import audit_events, auth_failures

ROLES = ["patient", "receptionist", "doctor", "nurse", "lab_technician", "pharmacist",
         "billing_officer", "administrator", "sre", "system"]

_key_lock = threading.Lock()
_public_key: str | None = None
_key_fetched = 0.0


def _get_public_key() -> str:
    global _public_key, _key_fetched
    s = settings()
    if s.jwt_public_key:
        return s.jwt_public_key
    with _key_lock:
        if _public_key and time.time() - _key_fetched < 600:
            return _public_key
        try:
            r = httpx.get(f"{s.identity_url}/v1/auth/public-key", timeout=3)
            r.raise_for_status()
            _public_key, _key_fetched = r.json()["public_key_pem"], time.time()
        except Exception as exc:
            if not _public_key:
                raise Unauthorized("token validation key unavailable", code="CONFIG_ERROR") from exc
        return _public_key


@dataclass
class User:
    sub: str
    role: str
    patient_id: str | None = None
    doctor_id: str | None = None
    claims: dict = field(default_factory=dict)

    def is_staff(self) -> bool:
        return self.role not in ("patient",)


def decode_token(token: str) -> dict:
    s = settings()
    return jwt.decode(token, _get_public_key(), algorithms=["RS256"], audience=s.jwt_audience, issuer=s.jwt_issuer)


def _deny(reason: str, role: str, request: Request, status: str = "401") -> None:
    svc = settings().service_name
    auth_failures.labels(reason=reason, service=svc, role=role or "anonymous").inc()
    log("access.denied", 30, reason=reason, user_role=role or "anonymous",
        operation=f"{request.method} {request.url.path}", status=status, audit=True)


def current_user(request: Request) -> User:
    hdr = request.headers.get("authorization", "")
    if not hdr.lower().startswith("bearer "):
        _deny("missing_token", "", request)
        raise Unauthorized("missing bearer token")
    try:
        claims = decode_token(hdr[7:])
    except jwt.ExpiredSignatureError:
        _deny("expired_token", "", request)
        raise Unauthorized("token expired")
    except Unauthorized:
        raise
    except Exception:
        _deny("invalid_token", "", request)
        raise Unauthorized("invalid token")
    context.user_role.set(claims.get("role", ""))
    context.auth_header.set(hdr)
    return User(sub=claims["sub"], role=claims.get("role", ""), patient_id=claims.get("patient_id"),
                doctor_id=claims.get("doctor_id"), claims=claims)


def require_role(*roles: str):
    allowed = set(roles) | {"system"}

    def dep(request: Request, user: User = Depends(current_user)) -> User:
        if user.role not in allowed:
            _deny("role_forbidden", user.role, request, "403")
            raise Forbidden(f"role '{user.role}' may not perform this action")
        return user
    return dep


def check_patient_scope(user: User, patient_id: str, request: Request | None = None) -> None:
    """Patients may only touch their own records."""
    if user.role == "patient" and user.patient_id != patient_id:
        if request is not None:
            _deny("patient_scope", user.role, request, "403")
        raise Forbidden("patients may only access their own records")


def audit(action: str, resource: str, user: User, patient_ref: str | None = None, purpose: str = "care",
          session=None, outcome: str = "ok") -> None:
    """Append-only audit trail for restricted data: who (role + subject), what, when, why."""
    svc = settings().service_name
    hour = datetime.now().hour
    after_hours = "true" if hour < 7 or hour >= 21 else "false"
    audit_events.labels(service=svc, action=action, role=user.role, after_hours=after_hours).inc()
    log("audit." + action, audit=True, resource=resource, patient_ref=patient_ref, user_role=user.role,
        purpose=purpose, outcome=outcome)
    if session is not None:
        from .db import AuditLog
        session.add(AuditLog(actor_sub=user.sub, actor_role=user.role, action=action, resource=resource,
                             patient_ref=patient_ref, purpose=purpose, outcome=outcome))
