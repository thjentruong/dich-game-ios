import Foundation

/// Google AI Studio (Gemini REST API) batch JSON translator with automatic 503/429 retry & model fallback.
final class GeminiTranslator {
    private let defaultFallbacks = [
        "gemini-2.5-flash",
        "gemini-3.5-flash",
        "gemini-3.5-flash-lite",
        "gemini-flash-latest",
    ]
    private var dynamicFallbacks: [String] = []
    private(set) var lastUsedModel: String = "gemini-3.5-flash-lite"

    private struct BatchRequestItem: Encodable {
        let id: Int
        let source: String
    }

    private struct BatchPayload: Encodable {
        let items: [BatchRequestItem]
    }

    private struct BatchResponse: Decodable {
        struct Entry: Decodable {
            let id: Int
            let translated: String
        }
        let translations: [Entry]?
    }

    private struct GenerateAPIResponse: Decodable {
        struct Candidate: Decodable {
            struct Content: Decodable {
                struct Part: Decodable {
                    let text: String?
                }
                let parts: [Part]?
            }
            let content: Content?
        }
        struct APIError: Decodable {
            let code: Int?
            let message: String?
            let status: String?
        }
        let candidates: [Candidate]?
        let error: APIError?
    }

    private struct ModelsListResponse: Decodable {
        struct ModelItem: Decodable {
            let name: String
            let supportedGenerationMethods: [String]?
        }
        let models: [ModelItem]?
    }

    enum TranslatorError: LocalizedError {
        case missingAPIKey
        case httpError(Int, String)
        case invalidResponse

        var errorDescription: String? {
            switch self {
            case .missingAPIKey:
                return "Chưa nhập Google AI Studio API Key."
            case .httpError(let code, let msg):
                return "Lỗi API (\(code)): \(msg)"
            case .invalidResponse:
                return "Phản hồi JSON từ Gemini không hợp lệ."
            }
        }
    }

    private func candidateModels(primary: String) -> [String] {
        var list: [String] = [primary]
        for m in dynamicFallbacks + defaultFallbacks where !list.contains(m) {
            list.append(m)
        }
        return Array(list.prefix(4))
    }

    private func callGenerateContent(
        apiKey: String,
        primaryModel: String,
        body: [String: Any]
    ) async throws -> String {
        let key = apiKey.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !key.isEmpty else { throw TranslatorError.missingAPIKey }

        let jsonData = try JSONSerialization.data(withJSONObject: body)
        var lastError: Error = TranslatorError.invalidResponse

        let candidates = candidateModels(primary: primaryModel)
        for (idx, model) in candidates.enumerated() {
            let attempts = idx == 0 ? 2 : 1
            for attempt in 0..<attempts {
                let urlStr = "https://generativelanguage.googleapis.com/v1beta/models/\(model):generateContent?key=\(key)"
                guard let url = URL(string: urlStr) else { continue }
                var req = URLRequest(url: url)
                req.httpMethod = "POST"
                req.timeoutInterval = 18
                req.setValue("application/json", forHTTPHeaderField: "Content-Type")
                req.httpBody = jsonData

                do {
                    let (data, response) = try await URLSession.shared.data(for: req)
                    let status = (response as? HTTPURLResponse)?.statusCode ?? 0
                    let decoded = try? JSONDecoder().decode(GenerateAPIResponse.self, from: data)

                    if status == 200,
                       let text = decoded?.candidates?.first?.content?.parts?.first?.text,
                       !text.isEmpty {
                        self.lastUsedModel = model
                        return text
                    }

                    let errMsg = decoded?.error?.message ?? String(data: data, encoding: .utf8) ?? "HTTP \(status)"
                    lastError = TranslatorError.httpError(status, errMsg)

                    // Retry / fallback on 503 (high demand), 429 (rate limit), or 404 (deprecated model)
                    if status == 503 || status == 429 || status == 404 {
                        if attempt + 1 < attempts && (status == 503 || status == 429) {
                            try? await Task.sleep(nanoseconds: 700_000_000)
                            continue
                        } else {
                            break // move to fallback model
                        }
                    } else {
                        throw lastError
                    }
                } catch {
                    lastError = error
                    if attempt + 1 < attempts {
                        try? await Task.sleep(nanoseconds: 500_000_000)
                    } else {
                        break
                    }
                }
            }
        }
        throw lastError
    }

    func listAvailableModels(apiKey: String) async throws -> [String] {
        let key = apiKey.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !key.isEmpty else { throw TranslatorError.missingAPIKey }
        guard let url = URL(string: "https://generativelanguage.googleapis.com/v1beta/models?key=\(key)") else {
            throw TranslatorError.invalidResponse
        }
        var req = URLRequest(url: url)
        req.timeoutInterval = 12
        let (data, response) = try await URLSession.shared.data(for: req)
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard status == 200 else {
            throw TranslatorError.httpError(status, String(data: data, encoding: .utf8) ?? "")
        }
        let decoded = try JSONDecoder().decode(ModelsListResponse.self, from: data)
        let skipTokens = ["embedding", "aqa", "imagen", "veo", "tts", "audio", "robotics", "computer-use", "deep-research"]
        var names: [String] = []
        for m in decoded.models ?? [] {
            var name = m.name
            if name.hasPrefix("models/") {
                name = String(name.dropFirst("models/".count))
            }
            let lower = name.lowercased()
            guard lower.contains("gemini"), !skipTokens.contains(where: { lower.contains($0) }) else { continue }
            if let methods = m.supportedGenerationMethods,
               !methods.contains(where: { $0.lowercased().contains("generate") }) {
                continue
            }
            names.append(name)
        }
        let sorted = Array(Set(names)).sorted { a, b in
            let rank: (String) -> Int = { s in
                if s == "gemini-2.5-flash" || s.contains("flash-latest") { return 0 }
                if s.contains("flash-lite") { return 1 }
                if s.contains("flash") { return 2 }
                return 3
            }
            let ra = rank(a), rb = rank(b)
            return ra == rb ? a < b : ra < rb
        }
        self.dynamicFallbacks = sorted.filter { $0.contains("flash") && !$0.contains("image") }
        return sorted
    }

    func testConnection(apiKey: String, model: String) async -> (ok: Bool, message: String, activeModel: String) {
        let body: [String: Any] = [
            "contents": [["parts": [["text": "Reply with JSON: {\"ok\": true}"]]]],
            "generationConfig": [
                "temperature": 0.0,
                "responseMimeType": "application/json",
            ],
        ]
        do {
            _ = try await callGenerateContent(apiKey: apiKey, primaryModel: model, body: body)
            if lastUsedModel != model {
                return (true, "Key hợp lệ! \(model) đang bận (503), đã tự chuyển sang \(lastUsedModel).", lastUsedModel)
            }
            return (true, "Kết nối thành công tới \(lastUsedModel)!", lastUsedModel)
        } catch {
            return (false, error.localizedDescription, model)
        }
    }

    func translateBatch(
        texts: [String],
        apiKey: String,
        model: String,
        sourceLang: String,
        targetLang: String,
        gameContext: String
    ) async throws -> [String: String] {
        guard !texts.isEmpty else { return [:] }
        var unique: [String] = []
        var seen = Set<String>()
        for t in texts where seen.insert(t).inserted {
            unique.append(t)
        }

        let srcName = SupportedLanguages.promptName(for: sourceLang)
        let tgtName = SupportedLanguages.promptName(for: targetLang)
        let langRule = sourceLang == "auto"
            ? "Detect the source language automatically and translate every item into natural \(tgtName)."
            : "Translate every item from \(srcName) into natural \(tgtName)."

        let systemInstruction = """
        You are a fast, concise video game localization translator.
        \(langRule)
        Rules:
        1. Keep UI labels, menu buttons, and stats CONCISE for mobile game screens.
        2. Preserve ALL numbers, percentages, levels, symbols, and currency formatting EXACTLY.
        3. Keep universally known gaming terms (HP, MP, EXP, VIP) natural.
        4. If already in target language or untranslatable noise, keep as-is.
        5. Return ONLY valid JSON: {"translations": [{"id": 0, "translated": "..."}]}.
        Game context: \(gameContext)
        """

        let payload = BatchPayload(items: unique.enumerated().map { BatchRequestItem(id: $0.offset, source: $0.element) })
        let payloadData = try JSONEncoder().encode(payload)
        let promptText = String(data: payloadData, encoding: .utf8) ?? "{}"

        let body: [String: Any] = [
            "systemInstruction": ["parts": [["text": systemInstruction]]],
            "contents": [["parts": [["text": promptText]]]],
            "generationConfig": [
                "temperature": 0.1,
                "responseMimeType": "application/json",
            ],
        ]

        let rawText = try await callGenerateContent(apiKey: apiKey, primaryModel: model, body: body)
        let cleaned = stripMarkdownFences(rawText)
        guard let jsonData = cleaned.data(using: .utf8),
              let parsed = try? JSONDecoder().decode(BatchResponse.self, from: jsonData) else {
            throw TranslatorError.invalidResponse
        }

        var result: [String: String] = [:]
        for entry in parsed.translations ?? [] {
            if entry.id >= 0 && entry.id < unique.count {
                let t = entry.translated.trimmingCharacters(in: .whitespacesAndNewlines)
                if !t.isEmpty {
                    result[unique[entry.id]] = t
                }
            }
        }
        return result
    }

    private func stripMarkdownFences(_ raw: String) -> String {
        var s = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if s.hasPrefix("```") {
            if let firstNewline = s.firstIndex(of: "\n") {
                s = String(s[s.index(after: firstNewline)...])
            }
            if s.hasSuffix("```") {
                s = String(s.dropLast(3))
            }
        }
        return s.trimmingCharacters(in: .whitespacesAndNewlines)
    }
}
