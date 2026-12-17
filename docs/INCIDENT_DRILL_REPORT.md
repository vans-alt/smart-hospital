# Incident drill report

These are the five fault-injection drills from spec section 7.11, run on the deployed AKS platform on 2026-12-17 by `tests/drills/run_drills.py`.
Detection time runs from fault injection to the Prometheus alert reaching `firing`. Notifications go through Alertmanager to the webhook in the notification service (visible on Admin → Platform).

| # | Fault | Injected | Alert(s) fired | Time to detect | Recovery started | Alert cleared after fix completed |
|---|---|---|---|---|---|---|
| 1 | Stop the Lab service | 17:17:59 | DeploymentUnavailable | 62 s | 17:21:10 | 1 s |
| 2 | Make the Appointment database slow | 17:22:23 | HighLatencyP95, DatabaseSlow | 334 s | 17:29:46 | 0 s |
| 3 | Wrong Azure OpenAI deployment name for the Concierge | 17:49:32 | LLMErrors | 30 s | 17:52:04 | n/a |
| 4 | 20+ requests with expired or forged tokens | 17:00:25 | AuthFailureSpike | 22 s | - | n/a |
| 5 | Publish a malformed event | 17:58:08 | EventsDeadLettered | 11 s | 18:00:32 | clears when the 10 min window passes |

## Drill 1: Stop the Lab service

- **Expected signal (spec):** Lab order events accumulate; deployment-unavailable and queue-backlog alerts; lab calls fail
- **Injected:** lab deployment scaled to 0; 14 lab orders placed
- **Observed:** Lab Service down: no available replicas. Gateway returns 503 DEP_UNAVAILABLE for lab reads. LabOrdered events wait in the `lab` quorum queue.
- **Alert:** DeploymentUnavailable after 62 s
- **Recovery:** Scaled lab back to 1; the queue drained and every order placed during the outage reached the lab.
- **orders received after restart:** `14/14`
- **gateway status while down:** `503`
- **Screenshots:** [d1_1_sh-events.png](../evidence/drills/d1_1_sh-events.png), [d1_alerts_firing.png](../evidence/drills/d1_alerts_firing.png), [d1_traceql.png](../evidence/drills/d1_traceql.png)

## Drill 2: Make the Appointment database slow

- **Expected signal (spec):** Booking/search p95 alert; database pressure alert; slow db spans in traces
- **Injected:** ACCESS EXCLUSIVE lock held on appointment.appointments 9 s of every 10 s, with 12-user load
- **Observed:** Lock contention on `appointment.appointments`: DB statement p95 and service p95 rose above thresholds; traces show long SELECT spans.
- **Alert:** HighLatencyP95, DatabaseSlow after 334 s
- **Recovery:** Released the lock (stopped the locking session); latency and alerts returned to normal.
- **load during fault:** `requests ok=7432 err=0 p50=0.079s p95=8.832s`
- **Screenshots:** [d2_1_sh-platform.png](../evidence/drills/d2_1_sh-platform.png), [d2_traceql.png](../evidence/drills/d2_traceql.png)

## Drill 3: Wrong Azure OpenAI deployment name for the Concierge

- **Expected signal (spec):** LLM errors; agent falls back; friendly message
- **Injected:** CHAT_DEPLOYMENT=gpt-wrong-name on agent-concierge (new revision)
- **Observed:** Azure OpenAI 404 DeploymentNotFound on every call. The concierge kept answering from the knowledge base (rule-based fallback); one request during the rollout got the friendly 'temporarily unavailable' message.
- **Alert:** LLMErrors after 30 s
- **Recovery:** Restored CHAT_DEPLOYMENT=chat with a new revision (kubectl set env), and verified LLM answers again.
- **after fix:** `Visiting hours for general wards are 10:00-12:00 and 16:00-19:00 daily. For the ICU, one visitor at a time is allowed fr`
- **Screenshots:** [d3_1_sh-ai.png](../evidence/drills/d3_1_sh-ai.png), [d3_alerts_firing.png](../evidence/drills/d3_alerts_firing.png), [d3_logs.png](../evidence/drills/d3_logs.png)

## Drill 4: 20+ requests with expired or forged tokens

- **Expected signal (spec):** Auth-failure metrics, suspicious-access alert, audit entries
- **Injected:** 60 requests with forged signature, expired, role-escalated, alg=none and garbage tokens
- **Observed:** Burst of 401s from forged signatures, expired tokens, role escalation, alg=none and garbage tokens; no data returned.
- **Alert:** AuthFailureSpike after 22 s
- **Recovery:** No action needed for the platform (all rejected). Runbook: identify the source in the logs, block it at the gateway or rate limiter, and confirm no data was returned.
- **result:** `{'forged_signature': [401], 'expired': [401], 'role_escalation': [401], 'alg_none': [401], 'garbage': [401]}
PASS: all rejected, no data returned`
- **Screenshots:** [d4_1_sh-security.png](../evidence/drills/d4_1_sh-security.png), [d4_alerts_firing.png](../evidence/drills/d4_alerts_firing.png), [d4_logs.png](../evidence/drills/d4_logs.png)

## Drill 5: Publish a malformed event

- **Expected signal (spec):** Consumer rejects, message moves to dead-letter, alert fires
- **Injected:** 6 poison messages (invalid JSON, missing fields, null ids) published to hospital-events
- **Observed:** Consumers validated the envelope and dead-lettered invalid messages to `<subscriber>.dlq`; FailedWork rows created; EventsDeadLettered fired.
- **Alert:** EventsDeadLettered after 11 s
- **Recovery:** Inspected the DLQ: all messages invalid (nothing valid to replay), so they were purged. Consumer validation was kept. Valid messages can be re-driven via POST /v1/failed-work/{id}/redrive.
- **queues at detection:** `['doctor-staff.dlq\t0', 'billing.dlq\t2', 'emr.dlq\t2', 'lab.dlq\t4', 'orchestrator.dlq\t2', 'notification.dlq\t2', 'pharmacy.dlq\t0']`
- **Screenshots:** [d5_1_sh-events.png](../evidence/drills/d5_1_sh-events.png), [d5_alerts_firing.png](../evidence/drills/d5_alerts_firing.png), [d5_logs.png](../evidence/drills/d5_logs.png)

## Post-incident review: Drill 1, Lab Service outage

**Summary.** The Lab Service had no running replicas, so lab orders could not be worked and doctors could not read lab orders.

**Timeline (local time).**

| Time | Event |
|---|---|
| 17:17:59 | Fault starts: lab scaled to 0; doctors keep ordering tests (14 orders) |
| 17:19:23 | `DeploymentUnavailable` fires (62 s); on-call opens the runbook's *service-down* section |
| 17:21:10 | Diagnosis: `kubectl get deploy lab` shows 0/0; Events dashboard shows the `lab` queue growing |
| 17:21:10 | Fix: lab scaled to 1; the consumer drains the queue |
| +20 s | Verification: all 14 orders present in the lab worklist (no lost events), alerts resolve |

**Impact.**
- For the length of the outage, lab orders were not visible to lab technicians and gateway reads of lab data returned 503.
- No data was lost: the outbox and quorum queue held every `LabOrdered` event.

**Root cause.** The lab deployment was scaled to zero (simulated human error or a failed rollout). Nothing prevented zero replicas.

**What went well.**
- At-least-once delivery and idempotent consumers meant no lost or duplicated orders.
- The alert fired in about a minute.
- The runbook steps were enough to fix it.

**What didn't.**
- The original `ServiceDown` rule (`up == 0`) cannot see a deployment with zero pods. It was replaced by `DeploymentUnavailable` (kube-state-metrics) during this drill.
- A queue-backlog alert was added at the same time.

**Follow-ups.**
1. Add a PodDisruptionBudget and HPA `minReplicas: 2` for lab (it is patient-safety critical).
2. Add an admission policy that rejects `replicas: 0` in `smart-hospital` outside change windows.
3. Show a 'lab system delayed' banner in the doctor portal when lab reads return `DEP_UNAVAILABLE`.

## Findings across all drills

- **Lazy counters hid alerts.** Error counters created lazily (`sh_llm_errors_total{code="404"}`, `sh_events_dead_lettered_total`) start at their first value, so `increase()` read 0 and drills 3 and 5 initially did not alert. The label sets are now pre-created at start-up (image v7), and both drills alert.
- **Drill 5's first attempt went to the wrong broker.** It published to the local docker-compose RabbitMQ because both used port 5672. The drill now port-forwards to 5673.
- **False alerts from the managed control plane.** AKS doesn't expose the scheduler, controller manager or kube-proxy, so their default alerts fire falsely. They are disabled in `monitoring/values-kps.yaml`.
