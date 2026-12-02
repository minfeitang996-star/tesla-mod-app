import SwiftUI

// MARK: - 黑匣子

struct BlackboxSection: View {
    @ObservedObject var client: BoardClient
    @Binding var confirmDelete: Bool

    private var bb: [String: Any] { client.auxDict("blackbox") }

    var body: some View {
        AppCard(icon: "R", tint: AppTheme.red, title: "黑匣子记录") {
            HStack {
                Text("状态").font(.system(size: 14)).foregroundColor(AppTheme.text2)
                Spacer()
                Pill(text: statusText, tone: bbOn ? .on : .off)
            }
            HStack(spacing: 10) {
                outlineButton("手动标记", color: AppTheme.blue) {
                    client.send("blackbox_mark", true)
                }
                outlineButton("清空全部", color: AppTheme.red) {
                    confirmDelete = true
                }
            }
        }
        .confirmationDialog("确定清空设备上全部黑匣子事件？", isPresented: $confirmDelete, titleVisibility: .visible) {
            Button("清空全部", role: .destructive) { client.send("blackbox_delete_all", true) }
            Button("取消", role: .cancel) {}
        }
    }

    private var bbOn: Bool { (bb["enabled"] as? NSNumber)?.boolValue ?? false }

    private var statusText: String {
        let armed = (bb["armed"] as? NSNumber)?.boolValue ?? false
        if !bbOn { return "关闭" }
        return armed ? "录制中" : "待命"
    }

    private func outlineButton(_ title: String, color: Color, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(.system(size: 14, weight: .semibold))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 12)
                .background(color.opacity(0.14), in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).stroke(color.opacity(0.3), lineWidth: 1))
                .foregroundColor(color)
        }
    }
}

// MARK: - 能力检测

struct TapCheckSection: View {
    @ObservedObject var client: BoardClient

    var body: some View {
        AppCard(icon: "T", tint: AppTheme.blue, title: "接线能力检测（只读）") {
            Text("监听几秒，汇报当前接的总线上各功能是否可用；纯只读，不发送任何帧。")
                .font(.system(size: 12)).foregroundColor(AppTheme.text2)
            Button {
                client.send("capability_recheck", true)
            } label: {
                Text("重新检测")
                    .font(.system(size: 14, weight: .semibold))
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 12)
                    .background(AppTheme.blue.opacity(0.14), in: RoundedRectangle(cornerRadius: 12))
                    .overlay(RoundedRectangle(cornerRadius: 12).stroke(AppTheme.blue.opacity(0.3), lineWidth: 1))
                    .foregroundColor(AppTheme.blue)
            }
        }
    }
}

// MARK: - 信号映射（进阶）

struct SignalMapSection: View {
    @ObservedObject var client: BoardClient

    @State private var did = ""
    @State private var apB = ""
    @State private var apS = ""
    @State private var apM = ""
    @State private var hoB = ""
    @State private var hoS = ""
    @State private var hoM = ""
    @State private var sid = ""
    @State private var sHi = ""
    @State private var sLo = ""
    @State private var loaded = false

    var body: some View {
        DisclosureGroup {
            VStack(spacing: 10) {
                field("DAS id (0x..)", $did)
                field("AP 字节/位移/掩码", $apB, $apS, $apM)
                field("手握 字节/位移/掩码", $hoB, $hoS, $hoM)
                field("转向 id (0x..)", $sid)
                field("转向 高/低字节", $sHi, $sLo)
                Button {
                    let csv = [did, apB, apS, apM, hoB, hoS, hoM, sid, sHi, sLo]
                        .map { $0.isEmpty ? "0" : $0 }
                        .joined(separator: ",")
                    client.saveSigCsv(csv)
                } label: {
                    Text("保存映射")
                        .font(.system(size: 14, weight: .semibold))
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 12)
                        .background(AppTheme.accent.opacity(0.16), in: RoundedRectangle(cornerRadius: 12))
                        .overlay(RoundedRectangle(cornerRadius: 12).stroke(AppTheme.accent.opacity(0.3), lineWidth: 1))
                        .foregroundColor(AppTheme.accent)
                }
            }
            .padding(.top, 4)
            .onAppear { prefill() }
        } label: {
            Label("信号映射（进阶，14.x）", systemImage: "slider.horizontal.2.square")
                .font(.system(size: 14, weight: .semibold))
                .foregroundColor(AppTheme.text2)
        }
        .padding(16)
        .background(AppTheme.card, in: RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).stroke(AppTheme.border, lineWidth: 1))
    }

    private func prefill() {
        guard !loaded else { return }
        loaded = true
        did = hex(client.int("cfg_das_id"))
        apB = s(client.int("cfg_apb"))
        apS = s(client.int("cfg_aps"))
        apM = hex(client.int("cfg_apm"))
        hoB = s(client.int("cfg_hob"))
        hoS = s(client.int("cfg_hos"))
        hoM = hex(client.int("cfg_hom"))
        sid = hex(client.int("cfg_steer_id"))
        sHi = s(client.int("cfg_shi"))
        sLo = s(client.int("cfg_slo"))
    }

    private func s(_ v: Int) -> String { v >= 0 ? "\(v)" : "" }
    private func hex(_ v: Int) -> String { v > 0 ? "0x\(String(v, radix: 16, uppercase: true))" : "0" }

    private func field(_ label: String, _ a: Binding<String>, _ b: Binding<String>? = nil, _ c: Binding<String>? = nil) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label).font(.system(size: 12)).foregroundColor(AppTheme.text2)
            HStack(spacing: 8) {
                textField(a)
                if let b = b { textField(b) }
                if let c = c { textField(c) }
            }
        }
    }

    private func textField(_ v: Binding<String>) -> some View {
        TextField("0", text: v)
            .textInputAutocapitalization(.never)
            .disableAutocorrection(true)
            .font(.system(size: 13, design: .monospaced))
            .padding(8)
            .background(AppTheme.card2, in: RoundedRectangle(cornerRadius: 8))
    }
}

// MARK: - WiFi 配置

struct WifiSection: View {
    @ObservedObject var client: BoardClient
    @State private var ssid = ""
    @State private var pass = ""
    @State private var hidden = false
    @State private var staSsid = ""
    @State private var staPass = ""
    @State private var host = ""
    @State private var loaded = false
    @State private var showConfirm = false

    var body: some View {
        DisclosureGroup {
            VStack(spacing: 12) {
                textRow("AP 名称", $ssid)
                textRow("AP 密码（留空不改）", $pass, secret: true)
                Toggle("隐藏热点", isOn: $hidden).tint(AppTheme.accent)
                Divider().foregroundColor(AppTheme.border)
                textRow("连接 WiFi 名（可选）", $staSsid)
                textRow("WiFi 密码（可选）", $staPass, secret: true)
                textRow("主机名（路由器显示）", $host)
                Button {
                    showConfirm = true
                } label: {
                    Text("保存并重启 WiFi")
                        .font(.system(size: 14, weight: .semibold))
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 12)
                        .background(AppTheme.yellow.opacity(0.16), in: RoundedRectangle(cornerRadius: 12))
                        .overlay(RoundedRectangle(cornerRadius: 12).stroke(AppTheme.yellow.opacity(0.3), lineWidth: 1))
                        .foregroundColor(AppTheme.yellow)
                }
            }
            .padding(.top, 4)
            .onAppear { prefill() }
        } label: {
            Label("WiFi 配置", systemImage: "wifi")
                .font(.system(size: 14, weight: .semibold))
                .foregroundColor(AppTheme.text2)
        }
        .padding(16)
        .background(AppTheme.card, in: RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).stroke(AppTheme.border, lineWidth: 1))
        .confirmationDialog("WiFi 设置将写入并重启设备，确定继续？", isPresented: $showConfirm, titleVisibility: .visible) {
            Button("保存并重启", role: .destructive) {
                client.saveWifi(ssid: ssid, pass: pass, hidden: hidden,
                                staSsid: staSsid, staPass: staPass, host: host)
            }
            Button("取消", role: .cancel) {}
        }
    }

    private func prefill() {
        guard !loaded else { return }
        loaded = true
        ssid = client.string("wifi_ssid") ?? ""
        hidden = client.bool("wifi_hidden")
        staSsid = client.string("wifi_sta_ssid") ?? ""
        host = client.string("wifi_hostname") ?? ""
    }

    private func textRow(_ label: String, _ v: Binding<String>, secret: Bool = false) -> some View {
        HStack {
            Text(label).font(.system(size: 13)).foregroundColor(AppTheme.text2)
            Spacer()
            TextField(secret ? "留空不改" : "", text: v)
                .textInputAutocapitalization(.never)
                .disableAutocorrection(true)
                .font(.system(size: 13, design: .monospaced))
                .multilineTextAlignment(.trailing)
                .frame(width: 150)
                .padding(8)
                .background(AppTheme.card2, in: RoundedRectangle(cornerRadius: 8))
        }
    }
}

// MARK: - 系统

struct SystemSection: View {
    @ObservedObject var client: BoardClient
    @Binding var confirmRestart: Bool
    @Binding var confirmFormat: Bool
    @State private var sleepSecs: Int = -1
    @State private var sleepLoaded = false

    var body: some View {
        AppCard(icon: "D", tint: AppTheme.text2, title: "设备与系统") {
            VStack(spacing: 10) {
                row("固件", client.string("fw_version") ?? "--")
                row("编译时间", client.string("fw_build") ?? "--")
                row("板子", client.string("board") ?? "--")
                row("WiFi 客户端", countText(client.int("wifi_clients")))
                row("空闲内存", client.int("heap_free") >= 0 ? "\(client.int("heap_free")) B" : "--")
                row("堆最小", client.int("heap_min") >= 0 ? "\(client.int("heap_min")) B" : "--")
                row("栈剩余", client.int("stack_free") >= 0 ? "\(client.int("stack_free")) B" : "--")
                row("本次上电重启", countText(client.int("restart_count")))
                row("累计启动", client.int("boot_seq") > 0 ? "第 \(client.int("boot_seq")) 次" : "--")
                row("运行时间", uptimeText(client.int("uptime_s")))
                row("上次运行", uptimeText(client.int("prev_up_s")))
                row("重启账本", ledgerText)
                row("上次重启", reasonText, color: reasonColor)
                row("重启来源", tagText, color: tagText == "--" ? AppTheme.text2 : AppTheme.yellow)
                row("供电判定", verdictText, color: verdictColor)
                row("最长循环", loopText)
                row("OTA 分区", client.int("ota_partition") >= 0 ? "\(client.int("ota_partition"))" : "--")
                HStack {
                    Text("空闲休眠").font(.system(size: 13)).foregroundColor(AppTheme.text2)
                    Spacer()
                    Stepper(value: sleepBinding, in: 10...3600) {
                        Text(sleepSecs >= 0 ? "\(sleepSecs) 秒" : "--")
                            .font(.system(size: 13, design: .monospaced))
                            .foregroundColor(AppTheme.text)
                    }
                }
                HStack(spacing: 10) {
                    Button { confirmRestart = true } label: {
                        Text("重启设备")
                            .font(.system(size: 14, weight: .semibold))
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 12)
                            .background(AppTheme.yellow.opacity(0.16), in: RoundedRectangle(cornerRadius: 12))
                            .overlay(RoundedRectangle(cornerRadius: 12).stroke(AppTheme.yellow.opacity(0.3), lineWidth: 1))
                            .foregroundColor(AppTheme.yellow)
                    }
                    Button { confirmFormat = true } label: {
                        Text("格式化 SD")
                            .font(.system(size: 14, weight: .semibold))
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 12)
                            .background(AppTheme.red.opacity(0.14), in: RoundedRectangle(cornerRadius: 12))
                            .overlay(RoundedRectangle(cornerRadius: 12).stroke(AppTheme.red.opacity(0.3), lineWidth: 1))
                            .foregroundColor(AppTheme.red)
                    }
                }
            }
            .onAppear { prefillSleep() }
        }
        .confirmationDialog("确定重启板子？", isPresented: $confirmRestart, titleVisibility: .visible) {
            Button("重启", role: .destructive) { client.getAction("/restart") }
            Button("取消", role: .cancel) {}
        }
        .confirmationDialog("格式化会清空 SD 卡上全部数据，确定继续？", isPresented: $confirmFormat, titleVisibility: .visible) {
            Button("格式化", role: .destructive) { client.postAction("/sdformat") }
            Button("取消", role: .cancel) {}
        }
    }

    private func row(_ k: String, _ v: String, color: Color = AppTheme.text) -> some View {
        HStack {
            Text(k).font(.system(size: 13)).foregroundColor(AppTheme.text2)
            Spacer()
            Text(v).font(.system(size: 13, design: .monospaced)).foregroundColor(color)
        }
    }

    private func countText(_ value: Int) -> String {
        value >= 0 ? "\(value)" : "--"
    }

    private var sleepBinding: Binding<Int> {
        Binding(
            get: { sleepSecs >= 0 ? sleepSecs : 60 },
            set: { sleepSecs = $0; client.send("sleep", $0 * 1000) }
        )
    }

    private func prefillSleep() {
        guard !sleepLoaded else { return }
        sleepLoaded = true
        let ms = client.int("sleep_ms")
        sleepSecs = ms >= 10000 ? ms / 1000 : 60
    }

    // MARK: - 重启 / 供电 / 循环健康诊断

    private let resetNames = ["未知复位", "上电", "欠压 Brownout", "崩溃 Panic",
                              "看门狗", "软件重启", "深睡唤醒", "外部复位针", "USB 复位"]
    private let verdictNames = ["未知", "未睡眠·无法判定", "切换电（随车断电）", "常电",
                                "欠压（查接线）", "崩溃（与供电无关）", "USB 供电·无法判定"]

    private var resetCode: Int { client.int("reset_reason") }
    private var verdictCode: Int { client.int("power_verdict") }

    /// 这次上电之前，是谁让板子重启的（固件在重启前写下的标记）
    private var tagText: String {
        let t = client.string("rst_tag") ?? ""
        switch t {
        case "ota":      return "刷固件（OTA）"
        case "web-ui":   return "手动点了重启"
        case "wifi-cfg": return "保存 WiFi 配置"
        case "factory":  return "恢复出厂"
        case "":         return "--"
        default:         return t
        }
    }

    /// 持久化累计的重启次数（写 NVS，掉电不丢）
    private var ledgerText: String {
        guard client.int("boot_seq") > 0 else { return "--" }
        let sw = client.int("rst_sw"), wdt = client.int("rst_wdt")
        let pan = client.int("rst_panic"), br = client.int("rst_brown")
        return "软 \(sw) · 狗 \(wdt) · panic \(pan) · 欠压 \(br)"
    }

    private func uptimeText(_ s: Int) -> String {
        guard s >= 0 else { return "--" }
        if s < 60 { return "\(s) 秒" }
        let h = s / 3600, m = (s % 3600) / 60
        return h > 0 ? "\(h) 小时 \(m) 分" : "\(m) 分 \(s % 60) 秒"
    }

    private var reasonText: String {
        guard resetCode >= 0, resetCode < resetNames.count else { return "--" }
        return resetNames[resetCode]
    }

    private var reasonColor: Color {
        switch resetCode {
        case 2, 3, 4: return AppTheme.red
        case 5: return AppTheme.yellow
        default: return AppTheme.text
        }
    }

    private var verdictText: String {
        guard verdictCode >= 0, verdictCode < verdictNames.count else { return "--" }
        return verdictNames[verdictCode]
    }

    private var verdictColor: Color {
        switch verdictCode {
        case 4: return AppTheme.red
        case 3: return AppTheme.yellow
        case 2: return AppTheme.accent
        default: return AppTheme.text
        }
    }

    private var loopText: String {
        let lp = client.dict("loop")
        guard let us = lp["max_us"] as? NSNumber else { return "--" }
        let ms = us.doubleValue / 1000.0
        let stage = lp["stage"] as? String ?? ""
        let slow = (lp["slow"] as? NSNumber)?.intValue ?? 0
        return String(format: "%.1f ms · %@ · 慢帧 %d", ms, stage, slow)
    }
}
