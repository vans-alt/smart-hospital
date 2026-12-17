"""Clinical Records (EMR): encounters, vitals, notes with amendment history, allergies, lab orders,
prescriptions, triage notes and AI summary drafts (EMR-1, EMR-2). Every access is audited."""
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import JSON, Integer, Text, select

from shcommon.app import create_app
from shcommon.auth import User, audit, check_patient_scope, require_role
from shcommon.db import Base, DateTime, Mapped, String, get_session, mapped_column, new_id, utcnow
from shcommon.errors import Conflict, NotFound
from shcommon.events import emit
from shcommon.metrics import encounters, prescriptions_issued
from shcommon.privacy import patient_ref

CLIN = ("doctor", "nurse")


class Encounter(Base):
    __tablename__ = "encounters"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(16), index=True)
    appointment_id: Mapped[str | None] = mapped_column(String(16), nullable=True, unique=True)
    admission_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    doctor_id: Mapped[str | None] = mapped_column(String(16), index=True, nullable=True)
    department: Mapped[str | None] = mapped_column(String(32), nullable=True)
    kind: Mapped[str] = mapped_column(String(8), default="opd")
    status: Mapped[str] = mapped_column(String(12), default="open")
    complaints: Mapped[str] = mapped_column(Text, default="")
    vitals: Mapped[dict] = mapped_column(JSON, default=dict)
    diagnosis: Mapped[str] = mapped_column(Text, default="")
    plan: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    summary_draft: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_final: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    summary_approved_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow)
    closed_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=True)


class NoteVersion(Base):
    __tablename__ = "note_versions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    encounter_id: Mapped[str] = mapped_column(String(16), index=True)
    version: Mapped[int] = mapped_column(Integer)
    author_sub: Mapped[str] = mapped_column(String(32))
    author_role: Mapped[str] = mapped_column(String(32))
    content: Mapped[dict] = mapped_column(JSON)
    ts: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow)


class Allergy(Base):
    __tablename__ = "allergies"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    patient_id: Mapped[str] = mapped_column(String(16), index=True)
    substance: Mapped[str] = mapped_column(String(64))
    reaction: Mapped[str] = mapped_column(String(128), default="")
    severity: Mapped[str] = mapped_column(String(16), default="moderate")


class LabOrder(Base):
    __tablename__ = "lab_orders"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    encounter_id: Mapped[str] = mapped_column(String(16), index=True)
    patient_id: Mapped[str] = mapped_column(String(16), index=True)
    tests: Mapped[list] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="ordered")
    abnormal: Mapped[bool] = mapped_column(default=False)
    result_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow)


class Prescription(Base):
    __tablename__ = "prescriptions"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    encounter_id: Mapped[str] = mapped_column(String(16), index=True)
    patient_id: Mapped[str] = mapped_column(String(16), index=True)
    doctor_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    items: Mapped[list] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="issued")
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow)


class TriageNote(Base):
    __tablename__ = "triage_notes"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(16), index=True)
    encounter_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    urgency: Mapped[str] = mapped_column(String(16))
    department: Mapped[str] = mapped_column(String(32))
    reasons: Mapped[list] = mapped_column(JSON)
    red_flag: Mapped[bool] = mapped_column(default=False)
    source: Mapped[str] = mapped_column(String(32), default="ai-suggestion")
    recorded_by: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow)


SEED_ALLERGIES = [("P-1001", "Penicillin", "Rash and hives", "severe"), ("P-1002", "Sulfa drugs", "Rash", "moderate"),
                  ("P-1004", "Aspirin", "Bronchospasm", "severe"), ("P-1007", "Ibuprofen", "Gastric bleeding", "moderate")]


def startup() -> None:
    from shcommon.db import session_scope
    with session_scope() as s:
        if not s.execute(select(Allergy).limit(1)).first():
            for pid, sub, rx, sev in SEED_ALLERGIES:
                s.add(Allergy(patient_id=pid, substance=sub, reaction=rx, severity=sev))


def enc_view(e: Encounter, s, full: bool = True) -> dict:
    d = {"id": e.id, "patient_id": e.patient_id, "appointment_id": e.appointment_id, "admission_id": e.admission_id,
         "doctor_id": e.doctor_id, "department": e.department, "kind": e.kind, "status": e.status,
         "created_at": e.created_at, "closed_at": e.closed_at, "version": e.version}
    if full:
        d |= {"complaints": e.complaints, "vitals": e.vitals, "diagnosis": e.diagnosis, "plan": e.plan,
              "summary_draft": e.summary_draft, "summary_final": e.summary_final, "summary_kind": e.summary_kind,
              "summary_approved_by": e.summary_approved_by,
              "allergies": [allergy_view(a) for a in s.execute(select(Allergy).where(Allergy.patient_id == e.patient_id)).scalars()],
              "lab_orders": [order_view(o) for o in s.execute(select(LabOrder).where(LabOrder.encounter_id == e.id)).scalars()],
              "prescriptions": [rx_view(p) for p in s.execute(select(Prescription).where(Prescription.encounter_id == e.id)).scalars()],
              "triage": [triage_view(t) for t in s.execute(select(TriageNote).where(TriageNote.encounter_id == e.id)).scalars()]}
    return d


def allergy_view(a): return {"substance": a.substance, "reaction": a.reaction, "severity": a.severity}
def order_view(o): return {"id": o.id, "encounter_id": o.encounter_id, "tests": o.tests, "status": o.status, "abnormal": o.abnormal, "created_at": o.created_at}
def rx_view(p): return {"id": p.id, "encounter_id": p.encounter_id, "patient_id": p.patient_id, "items": p.items, "status": p.status, "created_at": p.created_at, "doctor_id": p.doctor_id}
def triage_view(t): return {"id": t.id, "urgency": t.urgency, "department": t.department, "reasons": t.reasons, "red_flag": t.red_flag, "source": t.source, "created_at": t.created_at}


router = APIRouter(prefix="/v1")


def _enc(s, eid: str) -> Encounter:
    e = s.get(Encounter, eid)
    if not e:
        raise NotFound("encounter not found")
    return e


@router.get("/encounters")
def list_encounters(patient_id: str | None = None, doctor_id: str | None = None, status: str | None = None,
                    user: User = Depends(require_role(*CLIN)), s=Depends(get_session)):
    stmt = select(Encounter)
    if patient_id:
        stmt = stmt.where(Encounter.patient_id == patient_id)
    if doctor_id:
        stmt = stmt.where(Encounter.doctor_id == doctor_id)
    if status:
        stmt = stmt.where(Encounter.status == status)
    rows = s.execute(stmt.order_by(Encounter.created_at.desc()).limit(100)).scalars().all()
    audit("encounter.list", "encounters", user, patient_ref(patient_id), session=s)
    return [enc_view(e, s, full=False) for e in rows]


class EncounterIn(BaseModel):
    patient_id: str
    department: str | None = None
    kind: str = Field("opd", pattern="^(opd|ipd|ed)$")
    admission_id: str | None = None


@router.post("/encounters", status_code=201)
def open_encounter(body: EncounterIn, user: User = Depends(require_role("doctor", "nurse")), s=Depends(get_session)):
    e = Encounter(id=new_id("E"), patient_id=body.patient_id, doctor_id=user.doctor_id, department=body.department,
                  kind=body.kind, admission_id=body.admission_id)
    s.add(e)
    encounters.labels(status="opened").inc()
    audit("encounter.create", f"encounter/{e.id}", user, patient_ref(e.patient_id), session=s)
    return enc_view(e, s)


@router.get("/encounters/{eid}")
def get_encounter(eid: str, user: User = Depends(require_role(*CLIN)), s=Depends(get_session)):
    e = _enc(s, eid)
    audit("encounter.read", f"encounter/{eid}", user, patient_ref(e.patient_id), session=s)
    return enc_view(e, s)


@router.get("/encounters/{eid}/history")
def note_history(eid: str, user: User = Depends(require_role("doctor")), s=Depends(get_session)):
    e = _enc(s, eid)
    audit("encounter.history_read", f"encounter/{eid}", user, patient_ref(e.patient_id), session=s)
    return [{"version": v.version, "author_role": v.author_role, "content": v.content, "ts": v.ts}
            for v in s.execute(select(NoteVersion).where(NoteVersion.encounter_id == eid).order_by(NoteVersion.version)).scalars()]


class NoteIn(BaseModel):
    complaints: str | None = Field(None, max_length=4000)
    diagnosis: str | None = Field(None, max_length=2000)
    plan: str | None = Field(None, max_length=4000)


def _version(s, e: Encounter, user: User) -> None:
    s.add(NoteVersion(encounter_id=e.id, version=e.version, author_sub=user.sub, author_role=user.role,
                      content={"complaints": e.complaints, "vitals": e.vitals, "diagnosis": e.diagnosis, "plan": e.plan}))


@router.put("/encounters/{eid}")
def record_notes(eid: str, body: NoteIn, user: User = Depends(require_role("doctor")), s=Depends(get_session)):
    e = _enc(s, eid)
    if e.status == "closed":
        raise Conflict("encounter is closed; amendments keep history but require reopening")
    _version(s, e, user)
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(e, k, v)
    e.version += 1
    if not e.doctor_id:
        e.doctor_id = user.doctor_id
    audit("encounter.update", f"encounter/{eid}", user, patient_ref(e.patient_id), session=s)
    return enc_view(e, s)


class VitalsIn(BaseModel):
    temperature_c: float | None = Field(None, ge=30, le=45)
    pulse_bpm: int | None = Field(None, ge=20, le=250)
    bp_systolic: int | None = Field(None, ge=50, le=260)
    bp_diastolic: int | None = Field(None, ge=30, le=160)
    resp_rate: int | None = Field(None, ge=5, le=60)
    spo2: int | None = Field(None, ge=50, le=100)
    weight_kg: float | None = Field(None, ge=1, le=300)


@router.put("/encounters/{eid}/vitals")
def record_vitals(eid: str, body: VitalsIn, user: User = Depends(require_role("nurse", "doctor")), s=Depends(get_session)):
    e = _enc(s, eid)
    _version(s, e, user)
    e.vitals = {**(e.vitals or {}), **body.model_dump(exclude_none=True), "recorded_at": utcnow().isoformat()}
    e.version += 1
    audit("encounter.vitals", f"encounter/{eid}", user, patient_ref(e.patient_id), session=s)
    return {"id": e.id, "vitals": e.vitals}


class OrderIn(BaseModel):
    tests: list[str] = Field(min_length=1, max_length=20)


@router.post("/encounters/{eid}/orders", status_code=201)
def order_tests(eid: str, body: OrderIn, user: User = Depends(require_role("doctor")), s=Depends(get_session)):
    e = _enc(s, eid)
    o = LabOrder(id=new_id("L"), encounter_id=eid, patient_id=e.patient_id, tests=body.tests)
    s.add(o)
    emit(s, "LabOrdered", {"order_id": o.id, "encounter_id": eid, "patient_id": e.patient_id, "tests": body.tests,
                           "doctor_id": user.doctor_id}, patient_id=e.patient_id)
    audit("lab.order", f"lab_order/{o.id}", user, patient_ref(e.patient_id), session=s)
    return order_view(o)


class RxItem(BaseModel):
    drug_id: str
    name: str
    dose: str = Field(max_length=32)
    dose_mg: float | None = Field(None, ge=0)
    frequency_per_day: int = Field(1, ge=1, le=6)
    days: int = Field(1, ge=1, le=90)


class RxIn(BaseModel):
    encounter_id: str
    items: list[RxItem] = Field(min_length=1, max_length=15)


@router.post("/prescriptions", status_code=201)
def prescribe(body: RxIn, user: User = Depends(require_role("doctor")), s=Depends(get_session)):
    e = _enc(s, body.encounter_id)
    items = [i.model_dump() | {"qty": i.frequency_per_day * i.days} for i in body.items]
    p = Prescription(id=new_id("RX"), encounter_id=e.id, patient_id=e.patient_id, doctor_id=user.doctor_id, items=items)
    s.add(p)
    emit(s, "PrescriptionIssued", {"prescription_id": p.id, "encounter_id": e.id, "patient_id": e.patient_id,
                                   "doctor_id": user.doctor_id, "items": items}, patient_id=e.patient_id)
    prescriptions_issued.inc()
    audit("prescription.create", f"prescription/{p.id}", user, patient_ref(e.patient_id), session=s)
    return rx_view(p)


@router.get("/prescriptions/{rid}")
def get_prescription(rid: str, user: User = Depends(require_role("doctor", "nurse", "pharmacist")), s=Depends(get_session)):
    p = s.get(Prescription, rid)
    if not p:
        raise NotFound("prescription not found")
    audit("prescription.read", f"prescription/{rid}", user, patient_ref(p.patient_id), session=s)
    return rx_view(p)


class CloseIn(BaseModel):
    services: list[str] = Field(default_factory=lambda: ["consultation"])


@router.post("/encounters/{eid}/close")
def close_encounter(eid: str, body: CloseIn, user: User = Depends(require_role("doctor")), s=Depends(get_session)):
    e = _enc(s, eid)
    if e.status == "closed":
        return enc_view(e, s)
    e.status, e.closed_at = "closed", utcnow()
    emit(s, "EncounterClosed", {"encounter_id": e.id, "patient_id": e.patient_id, "department": e.department,
                                "kind": e.kind, "services": body.services, "doctor_id": e.doctor_id}, patient_id=e.patient_id)
    encounters.labels(status="closed").inc()
    audit("encounter.close", f"encounter/{eid}", user, patient_ref(e.patient_id), session=s)
    return enc_view(e, s)


@router.get("/patients/{pid}/allergies")
def get_allergies(pid: str, request: Request,
                  user: User = Depends(require_role("doctor", "nurse", "pharmacist", "patient")), s=Depends(get_session)):
    check_patient_scope(user, pid, request)
    audit("allergy.read", f"patient/{pid}/allergies", user, patient_ref(pid), session=s)
    return [allergy_view(a) for a in s.execute(select(Allergy).where(Allergy.patient_id == pid)).scalars()]


class AllergyIn(BaseModel):
    substance: str = Field(max_length=64)
    reaction: str = Field("", max_length=128)
    severity: str = Field("moderate", pattern="^(mild|moderate|severe)$")


@router.post("/patients/{pid}/allergies", status_code=201)
def add_allergy(pid: str, body: AllergyIn, user: User = Depends(require_role("doctor", "nurse")), s=Depends(get_session)):
    s.add(Allergy(patient_id=pid, **body.model_dump()))
    audit("allergy.create", f"patient/{pid}/allergies", user, patient_ref(pid), session=s)
    return body.model_dump()


@router.get("/patients/{pid}/history")
def history(pid: str, request: Request, user: User = Depends(require_role("doctor", "nurse", "patient")), s=Depends(get_session)):
    check_patient_scope(user, pid, request)
    encs = s.execute(select(Encounter).where(Encounter.patient_id == pid).order_by(Encounter.created_at.desc()).limit(20)).scalars().all()
    audit("history.read", f"patient/{pid}/history", user, patient_ref(pid), session=s)
    if user.role == "patient":  # patients see approved summaries only
        return [{"id": e.id, "department": e.department, "created_at": e.created_at, "status": e.status,
                 "summary": e.summary_final} for e in encs]
    return {"allergies": [allergy_view(a) for a in s.execute(select(Allergy).where(Allergy.patient_id == pid)).scalars()],
            "encounters": [enc_view(e, s, full=True) for e in encs]}


class TriageIn(BaseModel):
    patient_id: str
    encounter_id: str | None = None
    urgency: str = Field(pattern="^(emergency|urgent|standard|routine)$")
    department: str
    reasons: list[str]
    red_flag: bool = False
    source: str = "ai-suggestion"


@router.post("/triage-notes", status_code=201)
def create_triage_note(body: TriageIn, user: User = Depends(require_role("nurse", "doctor")), s=Depends(get_session)):
    t = TriageNote(id=new_id("T"), recorded_by=user.sub, **body.model_dump())
    s.add(t)
    audit("triage.create", f"triage/{t.id}", user, patient_ref(body.patient_id), session=s)
    return triage_view(t)


class SummaryDraftIn(BaseModel):
    kind: str = Field("encounter", pattern="^(encounter|discharge)$")
    text: str = Field(max_length=8000)


@router.post("/encounters/{eid}/summary-draft")
def save_summary_draft(eid: str, body: SummaryDraftIn, user: User = Depends(require_role("doctor")), s=Depends(get_session)):
    e = _enc(s, eid)
    e.summary_draft, e.summary_kind = body.text, body.kind
    audit("summary.draft", f"encounter/{eid}", user, patient_ref(e.patient_id), session=s, purpose="ai-draft")
    return {"id": e.id, "summary_draft": e.summary_draft, "status": "draft"}


class SummaryApproveIn(BaseModel):
    text: str = Field(max_length=8000)


@router.post("/encounters/{eid}/summary/approve")
def approve_summary(eid: str, body: SummaryApproveIn, user: User = Depends(require_role("doctor")), s=Depends(get_session)):
    e = _enc(s, eid)
    e.summary_final, e.summary_approved_by = body.text, user.sub
    audit("summary.approve", f"encounter/{eid}", user, patient_ref(e.patient_id), session=s, purpose="clinician-sign-off")
    return {"id": e.id, "summary_final": e.summary_final, "approved_by": user.sub}


def on_checked_in(s, ev):
    d = ev["data"]
    if s.execute(select(Encounter).where(Encounter.appointment_id == d["appointment_id"])).first():
        return
    s.add(Encounter(id=new_id("E"), patient_id=d["patient_id"], appointment_id=d["appointment_id"],
                    doctor_id=d.get("doctor_id"), department=d.get("department")))
    encounters.labels(status="opened").inc()


def on_lab_result(s, ev):
    d = ev["data"]
    if (o := s.get(LabOrder, d["order_id"])):
        o.status, o.abnormal, o.result_ref = "resulted", bool(d.get("abnormal")), d.get("result_ref")


def on_dispensed(s, ev):
    if (p := s.get(Prescription, ev["data"]["prescription_id"])):
        p.status = "dispensed"


def on_admitted(s, ev):
    d = ev["data"]
    s.add(Encounter(id=new_id("E"), patient_id=d["patient_id"], admission_id=d["admission_id"], kind="ipd",
                    department=d.get("ward_id")))


def on_discharged(s, ev):
    d = ev["data"]
    for e in s.execute(select(Encounter).where(Encounter.admission_id == d["admission_id"], Encounter.status == "open")).scalars():
        e.status, e.closed_at = "closed", utcnow()


HANDLERS = {"PatientCheckedIn": on_checked_in, "LabResultReady": on_lab_result, "MedicationDispensed": on_dispensed,
            "PatientAdmitted": on_admitted, "PatientDischarged": on_discharged}

app = create_app("Clinical Records (EMR) Service", [router], handlers=HANDLERS, on_startup=[startup])
