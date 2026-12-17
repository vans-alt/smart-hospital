# Identity and Access Service

Sign-in, roles and RS256 token issuing; public key for every verifier.

- **Owns (own database):** users, signing keys, audit
- **Publishes:** -
- **Consumes:** -
- **Health:** `/health` (liveness), `/ready` (DB check) · **Metrics:** `/metrics` · **Follow-up:** `/v1/failed-work`
- **Via gateway:** `/api/identity/...` · **Spec:** [openapi.json](openapi.json)

## Endpoints (10)

| Method | Path | Summary |
|---|---|---|
| GET | `/v1/failed-work` | Open follow-up items (dead letters, failed notifications, expired approvals) |
| POST | `/v1/failed-work/{fid}/redrive` | Re-drive a failed item and mark it resolved |
| POST | `/v1/auth/login` | Login |
| GET | `/v1/auth/public-key` | Public Key |
| GET | `/v1/auth/me` | Me |
| GET | `/v1/roles` | Roles |
| GET | `/v1/auth/demo-users` | Demo Users |
| GET | `/v1/users` | List Users |
| POST | `/v1/users` | Create User |
| POST | `/v1/users/{uid}/disable` | Disable User |

## Run

`docker compose up -d --build` from the repo root; configuration is in `docker-compose.yml` and `k8s/render.py`.
Errors use the shared envelope; see `monitoring/error_catalogue.md`.
