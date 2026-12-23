# -*- coding: utf-8 -*-
"""Hộp thoại cấu hình và bật/tắt chế độ Watch Folder (tự động in khi thả file)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class WatchFolderDialog(QDialog):
    """Cho phép chọn thư mục theo dõi, độ trễ ổn định file và bật/tắt chạy nền."""

    def __init__(
        self,
        folder_path: str,
        recursive: bool,
        debounce_seconds: float,
        is_running: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Cấu hình Watch Folder (Tự động in khi thả file)")
        self.setMinimumWidth(500)
        self.action_result: str = "cancel"  # "start", "stop", "cancel"
        self._build_ui(folder_path, recursive, debounce_seconds, is_running)

    def _build_ui(
        self,
        folder_path: str,
        recursive: bool,
        debounce_seconds: float,
        is_running: bool,
    ) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        desc = QLabel(
            "Khi bật Watch Folder, bạn chỉ cần thả file PDF / Excel / Word / Ảnh vào thư mục bên dưới.\n"
            "• App tự chờ file chép xong rồi đẩy in ngầm theo CẤU HÌNH IN CHUNG trên màn hình chính.\n"
            "• In thành công: tự chuyển file sang thư mục con <b>Da_In/</b> (không bao giờ in trùng).\n"
            "• Gặp lỗi: tự chuyển file sang <b>Loi/</b> kèm file <b>.error.txt</b> ghi rõ lý do.\n"
            "• Khi bấm nút [X] đóng cửa sổ trong lúc Watch Folder đang bật, app sẽ thu nhỏ xuống khay hệ thống."
        )
        desc.setWordWrap(True)
        desc.setStyleSheet(
            "background-color: #EFF6FF; border: 1px solid #BFDBFE; border-radius: 8px; padding: 10px; color: #1E3A8A;"
        )
        layout.addWidget(desc)

        form = QFormLayout()
        path_row = QHBoxLayout()
        self.path_edit = QLineEdit(folder_path)
        self.path_edit.setPlaceholderText("Chọn thư mục cần theo dõi…")
        browse_btn = QPushButton("Chọn thư mục…")
        browse_btn.clicked.connect(self._browse)
        open_btn = QPushButton("Mở")
        open_btn.clicked.connect(self._open_folder)
        path_row.addWidget(self.path_edit, stretch=1)
        path_row.addWidget(browse_btn)
        path_row.addWidget(open_btn)
        form.addRow("Thư mục theo dõi:", path_row)

        self.recursive_chk = QCheckBox("Quét cả các thư mục con (luôn bỏ qua Da_In/ và Loi/)")
        self.recursive_chk.setChecked(recursive)
        form.addRow("", self.recursive_chk)

        self.debounce_spin = QDoubleSpinBox()
        self.debounce_spin.setRange(0.5, 30.0)
        self.debounce_spin.setSingleStep(0.5)
        self.debounce_spin.setSuffix(" giây")
        self.debounce_spin.setValue(debounce_seconds)
        form.addRow("Chờ file ổn định:", self.debounce_spin)
        layout.addLayout(form)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        if is_running:
            stop_btn = QPushButton("⏹ Dừng theo dõi")
            stop_btn.setObjectName("dangerBtn")
            stop_btn.clicked.connect(self._on_stop)
            btn_row.addWidget(stop_btn)
        start_btn = QPushButton("▶ Bắt đầu theo dõi" if not is_running else "💾 Cập nhật & tiếp tục")
        start_btn.setObjectName("primaryBtn")
        start_btn.clicked.connect(self._on_start)
        cancel_btn = QPushButton("Đóng")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(start_btn)
        layout.addLayout(btn_row)

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục Watch Folder", self.path_edit.text())
        if folder:
            self.path_edit.setText(folder)

    def _open_folder(self) -> None:
        p = Path(self.path_edit.text().strip())
        if p.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def _on_start(self) -> None:
        raw = self.path_edit.text().strip()
        if not raw or not Path(raw).is_dir():
            QMessageBox.warning(self, "Chưa có thư mục hợp lệ", "Vui lòng chọn 1 thư mục đang tồn tại.")
            return
        self.action_result = "start"
        self.accept()

    def _on_stop(self) -> None:
        self.action_result = "stop"
        self.accept()

    def values(self) -> tuple[str, bool, float]:
        return (
            self.path_edit.text().strip(),
            self.recursive_chk.isChecked(),
            self.debounce_spin.value(),
        )
