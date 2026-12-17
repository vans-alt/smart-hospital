# Pharmacy and Inventory Service

Prescription queue with AI safety warnings, pharmacist review, dispensing and stock.

- **Owns (own database):** drugs, stock, queue, warnings
- **Publishes:** MedicationDispensed, StockBelowReorderLevel
- **Consumes:** PrescriptionIssued
- **Health:** `/health` (liveness), `/ready` (DB check) · **Metrics:** `/metrics` · **Follow-up:** `/v1/failed-work`
- **Via gateway:** `/api/pharmacy/...` · **Spec:** [openapi.json](openapi.json)

## Endpoints (10)

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/failed-work` | Open follow-up items (dead letters, failed notifications, expired approvals) |
| POST | `/v1/failed-work/{fid}/redrive` | Re-drive a failed item and mark it resolved |
| GET | `/v1/pharmacy/queue` | Queue |
| GET | `/v1/pharmacy/prescriptions/{rid}` | Get Rx |
| POST | `/v1/pharmacy/prescriptions/{rid}/warnings` | Save Warnings |
| POST | `/v1/pharmacy/prescriptions/{rid}/review` | Review |
| POST | `/v1/dispense` | Dispense |
| GET | `/v1/stock` | Stock |
| GET | `/v1/stock/{drug_id}` | Stock Item |
| POST | `/v1/stock/{drug_id}/restock` | Restock |

## Run

`docker compose up -d --build` from the repo root; configuration is in `docker-compose.yml` and `k8s/render.py`.
Errors use the shared envelope; see `monitoring/error_catalogue.md`.
