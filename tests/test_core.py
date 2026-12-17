from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from core.cache import (
    TranslationCache,
    extract_number_template,
    is_translatable_text,
    normalize_text,
)
from core.capture import compute_dhash, hamming_distance
from core.models import TranslatedBlock
from core.ocr import RapidOCREngine
from core.tracker import BlockTracker, make_tracking_gray


class TestSmartTranslationCache(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "test_cache.db"
        self.cache = TranslationCache(self.db_path)

    def tearDown(self) -> None:
        self.cache.close()
        self._tmp.cleanup()

    def test_exact_match_and_case_normalization(self) -> None:
        self.cache.put_batch(
            {"Settings": "Cài đặt", "Start Game": "Bắt đầu"},
            game_profile="rpg_test",
            source_lang="en",
            target_lang="vi",
        )
        res = self.cache.lookup("  SETTINGS  ", "rpg_test", "en", "vi")
        self.assertIsNotNone(res)
        self.assertEqual(res.translated_text, "Cài đặt")
        self.assertEqual(res.match_type, "exact")

    def test_dynamic_number_template_cache(self) -> None:
        """
        First time seeing 'Attack +150 (Lv.12)' -> translated & cached.
        Next time seeing 'Attack +980 (Lv.45)' -> hits template cache with ZERO API calls!
        """
        self.cache.put_batch(
            {"Attack +150 (Lv.12)": "Tấn công +150 (Cấp 12)"},
            game_profile="rpg_test",
            source_lang="en",
            target_lang="vi",
        )
        res = self.cache.lookup("Attack +980 (Lv.45)", "rpg_test", "en", "vi")
        self.assertIsNotNone(res)
        self.assertEqual(res.match_type, "template")
        self.assertEqual(res.translated_text, "Tấn công +980 (Cấp 45)")

    def test_fuzzy_match_handles_ocr_jitter(self) -> None:
        self.cache.put_batch(
            {"Inventory Management": "Quản lý hành trang"},
            game_profile="rpg_test",
            source_lang="en",
            target_lang="vi",
        )
        # Simulated OCR typo: '1' instead of 'I'
        res = self.cache.lookup("1nventory Management", "rpg_test", "en", "vi", fuzzy_threshold=0.88)
        self.assertIsNotNone(res)
        self.assertEqual(res.match_type, "fuzzy")
        self.assertEqual(res.translated_text, "Quản lý hành trang")

    def test_short_strings_do_not_false_fuzzy_match(self) -> None:
        self.cache.put_batch({"Play": "Chơi"}, "rpg_test", "en", "vi")
        self.assertIsNone(self.cache.lookup("Clay", "rpg_test", "en", "vi"))

    def test_screen_dhash_menu_cache_and_manual_override(self) -> None:
        self.cache.put_batch({"Audio": "Âm thanh", "Graphics": "Đồ họa"}, "rpg_test", "en", "vi")
        blocks = [
            TranslatedBlock("Audio", "Âm thanh", 10, 10, 80, 24, from_cache=False, match_type="api"),
            TranslatedBlock("Graphics", "Đồ họa", 10, 44, 100, 24, from_cache=False, match_type="api"),
        ]
        menu_hash = 0x123456789ABCDEF0
        self.cache.put_screen(menu_hash, blocks, "rpg_test", "en", "vi")

        # Simulate slight 1-bit brightness shift on returning to the same menu
        revisited = self.cache.lookup_screen(menu_hash ^ 1, "rpg_test", "en", "vi", max_hamming=3)
        self.assertIsNotNone(revisited)
        self.assertEqual(len(revisited), 2)
        self.assertEqual(revisited[0].translated_text, "Âm thanh")
        self.assertEqual(revisited[0].match_type, "screen")

        # User manually edits "Audio" -> "Nhạc & Tiếng"
        entries = self.cache.list_entries("rpg_test", "en", "vi", search="Audio")
        self.assertEqual(len(entries), 1)
        self.cache.update_entry(entries[0].id, "Nhạc & Tiếng")

        # Revisiting screen reflects manual edit immediately
        revisited_after_edit = self.cache.lookup_screen(menu_hash, "rpg_test", "en", "vi")
        self.assertEqual(revisited_after_edit[0].translated_text, "Nhạc & Tiếng")

    def test_json_export_and_import_for_ios(self) -> None:
        self.cache.put_batch(
            {"New Game": "Trò chơi mới", "Continue": "Tiếp tục"},
            game_profile="export_game",
            source_lang="en",
            target_lang="vi",
        )
        export_file = Path(self._tmp.name) / "ios_export.json"
        exported = self.cache.export_json(export_file, game_profile="export_game")
        self.assertEqual(exported, 2)

        # Load into a brand-new DB simulating import on iOS
        db2_path = Path(self._tmp.name) / "ios_db.db"
        cache2 = TranslationCache(db2_path)
        try:
            imported = cache2.import_json(export_file)
            self.assertEqual(imported, 2)
            res = cache2.lookup("Continue", "export_game", "en", "vi")
            self.assertIsNotNone(res)
            self.assertEqual(res.translated_text, "Tiếp tục")
        finally:
            cache2.close()

    def test_filter_non_translatable(self) -> None:
        self.assertFalse(is_translatable_text("12345"))
        self.assertFalse(is_translatable_text("99.5%"))
        self.assertFalse(is_translatable_text("x"))
        self.assertTrue(is_translatable_text("HP"))
        self.assertTrue(is_translatable_text("設定"))


class TestOCRAndDHashEndToEnd(unittest.TestCase):
    def test_synthetic_game_menu_ocr_and_dhash(self) -> None:
        img = Image.new("RGB", (460, 220), color=(18, 24, 38))
        draw = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype("arial.ttf", 28)
        except Exception:
            font = ImageFont.load_default()

        draw.text((30, 30), "START GAME", fill=(255, 255, 255), font=font)
        draw.text((30, 95), "SETTINGS", fill=(255, 255, 255), font=font)
        draw.text((30, 155), "EXIT", fill=(255, 255, 255), font=font)

        h1 = compute_dhash(img)
        h2 = compute_dhash(img.copy())
        self.assertEqual(hamming_distance(h1, h2), 0)

        ocr = RapidOCREngine()
        blocks = ocr.detect(img, min_confidence=0.4)
        detected_texts = [normalize_text(b.text) for b in blocks]
        self.assertTrue(
            any("start" in t for t in detected_texts),
            f"Expected 'START GAME' in OCR output, got: {detected_texts}",
        )
        self.assertTrue(
            any("setting" in t for t in detected_texts),
            f"Expected 'SETTINGS' in OCR output, got: {detected_texts}",
        )

    def test_block_tracker_follows_scroll_and_keeps_hud_fixed(self) -> None:
        """
        Simulate a game screen where:
          - Top HUD 'GOLD: 500' stays stationary
          - Scrollable list item 'QUEST REWARD' scrolls UP by 36px and RIGHT by 20px
        Verify the tracker moves 'QUEST REWARD' smoothly while keeping 'GOLD: 500' locked!
        """
        import numpy as np

        def render_frame(scroll_dx: int, scroll_dy: int, hide_quest: bool = False) -> np.ndarray:
            img = Image.new("RGBA", (640, 360), color=(20, 26, 40, 255))
            draw = ImageDraw.Draw(img)
            try:
                font = ImageFont.truetype("arial.ttf", 24)
            except Exception:
                font = ImageFont.load_default()
            # Stationary HUD
            draw.text((24, 20), "GOLD: 500", fill=(255, 220, 80, 255), font=font)
            # Scrollable content
            if not hide_quest:
                draw.text((80 + scroll_dx, 180 + scroll_dy), "QUEST REWARD", fill=(255, 255, 255, 255), font=font)
            arr = np.asarray(img)
            # RGBA -> BGRA
            return arr[:, :, [2, 1, 0, 3]].copy()

        f1 = render_frame(0, 0)
        g1, s1 = make_tracking_gray(f1, max_width=800)

        blocks = [
            TranslatedBlock("GOLD: 500", "VÀNG: 500", 24, 20, 140, 30, True, "exact"),
            TranslatedBlock("QUEST REWARD", "THƯỞNG NHIỆM VỤ", 80, 180, 200, 30, True, "exact"),
        ]
        tracker = BlockTracker()
        tracker.anchor_blocks(blocks, g1, s1)

        # Scroll content UP by 36px and RIGHT by 20px
        f2 = render_frame(scroll_dx=20, scroll_dy=-36)
        g2, s2 = make_tracking_gray(f2, max_width=800)
        res = tracker.update(g2, s2)

        self.assertTrue(res.moved)
        self.assertEqual(len(res.blocks), 2)
        hud = next(b for b in res.blocks if b.source_text == "GOLD: 500")
        quest = next(b for b in res.blocks if b.source_text == "QUEST REWARD")

        # HUD stayed locked within +-2px
        self.assertLessEqual(abs(hud.x - 24), 2)
        self.assertLessEqual(abs(hud.y - 20), 2)
        # Quest item glided right to (100, 144) within +-3px!
        self.assertLessEqual(abs(quest.x - 100), 3, f"Expected x~100, got {quest.x}")
        self.assertLessEqual(abs(quest.y - 144), 3, f"Expected y~144, got {quest.y}")

        # Now close the quest panel -> quest box vanishes after 2 ticks!
        f3 = render_frame(0, 0, hide_quest=True)
        g3, s3 = make_tracking_gray(f3, max_width=800)
        tracker.update(g3, s3)
        res_closed = tracker.update(g3, s3)
        remaining_sources = [b.source_text for b in res_closed.blocks]
        self.assertIn("GOLD: 500", remaining_sources)
        self.assertNotIn("QUEST REWARD", remaining_sources)


if __name__ == "__main__":
    unittest.main()
