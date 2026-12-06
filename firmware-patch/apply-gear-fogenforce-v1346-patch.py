#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
v13.46 补丁（基于 v13.45 树）：雾灯补发改成「帧到就补」

v13.45 的实测结果：界面报「已跟发 0 帧，车回显没变（灯没亮）」。
这句话能反推出三件事，而且只有这三件事同时成立才会出现：
    1. 板子确实收到了车的 0x3E3（收不到会报「没收到车的 3E3 帧」）
    2. 发送闸门是开的（关了会报「只读 / 自动泊车 / OTA」）
    3. 蓝牙状态的「亮」节拍跑起来了（没跑不会下结论）
也就是说：判断链路全通，唯独 fog_follow() 一帧都没真正发出去。

而用户同期实测「前后门把手都能开前后备箱」——那两条路径也走
send_on_bus()，说明发送通道本身是好的。所以问题只可能出在
fog_follow() 自己的发货条件上：

    uint32_t age = now - b->ms;
    if (age < 4 || age > 150) continue;

这套「年龄窗口」要求主循环正好在车那一帧到达后的 4~150 ms 之间
跑一次 fog_tick。主循环一旦被 WiFi / 网页 / 其他 tick 拉长，或者
帧的到达时刻与 fog_tick 的执行时刻咬不上，窗口就永远不命中，
表现为「进得去、一帧不发」。

v13.46 不再赌时序：
    * 在 hz_capture() 收到 0x3E3 / 0x3E2 的那一分支里就地补帧。
      此刻车那一帧刚落地、总线正空，正是盒子录帧里 6~10 ms 补发的时机。
    * 删除年龄窗口、used_ms、fog_follow 的全部调用。
    * 改成「按目标状态纠偏」：车这一帧的位 ≠ 目标位才补一帧。
      车认了以后自己就报目标位，于是自动停手，不会灌帧。
    * 节拍翻转的瞬间也主动补一帧，不依赖车下一帧什么时候来。
    * 新增诊断计数：收到车 3E3 多少帧、补发尝试多少次、已达标跳过多少次，
      连同失败码一起上报，界面不再把失败码藏起来。
"""
import os
import sys

ROOT = None


def locate():
    global ROOT
    base = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for cand in (os.path.join(base, "esp32", ".firmware"),
                 base,
                 os.path.join(base, "firmware", "esp32", ".firmware")):
        if os.path.isfile(os.path.join(cand, "main.cpp")):
            ROOT = cand
            return
    raise SystemExit("main.cpp not found under %s" % base)


def _read(fn):
    p = os.path.join(ROOT, fn)
    with open(p, "r", encoding="utf-8") as f:
        return p, f.read()


def _write(p, s):
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(s)


def patch(fn, pairs):
    p, s = _read(fn)
    for i, (old, new) in enumerate(pairs):
        n = s.count(old)
        if n != 1:
            raise SystemExit("[%s] anchor %d matched %d times:\n%s" % (fn, i, n, old[:200]))
        s = s.replace(old, new, 1)
    _write(p, s)
    print("patched %s (%d anchors)" % (fn, len(pairs)))


def replace_between(fn, start_marker, end_marker, new_text):
    p, s = _read(fn)
    n = s.count(start_marker)
    if n != 1:
        raise SystemExit("[%s] start marker matched %d times:\n%s" % (fn, n, start_marker[:200]))
    i = s.find(start_marker)
    j = s.find(end_marker, i)
    if j < 0:
        raise SystemExit("[%s] end marker not found after start" % fn)
    s = s[:i] + new_text + s[j:]
    _write(p, s)
    print("replaced block in %s (%d bytes -> %d bytes)" % (fn, j - i, len(new_text)))


locate()

MAIN = []

# 1) 诊断计数
MAIN.append((
"""static FogBase g_fog_base[2];   // 0:0x3E3  1:0x3E2""",
"""static FogBase g_fog_base[2];   // 0:0x3E3  1:0x3E2

// [v13.46] 诊断：这三条是判断「到底哪一环没通」的唯一依据，界面直接显示
static uint32_t g_fog_rx   = 0;   // 收到车 0x3E3 的帧数
static uint32_t g_fog_att  = 0;   // 真正尝试补发的次数
static uint32_t g_fog_same = 0;   // 车已经在目标位、不用补的次数
// 关掉开关后还要把灯收回来，但又不能长期替用户跟车对着干：
// 只在关掉后的 1.5 秒内补「灭」，之后彻底收手，用户手动开灯也不去碰。
static uint32_t g_fog_clear_until = 0;
static bool     g_fog_off_armed   = false;"""))

# 2) fog_enforce：就地补帧，插在 hz_capture 定义之前
MAIN.append((
"""static void hz_capture(const CanFrame *frame, CanBusId bus) {
    if (frame->id == 0x1F9u) {                             // [v13.38] 释放请求回显""",
"""// [v13.46] 就地补帧：车这一帧刚落地、总线此刻是空的，直接补一帧改过位的。
// 位定义（盒子录帧实测，两条同刻翻转，前后雾灯一起亮）：
//     0x3E3 byte1 bit0    前后雾灯
//     0x3E2 byte3 bit2    前后雾灯
// 只在「车这一帧的位 ≠ 目标位」时补，车认了就自动停手，不会灌帧。
static void fog_enforce(uint8_t slot, CanBusId bus) {
    if (slot > 1u) return;
    FogBase *b = &g_fog_base[slot];
    if (!b->ok) return;
    uint8_t bi   = (slot == 0u) ? 1u : 3u;
    uint8_t mask = (slot == 0u) ? 0x01u : 0x04u;
    if (bi >= b->dlc) return;
    bool feature_on = g_ff_on || g_rf_on;
    // 功能没开、收尾窗口也过了：彻底不碰车的雾灯位（用户手动开灯不该被我们灭掉）
    if (!feature_on && (int32_t)(millis() - g_fog_clear_until) >= 0) return;
    // 目标位：前雾灯开关或后雾灯开关任一打开就是「亮」节拍，全关就是灭
    uint8_t want = feature_on ? (g_fog_lit ? 1u : 0u) : 0u;
    uint8_t cur  = (uint8_t)((b->data[bi] & mask) ? 1u : 0u);
    if (cur == want) { g_fog_same++; return; }
    CanFrame f = {};
    f.id = b->id; f.ext = 0u; f.req = 0u; f.dlc = b->dlc;
    memcpy(f.data, b->data, b->dlc);
    if (want) f.data[bi] |= mask;
    else      f.data[bi] &= (uint8_t)~mask;
    g_fog_att++;
    if (send_on_bus(bus, f)) {
        b->data[bi] = f.data[bi];      // 记住刚写进去的位，别对同一帧连补
        g_fog_sent++;
        g_fog_block = 0u;
    } else {
        g_fog_block = 5u;              // 驱动拒发：总线挡住
    }
}

static void hz_capture(const CanFrame *frame, CanBusId bus) {
    if (frame->id == 0x1F9u) {                             // [v13.38] 释放请求回显"""))

# 3) 捕获分支里就地调用
MAIN.append((
"""        g_fog_base[slot].bus = bus;
        g_fog_base[slot].ms  = millis();""",
"""        g_fog_base[slot].bus = bus;
        g_fog_base[slot].ms  = millis();
        if (slot == 0u) g_fog_rx++;
        fog_enforce(slot, bus);        // [v13.46] 帧一到就补，不等主循环"""))

# 4) fog_tick 只留节拍与自检，不再负责发货
replace_between(
    "main.cpp",
    "    // [v13.45] 跟随式：车每来一帧 3E3/3E2，跟一帧改过位的",
    "    if (!g_ff_on) {                          // App 关了：收手清账",
"""    // [v13.46] 发货已经搬到 hz_capture 里「帧到就补」，这里只管两件事：
    // 一、按「一亮一灭几秒」翻转目标状态；二、翻转瞬间主动补一帧。
    // v13.45 的「年龄窗口」整段删除 —— 实测它一帧都没命中。
    {
        bool want_on = g_ff_on || g_rf_on;
        if (!want_on) {
            if (!g_fog_off_armed) {
                g_fog_off_armed   = true;
                g_fog_clear_until = now + 1500u;   // 关掉后 1.5 秒内把灯收回来
            }
            g_fog_lit     = false;
            g_fog_lit_t0  = now;
            g_fog_block   = 0u;
            g_fog_verdict = 0u;
            return;
        }
        g_fog_off_armed = false;
        uint8_t gate = mm_tx_gate_block();
        if (gate != 0u) { g_fog_block = (uint8_t)(10u + gate); return; }
        if (!g_fog_base[0].ok || (uint32_t)(now - g_fog_base[0].ms) > 3000u) {
            if (g_fog_att == 0u) g_fog_block = 4u;
            return;
        }
        g_fog_lowbeam = (g_hz_3f5[4] & FOG_BIT_LOWBEAM) ? 1u : 0u;

        uint32_t period = (uint32_t)g_ff_gap * 1000u;
        if (period < 400u) period = 1000u;                 // 配置丢了就当 1 秒
        uint32_t lit_ms = period / 2u;
        if (lit_ms < 200u) lit_ms = 200u;

        // 自检：亮够 300 ms 后看车自己报的雾灯位（0x3F5 byte4 bit6）
        if (g_fog_lit && g_fog_verdict == 0u &&
            (uint32_t)(now - g_fog_lit_t0) >= 300u) {
            g_fog_verdict = (g_hz_3f5[4] & FOG_BIT_FRONT) ? 1u : 2u;
        }

        bool flip = g_fog_lit ? ((uint32_t)(now - g_fog_lit_t0) >= lit_ms)
                              : ((uint32_t)(now - g_fog_lit_t0) >= (period - lit_ms));
        if (flip) {
            g_fog_lit     = !g_fog_lit;
            g_fog_lit_t0  = now;
            g_fog_verdict = 0u;
            if (!g_fog_lit) g_ff_cnt++;
            // 节拍一到先补一帧，别等车下一帧（车 200 ms 一帧，等最多晚 200 ms）
            fog_enforce(0u, g_fog_base[0].bus);
            fog_enforce(1u, g_fog_base[1].bus);
        }
        return;
    }
""")

# 5) fog_follow 不再被调用，标 unused 免得告警
patch("main.cpp", [(
"""static bool fog_follow(uint32_t now, uint8_t on) {""",
"""static bool __attribute__((unused)) fog_follow(uint32_t now, uint8_t on) {   // [v13.46] 已被 fog_enforce 取代""")])

# 6) 读数口
patch("main.cpp", [(
"""uint32_t fog_sent_get(void)    { return g_fog_sent; }""",
"""uint32_t fog_sent_get(void)    { return g_fog_sent; }
uint32_t fog_rx_get(void)      { return g_fog_rx; }     // [v13.46] 收到车 0x3E3 的帧数
uint32_t fog_att_get(void)     { return g_fog_att; }    // [v13.46] 补发尝试次数
uint32_t fog_same_get(void)    { return g_fog_same; }   // [v13.46] 车已达标、跳过次数""")])

patch("main.cpp", MAIN)

# 7) web 上报
WEB = []
WEB.append((
"""extern uint32_t fog_sent_get(void);         // [v13.43] 本轮已发帧数""",
"""extern uint32_t fog_sent_get(void);         // [v13.43] 本轮已发帧数
extern uint32_t fog_rx_get(void);           // [v13.46] 收到车 0x3E3 的帧数
extern uint32_t fog_att_get(void);          // [v13.46] 补发尝试次数
extern uint32_t fog_same_get(void);         // [v13.46] 车已达标、跳过次数"""))

WEB.append((
"""                j += "\\"fog_lb\\":";    j += (int)fog_lowbeam_get();  j += ',';   // [v13.43] 近光位读到没""",
"""                j += "\\"fog_lb\\":";    j += (int)fog_lowbeam_get();  j += ',';   // [v13.43] 近光位读到没
                j += "\\"fog_rx\\":";    j += (int)fog_rx_get();       j += ',';   // [v13.46] 收到车 3E3 帧数
                j += "\\"fog_at\\":";    j += (int)fog_att_get();      j += ',';   // [v13.46] 补发尝试次数
                j += "\\"fog_sm\\":";    j += (int)fog_same_get();     j += ',';   // [v13.46] 已达标跳过"""))

patch("web_dashboard.cpp", WEB)

print("done")
