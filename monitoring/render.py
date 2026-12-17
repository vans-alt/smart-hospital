"""Generate monitoring objects: PrometheusRule (alerts + SLO recording rules) and the 6 Grafana dashboards
as ConfigMaps picked up by the Grafana sidecar. Output: monitoring/generated/*.yaml  (kubectl apply -f).
"""
import json, pathlib

OUT = pathlib.Path(__file__).resolve().parent / "generated"
NS = "monitoring"
DS = {"type": "prometheus", "uid": "prometheus"}
LOKI = {"type": "loki", "uid": "loki"}

# ----------------------------------------------------------------- alerts (spec section 7.7) and SLOs
RB = "https://github.com/citycare/smart-hospital/blob/main/monitoring/runbook.md"
ALERTS = [
    # name, expr, for, severity, summary, runbook anchor
    ("ServiceDown", 'up{namespace="smart-hospital"} == 0', "2m", "critical", "{{ $labels.pod }} is not scrapeable", "service-down"),
    ("HighErrorRate", 'sum by (service) (rate(http_server_requests_total{status=~"5.."}[5m])) / sum by (service) (rate(http_server_requests_total[5m])) > 0.05',
     "5m", "critical", "{{ $labels.service }} 5xx ratio {{ $value | humanizePercentage }}", "high-error-rate"),
    ("HighLatencyP95", 'histogram_quantile(0.95, sum by (le, service) (rate(http_server_request_duration_seconds_bucket[5m]))) > 1.5',
     "5m", "warning", "{{ $labels.service }} p95 latency {{ $value | humanizeDuration }}", "high-latency"),
    ("CriticalLabUnacknowledged", "sh_lab_critical_oldest_unacked_seconds > 900", "1m", "critical",
     "A critical lab value has been unacknowledged for {{ $value | humanizeDuration }}", "critical-lab-unacked"),
    ("EventsDeadLettered", "sum by (event_type, service) (increase(sh_events_dead_lettered_total[10m])) > 0", "0m", "warning",
     "{{ $labels.service }} dead-lettered {{ $labels.event_type }}", "dead-letter"),
    ("DeadLetterQueueBacklog", 'sum by (queue) (rabbitmq_detailed_queue_messages{queue=~".*\\\\.dlq"}) > 0', "5m", "warning",
     "DLQ {{ $labels.queue }} holds {{ $value }} messages", "dead-letter"),
    ("OutboxBacklog", "max by (service) (sh_outbox_oldest_pending_seconds) > 120", "5m", "critical",
     "{{ $labels.service }} outbox oldest unsent row {{ $value | humanizeDuration }}", "outbox-backlog"),
    ("CircuitBreakerOpen", "max by (service, target) (sh_circuit_breaker_open) == 1", "2m", "warning",
     "{{ $labels.service }} -> {{ $labels.target }} circuit open", "circuit-open"),
    ("OPDWaitTooLong", "histogram_quantile(0.9, sum by (le, department) (rate(sh_opd_wait_seconds_bucket[30m]))) > 2700", "15m", "warning",
     "{{ $labels.department }} p90 OPD wait {{ $value | humanizeDuration }}", "opd-wait"),
    ("BedOccupancyHigh", "max by (ward) (sh_beds_occupancy_ratio) > 0.9", "15m", "warning",
     "{{ $labels.ward }} occupancy {{ $value | humanizePercentage }}", "bed-occupancy"),
    ("PharmacyStockLow", "increase(sh_pharmacy_stock_low_total[1h]) > 0", "0m", "info", "{{ $labels.category }} stock below reorder level", "stock-low"),
    ("NotificationFailures", 'sum(rate(sh_notifications_total{status="failed"}[15m])) / sum(rate(sh_notifications_total[15m])) > 0.1', "10m", "warning",
     "Notification failure ratio {{ $value | humanizePercentage }}", "notification-failures"),
    ("LLMErrors", "sum(increase(sh_llm_errors_total[10m])) > 5", "0m", "warning", "Azure OpenAI errors in the last 10m: {{ $value }}", "llm-errors"),
    ("LLMDailyCostHigh", "sum(increase(sh_llm_cost_usd_total[24h])) > 5", "0m", "warning", "LLM spend last 24h ${{ $value }}", "llm-cost"),
    ("ApprovalBacklog", "sum by (agent) (sh_agent_approvals_pending) > 10", "30m", "warning", "{{ $labels.agent }} has {{ $value }} approvals waiting", "approval-backlog"),
    ("GuardrailBlockSpike", "sum(increase(sh_agent_guardrail_blocks_total[15m])) > 20", "0m", "warning", "Guardrails blocked {{ $value }} requests in 15m", "guardrail-spike"),
    ("AuthFailureSpike", "sum(increase(sh_auth_failures_total[5m])) > 30", "0m", "warning", "{{ $value }} auth failures in 5m", "auth-failures"),
    ("AfterHoursRecordAccess", 'sum(increase(sh_audit_events_total{after_hours="true",action=~"view.*"}[1h])) > 50', "0m", "info",
     "Unusual after-hours record access volume", "after-hours-access"),
    ("ErrorBudgetBurnFast", "slo:gateway_availability:burn_rate1h > 14.4 and slo:gateway_availability:burn_rate5m > 14.4", "2m", "critical",
     "Gateway availability SLO burning error budget 14x", "slo-burn"),
    ("DeploymentUnavailable", 'kube_deployment_status_replicas_available{namespace="smart-hospital"} == 0', "1m", "critical",
     "{{ $labels.deployment }} has no available replicas", "service-down"),
    ("QueueBacklog", 'max by (queue) (rabbitmq_detailed_queue_messages{queue!~".*\\\\.dlq|evidence-tap"}) > 10', "2m", "warning",
     "Queue {{ $labels.queue }} backlog {{ $value }} messages (consumer down or slow)", "outbox-backlog"),
    ("DatabaseSlow", "histogram_quantile(0.95, sum by (le, service) (rate(sh_db_query_duration_seconds_bucket[5m]))) > 0.5", "2m", "warning",
     "{{ $labels.service }} DB statement p95 {{ $value | humanizeDuration }}", "high-latency"),
    ("PodRestarting", 'increase(kube_pod_container_status_restarts_total{namespace="smart-hospital"}[15m]) > 2', "0m", "warning",
     "{{ $labels.pod }} restarted {{ $value }} times", "pod-restarts"),
]
SLO_TARGET = 0.995  # gateway availability; latency SLO: 95% of requests < 800 ms
REC = [
    ("slo:gateway_availability:ratio_rate5m", 'sum(rate(http_server_requests_total{service="api-gateway",status!~"5.."}[5m])) / sum(rate(http_server_requests_total{service="api-gateway"}[5m]))'),
    ("slo:gateway_availability:ratio_rate1h", 'sum(rate(http_server_requests_total{service="api-gateway",status!~"5.."}[1h])) / sum(rate(http_server_requests_total{service="api-gateway"}[1h]))'),
    ("slo:gateway_availability:ratio_rate30d", 'sum(increase(http_server_requests_total{service="api-gateway",status!~"5.."}[30d])) / sum(increase(http_server_requests_total{service="api-gateway"}[30d]))'),
    ("slo:gateway_availability:burn_rate5m", f"(1 - slo:gateway_availability:ratio_rate5m) / {1 - SLO_TARGET:.4f}"),
    ("slo:gateway_availability:burn_rate1h", f"(1 - slo:gateway_availability:ratio_rate1h) / {1 - SLO_TARGET:.4f}"),
    ("slo:gateway_latency:ratio_rate5m", 'sum(rate(http_server_request_duration_seconds_bucket{service="api-gateway",le="0.8"}[5m])) / sum(rate(http_server_request_duration_seconds_count{service="api-gateway"}[5m]))'),
    ("slo:critical_lab_ack:ratio_rate1d", "sum(increase(sh_lab_critical_ack_seconds_bucket{le=\"600\"}[1d])) / sum(increase(sh_lab_critical_ack_seconds_count[1d]))"),
]
rule = {"apiVersion": "monitoring.coreos.com/v1", "kind": "PrometheusRule",
        "metadata": {"name": "smart-hospital", "namespace": NS, "labels": {"release": "kps"}},
        "spec": {"groups": [
            {"name": "smart-hospital.slo", "interval": "30s", "rules": [{"record": r, "expr": e} for r, e in REC]},
            {"name": "smart-hospital.alerts", "rules": [
                {"alert": n, "expr": e, "for": f, "labels": {"severity": s, "team": "citycare"},
                 "annotations": {"summary": su, "runbook_url": f"{RB}#{a}"}} for n, e, f, s, su, a in ALERTS]}]}}

# ----------------------------------------------------------------- dashboards
_id = [0]


def panel(title, exprs, kind="timeseries", unit="short", w=12, h=8, ds=DS, legend=None, thresholds=None):
    _id[0] += 1
    exprs = exprs if isinstance(exprs, list) else [exprs]
    p = {"id": _id[0], "title": title, "type": kind, "datasource": ds, "gridPos": {"w": w, "h": h, "x": 0, "y": 0},
         "targets": [{"refId": chr(65 + i), "expr": e, "legendFormat": (legend[i] if legend else "")} for i, e in enumerate(exprs)],
         "fieldConfig": {"defaults": {"unit": unit}, "overrides": []}, "options": {}}
    if thresholds:
        p["fieldConfig"]["defaults"]["thresholds"] = {"mode": "absolute", "steps": [{"color": c, "value": v} for v, c in thresholds]}
        p["fieldConfig"]["defaults"]["color"] = {"mode": "thresholds"}
    if kind == "logs":
        p["targets"] = [{"refId": "A", "expr": exprs[0]}]
        p["options"] = {"showTime": True, "wrapLogMessage": True}
    return p


def stat(title, expr, unit="short", thresholds=None, w=6):
    return panel(title, expr, "stat", unit, w=w, h=5, thresholds=thresholds)


def layout(panels):
    x = y = rowh = 0
    for p in panels:
        g = p["gridPos"]
        if x + g["w"] > 24:
            x, y, rowh = 0, y + rowh, 0
        g["x"], g["y"] = x, y
        x += g["w"]
        rowh = max(rowh, g["h"])
    return panels


def dashboard(uid, title, panels, svc_var=False):
    tmpl = []
    if svc_var:
        tmpl.append({"name": "service", "type": "query", "datasource": DS, "query": "label_values(http_server_requests_total, service)",
                     "refresh": 2, "includeAll": True, "multi": True, "current": {"text": "All", "value": "$__all"}})
    return {"uid": uid, "title": title, "tags": ["smart-hospital"], "timezone": "browser", "refresh": "30s", "schemaVersion": 39,
            "time": {"from": "now-6h", "to": "now"}, "templating": {"list": tmpl}, "panels": layout(panels)}


S = 'service=~"$service"'
DASH = [
    dashboard("sh-platform", "1. Platform health (RED + SLO)", [
        stat("Gateway availability (5m)", "slo:gateway_availability:ratio_rate5m", "percentunit", [(None, "red"), (0.99, "orange"), (0.995, "green")]),
        stat("Error budget left (30d)", f"1 - (1 - slo:gateway_availability:ratio_rate30d) / {1 - SLO_TARGET:.4f}", "percentunit", [(None, "red"), (0.25, "orange"), (0.5, "green")]),
        stat("Requests < 800ms", "slo:gateway_latency:ratio_rate5m", "percentunit", [(None, "red"), (0.95, "green")]),
        stat("Firing alerts", 'count(ALERTS{alertstate="firing",team="citycare"}) or vector(0)', thresholds=[(None, "green"), (1, "red")]),
        panel("Request rate by service", f"sum by (service) (rate(http_server_requests_total{{{S}}}[5m]))", unit="reqps", legend=["{{service}}"]),
        panel("5xx ratio by service", f'sum by (service) (rate(http_server_requests_total{{{S},status=~"5.."}}[5m])) / sum by (service) (rate(http_server_requests_total{{{S}}}[5m]))', unit="percentunit", legend=["{{service}}"]),
        panel("p95 latency by service", f"histogram_quantile(0.95, sum by (le, service) (rate(http_server_request_duration_seconds_bucket{{{S}}}[5m])))", unit="s", legend=["{{service}}"]),
        panel("Dependency calls by outcome", "sum by (service, target, outcome) (rate(sh_dependency_calls_total[5m]))", unit="reqps", legend=["{{service}}->{{target}} {{outcome}}"]),
        panel("Circuit breakers open", "max by (service, target) (sh_circuit_breaker_open)", legend=["{{service}}->{{target}}"]),
        panel("DB query p95", "histogram_quantile(0.95, sum by (le, service) (rate(sh_db_query_duration_seconds_bucket[5m])))", unit="s", legend=["{{service}}"]),
        panel("Pod CPU", 'sum by (pod) (rate(container_cpu_usage_seconds_total{namespace="smart-hospital",container!=""}[5m]))', legend=["{{pod}}"]),
        panel("Pod memory", 'sum by (pod) (container_memory_working_set_bytes{namespace="smart-hospital",container!=""})', unit="bytes", legend=["{{pod}}"]),
        panel("Alert history (CityCare rules)", 'max by (alertname) (ALERTS{alertstate="firing",team="citycare"})', "state-timeline", w=24, h=9, legend=["{{alertname}}"]),
        panel("Error logs", '{namespace="smart-hospital"} | json | level=~"ERROR|WARNING"', kind="logs", ds=LOKI, w=24, h=10),
    ], svc_var=True),
    dashboard("sh-patient-flow", "2. Patient flow (OPD, appointments, beds)", [
        stat("Patients waiting now", "sum(sh_opd_waiting_patients)"),
        stat("Appointments booked (24h)", "sum(increase(sh_appointments_booked_total[24h]))"),
        stat("No-show rate (24h)", "sum(increase(sh_appointments_noshow_total[24h])) / clamp_min(sum(increase(sh_appointments_booked_total[24h])),1)", "percentunit"),
        stat("Bed occupancy", "sum(sh_beds_occupied) / sum(sh_beds_occupied / sh_beds_occupancy_ratio)", "percentunit", [(None, "green"), (0.8, "orange"), (0.9, "red")]),
        panel("Waiting by department", "sum by (department) (sh_opd_waiting_patients)", legend=["{{department}}"]),
        panel("OPD wait p50 / p90", ["histogram_quantile(0.5, sum by (le) (rate(sh_opd_wait_seconds_bucket[30m])))", "histogram_quantile(0.9, sum by (le) (rate(sh_opd_wait_seconds_bucket[30m])))"], unit="s", legend=["p50", "p90"]),
        panel("Bookings by channel", "sum by (channel) (increase(sh_appointments_booked_total[1h]))", legend=["{{channel}}"]),
        panel("Cancellations / no-shows by department", ["sum by (department) (increase(sh_appointments_cancelled_total[1h]))", "sum by (department) (increase(sh_appointments_noshow_total[1h]))"], legend=["cancel {{department}}", "no-show {{department}}"]),
        panel("Ward occupancy", "max by (ward) (sh_beds_occupancy_ratio)", "bargauge", "percentunit", legend=["{{ward}}"], thresholds=[(None, "green"), (0.8, "orange"), (0.9, "red")]),
        panel("Admissions / discharges", "sum by (action) (increase(sh_admissions_total[1h]))", legend=["{{action}}"]),
        panel("Registrations & encounters", ["sum(increase(sh_patients_registered_total[1h]))", "sum by (status) (increase(sh_encounters_total[1h]))"], legend=["registered", "encounters {{status}}"], w=24),
    ]),
    dashboard("sh-clinical", "3. Lab, pharmacy and billing", [
        stat("Unacknowledged critical values", "sh_lab_critical_unacknowledged", thresholds=[(None, "green"), (1, "red")]),
        stat("Oldest unacked critical", "sh_lab_critical_oldest_unacked_seconds", "s", [(None, "green"), (300, "orange"), (900, "red")]),
        stat("Critical acks < 10 min (1d)", "slo:critical_lab_ack:ratio_rate1d", "percentunit"),
        stat("Invoiced INR (24h)", "sum(increase(sh_invoices_amount_total[24h]))", "currencyINR"),
        panel("Lab turnaround p90 by group", "histogram_quantile(0.9, sum by (le, test_group) (rate(sh_lab_turnaround_seconds_bucket[1h])))", unit="s", legend=["{{test_group}}"]),
        panel("Critical alerts by status", "sum by (status) (increase(sh_lab_critical_alerts_total[1h]))", legend=["{{status}}"]),
        panel("Prescriptions issued vs dispensed", ["sum(increase(sh_prescriptions_issued_total[1h]))", "sum(increase(sh_pharmacy_dispensed_total[1h]))"], legend=["issued", "dispensed"]),
        panel("Stock level by category", "sum by (category) (sh_pharmacy_stock_level)", "bargauge", legend=["{{category}}"]),
        panel("Invoices and payments", ["sum by (type) (increase(sh_invoices_generated_total[1h]))", "sum(increase(sh_payments_received_total[1h]))"], legend=["invoices {{type}}", "payments"]),
        panel("Notifications by status", "sum by (status, channel) (increase(sh_notifications_total[1h]))", legend=["{{channel}} {{status}}"]),
    ]),
    dashboard("sh-events", "4. Events and messaging", [
        stat("Dead-lettered (1h)", "sum(increase(sh_events_dead_lettered_total[1h])) or vector(0)", thresholds=[(None, "green"), (1, "red")]),
        stat("DLQ depth", 'sum(rabbitmq_detailed_queue_messages{queue=~".*\\\\.dlq"}) or vector(0)', thresholds=[(None, "green"), (1, "red")]),
        stat("Outbox pending", "sum(sh_outbox_pending)", thresholds=[(None, "green"), (50, "orange"), (500, "red")]),
        stat("Open failed work", "sum(sh_failed_work_open)", thresholds=[(None, "green"), (1, "orange")]),
        panel("Published by type", "sum by (event_type) (rate(sh_events_published_total[5m]))", unit="ops", legend=["{{event_type}}"]),
        panel("Consumed by outcome", "sum by (service, outcome) (rate(sh_events_consumed_total[5m]))", unit="ops", legend=["{{service}} {{outcome}}"]),
        panel("Publish-to-consume p95", "histogram_quantile(0.95, sum by (le, event_type) (rate(sh_events_latency_seconds_bucket[5m])))", unit="s", legend=["{{event_type}}"]),
        panel("Outbox oldest pending", "max by (service) (sh_outbox_oldest_pending_seconds)", unit="s", legend=["{{service}}"]),
        panel("Queue depth (RabbitMQ)", "sum by (queue) (rabbitmq_detailed_queue_messages)", legend=["{{queue}}"]),
        panel("Dead-lettered by service/type", "sum by (service, event_type) (increase(sh_events_dead_lettered_total[1h]))", legend=["{{service}} {{event_type}}"]),
    ]),
    dashboard("sh-ai", "5. AI agents, LLM and guardrails", [
        stat("Agent runs (1h)", "sum(increase(sh_agent_runs_total[1h]))"),
        stat("Approvals pending", "sum(sh_agent_approvals_pending)", thresholds=[(None, "green"), (10, "orange")]),
        stat("LLM cost USD (24h)", "sum(increase(sh_llm_cost_usd_total[24h]))", "currencyUSD"),
        stat("Guardrail blocks (1h)", "sum(increase(sh_agent_guardrail_blocks_total[1h])) or vector(0)"),
        panel("Runs by agent/status", "sum by (agent, status) (rate(sh_agent_runs_total[5m]))", unit="ops", legend=["{{agent}} {{status}}"]),
        panel("Agent p95 duration", "histogram_quantile(0.95, sum by (le, agent) (rate(sh_agent_duration_seconds_bucket[5m])))", unit="s", legend=["{{agent}}"]),
        panel("Tokens by agent", "sum by (agent, kind) (rate(sh_llm_tokens_total[5m])) * 60", legend=["{{agent}} {{kind}}"]),
        panel("LLM latency p95 / errors", ["histogram_quantile(0.95, sum by (le) (rate(sh_llm_latency_seconds_bucket[5m])))", "sum by (code) (increase(sh_llm_errors_total[5m]))"], legend=["p95 s", "errors {{code}}"]),
        panel("Guardrail blocks by rule", "sum by (agent, rule) (increase(sh_agent_guardrail_blocks_total[1h]))", legend=["{{agent}} {{rule}}"]),
        panel("Approvals by outcome / wait p90", ["sum by (agent, outcome) (increase(sh_agent_approvals_total[1h]))", "histogram_quantile(0.9, sum by (le) (rate(sh_agent_approval_wait_seconds_bucket[1h])))"], legend=["{{agent}} {{outcome}}", "wait p90 s"]),
        panel("MCP tool calls", "sum by (agent, tool, status) (increase(sh_agent_tool_calls_total[1h]))", legend=["{{agent}} {{tool}} {{status}}"]),
        panel("RAG retrievals", "sum by (result) (increase(sh_rag_retrievals_total[1h]))", legend=["{{result}}"]),
    ]),
    dashboard("sh-security", "6. Security, privacy and audit", [
        stat("Login failures (1h)", 'sum(increase(sh_logins_total{outcome!="success"}[1h])) or vector(0)', thresholds=[(None, "green"), (20, "orange")]),
        stat("Auth failures (1h)", "sum(increase(sh_auth_failures_total[1h])) or vector(0)"),
        stat("Audit events (24h)", "sum(increase(sh_audit_events_total[24h]))"),
        stat("After-hours access (24h)", 'sum(increase(sh_audit_events_total{after_hours="true"}[24h])) or vector(0)'),
        panel("Auth failures by reason", "sum by (reason, service) (increase(sh_auth_failures_total[15m]))", legend=["{{service}} {{reason}}"]),
        panel("Logins by role/outcome", "sum by (role, outcome) (increase(sh_logins_total[15m]))", legend=["{{role}} {{outcome}}"]),
        panel("Audit events by action", "sum by (action) (increase(sh_audit_events_total[1h]))", legend=["{{action}}"]),
        panel("Audit events by role", "sum by (role) (increase(sh_audit_events_total[1h]))", legend=["{{role}}"]),
        panel("Audit log stream (no patient identifiers, only pseudonymous refs)", '{namespace="smart-hospital"} | json | event="audit"', kind="logs", ds=LOKI, w=24, h=10),
    ]),
]

OUT.mkdir(exist_ok=True)
objs = [rule] + [{"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": f"dash-{d['uid']}", "namespace": NS, "labels": {"grafana_dashboard": "1"}},
                  "data": {f"{d['uid']}.json": json.dumps(d)}} for d in DASH]
(OUT / "monitoring.yaml").write_text("\n---\n".join(json.dumps(o, indent=1) for o in objs))
print(f"wrote {len(ALERTS)} alerts, {len(REC)} SLO rules, {len(DASH)} dashboards")
