# Perception, voice, identity and vaults (Phase 8)

## What you can do in Telegram (owner only)
- Send a **photo**: ARIA reads text (OCR), decodes QR codes, counts faces, reports size/brightness/colours. With a question as caption ("what is the total due?") it quotes the matching line.
- Send a **PDF / Word / text file**: summary of the main points (taken from the text), dates/amounts/emails found, and `/doc <question>` follow-ups answered with verbatim passages. Scanned PDFs are read with OCR.
- Send a **video**: samples 6 frames (text + face count), motion level, and an approximate transcript of the audio track.
- Send a **voice note**: transcribed by your configured provider if any, otherwise by the offline fallback, then handled like typed text.
- `/say <text>`: ARIA replies with a voice note (espeak-ng -> OGG/Opus).
- `/enroll` -> `/enroll I consent to storing my face template` -> send 3 selfies; `/verify` + a photo; `/identity` (status), `/identity lock`, `/identity delete`, `/identity iris`.
- `/vault put|get|list|rm public|private|restricted ...`, `/perception` (what this server can really do).

## Engines (all free/offline) and what each can really do
| Capability | Engine | Real-world quality |
|---|---|---|
| OCR | Tesseract 5 | Clean/noisy printed text ~93-95% confidence in tests; English only; handwriting not supported |
| QR | OpenCV | Works on clear codes |
| Face detection/embedding | dlib HOG + ResNet via `face_recognition` | Same person, different photo: distance 0.34; different people: 0.83 (threshold 0.50). Small, frontal, public-domain test set only |
| Documents | pypdf, pypdfium2, python-docx | Text PDFs/DOCX/TXT; scanned PDFs through OCR (first 10 pages) |
| Video | OpenCV + OCR + STT | 6 sampled frames; cannot follow events between frames |
| STT | PocketSphinx | **Weak**: 23% WER on real clear human speech, 40-80% word loss on synthetic/compressed voice. Fine for short clear phrases, not for dictation |
| TTS | espeak-ng | Intelligible but robotic |
| Wake word | openWakeWord "hey jarvis" | Fired on synthetic "hey jarvis" (4/4 voices), silent on 3 negative clips incl. real human speech. **Not tested with a real person saying it or with a microphone** |
| VAD / barge-in | Silero VAD | Detects real speech vs silence |

No scene captioning: ARIA says so instead of guessing. The optional Gemini `ImageAnalyzer` was not exercised.

## Identity and vault security model (read before relying on it)
- Face templates are 128-number embeddings, encrypted with `JARVIS_IDENTITY_KEY`; no photos are stored; enrolment needs consent, 3 single-face consistent photos and a key. `/identity delete` erases everything.
- **There is no liveness detection.** A photo of the owner can pass a face check. So a face match is never the only factor: restricted vault items are encrypted with the owner's passphrase (never stored) and the face only gates access to the attempt.
- 5 wrong faces or passphrases lock that check for 15 minutes (an attacker can therefore also lock the owner out temporarily).
- Public tier readable by anyone who can reach ARIA; private = server key; restricted = passphrase + face step-up if a face is enrolled. All allowed and denied actions are audited without secrets.
- Iris recognition is **not implemented** (needs near-infrared hardware).
- The tested faces are public-domain official portraits, not private people who consented. Enrol yourself to test your own photos.

## Install
`apt-get install -y tesseract-ocr espeak-ng ffmpeg && pip install -r requirements-perception.txt`, then set `JARVIS_IDENTITY_KEY` (and `JARVIS_VAULT_KEY`). Run `/perception` in Telegram to see what is active.

## Resource use (measured, 1 vCPU x86_64)
OCR 2.8 s / 354 MB peak; face embedding 1.5 s first call, 0.5 s warm / 220 MB; STT 3.9 s for 11 s audio / 141 MB; wake word + VAD models 270 MB; 7.5 s video 5.4 s / 442 MB. Heavy jobs are serialised (one at a time). Disk for engines about 350 MB. Engines load per call, not at startup. A 512 MB host is too small for video; 1 GB is a realistic minimum. **aarch64 (Oracle Ampere free tier) and Windows are unverified**; `dlib-bin` may need to be compiled there.

## Demonstrations
`python scripts/phase8_demo.py <images|documents|video|voice|identity|vault|restart|telegram>`; saved output: `docs/PHASE_8_DEMO_OUTPUT.txt`. Fixtures: `tests/fixtures/phase8/` (see `LICENSES.md`).
