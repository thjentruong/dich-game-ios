from __future__ import annotations

import threading
from typing import List, Union

import cv2
import numpy as np
from PIL import Image

from core.cache import is_translatable_text
from core.models import TextBlock

_GLOBAL_OCR_ENGINE = None
_GLOBAL_OCR_LOCK = threading.Lock()


def preload_ocr_engine():
    """
    MUST be called on the main thread BEFORE importing PyQt6 on Windows!
    Importing onnxruntime inside a background thread after PyQt6 initializes
    causes a Windows C++ DLL access violation crash.
    """
    global _GLOBAL_OCR_ENGINE
    if _GLOBAL_OCR_ENGINE is None:
        with _GLOBAL_OCR_LOCK:
            if _GLOBAL_OCR_ENGINE is None:
                import onnxruntime  # noqa: F401
                from rapidocr_onnxruntime import RapidOCR

                # Disable 180-deg angle classifier (cls) — game UI text is upright,
                # cutting OCR latency by ~30%.
                _GLOBAL_OCR_ENGINE = RapidOCR(use_cls=False)
    return _GLOBAL_OCR_ENGINE


class RapidOCREngine:
    """
    Fast local ONNX OCR engine with automatic smart downscaling for 1080p/1440p/4K/Ultrawide screens.
    Mirrors Apple Vision VNRecognizeTextRequest on iOS.
    """

    def __init__(self, max_side: int = 1440) -> None:
        self.max_side = max_side
        self._engine = _GLOBAL_OCR_ENGINE

    def _ensure_loaded(self) -> None:
        if self._engine is None:
            self._engine = preload_ocr_engine()

    def detect(
        self,
        image: Union[Image.Image, np.ndarray],
        min_confidence: float = 0.55,
    ) -> List[TextBlock]:
        self._ensure_loaded()

        if isinstance(image, np.ndarray):
            if image.ndim == 3 and image.shape[2] == 4:
                img_bgr = cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
            else:
                img_bgr = image
        else:
            img_np = np.asarray(image.convert("RGB"))
            img_bgr = img_np[:, :, ::-1].copy()

        orig_h, orig_w = img_bgr.shape[:2]
        scale = 1.0
        longest = max(orig_w, orig_h)
        if longest > self.max_side:
            scale = self.max_side / float(longest)
            new_w = max(1, int(round(orig_w * scale)))
            new_h = max(1, int(round(orig_h * scale)))
            ocr_input = cv2.resize(img_bgr, (new_w, new_h), interpolation=cv2.INTER_AREA)
        else:
            ocr_input = img_bgr

        result, _elapse = self._engine(ocr_input)
        if not result:
            return []

        inv_scale = 1.0 / scale
        blocks: List[TextBlock] = []
        for item in result:
            if not item or len(item) < 3:
                continue
            pts, text, conf = item[0], str(item[1]).strip(), float(item[2])
            if conf < min_confidence or not is_translatable_text(text):
                continue

            xs = [p[0] * inv_scale for p in pts]
            ys = [p[1] * inv_scale for p in pts]
            x1 = max(0, int(round(min(xs))))
            y1 = max(0, int(round(min(ys))))
            x2 = min(orig_w, int(round(max(xs))))
            y2 = min(orig_h, int(round(max(ys))))
            w = max(12, x2 - x1)
            h = max(12, y2 - y1)

            blocks.append(
                TextBlock(
                    text=text,
                    x=x1,
                    y=y1,
                    w=w,
                    h=h,
                    confidence=conf,
                )
            )

        blocks.sort(key=lambda b: (b.y // 16, b.x))
        return blocks
