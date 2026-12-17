"""Prometheus metrics. Names follow the case-study catalogue (section 7.3) with '.' -> '_'.
Labels are low-cardinality only: never patient ids or names."""
from prometheus_client import Counter, Gauge, Histogram

MS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 0.8, 1, 2.5, 5, 10)

# RED metrics
http_requests = Counter("http_server_requests_total", "HTTP requests", ["service", "route", "method", "status"])
http_duration = Histogram("http_server_request_duration_seconds", "HTTP request duration", ["service", "route", "method"], buckets=MS)
http_inflight = Gauge("http_server_inflight_requests", "In-flight requests", ["service"])
dep_calls = Counter("sh_dependency_calls_total", "Outbound calls", ["service", "target", "outcome"])
dep_duration = Histogram("sh_dependency_duration_seconds", "Outbound call duration", ["service", "target"], buckets=MS)
circuit_state = Gauge("sh_circuit_breaker_open", "1 when the circuit to target is open", ["service", "target"])
circuit_events = Counter("sh_circuit_breaker_events_total", "Circuit breaker transitions", ["service", "target", "state"])
db_query = Histogram("sh_db_query_duration_seconds", "DB statement duration", ["service", "statement"], buckets=MS)
db_pool_in_use = Gauge("sh_db_pool_connections_in_use", "Checked-out DB connections", ["service"])
db_pool_size = Gauge("sh_db_pool_size", "DB pool size", ["service"])

# Business / clinical operations
appointments_booked = Counter("sh_appointments_booked_total", "Appointments booked", ["channel", "department"])
appointments_noshow = Counter("sh_appointments_noshow_total", "No-shows", ["department"])
appointments_cancelled = Counter("sh_appointments_cancelled_total", "Cancellations", ["department"])
opd_wait = Histogram("sh_opd_wait_seconds", "Check-in to consultation start", ["department"], buckets=(60, 300, 600, 900, 1800, 2700, 3600, 5400, 7200))
opd_waiting = Gauge("sh_opd_waiting_patients", "Checked-in patients waiting", ["department"])
lab_turnaround = Histogram("sh_lab_turnaround_seconds", "Lab order to result", ["test_group"], buckets=(30, 60, 300, 900, 1800, 3600, 7200, 14400))
lab_critical = Counter("sh_lab_critical_alerts_total", "Critical-value alerts", ["status"])
lab_critical_ack = Histogram("sh_lab_critical_ack_seconds", "Critical alert acknowledgement time", [], buckets=(10, 30, 60, 120, 300, 600, 1800))
lab_critical_unacked = Gauge("sh_lab_critical_unacknowledged", "Critical alerts not yet acknowledged", [])
lab_critical_oldest = Gauge("sh_lab_critical_oldest_unacked_seconds", "Age of oldest unacknowledged critical alert", [])
prescriptions_issued = Counter("sh_prescriptions_issued_total", "Prescriptions issued", [])
pharmacy_dispensed = Counter("sh_pharmacy_dispensed_total", "Dispenses", [])
pharmacy_stock_low = Counter("sh_pharmacy_stock_low_total", "Stock-low alerts", ["category"])
pharmacy_stock_level = Gauge("sh_pharmacy_stock_level", "Units in stock", ["category"])
beds_occupancy = Gauge("sh_beds_occupancy_ratio", "Bed occupancy", ["ward"])
beds_occupied = Gauge("sh_beds_occupied", "Occupied beds", ["ward"])
invoices_generated = Counter("sh_invoices_generated_total", "Invoices generated", ["type"])
invoice_amount = Counter("sh_invoices_amount_total", "Invoiced amount (INR)", ["type"])
payments = Counter("sh_payments_received_total", "Payments received", [])
notifications_sent = Counter("sh_notifications_total", "Notifications", ["channel", "status", "template"])
patients_registered = Counter("sh_patients_registered_total", "Patients registered", [])
encounters = Counter("sh_encounters_total", "Encounters", ["status"])
admissions = Counter("sh_admissions_total", "Admissions / discharges", ["action"])

# Events
events_published = Counter("sh_events_published_total", "Events published", ["event_type", "service"])
events_consumed = Counter("sh_events_consumed_total", "Events consumed", ["event_type", "service", "outcome"])
events_dead = Counter("sh_events_dead_lettered_total", "Events dead-lettered", ["event_type", "service"])
events_latency = Histogram("sh_events_latency_seconds", "Publish to consume latency", ["event_type"], buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60, 120, 300))
outbox_pending = Gauge("sh_outbox_pending", "Unsent outbox rows", ["service"])
outbox_oldest = Gauge("sh_outbox_oldest_pending_seconds", "Age of oldest unsent outbox row", ["service"])
failed_work = Gauge("sh_failed_work_open", "Open failed-work items", ["service", "kind"])

# Agents and LLM
agent_runs = Counter("sh_agent_runs_total", "Agent runs", ["agent", "status"])
agent_duration = Histogram("sh_agent_duration_seconds", "Agent duration", ["agent"], buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 3, 5, 8, 13, 20))
agent_guardrail = Counter("sh_agent_guardrail_blocks_total", "Guardrail blocks", ["agent", "rule"])
agent_approvals = Counter("sh_agent_approvals_total", "Human approvals", ["agent", "outcome"])
agent_approval_wait = Histogram("sh_agent_approval_wait_seconds", "Wait for human approval", ["agent"], buckets=(10, 30, 60, 300, 900, 1800, 3600, 14400))
agent_approvals_pending = Gauge("sh_agent_approvals_pending", "Approvals waiting", ["agent"])
agent_tool_calls = Counter("sh_agent_tool_calls_total", "MCP tool calls", ["agent", "tool", "status"])
llm_tokens = Counter("sh_llm_tokens_total", "LLM tokens", ["deployment", "kind", "agent"])
llm_errors = Counter("sh_llm_errors_total", "LLM errors", ["code"])
llm_latency = Histogram("sh_llm_latency_seconds", "LLM call latency", ["deployment"], buckets=(0.1, 0.25, 0.5, 1, 2, 3, 5, 8, 13))
llm_cost = Counter("sh_llm_cost_usd_total", "Estimated LLM cost (USD)", ["agent"])
rag_retrievals = Counter("sh_rag_retrievals_total", "RAG retrievals", ["index", "result"])
rag_latency = Histogram("sh_rag_latency_seconds", "RAG retrieval latency", ["index"], buckets=MS)

# Security and audit
auth_failures = Counter("sh_auth_failures_total", "Authentication / authorisation failures", ["reason", "service", "role"])
logins = Counter("sh_logins_total", "Login attempts", ["outcome", "role"])
audit_events = Counter("sh_audit_events_total", "Audit events", ["service", "action", "role", "after_hours"])

# pre-create label sets that alerts use with increase(): a series born on its first error would read as 0
for _code in ("404", "429", "timeout", "filter", "error", "budget"):
    llm_errors.labels(code=_code)
