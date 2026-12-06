#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
v13.41 补丁（基于 v13.40 树）：休眠自愈 —— 保证「随时可用」，不再一睡就废

根因（车锁 20 分钟以上后双闪失效）：
  1. g_btn_use=false 后永远不恢复，整场上电只能走 0x3F5 注入，而注入只亮后灯 → 看起来"完全没有用"。
  2. 底片（0x3C2）过期后发的是硬编码拼凑帧 00 55 55 55 00 00 55 45，
     跟车当时的开关状态对不上，车大概率不认。
  3. HZB_WAIT 只等 600ms，比车从睡到醒（VCLEFT 恢复发帧）还短，一开门就被判死刑。
  4. g_hz_car_hz 是粘滞值：锁车时停在 1，之后帧不来就永远是 1，
     `if (g_hz_car_hz != 0) return;` 让新开门永远不触发 —— 这条最致命。

改法：待命记账 → 等车醒 → 只发真底片 → 失败冷却自愈 → 所有粘滞值超时归零。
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


def patch(fn, pairs):
    p = os.path.join(ROOT, fn)
    with open(p, "r", encoding="utf-8") as f:
        s = f.read()
    for i, (old, new) in enumerate(pairs):
        n = s.count(old)
        if n != 1:
            raise SystemExit("[%s] anchor %d matched %d times:\n%s" % (fn, i, n, old[:200]))
        s = s.replace(old, new, 1)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(s)
    print("patched %s (%d anchors)" % (fn, len(pairs)))


MAIN = []

# ── 1) 宏：验证窗口放宽 + 休眠相关超时 ────────────────────────────────────
MAIN.append((
"""#define HZ_BTN_VERIFY_MS 600u       // 按下后等车认账的窗口""",
"""#define HZ_BTN_VERIFY_MS 2500u      // [v13.41] 600→2500：车从睡到醒要 1 秒左右，600ms 根本不够
#define HZ_BTN_WAITMS    1500u      // [v13.41] 底片不新鲜时最多等 1.5 秒，等不到就放弃（不发假帧）
#define HZ_BTN_COOL_MS   20000u     // [v13.41] 按钮路径失败后 20 秒自动恢复，不再整场上电禁用
#define HZ_AWAKE_WAIT_MS 8000u      // [v13.41] 车没醒（0x3C2 不来）最多记账等 8 秒
#define HZ_3F5_STALE_MS  3000u      // [v13.41] 0x3F5 超过 3 秒不来，粘滞的 hazard 位按 0 算"""))

# ── 2) 状态变量 ────────────────────────────────────────────────────────────
MAIN.append((
"""static uint8_t  g_hz_car_hz   = 0u;      // 车自己帧里 hazard 位""",
"""static uint8_t  g_hz_car_hz   = 0u;      // 车自己帧里 hazard 位
static uint32_t g_hz_car_ms   = 0;       // [v13.41] 最后一次收到 0x3F5 的时刻"""))

MAIN.append((
"""static uint32_t g_btn_zero_ms  = 0;      // 车自己停闪的去抖计时""",
"""static uint32_t g_btn_zero_ms  = 0;      // 车自己停闪的去抖计时
static uint32_t g_btn_cool_ms  = 0;      // [v13.41] 失败冷却到期时刻（到点自动恢复按钮路径）
static uint32_t g_btn_gate_ms  = 0;      // [v13.41] 到点关灯被发送闸门卡住的起始时刻
static uint32_t g_hz_wait_t0   = 0;      // [v13.41] 门开着但车没醒，开始记账等车的时刻"""))

# ── 5b) 到点关灯被闸门卡死 → 5 秒兜底，绝不把 busy 永久锁住 ────────────────
MAIN.append((
"""        if ((int32_t)(now - g_btn_end) >= 0) {              // 到点了，再按一下关掉
            uint8_t gate = mm_tx_gate_block();
            if (gate) { g_btn_block = gate; return; }       // 门锁着关不了：保留状态等解锁，别丢""",
"""        if ((int32_t)(now - g_btn_end) >= 0) {              // 到点了，再按一下关掉
            uint8_t gate = mm_tx_gate_block();
            if (gate) {
                // [v13.41] 原来这里直接 return —— 板子进了监听/免打扰模式后
                // 就永远卡在 RUN，g_btn_busy 永远 true，之后开任何门都不触发。
                // 现在最多等 5 秒就放手，宁可这次不关灯，也不能把整场锁死。
                g_btn_block = gate;
                if (g_btn_gate_ms == 0u) g_btn_gate_ms = now;
                if ((uint32_t)(now - g_btn_gate_ms) < 5000u) return;
                g_btn_gate_ms = 0u;
                g_btn_st   = HZB_IDLE;
                g_btn_busy = false;
                return;
            }
            g_btn_gate_ms = 0u;"""))

# ── 3) 捕获 0x3F5：不管什么状态都记时间戳 ─────────────────────────────────
MAIN.append((
"""        // [v13.35] 车的 hazard 位永远读（按钮路径要靠它判断认不认账）
        g_hz_car_hz = (uint8_t)((frame->data[0] >> 4) & 0x0Fu);""",
"""        // [v13.35] 车的 hazard 位永远读（按钮路径要靠它判断认不认账）
        g_hz_car_hz = (uint8_t)((frame->data[0] >> 4) & 0x0Fu);
        g_hz_car_ms = millis();                            // [v13.41] 新鲜度时间戳"""))

# ── 4) 新鲜度判定 + 只发真底片 ────────────────────────────────────────────
MAIN.append((
"""static bool hz_btn_send(uint32_t now, uint8_t down) {""",
"""// ── [v13.41] 车帧新鲜度：车睡后帧全停，粘滞值必须按超时清零 ────────────────
static uint8_t hz_car_hz_fresh(void) {
    if (g_hz_car_ms == 0u) return 0u;
    if ((uint32_t)(millis() - g_hz_car_ms) > HZ_3F5_STALE_MS) return 0u;   // 帧断了 = 当它没闪
    return g_hz_car_hz;
}

static bool hz_btn_3c2_fresh(uint32_t now) {
    return g_btn_3c2_ok && g_btn_3c2_ms != 0u &&
           (uint32_t)(now - g_btn_3c2_ms) <= HZ_TTL_MS;
}

static bool hz_btn_send(uint32_t now, uint8_t down) {"""))

MAIN.append((
"""    bool fresh = g_btn_3c2_ok && (uint32_t)(now - g_btn_3c2_ms) <= HZ_TTL_MS;
    if (fresh) {
        memcpy(f.data, g_btn_3c2, 8);                      // 抄车当下的 mux0，其余开关状态原样保留
    } else {                                               // 兜底：实车 mux0 常态帧
        f.data[0] = 0x00u; f.data[1] = 0x55u; f.data[2] = 0x55u; f.data[3] = 0x55u;
        f.data[4] = 0x00u; f.data[5] = 0x00u; f.data[6] = 0x55u; f.data[7] = 0x45u;
        g_btn_block = 9u;
    }""",
"""    // [v13.41] 只发真底片。车睡了底片就过期，此时拿硬编码拼凑帧去发，
    // 其余开关位跟车对不上，车不认 —— 宁可不发，也不制造垃圾帧。
    if (!hz_btn_3c2_fresh(now)) { g_btn_block = 4u; return false; }
    memcpy(f.data, g_btn_3c2, 8);                          // 抄车当下的 mux0，其余开关状态原样保留"""))

# ── 5) HZB_PRESS：底片不新鲜就等车醒 ─────────────────────────────────────
MAIN.append((
"""    if (g_btn_st == HZB_PRESS) {
        if ((int32_t)(now - g_btn_next) < 0) return;
        if (!hz_btn_send(now, 1u)) { g_btn_block = 6u; g_btn_st = HZB_FAIL; return; }""",
"""    if (g_btn_st == HZB_PRESS) {
        if ((int32_t)(now - g_btn_next) < 0) return;
        if (!hz_btn_3c2_fresh(now)) {                      // [v13.41] 车还没醒：等底片回来
            if ((uint32_t)(now - g_btn_t0) < HZ_BTN_WAITMS) return;
            g_btn_block = 4u; g_btn_st = HZB_FAIL; return;
        }
        if (!hz_btn_send(now, 1u)) { g_btn_block = 6u; g_btn_st = HZB_FAIL; return; }"""))

# ── 6) HZB_REL：松开帧失败也别硬撑 ───────────────────────────────────────
MAIN.append((
"""    if (g_btn_st == HZB_REL) {
        if ((int32_t)(now - g_btn_next) < 0) return;
        hz_btn_send(now, 0u);""",
"""    if (g_btn_st == HZB_REL) {
        if ((int32_t)(now - g_btn_next) < 0) return;
        if (!hz_btn_send(now, 0u)) { g_btn_block = 4u; g_btn_st = HZB_FAIL; return; }"""))

# ── 7) 粘滞值全部换成新鲜值 ───────────────────────────────────────────────
MAIN.append((
"""        if (g_hz_car_hz != 0u) {                           // 车认账了 → 交给它自己跑""",
"""        if (hz_car_hz_fresh() != 0u) {                     // [v13.41] 车认账了 → 交给它自己跑"""))

MAIN.append((
"""        if (g_hz_car_hz == 0u) {                           // 车不闪了？先怀疑丢帧，连续 800ms 才算被关""",
"""        if (hz_car_hz_fresh() == 0u) {                     // [v13.41] 车不闪了？先怀疑丢帧，连续 800ms 才算被关"""))

MAIN.append((
"""        if (g_hz_car_hz == 0u) {                            // 确认关掉了""",
"""        if (hz_car_hz_fresh() == 0u) {                      // [v13.41] 确认关掉了"""))

MAIN.append((
"""        if (g_hz_car_hz == 0u) { g_btn_st = HZB_IDLE; g_btn_busy = false; g_btn_block = 0u; return; }""",
"""        if (hz_car_hz_fresh() == 0u) { g_btn_st = HZB_IDLE; g_btn_busy = false; g_btn_block = 0u; return; }"""))

MAIN.append((
"""            g_hz_car_hz == 0u && (int32_t)(now - g_rv_next) >= 0) {""",
"""            hz_car_hz_fresh() == 0u && (int32_t)(now - g_rv_next) >= 0) {"""))

# ── 8) 失败 → 记冷却，到点自动恢复 ───────────────────────────────────────
MAIN.append((
"""            g_btn_use  = false;
            g_btn_block = 3u;""",
"""            g_btn_use    = false;                          // [v13.41] 先退，但 20 秒后自动恢复
            g_btn_cool_ms = now + HZ_BTN_COOL_MS;
            g_btn_block = 3u;"""))

MAIN.append((
"""        g_btn_use  = false;                  // 本次上电不再反复按按钮""",
"""        g_btn_use  = false;                  // 本次失败先退
        g_btn_cool_ms = millis() + HZ_BTN_COOL_MS;   // [v13.41] 20 秒后自动恢复，不再整场上电禁用"""))

MAIN.append((
"""void hz_btn_tick_pub(uint32_t now) {
    hz_handle_tick(now);
    hz_btn_tick(now);""",
"""void hz_btn_tick_pub(uint32_t now) {
    // [v13.41] 冷却到点自动恢复按钮路径：失败一次不再等于整场报废
    if (!g_btn_use && g_btn_cool_ms != 0u && (int32_t)(now - g_btn_cool_ms) >= 0) {
        g_btn_use     = true;
        g_btn_cool_ms = 0u;
        g_btn_block   = 0u;
        if ((g_hz_doors & 0x1Fu) != 0u) g_hz_armed = true;   // 门还开着就立刻再试一次
    }
    hz_handle_tick(now);
    hz_btn_tick(now);"""))

# ── 9) hz_tick：车没醒先记账等，别一开门就判死 ───────────────────────────
MAIN.append((
"""    if (!g_hz_armed || !any_open) return;
    if (g_hz_car_hz != 0u) return;                         // 车自己已经在闪，不叠
    if (g_btn_busy) return;                                // [v13.35] 按钮路径在处理""",
"""    if (!g_hz_armed || !any_open) return;
    if (hz_car_hz_fresh() != 0u) return;                   // [v13.41] 车自己已经在闪，不叠
    if (g_btn_busy) return;                                // [v13.35] 按钮路径在处理

    // [v13.41] 待命记账：门开了，但车还在睡（0x3C2 不来）。
    // 不立刻发帧，也不清武装；等车醒的那一刻再动手，最多等 8 秒。
    if (g_btn_use && !hz_btn_3c2_fresh(now)) {
        if (g_hz_wait_t0 == 0u) g_hz_wait_t0 = now;
        if ((uint32_t)(now - g_hz_wait_t0) < HZ_AWAKE_WAIT_MS) return;
    }
    g_hz_wait_t0 = 0u;"""))

# ── 10) 门关：清掉待命计时 ────────────────────────────────────────────────
MAIN.append((
"""        if (g_hz_was_open) {                               // [v13.40] 门刚全关 → 立刻收手
            g_hz_was_open = false;
            hz_req_stop(1u);
        }""",
"""        if (g_hz_was_open) {                               // [v13.40] 门刚全关 → 立刻收手
            g_hz_was_open = false;
            g_hz_wait_t0  = 0u;                            // [v13.41] 待命计时清零
            hz_req_stop(1u);
        }"""))

# ── 11) 读口：给页面看按钮路径是不是被禁了 ───────────────────────────────
MAIN.append((
"""uint8_t  hz_car_get(void)    { return g_hz_car_hz; }""",
"""uint8_t  hz_car_get(void)    { return g_hz_car_hz; }
uint8_t  hz_btn_use_get(void) { return g_btn_use ? 1u : 0u; }              // [v13.41]
uint8_t  hz_car_fresh_get(void) { return hz_car_hz_fresh(); }              // [v13.41]
uint32_t hz_3c2_age_get(void) { return g_btn_3c2_ok ? (uint32_t)(millis() - g_btn_3c2_ms) : 0xFFFFFFFFu; }"""))

WEB = []

WEB.append((
"""extern uint8_t  hz_car_get(void);""",
"""extern uint8_t  hz_car_get(void);
extern uint8_t  hz_btn_use_get(void);                     // [v13.41]
extern uint8_t  hz_car_fresh_get(void);
extern uint32_t hz_3c2_age_get(void);"""))

WEB.append((
r"""                j += "\"hz_age\":";   j += (int)hz_age_ms();    j += ',';""",
r"""                j += "\"hz_age\":";   j += (int)hz_age_ms();    j += ',';    
                j += "\"hz_btnuse\":"; j += (int)hz_btn_use_get();   j += ',';   // [v13.41]
                j += "\"hz_fresh\":";  j += (int)hz_car_fresh_get(); j += ',';   // [v13.41]
                j += "\"hz_awake\":";  j += (int)hz_3c2_age_get();   j += ',';   // [v13.41]"""))


if __name__ == "__main__":
    locate()
    patch("main.cpp", MAIN)
    if WEB:
        patch("web_dashboard.cpp", WEB)
    print("v13.41 patch applied ->", ROOT)
