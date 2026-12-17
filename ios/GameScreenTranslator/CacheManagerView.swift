import SwiftUI
import UniformTypeIdentifiers

struct CacheManagerView: View {
    @ObservedObject var controller: TranslationController
    @Environment(\.dismiss) private var dismiss

    @State private var searchText: String = ""
    @State private var entries: [CacheEntry] = []
    @State private var editingEntry: CacheEntry?
    @State private var editDraft: String = ""
    @State private var showClearAlert: Bool = false
    @State private var showImporter: Bool = false
    @State private var alertMessage: String?
    @State private var exportURL: URL?

    var body: some View {
        NavigationStack {
            List {
                if entries.isEmpty {
                    Text("Chưa có câu dịch nào được lưu cho hồ sơ '\(controller.settings.gameProfile)'.")
                        .foregroundStyle(.secondary)
                } else {
                    ForEach(entries) { entry in
                        Button {
                            editingEntry = entry
                            editDraft = entry.translatedText
                        } label: {
                            VStack(alignment: .leading, spacing: 4) {
                                HStack {
                                    Text(entry.translatedText)
                                        .font(.headline)
                                        .foregroundStyle(.primary)
                                    Spacer()
                                    if entry.isManual {
                                        Text("Sửa tay")
                                            .font(.caption2)
                                            .padding(.horizontal, 6)
                                            .padding(.vertical, 2)
                                            .background(Color.green.opacity(0.2))
                                            .foregroundStyle(.green)
                                            .clipShape(Capsule())
                                    }
                                    Text("×\(entry.hitCount)")
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                                Text(entry.sourceText)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }
                        .swipeActions(edge: .trailing) {
                            Button(role: .destructive) {
                                controller.cache.deleteEntry(
                                    id: entry.id,
                                    profile: entry.gameProfile,
                                    sourceLang: entry.sourceLang,
                                    targetLang: entry.targetLang,
                                    normalizedKey: entry.normalizedKey
                                )
                                reload()
                            } label: {
                                Label("Xóa", systemImage: "trash")
                            }
                        }
                    }
                }
            }
            .searchable(text: $searchText, prompt: "Tìm chữ gốc hoặc bản dịch...")
            .onChange(of: searchText) { _ in reload() }
            .navigationTitle("Cache (\(entries.count))")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Đóng") { dismiss() }
                }
                ToolbarItemGroup(placement: .topBarTrailing) {
                    if let url = exportURL {
                        ShareLink(item: url) {
                            Image(systemName: "square.and.arrow.up")
                        }
                    }
                    Button {
                        showImporter = true
                    } label: {
                        Image(systemName: "square.and.arrow.down")
                    }
                    Button(role: .destructive) {
                        showClearAlert = true
                    } label: {
                        Image(systemName: "trash")
                    }
                }
            }
            .onAppear {
                reload()
                prepareExportFile()
            }
            .alert("Sửa bản dịch (Ưu tiên vĩnh viễn)", isPresented: Binding(
                get: { editingEntry != nil },
                set: { if !$0 { editingEntry = nil } }
            )) {
                TextField("Bản dịch mới", text: $editDraft)
                Button("Lưu") {
                    if let e = editingEntry {
                        controller.cache.updateEntry(
                            id: e.id,
                            newTranslation: editDraft,
                            profile: e.gameProfile,
                            sourceLang: e.sourceLang,
                            targetLang: e.targetLang,
                            normalizedKey: e.normalizedKey
                        )
                        reload()
                        prepareExportFile()
                    }
                    editingEntry = nil
                }
                Button("Hủy", role: .cancel) { editingEntry = nil }
            } message: {
                Text(editingEntry?.sourceText ?? "")
            }
            .alert("Xóa toàn bộ Cache game này?", isPresented: $showClearAlert) {
                Button("Xóa sạch", role: .destructive) {
                    controller.cache.clearProfile(
                        profile: controller.settings.gameProfile,
                        sourceLang: controller.settings.sourceLang,
                        targetLang: controller.settings.targetLang
                    )
                    reload()
                }
                Button("Hủy", role: .cancel) {}
            }
            .fileImporter(isPresented: $showImporter, allowedContentTypes: [.json]) { result in
                switch result {
                case .success(let url):
                    let access = url.startAccessingSecurityScopedResource()
                    defer { if access { url.stopAccessingSecurityScopedResource() } }
                    do {
                        let data = try Data(contentsOf: url)
                        let count = try controller.cache.importJSON(data: data)
                        reload()
                        prepareExportFile()
                        alertMessage = "Đã nhập thành công \(count) mục vào Cache!"
                    } catch {
                        alertMessage = "Lỗi đọc file JSON: \(error.localizedDescription)"
                    }
                case .failure(let err):
                    alertMessage = err.localizedDescription
                }
            }
            .alert("Thông báo", isPresented: Binding(
                get: { alertMessage != nil },
                set: { if !$0 { alertMessage = nil } }
            )) {
                Button("OK") { alertMessage = nil }
            } message: {
                Text(alertMessage ?? "")
            }
        }
    }

    private func reload() {
        entries = controller.cache.listEntries(
            profile: controller.settings.gameProfile,
            sourceLang: controller.settings.sourceLang,
            targetLang: controller.settings.targetLang,
            search: searchText
        )
        controller.refreshCacheCount()
    }

    private func prepareExportFile() {
        guard let data = controller.cache.exportJSON(
            profile: controller.settings.gameProfile,
            sourceLang: controller.settings.sourceLang,
            targetLang: controller.settings.targetLang
        ) else { return }
        let fileURL = FileManager.default.temporaryDirectory
            .appendingPathComponent("\(controller.settings.gameProfile)_cache.json")
        try? data.write(to: fileURL)
        exportURL = fileURL
    }
}
