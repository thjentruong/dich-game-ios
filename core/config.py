from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from core.models import ScreenRegion

# Supported languages: (code, display_name, english_name_for_prompt)
SUPPORTED_LANGUAGES: List[Tuple[str, str, str]] = [
    ("auto", "Tự động nhận diện (Auto)", "Auto-detect"),
    ("en", "Tiếng Anh (English)", "English"),
    ("vi", "Tiếng Việt (Vietnamese)", "Vietnamese"),
    ("zh", "Tiếng Trung Giản thể (简体中文)", "Simplified Chinese"),
    ("zh-TW", "Tiếng Trung Phồn thể (繁體中文)", "Traditional Chinese"),
    ("ja", "Tiếng Nhật (日本語)", "Japanese"),
    ("ko", "Tiếng Hàn (한국어)", "Korean"),
    ("th", "Tiếng Thái (ไทย)", "Thai"),
    ("id", "Tiếng Indonesia", "Indonesian"),
    ("fr", "Tiếng Pháp (Français)", "French"),
    ("de", "Tiếng Đức (Deutsch)", "German"),
    ("es", "Tiếng Tây Ban Nha (Español)", "Spanish"),
    ("ru", "Tiếng Nga (Русский)", "Russian"),
]

LANGUAGE_MAP: Dict[str, Tuple[str, str]] = {
    code: (display, eng) for code, display, eng in SUPPORTED_LANGUAGES
}

RECOMMENDED_MODELS: List[str] = [
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.5-pro",
    "gemini-2.5-flash",
]

DEFAULT_APP_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = DEFAULT_APP_DIR / "data"
CONFIG_PATH = DATA_DIR / "config.json"
CACHE_DB_PATH = DATA_DIR / "translations_cache.db"


@dataclass
class AppConfig:
    api_key: str = ""
    model_name: str = "gemini-3.5-flash-lite"
    source_lang: str = "en"   # Default: English -> Vietnamese
    target_lang: str = "vi"
    game_profile: str = "default_game"
    game_context: str = "Game UI, menu, skill descriptions, items, and dialogue."
    overlay_mode: str = "direct"  # "direct" (overlay on game) | "pip" (iOS PiP simulator)
    ocr_engine: str = "rapidocr"  # "rapidocr" | "gemini_vision"
    fullscreen_mode: bool = True  # Default: translate entire screen without manual crop
    enable_motion_tracking: bool = True  # Smoothly track text boxes while scrolling/swiping
    scan_interval_ms: int = 400
    frame_diff_threshold: int = 4  # Hamming distance on 64-bit dHash
    min_ocr_confidence: float = 0.55
    fuzzy_threshold: float = 0.88
    overlay_opacity: float = 0.88
    overlay_font_size: int = 12
    capture_region: Optional[dict] = None  # {"left": ..., "top": ..., "width": ..., "height": ...}
    glossary: Dict[str, str] = field(default_factory=dict)

    def get_region(self) -> Optional[ScreenRegion]:
        if not self.capture_region:
            return None
        try:
            r = ScreenRegion(
                left=int(self.capture_region["left"]),
                top=int(self.capture_region["top"]),
                width=int(self.capture_region["width"]),
                height=int(self.capture_region["height"]),
                dpr=float(self.capture_region.get("dpr", 1.0)),
            )
            return r if r.is_valid() else None
        except (KeyError, TypeError, ValueError):
            return None

    def set_region(self, region: ScreenRegion) -> None:
        self.capture_region = {
            "left": region.left,
            "top": region.top,
            "width": region.width,
            "height": region.height,
            "dpr": region.dpr,
        }

    def source_lang_prompt_name(self) -> str:
        return LANGUAGE_MAP.get(self.source_lang, ("English", "English"))[1]

    def target_lang_prompt_name(self) -> str:
        return LANGUAGE_MAP.get(self.target_lang, ("Vietnamese", "Vietnamese"))[1]

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "AppConfig":
        cfg = cls()
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                valid_fields = {f for f in cls.__dataclass_fields__}
                filtered = {k: v for k, v in raw.items() if k in valid_fields}
                cfg = cls(**filtered)
            except Exception:
                pass
        # Migrate deprecated default model automatically
        if cfg.model_name in ("gemini-2.5-flash-lite", "gemini-2.0-flash", ""):
            cfg.model_name = "gemini-3.5-flash-lite"
        # Allow environment variable fallback for GEMINI_API_KEY
        if not cfg.api_key:
            cfg.api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        return cfg

    def save(self, path: Path = CONFIG_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(asdict(self), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
