import SwiftUI

struct DashboardView: View {
    @ObservedObject var client: BoardClient

    @State private var confirmRestart = false
    @State private var confirmFormat = false
    @State private var confirmBlackboxDelete = false

    var body: some View {
        ScrollView {
            VStack(spacing: 14) {
                connectionBar
                activateCard
                overviewCard
                batteryCard
                tpmsCard
                perfCard
                canStatsCard
                ControlsView(client: client)
                BlackboxSection(client: client, confirmDelete: $confirmBlackboxDelete)
                TapCheckSection(client: client)
                SignalMapSection(client: client)
                WifiSection(client: client)
                SystemSection(client: client,
                              confirmRestart: $confirmRestart,
                              confirmFormat: $confirmFormat)
                webFallbackNote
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

    // MARK: - 激活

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
            Text(client.bool("ap_active") ? "AP 进行中" : (active ? "已激活，等待 AP 接合" : "未激活"))
                .font(.system(size: 13))
                .foregroundColor(.secondary)
        }
        .padding(12)
        .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 14))
    }

    // MARK: - 总览

    private var hwName: String {
        switch client.int("hw_version") {
        case 1: return "Legacy"
        case 2: return "HW3"
        case 3: return "HW4"
        default: return "检测中"
        }
    }

    private var overviewCard: some View {
        card("车辆总览") {
            line("模式", active ? "激活" : "监听")
            line("AP", client.bool("ap_active") ? "进行中" : "待机")
            line("FSD", client.bool("fsd_enabled") ? "已解锁" : "未解锁")
            line("硬件", hwName)
            line("NAG Killer", client.bool("nag_killer") ? "开" : "关")
            line("检测到车辆", client.bool("can_vehicle_detected") ? "是" : "否")
            line("允许发送", client.bool("tx_allowed") ? "是" : "否")
            let cp = client.int("cp_type")
            line("充电口", cp >= 0 ? "类型 \(cp)" : "未见 0x25D")
        }
    }

    // MARK: - 电池

    private var batteryCard: some View {
        let b = client.dict("bms")
        let v = b["voltage"] as? NSNumber
        let c = b["current"] as? NSNumber
        let soc = b["soc"] as? NSNumber
        let carSoc = b["car_soc"] as? NSNumber
        let tmin = b["temp_min"] as? NSNumber
        let tmax = b["temp_max"] as? NSNumber
        return card("电池 BMS") {
            line("BMS 帧", "HV:\(client.int("bms_hv_seen")) SOC:\(client.int("bms_soc_seen")) 热:\(client.int("bms_thermal_seen"))")
            line("电压", v != nil ? String(format: "%.1f V", v!.doubleValue) : "--")
            line("电流", c != nil ? String(format: "%.1f A", c!.doubleValue) : "--")
            line("SOC", soc != nil ? String(format: "%.1f %%", soc!.doubleValue) : "--")
            line("车机 SOC", carSoc != nil ? String(format: "%.1f %%", carSoc!.doubleValue) : "--")
            line("温度", (tmin != nil && tmax != nil) ? "\(tmin!.intValue)~\(tmax!.intValue) ℃" : "--")
        }
    }

    // MARK: - 胎压

    private var tpmsCard: some View {
        let t = client.dict("tpms")
        let mbar = t["mbar"] as? [Any] ?? []
        let temp = t["temp"] as? [Any] ?? []
        let labels = ["左前", "右前", "左后", "右后"]
        return card("胎压") {
            ForEach(0..<4) { i in
                let p = i < mbar.count ? mbar[i] as? NSNumber : nil
                let tm = i < temp.count ? temp[i] as? NSNumber : nil
                line(labels[i], p != nil ? String(format: "%.2f bar", p!.doubleValue / 100.0) : "--")
                if let tm = tm {
                    line("  温度", "\(tm.intValue) ℃")
                }
            }
        }
    }

    // MARK: - 性能（只读）

    private var perfCard: some View {
        let p = client.dict("perf")
        let speed = p["speed"] as? NSNumber
        let g = p["g"] as? NSNumber
        let gpk = p["gpk"] as? NSNumber
        let slip = p["slip"] as? NSNumber
        return DisclosureGroup {
            line("车速", speed != nil ? String(format: "%.0f km/h", speed!.doubleValue) : "--")
            line("估算 G", g != nil ? String(format: "%.2f", g!.doubleValue) : "--")
            line("峰值 G", gpk != nil ? String(format: "%.2f", gpk!.doubleValue) : "--")
            line("车轮打滑", slip != nil ? String(format: "%.1f", slip!.doubleValue) : "--")
        } label: {
            Text("性能数据（只读）")
                .font(.system(size: 13, weight: .semibold))
                .foregroundColor(.secondary)
        }
        .padding(12)
        .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 14))
    }

    // MARK: - CAN 统计

    private var canStatsCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("CAN 总线").font(.system(size: 13, weight: .semibold)).foregroundColor(.secondary)
                Spacer()
                Button("复位计数") { client.send("can_counters_reset", nil) }
                    .font(.system(size: 12, weight: .semibold))
                    .padding(.horizontal, 10).padding(.vertical, 6)
                    .background(Color.white.opacity(0.1), in: RoundedRectangle(cornerRadius: 8))
            }
            LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 8) {
                stat("接收帧", "\(client.int("rx_count"))")
                stat("发送帧", "\(client.int("tx_count"))")
                stat("改写帧", "\(client.int("tx_modified"))")
                stat("帧/秒", client.string("fps") ?? "--")
                stat("CAN 错误", "\(client.int("crc_errors"))")
                stat("接收丢失", "\(client.int("rx_missed_count"))")
                stat("总线错误", "\(client.int("bus_error_count"))")
                stat("发送失败", "\(client.int("tx_failed_count"))")
            }
        }
        .padding(12)
        .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 14))
    }

    private func stat(_ k: String, _ v: String) -> some View {
        HStack {
            Text(k).font(.system(size: 13)).foregroundColor(.secondary)
            Spacer()
            Text(v).font(.system(size: 13, design: .monospaced))
        }
    }

    // MARK: - 网页兜底说明

    private var webFallbackNote: some View {
        Text("固件上传（OTA）、CAN 日志流抓取与保存、黑匣子事件逐条下载，请在底部「网页」标签操作。")
            .font(.system(size: 12))
            .foregroundColor(.secondary)
            .multilineTextAlignment(.center)
            .padding(8)
    }

    // MARK: - 通用小部件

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
