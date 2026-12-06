#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.53：低速转向雾灯补光（App 的 fc 开关真正接上）

依据是 12-06 中午那份 18.6 秒录帧 tesla_can_20261206_124956.dump.txt
（53,318 帧 / 304 个 ID），逐帧对齐后三位各管一件事：

    0x3F5 byte0 低 4 位 / byte6 bit2-3(左) bit4-5(右)   ← 转向请求与闪灯两相
    0x3F5 byte5 bit0 = 左补光亮、bit1 = 右补光亮        ← 车自己的回显
    0x3E2 byte2  0x04 = 左补光位、0x10 = 右补光位       ← 写这条
    0x3E2 byte0  打左时 0x04→0x14（bit4 跟着起）
    0x3E3 byte0  打右时 0x04→0x14（bit4 起）

录帧里 0x3E2 正常节奏 171 ms 一帧，打灯期间出现 8 ms 的贴脸同值帧 ——
说明有别的东西跟着转向节拍在补发，盒子做的就是这件事。本版照它做：
读转向侧 → 低速 → 跟拍把同侧补光位按上去 → 松转向立刻撤掉。

前面的功能一律不动：雾灯（0x3E2 byte3 / 0x3E3 byte1）、急刹、双闪、
后备箱、前备箱全保持原样，只新增本文件里这几段。
"""
import os
import sys

ROOT = None


def locate():
    global ROOT
    base = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for cand in (os.path.join(base, "esp32", ".firmware"), base,
                 os.path.join(base, "firmware", "esp32", ".firmware")):
        if os.path.isfile(os.path.join(cand, "main.cpp")):
            ROOT = cand
            return
    raise SystemExit("main.cpp not found under %s" % base)


def patch(fn, pairs):
    p = os.path.join(ROOT, fn)
    s = open(p, encoding="utf-8").read()
    for i, (old, new) in enumerate(pairs):
        n = s.count(old)
        if n != 1:
            raise SystemExit("[%s] anchor %d matched %d:\n%s" % (fn, i, n, old[:200]))
        s = s.replace(old, new, 1)
    open(p, "w", encoding="utf-8", newline="\n").write(s)
    print("patched %s (%d)" % (fn, len(pairs)))


MAIN = []

# ── 1. 变量 ─────────────────────────────────────────────────────────────────
MAIN.append((
"""static uint32_t g_ess_n256  = 0u;
""",
"""static uint32_t g_ess_n256  = 0u;

// ── [v13.53] 低速转向雾灯补光（App: fc）──────────────────────────────────
// 录帧实证的位：0x3E2 byte2 0x04=左 0x10=右；0x3E3 byte0 0x10=右灯模块那一位；
// 0x3F5 byte5 bit0/bit1 是车自己的补光回显，拿它当「车认没认」的判据。
bool     g_fc_on   = false;       // App：低速转向雾灯补光
uint16_t g_fc_kph  = 35u;         // 低于这个车速才补光
static uint8_t  g_fc_side   = 0u; // 当前判定出的转向侧 0=无 1=左 2=右
static uint8_t  g_fc_echo   = 0u; // 0x3F5 byte5 同侧位（车回显亮没亮）
static uint8_t  g_fc_why    = 0u; // 0 正常 1 没转向 2 车速超门槛 3 没底片 4 没速度帧 5 发不出去
static uint32_t g_fc_tx     = 0u; // 已发帧数
static uint32_t g_fc_last   = 0u; // 上一次发送时刻
static uint8_t  g_fc_hold   = 0u; // 已经按上去过的侧（撤的时候要知道撤哪边）
static uint8_t  g_fc_live   = 0u; // 本次转向里有没有真的动过手
static uint32_t g_fc_clear_until = 0u;  // 关掉后留个收尾窗口，好把位撤回来
"""))

# ── 2. 逻辑本体：放在 fog_tick 之前（g_fog_base / g_hz_3f5 / send_on_bus 都已就位）
MAIN.append((
"""static void fog_tick(uint32_t now) {
""",
"""// ── [v13.53] 低速转向雾灯补光 ─────────────────────────────────────────────
// 判定转向侧：0x3F5 byte0 低 4 位是转向请求，byte6 bit2-3 左 / bit4-5 右 是闪灯两相。
// 录帧里三位同刻跳变，任一在就算这一侧在打灯；两边同时（双闪）不介入。
static uint8_t fc_side_of_3f5(uint32_t now) {
    if (!g_hz_3f5_ok || (uint32_t)(now - g_hz_3f5_ms) > 800u) return 0u;
    uint8_t b0 = g_hz_3f5[0];
    uint8_t b6 = g_hz_3f5[6];
    bool L = ((b0 & 0x03u) != 0u) || ((b6 & 0x0Cu) != 0u);
    bool R = ((b0 & 0x0Cu) != 0u) || ((b6 & 0x30u) != 0u);
    if (L && !R) return 1u;
    if (R && !L) return 2u;
    return 0u;
}

// 发一帧改过位的：0x3E2 是两侧共用的那条，byte2 换位就换侧。
// 0x3E3 只动 byte0 bit4（录帧里只在打右转时起），打左时完全不碰它。
static bool fc_send(uint8_t side, bool on) {
    bool any = false;
    if (g_fog_base[1].ok) {                            // 0x3E2
        FogBase *b = &g_fog_base[1];
        if (b->dlc >= 3u) {
            CanFrame f = {};
            f.id = b->id; f.ext = 0u; f.req = 0u; f.dlc = b->dlc;
            memcpy(f.data, b->data, b->dlc);
            f.data[2] &= (uint8_t)~0x14u;              // 先清两侧，别叠着发
            if (on && side != 0u) {
                f.data[2] |= (uint8_t)((side == 1u) ? 0x04u : 0x10u);
                if (side == 1u) f.data[0] |= 0x10u;    // 打左时 byte0 bit4 跟着起
                else            f.data[0] &= (uint8_t)~0x10u;
            } else {
                f.data[0] &= (uint8_t)~0x10u;
            }
            if (send_on_bus(b->bus, f)) { any = true; g_fc_tx++; }
        }
    }
    if (g_fog_base[0].ok && g_fog_base[0].dlc >= 1u) { // 0x3E3 byte0 bit4：只管右侧
        FogBase *b = &g_fog_base[0];
        bool need_set   = (on && side == 2u);
        bool need_clear = (!on && g_fc_hold == 2u);
        if (need_set || need_clear) {
            CanFrame f = {};
            f.id = b->id; f.ext = 0u; f.req = 0u; f.dlc = b->dlc;
            memcpy(f.data, b->data, b->dlc);
            if (need_set) f.data[0] |= 0x10u;
            else          f.data[0] &= (uint8_t)~0x10u;
            if (send_on_bus(b->bus, f)) { any = true; g_fc_tx++; }
        }
    }
    return any;
}

static void fc_tick(uint32_t now) {
    uint8_t side = g_fc_on ? fc_side_of_3f5(now) : 0u;

    // 车速门槛用 v13.52 那套多源车速。速度帧压根没进来时不再判速度 ——
    // 不能因为少一条帧就让整个功能一次都不动作（那是急刹那一版的教训）。
    bool spd_ok = (g_ess_spd_t != 0u) && ((uint32_t)(now - g_ess_spd_t) <= 2000u);
    bool slow   = !spd_ok || (g_ess_kph <= (float)g_fc_kph);

    if (g_fc_on) {
        if (side == 0u)        g_fc_why = 1u;
        else if (!slow)        g_fc_why = 2u;
        else if (!g_fog_base[1].ok) g_fc_why = 3u;
        else if (!spd_ok)      g_fc_why = 4u;
    }

    bool want = g_fc_on && side != 0u && slow && g_fog_base[1].ok;

    if (!want) {
        if (g_fc_live && g_fc_hold != 0u && g_fog_base[1].ok) {
            fc_send(g_fc_hold, false);                 // 撤掉上一次按上去的位
            g_fc_clear_until = now + 800u;
        }
        g_fc_live = 0u;
        g_fc_hold = 0u;
        g_fc_side = side;
        g_fc_echo = 0u;
        return;
    }

    // 换边了：先把旧那侧的位撤掉，再按新的
    if (g_fc_live && g_fc_hold != 0u && g_fc_hold != side) {
        fc_send(g_fc_hold, false);
        g_fc_hold = 0u;
    }
    g_fc_side = side;

    uint8_t bit = (side == 1u) ? 0x01u : 0x02u;
    g_fc_echo = (g_hz_3f5_ok && (g_hz_3f5[5] & bit) != 0u) ? 1u : 0u;

    // 车已经自己回显亮着，而且我们上一次动手已经过去 400 ms：停手，交给车锁存。
    // 盒子录帧里也是「按上去就收」，不是一直灌。
    if (g_fc_echo && g_fc_live && (uint32_t)(now - g_fc_last) > 400u) return;

    if ((uint32_t)(now - g_fc_last) < 150u) return;    // 自己别连撞，给车身模块留处理时间
    if (fc_send(side, true)) {
        g_fc_last = now;
        g_fc_hold = side;
        g_fc_live = 1u;
        if (g_fc_why != 4u) g_fc_why = 0u;             // 4 保留：速度帧没进来这件事要留在界面上
    } else {
        g_fc_why = 5u;
    }
}

static void fog_tick(uint32_t now) {
"""))

# ── 3. 主循环挂上去 ────────────────────────────────────────────────────────
MAIN.append((
"""    fog_tick(now);                             // [v13.42] 前雾灯间隔闪
""",
"""    fog_tick(now);                             // [v13.42] 前雾灯间隔闪
    fc_tick(now);                              // [v13.53] 低速转向雾灯补光
"""))

# ── 4. 发送白名单：补光也要能出去 ──────────────────────────────────────────
MAIN.append((
"""    if (g_ff_on || g_rf_on) return true;                    // 功能开着就放行
    return (int32_t)(millis() - g_fog_clear_until) < 0;     // 关了只留 1.5 秒收尾窗口""",
"""    if (g_ff_on || g_rf_on) return true;                    // 功能开着就放行
    if (g_fc_on) return true;                               // [v13.53] 转向补光同样要能出总线
    if ((int32_t)(millis() - g_fc_clear_until) < 0) return true;  // [v13.53] 撤位窗口
    return (int32_t)(millis() - g_fog_clear_until) < 0;     // 关了只留 1.5 秒收尾窗口"""))

# ── 5. 配置解析 ────────────────────────────────────────────────────────────
MAIN.append((
"""    int rg = hz_cfg_int(s, "rg", (int)g_rf_gap);
    if (rg < 1) rg = 1;
    if (rg > 9) rg = 9;
    g_rf_gap = (uint16_t)rg;""",
"""    int rg = hz_cfg_int(s, "rg", (int)g_rf_gap);
    if (rg < 1) rg = 1;
    if (rg > 9) rg = 9;
    g_rf_gap = (uint16_t)rg;
    // [v13.53] 低速转向雾灯补光：fc=开关，fk=车速门槛（App 已在下发 fc）
    g_fc_on = hz_cfg_int(s, "fc", g_fc_on ? 1 : 0) != 0;
    int fk = hz_cfg_int(s, "fk", (int)g_fc_kph);
    if (fk < 5)   fk = 5;
    if (fk > 120) fk = 120;
    g_fc_kph = (uint16_t)fk;"""))

# ── 6. 读口 ────────────────────────────────────────────────────────────────
MAIN.append((
"""uint8_t  fog_lowbeam_get(void) { return g_fog_lowbeam; }
""",
"""uint8_t  fog_lowbeam_get(void) { return g_fog_lowbeam; }
// ── [v13.53] 转向补光回执 ─────────────────────────────────────────────────
uint8_t  fc_on_get(void)   { return g_fc_on ? 1u : 0u; }
uint8_t  fc_side_get(void) { return g_fc_side; }      // 1 左 2 右 0 没转向
uint8_t  fc_echo_get(void) { return g_fc_echo; }      // 车回显同侧亮没亮
uint8_t  fc_why_get(void)  { return g_fc_why; }       // 没动作的原因码
uint32_t fc_tx_get(void)   { return g_fc_tx; }
uint16_t fc_kph_get(void)  { return g_fc_kph; }
"""))

locate()
patch("main.cpp", MAIN)

WEB = []

WEB.append((
"""extern uint8_t  fog_lowbeam_get(void);      // [v13.43] 发的时候近光位有没有读到""",
"""extern uint8_t  fog_lowbeam_get(void);      // [v13.43] 发的时候近光位有没有读到
extern uint8_t  fc_on_get(void);            // [v13.53] 低速转向补光
extern uint8_t  fc_side_get(void);
extern uint8_t  fc_echo_get(void);
extern uint8_t  fc_why_get(void);
extern uint32_t fc_tx_get(void);
extern uint16_t fc_kph_get(void);"""))

WEB.append((
"""    j += "\\"f3e2\\":";       j += (int)fog_e2_get();       j += ',';   // [v13.49] 车回的 0x3E2 后雾灯位""",
"""    j += "\\"f3e2\\":";       j += (int)fog_e2_get();       j += ',';   // [v13.49] 车回的 0x3E2 后雾灯位
    j += "\\"fc_on\\":";      j += (int)fc_on_get();        j += ',';   // [v13.53] 转向补光
    j += "\\"fc_side\\":";    j += (int)fc_side_get();      j += ',';   // 1 左 2 右 0 没转
    j += "\\"fc_echo\\":";    j += (int)fc_echo_get();      j += ',';   // 车回显亮没亮
    j += "\\"fc_why\\":";     j += (int)fc_why_get();       j += ',';   // 没动作的原因
    j += "\\"fc_tx\\":";      j += (int)fc_tx_get();        j += ',';
    j += "\\"fc_kph\\":";     j += (int)fc_kph_get();       j += ',';"""))

patch("web_dashboard.cpp", WEB)
print("v13.53 patch done")
