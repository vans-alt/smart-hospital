"""Appointment service: search, book (no double booking), reschedule, cancel, check-in, waiting list
(APP-1..3). Double booking is prevented by a partial unique index on active appointments per slot."""
from datetime import date, datetime

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import Index, func, select, text
from sqlalchemy.exc import IntegrityError

from shcommon import http
from shcommon.app import background, create_app
from shcommon.auth import User, audit, check_patient_scope, require_role
from shcommon.db import Base, DateTime, Mapped, String, get_session, mapped_column, new_id, session_scope, utcnow
from shcommon.errors import Conflict, NotFound, ValidationFailed
from shcommon.events import emit
from shcommon.metrics import appointments_booked, appointments_cancelled, appointments_noshow, opd_wait, opd_waiting
from shcommon.privacy import patient_ref

ACTIVE = ("booked", "checked_in", "in_consultation")


class Appointment(Base):
    __tablename__ = "appointments"
    __table_args__ = (Index("uq_active_slot", "slot_id", unique=True,
                            postgresql_where=text("status IN ('booked','checked_in','in_consultation','completed')")),)
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(16), index=True)
    doctor_id: Mapped[str] = mapped_column(String(16), index=True)
    department: Mapped[str] = mapped_column(String(32))
    slot_id: Mapped[str] = mapped_column(String(40))
    slot_start: Mapped[str] = mapped_column(String(16), index=True)
    status: Mapped[str] = mapped_column(String(16), default="booked")
    channel: Mapped[str] = mapped_column(String(12), default="portal")
    reason: Mapped[str | None] = mapped_column(String(128), nullable=True)
    checked_in_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=True)
    consult_started_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow)


class WaitingList(Base):
    __tablename__ = "waiting_list"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(16))
    department: Mapped[str] = mapped_column(String(32), index=True)
    preferred_date: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(12), default="waiting")  # waiting | offered | closed
    offered_slot_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow)


def view(a: Appointment) -> dict:
    return {"id": a.id, "patient_id": a.patient_id, "doctor_id": a.doctor_id, "department": a.department,
            "slot_id": a.slot_id, "slot_start": a.slot_start, "status": a.status, "channel": a.channel,
            "checked_in_at": a.checked_in_at, "consult_started_at": a.consult_started_at, "reason": a.reason}


def _event_data(a: Appointment, **extra) -> dict:
    return {"appointment_id": a.id, "patient_id": a.patient_id, "doctor_id": a.doctor_id,
            "department": a.department, "slot_id": a.slot_id, "slot": a.slot_start, "channel": a.channel} | extra


def waiting_gauge() -> None:
    with session_scope() as s:
        today = date.today().isoformat()
        rows = s.execute(select(Appointment.department, func.count()).where(
            Appointment.status == "checked_in", Appointment.slot_start.like(f"{today}%")).group_by(Appointment.department)).all()
        seen = {d: n for d, n in rows}
        for dep in ("general_medicine", "dermatology", "cardiology", "orthopaedics", "paediatrics", "ent", "emergency"):
            opd_waiting.labels(department=dep).set(seen.get(dep, 0))


router = APIRouter(prefix="/v1")


@router.get("/appointments/search-slots")
def search_slots(department: str, on: date | None = Query(None, alias="date"), part_of_day: str | None = None,
                 limit: int = Query(20, le=100),
                 user: User = Depends(require_role("patient", "receptionist", "doctor", "nurse", "administrator")),
                 s=Depends(get_session)):
    """Free slots = doctor-staff free slots minus slots actively booked here (guards against event lag)."""
    params = {"department": department, "status": "free", "limit": 200}
    if on:
        params["date"] = on.isoformat()
    slots = http.call("doctor-staff", "GET", "/v1/slots", params=params)
    taken = set(s.execute(select(Appointment.slot_id).where(Appointment.status.in_(ACTIVE))).scalars())
    out = [x for x in slots if x["id"] not in taken]
    if part_of_day in ("morning", "afternoon", "evening"):
        lo, hi = {"morning": (0, 12), "afternoon": (12, 17), "evening": (17, 24)}[part_of_day]
        out = [x for x in out if lo <= int(x["start"][11:13]) < hi]
    return out[:limit]


class BookIn(BaseModel):
    patient_id: str
    slot_id: str
    channel: str = Field("portal", pattern="^(portal|agent|reception)$")
    reason: str | None = Field(None, max_length=128)


@router.post("/appointments", status_code=201)
def book(body: BookIn, request: Request,
         user: User = Depends(require_role("patient", "receptionist")), s=Depends(get_session)):
    check_patient_scope(user, body.patient_id, request)
    slot = http.call("doctor-staff", "GET", f"/v1/slots/{body.slot_id}")
    if slot["status"] != "free":
        raise Conflict("slot is no longer free")
    if slot["start"] < datetime.now().strftime("%Y-%m-%dT%H:%M"):
        raise ValidationFailed("slot is in the past")
    a = Appointment(id=new_id("A"), patient_id=body.patient_id, doctor_id=slot["doctor_id"],
                    department=slot["department"], slot_id=body.slot_id, slot_start=slot["start"],
                    channel=body.channel, reason=body.reason)
    s.add(a)
    try:
        s.flush()  # the partial unique index rejects a concurrent booking of the same slot
    except IntegrityError:
        s.rollback()
        raise Conflict("slot already booked", code="DB_CONFLICT")
    emit(s, "AppointmentBooked", _event_data(a), patient_id=a.patient_id)
    audit("appointment.create", f"appointment/{a.id}", user, patient_ref(a.patient_id), session=s, purpose="booking")
    appointments_booked.labels(channel=a.channel, department=a.department).inc()
    return view(a) | {"doctor_name": slot.get("doctor_name")}


@router.get("/appointments")
def list_appointments(patient_id: str | None = None, doctor_id: str | None = None, on: date | None = Query(None, alias="date"),
                      status: str | None = None, limit: int = Query(50, le=200), request: Request = None,
                      user: User = Depends(require_role("patient", "receptionist", "doctor", "nurse", "administrator", "billing_officer")),
                      s=Depends(get_session)):
    if user.role == "patient":
        patient_id = user.patient_id
    stmt = select(Appointment)
    if patient_id:
        stmt = stmt.where(Appointment.patient_id == patient_id)
    if doctor_id:
        stmt = stmt.where(Appointment.doctor_id == doctor_id)
    if on:
        stmt = stmt.where(Appointment.slot_start.like(f"{on.isoformat()}%"))
    if status:
        stmt = stmt.where(Appointment.status.in_(status.split(",")))
    return [view(a) for a in s.execute(stmt.order_by(Appointment.slot_start).limit(limit)).scalars()]


def _get(s, aid: str, user: User, request: Request) -> Appointment:
    a = s.get(Appointment, aid)
    if not a:
        raise NotFound("appointment not found")
    check_patient_scope(user, a.patient_id, request)
    return a


@router.get("/appointments/{aid}")
def get_appointment(aid: str, request: Request, user: User = Depends(require_role("patient", "receptionist", "doctor", "nurse", "administrator")),
                    s=Depends(get_session)):
    return view(_get(s, aid, user, request))


class RescheduleIn(BaseModel):
    slot_id: str


@router.put("/appointments/{aid}")
def reschedule(aid: str, body: RescheduleIn, request: Request,
               user: User = Depends(require_role("patient", "receptionist")), s=Depends(get_session)):
    a = _get(s, aid, user, request)
    if a.status != "booked":
        raise Conflict(f"cannot reschedule an appointment that is {a.status}")
    slot = http.call("doctor-staff", "GET", f"/v1/slots/{body.slot_id}")
    if slot["status"] != "free":
        raise Conflict("slot is no longer free")
    old = a.slot_id
    a.slot_id, a.slot_start, a.doctor_id, a.department = slot["id"], slot["start"], slot["doctor_id"], slot["department"]
    try:
        s.flush()
    except IntegrityError:
        s.rollback()
        raise Conflict("slot already booked", code="DB_CONFLICT")
    emit(s, "AppointmentRescheduled", _event_data(a, old_slot_id=old), patient_id=a.patient_id)
    _offer_waiting(s, a.department, old)
    audit("appointment.reschedule", f"appointment/{a.id}", user, patient_ref(a.patient_id), session=s)
    return view(a)


def _offer_waiting(s, department: str, slot_id: str) -> str | None:
    w = s.execute(select(WaitingList).where(WaitingList.department == department, WaitingList.status == "waiting")
                  .order_by(WaitingList.created_at).limit(1)).scalar_one_or_none()
    if w:
        w.status, w.offered_slot_id = "offered", slot_id
        return w.patient_id
    return None


@router.post("/appointments/{aid}/cancel")
def cancel(aid: str, request: Request, user: User = Depends(require_role("patient", "receptionist")), s=Depends(get_session)):
    a = _get(s, aid, user, request)
    if a.status not in ("booked",):
        raise Conflict(f"cannot cancel an appointment that is {a.status}")
    a.status = "cancelled"
    offered = _offer_waiting(s, a.department, a.slot_id)
    emit(s, "AppointmentCancelled", _event_data(a, offered_patient_id=offered), patient_id=a.patient_id)
    appointments_cancelled.labels(department=a.department).inc()
    audit("appointment.cancel", f"appointment/{a.id}", user, patient_ref(a.patient_id), session=s)
    return view(a) | {"waiting_list_offered": bool(offered)}


@router.post("/appointments/{aid}/checkin")
def checkin(aid: str, request: Request, user: User = Depends(require_role("receptionist", "nurse")), s=Depends(get_session)):
    a = _get(s, aid, user, request)
    if a.status != "booked":
        raise Conflict(f"cannot check in an appointment that is {a.status}")
    a.status, a.checked_in_at = "checked_in", utcnow()
    emit(s, "PatientCheckedIn", _event_data(a, time=a.checked_in_at.isoformat()), patient_id=a.patient_id)
    audit("appointment.checkin", f"appointment/{a.id}", user, patient_ref(a.patient_id), session=s)
    return view(a)


@router.post("/appointments/{aid}/start")
def start_consultation(aid: str, request: Request, user: User = Depends(require_role("doctor")), s=Depends(get_session)):
    a = _get(s, aid, user, request)
    if a.status != "checked_in":
        raise Conflict(f"cannot start an appointment that is {a.status}")
    a.status, a.consult_started_at = "in_consultation", utcnow()
    opd_wait.labels(department=a.department).observe((a.consult_started_at - a.checked_in_at).total_seconds())
    return view(a)


@router.post("/appointments/{aid}/complete")
def complete(aid: str, request: Request, user: User = Depends(require_role("doctor")), s=Depends(get_session)):
    a = _get(s, aid, user, request)
    a.status = "completed"
    return view(a)


@router.post("/appointments/{aid}/noshow")
def noshow(aid: str, request: Request, user: User = Depends(require_role("receptionist")), s=Depends(get_session)):
    a = _get(s, aid, user, request)
    a.status = "no_show"
    appointments_noshow.labels(department=a.department).inc()
    return view(a)


class WaitIn(BaseModel):
    patient_id: str
    department: str
    preferred_date: date


@router.post("/waiting-list", status_code=201)
def join_waiting(body: WaitIn, request: Request, user: User = Depends(require_role("patient", "receptionist")), s=Depends(get_session)):
    check_patient_scope(user, body.patient_id, request)
    w = WaitingList(id=new_id("W"), patient_id=body.patient_id, department=body.department,
                    preferred_date=body.preferred_date.isoformat())
    s.add(w)
    return {"id": w.id, "status": w.status}


@router.get("/waiting-list")
def waiting(department: str | None = None, user: User = Depends(require_role("receptionist", "administrator")), s=Depends(get_session)):
    stmt = select(WaitingList).where(WaitingList.status != "closed")
    if department:
        stmt = stmt.where(WaitingList.department == department)
    return [{"id": w.id, "patient_id": w.patient_id, "department": w.department, "preferred_date": w.preferred_date,
             "status": w.status, "offered_slot_id": w.offered_slot_id} for w in s.execute(stmt).scalars()]


@router.get("/stats/waiting")
def waiting_stats(user: User = Depends(require_role("administrator", "system")), s=Depends(get_session)):
    """Aggregates only (no patient data) for the Operations Agent."""
    today = date.today().isoformat()
    rows = s.execute(select(Appointment.department, Appointment.status, func.count())
                     .where(Appointment.slot_start.like(f"{today}%")).group_by(Appointment.department, Appointment.status)).all()
    out: dict = {}
    for dep, st, n in rows:
        out.setdefault(dep, {})[st] = n
    waits = s.execute(select(Appointment.department, Appointment.checked_in_at, Appointment.consult_started_at)
                      .where(Appointment.checked_in_at.is_not(None), Appointment.slot_start.like(f"{today}%"))).all()
    now = utcnow()
    for dep, ci, cs in waits:
        d = out.setdefault(dep, {})
        d.setdefault("_waits", []).append(((cs or now) - ci).total_seconds() / 60)
    for dep, d in out.items():
        w = d.pop("_waits", [])
        d["avg_wait_min"] = round(sum(w) / len(w), 1) if w else 0
    return {"date": today, "by_department": out, "source": "appointment-service /v1/stats/waiting"}


app = create_app("Appointment Service", [router], on_startup=[lambda: background(waiting_gauge, 15, "waiting-gauge")])
