#!/usr/bin/env bash
# Render and apply the platform to the current AKS context, then print the public URLs.
set -euo pipefail
cd "$(dirname "$0")/.."
source infra/azure/.env
export TAG=${TAG:-v7}
python k8s/render.py
kubectl apply -f k8s/generated/platform.yaml
for d in $(kubectl -n smart-hospital get deploy -o name); do kubectl -n smart-hospital rollout status "$d" --timeout=300s || true; done
GW=$(kubectl -n smart-hospital get svc gateway -o jsonpath='{.status.loadBalancer.ingress[0].ip}')
GF=$(kubectl -n monitoring get svc kps-grafana -o jsonpath='{.status.loadBalancer.ingress[0].ip}' 2>/dev/null || true)
echo "App:     http://$GW/"
[ -n "$GF" ] && echo "Grafana: http://$GF/"
