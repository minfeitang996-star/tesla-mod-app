import SwiftUI

struct DashboardView: View {
    @ObservedObject var client: BoardClient

    var body: some View {
        ScrollView {
            VStack(spacing: 14) {
                connectionBar
                activateCard
                statusCards
                switchesSection
                accelSection
                hwSection
            }
            .padding(12)
        }
        .background(Color.black.ignoresSafeArea())
        .navigationTitle("车控助手")
        .navigationBarTitleDisplayMode(.inline)
    }

    // MARK: - 连接栏

    private var connectionBar: some View {
        HStack(spacing: 10) {
            Circle()
                .fill(client.reachable ? Color.green : Color.red)
                .frame(width: 10, height: 10)
            TextField("板子地址", text: $client.host)
                .textInputAutocapitalization(.never)
                .disableAutocorrection(true)
                .font(.system(size: 14, design: .monospaced))
                .padding(8)
                .background(Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))
            Button {
                client.refresh()
            } label: {
                Image(systemName: "arrow.clockwise")
                    .font(.system(size: 15, weight: .semibold))
                    .padding(9)
                    .background(Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))
            }
        }
    }

    // MARK: - 激活按钮

    private var active: Bool { client.int("op_mode") == 1 }

    private var activateCard: some View {
        VStack(spacing: 8) {
            Button {
                client.send("mode", nil)
            } label: {
                HStack {
                    Image(systemName: active ? "power.circle.fill" : "power.circle")
                    Text(active ? "停用" : "激活")
                        .font(.system(size: 18, weight: .bold))
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 16)
                .background(active ? Color.red.opacity(0.9) : Color.green.opacity(0.9))
                .foregroundColor(.white)
                .cornerRadius(14)
            }

            let apOn = client.bool("ap_active")
            Text(apOn ? "AP 进行中" : (active ? "已激活，等待 AP 接合" : "未激活"))
                .font(.system(size: 13))
                .foregroundColor(.secondary)
        }
        .padding(12)
        .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 14))
    }

    // MARK: - 状态卡片

    private var statusCards: some View {
        LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 12) {
            card("车辆状态") {
                line("检测到", client.bool("can_vehicle_detected") ? "是" : "否")
                line("AP", client.bool("ap_active") ? "进行中" : "待机")
                line("硬件", hwName)
                line("帧/秒", fpsText)
            }
            card("CAN 统计") {
                line("接收", "\(client.int("rx_count"))")
                line("发送", "\(client.int("tx_count"))")
                line("总线错误", "\(client.int("bus_error_count"))")
                line("丢失/失败", "\(client.int("rx_missed_count")) / \(client.int("tx_failed_count"))")
            }
            card("电池 BMS") {
                let b = client.dict("bms")
                let v = b["voltage"] as? NSNumber
                let c = b["current"] as? NSNumber
                let soc = b["soc"] as? NSNumber
                line("电压", v != nil ? String(format: "%.1f V", v!.doubleValue) : "--")
                line("电流", c != nil ? String(format: "%.1f A", c!.doubleValue) : "--")
                line("SOC", soc != nil ? String(format: "%.1f %%", soc!.doubleValue) : "--")
                let tmin = b["temp_min"] as? NSNumber, tmax = b["temp_max"] as? NSNumber
                line("温度", (tmin != nil && tmax != nil) ? "\(tmin!.intValue)~ \(tmax!.intValue) ℃" : "--")
            }
            card("胎压") {
                let t = client.dict("tpms")
                let mbar = t["mbar"] as? [Any] ?? []
                let labels = ["左前", "右前", "左后", "右后"]
                ForEach(0..<4) { i in
                    if i < mbar.count, let m = mbar[i] as? NSNumber {
                        line(labels[i], String(format: "%.2f bar", m.doubleValue / 100.0))
                    } else {
                        line(labels[i], "--")
                    }
                }
            }
        }
    }

    private var hwName: String {
        switch client.int("hw_version") {
        case 1: return "Legacy"
        case 2: return "HW3"
        case 3: return "HW4"
        default: return "检测中"
        }
    }

    private var fpsText: String {
        client.string("fps") ?? "--"
    }

    // MARK: - 开关

    private struct SwitchDef: Identifiable {
        let id = UUID()
        let label: String
        let statusKey: String
        let cmdKey: String
    }

    private let primarySwitches: [SwitchDef] = [
        .init(label: "FSD 解锁", statusKey: "fsd_unlock", cmdKey: "fsd_unlock"),
        .init(label: "NAG Killer", statusKey: "nag_killer", cmdKey: "nag"),
        .init(label: "Continuous AP", statusKey: "continuous_ap", cmdKey: "continuous_ap"),
        .init(label: "AP-First", statusKey: "ap_first", cmdKey: "ap_first"),
        .init(label: "Force FSD", statusKey: "force_fsd", cmdKey: "force_fsd"),
        .init(label: "中国模式", statusKey: "china_mode", cmdKey: "china_mode"),
        .init(label: "TLSSC 恢复", statusKey: "tlssc_restore", cmdKey: "tlssc_restore"),
        .init(label: "电池预热", statusKey: "precondition", cmdKey: "precondition"),
        .init(label: "TLSSC bit38", statusKey: "assist_tlssc_bit38", cmdKey: "assist_tlssc_bit38"),
        .init(label: "BMS 显示", statusKey: "bms_output", cmdKey: "bms"),
        .init(label: "忽略 OTA", statusKey: "ignore_ota", cmdKey: "ignore_ota"),
        .init(label: "抑制速度蜂鸣", statusKey: "suppress_speed_chime", cmdKey: "suppress_speed_chime"),
        .init(label: "智能召唤解锁", statusKey: "summon_unlock", cmdKey: "summon_unlock"),
        .init(label: "绿灯续行", statusKey: "continue_on_green", cmdKey: "continue_on_green"),
    ]

    private let advancedSwitches: [SwitchDef] = [
        .init(label: "即时介入 (实验)", statusKey: "ap_first_edge", cmdKey: "ap_first_edge"),
        .init(label: "最小注入 (实验)", statusKey: "ap_first_minimal", cmdKey: "ap_first_minimal"),
        .init(label: "NAG 忠实模式 (实验)", statusKey: "nag_faithful", cmdKey: "nag_faithful"),
        .init(label: "柔和介入 (实验)", statusKey: "soft_engage", cmdKey: "soft_engage"),
        .init(label: "NAG 突发 (实验)", statusKey: "nag_burst", cmdKey: "nag_burst"),
        .init(label: "退出保护 (实验)", statusKey: "abort_guard", cmdKey: "abort_guard"),
        .init(label: "HW3 速度覆盖", statusKey: "hw3_speed_override", cmdKey: "hw3_speed_override"),
        .init(label: "右舵覆盖", statusKey: "assist_rhd_override", cmdKey: "assist_rhd_override"),
        .init(label: "关闭遥测", statusKey: "assist_telemetry_off", cmdKey: "assist_telemetry_off"),
    ]

    private var switchesSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            sectionTitle("常用功能")
            switchList(primarySwitches)
            sectionTitle("进阶 / 实验")
            switchList(advancedSwitches)
        }
    }

    private func switchList(_ defs: [SwitchDef]) -> some View {
        VStack(spacing: 0) {
            ForEach(defs) { def in
                Toggle(isOn: binding(def.statusKey, def.cmdKey)) {
                    Text(def.label).font(.system(size: 15))
                }
                .tint(.blue)
                .padding(.vertical, 10)
                Divider().opacity(0.2)
            }
        }
        .padding(.horizontal, 12)
        .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 14))
    }

    private func binding(_ key: String, _ cmd: String) -> Binding<Bool> {
        Binding(
            get: { client.bool(key) },
            set: { client.send(cmd, $0) }
        )
    }

    // MARK: - 动力模式

    private let accelNames = ["关闭", "轻松", "标准", "运动"]

    private var accelSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            sectionTitle("动力模式")
            Picker("动力模式", selection: Binding(
                get: { client.int("accel_mode") },
                set: { client.send("accel_mode", $0) }
            )) {
                ForEach(0..<4) { i in
                    Text(accelNames[i]).tag(i)
                }
            }
            .pickerStyle(.segmentedControl)
        }
        .padding(12)
        .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 14))
    }

    // MARK: - 硬件覆盖

    private let hwNames: [Int: String] = [0: "自动检测", 3: "强制 HW4", 2: "强制 HW3", 1: "Legacy"]

    private var hwSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            sectionTitle("硬件识别")
            Picker("硬件覆盖", selection: Binding(
                get: { client.int("hw_override") },
                set: { client.send("hw_override", $0) }
            )) {
                Text("自动检测").tag(0)
                Text("强制 HW4").tag(3)
                Text("强制 HW3").tag(2)
                Text("Legacy").tag(1)
            }
            .pickerStyle(.menu)
        }
        .padding(12)
        .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 14))
    }

    // MARK: - 小部件

    private func sectionTitle(_ t: String) -> some View {
        Text(t)
            .font(.system(size: 13, weight: .semibold))
            .foregroundColor(.secondary)
            .padding(.leading, 4)
    }

    private func card<Content: View>(_ title: String,
                                     @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title)
                .font(.system(size: 13, weight: .semibold))
                .foregroundColor(.secondary)
            content()
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 14))
    }

    private func line(_ k: String, _ v: String) -> some View {
        HStack {
            Text(k).font(.system(size: 13)).foregroundColor(.secondary)
            Spacer()
            Text(v).font(.system(size: 13, design: .monospaced))
        }
    }
}
