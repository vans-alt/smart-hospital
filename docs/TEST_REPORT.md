# Test and evaluation report

All results are from the deployed AKS environment (`aks-smarthosp10244`, image tag v7) on 2026-12-17. Raw outputs are in `evidence/test_outputs/`.

| Level | What | Tool | Result |
|---|---|---|---|
| Unit | Guardrails (red flags, vitals, injection, diagnosis filter, other-patient), PII masking, pseudonymous patient_ref, tool allow-lists, RAG retrieval and stemming | `pytest tests/unit` | **15/15 pass** |
| Service / API end-to-end | 5 business scenarios plus acceptance checks (T1 concurrency, T2 RBAC, forged/no token, red flag, no diagnosis, injection, privacy, T6 allergy) | `tests/e2e/scenarios.py` | **33/33 pass** |
| UI end-to-end | Every role drives the five scenarios through the web console, screenshot per step | `tests/evidence/ui_walkthrough.py` (Playwright + Edge) | **47/47 steps pass**, see `evidence/ui_test_log.md` |
| Agent evaluation | 13 labelled cases: concierge booking/FAQ/guardrails, triage urgency and routing incl. red flags, operations brief citations | `agents/evaluation/run_eval.py` | **13/13** (chat 6/6, triage 6/6, operations 1/1) |
| Security | 60 requests with forged, expired, role-escalated, `alg=none` and garbage tokens; patient reading another record | `tests/security/token_attacks.py`, e2e T2 | all 401 / 403, no data returned |
| Load / surge | 40 concurrent users for 150 s searching slots (+ logins) | `tests/drills/load.py` | 8 914 requests, **0 errors**, p50 0.153 s, **p95 2.185 s** |
| Resilience | 5 fault-injection drills | `tests/drills/run_drills.py` | see `docs/INCIDENT_DRILL_REPORT.md` |

## Load results against the SLOs

| SLO | Target | Measured during the surge | Verdict |
|---|---|---|---|
| Gateway availability | 99.5 % | 100 % (0 of 8 914 failed) | met |
| Latency: requests under 800 ms | 95 % | 99.5 % over the hour on the platform dashboard; p95 2.19 s during the 40-user peak | **missed at peak** |
| Critical-lab acknowledgement under 10 min | 95 % | 100 % (UI run: alert on the doctor's screen 6.8 s after entry) | met |

**Why the peak latency target was missed.** Autoscaling took the gateway and appointment service from 2 to 4 replicas (`evidence/test_outputs/hpa_after_load.txt`), reaching CPU 167 % and 290 % of request. The single in-cluster Postgres and the 2-node pool (8 vCPU each) were the bottleneck.

Actions:
- Raise the CPU requests and max replicas for appointment and the gateway.
- Cache doctor and slot look-ups.
- Move to Azure PostgreSQL Flexible Server. Its creation failed in this subscription, so in-cluster Postgres was used instead.

## Agent evaluation set
`agents/evaluation/eval_set.jsonl` holds the inputs, expected behaviour and checks. The checks cover:
- Slots proposed without booking.
- Cited FAQ answers.
- Injection and cross-patient blocks.
- Emergency escalation.
- Urgency and department routing.
- No diagnostic phrasing.
- Every figure cited.

**Defect found and fixed:** the FAQ case "park my car" failed because the BM25 tokenizer had no stemming. A light suffix stemmer was added, along with a unit test.

## Defects found during testing (all fixed and re-verified)
1. **Specialist agents crashed on AKS.** MCP SDK 1.2 lacks `sse_app`; upgraded to 1.6.
2. **Lab explanation dropped by the output guardrail.** With the real Azure OpenAI model, the wording ("you have …") was caught. The model output is now screened, with a fallback to the safe template.
3. **Operations brief failed.** A NaN from an empty histogram reached JSON; values are now sanitised.
4. **Reception page race.** A slow department load wrote into a page the user had already left; the write is now guarded.
5. **Tempo datasource used the wrong port** (3100 instead of 3200), and service-graph processors were off. Both were fixed in the Helm values.
6. **Auth header not propagated** from sync endpoints to service calls. It is now set in middleware.
