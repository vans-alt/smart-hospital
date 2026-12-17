"""Billing and Insurance Agent (AG-6): claim pre-checks and plain-language bill explanations that use
ONLY invoice data (figures are copied, never generated). L2 - the officer approves claim submission."""
from ..base import Agent
from ..tools import call_tool

CAT = {"consultation": "doctor consultations", "lab": "laboratory tests", "pharmacy": "medicines", "bed": "room / bed charges",
       "other": "registration and other fees"}


def explain(inv: dict) -> str:
    lines = [f"Your bill {inv['id']} comes to INR {inv['total']:.2f}."]
    for cat, amount in inv["subtotals"].items():
        items = [i for i in inv["items"] if i["category"] == cat]
        detail = ", ".join(f"{i['description']} (INR {i['amount']:.2f})" for i in items[:6])
        lines.append(f"- {CAT.get(cat, cat)}: INR {amount:.2f} - {detail}{' and more' if len(items) > 6 else ''}.")
    if inv["paid"]:
        lines.append(f"You have paid INR {inv['paid']:.2f}; the balance is INR {inv['balance']:.2f}.")
    else:
        lines.append(f"Nothing has been paid yet; the balance is INR {inv['balance']:.2f}.")
    lines.append("If anything looks wrong, please contact the billing desk.")
    return "\n".join(lines)


class BillingInsurance(Agent):
    name = "billing_insurance"
    description = "Pre-checks insurance claims against claim rules and explains bills in plain language using invoice data only."
    autonomy = "L2 (officer approves claim submission)"

    def handle(self, task: dict, token: str, user) -> dict:
        inv = call_tool(self.name, "get_invoice", token, invoice_id=task["invoice_id"])
        intent = task.get("intent", "precheck")
        text = explain(inv)
        if intent == "explain":
            return {"reply": text, "data": {"invoice": inv}, "citations": [f"BILLING:{inv['id']}"]}
        insurer = task.get("insurer")
        if not insurer:
            try:
                insurer = call_tool(self.name, "get_insurance", token, patient_id=inv["patient_id"]).get("insurance_provider")
            except Exception:
                insurer = None
        res = call_tool(self.name, "precheck_claim", token, invoice_id=inv["id"], insurer=insurer,
                        documents=task.get("documents", []), diagnosis_codes=task.get("diagnosis_codes", []))
        if res["findings"]:
            reply = f"Claim pre-check for {inv['id']} ({insurer or 'no insurer'}): {len(res['findings'])} issue(s) to fix before submission: " + \
                    "; ".join(f["item"] for f in res["findings"]) + "."
            return {"reply": reply, "data": {"precheck": res, "explanation": text}, "citations": ["tariff_and_claim_rules.md"]}
        return {"reply": f"Claim for {inv['id']} passes the pre-check. Submission is waiting for billing-officer approval.",
                "data": {"precheck": res, "explanation": text}, "citations": ["tariff_and_claim_rules.md"],
                "needs_approval": True,
                "approval": {"kind": "submit_claim", "role": "billing_officer", "title": f"Submit claim for {inv['id']} to {insurer}",
                             "payload": {"invoice_id": inv["id"], "insurer": insurer, "documents": task.get("documents", []),
                                         "diagnosis_codes": task.get("diagnosis_codes", [])}, "patient_id": inv["patient_id"]}}
