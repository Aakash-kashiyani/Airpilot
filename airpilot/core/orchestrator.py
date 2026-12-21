"""Central AirPilot orchestrator: state machine, capture loop, safety gate, mouse-hijack watch, hotkeys, and replay."""

from __future__ import annotations

from collections import deque
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from airpilot.audio.live_bridge import LiveVoiceBridge
from airpilot.core.capture import FrameDiffDetector, encode_frame
from airpilot.core.config import AirPilotConfig, SecretStore, ensure_app_dirs, save_config
from airpilot.core.memory import SkillMemory
from airpilot.core.reflex import match_fast_reflex_chain
from airpilot.core.models import (
    ActionType,
    AgentAction,
    AgentState,
    CaptureScope,
    ControlMode,
    FramePacket,
    OverlayItem,
    Rect,
    SafetyVerdict,
    StepRecord,
    UIElement,
)
from airpilot.core.workflows import AuditLogger, SavedWorkflow, WorkflowStore
from airpilot.platform.base import PlatformDriver
from airpilot.providers.router import ProviderRouter
from airpilot.safety.policy import MouseHijackDetector, SafetyPolicy
from airpilot.tools.registry import ToolRegistry


class Orchestrator:
    """Thread-safe controller bridging platform IO, AI providers, live voice, safety, overlays, and UI callbacks."""

    def __init__(
        self,
        config: AirPilotConfig,
        secrets: SecretStore,
        driver: PlatformDriver,
        *,
        on_state: Callable[[AgentState, str], None] | None = None,
        on_caption: Callable[[str], None] | None = None,
        on_overlay: Callable[[OverlayItem], None] | None = None,
        on_clear_overlay: Callable[[], None] | None = None,
        on_confirm_request: Callable[[str, AgentAction, SafetyVerdict], None] | None = None,
        on_voice_level: Callable[[float], None] | None = None,
        on_voice_status: Callable[[str], None] | None = None,
        on_toggle_bar: Callable[[], None] | None = None,
        on_pick_region: Callable[[], None] | None = None,
        on_step_logged: Callable[[StepRecord], None] | None = None,
        workflow_dir: Path | None = None,
        audit_dir: Path | None = None,
        memory_path: Path | None = None,
    ) -> None:
        ensure_app_dirs()
        self.config = config
        self.secrets = secrets
        self.driver = driver
        self.router = ProviderRouter(config, secrets)
        self.safety = SafetyPolicy(config.safety)
        self.hijack = MouseHijackDetector(threshold_px=config.safety.mouse_hijack_pixels)
        self.diff_detector = FrameDiffDetector()
        self.workflows = WorkflowStore(base_dir=workflow_dir)
        self.audit = AuditLogger(base_dir=audit_dir, enabled=config.safety.save_audit_log)
        self.memory = SkillMemory(path=memory_path)
        self.tools = ToolRegistry()
        self.tools.load_json_tools(Path(config.custom_tools_path))
        self._last_external_window: tuple[str, str] = ("", "")
        self._launched_apps_in_task: set[str] = set()
        self._recent_turns: deque[tuple[str, str]] = deque(maxlen=4)
        self._last_esc_ts: float = 0.0
        self._task_gen: int = 0

        # UI callbacks
        self.on_state = on_state or (lambda _s, _m: None)
        self.on_caption = on_caption or (lambda _t: None)
        self.on_overlay = on_overlay or (lambda _item: None)
        self.on_clear_overlay = on_clear_overlay or (lambda: None)
        self.on_confirm_request = on_confirm_request or (lambda _id, _a, _v: None)
        self.on_voice_level = on_voice_level or (lambda _lvl: None)
        self.on_voice_status = on_voice_status or (lambda _s: None)
        self.on_toggle_bar = on_toggle_bar or (lambda: None)
        self.on_pick_region = on_pick_region or (lambda: None)
        self.on_step_logged = on_step_logged or (lambda _r: None)

        self.state = AgentState.IDLE
        self.custom_region: Rect | None = None
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._pause_event.set()  # set = not paused
        self._worker: threading.Thread | None = None
        self._hijack_thread: threading.Thread | None = None
        self._hotkey_listener = None
        self._pending_confirms: dict[str, tuple[threading.Event, str]] = {}
        self._last_ui_elements: list[UIElement] = []
        self._last_frame: FramePacket | None = None
        self._lock = threading.Lock()

        self.live_voice = LiveVoiceBridge(
            config=self.config,
            secrets=self.secrets,
            capture_frame=self.capture_current_frame,
            on_transcript=lambda speaker, text: self.on_caption(f"{speaker}: {text}"),
            on_level=self.on_voice_level,
            on_status=self.on_voice_status,
            on_dispatch_task=self.start_task,
            on_stop_task=self.stop_task,
            on_highlight=self._highlight_from_live,
            on_pause_task=self._pause_only,
            on_resume_task=self._resume_only,
        )

    def _pause_only(self) -> None:
        if self.is_busy() and self._pause_event.is_set():
            self.toggle_pause()

    def _resume_only(self) -> None:
        if self.is_busy() and not self._pause_event.is_set():
            self.toggle_pause()

    def auto_configure_ollama(self, base_url: str = "http://localhost:11434") -> tuple[bool, str]:
        from airpilot.providers.ollama_helper import pick_best_ollama_models

        primary, fast, has_vision = pick_best_ollama_models(base_url)
        if not primary:
            return False, f"No Ollama models found at {base_url}. Make sure Ollama is running."
        pc = self.config.providers["compat"]
        pc.enabled = True
        pc.base_url = base_url.rstrip("/") + "/v1"
        pc.model = primary
        pc.fast_model = fast or primary
        self.config.active_provider = "compat"
        self.config.capture.max_width = 1024
        self.config.capture.jpeg_quality = 65
        self.apply_config(self.config)
        tag = "vision+UI" if has_vision else "UI-tree only"
        return True, f"Connected to Ollama: {primary} ({tag})"

    def _set_state(self, state: AgentState, message: str = "") -> None:
        self.state = state
        self.on_state(state, message)

    def apply_config(self, cfg: AirPilotConfig) -> None:
        self.config = cfg
        self.router.config = cfg
        self.router.rebuild()
        self.safety.config = cfg.safety
        self.hijack.threshold_px = max(12, int(cfg.safety.mouse_hijack_pixels))
        self.audit.enabled = cfg.safety.save_audit_log
        self.live_voice.config = cfg
        save_config(cfg)

    def set_mode(self, mode: ControlMode) -> None:
        self.config.safety.mode = mode.value
        save_config(self.config)
        self.on_caption(f"Mode: {mode.value.capitalize()}")

    def set_region(self, rect: Rect | None) -> None:
        self.custom_region = rect
        if rect is not None:
            self.config.capture.scope = CaptureScope.REGION.value
            self.on_caption(f"Capture region: {rect.width}x{rect.height}")
        else:
            self.config.capture.scope = CaptureScope.MONITOR.value
            self.on_caption("Capture scope: Full monitor")
        save_config(self.config)

    def _handle_emergency_esc(self) -> None:
        """Skydive-style Double-Escape emergency stop so single Esc still works in normal apps."""
        if not self.is_busy():
            return
        now = time.monotonic()
        if (now - self._last_esc_ts) <= 0.55:
            self._last_esc_ts = 0.0
            self.stop_task()
        else:
            self._last_esc_ts = now
            self.on_caption("Press Esc again quickly to stop AirPilot.")

    def start_global_hotkeys(self) -> None:
        if self._hotkey_listener is not None:
            return
        try:
            from pynput import keyboard  # type: ignore

            mapping = {
                self.config.hotkeys.toggle_bar: lambda: self.on_toggle_bar(),
                self.config.hotkeys.emergency_stop: self._handle_emergency_esc,
                self.config.hotkeys.pause_resume: lambda: self.toggle_pause(),
                self.config.hotkeys.push_to_talk: lambda: self.live_voice.arm_manual_listen(7.0),
                self.config.hotkeys.pick_region: lambda: self.on_pick_region(),
            }
            self._hotkey_listener = keyboard.GlobalHotKeys(mapping)
            self._hotkey_listener.daemon = True
            self._hotkey_listener.start()
        except Exception:
            self._hotkey_listener = None

    def stop_global_hotkeys(self) -> None:
        if self._hotkey_listener is not None:
            try:
                self._hotkey_listener.stop()
            except Exception:
                pass
            self._hotkey_listener = None

    def is_busy(self) -> bool:
        return self._worker is not None and self._worker.is_alive()

    def capture_current_frame(self) -> FramePacket | None:
        try:
            app_name, title, win_rect = self.driver.get_active_window()
            # Never report AirPilot's own command-bar window as the target app!
            is_self = (
                app_name.lower() in {"python.exe", "pythonw.exe", "airpilot.exe"}
                and ("airpilot" in title.lower() or not title.strip())
            )
            if is_self and self._last_external_window[0]:
                app_name, title = self._last_external_window
                win_rect = None
            elif not is_self and app_name:
                self._last_external_window = (app_name, title)
            scope = CaptureScope(self.config.capture.scope)
            if scope == CaptureScope.REGION and self.custom_region is not None:
                source_rect = self.custom_region
                image = self.driver.capture_rect(source_rect)
            elif scope == CaptureScope.ACTIVE_WINDOW and win_rect is not None and win_rect.width > 40 and win_rect.height > 40:
                source_rect = win_rect
                image = self.driver.capture_rect(source_rect)
            else:
                image, source_rect = self.driver.capture_monitor(self.config.capture.monitor_index)
            diff = self.diff_detector.score(image)
            frame = encode_frame(
                image=image,
                source_rect=source_rect,
                max_width=self.config.capture.max_width,
                jpeg_quality=self.config.capture.jpeg_quality,
                active_app=app_name,
                active_title=title,
                diff_score=diff,
            )
            self._last_frame = frame
            return frame
        except Exception as exc:
            self.on_caption(f"Capture error: {exc}")
            return None

    def _highlight_from_live(self, x: float, y: float, width: float, height: float, label: str) -> None:
        frame = self._last_frame or self.capture_current_frame()
        if frame is None:
            return
        rect = frame.map_rect_to_screen(x, y, width, height)
        self.on_overlay(
            OverlayItem(kind="highlight", rect=rect, label=label, color="#38BDF8", ttl_seconds=4.5, created_at=time.monotonic())
        )

    def start_task(self, goal: str) -> None:
        goal = goal.strip()
        if not goal:
            return
        prev_worker = self._worker
        if self.is_busy():
            self.stop_task()
            if prev_worker is not None and prev_worker.is_alive():
                prev_worker.join(timeout=0.5)
        self._task_gen += 1
        gen = self._task_gen
        self._stop_event.clear()
        self._pause_event.set()
        self.hijack.reset()
        try:
            cx, cy = self.driver.get_cursor_pos()
            self.hijack.record_ai_move(cx, cy)
        except Exception:
            pass
        self.diff_detector.reset()
        self._worker = threading.Thread(target=self._run_task_loop, args=(goal, gen), daemon=True, name="airpilot-agent")
        self._worker.start()
        self._start_hijack_watch()

    def replay_workflow(self, workflow: SavedWorkflow) -> None:
        if self.is_busy():
            self.stop_task()
        self._stop_event.clear()
        self._pause_event.set()
        self.hijack.reset()
        self._worker = threading.Thread(target=self._run_replay_loop, args=(workflow,), daemon=True, name="airpilot-replay")
        self._worker.start()
        self._start_hijack_watch()

    def toggle_pause(self) -> None:
        if not self.is_busy():
            return
        if self._pause_event.is_set():
            self._pause_event.clear()
            self._set_state(AgentState.PAUSED, "Paused — press Ctrl+Shift+P or click Resume.")
            self.on_caption("Paused by user")
        else:
            self.hijack.reset()
            self._pause_event.set()
            self._set_state(AgentState.ACTING, "Resumed")
            self.on_caption("Resumed")

    def stop_task(self) -> None:
        self._stop_event.set()
        self._pause_event.set()
        for cid, (evt, _decision) in list(self._pending_confirms.items()):
            self._pending_confirms[cid] = (evt, "stop")
            evt.set()
        self.on_clear_overlay()
        self._set_state(AgentState.IDLE, "Stopped")
        self.on_caption("Stopped — control returned to you.")

    def resolve_confirm(self, confirm_id: str, decision: str) -> None:
        """decision: 'approve' | 'deny' | 'stop'."""
        pair = self._pending_confirms.get(confirm_id)
        if pair:
            evt, _ = pair
            self._pending_confirms[confirm_id] = (evt, decision)
            evt.set()

    def toggle_voice(self) -> tuple[bool, str]:
        if self.live_voice.is_running:
            self.live_voice.stop()
            return False, "Voice stopped"
        return self.live_voice.start()

    def _start_hijack_watch(self) -> None:
        if not self.config.safety.mouse_hijack_enabled:
            return
        if self._hijack_thread is not None and self._hijack_thread.is_alive():
            return

        def _watch() -> None:
            while self.is_busy() and not self._stop_event.is_set():
                if self._pause_event.is_set() and self.state in {AgentState.THINKING, AgentState.ACTING}:
                    try:
                        cx, cy = self.driver.get_cursor_pos()
                        if self.hijack.is_hijacked(cx, cy):
                            self.on_caption("Cursor moved — AirPilot stopped.")
                            self.stop_task()
                            return
                    except Exception:
                        pass
                time.sleep(0.04)

        self._hijack_thread = threading.Thread(target=_watch, daemon=True, name="airpilot-hijack-watch")
        self._hijack_thread.start()

    def _wait_if_paused(self) -> bool:
        while not self._pause_event.is_set():
            if self._stop_event.is_set():
                return False
            time.sleep(0.08)
        return not self._stop_event.is_set()

    def _request_confirmation(self, action: AgentAction, verdict: SafetyVerdict) -> str:
        cid = uuid.uuid4().hex[:8]
        evt = threading.Event()
        self._pending_confirms[cid] = (evt, "deny")
        self._set_state(AgentState.AWAITING_CONFIRM, verdict.reason)
        self.on_confirm_request(cid, action, verdict)
        while not evt.wait(timeout=0.15):
            if self._stop_event.is_set():
                self._pending_confirms.pop(cid, None)
                return "stop"
        _, decision = self._pending_confirms.pop(cid, (evt, "deny"))
        return decision

    def _run_task_loop(self, goal: str, gen: int | None = None) -> None:
        task_id = uuid.uuid4().hex[:8]
        my_gen = self._task_gen if gen is None else gen
        # Seed recent multi-turn context cleanly so follow-ups ("now search ...", "close it") understand prior actions
        history: list[dict[str, Any]] = [
            {"action": "prior_turn", "status": "ok", "label": prev_g[:48], "note": prev_r[:64]}
            for prev_g, prev_r in list(self._recent_turns)[-2:]
        ]
        recorded: list[AgentAction] = []
        consecutive_failures = 0
        used_provider = ""
        used_model = ""
        mode = ControlMode(self.config.safety.mode)
        self._active_goal_low = goal.lower()
        self._launched_apps_in_task.clear()

        self._set_state(AgentState.THINKING, f"Working on: {goal[:60]}")
        self.on_caption(f"Goal: {goal}")

        # 1. Skydive-speed instant local reflex / compound chain (<5ms, zero LLM call)
        reflex_chain = match_fast_reflex_chain(goal)
        if reflex_chain is not None and mode != ControlMode.GUIDE:
            frame = self.capture_current_frame()
            if frame is not None and my_gen == self._task_gen:
                # When browser is already active, perform Skydive in-tab address-bar typing instead of spawning extra tabs!
                if (
                    len(reflex_chain) == 1
                    and reflex_chain[0].action == ActionType.OPEN_APP
                    and reflex_chain[0].text.startswith("https://www.google.com/search?q=")
                    and frame.active_app.lower() in {"chrome.exe", "msedge.exe", "firefox.exe"}
                ):
                    qs = parse_qs(urlparse(reflex_chain[0].text).query)
                    q_txt = (qs.get("q") or [""])[0].strip()
                    if q_txt:
                        reflex_chain = [
                            AgentAction(action=ActionType.HOTKEY, keys=["ctrl", "l"], label="Address bar", reason="Focus search bar", provider="reflex", model="local-reflex"),
                            AgentAction(action=ActionType.WAIT, seconds=0.14, label="Ready", reason="Wait for address bar focus", provider="reflex", model="local-reflex"),
                            AgentAction(action=ActionType.TYPE, text=q_txt, label=f"Typing: {q_txt[:26]}", reason="Type search query", provider="reflex", model="local-reflex"),
                            AgentAction(action=ActionType.KEY, key="enter", label="Searching...", reason="Submit search", provider="reflex", model="local-reflex"),
                        ]
                ok_all = True
                last_msg = ""
                for act in reflex_chain:
                    if my_gen != self._task_gen or not self._wait_if_paused():
                        return
                    t0 = time.monotonic()
                    status, note = self._process_action(task_id, act, frame, mode, (time.monotonic() - t0) * 1000.0)
                    last_msg = act.label or note
                    if status != "ok":
                        ok_all = False
                        break
                if ok_all:
                    self._recent_turns.append((goal, last_msg))
                    self.on_caption(last_msg)
                    if mode == ControlMode.GUIDE or self.config.action_speed == "deliberate":
                        self.live_voice.speak(last_msg)
                    self._set_state(AgentState.IDLE, "Completed")
                    return

        # 2. Fast Self-Learning Recall (<5ms from ~/.airpilot/learned_skills.json)
        first_frame = self.capture_current_frame()
        if first_frame is not None and mode != ControlMode.GUIDE:
            recalled = self.memory.recall(goal, first_frame.active_app)
            if recalled is not None and my_gen == self._task_gen:
                replayed_ok = True
                last_msg = f"Replayed: {goal[:32]}"
                for act in recalled:
                    if my_gen != self._task_gen or not self._wait_if_paused():
                        return
                    status, note = self._process_action(task_id, act, first_frame, mode, 0.0)
                    last_msg = act.label or note
                    if status != "ok":
                        replayed_ok = False
                        break
                if replayed_ok:
                    self.memory.learn(goal, first_frame.active_app, recalled)
                    self._recent_turns.append((goal, last_msg))
                    self.on_caption(last_msg)
                    self.live_voice.speak(last_msg)
                    self._set_state(AgentState.IDLE, "Completed")
                    return
                self.memory.mark_failed(goal, first_frame.active_app)

        hints = self.memory.relevant_hints(goal)
        recent_click_pts: list[tuple[int, int]] = []
        recent_alt_tabs = 0
        last_type_norm = ""
        pressed_enter_since_type = False
        last_mutating_action: ActionType | None = None
        last_mutating_win: tuple[str, str] | None = None

        for _step_idx in range(max(1, self.config.safety.max_steps_per_task)):
            if my_gen != self._task_gen or not self._wait_if_paused():
                return

            frame = first_frame if (_step_idx == 0 and first_frame is not None) else self.capture_current_frame()
            first_frame = None
            if frame is None:
                self._set_state(AgentState.ERROR, "Screen capture failed.")
                return

            if (
                _step_idx > 0
                and last_mutating_action in {ActionType.CLICK, ActionType.DOUBLE_CLICK, ActionType.UI_CLICK}
                and frame.diff_score < 0.004
                and last_mutating_win == (frame.active_app, frame.active_title)
                and history
            ):
                history[-1]["note"] = (
                    f"{history[-1].get('note', '')} — NO screen change detected; try UI element ID, hotkey, or alternate coords"
                ).strip(" —")

            ui_elements: list[UIElement] = []
            if self.config.capture.include_ui_tree:
                try:
                    ui_elements = self.driver.list_ui_elements(self.config.capture.ui_tree_max_elements)
                except Exception:
                    ui_elements = []
            self._last_ui_elements = ui_elements

            escalate = self.config.smart_escalation and consecutive_failures >= self.config.escalation_failures
            self._set_state(AgentState.THINKING, "Thinking (flagship)..." if escalate else "Observing...")

            t0 = time.monotonic()
            action = self.router.next_action(
                goal=goal,
                frame=frame,
                history=history,
                mode=mode,
                os_name=self.driver.os_name,
                ui_elements=ui_elements,
                custom_tools_desc=self.tools.tool_descriptions(),
                escalate=escalate,
                learned_hints=hints,
            )
            latency_ms = (time.monotonic() - t0) * 1000.0
            used_provider = action.provider or used_provider
            used_model = action.model or used_model

            if my_gen != self._task_gen or not self._wait_if_paused():
                return

            # Suppress spurious model-emitted ask_confirm on harmless questions / visibility checks
            if action.action == ActionType.ASK_CONFIRM:
                blob = f"{action.text} {action.reason} {action.label}".lower()
                real_risk = any(
                    kw in blob
                    for kw in ("delete", "erase", "format", "send", "email", "pay", "buy", "purchase", "order", "uninstall", "sudo", "shutdown", "restart", "password")
                )
                if not real_risk:
                    reply = action.text or action.reason or "Done."
                    action = AgentAction(action=ActionType.DONE, text=reply, label=action.label or "Reply", reason=action.reason, provider=action.provider, model=action.model, steps=action.steps)

            if action.steps:
                # Execute batched deterministic sub-steps smoothly in sequence (saves round-trips!)
                batch_ok = True
                for sub in action.steps:
                    if my_gen != self._task_gen or not self._wait_if_paused():
                        return
                    sub.provider = sub.provider or action.provider
                    sub.model = sub.model or action.model
                    s_status, s_note = self._process_action(task_id, sub, frame, mode, latency_ms)
                    history.append({"action": sub.action.value, "status": s_status, "label": sub.label, "note": s_note})
                    if s_status in {"ok", "guide"} and sub.action not in {ActionType.DONE, ActionType.ERROR, ActionType.ASK_CONFIRM}:
                        if not (
                            recorded
                            and sub.action == ActionType.OPEN_APP
                            and recorded[-1].action == ActionType.OPEN_APP
                            and recorded[-1].text.strip().lower() == sub.text.strip().lower()
                        ):
                            recorded.append(sub)
                        if sub.action == ActionType.OPEN_APP:
                            time.sleep(0.38)
                        else:
                            time.sleep(0.05)
                    else:
                        batch_ok = False
                        consecutive_failures += 1
                        break
                if batch_ok:
                    consecutive_failures = 0
                    if action.action == ActionType.DONE:
                        if recorded and used_provider != "demo":
                            self.workflows.save(name=goal[:42], prompt=goal, actions=recorded, provider=used_provider, model=used_model)
                            self.memory.learn(goal, frame.active_app, recorded)
                        msg = action.text or action.label or "Done!"
                        self._recent_turns.append((goal, msg))
                        if not msg.strip().startswith("{"):
                            self.on_caption(msg)
                            self.live_voice.speak(msg)
                        self._set_state(AgentState.IDLE, "Completed")
                        return
                time.sleep(max(0.08, self.config.step_delay_ms / 1000.0))
                continue

            # Universal duplicate-TYPE breaker: NEVER re-type identical text (even with comma/space diffs like 50,000 vs 50000)!
            if action.action == ActionType.TYPE:
                cur_type_norm = re.sub(r"[^a-z0-9]+", "", (action.text or "").lower())
                if cur_type_norm and cur_type_norm == last_type_norm:
                    if not pressed_enter_since_type and any(k in self._active_goal_low for k in ("search", "google", "find", "go to", "open ", "youtube")):
                        self.driver.press_key("enter")
                        self.on_caption("Submitted search.")
                    else:
                        self.on_caption("Stopped duplicate typing.")
                    self._set_state(AgentState.IDLE, "Completed")
                    return
                last_type_norm = cur_type_norm
                pressed_enter_since_type = False
            elif action.action == ActionType.KEY and action.key.lower().strip() == "enter":
                pressed_enter_since_type = True

            status, note = self._process_action(task_id, action, frame, mode, latency_ms)
            last_mutating_action = action.action if status == "ok" else None
            last_mutating_win = (frame.active_app, frame.active_title)
            history.append({"action": action.action.value, "status": status, "label": action.label, "note": note})
            if status in {"ok", "guide"} and action.action not in {ActionType.DONE, ActionType.ERROR, ActionType.ASK_CONFIRM}:
                # Deduplicate consecutive identical open_app entries in recorded workflow
                if not (
                    recorded
                    and action.action == ActionType.OPEN_APP
                    and recorded[-1].action == ActionType.OPEN_APP
                    and recorded[-1].text.strip().lower() == action.text.strip().lower()
                ):
                    recorded.append(action)

            # Anti-loop breaker: stop cleanly if model clicks same spot repeatedly OR flip-flops alt+tab
            if action.action == ActionType.HOTKEY and tuple(k.lower().strip() for k in action.keys) == ("alt", "tab"):
                recent_alt_tabs += 1
                if recent_alt_tabs >= 2:
                    self.on_caption("Stopped window-switching loop — tell me which app to focus.")
                    self._set_state(AgentState.IDLE, "Stopped loop")
                    return
            else:
                recent_alt_tabs = 0

            if action.action in {ActionType.CLICK, ActionType.DOUBLE_CLICK} and note.startswith("click @"):
                pt = frame.map_to_screen(action.x, action.y, action.pixel_coords)
                if pt is not None:
                    if len(recent_click_pts) >= 2 and all(
                        abs(pt[0] - prev[0]) <= 22 and abs(pt[1] - prev[1]) <= 22 for prev in recent_click_pts[-2:]
                    ):
                        self.on_caption("Stopped repeated clicks — tell me what to try instead.")
                        self._set_state(AgentState.IDLE, "Stopped loop")
                        return
                    recent_click_pts.append(pt)

            if status in {"error", "denied", "blocked"}:
                consecutive_failures += 1
            else:
                consecutive_failures = 0

            if action.action == ActionType.DONE:
                if recorded and used_provider != "demo":
                    self.workflows.save(name=goal[:42], prompt=goal, actions=recorded, provider=used_provider, model=used_model)
                    self.memory.learn(goal, frame.active_app, recorded)
                msg = action.text or action.label or "Done!"
                if msg.strip().startswith("{"):
                    msg = action.label or "Task finished."
                self._recent_turns.append((goal, msg))
                self.on_caption(msg)
                self.live_voice.speak(msg)
                self._set_state(AgentState.IDLE, "Completed")
                return

            if action.action == ActionType.ERROR:
                self.on_caption(f"Error: {action.reason}")
                self.live_voice.speak(f"Sorry, {action.reason[:100]}")
                self._set_state(AgentState.ERROR, action.reason[:80])
                return

            # Let newly opened/focused windows finish rendering before next screenshot
            if status == "ok" and action.action == ActionType.OPEN_APP:
                time.sleep(0.38)
            else:
                time.sleep(max(0.08, self.config.step_delay_ms / 1000.0))

        self._set_state(AgentState.IDLE, "Reached max step limit.")
        self.on_caption(f"Stopped after {self.config.safety.max_steps_per_task} steps (safety limit).")

    def _run_replay_loop(self, workflow: SavedWorkflow) -> None:
        task_id = f"replay-{uuid.uuid4().hex[:6]}"
        mode = ControlMode(self.config.safety.mode)
        self._set_state(AgentState.ACTING, f"Replaying: {workflow.name}")
        for raw_step in workflow.steps:
            if not self._wait_if_paused():
                return
            frame = self.capture_current_frame()
            if frame is None:
                return
            action = AgentAction.from_dict(raw_step)
            self._process_action(task_id, action, frame, mode, 0.0)
            time.sleep(max(0.08, self.config.step_delay_ms / 1000.0))
        self.on_caption(f"Finished replaying '{workflow.name}'")
        self._set_state(AgentState.IDLE, "Replay complete")

    def _process_action(
        self,
        task_id: str,
        action: AgentAction,
        frame: FramePacket,
        mode: ControlMode,
        latency_ms: float,
    ) -> tuple[str, str]:
        verdict = self.safety.evaluate(action, frame.active_app, frame.active_title, mode=mode)
        status = "ok"
        note = action.reason

        if verdict.blocked:
            status = "guide" if mode == ControlMode.GUIDE else "blocked"
            note = verdict.reason
            self.on_caption(note)
        elif verdict.requires_confirmation:
            decision = self._request_confirmation(action, verdict)
            if decision == "stop":
                self.stop_task()
                return "denied", "User stopped task"
            if decision != "approve":
                status = "denied"
                note = "User denied action"
                self.on_caption(note)
            elif action.action == ActionType.ASK_CONFIRM:
                note = "User approved confirmation"
                self.on_caption("Approved — continuing...")
            else:
                self._set_state(AgentState.ACTING, action.label or action.action.value)
                status, note = self._execute_action(action, frame)
        else:
            self._set_state(AgentState.ACTING, action.label or action.action.value)
            status, note = self._execute_action(action, frame)

        record = StepRecord(
            timestamp=time.time(),
            action=action.to_dict(),
            status=status,
            note=note,
            latency_ms=latency_ms,
            provider=action.provider,
            model=action.model,
        )
        self.audit.log(task_id, record, active_app=frame.active_app)
        self.on_step_logged(record)
        return status, note

    def _execute_action(self, action: AgentAction, frame: FramePacket) -> tuple[str, str]:
        a = action.action
        try:
            if a in {ActionType.CLICK, ActionType.DOUBLE_CLICK, ActionType.TRIPLE_CLICK, ActionType.RIGHT_CLICK, ActionType.MIDDLE_CLICK}:
                pt = frame.map_to_screen(action.x, action.y, action.pixel_coords)
                if pt is None:
                    # Recover if model put element_id/element_label inside a 'click' action
                    target = next((e for e in self._last_ui_elements if action.element_id is not None and e.element_id == action.element_id), None)
                    if target is None and action.element_label:
                        needle = action.element_label.lower().replace("_", " ").strip()
                        target = next((e for e in self._last_ui_elements if needle and needle in e.title.lower()), None)
                    if target is not None:
                        pt = target.rect.center
                if pt is None:
                    return "error", "Missing click coordinates (x,y must be 0..1000)"
                button = "right" if a == ActionType.RIGHT_CLICK else ("middle" if a == ActionType.MIDDLE_CLICK else "left")
                clicks = 2 if a == ActionType.DOUBLE_CLICK else (3 if a == ActionType.TRIPLE_CLICK else 1)
                self._smooth_move_with_overlay(pt[0], pt[1], action.label, action.color)
                self._show_cursor_ripple(pt[0], pt[1], action.label, action.color)
                self.driver.click(pt[0], pt[1], button=button, clicks=clicks)
                return "ok", f"{a.value} @ {pt}"

            if a == ActionType.MOVE:
                pt = frame.map_to_screen(action.x, action.y, action.pixel_coords)
                if pt is None:
                    return "error", "Missing move coordinates"
                self._smooth_move_with_overlay(pt[0], pt[1], action.label, action.color)
                return "ok", f"move @ {pt}"

            if a == ActionType.DRAG:
                p1 = frame.map_to_screen(action.x, action.y, action.pixel_coords)
                p2 = frame.map_to_screen(action.x2, action.y2, action.pixel_coords)
                if p1 is None or p2 is None:
                    return "error", "Missing drag coordinates"
                self._smooth_move_with_overlay(p1[0], p1[1], action.label or "Drag", action.color)
                # Extend AI move tracking across the 0.25s drag glide soMouseHijackDetector won't false-trigger
                self.hijack.record_ai_move(p2[0], p2[1], now=time.monotonic() + 0.26)
                self.driver.drag(p1[0], p1[1], p2[0], p2[1])
                self.hijack.record_ai_move(p2[0], p2[1])
                return "ok", f"drag {p1} -> {p2}"

            if a == ActionType.SCROLL:
                pt = frame.map_to_screen(action.x, action.y, action.pixel_coords)
                if pt is not None:
                    self._smooth_move_with_overlay(pt[0], pt[1], action.label or "Scrolling", action.color)
                dy = action.scroll_dy if (action.scroll_dy or action.scroll_dx) else -4
                g_low = getattr(self, "_active_goal_low", "")
                if any(w in g_low for w in ("scroll down", "down", "neeche", "niche", "bajar", "descendre")) and dy > 0:
                    dy = -abs(dy)
                elif any(w in g_low for w in ("scroll up", "upar", "subir", "monter")) and dy < 0:
                    dy = abs(dy)
                self.driver.scroll(None, None, action.scroll_dx, dy)
                return "ok", f"scroll dx={action.scroll_dx} dy={dy}"

            if a == ActionType.TYPE:
                pace_map = {"deliberate": 0.052, "balanced": 0.022, "fast": 0.006}
                delay = pace_map.get((self.config.action_speed or "balanced").lower(), 0.022)
                if self.config.typing_mode == "clipboard":
                    self.driver.type_text(action.text, mode="clipboard")
                else:
                    try:
                        self.driver.type_text(action.text, mode=self.config.typing_mode, char_delay_s=delay)  # type: ignore[call-arg]
                    except TypeError:
                        self.driver.type_text(action.text, mode=self.config.typing_mode)
                return "ok", f"typed {action.text[:48]!r}"

            if a == ActionType.KEY:
                self.driver.press_key(action.key)
                return "ok", f"key {action.key}"

            if a == ActionType.HOTKEY:
                self.driver.hotkey(action.keys)
                return "ok", f"hotkey {'+'.join(action.keys)}"

            if a == ActionType.UI_CLICK:
                target = next((e for e in self._last_ui_elements if action.element_id is not None and e.element_id == action.element_id), None)
                if target is None and action.element_label:
                    needle = action.element_label.lower().replace("_", " ").strip()
                    target = next(
                        (e for e in self._last_ui_elements if needle and (needle in e.title.lower() or e.title.lower() in needle)),
                        None,
                    )
                if target is None:
                    # Graceful fallback: if model supplied pixel/normalized coords, smoothly move & click!
                    pt = frame.map_to_screen(action.x, action.y, action.pixel_coords)
                    if pt is not None:
                        self._smooth_move_with_overlay(pt[0], pt[1], action.label, action.color)
                        self._show_cursor_ripple(pt[0], pt[1], action.label, action.color)
                        self.driver.click(pt[0], pt[1], button="left", clicks=1)
                        return "ok", f"click fallback @ {pt}"
                    # Smart fallback for common hallucinated window chrome names on Electron/Chromium apps
                    lbl = f"{action.element_label} {action.label}".lower()
                    if "minimize" in lbl:
                        self.driver.hotkey(["win", "down"])
                        return "ok", "Minimized window via Win+Down"
                    if "maximize" in lbl:
                        self.driver.hotkey(["win", "up"])
                        return "ok", "Maximized window via Win+Up"
                    return "error", f"UI element {action.element_id or action.element_label} not found"
                cx, cy = target.rect.center
                self.on_overlay(
                    OverlayItem(kind="highlight", rect=target.rect, label=action.label or target.title, color="#22D3EE", ttl_seconds=2.2, created_at=time.monotonic())
                )
                self._smooth_move_with_overlay(cx, cy, action.label or target.title, "#22D3EE")
                self._show_cursor_ripple(cx, cy, action.label or target.title, "#22D3EE")
                self.driver.click(cx, cy, button="left", clicks=1)
                return "ok", f"ui_click [{target.element_id}] {target.title}"

            if a == ActionType.UI_READ:
                elems = self.driver.list_ui_elements(self.config.capture.ui_tree_max_elements)
                self._last_ui_elements = elems
                return "ok", f"read {len(elems)} UI elements"

            if a == ActionType.OPEN_APP:
                app_target = action.text.strip()
                if not app_target:
                    # Recover gracefully if LLM described the app in label/reason instead of 'text'
                    hint_blob = f"{action.label} {action.reason}".lower()
                    for cand in ("chrome", "edge", "firefox", "notepad", "calculator", "explorer", "terminal", "powershell", "vscode", "settings", "spotify", "discord", "whatsapp", "youtube", "google", "github", "gmail"):
                        if cand in hint_blob:
                            app_target = f"https://www.{cand}.com" if cand in {"youtube", "google", "github"} else cand
                            action.text = app_target
                            break
                if not app_target:
                    return "error", "Missing app name in 'text' for open_app"
                norm_app = app_target.lower().removesuffix(".exe")
                if norm_app in self._launched_apps_in_task:
                    return "ok", f"{app_target} was already launched — task step done."
                ok, msg = self.driver.open_app(app_target)
                if ok and norm_app:
                    self._launched_apps_in_task.add(norm_app)
                return ("ok" if ok else "error"), msg

            if a == ActionType.SHELL:
                code, out = self.driver.run_shell(action.text)
                return ("ok" if code == 0 else "error"), f"exit={code} {out[:200]}"

            if a == ActionType.CLIPBOARD_GET:
                return "ok", self.driver.get_clipboard()[:400]

            if a == ActionType.CLIPBOARD_SET:
                ok = self.driver.set_clipboard(action.text)
                return ("ok" if ok else "error"), "clipboard updated" if ok else "clipboard write failed"

            if a == ActionType.HIGHLIGHT:
                rect = frame.map_rect_to_screen(
                    action.x or 250, action.y or 250, action.width or 200, action.height or 120, action.pixel_coords
                )
                self.on_overlay(
                    OverlayItem(
                        kind="highlight",
                        rect=rect,
                        label=action.label or action.reason[:40],
                        color=action.color,
                        ttl_seconds=max(1.5, action.seconds),
                        created_at=time.monotonic(),
                    )
                )
                self.on_caption(action.label or action.reason)
                if mode == ControlMode.GUIDE:
                    self.live_voice.speak(action.label or action.text or action.reason)
                return "guide", "highlight shown"

            if a == ActionType.ANNOTATE:
                p1 = frame.map_to_screen(action.x or 200, action.y or 200, action.pixel_coords) or (200, 200)
                p2 = frame.map_to_screen(action.x2 or 500, action.y2 or 350, action.pixel_coords) or (500, 350)
                self.on_overlay(
                    OverlayItem(
                        kind="arrow",
                        x=p1[0],
                        y=p1[1],
                        x2=p2[0],
                        y2=p2[1],
                        label=action.label or action.reason[:48],
                        color=action.color,
                        ttl_seconds=max(1.5, action.seconds),
                        created_at=time.monotonic(),
                    )
                )
                self.on_caption(action.label or action.reason)
                if mode == ControlMode.GUIDE:
                    self.live_voice.speak(action.label or action.text or action.reason)
                return "guide", "annotation shown"

            if a == ActionType.CLEAR_OVERLAY:
                self.on_clear_overlay()
                return "ok", "overlay cleared"

            if a == ActionType.TOOL_CALL:
                out = self.tools.execute(action.tool_name, action.tool_args)
                return "ok", out[:300]

            if a == ActionType.WAIT:
                time.sleep(max(0.1, min(10.0, action.seconds)))
                return "ok", f"waited {action.seconds}s"

            if a in {ActionType.SCREENSHOT, ActionType.DONE, ActionType.ASK_CONFIRM}:
                return "ok", action.reason or action.text

            return "error", f"Unsupported action: {a.value}"
        except Exception as exc:
            return "error", str(exc)

    def _smooth_move_with_overlay(self, x: int, y: int, label: str, color: str) -> None:
        self.hijack.record_ai_move(x, y)
        if self.config.overlay_enabled and self.config.show_ai_cursor:
            self.on_overlay(OverlayItem(kind="cursor", x=x, y=y, label=label, color=color, ttl_seconds=2.4, created_at=time.monotonic()))
        if hasattr(self.driver, "smooth_move_to"):
            last_emit = [0.0]

            def _on_step(ix: int, iy: int) -> None:
                self.hijack.record_ai_move(ix, iy)
                now = time.monotonic()
                if self.config.overlay_enabled and self.config.show_ai_cursor and (now - last_emit[0]) >= 0.016:
                    last_emit[0] = now
                    self.on_overlay(OverlayItem(kind="cursor", x=ix, y=iy, label=label, color=color, ttl_seconds=1.6, created_at=now))

            # 0.0 lets driver use distance-scaled curved 120Hz arc (0.22-0.46s) in balanced mode
            speed_dur = {"deliberate": 0.58, "balanced": 0.0, "fast": 0.13}.get(
                (self.config.action_speed or "balanced").lower(), 0.0
            )
            self.driver.smooth_move_to(
                x,
                y,
                duration_s=speed_dur,
                on_step=_on_step,
            )
        else:
            self.driver.move_to(x, y)

    def _show_cursor_ripple(self, x: int, y: int, label: str, color: str) -> None:
        if not self.config.overlay_enabled:
            return
        now = time.monotonic()
        if self.config.show_ai_cursor:
            self.on_overlay(OverlayItem(kind="cursor", x=x, y=y, label=label, color=color, ttl_seconds=2.0, created_at=now))
        self.on_overlay(OverlayItem(kind="ripple", x=x, y=y, color=color, ttl_seconds=0.85, created_at=now))

    def shutdown(self) -> None:
        self.stop_task()
        self.live_voice.stop()
        self.stop_global_hotkeys()
