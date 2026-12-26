# Documentation Index

This directory contains the current Phase 1 baseline documentation alongside preserved historical docs from earlier ARIA/JARVIS iterations. Historical files are kept for auditability and are marked **SUPERSEDED** where their claims no longer match verified runtime results.

## Canonical Phase 1+ Documents

| Document | Purpose |
| --- | --- |
| [AUDIT.md](AUDIT.md) | Source-verified Phase 1 baseline audit separating source evidence, doc claims, runtime behavior, and recommendations. |
| [VERIFICATION_MATRIX.md](VERIFICATION_MATRIX.md) | Feature-by-feature verification status matrix (evidence-backed only). |
| [ARCHITECTURE_TARGET.md](ARCHITECTURE_TARGET.md) | Proposed target architecture preserving ARIA compatibility. |
| [DECISIONS.md](DECISIONS.md) | Architecture Decision Records (ADRs 001–008) awaiting owner confirmation. |
| [PHASE_STATUS.md](PHASE_STATUS.md) | Official 10-phase roadmap status tracker with evidence and dates. |

## Root-Level Canonical Documents

- [JARVIS_CONTEXT.md](../JARVIS_CONTEXT.md) — Master context and non-negotiable rules (read first).
- [JARVIS_IMPLEMENTATION_STATUS.md](../JARVIS_IMPLEMENTATION_STATUS.md) — Updated with Phase 1 verified results.
- [README.md](../README.md) — Project overview and local run instructions.
- [ENVIRONMENT.md](../ENVIRONMENT.md) — Environment variable reference (placeholders only).
- [DEPLOYMENT_AND_ROLLBACK.md](../DEPLOYMENT_AND_ROLLBACK.md) — Deployment and rollback notes.

## Historical / Reference Docs (Preserved — Check Dates Before Relying)

> [!NOTE]
> Several earlier documents predate Phase 1 verification and contain stale statements (for example, "tests not run", "475 passed", or "/ready returns 503"). Those claims are **SUPERSEDED** by [AUDIT.md](AUDIT.md), [VERIFICATION_MATRIX.md](VERIFICATION_MATRIX.md), and [PHASE_STATUS.md](PHASE_STATUS.md).

- `JARVIS_FEATURE_REALITY_MATRIX.md` — **SUPERSEDED** by [VERIFICATION_MATRIX.md](VERIFICATION_MATRIX.md) (older snapshot: 475 tests, `/ready` 503).
- `JARVIS_MASTER_HANDOVER.md` — **SUPERSEDED** by [PHASE_STATUS.md](PHASE_STATUS.md) (older branch/test snapshot).
- `JARVIS_DUPLICATES_AND_DEAD_CODE.md` — Historical duplicate-module snapshot; re-verified in [AUDIT.md](AUDIT.md).
- `JARVIS_COMPLETE_PROJECT_MAP.md`, `JARVIS_DEPENDENCY_AND_CONFIGURATION_AUDIT.md`, `JARVIS_RUNTIME_FLOW.md`, `JARVIS_TELEGRAM_GAP_ANALYSIS.md`, `JARVIS_MASTER_IMPLEMENTATION_ROADMAP.md` — Earlier audit notes.
- `DEPLOY_RENDER_FREE.md`, `DEPLOY_ORACLE_FREE.md`, `DEPLOY_NONROOT_HOSTS.md` — Deployment guides for specific hosts.
- `GOOGLE_GITHUB_SETUP.md`, `AUTONOMY_AND_GOVERNANCE.md`, `AGENT_ECOSYSTEM.md`, `TOOL_ECOSYSTEM.md` — Subsystem guides.
- `JARVIS_KNOWLEDGE_BUILD.md`, `JARVIS_KNOWLEDGE_STATUS.md` — Knowledge pack build notes.
- `MASTER_PLAN.md`, `PROJECT_NOTES.md`, `PATH_AUDIT.md`, `OSINT_TOOL_EVALUATION.md`, `SIMULATION.md`, `UNTESTED.md` — Reference notes.
- Root-level `JARVIS_*.md` (`JARVIS_TAKEOVER_AUDIT.md`, `JARVIS_PHASE1_REPORT.md`..`JARVIS_PHASE4_REPORT.md`, `JARVIS_KNOWLEDGE_*.md`, etc.) — Historical reports; see [AUDIT.md](AUDIT.md) for current verified state.
