# Knowledge-base sources (RAG)

All documents are **synthetic**, written for this training project. They are not clinical guidance.

They are indexed by `agents/app/rag.py` (BM25, one chunk per `##` section). Citations look like `file.md#section-slug`.

| File | Content | Used by |
|---|---|---|
| hospital_faq.md | Timings, visiting hours, parking, payments, records requests | Concierge |
| triage_protocol.md | Red flags, urgency levels, symptom-to-department routing | Triage |
| drug_interactions.md | Interaction pairs, allergy classes, max daily doses | Pharmacy Safety |
| lab_reference.md | Reference and critical ranges, plain-language test descriptions | Lab Results |
| tariff_and_claim_rules.md | Tariffs, insurer limits, required claim documents, ICD-10 rules | Billing & Insurance |

To update the knowledge base, edit the markdown and redeploy the agents image (the Dockerfile copies `data/knowledge` to `/srv/knowledge`). The index is rebuilt at start-up.
