import ReplayKit
import SwiftUI

/// Wraps Apple's RPSystemBroadcastPickerView and dynamically matches the embedded
/// BroadcastUploadExtension bundle ID even after Sideloadly / AltStore re-signing.
struct BroadcastPickerView: UIViewRepresentable {
    func makeUIView(context: Context) -> RPSystemBroadcastPickerView {
        let picker = RPSystemBroadcastPickerView(frame: CGRect(x: 0, y: 0, width: 52, height: 52))
        if let mainId = Bundle.main.bundleIdentifier {
            picker.preferredExtension = "\(mainId).broadcast"
        }
        picker.showsMicrophoneButton = false
        for subview in picker.subviews {
            if let btn = subview as? UIButton {
                let config = UIImage.SymbolConfiguration(pointSize: 24, weight: .bold)
                btn.setImage(UIImage(systemName: "record.circle.fill", withConfiguration: config), for: .normal)
                btn.tintColor = .white
            }
        }
        return picker
    }

    func updateUIView(_ uiView: RPSystemBroadcastPickerView, context: Context) {}
}
