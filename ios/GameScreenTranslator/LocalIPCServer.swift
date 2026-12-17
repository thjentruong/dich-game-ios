import Foundation
import Network

/// Lightweight local HTTP server on 127.0.0.1:48921.
/// Receives OCR frames from BroadcastUploadExtension without requiring App Groups entitlements
/// (works seamlessly on free Apple ID sideloads via Sideloadly / AltStore).
final class LocalIPCServer {
    private var listener: NWListener?
    private let queue = DispatchQueue(label: "com.gametranslator.ipc", qos: .userInitiated)
    private let onFrame: (FramePayload) -> Void

    init(onFrame: @escaping (FramePayload) -> Void) {
        self.onFrame = onFrame
    }

    func start() {
        stop()
        do {
            let params = NWParameters.tcp
            params.allowLocalEndpointReuse = true
            let port = NWEndpoint.Port(rawValue: IPCConstants.port)!
            let newListener = try NWListener(using: params, on: port)
            newListener.newConnectionHandler = { [weak self] conn in
                self?.handleConnection(conn)
            }
            newListener.start(queue: queue)
            self.listener = newListener
        } catch {
            print("[LocalIPCServer] Failed to start listener: \(error)")
        }
    }

    func stop() {
        listener?.cancel()
        listener = nil
    }

    private func handleConnection(_ connection: NWConnection) {
        connection.start(queue: queue)
        receiveAll(connection: connection, buffer: Data())
    }

    private func receiveAll(connection: NWConnection, buffer: Data) {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 262_144) { [weak self] data, _, isComplete, error in
            guard let self = self else {
                connection.cancel()
                return
            }
            var acc = buffer
            if let data = data {
                acc.append(data)
            }

            if let separatorRange = acc.range(of: Data("\r\n\r\n".utf8)) {
                let headerData = acc[..<separatorRange.lowerBound]
                let bodyStart = separatorRange.upperBound
                let contentLength = self.parseContentLength(headerData)
                let currentBodyCount = acc.count - bodyStart

                if currentBodyCount >= contentLength || isComplete {
                    let bodyData = acc[bodyStart..<min(acc.count, bodyStart + max(0, contentLength))]
                    self.processRequest(headerData: headerData, bodyData: Data(bodyData), connection: connection)
                    return
                }
            }

            if isComplete || error != nil {
                connection.cancel()
                return
            }
            self.receiveAll(connection: connection, buffer: acc)
        }
    }

    private func parseContentLength(_ headerData: Data) -> Int {
        guard let headerStr = String(data: headerData, encoding: .utf8) else { return 0 }
        for line in headerStr.split(separator: "\r\n") {
            let lower = line.lowercased()
            if lower.hasPrefix("content-length:") {
                let val = line.dropFirst("content-length:".count).trimmingCharacters(in: .whitespaces)
                return Int(val) ?? 0
            }
        }
        return 0
    }

    private func processRequest(headerData: Data, bodyData: Data, connection: NWConnection) {
        let headerStr = String(data: headerData, encoding: .utf8) ?? ""
        let firstLine = headerStr.split(separator: "\r\n").first ?? ""

        if firstLine.contains("POST /frame") {
            if let payload = try? JSONDecoder().decode(FramePayload.self, from: bodyData) {
                onFrame(payload)
            }
            sendResponse(connection: connection, status: "200 OK", body: "{\"ok\":true}")
        } else {
            sendResponse(connection: connection, status: "200 OK", body: "{\"status\":\"alive\"}")
        }
    }

    private func sendResponse(connection: NWConnection, status: String, body: String) {
        let bodyBytes = Data(body.utf8)
        let response = "HTTP/1.1 \(status)\r\nContent-Type: application/json\r\nContent-Length: \(bodyBytes.count)\r\nConnection: close\r\n\r\n"
        var full = Data(response.utf8)
        full.append(bodyBytes)
        connection.send(content: full, completion: .contentProcessed { _ in
            connection.cancel()
        })
    }
}
