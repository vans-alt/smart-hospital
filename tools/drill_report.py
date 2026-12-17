"""Write docs/INCIDENT_DRILL_REPORT.md from evidence/drills/drill_report_data.json and the drill screenshots."""
import json, pathlib
ROOT = pathlib.Path(__file__).resolve().parents[1]
D = json.loads((ROOT / "evidence/drills/drill_report_data.json").read_text())
shots = sorted(p.name for p in (ROOT / "evidence/drills").glob("*.png"))
META = {
    "1": ("Stop the Lab service", "Lab order events accumulate; deployment-unavailable and queue-backlog alerts; lab calls fail",
          "Lab Service down: no available replicas. Gateway returns 503 DEP_UNAVAILABLE for lab reads. LabOrdered events wait in the `lab` quorum queue.",
          "Scaled lab back to 1; the queue drained and every order placed during the outage reached the lab."),
    "2": ("Make the Appointment database slow", "Booking/search p95 alert; database pressure alert; slow db spans in traces",
          "Lock contention on `appointment.appointments`: DB statement p95 and service p95 rose above thresholds; traces show long SELECT spans.",
          "Released the lock (stopped the locking session); latency and alerts returned to normal."),
    "3": ("Wrong Azure OpenAI deployment name for the Concierge", "LLM errors; agent falls back; friendly message",
          "Azure OpenAI 404 DeploymentNotFound on every call. The concierge kept answering from the knowledge base (rule-based fallback); one request during the rollout got the friendly 'temporarily unavailable' message.",
          "Restored CHAT_DEPLOYMENT=chat with a new revision (kubectl set env), and verified LLM answers again."),
    "4": ("20+ requests with expired or forged tokens", "Auth-failure metrics, suspicious-access alert, audit entries",
          "Burst of 401s from forged signatures, expired tokens, role escalation, alg=none and garbage tokens; no data returned.",
          "No action needed for the platform (all rejected). Runbook: identify the source in the logs, block it at the gateway or rate limiter, and confirm no data was returned."),
    "5": ("Publish a malformed event", "Consumer rejects, message moves to dead-letter, alert fires",
          "Consumers validated the envelope and dead-lettered invalid messages to `<subscriber>.dlq`; FailedWork rows created; EventsDeadLettered fired.",
          "Inspected the DLQ: all messages invalid (nothing valid to replay), so they were purged. Consumer validation was kept. Valid messages can be re-driven via POST /v1/failed-work/{id}/redrive."),
}
L = ["# Incident drill report", "",
     "These are the five fault-injection drills from spec section 7.11, run on the deployed AKS platform on 2026-12-17 by `tests/drills/run_drills.py`.",
     "Detection time runs from fault injection to the Prometheus alert reaching `firing`. Notifications go through Alertmanager to the webhook in the notification service (visible on Admin → Platform).", "",
     "| # | Fault | Injected | Alert(s) fired | Time to detect | Recovery started | Alert cleared after fix completed |", "|---|---|---|---|---|---|---|"]
for n in "12345":
    v = D.get(n, {})
    L.append(f"| {n} | {META[n][0]} | {v.get('injected', '-')} | {', '.join(v.get('alerts', [])) or 'none'} | {v.get('detect_seconds', '-')} s | {v.get('recovered', '-')} | "
             f"{(str(v['resolved_after_seconds']) + ' s') if 'resolved_after_seconds' in v and n != '5' else ('clears when the 10 min window passes' if n == '5' else 'n/a')} |")
for n in "12345":
    v = D.get(n, {}); t, exp, obs, rec = META[n]
    L += ["", f"## Drill {n}: {t}", "", f"- **Expected signal (spec):** {exp}", f"- **Injected:** {v.get('fault', '')}",
          f"- **Observed:** {obs}", f"- **Alert:** {', '.join(v.get('alerts', [])) or 'none'} after {v.get('detect_seconds', '-')} s", f"- **Recovery:** {rec}"]
    for k in ("orders_received_after_restart", "gateway_status_while_down", "load_during_fault", "after_fix", "result", "queues_at_detection"):
        if k in v:
            L.append(f"- **{k.replace('_', ' ')}:** `{v[k]}`")
    L.append("- **Screenshots:** " + ", ".join(f"[{s}](../evidence/drills/{s})" for s in shots if s.startswith(f"d{n}_")))
L += ["", "## Post-incident review: Drill 1, Lab Service outage", "",
      "**Summary.** The Lab Service had no running replicas, so lab orders could not be worked and doctors could not read lab orders.",
      "",
      f"**Timeline (local time).**",
      "",
      "| Time | Event |",
      "|---|---|",
      f"| {D.get('1', {}).get('injected', '-')} | Fault starts: lab scaled to 0; doctors keep ordering tests (14 orders) |",
      f"| {D.get('1', {}).get('alert_fired', '-')} | `DeploymentUnavailable` fires ({D.get('1', {}).get('detect_seconds', '-')} s); on-call opens the runbook's *service-down* section |",
      f"| {D.get('1', {}).get('recovered', '-')} | Diagnosis: `kubectl get deploy lab` shows 0/0; Events dashboard shows the `lab` queue growing |",
      f"| {D.get('1', {}).get('recovered', '-')} | Fix: lab scaled to 1; the consumer drains the queue |",
      "| +20 s | Verification: all 14 orders present in the lab worklist (no lost events), alerts resolve |",
      "",
      "**Impact.**",
      "- For the length of the outage, lab orders were not visible to lab technicians and gateway reads of lab data returned 503.",
      "- No data was lost: the outbox and quorum queue held every `LabOrdered` event.",
      "",
      "**Root cause.** The lab deployment was scaled to zero (simulated human error or a failed rollout). Nothing prevented zero replicas.",
      "",
      "**What went well.**",
      "- At-least-once delivery and idempotent consumers meant no lost or duplicated orders.",
      "- The alert fired in about a minute.",
      "- The runbook steps were enough to fix it.",
      "",
      "**What didn't.**",
      "- The original `ServiceDown` rule (`up == 0`) cannot see a deployment with zero pods. It was replaced by `DeploymentUnavailable` (kube-state-metrics) during this drill.",
      "- A queue-backlog alert was added at the same time.",
      "",
      "**Follow-ups.**",
      "1. Add a PodDisruptionBudget and HPA `minReplicas: 2` for lab (it is patient-safety critical).",
      "2. Add an admission policy that rejects `replicas: 0` in `smart-hospital` outside change windows.",
      "3. Show a 'lab system delayed' banner in the doctor portal when lab reads return `DEP_UNAVAILABLE`.",
      "",
      "## Findings across all drills",
      "",
      "- **Lazy counters hid alerts.** Error counters created lazily (`sh_llm_errors_total{code=\"404\"}`, `sh_events_dead_lettered_total`) start at their first value, so `increase()` read 0 and drills 3 and 5 initially did not alert. The label sets are now pre-created at start-up (image v7), and both drills alert.",
      "- **Drill 5's first attempt went to the wrong broker.** It published to the local docker-compose RabbitMQ because both used port 5672. The drill now port-forwards to 5673.",
      "- **False alerts from the managed control plane.** AKS doesn't expose the scheduler, controller manager or kube-proxy, so their default alerts fire falsely. They are disabled in `monitoring/values-kps.yaml`.",
     ]
(ROOT / "docs/INCIDENT_DRILL_REPORT.md").write_text("\n".join(L) + "\n", encoding="utf-8")
print("written")
