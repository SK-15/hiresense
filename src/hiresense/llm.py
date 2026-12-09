"""OpenAI-compatible LLM client with budget, JSON repair, retries and usage accounting.

Env: LLM_MODE=live|mock, LLM_BASE_URL, LLM_MODEL, LLM_API_KEY,
     LLM_PRICE_IN / LLM_PRICE_OUT (USD per 1M tokens, default 0), LLM_MAX_CALLS, LLM_MAX_TOKENS.
In mock mode, pass `handler(system, user) -> str` (used by tests and offline runs).
"""
from __future__ import annotations
import json, os, re, time
from dataclasses import dataclass, field

try:   # read keys from a local .env (git-ignored) if python-dotenv is installed
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


class BudgetExceeded(RuntimeError): ...
class LLMError(RuntimeError): ...


@dataclass
class Usage:
    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost: float = 0.0
    latencies_ms: list = field(default_factory=list)


def extract_json(text: str):
    """Parse model output into JSON: handles code fences and surrounding prose."""
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"\{.*\}|\[.*\]", text, re.S)
        if m:
            return json.loads(m.group(0))
        raise


class LLM:
    def __init__(self, mode=None, handler=None, max_calls=None, max_tokens=None, on_call=None):
        self.mode = mode or os.getenv("LLM_MODE", "live")
        self.handler = handler
        self.model = os.getenv("LLM_MODEL", "gpt-4o-mini")
        self.max_calls = max_calls if max_calls is not None else int(os.getenv("LLM_MAX_CALLS", "60"))
        self.max_tokens = max_tokens if max_tokens is not None else int(os.getenv("LLM_MAX_TOKENS", "200000"))
        self.p_in, self.p_out = float(os.getenv("LLM_PRICE_IN", "0")), float(os.getenv("LLM_PRICE_OUT", "0"))
        self.usage = Usage()
        self.on_call = on_call  # trace hook(dict)
        self._client = None
        self.fail_streak, self.fail_limit = 0, int(os.getenv("LLM_FAIL_LIMIT", "2"))  # circuit breaker: stop paying for a broken model

    def _raw(self, system, user):
        if self.mode == "mock":
            if not self.handler:
                raise LLMError("mock mode without handler")
            out = self.handler(system, user)
            return out, len(system + user) // 4, len(out) // 4
        if self._client is None:
            from openai import OpenAI
            self._client = OpenAI(base_url=os.getenv("LLM_BASE_URL"), api_key=os.getenv("LLM_API_KEY") or "missing")
        r = self._client.chat.completions.create(model=self.model, temperature=0,
                                                 messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        u = r.usage
        return r.choices[0].message.content, getattr(u, "prompt_tokens", 0), getattr(u, "completion_tokens", 0)

    def chat_json(self, system: str, user: str, validate=None, retries: int = 2, purpose: str = ""):
        """Returns parsed+validated JSON. Retries on malformed output or failed validation."""
        if self.fail_streak >= self.fail_limit:
            raise LLMError("circuit open: model repeatedly returned unusable output")
        last = None
        for attempt in range(retries + 1):
            if self.usage.calls >= self.max_calls or self.usage.tokens_in + self.usage.tokens_out >= self.max_tokens:
                raise BudgetExceeded(f"calls={self.usage.calls} tokens={self.usage.tokens_in + self.usage.tokens_out}")
            t = time.perf_counter()
            try:
                out, ti, to = self._raw(system, user if attempt == 0 else user + "\n\nReturn ONLY valid JSON matching the schema.")
            except BudgetExceeded:
                raise
            except Exception as e:  # network / provider error: counted, retried with backoff
                last = e; time.sleep(min(2 ** attempt * 0.2, 2)); self.usage.calls += 1
                continue
            ms = (time.perf_counter() - t) * 1000
            u = self.usage
            u.calls += 1; u.tokens_in += ti; u.tokens_out += to; u.latencies_ms.append(ms)
            call_cost = ti * self.p_in / 1e6 + to * self.p_out / 1e6
            u.cost += call_cost
            ok, data = True, None
            try:
                data = extract_json(out)
                if validate: validate(data)
            except Exception as e:
                ok, last = False, e
            if self.on_call:
                self.on_call({"purpose": purpose, "attempt": attempt, "ok": ok, "tokens_in": ti, "tokens_out": to, "cost": call_cost, "ms": round(ms, 1)})
            if ok:
                self.fail_streak = 0
                return data
        self.fail_streak += 1
        raise LLMError(f"no valid JSON after {retries + 1} attempts: {last}")
