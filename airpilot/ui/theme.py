"""Modern dark-glass theme constants and Qt stylesheet for AirPilot."""

from __future__ import annotations

COLORS = {
    "bg": "#0B1120",
    "surface": "#111827",
    "surface_alt": "#1E293B",
    "border": "#334155",
    "text": "#F8FAFC",
    "text_muted": "#94A3B8",
    "cyan": "#38BDF8",
    "violet": "#818CF8",
    "emerald": "#34D399",
    "amber": "#FBBF24",
    "rose": "#F87171",
}

APP_STYLESHEET = """
QDialog, QWidget#panel {
    background-color: #0B1120;
    color: #F8FAFC;
    font-family: "Segoe UI", "SF Pro Text", "Helvetica Neue", Arial, sans-serif;
    font-size: 13px;
}
QLabel {
    color: #F8FAFC;
}
QTabWidget::pane {
    border: 1px solid #1E293B;
    border-radius: 10px;
    background-color: #0F172A;
    padding: 8px;
}
QTabBar::tab {
    background-color: #111827;
    color: #94A3B8;
    padding: 8px 14px;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    margin-right: 4px;
}
QTabBar::tab:selected {
    background-color: #1E293B;
    color: #38BDF8;
    font-weight: 600;
}
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background-color: #111827;
    border: 1px solid #334155;
    border-radius: 8px;
    color: #F8FAFC;
    padding: 6px 10px;
    selection-background-color: #0284C7;
}
QLineEdit:focus, QTextEdit:focus, QComboBox:focus {
    border: 1px solid #38BDF8;
}
QPushButton {
    background-color: #1E293B;
    color: #F8FAFC;
    border: 1px solid #334155;
    border-radius: 8px;
    padding: 6px 12px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #27354A;
    border-color: #38BDF8;
}
QPushButton#primary {
    background-color: #0284C7;
    border-color: #38BDF8;
    color: #FFFFFF;
    font-weight: 600;
}
QPushButton#primary:hover {
    background-color: #0369A1;
}
QPushButton#danger {
    background-color: #7F1D1D;
    border-color: #F87171;
    color: #FEE2E2;
}
QPushButton#danger:hover {
    background-color: #991B1B;
}
QGroupBox {
    border: 1px solid #1E293B;
    border-radius: 10px;
    margin-top: 10px;
    padding: 12px;
    font-weight: 600;
    color: #CBD5E1;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
}
QListWidget, QTableWidget {
    background-color: #0B1120;
    border: 1px solid #1E293B;
    border-radius: 8px;
    color: #E2E8F0;
}
QCheckBox {
    spacing: 8px;
    color: #E2E8F0;
}
QLabel#muted {
    color: #94A3B8;
    font-size: 12px;
}
"""
