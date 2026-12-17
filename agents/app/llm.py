"""Azure OpenAI client with token/cost metrics, per-agent daily budget, retries and a None fallback
(callers then use their rule-based path). Prompts and responses are never logged."""
import os
import threading
import time
from datetime import date

from shcommon.logging import log
from shcommon.metrics import llm_cost, llm_errors, llm_latency, llm_tokens
from shcommon.telemetry import tracer

ENDPOINT = os.environ.get("AOAI_ENDPOINT", "")
KEY = os.environ.get("AOAI_KEY", "")
DEPLOYMENT = os.environ.get("CHAT_DEPLOYMENT", "gpt-4o-mini")
API_VERSION = os.environ.get("AOAI_API_VERSION", "2024-10-21")
MAX_TOKENS = int(os.environ.get("MAX_TOKENS_PER_REQUEST", "600"))
DAILY_BUDGET = int(os.environ.get("DAILY_TOKEN_BUDGET", "200000"))
PRICE_IN, PRICE_OUT = 0.15 / 1e6, 0.60 / 1e6  # gpt-4o-mini list price (USD per token)

_client = None
_used: dict = {}
_lock = threading.Lock()


def enabled() -> bool:
    return bool(ENDPOINT and KEY)


def _get():
    global _client
    if _client is None:
        from openai import AzureOpenAI
        _client = AzureOpenAI(azure_endpoint=ENDPOINT, api_key=KEY, api_version=API_VERSION, timeout=20, max_retries=0)
    return _client


def chat(messages: list[dict], agent: str, temperature: float = 0.1, json_mode: bool = False) -> str | None:
    if not enabled():
        return None
    key = (agent, date.today())
    with _lock:
        if _used.get(key, 0) > DAILY_BUDGET:
            llm_errors.labels(code="budget").inc()
            return None
    with tracer.start_as_current_span("llm.call", attributes={"deployment": DEPLOYMENT, "agent": agent}) as span:
        for attempt in range(3):
            start = time.perf_counter()
            try:
                kw = {"response_format": {"type": "json_object"}} if json_mode else {}
                r = _get().chat.completions.create(model=DEPLOYMENT, messages=messages, temperature=temperature,
                                                   max_tokens=MAX_TOKENS, **kw)
                llm_latency.labels(deployment=DEPLOYMENT).observe(time.perf_counter() - start)
                u = r.usage
                if u:
                    llm_tokens.labels(deployment=DEPLOYMENT, kind="prompt", agent=agent).inc(u.prompt_tokens)
                    llm_tokens.labels(deployment=DEPLOYMENT, kind="completion", agent=agent).inc(u.completion_tokens)
                    llm_cost.labels(agent=agent).inc(u.prompt_tokens * PRICE_IN + u.completion_tokens * PRICE_OUT)
                    span.set_attribute("tokens_in", u.prompt_tokens)
                    span.set_attribute("tokens_out", u.completion_tokens)
                    with _lock:
                        _used[key] = _used.get(key, 0) + u.total_tokens
                return r.choices[0].message.content
            except Exception as exc:
                name = type(exc).__name__
                code = "429" if "RateLimit" in name else "timeout" if "Timeout" in name else \
                    "filter" if "content_filter" in str(exc) else "404" if "NotFound" in name else "error"
                llm_errors.labels(code=code).inc()
                log("llm.error", 40, error_code="LLM_RATE_LIMIT" if code == "429" else "LLM_ERROR", agent=agent, reason=code)
                span.set_attribute("error_code", code)
                if code in ("429", "timeout") and attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                return None
    return None
