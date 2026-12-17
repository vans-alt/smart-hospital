# Clinical Records (EMR) Service

Encounters with versioned notes, vitals, allergies, lab orders, prescriptions, summaries.

- **Owns (own database):** encounters, note versions, allergies, orders, prescriptions
- **Publishes:** LabOrdered, PrescriptionIssued, EncounterClosed
- **Consumes:** PatientCheckedIn, LabResultReady, MedicationDispensed, PatientAdmitted, PatientDischarged
- **Health:** `/health` (liveness), `/ready` (DB check) · **Metrics:** `/metrics` · **Follow-up:** `/v1/failed-work`
- **Via gateway:** `/api/emr/...` · **Spec:** [openapi.json](openapi.json)

## Endpoints (18)

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/failed-work` | Open follow-up items (dead letters, failed notifications, expired approvals) |
| POST | `/v1/failed-work/{fid}/redrive` | Re-drive a failed item and mark it resolved |
| GET | `/v1/encounters` | List Encounters |
| POST | `/v1/encounters` | Open Encounter |
| GET | `/v1/encounters/{eid}` | Get Encounter |
| PUT | `/v1/encounters/{eid}` | Record Notes |
| GET | `/v1/encounters/{eid}/history` | Note History |
| PUT | `/v1/encounters/{eid}/vitals` | Record Vitals |
| POST | `/v1/encounters/{eid}/orders` | Order Tests |
| POST | `/v1/prescriptions` | Prescribe |
| GET | `/v1/prescriptions/{rid}` | Get Prescription |
| POST | `/v1/encounters/{eid}/close` | Close Encounter |
| GET | `/v1/patients/{pid}/allergies` | Get Allergies |
| POST | `/v1/patients/{pid}/allergies` | Add Allergy |
| GET | `/v1/patients/{pid}/history` | History |
| POST | `/v1/triage-notes` | Create Triage Note |
| POST | `/v1/encounters/{eid}/summary-draft` | Save Summary Draft |
| POST | `/v1/encounters/{eid}/summary/approve` | Approve Summary |

## Run

`docker compose up -d --build` from the repo root; configuration is in `docker-compose.yml` and `k8s/render.py`.
Errors use the shared envelope; see `monitoring/error_catalogue.md`.
