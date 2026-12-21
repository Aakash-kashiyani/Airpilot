"""Streaming neural Silero VAD v6 (ONNX) + Windows CoreAudio speaker peak detector + wake-word guard."""

from __future__ import annotations

import re
import sys
import threading
import time

import numpy as np

WAKE_WORD_RE = re.compile(
    r"^\s*(?:hey|hi|ok|okay|yo|hello|oye|suno)?\s*[,\s]*(?:air\s*pilot|airpilot|pilot)\b[\s,:;.!\-]*",
    flags=re.IGNORECASE,
)


def has_wake_word(text: str) -> bool:
    return bool(WAKE_WORD_RE.match(text or ""))


def strip_wake_word(text: str) -> str:
    return WAKE_WORD_RE.sub("", text or "", count=1).strip()


class StreamingSileroVAD:
    """Stateful real-time neural speech probability detector using bundled silero_vad_v6.onnx."""

    FRAME_SAMPLES = 512  # 32 ms @ 16 kHz
    CONTEXT_SAMPLES = 64

    def __init__(self) -> None:
        self._model = None
        self._h = np.zeros((1, 1, 128), dtype=np.float32)
        self._c = np.zeros((1, 1, 128), dtype=np.float32)
        self._context = np.zeros((1, self.CONTEXT_SAMPLES), dtype=np.float32)
        self._rem = np.zeros(0, dtype=np.float32)
        self._load_failed = False

    def available(self) -> bool:
        if self._model is not None:
            return True
        if self._load_failed:
            return False
        try:
            from faster_whisper.vad import get_vad_model  # type: ignore

            self._model = get_vad_model()
            return True
        except Exception:
            self._load_failed = True
            return False

    def reset(self) -> None:
        self._h.fill(0.0)
        self._c.fill(0.0)
        self._context.fill(0.0)
        self._rem = np.zeros(0, dtype=np.float32)

    def feed(self, audio_16k: np.ndarray) -> list[float]:
        """Feed arbitrary-length 16 kHz mono float32 chunk and return speech probabilities per 32ms frame."""
        if not self.available() or audio_16k.size == 0:
            return []
        buf = np.concatenate([self._rem, audio_16k.astype(np.float32, copy=False)]) if self._rem.size else audio_16k.astype(np.float32, copy=False)
        n_frames = buf.size // self.FRAME_SAMPLES
        if n_frames == 0:
            self._rem = buf
            return []
        used = n_frames * self.FRAME_SAMPLES
        self._rem = buf[used:]
        probs: list[float] = []
        sess = self._model.session  # type: ignore[union-attr]
        for i in range(n_frames):
            frame = buf[i * self.FRAME_SAMPLES : (i + 1) * self.FRAME_SAMPLES].reshape(1, self.FRAME_SAMPLES)
            inp = np.concatenate([self._context, frame], axis=1)
            out, self._h, self._c = sess.run(None, {"input": inp, "h": self._h, "c": self._c})
            self._context = frame[:, -self.CONTEXT_SAMPLES :]
            probs.append(float(np.asarray(out).reshape(-1)[0]))
        return probs


class SpeakerOutputMonitor:
    """Zero-dependency Windows CoreAudio output peak monitor to detect YouTube/media speaker playback."""

    def __init__(self, active_threshold: float = 0.015, hold_seconds: float = 1.1) -> None:
        self.active_threshold = active_threshold
        self.hold_seconds = hold_seconds
        self._tls = threading.local()
        self._last_active_ts: float = 0.0
        self._last_poll_ts: float = 0.0
        self._last_peak: float = 0.0

    def _get_meter(self):  # type: ignore[no-untyped-def]
        if sys.platform != "win32":
            return None
        cached = getattr(self._tls, "meter", None)
        if cached is not None:
            return cached
        if getattr(self._tls, "failed", False):
            return None
        try:
            from ctypes import POINTER, c_float
            from ctypes.wintypes import DWORD

            import comtypes.client  # type: ignore
            from comtypes import CLSCTX_ALL, COMMETHOD, GUID, HRESULT, CoInitialize, IUnknown  # type: ignore

            class _IAudioMeterInformation(IUnknown):
                _iid_ = GUID("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
                _methods_ = [COMMETHOD([], HRESULT, "GetPeakValue", (["out"], POINTER(c_float), "pfPeak"))]

            class _IMMDevice(IUnknown):
                _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
                _methods_ = [
                    COMMETHOD(
                        [],
                        HRESULT,
                        "Activate",
                        (["in"], POINTER(GUID), "iid"),
                        (["in"], DWORD, "dwClsCtx"),
                        (["in"], POINTER(DWORD), "pActivationParams"),
                        (["out"], POINTER(POINTER(IUnknown)), "ppInterface"),
                    )
                ]

            class _IMMDeviceEnumerator(IUnknown):
                _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
                _methods_ = [
                    COMMETHOD(
                        [],
                        HRESULT,
                        "EnumAudioEndpoints",
                        (["in"], DWORD, "dataFlow"),
                        (["in"], DWORD, "dwStateMask"),
                        (["out"], POINTER(POINTER(IUnknown)), "ppDevices"),
                    ),
                    COMMETHOD(
                        [],
                        HRESULT,
                        "GetDefaultAudioEndpoint",
                        (["in"], DWORD, "dataFlow"),
                        (["in"], DWORD, "role"),
                        (["out"], POINTER(POINTER(_IMMDevice)), "ppEndpoint"),
                    ),
                ]

            try:
                CoInitialize()
            except Exception:
                pass
            enum = comtypes.client.CreateObject(
                GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"),
                interface=_IMMDeviceEnumerator,
            )
            dev = enum.GetDefaultAudioEndpoint(0, 0)  # eRender, eConsole
            meter = dev.Activate(_IAudioMeterInformation._iid_, CLSCTX_ALL, None).QueryInterface(_IAudioMeterInformation)
            self._tls.meter = meter
            return meter
        except Exception:
            self._tls.failed = True
            return None

    def current_peak(self) -> float:
        now = time.monotonic()
        if (now - self._last_poll_ts) < 0.08:
            return self._last_peak
        self._last_poll_ts = now
        meter = self._get_meter()
        if meter is None:
            self._last_peak = 0.0
            return 0.0
        try:
            peak = float(meter.GetPeakValue())
            self._last_peak = peak
            if peak >= self.active_threshold:
                self._last_active_ts = now
            return peak
        except Exception:
            self._tls.meter = None
            return 0.0

    def is_media_playing(self) -> bool:
        self.current_peak()
        return self._last_active_ts > 0.0 and (time.monotonic() - self._last_active_ts) <= self.hold_seconds
