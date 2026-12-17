# Query pack (PromQL for Prometheus, LogQL for Loki, TraceQL for Tempo)

These are the section 7.10 reference queries translated from KQL. Paste them into Grafana → Explore.

| # | Purpose | Data source | Query |
|---|---|---|---|
| 1 | Failure rate per service | Prometheus | `sum by (service) (rate(http_server_requests_total{status=~"5.."}[15m])) / sum by (service) (rate(http_server_requests_total[15m]))` |
| 2 | p95 latency by operation (top 15) | Prometheus | `topk(15, histogram_quantile(0.95, sum by (le, service, route) (rate(http_server_request_duration_seconds_bucket[6h]))))` |
| 3 | Follow one business flow across services | Loki | `{namespace="smart-hospital"} \| json \| correlation_id="c-8841"` |
| 4 | Agent runs, blocks and approvals per hour | Prometheus | `sum by (agent) (increase(sh_agent_runs_total[1h]))`, `sum by (agent, rule) (increase(sh_agent_guardrail_blocks_total[1h]))`, `sum by (agent, outcome) (increase(sh_agent_approvals_total[1h]))` |
| 5 | Forbidden access attempts by role | Prometheus / Loki | `sum by (role, service) (increase(sh_auth_failures_total[24h]))` · `{namespace="smart-hospital"} \| json \| event="access.denied"` |
| 6 | Dead-letter messages | Prometheus | `max by (queue) (rabbitmq_detailed_queue_messages{queue=~".*\\.dlq"})` |

## Our own queries

| # | Purpose | Data source | Query |
|---|---|---|---|
| 7 | Slowest endpoints | Prometheus | `topk(10, histogram_quantile(0.99, sum by (le, service, route) (rate(http_server_request_duration_seconds_bucket[1h]))))` |
| 8 | Discharge saga progress (admitted → discharged → invoiced) | Prometheus | `sum(increase(sh_admissions_total{action="discharge"}[24h]))` vs `sum(increase(sh_invoices_generated_total{type="ipd"}[24h]))` |
| 9 | Approvals waiting, and the oldest wait | Prometheus | `sum by (agent) (sh_agent_approvals_pending)`, `histogram_quantile(0.9, sum by (le, agent) (rate(sh_agent_approval_wait_seconds_bucket[6h])))` |
| 10 | What failed in the last hour, where and why | Loki | `sum by (service, error_code) (count_over_time({namespace="smart-hospital"} \| json \| level="ERROR" [1h]))` |
| 11 | Event end-to-end latency per type | Prometheus | `histogram_quantile(0.95, sum by (le, event_type) (rate(sh_events_latency_seconds_bucket[15m])))` |
| 12 | Outbox health | Prometheus | `max by (service) (sh_outbox_oldest_pending_seconds)` |
| 13 | Critical-lab acknowledgement SLI | Prometheus | `slo:critical_lab_ack:ratio_rate1d` |
| 14 | LLM tokens and cost per agent | Prometheus | `sum by (agent) (increase(sh_llm_tokens_total[24h]))`, `sum by (agent) (increase(sh_llm_cost_usd_total[24h]))` |
| 15 | Slow DB statements | Prometheus | `topk(10, histogram_quantile(0.95, sum by (le, service, statement) (rate(sh_db_query_duration_seconds_bucket[30m]))))` |
| 16 | Traces slower than 1 s through the gateway | Tempo | `{ resource.service.name = "api-gateway" && duration > 1s }` |
| 17 | Traces that touched the orchestrator and failed | Tempo | `{ resource.service.name = "orchestrator-agent" && status = error }` |
| 18 | After-hours record access by role | Prometheus | `sum by (role) (increase(sh_audit_events_total{after_hours="true"}[24h]))` |
