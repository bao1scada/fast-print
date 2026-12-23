# -*- coding: utf-8 -*-
"""Giao diện sáng hiện đại chuẩn Windows 11 (Fluent-inspired) và sinh icon ứng dụng động."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap

STATUS_LABELS: dict[str, str] = {
    "pending": "Chờ",
    "converting": "Đang chuyển…",
    "ready": "Sẵn sàng",
    "printing": "Đang in…",
    "done": "Hoàn tất",
    "error": "Lỗi",
}

STATUS_COLORS: dict[str, str] = {
    "pending": "#64748B",
    "converting": "#D97706",
    "ready": "#16A34A",
    "printing": "#2563EB",
    "done": "#0F766E",
    "error": "#DC2626",
}

TYPE_LABELS: dict[str, str] = {
    "pdf": "PDF",
    "excel": "Excel",
    "word": "Word",
    "image": "Ảnh",
}

APP_QSS = """
QMainWindow, QDialog {
    background-color: #F4F6FA;
    color: #0F172A;
    font-family: "Segoe UI", "Inter", "Noto Sans", sans-serif;
    font-size: 9.5pt;
}
QWidget {
    font-family: "Segoe UI", "Inter", "Noto Sans", sans-serif;
    font-size: 9.5pt;
    color: #0F172A;
}
QFrame#card, QGroupBox {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 10px;
}
QGroupBox {
    margin-top: 10px;
    padding: 12px 10px 10px 10px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 0 5px;
    color: #1E293B;
}
QPushButton {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 7px;
    padding: 6px 12px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #F1F5F9;
    border-color: #94A3B8;
}
QPushButton:pressed {
    background-color: #E2E8F0;
}
QPushButton:disabled {
    color: #94A3B8;
    background-color: #F8FAFC;
    border-color: #E2E8F0;
}
QPushButton#primaryBtn {
    background-color: #2563EB;
    color: #FFFFFF;
    border: none;
    border-radius: 8px;
    padding: 9px 22px;
    font-size: 10.5pt;
    font-weight: 700;
}
QPushButton#primaryBtn:hover {
    background-color: #1D4ED8;
}
QPushButton#primaryBtn:disabled {
    background-color: #93C5FD;
    color: #FFFFFF;
}
QPushButton#watchActiveBtn {
    background-color: #059669;
    color: #FFFFFF;
    border: none;
    font-weight: 600;
}
QPushButton#watchActiveBtn:hover {
    background-color: #047857;
}
QPushButton#dangerBtn {
    color: #DC2626;
    border-color: #FECACA;
    background-color: #FEF2F2;
}
QPushButton#dangerBtn:hover {
    background-color: #FEE2E2;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    padding: 4px 8px;
    min-height: 24px;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border-color: #2563EB;
}
QTableWidget {
    background-color: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 8px;
    gridline-color: #F1F5F9;
    selection-background-color: #DBEAFE;
    selection-color: #0F172A;
    alternate-background-color: #F8FAFC;
}
QHeaderView::section {
    background-color: #F1F5F9;
    color: #334155;
    font-weight: 600;
    border: none;
    border-bottom: 1px solid #CBD5E1;
    padding: 6px 8px;
}
QPlainTextEdit#logView {
    background-color: #0F172A;
    color: #E2E8F0;
    border: 1px solid #334155;
    border-radius: 8px;
    font-family: "Consolas", "Cascadia Mono", "DejaVu Sans Mono", monospace;
    font-size: 8.5pt;
    padding: 6px;
}
QProgressBar {
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    background-color: #E2E8F0;
    text-align: center;
    min-height: 20px;
    font-weight: 600;
    color: #0F172A;
}
QProgressBar::chunk {
    background-color: #2563EB;
    border-radius: 5px;
}
QScrollArea#previewScroll {
    background-color: #E2E8F0;
    border: 1px solid #CBD5E1;
    border-radius: 8px;
}
QLabel#sectionTitle {
    font-size: 10.5pt;
    font-weight: 700;
    color: #0F172A;
}
QLabel#mutedLabel {
    color: #64748B;
    font-size: 8.8pt;
}
"""


def build_app_icon() -> QIcon:
    """Vẽ icon máy in sắc nét bằng QPainter (dùng cho cửa sổ & System Tray không phụ thuộc file ngoài)."""
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    # Rounded blue badge
    p.setBrush(QColor("#2563EB"))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(4, 4, 56, 56, 14, 14)

    # Paper top
    p.setBrush(QColor("#FFFFFF"))
    p.drawRoundedRect(20, 12, 24, 16, 2, 2)

    # Printer body
    p.setBrush(QColor("#F8FAFC"))
    p.drawRoundedRect(12, 24, 40, 20, 5, 5)

    # Output paper bottom
    p.setBrush(QColor("#FFFFFF"))
    p.drawRoundedRect(20, 38, 24, 16, 2, 2)
    p.setPen(QPen(QColor("#2563EB"), 2))
    p.drawLine(24, 44, 40, 44)
    p.drawLine(24, 49, 36, 49)

    # Ready green dot
    p.setBrush(QColor("#22C55E"))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(42, 29, 5, 5)

    p.end()
    return QIcon(pix)
