# Patient Service

Patient registration with duplicate check and consent; demographics, contact, insurance.

- **Owns (own database):** patients, audit
- **Publishes:** PatientRegistered
- **Consumes:** -
- **Health:** `/health` (liveness), `/ready` (DB check) · **Metrics:** `/metrics` · **Follow-up:** `/v1/failed-work`
- **Via gateway:** `/api/patient/...` · **Spec:** [openapi.json](openapi.json)

## Endpoints (8)

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/failed-work` | Open follow-up items (dead letters, failed notifications, expired approvals) |
| POST | `/v1/failed-work/{fid}/redrive` | Re-drive a failed item and mark it resolved |
| POST | `/v1/patients` | Register |
| GET | `/v1/patients` | Search |
| GET | `/v1/patients/{pid}` | Get Patient |
| PUT | `/v1/patients/{pid}` | Update Patient |
| GET | `/v1/patients/{pid}/contact` | Contact |
| GET | `/v1/patients/{pid}/insurance` | Insurance |

## Run

`docker compose up -d --build` from the repo root; configuration is in `docker-compose.yml` and `k8s/render.py`.
Errors use the shared envelope; see `monitoring/error_catalogue.md`.
