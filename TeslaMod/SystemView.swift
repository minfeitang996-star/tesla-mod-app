import SwiftUI

// MARK: - 黑匣子

struct BlackboxSection: View {
    @ObservedObject var client: BoardClient
    @Binding var confirmDelete: Bool

    private var bb: [String: Any] { client.auxDict("blackbox") }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("黑匣子记录")
                .font(.system(size: 13, weight: .semibold))
                .foregroundColor(.secondary)
                .padding(.leading, 4)
            VStack(spacing: 10) {
                HStack {
                    Text("状态").font(.system(size: 13)).foregroundColor(.secondary)
                    Spacer()
                    Text(statusText)
                        .font(.system(size: 13, design: .monospaced))
                }
                HStack(spacing: 10) {
                    Button {
                        client.send("blackbox_mark", true)
                    } label: {
                        Text("手动标记")
                            .font(.system(size: 14, weight: .semibold))
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 12)
                            .background(Color.blue.opacity(0.9))
                            .foregroundColor(.white)
                            .cornerRadius(12)
                    }
                    Button {
                        confirmDelete = true
                    } label: {
                        Text("清空全部")
                            .font(.system(size: 14, weight: .semibold))
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 12)
                            .background(Color.red.opacity(0.85))
                            .foregroundColor(.white)
                            .cornerRadius(12)
                    }
                }
            }
            .padding(12)
            .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 14))
        }
        .confirmationDialog("确定清空设备上全部黑匣子事件？", isPresented: $confirmDelete, titleVisibility: .visible) {
            Button("清空全部", role: .destructive) {
                client.send("blackbox_delete_all", true)
            }
            Button("取消", role: .cancel) {}
        }
    }

    private var statusText: String {
        let on = (bb["enabled"] as? NSNumber)?.boolValue ?? false
        let armed = (bb["armed"] as? NSNumber)?.boolValue ?? false
        if !on { return "关闭" }
        return armed ? "录制中" : "待命"
    }
}

// MARK: - 能力检测

struct TapCheckSection: View {
    @ObservedObject var client: BoardClient

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("接线能力检测（只读）")
                .font(.system(size: 13, weight: .semibold))
                .foregroundColor(.secondary)
                .padding(.leading, 4)
            VStack(spacing: 10) {
                Text("监听几秒，汇报当前接的总线上各功能是否可用；纯只读，不发送任何帧。")
                    .font(.system(size: 12))
                    .foregroundColor(.secondary)
                Button {
                    client.send("capability_recheck", true)
                } label: {
                    Text("重新检测")
                        .font(.system(size: 14, weight: .semibold))
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 12)
                        .background(Color.blue.opacity(0.9))
                        .foregroundColor(.white)
                        .cornerRadius(12)
                }
            }
            .padding(12)
            .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 14))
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
            VStack(spacing: 8) {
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
                        .background(Color.blue.opacity(0.9))
                        .foregroundColor(.white)
                        .cornerRadius(12)
                }
            }
            .onAppear { prefill() }
        } label: {
            Text("信号映射（进阶，14.x）")
                .font(.system(size: 13, weight: .semibold))
                .foregroundColor(.secondary)
        }
        .padding(12)
        .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 14))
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
            Text(label).font(.system(size: 12)).foregroundColor(.secondary)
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
            .background(Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))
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
            VStack(spacing: 10) {
                textRow("AP 名称", $ssid)
                textRow("AP 密码（留空不改）", $pass, secret: true)
                Toggle("隐藏热点", isOn: $hidden).tint(.blue)
                Divider().opacity(0.2)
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
                        .background(Color.orange.opacity(0.9))
                        .foregroundColor(.white)
                        .cornerRadius(12)
                }
            }
            .onAppear { prefill() }
        } label: {
            Text("WiFi 配置")
                .font(.system(size: 13, weight: .semibold))
                .foregroundColor(.secondary)
        }
        .padding(12)
        .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 14))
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
            Text(label).font(.system(size: 13)).foregroundColor(.secondary)
            Spacer()
            TextField(secret ? "留空不改" : "", text: v)
                .textInputAutocapitalization(.never)
                .disableAutocorrection(true)
                .font(.system(size: 13, design: .monospaced))
                .multilineTextAlignment(.trailing)
                .frame(width: 150)
                .padding(8)
                .background(Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))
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
        VStack(alignment: .leading, spacing: 10) {
            Text("设备与系统")
                .font(.system(size: 13, weight: .semibold))
                .foregroundColor(.secondary)
                .padding(.leading, 4)
            VStack(spacing: 8) {
                row("固件", client.string("fw_version") ?? "--")
                row("编译时间", client.string("fw_build") ?? "--")
                row("板子", client.string("board") ?? "--")
                row("运行时长", uptimeText)
                row("WiFi 客户端", "\(client.int("wifi_clients"))")
                row("空闲内存", client.int("heap_free") >= 0 ? "\(client.int("heap_free")) B" : "--")
                row("栈剩余", client.int("stack_free") >= 0 ? "\(client.int("stack_free")) B" : "--")
                row("重启次数", "\(client.int("restart_count"))")
                row("OTA 分区", client.int("ota_partition") >= 0 ? "\(client.int("ota_partition"))" : "--")
                HStack {
                    Text("空闲休眠").font(.system(size: 13)).foregroundColor(.secondary)
                    Spacer()
                    Stepper(value: sleepBinding, in: 10...3600) {
                        Text(sleepSecs >= 0 ? "\(sleepSecs) 秒" : "--")
                            .font(.system(size: 13, design: .monospaced))
                    }
                }
                HStack(spacing: 10) {
                    Button {
                        confirmRestart = true
                    } label: {
                        Text("重启设备")
                            .font(.system(size: 14, weight: .semibold))
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 12)
                            .background(Color.yellow.opacity(0.9))
                            .foregroundColor(.black)
                            .cornerRadius(12)
                    }
                    Button {
                        confirmFormat = true
                    } label: {
                        Text("格式化 SD")
                            .font(.system(size: 14, weight: .semibold))
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 12)
                            .background(Color.red.opacity(0.85))
                            .foregroundColor(.white)
                            .cornerRadius(12)
                    }
                }
            }
            .padding(12)
            .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 14))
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

    private func row(_ k: String, _ v: String) -> some View {
        HStack {
            Text(k).font(.system(size: 13)).foregroundColor(.secondary)
            Spacer()
            Text(v).font(.system(size: 13, design: .monospaced))
        }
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

    private var uptimeText: String {
        let s = client.int("uptime_s")
        guard s >= 0 else { return "--" }
        let h = s / 3600, m = (s % 3600) / 60, sec = s % 60
        return String(format: "%02d:%02d:%02d", h, m, sec)
    }
}
