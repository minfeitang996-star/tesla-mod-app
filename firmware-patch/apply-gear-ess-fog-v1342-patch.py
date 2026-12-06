#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
v13.42 补丁（基于 v13.41 树）：急刹爆闪 + 前雾灯间隔闪

三项里两项有确凿信号依据，一项缺录帧：

1) 急刹爆闪（App 开关 bf / 闪几秒 bs）—— 已具备
   车速来自 0x257（g_state.vehicle_speed_kph，read-only）。
   判据：500ms 窗口内速度掉 >11kph（≈0.62g）且掉速前 ≥35kph。
   动作：走已验证的双闪请求调度 hz_req_start(dur, src=4)，和开门/倒车共用一套，
         不另发明注入路径，避免重蹈 v13.32 的同 ID 撞车。
   冷却：闪完 + 6 秒，且低速蠕行不触发（停车场挪车不会乱闪）。

2) 前雾灯间隔闪（App 开关 ff / 隔几秒 fg）—— 已定位信号位
   来自 2026-12-05 车内录帧 tr_fog5.txt：
     52.224s  0x3F5  byte4  0x80 → 0x84   （近光灯打开，bit2）
     57.845s  0x3F5  byte4  0x84 → 0xC4   （雾灯打开，bit6）
     之后 0x84 ↔ 0xC4 反复 10 次，70.563s 停在 0x84（雾灯灭）
   即：0x3F5 byte4 bit6 = 前雾灯。且只在大灯亮时生效（Tesla 逻辑：雾灯随近光）。
   动作：抄车当下 0x3F5 真帧 → 只改 byte4 bit6 → 跟随注入（车的帧过去 12ms 内不抢），
         亮 600ms 期间每 60ms 补一帧（车自己 100ms 一帧会把它覆盖），灭 gap 秒，
         循环。大灯没开时不动手，回报 block=6（App 一看就知道是先开大灯）。

3) 后雾灯间隔闪（App 开关 rf / 隔几秒 rg）—— 缺位，暂只收配置不动作
   那份录帧里 0x3F5 只有 byte4 bit6 一个灯位在动，说明当时只开过前雾灯。
   后雾灯（X051-39 尾灯总成内）由 VCRIGHT 侧驱动，位未知。
   本版把开关和秒数接进来存好、回报 rf=1，但不瞎置位——
   等一次「开后雾灯 10 秒」的录帧再补动作，宁可不动也不乱开。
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

# ── 1) 宏 ──────────────────────────────────────────────────────────────────
MAIN.append((
"""#define HZ_BTN_OFFTRIES  3u         // 关不掉最多重按几次""",
"""#define HZ_BTN_OFFTRIES  3u         // 关不掉最多重按几次

// ── [v13.42] 急刹爆闪 ──────────────────────────────────────────────────────
#define ESS_WIN_MS       500u       // 判速窗口（两个采样点间隔）
#define ESS_DROP_KPH     11.0f      // 窗口内掉速超过这个数才算急刹（≈0.62g）
#define ESS_MIN_KPH      35.0f      // 掉速前的速度下限，低速挪车不算
#define ESS_COOL_MS      6000u      // 闪完再等 6 秒才接下一次

// ── [v13.42] 雾灯间隔闪 ────────────────────────────────────────────────────
#define FOG_LIT_MS       600u       // 亮 0.6 秒
#define FOG_REFRESH_MS   60u        // 亮着时每 60ms 补一帧（车自己 100ms 一帧会覆盖）
#define FOG_BIT_FRONT    0x40u      // 0x3F5 byte4 bit6 = 前雾灯（tr_fog5 录帧实证）
#define FOG_BIT_LOWBEAM  0x04u      // 0x3F5 byte4 bit2 = 近光灯（雾灯只在大灯亮时生效）"""))

# ── 2) 状态变量 ────────────────────────────────────────────────────────────
MAIN.append((
"""static uint32_t g_hz_wait_t0   = 0;      // [v13.41] 门开着但车没醒，开始记账等车的时刻""",
"""static uint32_t g_hz_wait_t0   = 0;      // [v13.41] 门开着但车没醒，开始记账等车的时刻

// ── [v13.42] 急刹爆闪 ──────────────────────────────────────────────────────
bool     g_ess_on     = false;           // App：急刹爆闪（bf）
uint16_t g_ess_s      = 6u;              // 闪几秒（bs）
static float    g_ess_v0   = 0.0f;       // 窗口起点速度
static uint32_t g_ess_t0   = 0;          // 窗口起点时刻
static uint32_t g_ess_cool = 0;          // 冷却到期时刻
static uint32_t g_ess_n    = 0;          // 触发次数（回执）
static float    g_ess_dv   = 0.0f;       // 最近一次掉速（回执，看阈值准不准）

// ── [v13.42] 雾灯间隔闪 ────────────────────────────────────────────────────
bool     g_ff_on      = false;           // App：前雾灯间隔闪（ff）
uint16_t g_ff_gap     = 2u;              // 隔几秒（fg）
bool     g_rf_on      = false;           // App：后雾灯间隔闪（rf）——本版只存不动作
uint16_t g_rf_gap     = 2u;              // 隔几秒（rg）
static bool     g_fog_lit    = false;    // 当前是否处于「亮」
static uint32_t g_fog_next   = 0;        // 下一次补帧/切换的时刻
static uint32_t g_fog_lit_t0 = 0;        // 本次亮的起点
static uint32_t g_ff_cnt     = 0;        // 前雾灯闪了几轮（回执）
static uint32_t g_rf_cnt     = 0;        // 后雾灯（未接线，恒 0）
static uint8_t  g_fog_block  = 0;        // 0 正常 4 车没醒/底片过期 5 发不出去 6 大灯没开"""))

# ── 3) 急刹 + 雾灯 状态机（放在 hz_req_start/hz_send 之后，倒车之前）────────
MAIN.append((
"""// ── [v13.36] 倒车闪灯：挂 R 触发，退出 R 收手 ────────────────────────────────""",
"""// ── [v13.42] 急刹爆闪：0x257 掉速判急刹 → 走双闪调度 ────────────────────────
// 不自己发帧：复用 hz_req_start（src=4），按钮路径/注入路径/失败冷却全都蹭现成的，
// 这样 v13.32 那类同 ID 撞车不会再犯一次。
static void ess_tick(uint32_t now) {
    if (!g_ess_on) { g_ess_t0 = 0u; return; }
    if (g_state.last_speed_tick_ms == 0u ||
        (uint32_t)(now - g_state.last_speed_tick_ms) > 1500u) { g_ess_t0 = 0u; return; }
    float v = g_state.vehicle_speed_kph;
    if (v < 0.0f || v > 260.0f) { g_ess_t0 = 0u; return; }   // SNA/无效值不参与
    if (g_ess_t0 == 0u) { g_ess_t0 = now; g_ess_v0 = v; return; }
    if ((uint32_t)(now - g_ess_t0) < ESS_WIN_MS) return;

    float prev = g_ess_v0;
    float dv   = prev - v;
    g_ess_t0  = now;
    g_ess_v0  = v;
    g_ess_dv  = dv;
    if (dv < ESS_DROP_KPH) return;
    if (prev < ESS_MIN_KPH) return;
    if ((int32_t)(now - g_ess_cool) < 0) return;

    uint32_t dur = (uint32_t)g_ess_s * 1000u;
    if (hz_req_start(dur, 4u)) {
        g_ess_cool = now + dur + ESS_COOL_MS;
        g_ess_n++;
    }
}

// ── [v13.42] 雾灯间隔闪：抄 0x3F5 真帧，只改 byte4 的雾灯位，跟随注入 ──────
static bool fog_tx(uint32_t now, uint8_t on) {
    if (!g_hz_3f5_ok || (uint32_t)(now - g_hz_3f5_ms) > 3000u) { g_fog_block = 4u; return false; }
    if ((uint32_t)(now - g_hz_3f5_ms) < HZ_BTN_GUARD_MS) return false;      // 车刚发过，别撞
    if ((g_hz_3f5[4] & FOG_BIT_LOWBEAM) == 0u) { g_fog_block = 6u; return false; }  // 大灯没开
    CanFrame f = {};
    f.id = HZ_ID; f.ext = 0; f.req = 0; f.dlc = 8;
    memcpy(f.data, g_hz_3f5, 8);
    if (on) f.data[4] |= FOG_BIT_FRONT;
    else    f.data[4] &= (uint8_t)~FOG_BIT_FRONT;
    if (g_hz_active || g_btn_busy) f.data[0] |= 0x10u;   // 双闪正闪时把它的相位位保住
    if (!send_on_bus(g_hz_3f5_bus, f)) { g_fog_block = 5u; return false; }
    g_fog_block = 0u;
    return true;
}

static void fog_tick(uint32_t now) {
    if (!g_ff_on && !g_rf_on) {
        if (g_fog_lit) { fog_tx(now, 0u); g_fog_lit = false; }
        g_fog_next = now; g_fog_lit_t0 = 0u; g_fog_block = 0u;
        return;
    }
    // 本版只有前雾灯有位可用；后雾灯开关只记账不驱动
    if (!g_ff_on) {
        if (g_fog_lit) { fog_tx(now, 0u); g_fog_lit = false; }
        g_fog_next = now; g_fog_lit_t0 = 0u;
        return;
    }
    uint32_t gap = (uint32_t)g_ff_gap * 1000u;
    if (g_fog_lit) {
        if ((uint32_t)(now - g_fog_lit_t0) >= FOG_LIT_MS) {
            fog_tx(now, 0u);
            g_fog_lit  = false;
            g_fog_next = now + gap;
        } else if ((int32_t)(now - g_fog_next) >= 0) {
            if (fog_tx(now, 1u)) g_fog_next = now + FOG_REFRESH_MS;
        }
    } else if ((int32_t)(now - g_fog_next) >= 0) {
        if (fog_tx(now, 1u)) {
            g_fog_lit    = true;
            g_fog_lit_t0 = now;
            g_fog_next   = now + FOG_REFRESH_MS;
            g_ff_cnt++;
        } else {
            g_fog_next = now + 300u;             // 车没醒/大灯没开：300ms 后再看，不空转
        }
    }
}

// ── [v13.36] 倒车闪灯：挂 R 触发，退出 R 收手 ────────────────────────────────"""))

# ── 4) 配置解析 ────────────────────────────────────────────────────────────
MAIN.append((
"""    if (rs > 120) rs = 120;
    g_rv_sec = (uint16_t)rs;
}""",
"""    if (rs > 120) rs = 120;
    g_rv_sec = (uint16_t)rs;
    // [v13.42] 急刹爆闪
    g_ess_on = hz_cfg_int(s, "bf", g_ess_on ? 1 : 0) != 0;
    int bs = hz_cfg_int(s, "bs", (int)g_ess_s);
    if (bs < 2)  bs = 2;
    if (bs > 30) bs = 30;
    g_ess_s = (uint16_t)bs;
    // [v13.42] 雾灯间隔闪
    g_ff_on = hz_cfg_int(s, "ff", g_ff_on ? 1 : 0) != 0;
    int fg = hz_cfg_int(s, "fg", (int)g_ff_gap);
    if (fg < 1) fg = 1;
    if (fg > 9) fg = 9;
    g_ff_gap = (uint16_t)fg;
    g_rf_on = hz_cfg_int(s, "rf", g_rf_on ? 1 : 0) != 0;
    int rg = hz_cfg_int(s, "rg", (int)g_rf_gap);
    if (rg < 1) rg = 1;
    if (rg > 9) rg = 9;
    g_rf_gap = (uint16_t)rg;
}"""))

# ── 5) 读口 ────────────────────────────────────────────────────────────────
MAIN.append((
"""uint8_t  hz_src_get(void)      { return g_hz_src; }""",
"""uint8_t  hz_src_get(void)      { return g_hz_src; }

// ── [v13.42] 急刹 / 雾灯 回执 ──────────────────────────────────────────────
uint8_t  ess_on_get(void)      { return g_ess_on ? 1u : 0u; }
uint32_t ess_cnt_get(void)     { return g_ess_n; }
int      ess_dv_get(void)      { return (int)(g_ess_dv + 0.5f); }   // 最近一次掉速 kph
uint8_t  fog_block_get(void)   { return g_fog_block; }
uint8_t  ff_on_get(void)       { return g_ff_on ? 1u : 0u; }
uint8_t  rf_on_get(void)       { return g_rf_on ? 1u : 0u; }        // 已开但本版不驱动
uint32_t ff_cnt_get(void)      { return g_ff_cnt; }"""))

# ── 6) loop 挂载 ───────────────────────────────────────────────────────────
MAIN.append((
"""    tr_tick_gear(now);                         // [v13.40] 开后备箱（0x3B3）""",
"""    tr_tick_gear(now);                         // [v13.40] 开后备箱（0x3B3）
    ess_tick(now);                             // [v13.42] 急刹爆闪
    fog_tick(now);                             // [v13.42] 前雾灯间隔闪"""))


WEB = []

# ── 7a) extern 声明（web_dashboard.cpp 是另一个编译单元）─────────────────────
WEB.append((
"""extern uint32_t hz_3c2_age_get(void);""",
"""extern uint32_t hz_3c2_age_get(void);
extern uint8_t  ess_on_get(void);                          // [v13.42]
extern uint32_t ess_cnt_get(void);
extern int      ess_dv_get(void);
extern uint8_t  fog_block_get(void);
extern uint32_t ff_cnt_get(void);"""))

# ── 7b) 网页 JSON 回执 ─────────────────────────────────────────────────────
WEB.append((
r"""                j += "\"hz_awake\":";  j += (int)hz_3c2_age_get();   j += ',';   // [v13.41]""",
r"""                j += "\"hz_awake\":";  j += (int)hz_3c2_age_get();   j += ',';   // [v13.41]
                j += "\"ess_on\":";    j += (int)ess_on_get();       j += ',';   // [v13.42]
                j += "\"ess_n\":";     j += (int)ess_cnt_get();      j += ',';   // [v13.42]
                j += "\"ess_dv\":";    j += (int)ess_dv_get();       j += ',';   // [v13.42]
                j += "\"fog_blk\":";   j += (int)fog_block_get();    j += ',';   // [v13.42]
                j += "\"ff_n\":";      j += (int)ff_cnt_get();       j += ',';   // [v13.42]"""))


if __name__ == "__main__":
    locate()
    patch("main.cpp", MAIN)
    try:
        patch("web_dashboard.cpp", WEB)
    except SystemExit as e:
        print("WEB skip:", e)
    print("v13.42 done")
