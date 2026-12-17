"""Agent service entry point. AGENT_NAME selects what this container runs:
orchestrator | concierge | triage | clinical_docs | lab_results | pharmacy_safety | billing_insurance |
operations | all (orchestrator + every specialist in one process, for local development)."""
import os

from fastapi import APIRouter

from shcommon.app import background, create_app

from . import rag
from .base import a2a_router
from .specialists.billing_insurance import BillingInsurance
from .specialists.clinical_docs import ClinicalDocs
from .specialists.concierge import Concierge
from .specialists.lab_results import LabResults
from .specialists.operations import Operations
from .specialists.pharmacy_safety import PharmacySafety
from .specialists.triage import Triage
from .tools import mcp_app

SPECIALISTS = {a.name: a for a in (Concierge(), Triage(), ClinicalDocs(), LabResults(), PharmacySafety(), BillingInsurance(), Operations())}
NAME = os.environ.get("AGENT_NAME", "orchestrator")


def _specialist_router(agent, prefix: str = "") -> APIRouter:
    r = APIRouter(prefix=prefix)
    r.include_router(a2a_router(agent))
    return r


if NAME in SPECIALISTS:
    app = create_app(f"{NAME} agent", [_specialist_router(SPECIALISTS[NAME])], use_db=False, on_startup=[rag.load])
    if (m := mcp_app(NAME)) is not None:
        app.mount("/mcp", m)
else:
    from .orchestrator import HANDLERS, housekeeping, router as orch_router
    routers = [orch_router]
    if NAME == "all":
        routers += [_specialist_router(a, f"/agents/{n}") for n, a in SPECIALISTS.items()]
    app = create_app("Orchestrator agent", routers, handlers=HANDLERS, produce_events=False,
                     on_startup=[rag.load, lambda: background(housekeeping, 30, "approvals-housekeeping")])
