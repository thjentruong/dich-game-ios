import SwiftUI

struct ContentView: View {
    @StateObject private var controller = TranslationController()
    @State private var showAPIKey = false
    @State private var showCacheSheet = false

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 16) {
                    launchCard
                    statsSection
                    apiSection
                    languageAndGameSection
                }
                .padding()
            }
            .background(Color(red: 0.05, green: 0.08, blue: 0.14).ignoresSafeArea())
            .navigationTitle("Dịch Game AI")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        showCacheSheet = true
                    } label: {
                        Label("Cache (\(controller.cachedEntriesCount))", systemImage: "books.vertical.fill")
                    }
                }
            }
            .sheet(isPresented: $showCacheSheet) {
                CacheManagerView(controller: controller)
            }
        }
        .preferredColorScheme(.dark)
    }

    // MARK: - Step-by-step PiP + ReplayKit Launch Card

    private var launchCard: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Chạy dịch đè lên game (2 bước)")
                .font(.headline)
                .foregroundStyle(.cyan)

            // Live PiP preview surface (required to be mounted in view hierarchy for PiP)
            PiPHostView(displayLayer: controller.pipManager.displayLayer)
                .frame(height: 155)
                .clipShape(RoundedRectangle(cornerRadius: 12))
                .overlay(
                    RoundedRectangle(cornerRadius: 12)
                        .stroke(Color.cyan.opacity(0.45), lineWidth: 1)
                )

            HStack(spacing: 10) {
                Button {
                    if controller.pipManager.isPiPActive {
                        controller.pipManager.stopPiP()
                    } else {
                        controller.pipManager.startPiP()
                    }
                } label: {
                    HStack {
                        Image(systemName: controller.pipManager.isPiPActive ? "pip.exit" : "pip.enter")
                        Text(controller.pipManager.isPiPActive ? "Tắt PiP" : "1. Bật cửa sổ PiP")
                            .fontWeight(.semibold)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 12)
                    .background(controller.pipManager.isPiPActive ? Color.orange : Color.blue)
                    .foregroundStyle(.white)
                    .clipShape(RoundedRectangle(cornerRadius: 10))
                }

                HStack(spacing: 6) {
                    BroadcastPickerView()
                        .frame(width: 44, height: 44)
                    Text("2. Ghi màn hình")
                        .font(.subheadline)
                        .fontWeight(.semibold)
                        .foregroundStyle(.white)
                }
                .padding(.horizontal, 12)
                .frame(maxWidth: .infinity, minHeight: 44)
                .background(Color.red.opacity(0.85))
                .clipShape(RoundedRectangle(cornerRadius: 10))
            }

            Text("Bấm (1) mở hộp nổi PiP → bấm (2) chọn 'Dịch Game Screen Capture' → vuốt ra mở game. Chữ dịch sẽ hiện liên tục trong hộp PiP mà không tắt tiếng game.")
                .font(.caption)
                .foregroundStyle(.secondary)

            Text(controller.statusMessage)
                .font(.caption)
                .foregroundStyle(controller.isErrorStatus ? .red : .green)
        }
        .padding()
        .background(Color(red: 0.09, green: 0.13, blue: 0.22))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    // MARK: - Live Telemetry

    private var statsSection: some View {
        HStack(spacing: 10) {
            statTile(title: "Đã nhớ Cache", value: "\(controller.cachedEntriesCount)", color: .green)
            statTile(title: "Lấy từ Cache", value: "\(controller.cacheHits)", color: .mint)
            statTile(title: "Gọi Gemini", value: "\(controller.apiCalls)", color: .cyan)
        }
    }

    private func statTile(title: String, value: String, color: Color) -> some View {
        VStack(spacing: 4) {
            Text(value)
                .font(.title3.bold())
                .foregroundStyle(color)
            Text(title)
                .font(.caption2)
                .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 10)
        .background(Color(red: 0.09, green: 0.13, blue: 0.22))
        .clipShape(RoundedRectangle(cornerRadius: 12))
    }

    // MARK: - Google AI Studio API Config

    private var apiSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Google AI Studio (Gemini API)")
                .font(.headline)
                .foregroundStyle(.cyan)

            HStack {
                if showAPIKey {
                    TextField("Dán API Key...", text: $controller.settings.apiKey)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                } else {
                    SecureField("Dán API Key...", text: $controller.settings.apiKey)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                }
                Button {
                    showAPIKey.toggle()
                } label: {
                    Image(systemName: showAPIKey ? "eye.slash" : "eye")
                        .foregroundStyle(.secondary)
                }
            }
            .padding(10)
            .background(Color.black.opacity(0.3))
            .clipShape(RoundedRectangle(cornerRadius: 8))

            HStack {
                Picker("Model", selection: $controller.settings.modelName) {
                    ForEach(controller.settings.availableModels, id: \.self) { m in
                        Text(m).tag(m)
                    }
                }
                .pickerStyle(.menu)
                .tint(.white)

                Spacer()

                Button("↻ Tải model") {
                    controller.loadAvailableModels()
                }
                .buttonStyle(.bordered)
                .disabled(controller.isBusyTesting)

                Button("Thử Key") {
                    controller.testAPIKey()
                }
                .buttonStyle(.borderedProminent)
                .disabled(controller.isBusyTesting)
            }
        }
        .padding()
        .background(Color(red: 0.09, green: 0.13, blue: 0.22))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }

    // MARK: - Language & Game Profile Config

    private var languageAndGameSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Ngôn ngữ & Hồ sơ Game")
                .font(.headline)
                .foregroundStyle(.cyan)

            HStack {
                Picker("Nguồn", selection: $controller.settings.sourceLang) {
                    ForEach(SupportedLanguages.all) { lang in
                        Text(lang.displayName).tag(lang.code)
                    }
                }
                .pickerStyle(.menu)
                .onChange(of: controller.settings.sourceLang) { _ in controller.refreshCacheCount() }

                Button {
                    if controller.settings.sourceLang != "auto" {
                        let tmp = controller.settings.sourceLang
                        controller.settings.sourceLang = controller.settings.targetLang
                        controller.settings.targetLang = tmp
                        controller.refreshCacheCount()
                    }
                } label: {
                    Image(systemName: "arrow.left.arrow.right")
                        .padding(6)
                }

                Picker("Đích", selection: $controller.settings.targetLang) {
                    ForEach(SupportedLanguages.targetOptions) { lang in
                        Text(lang.displayName).tag(lang.code)
                    }
                }
                .pickerStyle(.menu)
                .onChange(of: controller.settings.targetLang) { _ in controller.refreshCacheCount() }
            }

            TextField("Tên Game Profile (VD: arknights)", text: $controller.settings.gameProfile)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .padding(10)
                .background(Color.black.opacity(0.3))
                .clipShape(RoundedRectangle(cornerRadius: 8))
                .onChange(of: controller.settings.gameProfile) { _ in controller.refreshCacheCount() }

            TextField("Ngữ cảnh game (VD: Game RPG, giữ HP/MP)", text: $controller.settings.gameContext)
                .padding(10)
                .background(Color.black.opacity(0.3))
                .clipShape(RoundedRectangle(cornerRadius: 8))
        }
        .padding()
        .background(Color(red: 0.09, green: 0.13, blue: 0.22))
        .clipShape(RoundedRectangle(cornerRadius: 14))
    }
}
