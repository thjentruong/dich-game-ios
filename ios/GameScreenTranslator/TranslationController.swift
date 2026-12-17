import Combine
import Foundation
import SwiftUI

@MainActor
final class TranslationController: ObservableObject {
    @Published var liveItems: [TranslatedItem] = []
    @Published var cachedEntriesCount: Int = 0
    @Published var cacheHits: Int = 0
    @Published var apiCalls: Int = 0
    @Published var framesReceived: Int = 0
    @Published var statusMessage: String = "Sẵn sàng. Nhập API Key rồi bật PiP & Ghi màn hình."
    @Published var isErrorStatus: Bool = false
    @Published var isBusyTesting: Bool = false

    var settings = AppSettings()
    let cache = TranslationCache()
    let translator = GeminiTranslator()
    let pipManager = PiPManager()

    private var ipcServer: LocalIPCServer?
    private var cancellables = Set<AnyCancellable>()
    private var inFlightKeys = Set<String>()
    private var latestBlocks: [OCRTextBlock] = []
    private var latestDHash: UInt64 = 0

    init() {
        // Forward nested ObservableObject changes so SwiftUI reacts immediately
        settings.objectWillChange
            .receive(on: RunLoop.main)
            .sink { [weak self] _ in self?.objectWillChange.send() }
            .store(in: &cancellables)
        pipManager.objectWillChange
            .receive(on: RunLoop.main)
            .sink { [weak self] _ in self?.objectWillChange.send() }
            .store(in: &cancellables)

        refreshCacheCount()
        let server = LocalIPCServer { [weak self] payload in
            Task { @MainActor in
                self?.handleIncomingFrame(payload)
            }
        }
        server.start()
        self.ipcServer = server
    }

    func refreshCacheCount() {
        cachedEntriesCount = cache.countEntries(
            profile: settings.gameProfile,
            sourceLang: settings.sourceLang,
            targetLang: settings.targetLang
        )
    }

    func testAPIKey() {
        isBusyTesting = true
        isErrorStatus = false
        statusMessage = "Đang kiểm tra kết nối Google AI Studio..."
        let key = settings.apiKey
        let model = settings.modelName

        Task {
            let result = await translator.testConnection(apiKey: key, model: model)
            self.isBusyTesting = false
            self.isErrorStatus = !result.ok
            self.statusMessage = result.message
            if result.ok && result.activeModel != self.settings.modelName {
                self.settings.modelName = result.activeModel
                if !self.settings.availableModels.contains(result.activeModel) {
                    self.settings.availableModels.insert(result.activeModel, at: 0)
                }
            }
        }
    }

    func loadAvailableModels() {
        isBusyTesting = true
        isErrorStatus = false
        statusMessage = "Đang tải danh sách model khả dụng..."
        let key = settings.apiKey

        Task {
            do {
                let models = try await translator.listAvailableModels(apiKey: key)
                self.isBusyTesting = false
                if !models.isEmpty {
                    self.settings.availableModels = models
                    if !models.contains(self.settings.modelName) {
                        self.settings.modelName = models[0]
                    }
                }
                self.statusMessage = "Đã tải \(models.count) model khả dụng từ tài khoản của bạn."
            } catch {
                self.isBusyTesting = false
                self.isErrorStatus = true
                self.statusMessage = error.localizedDescription
            }
        }
    }

    func handleIncomingFrame(_ payload: FramePayload) {
        framesReceived += 1
        latestBlocks = payload.blocks
        latestDHash = payload.dhash

        let profile = settings.gameProfile
        let src = settings.sourceLang
        let tgt = settings.targetLang

        // Tier 4: Instant Screen-level dHash lookup
        if let screenItems = cache.lookupScreen(dhash: payload.dhash, profile: profile, sourceLang: src, targetLang: tgt) {
            cacheHits += screenItems.count
            liveItems = screenItems
            pipManager.updateContent(items: screenItems, footer: "\(screenItems.count) chữ (Cache 0 API)")
            return
        }

        let (resolved, unseen) = resolveBlocksFromCache(payload.blocks, profile: profile, src: src, tgt: tgt)
        liveItems = resolved
        let hitCount = resolved.filter { $0.fromCache }.count
        pipManager.updateContent(items: resolved, footer: "\(resolved.count) chữ • \(hitCount) cache")

        if unseen.isEmpty {
            if !resolved.isEmpty {
                cache.putScreen(dhash: payload.dhash, items: resolved, profile: profile, sourceLang: src, targetLang: tgt)
            }
            return
        }

        var toSend: [String] = []
        for txt in unseen {
            let k = TranslationCache.normalize(txt)
            if !k.isEmpty && !inFlightKeys.contains(k) {
                inFlightKeys.insert(k)
                toSend.append(txt)
            }
        }
        guard !toSend.isEmpty else { return }

        let apiKey = settings.apiKey
        let model = settings.modelName
        let context = settings.gameContext
        let originHash = payload.dhash

        Task {
            defer {
                for t in toSend {
                    self.inFlightKeys.remove(TranslationCache.normalize(t))
                }
            }
            do {
                let translatedMap = try await translator.translateBatch(
                    texts: toSend,
                    apiKey: apiKey,
                    model: model,
                    sourceLang: src,
                    targetLang: tgt,
                    gameContext: context
                )
                cache.putBatch(pairs: translatedMap, profile: profile, sourceLang: src, targetLang: tgt)
                self.apiCalls += 1
                self.isErrorStatus = false
                self.refreshCacheCount()

                let (updated, stillMissing) = self.resolveBlocksFromCache(self.latestBlocks, profile: profile, src: src, tgt: tgt)
                self.liveItems = updated
                self.pipManager.updateContent(items: updated, footer: "\(updated.count) chữ • \(self.cachedEntriesCount) đã nhớ")
                if stillMissing.isEmpty && self.latestDHash == originHash {
                    self.cache.putScreen(dhash: originHash, items: updated, profile: profile, sourceLang: src, targetLang: tgt)
                }
            } catch {
                self.isErrorStatus = true
                self.statusMessage = error.localizedDescription
            }
        }
    }

    private func resolveBlocksFromCache(
        _ blocks: [OCRTextBlock],
        profile: String,
        src: String,
        tgt: String
    ) -> ([TranslatedItem], [String]) {
        var items: [TranslatedItem] = []
        var unseen: [String] = []
        var seenNorm = Set<String>()

        for b in blocks {
            guard TranslationCache.isTranslatable(b.text) else { continue }
            let norm = TranslationCache.normalize(b.text)
            guard !norm.isEmpty && seenNorm.insert(norm).inserted else { continue }

            if let hit = cache.lookup(text: b.text, profile: profile, sourceLang: src, targetLang: tgt) {
                cacheHits += 1
                items.append(
                    TranslatedItem(
                        sourceText: b.text,
                        translatedText: hit.translatedText,
                        fromCache: true,
                        matchType: hit.matchType
                    )
                )
            } else {
                unseen.append(b.text)
                items.append(
                    TranslatedItem(
                        sourceText: b.text,
                        translatedText: "Đang dịch...",
                        fromCache: false,
                        matchType: "pending"
                    )
                )
            }
        }
        return (items, unseen)
    }
}
