# Event catalogue

All events go to the RabbitMQ topic exchange `hospital-events` with the event type as routing key, written first to the producer's transactional **outbox**. Each subscriber has a quorum queue (`x-delivery-limit=5`) and a dead-letter queue `<subscriber>.dlq`. Consumers validate the envelope and skip already-processed `event_id`s.

## Envelope

| Field | Meaning |
|---|---|
| `event_id` | uuid hex, idempotency key |
| `event_type` | routing key |
| `event_version` | schema version |
| `occurred_at` | UTC ISO-8601 |
| `producer` | service name |
| `correlation_id` | joins logs across services |
| `traceparent` | W3C trace context, continues the trace in the consumer |
| `patient_ref` | HMAC pseudonym, never the patient id |
| `data` | type-specific payload |

## Events (examples captured from the deployed platform)

| Event | Producer | Version | data fields |
|---|---|---|---|
| `AppointmentBooked` | appointment-service | v1 | appointment_id, channel, department, doctor_id, patient_id, slot, slot_id |
| `CriticalLabValueDetected` | lab-service | v1 | alert_id, doctor_id, flag, order_id, patient_id, test, value |
| `EncounterClosed` | emr-service | v1 | department, doctor_id, encounter_id, kind, patient_id, services |
| `InvoiceGenerated` | billing-service | v1 | amount, invoice_id, kind, patient_id |
| `LabOrdered` | emr-service | v1 | doctor_id, encounter_id, order_id, patient_id, tests |
| `LabResultReady` | lab-service | v1 | abnormal, doctor_id, encounter_id, order_id, patient_id, result_ref, tests |
| `MedicationDispensed` | pharmacy-service | v1 | encounter_id, items, patient_id, prescription_id |
| `PatientAdmitted` | bed-ward-service | v1 | admission_id, admitted_at, bed_id, patient_id, rate_per_day, ward_id |
| `PatientCheckedIn` | appointment-service | v1 | appointment_id, channel, department, doctor_id, patient_id, slot, slot_id, time |
| `PatientDischarged` | bed-ward-service | v1 | admission_id, bed_id, days, patient_id, rate_per_day, ward_id |
| `PatientRegistered` | patient-service | v1 | patient_id |
| `PrescriptionIssued` | emr-service | v1 | doctor_id, encounter_id, items, patient_id, prescription_id |
| `StockBelowReorderLevel` | pharmacy-service | v1 | category, drug_id, level, reorder_level |

Schemas: `schemas/<Event>.schema.json` · examples: `examples/<Event>.json`. Versioning rule: add optional fields only; breaking changes get a new `event_version` and consumers accept both during migration.
