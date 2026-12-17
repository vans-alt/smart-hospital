#!/usr/bin/env bash
# Topic + per-consumer subscriptions with SQL filters on the event_type application property.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
source "$HERE/.env"
TOPIC=hospital-events
az servicebus topic show -g "$RG" --namespace-name "$SB" -n $TOPIC -o none 2>/dev/null || \
  az servicebus topic create -g "$RG" --namespace-name "$SB" -n $TOPIC --default-message-time-to-live P7D -o none

declare -A SUBS=(
  [emr]="'PatientCheckedIn','LabResultReady','MedicationDispensed','PatientAdmitted','PatientDischarged'"
  [lab]="'LabOrdered'"
  [pharmacy]="'PrescriptionIssued'"
  [billing]="'PatientRegistered','EncounterClosed','LabResultReady','MedicationDispensed','PatientAdmitted','PatientDischarged'"
  [notification]="'PatientRegistered','AppointmentBooked','AppointmentRescheduled','AppointmentCancelled','LabResultReady','CriticalLabValueDetected','StockBelowReorderLevel','PatientAdmitted','PatientDischarged','InvoiceGenerated','PaymentReceived'"
  [doctor-staff]="'AppointmentBooked','AppointmentRescheduled','AppointmentCancelled'"
  [agents]="'CriticalLabValueDetected','LabResultReady','PrescriptionIssued','EncounterClosed','StockBelowReorderLevel','PatientCheckedIn','AppointmentBooked','PatientAdmitted','PatientDischarged'"
)
for s in "${!SUBS[@]}"; do
  if ! az servicebus topic subscription show -g "$RG" --namespace-name "$SB" --topic-name $TOPIC -n "$s" -o none 2>/dev/null; then
    az servicebus topic subscription create -g "$RG" --namespace-name "$SB" --topic-name $TOPIC -n "$s" \
      --max-delivery-count 5 --enable-dead-lettering-on-message-expiration true \
      --dead-letter-on-filter-exceptions true --lock-duration PT1M -o none
    az servicebus topic subscription rule delete -g "$RG" --namespace-name "$SB" --topic-name $TOPIC \
      --subscription-name "$s" -n '$Default' -o none 2>/dev/null || true
    az servicebus topic subscription rule create -g "$RG" --namespace-name "$SB" --topic-name $TOPIC \
      --subscription-name "$s" -n by-type --filter-sql-expression "event_type IN (${SUBS[$s]})" -o none
  fi
  echo "subscription $s ok"
done
