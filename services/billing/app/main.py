"""Billing and Insurance: charges collected from events, itemised invoices (with PDF), payments,
mock insurer and claim pre-check (BIL-1, BIL-2). Discharge -> invoice is a choreographed saga step."""
import re
from datetime import datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import JSON, Float, Integer, LargeBinary, select

from shcommon import http
from shcommon.app import create_app
from shcommon.auth import User, audit, check_patient_scope, require_role
from shcommon.db import Base, DateTime, Mapped, String, get_session, mapped_column, new_id, utcnow
from shcommon.errors import Conflict, NotFound, ValidationFailed
from shcommon.events import emit
from shcommon.metrics import invoice_amount, invoices_generated, payments
from shcommon.privacy import patient_ref

TARIFF = {"consultation": 500.0, "procedure": 1500.0, "emergency_consultation": 1000.0, "registration": 100.0}


class Charge(Base):
    __tablename__ = "charges"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    patient_id: Mapped[str] = mapped_column(String(16), index=True)
    source: Mapped[str] = mapped_column(String(32))
    source_ref: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(String(128))
    category: Mapped[str] = mapped_column(String(16))  # consultation|lab|pharmacy|bed|other
    qty: Mapped[float] = mapped_column(Float, default=1)
    unit_price: Mapped[float] = mapped_column(Float)
    amount: Mapped[float] = mapped_column(Float)
    kind: Mapped[str] = mapped_column(String(4), default="opd")
    admission_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    invoice_id: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow)


class Invoice(Base):
    __tablename__ = "invoices"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(16), index=True)
    kind: Mapped[str] = mapped_column(String(4))
    admission_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    total: Mapped[float] = mapped_column(Float)
    paid: Mapped[float] = mapped_column(Float, default=0)
    status: Mapped[str] = mapped_column(String(12), default="issued")
    pdf: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow)


class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    invoice_id: Mapped[str] = mapped_column(String(16), index=True)
    amount: Mapped[float] = mapped_column(Float)
    method: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow)


class Claim(Base):
    __tablename__ = "claims"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    invoice_id: Mapped[str] = mapped_column(String(16), index=True)
    insurer: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    findings: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow)


class Admission(Base):  # local projection of bed-ward events for bed charges
    __tablename__ = "admission_projection"
    admission_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    patient_id: Mapped[str] = mapped_column(String(16))
    ward_id: Mapped[str] = mapped_column(String(32))
    rate: Mapped[float] = mapped_column(Float)
    admitted_at: Mapped[object] = mapped_column(DateTime(timezone=True))


def _pdf(lines: list[str]) -> bytes:
    """Minimal single-page PDF (Helvetica) - enough for an itemised invoice document."""
    esc = lambda t: t.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    body = "BT /F1 11 Tf 50 800 Td 14 TL " + " ".join(f"({esc(l)}) '" for l in lines) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(body)} >>\nstream\n{body}\nendstream", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1", "replace")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


def charge_view(c: Charge) -> dict:
    return {"id": c.id, "description": c.description, "category": c.category, "qty": c.qty, "unit_price": c.unit_price,
            "amount": c.amount, "source_ref": c.source_ref, "kind": c.kind, "invoice_id": c.invoice_id, "created_at": c.created_at}


def invoice_view(inv: Invoice, s) -> dict:
    items = [charge_view(c) for c in s.execute(select(Charge).where(Charge.invoice_id == inv.id).order_by(Charge.id)).scalars()]
    subtotals: dict = {}
    for i in items:
        subtotals[i["category"]] = round(subtotals.get(i["category"], 0) + i["amount"], 2)
    return {"id": inv.id, "patient_id": inv.patient_id, "kind": inv.kind, "admission_id": inv.admission_id,
            "total": inv.total, "paid": inv.paid, "balance": round(inv.total - inv.paid, 2), "status": inv.status,
            "created_at": inv.created_at, "items": items, "subtotals": subtotals,
            "reconciled": abs(sum(i["amount"] for i in items) - inv.total) < 0.01}


def _make_invoice(s, patient_id: str, kind: str, admission_id: str | None = None) -> Invoice:
    stmt = select(Charge).where(Charge.patient_id == patient_id, Charge.invoice_id.is_(None))
    if admission_id:
        stmt = stmt.where((Charge.admission_id == admission_id) | (Charge.kind == "opd"))
    charges = s.execute(stmt).scalars().all()
    if not charges:
        raise Conflict("no unbilled charges for this patient", code="NOTHING_TO_BILL")
    inv = Invoice(id=new_id("INV"), patient_id=patient_id, kind=kind, admission_id=admission_id,
                  total=round(sum(c.amount for c in charges), 2))
    s.add(inv)
    for c in charges:
        c.invoice_id = inv.id
    lines = ["CityCare Multi-Specialty Hospital (synthetic training data)", f"Invoice {inv.id}   Type: {kind.upper()}",
             f"Patient ref: {patient_ref(patient_id)}   Date: {datetime.now():%Y-%m-%d}", ""]
    lines += [f"{c.description[:48]:<48} {c.qty:>5g} x {c.unit_price:>8.2f} = {c.amount:>10.2f}" for c in charges]
    lines += ["", f"TOTAL (INR): {inv.total:.2f}"]
    inv.pdf = _pdf(lines)
    emit(s, "InvoiceGenerated", {"invoice_id": inv.id, "patient_id": patient_id, "amount": inv.total, "kind": kind},
         patient_id=patient_id)
    invoices_generated.labels(type=kind).inc()
    invoice_amount.labels(type=kind).inc(inv.total)
    return inv


router = APIRouter(prefix="/v1")
BILL = ("billing_officer", "administrator")


@router.get("/charges")
def list_charges(patient_id: str, unbilled: bool = False, user: User = Depends(require_role(*BILL)), s=Depends(get_session)):
    stmt = select(Charge).where(Charge.patient_id == patient_id)
    if unbilled:
        stmt = stmt.where(Charge.invoice_id.is_(None))
    return [charge_view(c) for c in s.execute(stmt.order_by(Charge.id)).scalars()]


class InvoiceIn(BaseModel):
    patient_id: str
    kind: str = Field("opd", pattern="^(opd|ipd)$")


@router.post("/invoices", status_code=201)
def generate_invoice(body: InvoiceIn, user: User = Depends(require_role("billing_officer")), s=Depends(get_session)):
    inv = _make_invoice(s, body.patient_id, body.kind)
    audit("invoice.create", f"invoice/{inv.id}", user, patient_ref(body.patient_id), session=s, purpose="billing")
    return invoice_view(inv, s)


@router.get("/invoices")
def list_invoices(patient_id: str | None = None, status: str | None = None, request: Request = None,
                  user: User = Depends(require_role("patient", *BILL)), s=Depends(get_session)):
    if user.role == "patient":
        patient_id = user.patient_id
    stmt = select(Invoice)
    if patient_id:
        stmt = stmt.where(Invoice.patient_id == patient_id)
    if status:
        stmt = stmt.where(Invoice.status == status)
    return [{"id": i.id, "patient_id": i.patient_id, "kind": i.kind, "total": i.total, "paid": i.paid, "status": i.status,
             "created_at": i.created_at} for i in s.execute(stmt.order_by(Invoice.created_at.desc()).limit(100)).scalars()]


def _inv(s, iid: str, user: User, request: Request) -> Invoice:
    inv = s.get(Invoice, iid)
    if not inv:
        raise NotFound("invoice not found")
    check_patient_scope(user, inv.patient_id, request)
    return inv


@router.get("/invoices/{iid}")
def get_invoice(iid: str, request: Request, user: User = Depends(require_role("patient", *BILL)), s=Depends(get_session)):
    inv = _inv(s, iid, user, request)
    audit("invoice.read", f"invoice/{iid}", user, patient_ref(inv.patient_id), session=s, purpose="billing")
    return invoice_view(inv, s)


@router.get("/invoices/{iid}/pdf")
def invoice_pdf(iid: str, request: Request, user: User = Depends(require_role("patient", *BILL)), s=Depends(get_session)):
    inv = _inv(s, iid, user, request)
    return Response(inv.pdf or b"", media_type="application/pdf",
                    headers={"content-disposition": f'inline; filename="{iid}.pdf"'})


class PaymentIn(BaseModel):
    invoice_id: str
    amount: float = Field(gt=0)
    method: str = Field("cash", pattern="^(cash|card|upi|insurance)$")


@router.post("/payments", status_code=201)
def record_payment(body: PaymentIn, user: User = Depends(require_role("billing_officer")), s=Depends(get_session)):
    inv = s.get(Invoice, body.invoice_id)
    if not inv:
        raise NotFound("invoice not found")
    if body.amount > round(inv.total - inv.paid, 2) + 0.001:
        raise ValidationFailed("payment exceeds balance")
    p = Payment(id=new_id("PAY"), invoice_id=inv.id, amount=body.amount, method=body.method)
    s.add(p)
    inv.paid = round(inv.paid + body.amount, 2)
    inv.status = "paid" if inv.paid >= inv.total - 0.001 else "part_paid"
    emit(s, "PaymentReceived", {"invoice_id": inv.id, "patient_id": inv.patient_id, "amount": body.amount}, patient_id=inv.patient_id)
    payments.inc()
    audit("payment.create", f"invoice/{inv.id}", user, patient_ref(inv.patient_id), session=s, purpose="billing")
    return {"payment_id": p.id, "invoice": invoice_view(inv, s)}


class PrecheckIn(BaseModel):
    invoice_id: str
    insurer: str | None = None
    documents: list[str] = Field(default_factory=list)
    diagnosis_codes: list[str] = Field(default_factory=list)


REQUIRED_DOCS = {"always": ["claim_form", "id_proof", "policy_card"], "ipd": ["discharge_summary"],
                 "lab": ["lab_reports"], "pharmacy": ["prescriptions"]}
ICD10 = re.compile(r"^[A-TV-Z][0-9][0-9AB](\.[0-9A-TV-Z]{1,4})?$")
LIMITS = {"Star Health": 200000, "Care Insure": 150000, "Govt Scheme": 50000}


def precheck(s, body: PrecheckIn) -> dict:
    inv = s.get(Invoice, body.invoice_id)
    if not inv:
        raise NotFound("invoice not found")
    view = invoice_view(inv, s)
    cats = set(view["subtotals"])
    required = list(REQUIRED_DOCS["always"])
    if inv.kind == "ipd":
        required += REQUIRED_DOCS["ipd"]
    if "lab" in cats:
        required += REQUIRED_DOCS["lab"]
    if "pharmacy" in cats:
        required += REQUIRED_DOCS["pharmacy"]
    findings = [{"type": "missing_document", "item": d, "rule": "tariff-and-claim-rules#required-documents"}
                for d in required if d not in body.documents]
    if not body.diagnosis_codes:
        findings.append({"type": "coding", "item": "diagnosis code (ICD-10) missing", "rule": "tariff-and-claim-rules#coding"})
    for c in body.diagnosis_codes:
        if not ICD10.match(c.upper()):
            findings.append({"type": "coding", "item": f"'{c}' is not a valid ICD-10 format", "rule": "tariff-and-claim-rules#coding"})
    if not body.insurer:
        findings.append({"type": "policy", "item": "insurer not specified", "rule": "tariff-and-claim-rules#policy"})
    elif body.insurer not in LIMITS:
        findings.append({"type": "policy", "item": f"insurer '{body.insurer}' not empanelled", "rule": "tariff-and-claim-rules#empanelment"})
    elif inv.total > LIMITS[body.insurer]:
        findings.append({"type": "limit", "item": f"amount {inv.total:.2f} exceeds {body.insurer} limit {LIMITS[body.insurer]}",
                         "rule": "tariff-and-claim-rules#limits"})
    if not view["reconciled"]:
        findings.append({"type": "reconciliation", "item": "invoice lines do not add up to total", "rule": "billing#reconcile"})
    return {"invoice_id": inv.id, "total": inv.total, "ready_to_submit": not findings, "findings": findings,
            "required_documents": required}


@router.post("/claims/precheck")
def claim_precheck(body: PrecheckIn, user: User = Depends(require_role("billing_officer")), s=Depends(get_session)):
    result = precheck(s, body)
    s.add(Claim(id=new_id("CL"), invoice_id=body.invoice_id, insurer=body.insurer or "-", status="prechecked",
                findings=result["findings"]))
    return result


@router.post("/claims/submit")
def submit_claim(body: PrecheckIn, user: User = Depends(require_role("billing_officer")), s=Depends(get_session)):
    """Mock insurer: accepts only claims that pass the pre-check."""
    result = precheck(s, body)
    status = "accepted" if result["ready_to_submit"] else "rejected"
    c = Claim(id=new_id("CL"), invoice_id=body.invoice_id, insurer=body.insurer or "-", status=status, findings=result["findings"])
    s.add(c)
    inv = s.get(Invoice, body.invoice_id)
    audit("claim.submit", f"claim/{c.id}", user, patient_ref(inv.patient_id), session=s, purpose="billing")
    return {"claim_id": c.id, "status": status, "insurer_reference": f"MOCK-{c.id}" if status == "accepted" else None,
            "findings": result["findings"]}


@router.get("/tariff")
def tariff():
    return {"services": TARIFF, "bed_rates": "per ward (bed-ward service)", "lab": "per test (lab catalogue)",
            "pharmacy": "unit price x qty"}


# ---------------------------------------------------------------- event handlers (saga participants)
def _charge(s, patient_id, source, ref, desc, cat, qty, price, kind="opd", admission_id=None):
    if s.execute(select(Charge).where(Charge.source_ref == ref, Charge.description == desc)).first():
        return  # idempotent per source line
    s.add(Charge(patient_id=patient_id, source=source, source_ref=ref, description=desc, category=cat, qty=qty,
                 unit_price=price, amount=round(qty * price, 2), kind=kind, admission_id=admission_id))


def _open_admission(s, patient_id):
    return s.execute(select(Admission).where(Admission.patient_id == patient_id)).scalars().first()


def on_registered(s, ev):
    _charge(s, ev["data"]["patient_id"], "patient", f"reg/{ev['data']['patient_id']}", "Registration fee", "other", 1, TARIFF["registration"])


def on_encounter_closed(s, ev):
    d = ev["data"]
    adm = _open_admission(s, d["patient_id"])
    for svc in d.get("services", ["consultation"]):
        price = TARIFF.get(svc, TARIFF["consultation"])
        _charge(s, d["patient_id"], "emr", f"enc/{d['encounter_id']}", f"{svc.replace('_', ' ').title()} ({d.get('department') or 'OPD'})",
                "consultation", 1, price, "ipd" if adm else "opd", adm.admission_id if adm else None)


def on_lab_result(s, ev):
    d = ev["data"]
    adm = _open_admission(s, d["patient_id"])
    for t in d.get("tests", []):
        _charge(s, d["patient_id"], "lab", f"lab/{d['order_id']}", f"Lab test {t['code']}", "lab", 1, float(t["price"]),
                "ipd" if adm else "opd", adm.admission_id if adm else None)


def on_dispensed(s, ev):
    d = ev["data"]
    adm = _open_admission(s, d["patient_id"])
    for it in d.get("items", []):
        _charge(s, d["patient_id"], "pharmacy", f"rx/{d['prescription_id']}", it["name"], "pharmacy", it["qty"],
                float(it["unit_price"]), "ipd" if adm else "opd", adm.admission_id if adm else None)


def on_admitted(s, ev):
    d = ev["data"]
    if not s.get(Admission, d["admission_id"]):
        s.add(Admission(admission_id=d["admission_id"], patient_id=d["patient_id"], ward_id=d["ward_id"],
                        rate=float(d.get("rate_per_day", 2000)), admitted_at=datetime.fromisoformat(d["admitted_at"])))


def on_discharged(s, ev):
    d = ev["data"]
    adm = s.get(Admission, d["admission_id"])
    rate = adm.rate if adm else float(d.get("rate_per_day", 2000))
    days = max(1, int(d.get("days", 1)))
    _charge(s, d["patient_id"], "bed_ward", f"adm/{d['admission_id']}", f"Bed charges ({d.get('ward_id')})", "bed", days, rate,
            "ipd", d["admission_id"])
    s.flush()
    if adm:
        s.delete(adm)
    s.flush()
    try:
        _make_invoice(s, d["patient_id"], "ipd", d["admission_id"])  # saga: discharge -> invoice
    except Conflict:
        pass


HANDLERS = {"PatientRegistered": on_registered, "EncounterClosed": on_encounter_closed, "LabResultReady": on_lab_result,
            "MedicationDispensed": on_dispensed, "PatientAdmitted": on_admitted, "PatientDischarged": on_discharged}

app = create_app("Billing and Insurance Service", [router], handlers=HANDLERS)
