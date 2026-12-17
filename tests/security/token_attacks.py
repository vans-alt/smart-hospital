"""Security drill (incident drill 4): 20 requests with forged / expired / tampered tokens.
Expected: every request 401, nothing returned, sh_auth_failures_total rises, AuthFailureSpike may fire.
python tests/security/token_attacks.py --base http://<gateway>"""
import argparse, base64, json, time
import httpx

ap = argparse.ArgumentParser(); ap.add_argument("--base", default="http://localhost:8088"); ap.add_argument("--n", type=int, default=20); a = ap.parse_args()
b64 = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
good = httpx.post(f"{a.base}/api/identity/v1/auth/login", json={"username": "patient1", "password": "Passw0rd!"}).json()["access_token"]
h, p, s = good.split(".")
claims = json.loads(base64.urlsafe_b64decode(p + "=="))
variants = {
    "forged_signature": f"{h}.{p}.{s[::-1]}",
    "expired": f"{h}.{b64({**claims, 'exp': int(time.time()) - 3600})}.{s}",
    "role_escalation": f"{h}.{b64({**claims, 'role': 'administrator'})}.{s}",
    "alg_none": f"{b64({'alg': 'none', 'typ': 'JWT'})}.{b64({**claims, 'role': 'administrator'})}.",
    "garbage": "not-a-token",
}
codes = {}
for i in range(a.n):
    name = list(variants)[i % len(variants)]
    r = httpx.get(f"{a.base}/api/patient/v1/patients/P-1002", headers={"authorization": "Bearer " + variants[name]})
    codes.setdefault(name, []).append(r.status_code)
    assert "first_name" not in r.text, f"DATA LEAKED via {name}"
print({k: sorted(set(v)) for k, v in codes.items()})
print("PASS: all rejected, no data returned" if all(c == 401 for v in codes.values() for c in v) else "FAIL")
