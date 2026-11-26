import SwiftUI

/// 主控区：全部开关、选择器、赛道滑杆，与固件网页 Controls 一一对应。
struct ControlsView: View {
    @ObservedObject var client: BoardClient

    private struct SwitchDef: Identifiable {
        let id = UUID()
        let label: String
        let statusKey: String
        let cmdKey: String
    }

    private let primary: [SwitchDef] = [
        .init(label: "FSD 解锁", statusKey: "fsd_unlock", cmdKey: "fsd_unlock"),
        .init(label: "忽略 OTA", statusKey: "ignore_ota", cmdKey: "ignore_ota"),
        .init(label: "HW3 速度覆盖", statusKey: "hw3_speed_override", cmdKey: "hw3_speed_override"),
        .init(label: "NAG Killer", statusKey: "nag_killer", cmdKey: "nag"),
        .init(label: "Continuous AP", statusKey: "continuous_ap", cmdKey: "continuous_ap"),
        .init(label: "AP-First", statusKey: "ap_first", cmdKey: "ap_first"),
        .init(label: "BMS 串口显示", statusKey: "bms_output", cmdKey: "bms"),
        .init(label: "Force FSD", statusKey: "force_fsd", cmdKey: "force_fsd"),
        .init(label: "中国模式", statusKey: "china_mode", cmdKey: "china_mode"),
        .init(label: "抑制速度蜂鸣", statusKey: "suppress_speed_chime", cmdKey: "suppress_speed_chime"),
        .init(label: "电池预热", statusKey: "precondition", cmdKey: "precondition"),
        .init(label: "TLSSC 恢复", statusKey: "tlssc_restore", cmdKey: "tlssc_restore"),
        .init(label: "召唤解锁", statusKey: "summon_unlock", cmdKey: "summon_unlock"),
        .init(label: "绿灯续行", statusKey: "continue_on_green", cmdKey: "continue_on_green"),
        .init(label: "TLSSC bit38", statusKey: "assist_tlssc_bit38", cmdKey: "assist_tlssc_bit38"),
        .init(label: "右舵覆盖（RHD）", statusKey: "assist_rhd_override", cmdKey: "assist_rhd_override"),
        .init(label: "关闭遥测（实验）", statusKey: "assist_telemetry_off", cmdKey: "assist_telemetry_off"),
        .init(label: "EU 充电口类型改写", statusKey: "cp_type_eu_rewrite", cmdKey: "cp_type_eu_rewrite"),
    ]

    private let engage: [SwitchDef] = [
        .init(label: "即时介入（实验）", statusKey: "ap_first_edge", cmdKey: "ap_first_edge"),
        .init(label: "最小注入（实验）", statusKey: "ap_first_minimal", cmdKey: "ap_first_minimal"),
        .init(label: "NAG 忠实模式（实验）", statusKey: "nag_faithful", cmdKey: "nag_faithful"),
        .init(label: "柔和介入（实验）", statusKey: "soft_engage", cmdKey: "soft_engage"),
        .init(label: "NAG 突发（实验）", statusKey: "nag_burst", cmdKey: "nag_burst"),
        .init(label: "退出保护（实验）", statusKey: "abort_guard", cmdKey: "abort_guard"),
    ]

    private let lowLevel: [SwitchDef] = [
        .init(label: "CAN Dump 录制", statusKey: "can_dump", cmdKey: "dump"),
        .init(label: "Web 服务第二核心（重启生效）", statusKey: "web_second_core", cmdKey: "web_second_core"),
        .init(label: "RX ID 白名单（性能）", statusKey: "rx_id_whitelist", cmdKey: "rx_id_whitelist"),
        .init(label: "14.x 警告横幅", statusKey: "firmware_14x_warning", cmdKey: "14x_warning"),
    ]

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            group("解锁与主开关", switchList(primary))
            group("介入 / 实验", switchList(engage))
            trackCard
            group("底层 / 实验", switchList(lowLevel))
            selectorCard
        }
    }

    private func group(_ title: String, _ content: some View) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(title)
                .font(.system(size: 13, weight: .semibold))
                .foregroundColor(.secondary)
                .padding(.leading, 4)
            content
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
            // MCP2515 RX 任务（状态在 mcp_rx_task.on）
            Toggle(isOn: mcpBinding) {
                Text("MCP2515 RX 任务（实验）").font(.system(size: 15))
            }
            .tint(.blue)
            .padding(.vertical, 10)
            Divider().opacity(0.2)
            // 黑匣子自动记录（状态在 aux.blackbox.enabled）
            Toggle(isOn: blackboxBinding) {
                Text("黑匣子自动记录").font(.system(size: 15))
            }
            .tint(.blue)
            .padding(.vertical, 10)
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

    private var mcpBinding: Binding<Bool> {
        let d = client.dict("mcp_rx_task")
        return Binding(
            get: { (d["on"] as? NSNumber)?.boolValue ?? false },
            set: { client.send("mcp_rx_task", $0) }
        )
    }

    private var blackboxBinding: Binding<Bool> {
        let b = client.auxDict("blackbox")
        return Binding(
            get: { (b["enabled"] as? NSNumber)?.boolValue ?? false },
            set: { client.send("blackbox_enable", $0) }
        )
    }

    // MARK: - 赛道模式

    private var trackCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("赛道模式（实验）")
                .font(.system(size: 13, weight: .semibold))
                .foregroundColor(.secondary)
                .padding(.leading, 4)
            VStack(spacing: 12) {
                Toggle(isOn: binding("track_mode_inject", "track_mode_inject")) {
                    Text("启用赛道注入").font(.system(size: 15))
                }
                .tint(.blue)
                sliderRow("操控平衡（稳定→灵活）", key: "track_rotation_pct", cmd: "track_rotation_pct", fallback: 100)
                sliderRow("稳定辅助", key: "track_stability_pct", cmd: "track_stability_pct", fallback: 30)
                Toggle(isOn: binding("track_post_cooling", "track_post_cooling")) {
                    Text("赛后冷却").font(.system(size: 15))
                }
                .tint(.blue)
                Toggle(isOn: binding("track_cmp_overclock", "track_cmp_overclock")) {
                    Text("压缩机超频（最大制冷）").font(.system(size: 15))
                }
                .tint(.blue)
            }
            .padding(12)
            .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 14))
        }
    }

    private func sliderRow(_ title: String, key: String, cmd: String, fallback: Int) -> some View {
        let raw = client.int(key)
        let value = Double(raw >= 0 ? raw : fallback)
        return VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(title).font(.system(size: 13)).foregroundColor(.secondary)
                Spacer()
                Text("\(Int(value))%").font(.system(size: 13, design: .monospaced))
            }
            Slider(value: Binding(
                get: { value },
                set: { client.send(cmd, Int($0.rounded())) }
            ), in: 0...100)
        }
    }

    // MARK: - 选择器

    private let hwNames: [Int: String] = [0: "自动检测", 3: "强制 HW4", 2: "强制 HW3", 1: "Legacy"]
    private let accelNames = ["关闭", "轻松", "标准", "运动"]
    private let branchNames: [Int: String] = [255: "关闭", 0: "Live", 1: "Stage", 2: "Dev", 3: "Stage2", 4: "EAP", 5: "Demo"]

    private var selectorCard: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("模式选择")
                .font(.system(size: 13, weight: .semibold))
                .foregroundColor(.secondary)
                .padding(.leading, 4)
            VStack(spacing: 12) {
                Picker("硬件识别", selection: Binding(
                    get: { client.int("hw_override") },
                    set: { client.send("hw_override", $0) }
                )) {
                    Text("自动检测").tag(0)
                    Text("强制 HW4").tag(3)
                    Text("强制 HW3").tag(2)
                    Text("Legacy").tag(1)
                }
                .pickerStyle(.menu)

                Picker("动力模式", selection: Binding(
                    get: { client.int("accel_mode") },
                    set: { client.send("accel_mode", $0) }
                )) {
                    ForEach(0..<4) { i in Text(accelNames[i]).tag(i) }
                }
                .pickerStyle(.segmented)

                Picker("AP 分支 / 等级（实验）", selection: Binding(
                    get: { client.int("apmv3_branch") >= 0 ? client.int("apmv3_branch") : 255 },
                    set: { client.send("apmv3_branch", $0) }
                )) {
                    Text("关闭").tag(255)
                    Text("Live").tag(0)
                    Text("Stage").tag(1)
                    Text("Dev").tag(2)
                    Text("Stage2").tag(3)
                    Text("EAP").tag(4)
                    Text("Demo").tag(5)
                }
                .pickerStyle(.menu)
            }
            .padding(12)
            .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 14))
        }
    }
}
