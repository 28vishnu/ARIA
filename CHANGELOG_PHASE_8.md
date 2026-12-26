# Changelog: Phase 8 (relative to ARIA_Phase_7_Complete.zip)

## Added
- core/identity.py: consented face enrolment, encrypted templates, verification, unknown-user handling, lockout, step-up, erase
- core/vault.py: public / private / restricted vault with access control and audit
- multimodal/local_perception.py: image (OCR, QR, face count), document (PDF/DOCX/TXT/scanned), video analysis
- multimodal/voice/local_voice.py: offline STT, TTS, wake word, VAD, barge-in, hands-free session
- multimodal/telegram_media.py: Telegram photo/document/video/`/say` routing and enrolment/verification photo handling
- brain/telegram/identity_commands.py: `/enroll`, `/verify`, `/identity`, `/vault`, `/doc`, `/perception`
- scripts/phase8_demo.py, scripts/make_phase8_fixtures.py, scripts/__init__.py
- tests/test_phase8_perception_identity.py (36 tests)
- tests/fixtures/phase8/ (24 files) and tests/fixtures/phase8/LICENSES.md
- requirements-perception.txt (optional engines)
- docs/PERCEPTION_AND_IDENTITY.md, docs/PHASE_8_DEMO_OUTPUT.txt, docs/ROADMAP_APPLICATIONS.md, docs/PHASE_7_COMPLETION_REPORT.md
- CHANGELOG_PHASE_8.md

## Modified
- main.py: media hook before the voice/text pipeline in `process_telegram_update`; local offline STT fallback in `_transcribe_telegram_voice`
- brain/telegram/local_router.py: routes `/enroll /verify /identity /vault /doc /perception`
- .env.example: JARVIS_IDENTITY_KEY, JARVIS_VAULT_KEY, ALLOWED_TELEGRAM_USER_ID notes
- docs/PHASE_STATUS.md, docs/VERIFICATION_MATRIX.md, docs/KNOWN_ISSUES.md (KI-023..KI-031), JARVIS_CONTEXT.md
- PHASE_COMPLETION_REPORT.md (now Phase 8)

## Removed
- None.

## Schema / data
No schema change. New local-store keys only: `identity:*`, `vault:*`, `enroll:*`, `verify:*`, `lastdoc:*`. Rollback: deploy the Phase 7 ZIP; these keys are ignored. Delete them with `/identity delete` and `/vault rm` first if you want biometrics gone.
