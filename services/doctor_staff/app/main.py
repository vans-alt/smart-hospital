"""Doctor and Staff service: departments, doctors, weekly availability and slots (DOC-1)."""
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import UniqueConstraint, select

from shcommon.app import background, create_app
from shcommon.auth import User, require_role
from shcommon.db import Base, Mapped, String, get_session, mapped_column, session_scope
from shcommon.errors import NotFound

SLOT_MIN = 30


class Department(Base):
    __tablename__ = "departments"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    block: Mapped[str] = mapped_column(String(32))


class Doctor(Base):
    __tablename__ = "doctors"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    department_id: Mapped[str] = mapped_column(String(32), index=True)
    specialty: Mapped[str] = mapped_column(String(64))
    weekly: Mapped[str] = mapped_column(String(64), default="0,1,2,3,4,5")  # weekdays worked
    start_hour: Mapped[int] = mapped_column(default=9)
    end_hour: Mapped[int] = mapped_column(default=13)


class Slot(Base):
    __tablename__ = "slots"
    __table_args__ = (UniqueConstraint("doctor_id", "start", name="uq_doctor_start"),)
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    doctor_id: Mapped[str] = mapped_column(String(16), index=True)
    department_id: Mapped[str] = mapped_column(String(32), index=True)
    start: Mapped[str] = mapped_column(String(16), index=True)  # ISO local time YYYY-MM-DDTHH:MM
    status: Mapped[str] = mapped_column(String(12), default="free")  # free | booked | blocked


DEPTS = [("general_medicine", "General Medicine", "Block A"), ("dermatology", "Dermatology", "Block B"),
         ("cardiology", "Cardiology", "Block C"), ("orthopaedics", "Orthopaedics", "Block C"),
         ("paediatrics", "Paediatrics", "Block D"), ("ent", "ENT", "Block B"), ("emergency", "Emergency", "ED")]
DOCTORS = [("D-101", "Dr. Rao", "general_medicine", "Internal medicine", 9, 13),
           ("D-102", "Dr. Das", "general_medicine", "Family medicine", 14, 18),
           ("D-201", "Dr. Mehta", "dermatology", "Dermatology", 9, 13),
           ("D-202", "Dr. Kapoor", "dermatology", "Cosmetic dermatology", 14, 17),
           ("D-301", "Dr. Iyer", "cardiology", "Cardiology", 9, 13),
           ("D-401", "Dr. Bose", "orthopaedics", "Orthopaedics", 10, 14),
           ("D-501", "Dr. Thomas", "paediatrics", "Paediatrics", 9, 13),
           ("D-601", "Dr. Joshi", "ent", "ENT", 14, 17)]


def generate_slots(days: int = 14) -> int:
    created = 0
    with session_scope() as s:
        existing = set(s.execute(select(Slot.id)).scalars())
        for d in s.execute(select(Doctor)).scalars():
            worked = {int(x) for x in d.weekly.split(",") if x}
            for i in range(days):
                day = date.today() + timedelta(days=i)
                if day.weekday() not in worked:
                    continue
                t = datetime.combine(day, time(d.start_hour))
                while t.hour < d.end_hour:
                    sid = f"S-{d.id}-{t:%Y%m%d%H%M}"
                    if sid not in existing:
                        s.add(Slot(id=sid, doctor_id=d.id, department_id=d.department_id, start=t.strftime("%Y-%m-%dT%H:%M")))
                        created += 1
                    t += timedelta(minutes=SLOT_MIN)
    return created


def startup() -> None:
    with session_scope() as s:
        if not s.execute(select(Department).limit(1)).first():
            for i, n, b in DEPTS:
                s.add(Department(id=i, name=n, block=b))
            for i, n, dep, sp, a, b in DOCTORS:
                s.add(Doctor(id=i, name=n, department_id=dep, specialty=sp, start_hour=a, end_hour=b))
    generate_slots()
    background(generate_slots, 3600, "slot-generator")


def slot_view(sl: Slot, docs: dict) -> dict:
    d = docs.get(sl.doctor_id)
    return {"id": sl.id, "doctor_id": sl.doctor_id, "doctor_name": d.name if d else None,
            "department": sl.department_id, "start": sl.start, "status": sl.status}


router = APIRouter(prefix="/v1")
ANY = ("patient", "receptionist", "doctor", "nurse", "administrator", "billing_officer", "pharmacist", "lab_technician")


@router.get("/departments")
def departments(s=Depends(get_session)):
    return [{"id": d.id, "name": d.name, "block": d.block} for d in s.execute(select(Department)).scalars()]


@router.get("/doctors")
def doctors(department: str | None = None, s=Depends(get_session)):
    stmt = select(Doctor)
    if department:
        stmt = stmt.where(Doctor.department_id == department)
    return [{"id": d.id, "name": d.name, "department": d.department_id, "specialty": d.specialty,
             "hours": f"{d.start_hour:02d}:00-{d.end_hour:02d}:00"} for d in s.execute(stmt).scalars()]


@router.get("/doctors/{doctor_id}/slots")
def doctor_slots(doctor_id: str, on: date | None = Query(None, alias="date"), status: str | None = "free",
                 user: User = Depends(require_role(*ANY)), s=Depends(get_session)):
    stmt = select(Slot).where(Slot.doctor_id == doctor_id)
    if on:
        stmt = stmt.where(Slot.start.like(f"{on.isoformat()}%"))
    if status:
        stmt = stmt.where(Slot.status == status)
    docs = {d.id: d for d in s.execute(select(Doctor)).scalars()}
    return [slot_view(x, docs) for x in s.execute(stmt.order_by(Slot.start).limit(200)).scalars()]


@router.get("/slots")
def slots(department: str | None = None, on: date | None = Query(None, alias="date"), status: str | None = "free",
          after: str | None = None, before: str | None = None, limit: int = Query(50, le=500),
          user: User = Depends(require_role(*ANY)), s=Depends(get_session)):
    stmt = select(Slot)
    if department:
        stmt = stmt.where(Slot.department_id == department)
    if on:
        stmt = stmt.where(Slot.start.like(f"{on.isoformat()}%"))
    if status:
        stmt = stmt.where(Slot.status == status)
    if after:
        stmt = stmt.where(Slot.start >= after)
    if before:
        stmt = stmt.where(Slot.start < before)
    stmt = stmt.where(Slot.start >= datetime.now().strftime("%Y-%m-%dT%H:%M"))
    docs = {d.id: d for d in s.execute(select(Doctor)).scalars()}
    return [slot_view(x, docs) for x in s.execute(stmt.order_by(Slot.start).limit(limit)).scalars()]


@router.get("/slots/{slot_id}")
def get_slot(slot_id: str, user: User = Depends(require_role(*ANY)), s=Depends(get_session)):
    sl = s.get(Slot, slot_id)
    if not sl:
        raise NotFound("slot not found")
    return slot_view(sl, {d.id: d for d in s.execute(select(Doctor)).scalars()})


class SlotCreate(BaseModel):
    doctor_id: str
    start: datetime
    count: int = Field(1, ge=1, le=40)


@router.post("/slots", status_code=201)
def create_slots(body: SlotCreate, user: User = Depends(require_role("administrator")), s=Depends(get_session)):
    d = s.get(Doctor, body.doctor_id)
    if not d:
        raise NotFound("doctor not found")
    out, t = [], body.start
    for _ in range(body.count):
        sid = f"S-{d.id}-{t:%Y%m%d%H%M}"
        if not s.get(Slot, sid):
            s.add(Slot(id=sid, doctor_id=d.id, department_id=d.department_id, start=t.strftime("%Y-%m-%dT%H:%M")))
            out.append(sid)
        t += timedelta(minutes=SLOT_MIN)
    return {"created": out}


class SlotUpdate(BaseModel):
    status: str = Field(pattern="^(free|blocked)$")


@router.put("/slots/{slot_id}")
def block_slot(slot_id: str, body: SlotUpdate, user: User = Depends(require_role("administrator", "receptionist")),
               s=Depends(get_session)):
    sl = s.get(Slot, slot_id)
    if not sl:
        raise NotFound("slot not found")
    sl.status = body.status
    return {"id": sl.id, "status": sl.status}


def _set(s, slot_id: str | None, status: str) -> None:
    if slot_id and (sl := s.get(Slot, slot_id)) and sl.status != "blocked":
        sl.status = status


HANDLERS = {
    "AppointmentBooked": lambda s, e: _set(s, e["data"].get("slot_id"), "booked"),
    "AppointmentCancelled": lambda s, e: _set(s, e["data"].get("slot_id"), "free"),
    "AppointmentRescheduled": lambda s, e: (_set(s, e["data"].get("old_slot_id"), "free"),
                                            _set(s, e["data"].get("slot_id"), "booked")),
}

app = create_app("Doctor and Staff Service", [router], handlers=HANDLERS, produce_events=False, on_startup=[startup])
