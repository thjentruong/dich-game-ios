from __future__ import annotations

import cv2
import mss
import numpy as np
from PIL import Image

from core.models import ScreenRegion


def compute_dhash(image: Image.Image, hash_size: int = 8) -> int:
    """Compute a 64-bit perceptual difference hash (dHash) from a PIL Image."""
    gray = image.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.BILINEAR)
    pixels = np.asarray(gray, dtype=np.int16)
    diff = pixels[:, 1:] > pixels[:, :-1]
    bits = 0
    for val in diff.flatten():
        bits = (bits << 1) | int(bool(val))
    return bits


def compute_dhash_from_gray(gray: np.ndarray, hash_size: int = 8) -> int:
    """Ultra-fast (<0.3ms) 64-bit dHash directly from an OpenCV grayscale array."""
    small = cv2.resize(gray, (hash_size + 1, hash_size), interpolation=cv2.INTER_AREA)
    diff = small[:, 1:].astype(np.int16) > small[:, :-1].astype(np.int16)
    bits = 0
    for val in diff.flatten():
        bits = (bits << 1) | int(bool(val))
    return bits


def hamming_distance(hash_a: int, hash_b: int) -> int:
    return (hash_a ^ hash_b).bit_count()


def bgra_to_pil_rgb(bgra: np.ndarray) -> Image.Image:
    rgb = cv2.cvtColor(bgra, cv2.COLOR_BGRA2RGB)
    return Image.fromarray(rgb)


class ScreenCapturer:
    """Thread-safe wrapper around mss.MSS for fast fullscreen or region capture."""

    def __init__(self) -> None:
        self._sct: mss.MSS | None = None

    def _ensure_sct(self) -> mss.MSS:
        if self._sct is None:
            self._sct = mss.MSS()
        return self._sct

    def grab_bgra(self, region: ScreenRegion) -> np.ndarray:
        """Return a NumPy BGRA (H, W, 4) frame directly with minimal overhead."""
        sct = self._ensure_sct()
        shot = sct.grab(region.as_mss_monitor())
        return np.frombuffer(shot.bgra, dtype=np.uint8).reshape((shot.height, shot.width, 4)).copy()

    def grab(self, region: ScreenRegion) -> Image.Image:
        bgra = self.grab_bgra(region)
        return bgra_to_pil_rgb(bgra)

    def close(self) -> None:
        if self._sct is not None:
            try:
                self._sct.close()
            except Exception:
                pass
            self._sct = None
