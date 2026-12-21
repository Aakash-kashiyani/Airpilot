"""AirPilot desktop application entry point and thread-safe Qt signal bridge."""

from __future__ import annotations

import argparse
import sys

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

IPC_NAME = "airpilot-desktop-single-instance"

from airpilot.core.config import AirPilotConfig, SecretStore, ensure_app_dirs, load_config
from airpilot.core.models import AgentAction, AgentState, CaptureScope, ControlMode, OverlayItem, SafetyVerdict
from airpilot.core.orchestrator import Orchestrator
from airpilot.platform.factory import create_platform_driver
from airpilot.ui.command_bar import CommandBar
from airpilot.ui.confirm_dialog import ConfirmDialog
from airpilot.ui.cursor_orb import CursorOrb
from airpilot.ui.overlay import ScreenOverlay
from airpilot.ui.region_picker import RegionPicker
from airpilot.ui.settings_dialog import SettingsDialog
from airpilot.ui.tray import AirPilotTray, create_app_icon


class UIBridge(QObject):
    """Marshals background orchestrator callbacks safely onto the Qt GUI thread."""

    state_changed = Signal(object, str)
    caption_changed = Signal(str)
    overlay_added = Signal(object)
    overlay_cleared = Signal()
    confirm_requested = Signal(str, object, object)
    voice_level = Signal(float)
    voice_status = Signal(str)
    toggle_bar = Signal()
    pick_region = Signal()


class AirPilotApp:
    def __init__(self, app: QApplication, force_demo: bool = False) -> None:
        self.app = app
        self.app.setQuitOnLastWindowClosed(False)
        self.app.setWindowIcon(create_app_icon())
        ensure_app_dirs()

        self.cfg: AirPilotConfig = load_config()
        if force_demo:
            self.cfg.active_provider = "demo"
        self.secrets = SecretStore()
        self.driver = create_platform_driver()
        self.bridge = UIBridge()

        self.overlay = ScreenOverlay(self.driver, exclude_from_capture=self.cfg.capture.exclude_overlay_from_capture)
        self.orb = CursorOrb(self.driver, exclude_from_capture=self.cfg.capture.exclude_overlay_from_capture)
        self.bar = CommandBar(self.driver, exclude_from_capture=self.cfg.capture.exclude_overlay_from_capture)
        self.picker = RegionPicker()
        self.tray = AirPilotTray() if QSystemTrayIcon.isSystemTrayAvailable() else None

        self.orch = Orchestrator(
            config=self.cfg,
            secrets=self.secrets,
            driver=self.driver,
            on_state=lambda s, m: self.bridge.state_changed.emit(s, m),
            on_caption=lambda t: self.bridge.caption_changed.emit(t),
            on_overlay=lambda it: self.bridge.overlay_added.emit(it),
            on_clear_overlay=lambda: self.bridge.overlay_cleared.emit(),
            on_confirm_request=lambda cid, a, v: self.bridge.confirm_requested.emit(cid, a, v),
            on_voice_level=lambda lv: self.bridge.voice_level.emit(lv),
            on_voice_status=lambda st: self.bridge.voice_status.emit(st),
            on_toggle_bar=lambda: self.bridge.toggle_bar.emit(),
            on_pick_region=lambda: self.bridge.pick_region.emit(),
        )

        self._wire_signals()
        self._sync_labels()
        self.overlay.set_border_glow(self.cfg.show_border_glow)

    def _wire_signals(self) -> None:
        self.bridge.state_changed.connect(self._on_state)
        self.bridge.caption_changed.connect(self.bar.set_caption)
        self.bridge.caption_changed.connect(self.orb.show_caption)
        self.bridge.overlay_added.connect(self._on_overlay)
        self.bridge.overlay_cleared.connect(self.overlay.clear_items)
        self.bridge.confirm_requested.connect(self._on_confirm)
        self.bridge.voice_level.connect(self._on_voice_level)
        self.bridge.voice_status.connect(self._on_voice_status)
        self.bridge.toggle_bar.connect(self._toggle_bar)
        self.bridge.pick_region.connect(self.picker.begin)

        self.orb.voice_toggled.connect(self._toggle_voice)
        self.orb.stop_clicked.connect(self.orch.stop_task)
        self.orb.pause_clicked.connect(self.orch.toggle_pause)
        self.orb.expand_bar_requested.connect(self.bar.focus_input)
        self.orb.settings_requested.connect(lambda: self._open_settings(0))
        self.orb.quit_requested.connect(self.quit)

        self.bar.goal_submitted.connect(self._on_goal)
        self.bar.voice_toggled.connect(self._toggle_voice)
        self.bar.mode_cycled.connect(self._cycle_mode)
        self.bar.scope_cycled.connect(self._cycle_scope)
        self.bar.pause_clicked.connect(self.orch.toggle_pause)
        self.bar.stop_clicked.connect(self.orch.stop_task)
        self.bar.settings_clicked.connect(lambda: self._open_settings(0))
        self.bar.provider_clicked.connect(lambda: self._open_settings(0))
        self.picker.region_selected.connect(self._on_region_picked)

        if self.tray is not None:
            self.tray.toggle_bar_requested.connect(self._toggle_bar)
            self.tray.voice_requested.connect(self._toggle_voice)
            self.tray.settings_requested.connect(lambda: self._open_settings(0))
            self.tray.stop_requested.connect(self.orch.stop_task)
            self.tray.quit_requested.connect(self.quit)

        self.app.aboutToQuit.connect(self.orch.shutdown)

    def _sync_labels(self) -> None:
        self.bar.set_mode_label(ControlMode(self.cfg.safety.mode))
        self.bar.set_scope_label(CaptureScope(self.cfg.capture.scope))
        self.bar.set_provider_label(self.orch.router.active_label())

    def _on_state(self, state: AgentState, message: str) -> None:
        self.bar.update_state(state, message)
        self.orb.set_state(state, message)
        self.overlay.set_agent_state(state)

    def _on_voice_level(self, level: float) -> None:
        self.bar.set_voice_level(level)
        self.orb.set_voice_level(level)

    def _on_voice_status(self, st: str) -> None:
        active = self.orch.live_voice.is_running
        self.bar.set_voice_active(active, st)
        self.orb.set_voice_active(active)
        if st:
            self.orb.setToolTip(f"AirPilot • {st}\nClick: voice • Double-click: bar • Right-click: menu")

    def _on_overlay(self, item: OverlayItem) -> None:
        if self.cfg.overlay_enabled:
            self.overlay.add_item(item)

    def _on_confirm(self, confirm_id: str, action: AgentAction, verdict: SafetyVerdict) -> None:
        dlg = ConfirmDialog(confirm_id, action, verdict, parent=self.bar)
        dlg.decision_made.connect(self.orch.resolve_confirm)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _on_goal(self, text: str) -> None:
        if self.orch.live_voice.is_running and text.lower().startswith("/say "):
            self.orch.live_voice.send_text(text[5:])
            return
        self.orch.start_task(text)

    def _toggle_voice(self) -> None:
        active, msg = self.orch.toggle_voice()
        self.bar.set_voice_active(active, msg)
        self.orb.set_voice_active(active)

    def _cycle_mode(self) -> None:
        order = [ControlMode.SUPERVISED, ControlMode.AUTONOMOUS, ControlMode.GUIDE]
        cur = ControlMode(self.cfg.safety.mode)
        nxt = order[(order.index(cur) + 1) % len(order)]
        self.orch.set_mode(nxt)
        self.bar.set_mode_label(nxt)

    def _cycle_scope(self) -> None:
        cur = CaptureScope(self.cfg.capture.scope)
        if cur == CaptureScope.MONITOR:
            self.cfg.capture.scope = CaptureScope.ACTIVE_WINDOW.value
            self.orch.apply_config(self.cfg)
            self.bar.set_scope_label(CaptureScope.ACTIVE_WINDOW)
            self.bar.set_caption("Scope: Active window")
        elif cur == CaptureScope.ACTIVE_WINDOW:
            self.picker.begin()
        else:
            self.orch.set_region(None)
            self.bar.set_scope_label(CaptureScope.MONITOR)

    def _on_region_picked(self, rect) -> None:
        if rect is None:
            self.orch.set_region(None)
            self.bar.set_scope_label(CaptureScope.MONITOR)
        else:
            self.orch.set_region(rect)
            self.bar.set_scope_label(CaptureScope.REGION)

    def _toggle_bar(self) -> None:
        if self.bar.isVisible():
            self.bar.hide()
        else:
            self.bar.focus_input()

    def _open_settings(self, tab: int = 0) -> None:
        dlg = SettingsDialog(self.orch, parent=self.bar, initial_tab=tab)
        dlg.config_saved.connect(self._on_config_saved)
        dlg.replay_requested.connect(self.orch.replay_workflow)
        dlg.exec()

    def _on_config_saved(self, new_cfg: AirPilotConfig) -> None:
        self.cfg = new_cfg
        self.orch.apply_config(new_cfg)
        self.overlay.set_capture_exclusion(new_cfg.capture.exclude_overlay_from_capture)
        self.bar.set_capture_exclusion(new_cfg.capture.exclude_overlay_from_capture)
        self.orb.set_capture_exclusion(new_cfg.capture.exclude_overlay_from_capture)
        self.overlay.set_border_glow(new_cfg.show_border_glow)
        self._sync_labels()
        self.bar.set_caption("Settings saved.")

    def start(self) -> int:
        self._ipc_server = QLocalServer()
        QLocalServer.removeServer(IPC_NAME)
        if self._ipc_server.listen(IPC_NAME):
            self._ipc_server.newConnection.connect(self._on_ipc_activate)
        if self.tray is not None:
            self.tray.show()
        if self.cfg.minimal_cursor_mode:
            # Just the tiny glowing cursor orb — zero bulky UI/UX bar unless Ctrl+Space is pressed!
            self.bar.hide()
            self.orb.show()
        else:
            self.bar.focus_input()
        self.orch.start_global_hotkeys()
        if self.cfg.voice.auto_start_voice:
            active, msg = self.orch.toggle_voice()
            self.bar.set_voice_active(active, msg)
            self.orb.set_voice_active(active)
        elif self.orch.router.active_label().startswith("demo:"):
            self.bar.set_caption("Demo Mode ready • Type or click Voice, or open Settings to connect Ollama / API keys.")
        for pname in ("ollama", "compat"):
            prov = self.orch.router.providers.get(pname)
            if hasattr(prov, "warm_up_async"):
                prov.warm_up_async()
        return self.app.exec()

    def _on_ipc_activate(self) -> None:
        conn = self._ipc_server.nextPendingConnection()
        if conn is not None:
            conn.close()
        self.bar.focus_input()

    def quit(self) -> None:
        if hasattr(self, "_ipc_server"):
            self._ipc_server.close()
            QLocalServer.removeServer(IPC_NAME)
        self.orch.shutdown()
        self.app.quit()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AirPilot — Cross-platform AI desktop copilot")
    parser.add_argument("--demo", action="store_true", help="Force interactive visual Demo Mode")
    parser.add_argument("--voice", action="store_true", help="Auto-start hands-free voice listening immediately")
    parser.add_argument("--check", action="store_true", help="Verify initialization and exit cleanly")
    args = parser.parse_args(argv)

    app = QApplication(sys.argv)
    if not args.check:
        probe = QLocalSocket()
        probe.connectToServer(IPC_NAME)
        if probe.waitForConnected(250):
            probe.disconnectFromServer()
            return 0
    controller = AirPilotApp(app, force_demo=args.demo)
    if args.voice:
        controller.cfg.voice.auto_start_voice = True
    if args.check:
        perms = controller.driver.check_permissions()
        print(f"AirPilot check OK | platform={perms.get('platform')} | active={controller.orch.router.active_label()}")
        controller.orch.shutdown()
        return 0
    return controller.start()


if __name__ == "__main__":
    raise SystemExit(main())
