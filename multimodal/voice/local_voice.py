"""Phase 8 local voice: offline speech-to-text, text-to-speech, wake word, voice-activity and barge-in.

Engines (free, offline, no paid service): ffmpeg (decode/encode), PocketSphinx (STT), espeak-ng (TTS),
openWakeWord ``hey_jarvis`` model and Silero VAD (both shipped inside the openwakeword wheel), onnxruntime.

Honest limits
* PocketSphinx is a small classic recogniser: usable for short, clear phrases, often wrong on others. Each result is
  labelled ``approximate``; when a provider-based transcriber is configured it is still tried first by ``main.py``.
* Wake-word and VAD work on 16 kHz mono PCM. The live microphone loop (``scripts/hands_free.py``) needs audio hardware
  and has NOT been verified here; everything in this module is exercised on audio files/streams.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

SAMPLE_RATE = 16_000
MAX_AUDIO_BYTES = 25 * 1024 * 1024
FFMPEG_TIMEOUT = 40


class AudioError(Exception):
    """Audio could not be decoded/encoded (reported to the user in plain words)."""


def decode_to_pcm16k(data: bytes, *, max_seconds: int = 120) -> np.ndarray:
    """Decode any container/codec ffmpeg understands (OGG/Opus voice notes, MP3, WAV, MP4 ...) to 16 kHz mono int16."""
    if not data:
        raise AudioError("the audio is empty")
    if len(data) > MAX_AUDIO_BYTES:
        raise AudioError("the audio is larger than 25 MB")
    if not shutil.which("ffmpeg"):
        raise AudioError("ffmpeg is not installed")
    with tempfile.TemporaryDirectory(prefix="aria-aud-") as tmp:
        src = os.path.join(tmp, "in.bin")
        Path(src).write_bytes(data)
        try:
            out = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", src, "-vn", "-t", str(max_seconds), "-ac", "1",
                                  "-ar", str(SAMPLE_RATE), "-f", "s16le", "pipe:1"], capture_output=True, timeout=FFMPEG_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise AudioError("decoding took too long")
    if out.returncode != 0 or not out.stdout:
        raise AudioError("that doesn't look like audio I can decode")
    return np.frombuffer(out.stdout, dtype=np.int16)


@dataclass
class STTResult:
    ok: bool
    text: str = ""
    engine: str = "pocketsphinx"
    approximate: bool = True
    error: str = ""
    seconds: float = 0.0


class LocalSTT:
    def available(self) -> bool:
        try:
            import pocketsphinx  # noqa: F401
            return bool(shutil.which("ffmpeg"))
        except Exception:
            return False

    def transcribe_pcm(self, pcm: bytes | np.ndarray) -> STTResult:
        try:
            from pocketsphinx import Decoder
        except Exception:
            return STTResult(False, error="speech recognition (pocketsphinx) is not installed")
        raw = pcm.tobytes() if isinstance(pcm, np.ndarray) else bytes(pcm)
        if len(raw) < SAMPLE_RATE * 2 // 4:
            return STTResult(False, error="the recording is too short")
        d = Decoder(samprate=SAMPLE_RATE, loglevel="FATAL")
        d.start_utt()
        d.process_raw(raw, False, True)
        d.end_utt()
        hyp = d.hyp()
        text = (hyp.hypstr if hyp else "").strip()
        if not text:
            return STTResult(False, error="I couldn't make out any words", seconds=len(raw) / 2 / SAMPLE_RATE)
        return STTResult(True, text, seconds=len(raw) / 2 / SAMPLE_RATE)

    def transcribe_sync(self, data: bytes) -> STTResult:
        try:
            return self.transcribe_pcm(decode_to_pcm16k(data))
        except AudioError as exc:
            return STTResult(False, error=str(exc))

    async def transcribe(self, data: bytes) -> STTResult:
        return await asyncio.to_thread(self.transcribe_sync, data)


class LocalTTS:
    MAX_CHARS = 600

    def available(self) -> bool:
        return bool(shutil.which("espeak-ng") and shutil.which("ffmpeg"))

    def synthesize_sync(self, text: str, *, voice: str = "en-us", speed: int = 150) -> bytes:
        """Return OGG/Opus bytes (the format Telegram voice notes use)."""
        if not self.available():
            raise AudioError("espeak-ng/ffmpeg are not installed")
        text = " ".join(str(text or "").split())[: self.MAX_CHARS]
        if not text:
            raise AudioError("there is nothing to say")
        if not (voice.replace("-", "").replace("+", "").replace("_", "").isalnum() and 80 <= int(speed) <= 300):
            raise AudioError("invalid voice settings")
        try:
            wav = subprocess.run(["espeak-ng", "-v", voice, "-s", str(int(speed)), "--stdin", "--stdout"], input=text.encode(),
                                 capture_output=True, timeout=30)
            ogg = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", "pipe:0", "-c:a", "libopus", "-b:a", "32k",
                                  "-f", "ogg", "pipe:1"], input=wav.stdout, capture_output=True, timeout=30)
        except subprocess.TimeoutExpired:
            raise AudioError("speech synthesis took too long")
        if wav.returncode != 0 or ogg.returncode != 0 or not ogg.stdout:
            raise AudioError("speech synthesis failed")
        return ogg.stdout

    async def synthesize(self, text: str, **kw) -> bytes:
        return await asyncio.to_thread(self.synthesize_sync, text, **kw)


def _model_path(name: str) -> str:
    import openwakeword

    return os.path.join(os.path.dirname(openwakeword.__file__), "resources", "models", name)


class WakeWordDetector:
    """openWakeWord ``hey_jarvis`` (pre-trained neural model). Frames are 1280 samples (80 ms) of 16 kHz int16."""

    FRAME = 1280

    def __init__(self, threshold: float = 0.5, refractory_s: float = 2.0) -> None:
        from openwakeword.model import Model

        self.threshold, self.refractory = threshold, refractory_s
        self._model = Model(wakeword_model_paths=[_model_path("hey_jarvis_v0.1.onnx")])
        self._t = 0.0
        self._last = -1e9

    def reset(self) -> None:
        self._model.reset()
        self._t, self._last = 0.0, -1e9

    def feed(self, frame: np.ndarray) -> float | None:
        """Score one 80 ms frame; returns the score when a (new) wake word is detected, else None."""
        score = float(max(self._model.predict(frame).values()))
        t = self._t
        self._t += len(frame) / SAMPLE_RATE
        if score >= self.threshold and t - self._last >= self.refractory:
            self._last = t
            return score
        return None

    def scan(self, pcm: np.ndarray) -> list[tuple[float, float]]:
        """Offline scan of a whole recording: [(time_seconds, score)]."""
        self.reset()
        pcm = np.concatenate([np.zeros(SAMPLE_RATE, dtype=np.int16), pcm, np.zeros(SAMPLE_RATE, dtype=np.int16)])
        hits = []
        for i in range(0, len(pcm) - self.FRAME + 1, self.FRAME):
            s = self.feed(pcm[i:i + self.FRAME])
            if s is not None:
                hits.append((round(i / SAMPLE_RATE - 1.0, 2), round(s, 3)))
        return hits


class VoiceActivity:
    """Silero VAD (30 ms frames)."""

    FRAME = 480

    def __init__(self, threshold: float = 0.5) -> None:
        from openwakeword.vad import VAD

        self.threshold = threshold
        self._vad = VAD()

    def is_speech(self, frame: np.ndarray) -> bool:
        return float(self._vad.predict(frame, frame_size=self.FRAME)) >= self.threshold


class BargeIn:
    """Voice interruption: while ARIA is speaking, sustained user speech stops the playback."""

    def __init__(self, vad: VoiceActivity, on_interrupt: Callable[[], None], min_speech_ms: int = 240) -> None:
        self.vad, self.on_interrupt = vad, on_interrupt
        self.need = max(1, min_speech_ms // 30)
        self.run = 0
        self.speaking = False

    def start_speaking(self) -> None:
        self.speaking, self.run = True, 0

    def stop_speaking(self) -> None:
        self.speaking = False

    def feed(self, frame: np.ndarray) -> bool:
        if not self.speaking:
            return False
        self.run = self.run + 1 if self.vad.is_speech(frame) else 0
        if self.run >= self.need:
            self.speaking = False
            self.on_interrupt()
            return True
        return False


@dataclass
class HandsFreeEvents:
    events: list[tuple[float, str, str]] = field(default_factory=list)

    def add(self, t: float, kind: str, detail: str = "") -> None:
        self.events.append((round(t, 2), kind, detail))


class HandsFreeSession:
    """Wake word -> capture one utterance (until silence) -> transcribe -> speak the reply with barge-in.

    Pure logic over 16 kHz int16 audio; the caller supplies frames, so it runs identically on a file or a microphone.
    """

    def __init__(self, *, wake: WakeWordDetector, vad: VoiceActivity, stt: LocalSTT, respond: Callable[[str], str],
                 end_silence_ms: int = 900, max_utterance_s: float = 15.0, speak_seconds: Callable[[str], float] | None = None) -> None:
        self.wake, self.vad, self.stt, self.respond = wake, vad, stt, respond
        self.end_frames = end_silence_ms // 30
        self.max_frames = int(max_utterance_s * 1000 / 30)
        self.speak_seconds = speak_seconds or (lambda text: max(1.0, len(text.split()) * 0.4))

    def run(self, pcm: np.ndarray) -> HandsFreeEvents:
        ev = HandsFreeEvents()
        self.wake.reset()
        state, buf, silence, frames_in_utt = "idle", [], 0, 0
        speak_until, barge = 0.0, None
        pos = 0
        wf, vf = WakeWordDetector.FRAME, VoiceActivity.FRAME
        while pos + vf <= len(pcm):
            t = pos / SAMPLE_RATE
            if state == "idle":
                frame = pcm[pos:pos + wf]
                if len(frame) < wf:
                    break
                score = self.wake.feed(frame)
                pos += wf
                if score is not None:
                    ev.add(t, "wake_word", f"score={score:.2f}")
                    state, buf, silence, frames_in_utt = "listening", [], 0, 0
                continue
            frame = pcm[pos:pos + vf]
            pos += vf
            if state == "listening":
                buf.append(frame)
                frames_in_utt += 1
                silence = 0 if self.vad.is_speech(frame) else silence + 1
                if (silence >= self.end_frames and frames_in_utt > self.end_frames + 3) or frames_in_utt >= self.max_frames:
                    res = self.stt.transcribe_pcm(np.concatenate(buf))
                    ev.add(t, "utterance", res.text if res.ok else f"(not understood: {res.error})")
                    if res.ok:
                        reply = self.respond(res.text)
                        ev.add(t, "speaking", reply)
                        speak_until = t + self.speak_seconds(reply)
                        barge = BargeIn(self.vad, lambda tt=t: None)
                        barge.start_speaking()
                        state = "speaking"
                    else:
                        state = "idle"
                        self.wake.reset()
            elif state == "speaking":
                if t >= speak_until:
                    ev.add(t, "finished_speaking")
                    state = "idle"
                    self.wake.reset()
                elif barge is not None and barge.feed(frame):
                    ev.add(t, "interrupted", "user spoke over ARIA; playback stopped")
                    state, buf, silence, frames_in_utt = "listening", [], 0, 0
        return ev
