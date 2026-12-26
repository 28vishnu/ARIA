# ARIA Phase 8: Multimodal Perception, Voice, Identity and Vaults

**Status: complete for the verified scope; awaiting owner approval. Phase 9 NOT started.**
Environment: Linux x86_64, 1 vCPU, Python 3.12.3. Earlier reports: `docs/PHASE_5/6/7_COMPLETION_REPORT.md`. File-level changes: `CHANGELOG_PHASE_8.md`.

## 1. What was demonstrated with REAL engines (commands: `python scripts/phase8_demo.py <section>`; full output in `docs/PHASE_8_DEMO_OUTPUT.txt`)
| Section | Checks | Highlights |
|---|---|---|
| images | 11/11 | OCR invoice total at 94%, noisy rotated JPEG, QR decoded, faces counted never named, injection text redacted; non-image/empty/truncated/pixel-bomb rejected |
| documents | 9/9 | PDF/DOCX/TXT, scanned PDF via OCR, verbatim Q&A, no invented answer, corrupt/binary/injection handled |
| video | 4/4 | 3 on-screen texts read from sampled frames, approximate audio transcript; garbage/empty rejected |
| voice | 16/16 | STT on real human speech (WER 23%), TTS to valid OGG/Opus, wake word 4/4 positive and 0/3 false triggers, hands-free wake -> command -> reply -> barge-in |
| identity | 23/23 | consent/key/photo-count/no-face/two-face/mixed-identity refusals; held-out photo match d=0.344; stranger d=0.828; lockout; wrong key; erase |
| vault | 26/26 | tiers, stranger denied, face step-up gate, wrong passphrase lockout, audit without secrets |
| restart | 4/4 | two separate OS processes: enrolment and vault survive restart |
| telegram | 24/24 | photo+caption, PDF follow-ups, video, enrol/verify/`/say`/voice-note fallback; corrupt, 30 MB, non-owner refusals |

Demonstrations found and fixed real problems along the way: flat images mislabelled "blurry", OCR layout flattened, whole-blob answers instead of the matching line, tracebacks logged for user errors, a video fixture truncated by `-shortest`, and a missing step-up test (`/identity lock` added).

## 2. Tests (real output)
- Phase 7 baseline: `883 passed, 1 skipped`.
- Focused `tests/test_phase8_perception_identity.py`: `36 passed` (full engines).
- Full suite with all engines: `919 passed, 1 skipped, 0 failed` in the repo; the extracted-ZIP results are in section 7.
- Base requirements only (no optional engines): `897 passed, 23 skipped, 0 failed`. Skips are engine-dependent tests; the core degrades with "not installed" messages.

## 3. Test levels
**REAL**: all perception, voice, identity and vault execution above. **MOCKED**: only `FakeTelegram`, an in-memory Telegram Bot API serving real bytes, used to drive the real `main.process_telegram_update`. **Not run**: anything needing hardware, credentials or other platforms (section 5).

## 4. Measured resources (1 vCPU)
OCR 2.8 s / 354 MB; face embedding 0.5-1.5 s / 220 MB; STT 3.9 s per 11 s audio / 141 MB; wake word + VAD 270 MB; 7.5 s video 5.4 s / 442 MB. Heavy jobs run one at a time. About 350 MB disk for engines. Realistic minimum host: 1 GB RAM.

## 5. NOT VERIFIED / NOT IMPLEMENTED
- **Iris recognition: not implemented** (needs NIR camera + vetted algorithm). **Liveness detection: none**, so a photo of the owner can pass a face check; mitigated by passphrase-encrypted restricted vault, not solved.
- Live microphone, camera and screen capture; the live hands-free loop on real audio hardware.
- A real person saying "hey jarvis" (only synthetic voices tested).
- Live Telegram (no credentials here).
- aarch64 (Oracle Ampere) and Windows. `dlib-bin` may need compiling on ARM.
- Optional Gemini vision; any scene description (ARIA states it cannot).
- Face accuracy on your own photos, glasses, low light: the test faces are public-domain portraits, not consenting private people.
- Offline STT is weak; configure a provider STT for real voice use.

## 6. Setup
`apt-get install -y tesseract-ocr espeak-ng ffmpeg` then `pip install -r requirements-perception.txt`; set `JARVIS_IDENTITY_KEY` (enrolment is refused without it) and `JARVIS_VAULT_KEY`; set `ALLOWED_TELEGRAM_USER_ID`. In Telegram run `/perception`. Details: `docs/PERCEPTION_AND_IDENTITY.md`.

## 7. Delivery verification
Filled in the reply that accompanies this ZIP (archive integrity, clean extraction, tests run from the extracted copy, SHA-256), because a checksum cannot be embedded in the archive it describes.

## 8. Scope decision for you
`docs/ROADMAP_APPLICATIONS.md` maps the new application ecosystem onto Phases 8-10 with no Phase 11. It raises one scope question for Phase 10 (gateway + Command Center + 16 workspaces + provider layer + self-update + release is a lot); it does not affect Phase 9.
