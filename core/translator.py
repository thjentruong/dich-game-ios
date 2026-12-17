from __future__ import annotations

import io
import json
import re
import time
from typing import Dict, List, Optional, Tuple

from google import genai
from google.genai import types
from PIL import Image

from core.config import LANGUAGE_MAP
from core.models import TranslatedBlock


def _extract_json_block(raw_text: str) -> str:
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


DEFAULT_FALLBACK_MODELS: List[str] = [
    "gemini-2.5-flash",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-flash-latest",
    "gemini-flash-lite-latest",
]


def _is_retryable_error(exc: Exception) -> bool:
    msg = str(exc).upper()
    return any(code in msg for code in ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED", "OVERLOADED", "HIGH DEMAND"))


def _is_model_unavailable_error(exc: Exception) -> bool:
    msg = str(exc).upper()
    return _is_retryable_error(exc) or "404" in msg or "NOT_FOUND" in msg


class GeminiTranslator:
    """
    Google AI Studio (Gemini API) translator optimized for game UIs:
    - Batches all unseen strings on a screen into ONE single API request.
    - Uses structured JSON output with numeric IDs for 100% reliable alignment.
    - Automatic retry + seamless fallback to healthy models on 503/429 high-demand spikes.
    - Keeps translations concise for buttons/menus and preserves all numbers/units.
    - Also supports Gemini Vision direct OCR+Translation for stylized fonts.
    """

    def __init__(self, api_key: str, model_name: str = "gemini-3.5-flash-lite") -> None:
        self.api_key = api_key.strip()
        self.model_name = model_name.strip() or "gemini-3.5-flash-lite"
        self.last_used_model: str = self.model_name
        self.fallback_models: List[str] = list(DEFAULT_FALLBACK_MODELS)
        self._client: Optional[genai.Client] = None
        if self.api_key:
            self._client = genai.Client(api_key=self.api_key)

    def configure(self, api_key: str, model_name: str) -> None:
        new_key = api_key.strip()
        new_model = model_name.strip() or "gemini-3.5-flash-lite"
        if new_key != self.api_key:
            self.api_key = new_key
            self._client = genai.Client(api_key=self.api_key) if self.api_key else None
        self.model_name = new_model

    def set_available_models(self, models: List[str]) -> None:
        """Use the account's live fast models as fallback candidates when 503 occurs."""
        fast = [m for m in models if "flash" in m.lower() and "image" not in m.lower()]
        merged: List[str] = []
        for m in fast + DEFAULT_FALLBACK_MODELS:
            if m not in merged:
                merged.append(m)
        self.fallback_models = merged[:8]

    def _candidate_models(self) -> List[str]:
        candidates = [self.model_name]
        for fb in self.fallback_models:
            if fb not in candidates:
                candidates.append(fb)
        return candidates[:4]

    def _generate_with_fallback(self, contents, config: types.GenerateContentConfig):
        """Call generate_content with quick retry + automatic model fallback on 503/429/404."""
        last_exc: Optional[Exception] = None
        candidates = self._candidate_models()
        for idx, model in enumerate(candidates):
            # Try primary model twice (with a brief 0.7s backoff on 503), fallbacks once
            attempts = 2 if idx == 0 else 1
            for attempt in range(attempts):
                try:
                    resp = self._client.models.generate_content(
                        model=model,
                        contents=contents,
                        config=config,
                    )
                    self.last_used_model = model
                    return resp
                except Exception as exc:
                    last_exc = exc
                    if not _is_model_unavailable_error(exc):
                        raise
                    if attempt + 1 < attempts and _is_retryable_error(exc):
                        time.sleep(0.7)
                    else:
                        break
        assert last_exc is not None
        raise last_exc

    @property
    def is_ready(self) -> bool:
        return self._client is not None and bool(self.api_key)

    def list_available_models(self) -> Tuple[bool, List[str], str]:
        """Fetch live generateContent-capable Gemini models for this API key."""
        if not self.is_ready:
            return False, [], "Chưa nhập Google AI Studio API Key."
        try:
            names: List[str] = []
            for m in self._client.models.list():
                name = getattr(m, "name", "") or ""
                if name.startswith("models/"):
                    name = name[len("models/"):]
                if not name or "gemini" not in name.lower():
                    continue
                if any(
                    skip in name.lower()
                    for skip in ("embedding", "aqa", "imagen", "veo", "tts", "audio", "robotics", "computer-use", "deep-research")
                ):
                    continue
                actions = getattr(m, "supported_actions", None) or getattr(m, "supported_generation_methods", None)
                if actions and not any("generate" in str(a).lower() for a in actions):
                    continue
                names.append(name)
            # Prioritize flash / flash-lite models at the top
            names = sorted(
                set(names),
                key=lambda s: (
                    0 if ("2.5-flash" == s.replace("gemini-", "") or "flash-latest" in s) else
                    (1 if "flash-lite" in s else (2 if "flash" in s else 3)),
                    s,
                ),
            )
            self.set_available_models(names)
            return True, names, f"Đã tải {len(names)} model khả dụng từ tài khoản của bạn."
        except Exception as exc:
            return False, [], f"Không thể tải danh sách model: {exc}"

    def test_connection(self) -> Tuple[bool, str]:
        """Quick check that the Google AI Studio API key & selected model work (with 503 fallback)."""
        if not self.is_ready:
            return False, "Chưa nhập Google AI Studio API Key."
        try:
            resp = self._generate_with_fallback(
                contents='Reply with JSON: {"ok": true}',
                config=types.GenerateContentConfig(
                    temperature=0.0,
                    response_mime_type="application/json",
                ),
            )
            if resp and resp.text:
                if self.last_used_model != self.model_name:
                    return (
                        True,
                        f"Key hợp lệ! Model {self.model_name} đang quá tải (503), "
                        f"app đã tự chuyển dự phòng sang {self.last_used_model} thành công!",
                    )
                return True, f"Kết nối thành công tới {self.last_used_model}!"
            return False, "API không trả về dữ liệu."
        except Exception as exc:
            return False, f"Lỗi kết nối API: {exc}"

    def translate_batch(
        self,
        texts: List[str],
        source_lang: str = "en",
        target_lang: str = "vi",
        game_context: str = "",
        glossary: Optional[Dict[str, str]] = None,
    ) -> Dict[str, str]:
        """
        Translate a list of unique unseen strings in a single Gemini API call.
        Returns dict mapping exact original string -> translated string.
        """
        if not texts:
            return {}
        if not self.is_ready:
            raise RuntimeError("Chưa cấu hình Google AI Studio API Key.")

        # Deduplicate while preserving order
        unique_texts: List[str] = []
        seen = set()
        for t in texts:
            if t not in seen:
                seen.add(t)
                unique_texts.append(t)

        src_name = LANGUAGE_MAP.get(source_lang, ("Auto-detect", "Auto-detect"))[1]
        tgt_name = LANGUAGE_MAP.get(target_lang, ("Vietnamese", "Vietnamese"))[1]

        lang_rule = (
            f"Detect the source language automatically and translate every item into natural {tgt_name}."
            if source_lang == "auto"
            else f"Translate every item from {src_name} into natural {tgt_name}."
        )

        glossary_section = ""
        if glossary:
            pairs = "\n".join(f"- {k} => {v}" for k, v in list(glossary.items())[:50])
            glossary_section = f"\nUse these fixed game glossary terms when applicable:\n{pairs}\n"

        context_section = f"\nGame context: {game_context.strip()}\n" if game_context.strip() else ""

        system_instruction = (
            "You are a fast, concise video game localization translator.\n"
            f"{lang_rule}\n"
            "Rules:\n"
            "1. Keep UI labels, menu buttons, and stats CONCISE so they fit cleanly over game buttons.\n"
            "2. Preserve ALL numbers, percentages, levels, symbols, and currency formatting EXACTLY "
            "(e.g., 'Attack +150' -> 'Tấn công +150', 'Lv.12' -> 'Cấp 12' or 'Lv.12').\n"
            "3. Keep proper nouns or universally known game terms (HP, MP, EXP, VIP, FPS) natural.\n"
            "4. If an item is already in the target language or is untranslatable noise, keep it as-is.\n"
            "5. Return ONLY valid JSON matching the schema: "
            '{"translations": [{"id": 0, "translated": "..."}]}.\n'
            f"{context_section}{glossary_section}"
        )

        payload_items = [{"id": i, "source": t} for i, t in enumerate(unique_texts)]
        user_prompt = json.dumps({"items": payload_items}, ensure_ascii=False)

        response = self._generate_with_fallback(
            contents=user_prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                temperature=0.1,
                response_mime_type="application/json",
            ),
        )

        raw = _extract_json_block(response.text or "")
        data = json.loads(raw)

        items = data.get("translations", []) if isinstance(data, dict) else data
        results: Dict[str, str] = {}
        for entry in items:
            if not isinstance(entry, dict):
                continue
            idx = entry.get("id")
            translated = entry.get("translated")
            if isinstance(idx, int) and 0 <= idx < len(unique_texts) and isinstance(translated, str):
                cleaned = translated.strip()
                if cleaned:
                    results[unique_texts[idx]] = cleaned
        return results

    def ocr_and_translate_image(
        self,
        pil_image: Image.Image,
        source_lang: str = "en",
        target_lang: str = "vi",
        game_context: str = "",
    ) -> List[TranslatedBlock]:
        """
        Optional Gemini Vision mode: detects stylized/artistic game text AND translates
        in one multimodal call, returning pixel bounding boxes relative to pil_image.
        """
        if not self.is_ready:
            raise RuntimeError("Chưa cấu hình Google AI Studio API Key.")

        img_w, img_h = pil_image.size
        # Downscale very large images to save bandwidth & latency while preserving bbox ratios
        send_img = pil_image
        max_dim = 1280
        if max(img_w, img_h) > max_dim:
            scale = max_dim / max(img_w, img_h)
            send_img = pil_image.resize((int(img_w * scale), int(img_h * scale)), Image.Resampling.LANCZOS)

        buf = io.BytesIO()
        send_img.convert("RGB").save(buf, format="JPEG", quality=85)
        img_bytes = buf.getvalue()

        src_name = LANGUAGE_MAP.get(source_lang, ("Auto-detect", "Auto-detect"))[1]
        tgt_name = LANGUAGE_MAP.get(target_lang, ("Vietnamese", "Vietnamese"))[1]
        lang_rule = (
            f"Detect all readable game UI text and translate into natural {tgt_name}."
            if source_lang == "auto"
            else f"Detect all readable {src_name} game UI text and translate into natural {tgt_name}."
        )

        prompt = (
            f"{lang_rule}\n"
            f"Context: {game_context or 'Video game screen'}\n"
            "Return ONLY valid JSON with key 'blocks', where each item has:\n"
            '- "source": exact original text seen on screen\n'
            '- "translated": concise natural translation preserving all numbers\n'
            '- "box_2d": [ymin, xmin, ymax, xmax] normalized from 0 to 1000\n'
            "Skip pure numbers, icons, and watermarks."
        )

        response = self._generate_with_fallback(
            contents=[
                types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"),
                prompt,
            ],
            config=types.GenerateContentConfig(
                temperature=0.1,
                response_mime_type="application/json",
            ),
        )

        raw = _extract_json_block(response.text or "")
        data = json.loads(raw)
        raw_blocks = data.get("blocks", []) if isinstance(data, dict) else []

        results: List[TranslatedBlock] = []
        for b in raw_blocks:
            if not isinstance(b, dict):
                continue
            src = str(b.get("source", "")).strip()
            tgt = str(b.get("translated", "")).strip()
            box = b.get("box_2d")
            if not src or not tgt or not isinstance(box, list) or len(box) != 4:
                continue
            try:
                ymin, xmin, ymax, xmax = [float(v) for v in box]
                x = max(0, int(xmin / 1000.0 * img_w))
                y = max(0, int(ymin / 1000.0 * img_h))
                x2 = min(img_w, int(xmax / 1000.0 * img_w))
                y2 = min(img_h, int(ymax / 1000.0 * img_h))
                w = max(12, x2 - x)
                h = max(12, y2 - y)
                results.append(
                    TranslatedBlock(
                        source_text=src,
                        translated_text=tgt,
                        x=x,
                        y=y,
                        w=w,
                        h=h,
                        from_cache=False,
                        match_type="api",
                        confidence=0.95,
                    )
                )
            except (TypeError, ValueError):
                continue
        return results
