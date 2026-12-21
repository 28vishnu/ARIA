"""Token-budgeted context assembly, personalization hook, and conversation summarization hook."""
from __future__ import annotations

from typing import Any


def _estimate_tokens(text: str) -> int:
    return max(1, len(str(text or "")) // 4) if text else 0


def _truncate_to_tokens(text: str, budget: int) -> str:
    if budget <= 0 or not text:
        return ""
    max_chars = budget * 4
    if len(text) <= max_chars:
        return text
    return text[: max(0, max_chars - 3)] + "..."


def assemble_budgeted_context(
    *,
    persona_prompt: str = "",
    tone: str = "composed",
    profile_context: str = "",
    memory_hits: list[str] | None = None,
    conversation_window: list[dict[str, str]] | None = None,
    tool_results: list[str] | None = None,
    max_tokens: int = 2048,
) -> dict[str, Any]:
    """Assemble system/context payload within an explicit token budget."""
    remaining = max(64, int(max_tokens))

    persona_block = f"{persona_prompt.strip()}\n[TONE]: {tone}".strip()
    if profile_context.strip():
        persona_block += f"\n[USER PROFILE]: {profile_context.strip()}"
    persona_out = _truncate_to_tokens(persona_block, max(32, remaining // 3))
    remaining -= _estimate_tokens(persona_out)

    tools_joined = "\n".join(str(t) for t in (tool_results or []) if t)
    tools_out = _truncate_to_tokens(tools_joined, max(0, remaining // 3))
    remaining -= _estimate_tokens(tools_out)

    mem_joined = "\n".join(str(m) for m in (memory_hits or []) if m)
    mem_out = _truncate_to_tokens(mem_joined, max(0, remaining // 2))
    remaining -= _estimate_tokens(mem_out)

    conv_out: list[dict[str, str]] = []
    for msg in reversed(conversation_window or []):
        content = str(msg.get("content", ""))
        cost = _estimate_tokens(content)
        if cost <= remaining:
            conv_out.append({"role": str(msg.get("role", "user")), "content": content})
            remaining -= cost
        else:
            break
    conv_out.reverse()

    return {
        "system_prompt": persona_out,
        "tool_results": tools_out,
        "memory_hits": mem_out,
        "conversation": conv_out,
        "tokens_used": max(64, int(max_tokens)) - remaining,
    }


async def summarize_conversation_hook(
    messages: list[dict[str, str]],
    *,
    router_v2: Any = None,
) -> str:
    """Summarize older conversation turns using the cheap/summarize class when LLM is active."""
    if not messages:
        return ""
    transcript = "\n".join(f"{m.get('role', 'user')}: {m.get('content', '')}" for m in messages[-20:])
    if router_v2 is not None:
        res = await router_v2.complete(
            [
                {"role": "system", "content": "Summarize this conversation concisely in 2-3 sentences."},
                {"role": "user", "content": transcript[:4000]},
            ],
            task_class="summarize",
            max_tokens=200,
        )
        if getattr(res, "ok", False) and res.content:
            return res.content
    return _truncate_to_tokens(transcript, 100)
