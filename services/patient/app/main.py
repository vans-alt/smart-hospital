"""Patient service: registration with duplicate check and consent, demographics, search (PAT-1, PAT-2)."""
from datetime import date

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from shcommon.app import create_app
from shcommon.auth import User, audit, check_patient_scope, require_role
from shcommon.db import Base, DateTime, Mapped, String, get_session, mapped_column, session_scope, utcnow
from shcommon.errors import Conflict, NotFound
from shcommon.events import emit
from shcommon.metrics import patients_registered
from shcommon.privacy import mask_phone, patient_ref

STAFF_FULL = ("receptionist", "doctor", "nurse", "administrator")
STAFF_MINIMAL = ("lab_technician", "pharmacist", "billing_officer")


class Patient(Base):
    __tablename__ = "patients"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    first_name: Mapped[str] = mapped_column(String(64))
    last_name: Mapped[str] = mapped_column(String(64))
    dob: Mapped[str] = mapped_column(String(10))
    gender: Mapped[str] = mapped_column(String(16), default="unspecified")
    phone: Mapped[str] = mapped_column(String(20), index=True)
    email: Mapped[str | None] = mapped_column(String(128), nullable=True)
    address: Mapped[str | None] = mapped_column(String(256), nullable=True)
    insurance_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    insurance_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    preferred_channel: Mapped[str] = mapped_column(String(8), default="sms")
    consent_given: Mapped[bool] = mapped_column(default=False)
    consent_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow)


SEED = [  # fully synthetic people
    ("P-1001", "Asha", "Kumar", "1988-04-12", "female", "+919800000001", "asha.k@example.test", "Star Health", "SH-55021"),
    ("P-1002", "Ravi", "Shankar", "1975-09-30", "male", "+919800000002", "ravi.s@example.test", "Care Insure", "CI-77310"),
    ("P-1003", "Meena", "Pillai", "1992-01-22", "female", "+919800000003", None, None, None),
    ("P-1004", "Arjun", "Nair", "1960-11-05", "male", "+919800000004", "arjun.n@example.test", "Star Health", "SH-10988"),
    ("P-1005", "Fatima", "Sheikh", "2001-07-19", "female", "+919800000005", None, "Care Insure", "CI-44102"),
    ("P-1006", "Vikram", "Singh", "1983-03-14", "male", "+919800000006", "vikram.s@example.test", None, None),
    ("P-1007", "Lakshmi", "Reddy", "1956-12-01", "female", "+919800000007", None, "Govt Scheme", "GS-90011"),
    ("P-1008", "Karan", "Malhotra", "2015-06-25", "male", "+919800000008", "parent.km@example.test", None, None),
]


def startup() -> None:
    with session_scope() as s:
        if not s.execute(select(Patient).limit(1)).first():
            for pid, fn, ln, dob, g, ph, em, ip, iid in SEED:
                s.add(Patient(id=pid, first_name=fn, last_name=ln, dob=dob, gender=g, phone=ph, email=em,
                              insurance_provider=ip, insurance_id=iid, consent_given=True, consent_at=utcnow(),
                              address="Synthetic address, CityCare"))


def view(p: Patient, role: str) -> dict:
    base = {"id": p.id, "first_name": p.first_name, "last_name": p.last_name, "dob": p.dob, "gender": p.gender,
            "patient_ref": patient_ref(p.id)}
    if role in STAFF_MINIMAL:
        return base  # minimal: no contact or insurance details
    return base | {"phone": p.phone if role in ("patient", "receptionist", "administrator") else mask_phone(p.phone),
                   "email": p.email, "address": p.address, "insurance_provider": p.insurance_provider,
                   "insurance_id": p.insurance_id, "preferred_channel": p.preferred_channel,
                   "consent_given": p.consent_given, "created_at": p.created_at}


router = APIRouter(prefix="/v1")


class PatientIn(BaseModel):
    first_name: str = Field(min_length=1, max_length=64)
    last_name: str = Field(min_length=1, max_length=64)
    dob: date
    gender: str = Field(default="unspecified", pattern="^(female|male|other|unspecified)$")
    phone: str = Field(pattern=r"^\+?[0-9]{8,15}$")
    email: str | None = Field(default=None, max_length=128)
    address: str | None = Field(default=None, max_length=256)
    insurance_provider: str | None = None
    insurance_id: str | None = None
    preferred_channel: str = Field(default="sms", pattern="^(sms|email)$")
    consent_given: bool


@router.post("/patients", status_code=201)
def register(body: PatientIn, user: User = Depends(require_role("receptionist", "administrator")), s=Depends(get_session)):
    if not body.consent_given:
        raise Conflict("consent is required to register", code="VALIDATION_ERROR", status=422)
    dup = s.execute(select(Patient).where(func.lower(Patient.first_name) == body.first_name.lower(),
                                          func.lower(Patient.last_name) == body.last_name.lower(),
                                          Patient.dob == body.dob.isoformat(), Patient.phone == body.phone)).scalar_one_or_none()
    if dup:
        raise Conflict(f"possible duplicate of {dup.id}", code="DUPLICATE_PATIENT")
    n = s.execute(select(func.count()).select_from(Patient)).scalar() + 1001
    pid = f"P-{n}"
    while s.get(Patient, pid):
        n += 1
        pid = f"P-{n}"
    p = Patient(id=pid, **body.model_dump(exclude={"dob"}), dob=body.dob.isoformat(), consent_at=utcnow())
    s.add(p)
    emit(s, "PatientRegistered", {"patient_id": pid}, patient_id=pid)
    audit("patient.create", f"patient/{pid}", user, patient_ref(pid), session=s, purpose="registration")
    patients_registered.inc()
    return view(p, user.role)


@router.get("/patients")
def search(q: str = Query("", max_length=64), limit: int = Query(20, le=100), offset: int = 0,
           user: User = Depends(require_role(*STAFF_FULL, *STAFF_MINIMAL)), s=Depends(get_session)):
    stmt = select(Patient)
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(or_(func.lower(Patient.first_name).like(like), func.lower(Patient.last_name).like(like),
                              Patient.id.ilike(like), Patient.phone.like(f"%{q}%")))
    rows = s.execute(stmt.order_by(Patient.id).limit(limit).offset(offset)).scalars().all()
    audit("patient.search", "patients", user, session=s, purpose="lookup")
    return {"items": [view(p, user.role) for p in rows], "limit": limit, "offset": offset}


@router.get("/patients/{pid}")
def get_patient(pid: str, request: Request, user: User = Depends(require_role("patient", *STAFF_FULL, *STAFF_MINIMAL)),
                s=Depends(get_session)):
    check_patient_scope(user, pid, request)
    p = s.get(Patient, pid)
    if not p:
        raise NotFound("patient not found")
    audit("patient.read", f"patient/{pid}", user, patient_ref(pid), session=s)
    return view(p, user.role)


class PatientUpdate(BaseModel):
    phone: str | None = Field(default=None, pattern=r"^\+?[0-9]{8,15}$")
    email: str | None = Field(default=None, max_length=128)
    address: str | None = Field(default=None, max_length=256)
    insurance_provider: str | None = None
    insurance_id: str | None = None
    preferred_channel: str | None = Field(default=None, pattern="^(sms|email)$")


@router.put("/patients/{pid}")
def update_patient(pid: str, body: PatientUpdate, request: Request,
                   user: User = Depends(require_role("patient", "receptionist", "administrator")), s=Depends(get_session)):
    check_patient_scope(user, pid, request)
    p = s.get(Patient, pid)
    if not p:
        raise NotFound("patient not found")
    changed = body.model_dump(exclude_none=True)
    for k, v in changed.items():
        setattr(p, k, v)
    audit("patient.update", f"patient/{pid}:{','.join(changed)}", user, patient_ref(pid), session=s, purpose="contact-update")
    return view(p, user.role)


@router.get("/patients/{pid}/contact")
def contact(pid: str, user: User = Depends(require_role("receptionist")), s=Depends(get_session)):
    """Used by the Notification service (system account) to deliver messages."""
    p = s.get(Patient, pid)
    if not p:
        raise NotFound("patient not found")
    audit("patient.contact_read", f"patient/{pid}", user, patient_ref(pid), session=s, purpose="notification")
    return {"patient_id": pid, "phone": p.phone, "email": p.email, "preferred_channel": p.preferred_channel,
            "first_name": p.first_name}


@router.get("/patients/{pid}/insurance")
def insurance(pid: str, user: User = Depends(require_role("billing_officer", "administrator")), s=Depends(get_session)):
    p = s.get(Patient, pid)
    if not p:
        raise NotFound("patient not found")
    audit("patient.insurance_read", f"patient/{pid}", user, patient_ref(pid), session=s, purpose="billing")
    return {"patient_id": pid, "insurance_provider": p.insurance_provider, "insurance_id": p.insurance_id}


app = create_app("Patient Service", [router], on_startup=[startup])
