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

    /// 状态轮询间隔。原来是 2 s，滚轮换挡的「当前挡位 / 上次结果」要 2 秒才动一次，
    /// 看起来就是"按了半天没反应"。0.5 s 足够顺，也还扛得住这块板子的 web 服务。
    static let statusPollSeconds: TimeInterval = 0.5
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
        timer = Timer.scheduledTimer(withTimeInterval: BoardClient.statusPollSeconds, repeats: true) { [weak self] _ in
            Task { @MainActor in
                guard let self = self else { return }
                self.refresh()
                self.auxTick += 1
                // /api/aux 是黑匣子/能力/画像那套重接口，10 个状态周期（约 5 s）拉一次即可。
                if self.auxTick % 10 == 0 { self.refreshAux() }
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

    // MARK: - 固件上传（走固件自带的 /update，传完板子自己重启）

    @Published var otaBusy = false
    @Published var otaText = ""
    @Published var otaFailed = false

    private var otaTimer: Timer?
    private var otaSession: URLSession?

    func uploadFirmware(_ fileURL: URL) {
        guard !otaBusy else { return }
        let name = fileURL.lastPathComponent
        guard name.lowercased().hasSuffix(".bin") else {
            otaFailed = true; otaText = "只能选 .bin 固件文件"; return
        }
        let scoped = fileURL.startAccessingSecurityScopedResource()
        defer { if scoped { fileURL.stopAccessingSecurityScopedResource() } }
        guard let data = try? Data(contentsOf: fileURL) else {
            otaFailed = true; otaText = "读不到这个文件"; return
        }
        if data.count < 32 * 1024 {
            otaFailed = true; otaText = "文件只有 \(data.count) B，不像 ESP32 固件"; return
        }
        guard let u = url("/update") else {
            otaFailed = true; otaText = "地址不对，先填板子 IP"; return
        }

        let boundary = "----TeslaModBoundary\(Int(Date().timeIntervalSince1970))"
        var body = Data()
        body.append("--\(boundary)\r\n".data(using: .utf8)!)
        body.append("Content-Disposition: form-data; name=\"firmware\"; filename=\"\(name)\"\r\n".data(using: .utf8)!)
        body.append("Content-Type: application/octet-stream\r\n\r\n".data(using: .utf8)!)
        body.append(data)
        body.append("\r\n--\(boundary)--\r\n".data(using: .utf8)!)

        var req = URLRequest(url: u)
        req.httpMethod = "POST"
        req.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        authorized(&req)

        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 120
        cfg.timeoutIntervalForResource = 300
        let s = URLSession(configuration: cfg)
        otaSession = s

        otaBusy = true
        otaFailed = false
        otaText = "上传中 0%（\(data.count / 1024) KB）"

        let task = s.uploadTask(with: req, from: body) { [weak self] d, resp, err in
            DispatchQueue.main.async { self?.finishOta(resp: resp, data: d, error: err) }
        }
        task.resume()

        otaTimer?.invalidate()
        otaTimer = Timer.scheduledTimer(withTimeInterval: 0.25, repeats: true) { [weak self] _ in
            Task { @MainActor in
                guard let self = self else { return }
                let p = task.progress.fractionCompleted
                if p > 0 && p < 0.999 {
                    self.otaText = "上传中 \(Int(p * 100))%（\(data.count / 1024) KB）"
                }
            }
        }
    }

    private func finishOta(resp: URLResponse?, data: Data?, error: Error?) {
        otaTimer?.invalidate()
        otaTimer = nil
        otaBusy = false
        if let error = error {
            otaFailed = true
            otaText = "上传失败：\(error.localizedDescription)"
            return
        }
        guard let http = resp as? HTTPURLResponse else {
            otaFailed = true
            otaText = "没有收到板子的响应"
            return
        }
        let txt = (data.flatMap { String(data: $0, encoding: .utf8) } ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if http.statusCode == 200 {
            otaFailed = false
            otaText = "上传完成：板子正在重启，等 20 秒再连（重连后看版本号对不对）"
        } else {
            otaFailed = true
            otaText = "失败 \(http.statusCode)：\(txt.isEmpty ? "无返回内容" : txt)"
        }
        refresh()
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
