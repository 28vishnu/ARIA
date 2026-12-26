"""
ARIA Phase 1 — Dedicated Code Generation Router.

A provider-isolated router used ONLY by ARIA's self-development pipeline.
It deliberately does not reuse the general LLMRouter so large development
requests cannot enter the normal multi-provider reasoning/fallback chain.

Supported providers:
    groq, mistral, openrouter, gemini, ollama, openai_compatible_local

The provider is selected by ARIA_CODEGEN_PROVIDER (default: groq).

Groq model defaults are kept current with Groq's production catalog; legacy
Llama model IDs are migrated automatically when encountered.
Fallback is disabled by default and can be explicitly enabled with
ARIA_CODEGEN_ALLOW_FALLBACK=true.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

import httpx

from .local_code_model import LocalCodeModel

logger = logging.getLogger("aria.development.codegen_router")


class CodeGenerationRouter:
    """Dedicated, bounded provider router for code generation."""

    DEFAULT_PROVIDER = "groq"
    DEFAULT_TIMEOUT = 90.0
    DEFAULT_MAX_TOKENS = 4096
    DEFAULT_TEMPERATURE = 0.15
    # Keep the default request small enough for low free-tier TPM limits.
    # The router reserves output-token headroom separately.
    DEFAULT_MAX_INPUT_CHARS = 12_000

    def __init__(
        self,
        config: Any | None = None,
        *,
        provider: str | None = None,
        timeout: float | None = None,
        max_input_chars: int | None = None,
        allow_fallback: bool | None = None,
        router_v2: Any | None = None,
    ) -> None:
        from brain.llm.router_v2 import resolve_llm_mode

        self.config = config
        self.strict_no_llm = resolve_llm_mode() == "off"
        self.provider = self._normalize_provider(
            provider or os.getenv("ARIA_CODEGEN_PROVIDER", self.DEFAULT_PROVIDER)
        )
        self.timeout = self._number(
            timeout,
            os.getenv("ARIA_CODEGEN_TIMEOUT", str(self.DEFAULT_TIMEOUT)),
            self.DEFAULT_TIMEOUT,
            minimum=10.0,
            maximum=300.0,
        )
        self.max_input_chars = int(
            self._number(
                max_input_chars,
                os.getenv("ARIA_CODEGEN_MAX_INPUT_CHARS", str(self.DEFAULT_MAX_INPUT_CHARS)),
                self.DEFAULT_MAX_INPUT_CHARS,
                minimum=4_000,
                maximum=24_000,
            )
        )
        self.allow_fallback = self._bool(
            allow_fallback,
            os.getenv("ARIA_CODEGEN_ALLOW_FALLBACK", "false"),
        )

        self.local_model = LocalCodeModel()
        self.router_v2 = router_v2
        self._providers = self._build_provider_order()

    def _get_router_v2(self) -> Any:
        if self.router_v2 is not None:
            return self.router_v2
        from brain.llm.router_v2 import RouterV2

        return RouterV2()

        logger.info(
            "[Phase1][CodeGenerationRouter] Initialized | provider=%s | fallback=%s | max_input_chars=%s",
            self.provider,
            self.allow_fallback,
            self.max_input_chars,
        )

    @staticmethod
    def _normalize_provider(value: str) -> str:
        normalized = str(value or "").strip().lower().replace("-", "_")
        aliases = {
            "open_router": "openrouter",
            "google": "gemini",
        }
        normalized = aliases.get(normalized, normalized)
        if normalized not in {"groq", "mistral", "openrouter", "gemini", "ollama", "openai_compatible_local"}:
            return CodeGenerationRouter.DEFAULT_PROVIDER
        return normalized

    @staticmethod
    def _number(
        value: Any,
        fallback: Any,
        default: float,
        *,
        minimum: float,
        maximum: float,
    ) -> float:
        candidate = value if value is not None else fallback
        try:
            parsed = float(candidate)
        except (TypeError, ValueError):
            parsed = default
        return max(minimum, min(maximum, parsed))

    @staticmethod
    def _bool(value: Any, fallback: str) -> bool:
        if value is None:
            value = fallback
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {"1", "true", "yes", "on"}

    def _get(self, name: str, default: str = "") -> str:
        env = os.getenv(name)
        if env is not None:
            return env.strip()
        if self.config is not None:
            value = getattr(self.config, name.lower(), None)
            if value is not None:
                return str(value).strip()
        return default

    def _model(self, provider: str) -> str:
        defaults = {
            "groq": "openai/gpt-oss-120b",
            "mistral": "mistral-small-latest",
            "openrouter": "openai/gpt-oss-20b:free",
            "gemini": "gemini-2.0-flash",
        }
        env_names = {
            "groq": "GROQ_MODEL",
            "mistral": "MISTRAL_MODEL",
            "openrouter": "OPENROUTER_MODEL",
            "gemini": "GEMINI_MODEL",
        }
        model = self._get(env_names[provider], defaults[provider])
        if provider == "groq":
            legacy_replacements = {
                "llama-3.3-70b-versatile": "openai/gpt-oss-120b",
                "llama-3.1-8b-instant": "openai/gpt-oss-20b",
            }
            replacement = legacy_replacements.get(model.strip().lower())
            if replacement:
                logger.warning(
                    "[Phase1][CodeGenerationRouter] Migrating deprecated Groq model | old=%s | new=%s",
                    model,
                    replacement,
                )
                return replacement
        return model

    def _api_key(self, provider: str) -> str:
        names = {
            "groq": "GROQ_API_KEY",
            "mistral": "MISTRAL_API_KEY",
            "openrouter": "OPENROUTER_API_KEY",
            "gemini": "GEMINI_API_KEY",
        }
        return self._get(names[provider])

    def _build_provider_order(self) -> list[str]:
        if not self.allow_fallback:
            return [self.provider]
        preferred = [self.provider, "ollama", "openai_compatible_local", "groq", "mistral", "gemini", "openrouter"]
        result: list[str] = []
        for item in preferred:
            if item not in result:
                result.append(item)
        return result

    @staticmethod
    def _normalize_messages(messages: list[dict[str, Any]]) -> list[dict[str, str]]:
        result: list[dict[str, str]] = []
        for message in messages:
            if not isinstance(message, dict):
                continue
            role = str(message.get("role") or "user").strip().lower()
            content = str(message.get("content") or "")
            if role not in {"system", "user", "assistant"}:
                role = "user"
            result.append({"role": role, "content": content})
        return result

    def _bounded_messages(
        self,
        messages: list[dict[str, Any]],
        *,
        max_chars: int | None = None,
    ) -> list[dict[str, str]]:
        normalized = self._normalize_messages(messages)
        budget = max_chars if max_chars is not None else self.max_input_chars
        budget = max(4_000, int(budget))
        total = sum(len(item["content"]) for item in normalized)
        if total <= budget:
            return normalized

        remaining = budget
        bounded: list[dict[str, str]] = []
        for item in normalized:
            if remaining <= 0:
                break
            content = item["content"]
            if len(content) > remaining:
                content = content[:remaining]
            bounded.append({"role": item["role"], "content": content})
            remaining -= len(content)
        return bounded

    @staticmethod
    def _extract_openai_content(data: dict[str, Any]) -> str:
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise RuntimeError(f"Provider returned no choices: {data}")
        message = choices[0].get("message") or {}
        content = message.get("content")
        if content is None:
            raise RuntimeError(f"Provider returned empty content: {data}")
        return str(content).strip()

    async def _chat_openai_compatible(
        self,
        provider: str,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int,
    ) -> str:
        key = self._api_key(provider)
        if not key:
            raise RuntimeError(f"{provider} API key is not configured")

        from brain.llm.router_v2 import RouterV2, resolve_llm_mode

        if self.strict_no_llm or resolve_llm_mode() == "off":
            raise RuntimeError("CodeGenerationRouter blocked: ARIA_STRICT_NO_LLM / JARVIS_LLM_MODE=off.")
        v2 = self._get_router_v2()
        res = await v2.complete(
            messages,
            task_class="code",
            temperature=temperature,
            max_tokens=max_tokens,
            preferred_provider=self.provider,
            timeout=self.timeout,
        )
        if res.ok:
            return res.content
        raise RuntimeError(f"CodeGenerationRouter failed: {res.error_reason}")

    async def _chat_local(
        self,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int,
    ) -> str:
        from brain.llm.router_v2 import RouterV2, resolve_llm_mode

        if self.strict_no_llm or resolve_llm_mode() == "off":
            raise RuntimeError("CodeGenerationRouter blocked: ARIA_STRICT_NO_LLM / JARVIS_LLM_MODE=off.")
        v2 = self._get_router_v2()
        res = await v2.complete(
            messages,
            task_class="code",
            temperature=temperature,
            max_tokens=max_tokens,
            preferred_provider=self.provider,
            timeout=self.timeout,
        )
        if res.ok:
            return res.content
        return await self.local_model.chat(
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
        )

    async def _chat_gemini(
        self,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int,
    ) -> str:
        from brain.llm.router_v2 import RouterV2, resolve_llm_mode

        if self.strict_no_llm or resolve_llm_mode() == "off":
            raise RuntimeError("CodeGenerationRouter blocked: ARIA_STRICT_NO_LLM / JARVIS_LLM_MODE=off.")
        v2 = self._get_router_v2()
        res = await v2.complete(
            messages,
            task_class="code",
            temperature=temperature,
            max_tokens=max_tokens,
            preferred_provider="gemini",
            timeout=self.timeout,
        )
        if res.ok:
            return res.content
        raise RuntimeError(f"CodeGenerationRouter gemini failed: {res.error_reason}")

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float = DEFAULT_TEMPERATURE,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        task: str = "coding",
        context: dict[str, Any] | None = None,
    ) -> str:
        """Generate code unless strict no-LLM mode forbids all model inference."""
        if self.strict_no_llm:
            logger.info(
                "[Phase1][CodeGenerationRouter] Strict no-LLM mode enabled; "
                "hosted and local model inference are disabled."
            )
            raise RuntimeError(
                "ARIA strict no-LLM mode is enabled. Arbitrary autonomous code generation "
                "is unavailable; use the deterministic coding engine and verified local documentation."
            )
        temperature = max(0.0, min(1.0, float(temperature)))
        max_tokens = max(1024, min(8192, int(max_tokens)))

        # Provider limits count input + output tokens.  Reserve output
        # headroom before bounding the input so free/on-demand tiers do not
        # reject otherwise valid coding requests with HTTP 413/429.
        input_budget = self.max_input_chars
        if self.provider == "groq":
            # Groq free/on-demand coding tiers can have an 8k TPM ceiling.
            # ~4 chars/token is a conservative estimate for mixed code/text.
            reserved_output_tokens = min(max_tokens, 4096)
            safe_tokens = max(1024, 8000 - reserved_output_tokens - 256)
            provider_char_budget = safe_tokens * 4
            input_budget = min(input_budget, provider_char_budget)

        bounded = self._bounded_messages(messages, max_chars=input_budget)

        logger.info(
            "[Phase1][CodeGenerationRouter] coding request | provider=%s | model=%s | input_chars=%d | max_tokens=%d | task=%s",
            self.provider,
            self._model(self.provider),
            sum(len(item["content"]) for item in bounded),
            max_tokens,
            task,
        )

        errors: list[str] = []
        for provider in self._providers:
            try:
                if provider in {"ollama", "openai_compatible_local"}:
                    if provider == "openai_compatible_local":
                        self.local_model.backend = "openai_compatible"
                    else:
                        self.local_model.backend = "ollama"
                    result = await self._chat_local(bounded, temperature, max_tokens)
                elif provider == "gemini":
                    result = await self._chat_gemini(bounded, temperature, max_tokens)
                else:
                    result = await self._chat_openai_compatible(
                        provider,
                        bounded,
                        temperature,
                        max_tokens,
                    )
                if not result:
                    raise RuntimeError("provider returned an empty response")
                logger.info(
                    "[Phase1][CodeGenerationRouter] success | provider=%s | chars=%d",
                    provider,
                    len(result),
                )
                return result
            except Exception as exc:
                message = f"{provider}: {exc}"
                errors.append(message)
                logger.warning("[Phase1][CodeGenerationRouter] %s", message)
                if not self.allow_fallback:
                    break

        raise RuntimeError(
            "Dedicated code-generation provider failed: " + "; ".join(errors)
        )


__all__ = ["CodeGenerationRouter"]
