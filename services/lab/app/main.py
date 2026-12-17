"""Lab service: orders, sample tracking, results with reference ranges, critical values (LAB-1, AG-4)."""
from datetime import datetime

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import JSON, Float, Integer, Text, func, select

from shcommon.app import background, create_app
from shcommon.auth import User, audit, check_patient_scope, require_role
from shcommon.db import Base, DateTime, Mapped, String, get_session, mapped_column, new_id, session_scope, utcnow
from shcommon.errors import Conflict, NotFound, ValidationFailed
from shcommon.events import emit
from shcommon.metrics import (lab_critical, lab_critical_ack, lab_critical_oldest, lab_critical_unacked,
                              lab_turnaround)
from shcommon.privacy import patient_ref

# code: (name, unit, low, high, critical_low, critical_high, group, price INR) -- synthetic reference values
CATALOGUE = {
    "HB": ("Haemoglobin", "g/dL", 12.0, 16.0, 7.0, 20.0, "haematology", 150),
    "WBC": ("White cell count", "x10^9/L", 4.0, 11.0, 2.0, 30.0, "haematology", 150),
    "PLT": ("Platelets", "x10^9/L", 150, 450, 50, 1000, "haematology", 150),
    "GLU": ("Glucose (random)", "mg/dL", 70, 140, 50, 400, "biochemistry", 120),
    "K": ("Potassium", "mmol/L", 3.5, 5.1, 2.8, 6.2, "biochemistry", 200),
    "NA": ("Sodium", "mmol/L", 135, 145, 120, 160, "biochemistry", 200),
    "CREAT": ("Creatinine", "mg/dL", 0.6, 1.3, None, 5.0, "biochemistry", 250),
    "HBA1C": ("HbA1c", "%", 4.0, 5.6, None, None, "biochemistry", 450),
    "TSH": ("TSH", "mIU/L", 0.4, 4.0, None, None, "endocrine", 400),
    "TROP": ("Troponin I", "ng/mL", 0.0, 0.04, None, 0.4, "cardiac", 900),
    "CRP": ("C-reactive protein", "mg/L", 0.0, 5.0, None, None, "biochemistry", 350),
}
PANELS = {"CBC": ["HB", "WBC", "PLT"], "RFT": ["CREAT", "NA", "K"], "LIPID": [], "DIAB": ["GLU", "HBA1C"]}


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    encounter_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    patient_id: Mapped[str] = mapped_column(String(16), index=True)
    doctor_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    tests: Mapped[list] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="ordered")  # ordered|collected|resulted
    abnormal: Mapped[bool] = mapped_column(default=False)
    ordered_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow)
    collected_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=True)
    resulted_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=True)


class Result(Base):
    __tablename__ = "results"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(String(16), index=True)
    test: Mapped[str] = mapped_column(String(16))
    value: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(16))
    flag: Mapped[str] = mapped_column(String(16))
    ref_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    ref_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    entered_by: Mapped[str] = mapped_column(String(32))


class CriticalAlert(Base):
    __tablename__ = "critical_alerts"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    order_id: Mapped[str] = mapped_column(String(16), index=True)
    patient_id: Mapped[str] = mapped_column(String(16))
    doctor_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    test: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="raised")  # raised|sent|acknowledged
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow)
    sent_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=True)
    ack_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=True)
    ack_by: Mapped[str | None] = mapped_column(String(32), nullable=True)


class Explanation(Base):
    __tablename__ = "explanations"
    order_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    draft: Mapped[str] = mapped_column(Text)
    final: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="draft")  # draft|released
    approved_by: Mapped[str | None] = mapped_column(String(32), nullable=True)


def flag(code: str, v: float) -> str:
    _, _, lo, hi, clo, chi, _, _ = CATALOGUE[code]
    if clo is not None and v <= clo:
        return "critical_low"
    if chi is not None and v >= chi:
        return "critical_high"
    if v < lo:
        return "low"
    if v > hi:
        return "high"
    return "normal"


def expand(tests: list[str]) -> list[str]:
    out = []
    for t in tests:
        t = t.upper()
        out += PANELS.get(t, [t]) if t in PANELS else [t]
    return [t for t in dict.fromkeys(out) if t in CATALOGUE]


def critical_gauges() -> None:
    with session_scope() as s:
        n, oldest = s.execute(select(func.count(), func.min(CriticalAlert.created_at))
                              .where(CriticalAlert.status != "acknowledged")).one()
        lab_critical_unacked.set(n)
        lab_critical_oldest.set((utcnow() - oldest).total_seconds() if oldest else 0)


def order_view(o: Order, s, with_results=True) -> dict:
    d = {"id": o.id, "patient_id": o.patient_id, "encounter_id": o.encounter_id, "doctor_id": o.doctor_id,
         "tests": o.tests, "status": o.status, "abnormal": o.abnormal, "ordered_at": o.ordered_at,
         "collected_at": o.collected_at, "resulted_at": o.resulted_at}
    if with_results:
        d["results"] = [{"test": r.test, "name": CATALOGUE[r.test][0], "value": r.value, "unit": r.unit, "flag": r.flag,
                         "ref_low": r.ref_low, "ref_high": r.ref_high}
                        for r in s.execute(select(Result).where(Result.order_id == o.id)).scalars()]
        ex = s.get(Explanation, o.id)
        d["explanation"] = {"status": ex.status, "draft": ex.draft, "final": ex.final} if ex else None
    return d


router = APIRouter(prefix="/v1/lab")


@router.get("/reference-ranges")
def reference_ranges():
    return [{"code": c, "name": v[0], "unit": v[1], "low": v[2], "high": v[3], "critical_low": v[4],
             "critical_high": v[5], "group": v[6], "price": v[7]} for c, v in CATALOGUE.items()] + \
           [{"code": p, "panel": tests} for p, tests in PANELS.items() if tests]


@router.get("/orders")
def list_orders(status: str | None = None, patient_id: str | None = None,
                user: User = Depends(require_role("lab_technician", "doctor", "nurse")), s=Depends(get_session)):
    stmt = select(Order)
    if status:
        stmt = stmt.where(Order.status.in_(status.split(",")))
    if patient_id:
        stmt = stmt.where(Order.patient_id == patient_id)
    rows = s.execute(stmt.order_by(Order.ordered_at.desc()).limit(100)).scalars().all()
    return [order_view(o, s, with_results=False) for o in rows]


@router.get("/orders/{oid}")
def get_order(oid: str, user: User = Depends(require_role("lab_technician", "doctor", "nurse")), s=Depends(get_session)):
    o = s.get(Order, oid)
    if not o:
        raise NotFound("order not found")
    audit("lab.read", f"lab_order/{oid}", user, patient_ref(o.patient_id), session=s)
    return order_view(o, s)


@router.post("/orders/{oid}/collect")
def collect(oid: str, user: User = Depends(require_role("lab_technician", "nurse")), s=Depends(get_session)):
    o = s.get(Order, oid)
    if not o:
        raise NotFound("order not found")
    o.status, o.collected_at = "collected", utcnow()
    return {"id": o.id, "status": o.status}


class ResultItem(BaseModel):
    test: str
    value: float


class ResultsIn(BaseModel):
    results: list[ResultItem] = Field(min_length=1)


@router.post("/orders/{oid}/results")
def enter_results(oid: str, body: ResultsIn, user: User = Depends(require_role("lab_technician")), s=Depends(get_session)):
    o = s.get(Order, oid)
    if not o:
        raise NotFound("order not found")
    if o.status == "resulted":
        raise Conflict("results already entered")
    criticals, abnormal = [], False
    for r in body.results:
        code = r.test.upper()
        if code not in CATALOGUE:
            raise ValidationFailed(f"unknown test {code}")
        name, unit, lo, hi, *_ = CATALOGUE[code]
        f = flag(code, r.value)
        s.add(Result(order_id=oid, test=code, value=r.value, unit=unit, flag=f, ref_low=lo, ref_high=hi, entered_by=user.sub))
        abnormal |= f != "normal"
        if f.startswith("critical"):
            criticals.append((code, r.value, f))
    o.status, o.resulted_at, o.abnormal = "resulted", utcnow(), abnormal
    groups = {CATALOGUE[r.test.upper()][6] for r in body.results}
    for g in groups:
        lab_turnaround.labels(test_group=g).observe((o.resulted_at - o.ordered_at).total_seconds())
    tests_billed = [{"code": r.test.upper(), "price": CATALOGUE[r.test.upper()][7]} for r in body.results]
    emit(s, "LabResultReady", {"order_id": oid, "patient_id": o.patient_id, "encounter_id": o.encounter_id,
                               "doctor_id": o.doctor_id, "result_ref": f"lab/{oid}", "abnormal": abnormal,
                               "tests": tests_billed}, patient_id=o.patient_id)
    for code, value, f in criticals:
        a = CriticalAlert(id=new_id("CA"), order_id=oid, patient_id=o.patient_id, doctor_id=o.doctor_id, test=code)
        s.add(a)
        emit(s, "CriticalLabValueDetected", {"alert_id": a.id, "order_id": oid, "patient_id": o.patient_id,
                                             "doctor_id": o.doctor_id, "test": code, "value": value, "flag": f},
             patient_id=o.patient_id)
        lab_critical.labels(status="raised").inc()
    audit("lab.result_entry", f"lab_order/{oid}", user, patient_ref(o.patient_id), session=s)
    return order_view(o, s) | {"critical_alerts": len(criticals)}


@router.get("/critical-alerts")
def critical_alerts(status: str | None = None, doctor_id: str | None = None,
                    user: User = Depends(require_role("doctor", "lab_technician", "nurse")), s=Depends(get_session)):
    stmt = select(CriticalAlert)
    if status:
        stmt = stmt.where(CriticalAlert.status.in_(status.split(",")))
    if doctor_id:
        stmt = stmt.where(CriticalAlert.doctor_id == doctor_id)
    return [{"id": a.id, "order_id": a.order_id, "patient_id": a.patient_id, "doctor_id": a.doctor_id, "test": a.test,
             "test_name": CATALOGUE[a.test][0], "status": a.status, "created_at": a.created_at, "sent_at": a.sent_at,
             "ack_at": a.ack_at} for a in s.execute(stmt.order_by(CriticalAlert.created_at.desc()).limit(100)).scalars()]


@router.post("/critical-alerts/{aid}/sent")
def mark_sent(aid: str, user: User = Depends(require_role("system")), s=Depends(get_session)):
    a = s.get(CriticalAlert, aid)
    if not a:
        raise NotFound("alert not found")
    if a.status == "raised":
        a.status, a.sent_at = "sent", utcnow()
        lab_critical.labels(status="sent").inc()
    return {"id": a.id, "status": a.status}


@router.post("/critical-alerts/{aid}/ack")
def acknowledge(aid: str, user: User = Depends(require_role("doctor")), s=Depends(get_session)):
    a = s.get(CriticalAlert, aid)
    if not a:
        raise NotFound("alert not found")
    if a.status != "acknowledged":
        a.status, a.ack_at, a.ack_by = "acknowledged", utcnow(), user.sub
        secs = (a.ack_at - a.created_at).total_seconds()
        lab_critical_ack.observe(secs)
        lab_critical.labels(status="acknowledged" if secs <= 600 else "late").inc()
    audit("lab.critical_ack", f"critical_alert/{aid}", user, patient_ref(a.patient_id), session=s)
    return {"id": a.id, "status": a.status, "ack_at": a.ack_at}


class ExplanationIn(BaseModel):
    text: str = Field(max_length=4000)


@router.post("/orders/{oid}/explanation")
def save_explanation_draft(oid: str, body: ExplanationIn, user: User = Depends(require_role("doctor")), s=Depends(get_session)):
    ex = s.get(Explanation, oid) or Explanation(order_id=oid, draft=body.text)
    ex.draft, ex.status = body.text, "draft"
    s.merge(ex)
    return {"order_id": oid, "status": "draft"}


@router.post("/orders/{oid}/explanation/release")
def release_explanation(oid: str, body: ExplanationIn, user: User = Depends(require_role("doctor")), s=Depends(get_session)):
    o = s.get(Order, oid)
    if not o:
        raise NotFound("order not found")
    ex = s.get(Explanation, oid) or Explanation(order_id=oid, draft=body.text)
    ex.final, ex.status, ex.approved_by = body.text, "released", user.sub
    s.merge(ex)
    audit("lab.explanation_release", f"lab_order/{oid}", user, patient_ref(o.patient_id), session=s, purpose="clinician-sign-off")
    return {"order_id": oid, "status": "released"}


@router.get("/patients/{pid}/results")
def patient_results(pid: str, request: Request, user: User = Depends(require_role("patient", "doctor", "nurse")),
                    s=Depends(get_session)):
    check_patient_scope(user, pid, request)
    rows = s.execute(select(Order).where(Order.patient_id == pid, Order.status == "resulted")
                     .order_by(Order.resulted_at.desc())).scalars().all()
    audit("lab.patient_results", f"patient/{pid}/results", user, patient_ref(pid), session=s)
    out = []
    for o in rows:
        v = order_view(o, s)
        if user.role == "patient":  # released explanations only (doctor approval first)
            ex = v.pop("explanation")
            if not ex or ex["status"] != "released":
                v = {"id": o.id, "tests": o.tests, "resulted_at": o.resulted_at, "status": "awaiting doctor review"}
            else:
                v["explanation"] = ex["final"]
        out.append(v)
    return out


@router.get("/stats")
def stats(user: User = Depends(require_role("administrator", "system")), s=Depends(get_session)):
    pending = s.execute(select(func.count()).select_from(Order).where(Order.status != "resulted")).scalar()
    unacked = s.execute(select(func.count()).select_from(CriticalAlert).where(CriticalAlert.status != "acknowledged")).scalar()
    return {"pending_orders": pending, "unacknowledged_critical_alerts": unacked, "source": "lab-service /v1/lab/stats"}


def on_lab_ordered(s, ev):
    d = ev["data"]
    if s.get(Order, d["order_id"]):
        return
    tests = expand(d.get("tests", []))
    if not tests:
        from shcommon.events import PoisonMessage
        raise PoisonMessage("no known tests in order")
    s.add(Order(id=d["order_id"], encounter_id=d.get("encounter_id"), patient_id=d["patient_id"],
                doctor_id=d.get("doctor_id"), tests=tests, ordered_at=datetime.fromisoformat(ev["occurred_at"])))


app = create_app("Lab Service", [router], handlers={"LabOrdered": on_lab_ordered},
                 on_startup=[lambda: background(critical_gauges, 15, "critical-gauges")])
