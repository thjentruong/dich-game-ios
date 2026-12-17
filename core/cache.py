from __future__ import annotations

import difflib
import json
import re
import sqlite3
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from core.config import CACHE_DB_PATH
from core.models import TranslatedBlock

_WHITESPACE_RE = re.compile(r"\s+")
# Matches numbers like 1,250  3.14  100  05 (keeps separators intact inside each token)
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")


def normalize_text(text: str) -> str:
    """Normalize OCR text into a stable cache key."""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", text)
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = _WHITESPACE_RE.sub(" ", s).strip()
    return s.lower()


def extract_number_template(text: str) -> Tuple[Optional[str], List[str]]:
    """
    Convert dynamic numbers into indexed placeholders {N0}, {N1}, ...
    Returns (normalized_template, extracted_numbers).
    Returns (None, []) if the string has no numbers or is ONLY numbers/punctuation.
    """
    cleaned = _WHITESPACE_RE.sub(" ", unicodedata.normalize("NFKC", text)).strip()
    nums = _NUMBER_RE.findall(cleaned)
    if not nums:
        return None, []

    # Check if there is meaningful non-numeric text (at least 2 letters/CJK chars)
    non_num = _NUMBER_RE.sub("", cleaned)
    alpha_chars = [c for c in non_num if c.isalpha()]
    if len(alpha_chars) < 2:
        return None, []

    idx = 0

    def _repl(_match: re.Match) -> str:
        nonlocal idx
        token = f"{{N{idx}}}"
        idx += 1
        return token

    template = _NUMBER_RE.sub(_repl, cleaned).lower()
    return template, nums


def build_translated_template(translated_text: str, nums: List[str]) -> Optional[str]:
    """
    Replace the same numbers found in source text inside the translated text
    with {N0}, {N1}, ... so future screens with different numbers hit cache!
    """
    if not nums:
        return None
    result = unicodedata.normalize("NFKC", translated_text)
    # Replace each number once in order; if any number is missing, bail out safely
    cursor = 0
    out_parts: List[str] = []
    for i, num in enumerate(nums):
        pos = result.find(num, cursor)
        if pos == -1:
            return None
        out_parts.append(result[cursor:pos])
        out_parts.append(f"{{N{i}}}")
        cursor = pos + len(num)
    out_parts.append(result[cursor:])
    return "".join(out_parts)


def apply_number_template(translated_template: str, nums: List[str]) -> str:
    result = translated_template
    for i, num in enumerate(nums):
        result = result.replace(f"{{N{i}}}", num)
    return result


def is_translatable_text(text: str) -> bool:
    """Filter out pure numbers, single symbols, or OCR noise."""
    s = text.strip()
    if not s:
        return False
    # Must contain at least one letter (including CJK / Vietnamese / Latin / Cyrillic / Hangul)
    has_letter = any(c.isalpha() for c in s)
    if not has_letter:
        return False
    # Ignore 1-character Latin noise (keep 1-char CJK like 確定 or 開)
    if len(s) == 1 and ord(s) < 0x2E80:
        return False
    return True


@dataclass
class CacheLookupResult:
    translated_text: str
    match_type: str  # "exact" | "template" | "fuzzy"
    source_key: str


@dataclass
class CacheEntry:
    id: int
    game_profile: str
    source_lang: str
    target_lang: str
    source_text: str
    normalized_key: str
    translated_text: str
    hit_count: int
    is_manual: bool
    updated_at: float


class TranslationCache:
    """
    Persistent SQLite + In-Memory Translation Cache designed for 1-to-1 iOS Swift port.
    Features:
      1. Exact normalized lookup (O(1))
      2. Dynamic number template lookup (e.g., 'Attack +150' -> 'Attack +240' = instant hit!)
      3. Fuzzy lookup for minor OCR jitter (length >= 5, similarity >= fuzzy_threshold)
      4. Screen dHash layout cache for instant menu re-display
      5. JSON export/import compatible with the future iOS app
    """

    def __init__(self, db_path: Path = CACHE_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_db()

        # In-memory mirrors for O(1) hot-path lookups keyed by (profile, src, tgt)
        self._exact_mem: Dict[Tuple[str, str, str], Dict[str, str]] = {}
        self._template_mem: Dict[Tuple[str, str, str], Dict[str, str]] = {}
        self._screen_mem: Dict[Tuple[str, str, str], Dict[int, List[dict]]] = {}
        self._loaded_scopes: set[Tuple[str, str, str]] = set()

    def _init_db(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS translations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    game_profile TEXT NOT NULL,
                    source_lang TEXT NOT NULL,
                    target_lang TEXT NOT NULL,
                    normalized_key TEXT NOT NULL,
                    source_text TEXT NOT NULL,
                    translated_text TEXT NOT NULL,
                    hit_count INTEGER NOT NULL DEFAULT 1,
                    is_manual INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    UNIQUE(game_profile, source_lang, target_lang, normalized_key)
                );
                """
            )
            cur.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_translations_scope
                ON translations(game_profile, source_lang, target_lang);
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS templates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    game_profile TEXT NOT NULL,
                    source_lang TEXT NOT NULL,
                    target_lang TEXT NOT NULL,
                    template_key TEXT NOT NULL,
                    translated_template TEXT NOT NULL,
                    updated_at REAL NOT NULL,
                    UNIQUE(game_profile, source_lang, target_lang, template_key)
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS screen_cache (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    game_profile TEXT NOT NULL,
                    source_lang TEXT NOT NULL,
                    target_lang TEXT NOT NULL,
                    dhash TEXT NOT NULL,
                    blocks_json TEXT NOT NULL,
                    updated_at REAL NOT NULL,
                    UNIQUE(game_profile, source_lang, target_lang, dhash)
                );
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _ensure_scope_loaded(self, game_profile: str, source_lang: str, target_lang: str) -> None:
        scope = (game_profile, source_lang, target_lang)
        if scope in self._loaded_scopes:
            return
        cur = self._conn.cursor()
        exact_dict: Dict[str, str] = {}
        for row in cur.execute(
            """
            SELECT normalized_key, translated_text FROM translations
            WHERE game_profile = ? AND source_lang = ? AND target_lang = ?
            """,
            scope,
        ):
            exact_dict[row["normalized_key"]] = row["translated_text"]

        tpl_dict: Dict[str, str] = {}
        for row in cur.execute(
            """
            SELECT template_key, translated_template FROM templates
            WHERE game_profile = ? AND source_lang = ? AND target_lang = ?
            """,
            scope,
        ):
            tpl_dict[row["template_key"]] = row["translated_template"]

        scr_dict: Dict[int, List[dict]] = {}
        for row in cur.execute(
            """
            SELECT dhash, blocks_json FROM screen_cache
            WHERE game_profile = ? AND source_lang = ? AND target_lang = ?
            ORDER BY updated_at DESC LIMIT 300
            """,
            scope,
        ):
            try:
                scr_dict[int(row["dhash"], 16)] = json.loads(row["blocks_json"])
            except Exception:
                continue

        self._exact_mem[scope] = exact_dict
        self._template_mem[scope] = tpl_dict
        self._screen_mem[scope] = scr_dict
        self._loaded_scopes.add(scope)

    def lookup(
        self,
        text: str,
        game_profile: str,
        source_lang: str,
        target_lang: str,
        fuzzy_threshold: float = 0.88,
    ) -> Optional[CacheLookupResult]:
        norm = normalize_text(text)
        if not norm:
            return None

        scope = (game_profile, source_lang, target_lang)
        with self._lock:
            self._ensure_scope_loaded(game_profile, source_lang, target_lang)
            exact_map = self._exact_mem[scope]

            # Tier 1: Exact normalized match
            if norm in exact_map:
                self._increment_hit(scope, norm)
                return CacheLookupResult(
                    translated_text=exact_map[norm],
                    match_type="exact",
                    source_key=norm,
                )

            # Tier 2: Dynamic number template match
            tpl_key, nums = extract_number_template(text)
            if tpl_key:
                tpl_map = self._template_mem[scope]
                if tpl_key in tpl_map:
                    rendered = apply_number_template(tpl_map[tpl_key], nums)
                    return CacheLookupResult(
                        translated_text=rendered,
                        match_type="template",
                        source_key=tpl_key,
                    )

            # Tier 3: Fuzzy match for OCR jitter (only for strings length >= 5)
            if len(norm) >= 5 and fuzzy_threshold < 1.0 and exact_map:
                best_ratio = 0.0
                best_key: Optional[str] = None
                norm_len = len(norm)
                max_len_diff = max(2, int(norm_len * (1.0 - fuzzy_threshold) * 1.5))

                for candidate_key in exact_map.keys():
                    if abs(len(candidate_key) - norm_len) > max_len_diff:
                        continue
                    # Quick upper-bound check before full ratio
                    matcher = difflib.SequenceMatcher(None, norm, candidate_key)
                    if matcher.quick_ratio() < fuzzy_threshold:
                        continue
                    ratio = matcher.ratio()
                    if ratio >= fuzzy_threshold and ratio > best_ratio:
                        best_ratio = ratio
                        best_key = candidate_key

                if best_key is not None:
                    self._increment_hit(scope, best_key)
                    return CacheLookupResult(
                        translated_text=exact_map[best_key],
                        match_type="fuzzy",
                        source_key=best_key,
                    )

            return None

    def _increment_hit(self, scope: Tuple[str, str, str], normalized_key: str) -> None:
        try:
            self._conn.execute(
                """
                UPDATE translations
                SET hit_count = hit_count + 1, updated_at = ?
                WHERE game_profile = ? AND source_lang = ? AND target_lang = ? AND normalized_key = ?
                """,
                (time.time(), scope[0], scope[1], scope[2], normalized_key),
            )
            self._conn.commit()
        except Exception:
            pass

    def put_batch(
        self,
        pairs: Dict[str, str],
        game_profile: str,
        source_lang: str,
        target_lang: str,
        is_manual: bool = False,
    ) -> int:
        """Save multiple (source_text -> translated_text) pairs atomically."""
        if not pairs:
            return 0
        now = time.time()
        scope = (game_profile, source_lang, target_lang)
        saved = 0
        with self._lock:
            self._ensure_scope_loaded(game_profile, source_lang, target_lang)
            cur = self._conn.cursor()
            exact_map = self._exact_mem[scope]
            tpl_map = self._template_mem[scope]

            for src, tgt in pairs.items():
                norm = normalize_text(src)
                tgt_clean = tgt.strip()
                if not norm or not tgt_clean:
                    continue
                cur.execute(
                    """
                    INSERT INTO translations (
                        game_profile, source_lang, target_lang,
                        normalized_key, source_text, translated_text,
                        hit_count, is_manual, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                    ON CONFLICT(game_profile, source_lang, target_lang, normalized_key)
                    DO UPDATE SET
                        translated_text = excluded.translated_text,
                        source_text = excluded.source_text,
                        is_manual = CASE WHEN excluded.is_manual = 1 THEN 1 ELSE translations.is_manual END,
                        updated_at = excluded.updated_at
                    """,
                    (
                        game_profile,
                        source_lang,
                        target_lang,
                        norm,
                        src.strip(),
                        tgt_clean,
                        1 if is_manual else 0,
                        now,
                        now,
                    ),
                )
                exact_map[norm] = tgt_clean
                saved += 1

                # Also extract & save dynamic number template if applicable
                tpl_key, nums = extract_number_template(src)
                if tpl_key and nums:
                    trans_tpl = build_translated_template(tgt_clean, nums)
                    if trans_tpl:
                        cur.execute(
                            """
                            INSERT INTO templates (
                                game_profile, source_lang, target_lang,
                                template_key, translated_template, updated_at
                            )
                            VALUES (?, ?, ?, ?, ?, ?)
                            ON CONFLICT(game_profile, source_lang, target_lang, template_key)
                            DO UPDATE SET
                                translated_template = excluded.translated_template,
                                updated_at = excluded.updated_at
                            """,
                            (game_profile, source_lang, target_lang, tpl_key, trans_tpl, now),
                        )
                        tpl_map[tpl_key] = trans_tpl

            self._conn.commit()
        return saved

    def lookup_screen(
        self,
        frame_dhash: int,
        game_profile: str,
        source_lang: str,
        target_lang: str,
        max_hamming: int = 3,
    ) -> Optional[List[TranslatedBlock]]:
        """Instant lookup for an already-seen menu/screen by perceptual hash."""
        scope = (game_profile, source_lang, target_lang)
        with self._lock:
            self._ensure_scope_loaded(game_profile, source_lang, target_lang)
            scr_map = self._screen_mem[scope]
            if not scr_map:
                return None

            best_dist = max_hamming + 1
            best_blocks: Optional[List[dict]] = None
            for saved_hash, blocks_data in scr_map.items():
                dist = (frame_dhash ^ saved_hash).bit_count()
                if dist < best_dist:
                    best_dist = dist
                    best_blocks = blocks_data
                    if dist == 0:
                        break

            if best_blocks is None:
                return None

            # Refresh translations from latest exact_map so manual user edits take effect immediately
            exact_map = self._exact_mem[scope]
            restored: List[TranslatedBlock] = []
            for item in best_blocks:
                src = item["source_text"]
                norm = normalize_text(src)
                translated = exact_map.get(norm, item["translated_text"])
                restored.append(
                    TranslatedBlock(
                        source_text=src,
                        translated_text=translated,
                        x=item["x"],
                        y=item["y"],
                        w=item["w"],
                        h=item["h"],
                        from_cache=True,
                        match_type="screen",
                        confidence=item.get("confidence", 1.0),
                    )
                )
            return restored

    def put_screen(
        self,
        frame_dhash: int,
        blocks: List[TranslatedBlock],
        game_profile: str,
        source_lang: str,
        target_lang: str,
    ) -> None:
        """Remember the fully translated layout of a screen/menu."""
        if not blocks:
            return
        # Only cache screens where all blocks are finalized (no pending items)
        if any(b.match_type == "pending" for b in blocks):
            return
        scope = (game_profile, source_lang, target_lang)
        payload = [
            {
                "source_text": b.source_text,
                "translated_text": b.translated_text,
                "x": b.x,
                "y": b.y,
                "w": b.w,
                "h": b.h,
                "confidence": b.confidence,
            }
            for b in blocks
        ]
        hex_hash = f"{frame_dhash:016x}"
        now = time.time()
        with self._lock:
            self._ensure_scope_loaded(game_profile, source_lang, target_lang)
            self._conn.execute(
                """
                INSERT INTO screen_cache (
                    game_profile, source_lang, target_lang, dhash, blocks_json, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(game_profile, source_lang, target_lang, dhash)
                DO UPDATE SET blocks_json = excluded.blocks_json, updated_at = excluded.updated_at
                """,
                (game_profile, source_lang, target_lang, hex_hash, json.dumps(payload, ensure_ascii=False), now),
            )
            self._conn.commit()
            self._screen_mem[scope][frame_dhash] = payload

    # --- Management & UI helpers ---

    def count_entries(
        self,
        game_profile: Optional[str] = None,
        source_lang: Optional[str] = None,
        target_lang: Optional[str] = None,
    ) -> int:
        with self._lock:
            if game_profile and source_lang and target_lang:
                row = self._conn.execute(
                    """
                    SELECT COUNT(*) AS cnt FROM translations
                    WHERE game_profile = ? AND source_lang = ? AND target_lang = ?
                    """,
                    (game_profile, source_lang, target_lang),
                ).fetchone()
            else:
                row = self._conn.execute("SELECT COUNT(*) AS cnt FROM translations").fetchone()
            return int(row["cnt"]) if row else 0

    def list_entries(
        self,
        game_profile: Optional[str] = None,
        source_lang: Optional[str] = None,
        target_lang: Optional[str] = None,
        search: str = "",
        limit: int = 500,
    ) -> List[CacheEntry]:
        clauses: List[str] = []
        params: List[object] = []
        if game_profile:
            clauses.append("game_profile = ?")
            params.append(game_profile)
        if source_lang:
            clauses.append("source_lang = ?")
            params.append(source_lang)
        if target_lang:
            clauses.append("target_lang = ?")
            params.append(target_lang)
        if search.strip():
            like = f"%{search.strip()}%"
            clauses.append("(source_text LIKE ? OR translated_text LIKE ?)")
            params.extend([like, like])

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT id, game_profile, source_lang, target_lang,
                   source_text, normalized_key, translated_text,
                   hit_count, is_manual, updated_at
            FROM translations
            {where}
            ORDER BY hit_count DESC, updated_at DESC
            LIMIT ?
        """
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
            return [
                CacheEntry(
                    id=r["id"],
                    game_profile=r["game_profile"],
                    source_lang=r["source_lang"],
                    target_lang=r["target_lang"],
                    source_text=r["source_text"],
                    normalized_key=r["normalized_key"],
                    translated_text=r["translated_text"],
                    hit_count=r["hit_count"],
                    is_manual=bool(r["is_manual"]),
                    updated_at=r["updated_at"],
                )
                for r in rows
            ]

    def update_entry(self, entry_id: int, new_translation: str) -> bool:
        clean = new_translation.strip()
        if not clean:
            return False
        with self._lock:
            row = self._conn.execute(
                "SELECT game_profile, source_lang, target_lang, normalized_key, source_text FROM translations WHERE id = ?",
                (entry_id,),
            ).fetchone()
            if not row:
                return False
            self._conn.execute(
                "UPDATE translations SET translated_text = ?, is_manual = 1, updated_at = ? WHERE id = ?",
                (clean, time.time(), entry_id),
            )
            self._conn.commit()
            scope = (row["game_profile"], row["source_lang"], row["target_lang"])
            if scope in self._exact_mem:
                self._exact_mem[scope][row["normalized_key"]] = clean
            return True

    def delete_entry(self, entry_id: int) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT game_profile, source_lang, target_lang, normalized_key FROM translations WHERE id = ?",
                (entry_id,),
            ).fetchone()
            if not row:
                return False
            self._conn.execute("DELETE FROM translations WHERE id = ?", (entry_id,))
            self._conn.commit()
            scope = (row["game_profile"], row["source_lang"], row["target_lang"])
            if scope in self._exact_mem:
                self._exact_mem[scope].pop(row["normalized_key"], None)
            return True

    def clear_profile(self, game_profile: str, source_lang: str, target_lang: str) -> None:
        scope = (game_profile, source_lang, target_lang)
        with self._lock:
            for table in ("translations", "templates", "screen_cache"):
                self._conn.execute(
                    f"DELETE FROM {table} WHERE game_profile = ? AND source_lang = ? AND target_lang = ?",
                    scope,
                )
            self._conn.commit()
            self._exact_mem.pop(scope, None)
            self._template_mem.pop(scope, None)
            self._screen_mem.pop(scope, None)
            self._loaded_scopes.discard(scope)

    def export_json(self, output_path: Path, game_profile: Optional[str] = None) -> int:
        """Export cache in a clean JSON format ready to import into the future iOS app."""
        entries = self.list_entries(game_profile=game_profile, limit=100_000)
        payload = {
            "schema_version": 1,
            "exported_at": time.time(),
            "entries": [
                {
                    "game_profile": e.game_profile,
                    "source_lang": e.source_lang,
                    "target_lang": e.target_lang,
                    "source_text": e.source_text,
                    "translated_text": e.translated_text,
                    "hit_count": e.hit_count,
                    "is_manual": e.is_manual,
                }
                for e in entries
            ],
        }
        output_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        return len(entries)

    def import_json(self, input_path: Path) -> int:
        raw = json.loads(input_path.read_text(encoding="utf-8"))
        entries = raw.get("entries", [])
        grouped: Dict[Tuple[str, str, str], Dict[str, str]] = {}
        for item in entries:
            key = (
                item.get("game_profile", "default_game"),
                item.get("source_lang", "en"),
                item.get("target_lang", "vi"),
            )
            grouped.setdefault(key, {})[item["source_text"]] = item["translated_text"]

        total = 0
        for (profile, src_lang, tgt_lang), pairs in grouped.items():
            total += self.put_batch(pairs, profile, src_lang, tgt_lang)
        return total
