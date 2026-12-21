# JARVIS LLM Routing, Policy Modes & Cost Control

Last verified against provider documentation: **2026-12-19**.  
Routing table source of truth: [`config/llm_routing.json`](../config/llm_routing.json) (no model IDs hard-coded in Python routing code).

---

## 1. Policy Modes (`JARVIS_LLM_MODE`)

| Mode | Behavior |
| --- | --- |
| `off` (**default**) | Hosted and local LLM calls are blocked. Rule-based/local answers, calculator, commands, and FTS5 knowledge pack still work. |
| `local_only` | Only local providers (`ollama`, `openai_compatible_local`) may be called. Cloud providers are blocked. |
| `budgeted` | Hosted + local providers allowed within daily/monthly request and token caps (`JARVIS_LLM_DAILY_BUDGET`, `JARVIS_LLM_MONTHLY_TOKEN_CAP`, per-provider/class caps). |
| `full` | All configured providers allowed (still respects circuit breakers and per-provider timeouts). |

**Backward compatibility (`ARIA_STRICT_NO_LLM`):**
- If `JARVIS_LLM_MODE` is unset: `ARIA_STRICT_NO_LLM=1` (default) → `off`; `ARIA_STRICT_NO_LLM=0` → `budgeted`.
- If `JARVIS_LLM_MODE` is explicitly set (`off | local_only | budgeted | full`), it governs the policy.

### How to Flip a Deployment From `off` to Active
1. Set at least one provider API key in the Render secret manager (e.g., `GROQ_API_KEY`, `GEMINI_API_KEY`, `MISTRAL_API_KEY`, `OPENROUTER_API_KEY`, or `NVIDIA_API_KEY`).
2. Set `JARVIS_LLM_MODE=budgeted` (and `ARIA_STRICT_NO_LLM=0` for legacy checks).
3. Optionally tune `JARVIS_LLM_DAILY_BUDGET` (default `50` requests/day), `JARVIS_LLM_MONTHLY_TOKEN_CAP` (default `500000` tokens/month), `JARVIS_LLM_PROVIDER_DAILY_CAPS`, and `JARVIS_LLM_CLASS_DAILY_CAPS`. Budget usage is persisted in `db["llm_usage"]` (`day:<YYYY-MM-DD>` and `month:<YYYY-MM>`) and restored on startup; exceeded-budget alerts are enqueued in `AlertManager` (`source="llm_budget"`).
4. Verify `/jarvis/status` and `/ready` show the expected `llm_mode` and `configured_llm_providers`.

---

## 2. Verified Model Catalog (2026-12-19)

| Provider | Endpoint | Verified Model IDs | Retired / Avoided | Verification Date |
| --- | --- | --- | --- | --- |
| **Mistral** | `https://api.mistral.ai/v1` | `mistral-large-2512`, `codestral-2508`, `mistral-small-latest`, `ministral-3-3b` | `open-mixtral`, `pixtral-12b`, `mistral-large-3` | 2026-12-19 |
| **Groq** | `https://api.groq.com/openai/v1` | `openai/gpt-oss-20b`, `openai/gpt-oss-120b`, `qwen/qwen3.8-27b` | `llama-3.1-8b-instant`, `llama-3.3-70b-versatile` | 2026-12-19 |
| **Gemini** | `https://generativelanguage.googleapis.com` | `gemini-4-carbon`, `gemini-4-argon`, `gemini-3.8-flash`, `gemini-3.5-flash-lite` | `gemini-1.5-pro`, `gemini-2.5-*` | 2026-12-19 |
| **OpenRouter** | `https://openrouter.ai/api/v1` | `openrouter/free`, `openrouter/auto`, `deepseek/deepseek-v4.1-flash` | — | 2026-12-19 |
| **NVIDIA NIM** | `https://integrate.api.nvidia.com/v1` | `nvidia/nemotron-3-ultra-550b-a55b`, `nvidia/nemotron-3.5-super-vl-120b-a12b`, `nvidia/nemotron-3.5-lightning-30b-a3b`, `deepseek-ai/deepseek-v4.1-flash` | — | 2026-12-19 |
| **Ollama (local)** | `OLLAMA_BASE_URL` (default `http://127.0.0.1:11434`) | `qwen2.5-coder:7b` (configurable via `OLLAMA_MODEL`) | — | 2026-12-19 |

> [!NOTE]
> Live provider calls are **UNVERIFIED** in this offline environment (all provider tests use mocked HTTP responses).

---

## 3. Task Classes

- `cheap`: classification, verifier checks, short replies
- `chat`: general conversation
- `reasoning`: multi-step logic & planning
- `code`: repository edits, debugging, code generation
- `vision`: image/multimodal understanding
- `research`: deep synthesis and web research
- `summarize`: compression and conversation summarization
