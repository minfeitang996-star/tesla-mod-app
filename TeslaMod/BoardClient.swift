import Foundation
import Combine

/// 与板子通信：轮询 GET /api/status（1Hz 状态）与 GET /api/aux（黑匣子/能力/画像，慢轮询），
/// POST /api/cmd 发指令；鉴权走 Basic Auth（admin / AP 密码）。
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
    @Published var aux: [String: Any] = [:]
    @Published var lastError: String?

    private let user = "admin"
    private let pass = "12345678"
    private var session: URLSession!
    private var timer: Timer?
    private var auxTick = 0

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
            Task { @MainActor in
                self?.refresh()
                self?.auxTick += 1
                if self?.auxTick ?? 0 % 3 == 0 { self?.refreshAux() }
            }
        }
        refresh()
        refreshAux()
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

    func refreshAux() {
        guard let u = url("/api/aux") else { return }
        var req = URLRequest(url: u)
        authorized(&req)
        req.cachePolicy = .reloadIgnoringLocalCacheData
        session.dataTask(with: req) { [weak self] data, _, _ in
            DispatchQueue.main.async {
                guard let data = data,
                      let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return }
                self?.aux = obj
            }
        }.resume()
    }

    /// 用已验证可用的 URLSession 把根页面 HTML 取回来（自动解 gzip、带认证），
    /// 交给网页壳 loadHTMLString 渲染，绕开 WKWebView 直连时对压缩/重定向响应的兼容问题。
    func fetchRootHTML(_ completion: @escaping (String?, String?) -> Void) {
        guard let u = url("/") else { completion(nil, "地址无效"); return }
        var req = URLRequest(url: u)
        authorized(&req)
        req.cachePolicy = .reloadIgnoringLocalCacheData

        session.dataTask(with: req) { data, _, err in
            DispatchQueue.main.async {
                if let err = err {
                    completion(nil, err.localizedDescription)
                    return
                }
                guard let data = data,
                      let html = String(data: data, encoding: .utf8),
                      !html.isEmpty else {
                    completion(nil, "页面内容为空")
                    return
                }
                completion(html, nil)
            }
        }.resume()
    }

    // MARK: - 指令与动作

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

    /// 通用 GET 动作（如 /restart）。
    func getAction(_ path: String) {
        guard let u = url(path) else { return }
        var req = URLRequest(url: u)
        authorized(&req)
        session.dataTask(with: req) { _, _, _ in
            DispatchQueue.main.async { [weak self] in self?.refresh() }
        }.resume()
    }

    /// 通用 POST 动作（如 /sdformat）。
    func postAction(_ path: String) {
        guard let u = url(path) else { return }
        var req = URLRequest(url: u)
        req.httpMethod = "POST"
        authorized(&req)
        session.dataTask(with: req) { _, _, _ in
            DispatchQueue.main.async { [weak self] in self?.refresh() }
        }.resume()
    }

    func saveWifi(ssid: String, pass: String, hidden: Bool,
                   staSsid: String, staPass: String, host: String) {
        var body: [String: Any] = [
            "ssid": ssid,
            "pass": pass.isEmpty ? "***" : pass,
            "hidden": hidden,
            "sta_ssid": staSsid,
            "sta_pass": staPass.isEmpty ? "***" : staPass,
            "host": host
        ]
        if staSsid.isEmpty { body["sta_pass"] = "" }
        send("wifi_cfg", body)
    }

    func saveSigCsv(_ csv: String) {
        send("sig_cfg", csv)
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

    func auxDict(_ key: String) -> [String: Any] {
        aux[key] as? [String: Any] ?? [:]
    }
}
