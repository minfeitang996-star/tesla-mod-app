import SwiftUI
import UniformTypeIdentifiers

/// 主控区：全部开关、选择器、赛道滑杆，与固件网页 Controls 一一对应。
/// 每个选项下方附一行中文说明：开了怎样、关了怎样、注意事项。
struct ControlsView: View {
    @ObservedObject var client: BoardClient
    @State private var showingOtaPicker = false

    private struct SwitchDef: Identifiable {
        let id = UUID()
        let label: String
        let desc: String
        let statusKey: String
        let cmdKey: String
    }

    private let primary: [SwitchDef] = [
        .init(label: "FSD 解锁", desc: "0x3FD FSD 位的总开关。开：向总线写入 FSD 解锁帧；关：不发任何 FSD 解锁位。默认关。", statusKey: "fsd_unlock", cmdKey: "fsd_unlock"),
        .init(label: "忽略 OTA", desc: "车机检测到 OTA 更新时，默认暂停板上发送以防干扰；打开后 OTA 期间仍继续发送（不建议），关闭则更新期间自动停发、结束后恢复。", statusKey: "ignore_ota", cmdKey: "ignore_ota"),
        .init(label: "HW3 速度覆盖", desc: "把跟车距离档位和 AP 速度偏移写进 FSD 速度字段；关：保持车机原车的偏移和跟车距离不动。仅 HW3 生效，不改实际车速。", statusKey: "hw3_speed_override", cmdKey: "hw3_speed_override"),
        .init(label: "NAG Killer", desc: "脱手/视线提醒抑制。开：DAS 要求脱手时回打方向盘扭矩模拟握把，消除弹窗报警；关：不干预，按原车提醒。", statusKey: "nag_killer", cmdKey: "nag"),
        .init(label: "Continuous AP", desc: "持续保持 AP：退出条件（转向力矩过大、刹车、拨杆取消）解除后自动重新拉起；关：不自动重拉。", statusKey: "continuous_ap", cmdKey: "continuous_ap"),
        .init(label: "AP-First", desc: "14.x 固件专用：等 AP 真正介入并稳定约 1 秒后再开始注入，避免介入前注入被预检拦截；关：介入边沿即注入。", statusKey: "ap_first", cmdKey: "ap_first"),
        .init(label: "BMS 串口显示", desc: "每秒把电池电压/电流/功率/SoC/温度打到 USB 串口日志；App 页面照常显示，不影响数据采集。", statusKey: "bms_output", cmdKey: "bms"),
        .init(label: "Force FSD", desc: "绕过车机 UI 是否选中 FSD 的本地检查；只影响本地 CAN 帧流程，不绕过服务器端授权。", statusKey: "force_fsd", cmdKey: "force_fsd"),
        .init(label: "中国模式", desc: "针对国内车型绕过 FSD UI 选择检查；国内车开，海外车保持关。", statusKey: "china_mode", cmdKey: "china_mode"),
        .init(label: "抑制速度蜂鸣", desc: "关闭 ISA 超速提示蜂鸣（HW4 检测后生效；HW3 / Legacy 不作用）。", statusKey: "suppress_speed_chime", cmdKey: "suppress_speed_chime"),
        .init(label: "电池预热", desc: "通过 0x082 帧触发电池预热。", statusKey: "precondition", cmdKey: "precondition"),
        .init(label: "TLSSC 恢复", desc: "对 0x331 做读改写，在被封车辆上恢复红绿灯 / 停车标志识别；生效时会触发 MCU 重启。建议和下面的 TLSSC bit38 一起开。", statusKey: "tlssc_restore", cmdKey: "tlssc_restore"),
        .init(label: "召唤解锁", desc: "清除欧盟 AP 限制位并置召唤使能位，露出召唤功能；挂挡 / 动车后会自动关闭。", statusKey: "summon_unlock", cmdKey: "summon_unlock"),
        .init(label: "绿灯续行", desc: "0x3FD bit39：跟车过绿灯无需拨杆确认；配合 TLSSC 使用。", statusKey: "continue_on_green", cmdKey: "continue_on_green"),
        .init(label: "TLSSC bit38", desc: "0x3FD mux0 bit38 显式开启 TLSSC；与 TLSSC 恢复搭配是被封车推荐组合，单用在部分固件上可能不稳。", statusKey: "assist_tlssc_bit38", cmdKey: "assist_tlssc_bit38"),
        .init(label: "右舵覆盖（RHD）", desc: "把驾驶侧写成右舵。仅右舵地区使用，靠右行驶时不要开。", statusKey: "assist_rhd_override", cmdKey: "assist_rhd_override"),
        .init(label: "关闭遥测（实验）", desc: "只清除总线上可达的遥测标志；不覆盖车辆总线 ECU 上传日志，也不保证降低被检测风险。实验性。", statusKey: "assist_telemetry_off", cmdKey: "assist_telemetry_off"),
        .init(label: "EU 充电口类型改写", desc: "实验性：重发 0x25D 把充电口类型设为 IEC CCS，让导航显示欧盟超充；插枪 / 充电期间保持。", statusKey: "cp_type_eu_rewrite", cmdKey: "cp_type_eu_rewrite"),
    ]

    private let engage: [SwitchDef] = [
        .init(label: "即时介入（实验）", desc: "AP-First 开启时，AP 一介入（状态 ≥3）就注入，不等 1 秒稳定防抖；AP 仅可用未介入时仍保持等待。", statusKey: "ap_first_edge", cmdKey: "ap_first_edge"),
        .init(label: "最小注入（实验）", desc: "每次介入只发开头 5 帧短脉冲，之后停止直到退出；可与即时介入叠加。", statusKey: "ap_first_minimal", cmdKey: "ap_first_minimal"),
        .init(label: "NAG 忠实模式（实验）", desc: "按真实 EPAS 需求扭矩模型回应，不直接翻 handsOnLevel；适合标准模式会触发预检的车，尚未实车确认。", statusKey: "nag_faithful", cmdKey: "nag_faithful"),
        .init(label: "柔和介入（实验）", desc: "等方向盘回正到 ±5° 内再保持介入边沿注入，减轻介入顿挫；缺 0x129 转角帧时退化为仅 AP-First。", statusKey: "soft_engage", cmdKey: "soft_engage"),
        .init(label: "NAG 突发（实验）", desc: "0x370 按约 1 秒开 / 1.5 秒关突发回发，间歇期可能绕过更严格的 14.x 提醒检测。", statusKey: "nag_burst", cmdKey: "nag_burst"),
        .init(label: "退出保护（实验）", desc: "出现中止状态（ABORTING / ABORTED）立即切断所有介入注入，直到干净退出再恢复，减轻方向顿挫。", statusKey: "abort_guard", cmdKey: "abort_guard"),
    ]

    private struct PinDef: Identifiable {
        let id: Int
        let name: String
    }

    /// 可编程 RGB 灯可能接的脚：微雪那块没有灯，YN038 在 48，乐鑫原厂 DevKitC-1 在 38。
    private let ledPins: [PinDef] = [
        .init(id: 48, name: "GPIO48（YN038 / DevKitC-1 兼容板）"),
        .init(id: 46, name: "GPIO46（微雪固件默认）"),
        .init(id: 38, name: "GPIO38（乐鑫原厂 DevKitC-1）"),
        .init(id: 2,  name: "GPIO2（SH1.0 外接 WS2812）"),
        .init(id: -1, name: "关闭（不驱动任何脚）"),
    ]

    private let lowLevel: [SwitchDef] = [
        .init(label: "CAN Dump 录制", desc: "把收到的每一帧按 candump 格式录制到存储；只读，不发送。", statusKey: "can_dump", cmdKey: "dump"),
        .init(label: "Web 服务第二核心（重启生效）", desc: "Web / WebSocket 服务放到核心 0 与 WiFi 栈同跑，网络卡顿不再耽误核心 1 的 CAN；改完需重启生效。", statusKey: "web_second_core", cmdKey: "web_second_core"),
        .init(label: "RX ID 白名单（性能）", desc: "用 CAN 控制器硬件滤波器只收当前需要的 ID，忙总线其他帧不进控制器；捕获 / 超槽位时自动回退全收。关 = 全收。", statusKey: "rx_id_whitelist", cmdKey: "rx_id_whitelist"),
        .init(label: "14.x 警告横幅", desc: "14.x 固件风险提示横幅，默认开；确认自己是 14.x 以下固件后可关。", statusKey: "firmware_14x_warning", cmdKey: "14x_warning"),
    ]

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            AppCard(icon: "1", tint: AppTheme.accent, title: "解锁与主开关") {
                switchList(primary)
            }
            AppCard(icon: "2", tint: AppTheme.blue, title: "介入 / 实验") {
                switchList(engage)
            }
            trackCard
            AppCard(icon: "灯", tint: AppTheme.blue, title: "板载状态灯（联动）") {
                row(label: "联动灯（呼吸）",
                    desc: "开 = 按状态呼吸；关 = 灯全灭，不影响任何功能，重启后仍记住选择。\n实测：这块板上只有 GPIO48 这颗灯能用（46 / 38 / 2 都点不亮）。",
                    isOn: binding("led_ui", "led_ui"))
                ledPinRow
                ledTestButton
                ledDemoButton
                Text("灯语（跟着手机连接走）：绿呼吸 1.5 秒 = 手机连着板子；红慢呼吸 2.6 秒 = 手机断开（App 退了或没连上）；蓝呼吸 1.1 秒 = 正在往车上发帧（已激活）；黄常亮 = OTA；白常亮 = 工厂复位已武装。")
                    .font(.system(size: 12))
                    .foregroundColor(AppTheme.text2)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 10)
            }
            tnrCard
            AppCard(icon: "3", tint: AppTheme.text2, title: "底层 / 实验") {
                switchList(lowLevel)
            }
            selectorCard
            otaCard
        }
    }

    private func switchList(_ defs: [SwitchDef]) -> some View {
        VStack(spacing: 0) {
            ForEach(defs) { def in
                row(label: def.label, desc: def.desc, isOn: binding(def.statusKey, def.cmdKey))
            }
            row(label: "MCP2515 RX 任务（实验）",
                desc: "独立任务读取 MCP2515 进 256 帧队列，慢循环不再丢两个接收缓冲里的帧。",
                isOn: mcpBinding)
            row(label: "黑匣子自动记录",
                desc: "自动记录黑匣子事件，供事后排查重启 / 顿挫 / 丢帧。",
                isOn: blackboxBinding)
        }
    }

    /// 一行开关：标题 + 下方小字说明，右侧开关。
    private func row(label: String, desc: String, isOn: Binding<Bool>) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .top, spacing: 12) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(label).font(.system(size: 15)).foregroundColor(AppTheme.text)
                    Text(desc)
                        .font(.system(size: 12))
                        .foregroundColor(AppTheme.text2)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 8)
                Toggle(isOn: isOn) { EmptyView() }
                    .tint(AppTheme.accent)
                    .fixedSize()
            }
            .padding(.vertical, 10)
            divider
        }
    }

    private var divider: some View {
        Rectangle().fill(AppTheme.border.opacity(0.5)).frame(height: 1)
    }

    private func binding(_ key: String, _ cmd: String) -> Binding<Bool> {
        Binding(get: { client.bool(key) }, set: { client.send(cmd, $0) })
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

    // MARK: - 灯的引脚与自检

    private var ledPinRow: some View {
        VStack(alignment: .leading, spacing: 4) {
            Picker("灯的数据脚", selection: Binding(
                get: { client.int("led_pin") },
                set: { client.send("led_pin", $0) }
            )) {
                ForEach(ledPins) { p in
                    Text(p.name).tag(p.id)
                }
            }
            .pickerStyle(.menu)
            .foregroundColor(AppTheme.text)
            Text("改完立即生效并记住，不用重刷固件。这块板实测只有 GPIO48 点亮；别的脚选了也不亮，属正常。")
                .font(.system(size: 12)).foregroundColor(AppTheme.text2)
            divider
        }
        .padding(.vertical, 10)
    }

    private var ledTestButton: some View {
        Button(action: { client.send("led_test", 1) }) {
            Text("灯自检（全白 3 秒）")
                .font(.system(size: 14, weight: .semibold))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 12)
                .background(AppTheme.blue.opacity(0.14), in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).stroke(AppTheme.blue.opacity(0.3), lineWidth: 1))
                .foregroundColor(AppTheme.blue)
        }
        .padding(.top, 10)
    }

    private var ledDemoButton: some View {
        Button(action: { client.send("led_test", 2) }) {
            Text("呼吸演示（白光呼吸 6 秒）")
                .font(.system(size: 14, weight: .semibold))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 12)
                .background(AppTheme.accent.opacity(0.14), in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).stroke(AppTheme.accent.opacity(0.3), lineWidth: 1))
                .foregroundColor(AppTheme.accent)
        }
        .padding(.top, 8)
    }

    // MARK: - 免重启（TLSSC No-Reboot）

    private var tnrCard: some View {
        let shots = client.int("tnr_shots")
        let ok = client.int("tnr_ok")
        let fail = client.int("tnr_fail")
        let has = shots >= 0
        let done = has && shots >= 3
        let tlsscOn = client.bool("tlssc_restore")
        let seen331 = client.int("can331_seen")
        let age331 = client.int("can331_age")
        let rxTotal = client.int("rx_total")
        let rxDrop = client.int("rx_drop")
        let txHeld = client.int("tx_held")
        let cacheOk = client.bool("tnr_cache")   // 固件 v14.2 起的真实缓存状态
        let rfOk = rxTotal > 0
        return AppCard(icon: "免", tint: AppTheme.accent, title: "免重启（TLSSC No-Reboot）") {
            VStack(spacing: 0) {
                statRow(label: "补发进度",
                        desc: "只有车上那帧和缓存不一致（配置真丢了）才补，每次丢失最多 3 帧；车上本来就是对的时候这个数会回到 0。车睡醒、配置被抹掉时，靠这几帧把档位补回去。",
                        value: has ? "\(shots) / 3" : "--",
                        color: done ? AppTheme.accent : (has ? AppTheme.yellow : AppTheme.text2))
                statRow(label: "补发成功",
                        desc: "真正挤进总线、发出去的次数。3 次都成功 = 一醒就补回来了。",
                        value: has ? "\(ok) 次" : "--",
                        color: ok > 0 ? AppTheme.accent : AppTheme.text2)
                statRow(label: "发送失败",
                        desc: "那一下总线太忙，没挤进去。失败一次不致命，后面还有机会；只有一直涨才需要查接线或终端电阻。",
                        value: has ? "\(fail) 次" : "--",
                        color: fail > 0 ? AppTheme.yellow : AppTheme.text2)
                statRow(label: "缓存（板子记不记得）",
                        desc: "板子一见到 0x331 就把目标帧建档（内容变了才写 NVS）。未建立 = 这次上电还没见到 0x331，不是故障；建立了才谈得上「照单补发」。",
                        value: has ? (cacheOk ? "已建立" : "未建立") : "--",
                        color: (has && cacheOk) ? AppTheme.accent : AppTheme.text2)
                statRow(label: "0x331 收到",
                        desc: "板子从上电起到底在总线上见过 0x331 几次、距上一次多少秒。-1 / 还没见到 = 车没 ready 或 13/14 这条线没收到；有这个数，补发才谈得上。",
                        value: seen331 > 0 ? "\(seen331) 次 · \(age331)s 前" : "还没见到",
                        color: seen331 > 0 ? AppTheme.accent : AppTheme.yellow)
                statRow(label: "收帧质量",
                        desc: "收帧总数 / 控制器丢弃数。丢得多说明总线忙、web 抢了 CAN 那个核；把「Web 服务第二核心」打开能明显减。",
                        value: rfOk ? "\(rxTotal) / 丢 \(rxDrop)" : "--",
                        color: (rxTotal > 0 && rxDrop == 0) ? AppTheme.accent : AppTheme.text2)
                statRow(label: "静默期挡掉",
                        desc: "上电后头 2 秒我们一帧都不往总线发，这里是被挡下的注入帧数。只在上电时涨一下，之后不动就说明已经放行。",
                        value: txHeld >= 0 ? "\(txHeld) 帧" : "--",
                        color: AppTheme.text2)
                statRow(label: "TLSSC 恢复",
                        desc: "免重启是跟着 TLSSC 跑的：TLSSC 关着，它一次都不会触发，计数停在 0 属正常。",
                        value: tlsscOn ? "开（生效中）" : "关（不触发）",
                        color: tlsscOn ? AppTheme.accent : AppTheme.text2)
                Text("这里的数字从板子上电算起，板子自己重启会归零 —— 它只回答「这一次醒来补上了没有」。要看「一共重启过几次、为什么」，去设备卡看「累计启动 / 重启账本 / 重启来源」，那几项写进 NVS，掉电也不丢。显示 -- 说明这块板跑的固件不是 v14.0-fsd-r3 或更新那版。")
                    .font(.system(size: 12))
                    .foregroundColor(AppTheme.text2)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 10)
            }
        }
    }

    /// 只读一行：标题 + 说明 + 右侧数值（不改板子任何设置）。
    private func statRow(label: String, desc: String, value: String, color: Color) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .top, spacing: 12) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(label).font(.system(size: 15)).foregroundColor(AppTheme.text)
                    Text(desc)
                        .font(.system(size: 12))
                        .foregroundColor(AppTheme.text2)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 8)
                Text(value)
                    .font(.system(size: 14, weight: .semibold, design: .monospaced))
                    .foregroundColor(color)
                    .fixedSize()
            }
            .padding(.vertical, 10)
            divider
        }
    }

    // MARK: - 赛道模式

    private var trackCard: some View {
        AppCard(icon: "4", tint: AppTheme.yellow, title: "赛道模式（实验）") {
            VStack(spacing: 12) {
                row(label: "启用赛道注入",
                    desc: "实验性，车辆总线，未实车验证；非 Performance 车型可能无效。默认后驱偏置 100 + 30% 稳定。",
                    isOn: binding("track_mode_inject", "track_mode_inject"))
                sliderRow("操控平衡（稳定→灵活）",
                          desc: "0 = 稳定偏推头，100 = 灵活偏甩尾。",
                          key: "track_rotation_pct", cmd: "track_rotation_pct", fallback: 100)
                sliderRow("稳定辅助",
                          desc: "数值越高越稳定，越低越灵活。",
                          key: "track_stability_pct", cmd: "track_stability_pct", fallback: 30)
                row(label: "赛后冷却",
                    desc: "停车后继续冷却电池 / 电驱。",
                    isOn: binding("track_post_cooling", "track_post_cooling"))
                row(label: "压缩机超频（最大制冷）",
                    desc: "把压缩机拉到最大制冷。",
                    isOn: binding("track_cmp_overclock", "track_cmp_overclock"))
            }
        }
    }

    private func sliderRow(_ title: String, desc: String, key: String, cmd: String, fallback: Int) -> some View {
        let raw = client.int(key)
        let value = Double(raw >= 0 ? raw : fallback)
        return VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(title).font(.system(size: 13)).foregroundColor(AppTheme.text2)
                Spacer()
                Text("\(Int(value))%").font(.system(size: 13, design: .monospaced)).foregroundColor(AppTheme.text)
            }
            Text(desc).font(.system(size: 12)).foregroundColor(AppTheme.text2)
            Slider(value: Binding(
                get: { value },
                set: { client.send(cmd, Int($0.rounded())) }
            ), in: 0...100)
            .tint(AppTheme.accent)
        }
    }

    // MARK: - 选择器

    private var selectorCard: some View {
        AppCard(icon: "5", tint: AppTheme.blue, title: "模式选择") {
            VStack(alignment: .leading, spacing: 14) {
                VStack(alignment: .leading, spacing: 4) {
                    Picker("硬件识别", selection: Binding(
                        get: { client.int("hw_override") >= 0 ? client.int("hw_override") : 0 },
                        set: { client.send("hw_override", $0) }
                    )) {
                        Text("自动检测").tag(0)
                        Text("强制 HW4").tag(3)
                        Text("强制 HW3").tag(2)
                        Text("Legacy").tag(1)
                    }
                    .pickerStyle(.menu)
                    .foregroundColor(AppTheme.text)
                    Text("自动检测需要 0x398，很多 Model 3/Y 不发；检测不对就手动选你的车型，开机生效。")
                        .font(.system(size: 12)).foregroundColor(AppTheme.text2)
                }

                VStack(alignment: .leading, spacing: 4) {
                    Picker("动力模式", selection: Binding(
                        get: { client.int("accel_mode") >= 0 ? client.int("accel_mode") : 0 },
                        set: { client.send("accel_mode", $0) }
                    )) {
                        ForEach(0..<4) { i in Text(["关闭", "轻松", "标准", "运动"][i]).tag(i) }
                    }
                    .pickerStyle(.segmented)
                    .tint(AppTheme.accent)
                    Text("改写 0x334 踏板映射；屏幕仍显示原设置，新模式只在静止时切换。仅改踏板手感，不改电机功率，未实车验证。")
                        .font(.system(size: 12)).foregroundColor(AppTheme.text2)
                }

                VStack(alignment: .leading, spacing: 4) {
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
                    .foregroundColor(AppTheme.text)
                    Text("实验性、不持久；只注入 UI 分支提示，停止注入即恢复；未验证，可能成为封号信号，默认关。")
                        .font(.system(size: 12)).foregroundColor(AppTheme.text2)
                }
            }
        }
    }

    // MARK: - 固件升级（App 内直接上传）

    private var otaCard: some View {
        AppCard(icon: "6", tint: AppTheme.accent, title: "固件升级（App 内上传）") {
            VStack(alignment: .leading, spacing: 12) {
                Text("选一个 .bin 固件直接传给板子，不用再开浏览器。传完板子自己重启，等 20 秒再连，回来看「设备与系统」里的版本号变没变。")
                    .font(.system(size: 12)).foregroundColor(AppTheme.text2)
                    .fixedSize(horizontal: false, vertical: true)
                Button {
                    showingOtaPicker = true
                } label: {
                    Text(client.otaBusy ? "正在上传…" : "选择 .bin 固件并上传")
                        .font(.system(size: 15, weight: .semibold))
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 13)
                        .background(AppTheme.accent.opacity(0.16), in: RoundedRectangle(cornerRadius: 12))
                        .overlay(RoundedRectangle(cornerRadius: 12).stroke(AppTheme.accent.opacity(0.35), lineWidth: 1))
                        .foregroundColor(AppTheme.accent)
                }
                .disabled(client.otaBusy)
                if !client.otaText.isEmpty {
                    Text(client.otaText)
                        .font(.system(size: 12))
                        .foregroundColor(client.otaFailed ? .red : AppTheme.text)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Text("只传 OTA 包（约 1.1 MB 那个）；带 merged 的全量包是给数据线刷的，传上去会校验失败。升级期间板子暂停发帧，别断电、别断 WiFi。")
                    .font(.system(size: 11.5)).foregroundColor(AppTheme.text2)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(.top, 4)
        }
        .fileImporter(isPresented: $showingOtaPicker,
                      allowedContentTypes: [UTType(filenameExtension: "bin") ?? .data, .data],
                      allowsMultipleSelection: false) { result in
            switch result {
            case .success(let urls):
                if let u = urls.first { client.uploadFirmware(u) }
            case .failure(let err):
                client.otaFailed = true
                client.otaText = "选文件失败：\(err.localizedDescription)"
            }
        }
    }
}
