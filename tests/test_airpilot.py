"""Comprehensive automated tests for AirPilot core, safety, providers, router, orchestrator, and UI."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from PIL import Image

from airpilot.core.capture import FrameDiffDetector, encode_frame
from airpilot.core.config import AirPilotConfig, ProviderConfig, SecretStore, load_config, save_config
from airpilot.core.models import (
    ActionType,
    AgentAction,
    AgentState,
    ControlMode,
    FramePacket,
    Rect,
    RiskLevel,
    StepRecord,
    UIElement,
)
from airpilot.core.orchestrator import Orchestrator
from airpilot.core.workflows import AuditLogger, WorkflowStore
from airpilot.platform.base import PlatformDriver
from airpilot.platform.factory import create_platform_driver
from airpilot.providers.base import ComputerUseProvider, parse_action_text
from airpilot.providers.router import ProviderRouter
from airpilot.safety.policy import MouseHijackDetector, SafetyPolicy
from airpilot.tools.registry import ToolRegistry


class FakeDriver(PlatformDriver):
    os_name = "windows"

    def __init__(self) -> None:
        self.events: list[tuple[Any, ...]] = []
        self.clipboard = "initial"

    def capture_monitor(self, monitor_index: int = 1) -> tuple[Image.Image, Rect]:
        return Image.new("RGB", (640, 360), color=(20, 40, 80)), Rect(0, 0, 1920, 1080)

    def capture_rect(self, rect: Rect) -> Image.Image:
        return Image.new("RGB", (rect.width, rect.height), color=(20, 40, 80))

    def get_active_window(self) -> tuple[str, str, Rect | None]:
        return "notepad.exe", "Untitled - Notepad", Rect(100, 100, 800, 600)

    def get_cursor_pos(self) -> tuple[int, int]:
        return (500, 500)

    def move_to(self, x: int, y: int) -> None:
        self.events.append(("move", x, y))

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None:
        self.events.append(("click", x, y, button, clicks))

    def drag(self, x1: int, y1: int, x2: int, y2: int, duration_s: float = 0.25) -> None:
        self.events.append(("drag", x1, y1, x2, y2))

    def scroll(self, x: int | None, y: int | None, dx: int, dy: int) -> None:
        self.events.append(("scroll", x, y, dx, dy))

    def type_text(self, text: str, mode: str = "auto") -> None:
        self.events.append(("type", text))

    def press_key(self, key: str) -> None:
        self.events.append(("key", key))

    def hotkey(self, keys: list[str]) -> None:
        self.events.append(("hotkey", tuple(keys)))

    def open_app(self, app_name: str) -> tuple[bool, str]:
        self.events.append(("open_app", app_name))
        return True, f"opened {app_name}"

    def list_ui_elements(self, max_elements: int = 60) -> list[UIElement]:
        return [
            UIElement(1, "Button", "Save", "", Rect(200, 300, 100, 40), app_name="notepad.exe"),
        ]

    def get_clipboard(self) -> str:
        return self.clipboard

    def set_clipboard(self, text: str) -> bool:
        self.clipboard = text
        return True

    def check_permissions(self) -> dict[str, Any]:
        return {"platform": "fake", "screen_capture": True, "accessibility_input": True, "microphone": True, "notes": "ok"}

    def make_window_click_through(self, win_id: int) -> bool:
        return True

    def exclude_window_from_capture(self, win_id: int, enabled: bool = True) -> bool:
        return True


class ScriptedProvider(ComputerUseProvider):
    name = "scripted"

    def __init__(self, actions: list[AgentAction], fail: bool = False) -> None:
        self._actions = list(actions)
        self._fail = fail
        self.escalated_calls: list[bool] = []

    def is_available(self) -> bool:
        return True

    def active_model(self, escalate: bool = False) -> str:
        return "flagship" if escalate else "fast"

    def next_action(self, goal, frame, history, mode, os_name, ui_elements, custom_tools_desc="", escalate=False) -> AgentAction:
        self.escalated_calls.append(escalate)
        if self._fail:
            raise RuntimeError("simulated rate limit")
        if self._actions:
            return self._actions.pop(0)
        return AgentAction(action=ActionType.DONE, text="done", provider=self.name, model=self.active_model(escalate))


def test_frame_coordinate_mapping_multimonitor() -> None:
    pkt = FramePacket(
        image_bytes=b"x",
        mime_type="image/jpeg",
        frame_width=1280,
        frame_height=720,
        source_rect=Rect(1920, -100, 1920, 1080),
    )
    assert pkt.map_to_screen(0, 0) == (1920, -100)
    assert pkt.map_to_screen(1000, 1000) == (1920 + 1919, -100 + 1079)
    mid = pkt.map_to_screen(500, 500)
    assert mid is not None and 2875 <= mid[0] <= 2885 and 435 <= mid[1] <= 445
    # Pixel coordinate mapping
    assert pkt.map_to_screen(640, 360, pixel_coords=True) == mid


def test_frame_diff_and_encode() -> None:
    det = FrameDiffDetector()
    img1 = Image.new("RGB", (320, 180), color=(0, 0, 0))
    img2 = Image.new("RGB", (320, 180), color=(0, 0, 0))
    img3 = Image.new("RGB", (320, 180), color=(255, 255, 255))
    assert det.score(img1) == 1.0
    assert det.score(img2) < 0.001
    assert det.score(img3) > 0.9

    pkt = encode_frame(img3, Rect(0, 0, 320, 180), max_width=160, jpeg_quality=70)
    assert pkt.frame_width == 160
    assert pkt.frame_height == 90
    assert pkt.mime_type == "image/jpeg"
    assert len(pkt.image_bytes) > 100


def test_config_roundtrip(tmp_path: Path) -> None:
    cfg = AirPilotConfig()
    cfg.active_provider = "openai"
    cfg.providers["compat"].base_url = "http://localhost:11434/v1"
    cfg.safety.blocked_apps.append("keepassxc")
    path = tmp_path / "config.json"
    save_config(cfg, path)
    loaded = load_config(path)
    assert loaded.active_provider == "openai"
    assert loaded.providers["compat"].base_url == "http://localhost:11434/v1"
    assert "keepassxc" in loaded.safety.blocked_apps


def test_safety_policy_rules() -> None:
    policy = SafetyPolicy()
    # Blocked password manager app
    v_blk = policy.evaluate(AgentAction(action=ActionType.CLICK, x=10, y=10), active_app="1Password.exe")
    assert v_blk.blocked and v_blk.risk == RiskLevel.CRITICAL

    # Guide mode blocks clicking but allows highlight
    assert policy.evaluate(AgentAction(action=ActionType.CLICK, x=10, y=10), mode=ControlMode.GUIDE).blocked
    assert not policy.evaluate(AgentAction(action=ActionType.HIGHLIGHT, x=10, y=10), mode=ControlMode.GUIDE).blocked

    # Destructive shell command classified CRITICAL
    v_rm = policy.evaluate(AgentAction(action=ActionType.SHELL, text="rm -rf /tmp/test"))
    assert v_rm.requires_confirmation and v_rm.risk == RiskLevel.CRITICAL

    # Medium-risk click asks confirmation in Supervised, allowed in Autonomous
    send_click = AgentAction(action=ActionType.CLICK, x=100, y=100, label="Send email")
    assert policy.evaluate(send_click, mode=ControlMode.SUPERVISED).requires_confirmation
    assert not policy.evaluate(send_click, mode=ControlMode.AUTONOMOUS).requires_confirmation

    # Dangerous hotkey
    v_hk = policy.evaluate(AgentAction(action=ActionType.HOTKEY, keys=["alt", "f4"]))
    assert v_hk.requires_confirmation and v_hk.risk == RiskLevel.HIGH


def test_mouse_hijack_detector() -> None:
    det = MouseHijackDetector(threshold_px=40, ignore_window_s=0.2)
    det.record_ai_move(100, 100, now=1.0)
    assert not det.is_hijacked(300, 300, now=1.05)  # inside grace window
    assert not det.is_hijacked(110, 110, now=2.0)  # tiny jitter
    assert det.is_hijacked(160, 160, now=2.0)  # moved physically


def test_action_parser_resiliency() -> None:
    raw = 'Sure! Next step:\n```json\n{"action": "left_click", "x": 500, "y": 250, "label": "Submit", "reason": "Click submit"}\n```'
    act = parse_action_text(raw, provider="gemini", model="gemini-4-hydrogen")
    assert act.action == ActionType.CLICK
    assert act.x == 500 and act.y == 250
    assert act.label == "Submit"
    assert act.provider == "gemini"

    fallback = parse_action_text("Task is already complete.", provider="openai", model="gpt-6.1-terra")
    assert fallback.action == ActionType.DONE
    assert "complete" in fallback.text.lower()


def test_workflow_store_and_audit_log(tmp_path: Path) -> None:
    store = WorkflowStore(tmp_path / "workflows")
    wf = store.save(
        "Open Notepad",
        "Open notepad and type hello",
        [AgentAction(action=ActionType.OPEN_APP, text="notepad"), AgentAction(action=ActionType.TYPE, text="hello")],
        provider="demo",
        model="demo-v1",
    )
    items = store.list_all()
    assert len(items) == 1 and items[0].id == wf.id
    loaded = store.load(wf.id)
    assert loaded is not None and len(loaded.steps) == 2
    assert store.delete(wf.id)
    assert store.list_all() == []

    audit = AuditLogger(tmp_path / "audit", enabled=True)
    audit.log("t1", StepRecord(time.time(), {"action": "click"}, "ok", "clicked", 12.5, "gemini", "m"), "notepad.exe")
    recent = audit.recent(10)
    assert len(recent) == 1 and recent[0]["task_id"] == "t1"


def test_router_failover_and_demo_fallback() -> None:
    cfg = AirPilotConfig(active_provider="auto", fallback_order=["gemini", "openai", "anthropic", "compat"])
    secrets = SecretStore(use_keyring=False)
    router = ProviderRouter(cfg, secrets)
    # Zero keys -> graceful demo fallback
    assert router.candidate_chain()[0].name == "demo"

    # Failover from failing primary to healthy secondary
    router.providers["gemini"] = ScriptedProvider([], fail=True)
    router.providers["openai"] = ScriptedProvider([AgentAction(action=ActionType.DONE, text="rescued", provider="openai")])
    cfg.providers["gemini"] = ProviderConfig(enabled=True)
    cfg.providers["openai"] = ProviderConfig(enabled=True)
    # Monkeypatch availability through active_provider explicit chain
    router.config.active_provider = "gemini"
    secrets.set("gemini", "fake-1")
    secrets.set("openai", "fake-2")
    frame = FramePacket(b"x", "image/jpeg", 100, 100, Rect(0, 0, 100, 100))
    act = router.next_action("goal", frame, [], ControlMode.SUPERVISED, "windows", [])
    assert act.action == ActionType.DONE and act.text == "rescued"


def test_orchestrator_hybrid_execution_and_confirmation(tmp_path: Path) -> None:
    cfg = AirPilotConfig(active_provider="demo", step_delay_ms=10)
    cfg.safety.mode = ControlMode.AUTONOMOUS.value
    secrets = SecretStore(use_keyring=False)
    driver = FakeDriver()
    overlays = []
    states = []

    orch = Orchestrator(
        cfg,
        secrets,
        driver,
        on_overlay=lambda it: overlays.append(it),
        on_state=lambda s, _m: states.append(s),
        workflow_dir=tmp_path / "wf",
        audit_dir=tmp_path / "audit",
        memory_path=tmp_path / "skills.json",
    )
    scripted = ScriptedProvider(
        [
            AgentAction(action=ActionType.UI_CLICK, element_id=1, label="Save btn", reason="Click Save"),
            AgentAction(action=ActionType.OPEN_APP, text="notepad", reason="Open Notepad"),
            AgentAction(action=ActionType.TOOL_CALL, tool_name="current_time", reason="Check time"),
            AgentAction(action=ActionType.HIGHLIGHT, x=100, y=100, width=200, height=100, label="Here"),
            AgentAction(action=ActionType.ASK_CONFIRM, label="Confirm?", reason="Test confirm"),
            AgentAction(action=ActionType.DONE, text="All set!"),
        ]
    )
    orch.router.providers["demo"] = scripted

    # Auto-approve confirmation requests from the test
    def _auto_approve(cid, _action, _verdict):
        orch.resolve_confirm(cid, "approve")

    orch.on_confirm_request = _auto_approve
    orch.start_task("Run full check")
    deadline = time.time() + 5.0
    while orch.is_busy() and time.time() < deadline:
        time.sleep(0.05)

    assert not orch.is_busy()
    assert orch.state == AgentState.IDLE
    assert any(ev[0] == "click" and ev[1] == 250 and ev[2] == 320 for ev in driver.events)
    assert ("open_app", "notepad") in driver.events
    assert any(it.kind == "highlight" for it in overlays)


def test_orchestrator_smart_escalation(tmp_path: Path) -> None:
    cfg = AirPilotConfig(active_provider="demo", step_delay_ms=10, smart_escalation=True, escalation_failures=2)
    secrets = SecretStore(use_keyring=False)
    driver = FakeDriver()
    orch = Orchestrator(
        cfg,
        secrets,
        driver,
        workflow_dir=tmp_path / "wf",
        audit_dir=tmp_path / "audit",
        memory_path=tmp_path / "skills.json",
    )
    scripted = ScriptedProvider(
        [
            AgentAction(action=ActionType.UI_CLICK, element_id=999),  # fail 1
            AgentAction(action=ActionType.UI_CLICK, element_id=998),  # fail 2
            AgentAction(action=ActionType.DONE, text="Escalated and done"),  # should escalate=True
        ]
    )
    orch.router.providers["demo"] = scripted
    orch.start_task("Escalate test")
    deadline = time.time() + 5.0
    while orch.is_busy() and time.time() < deadline:
        time.sleep(0.05)
    assert scripted.escalated_calls == [False, False, True]


def test_tool_registry_custom_json(tmp_path: Path) -> None:
    reg = ToolRegistry()
    assert "current_time" in reg.tool_descriptions()
    assert len(reg.execute("current_time", {})) >= 10
    p = tmp_path / "tools.json"
    p.write_text('{"tools": [{"name": "echo_msg", "description": "Echo", "command": "echo {msg}"}]}', encoding="utf-8")
    assert reg.load_json_tools(p) == 1
    assert "hi" in reg.execute("echo_msg", {"msg": "hi"}).lower()


def test_native_platform_driver_smoke() -> None:
    import sys

    import pytest

    if sys.platform not in {"win32", "darwin"}:
        pytest.skip("Native OS driver targets Windows and macOS")
    driver = create_platform_driver()
    perms = driver.check_permissions()
    assert "platform" in perms
    if os.environ.get("CI") and sys.platform == "darwin":
        return
    pos = driver.get_cursor_pos()
    assert isinstance(pos[0], int) and isinstance(pos[1], int)
    monitors = driver.list_monitors()
    assert len(monitors) >= 1


def test_qt_ui_offscreen_smoke(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from airpilot.core.models import SafetyVerdict
    from airpilot.ui.command_bar import CommandBar
    from airpilot.ui.confirm_dialog import ConfirmDialog
    from airpilot.ui.cursor_orb import CursorOrb
    from airpilot.ui.overlay import ScreenOverlay
    from airpilot.ui.region_picker import RegionPicker
    from airpilot.ui.settings_dialog import SettingsDialog

    app = QApplication.instance() or QApplication([])
    driver = FakeDriver()
    cfg = AirPilotConfig(active_provider="demo")
    secrets = SecretStore(use_keyring=False)
    orch = Orchestrator(
        cfg,
        secrets,
        driver,
        workflow_dir=tmp_path / "wf",
        audit_dir=tmp_path / "audit",
        memory_path=tmp_path / "skills.json",
    )

    overlay = ScreenOverlay(driver)
    orb = CursorOrb(driver)
    bar = CommandBar(driver)
    picker = RegionPicker()
    settings = SettingsDialog(orch)
    confirm = ConfirmDialog("abc", AgentAction(action=ActionType.SHELL, text="echo hi"), SafetyVerdict(RiskLevel.HIGH, True, False, "test"))

    bar.update_state(AgentState.ACTING, "Clicking Save")
    orb.set_state(AgentState.LISTENING, "Listening")
    orb.set_voice_active(True)
    orb.set_voice_level(0.7)
    bar.set_voice_level(0.7)
    assert overlay is not None and orb is not None and picker is not None and settings is not None and confirm is not None
    orch.shutdown()
    for w in (confirm, settings, picker, bar, orb, overlay):
        w.close()
        w.deleteLater()
    app.processEvents()


def test_live_bridge_tool_dispatch() -> None:
    from airpilot.audio.live_bridge import LiveVoiceBridge

    dispatched: list[str] = []
    stopped: list[bool] = []
    highlighted: list[tuple[float, float, float, float, str]] = []
    bridge = LiveVoiceBridge(
        config=AirPilotConfig(),
        secrets=SecretStore(use_keyring=False),
        capture_frame=lambda: None,
        on_transcript=lambda _s, _t: None,
        on_level=lambda _l: None,
        on_status=lambda _s: None,
        on_dispatch_task=dispatched.append,
        on_stop_task=lambda: stopped.append(True),
        on_highlight=lambda x, y, w, h, lbl: highlighted.append((x, y, w, h, lbl)),
    )
    bridge._handle_tool_call("run_desktop_task", {"goal": "Open Calculator"})
    bridge._handle_tool_call("highlight_target", {"x": 10, "y": 20, "width": 30, "height": 40, "label": "Btn"})
    bridge._handle_tool_call("stop_task", {})
    assert dispatched == ["Open Calculator"]
    assert highlighted == [(10.0, 20.0, 30.0, 40.0, "Btn")]
    assert stopped == [True]


def test_local_voice_commands_and_zero_key_resolution() -> None:
    from airpilot.audio.live_bridge import LiveVoiceBridge
    from airpilot.audio.local_voice import classify_voice_command

    assert classify_voice_command("Stop!") == "stop"
    assert classify_voice_command("AirPilot stop now") == "stop"
    assert classify_voice_command("pause") == "pause"
    assert classify_voice_command("keep going") == "resume"
    assert classify_voice_command("open calculator") is None

    bridge = LiveVoiceBridge(
        config=AirPilotConfig(),
        secrets=SecretStore(use_keyring=False),
        capture_frame=lambda: None,
        on_transcript=lambda _s, _t: None,
        on_level=lambda _l: None,
        on_status=lambda _s: None,
        on_dispatch_task=lambda _g: None,
        on_stop_task=lambda: None,
        on_highlight=lambda *_a: None,
    )
    # With no cloud API keys, auto resolves to hands-free local voice!
    assert bridge.resolve_provider() == "local"


def test_ollama_vision_detection_and_compat_text_only_payload(monkeypatch) -> None:
    from airpilot.providers.ollama_helper import is_ollama_url
    from airpilot.providers.openai_compat_provider import OpenAICompatProvider

    assert is_ollama_url("http://localhost:11434/v1")
    assert not is_ollama_url("https://openrouter.ai/api/v1")

    captured_payload: dict[str, Any] = {}

    class FakeResp:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {
                "message": {"content": '{"action":"open_app","text":"calc","label":"Open Calc","reason":"User asked"}'}
            }

    class FakeClient:
        def post(self, url, headers=None, json=None, timeout=None):
            captured_payload.update(json or {})
            return FakeResp()

    import airpilot.providers.openai_compat_provider as mod

    monkeypatch.setattr(mod, "model_supports_vision", lambda _u, _m: False)

    pc = ProviderConfig(enabled=True, base_url="http://localhost:11434/v1", model="qwen2.5:7b", fast_model="qwen2.5:7b")
    prov = OpenAICompatProvider(pc, SecretStore(use_keyring=False))
    prov._http = FakeClient()  # type: ignore[assignment]
    frame = FramePacket(b"fakejpg", "image/jpeg", 640, 360, Rect(0, 0, 1920, 1080))
    act = prov.next_action("open calculator", frame, [], ControlMode.SUPERVISED, "windows", [])
    assert act.action == ActionType.OPEN_APP and act.text == "calc"
    # Verify non-vision Ollama model used native /api/chat with 2048 ctx and no images attached
    assert "images" not in captured_payload["messages"][1]
    assert captured_payload["format"] == "json"
    assert captured_payload["options"]["num_ctx"] == 2048


def test_string_element_id_and_noise_filter() -> None:
    from airpilot.audio.local_voice import is_ignored_transcript

    # Previously crashed with ValueError: invalid literal for int() with base 10: 'close_button'
    act = parse_action_text('{"action":"ui_click","element_id":"close_button","label":"Close"}', provider="compat")
    assert act.action == ActionType.UI_CLICK
    assert act.element_id is None
    assert act.element_label == "close_button"

    # Malformed JSON must return ERROR instead of speaking raw JSON aloud as DONE
    bad = parse_action_text('{"action":"click", broken json', provider="compat")
    assert bad.action == ActionType.ERROR

    # Noise / hallucination filter
    assert is_ignored_transcript("Thank you.")
    assert is_ignored_transcript("ok")
    assert is_ignored_transcript("AirPilot local voice ready. Tell me what to do.")
    assert not is_ignored_transcript("stop")
    assert not is_ignored_transcript("open calculator")


def test_fast_reflex_and_double_escape() -> None:
    from airpilot.core.reflex import match_fast_reflex

    r1 = match_fast_reflex("Open calculator")
    assert r1 is not None and r1.action == ActionType.OPEN_APP and r1.text == "calculator"
    r2 = match_fast_reflex("please scroll down")
    assert r2 is not None and r2.action == ActionType.HOTKEY and r2.keys == ["pagedown"]
    r3 = match_fast_reflex("open chrome and search for laptops")
    assert r3 is None  # compound goal goes to vision/LLM

    # Single Esc must NOT stop task; double Esc within 0.55s MUST stop!
    cfg = AirPilotConfig(active_provider="demo")
    orch = Orchestrator(cfg, SecretStore(use_keyring=False), FakeDriver())
    orch.is_busy = lambda: True  # type: ignore[method-assign]
    stopped = []
    orch.stop_task = lambda: stopped.append(True)  # type: ignore[method-assign]
    orch._handle_emergency_esc()
    assert stopped == []
    orch._handle_emergency_esc()
    assert stopped == [True]


def test_adaptive_vad_and_audio_normalization() -> None:
    import numpy as np

    from airpilot.audio.local_voice import compute_adaptive_threshold, normalize_audio_for_stt

    # Realtek quiet laptop mic (noise floor ~0.00008) must trigger easily, NOT stay deaf at 0.035!
    thresh = compute_adaptive_threshold(0.00008)
    assert thresh <= 0.003

    quiet = np.array([0.0, 0.01, -0.02, 0.005], dtype=np.float32)
    boosted = normalize_audio_for_stt(quiet, target_peak=0.85, max_gain=40.0)
    assert float(np.max(np.abs(boosted))) >= 0.79


def test_spurious_ask_confirm_suppressed_and_minimize_reflex(tmp_path: Path) -> None:
    from airpilot.core.reflex import match_fast_reflex
    from airpilot.providers.base import build_system_prompt

    # Minimize reflex works instantly without calling LLM
    r = match_fast_reflex("minimize the screen")
    assert r is not None and r.action == ActionType.HOTKEY and r.keys == ["win", "down"]

    # Empty UI tree explicitly tells model NOT to emit ui_click
    prompt = build_system_prompt("windows", ControlMode.SUPERVISED, [])
    assert "do NOT use ui_click" in prompt

    # Harmless ask_confirm from model must NOT show ConfirmDialog!
    cfg = AirPilotConfig(active_provider="demo", step_delay_ms=10)
    orch = Orchestrator(
        cfg,
        SecretStore(use_keyring=False),
        FakeDriver(),
        workflow_dir=tmp_path / "wf",
        audit_dir=tmp_path / "audit",
        memory_path=tmp_path / "skills.json",
    )
    confirm_shown = []
    orch.on_confirm_request = lambda *_a: confirm_shown.append(True)
    orch.router.providers["demo"] = ScriptedProvider(
        [
            AgentAction(
                action=ActionType.ASK_CONFIRM,
                text="Yes, I can see your screen clearly.",
                reason="The user is asking about screen visibility.",
            )
        ]
    )
    orch.start_task("Can you see the screen?")
    deadline = time.time() + 5.0
    while orch.is_busy() and time.time() < deadline:
        time.sleep(0.05)
    assert confirm_shown == []


def test_reason_prose_no_false_medium_popup_and_type_reflex() -> None:
    from airpilot.core.reflex import match_fast_reflex

    # LLM writing "remove the overlay" in reason must NOT trigger Safety Check popup!
    policy = SafetyPolicy()
    v = policy.evaluate(
        AgentAction(action=ActionType.CLICK, x=950, y=15, label="Close Chrome window", reason="To remove the overlay"),
        mode=ControlMode.SUPERVISED,
    )
    assert not v.requires_confirmation

    # Typing reflex works instantaneously
    rt = match_fast_reflex("type hello world")
    assert rt is not None and rt.action == ActionType.TYPE and rt.text == "hello world"


def test_skill_memory_and_multilingual_compound_reflexes(tmp_path: Path) -> None:
    from airpilot.core.memory import SkillMemory
    from airpilot.core.reflex import match_fast_reflex, match_fast_reflex_chain

    # Compound voice chain: open notepad and type hello
    chain = match_fast_reflex_chain("open notepad and type hello world")
    assert chain is not None and len(chain) == 3
    assert chain[0].action == ActionType.OPEN_APP and chain[2].action == ActionType.TYPE and chain[2].text == "hello world"

    # Multilingual instant reflexes (Hindi/Hinglish + Spanish + French)
    assert match_fast_reflex("youtube kholo") is not None
    assert match_fast_reflex("neeche scroll") is not None
    assert match_fast_reflex("escribe hola") is not None
    assert match_fast_reflex("ouvrir notepad") is not None

    # Self-learning skill memory: learn -> recall -> fuzzy recall -> fail heals
    mem = SkillMemory(tmp_path / "skills.json")
    assert mem.recall("take a screenshot") is not None  # pre-seeded everyday skill
    learned = mem.learn(
        "send daily standup note",
        "notepad.exe",
        [AgentAction(action=ActionType.TYPE, text="Daily update: all green")],
    )
    assert learned
    recalled = mem.recall("please send daily standup note", "notepad.exe")
    assert recalled is not None and recalled[0].text == "Daily update: all green"
    assert "send daily standup note" in mem.relevant_hints("daily standup note")

    mem.mark_failed("send daily standup note", "notepad.exe")
    assert mem.recall("send daily standup note", "notepad.exe") is None


def test_natural_human_phrasing_hindi_stop_and_pixel_rescaling(tmp_path: Path) -> None:
    from airpilot.audio.local_voice import classify_voice_command
    from airpilot.core.reflex import match_fast_reflex

    # Natural conversational phrasing & Hinglish
    r_chrome = match_fast_reflex("open my chrome that is already open right now")
    assert r_chrome is not None and r_chrome.action == ActionType.OPEN_APP and r_chrome.text == "chrome"
    r_hindi = match_fast_reflex("mera notepad kholo abhi")
    assert r_hindi is not None and r_hindi.action == ActionType.OPEN_APP and r_hindi.text == "notepad"

    # Multilingual phonetic stop commands
    assert classify_voice_command("ruko bhai") == "stop"
    assert classify_voice_command("Rukka bai") == "stop"
    assert classify_voice_command("band karo") == "stop"

    # Out-of-range raw screen pixel coordinates (>1000) rescale instead of clamping x=1919 & corrupting y=540
    pkt = FramePacket(b"x", "image/jpeg", 640, 360, Rect(0, 0, 1920, 1080))
    pt = pkt.map_to_screen(960, 540)  # normalized center-ish vs pixel
    assert pt is not None
    pt_raw = pkt.map_to_screen(1919, 540)
    assert pt_raw is not None and pt_raw[0] >= 1915 and 535 <= pt_raw[1] <= 545

    # Mouse movement during THINKING stops the task immediately!
    cfg = AirPilotConfig(active_provider="demo")
    driver = FakeDriver()
    pos = [500, 500]
    driver.get_cursor_pos = lambda: (pos[0], pos[1])  # type: ignore[method-assign]
    orch = Orchestrator(
        cfg,
        SecretStore(use_keyring=False),
        driver,
        workflow_dir=tmp_path / "wf",
        audit_dir=tmp_path / "audit",
        memory_path=tmp_path / "skills.json",
    )
    orch.state = AgentState.THINKING
    orch.hijack.record_ai_move(500, 500, now=time.monotonic() - 1.0)
    pos[0] = 650  # user moved physical mouse 150px during THINKING!
    assert orch.hijack.is_hijacked(*driver.get_cursor_pos())


def test_router_separate_ollama_slot_and_cloud_cooldown() -> None:
    cfg = AirPilotConfig(active_provider="auto", fallback_order=["compat", "ollama"])
    cfg.providers["compat"].enabled = True
    cfg.providers["ollama"].enabled = True
    secrets = SecretStore(use_keyring=False)
    secrets.set("compat", "sk-or-test")
    router = ProviderRouter(cfg, secrets)
    router.providers["compat"] = ScriptedProvider([], fail=True)
    router.providers["ollama"] = ScriptedProvider([AgentAction(action=ActionType.DONE, text="local ok", provider="ollama")])

    frame = FramePacket(b"x", "image/jpeg", 100, 100, Rect(0, 0, 100, 100))
    act = router.next_action("test", frame, [], ControlMode.AUTONOMOUS, "windows", [])
    assert act.action == ActionType.DONE and act.text == "local ok"
    # Failing cloud provider should now be in cooldown so next call skips straight to ollama!
    assert router._is_in_cooldown("compat")
    assert router.candidate_chain()[0] is router.providers["ollama"]


def test_groq_provider_slot_and_router_order() -> None:
    cfg = AirPilotConfig.from_dict({"active_provider": "auto", "providers": {"compat": {"enabled": True}}})
    assert "groq" in cfg.providers
    assert cfg.providers["groq"].base_url == "https://api.groq.com/openai/v1"
    assert cfg.providers["groq"].model == "qwen/qwen3.8-27b"
    assert "groq" in cfg.fallback_order

    secrets = SecretStore(use_keyring=False)
    secrets.set("groq", "gsk-test-123")
    secrets.set("compat", "sk-or-test-456")
    cfg.providers["compat"].enabled = True
    router = ProviderRouter(cfg, secrets)

    assert router.providers["groq"].is_available()
    assert router.providers["compat"].is_available()
    chain = router.candidate_chain()
    assert chain[0] is router.providers["groq"]
    assert router.providers["compat"] in chain


def test_groq_whisper_stt_and_local_fallback() -> None:
    import httpx
    import numpy as np

    from airpilot.audio.local_voice import LocalVoiceSession, transcribe_via_groq

    captured: dict[str, Any] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization", "")
        captured["body"] = request.content
        return httpx.Response(200, json={"text": "open chrome and search youtube"})

    client = httpx.Client(transport=httpx.MockTransport(_handler))
    audio = np.linspace(-0.2, 0.2, 1600, dtype=np.float32)
    text = transcribe_via_groq(audio, "gsk-live-mock", sample_rate=16000, client=client)
    assert text == "open chrome and search youtube"
    assert captured["url"] == "https://api.groq.com/openai/v1/audio/transcriptions"
    assert captured["auth"] == "Bearer gsk-live-mock"
    assert b"whisper-large-v3-turbo" in captured["body"]
    assert b"RIFF" in captured["body"] and b"WAVE" in captured["body"]

    # Fallback to local Whisper when Groq STT fails
    class _Seg:
        text = "  chrome kholo  "
        no_speech_prob = 0.05

    class _FakeWhisper:
        def transcribe(self, *_args: Any, **_kwargs: Any) -> tuple[list[_Seg], dict[str, Any]]:
            return ([_Seg()], {})

    session = LocalVoiceSession(
        groq_api_key="gsk-fail",
        on_transcript=lambda *_: None,
        on_level=lambda *_: None,
        on_status=lambda *_: None,
        on_dispatch_task=lambda *_: None,
        on_stop_task=lambda: None,
        on_pause_task=lambda: None,
        on_resume_task=lambda: None,
    )
    session._stt_http = httpx.Client(
        transport=httpx.MockTransport(lambda _req: httpx.Response(503, json={"error": "unavailable"}))
    )
    session._whisper = _FakeWhisper()

    fallback_text = session._transcribe_audio(audio)
    assert fallback_text == "chrome kholo"
    assert session._groq_cooldown_until > time.monotonic()
    session.stop()


def test_windows_vk_lookup_letters_symbols_and_hotkey_split() -> None:
    import sys

    if sys.platform != "win32":
        return
    from airpilot.platform.windows import WindowsDriver, _vk_from_name

    assert _vk_from_name("t") == 0x54
    assert _vk_from_name("l") == 0x4C
    assert _vk_from_name("1") == 0x31
    assert _vk_from_name(".") == 0xBE
    assert _vk_from_name("volume_up") == 0xAF

    drv = WindowsDriver()
    captured_inputs: list[Any] = []
    drv._send = lambda *inps: captured_inputs.extend(inps)  # type: ignore[method-assign]
    drv.hotkey(["ctrl", "t"])
    assert len(captured_inputs) == 4  # ctrl down, t down, t up, ctrl up
    captured_inputs.clear()
    drv.hotkey(["ctrl+l"])
    assert len(captured_inputs) == 4


def test_multistep_plan_execution_and_think_strip(tmp_path: Path) -> None:
    raw = '<think>need click then type</think>\n{"action":"done","text":"Done!","steps":[{"action":"click","x":500,"y":200},{"action":"type","text":"hello"},{"action":"key","key":"enter"}]}'
    act = parse_action_text(raw, provider="groq", model="qwen/qwen3.8-27b")
    assert act.action == ActionType.DONE and len(act.steps) == 3

    cfg = AirPilotConfig(active_provider="demo", step_delay_ms=10)
    driver = FakeDriver()
    orch = Orchestrator(
        cfg,
        SecretStore(use_keyring=False),
        driver,
        workflow_dir=tmp_path / "wf",
        audit_dir=tmp_path / "audit",
        memory_path=tmp_path / "skills.json",
    )
    orch.router.providers["demo"] = ScriptedProvider([act])
    orch._run_task_loop("batch test")
    assert any(ev[0] == "click" for ev in driver.events)
    assert ("type", "hello") in driver.events
    assert ("key", "enter") in driver.events


def test_rate_limit_cooldown_and_trained_multilingual_reflexes(tmp_path: Path) -> None:
    from airpilot.audio.local_voice import classify_voice_command
    from airpilot.core.memory import SkillMemory
    from airpilot.core.reflex import match_fast_reflex, match_fast_reflex_chain

    assert ProviderRouter._cooldown_seconds_for_error("429 rate_limit retry_after=3.5s") == 4.0
    assert ProviderRouter._cooldown_seconds_for_error("402 RESOURCE_EXHAUSTED depleted") == 120.0

    r_dev = match_fast_reflex("क्रोम खोलो")
    assert r_dev is not None and r_dev.action == ActionType.OPEN_APP and r_dev.text == "chrome"
    r_url = match_fast_reflex("open github.com")
    assert r_url is not None and r_url.text == "https://github.com"
    r_yt = match_fast_reflex("play lofi beats on youtube")
    assert r_yt is not None and "youtube.com/results" in r_yt.text
    c_search = match_fast_reflex_chain("open chrome and search laptops")
    assert c_search is not None and "google.com/search" in c_search[0].text
    r_vol = match_fast_reflex("awaz badhao")
    assert r_vol is not None and r_vol.action == ActionType.KEY and r_vol.key == "volume_up"
    assert classify_voice_command("रोको भाई") == "stop"

    mem = SkillMemory(tmp_path / "skills.json")
    assert mem.recall("open clipboard history") is not None
    assert mem.recall("address bar pe jao") is not None


def test_open_app_empty_recovery_and_poisoned_skill_sanitize(tmp_path: Path) -> None:
    import json
    import sys

    from airpilot.core.memory import SkillMemory

    if sys.platform == "win32":
        from airpilot.platform.windows import WindowsDriver

        ok, msg = WindowsDriver().open_app("   ")
        assert not ok and "Missing" in msg

    cfg = AirPilotConfig(active_provider="demo")
    driver = FakeDriver()
    orch = Orchestrator(
        cfg,
        SecretStore(use_keyring=False),
        driver,
        workflow_dir=tmp_path / "wf",
        audit_dir=tmp_path / "audit",
        memory_path=tmp_path / "skills.json",
    )
    frame = FramePacket(b"x", "image/jpeg", 640, 360, Rect(0, 0, 1920, 1080))
    status, _ = orch._execute_action(
        AgentAction(action=ActionType.OPEN_APP, text="", label="Focus Chrome"),
        frame,
    )
    assert status == "ok" and ("open_app", "chrome") in driver.events

    # Poisoned open_app("") skill is rejected from learning and purged if already saved on disk
    bad_file = tmp_path / "poisoned.json"
    bad_file.write_text(
        json.dumps([{"key": "bad||", "goal": "bad", "active_app": "", "actions": [{"action": "open_app", "text": ""}]}]),
        encoding="utf-8",
    )
    mem = SkillMemory(bad_file, seed_defaults=False)
    assert mem.recall("bad") is None
    assert not mem.learn("bad again", "chrome.exe", [AgentAction(action=ActionType.OPEN_APP, text="")])


def test_stt_noise_gate_verbose_filter_and_self_echo() -> None:
    import httpx
    import numpy as np

    from airpilot.audio.local_voice import LocalVoiceSession, has_real_speech, is_ignored_transcript, transcribe_via_groq

    assert not has_real_speech(np.zeros(8000, dtype=np.float32), 0.0008)
    assert has_real_speech((np.sin(np.linspace(0, 100, 8000)) * 0.04).astype(np.float32), 0.0008)
    assert is_ignored_transcript("Продолжение следует...")
    assert is_ignored_transcript("Thank you.")

    def _verbose_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "text": "Thank you. Open Chrome",
                "segments": [
                    {"text": "Thank you.", "no_speech_prob": 0.78, "avg_logprob": -0.3},
                    {"text": "Open Chrome", "no_speech_prob": 0.05, "avg_logprob": -0.2},
                ],
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(_verbose_handler))
    txt = transcribe_via_groq(np.ones(1600, dtype=np.float32) * 0.1, "gsk-t", client=client)
    assert txt == "Open Chrome"

    sess = LocalVoiceSession(
        speak_replies=True,
        on_transcript=lambda *_: None,
        on_level=lambda *_: None,
        on_status=lambda *_: None,
        on_dispatch_task=lambda *_: None,
        on_stop_task=lambda: None,
        on_pause_task=lambda: None,
        on_resume_task=lambda: None,
    )
    sess._speaker.speak = lambda *_a: None  # type: ignore[method-assign]
    sess.speak("Chrome is already open.")
    assert sess.is_self_echo("chrome is already open")
    assert not sess.is_self_echo("stop")
    assert not sess.is_self_echo("open youtube")
    sess.stop()


def test_router_429_waits_for_cloud_before_ollama(monkeypatch: Any) -> None:
    import httpx
    import airpilot.providers.router as router_mod

    slept: list[float] = []
    monkeypatch.setattr(router_mod.time, "sleep", lambda s: slept.append(s))

    cfg = AirPilotConfig(active_provider="auto", fallback_order=["groq", "compat", "ollama"])
    cfg.providers["groq"].enabled = True
    cfg.providers["compat"].enabled = True
    cfg.providers["ollama"].enabled = True
    secrets = SecretStore(use_keyring=False)
    secrets.set("groq", "gsk-test")
    secrets.set("compat", "sk-or-test")
    router = ProviderRouter(cfg, secrets)

    class _RateLimitedOnceGroq(ComputerUseProvider):
        name = "groq"

        def __init__(self) -> None:
            self.calls = 0

        def is_available(self) -> bool:
            return True

        def active_model(self, escalate: bool = False) -> str:
            return "qwen/qwen3.8-27b"

        def next_action(self, *args: Any, **kwargs: Any) -> AgentAction:
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("429 rate_limit_exceeded retry_after=3.0s")
            return AgentAction(action=ActionType.DONE, text="groq ok", provider="groq")

    router.providers["groq"] = _RateLimitedOnceGroq()
    router.providers["compat"] = ScriptedProvider([], fail=True)
    router.providers["ollama"] = ScriptedProvider([AgentAction(action=ActionType.DONE, text="ollama", provider="ollama")])

    frame = FramePacket(b"x", "image/jpeg", 100, 100, Rect(0, 0, 100, 100))
    act = router.next_action("test", frame, [], ControlMode.AUTONOMOUS, "windows", [])
    assert act.provider == "groq" and act.text == "groq ok"
    assert slept and slept[0] >= 3.0


def test_scroll_and_chrome_chains_update_hijack_safely(tmp_path: Path) -> None:
    from airpilot.core.reflex import match_fast_reflex_chain

    ch = match_fast_reflex_chain("Open a new tab in Google Chrome.")
    assert ch is not None and len(ch) == 3 and ch[0].text == "google chrome" and ch[2].keys == ["ctrl", "t"]

    cfg = AirPilotConfig(active_provider="demo")
    driver = FakeDriver()
    orch = Orchestrator(
        cfg,
        SecretStore(use_keyring=False),
        driver,
        workflow_dir=tmp_path / "wf",
        audit_dir=tmp_path / "audit",
        memory_path=tmp_path / "skills.json",
    )
    frame = FramePacket(b"x", "image/jpeg", 1000, 1000, Rect(0, 0, 1920, 1080))
    status, _ = orch._execute_action(
        AgentAction(action=ActionType.SCROLL, x=500, y=500, scroll_dy=-5),
        frame,
    )
    assert status == "ok"
    assert orch.hijack._last_ai_pos is not None


def test_cross_lingual_intent_recall_and_zero_diff_detection(tmp_path: Path) -> None:
    import numpy as np

    from airpilot.audio.local_voice import has_real_speech
    from airpilot.core.memory import SkillMemory

    # Cross-language intent skill recall (Hinglish -> trained English skill, without false positives)
    mem = SkillMemory(tmp_path / "skills.json")
    rec_inc = mem.recall("naya incognito kholo")
    assert rec_inc is not None and rec_inc[0].keys == ["ctrl", "shift", "n"]
    rec_clip = mem.recall("clipboard history dikhao")
    assert rec_clip is not None and rec_clip[0].keys == ["win", "v"]
    rec_left = mem.recall("split screen left")
    assert rec_left is not None and rec_left[0].keys == ["win", "left"]

    # Flat constant DC hum rejected by dynamic diff check; real oscillating speech passes
    dc_hum = np.ones(8000, dtype=np.float32) * 0.02
    assert not has_real_speech(dc_hum, 0.0005)

    # Zero-change click verification injects explicit warning note on next frame
    cfg = AirPilotConfig(active_provider="demo", step_delay_ms=10)
    driver = FakeDriver()
    orch = Orchestrator(
        cfg,
        SecretStore(use_keyring=False),
        driver,
        workflow_dir=tmp_path / "wf",
        audit_dir=tmp_path / "audit",
        memory_path=tmp_path / "skills2.json",
    )

    seen_histories: list[list[dict[str, Any]]] = []

    class _ObserveZeroDiff(ComputerUseProvider):
        name = "demo"

        def __init__(self) -> None:
            self.step = 0

        def is_available(self) -> bool:
            return True

        def active_model(self, escalate: bool = False) -> str:
            return "mock"

        def next_action(self, goal: str, frame: Any, history: list[dict[str, Any]], *args: Any, **kwargs: Any) -> AgentAction:
            seen_histories.append([dict(h) for h in history])
            self.step += 1
            if self.step == 1:
                return AgentAction(action=ActionType.CLICK, x=500, y=500, label="Dead button")
            return AgentAction(action=ActionType.DONE, text="Adjusted cleanly")

    orch.router.providers["demo"] = _ObserveZeroDiff()
    orch._run_task_loop("click zero change test")
    assert len(seen_histories) >= 2
    assert "NO screen change detected" in seen_histories[1][-1]["note"]


def test_max_model_defaults_and_non_vision_cloud_guard() -> None:
    from airpilot.audio.live_bridge import LiveVoiceBridge
    from airpilot.providers.ollama_helper import model_supports_vision

    cfg = AirPilotConfig()
    assert cfg.voice.groq_stt_model == "whisper-large-v3"
    assert cfg.capture.max_width == 1440 and cfg.capture.jpeg_quality == 82
    assert not model_supports_vision("https://api.groq.com/openai/v1", "openai/gpt-oss-120b")
    assert model_supports_vision("https://api.groq.com/openai/v1", "qwen/qwen3.8-27b")

    secrets = SecretStore(use_keyring=False)
    secrets.set("groq", "gsk-max-test")
    bridge = LiveVoiceBridge(
        config=cfg,
        secrets=secrets,
        capture_frame=lambda: None,
        on_transcript=lambda *_: None,
        on_level=lambda *_: None,
        on_status=lambda *_: None,
        on_dispatch_task=lambda *_: None,
        on_stop_task=lambda: None,
        on_highlight=lambda *_: None,
    )
    sess = bridge._create_local_voice_session()
    assert sess.groq_stt_model == "whisper-large-v3"


def test_wasapi_resampling_highpass_and_skydive_hearing_fixes() -> None:
    import numpy as np

    from airpilot.audio.audio_io import resample_mono_float32
    from airpilot.audio.local_voice import highpass_voice_filter, is_ignored_transcript
    from airpilot.providers.base import build_system_prompt

    # 48 kHz -> 16 kHz resampling preserves duration ratio cleanly (WASAPI compatibility)
    src = np.sin(np.linspace(0, 20 * np.pi, 4800, dtype=np.float32))
    dst = resample_mono_float32(src, 48000, 16000)
    assert dst.shape == (1600,) and dst.dtype == np.float32

    # High-pass filter strips constant DC / sub-85 Hz fan bias while keeping 400 Hz speech tone intact
    dc_plus_voice = (0.05 + 0.02 * np.sin(2 * np.pi * 400.0 * np.arange(8000) / 16000.0)).astype(np.float32)
    cleaned = highpass_voice_filter(dc_plus_voice)
    assert abs(float(np.mean(cleaned))) < 0.002
    assert float(np.sqrt(np.mean(cleaned * cleaned))) > 0.01

    # Short real commands/confirmations ("yes", "no", "tab") are no longer silenced
    assert not is_ignored_transcript("yes")
    assert not is_ignored_transcript("no")
    assert not is_ignored_transcript("tab")

    # Prompt explicitly confirms mic STT access so LLM never claims it cannot hear user
    prompt = build_system_prompt("windows", ControlMode.AUTONOMOUS, [])
    assert "microphone" in prompt.lower() and "never say you lack microphone access" in prompt.lower()

    # Config preserves Skydive action_speed setting cleanly
    cfg = AirPilotConfig.from_dict({"action_speed": "deliberate"})
    assert cfg.action_speed == "deliberate"

    # Total provider failure in router must return an ERROR AgentAction, never None
    fail_cfg = AirPilotConfig(active_provider="gemini", fallback_order=["gemini"])
    fail_cfg.providers["gemini"].enabled = True
    sec = SecretStore(use_keyring=False)
    sec.set("gemini", "bad-key")
    router = ProviderRouter(fail_cfg, sec)
    router.providers["gemini"] = ScriptedProvider([], fail=True)
    frame = FramePacket(b"x", "image/jpeg", 100, 100, Rect(0, 0, 100, 100))
    err_act = router.next_action("test", frame, [], ControlMode.AUTONOMOUS, "windows", [])
    assert err_act is not None and err_act.action == ActionType.ERROR


def test_silero_vad_media_guard_groq_tpm_and_alttab_breaker(tmp_path: Path) -> None:
    import io
    import numpy as np
    from PIL import Image

    from airpilot.audio.local_voice import LocalVoiceSession
    from airpilot.audio.vad_silero import StreamingSileroVAD, has_wake_word, strip_wake_word
    from airpilot.core.reflex import match_fast_reflex
    from airpilot.providers.openai_compat_provider import OpenAICompatProvider

    # 1. Bundled neural Silero VAD v6 rejects silence & full-scale keyboard clicks
    vad = StreamingSileroVAD()
    assert vad.available()
    clicks = np.zeros(16384, dtype=np.float32)
    clicks[1000:1060] = 0.7
    clicks[6000:6060] = -0.6
    probs = vad.feed(clicks)
    assert probs and max(probs) < 0.25

    # 2. Wake-word detection & stripping
    assert has_wake_word("Hey AirPilot, open Chrome")
    assert strip_wake_word("Hey AirPilot, open Chrome") == "open Chrome"
    assert not has_wake_word("The switch changes who has access")

    # 3. Media-Guard suppresses YouTube narration unless wake word or 'stop'
    dispatched: list[str] = []
    stopped: list[bool] = []
    sess = LocalVoiceSession(
        speak_replies=False,
        on_transcript=lambda *_: None,
        on_level=lambda *_: None,
        on_status=lambda *_: None,
        on_dispatch_task=dispatched.append,
        on_stop_task=lambda: stopped.append(True),
        on_pause_task=lambda: None,
        on_resume_task=lambda: None,
    )
    texts = iter([
        "The switch changes who has access or control",
        "Hey AirPilot skip forward",
        "stop",
    ])
    sess._transcribe_audio = lambda _a: next(texts)  # type: ignore[method-assign]
    dummy_audio = np.zeros(16000, dtype=np.float32)
    sess._transcribe_and_dispatch(dummy_audio, media_active=True)
    assert dispatched == [] and stopped == []
    sess._transcribe_and_dispatch(dummy_audio, media_active=True)
    assert dispatched == ["skip forward"]
    sess._transcribe_and_dispatch(dummy_audio, media_active=True)
    assert stopped == [True]
    sess.stop()

    # 4. Deterministic YouTube/media reflexes
    assert match_fast_reflex("play the video").key == "media_play_pause"  # type: ignore[union-attr]
    assert match_fast_reflex("skip forward").key == "l"  # type: ignore[union-attr]
    assert match_fast_reflex("rewind").key == "j"  # type: ignore[union-attr]
    assert match_fast_reflex("mute karo").key == "volume_mute"  # type: ignore[union-attr]

    # 5. Groq provider trims max_tokens <= 240 and shrinks 1440px -> 1024px to stay under 8,000 TPM
    captured: dict[str, Any] = {}

    class _Resp:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {"choices": [{"message": {"content": '{"action":"done","text":"ok","reason":"ok"}'}}]}

    class _Client:
        def post(self, _url, headers=None, json=None, timeout=None):
            captured.update(json or {})
            return _Resp()

    buf = io.BytesIO()
    Image.new("RGB", (1440, 810), (10, 20, 30)).save(buf, format="JPEG", quality=82)
    pc = ProviderConfig(enabled=True, base_url="https://api.groq.com/openai/v1", model="qwen/qwen3.8-27b", fast_model="qwen/qwen3.8-27b", max_tokens=2048)
    sec = SecretStore(use_keyring=False)
    sec.set("groq", "gsk-test")
    prov = OpenAICompatProvider(pc, sec, provider_name="groq")
    prov._http = _Client()  # type: ignore[assignment]
    frame = FramePacket(buf.getvalue(), "image/jpeg", 1440, 810, Rect(0, 0, 1920, 1080))
    act = prov.next_action("check screen", frame, [], ControlMode.AUTONOMOUS, "windows", [])
    assert act.action == ActionType.DONE
    assert captured["max_tokens"] <= 240

    # 6. Anti-loop breaker halts consecutive alt+tab spam cleanly
    driver = FakeDriver()
    orch = Orchestrator(
        AirPilotConfig(active_provider="demo", step_delay_ms=10),
        SecretStore(use_keyring=False),
        driver,
        workflow_dir=tmp_path / "wf",
        audit_dir=tmp_path / "audit",
        memory_path=tmp_path / "skills.json",
    )
    orch.router.providers["demo"] = ScriptedProvider(
        [AgentAction(action=ActionType.HOTKEY, keys=["alt", "tab"])] * 6
    )
    orch._run_task_loop("stuck alt tab test")
    alt_tabs = [ev for ev in driver.events if ev == ("hotkey", ("alt", "tab"))]
    assert len(alt_tabs) == 2

    # 7. Compact local vision prompt avoids 'steps' example poison & scroll sign normalizes by goal
    from airpilot.providers.base import build_compact_vision_prompt

    cp = build_compact_vision_prompt("windows", ControlMode.AUTONOMOUS, [])
    assert '"steps"' not in cp and "you DO hear the user" in cp
    orch._active_goal_low = "scroll down"
    frame2 = FramePacket(b"x", "image/jpeg", 1000, 1000, Rect(0, 0, 1920, 1080))
    st, note = orch._execute_action(AgentAction(action=ActionType.SCROLL, scroll_dy=5), frame2)
    assert st == "ok" and "dy=-5" in note


def test_fragment_merging_search_correction_and_duplicate_type_breaker(tmp_path: Path) -> None:
    import numpy as np

    from airpilot.audio.local_voice import LocalVoiceSession, is_incomplete_fragment
    from airpilot.core.reflex import match_fast_reflex

    # Incomplete fragments must be held, NOT searched on Google!
    assert is_incomplete_fragment("Search about.")
    assert is_incomplete_fragment("Search about the")
    assert not is_incomplete_fragment("3D printers under 50,000.")
    assert match_fast_reflex("Search about.") is None
    assert match_fast_reflex("Search about the") is None

    # Natural correction prefix 'I said search about ...' fires cleanly
    r = match_fast_reflex("I said search about 3D printers under 50,000.")
    assert r is not None and r.action == ActionType.OPEN_APP and "3D+printers+under+50%2C000" in r.text

    # LocalVoiceSession merges 'Search about the' + '3D printers under 50,000.' into one dispatch
    dispatched: list[str] = []
    sess = LocalVoiceSession(
        speak_replies=False,
        on_transcript=lambda *_: None,
        on_level=lambda *_: None,
        on_status=lambda *_: None,
        on_dispatch_task=dispatched.append,
        on_stop_task=lambda: None,
        on_pause_task=lambda: None,
        on_resume_task=lambda: None,
    )
    utt = iter(["Search about the", "3D printers under 50,000."])
    sess._transcribe_audio = lambda _a: next(utt)  # type: ignore[method-assign]
    dummy = np.zeros(16000, dtype=np.float32)
    sess._transcribe_and_dispatch(dummy, media_active=False)
    assert dispatched == []
    sess._transcribe_and_dispatch(dummy, media_active=False)
    assert dispatched == ["Search about the 3D printers under 50,000."]
    sess.stop()

    # Duplicate TYPE loop breaker prevents typing 25x — presses Enter once on search goal and finishes!
    driver = FakeDriver()
    orch = Orchestrator(
        AirPilotConfig(active_provider="demo", step_delay_ms=10),
        SecretStore(use_keyring=False),
        driver,
        workflow_dir=tmp_path / "wf",
        audit_dir=tmp_path / "audit",
        memory_path=tmp_path / "skills.json",
    )
    orch.router.providers["demo"] = ScriptedProvider([
        AgentAction(action=ActionType.TYPE, text="3D printers under 50000"),
        AgentAction(action=ActionType.TYPE, text="3D printers under 50,000"),
        AgentAction(action=ActionType.TYPE, text="3D printers under 50000"),
    ])
    orch._run_task_loop("find 3D printers under 50000")
    typed_evs = [ev for ev in driver.events if ev[0] == "type"]
    enter_evs = [ev for ev in driver.events if ev == ("key", "enter")]
    assert len(typed_evs) == 1
    assert len(enter_evs) == 1

    # In-browser Chrome search runs Ctrl+L -> type -> Enter inside active tab!
    driver2 = FakeDriver()
    driver2.get_active_window = lambda: ("chrome.exe", "New Tab - Google Chrome", Rect(0, 0, 1920, 1080))  # type: ignore[method-assign]
    orch2 = Orchestrator(
        AirPilotConfig(active_provider="demo", step_delay_ms=10),
        SecretStore(use_keyring=False),
        driver2,
        workflow_dir=tmp_path / "wf2",
        audit_dir=tmp_path / "audit2",
        memory_path=tmp_path / "skills2.json",
    )
    orch2._run_task_loop("I said search about 3D printers under 50,000.")
    assert ("hotkey", ("ctrl", "l")) in driver2.events
    assert ("type", "3D printers under 50,000") in driver2.events
    assert ("key", "enter") in driver2.events

















