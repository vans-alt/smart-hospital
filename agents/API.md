# Orchestrator agent

Orchestrator (LangGraph) and 7 specialist agents; chat, approvals, chains, A2A, MCP.

- **Owns (own database):** chat sessions, preferences, approvals
- **Publishes:** -
- **Consumes:** CriticalLabValueDetected, LabResultReady, PrescriptionIssued, EncounterClosed
- **Health:** `/health` (liveness), `/ready` (DB check) · **Metrics:** `/metrics` · **Follow-up:** `/v1/failed-work`
- **Via gateway:** `/api/agents/...` · **Spec:** [openapi.json](openapi.json)

## Endpoints (11)

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/failed-work` | Open follow-up items (dead letters, failed notifications, expired approvals) |
| POST | `/v1/failed-work/{fid}/redrive` | Re-drive a failed item and mark it resolved |
| POST | `/v1/chat` | Chat |
| POST | `/v1/agents/{agent}/run` | Run Agent |
| GET | `/v1/agents` | List Agents |
| GET | `/v1/approvals` | List Approvals |
| POST | `/v1/approvals/{aid}/decide` | Decide |
| GET | `/v1/preferences` | Get Pref |
| PUT | `/v1/preferences` | Put Pref |
| POST | `/v1/chains/discharge` | Discharge Chain |
| POST | `/v1/chains/operations-brief` | Ops Brief |

## Run

`docker compose up -d --build` from the repo root; configuration is in `docker-compose.yml` and `k8s/render.py`.
Errors use the shared envelope; see `monitoring/error_catalogue.md`.
