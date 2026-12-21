"""Cross-platform PCM16 microphone capture, energy VAD barge-in, and interruptible speaker output."""

from __future__ import annotations

import queue
import sys
import threading
from typing import Any, Callable

import numpy as np


_VIRTUAL_INPUT_HINTS = ("stereo mix", "pc speaker", "system virtual", "what u hear", "loopback")


def _hostapi_short_name(hostapi_name: str) -> str:
    low = hostapi_name.lower()
    if "wasapi" in low:
        return "WASAPI"
    if "directsound" in low:
        return "DirectSound"
    if "mme" in low:
        return "MME"
    if "wdm-ks" in low:
        return "WDM-KS"
    if "core audio" in low:
        return "CoreAudio"
    return hostapi_name.strip() or "Audio"


def list_audio_devices() -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """Return (input_devices, output_devices) as (index, label) tuples."""
    inputs: list[tuple[int, str]] = []
    outputs: list[tuple[int, str]] = []
    try:
        import sounddevice as sd  # type: ignore

        hostapis = sd.query_hostapis()
        for idx, dev in enumerate(sd.query_devices()):
            h_idx = int(dev.get("hostapi", 0))
            h_name = _hostapi_short_name(str(hostapis[h_idx].get("name", ""))) if 0 <= h_idx < len(hostapis) else ""
            suffix = f" [{h_name}]" if h_name else ""
            if dev.get("max_input_channels", 0) > 0:
                inputs.append((idx, f"{dev.get('name', f'Input {idx}')}{suffix}"))
            if dev.get("max_output_channels", 0) > 0:
                outputs.append((idx, f"{dev.get('name', f'Output {idx}')}{suffix}"))
    except Exception:
        pass
    return inputs, outputs


def select_best_input_device(preferred: int | None = None) -> int | None:
    """Pick the cleanest active input device, preferring Windows WASAPI over MME/WDM-KS when Auto."""
    try:
        import sounddevice as sd  # type: ignore

        devices = list(sd.query_devices())
        if preferred is not None and 0 <= int(preferred) < len(devices):
            if int(devices[int(preferred)].get("max_input_channels", 0)) > 0:
                return int(preferred)

        hostapis = list(sd.query_hostapis())
        if sys.platform == "win32":
            # Prefer Windows WASAPI default microphone (higher SNR & multi-client safe vs MME).
            for h_idx, h in enumerate(hostapis):
                if "wasapi" in str(h.get("name", "")).lower():
                    d_in = int(h.get("default_input_device", -1))
                    if 0 <= d_in < len(devices):
                        dev = devices[d_in]
                        name_low = str(dev.get("name", "")).lower()
                        if dev.get("max_input_channels", 0) > 0 and not any(v in name_low for v in _VIRTUAL_INPUT_HINTS):
                            return d_in
            # Fallback to any non-virtual WASAPI microphone input.
            for idx, dev in enumerate(devices):
                h_idx = int(dev.get("hostapi", 0))
                h_name = str(hostapis[h_idx].get("name", "")).lower() if 0 <= h_idx < len(hostapis) else ""
                name_low = str(dev.get("name", "")).lower()
                if (
                    "wasapi" in h_name
                    and dev.get("max_input_channels", 0) > 0
                    and "ai noise-cancelling" not in name_low
                    and not any(v in name_low for v in _VIRTUAL_INPUT_HINTS)
                ):
                    return idx

        def_in = sd.default.device[0] if isinstance(sd.default.device, (list, tuple)) else sd.default.device
        if isinstance(def_in, int) and 0 <= def_in < len(devices) and devices[def_in].get("max_input_channels", 0) > 0:
            return def_in
    except Exception:
        pass
    return preferred


def resample_mono_float32(audio: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Fast dependency-free linear resampling to 16 kHz mono float32."""
    if src_rate == dst_rate or audio.size == 0:
        return audio.astype(np.float32, copy=False)
    out_len = max(1, int(round(audio.size * (float(dst_rate) / float(src_rate)))))
    x_old = np.arange(audio.size, dtype=np.float64)
    x_new = np.linspace(0.0, float(audio.size - 1), out_len, dtype=np.float64)
    return np.interp(x_new, x_old, audio).astype(np.float32)


def open_resampled_input_stream(
    device: int | None,
    target_rate: int,
    blocksize_target: int,
    on_mono_16k: Callable[[np.ndarray], None],
) -> Any:
    """Open sounddevice InputStream using the device's compatible rate/channels and emit target_rate mono chunks."""
    import sounddevice as sd  # type: ignore

    chosen = select_best_input_device(device)
    candidates: list[int | None] = [chosen]
    if chosen != device and device is None:
        candidates.append(None)
    elif device is not None and chosen != None:  # noqa: E711
        candidates.append(select_best_input_device(None))
        candidates.append(None)

    last_exc: Exception | None = None
    for dev_idx in candidates:
        try:
            info = sd.query_devices(dev_idx, kind="input") if dev_idx is not None else sd.query_devices(kind="input")
            native_sr = int(round(float(info.get("default_samplerate", target_rate) or target_rate)))
            max_ch = max(1, int(info.get("max_input_channels", 1) or 1))
            h_idx = int(info.get("hostapi", 0))
            h_name = str(sd.query_hostapis(h_idx).get("name", "")).lower()
            # WASAPI Shared Mode requires native_sr; MME accepts target_rate or native_sr.
            sr_list = [native_sr, target_rate] if "wasapi" in h_name else [target_rate, native_sr]
            sr_order = list(dict.fromkeys([r for r in sr_list if r >= 8000]))
            ch_order = list(dict.fromkeys([1, min(2, max_ch)]))
        except Exception:
            sr_order = [target_rate, 48000, 44100]
            ch_order = [1, 2]

        for sr in sr_order:
            for ch in ch_order:
                blk = max(256, int(round(blocksize_target * (float(sr) / float(target_rate)))))

                def _cb(indata, _frames, _time_info, _status, _sr=sr, _ch=ch) -> None:  # type: ignore[no-untyped-def]
                    arr = np.asarray(indata, dtype=np.float32)
                    mono = arr.mean(axis=1) if arr.ndim > 1 and arr.shape[1] > 1 else arr.reshape(-1)
                    if _sr != target_rate:
                        mono = resample_mono_float32(mono, _sr, target_rate)
                    on_mono_16k(mono.astype(np.float32, copy=False))

                try:
                    stream = sd.InputStream(
                        samplerate=sr,
                        channels=ch,
                        dtype="float32",
                        blocksize=blk,
                        device=dev_idx,
                        callback=_cb,
                    )
                    stream.start()
                    return stream
                except Exception as exc:
                    last_exc = exc
                    continue

    raise RuntimeError(f"Unable to open microphone input stream: {last_exc}")


class AudioDuplex:
    """Handles low-latency PCM16 mic capture and interruptible speaker playback."""

    def __init__(
        self,
        sample_rate_in: int = 16000,
        sample_rate_out: int = 24000,
        input_device: int | None = None,
        output_device: int | None = None,
        vad_threshold: float = 0.025,
        on_mic_chunk: Callable[[bytes, float, bool], None] | None = None,
    ) -> None:
        self.sample_rate_in = sample_rate_in
        self.sample_rate_out = sample_rate_out
        self.input_device = input_device
        self.output_device = output_device
        self.vad_threshold = vad_threshold
        self.on_mic_chunk = on_mic_chunk

        self._in_stream = None
        self._out_stream = None
        self._play_queue: queue.Queue[bytes] = queue.Queue()
        self._play_buf = bytearray()
        self._lock = threading.Lock()
        self._running = False

    def is_available(self) -> bool:
        try:
            import sounddevice  # type: ignore  # noqa: F401

            return True
        except Exception:
            return False

    def start(self) -> tuple[bool, str]:
        if self._running:
            return True, "Audio already running"
        try:
            import sounddevice as sd  # type: ignore
        except Exception as exc:
            return False, f"sounddevice unavailable: {exc}"

        try:
            def _on_mono_16k(arr: np.ndarray) -> None:
                rms = float(np.sqrt(np.mean(arr * arr))) if arr.size else 0.0
                speaking = rms >= self.vad_threshold
                pcm = (np.clip(arr, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
                if self.on_mic_chunk:
                    self.on_mic_chunk(pcm, rms, speaking)

            def _out_cb(outdata, frames, _time_info, _status) -> None:  # type: ignore[no-untyped-def]
                needed_bytes = frames * 2
                with self._lock:
                    while len(self._play_buf) < needed_bytes:
                        try:
                            chunk = self._play_queue.get_nowait()
                            self._play_buf.extend(chunk)
                        except queue.Empty:
                            break
                    if len(self._play_buf) >= needed_bytes:
                        raw = bytes(self._play_buf[:needed_bytes])
                        del self._play_buf[:needed_bytes]
                    else:
                        raw = bytes(self._play_buf) + b"\x00" * (needed_bytes - len(self._play_buf))
                        self._play_buf.clear()
                samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                outdata[:] = samples.reshape(-1, 1)

            self._in_stream = open_resampled_input_stream(
                device=self.input_device,
                target_rate=self.sample_rate_in,
                blocksize_target=1024,
                on_mono_16k=_on_mono_16k,
            )
            self._out_stream = sd.OutputStream(
                samplerate=self.sample_rate_out,
                channels=1,
                dtype="float32",
                blocksize=1024,
                device=self.output_device,
                callback=_out_cb,
            )
            self._out_stream.start()
            self._running = True
            return True, "Live audio duplex active"
        except Exception as exc:
            self.stop()
            return False, f"Failed to start audio: {exc}"

    def play_pcm16(self, pcm_bytes: bytes) -> None:
        if pcm_bytes and self._running:
            self._play_queue.put(pcm_bytes)

    def clear_playback(self) -> None:
        """Immediately flush queued AI audio for instant barge-in interruption."""
        with self._lock:
            self._play_buf.clear()
        while True:
            try:
                self._play_queue.get_nowait()
            except queue.Empty:
                break

    def stop(self) -> None:
        self._running = False
        for stream in (self._in_stream, self._out_stream):
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
        self._in_stream = None
        self._out_stream = None
        self.clear_playback()
