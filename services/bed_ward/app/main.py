"""Bed and Ward service: admission, transfer, discharge, one patient per bed, occupancy (BED-1)."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import Float, Index, Integer, func, select, text
from sqlalchemy.exc import IntegrityError

from shcommon.app import background, create_app
from shcommon.auth import User, audit, require_role
from shcommon.db import Base, DateTime, Mapped, String, get_session, mapped_column, new_id, session_scope, utcnow
from shcommon.errors import Conflict, NotFound
from shcommon.events import emit
from shcommon.metrics import admissions, beds_occupancy, beds_occupied
from shcommon.privacy import patient_ref


class Ward(Base):
    __tablename__ = "wards"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))
    rate_per_day: Mapped[float] = mapped_column(Float)


class Bed(Base):
    __tablename__ = "beds"
    __table_args__ = (Index("uq_bed_patient", "patient_id", unique=True, postgresql_where=text("patient_id IS NOT NULL")),)
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    ward_id: Mapped[str] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(12), default="free")  # free|occupied|cleaning|blocked
    patient_id: Mapped[str | None] = mapped_column(String(16), nullable=True)


class Admission(Base):
    __tablename__ = "admissions"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(16), index=True)
    bed_id: Mapped[str] = mapped_column(String(16))
    ward_id: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(String(128), default="")
    status: Mapped[str] = mapped_column(String(12), default="admitted")
    admitted_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow)
    discharged_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=True)
    transfers: Mapped[int] = mapped_column(Integer, default=0)


WARDS = [("general_a", "General Ward A", "general", 2000, 12), ("general_b", "General Ward B", "general", 2000, 12),
         ("icu", "Intensive Care Unit", "icu", 12000, 6), ("paediatric", "Paediatric Ward", "paediatric", 2500, 8),
         ("private", "Private Rooms", "private", 6000, 6)]
PREFIX = {"general_a": "GA", "general_b": "GB", "icu": "ICU", "paediatric": "PAE", "private": "PRI"}


def startup() -> None:
    with session_scope() as s:
        if not s.execute(select(Ward).limit(1)).first():
            for wid, name, kind, rate, n in WARDS:
                s.add(Ward(id=wid, name=name, kind=kind, rate_per_day=rate))
            s.flush()
            for wid, name, kind, rate, n in WARDS:
                for i in range(1, n + 1):
                    s.add(Bed(id=f"{PREFIX[wid]}-{i:02d}", ward_id=wid))
            # some synthetic occupancy so dashboards start with realistic data
            demo = {"general_a": 8, "general_b": 7, "icu": 4, "paediatric": 3, "private": 2}
            for wid, n in demo.items():
                for i in range(1, n + 1):
                    b = s.get(Bed, f"{PREFIX[wid]}-{i:02d}")
                    b.status, b.patient_id = "occupied", f"P-SIM-{PREFIX[wid]}{i:02d}"
    background(occupancy_gauges, 15, "occupancy-gauges")


def occupancy(s) -> list[dict]:
    out = []
    for w in s.execute(select(Ward)).scalars():
        total = s.execute(select(func.count()).select_from(Bed).where(Bed.ward_id == w.id)).scalar()
        occ = s.execute(select(func.count()).select_from(Bed).where(Bed.ward_id == w.id, Bed.status == "occupied")).scalar()
        out.append({"ward_id": w.id, "ward": w.name, "beds": total, "occupied": occ, "free": total - occ,
                    "occupancy_ratio": round(occ / total, 3) if total else 0, "rate_per_day": w.rate_per_day})
    return out


def occupancy_gauges() -> None:
    with session_scope() as s:
        for o in occupancy(s):
            beds_occupancy.labels(ward=o["ward_id"]).set(o["occupancy_ratio"])
            beds_occupied.labels(ward=o["ward_id"]).set(o["occupied"])


def adm_view(a: Admission) -> dict:
    return {"id": a.id, "patient_id": a.patient_id, "bed_id": a.bed_id, "ward_id": a.ward_id, "reason": a.reason,
            "status": a.status, "admitted_at": a.admitted_at, "discharged_at": a.discharged_at, "transfers": a.transfers}


router = APIRouter(prefix="/v1")


@router.get("/wards")
def wards(user: User = Depends(require_role("nurse", "doctor", "receptionist", "administrator")), s=Depends(get_session)):
    return [{"id": w.id, "name": w.name, "kind": w.kind, "rate_per_day": w.rate_per_day} for w in s.execute(select(Ward)).scalars()]


@router.get("/beds")
def beds(ward_id: str | None = None, status: str | None = None,
         user: User = Depends(require_role("nurse", "doctor", "receptionist", "administrator")), s=Depends(get_session)):
    stmt = select(Bed)
    if ward_id:
        stmt = stmt.where(Bed.ward_id == ward_id)
    if status:
        stmt = stmt.where(Bed.status == status)
    staff = user.role in ("nurse", "doctor")
    return [{"id": b.id, "ward_id": b.ward_id, "status": b.status, "patient_id": b.patient_id if staff else None}
            for b in s.execute(stmt.order_by(Bed.id)).scalars()]


class BedUpdate(BaseModel):
    status: str = Field(pattern="^(free|cleaning|blocked)$")


@router.put("/beds/{bed_id}")
def update_bed(bed_id: str, body: BedUpdate, user: User = Depends(require_role("nurse", "administrator")), s=Depends(get_session)):
    b = s.get(Bed, bed_id)
    if not b:
        raise NotFound("bed not found")
    if b.status == "occupied":
        raise Conflict("bed is occupied; discharge or transfer first")
    b.status = body.status
    return {"id": b.id, "status": b.status}


@router.get("/occupancy")
def get_occupancy(user: User = Depends(require_role("nurse", "doctor", "receptionist", "administrator")), s=Depends(get_session)):
    rows = occupancy(s)
    total = sum(r["beds"] for r in rows)
    occ = sum(r["occupied"] for r in rows)
    return {"wards": rows, "total_beds": total, "occupied": occ, "occupancy_ratio": round(occ / total, 3) if total else 0,
            "source": "bed-ward-service /v1/occupancy"}


class AdmitIn(BaseModel):
    patient_id: str
    ward_id: str
    bed_id: str | None = None
    reason: str = Field("", max_length=128)


@router.post("/admissions", status_code=201)
def admit(body: AdmitIn, user: User = Depends(require_role("nurse", "doctor")), s=Depends(get_session)):
    if s.execute(select(Admission).where(Admission.patient_id == body.patient_id, Admission.status == "admitted")).first():
        raise Conflict("patient is already admitted")
    ward = s.get(Ward, body.ward_id)
    if not ward:
        raise NotFound("ward not found")
    stmt = select(Bed).where(Bed.ward_id == body.ward_id, Bed.status == "free")
    if body.bed_id:
        stmt = stmt.where(Bed.id == body.bed_id)
    bed = s.execute(stmt.order_by(Bed.id).limit(1).with_for_update(skip_locked=True)).scalar_one_or_none()
    if not bed:
        raise Conflict("no free bed in this ward", code="NO_BED")
    bed.status, bed.patient_id = "occupied", body.patient_id
    a = Admission(id=new_id("ADM"), patient_id=body.patient_id, bed_id=bed.id, ward_id=ward.id, reason=body.reason)
    s.add(a)
    try:
        s.flush()
    except IntegrityError:
        raise Conflict("bed or patient already assigned", code="DB_CONFLICT")
    emit(s, "PatientAdmitted", {"admission_id": a.id, "patient_id": a.patient_id, "bed_id": bed.id, "ward_id": ward.id,
                                "rate_per_day": ward.rate_per_day, "admitted_at": a.admitted_at.isoformat()}, patient_id=a.patient_id)
    admissions.labels(action="admit").inc()
    audit("admission.create", f"admission/{a.id}", user, patient_ref(a.patient_id), session=s)
    return adm_view(a)


@router.get("/admissions")
def list_admissions(status: str | None = "admitted", patient_id: str | None = None,
                    user: User = Depends(require_role("nurse", "doctor", "administrator", "billing_officer")), s=Depends(get_session)):
    stmt = select(Admission)
    if status:
        stmt = stmt.where(Admission.status == status)
    if patient_id:
        stmt = stmt.where(Admission.patient_id == patient_id)
    return [adm_view(a) for a in s.execute(stmt.order_by(Admission.admitted_at.desc()).limit(100)).scalars()]


class TransferIn(BaseModel):
    ward_id: str
    bed_id: str | None = None


@router.put("/admissions/{aid}/transfer")
def transfer(aid: str, body: TransferIn, user: User = Depends(require_role("nurse", "doctor")), s=Depends(get_session)):
    a = s.get(Admission, aid)
    if not a or a.status != "admitted":
        raise NotFound("active admission not found")
    stmt = select(Bed).where(Bed.ward_id == body.ward_id, Bed.status == "free")
    if body.bed_id:
        stmt = stmt.where(Bed.id == body.bed_id)
    new_bed = s.execute(stmt.limit(1).with_for_update(skip_locked=True)).scalar_one_or_none()
    if not new_bed:
        raise Conflict("no free bed", code="NO_BED")
    old = s.get(Bed, a.bed_id)
    old.status, old.patient_id = "free", None
    s.flush()
    new_bed.status, new_bed.patient_id = "occupied", a.patient_id
    a.bed_id, a.ward_id, a.transfers = new_bed.id, body.ward_id, a.transfers + 1
    admissions.labels(action="transfer").inc()
    audit("admission.transfer", f"admission/{aid}", user, patient_ref(a.patient_id), session=s)
    return adm_view(a)


@router.post("/admissions/{aid}/discharge")
def discharge(aid: str, user: User = Depends(require_role("nurse", "doctor")), s=Depends(get_session)):
    a = s.get(Admission, aid)
    if not a or a.status != "admitted":
        raise NotFound("active admission not found")
    a.status, a.discharged_at = "discharged", utcnow()
    bed = s.get(Bed, a.bed_id)
    bed.status, bed.patient_id = "free", None
    ward = s.get(Ward, a.ward_id)
    days = max(1, (a.discharged_at - a.admitted_at).days + 1)
    emit(s, "PatientDischarged", {"admission_id": a.id, "patient_id": a.patient_id, "bed_id": a.bed_id, "ward_id": a.ward_id,
                                  "days": days, "rate_per_day": ward.rate_per_day}, patient_id=a.patient_id)
    admissions.labels(action="discharge").inc()
    audit("admission.discharge", f"admission/{aid}", user, patient_ref(a.patient_id), session=s)
    return adm_view(a) | {"days": days}


app = create_app("Bed and Ward Service", [router], on_startup=[startup])
