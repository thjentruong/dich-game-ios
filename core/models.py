from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Tuple


@dataclass(frozen=True)
class ScreenRegion:
    """Screen capture region in logical screen coordinates + display pixel ratio."""
    left: int
    top: int
    width: int
    height: int
    dpr: float = 1.0

    def is_valid(self) -> bool:
        return self.width >= 20 and self.height >= 20

    def as_mss_monitor(self) -> dict:
        scale = self.dpr if self.dpr > 0 else 1.0
        return {
            "left": int(round(self.left * scale)),
            "top": int(round(self.top * scale)),
            "width": max(1, int(round(self.width * scale))),
            "height": max(1, int(round(self.height * scale))),
        }


@dataclass
class TextBlock:
    """A single OCR-detected text box within the captured region."""
    text: str
    # Bounding box relative to the capture region: (x, y, w, h)
    x: int
    y: int
    w: int
    h: int
    confidence: float = 1.0

    @property
    def rect(self) -> Tuple[int, int, int, int]:
        return (self.x, self.y, self.w, self.h)


@dataclass
class TranslatedBlock:
    """TextBlock enriched with its translation and cache provenance."""
    source_text: str
    translated_text: str
    x: int
    y: int
    w: int
    h: int
    from_cache: bool = False
    match_type: str = "api"  # "exact" | "template" | "fuzzy" | "screen" | "api" | "pending"
    confidence: float = 1.0


@dataclass
class PipelineStats:
    """Live telemetry shown in the control panel."""
    frames_captured: int = 0
    frames_skipped_unchanged: int = 0
    ocr_runs: int = 0
    cache_hits: int = 0
    api_calls: int = 0
    api_strings_translated: int = 0
    last_ocr_ms: float = 0.0
    last_api_ms: float = 0.0
    total_cached_entries: int = 0
    last_error: Optional[str] = None
    active_blocks: int = 0
    pending_count: int = 0
