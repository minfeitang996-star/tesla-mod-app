import SwiftUI
import UIKit

/// 仪表主界面：时速大环 + 明确的 D / R 挡位按钮 + 长按 P。
/// 横屏时 D 在环左、R 在环右（设置里可以互换），正好落在中控两侧。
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
            let landscape = geo.size.width > geo.size.height
            ZStack {
                theme.bgColor.ignoresSafeArea()
                VStack(spacing: landscape ? 8 : 12) {
                    topBar
                    if landscape {
                        HStack(spacing: 12) {
                            if swapLR { reverseButton(width: 132) } else { driveButton(width: 132) }
                            speedRing(diameter: min(geo.size.height * 0.58, geo.size.width * 0.44))
                                .frame(maxWidth: .infinity)
                            if swapLR { driveButton(width: 132) } else { reverseButton(width: 132) }
                        }
                        .frame(maxHeight: .infinity)
                    } else {
                        speedRing(diameter: min(geo.size.width - 40, 320))
                        HStack(spacing: 12) {
                            if swapLR { reverseButton(width: nil) } else { driveButton(width: nil) }
                            if swapLR { driveButton(width: nil) } else { reverseButton(width: nil) }
                        }
                        .frame(height: 122)
                    }
                    footer
                }
                .padding(.horizontal, 16)
                .padding(.vertical, landscape ? 6 : 10)
            }
        }
        .preferredColorScheme(.dark)
        .sheet(isPresented: $showSettings) {
            DashSettingsView(client: client)
        }
        .onAppear {
            if !client.reachable { wifi.joinBoardWifi() }
        }
    }

    // MARK: - 顶部

    private var topBar: some View {
        HStack(spacing: 8) {
            VStack(alignment: .leading, spacing: 1) {
                Text("车控仪表")
                    .font(.system(size: 17, weight: .bold, design: .rounded))
                    .foregroundStyle(LinearGradient(colors: [theme.accentColor, theme.blueColor],
                                                    startPoint: .leading, endPoint: .trailing))
                Text(client.host)
                    .font(.system(size: 9))
                    .foregroundColor(theme.text3Color)
            }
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
                        .padding(.horizontal, 10).padding(.vertical, 5)
                        .background(theme.accentColor, in: Capsule())
                        .foregroundColor(theme.bgColor)
                }
            }
            Button {
                showSettings = true
            } label: {
                Image(systemName: "slider.horizontal.3")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundColor(theme.text2Color)
                    .frame(width: 30, height: 26)
                    .background(theme.card2Color, in: RoundedRectangle(cornerRadius: 8))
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

    private var gearNow: Int { client.int("gear") }

    // MARK: - 组件

    private func speedRing(diameter: CGFloat) -> some View {
        DashSpeedRing(theme: theme,
                      speed: speedValue,
                      text: speedText,
                      tint: speedTint,
                      diameter: diameter)
    }

    private func driveButton(width: CGFloat?) -> some View {
        DashGearButton(theme: theme,
                       letter: "D",
                       caption: "前进挡",
                       icon: "arrow.up",
                       tint: theme.accentColor,
                       enabled: gearEnabled && active) {
            sendGear(1)
        }
        .frame(width: width)
    }

    private func reverseButton(width: CGFloat?) -> some View {
        DashGearButton(theme: theme,
                       letter: "R",
                       caption: "倒车挡",
                       icon: "arrow.down",
                       tint: theme.blueColor,
                       enabled: gearEnabled && active) {
            sendGear(2)
        }
        .frame(width: width)
    }

    private var footer: some View {
        HStack(alignment: .center, spacing: 10) {
            DashHoldPButton(theme: theme, enabled: gearEnabled && active) {
                sendGear(3)
            }
            VStack(alignment: .leading, spacing: 2) {
                Text(hint)
                    .font(.system(size: 11, weight: .medium))
                    .foregroundColor(hintColor)
                    .lineLimit(2)
                    .fixedSize(horizontal: false, vertical: true)
                if let last = lastResult {
                    Text(last)
                        .font(.system(size: 10))
                        .foregroundColor(theme.text3Color)
                        .lineLimit(1)
                }
            }
            Spacer(minLength: 0)
        }
    }

    private var hint: String {
        if !gearEnabled { return "换挡已在设置里关闭" }
        if !active { return "未激活：点右上角「激活」后才会发挡位" }
        guard let s = speedValue else {
            return "没收到车速帧 0x257 → 静止判定不可用，换挡会被拒绝"
        }
        if s > 1.5 { return String(format: "车速 %.0f km/h，未停稳 → 换挡会被拒绝", s) }
        return "已停稳：点 D / R 换挡，长按 P 回空挡位"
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
        case 5: name = "拒绝：P 档缺按压帧"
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

    var body: some View {
        ZStack {
            Circle()
                .stroke(theme.borderColor, lineWidth: 10)
            Circle()
                .trim(from: 0, to: fraction)
                .stroke(
                    LinearGradient(colors: [theme.accentColor, theme.blueColor],
                                   startPoint: .bottom, endPoint: .top),
                    style: StrokeStyle(lineWidth: 10, lineCap: .round))
                .rotationEffect(.degrees(-90))
                .animation(.easeOut(duration: 0.3), value: fraction)
            VStack(spacing: 0) {
                Text(text)
                    .font(.system(size: diameter * 0.33, weight: .black, design: .rounded))
                    .monospacedDigit()
                    .foregroundColor(tint)
                    .minimumScaleFactor(0.5)
                    .lineLimit(1)
                Text("km/h")
                    .font(.system(size: 12, weight: .semibold))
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
                    .font(.system(size: 18, weight: .bold))
                    .foregroundColor(tint)
                Text(letter)
                    .font(.system(size: 40, weight: .black, design: .rounded))
                    .foregroundColor(tint)
                Text(caption)
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundColor(theme.text3Color)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(theme.card2Color, in: RoundedRectangle(cornerRadius: 18))
            .overlay(
                RoundedRectangle(cornerRadius: 18)
                    .stroke(tint.opacity(enabled ? 0.45 : 0.12), lineWidth: 1.5)
            )
        }
        .buttonStyle(DashPressStyle(tint: tint))
        .disabled(!enabled)
        .opacity(enabled ? 1 : 0.45)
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

// MARK: - 长按 P

struct DashHoldPButton: View {
    let theme: DashTheme
    let enabled: Bool
    let action: () -> Void

    @GestureState private var pressing = false

    var body: some View {
        Text("长按 P")
            .font(.system(size: 13, weight: .bold))
            .foregroundColor(theme.red)
            .padding(.horizontal, 16)
            .padding(.vertical, 9)
            .background(theme.red.opacity(pressing ? 0.30 : 0.12), in: Capsule())
            .overlay(Capsule().stroke(theme.red.opacity(0.35), lineWidth: 1))
            .opacity(enabled ? 1 : 0.4)
            .gesture(
                LongPressGesture(minimumDuration: 0.9)
                    .updating($pressing) { value, state, _ in state = value }
                    .onEnded { _ in
                        if enabled { action() }
                    }
            )
    }
}
