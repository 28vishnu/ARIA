"""Phase 8 multimodal routing for Telegram updates: photo / document / video / video note -> local perception;
enrolment and verification photos -> core.identity; ``/say`` -> local TTS voice note.

It is called from ``main.process_telegram_update`` before the text pipeline. It returns True when it fully handled the
update (a reply was sent) and False when the normal text/voice pipeline should continue. Voice/audio messages are left
to the existing voice pipeline (which now falls back to local offline STT).

Privacy: enrolment photos are held in memory only (never written to disk or the database) and discarded when
enrolment finishes or after 10 minutes. Faces of other people are never identified.
"""
from __future__ import annotations

import asyncio
import logging
import mimetypes
import time
from typing import Any

logger = logging.getLogger("aria")

API = "https://api.telegram.org"
MAX_DOWNLOAD = 20 * 1024 * 1024
PENDING_TTL = 600
_ENROLL_POOL: dict[str, dict] = {}
_HEAVY: asyncio.Semaphore | None = None


async def _heavy(fn, *args, **kw):
    """Run one CPU/memory-heavy engine at a time (OCR/face/video peak at 350-450 MB each on a small server)."""
    global _HEAVY
    if _HEAVY is None:
        _HEAVY = asyncio.Semaphore(1)
    async with _HEAVY:
        return await asyncio.to_thread(fn, *args, **kw)
_BLOCKED = "I'm sorry, I only process media from my owner."


class MediaError(Exception):
    """A user-presentable media problem."""


def media_ref(msg: dict) -> dict | None:
    if msg.get("photo"):
        best = max((p for p in msg["photo"] if isinstance(p, dict)), key=lambda p: p.get("file_size", 0) or p.get("width", 0) * p.get("height", 0), default=None)
        return {"kind": "photo", "file_id": best["file_id"], "file_name": "photo.jpg", "mime": "image/jpeg", "size": best.get("file_size", 0)} if best else None
    for kind in ("document", "video", "video_note", "animation"):
        d = msg.get(kind)
        if isinstance(d, dict) and d.get("file_id"):
            name = d.get("file_name") or ("video.mp4" if kind != "document" else "file")
            return {"kind": kind, "file_id": d["file_id"], "file_name": str(name)[:120], "mime": d.get("mime_type") or mimetypes.guess_type(name)[0] or "",
                    "size": d.get("file_size", 0)}
    return None


async def download(http_client: Any, token: str, ref: dict) -> bytes:
    if ref.get("size", 0) > MAX_DOWNLOAD:
        raise MediaError("That file is larger than 20 MB, which is the most I can download from Telegram.")
    r = await http_client.get(f"{API}/bot{token}/getFile", params={"file_id": ref["file_id"]})
    if not r.is_success or not r.json().get("ok"):
        raise MediaError("Telegram wouldn't let me download that file. Please send it again.")
    path = r.json()["result"].get("file_path")
    if not path:
        raise MediaError("Telegram didn't give me a download path for that file.")
    f = await http_client.get(f"{API}/file/bot{token}/{path}")
    if not f.is_success:
        raise MediaError("I couldn't download that file from Telegram.")
    if len(f.content) > MAX_DOWNLOAD:
        raise MediaError("That file is larger than 20 MB.")
    return f.content


async def send_voice(http_client: Any, token: str, chat_id: Any, ogg: bytes, caption: str = "") -> bool:
    r = await http_client.post(f"{API}/bot{token}/sendVoice", data={"chat_id": str(chat_id), "caption": caption[:200]},
                               files={"voice": ("reply.ogg", ogg, "audio/ogg")})
    return bool(r.is_success)


def _owner_ok(user_id: Any) -> bool:
    from core.approvals import owner_id

    return bool(owner_id()) and str(user_id) == str(owner_id())


def _caption_intent(caption: str) -> str:
    c = caption.lower()
    if any(k in c for k in ("verify me", "is this me", "it's me", "its me")):
        return "verify"
    if any(k in c for k in ("read", "ocr", "what does it say", "what does this say", "transcribe", "extract text")):
        return "read"
    return "summary"


def _format(p: Any) -> str:
    text = p.summary
    if p.warnings:
        text += "\n\n⚠ " + "\n⚠ ".join(p.warnings)
    if p.unavailable:
        text += "\n\n(Not available on this server: " + ", ".join(p.unavailable) + ")"
    if p.engines:
        text += "\n\n[" + p.kind + " analysis by: " + ", ".join(p.engines) + "]"
    return text


async def handle_update(msg: dict, *, http_client: Any, token: str, store: Any) -> bool:
    from brain.telegram.delivery import send_text

    chat_id = (msg.get("chat") or {}).get("id")
    user_id = (msg.get("from") or {}).get("id")
    text_in = (msg.get("text") or "").strip()
    if chat_id is None:
        return False

    async def say(t: str) -> None:
        await send_text(http_client, token, chat_id, t)

    try:
        if text_in.lower().startswith("/say"):
            if not _owner_ok(user_id):
                await say(_BLOCKED)
                return True
            from multimodal.voice.local_voice import AudioError, LocalTTS

            phrase = text_in[4:].strip()
            if not phrase:
                await say("Tell me what to say, for example: /say good morning")
                return True
            try:
                ogg = await LocalTTS().synthesize(phrase)
            except AudioError as exc:
                await say(f"I can't speak right now: {exc}.")
                return True
            if not await send_voice(http_client, token, chat_id, ogg):
                await say("I made the audio but Telegram wouldn't accept it.")
            return True
        ref = media_ref(msg)
        if ref is None or ref["kind"] in ("voice", "audio"):
            return False
        if not _owner_ok(user_id):
            await say(_BLOCKED)
            return True
        caption = (msg.get("caption") or "").strip()
        data = await download(http_client, token, ref)
        is_image = ref["kind"] == "photo" or ref["mime"].startswith("image/")
        pend_enroll = store.kv_get(f"enroll:{chat_id}") if store is not None else None
        pend_verify = store.kv_get(f"verify:{chat_id}") if store is not None else None
        now = time.time()
        if is_image and store is not None:
            if pend_enroll and pend_enroll["until"] > now:
                return await _enroll_photo(say, store, str(chat_id), str(user_id), data, pend_enroll)
            if (pend_verify and pend_verify["until"] > now) or _caption_intent(caption) == "verify":
                store.kv_set(f"verify:{chat_id}", None)
                from core.identity import IdentityService

                res = await _heavy(IdentityService(store).verify_face, str(user_id), data)
                await say(("✅ " if res["status"] == "match" else "❌ " if res["status"] in ("no_match", "locked") else "ℹ️ ") + res["message"])
                return True
        from multimodal import local_perception as lp

        if ref["kind"] in ("video", "video_note", "animation"):
            await say("Looking at the video…")
            p = await _heavy(lp.analyze_video, data, ref["file_name"])
        elif is_image:
            p = await _heavy(lp.analyze_image, data, ocr=True, file_name=ref["file_name"])
        else:
            p = await _heavy(lp.parse_document, data, ref["file_name"])
            if p.ok and p.text and store is not None:
                store.kv_set(f"lastdoc:{chat_id}", {"name": ref["file_name"], "text": p.text[:lp.MAX_DOC_CHARS], "at": now})
        out = _format(p)
        if p.ok and p.text and caption and _caption_intent(caption) == "summary" and "?" in caption:
            hits = lp.answer_from_text(p.text, caption, line_mode=p.kind == "image")
            out += ("\n\nFrom the text, about your question:\n" + "\n".join(f"• {h[:300]}" for h in hits)) if hits else "\n\nI couldn't find a passage that answers your question."
        if ref["kind"] == "document" and p.ok and p.kind == "document":
            out += "\n\nAsk follow-ups with /doc <your question>."
        await say(out)
        return True
    except MediaError as exc:
        await say(str(exc))
        return True
    except Exception:
        logger.exception("[Media] handling failed")
        await say("I couldn't process that file. Nothing was stored. Please try another file or format.")
        return True


async def _enroll_photo(say, store, chat_id: str, user_id: str, data: bytes, pend: dict) -> bool:
    from core.identity import MIN_ENROLL, IdentityService, encode_faces

    pool = _ENROLL_POOL.setdefault(chat_id, {"images": [], "t": time.time()})
    if time.time() - pool["t"] > PENDING_TTL:
        pool["images"] = []
    try:
        encs, n = await _heavy(encode_faces, data)
    except Exception:
        n = -1
    if n != 1:
        await say("That photo needs exactly one clear face (yours). Please send another.")
        return True
    pool["images"].append(data)
    pool["t"] = time.time()
    if len(pool["images"]) < MIN_ENROLL:
        await say(f"Photo {len(pool['images'])}/{MIN_ENROLL} received. Send another with a slightly different angle or lighting.")
        return True
    res = await _heavy(IdentityService(store).enroll_face, user_id, pool["images"], pend["consent"])
    _ENROLL_POOL.pop(chat_id, None)
    store.kv_set(f"enroll:{chat_id}", None)
    await say(("✅ " if res["ok"] else "❌ ") + res["message"])
    return True
