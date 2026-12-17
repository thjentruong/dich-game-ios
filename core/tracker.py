from __future__ import annotations

from dataclasses import dataclass, replace
from typing import List, Optional, Tuple

import cv2
import numpy as np

from core.models import TranslatedBlock


@dataclass
class _TrackedItem:
    block: TranslatedBlock
    template: np.ndarray  # grayscale patch in tracking-frame coordinates
    tx: float             # current x in tracking-frame coordinates
    ty: float             # current y in tracking-frame coordinates
    tw: int               # template width in tracking-frame coordinates
    th: int               # template height in tracking-frame coordinates
    anchor_x: float       # x at time of last OCR anchor
    anchor_y: float       # y at time of last OCR anchor
    missed_frames: int = 0


@dataclass
class TrackUpdateResult:
    blocks: List[TranslatedBlock]
    moved: bool
    lost_any: bool
    max_displacement_px: float
    scene_changed: bool


def make_tracking_gray(bgra: np.ndarray, max_width: int = 800) -> Tuple[np.ndarray, float]:
    """
    Convert captured BGRA frame to a compact grayscale image for ~20-30 FPS tracking.
    Returns (gray_uint8, scale_factor).
    """
    h, w = bgra.shape[:2]
    scale = min(1.0, float(max_width) / float(max(1, w)))
    if scale < 1.0:
        new_w = max(16, int(round(w * scale)))
        new_h = max(16, int(round(h * scale)))
        # Fast stride pre-subsample when scale <= 0.5 avoids copying 5MP buffers
        if scale <= 0.5:
            step = max(2, int(1.0 / (scale * 1.5)))
            sub = bgra[::step, ::step, :3]
            small_bgr = cv2.resize(sub, (new_w, new_h), interpolation=cv2.INTER_AREA)
        else:
            small_bgr = cv2.resize(bgra[:, :, :3], (new_w, new_h), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(small_bgr, cv2.COLOR_BGR2GRAY)
    else:
        gray = cv2.cvtColor(bgra, cv2.COLOR_BGRA2GRAY)
    return gray, scale


class BlockTracker:
    """
    Real-time hybrid visual tracker so translated boxes smoothly glide along when the user
    scrolls a list, pans a map, or swipes left/right/up/down in a game — while keeping
    stationary HUD buttons locked in place and immediately removing closed-menu boxes.
    """

    def __init__(
        self,
        match_threshold: float = 0.62,
        search_radius_px: int = 44,
    ) -> None:
        self.match_threshold = match_threshold
        self.search_radius_px = search_radius_px
        self._items: List[_TrackedItem] = []
        self._scale: float = 1.0
        self._prev_small_f32: Optional[np.ndarray] = None
        self._hann: Optional[np.ndarray] = None
        self._last_gray_shape: Tuple[int, int] = (0, 0)

    def clear(self) -> None:
        self._items = []
        self._prev_small_f32 = None

    @property
    def has_items(self) -> bool:
        return bool(self._items)

    def _estimate_global_shift(self, gray: np.ndarray) -> Tuple[float, float, float]:
        """Fast FFT phase correlation (~1.5ms) giving global scroll/swipe hint (dx, dy, response)."""
        small_w, small_h = 240, 135
        cur_f32 = cv2.resize(gray, (small_w, small_h), interpolation=cv2.INTER_AREA).astype(np.float32)

        if self._hann is None:
            self._hann = cv2.createHanningWindow((small_w, small_h), cv2.CV_32F)

        if self._prev_small_f32 is None or self._prev_small_f32.shape != cur_f32.shape:
            self._prev_small_f32 = cur_f32
            return 0.0, 0.0, 1.0

        # phaseCorrelate(src1, src2) returns shift to move src1 -> src2
        (shift_x, shift_y), response = cv2.phaseCorrelate(self._prev_small_f32, cur_f32, self._hann)
        self._prev_small_f32 = cur_f32

        # Scale shift from (240x135) up to tracking-gray resolution
        gh, gw = gray.shape[:2]
        dx = float(shift_x) * (gw / float(small_w))
        dy = float(shift_y) * (gh / float(small_h))
        return dx, dy, float(response)

    def anchor_blocks(
        self,
        blocks: List[TranslatedBlock],
        gray: np.ndarray,
        scale: float,
    ) -> None:
        """Register fresh OCR-detected blocks and snapshot their visual patches for tracking."""
        self._scale = scale if scale > 0 else 1.0
        gh, gw = gray.shape[:2]
        self._last_gray_shape = (gh, gw)

        # Reset phase correlation reference to this anchored frame
        self._prev_small_f32 = cv2.resize(gray, (240, 135), interpolation=cv2.INTER_AREA).astype(np.float32)

        items: List[_TrackedItem] = []
        for b in blocks:
            tx = max(0, int(round(b.x * self._scale)) - 2)
            ty = max(0, int(round(b.y * self._scale)) - 2)
            tw = max(8, int(round(b.w * self._scale)) + 4)
            th = max(8, int(round(b.h * self._scale)) + 4)

            if tx >= gw - 6 or ty >= gh - 6:
                continue
            x2 = min(gw, tx + tw)
            y2 = min(gh, ty + th)
            tw = x2 - tx
            th = y2 - ty
            if tw < 6 or th < 6:
                continue

            patch = gray[ty:y2, tx:x2].copy()
            # Ensure patch has enough visual texture (std > 3) to track reliably
            if float(patch.std()) < 3.0:
                continue

            items.append(
                _TrackedItem(
                    block=replace(b),
                    template=patch,
                    tx=float(tx),
                    ty=float(ty),
                    tw=tw,
                    th=th,
                    anchor_x=float(tx),
                    anchor_y=float(ty),
                    missed_frames=0,
                )
            )
        self._items = items

    def update_translations(self, updated_blocks: List[TranslatedBlock]) -> List[TranslatedBlock]:
        """
        Update translated text strings (e.g., when async Gemini finishes) WITHOUT resetting
        smooth tracked positions!
        """
        by_src = {b.source_text: b for b in updated_blocks}
        out: List[TranslatedBlock] = []
        for item in self._items:
            fresh = by_src.get(item.block.source_text)
            if fresh is not None:
                item.block.translated_text = fresh.translated_text
                item.block.from_cache = fresh.from_cache
                item.block.match_type = fresh.match_type
            out.append(replace(item.block))
        return out

    def _search_patch(
        self,
        gray: np.ndarray,
        template: np.ndarray,
        center_x: float,
        center_y: float,
        radius: int,
    ) -> Tuple[float, float, float]:
        """Search for template inside a local ROI around (center_x, center_y)."""
        gh, gw = gray.shape[:2]
        th, tw = template.shape[:2]

        rx1 = max(0, int(round(center_x)) - radius)
        ry1 = max(0, int(round(center_y)) - radius)
        rx2 = min(gw, int(round(center_x)) + tw + radius)
        ry2 = min(gh, int(round(center_y)) + th + radius)

        if (rx2 - rx1) < tw or (ry2 - ry1) < th:
            return -1.0, center_x, center_y

        roi = gray[ry1:ry2, rx1:rx2]
        res = cv2.matchTemplate(roi, template, cv2.TM_CCOEFF_NORMED)
        _min_v, max_v, _min_l, max_l = cv2.minMaxLoc(res)
        return float(max_v), float(rx1 + max_l[0]), float(ry1 + max_l[1])

    def update(self, gray: np.ndarray, scale: float) -> TrackUpdateResult:
        """
        Track every active text block onto the new frame.
        Handles:
          - Stationary HUD elements (stay locked)
          - Smooth vertical/horizontal list scrolling & map panning (boxes glide along)
          - Fast swipes (assisted by global phase correlation)
          - Disappeared items / closed menus (removed immediately)
        """
        if not self._items:
            dx, dy, resp = self._estimate_global_shift(gray)
            scene_changed = resp < 0.25 or (abs(dx) + abs(dy) > 12.0)
            return TrackUpdateResult([], moved=False, lost_any=False, max_displacement_px=0.0, scene_changed=scene_changed)

        if gray.shape[:2] != self._last_gray_shape:
            self.clear()
            return TrackUpdateResult([], moved=False, lost_any=True, max_displacement_px=999.0, scene_changed=True)

        global_dx, global_dy, global_resp = self._estimate_global_shift(gray)
        inv_scale = 1.0 / (scale if scale > 0 else 1.0)
        gh, gw = gray.shape[:2]

        has_fast_global_shift = (global_resp >= 0.18) and (abs(global_dx) + abs(global_dy) > 10.0)

        kept: List[_TrackedItem] = []
        out_blocks: List[TranslatedBlock] = []
        moved_any = False
        lost_any = False
        max_disp_full = 0.0

        for item in self._items:
            # Candidate 1: local neighborhood around previous position (handles stationary HUD & normal scroll)
            best_score, best_x, best_y = self._search_patch(
                gray, item.template, item.tx, item.ty, self.search_radius_px
            )

            # Candidate 2: if a fast swipe occurred, also check shifted neighborhood
            if has_fast_global_shift and best_score < 0.85:
                s2, x2, y2 = self._search_patch(
                    gray,
                    item.template,
                    item.tx + global_dx,
                    item.ty + global_dy,
                    self.search_radius_px,
                )
                if s2 > best_score:
                    best_score, best_x, best_y = s2, x2, y2

            if best_score >= self.match_threshold:
                # Ignore tiny 1px noise jitter so text stays rock-steady when nothing moves
                dx_t = best_x - item.tx
                dy_t = best_y - item.ty
                if abs(dx_t) >= 1.0 or abs(dy_t) >= 1.0:
                    item.tx = best_x
                    item.ty = best_y
                    moved_any = True

                item.missed_frames = 0
                # Convert tracking-frame coords back to full physical coords
                new_full_x = max(0, int(round((item.tx + 2) * inv_scale)))
                new_full_y = max(0, int(round((item.ty + 2) * inv_scale)))
                item.block.x = new_full_x
                item.block.y = new_full_y

                disp_full = (abs(item.tx - item.anchor_x) + abs(item.ty - item.anchor_y)) * inv_scale
                if disp_full > max_disp_full:
                    max_disp_full = disp_full

                # Drop if scrolled outside visible bounds
                if item.tx + item.tw > 4 and item.ty + item.th > 4 and item.tx < gw - 4 and item.ty < gh - 4:
                    kept.append(item)
                    out_blocks.append(replace(item.block))
                else:
                    lost_any = True
            else:
                item.missed_frames += 1
                # Drop immediately after 2 missed ticks (~80ms) so closed menus vanish crisply
                if item.missed_frames <= 1:
                    kept.append(item)
                    out_blocks.append(replace(item.block))
                else:
                    lost_any = True

        self._items = kept
        scene_changed = (global_resp < 0.15) or (lost_any and len(kept) == 0)
        return TrackUpdateResult(
            blocks=out_blocks,
            moved=moved_any,
            lost_any=lost_any,
            max_displacement_px=max_disp_full,
            scene_changed=scene_changed,
        )
