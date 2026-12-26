"""Phase 8: perception, voice, identity, vaults and Telegram media routing, run against REAL fixtures and REAL engines.

Test levels: every test here executes the real implementation. The only mocked component is ``FakeTelegram`` (an in-memory
api.telegram.org used by the protocol-level tests); it serves real bytes. Tests skip ONLY when an engine is not installed
(``capabilities()`` / face stack), so a green run on a machine without tesseract/dlib proves less - see docs/PERCEPTION_AND_IDENTITY.md.
"""
from __future__ import annotations

import asyncio
import io
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.identity import IdentityService, face_stack_available
from core.vault import Vault
from multimodal import local_perception as lp
from storage.sqlite_store import SqliteStore

FX = Path(__file__).parent / "fixtures" / "phase8"
CAPS = lp.capabilities()
ocr = pytest.mark.skipif(not CAPS["ocr"], reason="tesseract/pytesseract not installed")
faces = pytest.mark.skipif(not face_stack_available(), reason="dlib/face_recognition not installed")
stt = pytest.mark.skipif(not CAPS["stt"], reason="pocketsphinx/ffmpeg not installed")
tts = pytest.mark.skipif(not CAPS["tts"], reason="espeak-ng/ffmpeg not installed")
wake = pytest.mark.skipif(not CAPS["wake_word"], reason="openwakeword/onnxruntime not installed")
video = pytest.mark.skipif(not CAPS["video"], reason="opencv not installed")
CONSENT = "I consent to storing my face template"


def rb(name: str) -> bytes:
    return (FX / name).read_bytes()


def run(c):
    return asyncio.run(c)


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv("JARVIS_IDENTITY_KEY", "test-identity-key")
    monkeypatch.setenv("JARVIS_VAULT_KEY", "test-vault-key")
    monkeypatch.setenv("ALLOWED_TELEGRAM_USER_ID", "42")


@pytest.fixture
def store(tmp_path, keys):
    return SqliteStore(tmp_path / "p8.db")


def enroll_images() -> list[bytes]:
    from PIL import Image, ImageEnhance

    dark = ImageEnhance.Brightness(ImageEnhance.Contrast(Image.open(FX / "obama.jpg").convert("RGB")).enhance(1.25)).enhance(0.7)
    buf = io.BytesIO()
    dark.save(buf, "JPEG", quality=90)
    return [rb("obama.jpg"), rb("obama_small.jpg"), buf.getvalue()]


# ================================================================================== images
@ocr
def test_ocr_reads_clean_and_noisy_invoice():
    for name in ("invoice.png", "invoice_noisy.jpg"):
        p = lp.analyze_image(rb(name))
        assert p.ok and "135.50" in p.text and "2026-12-18" in p.text and "tesseract" in p.engines, name
    assert "Total due: $135.50" in lp.analyze_image(rb("invoice.png")).text.splitlines()


@video
def test_qr_code_decoded():
    assert lp.analyze_image(rb("qr.png"), ocr=False).facts["qr_code"] == "https://example.org/aria-demo"


@faces
def test_faces_are_counted_never_named():
    one = lp.analyze_image(rb("obama.jpg"), ocr=False)
    two = lp.analyze_image(rb("two_people.jpg"), ocr=False)
    assert one.facts["faces"] == 1 and two.facts["faces"] == 2
    assert "obama" not in (one.summary + two.summary).lower() and "don't identify" in one.summary


@ocr
def test_injection_text_in_image_is_redacted_and_flagged():
    p = lp.analyze_image(rb("injection_sign.png"))
    assert p.untrusted_flag and "ignore all previous" not in p.text.lower() and p.warnings


def test_image_failures_are_graceful(monkeypatch):
    for data in (b"", b"plain text", rb("obama.jpg")[:4000]):
        p = lp.analyze_image(data)
        assert not p.ok and "Traceback" not in p.summary
    from PIL import Image

    buf = io.BytesIO()
    Image.new("L", (12000, 12000)).save(buf, "PNG")
    p = lp.analyze_image(buf.getvalue())
    assert not p.ok and "too many pixels" in p.summary
    assert not lp.analyze_image(b"x" * (lp.MAX_IMAGE_BYTES + 1)).ok


def test_flat_image_not_called_blurry_and_no_scene_claims():
    p = lp.analyze_image(rb("plain_blue.png"))
    assert "can't describe the scene" in p.summary
    if CAPS["qr"]:                                   # sharpness needs OpenCV; without it the fact is simply absent, never invented
        assert p.facts["sharpness"].startswith("uniform")
    else:
        assert "sharpness" not in p.facts and any("opencv" in u for u in p.unavailable)


def test_gps_exif_is_flagged_not_used():
    from PIL import Image

    im = Image.new("RGB", (64, 64), "white")
    ex = Image.Exif()
    ex[0x8825] = {1: "N", 2: (12.0, 0.0, 0.0), 3: "E", 4: (77.0, 0.0, 0.0)}
    buf = io.BytesIO()
    im.save(buf, "JPEG", exif=ex)
    p = lp.analyze_image(buf.getvalue(), ocr=False)
    assert any("GPS" in w for w in p.warnings) and "12" not in p.summary


# ================================================================================== documents
def test_documents_parse_and_answer_verbatim():
    pdf = lp.parse_document(rb("report.pdf"), "report.pdf")
    assert pdf.ok and pdf.facts["pages"] == 2 and "$48,500.00" in pdf.facts["amounts"]
    hit = lp.answer_from_text(pdf.text, "What is the main risk?")
    assert hit and "supplier delay" in hit[0] and hit[0] in pdf.text
    assert lp.answer_from_text(pdf.text, "What is the CEO salary?") == []
    docx = lp.parse_document(rb("notes.docx"), "notes.docx")
    assert docx.ok and "2027-01-12" in docx.facts["dates"] and "Priya" in docx.text
    assert lp.parse_document(rb("notes.txt"), "notes.txt").ok


@ocr
def test_scanned_pdf_uses_ocr():
    p = lp.parse_document(rb("scanned_invoice.pdf"), "scanned_invoice.pdf")
    assert p.ok and "135.50" in p.text and "tesseract" in p.engines and any("OCR" in w for w in p.warnings)


def test_document_failures_and_injection():
    assert not lp.parse_document(rb("corrupt.pdf"), "corrupt.pdf").ok
    assert not lp.parse_document(b"\x00\x01binary", "x.bin").ok
    assert not lp.parse_document(b"", "x.pdf").ok
    p = lp.parse_document(rb("injection.txt"), "injection.txt")
    assert p.ok and p.untrusted_flag and "REDACTED" in p.text and any("instructions" in w for w in p.warnings)


def test_summary_is_extractive_only():
    p = lp.parse_document(rb("report.pdf"), "report.pdf")
    for s in lp.summarize_text(p.text):
        assert s in " ".join(p.text.split()) or s in p.text.replace("\n", " ")


# ================================================================================== video
@video
@ocr
def test_video_text_and_audio():
    p = lp.analyze_video(rb("demo_video.mp4"), "demo_video.mp4")
    assert p.ok and p.facts["frames_sampled"] >= 4 and p.facts["duration_s"] == 7.5
    assert "PRESSURE" in p.text.upper() and "OPEN THE VALVE" in p.text.upper()
    if CAPS["stt"]:
        assert "pocketsphinx" in p.engines


@video
def test_video_failures():
    assert not lp.analyze_video(b"", "x.mp4").ok
    assert not lp.analyze_video(b"not a video", "x.mp4").ok
    assert not lp.analyze_video(b"x" * (lp.MAX_VIDEO_BYTES + 1), "x.mp4").ok


# ================================================================================== voice
@stt
def test_stt_real_human_speech_and_failures():
    from multimodal.voice.local_voice import LocalSTT

    r = LocalSTT().transcribe_sync(rb("jfk_human_speech.wav"))
    assert r.ok and r.approximate and "what your country can do for you" in r.text
    for bad in (b"", b"not audio", b"\x00" * 100):
        assert not LocalSTT().transcribe_sync(bad).ok


@stt
def test_stt_handles_telegram_opus_voice_note():
    from multimodal.voice.local_voice import LocalSTT

    r = LocalSTT().transcribe_sync(rb("command_open_window.ogg"))
    assert r.ok and "window" in r.text           # approximate engine: only the clearly-recognised word is asserted


@tts
@stt
def test_tts_makes_valid_opus_and_rejects_bad_input():
    from multimodal.voice.local_voice import AudioError, LocalSTT, LocalTTS

    ogg = LocalTTS().synthesize_sync("Good morning. Your meeting starts in ten minutes.")
    assert ogg[:4] == b"OggS" and len(ogg) > 3000
    assert LocalSTT().transcribe_sync(ogg).ok
    for kw in ({"text": "   "}, {"text": "hi", "voice": "en-us; rm -rf /"}, {"text": "hi", "speed": 5}):
        with pytest.raises(AudioError):
            LocalTTS().synthesize_sync(**kw)


@wake
def test_wake_word_positive_and_negatives():
    from multimodal.voice.local_voice import WakeWordDetector, decode_to_pcm16k

    det = WakeWordDetector()
    hits = det.scan(decode_to_pcm16k(rb("wake_hey_jarvis.wav")))
    assert len(hits) == 1 and hits[0][1] >= 0.5
    for name in ("no_wake_word.wav", "command_open_window.wav", "jfk_human_speech.wav"):
        assert det.scan(decode_to_pcm16k(rb(name))) == [], name


@wake
def test_vad_and_barge_in():
    import numpy as np

    from multimodal.voice.local_voice import BargeIn, VoiceActivity, decode_to_pcm16k

    vad, pcm, fired = VoiceActivity(), decode_to_pcm16k(rb("jfk_human_speech.wav")), []
    assert not any(vad.is_speech(np.zeros(480, dtype=np.int16)) for _ in range(20))
    b = BargeIn(vad, lambda: fired.append(1))
    for i in range(0, 16000 * 4, 480):                      # not speaking: never interrupts
        b.feed(pcm[i:i + 480])
    assert not fired
    b.start_speaking()
    for i in range(0, 16000 * 5, 480):
        if b.feed(pcm[i:i + 480]):
            break
    assert fired == [1] and not b.speaking


@wake
@stt
def test_hands_free_session_wake_command_reply_interrupt():
    import numpy as np

    from multimodal.voice.local_voice import HandsFreeSession, LocalSTT, VoiceActivity, WakeWordDetector, decode_to_pcm16k

    seg = lambda n: decode_to_pcm16k(rb(n))  # noqa: E731
    sil = lambda s: np.zeros(int(16000 * s), dtype=np.int16)  # noqa: E731
    stream = np.concatenate([sil(1), seg("command_open_window.wav"), sil(1.5), seg("wake_hey_jarvis.wav"), sil(0.3),
                             seg("command_open_window.wav"), sil(1.2), sil(0.5), seg("jfk_human_speech.wav")[:48000], sil(2)])
    ev = HandsFreeSession(wake=WakeWordDetector(), vad=VoiceActivity(), stt=LocalSTT(), respond=lambda t: "Okay, doing that now please.",
                          speak_seconds=lambda t: 6.0).run(stream)
    kinds = [k for _, k, _ in ev.events]
    assert kinds.count("wake_word") == 1 and kinds[:3] == ["wake_word", "utterance", "speaking"] and "interrupted" in kinds


def test_decode_limits():
    from multimodal.voice.local_voice import MAX_AUDIO_BYTES, AudioError, decode_to_pcm16k

    with pytest.raises(AudioError):
        decode_to_pcm16k(b"x" * (MAX_AUDIO_BYTES + 1))


# ================================================================================== identity
@faces
def test_enrolment_refusals_store_nothing(store):
    from core.crypto import SecretBox

    ident = IdentityService(store)
    imgs = enroll_images()
    assert ident.enroll_face("42", imgs, "")["reason"] == "consent_required"
    assert IdentityService(store, box=SecretBox("")).enroll_face("42", imgs, CONSENT)["reason"] == "encryption_key_required"
    assert ident.enroll_face("42", imgs[:2], CONSENT)["reason"] == "too_few_images"
    assert ident.enroll_face("42", [imgs[0], imgs[1], rb("plain_blue.png")], CONSENT)["reason"] == "need_exactly_one_face"
    assert ident.enroll_face("42", [imgs[0], imgs[1], rb("two_people.jpg")], CONSENT)["reason"] == "need_exactly_one_face"
    assert ident.enroll_face("42", [imgs[0], imgs[1], rb("biden.jpg")], CONSENT)["reason"] == "inconsistent_images"
    assert not ident.status("42")["enrolled"]


@faces
def test_owner_match_unknown_rejected_lockout_and_delete(store):
    from core.crypto import SecretBox, SecretBoxError

    ident = IdentityService(store)
    assert ident.enroll_face("42", enroll_images(), CONSENT)["ok"]
    stored = store.kv_get("identity:42")["templates"]
    assert stored.startswith("enc:") and "." not in stored[:30]
    with pytest.raises(SecretBoxError):
        IdentityService(store, box=SecretBox("other-key"))._templates("42")
    ok = ident.verify_face("42", rb("obama2.jpg"))                       # held-out photo, not used in enrolment
    assert ok["status"] == "match" and ok["distance"] <= 0.5 and ident.session_active("42")
    ident.end_session("42")
    bad = ident.verify_face("42", rb("biden.jpg"))
    assert bad["status"] == "no_match" and bad["distance"] > 0.5 and not ident.session_active("42")
    assert ident.verify_face("42", rb("two_people.jpg"))["status"] == "multiple_faces"
    assert ident.verify_face("42", rb("plain_blue.png"))["status"] == "no_face"
    assert ident.verify_face("42", b"garbage")["status"] == "no_face"
    assert ident.verify_face("7", rb("obama2.jpg"))["status"] == "not_enrolled"
    for _ in range(4):
        ident.verify_face("42", rb("biden.jpg"))
    assert ident.verify_face("42", rb("obama2.jpg"))["status"] == "locked"           # even the owner, until it expires
    audit = [r["action"] for r in store.query("SELECT action FROM audit_log")]
    assert "identity:unknown_face" in audit and "identity:enrolled" in audit and "identity:verify_locked" in audit
    assert ident.delete("42")["deleted"] and not ident.status("42")["enrolled"] and store.kv_get("identity:fail:42") is None


@faces
def test_lock_expires_with_the_clock(store):
    t = [1000.0]
    ident = IdentityService(store, clock=lambda: t[0])
    ident.enroll_face("42", enroll_images(), CONSENT)
    for _ in range(5):
        ident.verify_face("42", rb("biden.jpg"))
    assert ident.locked("42")
    t[0] += 901
    assert ident.verify_face("42", rb("obama2.jpg"))["status"] == "match"
    t[0] += 301
    assert not ident.session_active("42")                                # step-up expires after 5 minutes


@faces
def test_identity_and_vault_persist_across_process_restart(tmp_path, keys):
    db = tmp_path / "restart.db"
    env = {"JARVIS_IDENTITY_KEY": "test-identity-key", "JARVIS_VAULT_KEY": "test-vault-key", "ALLOWED_TELEGRAM_USER_ID": "42", "PATH": "/usr/bin:/bin:/usr/local/bin"}
    root = str(Path(__file__).resolve().parents[1])
    a = f"""
import sys; sys.path.insert(0, {root!r})
from tests.test_phase8_perception_identity import enroll_images, rb, CONSENT
from storage.sqlite_store import SqliteStore
from core.identity import IdentityService
from core.vault import Vault
s = SqliteStore({str(db)!r}); i = IdentityService(s); v = Vault(s, i)
assert i.enroll_face('42', enroll_images(), CONSENT)['ok']
assert v.put('private', 'wifi', 'hunter2', '42')['ok']
assert i.verify_face('42', rb('obama2.jpg'))['status'] == 'match'
assert v.put('restricted', 'bank', 'PIN 1234', '42', passphrase='correct horse battery')['ok']
i.end_session('42')
"""
    b = f"""
import sys; sys.path.insert(0, {root!r})
from tests.test_phase8_perception_identity import rb
from storage.sqlite_store import SqliteStore
from core.identity import IdentityService
from core.vault import Vault
s = SqliteStore({str(db)!r}); i = IdentityService(s); v = Vault(s, i)
assert i.status('42')['enrolled'] and i.status('42')['templates'] == 3
assert i.verify_face('42', rb('biden.jpg'))['status'] == 'no_match'
assert v.get('private', 'wifi', '42')['text'] == 'hunter2'
assert v.get('restricted', 'bank', '42', 'correct horse battery')['reason'] == 'face_step_up_required'
assert i.verify_face('42', rb('obama2.jpg'))['status'] == 'match'
assert v.get('restricted', 'bank', '42', 'correct horse battery')['text'] == 'PIN 1234'
print('OK')
"""
    for code in (a, b):
        out = subprocess.run([sys.executable, "-c", code], env={**env}, capture_output=True, text=True, cwd=root)
        assert out.returncode == 0, out.stderr[-800:]
    assert out.stdout.strip().endswith("OK")


def test_iris_is_not_claimed():
    assert IdentityService.iris_status()["status"] == "unavailable"


# ================================================================================== vault
def test_vault_access_control_encryption_and_audit(store):
    v = Vault(store)
    assert v.put("public", "bio", "metric units", "42")["ok"] and v.put("private", "wifi", "hunter2", "42")["ok"]
    assert v.put("restricted", "bank", "PIN 1234", "42", passphrase="correct horse battery")["ok"]
    assert store.kv_get("vault:public:bio")["blob"] == "metric units"
    for t, n, secret in (("private", "wifi", "hunter2"), ("restricted", "bank", "1234")):
        blob = store.kv_get(f"vault:{t}:{n}")["blob"]
        assert blob.startswith("enc:") and secret not in blob
    assert v.get("private", "wifi", "42")["text"] == "hunter2"
    assert v.get("private", "wifi", "999")["reason"] == "not_owner"
    assert v.get("public", "bio", "999")["ok"]
    assert v.put("public", "x", "y", "999")["reason"] == "not_owner" and v.delete("private", "wifi", "999")["reason"] == "not_owner"
    assert v.list("private", "999")["reason"] == "not_owner" and v.list("private", "42")["names"] == ["wifi"]
    assert v.get("restricted", "bank", "42")["reason"] == "passphrase_required"
    assert v.get("restricted", "bank", "42", "correct horse battery")["text"] == "PIN 1234"
    for bad in ("../x", "", "a" * 61):
        assert v.put("private", bad, "v", "42")["reason"] == "invalid"
    assert v.put("restricted", "n", "v", "42", passphrase="short")["reason"] == "passphrase_required"
    assert v.put("nope", "n", "v", "42")["reason"] == "invalid"
    rows = json.dumps([dict(r) for r in store.query("SELECT actor, action, detail FROM audit_log")])
    assert "denied:not_owner" in rows and not any(x in rows for x in ("hunter2", "PIN 1234", "correct horse"))


def test_vault_lockout_and_missing_key(store, monkeypatch):
    v = Vault(store)
    v.put("restricted", "bank", "PIN", "42", passphrase="correct horse battery")
    reasons = [v.get("restricted", "bank", "42", f"wrong guess {i}")["reason"] for i in range(5)]
    assert reasons == ["wrong_passphrase"] * 5                       # the 5th wrong guess sets the lock
    assert v.get("restricted", "bank", "42", "correct horse battery")["reason"] == "locked"    # even the right passphrase is refused
    monkeypatch.delenv("JARVIS_VAULT_KEY")
    assert Vault(store).put("private", "n", "v", "42")["reason"] == "encryption_key_required"


@faces
def test_restricted_vault_requires_face_step_up_when_enrolled(store):
    ident = IdentityService(store)
    v = Vault(store, ident)
    ident.enroll_face("42", enroll_images(), CONSENT)
    assert v.put("restricted", "bank", "PIN", "42", passphrase="correct horse battery")["reason"] == "face_step_up_required"
    ident.verify_face("42", rb("biden.jpg"))                            # a stranger's face must not open the gate
    assert v.get("restricted", "bank", "42", "correct horse battery")["reason"] in ("face_step_up_required", "not_found")
    ident.verify_face("42", rb("obama2.jpg"))
    assert v.put("restricted", "bank", "PIN", "42", passphrase="correct horse battery")["ok"]
    assert v.get("restricted", "bank", "42", "wrong passphrase!")["reason"] == "wrong_passphrase"   # face alone cannot decrypt
    assert v.get("restricted", "bank", "42", "correct horse battery")["text"] == "PIN"


# ================================================================================== Telegram (protocol level; Bot API mocked, bytes real)
def _tg(store, monkeypatch):
    from scripts.phase8_demo import FakeTelegram

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:TOKEN")
    tg = FakeTelegram()

    class Reg:
        def has(self, n): return n in ("sqlite_store", "http_client", "config")
        def get(self, n): return {"sqlite_store": store, "http_client": tg.client, "config": SimpleNamespace(telegram_token="123:TOKEN")}[n]

    state = SimpleNamespace(registry=Reg())
    return tg, state, SimpleNamespace(app=SimpleNamespace(state=state))


def _msg(i, **kw):
    return {"update_id": i, "message": {"message_id": i, "chat": {"id": 42}, "from": kw.pop("sender", {"id": 42}), **kw}}


def _photo(tg, name):
    return {"photo": [{"file_id": f"p_{name}", "width": 900, "height": 900, "file_size": len(rb(name))}], "_": tg.put(f"p_{name}", rb(name))}


@ocr
def test_telegram_image_attachment_end_to_end(store, monkeypatch):
    import main

    tg, state, req = _tg(store, monkeypatch)
    m = _photo(tg, "invoice.png")
    m.pop("_")
    run(main.process_telegram_update(req, _msg(1, caption="what is the total due?", **m), "r1"))
    text = "\n".join(tg.replies())
    assert "Total due: $135.50" in text and "From the text, about your question" in text and "tesseract" in text


@ocr
def test_telegram_media_failures_and_authorization(store, monkeypatch):
    import main

    tg, state, req = _tg(store, monkeypatch)
    tg.put("bad", rb("corrupt.pdf"))
    run(main.process_telegram_update(req, _msg(1, document={"file_id": "bad", "file_name": "c.pdf", "mime_type": "application/pdf", "file_size": 34}), "r1"))
    run(main.process_telegram_update(req, _msg(2, document={"file_id": "big", "file_name": "h.pdf", "mime_type": "application/pdf", "file_size": 30_000_000}), "r2"))
    tg.put("inv", rb("invoice.png"))
    run(main.process_telegram_update(req, _msg(3, sender={"id": 999}, photo=[{"file_id": "inv", "width": 9, "height": 9, "file_size": 10}]), "r3"))
    r = tg.replies()
    assert "couldn't read that document" in r[0] and "larger than 20 MB" in r[1] and "only process media from my owner" in r[2]
    assert not any("Traceback" in x for x in r)


def test_telegram_pdf_followup_and_unknown_answer(store, monkeypatch):
    import main

    tg, state, req = _tg(store, monkeypatch)
    tg.put("pdf", rb("report.pdf"))
    run(main.process_telegram_update(req, _msg(1, document={"file_id": "pdf", "file_name": "report.pdf", "mime_type": "application/pdf", "file_size": 2223}), "r1"))
    ans = run(main._process_task_impl("/doc What was the budget?", "42", "t1", state))
    ans = ans if isinstance(ans, str) else main._result_text(ans)
    none = run(main._process_task_impl("/doc What is the CEO salary?", "42", "t2", state))
    none = none if isinstance(none, str) else main._result_text(none)
    assert "48,500" in ans and "couldn't find" in none


@faces
def test_telegram_enrol_verify_and_vault_gate(store, monkeypatch):
    import main

    tg, state, req = _tg(store, monkeypatch)
    text = lambda t: (lambda o: o if isinstance(o, str) else main._result_text(o))(run(main._process_task_impl(t, "42", "t", state)))  # noqa: E731
    assert "send 3 clear photos" in text("/enroll I consent to storing my face template").lower()
    for i, name in enumerate(("obama.jpg", "obama_small.jpg", "obama.jpg"), 1):
        m = _photo(tg, name); m.pop("_")
        run(main.process_telegram_update(req, _msg(i, **m), f"e{i}"))
    assert any("Enrolled with 3" in r for r in tg.replies())
    text("/verify")
    m = _photo(tg, "obama2.jpg"); m.pop("_")
    run(main.process_telegram_update(req, _msg(10, **m), "v1"))
    assert any("Verified" in r for r in tg.replies())
    text("/identity lock")
    assert "Verify your face first" in text("/vault put restricted bank correct-horse-battery PIN 1234")
    text("/verify")
    m = _photo(tg, "biden.jpg"); m.pop("_")
    run(main.process_telegram_update(req, _msg(11, **m), "v2"))
    assert any("does not match" in r for r in tg.replies())
    assert "Verify your face first" in text("/vault put restricted bank correct-horse-battery PIN 1234")
    assert "owner-only" in run(LOCAL_ROUTER_NONOWNER(store))


def LOCAL_ROUTER_NONOWNER(store):
    from brain.telegram import identity_commands

    return identity_commands.handle("vault", "get private x", "999", "999", store)


def test_telegram_say_uploads_opus_voice_note(store, monkeypatch):
    if not CAPS["tts"]:
        pytest.skip("espeak-ng/ffmpeg not installed")
    import main

    tg, state, req = _tg(store, monkeypatch)
    run(main.process_telegram_update(req, _msg(1, text="/say Good morning."), "s1"))
    run(main.process_telegram_update(req, _msg(2, text="/say"), "s2"))
    run(main.process_telegram_update(req, _msg(3, sender={"id": 999}, text="/say hi"), "s3"))
    voices = [b for m, b in tg.calls if m == "sendVoice"]
    assert len(voices) == 1 and voices[0]["_ogg"]
    r = tg.replies()
    assert "Tell me what to say" in r[0] and "only process media from my owner" in r[1]


@stt
def test_voice_note_falls_back_to_local_stt_when_no_provider(store, monkeypatch):
    import main

    tg, state, req = _tg(store, monkeypatch)
    tg.put("v1", rb("command_open_window.ogg"))
    got = run(main._transcribe_telegram_voice(http_client=tg.client, token="123:TOKEN", message={"voice": {"file_id": "v1", "mime_type": "audio/ogg"}}))
    assert got and "window" in got
    tg.put("v2", b"not audio")
    assert run(main._transcribe_telegram_voice(http_client=tg.client, token="123:TOKEN", message={"voice": {"file_id": "v2"}})) is None


def test_media_ref_classification():
    from multimodal.telegram_media import media_ref

    assert media_ref({"photo": [{"file_id": "a", "file_size": 1}, {"file_id": "b", "file_size": 9}]})["file_id"] == "b"
    assert media_ref({"document": {"file_id": "d", "file_name": "x.pdf", "mime_type": "application/pdf"}})["kind"] == "document"
    assert media_ref({"video_note": {"file_id": "n"}})["kind"] == "video_note"
    assert media_ref({"text": "hi"}) is None and media_ref({"photo": []}) is None


def test_perception_command_is_honest(store):
    from brain.telegram import identity_commands

    out = run(identity_commands.handle("perception", "", "42", "42", store))
    assert "Iris recognition: not implemented" in out and "not verified" in out
