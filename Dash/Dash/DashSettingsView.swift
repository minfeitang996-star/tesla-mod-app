import SwiftUI
import UniformTypeIdentifiers
import UIKit

/// 设置页：主题切换、D/R 左右互换、换挡开关 + 用哪只滚轮换挡、板子地址、热点记忆、App 内上传固件。
/// v2.8：换挡卡里直接选「左滚轮 / 右滚轮」，改完立刻写进板子（swc / swc_left / swc_right），
/// 板子断电重连也记得；下面一行回读板子实际认的是哪只，一眼能核对进去没有。
/// v2.50：三 Tab 分层 —— features 功能组 / system 系统组 / all 旧一页全量
enum DashSection {
    case features, system, all
}

struct DashSettingsView: View {
    @ObservedObject var client: BoardClient
    @ObservedObject var wifi = WifiConnector.shared
    /// v2.25：嵌到主界面里当第一页用（不要 NavigationStack、不要「完成」按钮）
    var embedded: Bool = false
    /// v2.50：按 Tab 只渲染对应分组；.all 保留旧一页全量顺序
    var section: DashSection = .all

    @AppStorage("dash_theme") private var themeID: String = "neon"
    @AppStorage("dash_swap_lr") private var swapLR: Bool = false
    @AppStorage("dash_gear_enabled") private var gearEnabled: Bool = true
    /// "left" 左滚轮换挡 / "right" 右滚轮换挡（默认右，和固件出厂默认一致）
    @AppStorage("dash_swc_side") private var swcSide: String = "right"

    /// v2.14：AP 免打扰（固件 v13.6）——总开关 / 方式 / 间隔，改完立刻写进板子 NVS
    @AppStorage("dash_nag_on") private var nagOn: Bool = true
    @AppStorage("dash_nag_mode") private var nagMode: Int = 0     // 0 无感 / 1 左滚轮 / 2 右滚轮
    @AppStorage("dash_nag_int") private var nagInt: Int = 3       // 1 / 2 / 3 秒

    /// v2.26：多功能（对标 488 盒子的功能表）——先存本地，固件 v13.34 起生效
    @AppStorage("mx_turnfirst") private var mxTurnFirst = false        // 转向优先
    @AppStorage("mx_hazarddoor") private var mxHazardDoor = false      // 开门双闪
    @AppStorage("mx_hazard_sec") private var mxHazardSec = 8           // 开门双闪闪几秒
    @AppStorage("mx_reverse_hz") private var mxReverseHz = false        // [v2.29] 倒车闪双闪
    @AppStorage("mx_reverse_sec") private var mxReverseSec = 0          // 0=一直闪到退出 R
    @AppStorage("mx_brakeflash") private var mxBrakeFlash = false      // 急刹爆闪
    @AppStorage("mx_brake_sec") private var mxBrakeSec = 6             // 急刹闪几秒 5/6/7/10
    @AppStorage("mx_highbeamon") private var mxHighBeamOn = false      // AP 下远光常亮
    @AppStorage("mx_fogcorner") private var mxFogCorner = false        // 低速转向雾灯补光
    @AppStorage("mx_fogfront_blink") private var mxFogFrontBlink = false   // 前雾灯间隔闪
    @AppStorage("mx_fogfront_gap") private var mxFogFrontGap = 2           // 前雾灯隔几秒
    @AppStorage("mx_fogrear_blink") private var mxFogRearBlink = false     // 后雾灯间隔闪
    @AppStorage("mx_fogrear_gap") private var mxFogRearGap = 2             // 后雾灯隔几秒
    @AppStorage("mx_frunk_hold") private var mxFrunkHold = true        // 主驾门把手长拉开前备箱
    @AppStorage("mx_frunk_sec") private var mxFrunkSec = 6             // 长拉几秒，6 秒和车自己的判定一致
    @AppStorage("mx_trunk_hold") private var mxTrunkHold = true        // 左后门把手长拉开后备箱
    @AppStorage("mx_trunk_sec") private var mxTrunkSec = 6             // 长拉几秒，6 秒和车自己的判定一致
    


    @State private var flashRate = 1   // [v2.40] 远光点射节奏档 0舒缓 1标准 2快速 3极速
    @State private var ffRate = 1   // [v2.42] 前雾灯间隔闪节奏档 0舒缓 1标准 2快速 3极速
    @State private var rfRate = 1   // [v2.42] 后雾灯间隔闪节奏档（独立）
    // [v2.46] 座椅按摩 v2（固件 v14.03，0x4F3 通道）自动波浪循环；时长由板子 NVS 记忆
    @State private var m4On = false
    @State private var m4Time = 20
    @State private var m4Rate = 1   // [v2.47] 按摩节奏档 0舒缓 1标准 2快速 3极速

    @Environment(\.dismiss) private var dismiss

    @State private var hostField = ""
    @State private var ssidField = ""
    @State private var passField = ""
    @State private var showPicker = false
    @State private var confirmStop = false
    @State private var showDiag = false
    @State private var hostMsg: String?
    /// v2.13：降级 / 同版本重刷前先确认一次
    @State private var pendingOTA: URL?
    @State private var confirmOTA = false

    private var theme: DashTheme { DashThemes.theme(themeID) }
    private var active: Bool { client.int("op_mode") == 1 }

    private var appVersion: String {
        (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String) ?? "2.8"
    }

    // v2.12：固件版本对照 —— 板子报的是哪个版本、这次选的是哪个、刷完回读对不对得上
    private var otaTargetVersion: String? {
        let n = client.otaFileName
        guard !n.isEmpty else { return nil }
        let re = try? NSRegularExpression(pattern: "v(\\d+\\.\\d+(?:\\.\\d+)?)",
                                         options: [.caseInsensitive])
        guard let m = re?.firstMatch(in: n, options: [], range: NSRange(n.startIndex..., in: n)),
              let r = Range(m.range(at: 1), in: n) else { return nil }
        return "v" + String(n[r])
    }

    private var otaTargetText: String {
        guard !client.otaFileName.isEmpty else { return "还没选文件" }
        let kb = client.otaFileSize / 1024
        if let v = otaTargetVersion { return "\(v) · \(kb) KB" }
        return "\(kb) KB（文件名里没有版本号）"
    }

    /// 刷完回读：板子报上来的版本和这次文件对得上才算成，不给假成功
    private var otaCheck: (text: String, ok: Bool)? {
        guard !client.otaFileName.isEmpty, !client.otaBusy,
              let target = otaTargetVersion,
              let board = client.string("fw_version") else { return nil }
        func norm(_ s: String) -> String {
            s.lowercased().replacingOccurrences(of: " ", with: "")
        }
        if norm(board).contains(norm(target)) { return ("回读 \(target)，对上了", true) }
        return ("回读 \(board)，不是 \(target)：没对上", false)
    }

    var body: some View {
        Group {
            if embedded {
                ScrollView(showsIndicators: false) {
                    cardStack
                }
                .background(theme.bgColor.ignoresSafeArea())
            } else {
                NavigationStack {
                    ScrollView(showsIndicators: false) {
                        cardStack
                    }
                    .background(theme.bgColor.ignoresSafeArea())
                    .navigationTitle("设置")
                    .navigationBarTitleDisplayMode(.inline)
                    .toolbarBackground(theme.bgColor, for: .navigationBar)
                    .toolbarBackground(.visible, for: .navigationBar)
                    .toolbar {
                        ToolbarItem(placement: .confirmationAction) {
                            Button("完成") { dismiss() }
                                .foregroundColor(theme.accentColor)
                        }
                    }
                }
            }
        }
        .preferredColorScheme(.dark)
        .sheet(isPresented: $showDiag) {
            DashDataPanel(theme: theme, client: client) { showDiag = false }
        }
                .sheet(isPresented: $showPicker) {
            FirmwarePicker { url in
                // v2.13：选的包不比板子现在的版本新（降级或者同版重刷）就先问一声
                let t = DashSettingsView.versionIn(url.lastPathComponent)
                let b = client.boardFwVersion
                if client.reachable, let t = t, let b = b,
                   DashSettingsView.versionCmp(t, b) <= 0 {
                    pendingOTA = url
                    // 等文件选择器收干净再弹，不然两个弹层会抢
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.45) { confirmOTA = true }
                } else {
                    client.uploadFirmware(url)
                }
            }
        }
        .alert("停用板子？", isPresented: $confirmStop) {
            Button("取消", role: .cancel) { }
            Button("停用", role: .destructive) {
                client.send("mode", nil)
            }
        } message: {
            Text("停用后板子回到监听模式，不再发送任何 EAP / 挡位帧。要恢复再点一次「激活」。")
        }
        .onAppear {
            migrateFrunkHold231()
            migrateTrunkHold240()
            hostField = client.host
            ssidField = wifi.ssid
            passField = wifi.pass
            syncGearWheel()
            adoptNagFromBoard()
            adoptMmFromBoard()
            adoptStalkFromBoard()
            pushMultiCfg()
        }
        .onChange(of: client.reachable) { up in
            // 刚连上（或换了板子地址）就把设置补发一遍，避免板子还是上一次的绑定
            if up {
                syncGearWheel()
                adoptNagFromBoard()   // 免打扰反过来：先读板子，网页上改过的以板子为准
                adoptMmFromBoard()
                adoptStalkFromBoard()
                pushMultiCfg()
            }
        }
        .onChange(of: gearEnabled) { _ in syncGearWheel() }
        .onChange(of: swcSide) { _ in syncGearWheel() }
        .onChange(of: nagOn) { _ in syncNag() }
        .onChange(of: nagMode) { _ in syncNag() }
        .onChange(of: nagInt) { _ in syncNag() }
        .onChange(of: m4On) { _ in client.send("mm4", m4On) }
        .onChange(of: m4Time) { _ in client.send("mm4_time", m4Time) }
        .onChange(of: m4Rate) { _ in client.send("mm4_rate", m4Rate) }
        .onChange(of: ffRate) { _ in client.send("fog_rate_f", ffRate) }
        .onChange(of: rfRate) { _ in client.send("fog_rate_r", rfRate) }
        .onChange(of: flashRate) { _ in client.send("flash_rate", flashRate) }
        .onChange(of: mxCfg) { _ in pushMultiCfg() }
    }

    /// v2.25：全部设置卡（两张布局共用这一份，避免两处各写一遍漂移）
    /// v2.50：按 Tab 分组过滤；.all 仍是旧一页全量顺序，卡片内部与下发逻辑一律不动
    private var cardStack: some View {
        VStack(spacing: 14) {
            switch section {
            case .features:
                gearCard
                nagCard
                mmCard
                multiCard
            case .system:
                themeCard
                boardCard
                otaCard
                diagCard
                DashProtoBmsCard(theme: theme, client: client)
                DashProtoTpmsCard(theme: theme, client: client)
                DashProtoCanCard(theme: theme, client: client)
                aboutCard
            case .all:
                themeCard
                gearCard
                nagCard
                mmCard
                multiCard
                boardCard
                diagCard
                otaCard
                DashProtoBmsCard(theme: theme, client: client)
                DashProtoTpmsCard(theme: theme, client: client)
                DashProtoCanCard(theme: theme, client: client)
                aboutCard
            }
        }
        .padding(16)
    }

    // MARK: - 通用卡片

    private func card<Content: View>(_ title: String,
                                     @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(title)
                .font(.system(size: 11, weight: .semibold))
                .foregroundColor(theme.text3Color)
                .tracking(0.08)
            content()
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(theme.cardColor, in: RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).stroke(theme.borderColor, lineWidth: 1))
    }

    private func field(_ placeholder: String, text: Binding<String>) -> some View {
        TextField(placeholder, text: text)
            .textInputAutocapitalization(.never)
            .autocorrectionDisabled()
            .font(.system(size: 14, design: .monospaced))
            .foregroundColor(theme.textColor)
            .padding(.horizontal, 10)
            .padding(.vertical, 9)
            .background(theme.card2Color, in: RoundedRectangle(cornerRadius: 10))
    }

    // MARK: - 主题

    private var themeCard: some View {
        card("主题配色") {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 10) {
                    ForEach(DashThemes.all) { t in
                        Button {
                            themeID = t.id
                        } label: {
                            VStack(spacing: 7) {
                                HStack(spacing: 4) {
                                    Circle().fill(t.accentColor).frame(width: 20, height: 20)
                                    Circle().fill(t.blueColor).frame(width: 13, height: 13)
                                }
                                Text(t.name)
                                    .font(.system(size: 11, weight: .semibold))
                                    .foregroundColor(themeID == t.id ? t.textColor : theme.text3Color)
                            }
                            .padding(.vertical, 11)
                            .padding(.horizontal, 13)
                            .background(t.bgColor, in: RoundedRectangle(cornerRadius: 12))
                            .overlay(
                                RoundedRectangle(cornerRadius: 12)
                                    .stroke(themeID == t.id ? t.accentColor : theme.borderColor,
                                            lineWidth: themeID == t.id ? 2 : 1)
                            )
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(.horizontal, 1)
            }
        }
    }

    // MARK: - 换挡

    private var gearCard: some View {
        card("换挡") {
            Toggle(isOn: $gearEnabled) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("允许换挡")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundColor(theme.textColor)
                    Text("关掉后 D / R / P 全部置灰，板子也不再认滚轮换挡")
                        .font(.system(size: 11))
                        .foregroundColor(theme.text3Color)
                }
            }
            .tint(theme.accentColor)

            Divider().background(theme.borderColor)

            Toggle(isOn: $swapLR) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("D / R 左右互换")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundColor(theme.textColor)
                    Text("默认左 D、右 R；觉得反了就打开这个")
                        .font(.system(size: 11))
                        .foregroundColor(theme.text3Color)
                }
            }
            .tint(theme.accentColor)

            Divider().background(theme.borderColor)

            VStack(alignment: .leading, spacing: 9) {
                HStack(alignment: .firstTextBaseline) {
                    Text("换挡滚轮")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundColor(theme.textColor)
                    Spacer(minLength: 6)
                    Text("用哪只滚轮换挡")
                        .font(.system(size: 11))
                        .foregroundColor(theme.text3Color)
                }

                HStack(spacing: 8) {
                    wheelSideButton(title: "左滚轮", side: "left")
                    wheelSideButton(title: "右滚轮", side: "right")
                }

                Text("选中的那只滚轮上下滚才换挡，另一只不换挡。这个选择会写进板子，断电、换手机、重连都还记得。")
                    .font(.system(size: 11))
                    .foregroundColor(theme.text3Color)
                    .fixedSize(horizontal: false, vertical: true)

                HStack(spacing: 6) {
                    Circle()
                        .fill(boardSwcDotColor)
                        .frame(width: 6, height: 6)
                    Text(boardSwcText)
                        .font(.system(size: 11))
                        .foregroundColor(theme.text2Color)
                        .fixedSize(horizontal: false, vertical: true)
                }

                HStack(spacing: 6) {
                    Circle()
                        .fill(gearBurstDotColor)
                        .frame(width: 6, height: 6)
                    Text(gearBurstText)
                        .font(.system(size: 11))
                        .foregroundColor(theme.text2Color)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }

            Divider().background(theme.borderColor)

            HStack(spacing: 8) {
                Circle()
                    .fill(active ? theme.accentColor : theme.text3Color)
                    .frame(width: 6, height: 6)
                Text(active ? "板子已激活（重启/熄火后仍保持）" : "板子当前是监听模式")
                    .font(.system(size: 12))
                    .foregroundColor(theme.text2Color)
                Spacer(minLength: 4)
                if active {
                    Button("停用") { confirmStop = true }
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundColor(theme.red)
                        .padding(.horizontal, 12).padding(.vertical, 7)
                        .background(theme.red.opacity(0.12), in: Capsule())
                } else {
                    Button("激活") { client.send("mode", nil) }
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundColor(theme.bgColor)
                        .padding(.horizontal, 14).padding(.vertical, 7)
                        .background(theme.accentColor, in: Capsule())
                }
            }
        }
    }

    private func wheelSideButton(title: String, side: String) -> some View {
        let on = swcSide == side
        return Button {
            guard swcSide != side else { return }
            swcSide = side   // 赋值后由 onChange(of: swcSide) 统一下发，避免重复发
        } label: {
            HStack(spacing: 6) {
                Image(systemName: side == "left" ? "arrow.left" : "arrow.right")
                    .font(.system(size: 11, weight: .semibold))
                Text(title)
                    .font(.system(size: 13, weight: .semibold))
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 10)
            .background((on ? theme.accentColor : theme.card2Color).opacity(on ? 0.18 : 1),
                        in: RoundedRectangle(cornerRadius: 11))
            .foregroundColor(on ? theme.accentColor : theme.text2Color)
            .overlay(RoundedRectangle(cornerRadius: 11)
                        .stroke(on ? theme.accentColor : theme.borderColor,
                                lineWidth: on ? 2 : 1))
        }
        .buttonStyle(.plain)
    }

    /// 板子实际认的是哪只滚轮（固件 v13.0 起 /api/status 带 swc_on / swc_left / swc_right）
    private var boardSwcText: String {
        if !client.reachable { return "板子没连上 —— 连上后这里会自动重发并显示板子的实际设置" }
        if !client.bool("swc_on") { return "板子实际：滚轮换挡已关（只有 App 里点 D / R 才发）" }
        let l = client.int("swc_left") == 1
        let r = client.int("swc_right") == 1
        let which = l && r ? "左右都行" : (l ? "左滚轮" : (r ? "右滚轮" : "两只都没绑"))
        return "板子实际：总开关开 · \(which) 换挡"
    }

    private var boardSwcDotColor: Color {
        guard client.reachable else { return theme.text3Color }
        guard client.bool("swc_on") else { return theme.yellow }
        let l = client.int("swc_left") == 1
        let r = client.int("swc_right") == 1
        return (l || r) ? theme.accentColor : theme.yellow
    }

    /// v2.9：这一格到底发出去几帧（固件 v13.1 起 /api/status 带 gear_seq_tx）
    private var gearBurstText: String {
        guard client.reachable else { return "这一格发了 0 帧 —— 板子没连上" }
        let seq = client.int("gear_seq_tx")
        if seq < 0 {
            return "板子固件还没有这个字段（还是 v13.0 及更早），刷 v13.1 后这里会显示帧数"
        }
        let mode = client.int("gear_mode") == 1 ? "跟随车帧" : (client.int("gear_mode") == 2 ? "接管" : "待机")
        let fix = client.int("gear_fix")
        let fixText = fix < 0 ? "固件还没上报修正次数" : "本 boot 修正 \(fix) 次"
        return "上次这一格：发了 \(seq) 帧 · \(mode)；\(fixText)（v13.5 正常 4 帧：半挡 1 + 全挡 3）"
    }

    private var gearBurstDotColor: Color {
        guard client.reachable, client.int("gear_seq_tx") > 0 else { return theme.text3Color }
        return client.int("gear_seq_tx") >= 4 ? theme.accentColor : theme.yellow
    }

    /// 把「允许换挡 + 哪只滚轮换挡」写进板子（NVS 持久化）
    private func syncGearWheel() {
        client.pushGearSwc(gearEnabled: gearEnabled, side: swcSide)
    }

    // MARK: - AP 免打扰（v2.14，固件 v13.6）

    private var nagCard: some View {
        card("AP 免打扰") {
            Toggle(isOn: $nagOn) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("开 AP 后不再提醒握方向盘")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundColor(theme.textColor)
                    Text("只在 AP 激活时动作，AP 一退立刻停；关掉就是什么都不发")
                        .font(.system(size: 11))
                        .foregroundColor(theme.text3Color)
                }
            }
            .tint(theme.accentColor)

            Divider().background(theme.borderColor)

            VStack(alignment: .leading, spacing: 9) {
                HStack(alignment: .firstTextBaseline) {
                    Text("免打扰方式")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundColor(theme.textColor)
                    Spacer(minLength: 6)
                    Text("三选一")
                        .font(.system(size: 11))
                        .foregroundColor(theme.text3Color)
                }

                HStack(spacing: 8) {
                    nagModeButton("无感", mode: 0)
                    nagModeButton("左滚轮", mode: 1)
                    nagModeButton("右滚轮", mode: 2)
                }

                Text(nagModeHint)
                    .font(.system(size: 11))
                    .foregroundColor(theme.text3Color)
                    .fixedSize(horizontal: false, vertical: true)

                HStack(alignment: .firstTextBaseline) {
                    Text("间隔")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundColor(theme.textColor)
                    Spacer(minLength: 6)
                    Text("多久补一次")
                        .font(.system(size: 11))
                        .foregroundColor(theme.text3Color)
                }

                HStack(spacing: 8) {
                    nagIntButton(1)
                    nagIntButton(2)
                    nagIntButton(3)
                }

                HStack(spacing: 6) {
                    Circle()
                        .fill(nagDotColor)
                        .frame(width: 6, height: 6)
                    Text(nagBoardText)
                        .font(.system(size: 11))
                        .foregroundColor(theme.text2Color)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    private var nagModeHint: String {
        switch nagMode {
        case 0: return "无感：扭矩回显，音量、AP 速度、方向盘都不会动，最不容易察觉。"
        case 1: return "左滚轮：音量 +1 格，1 秒后 −1 格，净零；路上会看到音量条闪一下。"
        default: return "右滚轮：AP 速度 +1 码，1 秒后 −1 码，净零；巡航数字会跳一下再回来。"
        }
    }

    private func nagModeButton(_ title: String, mode: Int) -> some View {
        let on = nagMode == mode
        return Button {
            guard nagMode != mode else { return }
            nagMode = mode   // 由 onChange(of: nagMode) 统一下发
        } label: {
            Text(title)
                .font(.system(size: 13, weight: .semibold))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 10)
                .background((on ? theme.accentColor : theme.card2Color).opacity(on ? 0.18 : 1),
                            in: RoundedRectangle(cornerRadius: 11))
                .foregroundColor(on ? theme.accentColor : theme.text2Color)
                .overlay(RoundedRectangle(cornerRadius: 11)
                            .stroke(on ? theme.accentColor : theme.borderColor,
                                    lineWidth: on ? 2 : 1))
        }
        .buttonStyle(.plain)
    }

    private func nagIntButton(_ sec: Int) -> some View {
        let on = nagInt == sec
        return Button {
            guard nagInt != sec else { return }
            nagInt = sec
        } label: {
            Text("\(sec) 秒")
                .font(.system(size: 13, weight: .semibold))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 9)
                .background((on ? theme.blueColor : theme.card2Color).opacity(on ? 0.18 : 1),
                            in: RoundedRectangle(cornerRadius: 10))
                .foregroundColor(on ? theme.blueColor : theme.text2Color)
                .overlay(RoundedRectangle(cornerRadius: 10)
                            .stroke(on ? theme.blueColor : theme.borderColor, lineWidth: on ? 2 : 1))
        }
        .buttonStyle(.plain)
    }

    /// 板子实际的免打扰设置（固件 v13.6 起 /api/status 带 nag_on / nag_mode / nag_int / nag_tpl / nag_pulses）
    private var nagBoardText: String {
        guard client.reachable else { return "板子没连上 —— 连上后这里会自动重发并显示板子的实际设置" }
        guard client.status["nag_on"] != nil else {
            return "板子固件还没有这几个字段（低于 v13.6），先刷 v13.6"
        }
        let on = client.bool("nag_on")
        let mode = client.int("nag_mode")
        let which = mode == 1 ? "左滚轮" : (mode == 2 ? "右滚轮" : "无感")
        let base = "板子实际：\(on ? "开" : "关") · \(which) · \(client.int("nag_int")) 秒"
        if !on { return base }
        let tpl = client.int("nag_tpl") == 1
        let tail = mode == 0
            ? (tpl ? "" : "（滚轮模板没收到也不影响无感）")
            : (tpl ? " · 0x3C2 模板已就绪" : " · 还没收到过 0x3C2，滚轮方式不会动作")
        return base + " · 已发 \(max(0, client.int("nag_pulses"))) 次 / 回补 \(max(0, client.int("nag_restores"))) 次" + tail
    }

    private var nagDotColor: Color {
        guard client.reachable, client.status["nag_on"] != nil else { return theme.text3Color }
        guard client.bool("nag_on") else { return theme.text3Color }
        if client.int("nag_mode") == 0 { return theme.accentColor }
        return client.int("nag_tpl") == 1 ? theme.accentColor : theme.yellow
    }

    private func syncNag() {
        client.pushNag(on: nagOn, mode: nagMode, interval: nagInt)
    }

    /// v2.14：连上后不先用 App 的默认值盖板子，而是把板子现在的值读回来（网页改过就跟着网页）。
    private func adoptNagFromBoard() {
        guard client.status["nag_on"] != nil else { return }   // 老固件没这几个字段，什么都不做
        let on = client.bool("nag_on")
        let m = client.int("nag_mode")
        let i = client.int("nag_int")
        if nagOn != on { nagOn = on }
        if nagMode != m, m >= 0, m <= 2 { nagMode = m }
        if nagInt != i, i >= 1, i <= 3 { nagInt = i }
    }

    // MARK: - 座椅按摩


    private var mmCard: some View {
        card("座椅按摩") {
            M4MassageRow(theme: theme, m4On: $m4On, m4Time: $m4Time, m4Rate: $m4Rate)
        }
    }

    /// 回读 0x4F3 按摩开关 / 时长 / 节奏（老固件缺字段就不动）
    private func adoptMmFromBoard() {
        if client.status["m4_on"] != nil {
            m4On = client.bool("m4_on")
        }
        if client.status["m4_time"] != nil {
            let mt = client.int("m4_time")
            if [10, 15, 20, 30].contains(mt) { m4Time = mt }
        }
        if client.status["m4_rate"] != nil {
            let mr = client.int("m4_rate")
            if mr >= 0 && mr <= 3, m4Rate != mr { m4Rate = mr }
        }
    }

    /// 回读前后雾灯节奏档（老固件缺字段就不动）
    private func adoptStalkFromBoard() {
        let ffr = client.int("fog_rate_f")
        if ffr >= 0 && ffr <= 3, ffRate != ffr { ffRate = ffr }
        let frr = client.int("fog_rate_r")
        if frr >= 0 && frr <= 3, rfRate != frr { rfRate = frr }
        let hr = client.int("flash_rate")
        if hr >= 0 && hr <= 3, flashRate != hr { flashRate = hr }
    }

    // MARK: - 多功能（对标盒子）

    /// 整组配置拼成一个字符串：任何一项变了就整包重发，板子那边一次收齐
    // v2.31：老版本把 mx_frunk_hold 存成 false、mx_frunk_sec 存成 15，
    // 装新版也会沿用旧值，所以这里一次性改正过来（只跑一次）。
    private func migrateFrunkHold231() {
        let k = "mx_cfg_v231"
        guard !UserDefaults.standard.bool(forKey: k) else { return }
        UserDefaults.standard.set(true, forKey: "mx_frunk_hold")
        UserDefaults.standard.set(6, forKey: "mx_frunk_sec")
        UserDefaults.standard.set(true, forKey: k)
    }

    // v2.32：后备箱把手改成常开、默认 6 秒（老版本存的是关 / 15 秒）
    private func migrateTrunkHold240() {
        let k = "mx_cfg_v240"
        guard !UserDefaults.standard.bool(forKey: k) else { return }
        UserDefaults.standard.set(true, forKey: "mx_trunk_hold")
        UserDefaults.standard.set(6, forKey: "mx_trunk_sec")
        UserDefaults.standard.set(true, forKey: k)
    }

    private var mxCfg: String {
        return [
            "tf=\(mxTurnFirst ? 1 : 0)",
            "hd=\(mxHazardDoor ? 1 : 0)", "hs=\(mxHazardSec)",
            "bf=\(mxBrakeFlash ? 1 : 0)", "bs=\(mxBrakeSec)",
            "hb=\(mxHighBeamOn ? 1 : 0)",
            "fc=\(mxFogCorner ? 1 : 0)",
            "ff=\(mxFogFrontBlink ? 1 : 0)", "fg=\(mxFogFrontGap)",
            "rf=\(mxFogRearBlink ? 1 : 0)", "rg=\(mxFogRearGap)",
            "fh=\(mxFrunkHold ? 1 : 0)", "fs=\(mxFrunkSec)",
            "th=\(mxTrunkHold ? 1 : 0)", "ts=\(mxTrunkSec)",
            "rv=\(mxReverseHz ? 1 : 0)", "rs=\(mxReverseSec)",        // [v2.29]
            "hr=\(flashRate)",                                        // [v2.40] 远光点射节奏档
            "frf=\(ffRate)",                                          // [v2.42] 前雾节奏档
            "frr=\(rfRate)"                                           // [v2.42] 后雾节奏档
        ].joined(separator: ",")
    }

    private func pushMultiCfg() {
        client.send("multicfg", mxCfg)
    }

    private var multiCard: some View {
        card("多功能（对标盒子）") {
            Text("照着 488 那个盒子的功能表做的。开关先存在手机上，固件通了就直接生效；板子回执里能对上号的说明已经在跑。")
                .font(.system(size: 11))
                .foregroundColor(theme.text3Color)
                .fixedSize(horizontal: false, vertical: true)

            Divider().background(theme.borderColor)

            mxToggle("转向优先", "打转向灯的时候暂停补闪，不跟转向抢灯", $mxTurnFirst)

            Divider().background(theme.borderColor)

            mxToggle("开门双闪", "任一车门打开就闪双闪，门关上自己停", $mxHazardDoor)
            if mxHazardDoor {
                mxSecRow("闪几秒", [5, 8, 10, 15], $mxHazardSec, "秒")
                hzReadRow
            }

            Divider().background(theme.borderColor)

            mxToggle("倒车闪灯", "挂进倒挡就闪双闪，退出倒挡自己停（前后一起亮）", $mxReverseHz)
            if mxReverseHz {
                rvSecRow("闪多久", [0, 5, 10, 20], $mxReverseSec)
                rvReadRow
            }

            Divider().background(theme.borderColor)

            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    Text("开前备箱")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundColor(theme.textColor)
                    Spacer()
                    Button {
                        client.send("frunk", nil)
                    } label: {
                        Text(client.bool("fr_act") ? "停止" : "打开")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundColor(.white)
                            .padding(.horizontal, 14)
                            .padding(.vertical, 6)
                            .background(RoundedRectangle(cornerRadius: 7)
                                .fill(client.bool("fr_act") ? Color.orange : Color.accentColor))
                    }
                    .buttonStyle(.plain)
                }
                Text("点一下就开，发 0x1F9 释放请求，车自己弹开，1~2 秒。手拉主驾门把手按住 6 秒也会开。")
                    .font(.system(size: 11))
                    .foregroundColor(theme.text3Color)
                    .fixedSize(horizontal: false, vertical: true)
                frReadRow
            }

            Divider().background(theme.borderColor)

            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    Text("开后备箱")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundColor(theme.textColor)
                    Spacer()
                    Button {
                        client.send("trunk", nil)
                    } label: {
                        Text(client.bool("tr_act") ? "停止" : "打开")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundColor(.white)
                            .padding(.horizontal, 14)
                            .padding(.vertical, 6)
                            .background(RoundedRectangle(cornerRadius: 7)
                                .fill(client.bool("tr_act") ? Color.orange : Color.accentColor))
                    }
                    .buttonStyle(.plain)
                }
                Text("点一下就开，发 0x3B3 后备箱请求，车自己弹开。左后门把手按住 6 秒也会开。")
                    .font(.system(size: 11))
                    .foregroundColor(theme.text3Color)
                    .fixedSize(horizontal: false, vertical: true)
                trReadRow
            }

            Divider().background(theme.borderColor)

            mxToggle("急刹爆闪", "车速骤降就闪双闪，闪够时间自己停", $mxBrakeFlash)
            if mxBrakeFlash {
                mxSecRow("闪几秒", [5, 6, 7, 10], $mxBrakeSec, "秒")
                essReadRow                            // [v2.38] 判没判、判到没，直接看
            }

            Divider().background(theme.borderColor)

            mxToggle("AP 下远光常亮", "AP 激活时上推拨杆，远光长亮不用一直按住", $mxHighBeamOn)
            apHbReadRow
            HighBeamRateRow(theme: theme, rate: $flashRate)

            Divider().background(theme.borderColor)

            mxToggle("低速转向雾灯补光", "低速打转向，同侧雾灯跟着亮一下照盲区", $mxFogCorner)
            if mxFogCorner {
                fcReadRow                            // [v2.39] 打哪侧、车速、发了几帧、车认没认
            }
            Text("只有打转向时才动手；松转向立刻撤掉。车速超过门槛（默认 35）不补，\n车速帧一直没进来时不判速度直接补，免得像急刹那样整条功能沉默。")
                .font(.system(size: 11))
                .foregroundColor(theme.text3Color)
                .fixedSize(horizontal: false, vertical: true)

            Divider().background(theme.borderColor)

            mxToggle("前雾灯间隔闪", "大雾天用：前后雾灯一起，亮灭亮灭一直循环", $mxFogFrontBlink)
            if mxFogFrontBlink {
                FogRateRow(theme: theme, rate: $ffRate)
            }
            ffReadRow

            Divider().background(theme.borderColor)

            mxToggle("后雾灯间隔闪", "雨雾天提醒后车，节奏独立于前雾", $mxFogRearBlink)
            if mxFogRearBlink {
                FogRateRow(theme: theme, rate: $rfRate)
            }

            Divider().background(theme.borderColor)

            mxToggle("主驾门把手长拉开前备箱", "门把手拉住不放，够时间就开前备箱", $mxFrunkHold)
            if mxFrunkHold {
                mxSecRow("拉多久", [4, 6, 8, 10], $mxFrunkSec, "秒")
            }

            Divider().background(theme.borderColor)

            mxToggle("左后门把手长拉开后备箱", "左后门把手拉住不放，够时间就开后备箱", $mxTrunkHold)
            if mxTrunkHold {
                mxSecRow("拉多久", [4, 6, 8, 10], $mxTrunkSec, "秒")
            }
        }
    }

    // 开门双闪的实时回执（固件 v13.34 起才有这些字段）
    private var hzDoorText: String {
        let m = client.int("hz_doors")
        if m <= 0 { return "门都关着" }
        var a: [String] = []
        if m & 0x01 != 0 { a.append("主驾") }
        if m & 0x02 != 0 { a.append("左后") }
        if m & 0x04 != 0 { a.append("右前") }
        if m & 0x08 != 0 { a.append("右后") }
        if m & 0x10 != 0 { a.append("后备箱") }
        return a.joined(separator: "、") + " 开着"
    }

    /// 双闪走的是哪条路：1=按车身按钮（前后一起亮）2=退回灌帧（只有后灯亮）
    private var hzPathText: String {
        let p = client.int("hz_path")
        let bb = client.int("hz_bb")
        var s: String
        switch p {
        case 1:  s = "走按钮：车身已接管，前后一起闪"
        case 2:  s = "车没认按钮，已退回灌帧（只有后灯亮）"
        default: s = "还没走过按钮路径"
        }
        if client.int("hz_btntx") > 0 { s += " · 已按 \(client.int("hz_btntx")) 帧" }
        if bb != 0 {
            var why = "码 \(bb)"
            if bb == 3 { why = "车没反应" }
            else if bb == 5 { why = "按了几次都没关掉" }
            else if bb == 6 { why = "发帧失败" }
            else if bb == 9 { why = "底片过期" }
            s += " · \(why)"
        }
        return s
    }

    // [v2.29] 倒车闪灯
    private var rvGearText: String {
        let g = client.int("rv_gear")
        if g == 255 { return "还没收到挡位（车没上电或板子没读到 0x118）" }
        var n = "挡位 \(g)"
        if g == 0 { n = "无效挡" }
        else if g == 1 { n = "P 挡" }
        else if g == 2 { n = "R 挡·倒车" }
        else if g == 3 { n = "N 挡" }
        else if g == 4 { n = "D 挡" }
        else if g == 7 { n = "SNA" }
        if g == 2 { return "当前 \(n) · 正在闪" }
        return "当前 \(n)"
    }

    private var rvSrcText: String {
        switch client.int("hz_src") {
        case 1:  return "开门触发"
        case 2:  return "倒车触发"
        case 3:  return "手动测试"
        default: return "空闲"
        }
    }

    /// [v2.30] 开前备箱回执
    private var frLatchText: String {
        switch client.int("fr_latch") {
        case 1: return "已弹开"
        case 2: return "关着"
        case 3: return "正在关"
        case 4: return "正在开"
        case 5: return "半开"
        case 0, 7, 8: return "未知"
        default: return "未知"
        }
    }

    /// [v2.35] 前雾灯：固件改成写「原因帧」0x3E3/0x3E2，跟着车的帧走
    private var ffVerdictText: String {
        let blk  = client.int("fog_blk")
        let sent = client.int("fog_s")
        let rx   = client.int("fog_rx")
        let att  = client.int("fog_at")
        // v2.36：失败码永远跟着一起显示，不再被结论盖住。
        // v13.45 就是因为结论优先，「补发 0 帧」把真正的失败码遮掉了。
        let why: String
        switch blk {
        case 4:  why = "没收到车 3E3"
        // v2.37：v13.47 起把「哪道门挡的」拆开报，不再一律说成总线
        case 5:  why = "驱动真的拒发"
        case 6:  why = "被板子白名单挡住"
        case 7:  why = "上电静默期"
        case 11: why = "板子只读，点顶部切回"
        case 12: why = "自动泊车占着发送"
        case 13: why = "OTA 升级中"
        default: why = ""
        }
        let tail = why.isEmpty ? "" : "（" + why + "）"
        let head = "车发 3E3 \(rx) 帧 · 补 \(att) 帧成 \(sent) 帧"
        switch client.int("fog_v") {
        case 1:  return "车认了，前后雾灯在闪（补发 \(sent) 帧）"
        case 2:  return head + " · 车回显没变" + tail
        default: break
        }
        if rx > 0 || sent > 0 { return head + tail }
        return why.isEmpty ? "待命" : why
    }

    @ViewBuilder
    private var ffReadRow: some View {
        if client.reachable && client.status["fog_v"] != nil {
            VStack(alignment: .leading, spacing: 2) {
                Text("自检：" + ffVerdictText)
                    .font(.system(size: 11))
                    .foregroundColor(client.int("fog_v") == 2 ? .orange : theme.text3Color)
                if client.int("fog_lb") == 0 && client.int("fog_s") > 0 {
                    Text("提示：没读到近光位，车可能直接忽略雾灯请求")
                        .font(.system(size: 10))
                        .foregroundColor(theme.text3Color)
                }
            }
        }
    }

    private var frBlockText: String {
        switch client.int("fr_bb") {
        case 3: return "没反应（车没理会）"
        case 6: return "发送被挡"
        default: return ""
        }
    }

    @ViewBuilder
    private var frReadRow: some View {
        if client.reachable && client.status["fr_act"] != nil {
            VStack(alignment: .leading, spacing: 3) {
                Text(client.bool("fr_act") ? "正在喊话…" : "待命")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundColor(client.bool("fr_act") ? .orange : theme.text3Color)
                Text("已发 \(client.int("fr_tx")) 帧 · 前备箱：\(frLatchText)" +
                     (frBlockText.isEmpty ? "" : " · \(frBlockText)") +
                     " · 成功 \(client.int("fr_cnt")) 次")
                    .font(.system(size: 11))
                    .foregroundColor(theme.text3Color)
            }
        }
    }

    /// [v2.32] 开后备箱回执
    private var trLatchText: String {
        switch client.int("tr_latch") {
        case 1: return "已弹开"
        case 2: return "关着"
        case 3: return "正在关"
        case 4: return "正在开"
        case 5: return "半开"
        case 0, 7, 8: return "未知"
        default: return "未知"
        }
    }

    private var trBlockText: String {
        switch client.int("tr_bb") {
        case 3: return "没反应（车没理会）"
        case 4: return "底片还没抓到"
        case 6: return "发送被挡"
        case 7: return "关不掉"
        default: return ""
        }
    }

    /// [v2.39] 低速转向雾灯补光的自检行
    @ViewBuilder
    private var fcReadRow: some View {
        if client.reachable && client.status["fc_side"] != nil {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Text(fcSideText)
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundColor(client.int("fc_side") != 0 ? .orange : theme.text3Color)
                    Text("车速 \(client.int("vnow")) km/h · 门槛 \(client.int("fc_kph"))")
                        .font(.system(size: 11))
                        .foregroundColor(theme.text3Color)
                }
                Text("已发 \(client.int("fc_tx")) 帧 · 车回显：\(client.bool("fc_echo") ? "同侧亮了" : "还没亮")" +
                     (fcWhyText.isEmpty ? "" : " · \(fcWhyText)"))
                    .font(.system(size: 11))
                    .foregroundColor(theme.text3Color)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(.top, 2)
        }
    }

    private var fcSideText: String {
        switch client.int("fc_side") {
        case 1: return "正在打左转"
        case 2: return "正在打右转"
        default: return "没在打转向"
        }
    }

    private var fcWhyText: String {
        switch client.int("fc_why") {
        case 1: return "没转向不动手"
        case 2: return "车速超过门槛"
        case 3: return "还没收到车的 0x3E2，没底片可改"
        case 4: return "车速帧没进来，按不判速度执行"
        case 5: return "发不出去（总线闸门）"
        default: return ""
        }
    }

    @ViewBuilder
    private var trReadRow: some View {
        if client.reachable && client.status["tr_act"] != nil {
            VStack(alignment: .leading, spacing: 3) {
                Text(client.bool("tr_act") ? "正在喊话…" : "待命")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundColor(client.bool("tr_act") ? .orange : theme.text3Color)
                Text("已发 \(client.int("tr_tx")) 帧 · 后备箱：\(trLatchText)" +
                     (trBlockText.isEmpty ? "" : " · \(trBlockText)") +
                     " · 成功 \(client.int("tr_cnt")) 次")
                    .font(.system(size: 11))
                    .foregroundColor(theme.text3Color)
            }
        }
    }

    @ViewBuilder
    private var rvReadRow: some View {
        if client.reachable && client.status["rv_on"] != nil {
            VStack(alignment: .leading, spacing: 4) {
                Text(rvGearText)
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundColor(client.int("rv_gear") == 2 ? .orange : theme.text3Color)
                Text("已触发 \(client.int("rv_cnt")) 次 · 闪灯来源：\(rvSrcText)")
                    .font(.system(size: 11))
                    .foregroundColor(theme.text3Color)
            }
        }
    }

    /// 门把手长拉：按住几秒、触发几次（执行开箱还等命令帧）
    private var hzHandleText: String {
        var a: [String] = []
        if client.int("fh") != 0 {
            a.append("主驾把手 \(client.int("fh_hold") / 1000) 秒 · 已到点 \(client.int("fh_cnt")) 次")
        }
        if client.int("th") != 0 {
            a.append("左后把手 \(client.int("th_hold") / 1000) 秒 · 已到点 \(client.int("th_cnt")) 次")
        }
        if a.isEmpty { return "" }
        return a.joined(separator: " · ") + "（开箱命令帧还没录到，现在只计时）"
    }

    @ViewBuilder
    private var hzReadRow: some View {
        if client.reachable && client.status["hz_on"] != nil {
            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 6) {
                    Text(client.bool("hz_act") ? "正在闪 · 剩 \(client.int("hz_left")) 秒" : "待命")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundColor(client.bool("hz_act") ? .orange : theme.text3Color)
                    Text("已发 \(client.int("hz_tx")) 帧 · \(hzDoorText)")
                        .font(.system(size: 11))
                        .foregroundColor(theme.text3Color)
                    Spacer()
                    Button("按住双闪") { client.send("hzb", 8000) }
                        .font(.system(size: 11, weight: .semibold))
                        .buttonStyle(.borderless)
                        .foregroundColor(.orange)
                    Button("直接灌帧") { client.send("hz", 8000) }
                        .font(.system(size: 11, weight: .semibold))
                        .buttonStyle(.borderless)
                        .foregroundColor(theme.accentColor)
                }
                Text(hzPathText)
                    .font(.system(size: 10))
                    .foregroundColor(theme.text3Color)
                    .fixedSize(horizontal: false, vertical: true)
                if client.int("fh") != 0 || client.int("th") != 0 {
                    Text(hzHandleText)
                        .font(.system(size: 10))
                        .foregroundColor(theme.text3Color)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        } else if client.reachable {
            Text("固件还是老版本，刷 v13.34 起才认这个开关")
                .font(.system(size: 11))
                .foregroundColor(theme.text3Color)
        }
    }

    private var apHbBlockText: String {
        switch client.int("flash_block") {
        case 0: return ""
        case 1: return "仅监听未发送"
        case 2: return "自动泊车拦截"
        case 3: return "升级中拦截"
        case 4: return "没抓到 249 模板"
        case 5: return "模板已过期"
        case 6: return "帧发送失败"
        case 7: return "上电静默期拦截"
        default: return "闸门 \(client.int("flash_block"))"
        }
    }

    @ViewBuilder
    private var apHbReadRow: some View {
        if client.reachable && client.status["hp"] != nil {
            let active = client.bool("ap_active")
            let armed = client.bool("hp")
            let latched = client.bool("ap_hb")
            let block = client.int("flash_block")
            let tx = client.int("flash_tx")
            let ready = client.bool("flash_ready")
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Circle()
                        .fill(latched ? theme.accentColor : theme.text3Color)
                        .frame(width: 6, height: 6)
                    Text(latched ? "远光锁存中 · 已发 \(tx) 帧"
                         : (active ? "AP 中 · 上推拨杆锁远光" : "AP 未激活"))
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundColor(theme.text2Color)
                    Spacer()
                }
                Text("开关\(armed ? "已到板" : "未到板") · 模板\(ready ? "就绪" : "未抓到")\(block != 0 ? " · \(apHbBlockText)" : "")")
                    .font(.system(size: 10))
                    .foregroundColor(theme.text3Color)
                    .fixedSize(horizontal: false, vertical: true)
            }
        } else if client.reachable {
            Text("固件版本旧，刷 v14.04 起才支持 AP 远光")
                .font(.system(size: 11))
                .foregroundColor(theme.text3Color)
        }
    }

    private func mxToggle(_ title: String, _ sub: String, _ b: Binding<Bool>) -> some View {
        Toggle(isOn: b) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(.system(size: 14, weight: .semibold))
                    .foregroundColor(theme.textColor)
                Text(sub)
                    .font(.system(size: 11))
                    .foregroundColor(theme.text3Color)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .tint(theme.accentColor)
    }

    /// [v2.38] 急刹爆闪的自检：速度帧到没到、判了几次、掉速多少、触发几次
    private var essWinN: Int { client.int("ess_win") }
    private var essSpeedNow: Int {
        if let n = client.dict("perf")["speed"] as? NSNumber { return Int(n.doubleValue) }
        return 0
    }
    @ViewBuilder
    private var essReadRow: some View {
        if client.reachable && client.status["ess_win"] != nil {
            VStack(alignment: .leading, spacing: 3) {
                Text(essWinN == 0
                     ? "还没判过 —— 一条速度帧都没进来，这功能不会启动"
                     : "判了 \(essWinN) 次 · 上次掉速 \(client.int("ess_dv")) km/h · 已触发 \(client.int("ess_n")) 次")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundColor(essWinN == 0 ? .orange : theme.text3Color)
                    .fixedSize(horizontal: false, vertical: true)
                Text("当前车速 \(essSpeedNow) km/h · 刹车 \(client.int("ess_brk") == 1 ? "踩着" : "没踩") · 刹车兜底 \(client.int("ess_brkn")) 次")
                    .font(.system(size: 11))
                    .foregroundColor(theme.text3Color)
                // [v2.38] 三条速度帧各自收到多少 —— 哪条在总线上一眼看得出来
                Text("速度帧：0x257 \(client.int("spd257")) · 0x116 \(client.int("spd116")) · 0x256 \(client.int("spd256"))")
                    .font(.system(size: 11))
                    .foregroundColor(theme.text3Color)
            }
        }
    }

    private func mxSecRow(_ title: String, _ options: [Int], _ sel: Binding<Int>, _ unit: String) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title)
                .font(.system(size: 12, weight: .semibold))
                .foregroundColor(theme.text2Color)
            HStack(spacing: 8) {
                ForEach(options, id: \.self) { v in
                    mxSecButton(v, sel, unit)
                }
            }
        }
    }

    private func mxSecButton(_ v: Int, _ sel: Binding<Int>, _ unit: String) -> some View {
        let on = sel.wrappedValue == v
        return Button {
            guard sel.wrappedValue != v else { return }
            sel.wrappedValue = v
        } label: {
            Text("\(v) \(unit)")
                .font(.system(size: 13, weight: .semibold))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 9)
                .background((on ? theme.blueColor : theme.card2Color).opacity(on ? 0.18 : 1),
                            in: RoundedRectangle(cornerRadius: 10))
                .foregroundColor(on ? theme.blueColor : theme.text2Color)
                .overlay(RoundedRectangle(cornerRadius: 10)
                            .stroke(on ? theme.blueColor : theme.borderColor,
                                    lineWidth: on ? 2 : 1))
        }
        .buttonStyle(.plain)
    }

    // [v2.29] 倒车闪多久：0 表示一直闪到退出 R
    private func rvSecRow(_ title: String, _ options: [Int], _ sel: Binding<Int>) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title)
                .font(.system(size: 12, weight: .semibold))
                .foregroundColor(theme.text2Color)
            HStack(spacing: 8) {
                ForEach(options, id: \.self) { v in
                    rvSecButton(v, sel)
                }
            }
        }
    }

    private func rvSecButton(_ v: Int, _ sel: Binding<Int>) -> some View {
        let on = sel.wrappedValue == v
        return Button {
            guard sel.wrappedValue != v else { return }
            sel.wrappedValue = v
        } label: {
            Text(v == 0 ? "一直闪" : "\(v) 秒")
                .font(.system(size: 13, weight: .semibold))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 9)
                .background((on ? theme.blueColor : theme.card2Color).opacity(on ? 0.18 : 1),
                            in: RoundedRectangle(cornerRadius: 10))
                .foregroundColor(on ? theme.blueColor : theme.text2Color)
                .overlay(RoundedRectangle(cornerRadius: 10)
                            .stroke(on ? theme.blueColor : theme.borderColor,
                                    lineWidth: on ? 2 : 1))
        }
        .buttonStyle(.plain)
    }

    // MARK: - 氛围灯（固件 v15.00 / App v2.49）
    // 整卡抽成独立 struct：v2.42 / v2.44 都因父页 body 泛型树太深闪退，
    // 这里只留一行调用，视图细节全在文件末尾的 AmbientCard 里。
    private var ambCard: some View {
        card("氛围灯") {
            AmbientCard(theme: theme, client: client)
        }
    }

    // MARK: - 板子

    private var boardCard: some View {
        card("板子连接") {
            HStack(spacing: 8) {
                field("板子 IP", text: $hostField)
                Button("应用") {
                    let h = hostField.trimmingCharacters(in: .whitespacesAndNewlines)
                    client.host = h.isEmpty ? BoardPreset.gearHost : h
                    hostMsg = "已切到 \(client.host)，等一秒看连接状态"
                }
                .font(.system(size: 12, weight: .semibold))
                .foregroundColor(theme.bgColor)
                .padding(.horizontal, 12).padding(.vertical, 9)
                .background(theme.accentColor, in: RoundedRectangle(cornerRadius: 10))
            }

            HStack(spacing: 8) {
                presetButton(title: "挡位板", sub: "5.1", host: BoardPreset.gearHost)
                presetButton(title: "EAP 板", sub: "4.1", host: BoardPreset.eapHost)
            }

            if let msg = hostMsg {
                Text(msg)
                    .font(.system(size: 11))
                    .foregroundColor(theme.text3Color)
            }

            Text("挡位板固定 192.168.5.1 / 热点 Tesla-Gear；EAP 板还是 192.168.4.1 / Tesla-FSD。两台同时上电也不冲突，切一次就记住。")
                .font(.system(size: 11))
                .foregroundColor(theme.text3Color)
                .fixedSize(horizontal: false, vertical: true)

            field("热点名（挡位板 Tesla-Gear）", text: $ssidField)
            field("热点密码（默认 12345678）", text: $passField)

            Button {
                wifi.remember(ssid: ssidField.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "Tesla-Gear" : ssidField,
                              pass: passField.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "12345678" : passField)
                wifi.joinBoardWifi()
            } label: {
                Text("记住并尝试连接")
                    .font(.system(size: 13, weight: .semibold))
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 11)
                    .background(theme.blueColor.opacity(0.16), in: RoundedRectangle(cornerRadius: 11))
                    .foregroundColor(theme.blueColor)
            }

            if let m = wifi.message {
                Text(m)
                    .font(.system(size: 11))
                    .foregroundColor(theme.text3Color)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private func presetButton(title: String, sub: String, host: String) -> some View {
        let on = client.host == host
        return Button {
            client.host = host
            hostField = host
            hostMsg = "已切到 \(host)"
        } label: {
            HStack(spacing: 5) {
                Text(title)
                    .font(.system(size: 12, weight: .semibold))
                Text(sub)
                    .font(.system(size: 11, design: .monospaced))
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 9)
            .background((on ? theme.accentColor : theme.card2Color).opacity(on ? 0.18 : 1),
                        in: RoundedRectangle(cornerRadius: 10))
            .foregroundColor(on ? theme.accentColor : theme.text2Color)
            .overlay(RoundedRectangle(cornerRadius: 10)
                        .stroke(on ? theme.accentColor : theme.borderColor, lineWidth: 1))
        }
        .buttonStyle(.plain)
    }

    // MARK: - 固件升级

    private var otaCard: some View {
        card("固件升级（App 内上传）") {
            Button {
                showPicker = true
            } label: {
                HStack(spacing: 8) {
                    Image(systemName: "square.and.arrow.up")
                        .font(.system(size: 13, weight: .semibold))
                    Text(client.otaBusy ? "上传中…"
                                        : (client.reachable ? "选择 .bin 固件并上传"
                                                           : "板子没连上 · 先连 Tesla-Gear"))
                        .font(.system(size: 13, weight: .semibold))
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 12)
                .background(theme.accentColor.opacity(client.otaBusy ? 0.08 : 0.16),
                            in: RoundedRectangle(cornerRadius: 11))
                .foregroundColor(client.otaBusy ? theme.text3Color : theme.accentColor)
            }
            .disabled(client.otaBusy || !client.reachable)   // v2.13：没连上不许点，别假传
            // v2.13：降级/同版重刷在这里确认。挂在按钮上而不是最外层，
            // 免得和上面「停用板子？」的 alert 抢同一个弹窗位。
            .alert("确认刷这个？", isPresented: $confirmOTA) {
                Button("取消", role: .cancel) { pendingOTA = nil }
                Button("就刷这个") {
                    if let u = pendingOTA { client.uploadFirmware(u) }
                    pendingOTA = nil
                }
            } message: {
                Text("板子现在是 \(client.boardFwText)，这个包不比它新。刷成旧版或者同版重刷都行，只是先提醒一下。")
            }

            // v2.12：版本全透明 —— 板子现在是什么、这次刷的是哪个、刷完对不对得上
            VStack(spacing: 7) {
                HStack(spacing: 6) {
                    Text("板子现在")
                        .foregroundColor(theme.text3Color)
                    Spacer(minLength: 6)
                    Text(client.boardFwText)
                        .foregroundColor(client.reachable ? theme.textColor : theme.yellow)
                }
                HStack(spacing: 6) {
                    Text("这次要刷")
                        .foregroundColor(theme.text3Color)
                    Spacer(minLength: 6)
                    Text(otaTargetText)
                        .foregroundColor(client.otaFileName.isEmpty ? theme.text3Color : theme.textColor)
                }
                if let c = otaCheck {
                    HStack(spacing: 6) {
                        Text("回读结果")
                            .foregroundColor(theme.text3Color)
                        Spacer(minLength: 6)
                        Text(c.text)
                            .foregroundColor(c.ok ? theme.accentColor : theme.red)
                    }
                }
            }
            .font(.system(size: 12, design: .monospaced))
            .padding(.horizontal, 11)
            .padding(.vertical, 10)
            .background(theme.card2Color, in: RoundedRectangle(cornerRadius: 10))

            if !client.otaText.isEmpty {
                Text(client.otaText)
                    .font(.system(size: 12, weight: .medium))
                    .foregroundColor(client.otaFailed ? theme.red : theme.accentColor)
                    .fixedSize(horizontal: false, vertical: true)
            }

            // v2.13：板子到底回了什么，原样摆出来（HTTP 状态 + 正文）
            if client.otaHttpStatus != 0 {
                HStack(alignment: .top, spacing: 6) {
                    Text("板子回话")
                        .foregroundColor(theme.text3Color)
                    Spacer(minLength: 6)
                    Text("HTTP \(client.otaHttpStatus) · \(client.otaBoardReply)")
                        .foregroundColor(client.otaFailed ? theme.red : theme.accentColor)
                        .multilineTextAlignment(.trailing)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .font(.system(size: 11, design: .monospaced))
            }

            Text("选文件时去「文件」App 里点你想刷的 OTA 包（约 1.1MB）。v2.9 起不再按文件类型过滤，.bin 也能点；iCloud 没下载的会先自动下载。传完板子自己重启，等 20 秒再连，上面「回读结果」会自动核对版本对不对得上。刷砖用全量镜像 + Flash 0x0，那条只能上电脑。")

            Button {
                let h = client.host.hasPrefix("http") ? client.host : "http://" + client.host
                if let u = URL(string: h + "/") { UIApplication.shared.open(u) }
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: "safari")
                        .font(.system(size: 12, weight: .semibold))
                    Text("选不了？用 Safari 打开板子网页上传")
                        .font(.system(size: 12, weight: .semibold))
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 9)
                .background(theme.card2Color, in: RoundedRectangle(cornerRadius: 10))
                .foregroundColor(theme.text2Color)
            }
        }
    }

    // MARK: - 关于

    private var diagCard: some View {
        card("诊断（低频，开车不用看）") {
            Text("主界面已经常驻显示 SOC / 电压 / 电流 / 电池温度 / 四轮胎压。这里放排查用的：CAN 收发烧写计数、复位计数、按 ID 抓原始帧（板子 82 端口）。")
                .font(.system(size: 11))
                .foregroundColor(theme.text3Color)
                .fixedSize(horizontal: false, vertical: true)
            Button {
                showDiag = true
            } label: {
                HStack {
                    Image(systemName: "waveform.path.ecg")
                        .font(.system(size: 12, weight: .semibold))
                    Text("打开诊断面板")
                        .font(.system(size: 13, weight: .semibold))
                    Spacer()
                    Image(systemName: "chevron.right")
                        .font(.system(size: 11, weight: .semibold))
                }
                .foregroundColor(theme.textColor)
                .padding(.horizontal, 12)
                .padding(.vertical, 10)
                .background(theme.card2Color, in: RoundedRectangle(cornerRadius: 10))
            }
        }
    }

    /// 从文件名里抠出 vX.Y(.Z)
    static func versionIn(_ name: String) -> String? {
        let re = try? NSRegularExpression(pattern: "v(\\d+\\.\\d+(?:\\.\\d+)?)",
                                         options: [.caseInsensitive])
        guard let m = re?.firstMatch(in: name, options: [], range: NSRange(name.startIndex..., in: name)),
              let r = Range(m.range(at: 1), in: name) else { return nil }
        return "v" + String(name[r])
    }

    /// 比版本号：a 比 b 新返回正数，同版返回 0
    static func versionCmp(_ a: String, _ b: String) -> Int {
        func parts(_ s: String) -> [Int] {
            s.lowercased()
             .replacingOccurrences(of: "v", with: "")
             .split(separator: ".")
             .map { Int($0) ?? 0 }
        }
        var x = parts(a), y = parts(b)
        while x.count < 3 { x.append(0) }
        while y.count < 3 { y.append(0) }
        for i in 0..<3 {
            if x[i] != y[i] { return x[i] > y[i] ? 1 : -1 }
        }
        return 0
    }

    private var aboutCard: some View {
        card("关于") {
            HStack {
                Text("车控仪表")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundColor(theme.textColor)
                Spacer()
                Text("v\(appVersion)")
                    .font(.system(size: 12, design: .monospaced))
                    .foregroundColor(theme.text3Color)
            }
            HStack {
                Text("包名")
                    .font(.system(size: 12))
                    .foregroundColor(theme.text3Color)
                Spacer()
                Text("com.teslamod.dash")
                    .font(.system(size: 12, design: .monospaced))
                    .foregroundColor(theme.text2Color)
            }
            Text("和「车控助手 TeslaMod」是两个独立 App，可以同时装。仪表默认连挡位板 192.168.5.1；要看 EAP 板的状态，在「板子连接」里一键切到 192.168.4.1。")
                    .font(.system(size: 11))
                .foregroundColor(theme.text3Color)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}

// MARK: - 固件选择器（v2.9）

/// 用 UIKit 的文档选择器代替 SwiftUI 的 fileImporter：
/// 1) 不再按「数据类」过滤 —— .bin 这种没注册类型的文件也能点选（之前是灰的、右上角确认点不动）；
/// 2) asCopy = true —— iCloud 上没下载的文件会先取到本地副本，不会出现「看得到、读不到」。
struct FirmwarePicker: UIViewControllerRepresentable {
    var onPick: (URL) -> Void

    func makeUIViewController(context: Context) -> UIDocumentPickerViewController {
        let vc = UIDocumentPickerViewController(forOpeningContentTypes: [.item, .data], asCopy: true)
        vc.allowsMultipleSelection = false
        vc.shouldShowFileExtensions = true
        vc.delegate = context.coordinator
        return vc
    }

    func updateUIViewController(_ vc: UIDocumentPickerViewController, context: Context) {}

    func makeCoordinator() -> Coordinator { Coordinator(onPick: onPick) }

    final class Coordinator: NSObject, UIDocumentPickerDelegate {
        let onPick: (URL) -> Void
        init(onPick: @escaping (URL) -> Void) { self.onPick = onPick }

        func documentPicker(_ controller: UIDocumentPickerViewController,
                            didPickDocumentsAt urls: [URL]) {
            if let u = urls.first { onPick(u) }
        }

        func documentPickerWasCancelled(_ controller: UIDocumentPickerViewController) {}
    }
}

// MARK: - 雾灯四档节奏行（v2.43）

/// 前/后雾灯间隔闪的四档节奏选择行。抽成独立子视图，把按钮修饰链隔离在子视图内部，
/// 不参与设置页 body 的泛型组合，避免巨型 TupleView 元数据在旧版系统上解码栈溢出。
struct FogRateRow: View {
    let theme: DashTheme
    @Binding var rate: Int

    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            Text("闪烁节奏")
                .font(.system(size: 13, weight: .semibold))
                .foregroundColor(theme.textColor)
            Spacer(minLength: 6)
            Text("舒缓 / 标准 / 快速 / 极速")
                .font(.system(size: 11))
                .foregroundColor(theme.text3Color)
        }
        HStack(spacing: 8) {
            rateButton(0, "舒缓")
            rateButton(1, "标准")
            rateButton(2, "快速")
            rateButton(3, "极速")
        }
    }

    private func rateButton(_ v: Int, _ title: String) -> some View {
        let on = rate == v
        return Button {
            guard rate != v else { return }
            rate = v
        } label: {
            Text(title)
                .font(.system(size: 13, weight: .semibold))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 9)
                .background((on ? theme.blueColor : theme.card2Color).opacity(on ? 0.18 : 1),
                            in: RoundedRectangle(cornerRadius: 10))
                .foregroundColor(on ? theme.blueColor : theme.text2Color)
                .overlay(RoundedRectangle(cornerRadius: 10)
                            .stroke(on ? theme.blueColor : theme.borderColor, lineWidth: on ? 2 : 1))
        }
        .buttonStyle(.plain)
    }
}

// MARK: - 远光快闪四档节奏行（v2.56 补回）

/// 远光快闪点射四档节奏选择行。独立子视图，按钮修饰链隔离在内部，不进父页 TupleView 泛型链。
struct HighBeamRateRow: View {
    let theme: DashTheme
    @Binding var rate: Int

    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            Text("点射节奏")
                .font(.system(size: 13, weight: .semibold))
                .foregroundColor(theme.textColor)
            Spacer(minLength: 6)
            Text("舒缓 / 标准 / 快速 / 极速")
                .font(.system(size: 11))
                .foregroundColor(theme.text3Color)
        }
        HStack(spacing: 8) {
            rateButton(0, "舒缓")
            rateButton(1, "标准")
            rateButton(2, "快速")
            rateButton(3, "极速")
        }
    }

    private func rateButton(_ v: Int, _ title: String) -> some View {
        let on = rate == v
        return Button {
            guard rate != v else { return }
            rate = v
        } label: {
            Text(title)
                .font(.system(size: 13, weight: .semibold))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 9)
                .background((on ? theme.accentColor : theme.card2Color).opacity(on ? 0.18 : 1),
                            in: RoundedRectangle(cornerRadius: 10))
                .foregroundColor(on ? theme.accentColor : theme.text2Color)
                .overlay(RoundedRectangle(cornerRadius: 10)
                            .stroke(on ? theme.accentColor : theme.borderColor, lineWidth: on ? 2 : 1))
        }
        .buttonStyle(.plain)
    }
}

/// [v2.46] 座椅按摩 v2（0x4F3）整行：独立子视图，把开关 + 时长选择 + 状态行的泛型树隔在子视图内部，
/// 避免父设置页 body 的 TupleView 泛型链过深触发 libswiftCore Demangle 递归栈溢出闪退。
/// 状态仍由父页 @State 持有，这里只接 Binding；下发 / 回读 / 存盘全在父页，子视图不直连 client。
struct M4MassageRow: View {
    let theme: DashTheme
    @Binding var m4On: Bool
    @Binding var m4Time: Int
    @Binding var m4Rate: Int
    private let times = [10, 15, 20, 30]

    var body: some View {
        Toggle(isOn: $m4On) {
            VStack(alignment: .leading, spacing: 2) {
                Text("座椅按摩")
                    .font(.system(size: 14, weight: .semibold))
                    .foregroundColor(theme.textColor)
                Text("0x4F3 通道；板子自动波浪往复（上顶 → 回收 → 半顶 → 半收），到点自动停")
                    .font(.system(size: 11))
                    .foregroundColor(theme.text3Color)
            }
        }
        .tint(theme.accentColor)

        HStack(spacing: 8) {
            ForEach(times, id: \.self) { t in
                timeButton(t)
            }
        }

        HStack(alignment: .firstTextBaseline) {
            Text("按摩节奏")
                .font(.system(size: 13, weight: .semibold))
                .foregroundColor(theme.textColor)
            Spacer(minLength: 6)
            Text("舒缓 / 标准 / 快速 / 极速")
                .font(.system(size: 11))
                .foregroundColor(theme.text3Color)
        }
        HStack(spacing: 8) {
            rateButton(0, "舒缓")
            rateButton(1, "标准")
            rateButton(2, "快速")
            rateButton(3, "极速")
        }

        HStack(spacing: 6) {
            Circle()
                .fill(m4On ? theme.accentColor : theme.text3Color)
                .frame(width: 6, height: 6)
            Text(m4On ? "按摩中 · \(m4Time) 分钟后自动停" : "按摩关")
                .font(.system(size: 11))
                .foregroundColor(theme.text2Color)
            Spacer(minLength: 4)
        }
    }

    private func rateButton(_ v: Int, _ title: String) -> some View {
        let on = m4Rate == v
        return Button {
            m4Rate = v
        } label: {
            Text(title)
                .font(.system(size: 13, weight: .semibold))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 9)
                .background((on ? theme.accentColor : theme.card2Color).opacity(on ? 0.18 : 1),
                            in: RoundedRectangle(cornerRadius: 10))
                .foregroundColor(on ? theme.accentColor : theme.text2Color)
                .overlay(RoundedRectangle(cornerRadius: 10)
                            .stroke(on ? theme.accentColor : theme.borderColor, lineWidth: on ? 2 : 1))
        }
        .buttonStyle(.plain)
    }

    private func timeButton(_ t: Int) -> some View {
        let on = m4Time == t
        return Button {
            m4Time = t
        } label: {
            Text("\(t) 分钟")
                .font(.system(size: 13, weight: .semibold))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 9)
                .background((on ? theme.accentColor : theme.card2Color).opacity(on ? 0.18 : 1),
                            in: RoundedRectangle(cornerRadius: 10))
                .foregroundColor(on ? theme.accentColor : theme.text2Color)
                .overlay(RoundedRectangle(cornerRadius: 10)
                            .stroke(on ? theme.accentColor : theme.borderColor, lineWidth: on ? 2 : 1))
        }
        .buttonStyle(.plain)
    }
}

// MARK: - 氛围灯卡片（v2.49，固件 v15.00）

/// 独立子视图：开关 / 模式 / 颜色 / 亮度 / 速度 / 测试的视图树全关在这里，
/// 父设置页只留一行 AmbientCard(...)，避免整页泛型树过深触发 v2.42 / v2.44 那种启动闪退。
/// 灯带：5V 独立供电 + 一根信号（GPIO18）+ 共地；四门并联同色。

/// 效果大类（二级菜单）：静态常亮 / 呼吸 / 渐变 / 流水追逐。
/// 固件 v15.11 效果索引 0..16；爆闪 6、波浪 8 固件保留，菜单不展示。
private enum AmbGroup: String, CaseIterable {
    case `static`, breath, gradient, chase

    var title: String {
        switch self {
        case .static: return "静态常亮"
        case .breath: return "呼吸"
        case .gradient: return "渐变"
        case .chase: return "流水追逐"
        }
    }

    var effects: [Int] {
        switch self {
        case .static: return [0]
        case .breath: return [1, 28]                                   // [v2.73] 只留平滑呼吸/彩虹呼吸；快闪/星火/爆闪呼吸从菜单撤下（固件代码保留）
        case .gradient: return [4, 9, 10, 11, 12]
        case .chase: return [2, 7, 13, 14, 24, 29, 31]                 // [v2.73] 只留平滑流水/往返；流星/跑马/拖尾/对撞/多点/脉冲/星火/彩虹跑马撤下（固件代码保留）
        }
    }

    init(of eff: Int) {
        switch eff {
        case 0: self = .static
        case 1, 28: self = .breath
        case 4, 9, 10, 11, 12: self = .gradient
        default: self = .chase
        }
    }
}

struct AmbientCard: View {
    let theme: DashTheme
    @ObservedObject var client: BoardClient

    @AppStorage("amb_on") private var ambOn = true
    @AppStorage("amb_mode") private var ambMode = 0        // 0 跟车灯 1 常亮 2 跟门 3 关
    @AppStorage("amb_color") private var ambColor = 0      // 0 冰蓝 1 橙焰 2 紫电 3 正白 4 霓虹绿 5 纯红 6 明黄 7 青蓝 8 粉红 9 湖蓝
    @AppStorage("amb_pal") private var ambPal = 83          // [v2.72] 多选色板掩码 bit i=色板 i 选中，1..10 任意勾；默认 0,1,4,6（0b01010011=83）
    @AppStorage("amb_brt") private var ambBrt = 1.0        // 0..1，下发时 ×255；[v2.70] 默认满幅最亮
    @AppStorage("amb_spd") private var ambSpd = 8          // 1..10；[v2.71] 默认偏快档
    @AppStorage("amb_cnt") private var ambCnt = 360        // 灯珠数
    @AppStorage("amb_eff") private var ambEff = 0          // 0静态 1呼吸 2彩虹流水 3流星 4渐变 5跑马 6爆闪 7往返 8波浪 9双色 10三色 11彩虹渐变 12暖色 13单向 14往返 15拖尾 16对撞；17多点追逐 18双向汇合 19居中发散 20对撞拖尾 21往返多点 22流星群 23脉冲涟漪 24双色多点 25自选色快闪 26彩虹跑马 27星河星火 28彩虹呼吸 29色带滚动 30爆闪呼吸 31双色流水
    // [v15.04] 新增：开门动作 / 开门常亮色 / 跟门延时 / 左右分界（既有状态与指令不动）
    @AppStorage("amb_dact") private var ambDact = 0        // 0 不动作 1 迎宾流水 2 开门常亮
    @AppStorage("amb_dcolor") private var ambDcolor = 0     // 开门常亮色 0..9
    @AppStorage("amb_doff") private var ambDoff = 3         // 跟门模式门全关后延时秒数 1..30
    @AppStorage("amb_split") private var ambSplit = 0       // 左右分界珠号，0 = 自动取半数
    // [v2.69] 左右幻彩分段珠数（底层 amb_cnt_l / amb_cnt_r）；默认 200 留足余量（宁可多不可少），上车按实际灯条校准
    @AppStorage("amb_cnt_l") private var ambCntL = 200
    @AppStorage("amb_cnt_r") private var ambCntR = 200
    @AppStorage("amb_spdlink") private var ambSpdLink = false   // [v2.74] 车速联动独立开关，默认关；只作用主灯带，随车速绿→黄→红、中间亮带铺开
    @State private var cntText = ""
    @State private var splitText = ""
    @State private var cntLText = ""
    @State private var cntRText = ""
    // 效果大类选择（二级菜单）；默认归到当前效果所在大类，不改变既有 ambEff 取值
    @State private var ambGroup: AmbGroup = AmbGroup(of: 0)

    // v2.61 只读回读板子实际存的珠数 / 分界，便于在车上判断下发是否到位（不覆盖本地值）
    private var ambBoard: [String: Any] { client.dict("amb") }
    private var boardCntText: String {
        guard client.reachable, let n = ambBoard["cnt"] as? NSNumber else { return "--" }
        return "\(n.intValue)"
    }
    private var boardSplitText: String {
        guard client.reachable, let n = ambBoard["split"] as? NSNumber else { return "--" }
        return n.intValue == 0 ? "半数" : "\(n.intValue)"
    }
    private var boardCntLText: String {
        guard client.reachable, let n = ambBoard["cnt_l"] as? NSNumber else { return "--" }
        return "\(n.intValue)"
    }
    private var boardCntRText: String {
        guard client.reachable, let n = ambBoard["cnt_r"] as? NSNumber else { return "--" }
        return "\(n.intValue)"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Toggle(isOn: Binding(get: { ambOn }, set: { v in
                ambOn = v
                client.send("amb", v)
            })) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("打开氛围灯")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundColor(theme.textColor)
                    Text("灯带独立 5V 供电，信号走 GPIO18；锁车断电整条熄灭")
                        .font(.system(size: 11))
                        .foregroundColor(theme.text3Color)
                }
            }
            .tint(theme.accentColor)

            Divider().background(theme.borderColor)

            VStack(alignment: .leading, spacing: 9) {
                HStack(alignment: .firstTextBaseline) {
                    Text("什么时候亮")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundColor(theme.textColor)
                    Spacer(minLength: 6)
                    Text("跟车灯 / 常亮 / 跟门")
                        .font(.system(size: 11))
                        .foregroundColor(theme.text3Color)
                }
                HStack(spacing: 8) {
                    modeButton("跟车灯", 0)
                    modeButton("常亮", 1)
                    modeButton("跟门", 2)
                    modeButton("关", 3)
                }
                Text("跟车灯：日行灯 / 近光位亮了才亮（只读 0x3F5，不写 CAN）。跟门：任一门开就亮并走一段流水，门全关 3 秒后灭。")
                    .font(.system(size: 11))
                    .foregroundColor(theme.text3Color)
                    .fixedSize(horizontal: false, vertical: true)
            }

            Divider().background(theme.borderColor)

            VStack(alignment: .leading, spacing: 9) {
                HStack(alignment: .firstTextBaseline) {
                    Text("颜色")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundColor(theme.textColor)
                    Spacer(minLength: 6)
                    Text(colorName)
                        .font(.system(size: 11))
                        .foregroundColor(theme.text3Color)
                }
                HStack(spacing: 10) {
                    ForEach(0..<10, id: \.self) { i in
                        Button {
                            let bit = 1 << i
                            if ambPal & bit != 0 {
                                if ambPal != bit { ambPal &= ~bit }   // 取消勾选，但不允许全空
                            } else {
                                ambPal |= bit
                            }
                            ambColor = i                             // 同步单选索引（既有链路兼容）
                            client.send("amb_pal", ambPal)
                        } label: {
                            let sel = (ambPal & (1 << i)) != 0
                            Circle()
                                .fill(palette[i])
                                .frame(width: 30, height: 30)
                                .overlay(Circle().stroke(sel ? theme.textColor : theme.borderColor,
                                                         lineWidth: sel ? 2 : 1))
                        }
                        .buttonStyle(.plain)
                    }
                }
            }

            Divider().background(theme.borderColor)

            VStack(alignment: .leading, spacing: 9) {
                HStack(alignment: .firstTextBaseline) {
                    Text("效果")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundColor(theme.textColor)
                    Spacer(minLength: 6)
                    Text(effectName)
                        .font(.system(size: 11))
                        .foregroundColor(theme.text3Color)
                }
                // 大类选择：静态常亮 / 呼吸 / 渐变 / 流水追逐
                HStack(spacing: 8) {
                    ForEach(AmbGroup.allCases, id: \.self) { g in
                        groupButton(g)
                    }
                }
                // 二级变体网格（爆闪 6 / 波浪 8 固件保留，菜单不展示）
                LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 10) {
                    ForEach(ambGroup.effects, id: \.self) { e in
                        effectCell(e)
                    }
                }
                Text("彩虹/渐变自动变色，此时颜色选档不生效；呼吸只调明暗。")
                    .font(.system(size: 11))
                    .foregroundColor(theme.text3Color)
                    .fixedSize(horizontal: false, vertical: true)
            }

            Divider().background(theme.borderColor)

            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 8) {
                    Text("亮度")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundColor(theme.textColor)
                        .frame(width: 54, alignment: .leading)
                    Slider(value: $ambBrt, in: 0.05...1.0, onEditingChanged: { editing in
                        if !editing { client.send("amb_brt", Int(ambBrt * 255)) }
                    })
                    .tint(theme.accentColor)
                    Text("\(Int(ambBrt * 100))%")
                        .font(.system(size: 12, design: .monospaced))
                        .foregroundColor(theme.text2Color)
                        .frame(width: 42, alignment: .trailing)
                }
                HStack(spacing: 8) {
                    Text("流水速度")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundColor(theme.textColor)
                        .frame(width: 54, alignment: .leading)
                    Slider(value: Binding(get: { Double(ambSpd) },
                                          set: { ambSpd = Int($0.rounded()) }),
                           in: 1...10, step: 1, onEditingChanged: { editing in
                        if !editing { client.send("amb_spd", ambSpd) }
                    })
                    .tint(theme.accentColor)
                    Text("\(ambSpd)")
                        .font(.system(size: 12, design: .monospaced))
                        .foregroundColor(theme.text2Color)
                        .frame(width: 42, alignment: .trailing)
                }
                Toggle(isOn: $ambSpdLink) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("车速联动")
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundColor(theme.textColor)
                        Text("开后主灯带随车速绿→黄→红，中间亮带随车速铺开；4/5线与RGB不跟；默认关，不影响原有灯效")
                            .font(.system(size: 11))
                            .foregroundColor(theme.text3Color)
                    }
                }
                .tint(theme.accentColor)
                .onChange(of: ambSpdLink) { _ in client.send("amb_speed_link", ambSpdLink ? 1 : 0) }
                HStack(spacing: 8) {
                    Text("灯珠数")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundColor(theme.textColor)
                        .frame(width: 54, alignment: .leading)
                    TextField("360", text: $cntText)
                        .keyboardType(.numberPad)
                        .font(.system(size: 13, design: .monospaced))
                        .foregroundColor(theme.textColor)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 7)
                        .background(theme.card2Color, in: RoundedRectangle(cornerRadius: 9))
                    Button("写入") {
                        let digits = cntText.trimmingCharacters(in: .whitespacesAndNewlines).filter { $0.isNumber }
                        if let v = Int(digits), v >= 1, v <= 500 { ambCnt = v; cntText = String(v); client.send("amb_cnt", ambCnt) }
                    }
                        .buttonStyle(.plain)
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundColor(theme.bgColor)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 7)
                        .background(theme.accentColor, in: Capsule())
                }
            }

            // [v2.68] 左右幻彩分段珠数：分别校准左 GPIO4 / 右 GPIO5 灯条实际颗数
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 8) {
                    Text("左段珠数")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundColor(theme.textColor)
                        .frame(width: 54, alignment: .leading)
                    TextField("200", text: $cntLText)
                        .keyboardType(.numberPad)
                        .font(.system(size: 13, design: .monospaced))
                        .foregroundColor(theme.textColor)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 7)
                        .background(theme.card2Color, in: RoundedRectangle(cornerRadius: 9))
                    Button("写入") {
                        let digits = cntLText.trimmingCharacters(in: .whitespacesAndNewlines).filter { $0.isNumber }
                        if let v = Int(digits), v >= 1, v <= 500 { ambCntL = v; cntLText = String(v); client.send("amb_cnt_l", ambCntL) }
                    }
                        .buttonStyle(.plain)
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundColor(theme.bgColor)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 7)
                        .background(theme.accentColor, in: Capsule())
                }
                HStack(spacing: 8) {
                    Text("右段珠数")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundColor(theme.textColor)
                        .frame(width: 54, alignment: .leading)
                    TextField("200", text: $cntRText)
                        .keyboardType(.numberPad)
                        .font(.system(size: 13, design: .monospaced))
                        .foregroundColor(theme.textColor)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 7)
                        .background(theme.card2Color, in: RoundedRectangle(cornerRadius: 9))
                    Button("写入") {
                        let digits = cntRText.trimmingCharacters(in: .whitespacesAndNewlines).filter { $0.isNumber }
                        if let v = Int(digits), v >= 1, v <= 500 { ambCntR = v; cntRText = String(v); client.send("amb_cnt_r", ambCntR) }
                    }
                        .buttonStyle(.plain)
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundColor(theme.bgColor)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 7)
                        .background(theme.accentColor, in: Capsule())
                }
                Text("左右两段是门边独立灯条，颗数和中控一米条不是一回事；亮不满就按实际颗数填左右段珠数。")
                    .font(.system(size: 11))
                    .foregroundColor(theme.text3Color)
                    .fixedSize(horizontal: false, vertical: true)
            }

            Divider().background(theme.borderColor)

            HStack(spacing: 8) {
                Button("点亮测试") { client.send("amb_test", 1) }
                    .buttonStyle(.plain)
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundColor(theme.accentColor)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 8)
                    .background(theme.accentColor.opacity(0.14), in: Capsule())
                Button("走一段") { client.send("amb_test", 2) }
                    .buttonStyle(.plain)
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundColor(theme.accentColor)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 8)
                    .background(theme.accentColor.opacity(0.14), in: Capsule())
                Spacer(minLength: 4)
                Button("全部写入") { pushAll() }
                    .buttonStyle(.plain)
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundColor(theme.text2Color)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 8)
                    .background(theme.card2Color, in: Capsule())
            }

            HStack(spacing: 6) {
                Circle()
                    .fill(stateColor)
                    .frame(width: 6, height: 6)
                Text(statusText)
                    .font(.system(size: 11))
                    .foregroundColor(theme.text2Color)
                    .fixedSize(horizontal: false, vertical: true)
            }

            Divider().background(theme.borderColor)

            doorSection
        }
        .onAppear { ambGroup = AmbGroup(of: ambEff) }
    }

    // [v15.04] 开门联动子视图（独立抽取，避免整页泛型树过深触发闪退；既有卡片一律不动）
    private var doorSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            VStack(alignment: .leading, spacing: 9) {
                HStack(alignment: .firstTextBaseline) {
                    Text("开门时")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundColor(theme.textColor)
                    Spacer(minLength: 6)
                    Text(dactName)
                        .font(.system(size: 11))
                        .foregroundColor(theme.text3Color)
                }
                HStack(spacing: 8) {
                    dactButton("不动作", 0)
                    dactButton("迎宾流水", 1)
                    dactButton("开门常亮", 2)
                }
                Text("不动作：开门保持当前颜色与效果，不熄灯、不切流水。迎宾流水：开门走一段追光。开门常亮：开门期间用下面选的颜色常亮。")
                    .font(.system(size: 11))
                    .foregroundColor(theme.text3Color)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if ambDact == 2 {
                HStack(alignment: .firstTextBaseline) {
                    Text("开门常亮色")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundColor(theme.textColor)
                    Spacer(minLength: 6)
                    Text(colorName(for: ambDcolor))
                        .font(.system(size: 11))
                        .foregroundColor(theme.text3Color)
                }
                HStack(spacing: 10) {
                    ForEach(0..<10, id: \.self) { i in
                        Button {
                            ambDcolor = i
                            client.send("amb_dcolor", i)
                        } label: {
                            Circle()
                                .fill(palette[i])
                                .frame(width: 30, height: 30)
                                .overlay(Circle().stroke(ambDcolor == i ? theme.textColor : theme.borderColor,
                                                         lineWidth: ambDcolor == i ? 2 : 1))
                        }
                        .buttonStyle(.plain)
                    }
                }
            }

            HStack(spacing: 8) {
                Text("关门延时")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundColor(theme.textColor)
                    .frame(width: 54, alignment: .leading)
                Stepper(value: Binding(get: { Double(ambDoff) },
                                       set: { ambDoff = Int($0.rounded()); client.send("amb_doff", ambDoff) }),
                        in: 1...30, step: 1) {
                    Text("")
                }
                .tint(theme.accentColor)
                Text("\(ambDoff) 秒")
                    .font(.system(size: 12, design: .monospaced))
                    .foregroundColor(theme.text2Color)
                    .frame(width: 48, alignment: .trailing)
            }

            HStack(spacing: 8) {
                Text("左右分界")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundColor(theme.textColor)
                    .frame(width: 54, alignment: .leading)
                TextField("0 自动", text: $splitText)
                    .keyboardType(.numberPad)
                    .font(.system(size: 13, design: .monospaced))
                    .foregroundColor(theme.textColor)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 7)
                    .background(theme.card2Color, in: RoundedRectangle(cornerRadius: 9))
                Button("写入") {
                    let digits = splitText.trimmingCharacters(in: .whitespacesAndNewlines).filter { $0.isNumber }
                    if let v = Int(digits), v >= 0, v <= 500 { ambSplit = v; splitText = String(v); client.send("amb_split", ambSplit) }
                }
                    .buttonStyle(.plain)
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundColor(theme.bgColor)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 7)
                    .background(theme.accentColor, in: Capsule())
            }
            Text("板子实际：中控珠数 \(boardCntText) · 分界 \(boardSplitText) · 左段 \(boardCntLText) · 右段 \(boardCntRText)")
                .font(.system(size: 10))
                .foregroundColor(theme.text3Color)
            Text("分界珠号：左段从 0 到分界前一颗，右段从分界到末尾；填 0 自动取半数。转向 / 盲区只闪对应那一段。")
                .font(.system(size: 11))
                .foregroundColor(theme.text3Color)
                .fixedSize(horizontal: false, vertical: true)
        }
        .onAppear {
            if cntText.isEmpty { cntText = String(ambCnt) }
            if splitText.isEmpty { splitText = String(ambSplit) }
            if cntLText.isEmpty { cntLText = String(ambCntL) }
            if cntRText.isEmpty { cntRText = String(ambCntR) }
        }
    }

    private func dactButton(_ title: String, _ a: Int) -> some View {
        let on = ambDact == a
        return Button {
            ambDact = a
            client.send("amb_dact", a)
        } label: {
            Text(title)
                .font(.system(size: 12, weight: .semibold))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 9)
                .background((on ? theme.accentColor : theme.card2Color).opacity(on ? 0.18 : 1),
                            in: RoundedRectangle(cornerRadius: 10))
                .foregroundColor(on ? theme.accentColor : theme.text2Color)
                .overlay(RoundedRectangle(cornerRadius: 10)
                            .stroke(on ? theme.accentColor : theme.borderColor,
                                    lineWidth: on ? 2 : 1))
        }
        .buttonStyle(.plain)
    }

    private func colorName(for c: Int) -> String {
        ["冰蓝", "橙焰", "紫电", "正白", "霓虹绿", "纯红", "明黄", "青蓝", "粉红", "湖蓝"][min(max(c, 0), 9)]
    }

    private var dactName: String {
        ["不动作", "迎宾流水", "开门常亮"][min(max(ambDact, 0), 2)]
    }

    private func modeButton(_ title: String, _ m: Int) -> some View {
        let on = ambMode == m
        return Button {
            ambMode = m
            client.send("amb_mode", m)
        } label: {
            Text(title)
                .font(.system(size: 12, weight: .semibold))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 9)
                .background((on ? theme.accentColor : theme.card2Color).opacity(on ? 0.18 : 1),
                            in: RoundedRectangle(cornerRadius: 10))
                .foregroundColor(on ? theme.accentColor : theme.text2Color)
                .overlay(RoundedRectangle(cornerRadius: 10)
                            .stroke(on ? theme.accentColor : theme.borderColor,
                                    lineWidth: on ? 2 : 1))
        }
        .buttonStyle(.plain)
    }

    private func effButton(_ title: String, _ e: Int) -> some View {
        let on = ambEff == e
        return Button {
            ambEff = e
            client.send("amb_eff", e)
        } label: {
            Text(title)
                .font(.system(size: 12, weight: .semibold))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 9)
                .background((on ? theme.accentColor : theme.card2Color).opacity(on ? 0.18 : 1),
                            in: RoundedRectangle(cornerRadius: 10))
                .foregroundColor(on ? theme.accentColor : theme.text2Color)
                .overlay(RoundedRectangle(cornerRadius: 10)
                            .stroke(on ? theme.accentColor : theme.borderColor,
                                    lineWidth: on ? 2 : 1))
        }
        .buttonStyle(.plain)
    }

    // MARK: - 效果大类 / 二级变体（纯新增，既有 ambEff 取值与下发链路不动）

    private func groupButton(_ g: AmbGroup) -> some View {
        let on = ambGroup == g
        return Button {
            ambGroup = g
        } label: {
            Text(g.title)
                .font(.system(size: 12.5, weight: .semibold))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 9)
                .background((on ? theme.accentColor : theme.card2Color).opacity(on ? 0.18 : 1),
                            in: RoundedRectangle(cornerRadius: 11))
                .foregroundColor(on ? theme.accentColor : theme.text2Color)
                .overlay(RoundedRectangle(cornerRadius: 11)
                            .stroke(on ? theme.accentColor : theme.borderColor,
                                    lineWidth: on ? 2 : 1))
        }
        .buttonStyle(.plain)
    }

    private func effectCell(_ e: Int) -> some View {
        let on = ambEff == e
        return Button {
            ambEff = e
            ambGroup = AmbGroup(of: e)
            client.send("amb_eff", e)
        } label: {
            VStack(spacing: 4) {
                Text(effectName(for: e))
                    .font(.system(size: 12.5, weight: .semibold))
                Text("索引 \(e)")
                    .font(.system(size: 10))
                    .foregroundColor(theme.text3Color)
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 10)
            .background(on ? theme.accentColor.opacity(0.10) : theme.card2Color,
                        in: RoundedRectangle(cornerRadius: 13))
            .foregroundColor(on ? theme.accentColor : theme.text2Color)
            .overlay(RoundedRectangle(cornerRadius: 13)
                        .stroke(on ? theme.accentColor : theme.borderColor,
                                lineWidth: on ? 2 : 1))
        }
        .buttonStyle(.plain)
    }

    private var palette: [Color] {
        [Color(red: 0.00, green: 0.59, blue: 1.00),   // 冰蓝
         Color(red: 1.00, green: 0.35, blue: 0.00),   // 橙焰
         Color(red: 0.55, green: 0.00, blue: 1.00),   // 紫电
         Color.white,                                  // 正白
         Color(red: 0.00, green: 1.00, blue: 0.47),   // 霓虹绿
         Color(red: 1.00, green: 0.00, blue: 0.00),   // 纯红（转向灯同款）
         Color(red: 1.00, green: 0.82, blue: 0.00),   // 明黄
         Color(red: 0.00, green: 1.00, blue: 1.00),   // 青蓝
         Color(red: 1.00, green: 0.24, blue: 0.71),   // 粉红
         Color(red: 0.12, green: 0.67, blue: 1.00)]   // 湖蓝
    }

    private var colorName: String {
        let names = ["冰蓝", "橙焰", "紫电", "正白", "霓虹绿", "纯红", "明黄", "青蓝", "粉红", "湖蓝"]
        var n = 0
        for i in 0..<10 { if ambPal & (1 << i) != 0 { n += 1 } }
        if n <= 1 { return names[min(max(ambColor, 0), 9)] }
        return "已选 \(n) 色组合"
    }

    private func effectName(for e: Int) -> String {
        ["静态", "呼吸", "彩虹流水", "流星", "渐变", "跑马灯", "爆闪", "往返追光", "波浪", "双色过渡", "三色循环", "彩虹渐变", "暖色渐变", "单向流水", "往返流水", "追光拖尾", "对撞流水", "多点追逐", "双向汇合", "居中发散", "对撞拖尾", "往返多点", "流星群", "脉冲涟漪", "双色多点", "自选色快闪", "彩虹跑马", "星河星火", "彩虹呼吸", "色带滚动", "爆闪呼吸", "双色流水"][min(max(e, 0), 31)]
    }

    private var effectName: String { effectName(for: ambEff) }

    private var stateColor: Color {
        guard client.reachable else { return theme.text3Color }
        let a = client.dict("amb")
        if a.isEmpty { return theme.text3Color }
        return (a["light"] as? NSNumber)?.intValue == 1 ? theme.accentColor : theme.text3Color
    }

    private var statusText: String {
        guard client.reachable else { return "板子没连上 —— 连上 Tesla-Gear 热点再看" }
        let a = client.dict("amb")
        if a.isEmpty { return "板子还是老固件，没上报 amb（要 v15.00 以上）" }
        let light = (a["light"] as? NSNumber)?.intValue ?? 2
        let door = (a["door"] as? NSNumber)?.intValue ?? 0
        let draw = (a["draw_us"] as? NSNumber)?.intValue ?? 0
        var parts: [String] = []
        parts.append(light == 1 ? "车灯 亮" : (light == 0 ? "车灯 灭" : "车灯 没数据"))
        if door != 0 { parts.append("门 开") }
        if draw > 0 { parts.append("单帧 \(draw / 1000) ms") }
        return parts.joined(separator: " · ")
    }

    private func pushAll() {
        client.send("amb", ambOn)
        client.send("amb_mode", ambMode)
        client.send("amb_color", ambColor)
        client.send("amb_pal", ambPal)
        client.send("amb_brt", Int(ambBrt * 255))
        client.send("amb_spd", ambSpd)
        client.send("amb_eff", ambEff)
        client.send("amb_cnt", ambCnt)
        client.send("amb_dact", ambDact)
        client.send("amb_dcolor", ambDcolor)
        client.send("amb_doff", ambDoff)
        client.send("amb_split", ambSplit)
        client.send("amb_cnt_l", ambCntL)
        client.send("amb_cnt_r", ambCntR)
        client.send("amb_speed_link", ambSpdLink ? 1 : 0)
    }
}
