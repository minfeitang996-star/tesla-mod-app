import SwiftUI
import UIKit

/// 仪表主界面（v2.1 全屏版）：时速大环 + D / P / R 三个同规格大键。
/// 横屏：D 在左、R 在右，撑满整屏高度；环正下方是 P 大键。
/// 竖屏：环在上，D / P / R 三等分一排。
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
        let btnW = max(88, w * 0.23)
        let ring = min(h * 0.50, w * 0.40)
        return HStack(spacing: 10) {
            if swapLR {
                reverseButton.frame(width: btnW)
            } else {
                driveButton.frame(width: btnW)
            }
            VStack(spacing: 10) {
                speedRing(diameter: ring)
                parkButton(width: min(w * 0.34, 200), height: 62)
            }
            .frame(maxWidth: .infinity)
            if swapLR {
                driveButton.frame(width: btnW)
            } else {
                reverseButton.frame(width: btnW)
            }
        }
        .padding(.horizontal, 12)
        .padding(.top, 30)
        .padding(.bottom, 28)
        .frame(width: w, height: h)
    }

    private func portraitBody(w: CGFloat, h: CGFloat) -> some View {
        let ring = min(w - 32, h * 0.44)
        return VStack(spacing: 10) {
            Spacer(minLength: 0)
            speedRing(diameter: ring)
            Spacer(minLength: 0)
            HStack(spacing: 10) {
                if swapLR {
                    reverseButton
                    parkButton(width: nil, height: 108)
                    driveButton
                } else {
                    driveButton
                    parkButton(width: nil, height: 108)
                    reverseButton
                }
            }
            .frame(height: 108)
        }
        .padding(.horizontal, 14)
        .padding(.top, 36)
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

    // MARK: - 数值

    private var active: Bool { client.int("op_mode") == 1 }

    private var speedValue: Double? {
        if let n = client.dict("perf")["speed"] as? NSNumber { return n.doubleValue }
        if let n = client.status["speed"] as? NSNumber { return n.doubleValue }
        return nil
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
                .minimumScaleFactor(0.75)
            if let last = lastResult {
                Text(last)
                    .font(.system(size: 11))
                    .foregroundColor(theme.text3Color)
                    .lineLimit(1)
                    .minimumScaleFactor(0.7)
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 10).padding(.vertical, 5)
        .background(theme.card2Color.opacity(0.55), in: Capsule())
    }

    private var hint: String {
        if !gearEnabled { return "换挡已在设置里关闭" }
        if !active { return "未激活：点顶部「激活」后才会发挡位" }
        guard let s = speedValue else {
            return "没收到车速帧 0x257 → 换挡会被拒绝"
        }
        if s > 1.5 { return String(format: "车速 %.0f km/h，未停稳 → 换挡会被拒绝", s) }
        return "已停稳：点 D / R 换挡，长按 P 驻车"
    }

    private var hintColor: Color {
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

// MARK: - 速度环

struct DashSpeedRing: View {
    let theme: DashTheme
    let speed: Double?
    let text: String
    let tint: Color
    let diameter: CGFloat

    private var fraction: CGFloat {
        CGFloat(min(max(speed ?? 0, 0), 180) / 180)
    }

    private var lineWidth: CGFloat { max(8, diameter * 0.038) }

    var body: some View {
        ZStack {
            Circle()
                .stroke(theme.borderColor, lineWidth: lineWidth)
            Circle()
                .trim(from: 0, to: fraction)
                .stroke(
                    LinearGradient(colors: [theme.accentColor, theme.blueColor],
                                   startPoint: .bottom, endPoint: .top),
                    style: StrokeStyle(lineWidth: lineWidth, lineCap: .round))
                .rotationEffect(.degrees(-90))
                .animation(.easeOut(duration: 0.3), value: fraction)
            VStack(spacing: 0) {
                Text(text)
                    .font(.system(size: diameter * 0.34, weight: .black, design: .rounded))
                    .monospacedDigit()
                    .foregroundColor(tint)
                    .minimumScaleFactor(0.5)
                    .lineLimit(1)
                Text("km/h")
                    .font(.system(size: max(11, diameter * 0.072), weight: .semibold))
                    .foregroundColor(theme.text3Color)
                    .tracking(1)
            }
        }
        .frame(width: diameter, height: diameter)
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
                    .font(.system(size: 20, weight: .bold))
                    .foregroundColor(tint)
                Text(letter)
                    .font(.system(size: 54, weight: .black, design: .rounded))
                    .foregroundColor(tint)
                    .minimumScaleFactor(0.6)
                    .lineLimit(1)
                Text(caption)
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundColor(theme.text3Color)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(theme.card2Color, in: RoundedRectangle(cornerRadius: 20))
            .overlay(
                RoundedRectangle(cornerRadius: 20)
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
        VStack(spacing: 3) {
            Image(systemName: "parkingsign")
                .font(.system(size: 18, weight: .bold))
                .foregroundColor(theme.red)
            Text("P")
                .font(.system(size: 40, weight: .black, design: .rounded))
                .foregroundColor(theme.red)
            Text("长按驻车")
                .font(.system(size: 10, weight: .semibold))
                .foregroundColor(theme.text3Color)
        }
        .frame(maxWidth: .infinity)
        .frame(width: width, height: height)
        .background(theme.red.opacity(pressing ? 0.32 : 0.13), in: RoundedRectangle(cornerRadius: 18))
        .overlay(
            RoundedRectangle(cornerRadius: 18)
                .stroke(theme.red.opacity(enabled ? 0.5 : 0.12), lineWidth: 1.5)
        )
        .opacity(enabled ? 1 : 0.42)
        .contentShape(RoundedRectangle(cornerRadius: 18))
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
