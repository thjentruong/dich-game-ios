import AVFoundation
import AVKit
import CoreMedia
import CoreVideo
import SwiftUI
import UIKit

/// Renders live Vietnamese translation cards into an AVSampleBufferDisplayLayer
/// hosted inside an iOS Picture-in-Picture (PiP) floating window over any game.
final class PiPManager: NSObject, ObservableObject {
    @Published var isPiPActive: Bool = false
    @Published var statusText: String = "PiP chưa bật"

    let displayLayer = AVSampleBufferDisplayLayer()
    private var pipController: AVPictureInPictureController?
    private var heartbeatTimer: Timer?
    private var latestItems: [TranslatedItem] = []
    private var latestFooter: String = "Đang chờ màn hình game..."

    private let renderSize = CGSize(width: 720, height: 420)

    override init() {
        super.init()
        displayLayer.videoGravity = .resizeAspect
        displayLayer.backgroundColor = UIColor(red: 0.06, green: 0.09, blue: 0.16, alpha: 1.0).cgColor
        setupAudioSession()
        setupPiP()
        renderCurrentFrame()
    }

    private func setupAudioSession() {
        do {
            let session = AVAudioSession.sharedInstance()
            // .mixWithOthers keeps game audio playing normally while PiP floats on top!
            try session.setCategory(.playback, mode: .moviePlayback, options: [.mixWithOthers])
            try session.setActive(true)
        } catch {
            statusText = "Lỗi AVAudioSession: \(error.localizedDescription)"
        }
    }

    private func setupPiP() {
        guard AVPictureInPictureController.isPictureInPictureSupported() else {
            statusText = "Thiết bị không hỗ trợ Picture-in-Picture."
            return
        }
        let contentSource = AVPictureInPictureController.ContentSource(
            sampleBufferDisplayLayer: displayLayer,
            playbackDelegate: self
        )
        let controller = AVPictureInPictureController(contentSource: contentSource)
        controller.delegate = self
        controller.canStartPictureInPictureAutomaticallyFromInline = true
        self.pipController = controller
    }

    func startPiP() {
        setupAudioSession()
        renderCurrentFrame()
        startHeartbeat()
        guard let pip = pipController else {
            statusText = "Không khởi tạo được PiP Controller."
            return
        }
        if !pip.isPictureInPictureActive {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.15) {
                pip.startPictureInPicture()
            }
        }
    }

    func stopPiP() {
        stopHeartbeat()
        if let pip = pipController, pip.isPictureInPictureActive {
            pip.stopPictureInPicture()
        }
    }

    func updateContent(items: [TranslatedItem], footer: String) {
        DispatchQueue.main.async {
            self.latestItems = items
            self.latestFooter = footer
            self.renderCurrentFrame()
        }
    }

    private func startHeartbeat() {
        stopHeartbeat()
        heartbeatTimer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
            self?.renderCurrentFrame()
        }
    }

    private func stopHeartbeat() {
        heartbeatTimer?.invalidate()
        heartbeatTimer = nil
    }

    func renderCurrentFrame() {
        if displayLayer.status == .failed {
            displayLayer.flush()
        }
        guard let sampleBuffer = createSampleBuffer(items: latestItems, footer: latestFooter) else {
            return
        }
        displayLayer.enqueue(sampleBuffer)
    }

    private func createSampleBuffer(items: [TranslatedItem], footer: String) -> CMSampleBuffer? {
        let width = Int(renderSize.width)
        let height = Int(renderSize.height)

        var pixelBuffer: CVPixelBuffer?
        let attrs: [String: Any] = [
            kCVPixelBufferCGImageCompatibilityKey as String: true,
            kCVPixelBufferCGBitmapContextCompatibilityKey as String: true,
            kCVPixelBufferIOSurfacePropertiesKey as String: [:],
        ]
        let status = CVPixelBufferCreate(
            kCFAllocatorDefault,
            width,
            height,
            kCVPixelFormatType_32BGRA,
            attrs as CFDictionary,
            &pixelBuffer
        )
        guard status == kCVReturnSuccess, let pb = pixelBuffer else { return nil }

        CVPixelBufferLockBaseAddress(pb, [])
        defer { CVPixelBufferUnlockBaseAddress(pb, []) }

        guard let baseAddr = CVPixelBufferGetBaseAddress(pb) else { return nil }
        let bytesPerRow = CVPixelBufferGetBytesPerRow(pb)
        let colorSpace = CGColorSpaceCreateDeviceRGB()
        guard let ctx = CGContext(
            data: baseAddr,
            width: width,
            height: height,
            bitsPerComponent: 8,
            bytesPerRow: bytesPerRow,
            space: colorSpace,
            bitmapInfo: CGBitmapInfo.byteOrder32Little.rawValue | CGImageAlphaInfo.premultipliedFirst.rawValue
        ) else { return nil }

        // Flip coordinate system to top-left origin for UIKit text drawing
        ctx.translateBy(x: 0, y: CGFloat(height))
        ctx.scaleBy(x: 1.0, y: -1.0)

        UIGraphicsPushContext(ctx)
        defer { UIGraphicsPopContext() }

        // Dark translucent-style game HUD backdrop
        UIColor(red: 0.06, green: 0.09, blue: 0.16, alpha: 1.0).setFill()
        UIRectFill(CGRect(origin: .zero, size: renderSize))

        // Header bar
        let headerRect = CGRect(x: 0, y: 0, width: renderSize.width, height: 42)
        UIColor(red: 0.09, green: 0.14, blue: 0.25, alpha: 1.0).setFill()
        UIRectFill(headerRect)

        let titleAttrs: [NSAttributedString.Key: Any] = [
            .font: UIFont.systemFont(ofSize: 18, weight: .bold),
            .foregroundColor: UIColor(red: 0.22, green: 0.74, blue: 0.97, alpha: 1.0),
        ]
        ("Dịch Game AI  •  \(footer)" as NSString).draw(
            in: CGRect(x: 16, y: 10, width: renderSize.width - 32, height: 26),
            withAttributes: titleAttrs
        )

        if items.isEmpty {
            let emptyAttrs: [NSAttributedString.Key: Any] = [
                .font: UIFont.systemFont(ofSize: 22, weight: .medium),
                .foregroundColor: UIColor(white: 0.7, alpha: 1.0),
            ]
            ("Mở game lên và bật Ghi màn hình\nBản dịch sẽ tự hiện tại đây (xanh lá = Cache)" as NSString).draw(
                in: CGRect(x: 24, y: 140, width: renderSize.width - 48, height: 120),
                withAttributes: emptyAttrs
            )
        } else {
            var y: CGFloat = 52
            let maxY = renderSize.height - 14
            for item in items.prefix(8) {
                let cardH: CGFloat = 44
                if y + cardH > maxY { break }

                let cardRect = CGRect(x: 14, y: y, width: renderSize.width - 28, height: cardH)
                let path = UIBezierPath(roundedRect: cardRect, cornerRadius: 8)
                UIColor(red: 0.12, green: 0.17, blue: 0.28, alpha: 1.0).setFill()
                path.fill()

                // Left accent strip: Green = Cache | Cyan = Gemini | Amber = Pending
                let accent: UIColor
                if item.matchType == "pending" {
                    accent = UIColor(red: 0.96, green: 0.62, blue: 0.04, alpha: 1.0)
                } else if item.fromCache {
                    accent = UIColor(red: 0.13, green: 0.77, blue: 0.37, alpha: 1.0)
                } else {
                    accent = UIColor(red: 0.22, green: 0.74, blue: 0.97, alpha: 1.0)
                }
                accent.setFill()
                UIBezierPath(roundedRect: CGRect(x: 14, y: y + 4, width: 5, height: cardH - 8), cornerRadius: 2.5).fill()

                let mainAttrs: [NSAttributedString.Key: Any] = [
                    .font: UIFont.systemFont(ofSize: 20, weight: .bold),
                    .foregroundColor: UIColor.white,
                ]
                let subAttrs: [NSAttributedString.Key: Any] = [
                    .font: UIFont.systemFont(ofSize: 12, weight: .regular),
                    .foregroundColor: UIColor(white: 0.65, alpha: 1.0),
                ]
                (item.translatedText as NSString).draw(
                    in: CGRect(x: 28, y: y + 3, width: renderSize.width - 52, height: 24),
                    withAttributes: mainAttrs
                )
                ("[\(item.matchType.uppercased())] \(item.sourceText)" as NSString).draw(
                    in: CGRect(x: 28, y: y + 26, width: renderSize.width - 52, height: 16),
                    withAttributes: subAttrs
                )
                y += cardH + 6
            }
        }

        var formatDesc: CMVideoFormatDescription?
        CMVideoFormatDescriptionCreateForImageBuffer(
            allocator: kCFAllocatorDefault,
            imageBuffer: pb,
            formatDescriptionOut: &formatDesc
        )
        guard let fmt = formatDesc else { return nil }

        let now = CMClockGetTime(CMClockGetHostTimeClock())
        var timing = CMSampleTimingInfo(
            duration: CMTime(value: 1, timescale: 30),
            presentationTimeStamp: now,
            decodeTimeStamp: .invalid
        )

        var sampleBuffer: CMSampleBuffer?
        CMSampleBufferCreateReadyWithImageBuffer(
            allocator: kCFAllocatorDefault,
            imageBuffer: pb,
            formatDescription: fmt,
            sampleTiming: &timing,
            sampleBufferOut: &sampleBuffer
        )

        if let sb = sampleBuffer {
            let attachments = CMSampleBufferGetSampleAttachmentsArray(sb, createIfNecessary: true)
            if let arr = attachments, CFArrayGetCount(arr) > 0 {
                let dict = unsafeBitCast(CFArrayGetValueAtIndex(arr, 0), to: CFMutableDictionary.self)
                CFDictionarySetValue(
                    dict,
                    Unmanaged.passUnretained(kCMSampleAttachmentKey_DisplayImmediately).toOpaque(),
                    Unmanaged.passUnretained(kCFBooleanTrue).toOpaque()
                )
            }
        }
        return sampleBuffer
    }
}

extension PiPManager: AVPictureInPictureControllerDelegate {
    func pictureInPictureControllerDidStartPictureInPicture(_ pictureInPictureController: AVPictureInPictureController) {
        DispatchQueue.main.async {
            self.isPiPActive = true
            self.statusText = "Cửa sổ nổi PiP đang chạy — hãy chuyển sang game!"
        }
    }

    func pictureInPictureControllerDidStopPictureInPicture(_ pictureInPictureController: AVPictureInPictureController) {
        DispatchQueue.main.async {
            self.isPiPActive = false
            self.statusText = "Đã tắt cửa sổ nổi PiP."
        }
    }

    func pictureInPictureController(_ pictureInPictureController: AVPictureInPictureController, failedToStartPictureInPictureWithError error: Error) {
        DispatchQueue.main.async {
            self.isPiPActive = false
            self.statusText = "Không bật được PiP: \(error.localizedDescription)"
        }
    }
}

extension PiPManager: AVPictureInPictureSampleBufferPlaybackDelegate {
    func pictureInPictureController(_ pictureInPictureController: AVPictureInPictureController, setPlaying playing: Bool) {}

    func pictureInPictureControllerTimeRangeForPlayback(_ pictureInPictureController: AVPictureInPictureController) -> CMTimeRange {
        CMTimeRange(start: .negativeInfinity, duration: .positiveInfinity)
    }

    func pictureInPictureControllerIsPlaybackPaused(_ pictureInPictureController: AVPictureInPictureController) -> Bool {
        false
    }

    func pictureInPictureController(_ pictureInPictureController: AVPictureInPictureController, didTransitionToRenderSize newRenderSize: CMVideoDimensions) {
        renderCurrentFrame()
    }

    func pictureInPictureController(_ pictureInPictureController: AVPictureInPictureController, skipByInterval skipInterval: CMTime, completion completionHandler: @escaping () -> Void) {
        completionHandler()
    }
}

/// Hosts the AVSampleBufferDisplayLayer inside SwiftUI so PiP can launch cleanly.
struct PiPHostView: UIViewRepresentable {
    let displayLayer: AVSampleBufferDisplayLayer

    final class ContainerView: UIView {
        var displayLayer: AVSampleBufferDisplayLayer?
        override func layoutSubviews() {
            super.layoutSubviews()
            displayLayer?.frame = bounds
        }
    }

    func makeUIView(context: Context) -> ContainerView {
        let view = ContainerView()
        view.backgroundColor = .clear
        view.displayLayer = displayLayer
        displayLayer.frame = view.bounds
        view.layer.addSublayer(displayLayer)
        return view
    }

    func updateUIView(_ uiView: ContainerView, context: Context) {
        displayLayer.frame = uiView.bounds
    }
}
