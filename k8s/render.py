"""Render the Kubernetes manifests for the whole platform into k8s/generated/.

Usage: python k8s/render.py   (reads infra/azure/.env and the repo .env)
Env overrides: REGISTRY, TAG, PG_HOST (Azure PostgreSQL flexible server; empty = in-cluster Postgres).
Everything is plain YAML so `kubectl apply -f k8s/generated/` works without helm.
"""
import json, os, pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "k8s" / "generated"


def load_env(p):
    env = {}
    if p.exists():
        for line in p.read_text().splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"')
    return env


E = {**load_env(ROOT / ".env"), **load_env(ROOT / "infra/azure/.env"), **os.environ}
NS = "smart-hospital"
REG = E.get("REGISTRY") or f"{E['ACR']}.azurecr.io"
TAG = E.get("TAG", "v7")
PG_HOST = E.get("PG_HOST", "")
PG_USER = E.get("PG_USER", "shadmin" if PG_HOST else "postgres")
PG_PASS = E["PG_PASSWORD"]
PG_ADDR = PG_HOST or "postgres"
SSL = "?sslmode=require" if PG_HOST else ""

SUBS = {
    "doctor-staff": "AppointmentBooked,AppointmentRescheduled,AppointmentCancelled",
    "emr": "PatientCheckedIn,LabResultReady,MedicationDispensed,PatientAdmitted,PatientDischarged",
    "lab": "LabOrdered",
    "pharmacy": "PrescriptionIssued",
    "billing": "PatientRegistered,EncounterClosed,LabResultReady,MedicationDispensed,PatientAdmitted,PatientDischarged",
    "notification": "PatientRegistered,AppointmentBooked,AppointmentRescheduled,AppointmentCancelled,LabResultReady,"
                    "CriticalLabValueDetected,StockBelowReorderLevel,PatientAdmitted,PatientDischarged,InvoiceGenerated,PaymentReceived",
    "orchestrator": "CriticalLabValueDetected,LabResultReady,PrescriptionIssued,EncounterClosed",
}
SERVICES = ["identity", "patient", "doctor-staff", "appointment", "emr", "lab", "pharmacy", "billing", "bed-ward", "notification"]
AGENTS = ["concierge", "triage", "clinical_docs", "lab_results", "pharmacy_safety", "billing_insurance", "operations"]
HPA = {"gateway": 4, "appointment": 4, "orchestrator": 3, "agent-concierge": 3}

docs = []


def add(*d):
    docs.extend(d)


def labels(name, tier):
    return {"app": name, "tier": tier, "app.kubernetes.io/part-of": "smart-hospital"}


def deployment(name, image, env, tier="service", replicas=1, cpu="100m", mem="192Mi", mem_lim="512Mi", port=8000, extra_spec=None):
    env_list = [{"name": k, "value": str(v)} for k, v in env.items()]
    env_list += [{"name": k, "valueFrom": {"secretKeyRef": {"name": "sh-secrets", "key": k}}}
                 for k in ("SERVICE_PASSWORD", "PATIENT_REF_HMAC_KEY")]
    if tier == "agent":
        env_list += [{"name": k, "valueFrom": {"secretKeyRef": {"name": "sh-secrets", "key": k, "optional": True}}} for k in ("AOAI_ENDPOINT", "AOAI_KEY")]
    probe = lambda path, delay: {"httpGet": {"path": path, "port": port}, "initialDelaySeconds": delay, "periodSeconds": 10, "timeoutSeconds": 3, "failureThreshold": 6}
    c = {"name": name, "image": image, "ports": [{"name": "http", "containerPort": port}], "env": env_list,
         "resources": {"requests": {"cpu": cpu, "memory": mem}, "limits": {"cpu": "1", "memory": mem_lim}},
         "readinessProbe": probe("/ready", 10), "livenessProbe": probe("/health", 30),
         "securityContext": {"runAsNonRoot": True, "allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]}}}
    spec = {"replicas": replicas, "selector": {"matchLabels": {"app": name}},
            "template": {"metadata": {"labels": labels(name, tier)}, "spec": {"containers": [c], **(extra_spec or {})}}}
    return [{"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": name, "namespace": NS, "labels": labels(name, tier)}, "spec": spec},
            {"apiVersion": "v1", "kind": "Service", "metadata": {"name": name, "namespace": NS, "labels": labels(name, tier)},
             "spec": {"selector": {"app": name}, "ports": [{"name": "http", "port": 8000, "targetPort": port}]}}]


def common_env(svc_name, db=None, sub=None):
    env = {"SERVICE_NAME": svc_name, "ENVIRONMENT": "aks", "EVENT_BUS": "rabbitmq",
           "RABBITMQ_URL": "amqp://sh:" + E.get("RABBIT_PASSWORD", PG_PASS) + "@rabbitmq:5672/",
           "IDENTITY_URL": "http://identity:8000", "SERVICE_USER": "svc-system", "LOG_LEVEL": "INFO",
           "OTEL_EXPORTER_OTLP_ENDPOINT": "http://tempo.monitoring:4318"}
    if db:
        env["DATABASE_URL"] = f"postgresql+psycopg://{PG_USER}:{PG_PASS}@{PG_ADDR}:5432/{db}{SSL}"
    if sub:
        env["SUBSCRIPTION_NAME"], env["SUBSCRIBE_TO"] = sub, SUBS[sub]
    return env


# ---- namespace, secrets
add({"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": NS, "labels": {"name": NS}}},
    {"apiVersion": "v1", "kind": "Secret", "metadata": {"name": "sh-secrets", "namespace": NS}, "type": "Opaque",
     "stringData": {k: E.get(k, "") for k in ("SERVICE_PASSWORD", "PATIENT_REF_HMAC_KEY", "AOAI_ENDPOINT", "AOAI_KEY")}})

# ---- data plane: Postgres (only when no Azure flexible server) and RabbitMQ
if not PG_HOST:
    add({"apiVersion": "apps/v1", "kind": "StatefulSet", "metadata": {"name": "postgres", "namespace": NS, "labels": labels("postgres", "data")},
         "spec": {"serviceName": "postgres", "replicas": 1, "selector": {"matchLabels": {"app": "postgres"}},
                  "template": {"metadata": {"labels": labels("postgres", "data")}, "spec": {"containers": [{
                      "name": "postgres", "image": "postgres:16-alpine", "ports": [{"containerPort": 5432}],
                      "env": [{"name": "POSTGRES_PASSWORD", "value": PG_PASS}, {"name": "PGDATA", "value": "/var/lib/postgresql/data/pg"}],
                      "args": ["-c", "max_connections=300"],
                      "resources": {"requests": {"cpu": "200m", "memory": "512Mi"}},
                      "volumeMounts": [{"name": "data", "mountPath": "/var/lib/postgresql/data"}]}]}},
                  "volumeClaimTemplates": [{"metadata": {"name": "data"}, "spec": {"accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": "10Gi"}}}}]}},
        {"apiVersion": "v1", "kind": "Service", "metadata": {"name": "postgres", "namespace": NS},
         "spec": {"selector": {"app": "postgres"}, "ports": [{"port": 5432}]}})

add({"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "rabbitmq", "namespace": NS, "labels": labels("rabbitmq", "data")},
     "spec": {"replicas": 1, "selector": {"matchLabels": {"app": "rabbitmq"}},
              "template": {"metadata": {"labels": labels("rabbitmq", "data")}, "spec": {"containers": [{
                  "name": "rabbitmq", "image": "rabbitmq:3.13-management",
                  "ports": [{"name": "amqp", "containerPort": 5672}, {"name": "mgmt", "containerPort": 15672}, {"name": "metrics", "containerPort": 15692}],
                  "env": [{"name": "RABBITMQ_DEFAULT_USER", "value": "sh"}, {"name": "RABBITMQ_DEFAULT_PASS", "value": E.get("RABBIT_PASSWORD", PG_PASS)},
                          {"name": "RABBITMQ_SERVER_ADDITIONAL_ERL_ARGS", "value": "-rabbitmq_prometheus return_per_object_metrics true"}],
                  "resources": {"requests": {"cpu": "200m", "memory": "512Mi"}},
                  "readinessProbe": {"exec": {"command": ["rabbitmq-diagnostics", "-q", "ping"]}, "initialDelaySeconds": 20, "periodSeconds": 15, "timeoutSeconds": 10}}]}}}},
    {"apiVersion": "v1", "kind": "Service", "metadata": {"name": "rabbitmq", "namespace": NS, "labels": labels("rabbitmq", "data")},
     "spec": {"selector": {"app": "rabbitmq"}, "ports": [{"name": "amqp", "port": 5672}, {"name": "mgmt", "port": 15672}, {"name": "metrics", "port": 15692}]}})

# ---- the 10 domain services
for s in SERVICES:
    db = s.replace("-", "_")
    add(*deployment(s, f"{REG}/sh-{s}:{TAG}", common_env(f"{s}-service", db, s if s in SUBS else None),
                    replicas=2 if s in ("identity", "appointment") else 1))

# ---- agents: orchestrator + one deployment per specialist (A2A over HTTP)
orch = common_env("orchestrator-agent", "agents", "orchestrator")
orch.update({"AGENT_NAME": "orchestrator", "CHAT_DEPLOYMENT": E.get("CHAT_DEPLOYMENT", "chat"),
             "PROMETHEUS_URL": "http://kps-prometheus.monitoring:9090", "KB_DIR": "/srv/knowledge"})
orch.update({f"A2A_{a.upper()}_URL": f"http://agent-{a.replace('_', '-')}:8000" for a in AGENTS})
add(*deployment("orchestrator", f"{REG}/sh-agents:{TAG}", orch, tier="agent", mem_lim="768Mi"))
for a in AGENTS:
    env = common_env(f"{a.replace('_', '-')}-agent")
    env.update({"AGENT_NAME": a, "CHAT_DEPLOYMENT": E.get("CHAT_DEPLOYMENT", "chat"), "PROMETHEUS_URL": "http://kps-prometheus.monitoring:9090", "KB_DIR": "/srv/knowledge"})
    add(*deployment(f"agent-{a.replace('_', '-')}", f"{REG}/sh-agents:{TAG}", env, tier="agent", cpu="50m", mem="160Mi"))

# ---- gateway (public entry point, also serves the web UI)
gw = common_env("api-gateway")
gw.update({"AGENTS_URL": "http://orchestrator:8000", "GRAFANA_PUBLIC_URL": E.get("GRAFANA_PUBLIC_URL", ""), "RATE_LIMIT_RPS": "30", "RATE_LIMIT_BURST": "60"})
gw_docs = deployment("gateway", f"{REG}/sh-gateway:{TAG}", gw, tier="edge", replicas=2)
gw_docs[1]["spec"]["type"] = "LoadBalancer"
gw_docs[1]["spec"]["ports"] = [{"name": "http", "port": 80, "targetPort": 8000}]
add(*gw_docs)
# in-cluster callers use gateway:8000 too
add({"apiVersion": "v1", "kind": "Service", "metadata": {"name": "gateway-internal", "namespace": NS, "labels": labels("gateway", "edge")},
     "spec": {"selector": {"app": "gateway"}, "ports": [{"name": "http", "port": 8000, "targetPort": 8000}]}})

# ---- autoscaling + disruption budgets
for name, mx in HPA.items():
    add({"apiVersion": "autoscaling/v2", "kind": "HorizontalPodAutoscaler", "metadata": {"name": name, "namespace": NS},
         "spec": {"scaleTargetRef": {"apiVersion": "apps/v1", "kind": "Deployment", "name": name}, "minReplicas": 2 if name in ("gateway", "appointment") else 1,
                  "maxReplicas": mx, "metrics": [{"type": "Resource", "resource": {"name": "cpu", "target": {"type": "Utilization", "averageUtilization": 70}}}]}})
for name in ("gateway", "identity", "appointment"):
    add({"apiVersion": "policy/v1", "kind": "PodDisruptionBudget", "metadata": {"name": name, "namespace": NS},
         "spec": {"minAvailable": 1, "selector": {"matchLabels": {"app": name}}}})

# ---- network policy: only same-namespace + monitoring may reach pods; gateway is public
add({"apiVersion": "networking.k8s.io/v1", "kind": "NetworkPolicy", "metadata": {"name": "default-deny-ingress", "namespace": NS},
     "spec": {"podSelector": {}, "policyTypes": ["Ingress"],
              "ingress": [{"from": [{"podSelector": {}}, {"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "monitoring"}}}]}]}},
    {"apiVersion": "networking.k8s.io/v1", "kind": "NetworkPolicy", "metadata": {"name": "gateway-public", "namespace": NS},
     "spec": {"podSelector": {"matchLabels": {"app": "gateway"}}, "policyTypes": ["Ingress"], "ingress": [{"ports": [{"port": 8000}]}]}})

# ---- scraping (Prometheus Operator CRDs, installed by kube-prometheus-stack)
add({"apiVersion": "monitoring.coreos.com/v1", "kind": "PodMonitor", "metadata": {"name": "smart-hospital", "namespace": NS, "labels": {"release": "kps"}},
     "spec": {"selector": {"matchLabels": {"app.kubernetes.io/part-of": "smart-hospital"}, "matchExpressions": [{"key": "tier", "operator": "NotIn", "values": ["data"]}]},
              "podMetricsEndpoints": [{"port": "http", "path": "/metrics", "interval": "15s", "honorLabels": True}]}},
    {"apiVersion": "monitoring.coreos.com/v1", "kind": "ServiceMonitor", "metadata": {"name": "rabbitmq", "namespace": NS, "labels": {"release": "kps"}},
     "spec": {"selector": {"matchLabels": {"app": "rabbitmq"}}, "endpoints": [{"port": "metrics", "interval": "15s"}]}})

OUT.mkdir(parents=True, exist_ok=True)
with open(OUT / "platform.yaml", "w") as f:
    # JSON is valid YAML; one document per object keeps kubectl diffs readable
    f.write("\n---\n".join(json.dumps(d, indent=1) for d in docs))
print(f"wrote {len(docs)} objects to {OUT/'platform.yaml'} (registry {REG}, tag {TAG}, postgres {'azure:' + PG_HOST if PG_HOST else 'in-cluster'})")
