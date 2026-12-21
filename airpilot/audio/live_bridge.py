"""Full-duplex live voice + continuous screen streaming bridge (Gemini Live API & OpenAI Realtime API)."""

from __future__ import annotations

import asyncio
import base64
import json
import threading
import time
from typing import Callable

from airpilot.audio.audio_io import AudioDuplex
from airpilot.audio.local_voice import LocalVoiceSession
from airpilot.core.config import AirPilotConfig, SecretStore
from airpilot.core.models import FramePacket

LIVE_SYSTEM_INSTRUCTIONS = (
    "You are AirPilot, a real-time desktop voice copilot who can see the user's live screen. "
    "Respond naturally and concisely. Whenever the user asks you to perform actions on the computer "
    "(click, type, open apps, organize files, fill forms, etc.), immediately call the tool "
    "`run_desktop_task` with a clear goal string. If they ask you to stop or pause, call `stop_task`. "
    "When they ask to point out something visually without clicking, call `highlight_target`."
)


class LiveVoiceBridge:
    """Streams live mic audio + periodic changed screen frames over WebSocket to Gemini Live or OpenAI Realtime."""

    def __init__(
        self,
        config: AirPilotConfig,
        secrets: SecretStore,
        capture_frame: Callable[[], FramePacket | None],
        on_transcript: Callable[[str, str], None],  # (speaker, text)
        on_level: Callable[[float], None],
        on_status: Callable[[str], None],
        on_dispatch_task: Callable[[str], None],
        on_stop_task: Callable[[], None],
        on_highlight: Callable[[float, float, float, float, str], None],
        on_pause_task: Callable[[], None] | None = None,
        on_resume_task: Callable[[], None] | None = None,
    ) -> None:
        self.config = config
        self.secrets = secrets
        self.capture_frame = capture_frame
        self.on_transcript = on_transcript
        self.on_level = on_level
        self.on_status = on_status
        self.on_dispatch_task = on_dispatch_task
        self.on_stop_task = on_stop_task
        self.on_highlight = on_highlight
        self.on_pause_task = on_pause_task or (lambda: None)
        self.on_resume_task = on_resume_task or (lambda: None)

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._audio_queue: asyncio.Queue[bytes] | None = None
        self._text_queue: asyncio.Queue[str] | None = None
        self._duplex: AudioDuplex | None = None
        self._local_voice: LocalVoiceSession | None = None
        self._active_provider: str = ""
        self._last_speaking_ts: float = 0.0

    @property
    def is_running(self) -> bool:
        if self._local_voice is not None and self._local_voice.is_running:
            return True
        return self._thread is not None and self._thread.is_alive()

    @property
    def active_provider(self) -> str:
        return self._active_provider

    def _provider_usable_for_live(self, name: str) -> bool:
        pc = self.config.providers.get(name)
        return bool(pc and pc.enabled and self.secrets.has_key(name))

    def resolve_provider(self) -> str | None:
        pref = self.config.voice.live_provider.lower().strip()
        if pref == "off":
            return None
        if pref == "local":
            return "local"
        if pref == "gemini" and self._provider_usable_for_live("gemini"):
            return "gemini"
        if pref == "openai" and self._provider_usable_for_live("openai"):
            return "openai"
        if pref == "auto":
            if self._provider_usable_for_live("gemini"):
                return "gemini"
            if self._provider_usable_for_live("openai"):
                return "openai"
            return "local"  # Zero-API-key hands-free local Whisper + TTS fallback!
        return "local"

    def _create_local_voice_session(self) -> LocalVoiceSession:
        lang_val = (self.config.voice.local_language or "").strip().lower()
        lang = None if lang_val in {"", "auto", "all"} else lang_val
        groq_pc = self.config.providers.get("groq")
        groq_key = self.secrets.get("groq") if (self.config.voice.groq_stt_enabled and groq_pc and groq_pc.enabled) else ""
        groq_url = groq_pc.base_url if groq_pc and groq_pc.base_url else "https://api.groq.com/openai/v1"
        return LocalVoiceSession(
            model_size=self.config.voice.local_stt_model or "base",
            language=lang,
            sample_rate=self.config.voice.sample_rate_in,
            input_device=self.config.voice.input_device,
            vad_threshold=self.config.voice.vad_threshold,
            silence_seconds=self.config.voice.local_silence_seconds,
            speak_replies=self.config.voice.speak_replies,
            barge_in=self.config.voice.barge_in_enabled,
            groq_api_key=groq_key,
            groq_base_url=groq_url,
            groq_stt_model=self.config.voice.groq_stt_model or "whisper-large-v3",
            on_transcript=self.on_transcript,
            on_level=self.on_level,
            on_status=self.on_status,
            on_dispatch_task=self.on_dispatch_task,
            on_stop_task=self.on_stop_task,
            on_pause_task=self.on_pause_task,
            on_resume_task=self.on_resume_task,
        )

    def start(self) -> tuple[bool, str]:
        if self.is_running:
            return True, f"Live voice already active ({self._active_provider})."
        provider = self.resolve_provider()
        if not provider:
            return False, "Voice is disabled in Settings."
        self._active_provider = provider
        if provider == "local":
            self._local_voice = self._create_local_voice_session()
            return self._local_voice.start()
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_thread, args=(provider,), daemon=True, name="airpilot-live-voice")
        self._thread.start()
        return True, f"Starting {provider} live voice session..."

    def speak(self, text: str) -> None:
        """Speak a short status/result message aloud when running local voice."""
        if self._local_voice is not None and self._local_voice.is_running:
            self._local_voice.speak(text)

    def arm_manual_listen(self, duration_s: float = 6.0) -> None:
        """Temporarily bypass Media-Guard for 1 forced utterance (Ctrl+Shift+V or Orb click while media plays)."""
        if self._local_voice is not None and self._local_voice.is_running:
            self._local_voice.arm_manual_listen(duration_s=duration_s)
        else:
            self.start()

    def send_text(self, text: str) -> None:
        if self._loop and self._text_queue and not self._stop_event.is_set():
            self._loop.call_soon_threadsafe(self._text_queue.put_nowait, text)

    def stop(self) -> None:
        if self._local_voice is not None:
            self._local_voice.stop()
            self._local_voice = None
        self._stop_event.set()
        if self._duplex:
            self._duplex.stop()
            self._duplex = None
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None
        self._active_provider = ""
        self.on_status("Voice off")

    def _on_mic_chunk(self, pcm: bytes, rms: float, speaking: bool) -> None:
        self.on_level(min(1.0, rms * 12.0))
        if speaking and self.config.voice.barge_in_enabled:
            now = time.monotonic()
            if now - self._last_speaking_ts > 0.35 and self._duplex:
                self._duplex.clear_playback()
            self._last_speaking_ts = now
        if self._loop and self._audio_queue and not self._stop_event.is_set():
            try:
                self._loop.call_soon_threadsafe(self._audio_queue.put_nowait, pcm)
            except Exception:
                pass

    def _run_thread(self, provider: str) -> None:
        asyncio.run(self._async_main(provider))

    async def _async_main(self, provider: str) -> None:
        self._loop = asyncio.get_running_loop()
        self._audio_queue = asyncio.Queue(maxsize=64)
        self._text_queue = asyncio.Queue(maxsize=32)

        self._duplex = AudioDuplex(
            sample_rate_in=self.config.voice.sample_rate_in,
            sample_rate_out=self.config.voice.sample_rate_out,
            input_device=self.config.voice.input_device,
            output_device=self.config.voice.output_device,
            vad_threshold=self.config.voice.vad_threshold,
            on_mic_chunk=self._on_mic_chunk,
        )
        ok, msg = self._duplex.start()
        if not ok:
            self.on_status(msg)
            return

        try:
            if provider == "gemini":
                await self._run_gemini_live()
            else:
                await self._run_openai_realtime()
        except Exception as exc:
            self.on_status(f"Cloud live unavailable ({str(exc)[:60]}) — falling back to local voice")
            if self._duplex:
                self._duplex.stop()
                self._duplex = None
            self._fallback_to_local()
            return
        finally:
            if self._duplex:
                self._duplex.stop()
                self._duplex = None
            if not self._local_voice or not self._local_voice.is_running:
                self.on_status("Voice disconnected")

    def _fallback_to_local(self) -> None:
        self._active_provider = "local"
        self._local_voice = self._create_local_voice_session()
        self._local_voice.start()

    async def _run_gemini_live(self) -> None:
        from google import genai  # type: ignore
        from google.genai import types  # type: ignore

        api_key = self.secrets.get("gemini")
        model = self.config.providers["gemini"].live_model or "gemini-live-duplex-1"
        client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})

        tools = [
            {
                "function_declarations": [
                    {
                        "name": "run_desktop_task",
                        "description": "Execute a computer-use task on the user's desktop.",
                        "parameters": {
                            "type": "OBJECT",
                            "properties": {"goal": {"type": "STRING"}},
                            "required": ["goal"],
                        },
                    },
                    {
                        "name": "stop_task",
                        "description": "Immediately stop or pause the active desktop task.",
                        "parameters": {"type": "OBJECT", "properties": {}},
                    },
                    {
                        "name": "highlight_target",
                        "description": "Highlight a region on screen using normalized 0..1000 coordinates.",
                        "parameters": {
                            "type": "OBJECT",
                            "properties": {
                                "x": {"type": "NUMBER"},
                                "y": {"type": "NUMBER"},
                                "width": {"type": "NUMBER"},
                                "height": {"type": "NUMBER"},
                                "label": {"type": "STRING"},
                            },
                            "required": ["x", "y", "width", "height", "label"],
                        },
                    },
                ]
            }
        ]

        config = types.LiveConnectConfig(
            response_modalities=[types.Modality.AUDIO],
            system_instruction=types.Content(parts=[types.Part.from_text(text=LIVE_SYSTEM_INSTRUCTIONS)]),
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=self.config.voice.gemini_voice or "Puck"
                    )
                )
            ),
            tools=tools,
        )

        self.on_status(f"Connecting Gemini Live ({model})...")
        async with client.aio.live.connect(model=model, config=config) as session:
            self.on_status(f"Live • Gemini ({model})")

            async def _send_audio() -> None:
                assert self._audio_queue is not None
                while not self._stop_event.is_set():
                    try:
                        pcm = await asyncio.wait_for(self._audio_queue.get(), timeout=0.2)
                    except asyncio.TimeoutError:
                        continue
                    await session.send_realtime_input(
                        audio=types.Blob(data=pcm, mime_type=f"audio/pcm;rate={self.config.voice.sample_rate_in}")
                    )

            async def _send_frames() -> None:
                interval = max(0.35, 1.0 / max(0.2, self.config.capture.live_fps))
                while not self._stop_event.is_set():
                    frame = self.capture_frame()
                    if frame is not None and frame.diff_score >= self.config.capture.diff_threshold:
                        await session.send_realtime_input(
                            video=types.Blob(data=frame.image_bytes, mime_type=frame.mime_type)
                        )
                    await asyncio.sleep(interval)

            async def _send_text() -> None:
                assert self._text_queue is not None
                while not self._stop_event.is_set():
                    try:
                        txt = await asyncio.wait_for(self._text_queue.get(), timeout=0.2)
                    except asyncio.TimeoutError:
                        continue
                    await session.send_client_content(
                        turns=[types.Content(role="user", parts=[types.Part.from_text(text=txt)])],
                        turn_complete=True,
                    )

            async def _receive() -> None:
                async for resp in session.receive():
                    if self._stop_event.is_set():
                        break
                    sc = getattr(resp, "server_content", None)
                    if sc and getattr(sc, "model_turn", None):
                        for part in sc.model_turn.parts or []:
                            if getattr(part, "text", None):
                                self.on_transcript("AirPilot", part.text)
                            inline = getattr(part, "inline_data", None)
                            if inline and getattr(inline, "data", None) and self._duplex and self.config.voice.speak_replies:
                                self._duplex.play_pcm16(inline.data)
                    tc = getattr(resp, "tool_call", None)
                    if tc and getattr(tc, "function_calls", None):
                        responses = []
                        for fc in tc.function_calls:
                            result = self._handle_tool_call(fc.name, dict(fc.args or {}))
                            responses.append(types.FunctionResponse(id=fc.id, name=fc.name, response={"result": result}))
                        await session.send_tool_response(function_responses=responses)

            await asyncio.gather(_send_audio(), _send_frames(), _send_text(), _receive())

    async def _run_openai_realtime(self) -> None:
        from openai import AsyncOpenAI  # type: ignore

        api_key = self.secrets.get("openai")
        model = self.config.providers["openai"].live_model or "gpt-realtime-2.1"
        client = AsyncOpenAI(api_key=api_key)

        self.on_status(f"Connecting OpenAI Realtime ({model})...")
        async with client.realtime.connect(model=model) as conn:
            await conn.session.update(
                session={
                    "type": "realtime",
                    "instructions": LIVE_SYSTEM_INSTRUCTIONS,
                    "output_modalities": ["audio", "text"] if self.config.voice.speak_replies else ["text"],
                    "tools": [
                        {
                            "type": "function",
                            "name": "run_desktop_task",
                            "description": "Execute a computer-use task on the user's desktop.",
                            "parameters": {
                                "type": "object",
                                "properties": {"goal": {"type": "string"}},
                                "required": ["goal"],
                            },
                        },
                        {
                            "type": "function",
                            "name": "stop_task",
                            "description": "Stop or pause the active desktop task.",
                            "parameters": {"type": "object", "properties": {}},
                        },
                    ],
                }
            )
            self.on_status(f"Live • OpenAI ({model})")

            async def _send_audio() -> None:
                assert self._audio_queue is not None
                while not self._stop_event.is_set():
                    try:
                        pcm = await asyncio.wait_for(self._audio_queue.get(), timeout=0.2)
                    except asyncio.TimeoutError:
                        continue
                    b64 = base64.b64encode(pcm).decode("ascii")
                    await conn.input_audio_buffer.append(audio=b64)

            async def _send_text() -> None:
                assert self._text_queue is not None
                while not self._stop_event.is_set():
                    try:
                        txt = await asyncio.wait_for(self._text_queue.get(), timeout=0.2)
                    except asyncio.TimeoutError:
                        continue
                    await conn.conversation.item.create(
                        item={
                            "type": "message",
                            "role": "user",
                            "content": [{"type": "input_text", "text": txt}],
                        }
                    )
                    await conn.response.create()

            async def _receive() -> None:
                async for event in conn:
                    if self._stop_event.is_set():
                        break
                    etype = getattr(event, "type", "")
                    if etype == "response.output_audio.delta" and self._duplex and self.config.voice.speak_replies:
                        delta = getattr(event, "delta", "")
                        if delta:
                            self._duplex.play_pcm16(base64.b64decode(delta))
                    elif etype in {"response.output_text.delta", "response.output_audio_transcript.delta"}:
                        delta = getattr(event, "delta", "")
                        if delta:
                            self.on_transcript("AirPilot", delta)
                    elif etype == "response.function_call_arguments.done":
                        name = getattr(event, "name", "")
                        raw_args = getattr(event, "arguments", "{}") or "{}"
                        call_id = getattr(event, "call_id", "")
                        try:
                            args = json.loads(raw_args)
                        except Exception:
                            args = {}
                        result = self._handle_tool_call(name, args)
                        await conn.conversation.item.create(
                            item={"type": "function_call_output", "call_id": call_id, "output": result}
                        )
                        await conn.response.create()

            await asyncio.gather(_send_audio(), _send_text(), _receive())

    def _handle_tool_call(self, name: str, args: dict) -> str:
        if name == "run_desktop_task":
            goal = str(args.get("goal", "")).strip()
            if goal:
                self.on_dispatch_task(goal)
                return f"Dispatched desktop task: {goal}"
            return "Empty goal."
        if name == "stop_task":
            self.on_stop_task()
            return "Stopped active desktop task."
        if name == "highlight_target":
            self.on_highlight(
                float(args.get("x", 0)),
                float(args.get("y", 0)),
                float(args.get("width", 100)),
                float(args.get("height", 80)),
                str(args.get("label", "Look here")),
            )
            return "Highlighted target on screen."
        return f"Unknown tool: {name}"
