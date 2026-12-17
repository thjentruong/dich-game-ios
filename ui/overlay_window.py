from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
from typing import List, Optional

from PyQt6.QtCore import QPoint, QRect, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizeGrip,
    QVBoxLayout,
    QWidget,
)

from core.models import ScreenRegion, TranslatedBlock

WDA_EXCLUDEFROMCAPTURE = 0x00000011


def exclude_window_from_capture(widget: QWidget) -> bool:
    """
    Windows 10 (2004+) / Windows 11 API:
    Keeps the overlay/UI 100% visible on screen while hiding it completely from mss/BitBlt capture.
    Prevents the OCR from ever reading our own Vietnamese overlay or control window!
    """
    if sys.platform != "win32":
        return False
    try:
        func = ctypes.windll.user32.SetWindowDisplayAffinity
        func.argtypes = [wintypes.HWND, wintypes.DWORD]
        func.restype = wintypes.BOOL
        hwnd = wintypes.HWND(int(widget.winId()))
        res = func(hwnd, wintypes.DWORD(WDA_EXCLUDEFROMCAPTURE))
        return bool(res)
    except Exception:
        return False


class DirectOverlayWindow(QWidget):
    """
    Transparent click-through overlay positioned directly over the captured game region.
    Draws translated boxes precisely over the detected original text positions.
    """

    def __init__(self) -> None:
        super().__init__()
        self._blocks: List[TranslatedBlock] = []
        self._region: Optional[ScreenRegion] = None
        self._opacity: float = 0.88
        self._font_size: int = 12
        self._show_border: bool = True

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        exclude_window_from_capture(self)

    def configure(
        self,
        region: ScreenRegion,
        opacity: float = 0.88,
        font_size: int = 12,
        show_border: bool = True,
    ) -> None:
        self._region = region
        self._opacity = max(0.35, min(1.0, opacity))
        self._font_size = max(8, min(28, font_size))
        self._show_border = show_border
        self.setGeometry(region.left, region.top, region.width, region.height)
        exclude_window_from_capture(self)
        self.update()

    def update_blocks(self, blocks: List[TranslatedBlock]) -> None:
        self._blocks = list(blocks)
        self.update()

    def clear_blocks(self) -> None:
        self._blocks = []
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        # Subtle dashed border showing active capture zone
        if self._show_border:
            pen = QPen(QColor(56, 189, 248, 95), 1.5, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(1, 1, self.width() - 2, self.height() - 2)

        if not self._blocks:
            return

        dpr = self._region.dpr if (self._region and self._region.dpr > 0) else 1.0
        bg_alpha = int(round(self._opacity * 245))

        for block in self._blocks:
            # Convert physical OCR coordinates back to Qt logical widget coordinates
            x = int(round(block.x / dpr))
            y = int(round(block.y / dpr))
            w = max(24, int(round(block.w / dpr)))
            h = max(18, int(round(block.h / dpr)))

            # Auto-fit font to box height while respecting user's configured max font size
            target_pt = min(self._font_size, max(8, int(h * 0.62)))
            font = QFont("Segoe UI", target_pt, QFont.Weight.DemiBold)
            fm = QFontMetrics(font)

            # Expand width gently if Vietnamese translation is slightly wider than original English/CJK
            text_w = fm.horizontalAdvance(block.translated_text) + 14
            box_w = min(self.width() - max(0, x) - 2, max(w + 6, text_w))
            box_h = max(h + 4, fm.height() + 6)

            # Keep inside overlay bounds
            x = max(2, min(x, max(2, self.width() - box_w - 2)))
            y = max(2, min(y, max(2, self.height() - box_h - 2)))

            box_rect = QRectF(x, y, box_w, box_h)

            # Accent color indicates provenance:
            # Green = instant cache hit | Cyan = newly translated | Amber = pending API
            if block.match_type == "pending":
                accent = QColor(245, 158, 11, 220)
                bg_color = QColor(24, 24, 32, int(bg_alpha * 0.85))
                text_color = QColor(253, 230, 138)
            elif block.from_cache:
                accent = QColor(34, 197, 94, 235)
                bg_color = QColor(12, 18, 30, bg_alpha)
                text_color = QColor(248, 250, 252)
            else:
                accent = QColor(56, 189, 248, 235)
                bg_color = QColor(12, 18, 30, bg_alpha)
                text_color = QColor(224, 242, 254)

            # Rounded dark backdrop covering original game text cleanly
            painter.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 120), 1.0))
            painter.setBrush(bg_color)
            painter.drawRoundedRect(box_rect, 5.0, 5.0)

            # Left accent strip
            strip_rect = QRectF(x, y + 2, 3.0, max(4.0, box_h - 4.0))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(accent)
            painter.drawRoundedRect(strip_rect, 1.5, 1.5)

            # Draw translated text centered vertically
            painter.setFont(font)
            painter.setPen(text_color)
            text_rect = QRectF(x + 7, y + 1, max(10.0, box_w - 10), max(10.0, box_h - 2))
            flags = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap
            painter.drawText(text_rect, flags, block.translated_text)


class PiPSimulatorWindow(QWidget):
    """
    Draggable, resizable floating glass card simulating iOS Picture-in-Picture (PiP)
    translation output. Excluded from screen capture so dragging it over the game
    never interferes with OCR.
    """

    def __init__(self) -> None:
        super().__init__()
        self._drag_offset: Optional[QPoint] = None
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.resize(360, 240)
        self._build_ui()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        exclude_window_from_capture(self)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self._card = QFrame()
        self._card.setObjectName("pipCard")
        self._card.setStyleSheet(
            """
            #pipCard {
                background-color: rgba(15, 23, 42, 232);
                border: 1.5px solid rgba(56, 189, 248, 150);
                border-radius: 14px;
            }
            """
        )
        card_layout = QVBoxLayout(self._card)
        card_layout.setContentsMargins(12, 8, 12, 8)
        card_layout.setSpacing(6)

        # Header bar
        header = QHBoxLayout()
        title = QLabel("📱 iOS PiP Preview — Bản dịch trực tiếp")
        title.setStyleSheet("color: #38bdf8; font-weight: 700; font-size: 11px;")
        self._badge = QLabel("0 mục")
        self._badge.setStyleSheet(
            "color: #94a3b8; font-size: 10px; background: rgba(30,41,59,200); "
            "padding: 2px 7px; border-radius: 8px;"
        )
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(self._badge)
        card_layout.addLayout(header)

        # Scrollable translation list
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("background: transparent;")

        self._list_container = QWidget()
        self._list_container.setStyleSheet("background: transparent;")
        self._list_layout = QVBoxLayout(self._list_container)
        self._list_layout.setContentsMargins(0, 2, 0, 2)
        self._list_layout.setSpacing(5)
        self._list_layout.addStretch(1)

        scroll.setWidget(self._list_container)
        card_layout.addWidget(scroll, 1)

        # Bottom resize grip row
        footer = QHBoxLayout()
        hint = QLabel("Kéo thả để di chuyển • Xanh lá: Cache | Xanh dương: Gemini")
        hint.setStyleSheet("color: #64748b; font-size: 9px;")
        grip = QSizeGrip(self)
        grip.setStyleSheet("background: transparent; width: 12px; height: 12px;")
        footer.addWidget(hint)
        footer.addStretch(1)
        footer.addWidget(grip)
        card_layout.addLayout(footer)

        outer.addWidget(self._card)

    def update_blocks(self, blocks: List[TranslatedBlock]) -> None:
        # Clear previous items (except trailing stretch)
        while self._list_layout.count() > 1:
            item = self._list_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        cache_cnt = sum(1 for b in blocks if b.from_cache)
        self._badge.setText(f"{len(blocks)} mục ({cache_cnt} cache)")

        if not blocks:
            empty = QLabel("Đang chờ chữ xuất hiện trong vùng game...")
            empty.setStyleSheet("color: #64748b; font-size: 11px; padding: 12px 0;")
            self._list_layout.insertWidget(0, empty)
            return

        for idx, b in enumerate(blocks):
            row = QFrame()
            border_color = "#22c55e" if b.from_cache else ("#f59e0b" if b.match_type == "pending" else "#38bdf8")
            row.setStyleSheet(
                f"""
                QFrame {{
                    background: rgba(30, 41, 59, 175);
                    border-left: 3px solid {border_color};
                    border-radius: 6px;
                    padding: 4px 8px;
                }}
                """
            )
            rl = QVBoxLayout(row)
            rl.setContentsMargins(4, 2, 4, 2)
            rl.setSpacing(1)

            tgt_lbl = QLabel(b.translated_text)
            tgt_lbl.setWordWrap(True)
            tgt_lbl.setStyleSheet("color: #f8fafc; font-size: 13px; font-weight: 600; border: none; padding: 0;")

            tag = f"[{b.match_type.upper()}]"
            src_lbl = QLabel(f"{tag} {b.source_text}")
            src_lbl.setWordWrap(True)
            src_lbl.setStyleSheet("color: #94a3b8; font-size: 10px; border: none; padding: 0;")

            rl.addWidget(tgt_lbl)
            rl.addWidget(src_lbl)
            self._list_layout.insertWidget(idx, row)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, _event) -> None:
        self._drag_offset = None


class FloatingControlPill(QWidget):
    """
    Tiny always-on-top floating mini-bar (excluded from screen capture) so the user can
    Stop, Rescan, or reopen Settings while playing fullscreen without Alt-Tabbing.
    """

    stop_clicked = pyqtSignal()
    rescan_clicked = pyqtSignal()
    show_panel_clicked = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._drag_offset: Optional[QPoint] = None
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._build_ui()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        exclude_window_from_capture(self)

    def _build_ui(self) -> None:
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        bar = QFrame()
        bar.setStyleSheet(
            """
            QFrame {
                background-color: rgba(15, 23, 42, 225);
                border: 1px solid rgba(56, 189, 248, 170);
                border-radius: 16px;
            }
            QPushButton {
                background: transparent;
                border: none;
                color: #f1f5f9;
                font-size: 11px;
                font-weight: 700;
                padding: 4px 8px;
                border-radius: 10px;
            }
            QPushButton:hover {
                background: rgba(51, 65, 85, 200);
            }
            """
        )
        hl = QHBoxLayout(bar)
        hl.setContentsMargins(8, 4, 8, 4)
        hl.setSpacing(4)

        self._lbl_status = QLabel("🟢 Đang dịch")
        self._lbl_status.setStyleSheet("color: #4ade80; font-size: 11px; font-weight: 700; border: none;")

        btn_rescan = QPushButton("↻ Quét")
        btn_rescan.clicked.connect(self.rescan_clicked.emit)

        btn_panel = QPushButton("⚙ Bảng")
        btn_panel.clicked.connect(self.show_panel_clicked.emit)

        btn_stop = QPushButton("⏹ Dừng")
        btn_stop.setStyleSheet("color: #f87171; font-weight: 700;")
        btn_stop.clicked.connect(self.stop_clicked.emit)

        hl.addWidget(self._lbl_status)
        hl.addWidget(btn_rescan)
        hl.addWidget(btn_panel)
        hl.addWidget(btn_stop)
        outer.addWidget(bar)
        self.adjustSize()

    def set_badge(self, text: str) -> None:
        self._lbl_status.setText(text)
        self.adjustSize()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, _event) -> None:
        self._drag_offset = None
