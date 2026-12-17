from __future__ import annotations

import threading
from typing import List, Optional

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.cache import TranslationCache
from core.config import RECOMMENDED_MODELS, SUPPORTED_LANGUAGES, AppConfig
from core.models import PipelineStats, ScreenRegion, TranslatedBlock
from core.pipeline import TranslationPipeline
from core.translator import GeminiTranslator
from ui.cache_dialog import CacheManagerDialog
from ui.overlay_window import (
    DirectOverlayWindow,
    FloatingControlPill,
    PiPSimulatorWindow,
    exclude_window_from_capture,
)
from ui.region_selector import RegionSelector

DARK_STYLE = """
QMainWindow, QDialog {
    background-color: #0f172a;
    color: #e2e8f0;
    font-family: "Segoe UI", sans-serif;
    font-size: 13px;
}
QGroupBox {
    border: 1px solid #1e293b;
    border-radius: 10px;
    margin-top: 12px;
    padding: 12px 10px 10px 10px;
    background-color: #111c33;
    font-weight: 600;
    color: #93c5fd;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
}
QLineEdit, QComboBox, QSpinBox {
    background-color: #0b1222;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 6px 8px;
    color: #f8fafc;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    border: 1px solid #38bdf8;
}
QPushButton {
    background-color: #1e293b;
    border: 1px solid #334155;
    border-radius: 7px;
    padding: 7px 12px;
    color: #f1f5f9;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #334155;
    border-color: #475569;
}
QPushButton#btnStart {
    background-color: #0284c7;
    border: 1px solid #38bdf8;
    color: #ffffff;
    font-size: 14px;
    padding: 10px 16px;
}
QPushButton#btnStart:hover {
    background-color: #0369a1;
}
QPushButton#btnStop {
    background-color: #dc2626;
    border: 1px solid #f87171;
    color: #ffffff;
    font-size: 14px;
    padding: 10px 16px;
}
QPushButton#btnStop:hover {
    background-color: #b91c1c;
}
QLabel {
    color: #cbd5e1;
}
QTableWidget {
    background-color: #0b1222;
    alternate-background-color: #111c33;
    color: #f1f5f9;
    gridline-color: #1e293b;
    border: 1px solid #334155;
    border-radius: 6px;
}
QHeaderView::section {
    background-color: #1e293b;
    color: #93c5fd;
    padding: 6px;
    border: none;
    font-weight: 600;
}
"""


class MainWindow(QMainWindow):
    blocks_signal = pyqtSignal(list)
    stats_signal = pyqtSignal(object)
    test_api_signal = pyqtSignal(bool, str)
    models_loaded_signal = pyqtSignal(bool, list, str)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Game Screen Translator — Prototype (Chuẩn bị port iOS PiP)")
        self.resize(620, 740)
        self.setStyleSheet(DARK_STYLE)

        self.config = AppConfig.load()
        self.cache = TranslationCache()
        self.translator = GeminiTranslator(self.config.api_key, self.config.model_name)

        self.direct_overlay = DirectOverlayWindow()
        self.pip_overlay = PiPSimulatorWindow()
        self.floating_pill = FloatingControlPill()
        self.floating_pill.stop_clicked.connect(self._stop_translation)
        self.floating_pill.rescan_clicked.connect(self._rescan_now)
        self.floating_pill.show_panel_clicked.connect(self._bring_panel_to_front)
        self._selector: Optional[RegionSelector] = None

        self.pipeline = TranslationPipeline(
            config=self.config,
            cache=self.cache,
            translator=self.translator,
            on_blocks=lambda blocks: self.blocks_signal.emit(blocks),
            on_stats=lambda stats: self.stats_signal.emit(stats),
        )

        self.blocks_signal.connect(self._on_blocks_received)
        self.stats_signal.connect(self._on_stats_received)
        self.test_api_signal.connect(self._on_test_api_done)
        self.models_loaded_signal.connect(self._on_models_loaded)

        self._build_ui()
        self._load_config_into_ui()
        if self.config.fullscreen_mode or self.config.get_region() is None:
            self._apply_fullscreen_region(save=False)
        self._refresh_region_label()
        self._refresh_cache_count()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # Keep MainWindow hidden from mss capture so fullscreen OCR never translates our own UI!
        exclude_window_from_capture(self)

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        # Header
        title = QLabel("🎮 Game Screen Translator — Google AI Studio + Smart Cache")
        title.setStyleSheet("font-size: 16px; font-weight: 700; color: #38bdf8;")
        subtitle = QLabel(
            "Dịch màn hình game theo thời gian thực • Nhớ vĩnh viễn mọi menu/chữ đã dịch để lần sau hiện ngay (0 tốn API)"
        )
        subtitle.setStyleSheet("font-size: 11px; color: #94a3b8;")
        subtitle.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(subtitle)

        # 1. Google AI Studio API Group
        api_group = QGroupBox("1. Kết nối Google AI Studio (Gemini API)")
        api_form = QFormLayout(api_group)
        api_form.setSpacing(8)

        key_row = QHBoxLayout()
        self._api_key_input = QLineEdit()
        self._api_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._api_key_input.setPlaceholderText("Dán API Key từ aistudio.google.com/apikey ...")
        self._api_key_input.editingFinished.connect(self._sync_config_from_ui)

        self._btn_toggle_key = QPushButton("👁")
        self._btn_toggle_key.setFixedWidth(38)
        self._btn_toggle_key.clicked.connect(self._toggle_api_key_visibility)

        self._btn_test_api = QPushButton("Kiểm tra Key")
        self._btn_test_api.clicked.connect(self._test_api_key)

        key_row.addWidget(self._api_key_input, 1)
        key_row.addWidget(self._btn_toggle_key)
        key_row.addWidget(self._btn_test_api)
        api_form.addRow("API Key:", key_row)

        model_row = QHBoxLayout()
        self._model_combo = QComboBox()
        self._model_combo.setEditable(True)
        for m in RECOMMENDED_MODELS:
            self._model_combo.addItem(m)
        self._model_combo.currentTextChanged.connect(self._sync_config_from_ui)

        self._btn_load_models = QPushButton("↻ Tải model")
        self._btn_load_models.setToolTip("Lấy danh sách model thực tế đang khả dụng cho API Key của bạn")
        self._btn_load_models.clicked.connect(self._load_available_models)

        model_row.addWidget(self._model_combo, 1)
        model_row.addWidget(self._btn_load_models)
        api_form.addRow("Model Gemini:", model_row)

        layout.addWidget(api_group)

        # 2. Languages & Game Profile Group
        lang_group = QGroupBox("2. Ngôn ngữ & Hồ sơ Game (Tách Cache riêng từng Game)")
        lang_form = QFormLayout(lang_group)
        lang_form.setSpacing(8)

        lang_row = QHBoxLayout()
        self._src_lang_combo = QComboBox()
        self._tgt_lang_combo = QComboBox()
        for code, display, _eng in SUPPORTED_LANGUAGES:
            self._src_lang_combo.addItem(display, code)
            if code != "auto":
                self._tgt_lang_combo.addItem(display, code)

        btn_swap = QPushButton("⇄")
        btn_swap.setFixedWidth(38)
        btn_swap.setToolTip("Đảo ngôn ngữ nguồn và đích")
        btn_swap.clicked.connect(self._swap_languages)

        self._src_lang_combo.currentIndexChanged.connect(self._on_scope_changed)
        self._tgt_lang_combo.currentIndexChanged.connect(self._on_scope_changed)

        lang_row.addWidget(self._src_lang_combo, 1)
        lang_row.addWidget(btn_swap)
        lang_row.addWidget(self._tgt_lang_combo, 1)
        lang_form.addRow("Dịch từ → sang:", lang_row)

        self._profile_input = QLineEdit()
        self._profile_input.setPlaceholderText("VD: genshin_impact, arknights, zelda ...")
        self._profile_input.editingFinished.connect(self._on_scope_changed)
        lang_form.addRow("Tên Game Profile:", self._profile_input)

        self._context_input = QLineEdit()
        self._context_input.setPlaceholderText("Gợi ý ngữ cảnh dịch (VD: Game RPG kiếm hiệp, giữ nguyên HP/MP)")
        self._context_input.editingFinished.connect(self._sync_config_from_ui)
        lang_form.addRow("Ngữ cảnh dịch:", self._context_input)

        layout.addWidget(lang_group)

        # 3. Overlay & OCR Options Group
        opt_group = QGroupBox("3. Hiển thị Overlay & Bộ đọc chữ (OCR)")
        opt_form = QFormLayout(opt_group)
        opt_form.setSpacing(8)

        self._overlay_mode_combo = QComboBox()
        self._overlay_mode_combo.addItem("Đè trực tiếp lên chữ trong game (Click-through)", "direct")
        self._overlay_mode_combo.addItem("Cửa sổ nổi PiP (Mô phỏng iOS Picture-in-Picture)", "pip")
        self._overlay_mode_combo.addItem("Cả hai (Vừa đè chữ vừa hiện hộp PiP)", "both")
        self._overlay_mode_combo.currentIndexChanged.connect(self._on_overlay_mode_changed)
        opt_form.addRow("Chế độ hiển thị:", self._overlay_mode_combo)

        self._ocr_engine_combo = QComboBox()
        self._ocr_engine_combo.addItem("RapidOCR nội bộ + Smart Cache (Nhanh, tiết kiệm API nhất)", "rapidocr")
        self._ocr_engine_combo.addItem("Gemini Vision + Screen Cache (Font game nghệ thuật/khó đọc)", "gemini_vision")
        self._ocr_engine_combo.currentIndexChanged.connect(self._sync_config_from_ui)
        opt_form.addRow("Bộ nhận diện chữ:", self._ocr_engine_combo)

        tuning_row = QHBoxLayout()
        self._interval_spin = QSpinBox()
        self._interval_spin.setRange(150, 3000)
        self._interval_spin.setSingleStep(50)
        self._interval_spin.setSuffix(" ms")
        self._interval_spin.valueChanged.connect(self._sync_config_from_ui)

        self._font_spin = QSpinBox()
        self._font_spin.setRange(8, 26)
        self._font_spin.setSuffix(" pt")
        self._font_spin.valueChanged.connect(self._on_overlay_style_changed)

        tuning_row.addWidget(QLabel("Chu kỳ quét:"))
        tuning_row.addWidget(self._interval_spin)
        tuning_row.addSpacing(14)
        tuning_row.addWidget(QLabel("Cỡ chữ đè:"))
        tuning_row.addWidget(self._font_spin)
        tuning_row.addStretch(1)
        opt_form.addRow("Tinh chỉnh:", tuning_row)

        region_row = QHBoxLayout()
        self._btn_fullscreen = QPushButton("🖥 Toàn màn hình")
        self._btn_fullscreen.clicked.connect(self._use_fullscreen_mode)
        self._btn_pick_region = QPushButton("🎯 Chọn vùng riêng")
        self._btn_pick_region.clicked.connect(self._pick_region)
        self._region_lbl = QLabel("Toàn màn hình")
        self._region_lbl.setStyleSheet("color: #4ade80; font-weight: 600;")
        region_row.addWidget(self._btn_fullscreen)
        region_row.addWidget(self._btn_pick_region)
        region_row.addWidget(self._region_lbl, 1)
        opt_form.addRow("Phạm vi dịch:", region_row)

        self._tracking_check = QCheckBox("Bám theo chuyển động khi lướt / cuộn game (~20 FPS)")
        self._tracking_check.setStyleSheet("color: #e2e8f0; font-weight: 500;")
        self._tracking_check.stateChanged.connect(self._sync_config_from_ui)
        opt_form.addRow("Bám chữ realtime:", self._tracking_check)

        layout.addWidget(opt_group)

        # 4. Action Controls
        ctrl_row = QHBoxLayout()
        self._btn_start_stop = QPushButton("▶ Bắt đầu dịch màn hình")
        self._btn_start_stop.setObjectName("btnStart")
        self._btn_start_stop.clicked.connect(self._toggle_running)

        self._btn_rescan = QPushButton("↻ Quét lại ngay")
        self._btn_rescan.setEnabled(False)
        self._btn_rescan.clicked.connect(self.pipeline.trigger_rescan)

        self._btn_cache = QPushButton("📚 Quản lý Cache")
        self._btn_cache.clicked.connect(self._open_cache_manager)

        ctrl_row.addWidget(self._btn_start_stop, 2)
        ctrl_row.addWidget(self._btn_rescan, 1)
        ctrl_row.addWidget(self._btn_cache, 1)
        layout.addLayout(ctrl_row)

        # 5. Live Telemetry Panel
        stats_group = QGroupBox("4. Thống kê trực tiếp (Hiệu quả Cache & Tốc độ)")
        stats_grid = QGridLayout(stats_group)
        stats_grid.setSpacing(8)

        self._stat_cached_total = self._make_stat_card("Đã lưu trong Cache", "0", "#22c55e")
        self._stat_cache_hits = self._make_stat_card("Lấy từ Cache (0 tốn API)", "0", "#4ade80")
        self._stat_api_calls = self._make_stat_card("Số lần gọi Gemini API", "0", "#38bdf8")
        self._stat_latency = self._make_stat_card("Tốc độ OCR / API", "0 ms / 0 ms", "#c084fc")

        stats_grid.addWidget(self._stat_cached_total, 0, 0)
        stats_grid.addWidget(self._stat_cache_hits, 0, 1)
        stats_grid.addWidget(self._stat_api_calls, 1, 0)
        stats_grid.addWidget(self._stat_latency, 1, 1)

        self._status_bar_lbl = QLabel("Sẵn sàng. Mặc định dịch toàn màn hình — chỉ cần nhấn Bắt đầu!")
        self._status_bar_lbl.setWordWrap(True)
        self._status_bar_lbl.setStyleSheet("color: #94a3b8; font-size: 11px; padding-top: 4px;")
        stats_grid.addWidget(self._status_bar_lbl, 2, 0, 1, 2)

        layout.addWidget(stats_group)

    def _make_stat_card(self, title: str, value: str, color: str) -> QFrame:
        card = QFrame()
        card.setStyleSheet(
            "QFrame { background: #0b1222; border: 1px solid #1e293b; border-radius: 8px; padding: 6px; }"
        )
        vl = QVBoxLayout(card)
        vl.setContentsMargins(8, 4, 8, 4)
        vl.setSpacing(2)
        lbl_t = QLabel(title)
        lbl_t.setStyleSheet("color: #94a3b8; font-size: 11px; border: none;")
        lbl_v = QLabel(value)
        lbl_v.setObjectName("val")
        lbl_v.setStyleSheet(f"color: {color}; font-size: 17px; font-weight: 700; border: none;")
        vl.addWidget(lbl_t)
        vl.addWidget(lbl_v)
        return card

    @staticmethod
    def _set_card_val(card: QFrame, val: str) -> None:
        lbl = card.findChild(QLabel, "val")
        if lbl is not None:
            lbl.setText(val)

    def _load_config_into_ui(self) -> None:
        self._api_key_input.setText(self.config.api_key)
        self._model_combo.setCurrentText(self.config.model_name)

        src_idx = self._src_lang_combo.findData(self.config.source_lang)
        if src_idx >= 0:
            self._src_lang_combo.setCurrentIndex(src_idx)

        tgt_idx = self._tgt_lang_combo.findData(self.config.target_lang)
        if tgt_idx >= 0:
            self._tgt_lang_combo.setCurrentIndex(tgt_idx)

        self._profile_input.setText(self.config.game_profile)
        self._context_input.setText(self.config.game_context)

        mode_idx = self._overlay_mode_combo.findData(self.config.overlay_mode)
        if mode_idx >= 0:
            self._overlay_mode_combo.setCurrentIndex(mode_idx)

        ocr_idx = self._ocr_engine_combo.findData(self.config.ocr_engine)
        if ocr_idx >= 0:
            self._ocr_engine_combo.setCurrentIndex(ocr_idx)

        self._interval_spin.setValue(self.config.scan_interval_ms)
        self._font_spin.setValue(self.config.overlay_font_size)
        self._tracking_check.setChecked(self.config.enable_motion_tracking)

    def _sync_config_from_ui(self) -> None:
        self.config.api_key = self._api_key_input.text().strip()
        self.config.model_name = self._model_combo.currentText().strip() or "gemini-3.5-flash-lite"
        self.config.source_lang = self._src_lang_combo.currentData() or "en"
        self.config.target_lang = self._tgt_lang_combo.currentData() or "vi"
        self.config.game_profile = self._profile_input.text().strip() or "default_game"
        self.config.game_context = self._context_input.text().strip()
        self.config.overlay_mode = self._overlay_mode_combo.currentData() or "direct"
        self.config.ocr_engine = self._ocr_engine_combo.currentData() or "rapidocr"
        self.config.enable_motion_tracking = self._tracking_check.isChecked()
        self.config.scan_interval_ms = self._interval_spin.value()
        self.config.overlay_font_size = self._font_spin.value()
        self.translator.configure(self.config.api_key, self.config.model_name)
        self.config.save()

    def _on_scope_changed(self) -> None:
        self._sync_config_from_ui()
        self._refresh_cache_count()
        if self.pipeline.is_running:
            self.pipeline.trigger_rescan()

    def _on_overlay_style_changed(self) -> None:
        self._sync_config_from_ui()
        region = self.config.get_region()
        if region:
            self.direct_overlay.configure(
                region,
                opacity=self.config.overlay_opacity,
                font_size=self.config.overlay_font_size,
            )

    def _on_overlay_mode_changed(self) -> None:
        self._sync_config_from_ui()
        if self.pipeline.is_running:
            self._show_active_overlays()

    def _toggle_api_key_visibility(self) -> None:
        if self._api_key_input.echoMode() == QLineEdit.EchoMode.Password:
            self._api_key_input.setEchoMode(QLineEdit.EchoMode.Normal)
        else:
            self._api_key_input.setEchoMode(QLineEdit.EchoMode.Password)

    def _swap_languages(self) -> None:
        src_code = self._src_lang_combo.currentData()
        tgt_code = self._tgt_lang_combo.currentData()
        if src_code == "auto" or not src_code or not tgt_code:
            return
        new_src = self._src_lang_combo.findData(tgt_code)
        new_tgt = self._tgt_lang_combo.findData(src_code)
        if new_src >= 0 and new_tgt >= 0:
            self._src_lang_combo.setCurrentIndex(new_src)
            self._tgt_lang_combo.setCurrentIndex(new_tgt)

    def _test_api_key(self) -> None:
        self._sync_config_from_ui()
        self._btn_test_api.setEnabled(False)
        self._btn_test_api.setText("Đang thử...")
        self._status_bar_lbl.setText("Đang kiểm tra kết nối Google AI Studio...")

        def _worker() -> None:
            ok, msg = self.translator.test_connection()
            self.test_api_signal.emit(ok, msg)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_test_api_done(self, ok: bool, msg: str) -> None:
        self._btn_test_api.setEnabled(True)
        self._btn_test_api.setText("Kiểm tra Key")
        color = "#4ade80" if ok else "#f87171"
        self._status_bar_lbl.setStyleSheet(f"color: {color}; font-size: 11px; padding-top: 4px;")
        self._status_bar_lbl.setText(msg)
        if ok and self.translator.last_used_model and self.translator.last_used_model != self._model_combo.currentText().strip():
            self._model_combo.setCurrentText(self.translator.last_used_model)
            self._sync_config_from_ui()

    def _load_available_models(self) -> None:
        self._sync_config_from_ui()
        self._btn_load_models.setEnabled(False)
        self._btn_load_models.setText("Đang tải...")

        def _worker() -> None:
            ok, models, msg = self.translator.list_available_models()
            self.models_loaded_signal.emit(ok, models, msg)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_models_loaded(self, ok: bool, models: List[str], msg: str) -> None:
        self._btn_load_models.setEnabled(True)
        self._btn_load_models.setText("↻ Tải model")
        color = "#4ade80" if ok else "#f87171"
        self._status_bar_lbl.setStyleSheet(f"color: {color}; font-size: 11px; padding-top: 4px;")
        self._status_bar_lbl.setText(msg)
        if ok and models:
            current = self._model_combo.currentText().strip()
            self._model_combo.blockSignals(True)
            self._model_combo.clear()
            for m in models:
                self._model_combo.addItem(m)
            if current in models:
                self._model_combo.setCurrentText(current)
            else:
                self._model_combo.setCurrentIndex(0)
            self._model_combo.blockSignals(False)
            self._sync_config_from_ui()

    def _pick_region(self) -> None:
        was_running = self.pipeline.is_running
        if was_running:
            self._stop_translation()

        self.hide()
        QTimer.singleShot(180, lambda: self._launch_selector(was_running))

    def _launch_selector(self, resume_after: bool) -> None:
        self._selector = RegionSelector()
        self._selector.region_selected.connect(lambda r: self._on_region_selected(r, resume_after))
        self._selector.selection_cancelled.connect(self.show)
        self._selector.show()
        self._selector.activateWindow()

    def _get_primary_fullscreen_region(self) -> ScreenRegion:
        screen = QGuiApplication.primaryScreen()
        geo = screen.geometry()
        dpr = float(screen.devicePixelRatio()) if screen else 1.0
        return ScreenRegion(
            left=geo.x(),
            top=geo.y(),
            width=geo.width(),
            height=geo.height(),
            dpr=dpr,
        )

    def _apply_fullscreen_region(self, save: bool = True) -> ScreenRegion:
        region = self._get_primary_fullscreen_region()
        self.config.fullscreen_mode = True
        self.config.set_region(region)
        if save:
            self.config.save()
        return region

    def _use_fullscreen_mode(self) -> None:
        self._apply_fullscreen_region(save=True)
        self._refresh_region_label()
        if self.pipeline.is_running:
            self._show_active_overlays()
            self.pipeline.trigger_rescan()

    def _rescan_now(self) -> None:
        if self.pipeline.is_running:
            self.pipeline.trigger_rescan()

    def _bring_panel_to_front(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _on_region_selected(self, region: ScreenRegion, resume_after: bool) -> None:
        self.config.fullscreen_mode = False
        self.config.set_region(region)
        self.config.save()
        self._refresh_region_label()
        self.show()
        self.activateWindow()
        if resume_after:
            self._start_translation()

    def _refresh_region_label(self) -> None:
        r = self.config.get_region()
        if r is None or self.config.fullscreen_mode:
            fs = self._get_primary_fullscreen_region()
            self._region_lbl.setText(f"Toàn màn hình ({fs.width}×{fs.height} • DPI {fs.dpr:.2f}x)")
            self._region_lbl.setStyleSheet("color: #4ade80; font-weight: 600;")
        else:
            self._region_lbl.setText(f"Vùng riêng ({r.left},{r.top}) {r.width}×{r.height}px")
            self._region_lbl.setStyleSheet("color: #38bdf8; font-weight: 600;")

    def _refresh_cache_count(self) -> None:
        cnt = self.cache.count_entries(
            self.config.game_profile,
            self.config.source_lang,
            self.config.target_lang,
        )
        self._set_card_val(self._stat_cached_total, str(cnt))

    def _toggle_running(self) -> None:
        if self.pipeline.is_running:
            self._stop_translation()
        else:
            self._start_translation()

    def _show_active_overlays(self) -> None:
        region = self.config.get_region()
        mode = self.config.overlay_mode
        if mode in ("direct", "both") and region:
            self.direct_overlay.configure(
                region,
                opacity=self.config.overlay_opacity,
                font_size=self.config.overlay_font_size,
                show_border=not self.config.fullscreen_mode,
            )
            self.direct_overlay.show()
        else:
            self.direct_overlay.hide()

        if mode in ("pip", "both"):
            self.pip_overlay.show()
        else:
            self.pip_overlay.hide()

        # Show floating mini control bar at top-right of screen
        if region:
            self.floating_pill.adjustSize()
            px = region.left + region.width - self.floating_pill.width() - 18
            py = region.top + 14
            self.floating_pill.move(max(10, px), max(10, py))
            self.floating_pill.show()

    def _start_translation(self) -> None:
        self._sync_config_from_ui()
        if self.config.fullscreen_mode or self.config.get_region() is None:
            self._apply_fullscreen_region(save=True)
            self._refresh_region_label()

        if not self.config.api_key:
            QMessageBox.information(
                self,
                "Chế độ chỉ dùng Cache (Chưa có API Key)",
                "Bạn chưa nhập Google AI Studio API Key.\n"
                "App vẫn sẽ chạy để hiện các câu đã có sẵn trong Cache, nhưng sẽ chưa dịch được chữ mới.",
            )

        exclude_window_from_capture(self)
        self._show_active_overlays()
        self.pipeline.start()

        self._btn_start_stop.setText("⏹ Dừng dịch màn hình")
        self._btn_start_stop.setObjectName("btnStop")
        self._btn_start_stop.style().unpolish(self._btn_start_stop)
        self._btn_start_stop.style().polish(self._btn_start_stop)
        self._btn_rescan.setEnabled(True)
        self._status_bar_lbl.setStyleSheet("color: #38bdf8; font-size: 11px; padding-top: 4px;")
        self._status_bar_lbl.setText(
            "Đang dịch toàn màn hình + bám chuyển động ~20 FPS! (Cửa sổ app đã tự ẩn khỏi bộ chụp để không tự dịch chính mình)"
        )

    def _stop_translation(self) -> None:
        self.pipeline.stop()
        self.direct_overlay.clear_blocks()
        self.direct_overlay.hide()
        self.pip_overlay.hide()
        self.floating_pill.hide()

        self._btn_start_stop.setText("▶ Bắt đầu dịch màn hình")
        self._btn_start_stop.setObjectName("btnStart")
        self._btn_start_stop.style().unpolish(self._btn_start_stop)
        self._btn_start_stop.style().polish(self._btn_start_stop)
        self._btn_rescan.setEnabled(False)
        self._status_bar_lbl.setStyleSheet("color: #94a3b8; font-size: 11px; padding-top: 4px;")
        self._status_bar_lbl.setText("Đã dừng dịch màn hình.")

    def _on_blocks_received(self, blocks: List[TranslatedBlock]) -> None:
        if not self.pipeline.is_running:
            return
        if self.config.overlay_mode in ("direct", "both"):
            self.direct_overlay.update_blocks(blocks)
        if self.config.overlay_mode in ("pip", "both"):
            self.pip_overlay.update_blocks(blocks)

    def _on_stats_received(self, stats: PipelineStats) -> None:
        self._set_card_val(self._stat_cached_total, str(stats.total_cached_entries))
        self._set_card_val(self._stat_cache_hits, str(stats.cache_hits))
        self._set_card_val(self._stat_api_calls, f"{stats.api_calls} ({stats.api_strings_translated} câu)")
        self._set_card_val(
            self._stat_latency,
            f"{stats.last_ocr_ms:.0f} ms / {stats.last_api_ms:.0f} ms",
        )
        if stats.last_error:
            self._status_bar_lbl.setStyleSheet("color: #f87171; font-size: 11px; padding-top: 4px;")
            self._status_bar_lbl.setText(f"⚠ {stats.last_error}")
        elif self.pipeline.is_running:
            self._status_bar_lbl.setStyleSheet("color: #4ade80; font-size: 11px; padding-top: 4px;")
            self._status_bar_lbl.setText(
                f"Đang chạy • Đang hiện {stats.active_blocks} khối chữ • OCR {stats.last_ocr_ms:.0f}ms "
                f"(bỏ qua {stats.frames_skipped_unchanged} frame đứng yên)"
            )
            self.floating_pill.set_badge(f"🟢 {stats.active_blocks} chữ • {stats.cache_hits} cache")

    def _open_cache_manager(self) -> None:
        self._sync_config_from_ui()
        dlg = CacheManagerDialog(
            cache=self.cache,
            game_profile=self.config.game_profile,
            source_lang=self.config.source_lang,
            target_lang=self.config.target_lang,
            parent=self,
        )
        dlg.exec()
        self._refresh_cache_count()
        if self.pipeline.is_running:
            self.pipeline.trigger_rescan()

    def closeEvent(self, event) -> None:
        self._sync_config_from_ui()
        self.pipeline.shutdown()
        self.direct_overlay.close()
        self.pip_overlay.close()
        self.floating_pill.close()
        self.cache.close()
        super().closeEvent(event)
