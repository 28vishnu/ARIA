"""Phase 8 local perception: images, documents and video analysed with locally installed engines only.

Engines (all optional, detected at run time, each reported in ``Perception.engines``):
  Pillow (decode, EXIF, colour, sharpness) - Tesseract via pytesseract (OCR) - OpenCV (QR codes, video frames) -
  dlib/face_recognition (face COUNT only) - pypdf / pypdfium2 (PDF text and scanned-page rendering) - python-docx.

Honesty rules
* No scene captioning: without a vision model ARIA reports measurable facts and OCR text and says so. (The existing
  Gemini-based ``ImageAnalyzer`` stays available as an optional extra and is NOT exercised here.)
* Faces are only counted. Identifying a person is only ever done by ``core.identity`` against the owner's own
  consented enrolment, never for strangers.
* Text read from images/documents/video is UNTRUSTED DATA: it is sanitised, injection-like text is redacted and
  flagged, and it is never executed or treated as an instruction.
"""
from __future__ import annotations

import io
import logging
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger("aria")

MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_PIXELS = 50_000_000
MAX_DOC_BYTES = 20 * 1024 * 1024
MAX_DOC_CHARS = 200_000
MAX_PDF_PAGES = 50
MAX_VIDEO_BYTES = 50 * 1024 * 1024
MAX_VIDEO_SECONDS = 600
OCR_TIMEOUT = 25


@dataclass
class Perception:
    kind: str
    ok: bool
    summary: str
    text: str = ""
    facts: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    engines: list[str] = field(default_factory=list)
    untrusted_flag: bool = False
    unavailable: list[str] = field(default_factory=list)


def capabilities() -> dict[str, bool]:
    """What this machine can really do right now (used by /status and honest error messages)."""
    def has(mod: str) -> bool:
        try:
            __import__(mod)
            return True
        except Exception:
            return False

    return {
        "image_decode": has("PIL"), "ocr": has("pytesseract") and bool(shutil.which("tesseract")),
        "qr": has("cv2"), "face_count": has("face_recognition"), "pdf_text": has("pypdf"),
        "pdf_scanned": has("pypdfium2") and has("pytesseract") and bool(shutil.which("tesseract")),
        "docx": has("docx"), "video": has("cv2"), "ffmpeg": bool(shutil.which("ffmpeg")),
        "stt": has("pocketsphinx") and has("soundfile") and bool(shutil.which("ffmpeg")),
        "tts": bool(shutil.which("espeak-ng")) and bool(shutil.which("ffmpeg")),
        "wake_word": has("openwakeword") and has("onnxruntime"),
    }


def _untrusted(text: str) -> tuple[str, bool]:
    from brain.research.web_research import sanitize_untrusted_text

    cleaned, flagged = sanitize_untrusted_text(text)
    return cleaned, bool(flagged)


# ---------------------------------------------------------------------------------------------- images
_COLOR_NAMES = [((0, 0, 0), "black"), ((255, 255, 255), "white"), ((128, 128, 128), "grey"), ((220, 40, 40), "red"),
                ((240, 140, 30), "orange"), ((240, 220, 40), "yellow"), ((40, 160, 60), "green"), ((40, 90, 220), "blue"),
                ((140, 60, 180), "purple"), ((120, 80, 40), "brown"), ((240, 150, 180), "pink"), ((60, 190, 200), "cyan")]


def _color_name(rgb: tuple[int, int, int]) -> str:
    return min(_COLOR_NAMES, key=lambda c: sum((a - b) ** 2 for a, b in zip(rgb, c[0])))[1]


def _ocr(img, timeout: int = OCR_TIMEOUT) -> tuple[str, float | None]:
    import pytesseract
    from PIL import ImageOps

    g = ImageOps.autocontrast(img.convert("L"))
    if max(g.size) < 1000:
        g = g.resize((g.width * 2, g.height * 2))
    text = pytesseract.image_to_string(g, timeout=timeout)
    data = pytesseract.image_to_data(g, output_type=pytesseract.Output.DICT, timeout=timeout)
    confs = [float(c) for c, w in zip(data["conf"], data["text"]) if str(w).strip() and float(c) >= 0]
    return text.strip(), (round(sum(confs) / len(confs), 1) if confs else None)


def analyze_image(data: bytes, *, ocr: bool = True, file_name: str = "image") -> Perception:
    caps = capabilities()
    if not caps["image_decode"]:
        return Perception("image", False, "I can't decode images here: Pillow is not installed.", unavailable=["Pillow"])
    from PIL import ExifTags, Image, ImageOps

    if not data:
        return Perception("image", False, "That image file is empty.")
    if len(data) > MAX_IMAGE_BYTES:
        return Perception("image", False, f"That image is larger than the {MAX_IMAGE_BYTES // 2**20} MB limit.")
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        probe = Image.open(io.BytesIO(data))
        fmt = probe.format or "unknown"
        probe.verify()
        img = Image.open(io.BytesIO(data))
        img.load()
    except Image.DecompressionBombError:
        return Perception("image", False, "That image has too many pixels for me to open safely.")
    except Exception:
        return Perception("image", False, "I couldn't read that file as an image (it may be corrupt or not an image).")
    warnings: list[str] = []
    try:
        exif = img.getexif()
        gps = bool(exif and (exif.get(ExifTags.Base.GPSInfo) or exif.get_ifd(ExifTags.IFD.GPSInfo)))
    except Exception:
        gps = False
    if gps:
        warnings.append("This photo contains GPS location data. I did not read or store it.")
    img = ImageOps.exif_transpose(img).convert("RGB")
    w, h = img.size
    engines = ["pillow"]
    small = img.copy()
    small.thumbnail((200, 200))
    luma = sum(small.convert("L").getdata()) / (small.width * small.height)
    pal = small.quantize(colors=3).convert("RGB").getcolors(maxcolors=10000) or []
    colors = []
    for _, rgb in sorted(pal, key=lambda c: -c[0]):
        n = _color_name(rgb)
        if n not in colors:
            colors.append(n)
    facts: dict[str, Any] = {"format": fmt, "width": w, "height": h, "megapixels": round(w * h / 1e6, 2),
                             "brightness": "dark" if luma < 70 else "bright" if luma > 180 else "medium",
                             "dominant_colors": colors[:3]}
    unavailable: list[str] = []
    try:
        import cv2
        import numpy as np

        arr = np.array(img)
        gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
        facts["sharpness"] = ("uniform (no detail)" if float(gray.std()) < 6 else
                              "blurry" if cv2.Laplacian(gray, cv2.CV_64F).var() < 60 else "sharp")
        ok, pts = False, None
        det = cv2.QRCodeDetector()
        val, pts, _ = det.detectAndDecode(arr)
        if val:
            facts["qr_code"] = val[:300]
        engines.append("opencv")
    except Exception:
        unavailable.append("opencv")
    if caps["face_count"]:
        try:
            import face_recognition
            import numpy as np

            scale = 1.0 if max(w, h) <= 1200 else 1200 / max(w, h)
            sm = img if scale == 1.0 else img.resize((int(w * scale), int(h * scale)))
            facts["faces"] = len(face_recognition.face_locations(np.array(sm)))
            engines.append("dlib-hog")
        except Exception:
            unavailable.append("face detector")
    else:
        unavailable.append("face detector (dlib)")
    text, flagged, conf = "", False, None
    if ocr:
        if caps["ocr"]:
            try:
                raw, conf = _ocr(img)
                cleaned = [_untrusted(line) for line in raw.splitlines() if line.strip()]
                text, flagged = "\n".join(c for c, _ in cleaned), any(f for _, f in cleaned)
                engines.append("tesseract")
            except Exception:
                warnings.append("Text recognition failed or timed out on this image.")
        else:
            unavailable.append("OCR (tesseract)")
    facts["ocr_confidence"] = conf
    parts = [f"This is a {w}×{h} {fmt} image ({facts['brightness']}, {facts.get('sharpness', 'sharpness unknown')}, "
             f"mostly {', '.join(colors[:3]) or 'unknown colours'})."]
    if "faces" in facts:
        n = facts["faces"]
        parts.append(f"I can see {n} face{'s' if n != 1 else ''}. I only count faces; I don't identify people."
                     if n else "I don't see any faces.")
    if "qr_code" in facts:
        parts.append(f"It contains a QR code that decodes to: {facts['qr_code']}")
    if text:
        parts.append(f"Text I could read{'' if conf is None else f' (confidence {conf:.0f}%)'}:\n{text[:1200]}")
    elif ocr and caps["ocr"]:
        parts.append("I couldn't find readable text in it.")
    parts.append("I can't describe the scene itself without a vision model; the above is what I can measure and read.")
    if flagged:
        warnings.append("The text in this image contains wording that looks like instructions to an AI. I treat it as data only.")
    return Perception("image", True, "\n".join(parts), text=text, facts=facts, warnings=warnings, engines=engines,
                      untrusted_flag=flagged, unavailable=unavailable)


# ------------------------------------------------------------------------------------------- documents
def _sniff_doc(data: bytes, name: str) -> str:
    if data[:5] == b"%PDF-":
        return "pdf"
    if data[:2] == b"PK" and (name.lower().endswith(".docx") or b"word/" in data[:4000] or b"[Content_Types]" in data[:200]):
        return "docx"
    ext = Path(name).suffix.lower()
    if ext in (".txt", ".md", ".csv", ".json", ".log", ".tsv", ".xml", ".html", ".htm", ".py", ".yaml", ".yml"):
        return "text"
    try:
        data[:4096].decode("utf-8")
        return "text" if b"\x00" not in data[:4096] else "unknown"
    except UnicodeDecodeError:
        return "unknown"


def _pdf_text(data: bytes) -> tuple[str, int, list[str], list[str]]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        raise ValueError("password-protected")
    n = len(reader.pages)
    pages = [(p.extract_text() or "").strip() for p in reader.pages[:MAX_PDF_PAGES]]
    engines, notes = ["pypdf"], []
    if sum(len(p) for p in pages) < 20 * max(1, len(pages)) and capabilities()["pdf_scanned"]:
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(data)
        out = []
        for i in range(min(len(pdf), MAX_PDF_PAGES, 10)):
            pil = pdf[i].render(scale=2).to_pil()
            out.append(_ocr(pil)[0])
        pages, engines = out, ["pypdfium2", "tesseract"]
        notes.append("This PDF has no text layer, so I read it with OCR (less exact than real text).")
    if n > MAX_PDF_PAGES:
        notes.append(f"Only the first {MAX_PDF_PAGES} of {n} pages were read.")
    return "\n\n".join(f"[page {i + 1}]\n{t}" for i, t in enumerate(pages) if t), n, engines, notes


def _sentences(text: str) -> list[str]:
    flat = re.sub(r"\[page \d+\]\n?", " ", text)
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n{2,}|\n(?=[-•*\d])", flat) if len(s.split()) >= 4]


def summarize_text(text: str, max_sentences: int = 3) -> list[str]:
    """Extractive summary: the most informative sentences, in original order. No invention."""
    from brain.verification.claim_verifier import content_terms

    sents = _sentences(text)
    if len(sents) <= max_sentences:
        return sents
    freq: dict[str, int] = {}
    for s in sents:
        for t in content_terms(s):
            freq[t] = freq.get(t, 0) + 1
    scored = sorted(range(len(sents)), key=lambda i: -(sum(freq[t] for t in content_terms(sents[i])) / (len(content_terms(sents[i])) ** 0.5 or 1)))
    return [sents[i] for i in sorted(scored[:max_sentences])]


def _focus(sentence: str, q: set[str], width: int = 160) -> str:
    """Trim a long passage to the part around the first matching query term (verbatim substring)."""
    if len(sentence) <= width:
        return sentence
    low = sentence.lower()
    pos = [i for t in q for i in [low.find(t[:5])] if i >= 0]
    start = max(0, (min(pos) if pos else 0) - 40)
    cut = sentence[start:start + width].strip()
    return ("…" if start else "") + cut + ("…" if start + width < len(sentence) else "")


def answer_from_text(text: str, question: str, k: int = 3, line_mode: bool = False) -> list[str]:
    """Return the passages of the text that best match a question (verbatim, never generated).
    ``line_mode`` treats each line as a unit (right for OCR of forms, receipts, signs)."""
    from brain.verification.claim_verifier import content_terms

    q = content_terms(question)
    if not q:
        return []
    units = [ln.strip() for ln in text.splitlines() if len(ln.split()) >= 2] if line_mode else _sentences(text)
    ranked = sorted(((len(q & content_terms(s)) / len(q), s) for s in units), key=lambda p: -p[0])
    return [_focus(s, q) for sc, s in ranked[:k] if sc >= 0.34]


def key_facts(text: str) -> dict[str, list[str]]:
    return {
        "dates": sorted(set(re.findall(r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* \d{1,2},? \d{4})\b", text)))[:8],
        "amounts": sorted(set(re.findall(r"(?:[$€£₹]\s?\d[\d,]*(?:\.\d+)?|\b\d[\d,]*(?:\.\d{2})\s?(?:USD|EUR|INR|GBP)\b)", text)))[:8],
        "emails": sorted(set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", text)))[:5],
    }


def parse_document(data: bytes, file_name: str = "document") -> Perception:
    if not data:
        return Perception("document", False, "That file is empty.")
    if len(data) > MAX_DOC_BYTES:
        return Perception("document", False, f"That file is larger than the {MAX_DOC_BYTES // 2**20} MB limit.")
    kind = _sniff_doc(data, file_name)
    caps = capabilities()
    warnings: list[str] = []
    engines: list[str] = []
    try:
        if kind == "pdf":
            if not caps["pdf_text"]:
                return Perception("document", False, "I can't read PDFs here: pypdf is not installed.", unavailable=["pypdf"])
            text, pages, engines, warnings = _pdf_text(data)
            meta = {"type": "PDF", "pages": pages}
        elif kind == "docx":
            if not caps["docx"]:
                return Perception("document", False, "I can't read Word files here: python-docx is not installed.", unavailable=["python-docx"])
            import docx

            d = docx.Document(io.BytesIO(data))
            rows = [" | ".join(c.text.strip() for c in r.cells) for t in d.tables for r in t.rows]
            text = "\n".join([p.text for p in d.paragraphs if p.text.strip()] + rows)
            engines, meta = ["python-docx"], {"type": "DOCX", "paragraphs": len(d.paragraphs), "tables": len(d.tables)}
        elif kind == "text":
            text = data.decode("utf-8", "replace")
            meta = {"type": "text", "lines": text.count("\n") + 1}
            engines = ["builtin"]
        else:
            return Perception("document", False, "I don't know how to read that file type. I can read PDF, Word (.docx) and plain text.")
    except ValueError as exc:
        return Perception("document", False, f"I couldn't open that document ({exc}).")
    except Exception:
        logger.warning("[Perception] document parse failed (corrupt or unsupported file)")
        return Perception("document", False, "I couldn't read that document; it may be corrupt.")
    if len(text) > MAX_DOC_CHARS:
        text, warnings = text[:MAX_DOC_CHARS], warnings + [f"Only the first {MAX_DOC_CHARS:,} characters were used."]
    text, flagged = _untrusted(text)
    if not text.strip():
        return Perception("document", True, f"This {meta['type']} contains no readable text.", facts=meta, warnings=warnings, engines=engines)
    facts = {**meta, "characters": len(text), "words": len(text.split()), **{k: v for k, v in key_facts(text).items() if v}}
    summ = summarize_text(text)
    lines = [f"{meta['type']} document: {facts['words']:,} words" + (f", {meta['pages']} pages." if "pages" in meta else ".")]
    if summ:
        lines.append("Main points (taken from the text):\n" + "\n".join(f"• {s[:240]}" for s in summ))
    kf = [f"{k}: {', '.join(v)}" for k, v in key_facts(text).items() if v]
    if kf:
        lines.append("Details I found: " + "; ".join(kf))
    if flagged:
        warnings.append("The document contains wording that looks like instructions to an AI. I treat it as data only.")
    return Perception("document", True, "\n".join(lines), text=text, facts=facts, warnings=warnings, engines=engines, untrusted_flag=flagged)


# ------------------------------------------------------------------------------------------------ video
def analyze_video(data: bytes, file_name: str = "video.mp4", *, transcribe: bool = True) -> Perception:
    caps = capabilities()
    if not caps["video"]:
        return Perception("video", False, "I can't analyse video here: OpenCV is not installed.", unavailable=["opencv"])
    if not data:
        return Perception("video", False, "That video file is empty.")
    if len(data) > MAX_VIDEO_BYTES:
        return Perception("video", False, f"That video is larger than the {MAX_VIDEO_BYTES // 2**20} MB limit.")
    import cv2
    import numpy as np
    from PIL import Image

    suffix = Path(file_name).suffix if re.fullmatch(r"\.[A-Za-z0-9]{1,5}", Path(file_name).suffix or "") else ".mp4"
    with tempfile.TemporaryDirectory(prefix="aria-vid-") as tmp:
        path = os.path.join(tmp, "in" + suffix)
        Path(path).write_bytes(data)
        cap = cv2.VideoCapture(path)
        try:
            if not cap.isOpened():
                return Perception("video", False, "I couldn't open that video (unsupported or corrupt).")
            n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 0)
            w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            dur = n / fps if fps > 0 else 0.0
            if dur > MAX_VIDEO_SECONDS:
                return Perception("video", False, f"That video is longer than {MAX_VIDEO_SECONDS // 60} minutes; please send a shorter clip.")
            idxs = sorted({int(i * max(n - 1, 0) / 5) for i in range(6)}) if n > 0 else [0]
            frames, prev, motion = [], None, []
            for i in idxs:
                cap.set(cv2.CAP_PROP_POS_FRAMES, i)
                ok, fr = cap.read()
                if not ok:
                    continue
                frames.append((i, Image.fromarray(cv2.cvtColor(fr, cv2.COLOR_BGR2RGB))))
                g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
                if prev is not None and prev.shape == g.shape:
                    motion.append(float(np.mean(cv2.absdiff(prev, g))))
                prev = g
        finally:
            cap.release()
        if not frames:
            return Perception("video", False, "I couldn't decode any frames from that video.")
        texts, faces, flagged_any, warnings, engines = [], 0, False, [], ["opencv"]
        for i, im in frames:
            buf = io.BytesIO()
            im.save(buf, "PNG")
            p = analyze_image(buf.getvalue())
            if p.text:
                texts.append(f"[{i / fps:.1f}s] {p.text[:200]}" if fps else p.text[:200])
            faces = max(faces, p.facts.get("faces", 0))
            flagged_any = flagged_any or p.untrusted_flag
            engines = sorted(set(engines + p.engines))
        transcript = ""
        if transcribe and caps["stt"]:
            try:
                from multimodal.voice.local_voice import LocalSTT

                r = LocalSTT().transcribe_pcm(_extract_audio(path))
                transcript = r.text
                engines.append("pocketsphinx")
            except Exception:
                pass
        avg_motion = (sum(motion) / len(motion)) if motion else 0.0
        facts = {"width": w, "height": h, "fps": round(fps, 2), "frames": n, "duration_s": round(dur, 2), "frames_sampled": len(frames),
                 "motion": "mostly still" if avg_motion < 2 else "some movement" if avg_motion < 20 else "lots of movement",
                 "max_faces_in_a_sampled_frame": faces}
        lines = [f"Video: {w}×{h}, {dur:.1f}s at {fps:.0f} fps. I looked at {len(frames)} frames spread across it; it is {facts['motion']}."]
        if faces:
            lines.append(f"Up to {faces} face(s) visible in the frames I sampled (counted, not identified).")
        lines.append("Text seen on screen:\n" + "\n".join(texts[:6]) if texts else "I didn't find readable text in the sampled frames.")
        if transcript:
            lines.append(f"Speech I could make out (approximate): {transcript[:400]}")
        lines.append("I sample a few frames; I can't follow everything that happens between them or describe scenes.")
        if flagged_any:
            warnings.append("Text in the video looks like instructions to an AI; I treat it as data only.")
        return Perception("video", True, "\n".join(lines), text="\n".join(texts), facts=facts, warnings=warnings, engines=engines, untrusted_flag=flagged_any)


def _extract_audio(video_path: str) -> bytes:
    from multimodal.voice.local_voice import decode_to_pcm16k

    return decode_to_pcm16k(Path(video_path).read_bytes(), max_seconds=120).tobytes()
