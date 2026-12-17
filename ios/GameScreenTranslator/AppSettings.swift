import Foundation

struct LanguageOption: Identifiable, Hashable {
    let code: String
    let displayName: String
    let promptName: String
    var id: String { code }
}

enum SupportedLanguages {
    static let all: [LanguageOption] = [
        LanguageOption(code: "auto", displayName: "Tự động nhận diện (Auto)", promptName: "Auto-detect"),
        LanguageOption(code: "en", displayName: "Tiếng Anh (English)", promptName: "English"),
        LanguageOption(code: "vi", displayName: "Tiếng Việt (Vietnamese)", promptName: "Vietnamese"),
        LanguageOption(code: "zh", displayName: "Tiếng Trung Giản thể (简体中文)", promptName: "Simplified Chinese"),
        LanguageOption(code: "zh-TW", displayName: "Tiếng Trung Phồn thể (繁體中文)", promptName: "Traditional Chinese"),
        LanguageOption(code: "ja", displayName: "Tiếng Nhật (日本語)", promptName: "Japanese"),
        LanguageOption(code: "ko", displayName: "Tiếng Hàn (한국어)", promptName: "Korean"),
        LanguageOption(code: "th", displayName: "Tiếng Thái (ไทย)", promptName: "Thai"),
        LanguageOption(code: "id", displayName: "Tiếng Indonesia", promptName: "Indonesian"),
        LanguageOption(code: "fr", displayName: "Tiếng Pháp (Français)", promptName: "French"),
        LanguageOption(code: "de", displayName: "Tiếng Đức (Deutsch)", promptName: "German"),
        LanguageOption(code: "es", displayName: "Tiếng Tây Ban Nha (Español)", promptName: "Spanish"),
        LanguageOption(code: "ru", displayName: "Tiếng Nga (Русский)", promptName: "Russian"),
    ]

    static var targetOptions: [LanguageOption] {
        all.filter { $0.code != "auto" }
    }

    static func promptName(for code: String) -> String {
        all.first(where: { $0.code == code })?.promptName ?? "English"
    }
}

final class AppSettings: ObservableObject {
    @Published var apiKey: String {
        didSet { UserDefaults.standard.set(apiKey, forKey: "gst_api_key") }
    }
    @Published var modelName: String {
        didSet { UserDefaults.standard.set(modelName, forKey: "gst_model_name") }
    }
    @Published var sourceLang: String {
        didSet { UserDefaults.standard.set(sourceLang, forKey: "gst_source_lang") }
    }
    @Published var targetLang: String {
        didSet { UserDefaults.standard.set(targetLang, forKey: "gst_target_lang") }
    }
    @Published var gameProfile: String {
        didSet { UserDefaults.standard.set(gameProfile, forKey: "gst_game_profile") }
    }
    @Published var gameContext: String {
        didSet { UserDefaults.standard.set(gameContext, forKey: "gst_game_context") }
    }
    @Published var availableModels: [String] = [
        "gemini-3.5-flash-lite",
        "gemini-2.5-flash",
        "gemini-3.5-flash",
        "gemini-flash-latest",
    ]

    init() {
        let defaults = UserDefaults.standard
        self.apiKey = defaults.string(forKey: "gst_api_key") ?? ""
        let savedModel = defaults.string(forKey: "gst_model_name") ?? "gemini-3.5-flash-lite"
        self.modelName = savedModel == "gemini-2.5-flash-lite" ? "gemini-3.5-flash-lite" : savedModel
        self.sourceLang = defaults.string(forKey: "gst_source_lang") ?? "en"
        self.targetLang = defaults.string(forKey: "gst_target_lang") ?? "vi"
        self.gameProfile = defaults.string(forKey: "gst_game_profile") ?? "default_game"
        self.gameContext = defaults.string(forKey: "gst_game_context") ?? "Game UI, menu, skill descriptions, items, and dialogue."
    }
}
