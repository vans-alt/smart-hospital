# Smart Hospital Platform: Runbook

Each alert in `monitoring/render.py` links to a section here. Start with **Grafana → 1. Platform health**. Use the `trace_id` field in a Loki log line to open the matching Tempo trace.

Common commands (namespace `smart-hospital`):
```
kubectl -n smart-hospital get pods
kubectl -n smart-hospital logs deploy/<svc> --tail 100
kubectl -n smart-hospital rollout restart deploy/<svc>
kubectl -n smart-hospital rollout undo deploy/<svc>
```

## service-down
- **Check:** `kubectl get pods`, then `describe pod` for OOMKilled, ImagePullBackOff or failing readiness.
- `/ready` fails when the database or RabbitMQ is unreachable. Check the `postgres` and `rabbitmq` pods, or the Azure PostgreSQL firewall.
- **Fix:**
  - Restart the deployment.
  - Bad release → `rollout undo`.
  - DB down → requests return 503 `DEPENDENCY_UNAVAILABLE`. The outbox keeps every event, so nothing is lost.

## high-error-rate
- Filter Loki with `{namespace="smart-hospital"} | json | level="ERROR"` and group by `error_code`.
- 409 `DB_CONFLICT` spikes during peak booking are expected (slot races).
- Investigate 5xx only. Check the dependency panel and the circuit-breaker panel.

## high-latency
- **Check:**
  - The DB query p95 panel and the `sh_db_pool_connections_in_use` panel.
  - Whether HPA has scaled: `kubectl get hpa`.
- **Fix:**
  - Scale manually with `kubectl scale deploy/<svc> --replicas=3`.
  - LLM-bound latency (AI dashboard) → agents degrade to rule-based answers automatically.

## critical-lab-unacked
**PATIENT-SAFETY alert. Act immediately.**
1. Open the Lab dashboard and find the alert ID in the lab service logs (`event=critical_alert_raised`).
2. Phone the ordering doctor or the duty doctor. Escalate to the nurse station.
3. Confirm the notification was sent: `GET /api/notification/v1/notifications` → template `critical_lab`.
4. If notification failed, check `sh_notifications_total{status="failed"}` and the open `FailedWork` items.

## dead-letter
- Messages exceed 5 deliveries or fail schema validation → `<subscriber>.dlq`.
- **Inspect:**
  ```
  kubectl port-forward svc/rabbitmq 15672
  ```
  Then open the UI → Queues → `*.dlq` → Get messages.
- **Fix:** fix the producer or consumer, then replay:
  ```
  python tests/drills/poison_event.py --replay <subscriber>
  ```
- Consumers are idempotent (`ProcessedEvent` table), so replays are safe.

## outbox-backlog
- The relay can't publish: RabbitMQ is down or its credentials are wrong.
- Check the RabbitMQ pod and the service log `outbox_publish_failed`.
- Rows publish automatically once the broker returns.

## circuit-open
- A downstream service is failing; callers fail fast for 30 s, then probe again.
- Fix the target service; see high-error-rate.

## opd-wait
- Check the "Waiting by department" panel. Ask the operations agent: Admin → Operations → Generate brief.
- Open extra doctor slots or redistribute patients.

## bed-occupancy
- Ward occupancy is above 90%. Review pending discharges (Beds page) and notify the bed manager.

## stock-low
- Pharmacist restocks from the Stock page. Notifications go to the pharmacy role automatically.

## notification-failures
- The provider is failing. Items retry with backoff; check `FailedWork`.
- `MOCK_FAILURE_RATE` controls the simulated failure rate.

## llm-errors
- Azure OpenAI quota or outage. Agents fall back to rule-based answers; the AI dashboard shows `fallback` runs.
- Check the AOAI resource quota in the portal.

## llm-cost
- Daily spend is above budget. Tune `DAILY_TOKEN_BUDGET`. Above the budget the LLM is skipped automatically.

## approval-backlog
- Drafts are waiting for clinicians or billing. Remind the responsible role. Approvals expire after `APPROVAL_TIMEOUT_MIN`.

## guardrail-spike
- Possible prompt-injection or abuse. Check Loki: `event="guardrail_block"`, grouped by `rule` and by role.
- Rate limit at the gateway if it comes from one user.

## auth-failures
- Brute force or an expired key. Check `sh_logins_total{outcome="failure"}` by role.
- Identity keys are stored in the identity DB; rotating them invalidates all tokens.

## after-hours-access
- Review audit rows. Every patient-record view is written to `audit_log` with role, pseudonymous patient ref and timestamp.

## slo-burn
- Gateway availability is burning error budget 14× faster than allowed.
- Freeze deploys. Find the failing service on the Platform dashboard and roll back the latest release.

## pod-restarts
- `kubectl describe pod` → last state. OOMKilled → raise the memory limit in `k8s/render.py`.

---

## Incident drill (rehearsed)
1. `python tests/drills/poison_event.py --count 6` (with a port-forward to RabbitMQ).
2. Within about 1 min, `EventsDeadLettered` fires → Alertmanager → `notification` webhook → visible on Admin → Platform.
3. The Events dashboard shows dead-lettered events and DLQ depth rising.
4. Triage via Loki: `event="event_dead_lettered"`, with reason `schema_invalid`.
5. Recover: purge or replay the DLQ, then confirm the alert resolves (a resolved notification arrives).
6. Record the timeline in the post-incident template below.

**Second drill:** `kubectl -n smart-hospital scale deploy/lab --replicas=0`.
- `ServiceDown` fires, the doctor UI shows a dependency error, and lab events queue in RabbitMQ (no loss).
- Scale back to 1 and watch the backlog drain.

**Post-incident template:** detection time · impact (patients/role) · timeline · root cause · fix · follow-ups.
