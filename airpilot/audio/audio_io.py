"""Cross-platform PCM16 microphone capture, energy VAD barge-in, and interruptible speaker output."""

from __future__ import annotations

import queue
import threading
from typing import Callable

import numpy as np


def list_audio_devices() -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """Return (input_devices, output_devices) as (index, name) tuples."""
    inputs: list[tuple[int, str]] = []
    outputs: list[tuple[int, str]] = []
    try:
        import sounddevice as sd  # type: ignore

        for idx, dev in enumerate(sd.query_devices()):
            if dev.get("max_input_channels", 0) > 0:
                inputs.append((idx, str(dev.get("name", f"Input {idx}"))))
            if dev.get("max_output_channels", 0) > 0:
                outputs.append((idx, str(dev.get("name", f"Output {idx}"))))
    except Exception:
        pass
    return inputs, outputs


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
            def _in_cb(indata, frames, _time_info, _status) -> None:  # type: ignore[no-untyped-def]
                arr = np.asarray(indata, dtype=np.float32).reshape(-1)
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

            self._in_stream = sd.InputStream(
                samplerate=self.sample_rate_in,
                channels=1,
                dtype="float32",
                blocksize=1024,
                device=self.input_device,
                callback=_in_cb,
            )
            self._out_stream = sd.OutputStream(
                samplerate=self.sample_rate_out,
                channels=1,
                dtype="float32",
                blocksize=1024,
                device=self.output_device,
                callback=_out_cb,
            )
            self._in_stream.start()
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
