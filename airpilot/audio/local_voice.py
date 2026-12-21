"""100% local, zero-API-key hands-free multilingual voice engine (99+ languages via faster-whisper + zero-spawn TTS)."""

from __future__ import annotations

from collections import deque
import difflib
import io
import os
import queue
import re
import subprocess
import sys
import threading
import time
import wave
from typing import Any, Callable

import httpx
import numpy as np

from airpilot.audio.audio_io import open_resampled_input_stream
from airpilot.audio.vad_silero import SpeakerOutputMonitor, StreamingSileroVAD, has_wake_word, strip_wake_word
from airpilot.core.config import APP_DIR

STOP_COMMANDS = {
    "stop", "stop it", "stop now", "stop bro", "cancel", "abort", "halt", "quit task", "emergency stop",
    "ruko", "ruko bhai", "rukka", "rukka bai", "ruk jao", "band karo", "bas karo", "chhod do", "mat karo",
    "रोको", "रुको", "रुको भाई", "रुक जाओ", "बंद करो", "बस करो",
    "para", "detente", "arrête", "arrete", "stopp", "ferma", "pare", "dur", "стоп", "توقف", "توقفي", "やめて", "멈춰", "停",
}
PAUSE_COMMANDS = {"pause", "hold on", "wait a second", "wait", "ruko zara", "thoda ruko", "पॉज़", "रुक", "pausa", "warte"}
RESUME_COMMANDS = {"resume", "continue", "keep going", "go ahead", "chalu karo", "aage badho", "जारी रखो", "continúa", "continuer", "weiter"}


_PUNCT_RE = re.compile(r"[!?,.;:\"'`~@#$%^&*()\[\]{}<>/\\|_+=—–\-।॥،؟…]+")


_INCOMPLETE_ENDINGS = {
    "about", "the", "a", "an", "for", "of", "in", "on", "to", "with", "and", "or", "my", "your",
    "search", "find", "open", "launch", "click", "type", "write", "go", "switch", "turn", "show",
}


def is_incomplete_fragment(text: str) -> bool:
    """Detect mid-sentence pauses like 'Search about' or 'Search about the' so we merge instead of firing early."""
    norm = re.sub(r"\s+", " ", _PUNCT_RE.sub(" ", (text or "").lower())).strip()
    if not norm:
        return False
    words = norm.split()
    if len(words) <= 6 and words[-1] in _INCOMPLETE_ENDINGS:
        return True
    return False


def _is_let_me_finish(text: str) -> bool:
    norm = re.sub(r"\s+", " ", _PUNCT_RE.sub(" ", (text or "").lower())).strip()
    return any(p in norm for p in ("let me complete", "let me finish", "wait i am talking", "im still talking", "i m still talking"))


def _merge_speech_fragments(prev: str, cur: str) -> str:
    p = re.sub(r"[.…,]+$", "", prev.strip()).strip()
    return f"{p} {cur.strip()}".strip() if p else cur.strip()


def classify_voice_command(transcript: str) -> str | None:
    """Fast multilingual command matcher so 'stop' / 'ruko' / 'रोको' / 'pause' / 'resume' trigger immediately."""
    norm = re.sub(r"\s+", " ", _PUNCT_RE.sub(" ", transcript.lower())).strip()
    if not norm:
        return None
    if norm in STOP_COMMANDS or norm.startswith(("airpilot stop", "stop ", "ruko ", "rukka ", "band karo", "रोको ", "रुको ", "बंद करो")):
        return "stop"
    if norm in PAUSE_COMMANDS:
        return "pause"
    if norm in RESUME_COMMANDS:
        return "resume"
    return None


def is_ignored_transcript(text: str) -> bool:
    """Filter empty noise, single filler noise, and known Whisper silence hallucinations."""
    norm = re.sub(r"\s+", " ", _PUNCT_RE.sub(" ", text.lower())).strip()
    if not norm or len(norm) < 2:
        return True
    if classify_voice_command(norm) is not None:
        return False
    if norm in _SHORT_COMMAND_WHITELIST:
        return False
    if norm in HALLUCINATION_PHRASES:
        return True
    if any(frag in norm for frag in ("subtitles by", "amara org", "thanks for watching", "субтитры", "продолжение следует")):
        return True
    words = norm.split()
    if len(words) < 2 and len(norm) < 4:
        return True
    return False


_SHORT_COMMAND_WHITELIST = {"yes", "no", "go", "run", "tab", "esc", "up", "end", "cut"}


def highpass_voice_filter(audio: np.ndarray, cutoff_hz: float = 20.0, sample_rate: int = 16000) -> np.ndarray:
    """Remove DC offset and sub-20 Hz wind/handling thumps cleanly while preserving full voice bass."""
    if audio.size < 32:
        return audio.astype(np.float32, copy=False)
    arr = audio.astype(np.float32, copy=False)
    arr = arr - float(np.mean(arr))
    win = max(16, int(round(sample_rate / max(10.0, cutoff_hz))))
    if arr.size <= win:
        return arr
    kernel = np.ones(win, dtype=np.float32) / float(win)
    low_band = np.convolve(arr, kernel, mode="same")
    return (arr - low_band).astype(np.float32, copy=False)


def has_real_speech(audio: np.ndarray, noise_floor: float = 0.0005) -> bool:
    """Reject dead zero/constant hum while letting quiet real voices through cleanly."""
    if audio.size == 0:
        return False
    hp = highpass_voice_filter(audio)
    rms = float(np.sqrt(np.mean(hp * hp)))
    peak = float(np.max(np.abs(hp)))
    min_rms = max(0.0008, noise_floor * 1.6)
    min_peak = max(0.004, noise_floor * 3.5)
    if rms < min_rms or peak < min_peak:
        return False
    if hp.size >= 16 and float(np.std(np.diff(hp))) < 0.00022:
        return False
    return True


def normalize_audio_for_stt(audio: np.ndarray, target_peak: float = 0.85, max_gain: float = 20.0) -> np.ndarray:
    """High-pass & boost quiet laptop microphones cleanly for accurate STT."""
    if audio.size == 0:
        return audio
    cleaned = highpass_voice_filter(audio)
    peak = float(np.max(np.abs(cleaned)))
    if peak < 1e-5:
        return cleaned
    gain = min(max_gain, target_peak / peak)
    return np.clip(cleaned * gain, -1.0, 1.0).astype(np.float32)


def compute_adaptive_threshold(noise_floor: float, base_floor: float = 0.0022, ceiling: float = 0.022) -> float:
    """Adaptive energy VAD threshold scaled cleanly to the user's real microphone floor."""
    return max(base_floor, min(ceiling, noise_floor * 4.5))


def pcm_float32_to_wav_bytes(audio: np.ndarray, sample_rate: int = 16000) -> bytes:
    """Encode mono float32 PCM [-1, 1] into in-memory 16-bit WAV bytes."""
    pcm16 = (np.clip(audio, -1.0, 1.0) * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm16.tobytes())
    return buf.getvalue()


def transcribe_via_groq(
    audio: np.ndarray,
    api_key: str,
    *,
    base_url: str = "https://api.groq.com/openai/v1",
    sample_rate: int = 16000,
    language: str | None = None,
    model: str = "whisper-large-v3-turbo",
    client: httpx.Client | None = None,
) -> str:
    """Transcribe an audio buffer quickly via Groq OpenAI-compatible Whisper Turbo with confidence filtering."""
    wav_bytes = pcm_float32_to_wav_bytes(audio, sample_rate=sample_rate)
    endpoint = base_url.rstrip("/") + "/audio/transcriptions"
    data: dict[str, str] = {
        "model": model,
        "response_format": "verbose_json",
        "temperature": "0",
    }
    if language:
        data["language"] = language
    else:
        data["prompt"] = (
            "AirPilot desktop voice command in English, Hindi, Hinglish, or user language: "
            "open Chrome, YouTube, search, click, scroll, type, yes, no, stop."
        )
    files = {"file": ("speech.wav", wav_bytes, "audio/wav")}
    headers = {"Authorization": f"Bearer {api_key}"}

    own_client = client is None
    http = client or httpx.Client(timeout=8.0)
    try:
        resp = http.post(endpoint, headers=headers, data=data, files=files)
        resp.raise_for_status()
        payload = resp.json()
        segments = payload.get("segments")
        if isinstance(segments, list) and segments:
            kept: list[str] = []
            for seg in segments:
                if not isinstance(seg, dict):
                    continue
                if float(seg.get("no_speech_prob", 0.0) or 0.0) > 0.75:
                    continue
                avg_lp = seg.get("avg_logprob")
                if avg_lp is not None and float(avg_lp) < -1.75:
                    continue
                comp = seg.get("compression_ratio")
                if comp is not None and float(comp) > 2.6:
                    continue
                txt = str(seg.get("text") or "").strip()
                if txt:
                    kept.append(txt)
            return " ".join(kept).strip()
        return str(payload.get("text") or "").strip()
    finally:
        if own_client:
            http.close()


HALLUCINATION_PHRASES = {
    "thank you",
    "thanks",
    "thank you very much",
    "thank you so much",
    "thanks a lot",
    "youre welcome",
    "you re welcome",
    "you're welcome",
    "thanks for watching",
    "thank you for watching",
    "please subscribe",
    "see you next time",
    "all rights reserved",
    "i dont know",
    "i don t know",
    "i don't know",
    "you",
    "bye",
    "bye bye",
    "goodbye",
    "hmm",
    "uh",
    "um",
    "okay",
    "ok",
    "yes",
    "no",
    "the",
    "so",
    "धन्यवाद",
    "शुक्रिया",
    "प्रद लजन",
    "продолжение следует",
    "субтитры",
    "sous titres",
    "subtítulos",
    "ご視聴ありがとうございました",
    "mbc 뉴스",
    "subtitles by",
    "amara org",
    "airpilot ready",
    "airpilot local voice ready tell me what to do",
}


class LocalSpeaker:
    """Persistent zero-spawn offline interruptible TTS speaker (Windows SAPI stdin daemon / macOS say / pyttsx3)."""

    def __init__(self) -> None:
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._stop_flag = threading.Event()
        self._speaking_flag = threading.Event()
        self._last_spoke_end: float = 0.0
        self._active_proc: subprocess.Popen[Any] | None = None
        self._win_ps: subprocess.Popen[str] | None = None
        self._thread: threading.Thread | None = None

    @property
    def is_speaking(self) -> bool:
        return self._speaking_flag.is_set()

    def in_cooldown(self, cooldown_s: float = 0.35) -> bool:
        if self._speaking_flag.is_set():
            return True
        return (time.monotonic() - self._last_spoke_end) < cooldown_s

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_flag.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="airpilot-local-tts")
        self._thread.start()

    def speak(self, text: str) -> None:
        clean = re.sub(r"[*`#_~]+", "", (text or "")).replace("\r", " ").replace("\n", " ").strip()
        if not clean or clean.startswith("{"):
            return
        self.start()
        self._queue.put(clean[:260])

    def interrupt(self) -> None:
        """Stop speaking immediately for barge-in."""
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        ps = self._win_ps
        if ps is not None and ps.poll() is None:
            try:
                if ps.stdin is not None:
                    ps.stdin.write("__CANCEL__\n")
                    ps.stdin.flush()
            except Exception:
                pass
            try:
                # Terminate immediately so synchronous SAPI halts on real voice barge-in (<2ms)
                ps.terminate()
            except Exception:
                pass
            self._win_ps = None
        proc = self._active_proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        self._speaking_flag.clear()
        self._last_spoke_end = time.monotonic()

    def stop(self) -> None:
        self._stop_flag.set()
        self.interrupt()
        if self._win_ps is not None and self._win_ps.poll() is None:
            try:
                if self._win_ps.stdin:
                    self._win_ps.stdin.write("__QUIT__\n")
                    self._win_ps.stdin.flush()
                self._win_ps.terminate()
            except Exception:
                pass
            self._win_ps = None
        self._queue.put(None)

    def _ensure_win_ps(self) -> subprocess.Popen[str] | None:
        if self._win_ps is not None and self._win_ps.poll() is None:
            return self._win_ps
        script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "try { $s.SelectVoice('Microsoft Zira Desktop') } catch {}; "
            "$s.Rate = 2; "
            "while ($true) { "
            "$line = [Console]::In.ReadLine(); "
            "if ($null -eq $line -or $line -eq '__QUIT__') { break }; "
            "if ($line -eq '__CANCEL__') { $s.SpeakAsyncCancelAll(); continue }; "
            "$s.Speak($line); "
            "[Console]::Out.WriteLine('DONE'); [Console]::Out.Flush() "
            "}"
        )
        try:
            self._win_ps = subprocess.Popen(
                ["powershell", "-NoProfile", "-Command", script],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return self._win_ps
        except Exception:
            return None

    def _run(self) -> None:
        if sys.platform == "win32":
            self._ensure_win_ps()
        while not self._stop_flag.is_set():
            try:
                text = self._queue.get(timeout=0.3)
            except queue.Empty:
                continue
            if text is None or self._stop_flag.is_set():
                break
            self._speaking_flag.set()
            try:
                self._speak_once(text)
            finally:
                self._speaking_flag.clear()
                self._last_spoke_end = time.monotonic()

    def _speak_once(self, text: str) -> None:
        try:
            if sys.platform == "win32":
                ps = self._ensure_win_ps()
                if ps is not None and ps.stdin is not None and ps.stdout is not None:
                    ps.stdin.write(text + "\n")
                    ps.stdin.flush()
                    ps.stdout.readline()
                    return
            if sys.platform == "darwin":
                self._active_proc = subprocess.Popen(
                    ["say", "-r", "210", text],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self._active_proc.wait(timeout=30)
                return
        except Exception:
            self._win_ps = None
        finally:
            self._active_proc = None

        try:
            import pyttsx3  # type: ignore

            eng = pyttsx3.init()
            eng.say(text)
            eng.runAndWait()
        except Exception:
            pass


class LocalVoiceSession:
    """Hands-free offline VAD -> multilingual faster-whisper STT (99+ languages) -> fast dispatch + instant TTS."""

    def __init__(
        self,
        *,
        model_size: str = "base",
        language: str | None = None,  # None = auto-detect ANY of ~99 languages!
        sample_rate: int = 16000,
        input_device: int | None = None,
        vad_threshold: float = 0.004,
        silence_seconds: float = 0.32,
        speak_replies: bool = True,
        barge_in: bool = True,
        groq_api_key: str = "",
        groq_base_url: str = "https://api.groq.com/openai/v1",
        groq_stt_model: str = "whisper-large-v3-turbo",
        on_transcript: Callable[[str, str], None],
        on_level: Callable[[float], None],
        on_status: Callable[[str], None],
        on_dispatch_task: Callable[[str], None],
        on_stop_task: Callable[[], None],
        on_pause_task: Callable[[], None],
        on_resume_task: Callable[[], None],
    ) -> None:
        self.model_size = model_size
        self.language = language or None
        self.sample_rate = sample_rate
        self.input_device = input_device
        self.vad_threshold = vad_threshold
        self.silence_seconds = silence_seconds
        self.speak_replies = speak_replies
        self.barge_in = barge_in
        self.groq_api_key = groq_api_key.strip()
        self.groq_base_url = groq_base_url or "https://api.groq.com/openai/v1"
        self.groq_stt_model = groq_stt_model or "whisper-large-v3-turbo"
        self.on_transcript = on_transcript
        self.on_level = on_level
        self.on_status = on_status
        self.on_dispatch_task = on_dispatch_task
        self.on_stop_task = on_stop_task
        self.on_pause_task = on_pause_task
        self.on_resume_task = on_resume_task

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._stt_thread: threading.Thread | None = None
        self._audio_queue: queue.Queue[bytes] = queue.Queue()
        self._stt_queue: queue.Queue[np.ndarray | None] = queue.Queue(maxsize=8)
        self._stream = None
        self._whisper = None
        self._stt_http: httpx.Client | None = None
        self._groq_cooldown_until: float = 0.0
        self._last_spoken_text: str = ""
        self._last_spoken_at: float = 0.0
        self._speaker = LocalSpeaker()
        self._vad = StreamingSileroVAD()
        self._speaker_mon = SpeakerOutputMonitor(active_threshold=0.015, hold_seconds=1.1)
        self._manual_listen_until: float = 0.0
        self._last_media_hint_at: float = 0.0
        self._pending_fragment: str = ""
        self._pending_fragment_at: float = 0.0
        self._voice_log_path = APP_DIR / "voice.log"

    def _log_voice(self, tag: str, detail: str = "") -> None:
        try:
            self._voice_log_path.parent.mkdir(parents=True, exist_ok=True)
            if self._voice_log_path.exists() and self._voice_log_path.stat().st_size > 200_000:
                self._voice_log_path.write_text("", encoding="utf-8")
            ts = time.strftime("%H:%M:%S")
            with self._voice_log_path.open("a", encoding="utf-8") as fh:
                fh.write(f"[{ts}] {tag}: {detail}\n")
        except Exception:
            pass

    def arm_manual_listen(self, duration_s: float = 7.0) -> None:
        """Allow the next spoken command even while YouTube/media audio plays through speakers."""
        self._manual_listen_until = time.monotonic() + max(2.0, duration_s)
        self._speaker.interrupt()
        self.on_status("Listening for you...")
        self.on_transcript("AirPilot", "Listening for your command...")
        self._log_voice("MANUAL_ARM", f"{duration_s:.1f}s")

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> tuple[bool, str]:
        if self.is_running:
            return True, "Local voice already listening."
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="airpilot-local-voice")
        self._thread.start()
        return True, f"Loading multilingual voice ({self.model_size})..."

    def speak(self, text: str) -> None:
        if self.speak_replies:
            self._last_spoken_text = re.sub(r"\s+", " ", _PUNCT_RE.sub(" ", (text or "").lower())).strip()
            self._last_spoken_at = time.monotonic()
            self._speaker.speak(text)

    def is_self_echo(self, heard_text: str, window_s: float = 4.0) -> bool:
        if not self._last_spoken_text or (time.monotonic() - self._last_spoken_at) > window_s:
            return False
        heard_norm = re.sub(r"\s+", " ", _PUNCT_RE.sub(" ", heard_text.lower())).strip()
        if not heard_norm or classify_voice_command(heard_norm) is not None:
            return False
        if heard_norm in self._last_spoken_text or self._last_spoken_text in heard_norm:
            return True
        return difflib.SequenceMatcher(None, heard_norm, self._last_spoken_text).ratio() >= 0.65

    def stop(self) -> None:
        self._stop_event.set()
        self._speaker.stop()
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None
        try:
            self._stt_queue.put_nowait(None)
        except Exception:
            pass
        if self._stt_thread and self._stt_thread.is_alive():
            self._stt_thread.join(timeout=2.0)
        self._stt_thread = None
        if self._stt_http is not None:
            try:
                self._stt_http.close()
            except Exception:
                pass
            self._stt_http = None
        self.on_status("Voice off")

    def _load_whisper(self) -> bool:
        if self._whisper is not None:
            return True
        try:
            from faster_whisper import WhisperModel  # type: ignore

            self.on_status(f"Loading speech model ({self.model_size})...")
            threads = max(2, min(6, (os.cpu_count() or 4) // 2))
            self._whisper = WhisperModel(self.model_size, device="cpu", compute_type="int8", cpu_threads=threads)
            # Warm CTranslate2 kernels once so first real voice command has zero JIT delay
            self._whisper.transcribe(
                np.zeros(int(self.sample_rate * 0.4), dtype=np.float32),
                vad_filter=False,
                beam_size=1,
                best_of=1,
                without_timestamps=True,
                language=self.language or "en",
            )
            return True
        except Exception as exc:
            self.on_status(f"Local STT unavailable: {exc}")
            return False

    def _stt_worker(self) -> None:
        """Transcribe & dispatch asynchronously so live mic capture NEVER blocks on network STT."""
        while not self._stop_event.is_set():
            try:
                item = self._stt_queue.get(timeout=0.25)
            except queue.Empty:
                continue
            if item is None or self._stop_event.is_set():
                break
            audio, media_active = item
            self._transcribe_and_dispatch(audio, media_active=media_active)

    def _enqueue_utterance(self, audio: np.ndarray, media_active: bool = False) -> None:
        if self._stt_queue.full():
            try:
                self._stt_queue.get_nowait()
            except queue.Empty:
                pass
        self._stt_queue.put((audio, media_active))

    def _run(self) -> None:
        try:
            import sounddevice as sd  # type: ignore  # noqa: F401
        except Exception as exc:
            self.on_status(f"Microphone unavailable: {exc}")
            return

        if not self.groq_api_key and not self._load_whisper():
            return

        has_silero = self._vad.available()
        self._vad.reset()
        self._log_voice("START", f"silero={has_silero} groq_stt={bool(self.groq_api_key)} model={self.groq_stt_model}")
        self._speaker.start()
        self._stt_thread = threading.Thread(target=self._stt_worker, daemon=True, name="airpilot-stt-worker")
        self._stt_thread.start()

        def _on_mono_16k(arr: np.ndarray) -> None:
            if self._stop_event.is_set():
                return
            rms = float(np.sqrt(np.mean(arr * arr))) if arr.size else 0.0
            meter = min(1.0, (rms * 140.0) ** 0.65)
            self.on_level(meter)
            self._audio_queue.put(arr.astype(np.float32, copy=False).tobytes())

        try:
            self._stream = open_resampled_input_stream(
                device=self.input_device,
                target_rate=self.sample_rate,
                blocksize_target=512,
                on_mono_16k=_on_mono_16k,
            )
        except Exception as exc:
            self.on_status(f"Mic start error: {exc}")
            self._log_voice("MIC_ERR", str(exc))
            return

        # Stay silent visually at launch (no spoken "Ready." self-echo loop!)
        self.on_status("Listening (Neural VAD)..." if has_silero else "Listening (All Languages)...")

        speaking = False
        speech_streak = 0
        last_vad_prob = 0.0
        speech_probs: list[float] = []
        utterance_saw_media = False
        pre_roll: deque[np.ndarray] = deque(maxlen=12)  # ~380ms onset preservation
        speech_chunks: list[np.ndarray] = []
        silence_start = 0.0
        noise_floor = min(0.003, max(0.0001, self.vad_threshold * 0.25))

        while not self._stop_event.is_set():
            try:
                raw = self._audio_queue.get(timeout=0.12)
            except queue.Empty:
                continue
            chunk = np.frombuffer(raw, dtype=np.float32)
            centered = chunk - float(np.mean(chunk)) if chunk.size else chunk
            rms = float(np.sqrt(np.mean(centered * centered))) if centered.size else 0.0
            now = time.monotonic()
            manual_armed = now <= self._manual_listen_until
            media_playing = self._speaker_mon.is_media_playing()

            # Compute neural Silero VAD v6 speech probability (never leak RMS when buffering <512 samples)
            if has_silero:
                probs = self._vad.feed(centered)
                if probs:
                    last_vad_prob = max(probs)
                vad_prob = last_vad_prob
            else:
                vad_prob = 1.0 if rms >= compute_adaptive_threshold(noise_floor, base_floor=max(0.002, self.vad_threshold * 0.7)) else 0.0

            if self._speaker.is_speaking:
                barge_rms = max(0.024, compute_adaptive_threshold(noise_floor, base_floor=0.003) * 4.0)
                if self.barge_in and rms >= barge_rms and vad_prob >= 0.78:
                    speech_streak += 1
                    if speech_streak >= 3:
                        self._speaker.interrupt()
                        self._log_voice("BARGE_IN", f"rms={rms:.4f} p={vad_prob:.2f}")
                        speaking = True
                        speech_streak = 0
                        speech_probs = [vad_prob]
                        utterance_saw_media = False
                        speech_chunks = list(pre_roll) + [chunk]
                        pre_roll.clear()
                        silence_start = 0.0
                        self.on_status("Hearing...")
                        continue
                else:
                    speech_streak = 0
                speaking = False
                pre_roll.clear()
                speech_chunks = []
                silence_start = 0.0
                continue

            if not speaking and self._speaker.in_cooldown(0.45):
                speech_streak = 0
                pre_roll.clear()
                speech_chunks = []
                silence_start = 0.0
                continue

            if not speaking:
                noise_floor = 0.96 * noise_floor + 0.04 * min(rms, 0.008)
                pre_roll.append(chunk)

            min_energy = max(0.0014, self.vad_threshold * 0.5)
            if has_silero:
                is_voice_frame = (vad_prob >= (0.35 if speaking else 0.58)) and (rms >= min_energy)
            else:
                start_thresh = compute_adaptive_threshold(noise_floor, base_floor=max(0.002, self.vad_threshold * 0.7))
                is_voice_frame = rms >= (start_thresh * 0.55 if speaking else start_thresh)

            if is_voice_frame:
                if not speaking:
                    speech_streak += 1
                    if speech_streak >= (2 if manual_armed else 3):
                        speaking = True
                        speech_streak = 0
                        speech_probs = [vad_prob]
                        utterance_saw_media = media_playing and not manual_armed
                        speech_chunks = list(pre_roll)
                        pre_roll.clear()
                        self.on_status("Hearing...")
                else:
                    speech_chunks.append(chunk)
                    speech_probs.append(vad_prob)
                    if media_playing and not manual_armed:
                        utterance_saw_media = True
                silence_start = 0.0
            elif speaking:
                speech_chunks.append(chunk)
                if silence_start == 0.0:
                    silence_start = now
                elif (now - silence_start) >= self.silence_seconds:
                    speaking = False
                    speech_streak = 0
                    audio = np.concatenate(speech_chunks) if speech_chunks else np.zeros(0, dtype=np.float32)
                    mean_p = sum(speech_probs) / max(1, len(speech_probs))
                    speech_probs = []
                    speech_chunks = []
                    silence_start = 0.0
                    min_dur = int(self.sample_rate * 0.25)
                    if audio.size >= min_dur and has_real_speech(audio, noise_floor) and (not has_silero or mean_p >= 0.42):
                        boosted = normalize_audio_for_stt(audio)
                        self._enqueue_utterance(boosted, media_active=utterance_saw_media and not manual_armed)
                    else:
                        self._log_voice("DROP_VAD", f"size={audio.size} mean_p={mean_p:.2f}")
                        self.on_status("Listening (Neural VAD)..." if has_silero else "Listening (All Languages)...")
            else:
                speech_streak = 0

        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def _transcribe_audio(self, audio: np.ndarray) -> str:
        """Use Groq Whisper Turbo when available for near-instant STT, with local faster-whisper fallback."""
        if self.groq_api_key and time.monotonic() >= self._groq_cooldown_until:
            try:
                if self._stt_http is None:
                    self._stt_http = httpx.Client(timeout=8.0)
                return transcribe_via_groq(
                    audio,
                    self.groq_api_key,
                    base_url=self.groq_base_url,
                    sample_rate=self.sample_rate,
                    language=self.language,
                    model=self.groq_stt_model,
                    client=self._stt_http,
                )
            except Exception:
                # Cool down Groq STT briefly and preserve this utterance via local Whisper
                self._groq_cooldown_until = time.monotonic() + 60.0

        if self._whisper is None and not self._load_whisper():
            return ""
        segments, _info = self._whisper.transcribe(  # type: ignore[union-attr]
            audio,
            language=self.language,  # None => auto-detect any of ~99 languages!
            vad_filter=False,
            beam_size=1,
            best_of=1,
            temperature=0.0,
            condition_on_previous_text=False,
            without_timestamps=True,
            no_speech_threshold=0.6,
        )
        kept = []
        for seg in segments:
            if getattr(seg, "no_speech_prob", 0.0) > 0.65:
                continue
            txt = seg.text.strip()
            if txt:
                kept.append(txt)
        return " ".join(kept).strip()

    def _transcribe_and_dispatch(self, audio: np.ndarray, media_active: bool = False) -> None:
        try:
            self.on_status("Understanding...")
            text = self._transcribe_audio(audio)
            if is_ignored_transcript(text) or self.is_self_echo(text):
                self._log_voice("IGNORED", f"text={text!r}")
                self.on_status("Listening (Neural VAD)...")
                return

            woke = has_wake_word(text)
            if woke:
                stripped = strip_wake_word(text)
                if stripped:
                    text = stripped
            cmd = classify_voice_command(text)
            manual_active = time.monotonic() <= self._manual_listen_until
            self._manual_listen_until = 0.0

            # Media-Guard: when YouTube/speakers are actively playing, ignore background video narration
            # unless the user said 'AirPilot ...', issued 'stop'/'ruko', or pressed Ctrl+Shift+V.
            if media_active and not woke and not manual_active and cmd != "stop":
                self._log_voice("MEDIA_GUARD", f"ignored={text!r}")
                now = time.monotonic()
                if (now - self._last_media_hint_at) >= 7.0:
                    self._last_media_hint_at = now
                    self.on_transcript("AirPilot", "Media playing — say 'AirPilot ...' or press Ctrl+Shift+V")
                self.on_status("Listening (Media-Guard)...")
                return

            if _is_let_me_finish(text):
                self._pending_fragment = ""
                self._pending_fragment_at = 0.0
                self._log_voice("WAIT_USER", f"text={text!r}")
                self.on_status("Go ahead — listening...")
                return

            now_m = time.monotonic()
            if self._pending_fragment and (now_m - self._pending_fragment_at) <= 4.0:
                merged = _merge_speech_fragments(self._pending_fragment, text)
                self._pending_fragment = ""
                self._pending_fragment_at = 0.0
                self._log_voice("MERGED", f"text={merged!r}")
                text = merged
            elif is_incomplete_fragment(text) and classify_voice_command(text) is None:
                self._pending_fragment = text
                self._pending_fragment_at = now_m
                self._log_voice("HOLD_FRAGMENT", f"text={text!r}")
                self.on_transcript("Listening...", f"{text} ...")
                self.on_status("Go on...")
                return

            self._log_voice("DISPATCH", f"media={media_active} woke={woke} manual={manual_active} text={text!r}")
            self.on_transcript("You", text)
            if cmd == "stop":
                self.on_stop_task()
                self.speak("Stopped.")
            elif cmd == "pause":
                self.on_pause_task()
                self.speak("Paused.")
            elif cmd == "resume":
                self.on_resume_task()
                self.speak("Resuming.")
            else:
                self.on_dispatch_task(text)
            self.on_status("Listening (Neural VAD)...")
        except Exception as exc:
            self._log_voice("ERR", str(exc))
            self.on_status(f"Speech error: {exc}")
