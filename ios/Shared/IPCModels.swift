import Foundation

/// Shared data contract between BroadcastUploadExtension and Host App over local loopback IPC.
public enum IPCConstants {
    public static let port: UInt16 = 48921
    public static let baseURL = "http://127.0.0.1:\(port)"
}

public struct OCRTextBlock: Codable, Hashable {
    public let text: String
    /// Normalized coordinates (0.0 ... 1.0) in top-left origin
    public let x: Double
    public let y: Double
    public let w: Double
    public let h: Double
    public let confidence: Double

    public init(text: String, x: Double, y: Double, w: Double, h: Double, confidence: Double) {
        self.text = text
        self.x = x
        self.y = y
        self.w = w
        self.h = h
        self.confidence = confidence
    }
}

public struct FramePayload: Codable {
    public let dhash: UInt64
    public let timestamp: Double
    public let blocks: [OCRTextBlock]

    public init(dhash: UInt64, timestamp: Double, blocks: [OCRTextBlock]) {
        self.dhash = dhash
        self.timestamp = timestamp
        self.blocks = blocks
    }
}

public struct TranslatedItem: Codable, Identifiable, Hashable {
    public let id: String
    public let sourceText: String
    public let translatedText: String
    public let fromCache: Bool
    public let matchType: String // "exact" | "template" | "fuzzy" | "screen" | "api" | "pending"

    public init(
        sourceText: String,
        translatedText: String,
        fromCache: Bool,
        matchType: String
    ) {
        self.id = "\(sourceText)|\(translatedText)|\(matchType)"
        self.sourceText = sourceText
        self.translatedText = translatedText
        self.fromCache = fromCache
        self.matchType = matchType
    }
}
