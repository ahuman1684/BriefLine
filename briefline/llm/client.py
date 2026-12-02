"""One LLM wrapper for mock (offline fixtures), DeepSeek, Claude, Groq and Gemini.

DeepSeek exposes an Anthropic-compatible endpoint, so DeepSeek and Claude use the Anthropic SDK.
Groq and Gemini are called through their OpenAI-compatible chat endpoints (standard library only).
JSON comes back through a single tool per task with tool_choice "auto" (forced tool_choice is
rejected by some models), and every response is cached on disk keyed by a hash of the request.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

ROOT = Path(__file__).resolve().parents[2]

# USD per 1M tokens (input, output) - from the providers' pricing pages, Dec 2026
PRICES = {
    "deepseek-flash": (0.30, 1.20),
    "deepseek-v4-pro": (1.32, 3.96),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}
DEFAULT_MODELS = {"deepseek": "deepseek-flash", "anthropic": "claude-haiku-5-5", "mock": "mock",
                  "groq": "openai/gpt-oss-120b", "gemini": "gemini-3.5-flash-lite"}
BASE_URLS = {"deepseek": "https://api.deepseek.com/anthropic", "anthropic": None}
OPENAI_COMPAT = {"groq": ("https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY"),
                 "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", "GEMINI_API_KEY")}
VISION_DEFAULT = {"gemini": "gemini-3.5-flash-lite", "deepseek": "deepseek-flash", "anthropic": "claude-haiku-5-5"}
# Free-tier limits (requests per minute, requests per day) from the providers' consoles, Dec 2026.
# Calls are spaced to stay under RPM; a per-day counter stops cleanly before RPD.
RATE_LIMITS = {
    "gemini-3.5-flash-lite": (15, 500), "gemini-3.1-flash-lite": (15, 500), "gemini-3.8-flash": (5, 20),
    "gemini-flash-latest": (5, 20), "gemini-3.6-flash": (5, 20),
    "openai/gpt-oss-120b": (30, 1000), "openai/gpt-oss-20b": (30, 1000), "qwen/qwen3.8-27b": (30, 1000),
}
_RL_LOCK = __import__("threading").Lock()
_LAST_CALL: dict[str, float] = {}


def _rate_gate(model: str):
    """Block until this model may be called again; raise if today's free-tier quota is used up."""
    rpm, rpd = RATE_LIMITS.get(model, (10, 10_000))
    day_file = ROOT / ".cache" / "rate_usage.json"
    with _RL_LOCK:
        today = time.strftime("%Y-%m-%d")
        try:
            usage = json.loads(day_file.read_text())
        except Exception:
            usage = {}
        if usage.get("day") != today:
            usage = {"day": today}
        used = usage.get(model, 0)
        if used >= rpd:
            raise LLMError(f"daily free-tier quota for {model} reached ({rpd} requests)")
        gap = 60.0 / rpm * 1.1
        wait = _LAST_CALL.get(model, 0) + gap - time.time()
        if wait > 0:
            time.sleep(wait)
        _LAST_CALL[model] = time.time()
        usage[model] = used + 1
        day_file.parent.mkdir(parents=True, exist_ok=True)
        day_file.write_text(json.dumps(usage))


def _load_dotenv():
    """Read KEY=VALUE lines from .env into the environment (never overrides what is already set)."""
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            if k.strip() and v.strip() and k.strip() not in os.environ:
                os.environ[k.strip()] = v.strip()


_load_dotenv()


class LLMError(RuntimeError):
    pass


@dataclass
class LLMResult:
    data: dict
    provider: str
    model: str
    task: str
    cached: bool = False
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0
    note: str = ""

    def log(self) -> dict:
        return {"task": self.task, "provider": self.provider, "model": self.model, "cached": self.cached,
                "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "cost_usd": round(self.cost_usd, 5), "seconds": round(self.seconds, 2), "note": self.note}


@dataclass
class LLMClient:
    provider: str = field(default_factory=lambda: os.getenv("BRIEFLINE_PROVIDER", "mock").lower())
    model: str = ""
    reasoning_model: str = ""
    cache_dir: Path = field(default_factory=lambda: ROOT / os.getenv("BRIEFLINE_CACHE_DIR", ".cache/llm"))
    mock_dir: Path = field(default_factory=lambda: ROOT / "fixtures" / "mock")
    max_calls: int = field(default_factory=lambda: int(os.getenv("BRIEFLINE_MAX_CALLS", "40")))
    calls: int = 0
    log: list = field(default_factory=list)

    def __post_init__(self):
        if self.provider not in DEFAULT_MODELS:
            raise LLMError(f"Unknown provider {self.provider!r}; use one of {', '.join(DEFAULT_MODELS)}")
        self.model = self.model or os.getenv("BRIEFLINE_MODEL") or DEFAULT_MODELS[self.provider]
        self.reasoning_model = self.reasoning_model or os.getenv("BRIEFLINE_REASONING_MODEL") or self.model
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._client = None

    # ------------------------------------------------------------------ public
    @property
    def label(self) -> str:
        return "Mock (offline fixtures)" if self.provider == "mock" else f"{self.provider}: {self.model}"

    def run(self, task: str, system: str, user: str, tool: dict, *, mock_key: str,
            reasoning: bool = False, images: Optional[list[bytes]] = None,
            fallback: Optional[Callable[[], dict]] = None) -> LLMResult:
        model = self.reasoning_model if reasoning else self.model
        t0 = time.time()
        if self.provider == "mock":
            res = self._mock(task, mock_key, system, user, fallback)
        else:
            key = self._key(task, model, system, user, tool, images)
            hit = self.cache_dir / f"{key}.json"
            if hit.exists():
                d = json.loads(hit.read_text())
                res = LLMResult(data=d["data"], provider=self.provider, model=model, task=task, cached=True,
                                input_tokens=d.get("in", 0), output_tokens=d.get("out", 0), cost_usd=0.0)
            else:
                try:
                    res = self._live(task, model, system, user, tool, images, reasoning)
                except LLMError as e:
                    if fallback is None:
                        raise
                    res = LLMResult(data=fallback(), provider=self.provider, model=model, task=task,
                                    note=f"live call failed ({e}); used rule-based fallback")
                else:
                    hit.write_text(json.dumps({"data": res.data, "in": res.input_tokens, "out": res.output_tokens}))
        res.seconds = time.time() - t0
        self.log.append(res.log())
        return res

    # ------------------------------------------------------------------ mock
    def _mock(self, task, mock_key, system, user, fallback) -> LLMResult:
        path = self.mock_dir / f"{task}__{mock_key}.json"
        est_in = (len(system) + len(user)) // 4
        if path.exists():
            data = json.loads(path.read_text())["data"]
            note = f"fixture {path.name}"
        elif fallback is not None:
            data = fallback()
            note = "no fixture; rule-based fallback"
        else:
            data = {}
            note = "no fixture"
        est_out = len(json.dumps(data)) // 4
        pin, pout = PRICES["deepseek-flash"]
        return LLMResult(data=data, provider="mock", model="mock", task=task, input_tokens=est_in,
                         output_tokens=est_out, cost_usd=(est_in * pin + est_out * pout) / 1e6,
                         note=note + " · cost shown = estimate on DeepSeek Flash")

    # ------------------------------------------------------------------ live
    def _key(self, task, model, system, user, tool, images) -> str:
        h = hashlib.sha256()
        for part in (self.provider, model, task, system, user, json.dumps(tool, sort_keys=True)):
            h.update(part.encode())
        for img in images or []:
            h.update(hashlib.sha256(img).digest())
        return h.hexdigest()[:24]

    def _sdk(self):
        if self._client is None:
            import anthropic
            if self.provider == "deepseek":
                key = os.getenv("DEEPSEEK_API_KEY")
                if not key:
                    raise LLMError("DEEPSEEK_API_KEY is not set")
                self._client = anthropic.Anthropic(api_key=key, base_url=BASE_URLS["deepseek"], max_retries=2,
                                                   timeout=120.0)
            else:
                key = os.getenv("ANTHROPIC_API_KEY")
                self._client = anthropic.Anthropic(api_key=key, max_retries=2, timeout=120.0) if key else anthropic.Anthropic(
                    max_retries=2, timeout=120.0)
        return self._client

    def _openai_compat(self, task, model, system, user, tool, images, reasoning) -> LLMResult:
        """Groq / Gemini via the OpenAI chat-completions shape, with retries for free-tier rate limits."""
        import urllib.error
        import urllib.request
        url, key_name = OPENAI_COMPAT[self.provider]
        key = os.getenv(key_name)
        if not key:
            raise LLMError(f"{key_name} is not set")
        content: list = [{"type": "text", "text": user + f"\n\nReturn your answer by calling the `{tool['name']}` function."}]
        for img in images or []:
            content.append({"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(img).decode()}})
        body = {"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
                "tools": [{"type": "function", "function": {"name": tool["name"], "description": tool.get("description", ""),
                                                            "parameters": tool["input_schema"]}}],
                "tool_choice": "required", "temperature": 0}
        if self.provider == "groq":
            body["reasoning_effort"] = "medium" if reasoning else "low"
        data = json.dumps(body).encode()
        last = ""
        for attempt in range(4):
            _rate_gate(model)
            req = urllib.request.Request(url, data=data, headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                                                  "User-Agent": "briefline/1.0"})
            try:
                resp = json.load(urllib.request.urlopen(req, timeout=90))
                break
            except urllib.error.HTTPError as e:
                last = f"{e.code}: {e.read()[:300].decode(errors='ignore')}"
                if e.code in (429, 500, 502, 503, 504):
                    m = re.search(r'retry(?:Delay|-after)"?\s*[:=]\s*"?(\d+(?:\.\d+)?)', last, re.I)
                    wait = float(e.headers.get("retry-after") or (m.group(1) if m else 0)) or min(20, 4 * 2 ** attempt)
                    if wait > 45 or "per day" in last.lower() or "PerDay" in last:
                        raise LLMError(f"rate limited ({last[:160]})") from e
                    time.sleep(wait)
                    continue
                raise LLMError(f"API error {last}") from e
            except (urllib.error.URLError, TimeoutError) as e:
                last = str(e)
                time.sleep(3)
        else:
            raise LLMError(f"gave up after retries ({last})")
        msg = resp["choices"][0]["message"]
        data_out = None
        for tc in msg.get("tool_calls") or []:
            if tc["function"]["name"] == tool["name"]:
                data_out = json.loads(tc["function"]["arguments"] or "{}")
                break
        if data_out is None:
            m = re.search(r"\{.*\}", msg.get("content") or "", re.S)
            if not m:
                raise LLMError("no tool call and no JSON in the reply")
            data_out = json.loads(m.group(0))
        u = resp.get("usage") or {}
        return LLMResult(data=data_out, provider=self.provider, model=model, task=task,
                         input_tokens=u.get("prompt_tokens", 0), output_tokens=u.get("completion_tokens", 0),
                         cost_usd=0.0, note="free tier")

    def _live(self, task, model, system, user, tool, images, reasoning) -> LLMResult:
        if self.provider in OPENAI_COMPAT:
            if self.calls >= self.max_calls:
                raise LLMError(f"live-call cap reached ({self.max_calls}) for this session")
            self.calls += 1
            return self._openai_compat(task, model, system, user, tool, images, reasoning)
        import anthropic
        if self.calls >= self.max_calls:
            raise LLMError(f"live-call cap reached ({self.max_calls}) for this session")
        self.calls += 1
        content: list = []
        for img in images or []:
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                          "data": base64.b64encode(img).decode()}})
        content.append({"type": "text", "text": user + f"\n\nReturn your answer by calling the `{tool['name']}` tool exactly once."})
        t = dict(tool)
        kwargs: dict = dict(model=model, max_tokens=16000, system=system,
                            messages=[{"role": "user", "content": content}],
                            tools=[t], tool_choice={"type": "auto"})
        if self.provider == "deepseek":
            kwargs["thinking"] = {"type": "enabled" if reasoning else "disabled"}
        else:
            t["strict"] = True
            kwargs["tools"] = [t]
        try:
            if self.provider == "anthropic" and model in ("claude-opus-5-5", "claude-sonnet-5-5"):
                msg = self._sdk().beta.messages.create(betas=["server-side-fallback-2026-07-01"],
                                                       fallbacks="default", **kwargs)
            else:
                msg = self._sdk().messages.create(**kwargs)
        except anthropic.RateLimitError as e:
            raise LLMError(f"rate limited: {e.message}") from e
        except anthropic.APIStatusError as e:
            raise LLMError(f"API error {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise LLMError(f"network error: {e}") from e
        if getattr(msg, "stop_reason", "") == "refusal":
            raise LLMError("model declined the request")
        data = None
        for block in msg.content:
            if block.type == "tool_use" and block.name == tool["name"]:
                data = block.input if isinstance(block.input, dict) else json.loads(block.input)
                break
        if data is None:
            text = "".join(getattr(b, "text", "") for b in msg.content if b.type == "text")
            m = re.search(r"\{.*\}", text, re.S)
            if not m:
                raise LLMError("no tool call and no JSON in the reply")
            data = json.loads(m.group(0))
        u = msg.usage
        tin = (u.input_tokens or 0) + (getattr(u, "cache_read_input_tokens", 0) or 0)
        tout = u.output_tokens or 0
        pin, pout = PRICES.get(model, (0, 0))
        return LLMResult(data=data, provider=self.provider, model=model, task=task, input_tokens=tin,
                         output_tokens=tout, cost_usd=(tin * pin + tout * pout) / 1e6)

    # ------------------------------------------------------------------ totals
    def totals(self) -> dict:
        return {"calls": len(self.log), "input_tokens": sum(l["input_tokens"] for l in self.log),
                "output_tokens": sum(l["output_tokens"] for l in self.log),
                "cost_usd": round(sum(l["cost_usd"] for l in self.log), 5)}


def mock_key_for(text: str) -> str:
    from ..domain import norm
    return hashlib.sha1(norm(text).encode()).hexdigest()[:10]
