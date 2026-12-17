# Billing and Insurance Service

Charges from events, invoices (PDF), payments, insurance claim pre-check and submission.

- **Owns (own database):** charges, invoices, payments, claims
- **Publishes:** InvoiceGenerated, PaymentReceived
- **Consumes:** PatientRegistered, EncounterClosed, LabResultReady, MedicationDispensed, PatientAdmitted, PatientDischarged
- **Health:** `/health` (liveness), `/ready` (DB check) · **Metrics:** `/metrics` · **Follow-up:** `/v1/failed-work`
- **Via gateway:** `/api/billing/...` · **Spec:** [openapi.json](openapi.json)

## Endpoints (11)

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/failed-work` | Open follow-up items (dead letters, failed notifications, expired approvals) |
| POST | `/v1/failed-work/{fid}/redrive` | Re-drive a failed item and mark it resolved |
| GET | `/v1/charges` | List Charges |
| POST | `/v1/invoices` | Generate Invoice |
| GET | `/v1/invoices` | List Invoices |
| GET | `/v1/invoices/{iid}` | Get Invoice |
| GET | `/v1/invoices/{iid}/pdf` | Invoice Pdf |
| POST | `/v1/payments` | Record Payment |
| POST | `/v1/claims/precheck` | Claim Precheck |
| POST | `/v1/claims/submit` | Submit Claim |
| GET | `/v1/tariff` | Tariff |

## Run

`docker compose up -d --build` from the repo root; configuration is in `docker-compose.yml` and `k8s/render.py`.
Errors use the shared envelope; see `monitoring/error_catalogue.md`.
