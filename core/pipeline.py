from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import Callable, List, Optional, Set

import numpy as np

from core.cache import TranslationCache, normalize_text
from core.capture import ScreenCapturer, bgra_to_pil_rgb, compute_dhash_from_gray, hamming_distance
from core.config import AppConfig
from core.models import PipelineStats, ScreenRegion, TextBlock, TranslatedBlock
from core.ocr import RapidOCREngine
from core.tracker import BlockTracker, make_tracking_gray
from core.translator import GeminiTranslator

OnBlocksCallback = Callable[[List[TranslatedBlock]], None]
OnStatsCallback = Callable[[PipelineStats], None]


class TranslationPipeline:
    """
    3-Stage Non-Blocking Real-Time Pipeline:
      1. Fast Tracking Loop (~20 FPS): captures screen & smoothly slides active translated
         boxes along with scrolling, panning, or swiping in the game.
      2. Background OCR Worker: runs RapidOCR / Gemini Vision off the tracking thread so
         tracking never stutters, then re-anchors blocks to the latest scrolled position.
      3. Async Gemini Batch Worker: translates ONLY unseen strings, saves to SQLite cache,
         and updates tracked blocks in-place.
    """

    def __init__(
        self,
        config: AppConfig,
        cache: TranslationCache,
        translator: GeminiTranslator,
        ocr_engine: Optional[RapidOCREngine] = None,
        on_blocks: Optional[OnBlocksCallback] = None,
        on_stats: Optional[OnStatsCallback] = None,
    ) -> None:
        self.config = config
        self.cache = cache
        self.translator = translator
        self.ocr_engine = ocr_engine or RapidOCREngine()
        self.on_blocks = on_blocks
        self.on_stats = on_stats

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._ocr_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ocr-worker")
        self._api_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="gemini-api")

        self._lock = threading.RLock()
        self._tracker = BlockTracker()
        self._stats = PipelineStats()

        self._last_tick_hash: Optional[int] = None
        self._last_ocr_hash: Optional[int] = None
        self._last_ocr_time: float = 0.0
        self._last_motion_time: float = 0.0
        self._needs_settle_ocr: bool = False
        self._ocr_busy: bool = False

        self._latest_gray: Optional[np.ndarray] = None
        self._latest_scale: float = 1.0
        self._last_blocks: List[TextBlock] = []
        self._last_frame_hash_for_screen_cache: Optional[int] = None
        self._in_flight_keys: Set[str] = set()
        self._force_rescan: bool = False

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def get_stats(self) -> PipelineStats:
        with self._lock:
            self._stats.total_cached_entries = self.cache.count_entries(
                self.config.game_profile,
                self.config.source_lang,
                self.config.target_lang,
            )
            return replace(self._stats)

    def trigger_rescan(self) -> None:
        """Force the next cycle to re-run OCR even if the screen hasn't changed."""
        with self._lock:
            self._force_rescan = True

    def start(self) -> None:
        if self.is_running:
            return
        region = self.config.get_region()
        if region is None:
            raise ValueError("Chưa xác định được vùng màn hình cần dịch.")
        self._stop_event.clear()
        with self._lock:
            self._tracker.clear()
            self._last_tick_hash = None
            self._last_ocr_hash = None
            self._last_ocr_time = 0.0
            self._last_motion_time = 0.0
            self._needs_settle_ocr = False
            self._ocr_busy = False
            self._latest_gray = None
            self._last_blocks = []
            self._stats.last_error = None
            self._force_rescan = True
        self._thread = threading.Thread(target=self._run_loop, name="translator-tracker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.5)
            self._thread = None
        with self._lock:
            self._tracker.clear()

    def shutdown(self) -> None:
        self.stop()
        self._ocr_pool.shutdown(wait=False, cancel_futures=True)
        self._api_pool.shutdown(wait=False, cancel_futures=True)

    def _emit_blocks(self, blocks: List[TranslatedBlock]) -> None:
        with self._lock:
            self._stats.active_blocks = len(blocks)
            self._stats.pending_count = sum(1 for b in blocks if b.match_type == "pending")
        if self.on_blocks:
            self.on_blocks(blocks)
        self._emit_stats()

    def _emit_stats(self) -> None:
        if self.on_stats:
            self.on_stats(self.get_stats())

    def _run_loop(self) -> None:
        capturer = ScreenCapturer()
        last_stats_emit = 0.0
        try:
            while not self._stop_event.is_set():
                tick_start = time.perf_counter()
                try:
                    self._process_tracking_tick(capturer)
                except Exception as exc:
                    with self._lock:
                        self._stats.last_error = str(exc)
                    self._emit_stats()

                now = time.perf_counter()
                if now - last_stats_emit >= 0.5:
                    self._emit_stats()
                    last_stats_emit = now

                # Target ~20 FPS tracking cadence (50ms) when active; gentle sleep otherwise
                elapsed_ms = (now - tick_start) * 1000.0
                target_tick_ms = 45.0 if self.config.enable_motion_tracking else float(self.config.scan_interval_ms)
                sleep_ms = max(12.0, target_tick_ms - elapsed_ms)
                self._stop_event.wait(sleep_ms / 1000.0)
        finally:
            capturer.close()

    def _process_tracking_tick(self, capturer: ScreenCapturer) -> None:
        region: Optional[ScreenRegion] = self.config.get_region()
        if region is None or not region.is_valid():
            return

        bgra = capturer.grab_bgra(region)
        gray, track_scale = make_tracking_gray(bgra, max_width=800)
        frame_hash = compute_dhash_from_gray(gray)
        now = time.perf_counter()

        with self._lock:
            self._stats.frames_captured += 1
            self._latest_gray = gray
            self._latest_scale = track_scale
            force = self._force_rescan
            self._force_rescan = False
            prev_tick_hash = self._last_tick_hash
            self._last_tick_hash = frame_hash
            ocr_busy = self._ocr_busy
            last_ocr_hash = self._last_ocr_hash
            last_ocr_time = self._last_ocr_time
            needs_settle = self._needs_settle_ocr
            last_motion_time = self._last_motion_time

        # Determine if frame visually changed since the previous 45ms tick
        tick_changed = force or prev_tick_hash is None or (hamming_distance(frame_hash, prev_tick_hash) > 0)

        should_run_ocr = False

        if tick_changed and self.config.enable_motion_tracking:
            with self._lock:
                track_res = self._tracker.update(gray, track_scale)
            if track_res.moved or track_res.lost_any:
                with self._lock:
                    self._last_motion_time = now
                    self._needs_settle_ocr = True
                self._emit_blocks(track_res.blocks)

            # Trigger OCR immediately if menu closed / scene cut / scrolled far enough to reveal new items
            if track_res.scene_changed or track_res.lost_any or track_res.max_displacement_px >= 65.0:
                should_run_ocr = True
        elif not tick_changed:
            with self._lock:
                self._stats.frames_skipped_unchanged += 1
            # If scrolling just stopped for >= 160ms, run one clean OCR pass to pick up new items
            if needs_settle and (now - last_motion_time) >= 0.16:
                should_run_ocr = True

        # Check standard frame difference against last OCR snapshot
        min_ocr_gap_s = max(0.20, float(self.config.scan_interval_ms) / 1000.0)
        if force:
            should_run_ocr = True
        elif last_ocr_hash is None:
            should_run_ocr = True
        elif (
            hamming_distance(frame_hash, last_ocr_hash) > self.config.frame_diff_threshold
            and (now - last_ocr_time) >= min_ocr_gap_s
        ):
            should_run_ocr = True

        if not should_run_ocr or ocr_busy:
            return

        # 1. Instant Screen-Level Cache lookup before running OCR!
        if not force:
            cached_screen = self.cache.lookup_screen(
                frame_hash,
                self.config.game_profile,
                self.config.source_lang,
                self.config.target_lang,
                max_hamming=2,
            )
            if cached_screen is not None:
                with self._lock:
                    self._last_ocr_hash = frame_hash
                    self._last_ocr_time = now
                    self._needs_settle_ocr = False
                    self._stats.cache_hits += len(cached_screen)
                    self._stats.last_error = None
                    self._tracker.anchor_blocks(cached_screen, gray, track_scale)
                self._emit_blocks(cached_screen)
                return

        # 2. Dispatch OCR off the tracking loop so scrolling stays buttery smooth!
        with self._lock:
            self._ocr_busy = True
            self._needs_settle_ocr = False
            self._last_ocr_time = now

        self._ocr_pool.submit(
            self._run_ocr_worker,
            bgra,
            gray,
            track_scale,
            frame_hash,
        )

    def _run_ocr_worker(
        self,
        bgra: np.ndarray,
        ocr_gray: np.ndarray,
        track_scale: float,
        frame_hash: int,
    ) -> None:
        try:
            if self._stop_event.is_set():
                return

            if self.config.ocr_engine == "gemini_vision":
                self._handle_gemini_vision_frame(bgra, ocr_gray, track_scale, frame_hash)
                return

            t0 = time.perf_counter()
            detected = self.ocr_engine.detect(bgra, min_confidence=self.config.min_ocr_confidence)
            ocr_ms = (time.perf_counter() - t0) * 1000.0

            if self._stop_event.is_set():
                return

            translated_blocks, unseen_texts = self._resolve_blocks_from_cache(detected)

            with self._lock:
                self._stats.ocr_runs += 1
                self._stats.last_ocr_ms = ocr_ms
                self._last_blocks = detected
                self._last_ocr_hash = frame_hash
                self._last_frame_hash_for_screen_cache = frame_hash
                self._stats.last_error = None

                # Anchor fresh OCR blocks onto ocr_gray, then immediately catch up to latest_gray
                # in case the user kept scrolling WHILE OCR was running!
                self._tracker.anchor_blocks(translated_blocks, ocr_gray, track_scale)
                display_blocks = translated_blocks
                if self.config.enable_motion_tracking and self._latest_gray is not None and self._latest_gray is not ocr_gray:
                    caught_up = self._tracker.update(self._latest_gray, self._latest_scale)
                    if caught_up.blocks or not translated_blocks:
                        display_blocks = caught_up.blocks

            self._emit_blocks(display_blocks)

            if not unseen_texts:
                if translated_blocks:
                    self.cache.put_screen(
                        frame_hash,
                        translated_blocks,
                        self.config.game_profile,
                        self.config.source_lang,
                        self.config.target_lang,
                    )
                return

            to_send: List[str] = []
            with self._lock:
                for txt in unseen_texts:
                    key = normalize_text(txt)
                    if key and key not in self._in_flight_keys:
                        self._in_flight_keys.add(key)
                        to_send.append(txt)

            if to_send:
                self._api_pool.submit(
                    self._translate_batch_async,
                    to_send,
                    frame_hash,
                    self.config.game_profile,
                    self.config.source_lang,
                    self.config.target_lang,
                    self.config.game_context,
                    dict(self.config.glossary),
                )
        except Exception as exc:
            with self._lock:
                self._stats.last_error = f"Lỗi OCR: {exc}"
            self._emit_stats()
        finally:
            with self._lock:
                self._ocr_busy = False

    def _resolve_blocks_from_cache(
        self, blocks: List[TextBlock]
    ) -> tuple[List[TranslatedBlock], List[str]]:
        resolved: List[TranslatedBlock] = []
        unseen: List[str] = []
        hits = 0

        for b in blocks:
            res = self.cache.lookup(
                b.text,
                self.config.game_profile,
                self.config.source_lang,
                self.config.target_lang,
                fuzzy_threshold=self.config.fuzzy_threshold,
            )
            if res is not None:
                hits += 1
                resolved.append(
                    TranslatedBlock(
                        source_text=b.text,
                        translated_text=res.translated_text,
                        x=b.x,
                        y=b.y,
                        w=b.w,
                        h=b.h,
                        from_cache=True,
                        match_type=res.match_type,
                        confidence=b.confidence,
                    )
                )
            else:
                unseen.append(b.text)
                resolved.append(
                    TranslatedBlock(
                        source_text=b.text,
                        translated_text="...",
                        x=b.x,
                        y=b.y,
                        w=b.w,
                        h=b.h,
                        from_cache=False,
                        match_type="pending",
                        confidence=b.confidence,
                    )
                )

        if hits:
            with self._lock:
                self._stats.cache_hits += hits
        return resolved, unseen

    def _translate_batch_async(
        self,
        texts: List[str],
        origin_frame_hash: int,
        profile: str,
        src_lang: str,
        tgt_lang: str,
        game_context: str,
        glossary: dict,
    ) -> None:
        keys = [normalize_text(t) for t in texts]
        try:
            if not self.translator.is_ready:
                with self._lock:
                    self._stats.last_error = "Chưa nhập API Key Google AI Studio (chỉ dùng cache hiện có)."
                self._emit_stats()
                return

            t0 = time.perf_counter()
            translated_map = self.translator.translate_batch(
                texts,
                source_lang=src_lang,
                target_lang=tgt_lang,
                game_context=game_context,
                glossary=glossary,
            )
            api_ms = (time.perf_counter() - t0) * 1000.0

            self.cache.put_batch(translated_map, profile, src_lang, tgt_lang)

            with self._lock:
                self._stats.api_calls += 1
                self._stats.api_strings_translated += len(translated_map)
                self._stats.last_api_ms = api_ms
                self._stats.last_error = None
                current_blocks = list(self._last_blocks)
                current_hash = self._last_frame_hash_for_screen_cache

            if current_blocks and not self._stop_event.is_set():
                updated, still_missing = self._resolve_blocks_from_cache(current_blocks)
                with self._lock:
                    if self._tracker.has_items:
                        # Update text IN-PLACE on smoothly tracked coordinates!
                        live_blocks = self._tracker.update_translations(updated)
                    else:
                        live_blocks = updated
                self._emit_blocks(live_blocks)
                if not still_missing and current_hash == origin_frame_hash:
                    self.cache.put_screen(current_hash, updated, profile, src_lang, tgt_lang)
        except Exception as exc:
            with self._lock:
                self._stats.last_error = f"Lỗi Gemini API: {exc}"
            self._emit_stats()
        finally:
            with self._lock:
                for k in keys:
                    self._in_flight_keys.discard(k)

    def _handle_gemini_vision_frame(
        self,
        bgra: np.ndarray,
        ocr_gray: np.ndarray,
        track_scale: float,
        frame_hash: int,
    ) -> None:
        if not self.translator.is_ready:
            with self._lock:
                self._stats.last_error = "Chế độ Gemini Vision cần API Key Google AI Studio."
            self._emit_stats()
            return

        pil_img = bgra_to_pil_rgb(bgra)
        t0 = time.perf_counter()
        blocks = self.translator.ocr_and_translate_image(
            pil_img,
            source_lang=self.config.source_lang,
            target_lang=self.config.target_lang,
            game_context=self.config.game_context,
        )
        api_ms = (time.perf_counter() - t0) * 1000.0

        pairs = {b.source_text: b.translated_text for b in blocks}
        self.cache.put_batch(
            pairs,
            self.config.game_profile,
            self.config.source_lang,
            self.config.target_lang,
        )
        self.cache.put_screen(
            frame_hash,
            blocks,
            self.config.game_profile,
            self.config.source_lang,
            self.config.target_lang,
        )
        with self._lock:
            self._stats.api_calls += 1
            self._stats.api_strings_translated += len(blocks)
            self._stats.last_api_ms = api_ms
            self._stats.last_error = None
            self._last_ocr_hash = frame_hash
            self._tracker.anchor_blocks(blocks, ocr_gray, track_scale)
            display_blocks = blocks
            if self.config.enable_motion_tracking and self._latest_gray is not None and self._latest_gray is not ocr_gray:
                caught_up = self._tracker.update(self._latest_gray, self._latest_scale)
                if caught_up.blocks or not blocks:
                    display_blocks = caught_up.blocks
        self._emit_blocks(display_blocks)
