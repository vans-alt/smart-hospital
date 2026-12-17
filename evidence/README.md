# Evidence pack: CityCare Smart Hospital Platform (Milestone 3)

Everything here was captured on **2026-12-17** from the deployed platform on Azure:
- **AKS:** `aks-smarthosp10244`, image tag v7
- **App:** http://98.70.211.254
- **Grafana:** http://135.235.189.158

All patient data is synthetic.

Screenshots were taken automatically by scripts in `tests/evidence/` and `tests/drills/`, so the whole pack can be regenerated. **What you still need to capture yourself (Azure portal, GitHub, demo video) is listed in [MANUAL_SCREENSHOTS.md](MANUAL_SCREENSHOTS.md).**

| Spec requirement (section 12.1 / 8 / 7.11 / Phase 15) | Where |
|---|---|
| Five scenarios demonstrated on the deployed platform, with trace, key logs and dashboard for each | A (UI steps), B (trace and logs per scenario), C (dashboards) |
| Six dashboards with live data | C |
| Live metrics, application map and end-to-end transaction view | C: service map; B: traces |
| Query pack in use | C: q03, q07, q10, q16 |
| Alert rules, SLOs, alert delivery | C: alert rules; D: alert history and in-app inbox |
| Incident drill (5 faults): alert, dashboard, trace/logs, timings | D and [../docs/INCIDENT_DRILL_REPORT.md](../docs/INCIDENT_DRILL_REPORT.md) |
| Test report: unit → agent evaluation, load vs SLOs | E and [../docs/TEST_REPORT.md](../docs/TEST_REPORT.md) |
| Images in ACR, AKS deployment, scaling, messaging | F |

## A. Web console walkthrough, step by step (47/47 passed)
Produced by `tests/evidence/ui_walkthrough.py`. The full log with results is in [ui_test_log.md](ui_test_log.md).

| Screenshot | Step |
|---|---|
| [01_landing_signin.png](screenshots/ui/01_landing_signin.png) | Public landing page with sign-in and synthetic demo accounts |
| [02_s1_patient_assistant.png](screenshots/ui/02_s1_patient_assistant.png) | Scenario 1: patient opens the AI assistant (concierge) |
| [03_s1_agent_proposes_slots.png](screenshots/ui/03_s1_agent_proposes_slots.png) | Scenario 1: concierge proposes dermatology slots; nothing booked yet |
| [04_s1_booked_after_confirmation.png](screenshots/ui/04_s1_booked_after_confirmation.png) | Scenario 1: booking created only after the patient confirms |
| [05_s1_my_appointments.png](screenshots/ui/05_s1_my_appointments.png) | Scenario 1: appointment visible in the patient portal |
| [06_s1_confirmation_notification.png](screenshots/ui/06_s1_confirmation_notification.png) | Scenario 1: confirmation (mock SMS) and reminders recorded by the notification service |
| [07_s2_reception_register.png](screenshots/ui/07_s2_reception_register.png) | Scenario 2: receptionist registers a walk-in patient (consent captured) |
| [08_s2_duplicate_rejected.png](screenshots/ui/08_s2_duplicate_rejected.png) | Scenario 2: registering the same person again is rejected (409 duplicate) |
| [09_s2_reception_find_slots.png](screenshots/ui/09_s2_reception_find_slots.png) | Scenario 2: receptionist searches general-medicine slots for today |
| [10_s2_checked_in.png](screenshots/ui/10_s2_checked_in.png) | Scenario 2: patient checked in; PatientCheckedIn opens an encounter in EMR |
| [11_s2_nurse_triage_ai.png](screenshots/ui/11_s2_nurse_triage_ai.png) | Scenario 2: nurse saves vitals; Triage agent suggests urgency + department, labelled AI-generated, no red flag |
| [12_s2_triage_red_flag_escalation.png](screenshots/ui/12_s2_triage_red_flag_escalation.png) | Guardrail: red-flag symptoms escalate immediately to the nurse station |
| [13_s2_doctor_clinic.png](screenshots/ui/13_s2_doctor_clinic.png) | Scenario 2: doctor's clinic view (waiting patients, critical alerts) |
| [14_s2_doctor_encounter_lab_order.png](screenshots/ui/14_s2_doctor_encounter_lab_order.png) | Scenario 2: doctor records findings (versioned notes) and orders CBC + glucose (LabOrdered) |
| [15_s2_lab_worklist_entry.png](screenshots/ui/15_s2_lab_worklist_entry.png) | Scenario 2: lab technician collects the sample and enters results (ranges shown) |
| [16_s2_lab_abnormal_flagged.png](screenshots/ui/16_s2_lab_abnormal_flagged.png) | Scenario 2: abnormal values flagged; LabResultReady published |
| [17_s2_doctor_prescribes.png](screenshots/ui/17_s2_doctor_prescribes.png) | Scenario 2: doctor prescribes warfarin + ibuprofen (PrescriptionIssued) |
| [18_s2_pharmacy_ai_warning.png](screenshots/ui/18_s2_pharmacy_ai_warning.png) | Scenario 2: Pharmacy Safety agent flags the warfarin-ibuprofen interaction with a cited source |
| [19_s2_pharmacy_reason_required.png](screenshots/ui/19_s2_pharmacy_reason_required.png) | Scenario 2: approving with a high-severity warning is refused without a reason |
| [20_s2_pharmacy_dispensed.png](screenshots/ui/20_s2_pharmacy_dispensed.png) | Scenario 2: pharmacist overrides with a recorded reason and dispenses (MedicationDispensed, stock reduced) |
| [21_s2_pharmacy_stock.png](screenshots/ui/21_s2_pharmacy_stock.png) | Scenario 2: stock levels with low-stock flags |
| [22_s2_invoice_generated.png](screenshots/ui/22_s2_invoice_generated.png) | Scenario 2: charges collected from events; OPD invoice generated and reconciled |
| [23_s3_allergy_banner.png](screenshots/ui/23_s3_allergy_banner.png) | Safety: patient allergy shown prominently in the doctor's chart |
| [24_s3_lab_critical_value.png](screenshots/ui/24_s3_lab_critical_value.png) | Scenario 3: lab technician enters critical potassium 6.9 (CriticalLabValueDetected) |
| [25_s3_doctor_critical_alert.png](screenshots/ui/25_s3_doctor_critical_alert.png) | Scenario 3: the critical alert reaches the doctor's clinic view |
| [26_s3_doctor_notification.png](screenshots/ui/26_s3_doctor_notification.png) | Scenario 3: urgent notification delivered to the doctor (sent status recorded) |
| [27_s3_explanation_approval.png](screenshots/ui/27_s3_explanation_approval.png) | Scenario 3: Lab Results agent drafts a patient explanation into the doctor's approval queue |
| [28_s3_explanation_released.png](screenshots/ui/28_s3_explanation_released.png) | Scenario 3: doctor reviews and releases the explanation (approval recorded) |
| [29_s3_patient_sees_explanation.png](screenshots/ui/29_s3_patient_sees_explanation.png) | Scenario 3: patient sees only the doctor-released explanation |
| [30_s4_bed_occupancy.png](screenshots/ui/30_s4_bed_occupancy.png) | Scenario 4: ward occupancy board |
| [31_s4_admitted.png](screenshots/ui/31_s4_admitted.png) | Scenario 4: patient admitted and a bed assigned (PatientAdmitted) |
| [32_s4_discharge_summary_draft.png](screenshots/ui/32_s4_discharge_summary_draft.png) | Scenario 4: Clinical Documentation agent drafts the discharge summary with sources |
| [33_s4_doctor_edits_summary.png](screenshots/ui/33_s4_doctor_edits_summary.png) | Scenario 4: doctor edits the draft before approving |
| [34_s4_summary_approved.png](screenshots/ui/34_s4_summary_approved.png) | Scenario 4: discharge summary approved (approval recorded) |
| [35_s4_discharged_bed_released.png](screenshots/ui/35_s4_discharged_bed_released.png) | Scenario 4: discharge recorded, bed released (PatientDischarged) |
| [36_s4_ipd_invoice_saga.png](screenshots/ui/36_s4_ipd_invoice_saga.png) | Scenario 4: IPD invoice generated automatically by the discharge saga |
| [37_s4_claim_precheck.png](screenshots/ui/37_s4_claim_precheck.png) | Scenario 4: Billing & Insurance agent pre-checks the claim and lists missing items |
| [38_s4_bill_explanation.png](screenshots/ui/38_s4_bill_explanation.png) | Scenario 4: AI bill explanation matching the invoice total |
| [39_s4_patient_bill.png](screenshots/ui/39_s4_patient_bill.png) | Scenario 4: patient sees the bill and can request an explanation / PDF |
| [40_s4_patient_notifications.png](screenshots/ui/40_s4_patient_notifications.png) | Scenario 4: discharge and invoice notifications with delivery status |
| [41_s5_operations_brief.png](screenshots/ui/41_s5_operations_brief.png) | Scenario 5: Operations agent brief; every figure cites its metric/API source |
| [42_s5_admin_platform_health.png](screenshots/ui/42_s5_admin_platform_health.png) | Scenario 5: platform health, Alertmanager alerts and failed-work re-drive panel |
| [43_sre_platform_view.png](screenshots/ui/43_sre_platform_view.png) | SRE view: health and alerts only, no patient content |
| [44_sec_prompt_injection_blocked.png](screenshots/ui/44_sec_prompt_injection_blocked.png) | Guardrail: prompt injection blocked |
| [45_sec_other_patient_blocked.png](screenshots/ui/45_sec_other_patient_blocked.png) | Guardrail/RBAC: patient cannot see another patient's data |
| [46_sec_chat_emergency.png](screenshots/ui/46_sec_chat_emergency.png) | Guardrail: emergency words in chat give emergency advice and escalate |
| [47_sec_rbac_403_401.png](screenshots/ui/47_sec_rbac_403_401.png) | Security: patient reading another record -> 403; forged token -> 401 |

## B. Per-scenario distributed trace and correlated logs (Tempo and Loki)
Each trace is the scenario's key flow. For example, S2 runs: gateway → EMR → outbox `event.publish` → pharmacy and orchestrator `event.consume` → `guardrail.check` → `a2a.send` → pharmacy-safety agent → MCP `tool.call` → pharmacy service and DB.

| Screenshot | Shows |
|---|---|
| [s1_agent-concierge_trace.png](screenshots/scenarios/s1_agent-concierge_trace.png) | Scenario 1: patient chat → orchestrator → concierge → appointment/doctor-staff tools → booking |
| [s1_agent-concierge_logs.png](screenshots/scenarios/s1_agent-concierge_logs.png) | Scenario 1: every log line of that trace (same trace_id) |
| [s2_agent-pharmacy-safety_trace.png](screenshots/scenarios/s2_agent-pharmacy-safety_trace.png) | Scenario 2: prescription → PrescriptionIssued → Pharmacy Safety agent → MCP tool calls |
| [s2_agent-pharmacy-safety_logs.png](screenshots/scenarios/s2_agent-pharmacy-safety_logs.png) | Scenario 2: correlated logs |
| [s3_agent-lab-results_trace.png](screenshots/scenarios/s3_agent-lab-results_trace.png) | Scenario 3: critical value → CriticalLabValueDetected → Lab Results agent → notify doctor / draft explanation |
| [s3_agent-lab-results_logs.png](screenshots/scenarios/s3_agent-lab-results_logs.png) | Scenario 3: correlated logs |
| [s4_agent-clinical-docs_trace.png](screenshots/scenarios/s4_agent-clinical-docs_trace.png) | Scenario 4: discharge summary draft from EMR data (sources) → approval |
| [s4_agent-clinical-docs_logs.png](screenshots/scenarios/s4_agent-clinical-docs_logs.png) | Scenario 4: correlated logs |
| [s5_agent-operations_trace.png](screenshots/scenarios/s5_agent-operations_trace.png) | Scenario 5: operations brief: parallel PromQL + service API fan-out |
| [s5_agent-operations_logs.png](screenshots/scenarios/s5_agent-operations_logs.png) | Scenario 5: correlated logs |

## C. Monitoring pack with live data (Grafana)
| Screenshot | Shows |
|---|---|
| [live_dashboard_list.png](screenshots/monitoring/live_dashboard_list.png) | The six dashboards (tag smart-hospital) |
| [live_1_sh-platform.png](screenshots/monitoring/live_1_sh-platform.png) | Dashboard 1: Platform health: SLO tiles (availability, error budget, latency), RED per service, dependencies, DB, pods, error logs |
| [live_2_sh-patient-flow.png](screenshots/monitoring/live_2_sh-patient-flow.png) | Dashboard 2: Patient flow: OPD waiting and wait time, bookings by channel, no-shows, bed occupancy |
| [live_3_sh-clinical.png](screenshots/monitoring/live_3_sh-clinical.png) | Dashboard 3: Lab, pharmacy, billing: critical-value ack SLI, lab turnaround, dispensing, stock, invoices, notifications |
| [live_4_sh-events.png](screenshots/monitoring/live_4_sh-events.png) | Dashboard 4: Events: published/consumed, publish-to-consume latency, outbox, RabbitMQ queue depth, dead letters |
| [live_5_sh-ai.png](screenshots/monitoring/live_5_sh-ai.png) | Dashboard 5: AI: agent runs, durations, tokens, cost, LLM errors (drill 3 spike), guardrail blocks, approvals, MCP tool calls, RAG |
| [live_6_sh-security.png](screenshots/monitoring/live_6_sh-security.png) | Dashboard 6: Security and audit: logins, auth failures (drill 4), audit events by action/role, after-hours access, audit log stream |
| [live_service_map.png](screenshots/monitoring/live_service_map.png) | Application map (Tempo service graph): gateway → orchestrator → 7 agents → 10 services → databases |
| [live_alert_rules.png](screenshots/monitoring/live_alert_rules.png) | Alert rules loaded (23 alerts + 7 SLO recording rules) |
| [q03_flow_by_correlation_id_logs.png](screenshots/monitoring/q03_flow_by_correlation_id_logs.png) | Query pack #3: follow one business flow across services by correlation_id |
| [q07_slowest_endpoints_metric.png](screenshots/monitoring/q07_slowest_endpoints_metric.png) | Query pack #7: slowest endpoints (p99 by route) |
| [q10_what_failed_last_hour_logs.png](screenshots/monitoring/q10_what_failed_last_hour_logs.png) | Query pack #10: what failed, where and why (errors by service and error_code) |
| [q16_slow_traces_traceql.png](screenshots/monitoring/q16_slow_traces_traceql.png) | Query pack #16: traces slower than 1 s through the gateway |

## D. Incident drills (5 faults)
Timings, impact and the post-incident review are in [../docs/INCIDENT_DRILL_REPORT.md](../docs/INCIDENT_DRILL_REPORT.md). Raw data is in [drills/drill_report_data.json](drills/drill_report_data.json).

| Screenshot | Shows |
|---|---|
| [all_drills_alert_history_1_sh-platform.png](drills/all_drills_alert_history_1_sh-platform.png) | Alert history (state timeline) across all drills and the Alertmanager webhook deliveries in the error-log panel |
| [in_app_alert_inbox_and_failed_work.png](drills/in_app_alert_inbox_and_failed_work.png) | Alerts received by the notification service (Alertmanager webhook) and the failed-work re-drive panel |
| [d1_alerts_firing.png](drills/d1_alerts_firing.png) | Drill 1, Lab service stopped: DeploymentUnavailable firing |
| [d1_1_sh-events.png](drills/d1_1_sh-events.png) | Drill 1: Events dashboard during the outage (lab queue backlog) |
| [d1_traceql.png](drills/d1_traceql.png) | Drill 1: error traces |
| [d2_1_sh-platform.png](drills/d2_1_sh-platform.png) | Drill 2, Appointment DB slow: p95 latency and DB statement p95 spike |
| [d2_traceql.png](drills/d2_traceql.png) | Drill 2: slow appointment-service traces (long db spans) |
| [d3_alerts_firing.png](drills/d3_alerts_firing.png) | Drill 3, wrong Azure OpenAI deployment: LLMErrors firing |
| [d3_1_sh-ai.png](drills/d3_1_sh-ai.png) | Drill 3: AI dashboard: LLM 404 errors, agents fall back |
| [d3_logs.png](drills/d3_logs.png) | Drill 3: concierge llm.error logs |
| [d4_alerts_firing.png](drills/d4_alerts_firing.png) | Drill 4, forged/expired tokens: AuthFailureSpike firing |
| [d4_1_sh-security.png](drills/d4_1_sh-security.png) | Drill 4: Security dashboard: auth failures by reason |
| [d4_logs.png](drills/d4_logs.png) | Drill 4: access.denied logs |
| [d5_alerts_firing.png](drills/d5_alerts_firing.png) | Drill 5, malformed events: EventsDeadLettered firing |
| [d5_1_sh-events.png](drills/d5_1_sh-events.png) | Drill 5: Events dashboard: dead letters and DLQ depth |
| [d5_logs.png](drills/d5_logs.png) | Drill 5: event.dead_lettered logs (malformed_envelope) |

## E. Test outputs
| Screenshot | Raw output | Result |
|---|---|---|
| [tests_unit.png](screenshots/platform/tests_unit.png) | [unit_tests.txt](test_outputs/unit_tests.txt) | 15/15 |
| [tests_e2e.png](screenshots/platform/tests_e2e.png) | [e2e_scenarios.txt](test_outputs/e2e_scenarios.txt) | 33/33 |
| [tests_agent_eval.png](screenshots/platform/tests_agent_eval.png) | [agent_evaluation.txt](test_outputs/agent_evaluation.txt) | 13/13 |
| [tests_load.png](screenshots/platform/tests_load.png) | [load_test.txt](test_outputs/load_test.txt), [hpa_after_load.txt](test_outputs/hpa_after_load.txt) | 8 914 req, 0 errors, p95 2.19 s at 40 users; HPA 2→4 |
| (in UI walkthrough 47) | [synthetic_data.txt](test_outputs/synthetic_data.txt) | 15 synthetic patients, 13 bookings |

## F. Platform: Azure, AKS, ACR, messaging
| Screenshot | Shows |
|---|---|
| [az_resources.png](screenshots/platform/az_resources.png) | Azure resources in RG Sample (ACR, AKS, Azure OpenAI) |
| [acr_repositories.png](screenshots/platform/acr_repositories.png) | 12 images in Azure Container Registry |
| [acr_gateway_tags.png](screenshots/platform/acr_gateway_tags.png) | Image tags v1 to v7 (repeatable releases) |
| [aoai_deployment.png](screenshots/platform/aoai_deployment.png) | Azure OpenAI deployment `chat` = gpt-4.1-mini |
| [k8s_nodes.png](screenshots/platform/k8s_nodes.png) | AKS nodes (2 × D4s_v4) |
| [k8s_pods.png](screenshots/platform/k8s_pods.png) | All platform pods running (services, 8 agent pods, gateway, Postgres, RabbitMQ) |
| [k8s_services.png](screenshots/platform/k8s_services.png) | Services incl. public LoadBalancer for the gateway |
| [k8s_hpa_pdb_netpol.png](screenshots/platform/k8s_hpa_pdb_netpol.png) | Autoscaling, disruption budgets, network policies |
| [k8s_monitoring_stack.png](screenshots/platform/k8s_monitoring_stack.png) | Prometheus, Alertmanager, Grafana, Loki, Promtail, Tempo |
| [k8s_prometheus_rules.png](screenshots/platform/k8s_prometheus_rules.png) | Alert and SLO rules loaded in the cluster |
| [rabbitmq_queues.png](screenshots/platform/rabbitmq_queues.png) | Quorum queues per subscriber and their dead-letter queues (CLI) |
| [rabbitmq_queues_ui.png](screenshots/platform/rabbitmq_queues_ui.png) | RabbitMQ management UI: queues |
| [rabbitmq_exchange_bindings.png](screenshots/platform/rabbitmq_exchange_bindings.png) | Topic exchange hospital-events and its bindings |
