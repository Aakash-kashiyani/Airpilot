"""Tabbed Control Center for providers/keys, voice, safety, capture, workflows, audit log, and permissions."""

from __future__ import annotations

import copy
import time
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from airpilot.audio.audio_io import list_audio_devices
from airpilot.core.config import AirPilotConfig, SecretStore
from airpilot.core.models import CaptureScope, ControlMode
from airpilot.core.orchestrator import Orchestrator
from airpilot.core.workflows import SavedWorkflow
from airpilot.ui.theme import APP_STYLESHEET


class SettingsDialog(QDialog):
    """Comprehensive settings & management center."""

    config_saved = Signal(object)  # AirPilotConfig
    replay_requested = Signal(object)  # SavedWorkflow

    def __init__(self, orchestrator: Orchestrator, parent=None, initial_tab: int = 0) -> None:
        super().__init__(parent)
        self.orch = orchestrator
        self.cfg: AirPilotConfig = copy.deepcopy(orchestrator.config)
        self.secrets: SecretStore = orchestrator.secrets

        self.setWindowTitle("AirPilot Control Center")
        self.setStyleSheet(APP_STYLESHEET)
        self.resize(820, 620)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)

        self._tabs = QTabWidget()
        self._tabs.addTab(self._build_providers_tab(), "Providers & Keys")
        self._tabs.addTab(self._build_voice_tab(), "Voice & Audio")
        self._tabs.addTab(self._build_safety_tab(), "Safety & Privacy")
        self._tabs.addTab(self._build_capture_tab(), "Capture & Hotkeys")
        self._tabs.addTab(self._build_workflows_tab(), "Workflows & Audit")
        self._tabs.addTab(self._build_system_tab(), "System & Tools")
        self._tabs.setCurrentIndex(initial_tab)
        root.addWidget(self._tabs, 1)

        footer = QHBoxLayout()
        keyring_note = QLabel(
            "API keys are stored securely in your OS keyring."
            if self.secrets.keyring_available
            else "OS keyring unavailable — keys are kept in env/session memory."
        )
        keyring_note.setObjectName("muted")
        footer.addWidget(keyring_note)
        footer.addStretch(1)

        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self.reject)
        btn_save = QPushButton("Save & Apply")
        btn_save.setObjectName("primary")
        btn_save.clicked.connect(self._save)
        footer.addWidget(btn_cancel)
        footer.addWidget(btn_save)
        root.addLayout(footer)

    def _wrap_scroll(self, widget: QWidget) -> QScrollArea:
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QScrollArea.Shape.NoFrame)
        area.setWidget(widget)
        return area

    # ── Tab 1: Providers & Keys ─────────────────────────────────────────────
    def _build_providers_tab(self) -> QWidget:
        inner = QWidget()
        layout = QVBoxLayout(inner)

        router_box = QGroupBox("Smart Multi-Provider Router")
        rform = QFormLayout(router_box)
        self._active_provider = QComboBox()
        self._active_provider.addItems(["auto", "gemini", "openai", "anthropic", "groq", "compat", "ollama", "demo"])
        self._active_provider.setCurrentText(self.cfg.active_provider)
        rform.addRow("Active provider:", self._active_provider)

        self._fallback_order = QLineEdit(", ".join(self.cfg.fallback_order))
        rform.addRow("Auto/failover order:", self._fallback_order)

        self._smart_escalation = QCheckBox("Auto-escalate from fast model to flagship model after repeated failures")
        self._smart_escalation.setChecked(self.cfg.smart_escalation)
        rform.addRow("", self._smart_escalation)
        layout.addWidget(router_box)

        self._key_edits: dict[str, QLineEdit] = {}
        self._model_edits: dict[str, QLineEdit] = {}
        self._fast_edits: dict[str, QLineEdit] = {}
        self._live_edits: dict[str, QLineEdit] = {}
        self._url_edits: dict[str, QLineEdit] = {}
        self._enabled_checks: dict[str, QCheckBox] = {}
        self._test_labels: dict[str, QLabel] = {}

        titles = {
            "gemini": "Google Gemini (Live Duplex + Computer Use)",
            "openai": "OpenAI (Responses API + Realtime Voice)",
            "anthropic": "Anthropic Claude (Computer Use)",
            "groq": "Groq LPU (Ultra-Fast Cloud Vision & Whisper Turbo)",
            "compat": "OpenRouter / DeepSeek / Custom (Cloud OpenAI-Compatible)",
            "ollama": "Local Ollama (Zero-Key GPU Vision)",
        }

        for name in ("gemini", "openai", "anthropic", "groq", "compat", "ollama"):
            pc = self.cfg.providers[name]
            box = QGroupBox(titles[name])
            form = QFormLayout(box)

            chk = QCheckBox("Enabled")
            chk.setChecked(pc.enabled)
            self._enabled_checks[name] = chk
            form.addRow("", chk)

            key_edit = QLineEdit()
            key_edit.setEchoMode(QLineEdit.EchoMode.Password)
            existing = self.secrets.get(name)
            if existing:
                key_edit.setPlaceholderText("Saved (enter new key to replace, or leave blank to keep)")
            else:
                key_edit.setPlaceholderText("Paste API key (optional for local Ollama/LM Studio)")
            self._key_edits[name] = key_edit
            form.addRow("API Key:", key_edit)

            if name in {"groq", "compat", "openai", "ollama"}:
                url_edit = QLineEdit(pc.base_url)
                if name == "groq":
                    ph = "https://api.groq.com/openai/v1"
                elif name == "compat":
                    ph = "https://openrouter.ai/api/v1  or  https://api.deepseek.com/v1"
                elif name == "ollama":
                    ph = "http://localhost:11434/v1"
                else:
                    ph = "Optional custom base URL"
                url_edit.setPlaceholderText(ph)
                self._url_edits[name] = url_edit
                form.addRow("Base URL:", url_edit)

            model_edit = QLineEdit(pc.model)
            self._model_edits[name] = model_edit
            form.addRow("Flagship model:", model_edit)

            fast_edit = QLineEdit(pc.fast_model)
            self._fast_edits[name] = fast_edit
            form.addRow("Fast model:", fast_edit)

            if name in {"gemini", "openai"}:
                live_edit = QLineEdit(pc.live_model)
                self._live_edits[name] = live_edit
                form.addRow("Live voice model:", live_edit)

            test_row = QHBoxLayout()
            btn_test = QPushButton("Test Connection")
            lbl = QLabel("")
            lbl.setObjectName("muted")
            lbl.setWordWrap(True)
            btn_test.clicked.connect(lambda _=False, n=name: self._test_provider(n))
            test_row.addWidget(btn_test)
            if name == "ollama":
                btn_ollama = QPushButton("Auto-Detect Ollama")
                btn_ollama.clicked.connect(self._auto_detect_ollama)
                test_row.addWidget(btn_ollama)
            test_row.addWidget(lbl, 1)
            self._test_labels[name] = lbl
            form.addRow("", test_row)

            layout.addWidget(box)

        layout.addStretch(1)
        return self._wrap_scroll(inner)

    def _auto_detect_ollama(self) -> None:
        from airpilot.providers.ollama_helper import pick_best_ollama_models

        raw_url = self._url_edits["ollama"].text().strip() or "http://localhost:11434"
        origin = raw_url.rstrip("/").removesuffix("/v1")
        primary, fast, has_vision = pick_best_ollama_models(origin)
        lbl = self._test_labels["ollama"]
        if not primary:
            lbl.setStyleSheet("color: #F87171; font-size: 12px;")
            lbl.setText(f"No Ollama models found at {origin}")
            return
        self._enabled_checks["ollama"].setChecked(True)
        self._url_edits["ollama"].setText(f"{origin}/v1")
        self._model_edits["ollama"].setText(primary)
        self._fast_edits["ollama"].setText(fast or primary)
        self._active_provider.setCurrentText("ollama")
        mode_tag = "vision+UI" if has_vision else "UI-tree only"
        lbl.setStyleSheet("color: #34D399; font-size: 12px;")
        lbl.setText(f"Detected Ollama: {primary} ({mode_tag})")

    def _test_provider(self, name: str) -> None:
        self._apply_provider_fields_to_cfg()
        self.orch.router.config = self.cfg
        self.orch.router.rebuild()
        provider = self.orch.router.providers.get(name)
        if not provider:
            return
        self._test_labels[name].setText("Testing...")
        self._test_labels[name].repaint()
        ok, msg = provider.test_connection()
        color = "#34D399" if ok else "#F87171"
        self._test_labels[name].setStyleSheet(f"color: {color}; font-size: 12px;")
        self._test_labels[name].setText(msg)

    # ── Tab 2: Voice & Audio ────────────────────────────────────────────────
    def _build_voice_tab(self) -> QWidget:
        inner = QWidget()
        form = QFormLayout(inner)

        self._voice_provider = QComboBox()
        self._voice_provider.addItems(["auto", "local", "gemini", "openai", "off"])
        self._voice_provider.setCurrentText(self.cfg.voice.live_provider)
        form.addRow("Live voice backend:", self._voice_provider)

        self._auto_start_voice = QCheckBox("Start hands-free voice automatically on launch (no typing needed)")
        self._auto_start_voice.setChecked(self.cfg.voice.auto_start_voice)
        form.addRow("", self._auto_start_voice)

        self._groq_stt_enabled = QCheckBox("Use Groq Whisper for fast flagship cloud STT when Groq key is set")
        self._groq_stt_enabled.setChecked(self.cfg.voice.groq_stt_enabled)
        form.addRow("", self._groq_stt_enabled)

        self._groq_stt_model = QComboBox()
        self._groq_stt_model.addItems(["whisper-large-v3", "whisper-large-v3-turbo"])
        self._groq_stt_model.setCurrentText(self.cfg.voice.groq_stt_model or "whisper-large-v3")
        form.addRow("Groq speech model:", self._groq_stt_model)

        self._local_stt = QComboBox()
        self._local_stt.addItems(["small", "base", "tiny", "base.en", "tiny.en"])
        self._local_stt.setCurrentText(self.cfg.voice.local_stt_model)
        form.addRow("Local speech model (99 langs):", self._local_stt)

        self._local_lang = QComboBox()
        self._local_lang.addItems(["auto", "en", "hi", "ur", "es", "fr", "de", "ar", "zh", "ja", "ko", "pt", "ru", "tr"])
        self._local_lang.setCurrentText(self.cfg.voice.local_language)
        form.addRow("Voice language (auto = all):", self._local_lang)

        self._voice_speak = QCheckBox("Speak AI replies aloud")
        self._voice_speak.setChecked(self.cfg.voice.speak_replies)
        form.addRow("", self._voice_speak)

        self._voice_barge = QCheckBox("Enable instant barge-in (interrupt AI by speaking)")
        self._voice_barge.setChecked(self.cfg.voice.barge_in_enabled)
        form.addRow("", self._voice_barge)

        self._vad_thresh = QDoubleSpinBox()
        self._vad_thresh.setRange(0.001, 0.2)
        self._vad_thresh.setSingleStep(0.001)
        self._vad_thresh.setDecimals(3)
        self._vad_thresh.setValue(self.cfg.voice.vad_threshold)
        form.addRow("Mic VAD base threshold:", self._vad_thresh)

        self._gemini_voice = QLineEdit(self.cfg.voice.gemini_voice)
        form.addRow("Gemini voice name:", self._gemini_voice)

        self._openai_voice = QLineEdit(self.cfg.voice.openai_voice)
        form.addRow("OpenAI voice name:", self._openai_voice)

        inputs, outputs = list_audio_devices()
        self._in_dev = QComboBox()
        self._in_dev.addItem("Auto Best Mic (Recommended WASAPI)", None)
        for idx, dname in inputs:
            self._in_dev.addItem(f"[{idx}] {dname}", idx)
            if idx == self.cfg.voice.input_device:
                self._in_dev.setCurrentIndex(self._in_dev.count() - 1)
        form.addRow("Microphone:", self._in_dev)

        self._out_dev = QComboBox()
        self._out_dev.addItem("System Default", None)
        for idx, dname in outputs:
            self._out_dev.addItem(f"[{idx}] {dname}", idx)
            if idx == self.cfg.voice.output_device:
                self._out_dev.setCurrentIndex(self._out_dev.count() - 1)
        form.addRow("Speakers:", self._out_dev)

        return self._wrap_scroll(inner)

    # ── Tab 3: Safety & Privacy ─────────────────────────────────────────────
    def _build_safety_tab(self) -> QWidget:
        inner = QWidget()
        form = QFormLayout(inner)

        self._safety_mode = QComboBox()
        self._safety_mode.addItems([m.value for m in ControlMode])
        self._safety_mode.setCurrentText(self.cfg.safety.mode)
        form.addRow("Default control mode:", self._safety_mode)

        self._hijack_enabled = QCheckBox("Pause immediately if I move my physical mouse")
        self._hijack_enabled.setChecked(self.cfg.safety.mouse_hijack_enabled)
        form.addRow("", self._hijack_enabled)

        self._hijack_px = QSpinBox()
        self._hijack_px.setRange(15, 250)
        self._hijack_px.setValue(self.cfg.safety.mouse_hijack_pixels)
        form.addRow("Hijack sensitivity (px):", self._hijack_px)

        self._max_steps = QSpinBox()
        self._max_steps.setRange(1, 200)
        self._max_steps.setValue(self.cfg.safety.max_steps_per_task)
        form.addRow("Max steps per task:", self._max_steps)

        self._confirm_shell = QCheckBox("Always confirm shell commands")
        self._confirm_shell.setChecked(self.cfg.safety.confirm_shell)
        form.addRow("", self._confirm_shell)

        self._confirm_high = QCheckBox("Always confirm high/critical risk actions")
        self._confirm_high.setChecked(self.cfg.safety.confirm_high_risk)
        form.addRow("", self._confirm_high)

        self._confirm_medium = QCheckBox("Confirm medium-risk actions in Supervised mode")
        self._confirm_medium.setChecked(self.cfg.safety.confirm_medium_risk)
        form.addRow("", self._confirm_medium)

        self._blocked_apps = QPlainTextEdit("\n".join(self.cfg.safety.blocked_apps))
        self._blocked_apps.setMaximumHeight(110)
        form.addRow("Blocked apps (one/line):", self._blocked_apps)

        self._allowed_apps = QPlainTextEdit("\n".join(self.cfg.safety.allowed_apps))
        self._allowed_apps.setMaximumHeight(90)
        self._allowed_apps.setPlaceholderText("Leave empty to allow all non-blocked apps")
        form.addRow("Allowed apps only (optional):", self._allowed_apps)

        self._audit_enabled = QCheckBox("Save local JSONL audit log (~/.airpilot/audit)")
        self._audit_enabled.setChecked(self.cfg.safety.save_audit_log)
        form.addRow("", self._audit_enabled)

        return self._wrap_scroll(inner)

    # ── Tab 4: Capture & Hotkeys ────────────────────────────────────────────
    def _build_capture_tab(self) -> QWidget:
        inner = QWidget()
        form = QFormLayout(inner)

        self._cap_scope = QComboBox()
        self._cap_scope.addItems([s.value for s in CaptureScope])
        self._cap_scope.setCurrentText(self.cfg.capture.scope)
        form.addRow("Capture scope:", self._cap_scope)

        self._cap_monitor = QSpinBox()
        monitors = max(1, len(self.orch.driver.list_monitors()))
        self._cap_monitor.setRange(1, monitors)
        self._cap_monitor.setValue(min(self.cfg.capture.monitor_index, monitors))
        form.addRow("Monitor index:", self._cap_monitor)

        self._cap_width = QSpinBox()
        self._cap_width.setRange(640, 2560)
        self._cap_width.setSingleStep(160)
        self._cap_width.setValue(self.cfg.capture.max_width)
        form.addRow("Max capture width (px):", self._cap_width)

        self._cap_quality = QSpinBox()
        self._cap_quality.setRange(35, 95)
        self._cap_quality.setValue(self.cfg.capture.jpeg_quality)
        form.addRow("JPEG quality:", self._cap_quality)

        self._cap_fps = QDoubleSpinBox()
        self._cap_fps.setRange(0.2, 4.0)
        self._cap_fps.setSingleStep(0.2)
        self._cap_fps.setValue(self.cfg.capture.live_fps)
        form.addRow("Live stream FPS:", self._cap_fps)

        self._exclude_overlay = QCheckBox("Hide AirPilot overlay & bar from AI screenshots (recommended)")
        self._exclude_overlay.setChecked(self.cfg.capture.exclude_overlay_from_capture)
        form.addRow("", self._exclude_overlay)

        self._include_ui_tree = QCheckBox("Send Accessibility/UI element tree for faster exact clicking")
        self._include_ui_tree.setChecked(self.cfg.capture.include_ui_tree)
        form.addRow("", self._include_ui_tree)

        self._overlay_enabled = QCheckBox("Enable on-screen visual overlay")
        self._overlay_enabled.setChecked(self.cfg.overlay_enabled)
        form.addRow("", self._overlay_enabled)

        self._border_glow = QCheckBox("Show glowing border while AirPilot is active")
        self._border_glow.setChecked(self.cfg.show_border_glow)
        form.addRow("", self._border_glow)

        self._action_speed = QComboBox()
        self._action_speed.addItems(["balanced", "deliberate", "fast"])
        self._action_speed.setCurrentText(self.cfg.action_speed or "balanced")
        form.addRow("Action speed (Skydive):", self._action_speed)

        self._hk_toggle = QLineEdit(self.cfg.hotkeys.toggle_bar)
        self._hk_stop = QLineEdit(self.cfg.hotkeys.emergency_stop)
        self._hk_pause = QLineEdit(self.cfg.hotkeys.pause_resume)
        self._hk_region = QLineEdit(self.cfg.hotkeys.pick_region)
        form.addRow("Toggle bar hotkey:", self._hk_toggle)
        form.addRow("Emergency stop hotkey:", self._hk_stop)
        form.addRow("Pause/Resume hotkey:", self._hk_pause)
        form.addRow("Region picker hotkey:", self._hk_region)

        return self._wrap_scroll(inner)

    # ── Tab 5: Workflows & Audit ────────────────────────────────────────────
    def _build_workflows_tab(self) -> QWidget:
        inner = QWidget()
        layout = QVBoxLayout(inner)

        wf_box = QGroupBox("Saved Replayable Workflows")
        wf_layout = QVBoxLayout(wf_box)
        self._wf_list = QListWidget()
        self._refresh_workflows()
        wf_layout.addWidget(self._wf_list)

        wf_btns = QHBoxLayout()
        btn_replay = QPushButton("Replay Selected")
        btn_replay.setObjectName("primary")
        btn_replay.clicked.connect(self._replay_selected)
        btn_del = QPushButton("Delete")
        btn_del.clicked.connect(self._delete_selected)
        btn_ref = QPushButton("Refresh")
        btn_ref.clicked.connect(self._refresh_workflows)
        wf_btns.addWidget(btn_replay)
        wf_btns.addWidget(btn_del)
        wf_btns.addStretch(1)
        wf_btns.addWidget(btn_ref)
        wf_layout.addLayout(wf_btns)
        layout.addWidget(wf_box)

        audit_box = QGroupBox("Recent Audit Log")
        a_layout = QVBoxLayout(audit_box)
        self._audit_view = QPlainTextEdit()
        self._audit_view.setReadOnly(True)
        self._refresh_audit()
        a_layout.addWidget(self._audit_view)
        layout.addWidget(audit_box)

        return inner

    def _refresh_workflows(self) -> None:
        self._wf_list.clear()
        for wf in self.orch.workflows.list_all():
            stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(wf.created_at))
            item = QListWidgetItem(f"{wf.name}  ({len(wf.steps)} steps • {stamp} • {wf.provider or 'local'})")
            item.setData(Qt.ItemDataRole.UserRole, wf)
            self._wf_list.addItem(item)

    def _refresh_audit(self) -> None:
        entries = self.orch.audit.recent(40)
        lines = []
        for e in entries:
            ts = time.strftime("%H:%M:%S", time.localtime(e.get("timestamp", 0)))
            act = (e.get("action") or {}).get("action", "?")
            lines.append(f"[{ts}] {e.get('status','?'):7s} {act:14s} app={e.get('active_app','')} note={e.get('note','')}")
        self._audit_view.setPlainText("\n".join(lines) or "No audit entries recorded yet.")

    def _replay_selected(self) -> None:
        item = self._wf_list.currentItem()
        if not item:
            return
        wf: SavedWorkflow = item.data(Qt.ItemDataRole.UserRole)
        self.replay_requested.emit(wf)
        self.accept()

    def _delete_selected(self) -> None:
        item = self._wf_list.currentItem()
        if not item:
            return
        wf: SavedWorkflow = item.data(Qt.ItemDataRole.UserRole)
        if QMessageBox.question(self, "Delete workflow", f"Delete '{wf.name}'?") == QMessageBox.StandardButton.Yes:
            self.orch.workflows.delete(wf.id)
            self._refresh_workflows()

    # ── Tab 6: System & Tools ───────────────────────────────────────────────
    def _build_system_tab(self) -> QWidget:
        inner = QWidget()
        layout = QVBoxLayout(inner)

        perms: dict[str, Any] = self.orch.driver.check_permissions()
        perm_box = QGroupBox("OS Permissions & Diagnostics")
        pform = QFormLayout(perm_box)
        pform.addRow("Platform:", QLabel(str(perms.get("platform"))))
        pform.addRow("Screen capture:", QLabel("OK" if perms.get("screen_capture") else "Permission Needed"))
        pform.addRow("Accessibility / Input:", QLabel("OK" if perms.get("accessibility_input") else "Permission Needed"))
        note = QLabel(str(perms.get("notes", "")))
        note.setWordWrap(True)
        note.setObjectName("muted")
        pform.addRow("Notes:", note)
        layout.addWidget(perm_box)

        tools_box = QGroupBox("Registered Direct Tools (MCP / JSON Extensible)")
        t_layout = QVBoxLayout(tools_box)
        desc = QPlainTextEdit(
            f"Custom JSON tools file: {self.cfg.custom_tools_path}\n\n"
            + self.orch.tools.tool_descriptions()
        )
        desc.setReadOnly(True)
        t_layout.addWidget(desc)
        layout.addWidget(tools_box)
        layout.addStretch(1)
        return inner

    # ── Persist ─────────────────────────────────────────────────────────────
    def _apply_provider_fields_to_cfg(self) -> None:
        self.cfg.active_provider = self._active_provider.currentText()
        self.cfg.fallback_order = [p.strip() for p in self._fallback_order.text().split(",") if p.strip()] or [
            "gemini",
            "openai",
            "anthropic",
            "groq",
            "compat",
            "ollama",
        ]
        self.cfg.smart_escalation = self._smart_escalation.isChecked()
        for name in ("gemini", "openai", "anthropic", "groq", "compat", "ollama"):
            pc = self.cfg.providers[name]
            pc.enabled = self._enabled_checks[name].isChecked()
            pc.model = self._model_edits[name].text().strip()
            pc.fast_model = self._fast_edits[name].text().strip()
            if name in self._live_edits:
                pc.live_model = self._live_edits[name].text().strip()
            if name in self._url_edits:
                pc.base_url = self._url_edits[name].text().strip()
            new_key = self._key_edits[name].text().strip()
            if new_key:
                pc.api_key_in_keyring = self.secrets.set(name, new_key)

    def _save(self) -> None:
        self._apply_provider_fields_to_cfg()
        self.cfg.voice.live_provider = self._voice_provider.currentText()
        self.cfg.voice.auto_start_voice = self._auto_start_voice.isChecked()
        self.cfg.voice.groq_stt_enabled = self._groq_stt_enabled.isChecked()
        self.cfg.voice.groq_stt_model = self._groq_stt_model.currentText()
        self.cfg.voice.local_stt_model = self._local_stt.currentText()
        self.cfg.voice.local_language = self._local_lang.currentText()
        self.cfg.voice.speak_replies = self._voice_speak.isChecked()
        self.cfg.voice.barge_in_enabled = self._voice_barge.isChecked()
        self.cfg.voice.vad_threshold = float(self._vad_thresh.value())
        self.cfg.voice.gemini_voice = self._gemini_voice.text().strip() or "Puck"
        self.cfg.voice.openai_voice = self._openai_voice.text().strip() or "alloy"
        self.cfg.voice.input_device = self._in_dev.currentData()
        self.cfg.voice.output_device = self._out_dev.currentData()

        self.cfg.safety.mode = self._safety_mode.currentText()
        self.cfg.safety.mouse_hijack_enabled = self._hijack_enabled.isChecked()
        self.cfg.safety.mouse_hijack_pixels = int(self._hijack_px.value())
        self.cfg.safety.max_steps_per_task = int(self._max_steps.value())
        self.cfg.safety.confirm_shell = self._confirm_shell.isChecked()
        self.cfg.safety.confirm_high_risk = self._confirm_high.isChecked()
        self.cfg.safety.confirm_medium_risk = self._confirm_medium.isChecked()
        self.cfg.safety.blocked_apps = [x.strip() for x in self._blocked_apps.toPlainText().splitlines() if x.strip()]
        self.cfg.safety.allowed_apps = [x.strip() for x in self._allowed_apps.toPlainText().splitlines() if x.strip()]
        self.cfg.safety.save_audit_log = self._audit_enabled.isChecked()

        self.cfg.capture.scope = self._cap_scope.currentText()
        self.cfg.capture.monitor_index = int(self._cap_monitor.value())
        self.cfg.capture.max_width = int(self._cap_width.value())
        self.cfg.capture.jpeg_quality = int(self._cap_quality.value())
        self.cfg.capture.live_fps = float(self._cap_fps.value())
        self.cfg.capture.exclude_overlay_from_capture = self._exclude_overlay.isChecked()
        self.cfg.capture.include_ui_tree = self._include_ui_tree.isChecked()
        self.cfg.overlay_enabled = self._overlay_enabled.isChecked()
        self.cfg.show_border_glow = self._border_glow.isChecked()
        self.cfg.action_speed = self._action_speed.currentText()

        self.cfg.hotkeys.toggle_bar = self._hk_toggle.text().strip() or "<ctrl>+<space>"
        self.cfg.hotkeys.emergency_stop = self._hk_stop.text().strip() or "<esc>"
        self.cfg.hotkeys.pause_resume = self._hk_pause.text().strip() or "<ctrl>+<shift>+p"
        self.cfg.hotkeys.pick_region = self._hk_region.text().strip() or "<ctrl>+<shift>+r"

        self.config_saved.emit(self.cfg)
        self.accept()
