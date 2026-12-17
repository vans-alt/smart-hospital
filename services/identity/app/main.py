"""Identity and Access service: sign-in, RS256 token issue, roles, access audit (IAM-1)."""
import os
import time
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from shcommon.app import create_app
from shcommon.auth import ROLES, User, audit, current_user, require_role
from shcommon.config import settings
from shcommon.db import Base, Mapped, String, Text, mapped_column, session_scope, get_session, new_id
from shcommon.errors import Conflict, Unauthorized
from shcommon.logging import log
from shcommon.metrics import logins

TOKEN_MINUTES = int(os.environ.get("TOKEN_MINUTES", "30"))
DEMO_PASSWORD = os.environ.get("DEMO_PASSWORD", "Passw0rd!")


class UserRow(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(32))
    display_name: Mapped[str] = mapped_column(String(64))
    patient_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    doctor_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    disabled: Mapped[bool] = mapped_column(default=False)


class SigningKey(Base):
    __tablename__ = "signing_key"
    id: Mapped[int] = mapped_column(primary_key=True)
    private_pem: Mapped[str] = mapped_column(Text)
    public_pem: Mapped[str] = mapped_column(Text)


KEYS: dict = {}

# Synthetic demo users for every persona (case study Phase 4.2). Patient/doctor ids match the seeds
# in the patient and doctor-staff services.
SEED_USERS = [
    ("patient1", "patient", "Asha (patient)", "P-1001", None),
    ("patient2", "patient", "Ravi (patient)", "P-1002", None),
    ("reception1", "receptionist", "Front desk", None, None),
    ("doctor1", "doctor", "Dr. Mehta (Dermatology)", None, "D-201"),
    ("doctor2", "doctor", "Dr. Rao (General Medicine)", None, "D-101"),
    ("doctor3", "doctor", "Dr. Iyer (Cardiology)", None, "D-301"),
    ("nurse1", "nurse", "Nurse Kavya", None, None),
    ("labtech1", "lab_technician", "Lab technician", None, None),
    ("pharma1", "pharmacist", "Pharmacist", None, None),
    ("billing1", "billing_officer", "Billing officer", None, None),
    ("admin1", "administrator", "Hospital administrator", None, None),
    ("sre1", "sre", "On-call SRE", None, None),
]


def _hash(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt(rounds=10)).decode()


def startup() -> None:
    with session_scope() as s:
        key = s.get(SigningKey, 1)
        if key is None:
            pem = os.environ.get("JWT_PRIVATE_KEY")
            priv = (serialization.load_pem_private_key(pem.encode(), None) if pem
                    else rsa.generate_private_key(public_exponent=65537, key_size=2048))
            key = SigningKey(id=1,
                             private_pem=priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                            serialization.NoEncryption()).decode(),
                             public_pem=priv.public_key().public_bytes(serialization.Encoding.PEM,
                                                                       serialization.PublicFormat.SubjectPublicKeyInfo).decode())
            s.add(key)
        KEYS.update(private=key.private_pem, public=key.public_pem)
        if not s.execute(select(UserRow).limit(1)).first():
            h = _hash(DEMO_PASSWORD)
            for i, (u, role, name, pid, did) in enumerate(SEED_USERS):
                s.add(UserRow(id=f"U-{1000 + i}", username=u, password_hash=h, role=role, display_name=name,
                              patient_id=pid, doctor_id=did))
        svc_user, svc_pw = os.environ.get("SERVICE_USER", "svc-system"), os.environ.get("SERVICE_PASSWORD")
        if svc_pw and not s.execute(select(UserRow).where(UserRow.username == svc_user)).first():
            s.add(UserRow(id="U-SYSTEM", username=svc_user, password_hash=_hash(svc_pw), role="system",
                          display_name="Platform service account"))


router = APIRouter(prefix="/v1")


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


@router.post("/auth/login")
def login(body: LoginIn, request: Request, s=Depends(get_session)):
    row = s.execute(select(UserRow).where(UserRow.username == body.username)).scalar_one_or_none()
    if not row or row.disabled or not bcrypt.checkpw(body.password.encode(), row.password_hash.encode()):
        logins.labels(outcome="failed", role=row.role if row else "unknown").inc()
        log("auth.login_failed", 30, reason="bad_credentials", audit=True)
        time.sleep(0.2)
        raise Unauthorized("invalid username or password")
    now = datetime.now(timezone.utc)
    claims = {"sub": row.id, "role": row.role, "iss": settings().jwt_issuer, "aud": settings().jwt_audience,
              "iat": now, "exp": now + timedelta(minutes=TOKEN_MINUTES), "name": row.display_name}
    if row.patient_id:
        claims["patient_id"] = row.patient_id
    if row.doctor_id:
        claims["doctor_id"] = row.doctor_id
    token = jwt.encode(claims, KEYS["private"], algorithm="RS256")
    logins.labels(outcome="ok", role=row.role).inc()
    audit("login", f"user/{row.id}", User(sub=row.id, role=row.role), session=s, purpose="sign-in")
    return {"access_token": token, "token_type": "bearer", "expires_in": TOKEN_MINUTES * 60,
            "role": row.role, "display_name": row.display_name, "patient_id": row.patient_id, "doctor_id": row.doctor_id}


@router.get("/auth/public-key")
def public_key():
    return {"alg": "RS256", "public_key_pem": KEYS["public"]}


@router.get("/auth/me")
def me(user: User = Depends(current_user)):
    return {"sub": user.sub, "role": user.role, "patient_id": user.patient_id, "doctor_id": user.doctor_id,
            "display_name": user.claims.get("name")}


@router.get("/roles")
def roles():
    return {"roles": ROLES}


@router.get("/auth/demo-users")
def demo_users():
    """Synthetic demo accounts for the training environment (no real people)."""
    return [{"username": u, "role": r, "display_name": n} for u, r, n, _, _ in SEED_USERS]


class UserIn(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=128)
    role: str
    display_name: str = Field(max_length=64)
    patient_id: str | None = None
    doctor_id: str | None = None


@router.post("/users", status_code=201)
def create_user(body: UserIn, user: User = Depends(require_role("administrator", "receptionist")), s=Depends(get_session)):
    if body.role not in ROLES or body.role == "system":
        raise Conflict("unknown role", code="VALIDATION_ERROR", status=422)
    if user.role == "receptionist" and body.role != "patient":
        raise Conflict("receptionists may only create patient accounts", code="AUTH_FORBIDDEN", status=403)
    if s.execute(select(UserRow).where(UserRow.username == body.username)).first():
        raise Conflict("username taken")
    row = UserRow(id=new_id("U"), username=body.username, password_hash=_hash(body.password), role=body.role,
                  display_name=body.display_name, patient_id=body.patient_id, doctor_id=body.doctor_id)
    s.add(row)
    audit("user.create", f"user/{row.id}", user, session=s, purpose="administration")
    return {"id": row.id, "username": row.username, "role": row.role}


@router.get("/users")
def list_users(user: User = Depends(require_role("administrator")), s=Depends(get_session)):
    return [{"id": u.id, "username": u.username, "role": u.role, "disabled": u.disabled}
            for u in s.execute(select(UserRow).order_by(UserRow.id)).scalars()]


@router.post("/users/{uid}/disable")
def disable_user(uid: str, user: User = Depends(require_role("administrator")), s=Depends(get_session)):
    row = s.get(UserRow, uid)
    if row:
        row.disabled = True
        audit("user.disable", f"user/{uid}", user, session=s, purpose="security")
    return {"id": uid, "disabled": True}


app = create_app("Identity and Access Service", [router], on_startup=[startup])
