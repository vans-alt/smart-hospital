# Doctor and Staff Service

Departments, doctors and 30-minute slot calendars.

- **Owns (own database):** departments, doctors, slots
- **Publishes:** -
- **Consumes:** Appointment*
- **Health:** `/health` (liveness), `/ready` (DB check) · **Metrics:** `/metrics` · **Follow-up:** `/v1/failed-work`
- **Via gateway:** `/api/doctor-staff/...` · **Spec:** [openapi.json](openapi.json)

## Endpoints (9)

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/failed-work` | Open follow-up items (dead letters, failed notifications, expired approvals) |
| POST | `/v1/failed-work/{fid}/redrive` | Re-drive a failed item and mark it resolved |
| GET | `/v1/departments` | Departments |
| GET | `/v1/doctors` | Doctors |
| GET | `/v1/doctors/{doctor_id}/slots` | Doctor Slots |
| GET | `/v1/slots` | Slots |
| POST | `/v1/slots` | Create Slots |
| GET | `/v1/slots/{slot_id}` | Get Slot |
| PUT | `/v1/slots/{slot_id}` | Block Slot |

## Run

`docker compose up -d --build` from the repo root; configuration is in `docker-compose.yml` and `k8s/render.py`.
Errors use the shared envelope; see `monitoring/error_catalogue.md`.
