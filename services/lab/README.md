# Lab Service

Test catalogue, worklist, results with reference/critical ranges, critical alerts and patient explanations.

- **Owns (own database):** catalogue, orders, results, critical alerts
- **Publishes:** LabResultReady, CriticalLabValueDetected
- **Consumes:** LabOrdered
- **Health:** `/health` (liveness), `/ready` (DB check) · **Metrics:** `/metrics` · **Follow-up:** `/v1/failed-work`
- **Via gateway:** `/api/lab/...` · **Spec:** [openapi.json](openapi.json)

## Endpoints (14)

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/failed-work` | Open follow-up items (dead letters, failed notifications, expired approvals) |
| POST | `/v1/failed-work/{fid}/redrive` | Re-drive a failed item and mark it resolved |
| GET | `/v1/lab/reference-ranges` | Reference Ranges |
| GET | `/v1/lab/orders` | List Orders |
| GET | `/v1/lab/orders/{oid}` | Get Order |
| POST | `/v1/lab/orders/{oid}/collect` | Collect |
| POST | `/v1/lab/orders/{oid}/results` | Enter Results |
| GET | `/v1/lab/critical-alerts` | Critical Alerts |
| POST | `/v1/lab/critical-alerts/{aid}/sent` | Mark Sent |
| POST | `/v1/lab/critical-alerts/{aid}/ack` | Acknowledge |
| POST | `/v1/lab/orders/{oid}/explanation` | Save Explanation Draft |
| POST | `/v1/lab/orders/{oid}/explanation/release` | Release Explanation |
| GET | `/v1/lab/patients/{pid}/results` | Patient Results |
| GET | `/v1/lab/stats` | Stats |

## Run

`docker compose up -d --build` from the repo root; configuration is in `docker-compose.yml` and `k8s/render.py`.
Errors use the shared envelope; see `monitoring/error_catalogue.md`.
