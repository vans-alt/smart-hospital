"""Notification service: templates, scheduling (24 h and 2 h reminders), mock SMS/email provider,
delivery status, retries, idempotent sending (NOT-1). Also receives Alertmanager webhooks."""
import os
import random
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import JSON, Integer, String as S, Text, func, select

from shcommon import http
from shcommon.app import background, create_app
from shcommon.auth import User, require_role
from shcommon.db import Base, DateTime, FailedWork, Mapped, String, get_session, mapped_column, new_id, session_scope, utcnow
from shcommon.errors import NotFound
from shcommon.logging import log
from shcommon.metrics import failed_work, notifications_sent
from shcommon.privacy import patient_ref

FAILURE_RATE = float(os.environ.get("MOCK_FAILURE_RATE", "0.05"))
MAX_ATTEMPTS = 4
IST = timezone(timedelta(hours=5, minutes=30))

TEMPLATES = {
    "welcome": "Welcome to CityCare. Your patient id is {patient_id}.",
    "appointment_confirmed": "Your appointment {appointment_id} in {department} is confirmed for {slot}.",
    "appointment_reminder_24h": "Reminder: appointment {appointment_id} tomorrow at {slot}.",
    "appointment_reminder_2h": "Reminder: appointment {appointment_id} in 2 hours ({slot}).",
    "appointment_rescheduled": "Your appointment {appointment_id} has moved to {slot}.",
    "appointment_cancelled": "Your appointment {appointment_id} has been cancelled.",
    "waitlist_offer": "A {department} slot has opened up. Reply or log in to book it.",
    "lab_result_ready_doctor": "Lab results for order {order_id} are ready{abnormal_text}.",
    "critical_lab_doctor": "CRITICAL lab value on order {order_id} ({test}). Please review and acknowledge now.",
    "stock_low": "Stock for {drug_id} is at {level} (reorder level {reorder_level}).",
    "admitted": "Admission {admission_id} recorded, bed {bed_id}.",
    "discharged": "Discharge for admission {admission_id} completed. Your bill and instructions will follow.",
    "invoice": "Invoice {invoice_id} for INR {amount} is ready. Log in to view the explanation.",
    "payment": "Payment of INR {amount} received for invoice {invoice_id}. Thank you.",
    "triage_escalation": "EMERGENCY triage escalation {ref}: red flags ({flags}). Attend the patient immediately.",
    "approval_waiting": "An AI draft is waiting for your approval: {title}.",
}


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    dedupe_key: Mapped[str] = mapped_column(String(128), unique=True)
    recipient_kind: Mapped[str] = mapped_column(String(12))  # patient|doctor|staff
    recipient_id: Mapped[str] = mapped_column(String(32), index=True)
    channel: Mapped[str] = mapped_column(String(8))
    template: Mapped[str] = mapped_column(String(48))
    params: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(12), default="scheduled")  # scheduled|sent|failed|skipped
    send_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    provider_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sent_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow)


class PlatformAlert(Base):
    __tablename__ = "platform_alerts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64))
    severity: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(12))
    summary: Mapped[str] = mapped_column(Text)
    starts_at: Mapped[str] = mapped_column(String(40))
    received_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow)


def schedule(s, key: str, kind: str, rid: str, template: str, params: dict, send_at=None, channel: str | None = None):
    if s.execute(select(Notification.id).where(Notification.dedupe_key == key)).first():
        return  # idempotent: a repeated event never produces a second message
    s.add(Notification(id=new_id("N"), dedupe_key=key, recipient_kind=kind, recipient_id=rid, template=template,
                       params=params, channel=channel or ("sms" if kind != "staff" else "email"), send_at=send_at or utcnow()))


def _provider_send(channel: str, to: str, text: str) -> str:
    """Mock SMS/e-mail gateway: fails randomly to exercise retries."""
    if random.random() < FAILURE_RATE:
        raise RuntimeError("provider_unavailable")
    return f"mock-{channel}-{random.randint(100000, 999999)}"


def dispatch_due() -> None:
    with session_scope() as s:
        due = s.execute(select(Notification).where(Notification.status == "scheduled", Notification.send_at <= utcnow())
                        .order_by(Notification.send_at).limit(25).with_for_update(skip_locked=True)).scalars().all()
        for n in due:
            n.attempts += 1
            try:
                to = n.recipient_id
                if n.recipient_kind == "patient" and n.recipient_id.startswith("P-"):
                    contact = http.call("patient", "GET", f"/v1/patients/{n.recipient_id}/contact", token=http.service_token())
                    n.channel = contact.get("preferred_channel") or n.channel
                    to = contact.get("phone") if n.channel == "sms" else (contact.get("email") or contact.get("phone"))
                text = TEMPLATES[n.template].format(**{k: v for k, v in n.params.items()})
                n.provider_ref = _provider_send(n.channel, to, text)
                n.status, n.sent_at = "sent", utcnow()
                notifications_sent.labels(channel=n.channel, status="sent", template=n.template).inc()
                log("notification.sent", operation=n.template, status="sent", patient_ref=patient_ref(n.recipient_id)
                    if n.recipient_kind == "patient" else None)
            except Exception as exc:
                n.last_error = str(exc)[:64]
                if n.attempts >= MAX_ATTEMPTS:
                    n.status = "failed"
                    s.add(FailedWork(kind="notification", reference=n.id, error_code="NOTIFY_FAILED", payload={"template": n.template}))
                    notifications_sent.labels(channel=n.channel, status="failed", template=n.template).inc()
                else:
                    n.send_at = utcnow() + timedelta(seconds=5 * 2 ** n.attempts)  # backoff
                    notifications_sent.labels(channel=n.channel, status="retry", template=n.template).inc()
                log("notification.attempt_failed", 30, operation=n.template, error_code="NOTIFY_FAILED")
        open_failed = s.execute(select(func.count()).select_from(FailedWork).where(FailedWork.kind == "notification",
                                                                                  FailedWork.resolved.is_(False))).scalar()
        failed_work.labels(service="notification-service", kind="notification").set(open_failed)


def _slot_dt(slot: str) -> datetime:
    return datetime.fromisoformat(slot).replace(tzinfo=IST)


def on_booked(s, ev):
    d, eid = ev["data"], ev["event_id"]
    p = {"appointment_id": d["appointment_id"], "department": d["department"], "slot": d["slot"]}
    schedule(s, f"{eid}:confirm", "patient", d["patient_id"], "appointment_confirmed", p)
    slot = _slot_dt(d["slot"])
    for hours, tpl in ((24, "appointment_reminder_24h"), (2, "appointment_reminder_2h")):
        at = slot - timedelta(hours=hours)
        if at > utcnow():
            schedule(s, f"{d['appointment_id']}:{tpl}:{d['slot']}", "patient", d["patient_id"], tpl, p, send_at=at)


def on_rescheduled(s, ev):
    d = ev["data"]
    # cancel reminders for the old slot, schedule new ones
    for n in s.execute(select(Notification).where(Notification.dedupe_key.like(f"{d['appointment_id']}:appointment_reminder%"),
                                                  Notification.status == "scheduled")).scalars():
        n.status = "skipped"
    schedule(s, f"{ev['event_id']}:resched", "patient", d["patient_id"], "appointment_rescheduled",
             {"appointment_id": d["appointment_id"], "slot": d["slot"]})
    on_booked(s, {"event_id": ev["event_id"] + "b", "data": d})


def on_cancelled(s, ev):
    d = ev["data"]
    for n in s.execute(select(Notification).where(Notification.dedupe_key.like(f"{d['appointment_id']}:%"),
                                                  Notification.status == "scheduled")).scalars():
        n.status = "skipped"
    schedule(s, f"{ev['event_id']}:cancel", "patient", d["patient_id"], "appointment_cancelled", {"appointment_id": d["appointment_id"]})
    if d.get("offered_patient_id"):
        schedule(s, f"{ev['event_id']}:offer", "patient", d["offered_patient_id"], "waitlist_offer", {"department": d["department"]})


def on_lab_ready(s, ev):
    d = ev["data"]
    schedule(s, f"{ev['event_id']}:doc", "doctor", d.get("doctor_id") or "on-call", "lab_result_ready_doctor",
             {"order_id": d["order_id"], "abnormal_text": " (abnormal values flagged)" if d.get("abnormal") else ""})


def on_critical(s, ev):
    d = ev["data"]
    schedule(s, f"{ev['event_id']}:crit", "doctor", d.get("doctor_id") or "on-call", "critical_lab_doctor",
             {"order_id": d["order_id"], "test": d["test"]}, channel="sms")


HANDLERS = {
    "PatientRegistered": lambda s, e: schedule(s, f"{e['event_id']}:w", "patient", e["data"]["patient_id"], "welcome", {"patient_id": e["data"]["patient_id"]}),
    "AppointmentBooked": on_booked, "AppointmentRescheduled": on_rescheduled, "AppointmentCancelled": on_cancelled,
    "LabResultReady": on_lab_ready, "CriticalLabValueDetected": on_critical,
    "StockBelowReorderLevel": lambda s, e: schedule(s, f"{e['event_id']}:stock", "staff", "pharmacy-store", "stock_low",
                                                    {k: e["data"][k] for k in ("drug_id", "level", "reorder_level")}),
    "PatientAdmitted": lambda s, e: schedule(s, f"{e['event_id']}:adm", "patient", e["data"]["patient_id"], "admitted",
                                             {"admission_id": e["data"]["admission_id"], "bed_id": e["data"]["bed_id"]}),
    "PatientDischarged": lambda s, e: schedule(s, f"{e['event_id']}:dis", "patient", e["data"]["patient_id"], "discharged",
                                               {"admission_id": e["data"]["admission_id"]}),
    "InvoiceGenerated": lambda s, e: schedule(s, f"{e['event_id']}:inv", "patient", e["data"]["patient_id"], "invoice",
                                              {"invoice_id": e["data"]["invoice_id"], "amount": e["data"]["amount"]}),
    "PaymentReceived": lambda s, e: schedule(s, f"{e['event_id']}:pay", "patient", e["data"]["patient_id"], "payment",
                                             {"invoice_id": e["data"]["invoice_id"], "amount": e["data"]["amount"]}),
}


def n_view(n: Notification) -> dict:
    return {"id": n.id, "recipient_kind": n.recipient_kind, "recipient_id": n.recipient_id, "channel": n.channel,
            "template": n.template, "text": TEMPLATES[n.template].format(**n.params) if n.template in TEMPLATES else "",
            "status": n.status, "attempts": n.attempts, "send_at": n.send_at, "sent_at": n.sent_at, "provider_ref": n.provider_ref}


router = APIRouter(prefix="/v1")


class NotifyIn(BaseModel):
    recipient_kind: str = Field(pattern="^(patient|doctor|staff)$")
    recipient_id: str
    template: str
    params: dict = Field(default_factory=dict)
    channel: str | None = Field(None, pattern="^(sms|email)$")
    dedupe_key: str | None = None


@router.post("/notifications", status_code=201)
def create(body: NotifyIn, user: User = Depends(require_role("receptionist", "doctor", "nurse", "billing_officer", "administrator")),
           s=Depends(get_session)):
    if body.template not in TEMPLATES:
        raise NotFound("unknown template")
    key = body.dedupe_key or new_id("manual")
    schedule(s, key, body.recipient_kind, body.recipient_id, body.template, body.params, channel=body.channel)
    s.flush()
    n = s.execute(select(Notification).where(Notification.dedupe_key == key)).scalar_one()
    return n_view(n)


@router.get("/notifications")
def list_n(recipient_id: str | None = None, status: str | None = None, limit: int = 50, request: Request = None,
           user: User = Depends(require_role("patient", "doctor", "receptionist", "administrator", "nurse", "pharmacist")),
           s=Depends(get_session)):
    if user.role == "patient":
        recipient_id = user.patient_id
    elif user.role == "doctor" and not recipient_id:
        recipient_id = user.doctor_id
    stmt = select(Notification)
    if recipient_id:
        stmt = stmt.where(Notification.recipient_id == recipient_id)
    if status:
        stmt = stmt.where(Notification.status == status)
    return [n_view(n) for n in s.execute(stmt.order_by(Notification.created_at.desc()).limit(min(limit, 200))).scalars()]


@router.get("/notifications/{nid}")
def get_n(nid: str, user: User = Depends(require_role("doctor", "receptionist", "administrator")), s=Depends(get_session)):
    n = s.get(Notification, nid)
    if not n:
        raise NotFound("notification not found")
    return n_view(n)


@router.get("/templates")
def templates():
    return TEMPLATES


@router.post("/alerts/webhook")
async def alert_webhook(request: Request, s=Depends(get_session)):
    """Alertmanager 'action group' receiver: stores firing/resolved alerts for the on-call view."""
    body = await request.json()
    for a in body.get("alerts", []):
        lab = a.get("labels", {})
        s.add(PlatformAlert(name=lab.get("alertname", "?")[:64], severity=lab.get("severity", "?")[:8], status=a.get("status", "?"),
                            summary=(a.get("annotations", {}).get("summary") or "")[:1000], starts_at=a.get("startsAt", "")))
        log("alert.received", 30, operation=lab.get("alertname"), status=a.get("status"))
    return {"received": len(body.get("alerts", []))}


@router.get("/alerts")
def list_alerts(user: User = Depends(require_role("sre", "administrator")), s=Depends(get_session)):
    return [{"name": a.name, "severity": a.severity, "status": a.status, "summary": a.summary, "starts_at": a.starts_at,
             "received_at": a.received_at} for a in s.execute(select(PlatformAlert).order_by(PlatformAlert.id.desc()).limit(100)).scalars()]


app = create_app("Notification Service", [router], handlers=HANDLERS, produce_events=False,
                 on_startup=[lambda: background(dispatch_due, 3, "dispatcher")])


def _redrive_notification(db, f) -> None:
    n = db.get(Notification, f.reference)
    if n:
        n.status, n.attempts, n.send_at = "scheduled", 0, utcnow()


from shcommon.app import REDRIVE  # noqa: E402
REDRIVE["notification"] = _redrive_notification
