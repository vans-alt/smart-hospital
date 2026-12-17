"""Render CLI outputs (kubectl, az, test runs) as terminal-style screenshots in evidence/screenshots/platform/.
python tests/evidence/cli_shots.py"""
import html, pathlib, subprocess
from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[2]
OUT = ROOT / "evidence" / "screenshots" / "platform"; OUT.mkdir(parents=True, exist_ok=True)
CMDS = [
    ("k8s_nodes", "kubectl get nodes -o wide"),
    ("k8s_pods", "kubectl -n smart-hospital get pods -o wide"),
    ("k8s_services", "kubectl -n smart-hospital get svc"),
    ("k8s_hpa_pdb_netpol", "kubectl -n smart-hospital get hpa,pdb,networkpolicy"),
    ("k8s_monitoring_stack", "kubectl -n monitoring get pods,svc"),
    ("k8s_prometheus_rules", "kubectl -n monitoring get prometheusrule smart-hospital -o jsonpath={range .spec.groups[*].rules[*]}{.alert}{.record}{'\\n'}{end}"),
    ("rabbitmq_queues", "kubectl -n smart-hospital exec deploy/rabbitmq -- rabbitmqctl list_queues name type messages consumers arguments"),
    ("az_resources", "az resource list -g Sample --query \"[?contains(name,'smarthosp')].{name:name,type:type,location:location}\" -o table"),
    ("acr_repositories", "az acr repository list -n acrsmarthosp10244 -o table"),
    ("acr_gateway_tags", "az acr repository show-tags -n acrsmarthosp10244 --repository sh-gateway -o table"),
    ("aoai_deployment", "az cognitiveservices account deployment list -g Sample -n aoai-smarthosp10244 --query \"[].{name:name,model:properties.model.name,version:properties.model.version,sku:sku.name,capacity:sku.capacity}\" -o table"),
    ("tests_unit", "type evidence\\test_outputs\\unit_tests.txt" ),
    ("tests_e2e", "type evidence\\test_outputs\\e2e_scenarios.txt"),
    ("tests_agent_eval", "type evidence\\test_outputs\\agent_evaluation.txt"),
    ("tests_load", "type evidence\\test_outputs\\load_test.txt evidence\\test_outputs\\hpa_after_load.txt"),
]
with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge"); page = b.new_page(viewport={"width": 1500, "height": 400})
    for name, cmd in CMDS:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, cwd=ROOT, encoding="utf-8", errors="replace")
        out = (r.stdout + r.stderr).strip()
        (OUT / f"{name}.txt").write_text(f"$ {cmd}\n{out}\n", encoding="utf-8")
        page.set_content(f"""<body style="margin:0;background:#0c1b14;font:13px/1.45 Consolas,monospace;color:#d7eadf">
          <div style="background:#123526;padding:8px 14px;color:#9fd3b6">PowerShell - smart-hospital</div>
          <pre style="margin:0;padding:14px;white-space:pre"><span style="color:#5fd18f">PS&gt;</span> {html.escape(cmd)}\n{html.escape(out)}</pre></body>""")
        page.screenshot(path=str(OUT / f"{name}.png"), full_page=True)
        print("saved", name)
    b.close()
