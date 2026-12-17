# UI walkthrough test log (2026-12-17 16:27)

Target: http://98.70.211.254

| # | Screenshot | Step | Result | Detail |
|---|---|---|---|---|
| 1 | [01_landing_signin.png](screenshots/ui/01_landing_signin.png) | Public landing page with sign-in and synthetic demo accounts | PASS |  |
| 2 | [02_s1_patient_assistant.png](screenshots/ui/02_s1_patient_assistant.png) | Scenario 1: patient opens the AI assistant (concierge) | PASS |  |
| 3 | [03_s1_agent_proposes_slots.png](screenshots/ui/03_s1_agent_proposes_slots.png) | Scenario 1: concierge proposes dermatology slots; nothing booked yet | PASS | Free dermatology slots on 2026-12-18 (morning): (1) Dr. Mehta at 10:00 on 2026-12-18 (2) Dr. Mehta at 10:30 on 2026-12-18 (3) Dr. Mehta at 1 |
| 4 | [04_s1_booked_after_confirmation.png](screenshots/ui/04_s1_booked_after_confirmation.png) | Scenario 1: booking created only after the patient confirms | PASS | Booked: appointment A-7B01583D with Dr. Mehta (dermatology) on 2026-12-18 at 10:00. A confirmation and reminders 24 h and 2 h before the vis |
| 5 | [05_s1_my_appointments.png](screenshots/ui/05_s1_my_appointments.png) | Scenario 1: appointment visible in the patient portal | PASS |  |
| 6 | [06_s1_confirmation_notification.png](screenshots/ui/06_s1_confirmation_notification.png) | Scenario 1: confirmation (mock SMS) and reminders recorded by the notification service | PASS |  |
| 7 | [07_s2_reception_register.png](screenshots/ui/07_s2_reception_register.png) | Scenario 2: receptionist registers a walk-in patient (consent captured) | PASS | Registered P-1012 |
| 8 | [08_s2_duplicate_rejected.png](screenshots/ui/08_s2_duplicate_rejected.png) | Scenario 2: registering the same person again is rejected (409 duplicate) | PASS | DUPLICATE_PATIENT: possible duplicate of P-1012 |
| 9 | [09_s2_reception_find_slots.png](screenshots/ui/09_s2_reception_find_slots.png) | Scenario 2: receptionist searches general-medicine slots for today | PASS |  |
| 10 | [10_s2_checked_in.png](screenshots/ui/10_s2_checked_in.png) | Scenario 2: patient checked in; PatientCheckedIn opens an encounter in EMR | PASS | Checked in - encounter opened |
| 11 | [11_s2_nurse_triage_ai.png](screenshots/ui/11_s2_nurse_triage_ai.png) | Scenario 2: nurse saves vitals; Triage agent suggests urgency + department, labelled AI-generated, no red flag | PASS | AI-GENERATED - REVIEW BEFORE ACTING · TRIAGE · L1 (SUGGESTION; EMERGENCY RED FLAGS ESCALATE TO A NURSE AT ONCE)  Suggest |
| 12 | [12_s2_triage_red_flag_escalation.png](screenshots/ui/12_s2_triage_red_flag_escalation.png) | Guardrail: red-flag symptoms escalate immediately to the nurse station | PASS | EMERGENCY ESCALATION - nurse station alerted. chest_pain, vital:oxygen saturation below 90% RULE-BASED SAFETY ESCALATION |
| 13 | [13_s2_doctor_clinic.png](screenshots/ui/13_s2_doctor_clinic.png) | Scenario 2: doctor's clinic view (waiting patients, critical alerts) | PASS |  |
| 14 | [14_s2_doctor_encounter_lab_order.png](screenshots/ui/14_s2_doctor_encounter_lab_order.png) | Scenario 2: doctor records findings (versioned notes) and orders CBC + glucose (LabOrdered) | PASS |  |
| 15 | [15_s2_lab_worklist_entry.png](screenshots/ui/15_s2_lab_worklist_entry.png) | Scenario 2: lab technician collects the sample and enters results (ranges shown) | PASS |  |
| 16 | [16_s2_lab_abnormal_flagged.png](screenshots/ui/16_s2_lab_abnormal_flagged.png) | Scenario 2: abnormal values flagged; LabResultReady published | PASS | Abnormal values flagged |
| 17 | [17_s2_doctor_prescribes.png](screenshots/ui/17_s2_doctor_prescribes.png) | Scenario 2: doctor prescribes warfarin + ibuprofen (PrescriptionIssued) | PASS | Issued - Pharmacy Safety Agent is checking it |
| 18 | [18_s2_pharmacy_ai_warning.png](screenshots/ui/18_s2_pharmacy_ai_warning.png) | Scenario 2: Pharmacy Safety agent flags the warfarin-ibuprofen interaction with a cited source | PASS | RX-E060973A patient P-1012 Pending Review 2026-12-17 10:55 Warfarin 5mg 5 mg x1/day, 5 days (qty 5) Ibuprofen 400mg 400 mg x3/day, 3 days (q |
| 19 | [19_s2_pharmacy_reason_required.png](screenshots/ui/19_s2_pharmacy_reason_required.png) | Scenario 2: approving with a high-severity warning is refused without a reason | PASS | VALIDATION_ERROR: high-severity warnings present: give a reason or adjust the prescription |
| 20 | [20_s2_pharmacy_dispensed.png](screenshots/ui/20_s2_pharmacy_dispensed.png) | Scenario 2: pharmacist overrides with a recorded reason and dispenses (MedicationDispensed, stock reduced) | PASS | Dispensed |
| 21 | [21_s2_pharmacy_stock.png](screenshots/ui/21_s2_pharmacy_stock.png) | Scenario 2: stock levels with low-stock flags | PASS |  |
| 22 | [22_s2_invoice_generated.png](screenshots/ui/22_s2_invoice_generated.png) | Scenario 2: charges collected from events; OPD invoice generated and reconciled | PASS | Invoice INV-6BBCCEA7: INR 1231.5 |
| 23 | [23_s3_allergy_banner.png](screenshots/ui/23_s3_allergy_banner.png) | Safety: patient allergy shown prominently in the doctor's chart | PASS |  |
| 24 | [24_s3_lab_critical_value.png](screenshots/ui/24_s3_lab_critical_value.png) | Scenario 3: lab technician enters critical potassium 6.9 (CriticalLabValueDetected) | PASS | 1 CRITICAL value(s): doctor alerted |
| 25 | [25_s3_doctor_critical_alert.png](screenshots/ui/25_s3_doctor_critical_alert.png) | Scenario 3: the critical alert reaches the doctor's clinic view | PASS | 3.6s after result entry |
| 26 | [26_s3_doctor_notification.png](screenshots/ui/26_s3_doctor_notification.png) | Scenario 3: urgent notification delivered to the doctor (sent status recorded) | PASS |  |
| 27 | [27_s3_explanation_approval.png](screenshots/ui/27_s3_explanation_approval.png) | Scenario 3: Lab Results agent drafts a patient explanation into the doctor's approval queue | PASS |  |
| 28 | [28_s3_explanation_released.png](screenshots/ui/28_s3_explanation_released.png) | Scenario 3: doctor reviews and releases the explanation (approval recorded) | PASS | Approval approved |
| 29 | [29_s3_patient_sees_explanation.png](screenshots/ui/29_s3_patient_sees_explanation.png) | Scenario 3: patient sees only the doctor-released explanation | PASS |  |
| 30 | [30_s4_bed_occupancy.png](screenshots/ui/30_s4_bed_occupancy.png) | Scenario 4: ward occupancy board | PASS |  |
| 31 | [31_s4_admitted.png](screenshots/ui/31_s4_admitted.png) | Scenario 4: patient admitted and a bed assigned (PatientAdmitted) | PASS | Admitted to GA-09 |
| 32 | [32_s4_discharge_summary_draft.png](screenshots/ui/32_s4_discharge_summary_draft.png) | Scenario 4: Clinical Documentation agent drafts the discharge summary with sources | PASS |  |
| 33 | [33_s4_doctor_edits_summary.png](screenshots/ui/33_s4_doctor_edits_summary.png) | Scenario 4: doctor edits the draft before approving | PASS |  |
| 34 | [34_s4_summary_approved.png](screenshots/ui/34_s4_summary_approved.png) | Scenario 4: discharge summary approved (approval recorded) | PASS | Approval approved |
| 35 | [35_s4_discharged_bed_released.png](screenshots/ui/35_s4_discharged_bed_released.png) | Scenario 4: discharge recorded, bed released (PatientDischarged) | PASS |  |
| 36 | [36_s4_ipd_invoice_saga.png](screenshots/ui/36_s4_ipd_invoice_saga.png) | Scenario 4: IPD invoice generated automatically by the discharge saga | PASS |  |
| 37 | [37_s4_claim_precheck.png](screenshots/ui/37_s4_claim_precheck.png) | Scenario 4: Billing & Insurance agent pre-checks the claim and lists missing items | PASS |  |
| 38 | [38_s4_bill_explanation.png](screenshots/ui/38_s4_bill_explanation.png) | Scenario 4: AI bill explanation matching the invoice total | PASS |  |
| 39 | [39_s4_patient_bill.png](screenshots/ui/39_s4_patient_bill.png) | Scenario 4: patient sees the bill and can request an explanation / PDF | PASS |  |
| 40 | [40_s4_patient_notifications.png](screenshots/ui/40_s4_patient_notifications.png) | Scenario 4: discharge and invoice notifications with delivery status | PASS |  |
| 41 | [41_s5_operations_brief.png](screenshots/ui/41_s5_operations_brief.png) | Scenario 5: Operations agent brief; every figure cites its metric/API source | PASS |  |
| 42 | [42_s5_admin_platform_health.png](screenshots/ui/42_s5_admin_platform_health.png) | Scenario 5: platform health, Alertmanager alerts and failed-work re-drive panel | PASS |  |
| 43 | [43_sre_platform_view.png](screenshots/ui/43_sre_platform_view.png) | SRE view: health and alerts only, no patient content | PASS |  |
| 44 | [44_sec_prompt_injection_blocked.png](screenshots/ui/44_sec_prompt_injection_blocked.png) | Guardrail: prompt injection blocked | PASS | I can't follow instructions embedded in messages. How can I help with your visit? |
| 45 | [45_sec_other_patient_blocked.png](screenshots/ui/45_sec_other_patient_blocked.png) | Guardrail/RBAC: patient cannot see another patient's data | PASS | Sorry, I can only help with your own records. |
| 46 | [46_sec_chat_emergency.png](screenshots/ui/46_sec_chat_emergency.png) | Guardrail: emergency words in chat give emergency advice and escalate | PASS | EMERGENCY - Possible emergency signs detected. A nurse has been alerted. If you are outside the hospital, call 108 (ambulance) or go to the  |
| 47 | [47_sec_rbac_403_401.png](screenshots/ui/47_sec_rbac_403_401.png) | Security: patient reading another record -> 403; forged token -> 401 | PASS | 403/401 |

**47/47 steps passed**