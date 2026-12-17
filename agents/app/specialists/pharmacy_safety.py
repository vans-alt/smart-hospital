"""Pharmacy Safety Agent (AG-5): interaction, allergy, dose and stock checks against the knowledge
base, each warning citing its source. L1 - the pharmacist approves or overrides with a reason."""
import re

from .. import rag
from ..base import Agent
from ..tools import call_tool

ALLERGY_CLASSES = {"penicillin": ["amoxicillin", "penicillin", "ampicillin"],
                   "aspirin": ["ibuprofen", "aspirin", "diclofenac", "naproxen"],
                   "nsaid": ["ibuprofen", "aspirin", "diclofenac", "naproxen"],
                   "ibuprofen": ["ibuprofen", "diclofenac", "naproxen"],
                   "sulfa": ["sulfamethoxazole"]}


def _interactions() -> list[dict]:
    out = []
    for d in rag.all_sections("drug_interactions"):
        if "+" in d["section"]:
            a, b = [x.strip().lower() for x in d["section"].split("+")]
            sev = re.search(r"Severity:\s*(\w+)", d["text"])
            out.append({"a": a, "b": b, "severity": sev.group(1).lower() if sev else "moderate",
                        "text": re.sub(r"Severity:\s*\w+\.\s*", "", d["text"]), "source": d["source"]})
    return out


def _generic(name: str) -> str:
    return re.sub(r"\s*\d.*$", "", name or "").strip().lower()


class PharmacySafety(Agent):
    name = "pharmacy_safety"
    description = "Checks prescriptions for interactions, allergy conflicts, dose limits and stock, with cited sources."
    autonomy = "L1 (warnings; pharmacist approves or overrides with a reason)"

    def handle(self, task: dict, token: str, user) -> dict:
        rid = task.get("prescription_id") or (task.get("data") or {}).get("prescription_id")
        from shcommon.errors import NotFound
        for attempt in range(6):  # the pharmacy queue is filled from the same event; tolerate a short lag
            try:
                rx = call_tool(self.name, "get_prescription", token, prescription_id=rid)
                break
            except Exception as exc:
                if attempt == 5 or getattr(exc, "status", 0) != 404:
                    raise
                import time
                time.sleep(1)
        allergies = call_tool(self.name, "get_allergies", token, patient_id=rx["patient_id"])
        items = rx["items"]
        names = {_generic(i["name"]): i for i in items}
        warnings = []
        for it in _interactions():
            if it["a"] in names and it["b"] in names:
                warnings.append({"type": "interaction", "severity": it["severity"], "drugs": [it["a"], it["b"]],
                                 "message": f"{it['a'].title()} + {it['b']}: {it['text']}", "source": it["source"]})
        for a in allergies:
            sub = a["substance"].lower()
            klass = next((v for k, v in ALLERGY_CLASSES.items() if k in sub), [sub])
            for g in names:
                if any(c in g for c in klass):
                    warnings.append({"type": "allergy", "severity": "high", "drugs": [g],
                                     "message": f"Patient has a recorded {a['substance']} allergy ({a['reaction']}); {g} may cross-react.",
                                     "source": "drug_interactions.md#allergy-cross-reactivity"})
        for it in items:
            try:
                stock = call_tool(self.name, "check_stock", token, drug_id=it["drug_id"])
            except Exception:
                continue
            mg = it.get("dose_mg") or stock["strength_mg"]
            daily = float(mg) * int(it.get("frequency_per_day", 1))
            if daily > stock["max_daily_mg"]:
                warnings.append({"type": "dose", "severity": "high", "drugs": [_generic(it["name"])],
                                 "message": f"{it['name']}: {daily:g} mg/day exceeds the maximum {stock['max_daily_mg']:g} mg/day.",
                                 "source": "drug_interactions.md#maximum-daily-doses-(adults)"})
            if stock["stock"] < int(it.get("qty", 1)):
                warnings.append({"type": "stock", "severity": "moderate", "drugs": [_generic(it["name"])],
                                 "message": f"{it['name']}: {it.get('qty')} needed, only {stock['stock']} in stock.",
                                 "source": "pharmacy-service /v1/stock"})
        call_tool(self.name, "save_pharmacy_warnings", token, prescription_id=rid, warnings=warnings)
        summary = "; ".join(f"[{w['severity'].upper()}] {w['message']}" for w in warnings) or "No interaction, allergy, dose or stock issues found."
        return {"reply": f"Safety check for {rid}: {summary}", "data": {"prescription_id": rid, "warnings": warnings},
                "citations": sorted({w["source"] for w in warnings})}
