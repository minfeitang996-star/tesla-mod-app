import Foundation
import Combine

/// 与板子通信：轮询 GET /api/status，POST /api/cmd 发指令。
/// 鉴权走 Basic Auth（admin / AP 密码）。
@MainActor
final class BoardClient: ObservableObject {
    @Published var host: String {
        didSet {
            UserDefaults.standard.set(host, forKey: "board_host")
            refresh()
        }
    }
    @Published var reachable = false
    @Published var status: [String: Any] = [:]
    @Published var lastError: String?

    private let user = "admin"
    private let pass = "12345678"
    private var session: URLSession!
    private var timer: Timer?

    init() {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 4
        cfg.timeoutIntervalForResource = 6
        session = URLSession(configuration: cfg)
        host = UserDefaults.standard.string(forKey: "board_host") ?? "192.168.4.1"
        startPolling()
    }

    // MARK: - 请求构造

    private func normalizedHost() -> String {
        var h = host.trimmingCharacters(in: .whitespacesAndNewlines)
        if h.isEmpty { h = "192.168.4.1" }
        if !h.hasPrefix("http://") && !h.hasPrefix("https://") {
            h = "http://" + h
        }
        return h
    }

    private func url(_ path: String) -> URL? {
        URL(string: normalizedHost() + path)
    }

    private func authorized(_ req: inout URLRequest) {
        let cred = Data("\(user):\(pass)".utf8).base64EncodedString()
        req.setValue("Basic \(cred)", forHTTPHeaderField: "Authorization")
    }

    // MARK: - 轮询

    private func startPolling() {
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: 2.0, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.refresh() }
        }
        refresh()
    }

    func refresh() {
        guard let u = url("/api/status") else { return }
        var req = URLRequest(url: u)
        authorized(&req)
        req.cachePolicy = .reloadIgnoringLocalCacheData

        session.dataTask(with: req) { [weak self] data, _, err in
            DispatchQueue.main.async {
                guard let self = self else { return }
                if let err = err {
                    self.reachable = false
                    self.lastError = err.localizedDescription
                    return
                }
                guard let data = data,
                      let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                    self.reachable = false
                    self.lastError = "状态解析失败"
                    return
                }
                self.status = obj
                self.reachable = true
                self.lastError = nil
            }
        }.resume()
    }

    // MARK: - 指令

    func send(_ cmd: String, _ value: Any?) {
        guard let u = url("/api/cmd") else { return }
        var req = URLRequest(url: u)
        req.httpMethod = "POST"
        authorized(&req)
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let body: [String: Any] = ["cmd": cmd, "value": value ?? NSNull()]
        req.httpBody = try? JSONSerialization.data(withJSONObject: body)

        session.dataTask(with: req) { _, _, _ in
            DispatchQueue.main.async { [weak self] in
                self?.refresh()
            }
        }.resume()
    }

    // MARK: - 状态取值（容错）

    func bool(_ key: String) -> Bool {
        (status[key] as? NSNumber)?.boolValue ?? false
    }

    func int(_ key: String) -> Int {
        (status[key] as? NSNumber)?.intValue ?? -1
    }

    func double(_ key: String) -> Double? {
        (status[key] as? NSNumber)?.doubleValue
    }

    func string(_ key: String) -> String? {
        status[key] as? String
    }

    func dict(_ key: String) -> [String: Any] {
        status[key] as? [String: Any] ?? [:]
    }

    func array(_ key: String) -> [Any] {
        status[key] as? [Any] ?? []
    }
}
