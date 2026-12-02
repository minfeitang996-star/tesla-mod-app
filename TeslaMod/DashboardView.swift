import SwiftUI
import UIKit

struct DashboardView: View {
    @ObservedObject var client: BoardClient
    @ObservedObject var wifi = WifiConnector.shared

    @State private var confirmRestart = false
    @State private var confirmFormat = false
    @State private var confirmBlackboxDelete = false
    /// 盲区二级（红）时的呼吸，只在有二级警告时闪
    @State private var blindPulse = false

    /// 挡位滚轮总开关（App 本地持久化）：关掉后滚轮置灰，不发任何 0x229 挡杆指令。
    @AppStorage("gearWheelEnabled") private var gearWheelEnabled: Bool = true

    /// 哪个滚轮负责换挡：左滚轮 / 右滚轮（默认右，对应实车右挡杆所在的 0x229）。
    @AppStorage("gearWheelSide") private var gearWheelSideRaw: String = "右滚轮"

    var body: some View {
        ScrollView {
            VStack(spacing: 14) {
                header
                blindSpotCard
                activateCard
                gearWheelCard
                boardStatusCard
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
            .padding(16)
        }
        .background(AppTheme.bg.ignoresSafeArea())
        .navigationTitle("")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear {
            if !client.reachable {
                wifi.joinBoardWifi()
            }
            syncGearWheel()
        }
        // 板子连上就先把它自己的设置对齐（否则手机上点了开关，板子还按老设置认滚轮）
        .onChange(of: client.reachable) { reachable in
            if reachable { syncGearWheel() }
        }
        .onChange(of: gearWheelEnabled) { _ in syncGearWheel() }
        .onChange(of: gearWheelSideRaw) { _ in syncGearWheel() }
    }

    // MARK: - 品牌头

    private var header: some View {
        HStack(alignment: .center) {
            VStack(alignment: .leading, spacing: 3) {
                Text("Tesla EAP")
                    .font(.system(size: 26, weight: .bold, design: .rounded))
                    .foregroundStyle(LinearGradient(colors: [AppTheme.accent, AppTheme.blue],
                                                    startPoint: .leading, endPoint: .trailing))
                Text("ESP32 CAN 控制器 · \(client.host)")
                    .font(.system(size: 11))
                    .foregroundColor(AppTheme.text3)
            }
            Spacer()
            VStack(alignment: .trailing, spacing: 6) {
                if client.reachable {
                    Pill(text: "设备已连接", tone: .on)
                } else {
                    Pill(text: "未连接", tone: .warn)
                    HStack(spacing: 8) {
                        Button {
                            wifi.joinBoardWifi()
                        } label: {
                            Text("自动连接")
                                .font(.system(size: 11, weight: .semibold))
                                .padding(.horizontal, 10).padding(.vertical, 5)
                                .background(AppTheme.blue.opacity(0.14), in: Capsule())
                                .foregroundColor(AppTheme.blue)
                        }
                        Button {
                            wifi.openSettings()
                        } label: {
                            Text("设置")
                                .font(.system(size: 11, weight: .semibold))
                                .padding(.horizontal, 10).padding(.vertical, 5)
                                .background(AppTheme.card2, in: Capsule())
                                .foregroundColor(AppTheme.text2)
                        }
                    }
                }
                if let msg = wifi.message {
                    Text(msg)
                        .font(.system(size: 10))
                        .foregroundColor(AppTheme.text3)
                        .multilineTextAlignment(.trailing)
                }
            }
        }
        .padding(.horizontal, 4)
    }

    // MARK: - 激活

    private var active: Bool { client.int("op_mode") == 1 }

    private var activateCard: some View {
        VStack(spacing: 10) {
            Button {
                client.send("mode", nil)
            } label: {
                HStack(spacing: 10) {
                    Image(systemName: active ? "power.circle.fill" : "power.circle")
                    Text(active ? "停用" : "激活")
                        .font(.system(size: 18, weight: .bold))
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 16)
                .background(
                    LinearGradient(colors: active ? [AppTheme.red, AppTheme.red.opacity(0.8)]
                                                  : [AppTheme.accent, AppTheme.accent.opacity(0.8)],
                                   startPoint: .leading, endPoint: .trailing),
                    in: RoundedRectangle(cornerRadius: 14))
                .foregroundColor(active ? .white : .black)
            }
            HStack(spacing: 10) {
                Pill(text: active ? "已激活" : "监听模式", tone: active ? .on : .off)
                Pill(text: client.bool("ap_active") ? "AP 进行中" : "AP 待机",
                     tone: client.bool("ap_active") ? .on : .off)
                Spacer()
            }
        }
        .padding(16)
        .background(AppTheme.card, in: RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).stroke(AppTheme.border, lineWidth: 1))
    }

    // MARK: - 盲区提醒（0x399 AutopilotStatus）

    /// 左右盲区等级：固件把 0x399 byte0 高 4 位解出来，-1 = 这块板还没收到过 0x399。
    /// 0 无车 · 1 一级（黄）· 2 二级（红）· 3 = SNA（按无车处理）。
    private var blLeft: Int { client.int("bl_l") }
    private var blRight: Int { client.int("bl_r") }
    private var blAge: Int { client.int("bl_age_ms") }
    /// 1.5 s 没更新就当断了——车上的 DAS 帧一直在发，断了说明这块板没在收。
    private var blFresh: Bool { blAge >= 0 && blAge <= 1500 }

    private func blLevel(_ raw: Int) -> Int {
        guard blFresh else { return 0 }
        return (raw == 1 || raw == 2) ? raw : 0
    }

    private var blindSpotCard: some View {
        let lvL = blLevel(blLeft)
        let lvR = blLevel(blRight)
        let anyWarn = lvL > 0 || lvR > 0
        return AppCard(icon: "S", tint: anyWarn ? AppTheme.red : AppTheme.blue, title: "盲区提醒",
                       trailing: AnyView(Pill(text: blFresh ? (anyWarn ? "有车" : "两侧干净") : "未见 0x399",
                                              tone: blFresh ? (anyWarn ? .warn : .on) : .off))) {
            HStack(spacing: 16) {
                blindLane(side: "左", level: lvL)
                carTopView
                blindLane(side: "右", level: lvR)
            }
            .frame(maxWidth: .infinity)

            HStack(spacing: 8) {
                Text(blindSummary)
                    .font(.system(size: 11))
                    .foregroundColor(anyWarn ? AppTheme.text2 : AppTheme.text3)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 4)
                if !blFresh {
                    Text(blAge >= 0 ? "\(blAge / 1000)s 前" : "0x399 未收到")
                        .font(.system(size: 10))
                        .foregroundColor(AppTheme.text3)
                }
            }
        }
        .onAppear {
            withAnimation(.easeInOut(duration: 0.7).repeatForever(autoreverses: true)) {
                blindPulse = true
            }
        }
    }

    /// 一侧的灯条：一级黄、二级红（红还会呼吸闪），没车就是暗灰。
    private func blindLane(side: String, level: Int) -> some View {
        let color: Color = level == 2 ? AppTheme.red : (level == 1 ? AppTheme.yellow : AppTheme.border)
        let lit = level > 0
        return VStack(spacing: 8) {
            ZStack {
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .fill(AppTheme.card2)
                    .frame(width: 26, height: 96)
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .fill(lit ? color : AppTheme.border.opacity(0.5))
                    .frame(width: 18, height: 86)
                    .opacity(level == 2 && blindPulse ? 0.55 : 1)
                    .shadow(color: lit ? color.opacity(level == 2 ? 0.75 : 0.45) : .clear,
                            radius: level == 2 ? 10 : 6)
                Image(systemName: level == 2 ? "exclamationmark" : "car.fill")
                    .font(.system(size: 12, weight: .bold))
                    .foregroundColor(lit ? .white : AppTheme.text3)
            }
            Text(side)
                .font(.system(size: 11, weight: .semibold))
                .foregroundColor(lit ? color : AppTheme.text3)
            Text(blLevelText(level))
                .font(.system(size: 10))
                .foregroundColor(AppTheme.text3)
        }
    }

    /// 中间俯视车身，只是给左右灯条一个参照，不显示任何车辆数据。
    private var carTopView: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .fill(AppTheme.card2)
                .frame(width: 62, height: 108)
                .overlay(RoundedRectangle(cornerRadius: 16, style: .continuous)
                    .stroke(AppTheme.border, lineWidth: 1))
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .fill(AppTheme.text3.opacity(0.30))
                .frame(width: 42, height: 30)
                .offset(y: -22)
            RoundedRectangle(cornerRadius: 6, style: .continuous)
                .fill(AppTheme.text3.opacity(0.18))
                .frame(width: 42, height: 22)
                .offset(y: 24)
            Rectangle()
                .fill(AppTheme.text3.opacity(0.20))
                .frame(width: 1, height: 96)
        }
    }

    private func blLevelText(_ level: Int) -> String {
        switch level {
        case 1: return "一级"
        case 2: return "二级"
        default: return "无车"
        }
    }

    private var blindSummary: String {
        guard blFresh else {
            return "这块板还没解析到 0x399（盲区在 13、14 那路，挡位板看不到）"
        }
        let l = blLevel(blLeft)
        let r = blLevel(blRight)
        if l == 0 && r == 0 { return "两侧无车" }
        var parts: [String] = []
        if l > 0 { parts.append("左侧有车（\(blLevelText(l))）") }
        if r > 0 { parts.append("右侧有车（\(blLevelText(r))）") }
        return parts.joined(separator: " · ")
    }

    // MARK: - 挡位滚轮（上滚 D / 下滚 R / 长按 P）

    private var gearNow: Int { client.int("gear") }

    private var gearLetter: String {
        switch gearNow {
        case 1: return "P"
        case 2: return "R"
        case 3: return "N"
        case 4: return "D"
        default: return "--"
        }
    }

    private var gearLetterColor: Color {
        switch gearNow {
        case 1: return AppTheme.red
        case 2: return AppTheme.blue
        case 4: return AppTheme.accent
        default: return AppTheme.text
        }
    }

    private var gearSpeed: Double? {
        (client.dict("perf")["speed"] as? NSNumber)?.doubleValue
    }

    private var gearSpeedText: String {
        guard let s = gearSpeed else { return "车速 --" }
        return String(format: "车速 %.0f km/h", s)
    }

    private var gearHint: String {
        if !gearWheelEnabled {
            return "功能已关闭：打开上方开关后才允许滚挡，板子不会收到任何挡位指令"
        }
        if !active { return "未激活：点上方「激活」后板子才会发送挡位" }
        guard let s = gearSpeed else {
            return "没收到车速帧 0x257，静止判定不可用 → 换挡请求会被拒绝"
        }
        if s > 1.5 { return String(format: "车速 %.0f km/h，未静止 → 换挡请求会被拒绝", s) }
        return "已停稳，可以滚挡（上滚 D · 下滚 R · 长按 P）"
    }

    private var gearLastText: String? {
        let age = client.int("gear_age_ms")
        guard age >= 0, age < 15000 else { return nil }
        let name: String
        switch client.int("gear_code") {
        case 0: name = "已发出 0x229 挡杆脉冲"
        case 1: name = "拒绝：车辆未静止"
        case 2: name = "拒绝：发送被禁用"
        case 3: name = "拒绝：总线没收到 0x229"
        case 4: name = "超时：脉冲没发完"
        case 5: name = "拒绝：P 档缺按压帧"
        case 6: name = "忙：另一个挡位序列在跑"
        default: name = "未知结果"
        }
        let secs = age / 1000
        return "上次 \(secs < 1 ? "刚" : "\(secs)s 前")：\(name)"
    }

    private var wheelUsable: Bool { active && gearWheelEnabled }

    private enum WheelSide: String, CaseIterable {
        case left = "左滚轮"
        case right = "右滚轮"
    }

    private var gearWheelSide: WheelSide {
        WheelSide(rawValue: gearWheelSideRaw) ?? .right
    }

    private var sideBinding: Binding<WheelSide> {
        Binding(get: { gearWheelSide }, set: { gearWheelSideRaw = $0.rawValue })
    }

    private func wheelCell(_ side: WheelSide) -> some View {
        let bound = gearWheelSide == side
        return VStack(spacing: 8) {
            HStack(spacing: 6) {
                Text(side.rawValue)
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundColor(bound ? AppTheme.accent : AppTheme.text3)
                if bound {
                    Text("换挡中")
                        .font(.system(size: 9, weight: .semibold))
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(AppTheme.accent.opacity(0.14), in: Capsule())
                        .foregroundColor(AppTheme.accent)
                }
            }
            GearWheelControl(enabled: wheelUsable && bound, height: 146) { action in
                sendGear(action)
            }
            if !bound {
                Text("未绑定 · 不换挡")
                    .font(.system(size: 9))
                    .foregroundColor(AppTheme.text3)
            }
        }
        .opacity(bound ? 1 : 0.55)
    }

    private var gearWheelCard: some View {
        AppCard(icon: "G", tint: AppTheme.accent, title: "挡位滚轮") {
            HStack(spacing: 10) {
                Text(gearWheelEnabled ? "功能已开启" : "功能已关闭")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundColor(gearWheelEnabled ? AppTheme.accent : AppTheme.text3)
                Spacer(minLength: 4)
                Toggle("挡位滚轮开关", isOn: $gearWheelEnabled)
                    .labelsHidden()
                    .tint(AppTheme.accent)
            }
            HStack(alignment: .center, spacing: 14) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(gearLetter)
                        .font(.system(size: 52, weight: .bold, design: .rounded))
                        .foregroundColor(gearLetterColor)
                    Text("当前挡位")
                        .font(.system(size: 11))
                        .foregroundColor(AppTheme.text3)
                    Text(gearSpeedText)
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundColor(AppTheme.text2)
                }
                Spacer(minLength: 8)
                Picker("换挡滚轮", selection: sideBinding) {
                    ForEach(WheelSide.allCases, id: \.self) { side in
                        Text(side.rawValue).tag(side)
                    }
                }
                .pickerStyle(.segmented)
                .frame(width: 176)
            }
            HStack(spacing: 10) {
                wheelCell(.left)
                wheelCell(.right)
            }
            if client.reachable {
                Text(boardSwcText)
                    .font(.system(size: 10))
                    .foregroundColor(AppTheme.text3)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Text(gearHint)
                .font(.system(size: 11))
                .foregroundColor(wheelUsable && (gearSpeed ?? -1) <= 1.5 ? AppTheme.accent : AppTheme.yellow)
                .fixedSize(horizontal: false, vertical: true)
            if let last = gearLastText {
                Text(last)
                    .font(.system(size: 11))
                    .foregroundColor(AppTheme.text3)
            }
        }
    }

    /// 把 App 的「挡位滚轮总开关 / 左滚轮 / 右滚轮」真正下发到挡位板。
    /// 板子按自己的 NVS（v13 起）决定认哪只滚轮的挡位，手机只负责设定。
    private func syncGearWheel() {
        guard client.reachable else { return }
        client.send("swc", gearWheelEnabled)
        client.send("swc_left", gearWheelSide == .left)
        client.send("swc_right", gearWheelSide == .right)
    }

    /// 板子回读：确认设置真的落到了板子上（固件 v13 起有 swc_on / swc_left / swc_right）
    private var boardSwcText: String {
        let on = client.int("swc_on")
        let left = client.int("swc_left")
        let right = client.int("swc_right")
        if on < 0 { return "板子还没上报滚轮设置（固件低于 v13）" }
        var sides: [String] = []
        if left == 1 { sides.append("左") }
        if right == 1 { sides.append("右") }
        let sideText = sides.isEmpty ? "两侧都不换挡" : sides.joined(separator: "+") + "滚轮换挡"
        return "板子实际：总开关\(on == 1 ? "开" : "关") · \(sideText)"
    }

    private func sendGear(_ action: GearAction) {
        guard wheelUsable else { return }
        let value: Int
        switch action {
        case .drive: value = 1      // D，0x229 full down
        case .reverse: value = 2    // R，0x229 full up
        case .park: value = 3       // P，固件暂不支持（0x229 无按压位）
        }
        UIImpactFeedbackGenerator(style: .medium).impactOccurred()
        client.send("gear", value)
    }

    // MARK: - 板载状态（温度 / 运行时长置顶）

    private var boardStatusCard: some View {
        AppCard(icon: "D", tint: AppTheme.accent, title: "板载状态") {
            HStack(spacing: 12) {
                StatTile(value: chipTempText, label: "主板温度", tone: chipTempColor)
                StatTile(value: uptimeText, label: "运行时长")
            }
            HStack(spacing: 8) {
                Text(boardSubtitle)
                    .font(.system(size: 11))
                    .foregroundColor(AppTheme.text3)
                Spacer()
                if let msg = client.lastError, !client.reachable {
                    Text(msg)
                        .font(.system(size: 11))
                        .foregroundColor(AppTheme.red)
                        .lineLimit(1)
                }
            }
        }
    }

    private var boardSubtitle: String {
        let fw = client.string("fw_version") ?? "--"
        let board = client.string("board") ?? "--"
        return "固件 \(fw) · \(board)"
    }

    private var chipTemp: Double? { client.double("chip_temp_c") }

    private var chipTempText: String {
        guard let t = chipTemp else { return "--" }
        return String(format: "%.1f ℃", t)
    }

    private var chipTempColor: Color {
        guard let t = chipTemp else { return AppTheme.text }
        if t >= 75 { return AppTheme.red }
        if t >= 60 { return AppTheme.yellow }
        return AppTheme.accent
    }

    private var uptimeText: String {
        let s = client.int("uptime_s")
        guard s >= 0 else { return "--" }
        let day = s / 86400
        let hour = (s % 86400) / 3600
        let minute = (s % 3600) / 60
        let second = s % 60
        let hms = String(format: "%02d:%02d:%02d", hour, minute, second)
        return day > 0 ? "\(day)天 \(hms)" : hms
    }

    private func countText(_ value: Int) -> String {
        value >= 0 ? "\(value)" : "--"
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
        AppCard(icon: "C", tint: AppTheme.blue, title: "车辆总览") {
            pillRow("硬件", hwName, .off)
            pillRow("NAG Killer", client.bool("nag_killer") ? "开" : "关",
                    client.bool("nag_killer") ? .on : .off)
            pillRow("检测到车辆", client.bool("can_vehicle_detected") ? "是" : "否",
                    client.bool("can_vehicle_detected") ? .on : .off)
            pillRow("允许发送", client.bool("tx_allowed") ? "是" : "否",
                    client.bool("tx_allowed") ? .on : .off)
            let cp = client.int("cp_type")
            pillRow("充电口", cp >= 0 ? "类型 \(cp)" : "未见 0x25D", .off)
        }
    }

    private func pillRow(_ label: String, _ value: String, _ tone: PillTone) -> some View {
        HStack {
            Text(label).font(.system(size: 14)).foregroundColor(AppTheme.text2)
            Spacer()
            Pill(text: value, tone: tone)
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
        return AppCard(icon: "B", tint: AppTheme.accent, title: "电池 BMS") {
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(soc != nil ? String(format: "%.0f", soc!.doubleValue) : "--")
                        .font(.system(size: 34, weight: .bold, design: .rounded))
                        .foregroundColor(AppTheme.accent)
                    Text("Pack SOC %").font(.system(size: 11)).foregroundColor(AppTheme.text3)
                }
                Spacer()
                if let carSoc = carSoc {
                    VStack(alignment: .trailing, spacing: 2) {
                        Text(String(format: "%.0f %%", carSoc.doubleValue))
                            .font(.system(size: 16, weight: .semibold))
                        Text("车机 SOC").font(.system(size: 11)).foregroundColor(AppTheme.text3)
                    }
                }
            }
            LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible()), GridItem(.flexible())], spacing: 8) {
                StatTile(value: v != nil ? String(format: "%.1f", v!.doubleValue) : "--", label: "电压 V")
                StatTile(value: c != nil ? String(format: "%.1f", c!.doubleValue) : "--", label: "电流 A")
                StatTile(value: (tmin != nil && tmax != nil) ? "\(tmin!.intValue)~ \(tmax!.intValue)" : "--",
                         label: "温度 ℃")
            }
            Text("帧来源 HV \(countText(client.int("bms_hv_seen"))) · SOC \(countText(client.int("bms_soc_seen"))) · 热 \(countText(client.int("bms_thermal_seen")))")
                .font(.system(size: 11)).foregroundColor(AppTheme.text3)
        }
    }

    // MARK: - 胎压

    private var tpmsCard: some View {
        let t = client.dict("tpms")
        let mbar = t["mbar"] as? [Any] ?? []
        let temp = t["temp"] as? [Any] ?? []
        let labels = ["左前", "右前", "左后", "右后"]
        return AppCard(icon: "T", tint: AppTheme.blue, title: "胎压") {
            LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 8) {
                ForEach(0..<4) { i in
                    let p = i < mbar.count ? mbar[i] as? NSNumber : nil
                    let tm = i < temp.count ? temp[i] as? NSNumber : nil
                    StatTile(value: p != nil ? String(format: "%.2f", p!.doubleValue / 100.0) : "--",
                             label: labels[i] + (tm != nil ? " · \(tm!.intValue)℃" : ""))
                }
            }
        }
    }

    // MARK: - 性能

    private var perfCard: some View {
        let p = client.dict("perf")
        let speed = p["speed"] as? NSNumber
        let g = p["g"] as? NSNumber
        let gpk = p["gpk"] as? NSNumber
        let slip = p["slip"] as? NSNumber
        return AppCard(icon: "P", tint: AppTheme.yellow, title: "性能数据（只读）") {
            LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 8) {
                StatTile(value: speed != nil ? String(format: "%.0f", speed!.doubleValue) : "--", label: "车速 km/h")
                StatTile(value: g != nil ? String(format: "%.2f", g!.doubleValue) : "--", label: "估算 G")
                StatTile(value: gpk != nil ? String(format: "%.2f", gpk!.doubleValue) : "--", label: "峰值 G")
                StatTile(value: slip != nil ? String(format: "%.1f", slip!.doubleValue) : "--", label: "打滑")
            }
        }
    }

    // MARK: - CAN 统计

    private var canStatsCard: some View {
        AppCard(icon: "C", tint: AppTheme.accent, title: "CAN 总线",
                trailing: AnyView(Button {
                    client.send("can_counters_reset", nil)
                } label: {
                    Text("复位计数")
                        .font(.system(size: 12, weight: .semibold))
                        .padding(.horizontal, 10).padding(.vertical, 6)
                        .background(AppTheme.card2, in: RoundedRectangle(cornerRadius: 8))
                        .foregroundColor(AppTheme.text2)
                })) {
            LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 8) {
                StatTile(value: countText(client.int("rx_count")), label: "接收帧")
                StatTile(value: countText(client.int("tx_count")), label: "发送帧")
                StatTile(value: countText(client.int("tx_modified")), label: "改写帧")
                StatTile(value: client.string("fps") ?? "--", label: "帧/秒")
                StatTile(value: countText(client.int("crc_errors")), label: "CAN 错误",
                         tone: client.int("crc_errors") > 0 ? AppTheme.red : AppTheme.text)
                StatTile(value: countText(client.int("rx_missed_count")), label: "接收丢失",
                         tone: client.int("rx_missed_count") > 0 ? AppTheme.red : AppTheme.text)
                StatTile(value: countText(client.int("bus_error_count")), label: "总线错误",
                         tone: client.int("bus_error_count") > 0 ? AppTheme.red : AppTheme.text)
                StatTile(value: countText(client.int("tx_failed_count")), label: "发送失败",
                         tone: client.int("tx_failed_count") > 0 ? AppTheme.red : AppTheme.text)
            }
        }
    }

    // MARK: - 网页兜底说明

    private var webFallbackNote: some View {
        Text("固件上传（OTA）、CAN 日志流抓取与保存、黑匣子事件逐条下载，请在底部「网页」标签操作。")
            .font(.system(size: 12))
            .foregroundColor(AppTheme.text3)
            .multilineTextAlignment(.center)
            .padding(8)
    }
}

// MARK: - 滚轮控件

private enum GearAction {
    case drive
    case reverse
    case park
}

/// 一条竖直滚轮：向上滑 = D，向下滑 = R，按住 0.9 s 不动 = P（发 3，由固件裁定是否支持）。
/// 只用单个 DragGesture（minimumDistance 0）实现，避免长按与拖拽手势互相抢事件。
private struct GearWheelControl: View {
    let enabled: Bool
    var height: CGFloat = 190
    let onAction: (GearAction) -> Void

    @State private var tracking = false
    @State private var didTrigger = false
    @State private var dragY: CGFloat = 0
    @State private var token = 0

    private let pull: CGFloat = 42
    private let holdNanos: UInt64 = 900_000_000

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .fill(AppTheme.card2)
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .stroke(AppTheme.border, lineWidth: 1)
            VStack(spacing: 8) {
                Image(systemName: "chevron.up")
                    .font(.system(size: 16, weight: .bold))
                    .foregroundColor(arrowColor(up: true))
                Capsule().fill(AppTheme.border).frame(width: 2, height: 12)
                knob
                Capsule().fill(AppTheme.border).frame(width: 2, height: 12)
                Image(systemName: "chevron.down")
                    .font(.system(size: 16, weight: .bold))
                    .foregroundColor(arrowColor(up: false))
            }
            .padding(.vertical, 12)
        }
        .frame(height: height)
        .contentShape(Rectangle())
        .opacity(enabled ? 1 : 0.5)
        .gesture(
            DragGesture(minimumDistance: 0)
                .onChanged { v in
                    if !enabled { return }
                    if !tracking {
                        tracking = true
                        didTrigger = false
                        armHold()
                    }
                    dragY = v.translation.height
                    if !didTrigger && abs(dragY) >= pull {
                        didTrigger = true
                        token += 1
                        onAction(dragY < 0 ? .drive : .reverse)
                    }
                }
                .onEnded { _ in
                    tracking = false
                    didTrigger = false
                    dragY = 0
                    token += 1
                }
        )
    }

    private var knob: some View {
        ZStack {
            Circle()
                .fill(AppTheme.accent.opacity(didTrigger ? 0.30 : 0.16))
                .frame(width: 64, height: 64)
            Circle()
                .stroke(AppTheme.accent.opacity(0.45), lineWidth: 1)
                .frame(width: 64, height: 64)
            Image(systemName: "arrow.up.arrow.down")
                .font(.system(size: 18, weight: .semibold))
                .foregroundColor(AppTheme.accent)
        }
        .offset(y: max(-14, min(14, dragY * 0.3)))
        .animation(.interactiveSpring(), value: dragY)
    }

    private func arrowColor(up: Bool) -> Color {
        if up { return dragY < -pull ? AppTheme.accent : AppTheme.text3 }
        return dragY > pull ? AppTheme.blue : AppTheme.text3
    }

    private func armHold() {
        token += 1
        let mine = token
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: holdNanos)
            guard mine == token, tracking, !didTrigger else { return }
            didTrigger = true
            onAction(.park)
        }
    }
}
