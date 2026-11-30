import SwiftUI
import UIKit

/// 纯仪表页：时速 + 挡位 + 换挡滚轮。不含 EAP 参数、黑匣子、取线检测。
struct DashView: View {
    @ObservedObject var client: BoardClient
    @ObservedObject var wifi = WifiConnector.shared

    /// 换挡总开关：关掉后滚轮置灰，不发任何挡位指令。
    @AppStorage("dash_gear_enabled") private var gearEnabled: Bool = true

    /// 哪个滚轮负责换挡：左 / 右（默认右，对应实车右挡杆所在的 0x229）。
    @AppStorage("dash_wheel_side") private var wheelSideRaw: String = "右滚轮"

    var body: some View {
        ScrollView(showsIndicators: false) {
            VStack(spacing: 12) {
                topBar
                speedCard
                gearRow
                wheelCard
            }
            .padding(.horizontal, 16)
            .padding(.top, 8)
            .padding(.bottom, 16)
        }
        .background(AppTheme.bg.ignoresSafeArea())
        .onAppear {
            if !client.reachable { wifi.joinBoardWifi() }
        }
    }

    // MARK: - 顶部：连接状态

    private var topBar: some View {
        HStack(alignment: .center, spacing: 10) {
            VStack(alignment: .leading, spacing: 2) {
                Text("车控仪表")
                    .font(.system(size: 20, weight: .bold, design: .rounded))
                    .foregroundStyle(LinearGradient(colors: [AppTheme.accent, AppTheme.blue],
                                                    startPoint: .leading, endPoint: .trailing))
                Text(client.host)
                    .font(.system(size: 10))
                    .foregroundColor(AppTheme.text3)
            }
            Spacer()
            if client.reachable {
                Pill(text: "设备已连接", tone: .on)
            } else {
                Pill(text: "未连接", tone: .warn)
                Button {
                    wifi.joinBoardWifi()
                } label: {
                    Text("重连")
                        .font(.system(size: 11, weight: .semibold))
                        .padding(.horizontal, 10).padding(.vertical, 5)
                        .background(AppTheme.blue.opacity(0.14), in: Capsule())
                        .foregroundColor(AppTheme.blue)
                }
            }
        }
    }

    // MARK: - 数值

    private var active: Bool { client.int("op_mode") == 1 }

    private var speedValue: Double? {
        if let n = client.dict("perf")["speed"] as? NSNumber { return n.doubleValue }
        if let n = client.status["speed"] as? NSNumber { return n.doubleValue }
        return nil
    }

    private var speedForRing: Double {
        min(max(speedValue ?? 0, 0), 180)
    }

    private var speedText: String {
        guard let s = speedValue else { return "--" }
        return String(format: "%.0f", s)
    }

    private var speedTint: Color {
        guard let s = speedValue else { return AppTheme.text3 }
        if s > 120 { return AppTheme.red }
        if s > 80 { return AppTheme.yellow }
        return AppTheme.text
    }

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

    private var gearColor: Color {
        switch gearNow {
        case 1: return AppTheme.red
        case 2: return AppTheme.blue
        case 4: return AppTheme.accent
        default: return AppTheme.text
        }
    }

    // MARK: - 速度环

    private var speedCard: some View {
        GeometryReader { geo in
            let side = min(geo.size.width, 300)
            ZStack {
                Circle()
                    .stroke(AppTheme.border, lineWidth: 12)
                Circle()
                    .trim(from: 0, to: speedForRing / 180)
                    .stroke(
                        LinearGradient(colors: [AppTheme.accent, AppTheme.blue],
                                       startPoint: .bottom, endPoint: .top),
                        style: StrokeStyle(lineWidth: 12, lineCap: .round))
                    .rotationEffect(.degrees(-90))
                    .animation(.easeOut(duration: 0.35), value: speedForRing)

                VStack(spacing: 2) {
                    Text(speedText)
                        .font(.system(size: side * 0.34, weight: .black, design: .rounded))
                        .monospacedDigit()
                        .foregroundColor(speedTint)
                        .minimumScaleFactor(0.6)
                        .lineLimit(1)
                    Text("km/h")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundColor(AppTheme.text3)
                        .tracking(1)
                }
            }
            .frame(width: side, height: side)
            .frame(maxWidth: .infinity, alignment: .center)
        }
        .frame(height: 300)
    }

    // MARK: - 挡位 + 激活

    private var gearRow: some View {
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text(gearLetter)
                    .font(.system(size: 46, weight: .black, design: .rounded))
                    .foregroundColor(gearColor)
                    .frame(minWidth: 52, alignment: .leading)
                Text("当前挡位")
                    .font(.system(size: 10))
                    .foregroundColor(AppTheme.text3)
            }

            Spacer(minLength: 4)

            VStack(alignment: .trailing, spacing: 8) {
                Pill(text: active ? "已激活 · 可换挡" : "未激活 · 不发挡位",
                     tone: active ? .on : .warn)
                Button {
                    client.send("mode", nil)
                    UIImpactFeedbackGenerator(style: .light).impactOccurred()
                } label: {
                    Text(active ? "停用" : "激活板子")
                        .font(.system(size: 13, weight: .bold))
                        .padding(.horizontal, 18).padding(.vertical, 9)
                        .background(active ? AppTheme.red.opacity(0.16) : AppTheme.accent.opacity(0.16),
                                    in: Capsule())
                        .foregroundColor(active ? AppTheme.red : AppTheme.accent)
                }
            }
        }
        .padding(14)
        .background(AppTheme.card, in: RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).stroke(AppTheme.border, lineWidth: 1))
    }

    // MARK: - 滚轮

    private enum WheelSide: String, CaseIterable {
        case left = "左滚轮"
        case right = "右滚轮"
    }

    private var wheelSide: WheelSide { WheelSide(rawValue: wheelSideRaw) ?? .right }

    private var sideBinding: Binding<WheelSide> {
        Binding(get: { wheelSide }, set: { wheelSideRaw = $0.rawValue })
    }

    private var wheelUsable: Bool { active && gearEnabled }

    private var wheelHint: String {
        if !gearEnabled { return "换挡已关闭：打开开关后板子才会收到挡位指令" }
        if !active { return "未激活：先点「激活板子」" }
        guard let s = speedValue else {
            return "没收到车速帧 0x257 → 静止判定不可用，换挡会被拒绝"
        }
        if s > 1.5 { return String(format: "车速 %.0f km/h，未停稳 → 换挡会被拒绝", s) }
        return "已停稳，可以滚挡：上滚 D · 下滚 R · 长按 0.9 秒 P"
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

    private var wheelCard: some View {
        AppCard(icon: "G", tint: AppTheme.accent, title: "挡位滚轮") {
            HStack(spacing: 10) {
                Text(gearEnabled ? "换挡已开启" : "换挡已关闭")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundColor(gearEnabled ? AppTheme.accent : AppTheme.text3)
                Spacer(minLength: 4)
                Toggle("换挡开关", isOn: $gearEnabled)
                    .labelsHidden()
                    .tint(AppTheme.accent)
            }

            Picker("换挡滚轮", selection: sideBinding) {
                ForEach(WheelSide.allCases, id: \.self) { side in
                    Text(side.rawValue).tag(side)
                }
            }
            .pickerStyle(.segmented)

            HStack(spacing: 10) {
                gearWheel(enabled: wheelUsable && wheelSide == .left)
                gearWheel(enabled: wheelUsable && wheelSide == .right)
            }

            Text(wheelHint)
                .font(.system(size: 11))
                .foregroundColor(wheelUsable && (speedValue ?? -1) <= 1.5 ? AppTheme.accent : AppTheme.yellow)
                .fixedSize(horizontal: false, vertical: true)

            if let last = lastResult {
                Text(last)
                    .font(.system(size: 11))
                    .foregroundColor(AppTheme.text3)
            }
        }
    }

    private func gearWheel(enabled: Bool) -> some View {
        VStack(spacing: 6) {
            Text(enabled ? "换挡中" : "未绑定")
                .font(.system(size: 9, weight: .semibold))
                .foregroundColor(enabled ? AppTheme.accent : AppTheme.text3)
            GearWheelControl(enabled: enabled, height: 132) { action in
                sendGear(action)
            }
        }
        .opacity(enabled ? 1 : 0.5)
    }

    private func sendGear(_ action: GearAction) {
        guard wheelUsable else { return }
        let value: Int
        switch action {
        case .drive: value = 1      // D
        case .reverse: value = 2    // R
        case .park: value = 3       // P（固件按 0x229 能力裁定）
        }
        client.send("gear", value)
        UIImpactFeedbackGenerator(style: .medium).impactOccurred()
    }
}

// MARK: - 滚轮控件

private enum GearAction {
    case drive
    case reverse
    case park
}

/// 一条竖直滚轮：向上滑 = D，向下滑 = R，按住 0.9 s 不动 = P。
/// 只用单个 DragGesture（minimumDistance 0），避免长按与拖拽互相抢事件。
private struct GearWheelControl: View {
    let enabled: Bool
    var height: CGFloat = 132
    let onAction: (GearAction) -> Void

    @State private var tracking = false
    @State private var didTrigger = false
    @State private var dragY: CGFloat = 0
    @State private var token = 0

    private let pull: CGFloat = 40
    private let holdNanos: UInt64 = 900_000_000

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 18, style: .continuous)
                .fill(AppTheme.card2)
            RoundedRectangle(cornerRadius: 18, style: .continuous)
                .stroke(AppTheme.border, lineWidth: 1)
            VStack(spacing: 6) {
                Image(systemName: "chevron.up")
                    .font(.system(size: 15, weight: .bold))
                    .foregroundColor(arrowColor(up: true))
                Capsule().fill(AppTheme.border).frame(width: 2, height: 8)
                knob
                Capsule().fill(AppTheme.border).frame(width: 2, height: 8)
                Image(systemName: "chevron.down")
                    .font(.system(size: 15, weight: .bold))
                    .foregroundColor(arrowColor(up: false))
            }
            .padding(.vertical, 10)
        }
        .frame(maxWidth: .infinity)
        .frame(height: height)
        .contentShape(Rectangle())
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
                .frame(width: 56, height: 56)
            Circle()
                .stroke(AppTheme.accent.opacity(0.45), lineWidth: 1)
                .frame(width: 56, height: 56)
            Image(systemName: "arrow.up.arrow.down")
                .font(.system(size: 16, weight: .semibold))
                .foregroundColor(AppTheme.accent)
        }
        .offset(y: max(-12, min(12, dragY * 0.3)))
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
