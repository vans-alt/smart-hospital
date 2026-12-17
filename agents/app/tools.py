"""Curated MCP tools over the microservice APIs. Agents never touch databases: every tool calls a
service REST API with the *caller's* token, so the service enforces role and patient scope.
The same registry is exposed as an MCP server (FastMCP, SSE transport) at /mcp."""
import os
import time
from typing import Callable

import httpx

from shcommon import context, http
from shcommon.errors import AppError, Forbidden
from shcommon.metrics import agent_tool_calls
from shcommon.telemetry import tracer

from . import guardrails

PROM = os.environ.get("PROMETHEUS_URL", "http://kube-prometheus-stack-prometheus.monitoring:9090")
TOOLS: dict[str, dict] = {}


def tool(name: str, description: str, write: bool = False):
    def deco(fn: Callable):
        TOOLS[name] = {"fn": fn, "description": description, "write": write}
        return fn
    return deco


def call_tool(agent: str, name: str, token: str | None = None, **kwargs):
    if not guardrails.allowed(agent, name):
        raise Forbidden(f"tool {name} is not allowed for agent {agent}", code="GUARDRAIL_BLOCKED")
    start = time.perf_counter()
    with tracer.start_as_current_span("tool.call", attributes={"tool": name, "agent": agent}) as span:
        try:
            if token:
                context.auth_header.set(token if token.lower().startswith("bearer ") else f"Bearer {token}")
            out = TOOLS[name]["fn"](**kwargs)
            agent_tool_calls.labels(agent=agent, tool=name, status="ok").inc()
            span.set_attribute("status", "ok")
            return out
        except AppError as exc:
            agent_tool_calls.labels(agent=agent, tool=name, status=exc.code).inc()
            span.set_attribute("status", exc.code)
            raise
        finally:
            span.set_attribute("duration_ms", round((time.perf_counter() - start) * 1000, 1))


# ---------------- appointment / doctor tools
@tool("list_departments", "List hospital departments")
def list_departments():
    return http.call("doctor-staff", "GET", "/v1/departments")


@tool("search_slots", "Free appointment slots for a department on a date (optionally morning/afternoon/evening)")
def search_slots(department: str, date: str | None = None, part_of_day: str | None = None, limit: int = 6):
    params = {"department": department, "limit": limit}
    if date:
        params["date"] = date
    if part_of_day:
        params["part_of_day"] = part_of_day
    return http.call("appointment", "GET", "/v1/appointments/search-slots", params=params)


@tool("book_appointment", "Book a slot. Only allowed when the patient has explicitly confirmed.", write=True)
def book_appointment(slot_id: str, patient_id: str, confirmed: bool, channel: str = "agent"):
    if not confirmed:
        raise AppError("Patient confirmation required", code="GUARDRAIL_BLOCKED", status=422)
    return http.call("appointment", "POST", "/v1/appointments", json={"slot_id": slot_id, "patient_id": patient_id, "channel": channel})


@tool("reschedule_appointment", "Move an appointment to another free slot (requires confirmation)", write=True)
def reschedule_appointment(appointment_id: str, slot_id: str, confirmed: bool):
    if not confirmed:
        raise AppError("Patient confirmation required", code="GUARDRAIL_BLOCKED", status=422)
    return http.call("appointment", "PUT", f"/v1/appointments/{appointment_id}", json={"slot_id": slot_id}, retries=1)


@tool("cancel_appointment", "Cancel an appointment (requires confirmation)", write=True)
def cancel_appointment(appointment_id: str, confirmed: bool):
    if not confirmed:
        raise AppError("Patient confirmation required", code="GUARDRAIL_BLOCKED", status=422)
    return http.call("appointment", "POST", f"/v1/appointments/{appointment_id}/cancel")


@tool("list_appointments", "List the caller's appointments (patients see only their own)")
def list_appointments(patient_id: str | None = None, status: str | None = "booked,checked_in"):
    params = {"status": status} if status else {}
    if patient_id:
        params["patient_id"] = patient_id
    return http.call("appointment", "GET", "/v1/appointments", params=params)


@tool("get_patient_contact", "Preferred reminder channel for a patient")
def get_patient_contact(patient_id: str):
    p = http.call("patient", "GET", f"/v1/patients/{patient_id}")
    return {"preferred_channel": p.get("preferred_channel")}


# ---------------- clinical tools
@tool("get_encounter", "Encounter with notes, vitals, allergies, orders and prescriptions")
def get_encounter(encounter_id: str):
    return http.call("emr", "GET", f"/v1/encounters/{encounter_id}")


@tool("get_vitals", "Latest vitals for an encounter")
def get_vitals(encounter_id: str):
    return http.call("emr", "GET", f"/v1/encounters/{encounter_id}").get("vitals", {})


@tool("get_allergies", "Recorded allergies of a patient")
def get_allergies(patient_id: str):
    return http.call("emr", "GET", f"/v1/patients/{patient_id}/allergies")


@tool("create_triage_note", "Store a triage suggestion (labelled AI-generated)", write=True)
def create_triage_note(patient_id: str, urgency: str, department: str, reasons: list, red_flag: bool, encounter_id: str | None = None):
    return http.call("emr", "POST", "/v1/triage-notes", json={"patient_id": patient_id, "encounter_id": encounter_id, "urgency": urgency,
                                                             "department": department, "reasons": reasons, "red_flag": red_flag})


@tool("get_orders", "Lab orders for a patient")
def get_orders(patient_id: str):
    return http.call("lab", "GET", "/v1/lab/orders", params={"patient_id": patient_id})


@tool("get_results", "Lab order with results")
def get_results(order_id: str):
    return http.call("lab", "GET", f"/v1/lab/orders/{order_id}")


@tool("get_result", "Lab order with results")
def get_result(order_id: str):
    return http.call("lab", "GET", f"/v1/lab/orders/{order_id}")


@tool("get_reference_range", "Reference ranges for all lab tests")
def get_reference_range():
    return http.call("lab", "GET", "/v1/lab/reference-ranges")


@tool("save_summary_draft", "Save an AI summary draft on an encounter (draft only)", write=True)
def save_summary_draft(encounter_id: str, kind: str, text: str):
    return http.call("emr", "POST", f"/v1/encounters/{encounter_id}/summary-draft", json={"kind": kind, "text": text})


@tool("save_explanation_draft", "Save a patient-friendly result explanation draft", write=True)
def save_explanation_draft(order_id: str, text: str):
    return http.call("lab", "POST", f"/v1/lab/orders/{order_id}/explanation", json={"text": text})


@tool("notify_doctor", "Send an alert to a doctor (critical values)", write=True)
def notify_doctor(doctor_id: str, order_id: str, test: str, alert_id: str):
    return http.call("notification", "POST", "/v1/notifications",
                     json={"recipient_kind": "doctor", "recipient_id": doctor_id or "on-call", "template": "critical_lab_doctor",
                           "params": {"order_id": order_id, "test": test}, "channel": "sms", "dedupe_key": f"agent:{alert_id}"})


@tool("mark_alert_sent", "Record delivery of a critical alert", write=True)
def mark_alert_sent(alert_id: str):
    return http.call("lab", "POST", f"/v1/lab/critical-alerts/{alert_id}/sent")


# ---------------- pharmacy tools
@tool("get_prescription", "Prescription in the pharmacy queue")
def get_prescription(prescription_id: str):
    return http.call("pharmacy", "GET", f"/v1/pharmacy/prescriptions/{prescription_id}")


@tool("check_stock", "Stock level for a drug")
def check_stock(drug_id: str):
    return http.call("pharmacy", "GET", f"/v1/stock/{drug_id}")


@tool("save_pharmacy_warnings", "Attach safety warnings to a prescription for pharmacist review", write=True)
def save_pharmacy_warnings(prescription_id: str, warnings: list):
    return http.call("pharmacy", "POST", f"/v1/pharmacy/prescriptions/{prescription_id}/warnings", json={"warnings": warnings})


# ---------------- billing tools
@tool("get_invoice", "Itemised invoice")
def get_invoice(invoice_id: str):
    return http.call("billing", "GET", f"/v1/invoices/{invoice_id}")


@tool("get_charges", "Charges for a patient")
def get_charges(patient_id: str):
    return http.call("billing", "GET", "/v1/charges", params={"patient_id": patient_id})


@tool("precheck_claim", "Pre-check an insurance claim against claim rules")
def precheck_claim(invoice_id: str, insurer: str | None, documents: list, diagnosis_codes: list):
    return http.call("billing", "POST", "/v1/claims/precheck", json={"invoice_id": invoice_id, "insurer": insurer,
                                                                     "documents": documents, "diagnosis_codes": diagnosis_codes})


@tool("get_insurance", "Insurance provider of a patient")
def get_insurance(patient_id: str):
    return http.call("patient", "GET", f"/v1/patients/{patient_id}/insurance")


# ---------------- operations tools
@tool("query_metrics", "Instant PromQL query against Prometheus (aggregates only)")
def query_metrics(promql: str):
    try:
        r = httpx.get(f"{PROM}/api/v1/query", params={"query": promql}, timeout=5)
        r.raise_for_status()
        return r.json()["data"]["result"]
    except Exception:
        return []


@tool("get_occupancy", "Bed occupancy by ward")
def get_occupancy():
    return http.call("bed-ward", "GET", "/v1/occupancy")


@tool("get_waiting_times", "Today's OPD status counts and average waits by department")
def get_waiting_times():
    return http.call("appointment", "GET", "/v1/stats/waiting")


@tool("get_stock_alerts", "Drugs at or below reorder level")
def get_stock_alerts():
    return http.call("pharmacy", "GET", "/v1/stock", params={"low_only": "true"})


@tool("get_lab_stats", "Pending lab orders and unacknowledged critical alerts")
def get_lab_stats():
    return http.call("lab", "GET", "/v1/lab/stats")


def mcp_app(agent: str):
    """Expose this agent's allowed tools as an MCP server (SSE). The caller's bearer token from the
    SSE connection is used for every tool call."""
    try:
        from mcp.server.fastmcp import FastMCP
    except Exception:
        return None
    server = FastMCP(f"smarthospital-{agent}-mcp")
    for name in sorted(guardrails.TOOL_ALLOW.get(agent, set())):
        spec = TOOLS[name]

        def make(n, f):
            def wrapper(**kwargs):
                return call_tool(agent, n, **kwargs)
            wrapper.__name__, wrapper.__doc__ = n, TOOLS[n]["description"]
            import inspect
            wrapper.__signature__ = inspect.signature(f)
            return wrapper
        server.add_tool(make(name, spec["fn"]), name=name, description=spec["description"])
    sse = server.sse_app()

    async def asgi(scope, receive, send):
        if scope["type"] == "http":
            hdrs = dict(scope.get("headers") or [])
            auth = hdrs.get(b"authorization", b"").decode()
            if not auth.lower().startswith("bearer "):
                from starlette.responses import JSONResponse
                await JSONResponse({"error": {"code": "AUTH_INVALID", "message": "bearer token required"}}, 401)(scope, receive, send)
                return
            context.auth_header.set(auth)
        await sse(scope, receive, send)
    return asgi
