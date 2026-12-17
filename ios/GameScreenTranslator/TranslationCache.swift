import Foundation
import SQLite3

private let SQLITE_TRANSIENT = unsafeBitCast(-1, to: sqlite3_destructor_type.self)

struct CacheLookupResult {
    let translatedText: String
    let matchType: String // "exact" | "template" | "fuzzy"
}

struct CacheEntry: Identifiable, Hashable {
    let id: Int64
    let gameProfile: String
    let sourceLang: String
    let targetLang: String
    let sourceText: String
    let normalizedKey: String
    let translatedText: String
    let hitCount: Int
    let isManual: Bool
    let updatedAt: Double
}

/// JSON export/import schema matching the Windows Python prototype (schema_version = 1)
struct CacheExportDocument: Codable {
    struct Entry: Codable {
        let game_profile: String
        let source_lang: String
        let target_lang: String
        let source_text: String
        let translated_text: String
        let hit_count: Int?
        let is_manual: Bool?
    }
    let schema_version: Int
    let exported_at: Double
    let entries: [Entry]
}

/// 1-to-1 Swift port of our 4-Tier Smart Translation Cache:
///   Tier 1: Exact normalized match (O(1) RAM + SQLite)
///   Tier 2: Dynamic number template match ('Attack +150' -> 'Attack +980' = 0 API calls!)
///   Tier 3: Fuzzy match (Levenshtein similarity >= 0.88 for length >= 5 to handle OCR jitter)
///   Tier 4: Screen dHash layout cache (restores revisited menus in < 2ms)
final class TranslationCache {
    private var db: OpaquePointer?
    private let lock = NSRecursiveLock()

    private struct ScopeKey: Hashable {
        let profile: String
        let src: String
        let tgt: String
    }

    private var exactMem: [ScopeKey: [String: String]] = [:]
    private var templateMem: [ScopeKey: [String: String]] = [:]
    private var screenMem: [ScopeKey: [UInt64: [TranslatedItem]]] = [:]
    private var loadedScopes: Set<ScopeKey> = []

    private static let numberRegex = try! NSRegularExpression(pattern: "\\d+(?:[.,]\\d+)*")
    private static let whitespaceRegex = try! NSRegularExpression(pattern: "\\s+")

    init() {
        let docs = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask).first!
        let dbURL = docs.appendingPathComponent("translations_cache.db")
        if sqlite3_open(dbURL.path, &db) == SQLITE_OK {
            initSchema()
        }
    }

    deinit {
        if let db = db {
            sqlite3_close(db)
        }
    }

    private func exec(_ sql: String) {
        guard let db = db else { return }
        sqlite3_exec(db, sql, nil, nil, nil)
    }

    private func initSchema() {
        lock.lock()
        defer { lock.unlock() }
        exec("PRAGMA journal_mode=WAL;")
        exec("""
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
        """)
        exec("""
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
        """)
        exec("""
        CREATE TABLE IF NOT EXISTS screen_cache (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            game_profile TEXT NOT NULL,
            source_lang TEXT NOT NULL,
            target_lang TEXT NOT NULL,
            dhash TEXT NOT NULL,
            items_json TEXT NOT NULL,
            updated_at REAL NOT NULL,
            UNIQUE(game_profile, source_lang, target_lang, dhash)
        );
        """)
    }

    // MARK: - Text Normalization & Number Templates

    static func normalize(_ text: String) -> String {
        var s = text.precomposedStringWithCompatibilityMapping
        s = s.replacingOccurrences(of: "’", with: "'")
            .replacingOccurrences(of: "‘", with: "'")
            .replacingOccurrences(of: "“", with: "\"")
            .replacingOccurrences(of: "”", with: "\"")
        let range = NSRange(s.startIndex..., in: s)
        s = whitespaceRegex.stringByReplacingMatches(in: s, range: range, withTemplate: " ")
        return s.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    }

    static func isTranslatable(_ text: String) -> Bool {
        let s = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !s.isEmpty else { return false }
        let hasLetter = s.unicodeScalars.contains { CharacterSet.letters.contains($0) }
        guard hasLetter else { return false }
        if s.count == 1, let firstScalar = s.unicodeScalars.first, firstScalar.value < 0x2E80 {
            return false
        }
        return true
    }

    static func extractNumberTemplate(_ text: String) -> (template: String, nums: [String])? {
        let cleaned = text.precomposedStringWithCompatibilityMapping
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let nsRange = NSRange(cleaned.startIndex..., in: cleaned)
        let matches = numberRegex.matches(in: cleaned, range: nsRange)
        guard !matches.isEmpty else { return nil }

        let withoutNums = numberRegex.stringByReplacingMatches(in: cleaned, range: nsRange, withTemplate: "")
        let letterCount = withoutNums.unicodeScalars.filter { CharacterSet.letters.contains($0) }.count
        guard letterCount >= 2 else { return nil }

        var nums: [String] = []
        var template = ""
        var cursor = cleaned.startIndex
        for (idx, m) in matches.enumerated() {
            guard let r = Range(m.range, in: cleaned) else { continue }
            template += cleaned[cursor..<r.lowerBound]
            template += "{N\(idx)}"
            nums.append(String(cleaned[r]))
            cursor = r.upperBound
        }
        template += cleaned[cursor...]
        return (normalize(template), nums)
    }

    static func buildTranslatedTemplate(translated: String, nums: [String]) -> String? {
        guard !nums.isEmpty else { return nil }
        let s = translated.precomposedStringWithCompatibilityMapping
        var result = ""
        var searchStart = s.startIndex
        for (idx, num) in nums.enumerated() {
            guard let found = s.range(of: num, range: searchStart..<s.endIndex) else {
                return nil
            }
            result += s[searchStart..<found.lowerBound]
            result += "{N\(idx)}"
            searchStart = found.upperBound
        }
        result += s[searchStart...]
        return result
    }

    static func applyNumberTemplate(_ template: String, nums: [String]) -> String {
        var out = template
        for (idx, num) in nums.enumerated() {
            out = out.replacingOccurrences(of: "{N\(idx)}", with: num)
        }
        return out
    }

    private static func similarity(_ a: String, _ b: String) -> Double {
        let aChars = Array(a)
        let bChars = Array(b)
        let m = aChars.count
        let n = bChars.count
        if m == 0 && n == 0 { return 1.0 }
        if m == 0 || n == 0 { return 0.0 }
        var prev = Array(0...n)
        var curr = Array(repeating: 0, count: n + 1)
        for i in 1...m {
            curr[0] = i
            for j in 1...n {
                let cost = aChars[i - 1] == bChars[j - 1] ? 0 : 1
                curr[j] = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
            }
            swap(&prev, &curr)
        }
        let dist = prev[n]
        return 1.0 - Double(dist) / Double(max(m, n))
    }

    // MARK: - Scope Warm Load

    private func ensureScopeLoaded(_ scope: ScopeKey) {
        if loadedScopes.contains(scope) { return }
        guard let db = db else { return }

        var exactMap: [String: String] = [:]
        var stmt: OpaquePointer?
        if sqlite3_prepare_v2(
            db,
            "SELECT normalized_key, translated_text FROM translations WHERE game_profile=? AND source_lang=? AND target_lang=?",
            -1, &stmt, nil
        ) == SQLITE_OK {
            sqlite3_bind_text(stmt, 1, scope.profile, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(stmt, 2, scope.src, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(stmt, 3, scope.tgt, -1, SQLITE_TRANSIENT)
            while sqlite3_step(stmt) == SQLITE_ROW {
                if let k = sqlite3_column_text(stmt, 0), let v = sqlite3_column_text(stmt, 1) {
                    exactMap[String(cString: k)] = String(cString: v)
                }
            }
            sqlite3_finalize(stmt)
        }

        var tplMap: [String: String] = [:]
        if sqlite3_prepare_v2(
            db,
            "SELECT template_key, translated_template FROM templates WHERE game_profile=? AND source_lang=? AND target_lang=?",
            -1, &stmt, nil
        ) == SQLITE_OK {
            sqlite3_bind_text(stmt, 1, scope.profile, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(stmt, 2, scope.src, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(stmt, 3, scope.tgt, -1, SQLITE_TRANSIENT)
            while sqlite3_step(stmt) == SQLITE_ROW {
                if let k = sqlite3_column_text(stmt, 0), let v = sqlite3_column_text(stmt, 1) {
                    tplMap[String(cString: k)] = String(cString: v)
                }
            }
            sqlite3_finalize(stmt)
        }

        var scrMap: [UInt64: [TranslatedItem]] = [:]
        if sqlite3_prepare_v2(
            db,
            "SELECT dhash, items_json FROM screen_cache WHERE game_profile=? AND source_lang=? AND target_lang=? ORDER BY updated_at DESC LIMIT 250",
            -1, &stmt, nil
        ) == SQLITE_OK {
            sqlite3_bind_text(stmt, 1, scope.profile, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(stmt, 2, scope.src, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(stmt, 3, scope.tgt, -1, SQLITE_TRANSIENT)
            let decoder = JSONDecoder()
            while sqlite3_step(stmt) == SQLITE_ROW {
                if let h = sqlite3_column_text(stmt, 0),
                   let j = sqlite3_column_text(stmt, 1),
                   let hashVal = UInt64(String(cString: h), radix: 16),
                   let data = String(cString: j).data(using: .utf8),
                   let items = try? decoder.decode([TranslatedItem].self, from: data) {
                    scrMap[hashVal] = items
                }
            }
            sqlite3_finalize(stmt)
        }

        exactMem[scope] = exactMap
        templateMem[scope] = tplMap
        screenMem[scope] = scrMap
        loadedScopes.insert(scope)
    }

    // MARK: - Lookup & Save

    func lookup(
        text: String,
        profile: String,
        sourceLang: String,
        targetLang: String,
        fuzzyThreshold: Double = 0.88
    ) -> CacheLookupResult? {
        let norm = Self.normalize(text)
        guard !norm.isEmpty else { return nil }
        let scope = ScopeKey(profile: profile, src: sourceLang, tgt: targetLang)

        lock.lock()
        defer { lock.unlock() }
        ensureScopeLoaded(scope)

        let exactMap = exactMem[scope] ?? [:]

        // Tier 1: Exact normalized match
        if let hit = exactMap[norm] {
            incrementHit(scope: scope, key: norm)
            return CacheLookupResult(translatedText: hit, matchType: "exact")
        }

        // Tier 2: Dynamic number template match
        if let extracted = Self.extractNumberTemplate(text),
           let tpl = templateMem[scope]?[extracted.template] {
            let rendered = Self.applyNumberTemplate(tpl, nums: extracted.nums)
            return CacheLookupResult(translatedText: rendered, matchType: "template")
        }

        // Tier 3: Fuzzy match for OCR jitter (length >= 5)
        if norm.count >= 5 && !exactMap.isEmpty {
            let maxLenDiff = max(2, Int(Double(norm.count) * (1.0 - fuzzyThreshold) * 1.5))
            var bestScore = 0.0
            var bestKey: String?
            for candidate in exactMap.keys {
                if abs(candidate.count - norm.count) > maxLenDiff { continue }
                let score = Self.similarity(norm, candidate)
                if score >= fuzzyThreshold && score > bestScore {
                    bestScore = score
                    bestKey = candidate
                }
            }
            if let matchedKey = bestKey, let hit = exactMap[matchedKey] {
                incrementHit(scope: scope, key: matchedKey)
                return CacheLookupResult(translatedText: hit, matchType: "fuzzy")
            }
        }

        return nil
    }

    private func incrementHit(scope: ScopeKey, key: String) {
        guard let db = db else { return }
        var stmt: OpaquePointer?
        if sqlite3_prepare_v2(
            db,
            "UPDATE translations SET hit_count = hit_count + 1, updated_at = ? WHERE game_profile=? AND source_lang=? AND target_lang=? AND normalized_key=?",
            -1, &stmt, nil
        ) == SQLITE_OK {
            sqlite3_bind_double(stmt, 1, Date().timeIntervalSince1970)
            sqlite3_bind_text(stmt, 2, scope.profile, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(stmt, 3, scope.src, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(stmt, 4, scope.tgt, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(stmt, 5, key, -1, SQLITE_TRANSIENT)
            sqlite3_step(stmt)
            sqlite3_finalize(stmt)
        }
    }

    @discardableResult
    func putBatch(
        pairs: [String: String],
        profile: String,
        sourceLang: String,
        targetLang: String,
        isManual: Bool = false
    ) -> Int {
        guard !pairs.isEmpty, let db = db else { return 0 }
        let scope = ScopeKey(profile: profile, src: sourceLang, tgt: targetLang)
        let now = Date().timeIntervalSince1970

        lock.lock()
        defer { lock.unlock() }
        ensureScopeLoaded(scope)

        exec("BEGIN TRANSACTION;")
        var saved = 0
        var exactMap = exactMem[scope] ?? [:]
        var tplMap = templateMem[scope] ?? [:]

        for (src, tgt) in pairs {
            let norm = Self.normalize(src)
            let cleanTgt = tgt.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !norm.isEmpty && !cleanTgt.isEmpty else { continue }

            var stmt: OpaquePointer?
            let sql = """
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
            """
            if sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK {
                sqlite3_bind_text(stmt, 1, profile, -1, SQLITE_TRANSIENT)
                sqlite3_bind_text(stmt, 2, sourceLang, -1, SQLITE_TRANSIENT)
                sqlite3_bind_text(stmt, 3, targetLang, -1, SQLITE_TRANSIENT)
                sqlite3_bind_text(stmt, 4, norm, -1, SQLITE_TRANSIENT)
                sqlite3_bind_text(stmt, 5, src.trimmingCharacters(in: .whitespacesAndNewlines), -1, SQLITE_TRANSIENT)
                sqlite3_bind_text(stmt, 6, cleanTgt, -1, SQLITE_TRANSIENT)
                sqlite3_bind_int(stmt, 7, isManual ? 1 : 0)
                sqlite3_bind_double(stmt, 8, now)
                sqlite3_bind_double(stmt, 9, now)
                if sqlite3_step(stmt) == SQLITE_DONE {
                    exactMap[norm] = cleanTgt
                    saved += 1
                }
                sqlite3_finalize(stmt)
            }

            if let extracted = Self.extractNumberTemplate(src),
               let transTpl = Self.buildTranslatedTemplate(translated: cleanTgt, nums: extracted.nums) {
                var tStmt: OpaquePointer?
                let tSql = """
                INSERT INTO templates (game_profile, source_lang, target_lang, template_key, translated_template, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(game_profile, source_lang, target_lang, template_key)
                DO UPDATE SET translated_template = excluded.translated_template, updated_at = excluded.updated_at
                """
                if sqlite3_prepare_v2(db, tSql, -1, &tStmt, nil) == SQLITE_OK {
                    sqlite3_bind_text(tStmt, 1, profile, -1, SQLITE_TRANSIENT)
                    sqlite3_bind_text(tStmt, 2, sourceLang, -1, SQLITE_TRANSIENT)
                    sqlite3_bind_text(tStmt, 3, targetLang, -1, SQLITE_TRANSIENT)
                    sqlite3_bind_text(tStmt, 4, extracted.template, -1, SQLITE_TRANSIENT)
                    sqlite3_bind_text(tStmt, 5, transTpl, -1, SQLITE_TRANSIENT)
                    sqlite3_bind_double(tStmt, 6, now)
                    sqlite3_step(tStmt)
                    sqlite3_finalize(tStmt)
                    tplMap[extracted.template] = transTpl
                }
            }
        }

        exec("COMMIT;")
        exactMem[scope] = exactMap
        templateMem[scope] = tplMap
        return saved
    }

    // MARK: - Tier 4 Screen dHash Cache

    func lookupScreen(
        dhash: UInt64,
        profile: String,
        sourceLang: String,
        targetLang: String,
        maxHamming: Int = 3
    ) -> [TranslatedItem]? {
        let scope = ScopeKey(profile: profile, src: sourceLang, tgt: targetLang)
        lock.lock()
        defer { lock.unlock() }
        ensureScopeLoaded(scope)
        guard let scrMap = screenMem[scope], !scrMap.isEmpty else { return nil }

        var bestDist = maxHamming + 1
        var bestItems: [TranslatedItem]?
        for (savedHash, items) in scrMap {
            let dist = (dhash ^ savedHash).nonzeroBitCount
            if dist < bestDist {
                bestDist = dist
                bestItems = items
                if dist == 0 { break }
            }
        }
        guard let found = bestItems else { return nil }
        let exactMap = exactMem[scope] ?? [:]
        return found.map { item in
            let latest = exactMap[Self.normalize(item.sourceText)] ?? item.translatedText
            return TranslatedItem(
                sourceText: item.sourceText,
                translatedText: latest,
                fromCache: true,
                matchType: "screen"
            )
        }
    }

    func putScreen(
        dhash: UInt64,
        items: [TranslatedItem],
        profile: String,
        sourceLang: String,
        targetLang: String
    ) {
        guard !items.isEmpty, !items.contains(where: { $0.matchType == "pending" }), let db = db else { return }
        let scope = ScopeKey(profile: profile, src: sourceLang, tgt: targetLang)
        guard let jsonData = try? JSONEncoder().encode(items),
              let jsonStr = String(data: jsonData, encoding: .utf8) else { return }
        let hexHash = String(format: "%016llx", dhash)

        lock.lock()
        defer { lock.unlock() }
        ensureScopeLoaded(scope)
        var stmt: OpaquePointer?
        let sql = """
        INSERT INTO screen_cache (game_profile, source_lang, target_lang, dhash, items_json, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(game_profile, source_lang, target_lang, dhash)
        DO UPDATE SET items_json = excluded.items_json, updated_at = excluded.updated_at
        """
        if sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK {
            sqlite3_bind_text(stmt, 1, profile, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(stmt, 2, sourceLang, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(stmt, 3, targetLang, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(stmt, 4, hexHash, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(stmt, 5, jsonStr, -1, SQLITE_TRANSIENT)
            sqlite3_bind_double(stmt, 6, Date().timeIntervalSince1970)
            sqlite3_step(stmt)
            sqlite3_finalize(stmt)
        }
        var scrMap = screenMem[scope] ?? [:]
        scrMap[dhash] = items
        screenMem[scope] = scrMap
    }

    // MARK: - Management & JSON Export/Import

    func countEntries(profile: String, sourceLang: String, targetLang: String) -> Int {
        lock.lock()
        defer { lock.unlock() }
        let scope = ScopeKey(profile: profile, src: sourceLang, tgt: targetLang)
        ensureScopeLoaded(scope)
        return exactMem[scope]?.count ?? 0
    }

    func listEntries(profile: String, sourceLang: String, targetLang: String, search: String = "") -> [CacheEntry] {
        guard let db = db else { return [] }
        lock.lock()
        defer { lock.unlock() }

        var sql = """
        SELECT id, game_profile, source_lang, target_lang, source_text, normalized_key, translated_text, hit_count, is_manual, updated_at
        FROM translations
        WHERE game_profile=? AND source_lang=? AND target_lang=?
        """
        let trimmed = search.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty {
            sql += " AND (source_text LIKE ? OR translated_text LIKE ?)"
        }
        sql += " ORDER BY hit_count DESC, updated_at DESC LIMIT 500"

        var stmt: OpaquePointer?
        var results: [CacheEntry] = []
        if sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK {
            sqlite3_bind_text(stmt, 1, profile, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(stmt, 2, sourceLang, -1, SQLITE_TRANSIENT)
            sqlite3_bind_text(stmt, 3, targetLang, -1, SQLITE_TRANSIENT)
            if !trimmed.isEmpty {
                let pattern = "%\(trimmed)%"
                sqlite3_bind_text(stmt, 4, pattern, -1, SQLITE_TRANSIENT)
                sqlite3_bind_text(stmt, 5, pattern, -1, SQLITE_TRANSIENT)
            }
            while sqlite3_step(stmt) == SQLITE_ROW {
                results.append(
                    CacheEntry(
                        id: sqlite3_column_int64(stmt, 0),
                        gameProfile: String(cString: sqlite3_column_text(stmt, 1)),
                        sourceLang: String(cString: sqlite3_column_text(stmt, 2)),
                        targetLang: String(cString: sqlite3_column_text(stmt, 3)),
                        sourceText: String(cString: sqlite3_column_text(stmt, 4)),
                        normalizedKey: String(cString: sqlite3_column_text(stmt, 5)),
                        translatedText: String(cString: sqlite3_column_text(stmt, 6)),
                        hitCount: Int(sqlite3_column_int(stmt, 7)),
                        isManual: sqlite3_column_int(stmt, 8) != 0,
                        updatedAt: sqlite3_column_double(stmt, 9)
                    )
                )
            }
            sqlite3_finalize(stmt)
        }
        return results
    }

    func updateEntry(id: Int64, newTranslation: String, profile: String, sourceLang: String, targetLang: String, normalizedKey: String) {
        let clean = newTranslation.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clean.isEmpty, let db = db else { return }
        lock.lock()
        defer { lock.unlock() }
        var stmt: OpaquePointer?
        if sqlite3_prepare_v2(db, "UPDATE translations SET translated_text=?, is_manual=1, updated_at=? WHERE id=?", -1, &stmt, nil) == SQLITE_OK {
            sqlite3_bind_text(stmt, 1, clean, -1, SQLITE_TRANSIENT)
            sqlite3_bind_double(stmt, 2, Date().timeIntervalSince1970)
            sqlite3_bind_int64(stmt, 3, id)
            sqlite3_step(stmt)
            sqlite3_finalize(stmt)
        }
        let scope = ScopeKey(profile: profile, src: sourceLang, tgt: targetLang)
        exactMem[scope]?[normalizedKey] = clean
    }

    func deleteEntry(id: Int64, profile: String, sourceLang: String, targetLang: String, normalizedKey: String) {
        guard let db = db else { return }
        lock.lock()
        defer { lock.unlock() }
        var stmt: OpaquePointer?
        if sqlite3_prepare_v2(db, "DELETE FROM translations WHERE id=?", -1, &stmt, nil) == SQLITE_OK {
            sqlite3_bind_int64(stmt, 1, id)
            sqlite3_step(stmt)
            sqlite3_finalize(stmt)
        }
        let scope = ScopeKey(profile: profile, src: sourceLang, tgt: targetLang)
        exactMem[scope]?.removeValue(forKey: normalizedKey)
    }

    func clearProfile(profile: String, sourceLang: String, targetLang: String) {
        guard let db = db else { return }
        lock.lock()
        defer { lock.unlock() }
        for table in ["translations", "templates", "screen_cache"] {
            var stmt: OpaquePointer?
            if sqlite3_prepare_v2(db, "DELETE FROM \(table) WHERE game_profile=? AND source_lang=? AND target_lang=?", -1, &stmt, nil) == SQLITE_OK {
                sqlite3_bind_text(stmt, 1, profile, -1, SQLITE_TRANSIENT)
                sqlite3_bind_text(stmt, 2, sourceLang, -1, SQLITE_TRANSIENT)
                sqlite3_bind_text(stmt, 3, targetLang, -1, SQLITE_TRANSIENT)
                sqlite3_step(stmt)
                sqlite3_finalize(stmt)
            }
        }
        let scope = ScopeKey(profile: profile, src: sourceLang, tgt: targetLang)
        exactMem.removeValue(forKey: scope)
        templateMem.removeValue(forKey: scope)
        screenMem.removeValue(forKey: scope)
        loadedScopes.remove(scope)
    }

    func exportJSON(profile: String, sourceLang: String, targetLang: String) -> Data? {
        let entries = listEntries(profile: profile, sourceLang: sourceLang, targetLang: targetLang)
        let doc = CacheExportDocument(
            schema_version: 1,
            exported_at: Date().timeIntervalSince1970,
            entries: entries.map {
                CacheExportDocument.Entry(
                    game_profile: $0.gameProfile,
                    source_lang: $0.sourceLang,
                    target_lang: $0.targetLang,
                    source_text: $0.sourceText,
                    translated_text: $0.translatedText,
                    hit_count: $0.hitCount,
                    is_manual: $0.isManual
                )
            }
        )
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        return try? encoder.encode(doc)
    }

    func importJSON(data: Data) throws -> Int {
        let doc = try JSONDecoder().decode(CacheExportDocument.self, from: data)
        var grouped: [ScopeKey: [String: String]] = [:]
        for e in doc.entries {
            let key = ScopeKey(profile: e.game_profile, src: e.source_lang, tgt: e.target_lang)
            grouped[key, default: [:]][e.source_text] = e.translated_text
        }
        var total = 0
        for (scope, pairs) in grouped {
            total += putBatch(pairs: pairs, profile: scope.profile, sourceLang: scope.src, targetLang: scope.tgt)
        }
        return total
    }
}
