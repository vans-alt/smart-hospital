# Appointment Service

Slot search, booking with double-booking protection, reschedule, cancel, check-in, waiting list.

- **Owns (own database):** appointments, waiting list
- **Publishes:** AppointmentBooked/Rescheduled/Cancelled, PatientCheckedIn
- **Consumes:** -
- **Health:** `/health` (liveness), `/ready` (DB check) · **Metrics:** `/metrics` · **Follow-up:** `/v1/failed-work`
- **Via gateway:** `/api/appointment/...` · **Spec:** [openapi.json](openapi.json)

## Endpoints (15)

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/failed-work` | Open follow-up items (dead letters, failed notifications, expired approvals) |
| POST | `/v1/failed-work/{fid}/redrive` | Re-drive a failed item and mark it resolved |
| GET | `/v1/appointments/search-slots` | Search Slots |
| POST | `/v1/appointments` | Book |
| GET | `/v1/appointments` | List Appointments |
| GET | `/v1/appointments/{aid}` | Get Appointment |
| PUT | `/v1/appointments/{aid}` | Reschedule |
| POST | `/v1/appointments/{aid}/cancel` | Cancel |
| POST | `/v1/appointments/{aid}/checkin` | Checkin |
| POST | `/v1/appointments/{aid}/start` | Start Consultation |
| POST | `/v1/appointments/{aid}/complete` | Complete |
| POST | `/v1/appointments/{aid}/noshow` | Noshow |
| POST | `/v1/waiting-list` | Join Waiting |
| GET | `/v1/waiting-list` | Waiting |
| GET | `/v1/stats/waiting` | Waiting Stats |

## Run

`docker compose up -d --build` from the repo root; configuration is in `docker-compose.yml` and `k8s/render.py`.
Errors use the shared envelope; see `monitoring/error_catalogue.md`.
