import CoreMedia
import CoreVideo
import Foundation
import ImageIO
import ReplayKit
import Vision

/// Ultra-lightweight ReplayKit Broadcast Upload Extension (< 20 MB RAM).
/// Captures game frames (portrait & landscape), skips static frames via zero-alloc dHash,
/// runs on-device Apple Vision OCR on Neural Engine, and streams text blocks to the Host App
/// over loopback 127.0.0.1:48921.
final class SampleHandler: RPBroadcastSampleHandler {
    private let processQueue = DispatchQueue(label: "com.gametranslator.broadcast.ocr", qos: .userInitiated)
    private var isProcessing = false
    private var lastProcessedTime: CFTimeInterval = 0
    private var lastSentDHash: UInt64 = 0
    private var hasSentFirstFrame = false

    private let minIntervalSeconds: CFTimeInterval = 0.38
    private let dhashDiffThreshold: Int = 3

    private lazy var urlSession: URLSession = {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 1.5
        cfg.timeoutIntervalForResource = 2.0
        cfg.waitsForConnectivity = false
        return URLSession(configuration: cfg)
    }()

    override func broadcastStarted(withSetupInfo setupInfo: [String: NSObject]?) {
        hasSentFirstFrame = false
        lastSentDHash = 0
        lastProcessedTime = 0
    }

    override func broadcastFinished() {
        urlSession.invalidateAndCancel()
    }

    override func processSampleBuffer(_ sampleBuffer: CMSampleBuffer, with sampleBufferType: RPSampleBufferType) {
        guard sampleBufferType == .video else { return }

        let now = CFAbsoluteTimeGetCurrent()
        if isProcessing || (now - lastProcessedTime) < minIntervalSeconds {
            return
        }

        guard let pixelBuffer = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
        let orientation = extractOrientation(from: sampleBuffer)

        // Zero-allocation 64-bit dHash directly from CVPixelBuffer memory
        let dhash = computeFastDHash(pixelBuffer: pixelBuffer)
        if hasSentFirstFrame && (dhash ^ lastSentDHash).nonzeroBitCount <= dhashDiffThreshold {
            lastProcessedTime = now
            return
        }

        isProcessing = true
        lastProcessedTime = now

        processQueue.async { [weak self] in
            guard let self = self else { return }
            defer { self.isProcessing = false }

            autoreleasepool {
                let blocks = self.runVisionOCR(pixelBuffer: pixelBuffer, orientation: orientation)
                self.lastSentDHash = dhash
                self.hasSentFirstFrame = true
                let payload = FramePayload(dhash: dhash, timestamp: Date().timeIntervalSince1970, blocks: blocks)
                self.postFrameToHostApp(payload)
            }
        }
    }

    private func extractOrientation(from sampleBuffer: CMSampleBuffer) -> CGImagePropertyOrientation {
        if let attachment = CMGetAttachment(sampleBuffer, key: RPVideoSampleOrientationKey as CFString, attachmentModeOut: nil) as? NSNumber,
           let orient = CGImagePropertyOrientation(rawValue: attachment.uint32Value) {
            return orient
        }
        return .up
    }

    /// Computes a 64-bit dHash directly from the luma plane (YCbCr) or BGRA buffer with zero heap allocations.
    private func computeFastDHash(pixelBuffer: CVPixelBuffer) -> UInt64 {
        CVPixelBufferLockBaseAddress(pixelBuffer, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(pixelBuffer, .readOnly) }

        let cols = 9
        let rows = 8
        var samples = [UInt8](repeating: 0, count: rows * cols)

        let planeCount = CVPixelBufferGetPlaneCount(pixelBuffer)
        if planeCount >= 1, let base = CVPixelBufferGetBaseAddressOfPlane(pixelBuffer, 0) {
            let width = CVPixelBufferGetWidthOfPlane(pixelBuffer, 0)
            let height = CVPixelBufferGetHeightOfPlane(pixelBuffer, 0)
            let bytesPerRow = CVPixelBufferGetBytesPerRowOfPlane(pixelBuffer, 0)
            guard width > cols && height > rows else { return 0 }
            let ptr = base.assumingMemoryBound(to: UInt8.self)
            for r in 0..<rows {
                let y = (r * height) / rows
                let rowOffset = y * bytesPerRow
                for c in 0..<cols {
                    let x = (c * width) / cols
                    samples[r * cols + c] = ptr[rowOffset + x]
                }
            }
        } else if let base = CVPixelBufferGetBaseAddress(pixelBuffer) {
            let width = CVPixelBufferGetWidth(pixelBuffer)
            let height = CVPixelBufferGetHeight(pixelBuffer)
            let bytesPerRow = CVPixelBufferGetBytesPerRow(pixelBuffer)
            guard width > cols && height > rows else { return 0 }
            let ptr = base.assumingMemoryBound(to: UInt8.self)
            for r in 0..<rows {
                let y = (r * height) / rows
                let rowOffset = y * bytesPerRow
                for c in 0..<cols {
                    let x = (c * width) / cols
                    let px = rowOffset + x * 4
                    // Fast integer luma approximation from BGRA
                    let b = Int(ptr[px])
                    let g = Int(ptr[px + 1])
                    let red = Int(ptr[px + 2])
                    samples[r * cols + c] = UInt8((red * 77 + g * 150 + b * 29) >> 8)
                }
            }
        }

        var hash: UInt64 = 0
        for r in 0..<rows {
            let baseIdx = r * cols
            for c in 0..<8 {
                hash = (hash << 1) | (samples[baseIdx + c + 1] > samples[baseIdx + c] ? 1 : 0)
            }
        }
        return hash
    }

    private func runVisionOCR(pixelBuffer: CVPixelBuffer, orientation: CGImagePropertyOrientation) -> [OCRTextBlock] {
        var detected: [OCRTextBlock] = []
        let request = VNRecognizeTextRequest { req, _ in
            guard let observations = req.results as? [VNRecognizedTextObservation] else { return }
            for obs in observations {
                guard let candidate = obs.topCandidates(1).first else { continue }
                let text = candidate.string.trimmingCharacters(in: .whitespacesAndNewlines)
                let conf = Double(candidate.confidence)
                guard conf >= 0.45 && !text.isEmpty else { continue }
                let box = obs.boundingBox
                // Vision origin is bottom-left; flip Y to top-left
                let topY = max(0.0, 1.0 - box.origin.y - box.size.height)
                detected.append(
                    OCRTextBlock(
                        text: text,
                        x: box.origin.x,
                        y: topY,
                        w: box.size.width,
                        h: box.size.height,
                        confidence: conf
                    )
                )
            }
        }
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        request.automaticallyDetectsLanguage = true

        let handler = VNImageRequestHandler(cvPixelBuffer: pixelBuffer, orientation: orientation, options: [:])
        try? handler.perform([request])

        detected.sort { lhs, rhs in
            let rowA = Int(lhs.y * 25.0)
            let rowB = Int(rhs.y * 25.0)
            if rowA != rowB { return rowA < rowB }
            return lhs.x < rhs.x
        }
        return detected
    }

    private func postFrameToHostApp(_ payload: FramePayload) {
        guard let url = URL(string: "\(IPCConstants.baseURL)/frame"),
              let body = try? JSONEncoder().encode(payload) else { return }
        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = body
        let task = urlSession.dataTask(with: req) { _, _, _ in }
        task.resume()
    }
}
