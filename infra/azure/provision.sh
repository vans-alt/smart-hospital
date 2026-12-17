#!/usr/bin/env bash
# Provision the Azure foundation for the Smart Hospital Platform.
# Idempotent: re-running reuses existing resources. Values are written to infra/azure/.env (git-ignored).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ENV_FILE="$HERE/.env"
[ -f "$ENV_FILE" ] && source "$ENV_FILE"

RG=${RG:-Sample}   # the only resource group this account owns
LOC=${LOC:-centralindia}
SUF=${SUF:-$RANDOM}
ACR=${ACR:-acrsmarthosp$SUF}
AKS=${AKS:-aks-smarthosp$SUF}
PG=${PG:-pg-smarthosp$SUF}
AOAI=${AOAI:-aoai-smarthosp$SUF}
AOAI_LOC=${AOAI_LOC:-$LOC}
NODE_SIZE=${NODE_SIZE:-Standard_D4s_v4}
NODE_COUNT=${NODE_COUNT:-2}
PG_PASSWORD=${PG_PASSWORD:-"Pg$(openssl rand -hex 12)!a"}

save() {
  cat > "$ENV_FILE" <<EOF
RG=$RG
LOC=$LOC
SUF=$SUF
ACR=$ACR
AKS=$AKS
PG=$PG
AOAI=$AOAI
AOAI_LOC=$AOAI_LOC
PG_PASSWORD='$PG_PASSWORD'
EOF
}
save
log() { echo "[$(date +%H:%M:%S)] $*"; }


log "Resource group $RG (resources placed in $LOC)"
az group show -n "$RG" -o none

log "Container registry $ACR"
az acr show -n "$ACR" -g "$RG" -o none 2>/dev/null || az acr create -g "$RG" -n "$ACR" --sku Basic -o none

# Messaging: Microsoft.ServiceBus is not registered on this subscription and this account cannot
# register it, so the platform runs RabbitMQ inside AKS (topic exchange + per-service queues + DLX).
# If Service Bus becomes available, run servicebus_topology.sh and set EVENT_BUS=servicebus.

log "AKS $AKS ($NODE_COUNT x $NODE_SIZE)"
if ! az aks show -g "$RG" -n "$AKS" -o none 2>/dev/null; then
  az aks create -g "$RG" -n "$AKS" -l "$LOC" \
    --node-count "$NODE_COUNT" --node-vm-size "$NODE_SIZE" \
    --enable-managed-identity --attach-acr "$ACR" \
    --generate-ssh-keys --tier free --network-plugin azure --network-plugin-mode overlay \
    -o none
fi
az aks get-credentials -g "$RG" -n "$AKS" --overwrite-existing

log "PostgreSQL flexible server $PG"
if ! az postgres flexible-server show -g "$RG" -n "$PG" -o none 2>/dev/null; then
  az postgres flexible-server create -g "$RG" -n "$PG" -l "$LOC" \
    --tier Burstable --sku-name Standard_B1ms --version 16 --storage-size 32 \
    --admin-user pgadmin --admin-password "$PG_PASSWORD" \
    --public-access 0.0.0.0 --yes -o none || echo "WARN: PostgreSQL create failed; the k8s manifests fall back to in-cluster Postgres"
fi

log "Azure OpenAI $AOAI ($AOAI_LOC)"
if ! az cognitiveservices account show -g "$RG" -n "$AOAI" -o none 2>/dev/null; then
  az cognitiveservices account create -g "$RG" -n "$AOAI" -l "$AOAI_LOC" --kind OpenAI --sku S0 \
    --custom-domain "$AOAI" -o none || echo "WARN: Azure OpenAI create failed; agents use rule-based fallback"
fi
az cognitiveservices account deployment create -g "$RG" -n "$AOAI" --deployment-name gpt-4o-mini \
  --model-name gpt-4o-mini --model-version 2024-07-18 --model-format OpenAI \
  --sku-name GlobalStandard --sku-capacity 30 -o none 2>/dev/null || echo "WARN: chat deployment not created"

log "Done. Settings in $ENV_FILE"
