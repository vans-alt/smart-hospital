"""Pharmacy and Inventory: verification queue, safety review (approve/override with reason),
dispensing, stock and reorder alerts (PHA-1, AG-5)."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import JSON, Float, Integer, String as S, select

from shcommon.app import background, create_app
from shcommon.auth import User, audit, require_role
from shcommon.db import Base, DateTime, Mapped, String, get_session, mapped_column, session_scope, utcnow
from shcommon.errors import Conflict, NotFound, ValidationFailed
from shcommon.events import emit
from shcommon.metrics import pharmacy_dispensed, pharmacy_stock_level, pharmacy_stock_low
from shcommon.privacy import patient_ref


class Drug(Base):
    __tablename__ = "drugs"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    generic: Mapped[str] = mapped_column(String(64))
    category: Mapped[str] = mapped_column(String(32))
    strength_mg: Mapped[float] = mapped_column(Float)
    max_daily_mg: Mapped[float] = mapped_column(Float)
    unit_price: Mapped[float] = mapped_column(Float)
    stock: Mapped[int] = mapped_column(Integer)
    reorder_level: Mapped[int] = mapped_column(Integer)


class RxQueue(Base):
    __tablename__ = "prescription_queue"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)  # prescription id from EMR
    patient_id: Mapped[str] = mapped_column(String(16), index=True)
    encounter_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    doctor_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    items: Mapped[list] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="pending_review")
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    decision: Mapped[str | None] = mapped_column(String(16), nullable=True)
    decision_reason: Mapped[str | None] = mapped_column(S(256), nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    received_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow)
    dispensed_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=True)


DRUGS = [  # synthetic formulary
    ("DR-PARA", "Paracetamol 500mg", "paracetamol", "analgesic", 500, 4000, 2.0, 900, 200),
    ("DR-IBU", "Ibuprofen 400mg", "ibuprofen", "nsaid", 400, 2400, 3.5, 400, 100),
    ("DR-AMOX", "Amoxicillin 500mg", "amoxicillin", "antibiotic", 500, 3000, 8.0, 300, 80),
    ("DR-AZI", "Azithromycin 500mg", "azithromycin", "antibiotic", 500, 500, 25.0, 120, 40),
    ("DR-CIPRO", "Ciprofloxacin 500mg", "ciprofloxacin", "antibiotic", 500, 1500, 9.0, 150, 50),
    ("DR-WARF", "Warfarin 5mg", "warfarin", "anticoagulant", 5, 15, 6.0, 60, 30),
    ("DR-ASP", "Aspirin 75mg", "aspirin", "antiplatelet", 75, 325, 1.5, 500, 100),
    ("DR-CLOP", "Clopidogrel 75mg", "clopidogrel", "antiplatelet", 75, 75, 7.0, 200, 60),
    ("DR-MET", "Metformin 500mg", "metformin", "antidiabetic", 500, 2000, 2.5, 600, 150),
    ("DR-ATOR", "Atorvastatin 20mg", "atorvastatin", "statin", 20, 80, 6.5, 250, 80),
    ("DR-LISI", "Lisinopril 10mg", "lisinopril", "ace_inhibitor", 10, 40, 4.0, 220, 60),
    ("DR-SPIRO", "Spironolactone 25mg", "spironolactone", "diuretic", 25, 100, 5.0, 45, 40),
    ("DR-KCL", "Potassium chloride 600mg", "potassium chloride", "electrolyte", 600, 2400, 3.0, 90, 50),
    ("DR-OME", "Omeprazole 20mg", "omeprazole", "ppi", 20, 40, 3.0, 400, 100),
    ("DR-CET", "Cetirizine 10mg", "cetirizine", "antihistamine", 10, 10, 1.0, 350, 80),
    ("DR-PRED", "Prednisolone 5mg", "prednisolone", "steroid", 5, 60, 2.0, 25, 30),
    ("DR-SIMV", "Simvastatin 20mg", "simvastatin", "statin", 20, 40, 5.0, 120, 40),
    ("DR-CLAR", "Clarithromycin 500mg", "clarithromycin", "antibiotic", 500, 1000, 20.0, 80, 30),
]


def startup() -> None:
    with session_scope() as s:
        if not s.execute(select(Drug).limit(1)).first():
            for i, n, g, c, st, mx, p, stock, rl in DRUGS:
                s.add(Drug(id=i, name=n, generic=g, category=c, strength_mg=st, max_daily_mg=mx, unit_price=p,
                           stock=stock, reorder_level=rl))
    background(stock_gauges, 30, "stock-gauges")


def stock_gauges() -> None:
    with session_scope() as s:
        cats: dict = {}
        for d in s.execute(select(Drug)).scalars():
            cats[d.category] = cats.get(d.category, 0) + d.stock
        for c, n in cats.items():
            pharmacy_stock_level.labels(category=c).set(n)


def drug_view(d: Drug) -> dict:
    return {"id": d.id, "name": d.name, "generic": d.generic, "category": d.category, "strength_mg": d.strength_mg,
            "max_daily_mg": d.max_daily_mg, "unit_price": d.unit_price, "stock": d.stock, "reorder_level": d.reorder_level,
            "low": d.stock <= d.reorder_level}


def rx_view(r: RxQueue) -> dict:
    return {"id": r.id, "patient_id": r.patient_id, "encounter_id": r.encounter_id, "doctor_id": r.doctor_id,
            "items": r.items, "status": r.status, "warnings": r.warnings, "decision": r.decision,
            "decision_reason": r.decision_reason, "received_at": r.received_at, "dispensed_at": r.dispensed_at}


router = APIRouter(prefix="/v1")


@router.get("/pharmacy/queue")
def queue(status: str | None = "pending_review,verified", user: User = Depends(require_role("pharmacist", "doctor", "nurse")),
          s=Depends(get_session)):
    stmt = select(RxQueue)
    if status:
        stmt = stmt.where(RxQueue.status.in_(status.split(",")))
    return [rx_view(r) for r in s.execute(stmt.order_by(RxQueue.received_at.desc()).limit(100)).scalars()]


@router.get("/pharmacy/prescriptions/{rid}")
def get_rx(rid: str, user: User = Depends(require_role("pharmacist", "doctor", "nurse")), s=Depends(get_session)):
    r = s.get(RxQueue, rid)
    if not r:
        raise NotFound("prescription not in pharmacy queue")
    audit("pharmacy.read", f"prescription/{rid}", user, patient_ref(r.patient_id), session=s)
    return rx_view(r)


class WarningsIn(BaseModel):
    warnings: list[dict]


@router.post("/pharmacy/prescriptions/{rid}/warnings")
def save_warnings(rid: str, body: WarningsIn, user: User = Depends(require_role("pharmacist")), s=Depends(get_session)):
    """Pharmacy Safety Agent (L1) stores its warnings; the pharmacist decides."""
    r = s.get(RxQueue, rid)
    if not r:
        raise NotFound("prescription not in pharmacy queue")
    r.warnings = body.warnings
    return rx_view(r)


class ReviewIn(BaseModel):
    decision: str = Field(pattern="^(approve|override|reject)$")
    reason: str | None = Field(None, max_length=256)
    items: list[dict] | None = None  # pharmacist adjustment (e.g. swapped drug)


@router.post("/pharmacy/prescriptions/{rid}/review")
def review(rid: str, body: ReviewIn, user: User = Depends(require_role("pharmacist")), s=Depends(get_session)):
    r = s.get(RxQueue, rid)
    if not r:
        raise NotFound("prescription not in pharmacy queue")
    if body.decision in ("override", "reject") and not body.reason:
        raise ValidationFailed("a reason is required to override or reject")
    if r.warnings and body.decision == "approve" and any(w.get("severity") == "high" for w in r.warnings) and not body.reason:
        raise ValidationFailed("high-severity warnings present: give a reason or adjust the prescription")
    if body.items:
        r.items = body.items
    r.decision, r.decision_reason, r.reviewed_by = body.decision, body.reason, user.sub
    r.status = "rejected" if body.decision == "reject" else "verified"
    audit("pharmacy.review", f"prescription/{rid}:{body.decision}", user, patient_ref(r.patient_id), session=s,
          purpose="medication-safety")
    return rx_view(r)


class DispenseIn(BaseModel):
    prescription_id: str


@router.post("/dispense")
def dispense(body: DispenseIn, user: User = Depends(require_role("pharmacist")), s=Depends(get_session)):
    r = s.get(RxQueue, body.prescription_id)
    if not r:
        raise NotFound("prescription not in pharmacy queue")
    if r.status != "verified":
        raise Conflict(f"prescription is {r.status}; verify it first")
    lines = []
    for it in r.items:
        d = s.get(Drug, it["drug_id"], with_for_update=True)
        if not d:
            raise ValidationFailed(f"unknown drug {it['drug_id']}")
        qty = int(it.get("qty") or 1)
        if d.stock < qty:
            raise Conflict(f"insufficient stock for {d.name}", code="STOCK_INSUFFICIENT")
        d.stock -= qty
        lines.append({"drug_id": d.id, "name": d.name, "qty": qty, "unit_price": d.unit_price})
        if d.stock <= d.reorder_level:
            emit(s, "StockBelowReorderLevel", {"drug_id": d.id, "category": d.category, "level": d.stock,
                                               "reorder_level": d.reorder_level})
            pharmacy_stock_low.labels(category=d.category).inc()
    r.status, r.dispensed_at = "dispensed", utcnow()
    emit(s, "MedicationDispensed", {"prescription_id": r.id, "patient_id": r.patient_id, "encounter_id": r.encounter_id,
                                    "items": lines}, patient_id=r.patient_id)
    pharmacy_dispensed.inc()
    audit("pharmacy.dispense", f"prescription/{r.id}", user, patient_ref(r.patient_id), session=s)
    return rx_view(r) | {"dispensed": lines}


@router.get("/stock")
def stock(low_only: bool = False, user: User = Depends(require_role("pharmacist", "doctor", "administrator", "nurse")),
          s=Depends(get_session)):
    rows = [drug_view(d) for d in s.execute(select(Drug).order_by(Drug.name)).scalars()]
    return [r for r in rows if r["low"]] if low_only else rows


@router.get("/stock/{drug_id}")
def stock_item(drug_id: str, user: User = Depends(require_role("pharmacist", "doctor", "administrator", "nurse")),
               s=Depends(get_session)):
    d = s.get(Drug, drug_id)
    if not d:
        raise NotFound("drug not found")
    return drug_view(d)


class RestockIn(BaseModel):
    qty: int = Field(gt=0, le=10000)


@router.post("/stock/{drug_id}/restock")
def restock(drug_id: str, body: RestockIn, user: User = Depends(require_role("pharmacist", "administrator")), s=Depends(get_session)):
    d = s.get(Drug, drug_id)
    if not d:
        raise NotFound("drug not found")
    d.stock += body.qty
    return drug_view(d)


def on_prescription(s, ev):
    d = ev["data"]
    if s.get(RxQueue, d["prescription_id"]):
        return
    s.add(RxQueue(id=d["prescription_id"], patient_id=d["patient_id"], encounter_id=d.get("encounter_id"),
                  doctor_id=d.get("doctor_id"), items=d["items"]))


app = create_app("Pharmacy and Inventory Service", [router], handlers={"PrescriptionIssued": on_prescription},
                 on_startup=[startup])
