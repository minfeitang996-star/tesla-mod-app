import SwiftUI
import UIKit

/// 仪表主界面（v2.2）：两个圆圈 —— 左「速度表」（带刻度数字），右「能量表」。
/// 能量表读板子 BMS（0x132）的电压 × 电流 = kW：
///   正功率 = 踩电门，绿 → 黄 → 红（越大越红）；负功率 = 动能回收，走外圈反向弧。
/// 换挡保持 v2.1：横屏 D 在左、R 在右（可互换），P 在中间下方；竖屏 D / P / R 一排。
struct DashView: View {
    @ObservedObject var client: BoardClient
    @ObservedObject var wifi = WifiConnector.shared
    /// v2.50：仪表 Tab 专用纯仪表模式，不内嵌设置页
    var standalone: Bool = false

    @AppStorage("dash_theme") private var themeID: String = "neon"
    @AppStorage("dash_swap_lr") private var swapLR: Bool = false
    @AppStorage("dash_gear_enabled") private var gearEnabled: Bool = true
    /// v2.8：用哪只滚轮换挡（"left" / "right"），进主界面就补发一次给板子
    @AppStorage("dash_swc_side") private var swcSide: String = "right"

    @State private var showSettings = false
    /// v2.25：一页模式。不再有「设置」二级页面，所有开关直接铺在第一页，只上下滚动。
    @AppStorage("dash_one_page") private var onePage: Bool = true

    private var theme: DashTheme { DashThemes.theme(themeID) }

    var body: some View {
        GeometryReader { geo in
            let w = geo.size.width
            let h = geo.size.height
            let landscape = w > h
            // v2.50：standalone 给仪表 Tab 用，只跑纯仪表布局，不内嵌设置页
            let useOnePage = onePage && !standalone
            ZStack {
                theme.bgColor.ignoresSafeArea()
                if useOnePage {
                    onePageBody(w: w, h: h, landscape: landscape)
                } else if landscape && !standalone {
                    landscapeBody(w: w, h: h)
                } else {
                    portraitBody(w: w, h: h)
                }
                if !useOnePage && !standalone {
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
            }
            .frame(width: w, height: h)
        }
        .ignoresSafeArea(edges: (!standalone && onePage) ? [] : .all)
        .statusBarHidden(true)
        .persistentSystemOverlays(.hidden)
        .preferredColorScheme(.dark)
        .sheet(isPresented: $showSettings) {
            DashSettingsView(client: client)
        }
        .onAppear {
            if !client.reachable { wifi.joinBoardWifi() }
            // v2.8：进主界面就把滚轮绑定补发给板子，不等用户去开设置页
            client.pushGearSwc(gearEnabled: gearEnabled, side: swcSide)
        }
        .onChange(of: client.reachable) { up in
            if up { client.pushGearSwc(gearEnabled: gearEnabled, side: swcSide) }
        }
        .onChange(of: gearEnabled) { _ in
            client.pushGearSwc(gearEnabled: gearEnabled, side: swcSide)
        }
        .onChange(of: swcSide) { _ in
            client.pushGearSwc(gearEnabled: gearEnabled, side: swcSide)
        }
    }

    // MARK: - 布局

    private func landscapeBody(w: CGFloat, h: CGFloat) -> some View {
        let btnW = max(76, w * 0.15)
        let ring = min(h - 152, (w * 0.68 - 26) / 2)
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
                HStack(spacing: 8) {
                    parkButton(width: min(w * 0.16, 118), height: 54)
                    DashStatusCard(theme: theme, client: client)
                }
                .frame(height: 54)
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
        // v2.51：仪表 Tab 主页按分类原型改成卡片式（速度 + 能量挡位 + 电池 + 胎压 + CAN）。
        // 主体抽成独立子视图 DashProtoDashboard，父 body 不堆叠泛型树，沿用防闪退做法。
        DashProtoDashboard(theme: theme,
                           client: client,
                           gearEnabled: gearEnabled,
                           active: active) { value in
            sendGear(value)
        }
        .frame(width: w, height: h)
    }

    // MARK: - [v2.25] 一页模式：状态 + 挡位 + 全部开关，一屏到底，没有二级页面

    private func onePageBody(w: CGFloat, h: CGFloat, landscape: Bool) -> some View {
        VStack(spacing: 0) {
            onePageHeader
                .padding(.horizontal, 14)
                .padding(.top, landscape ? 8 : 12)
                .padding(.bottom, 8)
            HStack(spacing: 10) {
                if swapLR {
                    reverseButton.frame(height: 74)
                    parkButton(width: nil, height: 74)
                    driveButton.frame(height: 74)
                } else {
                    driveButton.frame(height: 74)
                    parkButton(width: nil, height: 74)
                    reverseButton.frame(height: 74)
                }
            }
            .padding(.horizontal, 14)
            .padding(.bottom, 10)
            DashSettingsView(client: client, embedded: true)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .frame(width: w, height: h)
    }

    private var onePageHeader: some View {
        HStack(spacing: 8) {
            Circle()
                .fill(client.reachable ? theme.accentColor : theme.text3Color)
                .frame(width: 8, height: 8)
            Text(client.reachable ? "已连接" : "未连接")
                .font(.system(size: 12, weight: .semibold))
                .foregroundColor(theme.text2Color)
            if let v = client.boardFwVersion, !v.isEmpty {
                Text(v.hasPrefix("v") ? v : "v" + v)
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundColor(theme.text3Color)
            }
            // [v2.34] 只读模式：所有注入在驱动第一行就被拒，不标出来会让人以为
            // 是某个功能坏了。点一下切回正常（板子的 mode 指令是切换语义）。
            if client.reachable && client.int("op_mode") != 1 {
                Button { client.send("mode", 1) } label: {
                    Text("只读 · 点这里切正常")
                        .font(.system(size: 10, weight: .bold))
                        .foregroundColor(.white)
                        .padding(.horizontal, 7).padding(.vertical, 3)
                        .background(theme.red, in: Capsule())
                }
                .buttonStyle(.plain)
            }
            Spacer(minLength: 0)
            Text(speedText)
                .font(.system(size: 32, weight: .black, design: .rounded))
                .foregroundColor(speedTint)
            Text("km/h")
                .font(.system(size: 10, weight: .semibold))
                .foregroundColor(theme.text3Color)
        }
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

    private var bmsSeen: Bool { (bms["seen"] as? NSNumber)?.boolValue ?? false }

    /// 电池包 SOC%（0x292）。没收到就是 nil，顶部按钮显示「电池」二字。
    private var socValue: Double? {
        guard bmsSeen, let n = bms["soc"] as? NSNumber else { return nil }
        return n.doubleValue
    }

    private var socShort: String {
        guard let s = socValue else { return "电池" }
        return "\(Int(s.rounded()))%"
    }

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

    private func speedBar() -> some View {
        DashSpeedBar(theme: theme,
                     speed: speedValue,
                     text: speedText,
                     tint: speedTint)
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

// MARK: - 速度条（v2.13，替掉 200km/h 大圆盘）

/// 竖屏用横向速度条：上面一个超大数字，下面一条 0–200 的横尺。
/// 比大圆盘省一半高度，占满程多少一眼可见，也不再和功率圆盘上下对冲。
struct DashSpeedBar: View {
    let theme: DashTheme
    let speed: Double?
    let text: String
    let tint: Color

    private let maxSpeed: Double = 200.0
    private var fraction: CGFloat {
        let f = (speed ?? 0) / maxSpeed
        return CGFloat(min(max(f, 0), 1))
    }

    var body: some View {
        VStack(spacing: 6) {
            HStack(alignment: .firstTextBaseline, spacing: 7) {
                Text(text)
                    .font(.system(size: 68, weight: .black, design: .rounded))
                    .monospacedDigit()
                    .foregroundColor(tint)
                    .lineLimit(1)
                    .minimumScaleFactor(0.5)
                Text("km/h")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundColor(theme.text3Color)
                    .tracking(1)
            }
            bar
            ticks
        }
        .frame(maxWidth: .infinity)
    }

    private var bar: some View {
        GeometryReader { g in
            let w = g.size.width
            ZStack(alignment: .leading) {
                RoundedRectangle(cornerRadius: 8)
                    .fill(theme.borderColor.opacity(0.55))
                RoundedRectangle(cornerRadius: 8)
                    .fill(LinearGradient(colors: [theme.accentColor, theme.blueColor, theme.red],
                                         startPoint: .leading, endPoint: .trailing))
                    .frame(width: max(6, w * fraction))
                    .animation(.easeOut(duration: 0.2), value: fraction)
            }
            .frame(height: 16)
            .frame(maxHeight: .infinity, alignment: .center)
        }
        .frame(height: 22)
    }

    private var ticks: some View {
        VStack(spacing: 3) {
            HStack(spacing: 0) {
                ForEach(0..<21, id: \.self) { i in
                    Rectangle()
                        .fill(theme.text3Color.opacity(i % 5 == 0 ? 0.7 : 0.28))
                        .frame(width: i % 5 == 0 ? 1.5 : 1, height: i % 5 == 0 ? 9 : 4)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
            HStack(spacing: 0) {
                Text("0")
                Spacer(minLength: 0)
                Text("100")
                Spacer(minLength: 0)
                Text("200")
            }
            .font(.system(size: 9, design: .monospaced))
            .foregroundColor(theme.text3Color)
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

// MARK: - 主界面常驻状态卡（v2.7）：一张卡装下 电池 / 四轮 / 这条线
//
// 开车时要瞄的数全在这一条里，不再拆成几块各占地方：
//   左  电池：SOC%、电压、电流、电池温度
//   中  胎压：左前 / 右前 / 左后 / 右后（bar ↔ psi 跟随设置）
//   右  这条线：0x229 帧数、CAN 错误
// 没收到就是「--」，不会挡住仪表。

struct DashStatusCard: View {
    let theme: DashTheme
    @ObservedObject var client: BoardClient
    /// v2.13：竖屏两行（电池+CAN 一行、四轮胎压一行）
    var twoRows: Bool = false

    @AppStorage("dash_tpms_psi") private var psiUnit: Bool = false

    var body: some View {
        Group {
            if twoRows { twoRowBody } else { oneRowBody }
        }
        .background(theme.card2Color, in: RoundedRectangle(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(theme.borderColor, lineWidth: 1)
        )
    }

    /// v2.13：竖屏两行 —— 一行电池 + CAN 计数，一行四轮胎压，字能放大不再挤
    private var twoRowBody: some View {
        VStack(spacing: 0) {
            HStack(spacing: 0) {
                batteryPart
                    .frame(maxWidth: .infinity)
                vLine
                busPart
                    .frame(maxWidth: .infinity)
            }
            .frame(height: 52)
            Rectangle()
                .fill(theme.borderColor)
                .frame(height: 1)
            tpmsPart
                .padding(.vertical, 2)
        }
        .padding(.vertical, 2)
    }

    private var oneRowBody: some View {
        HStack(spacing: 0) {
            batteryPart
                .frame(maxWidth: .infinity)
            vLine
            tpmsPart
                .frame(maxWidth: .infinity)
            vLine
            busPart
                .frame(maxWidth: .infinity)
        }
        .frame(height: 52)
    }

    private var vLine: some View {
        Rectangle()
            .fill(theme.borderColor)
            .frame(width: 1, height: 30)
    }

    // MARK: 电池段

    private var bms: [String: Any] { client.dict("bms") }
    private var bmsSeen: Bool { (bms["seen"] as? NSNumber)?.boolValue ?? false }

    private func dbl(_ d: [String: Any], _ k: String) -> Double? {
        (d[k] as? NSNumber)?.doubleValue
    }

    private var soc: Double? { dbl(bms, "soc") }
    private var volt: Double? { dbl(bms, "voltage") }
    private var amp: Double? { dbl(bms, "current") }
    private var tempOK: Bool { (bms["temp_ok"] as? NSNumber)?.boolValue ?? false }

    private var socText: String {
        guard let s = soc else { return "--" }
        return "\(Int(s.rounded()))"
    }

    private var socColor: Color {
        guard let s = soc else { return theme.text3Color }
        if s < 20 { return theme.red }
        if s < 50 { return theme.yellow }
        return theme.accentColor
    }

    private var voltText: String {
        guard let v = volt else { return "--" }
        return String(format: "%.0f", v)
    }

    private var ampText: String {
        guard let i = amp else { return "--" }
        return String(format: "%+.0f", i)
    }

    private var tempText: String {
        guard tempOK, let lo = dbl(bms, "temp_min"), let hi = dbl(bms, "temp_max") else { return "--" }
        return "\(Int(lo.rounded()))~\(Int(hi.rounded()))"
    }

    private var batteryPart: some View {
        HStack(spacing: 6) {
            VStack(alignment: .leading, spacing: 0) {
                HStack(alignment: .firstTextBaseline, spacing: 1) {
                    Text(socText)
                        .font(.system(size: 19, weight: .black, design: .rounded))
                        .monospacedDigit()
                        .foregroundColor(socColor)
                        .lineLimit(1)
                        .minimumScaleFactor(0.6)
                    Text("%")
                        .font(.system(size: 9, weight: .bold))
                        .foregroundColor(theme.text3Color)
                }
                Text("电池")
                    .font(.system(size: 8))
                    .foregroundColor(theme.text3Color)
            }
            VStack(alignment: .leading, spacing: 0) {
                Text("\(voltText)V")
                    .font(.system(size: 10, weight: .bold, design: .monospaced))
                    .foregroundColor(bmsSeen ? theme.textColor : theme.text3Color)
                Text("\(ampText)A")
                    .font(.system(size: 9, design: .monospaced))
                    .foregroundColor(theme.text2Color)
                Text("\(tempText)℃")
                    .font(.system(size: 9, design: .monospaced))
                    .foregroundColor(theme.text3Color)
            }
            Spacer(minLength: 0)
        }
        .padding(.leading, 9)
        .padding(.trailing, 5)
    }

    // MARK: 胎压段

    private var tpms: [String: Any] { client.dict("tpms") }
    private var tpmsSeen: Bool { (tpms["seen"] as? NSNumber)?.boolValue ?? false }

    private func slots(_ key: String) -> [Double?] {
        guard let arr = tpms[key] as? [Any] else { return [nil, nil, nil, nil] }
        return (0..<4).map { i -> Double? in
            guard i < arr.count else { return nil }
            return (arr[i] as? NSNumber)?.doubleValue
        }
    }

    private func posSlots() -> [Int?] {
        guard let arr = tpms["pos"] as? [Any] else { return [nil, nil, nil, nil] }
        return (0..<4).map { i -> Int? in
            guard i < arr.count else { return nil }
            return (arr[i] as? NSNumber)?.intValue
        }
    }

    private func tireSlot(_ position: Int) -> Int {
        let pos = posSlots()
        if let idx = pos.firstIndex(where: { (v: Int?) -> Bool in (v ?? -1) == position }) { return idx }
        return position
    }

    private var unitText: String { psiUnit ? "psi" : "bar" }

    private func pressureText(_ slot: Int) -> String {
        guard let mbar = slots("mbar")[slot] else { return "--" }
        if psiUnit { return String(format: "%.1f", mbar / 68.9476) }
        return String(format: "%.2f", mbar / 100.0)
    }

    private func pressureColor(_ slot: Int) -> Color {
        guard let mbar = slots("mbar")[slot] else { return theme.text3Color }
        let bar = mbar / 100.0
        if bar < 2.0 { return theme.red }
        if bar < 2.2 || bar > 3.2 { return theme.yellow }
        return theme.textColor
    }

    private var tpmsPart: some View {
        VStack(spacing: 1) {
            HStack(spacing: 3) {
                Text("胎压")
                    .font(.system(size: 8))
                    .foregroundColor(theme.text3Color)
                Text(unitText)
                    .font(.system(size: 7, weight: .semibold))
                    .foregroundColor(theme.text3Color.opacity(0.75))
                Spacer(minLength: 0)
                if tpmsSeen {
                    Circle()
                        .fill(theme.accentColor)
                        .frame(width: 4, height: 4)
                }
            }
            .padding(.horizontal, 7)
            HStack(spacing: 2) {
                tireMicro(0, "左前")
                tireMicro(1, "右前")
                tireMicro(2, "左后")
                tireMicro(3, "右后")
            }
            .padding(.horizontal, 4)
        }
        .padding(.vertical, 4)
    }

    private func tireMicro(_ position: Int, _ label: String) -> some View {
        let slot = tireSlot(position)
        return VStack(spacing: 0) {
            Text(label)
                .font(.system(size: 7))
                .foregroundColor(theme.text3Color)
                .lineLimit(1)
            Text(pressureText(slot))
                .font(.system(size: 12, weight: .black, design: .rounded))
                .monospacedDigit()
                .foregroundColor(pressureColor(slot))
                .lineLimit(1)
                .minimumScaleFactor(0.5)
        }
        .frame(maxWidth: .infinity)
    }

    // MARK: 这条线段

    private var rx229: Int { client.int("gear_229_rx") }

    private var errText: String {
        let e = client.int("crc_errors")
        if e < 0 { return "错误 --" }
        return e == 0 ? "错误 0" : "错误 \(e)"
    }

    private var errColor: Color {
        let e = client.int("crc_errors")
        return e > 0 ? theme.yellow : theme.text3Color
    }

    private var busPart: some View {
        VStack(alignment: .leading, spacing: 1) {
            HStack(spacing: 3) {
                Circle()
                    .fill(rx229 > 0 ? theme.accentColor : theme.yellow)
                    .frame(width: 4, height: 4)
                Text("0x229")
                    .font(.system(size: 8, design: .monospaced))
                    .foregroundColor(theme.text3Color)
            }
            Text(rx229 < 0 ? "--" : "\(rx229) 帧")
                .font(.system(size: 11, weight: .bold, design: .monospaced))
                .foregroundColor(rx229 > 0 ? theme.accentColor : theme.yellow)
                .lineLimit(1)
                .minimumScaleFactor(0.6)
            Text(errText)
                .font(.system(size: 8, design: .monospaced))
                .foregroundColor(errColor)
                .lineLimit(1)
                .minimumScaleFactor(0.6)
        }
        .padding(.horizontal, 7)
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

// MARK: - 电池 / 胎压面板（v2.4）
//
// 数据全部来自板子 /api/status 里本来就有的两个子对象（固件 v12.9 一直在上报，App 之前只是没画）：
//   bms  ← 0x132 电压/电流 · 0x292 SOC · 0x312 电池温度 · 0x33A 车机 SOC
//   tpms ← 0x219 VCSEC_TPMSData（四轮 mbar / ℃ / 位置）
// 这几帧都在 Vehicle CAN（X179 的 9、10 针），挡位板接线对了才有数；帧来源全 0 就是线没接对。

struct DashDataPanel: View {
    let theme: DashTheme
    @ObservedObject var client: BoardClient
    let close: () -> Void

    @AppStorage("dash_tpms_psi") private var psiUnit: Bool = false
    @AppStorage("dash_log_ids") private var idFilter: String = "229"
    @ObservedObject private var stream = CANStream.shared

    var body: some View {
        GeometryReader { geo in
            let landscape = geo.size.width > geo.size.height
            ZStack {
                theme.bgColor.opacity(0.97).ignoresSafeArea()
                    .onTapGesture { close() }
                VStack(spacing: 8) {
                    header
                    ScrollView(.vertical, showsIndicators: false) {
                        if landscape {
                            HStack(alignment: .top, spacing: 12) {
                                VStack(spacing: 10) {
                                    bmsCard
                                    canBusCard
                                }
                                VStack(spacing: 10) {
                                    tpmsCard
                                    canLogCard
                                }
                            }
                        } else {
                            VStack(spacing: 10) {
                                bmsCard
                                tpmsCard
                                canBusCard
                                canLogCard
                            }
                        }
                    }
                    footer
                }
                .padding(.horizontal, 14)
                .padding(.top, landscape ? 10 : 40)
                .padding(.bottom, landscape ? 6 : 26)
            }
            .frame(width: geo.size.width, height: geo.size.height)
        }
        .onDisappear { stream.stop() }
    }

    // MARK: 顶部 / 底部

    private var header: some View {
        HStack(spacing: 8) {
            Text("诊断 · 电池 / 胎压 / CAN")
                .font(.system(size: 15, weight: .bold, design: .rounded))
                .foregroundColor(theme.textColor)
            Text("9、10 针 Vehicle CAN")
                .font(.system(size: 8, design: .monospaced))
                .foregroundColor(theme.text3Color)
            Spacer(minLength: 0)
            Button {
                close()
            } label: {
                Image(systemName: "xmark")
                    .font(.system(size: 11, weight: .bold))
                    .foregroundColor(theme.text2Color)
                    .frame(width: 28, height: 26)
                    .background(theme.card2Color, in: RoundedRectangle(cornerRadius: 8))
            }
        }
    }

    private var footer: some View {
        HStack(spacing: 5) {
            Image(systemName: "info.circle")
                .font(.system(size: 9))
            Text(client.reachable
                 ? "点空白处关闭；读不到数就查挡位板是不是接在 9、10"
                 : "未连接板子：先连热点 Tesla-Gear")
                .font(.system(size: 9))
                .lineLimit(1)
                .minimumScaleFactor(0.65)
            Spacer(minLength: 0)
        }
        .foregroundColor(theme.text3Color)
    }

    // MARK: 取值

    private var bms: [String: Any] { client.dict("bms") }
    private var bmsSeen: Bool { (bms["seen"] as? NSNumber)?.boolValue ?? false }
    private var tpms: [String: Any] { client.dict("tpms") }
    private var tpmsSeen: Bool { (tpms["seen"] as? NSNumber)?.boolValue ?? false }
    private var tpmsStale: Bool { (tpms["stale"] as? NSNumber)?.boolValue ?? false }
    private var tpmsAge: Int { (tpms["age_s"] as? NSNumber)?.intValue ?? -1 }

    private func dbl(_ d: [String: Any], _ k: String) -> Double? {
        (d[k] as? NSNumber)?.doubleValue
    }

    private var soc: Double? { dbl(bms, "soc") }
    private var carSoc: Double? { dbl(bms, "car_soc") }
    private var volt: Double? { dbl(bms, "voltage") }
    private var amp: Double? { dbl(bms, "current") }
    private var tempMin: Double? { dbl(bms, "temp_min") }
    private var tempMax: Double? { dbl(bms, "temp_max") }
    private var tempOK: Bool { (bms["temp_ok"] as? NSNumber)?.boolValue ?? false }
    private var kw: Double? {
        guard let v = volt, let i = amp else { return nil }
        return v * i / 1000.0
    }

    private func count(_ key: String) -> String {
        let n = client.int(key)
        return n < 0 ? "-" : "\(n)"
    }

    private var counterColor: Color {
        let hv = client.int("bms_hv_seen")
        let sc = client.int("bms_soc_seen")
        return (hv > 0 && sc > 0) ? theme.text2Color : theme.yellow
    }

    // MARK: 胎压取值

    private func slots(_ d: [String: Any], _ key: String) -> [Double?] {
        guard let arr = d[key] as? [Any] else { return [nil, nil, nil, nil] }
        return (0..<4).map { i -> Double? in
            guard i < arr.count else { return nil }
            return (arr[i] as? NSNumber)?.doubleValue
        }
    }

    private var pMbar: [Double?] { slots(tpms, "mbar") }
    private var pTemp: [Double?] { slots(tpms, "temp") }

    private func posSlots() -> [Int?] {
        guard let arr = tpms["pos"] as? [Any] else { return [nil, nil, nil, nil] }
        return (0..<4).map { i -> Int? in
            guard i < arr.count else { return nil }
            return (arr[i] as? NSNumber)?.intValue
        }
    }

    /// slot 按位置重排：0 左前 / 1 右前 / 2 左后 / 3 右后。pos 缺失时按 slot 顺序硬排。
    private func tireSlot(_ position: Int) -> Int {
        let pos = posSlots()
        if let idx = pos.firstIndex(where: { (v: Int?) -> Bool in (v ?? -1) == position }) { return idx }
        return position
    }

    private var pressureUnit: String { psiUnit ? "psi" : "bar" }

    private func pressureText(_ slot: Int) -> String {
        guard let mbar = pMbar[slot] else { return "--" }
        if psiUnit { return String(format: "%.1f", mbar / 68.9476) }
        return String(format: "%.2f", mbar / 100.0)
    }

    private func pressureColor(_ slot: Int) -> Color {
        guard let mbar = pMbar[slot] else { return theme.text3Color }
        let bar = mbar / 100.0
        if bar < 2.0 { return theme.red }
        if bar < 2.2 || bar > 3.2 { return theme.yellow }
        return theme.accentColor
    }

    private func tireTempText(_ slot: Int) -> String {
        guard let t = pTemp[slot] else { return "温度 --" }
        return "\(Int(t.rounded())) ℃"
    }

    private var tpmsNote: String {
        if !tpmsSeen { return "没收到 0x219：这条线该有，先查接线（9、10）" }
        if tpmsStale { return "0x219 已停更 \(tpmsAge)s 前（停车后不重新发）" }
        return "0x219 收到 · \(tpmsAge < 0 ? 0 : tpmsAge)s 前"
    }

    // MARK: 电池卡

    private var socText: String {
        guard let s = soc else { return "--" }
        return "\(Int(s.rounded()))"
    }

    private var socColor: Color {
        guard let s = soc else { return theme.text3Color }
        if s < 20 { return theme.red }
        if s < 50 { return theme.yellow }
        return theme.accentColor
    }

    private var voltText: String {
        guard let v = volt else { return "--" }
        return String(format: "%.1f", v)
    }

    private var ampText: String {
        guard let i = amp else { return "--" }
        return String(format: "%+.1f", i)
    }

    private var tempText: String {
        guard tempOK, let lo = tempMin, let hi = tempMax else { return "--" }
        return "\(Int(lo.rounded()))~\(Int(hi.rounded()))"
    }

    private var kwText: String {
        guard let k = kw else { return "--" }
        if abs(k) < 1 { return "0 kW" }
        return String(format: "%+.0f kW", k)
    }

    private var bmsCard: some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack(spacing: 7) {
                badge("B", theme.accentColor)
                VStack(alignment: .leading, spacing: 1) {
                    Text("电池 BMS")
                        .font(.system(size: 13, weight: .bold))
                        .foregroundColor(theme.textColor)
                    Text("0x132 · 0x292 · 0x312")
                        .font(.system(size: 8, design: .monospaced))
                        .foregroundColor(theme.text3Color)
                }
                Spacer(minLength: 0)
                Circle()
                    .fill(bmsSeen ? theme.accentColor : theme.yellow)
                    .frame(width: 6, height: 6)
                Text(bmsSeen ? "有数据" : "无数据")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundColor(bmsSeen ? theme.accentColor : theme.yellow)
            }

            HStack(alignment: .bottom, spacing: 10) {
                HStack(alignment: .firstTextBaseline, spacing: 1) {
                    Text(socText)
                        .font(.system(size: 38, weight: .black, design: .rounded))
                        .monospacedDigit()
                        .foregroundColor(socColor)
                        .lineLimit(1)
                        .minimumScaleFactor(0.5)
                    Text("%")
                        .font(.system(size: 13, weight: .bold))
                        .foregroundColor(theme.text3Color)
                }
                .frame(minWidth: 70, alignment: .leading)

                HStack(spacing: 6) {
                    metricTile("电压", voltText, "V")
                    metricTile("电流", ampText, "A")
                    metricTile("电池温", tempText, "℃")
                }
            }

            HStack(spacing: 6) {
                textPill("功率 \(kwText)", theme.text2Color)
                if let c = carSoc {
                    textPill(String(format: "车机 %.0f%%", c), theme.blueColor)
                }
                Spacer(minLength: 0)
            }

            hairline

            HStack(spacing: 7) {
                Text("帧来源")
                    .font(.system(size: 9))
                    .foregroundColor(theme.text3Color)
                Text("HV \(count("bms_hv_seen")) · SOC \(count("bms_soc_seen")) · 热 \(count("bms_thermal_seen"))")
                    .font(.system(size: 9, design: .monospaced))
                    .foregroundColor(counterColor)
                    .lineLimit(1)
                    .minimumScaleFactor(0.7)
                Spacer(minLength: 0)
            }
        }
        .padding(11)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(theme.cardColor, in: RoundedRectangle(cornerRadius: 14))
        .overlay(
            RoundedRectangle(cornerRadius: 14)
                .stroke(theme.borderColor, lineWidth: 1)
        )
    }

    // MARK: 胎压卡

    private var tpmsCard: some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack(spacing: 7) {
                badge("T", theme.blueColor)
                VStack(alignment: .leading, spacing: 1) {
                    Text("胎压")
                        .font(.system(size: 13, weight: .bold))
                        .foregroundColor(theme.textColor)
                    Text("0x219 · VCSEC TPMS")
                        .font(.system(size: 8, design: .monospaced))
                        .foregroundColor(theme.text3Color)
                }
                Spacer(minLength: 0)
                Button {
                    withAnimation(.easeOut(duration: 0.12)) { psiUnit.toggle() }
                } label: {
                    Text(pressureUnit)
                        .font(.system(size: 10, weight: .bold))
                        .foregroundColor(theme.text2Color)
                        .padding(.horizontal, 8).padding(.vertical, 3)
                        .background(theme.card2Color, in: Capsule())
                }
            }

            HStack(spacing: 7) {
                tireCell(0, "左前")
                tireCell(1, "右前")
            }
            HStack(spacing: 7) {
                tireCell(2, "左后")
                tireCell(3, "右后")
            }

            hairline

            HStack(spacing: 5) {
                Text(tpmsNote)
                    .font(.system(size: 9))
                    .foregroundColor(tpmsSeen ? theme.text3Color : theme.yellow)
                    .lineLimit(1)
                    .minimumScaleFactor(0.65)
                Spacer(minLength: 0)
            }
        }
        .padding(11)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(theme.cardColor, in: RoundedRectangle(cornerRadius: 14))
        .overlay(
            RoundedRectangle(cornerRadius: 14)
                .stroke(theme.borderColor, lineWidth: 1)
        )
    }

    private func tireCell(_ position: Int, _ label: String) -> some View {
        let slot = tireSlot(position)
        return VStack(alignment: .leading, spacing: 2) {
            Text(label)
                .font(.system(size: 9, weight: .semibold))
                .foregroundColor(theme.text3Color)
            HStack(alignment: .firstTextBaseline, spacing: 2) {
                Text(pressureText(slot))
                    .font(.system(size: 19, weight: .black, design: .rounded))
                    .monospacedDigit()
                    .foregroundColor(pressureColor(slot))
                    .lineLimit(1)
                    .minimumScaleFactor(0.6)
                Text(pressureUnit)
                    .font(.system(size: 8, weight: .semibold))
                    .foregroundColor(theme.text3Color)
            }
            Text(tireTempText(slot))
                .font(.system(size: 8))
                .foregroundColor(theme.text3Color)
        }
        .padding(.vertical, 5)
        .padding(.horizontal, 7)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(theme.card2Color, in: RoundedRectangle(cornerRadius: 9))
    }

    // MARK: CAN 总线卡

    private func groupNum(_ v: Int) -> String {
        let f = NumberFormatter()
        f.numberStyle = .decimal
        f.groupingSeparator = " "
        return f.string(from: NSNumber(value: v)) ?? "\(v)"
    }

    private func n(_ key: String) -> String {
        let v = client.int(key)
        return v < 0 ? "-" : groupNum(v)
    }

    private var fpsText: String {
        guard let f = client.double("fps") else { return "--" }
        return String(format: "%.0f", f)
    }

    private var errColor: Color {
        let e = client.int("crc_errors")
        return e > 0 ? theme.yellow : theme.accentColor
    }

    private var canBusCard: some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack(spacing: 7) {
                badge("C", theme.blueColor)
                VStack(alignment: .leading, spacing: 1) {
                    Text("CAN 总线")
                        .font(.system(size: 13, weight: .bold))
                        .foregroundColor(theme.textColor)
                    Text("9、10 这条线的收 / 发 / 错")
                        .font(.system(size: 8))
                        .foregroundColor(theme.text3Color)
                }
                Spacer(minLength: 0)
                Button {
                    client.send("can_counters_reset", true)
                } label: {
                    Text("复位计数")
                        .font(.system(size: 10, weight: .bold))
                        .foregroundColor(theme.text2Color)
                        .padding(.horizontal, 8).padding(.vertical, 3)
                        .background(theme.card2Color, in: Capsule())
                }
            }

            HStack(spacing: 6) {
                metricTile("接收", n("rx_count"), "")
                metricTile("发送", n("tx_count"), "")
                metricTile("改写", n("tx_modified"), "")
                metricTile("帧/秒", fpsText, "")
            }

            HStack(spacing: 6) {
                textPill("CAN 错误 \(n("crc_errors"))", errColor)
                Spacer(minLength: 0)
            }

            hairline

            HStack(spacing: 5) {
                Text("RX 丢 \(n("rx_missed_count")) · 总线 \(n("bus_error_count")) · 发送失败 \(n("tx_failed_count"))")
                    .font(.system(size: 9, design: .monospaced))
                    .foregroundColor(theme.text3Color)
                    .lineLimit(1)
                    .minimumScaleFactor(0.6)
                Spacer(minLength: 0)
            }
        }
        .padding(11)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(theme.cardColor, in: RoundedRectangle(cornerRadius: 14))
        .overlay(
            RoundedRectangle(cornerRadius: 14)
                .stroke(theme.borderColor, lineWidth: 1)
        )
    }

    // MARK: CAN 日志卡（板子 82 端口 /stream，candump 格式）

    private var canLogCard: some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack(spacing: 7) {
                badge("L", theme.yellow)
                VStack(alignment: .leading, spacing: 1) {
                    Text("CAN 日志")
                        .font(.system(size: 13, weight: .bold))
                        .foregroundColor(theme.textColor)
                    Text("82 端口 /stream · 原样 candump")
                        .font(.system(size: 8, design: .monospaced))
                        .foregroundColor(theme.text3Color)
                }
                Spacer(minLength: 0)
                Circle()
                    .fill(stream.running ? theme.accentColor : theme.text3Color)
                    .frame(width: 6, height: 6)
                Text(stream.running ? "采集中" : "空闲")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundColor(stream.running ? theme.accentColor : theme.text3Color)
            }

            HStack(spacing: 6) {
                TextField("过滤 ID：229 或 229,3C2，空 = 全收", text: $idFilter)
                    .textInputAutocapitalization(.characters)
                    .autocorrectionDisabled()
                    .font(.system(size: 11, design: .monospaced))
                    .foregroundColor(theme.textColor)
                    .padding(.horizontal, 8).padding(.vertical, 5)
                    .background(theme.card2Color, in: RoundedRectangle(cornerRadius: 8))
                Button {
                    if stream.running {
                        stream.stop()
                    } else {
                        idFilter = idFilter.trimmingCharacters(in: .whitespaces)
                        stream.start(host: client.host, ids: idFilter)
                    }
                } label: {
                    Text(stream.running ? "停止" : "开始")
                        .font(.system(size: 12, weight: .bold))
                        .foregroundColor(stream.running ? theme.red : theme.bgColor)
                        .padding(.horizontal, 12).padding(.vertical, 5)
                        .background(stream.running ? theme.red.opacity(0.18) : theme.accentColor,
                                    in: Capsule())
                        .overlay(
                            Capsule().stroke(stream.running ? theme.red.opacity(0.55) : .clear,
                                             lineWidth: 1)
                        )
                }
            }

            HStack(spacing: 8) {
                Text("收到 \(stream.received) 帧")
                    .font(.system(size: 9, design: .monospaced))
                    .foregroundColor(theme.text2Color)
                if !stream.statusText.isEmpty {
                    Text(stream.statusText)
                        .font(.system(size: 8, design: .monospaced))
                        .foregroundColor(theme.text3Color)
                        .lineLimit(1)
                        .minimumScaleFactor(0.6)
                }
                Spacer(minLength: 0)
            }

            logList

            Text(stream.running
                 ? "正在抓：板子只服务一个客户端，网页那边的采集会被顶掉"
                 : "0x229 只在转方向盘时才有帧；不动是 0 帧属于正常")
                .font(.system(size: 9))
                .foregroundColor(theme.text3Color)
                .lineLimit(2)
                .minimumScaleFactor(0.7)
        }
        .padding(11)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(theme.cardColor, in: RoundedRectangle(cornerRadius: 14))
        .overlay(
            RoundedRectangle(cornerRadius: 14)
                .stroke(theme.borderColor, lineWidth: 1)
        )
    }

    @ViewBuilder
    private var logList: some View {
        ScrollView(.vertical, showsIndicators: false) {
            VStack(alignment: .leading, spacing: 2) {
                if stream.lines.isEmpty {
                    Text(stream.errorText ?? "点「开始」抓帧")
                        .font(.system(size: 10))
                        .foregroundColor(stream.errorText == nil ? theme.text3Color : theme.red)
                        .padding(.vertical, 6).padding(.horizontal, 8)
                } else {
                    ForEach(stream.lines) { line in
                        HStack(spacing: 6) {
                            Text(line.t)
                                .foregroundColor(theme.text3Color)
                                .frame(width: 52, alignment: .leading)
                            Text(line.canID)
                                .foregroundColor(theme.accentColor)
                            Text(line.data)
                                .foregroundColor(theme.textColor)
                                .lineLimit(1)
                                .minimumScaleFactor(0.8)
                            Spacer(minLength: 0)
                        }
                        .font(.system(size: 10, design: .monospaced))
                        .padding(.horizontal, 8)
                    }
                }
            }
            .padding(.vertical, 4)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .frame(height: 98)
        .background(theme.card2Color.opacity(0.5), in: RoundedRectangle(cornerRadius: 8))
    }

    // MARK: 小零件

    private func badge(_ letter: String, _ color: Color) -> some View {
        Text(letter)
            .font(.system(size: 13, weight: .black, design: .rounded))
            .foregroundColor(color)
            .frame(width: 24, height: 24)
            .background(color.opacity(0.16), in: RoundedRectangle(cornerRadius: 7))
    }

    private func metricTile(_ name: String, _ value: String, _ unit: String) -> some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(name)
                .font(.system(size: 8))
                .foregroundColor(theme.text3Color)
            HStack(alignment: .firstTextBaseline, spacing: 1) {
                Text(value)
                    .font(.system(size: 15, weight: .bold, design: .rounded))
                    .monospacedDigit()
                    .foregroundColor(theme.textColor)
                    .lineLimit(1)
                    .minimumScaleFactor(0.45)
                Text(unit)
                    .font(.system(size: 8, weight: .semibold))
                    .foregroundColor(theme.text3Color)
            }
        }
        .padding(.vertical, 4)
        .padding(.horizontal, 6)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(theme.card2Color, in: RoundedRectangle(cornerRadius: 8))
    }

    private func textPill(_ s: String, _ c: Color) -> some View {
        Text(s)
            .font(.system(size: 9, weight: .semibold))
            .foregroundColor(c)
            .padding(.horizontal, 6).padding(.vertical, 2)
            .background(c.opacity(0.13), in: Capsule())
    }

    private var hairline: some View {
        Rectangle()
            .fill(theme.borderColor)
            .frame(height: 1)
    }
}

// MARK: - CAN 原始流（板子 82 端口 /stream，candump 格式）
//
// 固件 http_can_stream.cpp 的接口：GET http://<板子地址>:82/stream?ids=229&meta=1
// 回 text/plain，连接不关；每帧一行 (秒.微秒) can0 229#HEX…
// 没有 Origin 的请求（App、curl）照发；Host 必须是板子自己的名字（192.168.x.x）。
// 板子一次只服务一个流客户端，网页那边在抓会被顶掉。

final class CANStream: NSObject, ObservableObject, URLSessionDataDelegate {
    static let shared = CANStream()

    struct Line: Identifiable {
        let id = UUID()
        let t: String
        let canID: String
        let data: String
    }

    @Published private(set) var lines: [Line] = []
    @Published private(set) var running = false
    @Published private(set) var received = 0
    @Published private(set) var statusText = ""
    @Published private(set) var errorText: String?

    private var session: URLSession?
    private var task: URLSessionDataTask?
    private var buffer = ""

    func start(host: String, ids: String) {
        stop()
        lines = []
        received = 0
        errorText = nil
        buffer = ""
        statusText = "连接中…"

        var comps = URLComponents()
        comps.scheme = "http"
        comps.host = host
        comps.port = 82
        comps.path = "/stream"
        var items = [URLQueryItem(name: "meta", value: "1")]
        let clean = ids
            .replacingOccurrences(of: " ", with: "")
            .replacingOccurrences(of: "0X", with: "")
            .replacingOccurrences(of: "0x", with: "")
        if !clean.isEmpty { items.append(URLQueryItem(name: "ids", value: clean)) }
        comps.queryItems = items

        guard let url = comps.url else {
            errorText = "地址拼不出来（host=\(host)）"
            return
        }
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 3600
        cfg.timeoutIntervalForResource = 3600
        cfg.requestCachePolicy = .reloadIgnoringLocalCacheData
        let s = URLSession(configuration: cfg, delegate: self, delegateQueue: .main)
        session = s
        let t = s.dataTask(with: url)
        task = t
        running = true
        t.resume()
    }

    func stop() {
        task?.cancel()
        session?.invalidateAndCancel()
        task = nil
        session = nil
        running = false
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask,
                    didReceive response: URLResponse,
                    completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) {
        if let h = response as? HTTPURLResponse, h.statusCode != 200 {
            statusText = "板子拒绝 HTTP \(h.statusCode)"
            errorText = "板子拒绝：HTTP \(h.statusCode)"
        }
        completionHandler(.allow)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        guard let chunk = String(data: data, encoding: .utf8) else { return }
        buffer += chunk
        while let r = buffer.range(of: "\r\n") {
            let raw = String(buffer[buffer.startIndex..<r.lowerBound])
            buffer.removeSubrange(buffer.startIndex..<r.upperBound)
            ingest(raw)
        }
        if buffer.count > 512 { buffer = "" }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        running = false
        if let e = error, (e as NSError).code != NSURLErrorCancelled {
            errorText = "流断了：\(e.localizedDescription)"
            statusText = "已断开"
        } else {
            statusText = "已停止"
        }
    }

    private func ingest(_ raw: String) {
        let s = raw.trimmingCharacters(in: .whitespaces)
        guard !s.isEmpty else { return }
        if s.hasPrefix("#") {
            statusText = s.replacingOccurrences(of: "# ", with: "")
            return
        }
        // (12.345678) can0 229#A1B2C3
        guard let close = s.firstIndex(of: ")"), let hash = s.firstIndex(of: "#") else { return }
        let t = s[s.index(after: s.startIndex)..<close]
        let rest = s[s.index(after: close)..<hash]
        let fields = rest.split(separator: " ").map(String.init)
        let canID = fields.count >= 2 ? fields[1] : (fields.last ?? "")
        var hex = String(s[s.index(after: hash)...])
        hex = hex.trimmingCharacters(in: .whitespaces)
        var data = ""
        var i = hex.startIndex
        while i < hex.endIndex {
            let next = hex.index(i, offsetBy: 2, limitedBy: hex.endIndex) ?? hex.endIndex
            data += (data.isEmpty ? "" : " ") + String(hex[i..<next])
            i = next
        }
        lines.insert(Line(t: String(t), canID: canID, data: data.isEmpty ? "(空)" : data), at: 0)
        received += 1
        if lines.count > 60 { lines.removeLast(lines.count - 60) }
    }
}

// MARK: - v2.50 三 Tab 根容器

/// 底部三 Tab：仪表 / 功能 / 设置。
/// 功能、设置各持有一份 DashSettingsView（@AppStorage 持久化共享，下发幂等），
/// 卡片内部、回执、NVS 记忆与既有指令一律不改。
/// [v15.04] 氛围灯独立页：第四个 Tab，复用既有 AmbientCard，链路 / 回执 / NVS 一律不改。
struct DashAmbientView: View {
    @ObservedObject var client: BoardClient
    @AppStorage("dash_theme") private var themeID: String = "neon"
    private var theme: DashTheme { DashThemes.theme(themeID) }

    var body: some View {
        ScrollView(.vertical, showsIndicators: false) {
            VStack(spacing: 14) {
                AmbientCard(theme: theme, client: client)
            }
            .padding(16)
        }
        .background(theme.bgColor.ignoresSafeArea())
    }
}


struct DashRootView: View {
    @ObservedObject var client: BoardClient
    @AppStorage("dash_theme") private var themeID: String = "neon"
    @State private var tab = 0
    // v2.61：底部四栏常驻贴底，不再上滑呼出 / 自动收起（页面与指令链路不变）
    @State private var barVisible = true
    @State private var hideWork: DispatchWorkItem?

    private var theme: DashTheme { DashThemes.theme(themeID) }
    private let barHeight: CGFloat = 62

    var body: some View {
        ZStack {
            theme.bgColor.ignoresSafeArea()

            // 当前页面（三个页面内容与指令链路原样复用）
            Group {
                switch tab {
                case 1:
                    DashSettingsView(client: client, embedded: true, section: .features)
                case 2:
                    DashSettingsView(client: client, embedded: true, section: .system)
                case 3:
                    DashAmbientView(client: client)
                default:
                    DashView(client: client, standalone: true)
                }
            }
            .padding(.bottom, barHeight)

            // 页面底部避让区（常驻栏上方）；手势保留，不再收起底栏。
            VStack {
                Spacer()
                Color.clear
                    .frame(height: 24)
                    .contentShape(Rectangle())
                    .gesture(
                        DragGesture(minimumDistance: 6)
                            .onEnded { v in
                                if v.translation.height < -6 { showBar() }
                                else if v.translation.height > 6 { hideBar() }
                            }
                    )
                    .onTapGesture { toggleBar() }
            }

            // 自定义底部栏：v2.61 起常驻贴底。
            VStack {
                Spacer()
                bottomBar
                    .offset(y: 0)
                    .animation(.easeInOut(duration: 0.25), value: barVisible)
            }
        }
        .preferredColorScheme(.dark)
        .statusBarHidden(true)
    }

    private func showBar() {
        barVisible = true
        // v2.61：常驻，不再自动计时收起
    }

    private func hideBar() {
        barVisible = false
        hideWork?.cancel()
    }

    private func toggleBar() {
        barVisible ? hideBar() : showBar()
    }

    private func scheduleHide() {
        hideWork?.cancel()
        let work = DispatchWorkItem { barVisible = false }
        hideWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 3, execute: work)
    }

    private var bottomBar: some View {
        HStack(spacing: 0) {
            barButton(0, "仪表", "gauge")
            barButton(1, "功能", "slider.horizontal.3")
            barButton(2, "设置", "gearshape")
            barButton(3, "氛围灯", "sparkles")
        }
        .padding(.top, 8)
        .padding(.bottom, 8)
        .background(theme.cardColor.opacity(0.96))
        .overlay(Rectangle().frame(height: 1).foregroundColor(theme.borderColor), alignment: .top)
    }

    private func barButton(_ i: Int, _ title: String, _ icon: String) -> some View {
        let active = tab == i
        return Button {
            tab = i
            showBar()
        } label: {
            VStack(spacing: 3) {
                Image(systemName: icon)
                    .font(.system(size: 20))
                Text(title).font(.system(size: 11))
            }
            .foregroundColor(active ? theme.accentColor : theme.text3Color)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 4)
        }
    }
}

/// v2.51 分类原型卡片式仪表主页。
struct DashProtoDashboard: View {
    let theme: DashTheme
    @ObservedObject var client: BoardClient
    let gearEnabled: Bool
    let active: Bool
    var onGear: (Int) -> Void

    var body: some View {
        VStack(spacing: 14) {
            header
            DashProtoGearCard(theme: theme, client: client,
                              gearEnabled: gearEnabled, active: active, onGear: onGear)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .padding(.horizontal, 16)
        .padding(.top, 18)
        .padding(.bottom, 28)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var header: some View {
        HStack(alignment: .top, spacing: 10) {
            VStack(alignment: .leading, spacing: 7) {
                Text("车控仪表")
                    .font(.system(size: 24, weight: .bold, design: .rounded))
                    .foregroundColor(theme.textColor)
                HStack(spacing: 8) {
                    Circle()
                        .fill(client.reachable ? theme.accentColor : theme.red)
                        .frame(width: 8, height: 8)
                    Text(client.reachable ? "已连接" : "未连接")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundColor(theme.text2Color)
                    Text("·").foregroundColor(theme.text3Color)
                    Text(client.host).font(.system(size: 13)).foregroundColor(theme.text2Color)
                    Text("·").foregroundColor(theme.text3Color)
                    Text("9/10 Vehicle CAN").font(.system(size: 13)).foregroundColor(theme.text3Color)
                }
            }
            Spacer(minLength: 8)
            chipTempPill
        }
    }

    /// 板载温度胶囊：标题栏右上角；≥75℃ 红、≥60℃ 黄、其余主题绿，读不到显示 --。纯新增，不动既有标题/连接行。
    private var chipTempText: String {
        guard let t = client.chipTemp else { return "--" }
        return String(format: "%.1f℃", t)
    }

    private var chipTempColor: Color {
        guard let t = client.chipTemp else { return theme.text3Color }
        if t >= 75 { return theme.red }
        if t >= 60 { return theme.yellow }
        return theme.accentColor
    }

    private var chipTempPill: some View {
        HStack(spacing: 5) {
            Image(systemName: "thermometer")
                .font(.system(size: 12, weight: .semibold))
            Text(chipTempText)
                .font(.system(size: 13, weight: .bold, design: .rounded))
        }
        .foregroundColor(chipTempColor)
        .padding(.horizontal, 11)
        .padding(.vertical, 7)
        .background(theme.card2Color, in: RoundedRectangle(cornerRadius: 13))
        .overlay(RoundedRectangle(cornerRadius: 13).stroke(theme.borderColor, lineWidth: 1))
    }

}

/// 卡片标题行：左标题，右侧小字附注。
struct DashProtoCardHeader: View {
    let theme: DashTheme
    let title: String
    var note: String? = nil
    var body: some View {
        HStack {
            Text(title).font(.system(size: 15, weight: .semibold)).foregroundColor(theme.textColor)
            Spacer(minLength: 8)
            if let note { Text(note).font(.system(size: 12)).foregroundColor(theme.text2Color) }
        }
    }
}

/// 单格指标：上数值、下名称。
struct DashProtoTile: View {
    let theme: DashTheme
    let value: String
    let label: String
    var color: Color? = nil
    var body: some View {
        VStack(spacing: 3) {
            Text(value)
                .font(.system(size: 16, weight: .semibold, design: .rounded))
                .monospacedDigit()
                .foregroundColor(color ?? theme.textColor)
                .lineLimit(1).minimumScaleFactor(0.5)
            Text(label).font(.system(size: 11)).foregroundColor(theme.text2Color)
        }
        .frame(maxWidth: .infinity)
    }
}

/// 能量 + 挡位卡：功率（回收/驱动）一行，P/R/N/D 四个挡位块（点按发既有 gear 指令）。
struct DashProtoGearCard: View {
    let theme: DashTheme
    @ObservedObject var client: BoardClient
    let gearEnabled: Bool
    let active: Bool
    var onGear: (Int) -> Void

    private var bms: [String: Any] { client.dict("bms") }
    private var powerKW: Double? {
        guard (bms["seen"] as? NSNumber)?.boolValue == true,
              let v = bms["voltage"] as? NSNumber,
              let i = bms["current"] as? NSNumber else { return nil }
        return v.doubleValue * i.doubleValue / 1000.0
    }
    private var powerText: String {
        guard let p = powerKW else { return "-- kW" }
        return String(format: "%.1f kW", p)
    }
    private var powerNote: String {
        guard let p = powerKW else { return "" }
        return p < 0 ? "（回收）" : "（驱动）"
    }
    private var powerColor: Color {
        guard let p = powerKW else { return theme.text2Color }
        return p < 0 ? theme.accentColor : theme.yellow
    }
    private var gearOn: Bool { gearEnabled && active }

    /// 车上真实挡位回读（DI_gear：1=P 2=R 3=N 4=D；-1 未上报、0 无效、7=SNA → 不高亮）。
    /// 注意：这是车上回读编码，与发挡指令码（D=1 R=2 P=3 N=4）不是一套，只用于高亮判断。
    private var readbackLetter: String? {
        switch client.int("gear") {
        case 1: return "P"
        case 2: return "R"
        case 3: return "N"
        case 4: return "D"
        default: return nil
        }
    }

    /// 当前车速（与主页 speedValue 同源：perf.speed / status.speed）；无车速帧返回 nil。
    private var speedNow: Double? {
        if let n = client.dict("perf")["speed"] as? NSNumber { return n.doubleValue }
        if let n = client.status["speed"] as? NSNumber { return n.doubleValue }
        return nil
    }
    private var speedText: String { speedNow.map { String(format: "%.0f", $0) } ?? "--" }
    private var speedRatio: Double {
        guard let s = speedNow else { return 0 }
        return min(max(s / 200.0, 0), 1)
    }
    /// 滑动挂挡联锁：开关开 + 板子激活 + 静止（|车速| ≤ 1.5 km/h；无车速帧时交固件侧兜底）。
    private var canSlide: Bool {
        guard gearOn else { return false }
        guard let s = speedNow else { return true }
        return abs(s) <= 1.5
    }

    var body: some View {
        VStack(spacing: 12) {
            HStack {
                Text("能量").font(.system(size: 15, weight: .semibold)).foregroundColor(theme.textColor)
                Spacer(minLength: 8)
                HStack(spacing: 4) {
                    Text(powerText)
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundColor(powerColor).monospacedDigit()
                    if !powerNote.isEmpty {
                        Text(powerNote).font(.system(size: 13)).foregroundColor(theme.text2Color)
                    }
                }
            }
            HStack(spacing: 10) {
                speedBlock
                sideColumn
            }
            HStack(spacing: 12) {
                gearRail
                carStage
            }
            .frame(maxHeight: .infinity)
            .simultaneousGesture(
                DragGesture(minimumDistance: 24)
                    .onEnded { value in
                        guard canSlide else { return }
                        let dy = value.translation.height
                        let dx = value.translation.width
                        // 纵向位移为主、超过阈值才认定为一次挂挡；横向漂移忽略。
                        guard abs(dy) > abs(dx), abs(dy) > 24 else { return }
                        UIImpactFeedbackGenerator(style: .medium).impactOccurred()
                        onGear(dy < 0 ? 1 : 2)   // 上滑 D(1)，下滑 R(2)，与原车行驶模式条一致
                    }
            )
            // 滑动挂挡可见引导：上滑 D、下滑 R；未连接时变淡。
            HStack(spacing: 18) {
                Label("上滑 D", systemImage: "chevron.up")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundColor(theme.accentColor)
                Label("下滑 R", systemImage: "chevron.down")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundColor(theme.blueColor)
                Text("在轨道上上下滑动")
                    .font(.system(size: 12))
                    .foregroundColor(theme.text3Color)
            }
            .opacity(gearOn ? 1 : 0.5)
        }
        .padding(16)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(theme.cardColor, in: RoundedRectangle(cornerRadius: 18))
    }

    /// 高亮块用档位色实心填充 + 白字；未回读到挡位时保持原灰底。
    private func highlightFill(_ letter: String) -> Color {
        switch letter {
        case "P": return theme.red
        case "R": return theme.blueColor
        case "D": return theme.accentColor
        default: return theme.text2Color
        }
    }

    /// 车速块：嵌在挡位卡上排，数字 + km/h + 渐变速度条。
    private var speedBlock: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text(speedText)
                    .font(.system(size: 28, weight: .bold, design: .rounded))
                    .monospacedDigit()
                    .foregroundColor(theme.textColor)
                Text("km/h").font(.system(size: 13)).foregroundColor(theme.text2Color)
            }
            GeometryReader { g in
                ZStack(alignment: .leading) {
                    Capsule().fill(theme.cardColor).frame(height: 8)
                    Capsule()
                        .fill(LinearGradient(colors: [theme.accentColor, theme.blueColor],
                                             startPoint: .leading, endPoint: .trailing))
                        .frame(width: g.size.width * speedRatio, height: 8)
                }
            }
            .frame(height: 8)
        }
        .padding(14)
        .frame(width: 118)
        .background(theme.card2Color, in: RoundedRectangle(cornerRadius: 14))
    }

    /// 原车风格竖滑动轨道：顶部 PRND 小字、当前挡靠左；点阵网格贯穿，联动小车 D 上 R 下、静态居中；P/长按嵌中下段。
    private var gearRail: some View {
        let letter = readbackLetter
        let railColor: Color = (letter != nil) ? highlightFill(letter!) : theme.text3Color
        return VStack(spacing: 10) {
            HStack(spacing: 6) {
                ForEach(["P", "R", "N", "D"], id: \.self) { g in
                    Text(g).font(.system(size: 10, weight: .semibold)).foregroundColor(theme.text3Color)
                }
            }
            HStack {
                Text(letter ?? "—")
                    .font(.system(size: 26, weight: .heavy, design: .rounded))
                    .foregroundColor(railColor)
                Spacer(minLength: 0)
            }
            railBody
        }
        .frame(minWidth: 52, maxHeight: .infinity)
        .padding(.vertical, 6)
    }

    /// 点阵贯穿层：点阵网格 + 联动小车 + P/长按中下段（主车模在中间列，轨道不重复大车型）。
    private var railBody: some View {
        ZStack {
            railDots
            railCarThumb
                .frame(maxHeight: .infinity, alignment: carAlignment)
            VStack(spacing: 2) {
                Text("P").font(.system(size: 16, weight: .heavy)).foregroundColor(theme.red)
                Text("长按").font(.system(size: 9)).foregroundColor(theme.text3Color)
            }
            .padding(.bottom, 150)
            .frame(maxHeight: .infinity, alignment: .bottom)
        }
        .frame(maxHeight: .infinity)
    }

    /// 小车纵向位置：D 偏上（向前）、R 偏下（向后），P/N/未连接静态居中。
    private var carAlignment: Alignment {
        switch readbackLetter {
        case "D": return .top
        case "R": return .bottom
        default: return .center
        }
    }

    /// 轨道联动小车（白车俯视缩略图），随挡上下移动。
    private var railCarThumb: some View {
        Image(uiImage: UIImage(named: "car-y") ?? UIImage())
            .resizable()
            .scaledToFit()
            .frame(height: 72)
    }

    /// 是否用斜侧 3/4 车模（P/D）；N/R 回正为正俯视。
    private var useSideCar: Bool {
        readbackLetter == "P" || readbackLetter == "D"
    }
    /// 车身前后轻微位姿：D 靠前(上)、R 靠后(下)，P/N 回中。
    private var bodyOffsetY: CGFloat {
        switch readbackLetter {
        case "D": return -8
        case "R": return 8
        default: return 0
        }
    }
    /// P 档驻车轻微下沉；其余保持原比例。
    private var bodyScale: CGFloat {
        readbackLetter == "P" ? 0.985 : 1.0
    }

    /// 中间主车模：P/D 斜侧 3/4 视角，N/R 正俯视；挂挡交叉淡入 + 轻微位姿联动。
    private var carStage: some View {
        ZStack {
            Image(uiImage: UIImage(named: "car-y") ?? UIImage())
                .resizable()
                .scaledToFit()
                .opacity(useSideCar ? 0 : 1)
            Image(uiImage: UIImage(named: "car-side") ?? UIImage())
                .resizable()
                .scaledToFit()
                .opacity(useSideCar ? 1 : 0)
            CarMotionOverlay(letter: readbackLetter, theme: theme)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .frame(maxHeight: .infinity, alignment: carAlignment)
        .offset(y: bodyOffsetY)
        .scaleEffect(bodyScale)
        .animation(.easeInOut(duration: 0.25), value: readbackLetter)
    }

    /// 点阵网格：3 列 × 15 行贯穿；上段 D 色、下段 R 色，回读 D 实亮上段、回读 R 实亮下段，未连接上下段淡彩示意。
    private var railDots: some View {
        let rows = 15
        return HStack(spacing: 12) {
            ForEach(0..<3, id: \.self) { _ in
                VStack(spacing: 9) {
                    ForEach(0..<rows, id: \.self) { i in
                        Circle()
                            .frame(width: 3.5, height: 3.5)
                            .foregroundColor(dotColor(i: i, rows: rows))
                            .frame(maxHeight: .infinity)
                    }
                }
                .frame(maxHeight: .infinity)
            }
        }
        .frame(maxHeight: .infinity)
    }

    /// 单点颜色：上段对应 D（accent），下段对应 R（blue）；回读到挡时对应段实亮，未连接时淡彩，中段灰。
    private func dotColor(i: Int, rows: Int) -> Color {
        let letter = readbackLetter
        let upper = i < 5
        let lower = i >= rows - 5
        if letter == "D" { return upper ? theme.accentColor : theme.text3Color.opacity(0.45) }
        if letter == "R" { return lower ? theme.blueColor : theme.text3Color.opacity(0.45) }
        if upper { return theme.accentColor.opacity(0.18) }
        if lower { return theme.blueColor.opacity(0.18) }
        return theme.text3Color.opacity(0.45)
    }

    /// 上排点按列：四键横排，保留直接点选切挡，与滑动挂挡并行可用。
    private var sideColumn: some View {
        HStack(spacing: 10) {
            sideRow("D", 1, theme.accentColor, "前进")
            sideRow("R", 2, theme.blueColor, "倒车")
            sideRow("N", 4, theme.text2Color, "空挡")
            sideRow("P", 3, theme.red, "驻停")
        }
    }

    private func sideRow(_ letter: String, _ code: Int, _ tint: Color, _ desc: String) -> some View {
        let isActive = readbackLetter == letter
        let fill: Color = isActive ? highlightFill(letter) : theme.card2Color
        return Button {
            if gearOn { onGear(code) }
        } label: {
            VStack(spacing: 3) {
                Text(letter)
                    .font(.system(size: 19, weight: .heavy, design: .rounded))
                    .foregroundColor(isActive ? Color.white : tint)
                Text(desc)
                    .font(.system(size: 11))
                    .foregroundColor(isActive ? Color.white : theme.text3Color)
            }
            .frame(height: 56)
            .frame(maxWidth: .infinity)
            .background(fill, in: RoundedRectangle(cornerRadius: 14))
            .overlay(RoundedRectangle(cornerRadius: 14).stroke(theme.borderColor, lineWidth: 1))
        }
        .disabled(!gearOn)
        .opacity(gearOn ? 1 : 0.5)
    }

}
/// 车模挡位反馈叠加层：P 红尾灯、D 车头光带、R 倒车灯 + 雷达弧；坐标按车身百分比，上车后对位微调。
private struct CarMotionOverlay: View {
    let letter: String?
    let theme: DashTheme

    private var tailOn: Bool { letter == "P" || letter == "R" }
    private var reverseOn: Bool { letter == "R" }
    private var headOn: Bool { letter == "D" }

    var body: some View {
        GeometryReader { g in
            let w = g.size.width, h = g.size.height
            ZStack {
                if headOn {
                    lampBar(w * 0.12, h * 0.10, theme.accentColor)
                        .position(x: w * 0.22, y: h * 0.18)
                    lampBar(w * 0.12, h * 0.10, theme.accentColor)
                        .position(x: w * 0.78, y: h * 0.18)
                }
                if tailOn {
                    lampBar(w * 0.12, h * 0.09, theme.red)
                        .position(x: w * 0.22, y: h * 0.88)
                    lampBar(w * 0.12, h * 0.09, theme.red)
                        .position(x: w * 0.78, y: h * 0.88)
                }
                if reverseOn {
                    lampBar(w * 0.34, h * 0.05, theme.blueColor)
                        .position(x: w * 0.5, y: h * 0.94)
                    ForEach(1...3, id: \.self) { r in
                        Circle()
                            .stroke(theme.blueColor.opacity(0.55 - Double(r) * 0.13), lineWidth: 1.5)
                            .frame(width: w * CGFloat(r) * 0.5, height: h * CGFloat(r) * 0.16)
                            .position(x: w * 0.5, y: h * 1.02)
                    }
                }
            }
        }
    }

    private func lampBar(_ width: CGFloat, _ height: CGFloat, _ color: Color) -> some View {
        ZStack {
            RoundedRectangle(cornerRadius: height / 2).fill(color).blur(radius: 5)
            RoundedRectangle(cornerRadius: height / 2).fill(color.opacity(0.9))
        }
        .frame(width: width, height: height)
    }
}

/// 电池 BMS 卡：SOC / 电压 / 电流 / 电池温。
struct DashProtoBmsCard: View {
    let theme: DashTheme
    @ObservedObject var client: BoardClient

    private var bms: [String: Any] { client.dict("bms") }
    private func dbl(_ k: String) -> Double? { (bms[k] as? NSNumber)?.doubleValue }

    private var socText: String { guard let s = dbl("soc") else { return "--" }; return "\(Int(s.rounded()))%" }
    private var voltText: String { guard let v = dbl("voltage") else { return "--" }; return String(format: "%.0fV", v) }
    private var ampText: String { guard let i = dbl("current") else { return "--" }; return String(format: "%+.0fA", i) }
    private var tempText: String {
        guard (bms["temp_ok"] as? NSNumber)?.boolValue == true, let t = dbl("temp_max") else { return "--" }
        return "\(Int(t.rounded()))℃"
    }

    var body: some View {
        VStack(spacing: 12) {
            DashProtoCardHeader(theme: theme, title: "电池 BMS", note: "0x132 · 0x292 · 0x312")
            HStack(spacing: 10) {
                DashProtoTile(theme: theme, value: socText, label: "SOC")
                DashProtoTile(theme: theme, value: voltText, label: "电压")
                DashProtoTile(theme: theme, value: ampText, label: "电流")
                DashProtoTile(theme: theme, value: tempText, label: "电池温")
            }
        }
        .padding(16)
        .background(theme.cardColor, in: RoundedRectangle(cornerRadius: 18))
    }
}

/// 胎压卡：左前 / 右前 / 左后 / 右后，单位跟随设置（bar ↔ psi）。
struct DashProtoTpmsCard: View {
    let theme: DashTheme
    @ObservedObject var client: BoardClient
    @AppStorage("dash_tpms_psi") private var psiUnit: Bool = false

    private var tpms: [String: Any] { client.dict("tpms") }
    private func slots(_ key: String) -> [Double?] {
        guard let arr = tpms[key] as? [Any] else { return [nil, nil, nil, nil] }
        return (0..<4).map { i in i < arr.count ? (arr[i] as? NSNumber)?.doubleValue : nil }
    }
    private func posSlots() -> [Int?] {
        guard let arr = tpms["pos"] as? [Any] else { return [nil, nil, nil, nil] }
        return (0..<4).map { i in i < arr.count ? (arr[i] as? NSNumber)?.intValue : nil }
    }
    private func tireSlot(_ position: Int) -> Int {
        let pos = posSlots()
        if let idx = pos.firstIndex(where: { ($0 ?? -1) == position }) { return idx }
        return position
    }
    private func pressureText(_ position: Int) -> String {
        let slot = tireSlot(position)
        guard let mbar = slots("mbar")[slot] else { return "--" }
        if psiUnit { return String(format: "%.1f", mbar / 68.9476) }
        return String(format: "%.2f", mbar / 100.0)
    }
    private func pressureColor(_ position: Int) -> Color {
        let slot = tireSlot(position)
        guard let mbar = slots("mbar")[slot] else { return theme.text3Color }
        let bar = mbar / 100.0
        if bar < 2.0 { return theme.red }
        if bar < 2.2 || bar > 3.2 { return theme.yellow }
        return theme.textColor
    }

    var body: some View {
        VStack(spacing: 12) {
            DashProtoCardHeader(theme: theme, title: "胎压", note: "0x219 · VCSEC TPMS")
            HStack(spacing: 10) {
                DashProtoTile(theme: theme, value: pressureText(0), label: "左前", color: pressureColor(0))
                DashProtoTile(theme: theme, value: pressureText(1), label: "右前", color: pressureColor(1))
                DashProtoTile(theme: theme, value: pressureText(2), label: "左后", color: pressureColor(2))
                DashProtoTile(theme: theme, value: pressureText(3), label: "右后", color: pressureColor(3))
            }
        }
        .padding(16)
        .background(theme.cardColor, in: RoundedRectangle(cornerRadius: 18))
    }
}

/// CAN 总线卡：接收 / 发送 / 改写 / 帧秒。
struct DashProtoCanCard: View {
    let theme: DashTheme
    @ObservedObject var client: BoardClient

    private func groupNum(_ v: Int) -> String {
        let f = NumberFormatter()
        f.numberStyle = .decimal
        f.groupingSeparator = " "
        return f.string(from: NSNumber(value: v)) ?? "\(v)"
    }
    private func count(_ key: String) -> String {
        let v = client.int(key)
        return v < 0 ? "-" : groupNum(v)
    }
    private var fpsText: String {
        guard let f = client.double("fps") else { return "--" }
        return String(format: "%.0f", f)
    }

    var body: some View {
        VStack(spacing: 12) {
            DashProtoCardHeader(theme: theme, title: "CAN 总线", note: "收 / 发 / 改写 / 帧秒")
            HStack(spacing: 10) {
                DashProtoTile(theme: theme, value: count("rx_count"), label: "接收")
                DashProtoTile(theme: theme, value: count("tx_count"), label: "发送")
                DashProtoTile(theme: theme, value: count("tx_modified"), label: "改写")
                DashProtoTile(theme: theme, value: fpsText, label: "帧/秒")
            }
        }
        .padding(16)
        .background(theme.cardColor, in: RoundedRectangle(cornerRadius: 18))
    }
}
