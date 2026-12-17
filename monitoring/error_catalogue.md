# Error catalogue
All errors use one envelope: `{"error": {"code", "message", "correlation_id"}}`. The `correlation_id` is also the `X-Correlation-ID` response header and appears in every log line.

| HTTP | code | Meaning / user action |
|---|---|---|
| 400/422 | VALIDATION_ERROR | Bad input; the message names the field |
| 401 | AUTH_INVALID | Missing, expired or forged token; sign in again |
| 403 | AUTH_FORBIDDEN | Role or patient scope not allowed (e.g. a patient reading another patient's record) |
| 404 | NOT_FOUND | Resource does not exist |
| 409 | DB_CONFLICT | Concurrent update or slot already taken; refresh and pick another |
| 409 | DUPLICATE_PATIENT | Same name + DOB + phone already registered |
| 409 | NO_BED | No free bed in the requested ward |
| 409 | STOCK_INSUFFICIENT | Not enough stock to dispense |
| 409 | NOTHING_TO_BILL | No unbilled charges for the patient |
| 413/429 | RATE_LIMITED | Gateway token bucket exhausted or body > 1 MB; retry after the `Retry-After` header |
| 422 | GUARDRAIL_BLOCKED | AI request blocked (prompt injection, another patient's data, tool not allowed) |
| 502 | NOTIFY_FAILED | Notification provider failed; retried with backoff, then kept as FailedWork |
| 503 | DEP_UNAVAILABLE | Downstream service or DB down, or circuit open; idempotent calls are retried automatically |
| 504 | DEP_TIMEOUT | Downstream call timed out |
| 500 | INTERNAL | Unexpected; search Loki by correlation_id |

Log-only codes (in the `error_code` field of structured logs, used for alert and log triage):

| code | Where | Meaning |
|---|---|---|
| EVENT_PUBLISH_FAILED | outbox relay | Broker unreachable; the row stays pending and is retried |
| EVENT_CONSUME_FAILED | consumer | Handler raised; message redelivered (up to 5 times) |
| EVENT_DEAD_LETTER | consumer | Poison or invalid message sent to `<sub>.dlq` |
| AGENT_ERROR | agents | Specialist failed; orchestrator escalates to a human |
| APPROVAL_EXPIRED | orchestrator | Draft not approved in time; nothing executed |
| LLM_RATE_LIMIT | agents | Azure OpenAI throttled; rule-based fallback used |
| CONFIG_ERROR | startup | Missing setting |
