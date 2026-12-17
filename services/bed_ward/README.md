# Bed and Ward Service

Wards, beds, admissions, transfers and discharges; occupancy.

- **Owns (own database):** wards, beds, admissions
- **Publishes:** PatientAdmitted, PatientDischarged
- **Consumes:** -
- **Health:** `/health` (liveness), `/ready` (DB check) · **Metrics:** `/metrics` · **Follow-up:** `/v1/failed-work`
- **Via gateway:** `/api/bed-ward/...` · **Spec:** [openapi.json](openapi.json)

## Endpoints (10)

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/failed-work` | Open follow-up items (dead letters, failed notifications, expired approvals) |
| POST | `/v1/failed-work/{fid}/redrive` | Re-drive a failed item and mark it resolved |
| GET | `/v1/wards` | Wards |
| GET | `/v1/beds` | Beds |
| PUT | `/v1/beds/{bed_id}` | Update Bed |
| GET | `/v1/occupancy` | Get Occupancy |
| POST | `/v1/admissions` | Admit |
| GET | `/v1/admissions` | List Admissions |
| PUT | `/v1/admissions/{aid}/transfer` | Transfer |
| POST | `/v1/admissions/{aid}/discharge` | Discharge |

## Run

`docker compose up -d --build` from the repo root; configuration is in `docker-compose.yml` and `k8s/render.py`.
Errors use the shared envelope; see `monitoring/error_catalogue.md`.
