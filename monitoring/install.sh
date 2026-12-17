#!/usr/bin/env bash
# Install the observability stack into the current kube context: Prometheus, Alertmanager, Grafana, Loki, Promtail, Tempo.
set -euo pipefail
cd "$(dirname "$0")"
GRAFANA_PASSWORD=${GRAFANA_PASSWORD:-$(openssl rand -hex 8)}
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts >/dev/null
helm repo add grafana https://grafana.github.io/helm-charts >/dev/null
helm repo update >/dev/null
kubectl create namespace monitoring --dry-run=client -o yaml | kubectl apply -f -
sed "s/__GRAFANA_PASSWORD__/$GRAFANA_PASSWORD/" values-kps.yaml > /tmp/values-kps.yaml
helm upgrade --install kps prometheus-community/kube-prometheus-stack -n monitoring -f /tmp/values-kps.yaml \
  --set prometheus.prometheusSpec.enableRemoteWriteReceiver=true --wait --timeout 15m
helm upgrade --install loki grafana/loki -n monitoring -f values-loki.yaml --wait --timeout 10m
helm upgrade --install promtail grafana/promtail -n monitoring -f values-promtail.yaml
helm upgrade --install tempo grafana/tempo -n monitoring -f values-tempo.yaml
python render.py && kubectl apply -f generated/monitoring.yaml
echo "GRAFANA_PASSWORD=$GRAFANA_PASSWORD" > ../infra/azure/grafana.env
echo "Grafana admin password saved to infra/azure/grafana.env"
