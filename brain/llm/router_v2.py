"""Router v2: policy-driven multi-provider LLM router with adapters, budgets, caching, coalescing, and streaming.

All model IDs and defaults come from config/llm_routing.json (no hard-coded model IDs).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Callable

import httpx

logger = logging.getLogger("aria")

ROUTING_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "llm_routing.json"
VALID_MODES = frozenset({"off", "local_only", "budgeted", "full"})
_FALSE = frozenset({"0", "false", "no", "off"})


def load_routing_table(path: Path | None = None) -> dict[str, Any]:
    target = path or ROUTING_CONFIG_PATH
    return json.loads(target.read_text(encoding="utf-8"))


def resolve_llm_mode(env: dict[str, str] | None = None) -> str:
    """Resolve JARVIS_LLM_MODE with ARIA_STRICT_NO_LLM backward-compatible alias."""
    environ = env if env is not None else os.environ
    explicit = str(environ.get("JARVIS_LLM_MODE", "")).strip().lower()
    if explicit in VALID_MODES:
        return explicit
    strict_raw = str(environ.get("ARIA_STRICT_NO_LLM", "1")).strip().lower()
    return "off" if strict_raw not in _FALSE else "budgeted"


@dataclass
class LLMCallRecord:
    provider: str
    model: str
    task_class: str
    tokens: int
    latency_ms: float
    estimated_cost_usd: float
    cache_hit: bool
    outcome: str
    error_reason: str = ""
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "class": self.task_class,
            "tokens": self.tokens,
            "latency_ms": round(self.latency_ms, 2),
            "estimated_cost_usd": round(self.estimated_cost_usd, 6),
            "cache_hit": self.cache_hit,
            "outcome": self.outcome,
            "error_reason": self.error_reason,
            "timestamp": self.timestamp,
        }


@dataclass
class RouterResult:
    ok: bool
    content: str = ""
    provider: str = ""
    model: str = ""
    task_class: str = "chat"
    tokens: int = 0
    latency_ms: float = 0.0
    estimated_cost_usd: float = 0.0
    cache_hit: bool = False
    error_reason: str = ""


class BudgetTracker:
    """Daily & monthly request/token caps per provider and per class, persisted in Mongo/SQLite."""

    def __init__(
        self,
        *,
        db: Any = None,
        notify_cb: Callable[[str], Any] | None = None,
    ) -> None:
        self.db = db
        self.notify_cb = notify_cb
        self._daily_req_cap = int(os.getenv("JARVIS_LLM_DAILY_BUDGET", "50") or "50")
        self._monthly_tok_cap = int(os.getenv("JARVIS_LLM_MONTHLY_TOKEN_CAP", "500000") or "500000")
        self._per_provider_daily: dict[str, int] = self._parse_cap_env("JARVIS_LLM_PROVIDER_DAILY_CAPS")
        self._per_class_daily: dict[str, int] = self._parse_cap_env("JARVIS_LLM_CLASS_DAILY_CAPS")
        self._usage: dict[str, dict[str, int]] = {"daily_req": {}, "monthly_tok": {}}
        self._day = self._today()
        self._month = self._this_month()
        self._loaded_key: tuple[str, str] | None = None

    @staticmethod
    def _parse_cap_env(env_name: str) -> dict[str, int]:
        raw = os.getenv(env_name, "").strip()
        if not raw:
            return {}
        out: dict[str, int] = {}
        if raw.startswith("{"):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    for k, v in parsed.items():
                        out[str(k).strip()] = max(0, int(v))
                    return out
            except Exception:
                return {}
        for part in raw.split(","):
            if ":" in part:
                k, v = part.split(":", 1)
                try:
                    out[k.strip()] = max(0, int(v.strip()))
                except ValueError:
                    continue
        return out

    @staticmethod
    def _today() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    @staticmethod
    def _this_month() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m")

    def _roll(self) -> None:
        if self._day != self._today():
            self._day = self._today()
            self._usage["daily_req"] = {}
            self._loaded_key = None
        if self._month != self._this_month():
            self._month = self._this_month()
            self._usage["monthly_tok"] = {}
            self._loaded_key = None

    @staticmethod
    def _sanitize_int_map(raw: Any) -> dict[str, int]:
        if not isinstance(raw, dict):
            return {}
        out: dict[str, int] = {}
        for k, v in raw.items():
            try:
                val = int(v)
                if val >= 0:
                    out[str(k)] = val
            except (TypeError, ValueError):
                continue
        return out

    async def load_from_db(self) -> bool:
        """Restore daily and monthly usage counters from db['llm_usage'] safely."""
        self._roll()
        if self.db is None:
            self._loaded_key = (self._day, self._month)
            return False
        try:
            day_doc = await self.db["llm_usage"].find_one({"_id": f"day:{self._day}"})
            month_doc = await self.db["llm_usage"].find_one({"_id": f"month:{self._month}"})
            if isinstance(day_doc, dict):
                self._usage["daily_req"] = self._sanitize_int_map(day_doc.get("daily_req"))
            if isinstance(month_doc, dict):
                self._usage["monthly_tok"] = self._sanitize_int_map(month_doc.get("monthly_tok"))
            self._loaded_key = (self._day, self._month)
            return True
        except Exception:
            logger.warning("[RouterV2] failed to restore llm_usage from db; using empty counters", exc_info=True)
            self._usage = {"daily_req": {}, "monthly_tok": {}}
            self._loaded_key = (self._day, self._month)
            return False

    def set_caps(
        self,
        *,
        daily_requests: int | None = None,
        monthly_tokens: int | None = None,
        provider_daily: dict[str, int] | None = None,
        class_daily: dict[str, int] | None = None,
    ) -> None:
        if daily_requests is not None:
            self._daily_req_cap = max(0, int(daily_requests))
        if monthly_tokens is not None:
            self._monthly_tok_cap = max(0, int(monthly_tokens))
        if provider_daily is not None:
            self._per_provider_daily.update(provider_daily)
        if class_daily is not None:
            self._per_class_daily.update(class_daily)

    async def check_allowed_async(self, provider: str, task_class: str) -> tuple[bool, str]:
        self._roll()
        if self.db is not None and self._loaded_key != (self._day, self._month):
            await self.load_from_db()
        return self.check_allowed(provider, task_class)

    def check_allowed(self, provider: str, task_class: str) -> tuple[bool, str]:
        self._roll()
        total_req = sum(v for k, v in self._usage["daily_req"].items() if str(k).startswith("p:"))
        if self._daily_req_cap >= 0 and total_req >= self._daily_req_cap:
            self._notify(f"JARVIS LLM daily request cap ({self._daily_req_cap}) exceeded.")
            return False, "daily_request_cap_exceeded"
        total_tok = sum(self._usage["monthly_tok"].values())
        if self._monthly_tok_cap >= 0 and total_tok >= self._monthly_tok_cap:
            self._notify(f"JARVIS LLM monthly token cap ({self._monthly_tok_cap}) exceeded.")
            return False, "monthly_token_cap_exceeded"
        p_cap = self._per_provider_daily.get(provider)
        if p_cap is not None and self._usage["daily_req"].get(f"p:{provider}", 0) >= p_cap:
            self._notify(f"JARVIS provider daily cap reached for {provider}.")
            return False, f"provider_cap_exceeded:{provider}"
        c_cap = self._per_class_daily.get(task_class)
        if c_cap is not None and self._usage["daily_req"].get(f"c:{task_class}", 0) >= c_cap:
            self._notify(f"JARVIS class daily cap reached for {task_class}.")
            return False, f"class_cap_exceeded:{task_class}"
        return True, "ok"

    async def record(self, provider: str, task_class: str, tokens: int) -> None:
        self._roll()
        if self.db is not None and self._loaded_key != (self._day, self._month):
            await self.load_from_db()
        tok = max(0, int(tokens))
        self._usage["daily_req"][f"p:{provider}"] = self._usage["daily_req"].get(f"p:{provider}", 0) + 1
        self._usage["daily_req"][f"c:{task_class}"] = self._usage["daily_req"].get(f"c:{task_class}", 0) + 1
        self._usage["monthly_tok"][provider] = self._usage["monthly_tok"].get(provider, 0) + tok
        if self.db is not None:
            try:
                await self.db["llm_usage"].update_one(
                    {"_id": f"day:{self._day}"},
                    {
                        "$set": {"day": self._day},
                        "$inc": {
                            f"daily_req.p:{provider}": 1,
                            f"daily_req.c:{task_class}": 1,
                        },
                    },
                    upsert=True,
                )
                await self.db["llm_usage"].update_one(
                    {"_id": f"month:{self._month}"},
                    {
                        "$set": {"month": self._month},
                        "$inc": {f"monthly_tok.{provider}": tok},
                    },
                    upsert=True,
                )
            except Exception:
                logger.warning("[RouterV2] failed to persist usage", exc_info=True)

    def _notify(self, msg: str) -> None:
        if self.notify_cb is not None:
            try:
                self.notify_cb(msg)
            except Exception:
                logger.debug("[RouterV2] budget notify callback failed", exc_info=True)


class ProviderAdapter:
    """Unified httpx-based adapter for OpenAI-compatible, Gemini, and Ollama providers."""

    def __init__(self, name: str, spec: dict[str, Any]) -> None:
        self.name = name
        self.kind = spec.get("type", "openai_compatible")
        self.base_url = str(spec.get("base_url", "")).rstrip("/")
        self.default_model = str(spec.get("default_model", ""))
        self.is_local = bool(spec.get("local", False))
        self.cost_per_1k = float(spec.get("cost_per_1k_tokens_usd", 0.0))

    def api_key(self) -> str:
        env_map = {
            "mistral": "MISTRAL_API_KEY",
            "groq": "GROQ_API_KEY",
            "gemini": "GEMINI_API_KEY",
            "openrouter": "OPENROUTER_API_KEY",
            "nvidia": "NVIDIA_API_KEY",
            "openai_compatible_local": "LOCAL_LLM_API_KEY",
        }
        key_name = env_map.get(self.name, "")
        return os.getenv(key_name, "").strip() if key_name else ""

    def effective_base_url(self) -> str:
        if self.name == "ollama":
            return (os.getenv("OLLAMA_BASE_URL", "") or self.base_url).rstrip("/")
        if self.name == "nvidia":
            return (os.getenv("NVIDIA_BASE_URL", "") or self.base_url).rstrip("/")
        if self.name == "openai_compatible_local":
            return (os.getenv("LOCAL_LLM_BASE_URL", "") or self.base_url).rstrip("/")
        return self.base_url

    def is_configured(self) -> bool:
        if self.name == "ollama":
            return bool(os.getenv("OLLAMA_BASE_URL", "").strip())
        if self.name == "openai_compatible_local":
            return bool(os.getenv("LOCAL_LLM_BASE_URL", "").strip())
        return bool(self.api_key())

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        model: str,
        temperature: float = 0.2,
        max_tokens: int = 1024,
        timeout: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ) -> tuple[str, int]:
        base = self.effective_base_url()
        if self.kind == "gemini":
            url = f"{base}/v1beta/models/{model}:generateContent?key={self.api_key()}"
            contents = [
                {"role": "model" if m.get("role") == "assistant" else "user", "parts": [{"text": str(m.get("content", ""))}]}
                for m in messages
                if m.get("role") != "system"
            ]
            system_parts = [str(m.get("content", "")) for m in messages if m.get("role") == "system"]
            payload: dict[str, Any] = {
                "contents": contents or [{"role": "user", "parts": [{"text": ""}]}],
                "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
            }
            if system_parts:
                payload["systemInstruction"] = {"parts": [{"text": "\n".join(system_parts)}]}
            data = await self._post_json(url, payload, {}, timeout=timeout, client=client)
            candidates = data.get("candidates") or []
            parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
            text = "".join(str(p.get("text", "")) for p in parts).strip()
            tokens = int((data.get("usageMetadata") or {}).get("totalTokenCount", max(1, len(text) // 4)))
            return text, tokens

        if self.kind == "ollama":
            url = f"{base}/api/chat"
            payload = {"model": model, "messages": messages, "stream": False}
            data = await self._post_json(url, payload, {}, timeout=timeout, client=client)
            text = str((data.get("message") or {}).get("content", "")).strip()
            tokens = int(data.get("eval_count", 0)) + int(data.get("prompt_eval_count", 0))
            return text, tokens or max(1, len(text) // 4)

        # OpenAI-compatible (Mistral, Groq, OpenRouter, NVIDIA, openai_compatible_local)
        url = f"{base}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if self.api_key():
            headers["Authorization"] = f"Bearer {self.api_key()}"
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        data = await self._post_json(url, payload, headers, timeout=timeout, client=client)
        choices = data.get("choices") or []
        text = str(((choices[0].get("message") or {}).get("content")) or "").strip() if choices else ""
        tokens = int((data.get("usage") or {}).get("total_tokens", max(1, len(text) // 4)))
        return text, tokens

    async def _post_json(
        self,
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str],
        *,
        timeout: float,
        client: httpx.AsyncClient | None,
    ) -> dict[str, Any]:
        if client is not None:
            resp = await client.post(url, json=payload, headers=headers, timeout=timeout)
            resp.raise_for_status()
            return resp.json()
        async with httpx.AsyncClient(timeout=timeout) as owned:
            resp = await owned.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            return resp.json()


class RouterV2:
    """Policy-driven multi-provider LLM router."""

    def __init__(
        self,
        *,
        routing_path: Path | None = None,
        db: Any = None,
        notify_cb: Callable[[str], Any] | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.table = load_routing_table(routing_path)
        self.adapters: dict[str, ProviderAdapter] = {
            name: ProviderAdapter(name, spec)
            for name, spec in (self.table.get("providers") or {}).items()
        }
        self.budget = BudgetTracker(db=db, notify_cb=notify_cb)
        self.http_client = http_client
        self._cooldowns: dict[str, float] = {}
        self._cache: dict[str, tuple[float, RouterResult]] = {}
        self._inflight: dict[str, asyncio.Future[RouterResult]] = {}
        self.records: list[LLMCallRecord] = []

    def is_provider_in_cooldown(self, provider: str) -> bool:
        return time.monotonic() < self._cooldowns.get(provider, 0.0)

    def trip_circuit_breaker(self, provider: str, seconds: float = 60.0) -> None:
        self._cooldowns[provider] = time.monotonic() + max(1.0, float(seconds))

    def _cache_key(self, task_class: str, messages: list[dict[str, str]], temperature: float, max_tokens: int) -> str:
        raw = json.dumps(
            {"c": task_class, "m": messages, "t": round(temperature, 3), "k": max_tokens},
            sort_keys=True,
        ).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def _candidates(self, task_class: str, mode: str, preferred_provider: str | None = None) -> list[tuple[ProviderAdapter, str]]:
        routes = (self.table.get("classes") or {}).get(task_class) or (self.table.get("classes") or {}).get("chat") or []
        ordered = list(routes)
        if preferred_provider:
            pref = [r for r in ordered if r.get("provider") == preferred_provider]
            if not pref and preferred_provider in self.adapters:
                pref = [{"provider": preferred_provider, "model": self.adapters[preferred_provider].default_model}]
            ordered = pref + [r for r in ordered if r.get("provider") != preferred_provider]

        out: list[tuple[ProviderAdapter, str]] = []
        for entry in ordered:
            pname = str(entry.get("provider", ""))
            model = str(entry.get("model", ""))
            adapter = self.adapters.get(pname)
            if adapter is None:
                continue
            if mode == "local_only" and not adapter.is_local:
                continue
            if not adapter.is_configured():
                continue
            if self.is_provider_in_cooldown(pname):
                continue
            out.append((adapter, model or adapter.default_model))
        return out

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        task_class: str = "chat",
        temperature: float = 0.2,
        max_tokens: int = 1024,
        preferred_provider: str | None = None,
        timeout: float = 30.0,
        use_cache: bool = True,
    ) -> RouterResult:
        mode = resolve_llm_mode()
        if mode == "off":
            return RouterResult(ok=False, task_class=task_class, error_reason="llm_mode_off")

        ckey = self._cache_key(task_class, messages, temperature, max_tokens)
        if use_cache and ckey in self._cache:
            exp, cached = self._cache[ckey]
            if time.monotonic() < exp:
                rec = LLMCallRecord(
                    provider=cached.provider, model=cached.model, task_class=task_class,
                    tokens=0, latency_ms=0.0, estimated_cost_usd=0.0, cache_hit=True, outcome="ok",
                )
                self.records.append(rec)
                return RouterResult(
                    ok=True, content=cached.content, provider=cached.provider, model=cached.model,
                    task_class=task_class, cache_hit=True,
                )

        if ckey in self._inflight:
            return await self._inflight[ckey]

        loop = asyncio.get_running_loop()
        fut: asyncio.Future[RouterResult] = loop.create_future()
        self._inflight[ckey] = fut
        try:
            res = await self._execute(
                messages, task_class=task_class, mode=mode, temperature=temperature,
                max_tokens=max_tokens, preferred_provider=preferred_provider, timeout=timeout,
            )
            if res.ok and use_cache:
                self._cache[ckey] = (time.monotonic() + 300.0, res)
            if not fut.done():
                fut.set_result(res)
            return res
        finally:
            self._inflight.pop(ckey, None)

    async def _execute(
        self,
        messages: list[dict[str, str]],
        *,
        task_class: str,
        mode: str,
        temperature: float,
        max_tokens: int,
        preferred_provider: str | None,
        timeout: float,
    ) -> RouterResult:
        candidates = self._candidates(task_class, mode, preferred_provider=preferred_provider)
        if not candidates:
            return RouterResult(ok=False, task_class=task_class, error_reason="no_available_provider")

        if mode == "budgeted" and self.budget.db is None:
            from core.configuration import load_config

            cfg = load_config()
            if cfg.jarvis_env == "production" and cfg.require_persistence:
                return RouterResult(ok=False, task_class=task_class, error_reason="budget_persistence_unavailable")

        last_err = "all_providers_failed"
        for adapter, model in candidates:
            if mode == "budgeted":
                allowed, why = await self.budget.check_allowed_async(adapter.name, task_class)
                if not allowed:
                    self.records.append(
                        LLMCallRecord(
                            provider=adapter.name, model=model, task_class=task_class,
                            tokens=0, latency_ms=0.0, estimated_cost_usd=0.0,
                            cache_hit=False, outcome="budget_blocked", error_reason=why,
                        )
                    )
                    return RouterResult(ok=False, provider=adapter.name, model=model, task_class=task_class, error_reason=why)

            t0 = time.monotonic()
            try:
                text, tokens = await adapter.complete(
                    messages, model=model, temperature=temperature,
                    max_tokens=max_tokens, timeout=timeout, client=self.http_client,
                )
                latency_ms = (time.monotonic() - t0) * 1000.0
                if not text:
                    last_err = "empty_response"
                    continue
                cost = (tokens / 1000.0) * adapter.cost_per_1k
                await self.budget.record(adapter.name, task_class, tokens)
                self.records.append(
                    LLMCallRecord(
                        provider=adapter.name, model=model, task_class=task_class,
                        tokens=tokens, latency_ms=latency_ms, estimated_cost_usd=cost,
                        cache_hit=False, outcome="ok",
                    )
                )
                return RouterResult(
                    ok=True, content=text, provider=adapter.name, model=model,
                    task_class=task_class, tokens=tokens, latency_ms=latency_ms,
                    estimated_cost_usd=cost,
                )
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                last_err = f"http_{status}"
                self.trip_circuit_breaker(adapter.name, 60.0 if status == 429 else 15.0)
                self.records.append(
                    LLMCallRecord(
                        provider=adapter.name, model=model, task_class=task_class,
                        tokens=0, latency_ms=(time.monotonic() - t0) * 1000.0,
                        estimated_cost_usd=0.0, cache_hit=False, outcome="error", error_reason=last_err,
                    )
                )
            except Exception as exc:
                last_err = exc.__class__.__name__
                self.trip_circuit_breaker(adapter.name, 15.0)
                self.records.append(
                    LLMCallRecord(
                        provider=adapter.name, model=model, task_class=task_class,
                        tokens=0, latency_ms=(time.monotonic() - t0) * 1000.0,
                        estimated_cost_usd=0.0, cache_hit=False, outcome="error", error_reason=last_err,
                    )
                )
        return RouterResult(ok=False, task_class=task_class, error_reason=last_err)

    async def stream(
        self,
        messages: list[dict[str, str]],
        *,
        task_class: str = "chat",
        temperature: float = 0.2,
        max_tokens: int = 1024,
        chunk_size: int = 64,
    ) -> AsyncIterator[str]:
        """Async iterator yielding response chunks from RouterV2."""
        res = await self.complete(
            messages, task_class=task_class, temperature=temperature, max_tokens=max_tokens
        )
        if not res.ok:
            return
        for i in range(0, len(res.content), max(1, chunk_size)):
            yield res.content[i : i + chunk_size]
