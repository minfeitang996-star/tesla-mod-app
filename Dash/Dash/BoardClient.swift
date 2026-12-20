import Foundation
import Combine

/// 仪表版专用：只保留「读状态 + 发指令」两件事。
/// GET /api/status 1Hz 轮询（仪表要求低延迟，比主 App 的 2s 快一倍），POST /api/cmd 发指令；
/// 鉴权走 Basic Auth（admin / AP 密码，跟固件网页一致）。
///
/// v2.3：默认连挡位板 192.168.5.1（热点 Tesla-Gear）。EAP 板 192.168.4.1 在设置里
/// 一键切回，选过的地址会记在 UserDefaults，下次启动直接用它。
/// 两台板子的固定地址（v2.3 起挡位板是 192.168.5.1，热点 Tesla-Gear；EAP 板照旧 192.168.4.1）
enum BoardPreset {
    static let gearHost = "192.168.5.1"
    static let eapHost  = "192.168.4.1"
}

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
        host = UserDefaults.standard.string(forKey: "board_host") ?? BoardPreset.gearHost
        startPolling()
    }

    // MARK: - 请求构造

    private func normalizedHost() -> String {
        var h = host.trimmingCharacters(in: .whitespacesAndNewlines)
        if h.isEmpty { h = BoardPreset.gearHost }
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
        timer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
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
            DispatchQueue.main.async { [weak self] in self?.refresh() }
        }.resume()
    }

    /// v2.8：把「允许换挡 + 哪只滚轮换挡」一次性写进板子（固件 v13.0 起支持，存 NVS 断电不丢）。
    /// swc = 总开关，swc_left / swc_right = 左/右滚轮是否参与换挡。
    func pushGearSwc(gearEnabled: Bool, side: String) {
        send("swc", gearEnabled)
        send("swc_left", side == "left")
        send("swc_right", side == "right")
    }

    /// v2.14：AP 免打扰（固件 v13.6 起）—— 总开关 / 方式 / 间隔，一次写进板子 NVS。
    /// nag_mode：0 无感（0x370 扭矩） / 1 左滚轮（音量 ±1 格） / 2 右滚轮（AP 速度 ±1 码）
    /// nag_int：间隔 1 / 2 / 3 秒
    func pushNag(on: Bool, mode: Int, interval: Int) {
        send("nag_on", on)
        send("nag_mode", mode)
        send("nag_int", interval)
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

    // MARK: - 固件上传（走固件自带 /update，传完板子自己重启）

    @Published var otaBusy = false
    @Published var otaText = ""
    @Published var otaFailed = false
    /// v2.12：记下这次选的包，刷完回读板子版本好对照，不再靠人记。
    @Published var otaFileName = ""
    @Published var otaFileSize = 0
    /// v2.13：板子上一次 OTA 的真实回话（HTTP 状态 + 原文），刷不进去就看这一行
    @Published var otaHttpStatus = 0
    @Published var otaBoardReply = ""

    /// 板载内部温度（℃）：固件 web_dashboard.cpp 上报 `chip_temp_c`，读不到返回 nil。
    /// 纯只读新增，不改既有状态取值链路。
    var chipTemp: Double? { double("chip_temp_c") }

    /// v2.12：板子自己报的固件版本（固件 v13.x 起 /api/status 带 fw_version / fw_build）
    var boardFwVersion: String? { string("fw_version") }
    var boardFwBuild: String? { string("fw_build") }
    var boardFwText: String {
        guard reachable else { return "未连接" }
        guard let v = boardFwVersion, !v.isEmpty else { return "老固件没上报版本" }
        let b = boardFwBuild ?? ""
        return b.isEmpty ? v : "\(v) · \(b)"
    }

    private var otaTimer: Timer?

    func uploadFirmware(_ fileURL: URL) {
        guard !otaBusy else { return }
        // v2.13：板子没连上就别假装在传 —— 之前进度条走满，其实一个字节都没到板子
        guard reachable else {
            otaFailed = true
            otaHttpStatus = 0
            otaBoardReply = ""
            otaText = "板子没连上（\(host) 打不通）：先连 Tesla-Gear 热点，连上再刷"
            return
        }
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

        let boundary = "----DashBoundary\(Int(Date().timeIntervalSince1970))"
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

        otaBusy = true
        otaFailed = false
        otaFileName = name
        otaFileSize = data.count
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
        // v2.13：只有「HTTP 200 且正文正好 OK」才算板子收下了。板子的规矩写在
        // web_dashboard.cpp 里：成功 send(200,"text/plain","OK")，失败 send(500,"FAIL: …")。
        otaHttpStatus = http.statusCode
        otaBoardReply = txt.isEmpty ? "(没回内容)" : txt
        if http.statusCode == 200 && txt.uppercased() == "OK" {
            otaFailed = false
            otaText = "板子已确认写入（HTTP 200 · OK）：正在重启，等 20 秒再连，回来对照版本号"
        } else if http.statusCode == 200 {
            otaFailed = true
            otaText = "板子回了 200 但不是 OK：这次不算刷成功（\(replyShort(txt))）"
        } else if http.statusCode == 401 {
            otaFailed = true
            otaText = "板子要密码（HTTP 401）：App 里用的 admin / 12345678 跟板子热点密码对不上"
        } else {
            otaFailed = true
            otaText = "板子拒绝（HTTP \(http.statusCode)）：\(explainReply(txt))"
        }
        refresh()
    }

    private func replyShort(_ s: String) -> String {
        s.count > 90 ? String(s.prefix(90)) + "…" : s
    }

    /// 把板子那串英文报错翻成人话；翻不出来就把原文摆出来，不再吞掉
    private func explainReply(_ raw: String) -> String {
        let s = raw.isEmpty ? "(没回内容)" : raw
        let low = s.lowercased()
        let head: String
        if low.contains("invalid esp32 image magic") {
            head = "这个 bin 直接刷不了（多半选成了带 bootloader 的全量包，要选 ~1.1MB 的 OTA 包）"
        } else if low.contains("no ota partition") {
            head = "板子没有 OTA 分区，只能数据线刷全量包"
        } else if low.contains("exceeds ota partition") {
            head = "包比板子的 OTA 分区还大"
        } else if low.contains("update.begin") {
            head = "板子写 flash 失败"
        } else if low.contains("must be .bin") {
            head = "板子只收 .bin 文件"
        } else if low.contains("authentication") {
            head = "板子要密码：admin / 热点密码"
        } else {
            head = ""
        }
        return head.isEmpty ? replyShort(s) : "\(head)。板子原话：\(replyShort(s))"
    }
}
