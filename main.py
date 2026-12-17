from __future__ import annotations

import sys

# CRITICAL ON WINDOWS:
# Preload onnxruntime & RapidOCR on the main thread BEFORE importing PyQt6
# to prevent Windows C++ runtime DLL access-violation crashes.
from core.ocr import preload_ocr_engine

preload_ocr_engine()

from PyQt6.QtWidgets import QApplication  # noqa: E402

from ui.main_window import MainWindow  # noqa: E402


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Game Screen Translator")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
