# Notification Service

Templated SMS/e-mail (mock provider) with retries, reminders, and the Alertmanager webhook inbox.

- **Owns (own database):** notifications, alerts, failed work
- **Publishes:** -
- **Consumes:** 11 event types (see SUBSCRIBE_TO)
- **Health:** `/health` (liveness), `/ready` (DB check) · **Metrics:** `/metrics` · **Follow-up:** `/v1/failed-work`
- **Via gateway:** `/api/notification/...` · **Spec:** [openapi.json](openapi.json)

## Endpoints (8)

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/failed-work` | Open follow-up items (dead letters, failed notifications, expired approvals) |
| POST | `/v1/failed-work/{fid}/redrive` | Re-drive a failed item and mark it resolved |
| POST | `/v1/notifications` | Create |
| GET | `/v1/notifications` | List N |
| GET | `/v1/notifications/{nid}` | Get N |
| GET | `/v1/templates` | Templates |
| POST | `/v1/alerts/webhook` | Alert Webhook |
| GET | `/v1/alerts` | List Alerts |

## Run

`docker compose up -d --build` from the repo root; configuration is in `docker-compose.yml` and `k8s/render.py`.
Errors use the shared envelope; see `monitoring/error_catalogue.md`.
