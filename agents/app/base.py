"""Base agent: telemetry (agent.run span + sh_agent_* metrics), output guardrails, audit logging and
the A2A endpoints (agent card + JSON-RPC message/send) every agent service exposes."""
import os
import time
import uuid

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from shcommon import context
from shcommon.auth import current_user
from shcommon.errors import AppError
from shcommon.logging import log
from shcommon.metrics import agent_duration, agent_runs
from shcommon.telemetry import tracer

from . import guardrails

AI_LABEL = "AI-generated - review before acting"


class Agent:
    name = "agent"
    description = ""
    autonomy = "L1"
    skills: list[dict] = []

    def handle(self, task: dict, token: str, user) -> dict:  # pragma: no cover - overridden
        raise NotImplementedError

    def run(self, task: dict, token: str, user) -> dict:
        start = time.perf_counter()
        status = "ok"
        with tracer.start_as_current_span("agent.run", attributes={"agent": self.name, "intent": task.get("intent", "")}) as span:
            try:
                out = self.handle(task, token, user)
                text = out.get("reply", "") + " " + out.get("draft", "")
                if self.name not in ("billing_insurance", "operations", "concierge") and guardrails.diagnostic_language(text, self.name):
                    status = "blocked"
                    out = {"reply": "I can't provide a diagnosis or treatment advice. A clinician will review this case.",
                           "blocked": "diagnosis_language"}
                out.setdefault("label", AI_LABEL)
                out["agent"] = self.name
                out["autonomy"] = self.autonomy
                if out.get("blocked"):
                    status = "blocked"
                return out
            except AppError as exc:
                status = "blocked" if exc.code == "GUARDRAIL_BLOCKED" else "failed"
                log("agent.failed", 30, agent=self.name, error_code=exc.code)
                return {"agent": self.name, "reply": f"Sorry, I couldn't complete that ({exc.message}).", "error": exc.code}
            except Exception as exc:
                status = "failed"
                log("agent.failed", 40, agent=self.name, error_code="AGENT_ERROR", exception=type(exc).__name__)
                return {"agent": self.name, "reply": "Sorry, something went wrong. Please try again or contact the help desk.",
                        "error": "AGENT_ERROR"}
            finally:
                dur = time.perf_counter() - start
                span.set_attribute("status", status)
                agent_runs.labels(agent=self.name, status=status).inc()
                agent_duration.labels(agent=self.name).observe(dur)
                log("agent.run", agent=self.name, status=status, duration_ms=round(dur * 1000, 1))

    def card(self, base_url: str) -> dict:
        return {"name": self.name, "description": self.description, "url": base_url + "/a2a", "version": "1.0.0",
                "protocolVersion": "0.2.5", "capabilities": {"streaming": False, "pushNotifications": False},
                "defaultInputModes": ["application/json"], "defaultOutputModes": ["application/json"],
                "securitySchemes": {"bearer": {"type": "http", "scheme": "bearer"}},
                "skills": self.skills or [{"id": self.name, "name": self.name, "description": self.description}],
                "x-autonomy": self.autonomy}


def a2a_router(agent: Agent) -> APIRouter:
    r = APIRouter()
    base = os.environ.get("PUBLIC_BASE_URL", f"http://{agent.name.replace('_', '-')}:8000")

    @r.get("/.well-known/agent.json")
    @r.get("/.well-known/agent-card.json")
    def agent_card():
        return agent.card(base)

    @r.post("/a2a")
    async def a2a(request: Request):
        body = await request.json()
        rid = body.get("id")
        try:
            user = current_user(request)
        except AppError as exc:
            return JSONResponse({"jsonrpc": "2.0", "id": rid, "error": {"code": -32001, "message": exc.message}}, status_code=401)
        if body.get("method") not in ("message/send", "tasks/send"):
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "method not found"}}
        parts = (body.get("params", {}).get("message", {}) or {}).get("parts", [])
        task = next((p.get("data") for p in parts if p.get("kind", p.get("type")) == "data"), None) or \
            {"text": " ".join(p.get("text", "") for p in parts if p.get("kind", p.get("type")) == "text")}
        token = request.headers.get("authorization", "")
        import anyio
        result = await anyio.to_thread.run_sync(lambda: _run_in_ctx(agent, task, token, user))
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "kind": "task", "id": uuid.uuid4().hex, "contextId": task.get("session_id") or uuid.uuid4().hex,
            "status": {"state": "completed" if not result.get("error") else "failed"},
            "artifacts": [{"artifactId": uuid.uuid4().hex, "parts": [{"kind": "data", "data": result}]}]}}

    @r.post("/v1/run")
    async def run_direct(request: Request):
        """Direct (non-A2A) invocation used by tests and the evaluation harness."""
        user = current_user(request)
        task = await request.json()
        import anyio
        return await anyio.to_thread.run_sync(lambda: _run_in_ctx(agent, task, request.headers.get("authorization", ""), user))
    return r


def _run_in_ctx(agent: Agent, task: dict, token: str, user) -> dict:
    context.auth_header.set(token)
    context.user_role.set(user.role)
    return agent.run(task, token, user)
