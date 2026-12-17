# Design note

## 1. Service boundaries
Each of the 10 services owns its tables in its own Postgres database, and no service reads another's database.

| Service | Owns | Publishes |
|---|---|---|
| identity | users, roles, signing keys (RS256 JWT, public key endpoint) | – |
| patient | demographics, consent, insurance | PatientRegistered |
| doctor-staff | departments, doctors, slots | – |
| appointment | appointments, waiting list | AppointmentBooked/Rescheduled/Cancelled, PatientCheckedIn |
| emr | encounters, versioned notes, allergies, orders, prescriptions, summaries | LabOrdered, PrescriptionIssued, EncounterClosed |
| lab | catalogue, orders, results, critical alerts, explanations | LabResultReady, CriticalLabValueDetected |
| pharmacy | drugs, stock, dispensing queue, safety warnings | MedicationDispensed, StockBelowReorderLevel |
| billing | charges, invoices, payments, claims | InvoiceGenerated, PaymentReceived |
| bed-ward | wards, beds, admissions | PatientAdmitted, PatientDischarged |
| notification | templates, scheduled messages, alert inbox | – |

## 2. Consistency
Events are written to an `outbox` table in the same transaction as the state change, and a relay thread publishes them. Consumers work as follows:
1. Validate the envelope.
2. Skip already-processed `event_id`s (`processed_event` table).
3. Apply the change.
4. Commit.

Failures are redelivered up to 5 times (quorum-queue delivery limit), then dead-lettered. Slot double-booking is prevented by a partial unique index on active appointments. The loser of a race gets a 409.

**Discharge saga:**
1. bed-ward frees the bed and emits `PatientDischarged`.
2. emr closes the record.
3. billing builds the IPD invoice.
4. notification informs the patient.

Each step is idempotent and retryable.

## 3. Security and privacy
- **Authentication:** RS256 JWT validated at the gateway and again in every service (defence in depth).
- **Authorization:** RBAC by role; patients are limited to their own `patient_id`.
- **Service-to-service calls** use a system account.
- **Audit:** every read or write of a clinical record is written to `audit_log` with an after-hours flag.
- **Telemetry carries no PHI.** Logs use an allow-listed field set, and patients appear only as HMAC pseudonyms (`p_xxxxxxxxxx`). Phones are masked.
- **AI is held to the same rules.** Agents call tools with the caller's token, so an agent can never see more than its user.

## 4. AI architecture
The orchestrator is a LangGraph state machine:

`input_guard → route → call_agent (A2A JSON-RPC) → output_guard → request_approval | escalate → audit`

- **Tools:** specialists expose their tools over MCP and call services through a per-agent allow-list.
- **Retrieval:** BM25 over the synthetic knowledge base; answers cite their sources.
- **LLM:** Azure OpenAI `gpt-4o-mini`, with a token budget, cost metrics and a deterministic fallback.

**Guardrails:**
- Red-flag symptoms → emergency advice and escalation.
- Prompt-injection patterns → block.
- Diagnosis language → removed from output.
- Requests about another patient → block.
- Every answer carries the AI-generated label.

**Autonomy levels:**

| Level | Agents | What they may do |
|---|---|---|
| L1 | pharmacy safety, triage | Advise only |
| L2 | concierge | Acts after explicit user confirmation |
| L3 | clinical docs, lab explanation, claim submit | Drafts that execute only on clinician or officer approval |

**Mapping to the repository layout in Appendix A:**

| Appendix A folder | Location here |
|---|---|
| `agents/orchestrator` | `agents/app/orchestrator.py` |
| `agents/<agent>` | `agents/app/specialists/<agent>.py` |
| `guardrails` | `agents/app/guardrails.py` |
| `mcp_servers` | `agents/app/tools.py` (FastMCP SSE at `/mcp` on each specialist) |
| `rag` | `agents/app/rag.py` |
| `evaluation` | `agents/evaluation/` (13/13 on AKS) |

## 5. Observability
- **Metrics:** RED metrics on every service, plus business, event, agent and security metrics.
- **Traces:** OpenTelemetry traces propagated through the gateway, service calls, A2A and events (via `traceparent` in the envelope).
- **Logs:** JSON logs carrying `correlation_id` and `trace_id`.
- **Dashboards (6):**
  1. Platform
  2. Patient flow
  3. Lab/pharmacy/billing
  4. Events
  5. AI
  6. Security
- **Alerts:** 20 alerts with runbook links.
- **SLOs:**
  - Gateway availability 99.5% with multi-window burn-rate alerts.
  - 95% of requests under 800 ms.
  - Critical-lab acknowledgement under 10 min.

## 6. Trade-offs
- RabbitMQ in-cluster instead of Service Bus (subscription restriction); the abstraction allows switching back.
- Single-replica Postgres/RabbitMQ in-cluster for cost. Production would use Azure PostgreSQL HA and a 3-node quorum cluster.
- Mock SMS/e-mail provider with injected failures, to exercise retries.
