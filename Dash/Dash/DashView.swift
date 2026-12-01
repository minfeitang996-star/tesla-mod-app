import SwiftUI
import UIKit

/// 仪表主界面（v2.2）：两个圆圈 —— 左「速度表」（带刻度数字），右「能量表」。
/// 能量表读板子 BMS（0x132）的电压 × 电流 = kW：
///   正功率 = 踩电门，绿 → 黄 → 红（越大越红）；负功率 = 动能回收，走外圈反向弧。
/// 换挡保持 v2.1：横屏 D 在左、R 在右（可互换），P 在中间下方；竖屏 D / P / R 一排。
struct DashView: View {
    @ObservedObject var client: BoardClient
    @ObservedObject var wifi = WifiConnector.shared

    @AppStorage("dash_theme") private var themeID: String = "neon"
    @AppStorage("dash_swap_lr") private var swapLR: Bool = false
    @AppStorage("dash_gear_enabled") private var gearEnabled: Bool = true

    @State private var showSettings = false

    private var theme: DashTheme { DashThemes.theme(themeID) }

    var body: some View {
        GeometryReader { geo in
            let w = geo.size.width
            let h = geo.size.height
            let landscape = w > h
            ZStack {
                theme.bgColor.ignoresSafeArea()
                if landscape {
                    landscapeBody(w: w, h: h)
                } else {
                    portraitBody(w: w, h: h)
                }
                VStack(spacing: 0) {
                    topBar
                        .padding(.horizontal, 14)
                        .padding(.top, landscape ? 4 : 8)
                    Spacer(minLength: 0)
                    hintStrip
                        .padding(.horizontal, 12)
                        .padding(.bottom, landscape ? 4 : 8)
                }
            }
            .frame(width: w, height: h)
        }
        .ignoresSafeArea()
        .statusBarHidden(true)
        .persistentSystemOverlays(.hidden)
        .preferredColorScheme(.dark)
        .sheet(isPresented: $showSettings) {
            DashSettingsView(client: client)
        }
        .onAppear {
            if !client.reachable { wifi.joinBoardWifi() }
        }
    }

    // MARK: - 布局

    private func landscapeBody(w: CGFloat, h: CGFloat) -> some View {
        let btnW = max(76, w * 0.15)
        let ring = min(h - 124, (w * 0.68 - 26) / 2)
        return HStack(spacing: 8) {
            if swapLR {
                reverseButton.frame(width: btnW)
            } else {
                driveButton.frame(width: btnW)
            }
            VStack(spacing: 8) {
                HStack(spacing: 14) {
                    speedRing(diameter: ring)
                    energyRing(diameter: ring)
                }
                parkButton(width: min(w * 0.30, 180), height: 52)
            }
            .frame(maxWidth: .infinity)
            if swapLR {
                driveButton.frame(width: btnW)
            } else {
                reverseButton.frame(width: btnW)
            }
        }
        .padding(.horizontal, 10)
        .padding(.top, 30)
        .padding(.bottom, 26)
        .frame(width: w, height: h)
    }

    private func portraitBody(w: CGFloat, h: CGFloat) -> some View {
        let speedD = min(w - 44, h * 0.34)
        return VStack(spacing: 10) {
            Spacer(minLength: 0)
            speedRing(diameter: speedD)
            energyRing(diameter: speedD * 0.78)
            Spacer(minLength: 0)
            HStack(spacing: 10) {
                if swapLR {
                    reverseButton
                    parkButton(width: nil, height: 92)
                    driveButton
                } else {
                    driveButton
                    parkButton(width: nil, height: 92)
                    reverseButton
                }
            }
            .frame(height: 92)
        }
        .padding(.horizontal, 14)
        .padding(.top, 34)
        .padding(.bottom, 34)
        .frame(width: w, height: h)
    }

    // MARK: - 顶部

    private var topBar: some View {
        HStack(spacing: 8) {
            Text("车控仪表")
                .font(.system(size: 15, weight: .bold, design: .rounded))
                .foregroundStyle(LinearGradient(colors: [theme.accentColor, theme.blueColor],
                                                startPoint: .leading, endPoint: .trailing))
            Text(client.host)
                .font(.system(size: 9))
                .foregroundColor(theme.text3Color)
            Spacer(minLength: 4)
            statusPill
            if active {
                statusChip(text: "已激活", color: theme.accentColor)
            } else {
                Button {
                    client.send("mode", nil)
                    UIImpactFeedbackGenerator(style: .light).impactOccurred()
                } label: {
                    Text("激活")
                        .font(.system(size: 11, weight: .bold))
                        .padding(.horizontal, 10).padding(.vertical, 4)
                        .background(theme.accentColor, in: Capsule())
                        .foregroundColor(theme.bgColor)
                }
            }
            Button {
                showSettings = true
            } label: {
                Image(systemName: "slider.horizontal.3")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundColor(theme.text2Color)
                    .frame(width: 28, height: 24)
                    .background(theme.card2Color, in: RoundedRectangle(cornerRadius: 7))
            }
        }
    }

    private var statusPill: some View {
        HStack(spacing: 5) {
            Circle()
                .fill(client.reachable ? theme.accentColor : theme.red)
                .frame(width: 5, height: 5)
            Text(client.reachable ? "已连接" : "未连接")
                .font(.system(size: 11, weight: .semibold))
                .foregroundColor(client.reachable ? theme.accentColor : theme.red)
        }
        .padding(.horizontal, 8).padding(.vertical, 4)
        .background((client.reachable ? theme.accentColor : theme.red).opacity(0.14), in: Capsule())
        .onTapGesture {
            if !client.reachable { wifi.joinBoardWifi() }
        }
    }

    private func statusChip(text: String, color: Color) -> some View {
        Text(text)
            .font(.system(size: 11, weight: .semibold))
            .foregroundColor(color)
            .padding(.horizontal, 8).padding(.vertical, 5)
            .background(color.opacity(0.14), in: Capsule())
    }

    // MARK: - 数据

    private var active: Bool { client.int("op_mode") == 1 }

    private var bms: [String: Any] { client.dict("bms") }

    private var bmsSeen: Bool { (bms["seen"] as? Bool) ?? false }

    private var speedValue: Double? {
        if let n = client.dict("perf")["speed"] as? NSNumber { return n.doubleValue }
        if let n = client.status["speed"] as? NSNumber { return n.doubleValue }
        return nil
    }

    /// 电池包功率 kW：电压 × 电流 / 1000。正 = 放电（加速），负 = 回收。
    private var powerKW: Double? {
        guard bmsSeen,
              let v = bms["voltage"] as? NSNumber,
              let i = bms["current"] as? NSNumber else { return nil }
        return v.doubleValue * i.doubleValue / 1000.0
    }

    private var packCurrent: Double? {
        guard bmsSeen, let i = bms["current"] as? NSNumber else { return nil }
        return i.doubleValue
    }

    private var speedText: String {
        guard let s = speedValue else { return "--" }
        return String(format: "%.0f", s)
    }

    private var speedTint: Color {
        guard let s = speedValue else { return theme.text3Color }
        if s > 120 { return theme.red }
        if s > 80 { return theme.yellow }
        return theme.textColor
    }

    // MARK: - 组件

    private func speedRing(diameter: CGFloat) -> some View {
        DashSpeedRing(theme: theme,
                      speed: speedValue,
                      text: speedText,
                      tint: speedTint,
                      diameter: diameter)
    }

    private func energyRing(diameter: CGFloat) -> some View {
        DashEnergyRing(theme: theme,
                       kw: powerKW,
                       current: packCurrent,
                       diameter: diameter)
    }

    private var driveButton: some View {
        DashGearButton(theme: theme,
                       letter: "D",
                       caption: "前进挡",
                       icon: "arrow.up",
                       tint: theme.accentColor,
                       enabled: gearEnabled && active) {
            sendGear(1)
        }
    }

    private var reverseButton: some View {
        DashGearButton(theme: theme,
                       letter: "R",
                       caption: "倒车挡",
                       icon: "arrow.down",
                       tint: theme.blueColor,
                       enabled: gearEnabled && active) {
            sendGear(2)
        }
    }

    private func parkButton(width: CGFloat?, height: CGFloat) -> some View {
        DashParkButton(theme: theme,
                       enabled: gearEnabled && active,
                       width: width,
                       height: height) {
            sendGear(3)
        }
    }

    // MARK: - 底部提示

    private var hintStrip: some View {
        HStack(spacing: 6) {
            Text(hint)
                .font(.system(size: 12, weight: .medium))
                .foregroundColor(hintColor)
                .lineLimit(1)
                .minimumScaleFactor(0.7)
            if let last = lastResult {
                Text(last)
                    .font(.system(size: 11))
                    .foregroundColor(theme.text3Color)
                    .lineLimit(1)
                    .minimumScaleFactor(0.65)
            }
            Spacer(minLength: 0)
            // v2.3 自证：这条线上到底有没有 0x229。0 = 线接错了（挡位板该接 9/10）。
            if client.reachable && rx229 >= 0 {
                Text("0x229 \(rx229) 帧")
                    .font(.system(size: 11, design: .monospaced))
                    .foregroundColor(rx229 > 0 ? theme.accentColor : theme.yellow)
                    .lineLimit(1)
            }
        }
        .padding(.horizontal, 10).padding(.vertical, 5)
        .background(theme.card2Color.opacity(0.55), in: Capsule())
    }

    /// 开机以来这条总线上收到的真 0x229 帧数（固件 v12.8c 起上报；老固件没有就是 -1）
    private var rx229: Int { client.int("gear_229_rx") }

    private var hint: String {
        if !client.reachable { return "未连接板子：先连热点（挡位板 Tesla-Gear）" }
        if !bmsSeen { return "能量表无数：板子还没收到 BMS 0x132" }
        if !gearEnabled { return "换挡已在设置里关闭" }
        if !active { return "未激活：点顶部「激活」后才会发挡位" }
        guard let s = speedValue else { return "没收到车速帧 0x257 → 换挡会被拒绝" }
        if s > 1.5 { return String(format: "车速 %.0f km/h，未停稳 → 换挡会被拒绝", s) }
        return "已停稳：点 D / R 换挡，长按 P 驻车"
    }

    private var hintColor: Color {
        if !client.reachable || !bmsSeen { return theme.yellow }
        if !gearEnabled || !active { return theme.yellow }
        guard let s = speedValue else { return theme.yellow }
        return s <= 1.5 ? theme.accentColor : theme.yellow
    }

    private var lastResult: String? {
        let age = client.int("gear_age_ms")
        guard age >= 0, age < 15000 else { return nil }
        let name: String
        switch client.int("gear_code") {
        case 0: name = "已发出挡杆脉冲"
        case 1: name = "拒绝：车辆未静止"
        case 2: name = "拒绝：发送被禁用"
        case 3: name = "拒绝：总线没收到 0x229"
        case 4: name = "超时：脉冲没发完"
        case 5: name = "拒绝：P 档缺按压帧（待补固件）"
        case 6: name = "忙：另一个挡位序列在跑"
        default: name = "未知结果"
        }
        let secs = age / 1000
        return "上次 \(secs < 1 ? "刚" : "\(secs)s 前")：\(name)"
    }

    private func sendGear(_ value: Int) {
        guard gearEnabled && active else { return }
        client.send("gear", value)
        UIImpactFeedbackGenerator(style: .medium).impactOccurred()
    }
}

// MARK: - 共同刻度

struct DashDialTicks: View {
    let color: Color
    let diameter: CGFloat
    let lineW: CGFloat
    let showLabels: Bool

    var body: some View {
        Canvas { ctx, size in
            DashDialTicks.draw(ctx: ctx, size: size, color: color,
                               diameter: diameter, lineW: lineW, showLabels: showLabels)
        }
        .allowsHitTesting(false)
    }

    private static func draw(ctx: GraphicsContext, size: CGSize, color: Color,
                             diameter: CGFloat, lineW: CGFloat, showLabels: Bool) {
        let cx: CGFloat = size.width / 2
        let cy: CGFloat = size.height / 2
        let rEdge: CGFloat = min(size.width, size.height) / 2 - lineW * 0.5
        let labelR: CGFloat = rEdge - lineW - max(9, diameter * 0.075)
        let majorLen: CGFloat = max(9, diameter * 0.055)
        let minorLen: CGFloat = max(5, diameter * 0.03)
        let labelFont: CGFloat = max(8, diameter * 0.055)

        for i in 0...20 {
            let ang: CGFloat = CGFloat(-90 + 18 * i) * CGFloat.pi / 180
            let isMajor: Bool = i % 2 == 0
            let len: CGFloat = isMajor ? majorLen : minorLen
            let ca: CGFloat = cos(ang)
            let sa: CGFloat = sin(ang)
            let r1: CGFloat = rEdge - lineW * 0.5
            let r2: CGFloat = r1 - len
            let x1: CGFloat = cx + ca * r1
            let y1: CGFloat = cy + sa * r1
            let x2: CGFloat = cx + ca * r2
            let y2: CGFloat = cy + sa * r2

            var path = Path()
            path.move(to: CGPoint(x: x1, y: y1))
            path.addLine(to: CGPoint(x: x2, y: y2))
            let alpha: Double = isMajor ? 0.85 : 0.45
            let lw: CGFloat = isMajor ? 1.6 : 1.0
            ctx.stroke(path, with: .color(color.opacity(alpha)), lineWidth: lw)

            if isMajor && showLabels {
                let lx: CGFloat = cx + ca * labelR
                let ly: CGFloat = cy + sa * labelR
                let label = Text("\(i * 10)")
                    .font(.system(size: labelFont, weight: .semibold))
                    .foregroundColor(color)
                ctx.draw(ctx.resolve(label), at: CGPoint(x: lx, y: ly), anchor: .center)
            }
        }
    }
}

// MARK: - 速度表（带刻度 0 → 200）

struct DashSpeedRing: View {
    let theme: DashTheme
    let speed: Double?
    let text: String
    let tint: Color
    let diameter: CGFloat

    private let maxSpeed: Double = 200.0
    private var fraction: CGFloat {
        let f = (speed ?? 0) / maxSpeed
        return CGFloat(min(max(f, 0), 1))
    }
    private var lineW: CGFloat { max(7, diameter * 0.032) }

    var body: some View {
        ZStack {
            track
            speedArc
            DashDialTicks(color: theme.text3Color, diameter: diameter,
                          lineW: lineW, showLabels: true)
            centerText
        }
        .frame(width: diameter, height: diameter)
    }

    private var track: some View {
        Circle().stroke(theme.borderColor, lineWidth: lineW)
    }

    private var speedArc: some View {
        Circle()
            .trim(from: 0, to: fraction)
            .stroke(
                LinearGradient(colors: [theme.accentColor, theme.blueColor, theme.red],
                               startPoint: .bottom, endPoint: .top),
                style: StrokeStyle(lineWidth: lineW, lineCap: .round))
            .rotationEffect(.degrees(-90))
            .animation(.easeOut(duration: 0.25), value: fraction)
    }

    private var centerText: some View {
        VStack(spacing: 0) {
            Text(text)
                .font(.system(size: diameter * 0.30, weight: .black, design: .rounded))
                .monospacedDigit()
                .foregroundColor(tint)
                .minimumScaleFactor(0.5)
                .lineLimit(1)
            Text("km/h")
                .font(.system(size: max(10, diameter * 0.065), weight: .semibold))
                .foregroundColor(theme.text3Color)
                .tracking(1)
        }
    }
}

// MARK: - 能量表（功率 / 动能回收）

struct DashEnergyRing: View {
    let theme: DashTheme
    let kw: Double?
    let current: Double?
    let diameter: CGFloat

    private let maxDischarge: Double = 250.0
    private let maxRegen: Double = 80.0
    private var lineW: CGFloat { max(7, diameter * 0.032) }

    private var discharge: Double { max(kw ?? 0, 0) }
    private var regen: Double { max(-(kw ?? 0), 0) }
    private var dischargeFrac: CGFloat { CGFloat(min(discharge / maxDischarge, 1)) }
    private var regenFrac: CGFloat { CGFloat(min(regen / maxRegen, 1)) }
    private var hasData: Bool { kw != nil }

    private var mode: String {
        if !hasData { return "无数据" }
        if regen > 1 { return "回收" }
        if discharge > 1 { return "加速" }
        return "待机"
    }

    private var modeColor: Color {
        if !hasData { return theme.text3Color }
        if regen > 1 { return theme.accentColor }
        if discharge > 1 { return powerColor(discharge) }
        return theme.text2Color
    }

    private var bigText: String {
        guard let v = kw else { return "--" }
        return String(format: "%.0f", abs(v))
    }

    private func powerColor(_ p: Double) -> Color {
        let f = p / maxDischarge
        if f < 0.35 { return Color(hex: 0x3DDC84) }
        if f < 0.70 { return theme.yellow }
        return theme.red
    }

    var body: some View {
        ZStack {
            track
            dischargeArc
            regenArc
            regenOuterRing
            DashDialTicks(color: theme.text3Color, diameter: diameter,
                          lineW: lineW, showLabels: false)
            centerText
        }
        .frame(width: diameter, height: diameter)
    }

    private var track: some View {
        Circle().stroke(theme.borderColor, lineWidth: lineW)
    }

    private var dischargeArc: some View {
        Circle()
            .trim(from: 0, to: dischargeFrac)
            .stroke(dischargeGradient, style: StrokeStyle(lineWidth: lineW, lineCap: .round))
            .rotationEffect(.degrees(-90))
            .animation(.easeOut(duration: 0.25), value: dischargeFrac)
    }

    private var dischargeGradient: AngularGradient {
        AngularGradient(gradient: Gradient(colors: [Color(hex: 0x3DDC84),
                                                    Color(hex: 0x3DDC84),
                                                    theme.yellow,
                                                    theme.red]),
                        center: .center,
                        startAngle: .degrees(-90),
                        endAngle: .degrees(270))
    }

    private var regenArc: some View {
        Circle()
            .trim(from: 1 - regenFrac, to: 1)
            .stroke(theme.accentColor, style: StrokeStyle(lineWidth: lineW, lineCap: .round))
            .rotationEffect(.degrees(-90))
            .animation(.easeOut(duration: 0.25), value: regenFrac)
            .opacity(regen > 1 ? 1 : 0)
    }

    private var regenOuterRing: some View {
        Circle()
            .trim(from: 1 - regenFrac, to: 1)
            .stroke(theme.accentColor.opacity(0.35),
                    style: StrokeStyle(lineWidth: max(3, lineW * 0.34), lineCap: .round))
            .rotationEffect(.degrees(-90))
            .opacity(regen > 1 ? 1 : 0)
    }

    private var centerText: some View {
        VStack(spacing: 1) {
            Text(bigText)
                .font(.system(size: diameter * 0.27, weight: .black, design: .rounded))
                .monospacedDigit()
                .foregroundColor(hasData ? modeColor : theme.text3Color)
                .minimumScaleFactor(0.5)
                .lineLimit(1)
            Text("kW")
                .font(.system(size: max(10, diameter * 0.062), weight: .semibold))
                .foregroundColor(theme.text3Color)
                .tracking(1)
            Text(mode)
                .font(.system(size: max(10, diameter * 0.058), weight: .bold))
                .foregroundColor(modeColor)
                .padding(.top, 2)
            currentText
        }
    }

    @ViewBuilder
    private var currentText: some View {
        if let c = current {
            Text(String(format: "%+.0f A", c))
                .font(.system(size: max(8, diameter * 0.05), weight: .medium))
                .foregroundColor(theme.text3Color)
        }
    }
}

// MARK: - 挡位按钮

struct DashGearButton: View {
    let theme: DashTheme
    let letter: String
    let caption: String
    let icon: String
    let tint: Color
    let enabled: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            VStack(spacing: 4) {
                Image(systemName: icon)
                    .font(.system(size: 18, weight: .bold))
                    .foregroundColor(tint)
                Text(letter)
                    .font(.system(size: 48, weight: .black, design: .rounded))
                    .foregroundColor(tint)
                    .minimumScaleFactor(0.6)
                    .lineLimit(1)
                Text(caption)
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundColor(theme.text3Color)
                    .lineLimit(1)
                    .minimumScaleFactor(0.7)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(theme.card2Color, in: RoundedRectangle(cornerRadius: 18))
            .overlay(
                RoundedRectangle(cornerRadius: 18)
                    .stroke(tint.opacity(enabled ? 0.5 : 0.12), lineWidth: 1.5)
            )
        }
        .buttonStyle(DashPressStyle(tint: tint))
        .disabled(!enabled)
        .opacity(enabled ? 1 : 0.42)
    }
}

struct DashPressStyle: ButtonStyle {
    let tint: Color
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .scaleEffect(configuration.isPressed ? 0.96 : 1)
            .animation(.easeOut(duration: 0.12), value: configuration.isPressed)
    }
}

// MARK: - P 大键（长按 0.9 s）

struct DashParkButton: View {
    let theme: DashTheme
    let enabled: Bool
    let width: CGFloat?
    let height: CGFloat
    let action: () -> Void

    @GestureState private var pressing = false

    var body: some View {
        VStack(spacing: 2) {
            Image(systemName: "parkingsign")
                .font(.system(size: 15, weight: .bold))
                .foregroundColor(theme.red)
            Text("P")
                .font(.system(size: 34, weight: .black, design: .rounded))
                .foregroundColor(theme.red)
            Text("长按驻车")
                .font(.system(size: 9, weight: .semibold))
                .foregroundColor(theme.text3Color)
        }
        .frame(maxWidth: .infinity)
        .frame(width: width, height: height)
        .background(theme.red.opacity(pressing ? 0.32 : 0.13), in: RoundedRectangle(cornerRadius: 16))
        .overlay(
            RoundedRectangle(cornerRadius: 16)
                .stroke(theme.red.opacity(enabled ? 0.5 : 0.12), lineWidth: 1.5)
        )
        .opacity(enabled ? 1 : 0.42)
        .contentShape(RoundedRectangle(cornerRadius: 16))
        .gesture(
            LongPressGesture(minimumDuration: 0.9)
                .updating($pressing) { value, state, _ in state = value }
                .onEnded { _ in
                    if enabled {
                        action()
                        UIImpactFeedbackGenerator(style: .heavy).impactOccurred()
                    }
                }
        )
    }
}
