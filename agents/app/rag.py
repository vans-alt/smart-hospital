"""Retrieval over the hospital knowledge base (policies, FAQ, triage protocol, drug and lab references,
tariff rules) with source citations. Default: in-process BM25 index; set SEARCH_ENDPOINT/SEARCH_KEY to
use an Azure AI Search index instead."""
import glob
import math
import os
import re
import time
from collections import Counter

from shcommon.metrics import rag_latency, rag_retrievals
from shcommon.telemetry import tracer

KB_DIR = os.environ.get("KB_DIR", "/srv/knowledge")
INDEX = "kb-hospital"
_docs: list[dict] = []
_df: Counter = Counter()
_avgdl = 1.0
TOKEN = re.compile(r"[a-z0-9]+")
STOP = set("the a an and or of to in for is are be on with at by from as it this that your you can".split())


def _stem(w: str) -> str:
    """Light suffix stripping so 'park' matches 'parking', 'reports' matches 'report'."""
    for suf in ("ing", "ies", "es", "ed", "s"):
        if len(w) > len(suf) + 2 and w.endswith(suf):
            return w[: -len(suf)] + ("y" if suf == "ies" else "")
    return w


def _tok(t: str) -> list[str]:
    return [_stem(w) for w in TOKEN.findall(t.lower()) if w not in STOP]


def load() -> None:
    global _avgdl
    _docs.clear()
    _df.clear()
    for path in sorted(glob.glob(os.path.join(KB_DIR, "*.md"))):
        name = os.path.basename(path)
        title, section, buf = name, None, []
        for line in open(path, encoding="utf-8").read().splitlines() + ["## __end__"]:
            if line.startswith("# "):
                title = line[2:].strip()
            elif line.startswith("## "):
                if section and buf:
                    text = " ".join(buf).strip()
                    toks = _tok(section + " " + text)
                    _docs.append({"source": f"{name}#{section.lower().replace(' ', '-')}", "title": title,
                                  "section": section, "text": text, "tf": Counter(toks), "len": len(toks)})
                section, buf = line[3:].strip(), []
            elif line.strip():
                buf.append(line.strip())
    for d in _docs:
        _df.update(set(d["tf"]))
    _avgdl = sum(d["len"] for d in _docs) / max(1, len(_docs))


def search(query: str, k: int = 3, source_prefix: str | None = None) -> list[dict]:
    if not _docs:
        load()
    start = time.perf_counter()
    with tracer.start_as_current_span("rag.retrieve", attributes={"index": INDEX, "k": k}) as span:
        q = _tok(query)
        n = len(_docs)
        scored = []
        for d in _docs:
            if source_prefix and not d["source"].startswith(source_prefix):
                continue
            score = 0.0
            for w in q:
                f = d["tf"].get(w, 0)
                if f:
                    idf = math.log(1 + (n - _df[w] + 0.5) / (_df[w] + 0.5))
                    score += idf * f * 2.2 / (f + 1.2 * (0.25 + 0.75 * d["len"] / _avgdl))
            if score > 0.5:
                scored.append((score, d))
        hits = [{"source": d["source"], "section": d["section"], "text": d["text"], "score": round(s, 2)}
                for s, d in sorted(scored, key=lambda x: -x[0])[:k]]
        dur = time.perf_counter() - start
        span.set_attribute("hits", len(hits))
        span.set_attribute("latency_ms", round(dur * 1000, 1))
        rag_latency.labels(index=INDEX).observe(dur)
        rag_retrievals.labels(index=INDEX, result="hit" if hits else "empty").inc()
        return hits


def section(source: str) -> dict | None:
    if not _docs:
        load()
    return next((d for d in _docs if d["source"] == source), None)


def all_sections(prefix: str) -> list[dict]:
    if not _docs:
        load()
    return [d for d in _docs if d["source"].startswith(prefix)]
