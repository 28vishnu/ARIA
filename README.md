# ARIA — Personal Intelligence System

<div align="center">

<img src="docs/assets/aria-banner.png" alt="ARIA Personal Intelligence System" width="100%">

**More than an AI chatbot. A personal intelligence system designed to understand, reason, learn, plan, and act.**

![Python](https://img.shields.io/badge/Python-3.12-0b1b33?logo=python&logoColor=22d3ee)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-0b1b33)
![Tests](https://img.shields.io/badge/tests-883_passed%2C_1_skipped-0e7490)
![Phase](https://img.shields.io/badge/roadmap-phase_7_of_10-1d4ed8)
![License](https://img.shields.io/badge/license-GPL--3.0-blue)

[Overview](#overview) · [Features](#features) · [Architecture](#architecture) · [Installation](#installation) · [Commands](#telegram-commands) · [Roadmap](#roadmap) · [Security](#security-and-privacy) · [License](#license)

</div>

---

## Overview

ARIA is a local-first, single-owner personal intelligence system built around a modular AI architecture.

It combines deterministic reasoning, persistent memory, knowledge retrieval, specialist agents, task planning, execution, verification, and permission-controlled automation.

Unlike a conventional chatbot, ARIA is designed around a persistent intelligence core that can support multiple interfaces and tools while keeping ownership, security, and execution control with the user.

**Current development status:** Phase 7 of the planned 10-phase roadmap. Phases 1–7 have been implemented and locally tested. Phases 8–10 remain planned.

### Core vision

The long-term goal is to build a personal intelligence system capable of:

- Understanding natural-language instructions and user goals.
- Reasoning and planning through deterministic systems.
- Maintaining persistent memory and a growing knowledge base.
- Researching information and identifying supporting evidence.
- Coordinating specialist agents and tools.
- Executing tasks with permission checks and verification.
- Perceiving information through voice, images, and other modalities.
- Interacting with computers and connected devices under user authorization.
- Learning from verified outcomes and safely preparing future improvements.

These are long-term project goals. Not all capabilities are implemented or verified yet.

### Local-first design

External LLM calls are disabled by default through `ARIA_STRICT_NO_LLM=1`, and live web lookup is disabled by default through `JARVIS_ENABLE_WEB=0`.

Mathematics, commands, memory, and local knowledge-pack answers can work without an external AI provider.

Telegram is still a cloud service, and enabled third-party integrations may transmit data to their respective providers.

---

## Project Status

| Item | Current status |
|---|---|
| Current phase | Phase 7 |
| Planned roadmap | 10 phases |
| Backend | FastAPI |
| Main interface | Telegram |
| Primary database | SQLite |
| Local test suite | 883 passed, 1 skipped |
| Telegram smoke test | 10/10 passed with mocked API |
| Live external integrations | Not fully verified |
| Phases 8–10 | Planned |

**Verification environment:** Linux, Python 3.12, December 22, 2026.

The test results represent local verification, not proof that every external integration or deployment environment works.

---

## Screenshots

Real screenshots of ARIA's Telegram interface and responses can be added here.

Suggested directory:

`docs/screenshots/`

Example:

```markdown
![ARIA Telegram conversation](docs/screenshots/telegram-chat.png)

![ARIA task execution](docs/screenshots/task-execution.png)

![ARIA status](docs/screenshots/aria-status.png)
```

Only use genuine screenshots from a running ARIA instance.

---

## Features

Feature status definitions:

- **Implemented:** Present and covered by local tests.
- **Partial:** Implemented with limited scope.
- **Experimental:** Present but not sufficiently verified for real-world use.
- **Planned:** Not yet implemented as a complete capability.

| Capability | Status | Description |
|---|---|---|
| Mathematics and tutoring | Implemented | Arithmetic, algebra, calculus, matrices, statistics, conversions, quizzes and explanations |
| Knowledge and retrieval | Implemented | Source-backed answers from a local knowledge pack and document handling |
| Web research | Partial | Opt-in research with evidence-labelled answers; requires a search provider |
| Persistent memory | Implemented | View, correct, forget and export memories; optional encryption |
| Goal planning | Partial | Deterministic goal decomposition for supported task types |
| Specialist agents | Implemented | Tool allowlists, handoffs and autonomy levels |
| Task execution | Implemented | Step execution, verification and bounded retries |
| Learning | Partial | Records verified outcomes and user corrections; no model training |
| Events and automation | Implemented | Rules, reminders, digests, briefings and monitoring |
| Telegram interface | Partial | Commands and approval buttons; Bot API testing is mocked |
| Permissions and governance | Implemented | Autonomy levels, approvals, kill switch and audit logging |
| Gmail, Calendar, Drive, GitHub | Experimental | Read-oriented connectors; live accounts unverified |
| Autonomous development | Experimental | Engineering sessions with approval gates |
| Device control and simulation | Experimental | Gated tools; real hardware and live services unverified |
| Android application | Experimental | Source exists; release build unverified |
| Voice and vision | Planned | Future multimodal capabilities |
| Desktop and computer operation | Planned | Future computer interaction capabilities |

---

## Architecture

ARIA follows a modular architecture built around a central intelligence core.

### Overall architecture

```mermaid
flowchart LR
    U["Owner"] --> T["Telegram"]
    U --> A["API Clients"]

    T --> F["FastAPI"]
    A --> F

    F --> R["Local Router"]

    R --> M["Mathematics and Memory"]
    R --> K["Knowledge"]
    R --> P["Planner and Agents"]
    R --> C["Cognitive Core"]

    C -.->|"Optional"| L["LLM Providers"]

    P --> G["Governance and Approvals"]

    M --> S[("SQLite / Optional MongoDB")]
    P --> S
```

### Task lifecycle

```mermaid
flowchart TD
    G["User Goal"] --> D["Decompose and Validate Plan"]
    D --> A{"Approval Needed?"}

    A -->|Yes| W["Approve or Deny"]
    A -->|No| E["Execute Step"]

    W -->|Approve| E
    W -->|Deny| X["Stop"]

    E --> V{"Verified?"}

    V -->|No, retries left| E
    V -->|Yes| N["Record Outcome"]
    V -->|Failed| Q["Skip Dependent Steps"]

    N --> Z["Done / Partial / Failed"]
    Q --> Z
```

### Knowledge and retrieval

```mermaid
flowchart LR
    Q["User Question"] --> C["Retrieval Cache"]
    C --> P[("Local Knowledge Pack")]
    P --> A["Answer with Sources"]

    Q -.->|"/research, web enabled"| W["Search Provider"]
    W -.-> H["Safety Checks and Claim Verification"]
    H -.-> E["Evidence-Labelled Answer"]
```

### Specialist agents

```mermaid
flowchart LR
    G["Goal"] --> O["Orchestrator"]

    O --> R["Researcher"]
    O --> T["Tutor"]
    O --> S["Other Specialists"]

    R --> X["Tool Runner"]
    T --> X
    S --> X

    X --> C["Critic and Result Summary"]
```

### Future integration

The following capabilities belong to the remaining roadmap and should not be considered completed features.

```mermaid
flowchart LR
    P7["Phase 1–7: Intelligence Core"]
    P8["Phase 8: Perception and Identity"]
    P9["Phase 9: World Model and Computer Operation"]
    P10["Phase 10: Final Integration and Self-Improvement"]

    P7 -.-> P8
    P8 -.-> P9
    P9 -.-> P10
```

**Architecture principle:** One intelligence core, multiple interfaces.

The future vision is to allow different interfaces and applications to use the same ARIA brain rather than creating separate disconnected assistants.

---

## Repository Structure

```text
ARIA/
├── main.py
├── api/
│   └── REST API routers
├── brain/
│   └── Cognition, memory, knowledge and development
├── core/
│   └── Planner, agents, governance and events
├── integrations/
│   └── Google, GitHub and external services
├── storage/
│   └── SQLite and object storage
├── skills/
├── actions/
├── plugins/
├── multimodal/
├── android/
├── scripts/
├── deploy/
├── tests/
├── docs/
│   ├── assets/
│   └── screenshots/
├── requirements.txt
├── requirements-dev.txt
├── requirements-optional.txt
├── .env.example
├── LICENSE
└── README.md
```

---

## Installation

### Prerequisites

- Python 3.12
- pip
- Git
- A Telegram account if using the Telegram interface

Run commands from the directory containing `main.py`.

### 1. Clone the repository

```bash
git clone YOUR_REPOSITORY_URL
cd ARIA
```

Replace `YOUR_REPOSITORY_URL` with your actual repository URL.

### 2. Create a virtual environment

```bash
python -m venv .venv
```

Activate it:

**Linux / macOS**

```bash
source .venv/bin/activate
```

**Windows PowerShell**

```powershell
.venv\Scripts\Activate.ps1
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

For development and testing:

```bash
pip install -r requirements-dev.txt
```

Optional packages for vector search, OCR and speech are listed in:

```text
requirements-optional.txt
```

### Configuration

The `.env.example` file lists available settings.

`ENVIRONMENT.md` explains the environment configuration.

The application reads process environment variables. It does not automatically load a `.env` file.

Important variables:

| Variable | Purpose |
|---|---|
| `TELEGRAM_TOKEN` | Telegram bot token from BotFather |
| `ALLOWED_TELEGRAM_USER_ID` | Numeric Telegram owner ID |
| `JARVIS_TELEGRAM_MODE` | `polling` or `webhook` |
| `JARVIS_PUBLIC_URL` | Public HTTPS URL for webhook mode |
| `TELEGRAM_WEBHOOK_SECRET` | Webhook authentication secret |
| `JARVIS_DB_PATH` | SQLite database location |
| `JARVIS_MEMORY_KEY` | Optional long-term memory encryption key |
| `JARVIS_TOKEN_KEY` | Encryption key required by Google connectors |

Never commit real credentials or secrets.

### Start ARIA

Set the required environment variables.

**Linux / macOS**

```bash
export TELEGRAM_TOKEN="your-token"
export ALLOWED_TELEGRAM_USER_ID="your-numeric-id"
export JARVIS_TELEGRAM_MODE=polling
```

**Windows PowerShell**

```powershell
$env:TELEGRAM_TOKEN="your-token"
$env:ALLOWED_TELEGRAM_USER_ID="your-numeric-id"
$env:JARVIS_TELEGRAM_MODE="polling"
```

Start the application:

```bash
uvicorn main:app --host 127.0.0.1 --port 8000
```

Check the health endpoints:

```text
http://127.0.0.1:8000/health
http://127.0.0.1:8000/ready
```

### Knowledge pack

To use local knowledge retrieval, install a knowledge pack:

```bash
python scripts/fetch_knowledge_pack.py
```

This requires network access. See `JARVIS_INGESTION_GUIDE.md` for details.

### Deployment documentation

- Render: `docs/DEPLOY_RENDER_FREE.md`
- Oracle Cloud: `docs/DEPLOY_ORACLE_FREE.md`
- Deployment and rollback: `DEPLOYMENT_AND_ROLLBACK.md`

---

## Telegram Commands

Send `/help` to see the available commands.

Command availability depends on configuration and enabled integrations.

| Area | Commands | Example |
|---|---|---|
| Basics | `/start`, `/help`, `/status`, `/clear`, `/sources`, `/level` | `/level beginner` |
| Memory | `/memory` | `/memory forget 2` |
| Research | `/research` | `/research solid-state batteries` |
| Planning | `/plan`, `/task`, `/tasks`, `/lessons` | `/plan research binary search` |
| Agents | `/agents`, `/agent`, `/tools` | `/agent research binary search` |
| Control | `/autonomy`, `/stop`, `/estop`, `/resume` | `/autonomy agent:researcher 2` |
| Automation | `/events`, `/rules`, `/monitor`, `/reminders`, `/briefing`, `/triggers` | `/briefing on 08:00` |
| Connections | `/connect`, `/disconnect`, `/connections`, `/privacy` | `/connect github` |
| Accounts | `/email`, `/calendar`, `/drive`, `/github`, `/repo` | `/email unread` |
| Coding | `/review`, `/trace`, `/snippet`, `/scaffold`, `/sandbox` | `/trace KeyError: 'id'` |
| Other | `/devices`, `/device`, `/osint`, `/simulate`, `/plugins` | `/simulate projectile speed=30 angle=40` |
| Engineering | `/master` | `/master help` |

Plain-language examples:

```text
Solve x^2 - 5x + 6 = 0
Quiz me on binary search
Remember that I like green tea
Remind me to study tomorrow
```

---

## Technology Stack

### Core technologies

- Python
- FastAPI
- Uvicorn
- SQLite
- HTTPX
- APScheduler
- SymPy
- pandas
- PyMuPDF
- pypdf
- python-docx
- openpyxl
- python-pptx
- BeautifulSoup
- cryptography

Exact dependency versions are maintained in `requirements.txt`.

### Optional integrations

- MongoDB
- S3-compatible storage
- Groq
- Gemini
- OpenRouter
- Mistral
- NVIDIA NIM
- Ollama
- Tavily
- Google APIs
- GitHub APIs

These integrations are optional and may require separate configuration or credentials.

### Optional packages

- ChromaDB
- sentence-transformers
- PyTorch
- RapidOCR
- edge-tts

---

## Roadmap

ARIA is being developed through a fixed 10-phase roadmap.

| Phase | Title | Status |
|---|---|---|
| 1 | Audit, baseline and architecture | Complete |
| 2 | Backend refactoring and cleanup | Partial — accepted |
| 3 | Security, persistence, deployment and backups | Complete — live deployment unverified |
| 4 | AI brain, LLM routing and reasoning | Complete — live providers unverified |
| 5 | Memory, knowledge, research and verification | Complete — local verification |
| 6 | Proactive intelligence and events | Complete — local verification |
| 7 | Autonomous intelligence and agents | Complete — local verification |
| 8 | Multimodal perception, identity and security | Not started |
| 9 | World model and computer operation | Not started |
| 10 | Final integration and self-improvement | Not started |

See `docs/PHASE_STATUS.md` for detailed phase information.

The roadmap is intended to complete the core ARIA vision. Future capabilities should be developed through controlled learning and updating rather than endless manual feature additions.

---

## Security and Privacy

Security and user control are central design principles.

Current protections include:

- Telegram access restricted to one configured owner ID.
- Autonomy levels L0–L3.
- Approval gates for controlled actions.
- Single-use approvals.
- Persistent emergency kill switch.
- Audit logging.
- Tool allowlists.
- Bounded execution retries.

### Important security notes

- Without an owner ID configured, restricted actions are not authorized.
- At the default autonomy level L1, agent actions require approval.
- `/estop` engages a kill switch that persists across restarts until `/resume`.
- Long-term memory is encrypted only when `JARVIS_MEMORY_KEY` is configured.
- This does not encrypt the entire database.
- Losing the encryption key can make encrypted data unreadable.
- There is currently no biometric authentication or end-to-end encryption.

Never commit tokens, credentials, or databases containing personal information.

> [!WARNING]
> **Do not run `interfaces/telegram_bot.py`.**
>
> This is a separate legacy entry point that the main application does not import. It passes model-generated PowerShell commands to the local machine using `ExecutionPolicy Bypass`, with approval based on a short blocklist. It does not use the governance system described in this README.

---

## Testing and Limitations

### Local verification results

Verified on December 22, 2026, using Linux and Python 3.12.

| Test | Result |
|---|---|
| `python -m pytest -q` | 883 passed, 1 skipped, 20 warnings |
| `python scripts/e2e_telegram_smoke.py` | 10/10 passed with mocked Telegram API |
| Local application startup | Successful |
| `/health` | Healthy |
| `/ready` | Ready |

These results reflect the local test environment and do not guarantee successful operation with every external service.

### Known limitations

- No live Telegram, LLM provider, Google, MongoDB or Render test is included in these results.
- Windows and Android builds are unverified for this phase.
- The planner is rule-based, and task steps run sequentially.
- `/trace <task id>` is intercepted by the code-trace command. Use `/tasks <id>` for task information.
- Monitors poll on a scheduler tick and are not real-time.
- A sleeping free-tier host cannot run continuous monitoring.
- Ephemeral hosting can lose SQLite data after a restart.
- Some legacy modules contain hard-coded personal profile details.
- External integrations may require additional credentials and configuration.

See:

- `docs/KNOWN_ISSUES.md`
- `docs/UNTESTED.md`

---

## Contributing

Contributions and suggestions are welcome.

Before submitting changes:

1. Open an issue describing the proposed change.
2. Keep changes focused and consistent with the existing architecture.
3. Add tests for new functionality.
4. Run the local test suite.
5. Avoid committing credentials, tokens or personal data.
6. Respect the project's license.

---

## License

ARIA is licensed under the **GNU General Public License v3.0 (GPL-3.0)**.

You are free to use, study, modify, and redistribute this software under the terms of the license.

If you distribute modified versions of ARIA, those versions must remain under GPL-3.0 and preserve the freedoms provided by the license.

See the [LICENSE](LICENSE) file for the complete license terms.

Copyright applies only to contributions and assets whose rights are held by their respective authors.

---

<div align="center">

**ARIA — One Intelligence. Multiple Possibilities.**

*Building a personal intelligence system, one phase at a time.*

</div>
