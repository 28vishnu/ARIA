# Application ecosystem mapped onto the locked 10 phases (2026-12-23)

One brain, many interfaces. No Phase 11. Existing foundations (Phases 1-7) are reused, not duplicated.

| Application | Backend that already exists | Delivered in | State |
|---|---|---|---|
| Vision | Phase 8 `multimodal/local_perception.py`, `core/identity.py` | **8** (backend + Telegram) | Done; web workspace in 10 |
| Vault | Phase 8 `core/vault.py` + identity | **8** (backend + Telegram) | Done; web workspace + permission UI in 10 |
| Voice | Phase 8 `multimodal/voice/local_voice.py` | **8** (offline engines, file/stream verified) | Live microphone loop and browser mic UI: 10 (unverified) |
| Chat, Memory, Knowledge, Research | Phases 4-5 (router, typed memory, knowledge pack, web research, verification) | 10 (gateway, streaming, workspaces) | Backend exists |
| Agents, Automation | Phases 6-7 (event engine, monitors, planner, agents) | 10 (workspaces, cancel/pause APIs) | Backend exists; cancellation/pause API to add |
| Developer | Phase 1 + Phase 10 self-update pipeline | 10 | Partly exists |
| World | Phase 9 | **9** (world model, device/computer control), UI in 10 | Not started |
| Files, Mail, Calendar | Gmail/Calendar tools (Phase 3) + Phase 6 monitors | 9-10 (permission-gated actions) | Read-only tools exist |
| Command Center, Settings, application gateway, Groq-style provider layer | Phase 4 LLM router, Phase 6 health/events | **10** | Not started |

Open scope question for you (not decided unilaterally): Phase 10 would carry the gateway, the Command Center, 16 app workspaces, the provider abstraction, the self-update pipeline and the final release. I propose to build the gateway + Command Center + the apps whose backends are complete first, and ship the remaining workspaces as thin views on the same gateway. Please confirm or adjust before Phase 10; it does not affect Phase 8 or 9.
