from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QPoint, QRect, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PyQt6.QtWidgets import QWidget

from core.models import ScreenRegion


class RegionSelector(QWidget):
    """Fullscreen translucent drag-to-select widget for picking the game screen area."""

    region_selected = pyqtSignal(object)  # emits ScreenRegion
    selection_cancelled = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._origin: Optional[QPoint] = None
        self._current: Optional[QPoint] = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.CrossCursor)

        # Cover full virtual desktop
        virtual_geo = QGuiApplication.primaryScreen().virtualGeometry()
        self.setGeometry(virtual_geo)

    def _current_rect(self) -> QRect:
        if self._origin is None or self._current is None:
            return QRect()
        return QRect(self._origin, self._current).normalized()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = event.position().toPoint()
            self._current = self._origin
            self.update()
        elif event.button() == Qt.MouseButton.RightButton:
            self.selection_cancelled.emit()
            self.close()

    def mouseMoveEvent(self, event) -> None:
        if self._origin is not None:
            self._current = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._origin is not None:
            self._current = event.position().toPoint()
            rect = self._current_rect()
            if rect.width() >= 24 and rect.height() >= 24:
                global_top_left = self.mapToGlobal(rect.topLeft())
                screen = QGuiApplication.screenAt(global_top_left) or QGuiApplication.primaryScreen()
                dpr = float(screen.devicePixelRatio()) if screen else 1.0
                region = ScreenRegion(
                    left=global_top_left.x(),
                    top=global_top_left.y(),
                    width=rect.width(),
                    height=rect.height(),
                    dpr=dpr,
                )
                self.region_selected.emit(region)
            else:
                self.selection_cancelled.emit()
            self.close()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.selection_cancelled.emit()
            self.close()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Dark veil over entire screen
        painter.fillRect(self.rect(), QColor(10, 14, 24, 130))

        # Top banner instructions
        banner = QRect(self.width() // 2 - 240, 24, 480, 44)
        painter.setBrush(QColor(15, 23, 42, 230))
        painter.setPen(QPen(QColor(56, 189, 248, 220), 1.5))
        painter.drawRoundedRect(banner, 10, 10)
        painter.setPen(QColor(241, 245, 249))
        painter.setFont(QFont("Segoe UI", 10, QFont.Weight.DemiBold))
        painter.drawText(
            banner,
            Qt.AlignmentFlag.AlignCenter,
            "Kéo chuột chọn vùng màn hình game cần dịch  •  Nhấn ESC để hủy",
        )

        rect = self._current_rect()
        if not rect.isNull() and rect.width() > 4 and rect.height() > 4:
            # Clear selected interior so the game underneath stays fully visible
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            painter.fillRect(rect, Qt.GlobalColor.transparent)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

            # Highlight selection rectangle
            painter.setPen(QPen(QColor(56, 189, 248), 2.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect)

            # Dimension badge
            badge_text = f"{rect.width()} × {rect.height()} px"
            badge_rect = QRect(rect.left(), max(4, rect.top() - 28), 130, 24)
            painter.setBrush(QColor(14, 165, 233, 235))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(badge_rect, 6, 6)
            painter.setPen(QColor(255, 255, 255))
            painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_text)
