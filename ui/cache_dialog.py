from __future__ import annotations

from pathlib import Path
from typing import List

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from core.cache import CacheEntry, TranslationCache


class CacheManagerDialog(QDialog):
    """Browse, search, manually edit, delete, and export/import JSON cache (iOS-ready)."""

    def __init__(
        self,
        cache: TranslationCache,
        game_profile: str,
        source_lang: str,
        target_lang: str,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.cache = cache
        self.game_profile = game_profile
        self.source_lang = source_lang
        self.target_lang = target_lang
        self._entries: List[CacheEntry] = []
        self._loading = False

        self.setWindowTitle(f"Quản lý Cache bản dịch — {game_profile} ({source_lang} → {target_lang})")
        self.resize(820, 520)
        self._build_ui()
        self._reload()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # Search + Info row
        top = QHBoxLayout()
        self._search_input = QLineEdit()
        self._search_input.setPlaceholderText("Tìm theo chữ gốc hoặc bản dịch...")
        self._search_input.textChanged.connect(self._reload)
        self._count_lbl = QLabel("0 mục")
        self._count_lbl.setStyleSheet("color: #38bdf8; font-weight: 600;")
        top.addWidget(self._search_input, 1)
        top.addWidget(self._count_lbl)
        layout.addLayout(top)

        hint = QLabel("💡 Nhấp đúp vào cột 'Bản dịch' để sửa trực tiếp. Các bản sửa tay sẽ được ưu tiên vĩnh viễn.")
        hint.setStyleSheet("color: #94a3b8; font-size: 11px;")
        layout.addWidget(hint)

        # Table
        self._table = QTableWidget(0, 5)
        self._table.setHorizontalHeaderLabels(["ID", "Chữ gốc (Game)", "Bản dịch (Nhấp đúp để sửa)", "Số lần dùng", "Sửa tay"])
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setAlternatingRowColors(True)
        self._table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self._table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self._table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self._table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self._table.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self._table, 1)

        # Action buttons
        btns = QHBoxLayout()
        btn_export = QPushButton("📤 Xuất JSON (cho iOS)")
        btn_export.clicked.connect(self._export_json)

        btn_import = QPushButton("📥 Nhập JSON")
        btn_import.clicked.connect(self._import_json)

        btn_del = QPushButton("🗑 Xóa dòng đang chọn")
        btn_del.clicked.connect(self._delete_selected)

        btn_clear = QPushButton("⚠ Xóa sạch Cache game này")
        btn_clear.clicked.connect(self._clear_all)

        btn_close = QPushButton("Đóng")
        btn_close.clicked.connect(self.accept)

        btns.addWidget(btn_export)
        btns.addWidget(btn_import)
        btns.addWidget(btn_del)
        btns.addWidget(btn_clear)
        btns.addStretch(1)
        btns.addWidget(btn_close)
        layout.addLayout(btns)

    def _reload(self) -> None:
        self._loading = True
        try:
            self._entries = self.cache.list_entries(
                game_profile=self.game_profile,
                source_lang=self.source_lang,
                target_lang=self.target_lang,
                search=self._search_input.text(),
                limit=1000,
            )
            self._table.setRowCount(len(self._entries))
            for row_idx, entry in enumerate(self._entries):
                id_item = QTableWidgetItem(str(entry.id))
                id_item.setFlags(id_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                id_item.setData(Qt.ItemDataRole.UserRole, entry.id)

                src_item = QTableWidgetItem(entry.source_text)
                src_item.setFlags(src_item.flags() & ~Qt.ItemFlag.ItemIsEditable)

                tgt_item = QTableWidgetItem(entry.translated_text)

                hits_item = QTableWidgetItem(str(entry.hit_count))
                hits_item.setFlags(hits_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                hits_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                manual_item = QTableWidgetItem("✓" if entry.is_manual else "")
                manual_item.setFlags(manual_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                manual_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                self._table.setItem(row_idx, 0, id_item)
                self._table.setItem(row_idx, 1, src_item)
                self._table.setItem(row_idx, 2, tgt_item)
                self._table.setItem(row_idx, 3, hits_item)
                self._table.setItem(row_idx, 4, manual_item)

            self._count_lbl.setText(f"{len(self._entries)} mục đã lưu")
        finally:
            self._loading = False

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._loading or item.column() != 2:
            return
        row = item.row()
        id_item = self._table.item(row, 0)
        if id_item is None:
            return
        entry_id = int(id_item.data(Qt.ItemDataRole.UserRole))
        new_text = item.text().strip()
        if new_text and self.cache.update_entry(entry_id, new_text):
            self._loading = True
            self._table.item(row, 4).setText("✓")
            self._loading = False

    def _delete_selected(self) -> None:
        rows = sorted({idx.row() for idx in self._table.selectedIndexes()}, reverse=True)
        if not rows:
            return
        for r in rows:
            id_item = self._table.item(r, 0)
            if id_item:
                self.cache.delete_entry(int(id_item.data(Qt.ItemDataRole.UserRole)))
        self._reload()

    def _clear_all(self) -> None:
        reply = QMessageBox.question(
            self,
            "Xác nhận xóa Cache",
            f"Bạn có chắc muốn xóa toàn bộ bản dịch đã lưu của '{self.game_profile}' ({self.source_lang} → {self.target_lang})?",
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.cache.clear_profile(self.game_profile, self.source_lang, self.target_lang)
            self._reload()

    def _export_json(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Xuất Cache JSON (tương thích iOS)",
            f"{self.game_profile}_cache.json",
            "JSON Files (*.json)",
        )
        if not path:
            return
        count = self.cache.export_json(Path(path), game_profile=self.game_profile)
        QMessageBox.information(self, "Xuất thành công", f"Đã xuất {count} mục cache ra:\n{path}")

    def _import_json(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Nhập Cache JSON",
            "",
            "JSON Files (*.json)",
        )
        if not path:
            return
        try:
            count = self.cache.import_json(Path(path))
            self._reload()
            QMessageBox.information(self, "Nhập thành công", f"Đã nạp {count} mục vào Cache!")
        except Exception as exc:
            QMessageBox.warning(self, "Lỗi nhập JSON", str(exc))
