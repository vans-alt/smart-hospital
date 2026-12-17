"""Export openapi.json for every service (through the gateway) and generate each service's README.md from it.
python tools/export_openapi.py --base http://<gateway>"""
import argparse, json, pathlib
import httpx

ROOT = pathlib.Path(__file__).resolve().parents[1]
SVC = {  # gateway upstream -> (folder, purpose, owns, publishes, consumes)
    "identity": ("services/identity", "Sign-in, roles and RS256 token issuing; public key for every verifier.", "users, signing keys, audit", "-", "-"),
    "patient": ("services/patient", "Patient registration with duplicate check and consent; demographics, contact, insurance.", "patients, audit", "PatientRegistered", "-"),
    "doctor-staff": ("services/doctor_staff", "Departments, doctors and 30-minute slot calendars.", "departments, doctors, slots", "-", "Appointment*"),
    "appointment": ("services/appointment", "Slot search, booking with double-booking protection, reschedule, cancel, check-in, waiting list.", "appointments, waiting list", "AppointmentBooked/Rescheduled/Cancelled, PatientCheckedIn", "-"),
    "emr": ("services/emr", "Encounters with versioned notes, vitals, allergies, lab orders, prescriptions, summaries.", "encounters, note versions, allergies, orders, prescriptions", "LabOrdered, PrescriptionIssued, EncounterClosed", "PatientCheckedIn, LabResultReady, MedicationDispensed, PatientAdmitted, PatientDischarged"),
    "lab": ("services/lab", "Test catalogue, worklist, results with reference/critical ranges, critical alerts and patient explanations.", "catalogue, orders, results, critical alerts", "LabResultReady, CriticalLabValueDetected", "LabOrdered"),
    "pharmacy": ("services/pharmacy", "Prescription queue with AI safety warnings, pharmacist review, dispensing and stock.", "drugs, stock, queue, warnings", "MedicationDispensed, StockBelowReorderLevel", "PrescriptionIssued"),
    "billing": ("services/billing", "Charges from events, invoices (PDF), payments, insurance claim pre-check and submission.", "charges, invoices, payments, claims", "InvoiceGenerated, PaymentReceived", "PatientRegistered, EncounterClosed, LabResultReady, MedicationDispensed, PatientAdmitted, PatientDischarged"),
    "bed-ward": ("services/bed_ward", "Wards, beds, admissions, transfers and discharges; occupancy.", "wards, beds, admissions", "PatientAdmitted, PatientDischarged", "-"),
    "notification": ("services/notification", "Templated SMS/e-mail (mock provider) with retries, reminders, and the Alertmanager webhook inbox.", "notifications, alerts, failed work", "-", "11 event types (see SUBSCRIBE_TO)"),
    "agents": ("agents", "Orchestrator (LangGraph) and 7 specialist agents; chat, approvals, chains, A2A, MCP.", "chat sessions, preferences, approvals", "-", "CriticalLabValueDetected, LabResultReady, PrescriptionIssued, EncounterClosed"),
}
ap = argparse.ArgumentParser(); ap.add_argument("--base", default="http://localhost:8088"); a = ap.parse_args()
tok = httpx.post(f"{a.base}/api/identity/v1/auth/login", json={"username": "admin1", "password": "Passw0rd!"}).json()["access_token"]
for up, (folder, purpose, owns, pub, sub) in SVC.items():
    r = httpx.get(f"{a.base}/api/{up}/openapi.json", headers={"authorization": "Bearer " + tok}, timeout=30)
    r.raise_for_status(); spec = r.json()
    d = ROOT / folder; (d / "openapi.json").write_text(json.dumps(spec, indent=1))
    rows = [f"| {m.upper()} | `{p}` | {op.get('summary', '')} |" for p, ops in spec["paths"].items() for m, op in ops.items()]
    readme = (f"# {spec['info']['title']}\n\n{purpose}\n\n"
              f"- **Owns (own database):** {owns}\n- **Publishes:** {pub}\n- **Consumes:** {sub}\n"
              f"- **Health:** `/health` (liveness), `/ready` (DB check) · **Metrics:** `/metrics` · **Follow-up:** `/v1/failed-work`\n"
              f"- **Via gateway:** `/api/{up}/...` · **Spec:** [openapi.json](openapi.json)\n\n"
              f"## Endpoints ({len(rows)})\n\n| Method | Path | Summary |\n|---|---|---|\n" + "\n".join(rows) +
              "\n\n## Run\n\n`docker compose up -d --build` from the repo root; configuration is in `docker-compose.yml` and `k8s/render.py`.\n"
              "Errors use the shared envelope; see `monitoring/error_catalogue.md`.\n")
    if folder != "agents":
        (d / "README.md").write_text(readme)
    else:
        (d / "API.md").write_text(readme)
    print(f"{up:13} {len(rows)} endpoints")
