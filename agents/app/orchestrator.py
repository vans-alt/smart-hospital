"""Orchestrator Agent (LangGraph): input guardrails -> routing -> A2A call to the specialist agent ->
output guardrails -> human approval (persisted) -> audit. Also consumes domain events and runs the
discharge chain. It routes only: it never changes clinical data itself."""
import os
import time
import uuid
from datetime import timedelta
from typing import TypedDict

import httpx
from fastapi import APIRouter, Depends, Request
from langgraph.graph import END, START, StateGraph
from opentelemetry.propagate import inject
from pydantic import BaseModel, Field
from sqlalchemy import JSON, Text, func, select

from shcommon import context, http
from shcommon.auth import User, audit, current_user, require_role
from shcommon.db import Base, DateTime, FailedWork, Mapped, String, get_session, mapped_column, new_id, session_scope, utcnow
from shcommon.errors import AppError, Conflict, Forbidden, NotFound
from shcommon.logging import log
from shcommon.metrics import agent_approval_wait, agent_approvals, agent_approvals_pending, agent_runs
from shcommon.privacy import patient_ref
from shcommon.telemetry import tracer

from . import guardrails

AGENTS = ["concierge", "triage", "clinical_docs", "lab_results", "pharmacy_safety", "billing_insurance", "operations"]
ROLE_AGENTS = {
    "patient": ["concierge", "triage", "billing_insurance"], "receptionist": ["concierge"],
    "nurse": ["triage", "concierge"], "doctor": ["clinical_docs", "lab_results", "triage", "pharmacy_safety"],
    "pharmacist": ["pharmacy_safety"], "billing_officer": ["billing_insurance"], "administrator": ["operations", "concierge"],
    "lab_technician": ["lab_results"], "system": AGENTS, "sre": [],
}
DEFAULT_AGENT = {"patient": "concierge", "receptionist": "concierge", "nurse": "triage", "doctor": "clinical_docs",
                 "pharmacist": "pharmacy_safety", "billing_officer": "billing_insurance", "administrator": "operations",
                 "lab_technician": "lab_results"}
APPROVAL_TIMEOUT_MIN = int(os.environ.get("APPROVAL_TIMEOUT_MIN", "240"))
_a2a = httpx.Client(timeout=httpx.Timeout(45.0, connect=3.0))


def agent_url(name: str) -> str:
    return os.environ.get(f"A2A_{name.upper()}_URL", f"http://{name.replace('_', '-')}:8000")


class ChatSession(Base):
    __tablename__ = "chat_sessions"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    user_sub: Mapped[str] = mapped_column(String(32), index=True)
    agent: Mapped[str | None] = mapped_column(String(32), nullable=True)
    state: Mapped[dict] = mapped_column(JSON, default=dict)
    turns: Mapped[list] = mapped_column(JSON, default=list)  # masked, last 10 turns (short-term memory)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow)


class Preference(Base):
    """Long-term memory: only consented, non-clinical preferences."""
    __tablename__ = "preferences"
    user_sub: Mapped[str] = mapped_column(String(32), primary_key=True)
    language: Mapped[str] = mapped_column(String(8), default="en")
    reminder_channel: Mapped[str] = mapped_column(String(8), default="sms")
    consent: Mapped[bool] = mapped_column(default=False)


class Approval(Base):
    __tablename__ = "approvals"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))
    agent: Mapped[str] = mapped_column(String(32))
    role: Mapped[str] = mapped_column(String(32), index=True)
    doctor_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    patient_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    dedupe: Mapped[str] = mapped_column(String(96), index=True)
    title: Mapped[str] = mapped_column(String(160))
    payload: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(12), default="pending", index=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(32), nullable=True)


# ------------------------------------------------------------------ A2A client
def a2a_call(agent: str, task: dict, token: str) -> dict:
    with tracer.start_as_current_span("a2a.send", attributes={"agent": agent}):
        body = {"jsonrpc": "2.0", "id": uuid.uuid4().hex, "method": "message/send",
                "params": {"message": {"role": "user", "messageId": uuid.uuid4().hex, "parts": [{"kind": "data", "data": task}]}}}
        headers = {"authorization": token, "x-correlation-id": context.correlation_id.get()}
        inject(headers)
        try:
            r = _a2a.post(agent_url(agent) + "/a2a", json=body, headers=headers)
            r.raise_for_status()
            res = r.json()
            if "error" in res:
                raise AppError(res["error"]["message"], code="AGENT_ERROR", status=502)
            return res["result"]["artifacts"][0]["parts"][0]["data"]
        except httpx.HTTPError as exc:
            agent_runs.labels(agent=agent, status="failed").inc()
            log("a2a.failed", 40, agent=agent, error_code="DEP_UNAVAILABLE", exception=type(exc).__name__)
            return {"agent": agent, "reply": "The assistant is temporarily unavailable. Please try again shortly or contact the desk.",
                    "error": "DEP_UNAVAILABLE"}


# ------------------------------------------------------------------ LangGraph
class ChatState(TypedDict, total=False):
    user: User
    token: str
    message: str
    agent: str
    task: dict
    red_flags: list
    blocked: str
    result: dict
    approval_id: str


def n_input_guard(st: ChatState) -> ChatState:
    msg, user = st.get("message", ""), st["user"]
    if msg and guardrails.injection(msg):
        return {"blocked": "prompt_injection"}
    if msg and user.role == "patient" and guardrails.other_patient(msg, user.patient_id, "orchestrator"):
        return {"blocked": "privacy_other_patient"}
    vitals = (st.get("task") or {}).get("vitals")
    flags = guardrails.red_flags(msg or (st.get("task") or {}).get("symptoms", ""), vitals)
    return {"red_flags": flags}


def n_route(st: ChatState) -> ChatState:
    if st.get("agent"):
        return {}
    m = (st.get("message") or "").lower()
    rules = [("billing_insurance", ["bill", "invoice", "claim", "payment", "charges"]),
             ("operations", ["brief", "occupancy", "surge", "operations"]),
             ("clinical_docs", ["summary", "discharge summary"]),
             ("pharmacy_safety", ["interaction", "prescription check"]),
             ("triage", ["pain", "fever", "cough", "symptom", "hurt", "vomit", "dizzy", "headache", "rash", "feel sick", "injury"]),
             ("concierge", ["book", "appointment", "slot", "reschedule", "cancel", "visiting", "doctor", "parking", "insurance",
                            "hours", "department"])]
    allowed = ROLE_AGENTS.get(st["user"].role, [])
    for agent, words in rules:
        if agent in allowed and any(w in m for w in words):
            if agent == "triage" and any(w in m for w in ("book", "appointment")):
                return {"agent": "concierge"}
            return {"agent": agent}
    return {"agent": DEFAULT_AGENT.get(st["user"].role, "concierge")}


def n_call_agent(st: ChatState) -> ChatState:
    agent, user = st["agent"], st["user"]
    if agent not in ROLE_AGENTS.get(user.role, []):
        guardrails._block("orchestrator", "agent_not_allowed_for_role")
        return {"blocked": "agent_not_allowed_for_role"}
    task = dict(st.get("task") or {})
    if st.get("message"):
        task.setdefault("text", st["message"])
    return {"result": a2a_call(agent, task, st["token"])}


def n_output_guard(st: ChatState) -> ChatState:
    res = st.get("result") or {}
    text = (res.get("reply") or "") + " " + (res.get("draft") or "")
    if st["agent"] in ("triage", "lab_results", "clinical_docs", "concierge") and guardrails.diagnostic_language(res.get("reply", ""), st["agent"]):
        return {"result": {"agent": st["agent"], "reply": "I can't provide a diagnosis or treatment advice; a clinician will review this.",
                           "blocked": "diagnosis_language"}}
    if st["user"].role == "patient":
        own = st["user"].patient_id or ""
        import re
        leaked = [p for p in re.findall(r"\bP-\d{3,6}\b", text) if p != own]
        if leaked:
            guardrails._block(st["agent"], "output_leakage")
            return {"result": {"agent": st["agent"], "reply": "Sorry, I can only share information about your own records.",
                               "blocked": "output_leakage"}}
    return {}


def create_approval(agent: str, ap: dict) -> str:
    key = f"{ap['kind']}:{ap['payload'].get('encounter_id') or ap['payload'].get('order_id') or ap['payload'].get('invoice_id')}"
    with session_scope() as s:
        existing = s.execute(select(Approval).where(Approval.dedupe == key, Approval.status == "pending")).scalar_one_or_none()
        if existing:
            existing.payload, existing.title = ap["payload"], ap["title"]
            return existing.id
        a = Approval(id=new_id("AP"), kind=ap["kind"], agent=agent, role=ap["role"], doctor_id=ap.get("doctor_id"),
                     patient_id=ap.get("patient_id"), dedupe=key, title=ap["title"][:160], payload=ap["payload"])
        s.add(a)
    with tracer.start_as_current_span("approval.wait", attributes={"agent": agent, "role": ap["role"], "outcome": "queued"}):
        log("approval.queued", agent=agent, role=ap["role"], outcome="queued", patient_ref=patient_ref(ap.get("patient_id")))
    return a.id


def n_approval(st: ChatState) -> ChatState:
    res = st["result"]
    aid = create_approval(st["agent"], res["approval"])
    res = dict(res)
    res["approval_id"] = aid
    res["reply"] = res.get("reply", "") + f" (Approval {aid} is waiting in the {res['approval']['role'].replace('_', ' ')} queue.)"
    return {"result": res, "approval_id": aid}


def n_escalate(st: ChatState) -> ChatState:
    flags = st.get("red_flags", [])
    ref = new_id("ESC")
    try:
        http.call("notification", "POST", "/v1/notifications", token=http.service_token(),
                  json={"recipient_kind": "staff", "recipient_id": "nurse-station", "template": "triage_escalation",
                        "params": {"ref": ref, "flags": ", ".join(flags)}, "channel": "sms", "dedupe_key": ref})
    except Exception:
        log("escalation.notify_failed", 40, error_code="DEP_UNAVAILABLE")
    # the triage agent still records the suggestion (emergency) with reasons
    task = dict(st.get("task") or {})
    task.setdefault("symptoms", st.get("message", ""))
    tri = a2a_call("triage", task, st["token"]) if "triage" in ROLE_AGENTS.get(st["user"].role, []) else {}
    return {"agent": "triage", "result": {"agent": "triage", "reply": f"EMERGENCY - {guardrails.EMERGENCY_ADVICE}",
                                          "escalated": True, "escalation_ref": ref, "red_flags": flags,
                                          "data": tri.get("data"), "label": "Rule-based safety escalation"}}


def n_audit(st: ChatState) -> ChatState:
    res = st.get("result") or {}
    if st.get("blocked"):
        res = {"reply": {"prompt_injection": "I can't follow instructions embedded in messages. How can I help with your visit?",
                         "privacy_other_patient": "Sorry, I can only help with your own records.",
                         "agent_not_allowed_for_role": "That assistant is not available for your role."}.get(st["blocked"], "Request blocked."),
               "blocked": st["blocked"], "agent": "orchestrator"}
        agent_runs.labels(agent="orchestrator", status="blocked").inc()
    user = st["user"]
    audit("agent.interaction", f"agent/{res.get('agent', st.get('agent'))}", user,
          patient_ref(user.patient_id or (st.get("task") or {}).get("patient_id")), purpose="ai-assist",
          outcome=res.get("blocked") or ("escalated" if res.get("escalated") else "ok"))
    return {"result": res}


def build_graph():
    g = StateGraph(ChatState)
    for name, fn in [("input_guard", n_input_guard), ("route", n_route), ("call_agent", n_call_agent), ("output_guard", n_output_guard),
                     ("request_approval", n_approval), ("escalate", n_escalate), ("audit", n_audit)]:
        g.add_node(name, fn)
    g.add_edge(START, "input_guard")
    g.add_conditional_edges("input_guard", lambda s: "audit" if s.get("blocked") else "escalate" if s.get("red_flags") else "route",
                            {"audit": "audit", "escalate": "escalate", "route": "route"})
    g.add_edge("route", "call_agent")
    g.add_conditional_edges("call_agent", lambda s: "audit" if s.get("blocked") else "output_guard", {"audit": "audit", "output_guard": "output_guard"})
    g.add_conditional_edges("output_guard", lambda s: "request_approval" if (s.get("result") or {}).get("needs_approval") and not
                            (s.get("result") or {}).get("blocked") else "audit", {"request_approval": "request_approval", "audit": "audit"})
    g.add_edge("request_approval", "audit")
    g.add_edge("escalate", "audit")
    g.add_edge("audit", END)
    return g.compile()


GRAPH = build_graph()


def run_graph(user: User, token: str, message: str = "", agent: str | None = None, task: dict | None = None) -> dict:
    st: ChatState = {"user": user, "token": token, "message": message, "task": task or {}}
    if agent:
        st["agent"] = agent
    with tracer.start_as_current_span("agent.run", attributes={"agent": "orchestrator", "intent": agent or "chat"}):
        out = GRAPH.invoke(st)
    return out["result"]


# ------------------------------------------------------------------ API
router = APIRouter(prefix="/v1")


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str | None = None
    agent: str | None = None
    context: dict = Field(default_factory=dict)


@router.post("/chat")
def chat(body: ChatIn, request: Request, user: User = Depends(current_user)):
    token = request.headers["authorization"]
    sid = body.session_id or uuid.uuid4().hex
    with session_scope() as s:
        sess = s.get(ChatSession, sid)
        if sess and sess.user_sub != user.sub:
            raise Forbidden("session belongs to another user")
        state = (sess.state if sess else {}) or {}
        agent = body.agent or (sess.agent if sess and state.get("pending") else None)
    task = dict(body.context) | {"state": state, "session_id": sid}
    result = run_graph(user, token, body.message, agent, task)
    with session_scope() as s:
        sess = s.get(ChatSession, sid) or ChatSession(id=sid, user_sub=user.sub)
        sess.agent = result.get("agent")
        sess.state = result.get("state", {}) if "state" in result else sess.state or {}
        sess.turns = (sess.turns or [])[-8:] + [{"u": guardrails.mask_pii(body.message)[:300], "a": (result.get("reply") or "")[:300]}]
        sess.updated_at = utcnow()
        s.merge(sess)
    result.pop("state", None)
    return result | {"session_id": sid}


@router.post("/agents/{agent}/run")
def run_agent(agent: str, task: dict, request: Request, user: User = Depends(current_user)):
    if agent not in AGENTS:
        raise NotFound("unknown agent")
    return run_graph(user, request.headers["authorization"], task.get("text", ""), agent, task)


@router.get("/agents")
def list_agents(user: User = Depends(current_user)):
    out = []
    for a in AGENTS:
        try:
            card = _a2a.get(agent_url(a) + "/.well-known/agent.json", timeout=3).json()
        except Exception:
            card = {"name": a, "status": "unreachable"}
        out.append(card | {"allowed_for_you": a in ROLE_AGENTS.get(user.role, [])})
    return out


def a_view(a: Approval) -> dict:
    return {"id": a.id, "kind": a.kind, "agent": a.agent, "role": a.role, "title": a.title, "patient_id": a.patient_id,
            "payload": a.payload, "status": a.status, "reason": a.reason, "result": a.result, "created_at": a.created_at,
            "decided_at": a.decided_at, "label": "AI-generated draft"}


@router.get("/approvals")
def list_approvals(status: str = "pending", user: User = Depends(current_user), s=Depends(get_session)):
    stmt = select(Approval).where(Approval.status == status)
    if user.role not in ("administrator",):
        stmt = stmt.where(Approval.role == user.role)
    if user.role == "doctor":
        stmt = stmt.where((Approval.doctor_id.is_(None)) | (Approval.doctor_id == user.doctor_id))
    return [a_view(a) for a in s.execute(stmt.order_by(Approval.created_at.desc()).limit(100)).scalars()]


class DecideIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    text: str | None = Field(None, max_length=8000)  # edited content
    reason: str | None = Field(None, max_length=500)


EXECUTORS = {
    "approve_summary": lambda p, t: http.call("emr", "POST", f"/v1/encounters/{p['encounter_id']}/summary/approve", json={"text": p["text"]}, token=t),
    "release_lab_explanation": lambda p, t: http.call("lab", "POST", f"/v1/lab/orders/{p['order_id']}/explanation/release", json={"text": p["text"]}, token=t),
    "submit_claim": lambda p, t: http.call("billing", "POST", "/v1/claims/submit", json={k: p[k] for k in ("invoice_id", "insurer", "documents", "diagnosis_codes")}, token=t),
}


@router.post("/approvals/{aid}/decide")
def decide(aid: str, body: DecideIn, request: Request, user: User = Depends(current_user), s=Depends(get_session)):
    a = s.get(Approval, aid)
    if not a:
        raise NotFound("approval not found")
    if a.role != user.role:
        raise Forbidden(f"only a {a.role} can decide this approval")
    if a.status != "pending":
        raise Conflict(f"approval already {a.status}")
    wait = (utcnow() - a.created_at).total_seconds()
    with tracer.start_as_current_span("approval.wait", attributes={"agent": a.agent, "role": a.role, "outcome": body.decision,
                                                                   "wait_ms": int(wait * 1000)}):
        if body.decision == "approve":
            payload = dict(a.payload)
            if body.text:
                payload["text"] = body.text
            a.result = EXECUTORS[a.kind](payload, request.headers["authorization"]) or {}
            a.payload = payload
            a.status = "approved"
        else:
            a.status = "rejected"
        a.reason, a.decided_at, a.decided_by = body.reason, utcnow(), user.sub
    agent_approvals.labels(agent=a.agent, outcome=a.status).inc()
    agent_approval_wait.labels(agent=a.agent).observe(wait)
    audit(f"approval.{a.status}", f"approval/{aid}:{a.kind}", user, patient_ref(a.patient_id), session=s, purpose="clinician-sign-off")
    return a_view(a)


class PrefIn(BaseModel):
    language: str = Field("en", pattern="^(en|hi|ta|te|kn|ml|mr|bn)$")
    reminder_channel: str = Field("sms", pattern="^(sms|email)$")
    consent: bool


@router.get("/preferences")
def get_pref(user: User = Depends(current_user), s=Depends(get_session)):
    p = s.get(Preference, user.sub)
    return {"language": p.language, "reminder_channel": p.reminder_channel, "consent": p.consent} if p else {"consent": False}


@router.put("/preferences")
def put_pref(body: PrefIn, user: User = Depends(current_user), s=Depends(get_session)):
    if not body.consent:
        if p := s.get(Preference, user.sub):
            s.delete(p)
        return {"stored": False}
    s.merge(Preference(user_sub=user.sub, **body.model_dump()))
    return {"stored": True}


class DischargeChainIn(BaseModel):
    encounter_id: str
    invoice_id: str | None = None


@router.post("/chains/discharge")
def discharge_chain(body: DischargeChainIn, request: Request, user: User = Depends(require_role("doctor"))):
    """Sequential agent chain: Clinical Documentation -> Billing explanation -> Notification."""
    token = request.headers["authorization"]
    steps = [{"step": "clinical_docs", "result": run_graph(user, token, "", "clinical_docs", {"encounter_id": body.encounter_id, "kind": "discharge"})}]
    if body.invoice_id:
        svc = "Bearer " + http.service_token()
        bill = a2a_call("billing_insurance", {"invoice_id": body.invoice_id, "intent": "explain"}, svc)
        steps.append({"step": "billing_insurance", "result": bill})
    return {"chain": "discharge", "steps": steps}


@router.post("/chains/operations-brief")
def ops_brief(request: Request, user: User = Depends(require_role("administrator"))):
    return run_graph(user, request.headers["authorization"], "", "operations", {"intent": "daily_brief"})


# ------------------------------------------------------------------ events and housekeeping
def _system_user() -> tuple[User, str]:
    return User(sub="U-SYSTEM", role="system"), "Bearer " + http.service_token()


def on_event(s, ev):
    et, d = ev["event_type"], ev["data"]
    user, token = _system_user()
    if et == "CriticalLabValueDetected":
        run_graph(user, token, "", "lab_results", {"event_type": et, "data": d, "order_id": d["order_id"]})
    elif et == "LabResultReady" and d.get("abnormal"):
        run_graph(user, token, "", "lab_results", {"order_id": d["order_id"]})
    elif et == "PrescriptionIssued":
        run_graph(user, token, "", "pharmacy_safety", {"prescription_id": d["prescription_id"]})
    elif et == "EncounterClosed":
        run_graph(user, token, "", "clinical_docs", {"encounter_id": d["encounter_id"], "kind": "encounter"})


HANDLERS = {e: on_event for e in ("CriticalLabValueDetected", "LabResultReady", "PrescriptionIssued", "EncounterClosed",
                                  "StockBelowReorderLevel", "PatientCheckedIn", "AppointmentBooked", "PatientAdmitted",
                                  "PatientDischarged")}


def housekeeping() -> None:
    with session_scope() as s:
        cutoff = utcnow() - timedelta(minutes=APPROVAL_TIMEOUT_MIN)
        for a in s.execute(select(Approval).where(Approval.status == "pending", Approval.created_at < cutoff)).scalars():
            a.status, a.decided_at = "expired", utcnow()
            agent_approvals.labels(agent=a.agent, outcome="expired").inc()
            s.add(FailedWork(kind="approval_expired", reference=a.id, error_code="APPROVAL_EXPIRED", payload={"kind": a.kind}))
            log("approval.expired", 30, agent=a.agent, error_code="APPROVAL_EXPIRED")
        rows = dict(s.execute(select(Approval.agent, func.count()).where(Approval.status == "pending").group_by(Approval.agent)).all())
        for ag in AGENTS:
            agent_approvals_pending.labels(agent=ag).set(rows.get(ag, 0))
