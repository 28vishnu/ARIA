<div align="center">

<img src="docs/assets/aria-banner.svg" alt="ARIA: personal intelligence system" width="100%">

**More than an AI chatbot. A personal intelligence system built to think, learn, plan and act.**

![Python](https://img.shields.io/badge/Python-3.12-0b1b33?logo=python&logoColor=22d3ee)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-0b1b33)
![Tests](https://img.shields.io/badge/tests-883_passed%2C_1_skipped-0e7490)
![Phase](https://img.shields.io/badge/roadmap-phase_7_of_10-1d4ed8)
![License](https://img.shields.io/badge/license-not_specified-475569)

[Overview](#overview) · [Features](#features) · [Architecture](#architecture) · [Install](#installation) · [Commands](#telegram-commands) · [Roadmap](#roadmap) · [Security](#security-and-privacy) · [Limitations](#testing-and-limitations)

</div>

## Overview

ARIA is a single-owner personal assistant: a FastAPI service with a Telegram interface, a local SQLite store, rule-based planning, specialist agents and owner-controlled automation. The codebase and bot replies also use the name **JARVIS**, its successor identity. Existing `ARIA_*` settings remain supported.

**Local-first.** External LLM calls are off by default (`ARIA_STRICT_NO_LLM=1`), as is live web lookup (`JARVIS_ENABLE_WEB=0`). Maths, commands, memory and knowledge-pack answers need no AI provider. Telegram itself is a cloud service, and enabled integrations send data to their providers.

**Long-term vision.** A Jarvis-style assistant that can perceive, operate devices with permission and prepare its own upgrades for your approval. Those parts are on the [roadmap](#roadmap), not finished.

## Features

**Implemented** means present and covered by the local test suite, with external services mocked. **Partial** means limited in scope. **Experimental** means present but not verified for real-world use. **Planned** means not built.

| Capability | Status | What it does |
|---|---|---|
| Maths and tutoring | Implemented | Arithmetic, algebra, calculus, matrices, statistics, unit conversion, quizzes, explanation levels |
| Knowledge and retrieval | Implemented; needs a knowledge pack | Sourced answers from a local pack, plus document handling |
| Web research | Partial; opt-in | Evidence-labelled answers with sources; needs a search provider key |
| Memory | Implemented | View, correct, forget and export; typed memory; optional encryption |
| Planning | Partial | Deterministic goal decomposition with dependencies, for a fixed set of task types |
| Specialist agents | Implemented | Tool allowlists, handoffs and per-agent autonomy levels |
| Task execution and verification | Implemented | Step checks, bounded retries, honest `done` / `partial` / `failed` |
| Learning | Partial | Records verified outcomes and your corrections. No model training |
| Events and automation | Implemented | Rules, deduplication, digests, reminders, briefings, file/app/email monitors |
| Telegram | Partial | Commands and Approve/Deny buttons; tested with a mocked Bot API only |
| Permissions and approvals | Implemented | Autonomy levels L0–L3, kill switch, single-use approvals, audit log |
| Gmail, Calendar, Drive, GitHub | Experimental | Read-oriented connectors; live accounts unverified |
| Autonomous development (`/master`) | Experimental | Engineering sessions with approval gates |
| Device control, simulation, OSINT, plugins | Experimental | Gated tools; real hardware and live services unverified |
| Android app | Experimental | Source in `android/`; build not verified |
| Voice, vision, desktop operation | Planned (Phases 8–9) | Some early modules exist; not a finished capability |

## Architecture

### Overall

```mermaid
flowchart LR
  U["Owner"] --> T["Telegram"]
  U --> A["API clients"]
  T --> F["FastAPI (main.py)"]
  A --> F
  F --> R["Local router"]
  R --> M["Maths and memory"]
  R --> K["Knowledge"]
  R --> P["Planner and agents"]
  R -->|unhandled| C["Cognitive core"]
  C -.->|opt-in| L["LLM providers"]
  P --> G["Governance and approvals"]
  M --> S[("SQLite / optional MongoDB")]
  P --> S
```

### Task lifecycle

```mermaid
flowchart TD
  G["Goal"] --> D["Decompose and validate plan"]
  D --> A{"Approval needed?"}
  A -->|yes| W["Approve or Deny"]
  A -->|no| E["Run step"]
  W -->|approve| E
  W -->|deny| X["Stop"]
  E --> V{"Verified?"}
  V -->|no, retries left| E
  V -->|yes| N["Record outcome"]
  V -->|failed| Q["Skip dependent steps"]
  N --> Z["done / partial / failed"]
  Q --> Z
```

### Knowledge and retrieval

```mermaid
flowchart LR
  Q["Question"] --> C["Retrieval cache"]
  C --> P[("Local knowledge pack")]
  P --> A["Answer with sources"]
  Q -.->|"/research, web enabled"| W["Search provider"]
  W -.-> H["Safety checks and claim verification"]
  H -.-> E["Evidence-labelled answer"]
```

### Specialist agents

```mermaid
flowchart LR
  G["Goal"] --> O["Orchestrator"]
  O --> R["Researcher"]
  O --> T["Tutor"]
  O --> S["Other specialists (see /agents)"]
  R --> X["Tool runner: allowlist and autonomy checks"]
  T --> X
  S --> X
  X --> C["Critic summary"]
```

### Future integration (planned, not built)

```mermaid
flowchart LR
  Core["Phase 1-7 core"] -.-> P8["8: Perception and identity"]
  P8 -.-> P9["9: World model and computer operation"]
  P9 -.-> P10["10: Integration and self-improvement"]
  P10 -.->|"owner approval"| Core
```

## Repository structure

```text
.
├── main.py          FastAPI app, webhook and request pipeline
├── api/             REST routers: auth, chat, knowledge, events, uploads, health
├── brain/           Cognition, Telegram router, memory, knowledge, LLM routing, development
├── core/            Planner, agents, tasks, governance, approvals, events, monitors
├── integrations/    Google, GitHub, alerts, briefings, NVIDIA NIM
├── storage/         SQLite and object storage
├── skills/ actions/ plugins/   Tool and skill modules
├── multimodal/      Early input, voice and image modules
├── android/         Android client
├── scripts/         Knowledge build, backup, webhook, smoke tests
├── deploy/          Oracle host deployment files
├── tests/           pytest suite
└── docs/            Detailed design and status documents
```

## Installation

**Prerequisites:** Python 3.12 (used by CI and Docker), pip and Git. A Telegram account is needed for the bot.

Run these from the directory containing `main.py`.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

For tests use `requirements-dev.txt`. Heavy extras (vector search, OCR, speech) are in `requirements-optional.txt`.

### Configuration

[`.env.example`](.env.example) lists the settings and [ENVIRONMENT.md](ENVIRONMENT.md) explains them. The app reads **process environment variables**; it does not load a `.env` file itself. Set them in your shell or host's secret manager.

| Variable | Purpose |
|---|---|
| `TELEGRAM_TOKEN` | Bot token from @BotFather |
| `ALLOWED_TELEGRAM_USER_ID` | Your numeric Telegram user ID; only this user is served |
| `JARVIS_TELEGRAM_MODE` | `polling` for local use, or `webhook` (default) |
| `JARVIS_PUBLIC_URL` | Public HTTPS base URL for webhook mode (Render supplies its own) |
| `TELEGRAM_WEBHOOK_SECRET` | Webhook secret; set a long random value |
| `JARVIS_DB_PATH` | SQLite location (default `data/jarvis.db`) |
| `JARVIS_MEMORY_KEY` | Optional: encrypts long-term memory |
| `JARVIS_TOKEN_KEY` | Encryption key required by Google connectors |

### Start

```bash
export TELEGRAM_TOKEN="your-token"
export ALLOWED_TELEGRAM_USER_ID="your-numeric-id"
export JARVIS_TELEGRAM_MODE=polling
uvicorn main:app --host 127.0.0.1 --port 8000
```

In PowerShell use `$env:TELEGRAM_TOKEN="your-token"`. Check `http://127.0.0.1:8000/health` and `/ready`.

To answer knowledge questions, install a pack with `python scripts/fetch_knowledge_pack.py` (needs network access; see the [ingestion guide](JARVIS_INGESTION_GUIDE.md)).

For hosting, see [Render](docs/DEPLOY_RENDER_FREE.md), [Oracle](docs/DEPLOY_ORACLE_FREE.md) and [rollback](DEPLOYMENT_AND_ROLLBACK.md).

### Test

```bash
pip install -r requirements-dev.txt
python -m pytest -q
python scripts/e2e_telegram_smoke.py
```

Run tests on a disposable copy: some write to `data/` and `storage/`.

## Telegram commands

Send `/help` to start. Availability depends on configuration.

| Area | Commands | Example |
|---|---|---|
| Basics | `/start` `/help` `/status` `/clear` `/sources` `/level` | `/level beginner` |
| Memory | `/memory` (`forget`, `correct`, `export`, `typed`, `consolidate`) | `/memory forget 2` |
| Research | `/research` | `/research solid-state batteries` |
| Planning | `/plan` `/task` `/tasks` `/lessons` | `/plan research binary search, then compare stack and queue` |
| Agents and tools | `/agents` `/agent` `/tools` | `/agent research binary search` |
| Control | `/autonomy` `/stop` `/estop` `/resume` | `/autonomy agent:researcher 2` |
| Automation | `/events` `/rules` `/monitor` `/reminders` `/briefing` `/triggers` | `/briefing on 08:00` |
| Connections | `/connect` `/disconnect` `/connections` `/privacy` | `/connect github` |
| Accounts | `/email` `/calendar` `/drive` `/github` `/repo` | `/email unread` |
| Coding | `/review` `/trace` `/snippet` `/scaffold` `/sandbox` | `/trace KeyError: 'id'` |
| Other | `/devices` `/device` `/osint` `/simulate` `/plugins` | `/simulate projectile speed=30 angle=40` |
| Engineering | `/master` (`help`, `develop`, `status`, `approvals`, `approve`, `reject`, `resume`, `cancel`, `self-upgrade`) | `/master help` |

Plain language also works: `solve x^2-5x+6=0`, `quiz me on binary search`, `remember that I like green tea`, `remind me ...`.

## Technology stack

**Core:** Python, FastAPI, Uvicorn, SQLite, HTTPX, APScheduler, SymPy, pandas, PyMuPDF, pypdf, python-docx, openpyxl, python-pptx, BeautifulSoup, cryptography. Versions are pinned in [`requirements.txt`](requirements.txt).

**Optional integrations:** MongoDB, S3-compatible storage, Groq, Gemini, OpenRouter, Mistral, NVIDIA NIM, Ollama (code generation route only), Tavily, Google, GitHub.

**Optional packages:** ChromaDB, sentence-transformers, PyTorch, RapidOCR, edge-tts.

## Roadmap

| Phase | Title | Status |
|---|---|---|
| 1 | Audit, baseline and architecture | Complete |
| 2 | Backend refactoring and cleanup | Partial (accepted) |
| 3 | Security, persistence, deployment and backups | Complete (live deploy unverified) |
| 4 | AI brain, LLM routing and reasoning | Complete (live providers unverified) |
| 5 | Memory, knowledge, research and verification | Complete (local verification) |
| 6 | Proactive intelligence and events | Complete (local verification) |
| 7 | Autonomous intelligence and agents | Complete (local verification) |
| 8 | Multimodal perception, identity and security | Not started |
| 9 | World model and computer operation | Not started |
| 10 | Final integration and self-improvement | Not started |

Details: [phase status](docs/PHASE_STATUS.md).

## Security and privacy

- Telegram access is limited to one owner ID. With no ID set, restricted actions are not authorised.
- At the default level L1, agent actions need your approval. `/estop` engages a kill switch that persists across restarts until `/resume`.
- Long-term memory is encrypted **only if** `JARVIS_MEMORY_KEY` is set. This does not encrypt the whole database. Losing the key makes that data unreadable.
- There is no biometric authentication and no end-to-end encryption.
- Never commit tokens or database files containing personal data.

> [!WARNING]
> Do not run `interfaces/telegram_bot.py`. It is a separate, older-style entry point that the main app does not import. It passes model-generated PowerShell to the local machine with `ExecutionPolicy Bypass`, asking approval only for commands matching a short blocklist. It does not use the governance system described above.

## Testing and limitations

Verified on 2026-12-22, Linux, Python 3.12:

| Check | Result |
|---|---|
| `python -m pytest -q` | 883 passed, 1 skipped, 20 warnings |
| `python scripts/e2e_telegram_smoke.py` (mocked) | 10/10 passed |
| Local start, `/health` and `/ready` | Healthy and ready |

Known limitations:

- No live Telegram, LLM provider, Google, MongoDB or Render test is included in these results.
- Windows and Android builds are unverified for this phase.
- The planner is rule-based, and steps run sequentially.
- `/trace <task id>` is intercepted by the code-trace command, so task traces are not reachable through it. Use `/tasks <id>`.
- Monitors poll on a scheduler tick and are not real-time; a sleeping free-tier host cannot run them.
- Ephemeral hosting can lose SQLite data on restart.
- Some legacy modules contain hard-coded personal profile details.

See [known issues](docs/KNOWN_ISSUES.md) and [untested areas](docs/UNTESTED.md).

## Contributing

Open an issue describing the change first. Keep changes focused, add tests, run the suite, and keep secrets and personal data out of commits.

## License

Licensing has not yet been specified. No license file is included, so do not assume permission to reuse or redistribute.
