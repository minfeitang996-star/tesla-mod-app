#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.29 腰托：把「按住」改成「点按」，照真人手按的波形

依据（新抓包 tesla_can_20261205_143821，157,756 帧 / 69.6 秒 / 278 个 ID）：
    人手按腰托时，0x3C2 byte3 从 0x55 变 0x95，只维持约 200ms（两个 mux0 周期）
    就回 0x55，隔约 300ms 再按下一下。整段里 278 个 ID 只有 0x3C2 在变。

    对照九版实车：
      v13.27 按住 1.2 秒 -> 只有一声「滴答」（继电器吸合，没建压）
      v13.28 按住 10 秒  -> 一声都没有（长按被判成无效输入）

    所以车的逻辑是「一次短按 = 走一格」，不是「按住一直充」。
    ENHAUTO 6.11 的 Seat Massage 也是这个原理（气囊反复充放，停下后腰托
    要几分钟才一格一格回到原位 —— 正好证明是按一次走一格）。

这一版只改波形，别的一个字不动：
    按住 200ms（每 100ms 补一帧）-> 松 300ms -> 再按下一下
    扫位：12 组各点 5 下，约 40 秒扫完（原来 12 组 × 10 秒 = 2 分 10 秒）
    新增「点按按摩」：外(充气) / 内(放气) / 交替（充充放），默认 15 下
    旧的四向循环引擎 MM_TAP_HOLD_MS 800 -> 200、GAP 350 -> 300，同样改成点按
"""

import os
import sys


def N(s):
    """统一换行，避免 .py 被存成 CRLF 导致锚点匹配不上。"""
    return s.replace("\r\n", "\n")


def read(path):
    with open(path, "r", encoding="utf-8", newline="") as f:
        return f.read()


def write(path, text):
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def one(text, old, new, path):
    old = N(old)
    new = N(new)
    n = text.count(old)
    if n != 1:
        raise SystemExit("anchor hit %d times (expect 1): %r @ %s" % (n, old[:70], path))
    return text.replace(old, new, 1)


# ── main.cpp ────────────────────────────────────────────────────────────────

OLD_SW = '''// ── [v13.28] 0x3C2 全字段自动扫位 + 单组长按 ─────────────────────────────────
// v13.27 实车第一次有物理响应：第 2、3 组附近「滴答」一声，但 1.2 秒太短，
// 泵刚吸合就被松开，没等建压。这一版只把时间拉长，位置和接线一个字都不动。
//
// 按住阶段每 SW_DENSE_MS 补发一帧「按下」，等于一直按着实体键不松手。
// SW_DENSE_MS 必须大于 mm_capture 的 150ms 保护窗，否则底片就刷不进来了。
#define SW_PRESS_MS  10000u     // 全扫：每组按住 10 秒
#define SW_GAP_MS      800u     // 组与组之间松开 0.8 秒
#define SW_DENSE_MS    200u     // 按住期间 5Hz 补发
#define SW_GROUPS       12u
#define SW_HOLD_DEF  10000u     // 单组长按默认 10 秒
static bool     g_sw_on     = false;
static uint8_t  g_sw_idx    = 0u;      // 当前第几组 0..11
static uint8_t  g_sw_stage  = 0u;      // 0=起手 1=按住 2=松开间隔
static uint8_t  g_sw_single = 0u;      // 1 = 单组模式，按完就停
static uint32_t g_sw_end    = 0u;
static uint32_t g_sw_next   = 0u;
static uint32_t g_sw_cnt    = 0u;      // 已经按过几组
static uint32_t g_sw_cur    = SW_PRESS_MS;   // 这一组要按住多久
static uint32_t g_sw_hold   = SW_HOLD_DEF;   // 单组模式的时长
static const uint8_t SW_BYTE[SW_GROUPS]  = {1,1,1,1, 2,2,2,2, 3,3,3,3};
static const uint8_t SW_SHIFT[SW_GROUPS] = {0,2,4,6, 0,2,4,6, 0,2,4,6};

void sw_start(void) {
    if (!g_mm_m0_ok) return;          // 还没收到车的真帧，先别动
    g_sw_on     = true;
    g_sw_single = 0u;
    g_sw_cur    = SW_PRESS_MS;
    g_sw_idx    = 0u;
    g_sw_stage  = 0u;
    g_sw_cnt    = 0u;
    g_sw_end    = millis();
}

// [v13.28] 只按住某一组，按住 ms 毫秒后自己松开
void sw_hold_start(uint8_t idx, uint32_t ms) {
    if (!g_mm_m0_ok) return;
    if (idx >= SW_GROUPS) idx = 0u;
    if (ms < 1000u)  ms = 1000u;
    if (ms > 30000u) ms = 30000u;
    g_sw_on     = true;
    g_sw_single = 1u;
    g_sw_cur    = ms;
    g_sw_idx    = idx;
    g_sw_stage  = 0u;
    g_sw_cnt    = 0u;
    g_sw_end    = millis();
}

void sw_set_hold_ms(uint32_t ms) {
    if (ms < 1000u)  ms = 1000u;
    if (ms > 30000u) ms = 30000u;
    g_sw_hold = ms;
}

void sw_stop(void) {
    if (g_sw_on && g_sw_stage == 1u)
        mm_send_at(SW_BYTE[g_sw_idx], SW_SHIFT[g_sw_idx], 1u);   // 手抬起来
    g_sw_on    = false;
    g_sw_stage = 0u;
}

uint8_t  sw_on_get(void)     { return g_sw_on ? 1u : 0u; }
uint8_t  sw_idx_get(void)    { return g_sw_idx; }
uint8_t  sw_single_get(void) { return g_sw_single; }
uint32_t sw_cnt_get(void)    { return g_sw_cnt; }
uint32_t sw_hold_get(void)   { return g_sw_hold; }

uint32_t sw_left_get(void) {          // 这一组还剩几秒
    if (!g_sw_on || g_sw_stage != 1u) return 0u;
    int32_t d = (int32_t)(g_sw_end - millis());
    if (d <= 0) return 0u;
    return (uint32_t)((d + 999) / 1000);
}

void sw_tick(uint32_t now) {
    if (!g_sw_on) return;
    if (mm_tx_gate_block() != 0u) { g_sw_on = false; g_sw_stage = 0u; return; }  // 只读/OTA 时不发

    if (g_sw_stage == 1u) {                                  // 按住阶段：贴车真帧，5Hz 补发
        if ((int32_t)(now - g_sw_next) >= 0) {
            mm_send_at(SW_BYTE[g_sw_idx], SW_SHIFT[g_sw_idx], 2u);
            g_sw_next = now + SW_DENSE_MS;
        }
        if ((int32_t)(now - g_sw_end) < 0) return;
        mm_send_at(SW_BYTE[g_sw_idx], SW_SHIFT[g_sw_idx], 1u);   // 松开一帧
        if (g_sw_single) { g_sw_on = false; g_sw_stage = 0u; return; }  // 单组模式到此为止
        g_sw_stage = 2u;
        g_sw_end   = now + SW_GAP_MS;
        return;
    }

    if (g_sw_stage == 2u) {                                   // 组间间隔
        if ((int32_t)(now - g_sw_end) < 0) return;
        g_sw_idx++;
        if (g_sw_idx >= SW_GROUPS) { g_sw_on = false; g_sw_stage = 0u; return; }
        g_sw_stage = 0u;
    }

    mm_send_at(SW_BYTE[g_sw_idx], SW_SHIFT[g_sw_idx], 2u);     // 起手第一帧
    g_sw_next  = now + SW_DENSE_MS;
    g_sw_stage = 1u;
    g_sw_end   = now + g_sw_cur;
    g_sw_cnt++;
}
'''

NEW_SW = '''// ── [v13.29] 0x3C2 点按引擎：照真人手按的波形 ───────────────────────────────
// 抓包实证（tesla_can_20261205_143821，157,756 帧 / 69.6 秒 / 278 个 ID）：
//   人手按腰托时，byte3 从 0x55 变 0x95，只维持约 200ms（两个 mux0 周期）就回 0x55，
//   隔约 300ms 再按下一下；整段里 278 个 ID 只有 0x3C2 在变。
//   对照实车：v13.27 按 1.2 秒只有一声「滴答」（吸合没建压），
//             v13.28 按 10 秒一声都没有（长按被判成无效输入）。
//   → 车的逻辑是「一次短按 = 走一格」，不是「按住一直充」。
//
// 波形：按住 200ms（每 100ms 补一帧）→ 松 300ms → 再按下一下。
// 帧内容、底片、接线一个字都不动。
#define TAP_PRESS_MS     200u     // 一下按住 200ms（与真人抓包一致）
#define TAP_GAP_MS       300u     // 松手停 300ms
#define TAP_DENSE_MS     100u     // 按住期间每 100ms 补一帧
#define SW_GROUPS         12u
#define SW_TAPS_GROUP      5u     // 扫位：每组点 5 下
#define SW_TAPS_DEF       15u     // 点按按摩：默认 15 下
#define SW_GROUP_GAP_MS  800u     // 扫位：组与组之间停 0.8 秒
#define SW_IDX_OUT        11u     // byte3 外 = 充气
#define SW_IDX_IN         10u     // byte3 内 = 放气

enum { SW_MODE_SWEEP = 0, SW_MODE_SINGLE = 1, SW_MODE_MM = 2 };

static bool     g_sw_on    = false;
static uint8_t  g_sw_mode  = SW_MODE_SWEEP;  // 0=扫位 1=单组点按 2=点按按摩
static uint8_t  g_sw_dir   = 0u;             // 按摩方向 0=外(充气) 1=内(放气) 2=交替
static uint8_t  g_sw_sel   = 2u;             // 网页上一次选的方向，默认交替
static uint8_t  g_sw_idx   = 0u;             // 当前第几组 0..11
static uint8_t  g_sw_stage = 0u;             // 0=起手 1=按住 2=松手间隙 3=组间间隔
static uint32_t g_sw_end   = 0u;
static uint32_t g_sw_next  = 0u;
static uint32_t g_sw_cnt   = 0u;             // 已点：扫位=组数，点按=下数
static uint16_t g_sw_gn    = 0u;             // 本组已点几下（扫位用）
static uint16_t g_sw_taps  = SW_TAPS_DEF;    // 本轮总共点几下
static uint16_t g_sw_done  = 0u;             // 本轮已点几下
static const uint8_t SW_BYTE[SW_GROUPS]  = {1,1,1,1, 2,2,2,2, 3,3,3,3};
static const uint8_t SW_SHIFT[SW_GROUPS] = {0,2,4,6, 0,2,4,6, 0,2,4,6};

// 交替按摩：充、充、放 —— 先把气顶起来，再放一次，循环
static uint8_t sw_dir_idx(uint8_t dir, uint16_t done) {
    if (dir == 0u) return SW_IDX_OUT;
    if (dir == 1u) return SW_IDX_IN;
    return (uint8_t)(((done % 3u) == 2u) ? SW_IDX_IN : SW_IDX_OUT);
}

static void sw_reset(uint8_t mode, uint8_t idx, uint8_t dir, uint16_t taps) {
    g_sw_on    = true;
    g_sw_mode  = mode;
    g_sw_dir   = dir;
    g_sw_idx   = idx;
    g_sw_taps  = taps;
    g_sw_done  = 0u;
    g_sw_gn    = 0u;
    g_sw_cnt   = 0u;
    g_sw_stage = 0u;
    g_sw_end   = millis();
}

void sw_start(void) {                       // 扫位：12 组，每组点 SW_TAPS_GROUP 下
    if (!g_mm_m0_ok) return;                // 还没收到车的真帧，先别动
    sw_reset(SW_MODE_SWEEP, 0u, 0u, 0u);
}

// [v13.29] 点按按摩：dir 0=外(充气) 1=内(放气) 2=交替，taps 一共点几下
void sw_tap_start(uint8_t dir, uint16_t taps) {
    if (!g_mm_m0_ok) return;
    if (dir > 2u) dir = 0u;
    if (taps < 1u)   taps = 1u;
    if (taps > 200u) taps = 200u;
    g_sw_sel = dir;
    sw_reset(SW_MODE_MM, sw_dir_idx(dir, 0u), dir, taps);
}

// [v13.29] 单组点按（诊断用）：只点某一组 taps 下
void sw_one_start(uint8_t idx, uint16_t taps) {
    if (!g_mm_m0_ok) return;
    if (idx >= SW_GROUPS) idx = 0u;
    if (taps < 1u)   taps = 1u;
    if (taps > 200u) taps = 200u;
    sw_reset(SW_MODE_SINGLE, idx, 0u, taps);
}

void sw_dir_sel_set(uint8_t d) { if (d > 2u) d = 2u; g_sw_sel = d; }

void sw_stop(void) {
    if (g_sw_on && g_sw_stage == 1u)
        mm_send_at(SW_BYTE[g_sw_idx], SW_SHIFT[g_sw_idx], 1u);   // 手抬起来
    g_sw_on    = false;
    g_sw_stage = 0u;
}

uint8_t  sw_on_get(void)   { return g_sw_on ? 1u : 0u; }
uint8_t  sw_idx_get(void)  { return g_sw_idx; }
uint8_t  sw_mode_get(void) { return g_sw_mode; }
uint8_t  sw_dir_get(void)  { return g_sw_dir; }
uint8_t  sw_sel_get(void)  { return g_sw_sel; }
uint32_t sw_cnt_get(void)  { return g_sw_cnt; }
uint32_t sw_taps_get(void) { return g_sw_taps; }

uint32_t sw_left_get(void) {                 // 点按模式还剩几下
    if (!g_sw_on || g_sw_mode == SW_MODE_SWEEP) return 0u;
    return (g_sw_taps > g_sw_done) ? (uint32_t)(g_sw_taps - g_sw_done) : 0u;
}

void sw_tick(uint32_t now) {
    if (!g_sw_on) return;
    if (mm_tx_gate_block() != 0u) { g_sw_on = false; g_sw_stage = 0u; return; }  // 只读/OTA 时不发

    if (g_sw_stage == 1u) {                                  // 按住 200ms，每 100ms 补一帧
        if ((int32_t)(now - g_sw_end) < 0) {
            if ((int32_t)(now - g_sw_next) >= 0) {
                mm_send_at(SW_BYTE[g_sw_idx], SW_SHIFT[g_sw_idx], 2u);
                g_sw_next = now + TAP_DENSE_MS;
            }
            return;
        }
        mm_send_at(SW_BYTE[g_sw_idx], SW_SHIFT[g_sw_idx], 1u);   // 松手一帧
        g_sw_done++;
        g_sw_gn++;
        g_sw_cnt = (g_sw_mode == SW_MODE_SWEEP) ? (uint32_t)(g_sw_idx + 1u) : (uint32_t)g_sw_done;
        if (g_sw_mode == SW_MODE_SWEEP) {
            if (g_sw_gn >= SW_TAPS_GROUP) {                  // 本组点够，停一下换下一组
                g_sw_stage = 3u;
                g_sw_end   = now + SW_GROUP_GAP_MS;
                return;
            }
        } else if (g_sw_done >= g_sw_taps) {                 // 点够了收工
            g_sw_on = false; g_sw_stage = 0u; return;
        }
        g_sw_stage = 2u;
        g_sw_end   = now + TAP_GAP_MS;
        return;
    }

    if (g_sw_stage == 2u) {                                  // 松手间隙
        if ((int32_t)(now - g_sw_end) < 0) return;
        if (g_sw_mode == SW_MODE_MM) g_sw_idx = sw_dir_idx(g_sw_dir, g_sw_done);
        g_sw_stage = 0u;
    }

    if (g_sw_stage == 3u) {                                  // 组间间隔（扫位）
        if ((int32_t)(now - g_sw_end) < 0) return;
        g_sw_idx++;
        g_sw_gn = 0u;
        if (g_sw_idx >= SW_GROUPS) { g_sw_on = false; g_sw_stage = 0u; return; }
        g_sw_stage = 0u;
    }

    mm_send_at(SW_BYTE[g_sw_idx], SW_SHIFT[g_sw_idx], 2u);   // 起手第一帧
    g_sw_next  = now + TAP_DENSE_MS;
    g_sw_stage = 1u;
    g_sw_end   = now + TAP_PRESS_MS;
}
'''


def patch_main(root):
    path = os.path.join(root, "esp32", ".firmware", "main.cpp")
    t = read(path)
    t = one(t, OLD_SW, NEW_SW, path)

    # 旧的四向循环引擎（v13.19 那条路）也改成点按：800/350 -> 200/300
    t = one(t,
        '''#define MM_TAP_HOLD_MS     800u      // [v13.20] 真人一下约 0.7-0.9s
#define MM_TAP_GAP_MS      350u      // [v13.20] 松手歇一下''',
        '''#define MM_TAP_HOLD_MS     200u      // [v13.29] 真人一下只按 200ms（抓包实测）
#define MM_TAP_GAP_MS      300u      // [v13.29] 松手 300ms 再来一下''',
        path)

    write(path, t)
    print("main.cpp OK")


def patch_web(root):
    path = os.path.join(root, "esp32", ".firmware", "web_dashboard.cpp")
    t = read(path)

    # 1) 状态 JSON：sw_single -> sw_mode / sw_dir / sw_taps
    t = one(t,
        '''                extern uint8_t  sw_single_get(void);
                extern uint32_t sw_left_get(void);
                j += "\\"sw_single\\":"; j += (int)sw_single_get(); j += ',';
                j += "\\"sw_left\\":";   j += (int)sw_left_get();   j += ',';''',
        '''                extern uint8_t  sw_mode_get(void);
                extern uint8_t  sw_dir_get(void);
                extern uint32_t sw_taps_get(void);
                extern uint32_t sw_left_get(void);
                j += "\\"sw_mode\\":"; j += (int)sw_mode_get(); j += ',';
                j += "\\"sw_dir\\":";  j += (int)sw_dir_get();  j += ',';
                j += "\\"sw_taps\\":"; j += (int)sw_taps_get(); j += ',';
                j += "\\"sw_left\\":"; j += (int)sw_left_get(); j += ',';''',
        path)

    # 2) 命令：hold / hold_sec -> tap / tap_dir / tap_one
    t = one(t,
        '''    } else if (cmd.is("hold")) {
        // [v13.28] 单组长按：value = 组号 1..12，按住时长用上次 hold_sec 设的（默认 10 秒）
        int g = 0;
        if (cmd.integer(&g) && g >= 1 && g <= 12) {
            extern void sw_hold_start(uint8_t idx, uint32_t ms);
            extern uint32_t sw_hold_get(void);
            sw_hold_start((uint8_t)(g - 1), sw_hold_get());
            Serial.printf("[Web] single hold group %d\\n", g);
        }
    } else if (cmd.is("hold_sec")) {
        int sec = 0;
        if (cmd.integer(&sec) && sec >= 1 && sec <= 30) {
            extern void sw_set_hold_ms(uint32_t ms);
            sw_set_hold_ms((uint32_t)sec * 1000u);
            Serial.printf("[Web] hold sec %d\\n", sec);
        }
    } else if (cmd.is("sweep")) {''',
        '''    } else if (cmd.is("tap")) {
        // [v13.29] 点按按摩：value = 次数 1..200，方向取上次 tap_dir 选的（默认交替）
        int n = 0;
        if (cmd.integer(&n) && n >= 1 && n <= 200) {
            extern void sw_tap_start(uint8_t dir, uint16_t taps);
            extern uint8_t sw_sel_get(void);
            sw_tap_start(sw_sel_get(), (uint16_t)n);
            Serial.printf("[Web] tap %d dir %d\\n", n, (int)sw_sel_get());
        }
    } else if (cmd.is("tap_dir")) {
        // [v13.29] 0=外(充气) 1=内(放气) 2=交替
        int d = 0;
        if (cmd.integer(&d) && d >= 0 && d <= 2) {
            extern void sw_dir_sel_set(uint8_t d2);
            sw_dir_sel_set((uint8_t)d);
            Serial.printf("[Web] tap dir %d\\n", d);
        }
    } else if (cmd.is("tap_one")) {
        // [v13.29] 单组点按：value = 组号 1..12，点 5 下
        int g = 0;
        if (cmd.integer(&g) && g >= 1 && g <= 12) {
            extern void sw_one_start(uint8_t idx, uint16_t taps);
            sw_one_start((uint8_t)(g - 1), 5u);
            Serial.printf("[Web] tap one group %d\\n", g);
        }
    } else if (cmd.is("sweep")) {''',
        path)

    # 3) 页面：单组长按 -> 点按按摩
    t = one(t,
        '''<div class="lbl">单组长按（一次只按一组，10 秒建压）</div>
<div class="row">
<select id="hs" style="flex:1;background:#1b2330;color:#dfe7f3;border:1px solid #2c3a52;border-radius:9px;padding:9px;font-size:14px">
<option value="1">1 byte1 组0</option><option value="2">2 byte1 组1</option>
<option value="3">3 byte1 组2</option><option value="4">4 byte1 组3</option>
<option value="5">5 byte2 组0</option><option value="6">6 byte2 组1</option>
<option value="7">7 byte2 组2</option><option value="8">8 byte2 组3</option>
<option value="9">9 byte3 下</option><option value="10">10 byte3 上</option>
<option value="11">11 byte3 内</option><option value="12">12 byte3 外</option>
</select>
<select id="hd" style="width:96px;background:#1b2330;color:#dfe7f3;border:1px solid #2c3a52;border-radius:9px;padding:9px;font-size:14px">
<option value="5">5 秒</option><option value="10" selected>10 秒</option>
<option value="15">15 秒</option><option value="20">20 秒</option>
</select>
</div>
<div class="row"><button onclick="holdGo()" style="background:#2e5a33">按住这一组</button><button onclick="sweepStop()" style="background:#4a2430">停</button></div>
<div class="lbl">自动扫位（12 组 × 10 秒，约 2 分 10 秒）</div>''',
        '''<div class="lbl">点按按摩（一下 200ms、松 300ms；外=充气，内=放气）</div>
<div class="row">
<select id="td" style="flex:1;background:#1b2330;color:#dfe7f3;border:1px solid #2c3a52;border-radius:9px;padding:9px;font-size:14px">
<option value="2" selected>交替（充充放）</option>
<option value="0">只走 外·充气</option>
<option value="1">只走 内·放气</option>
</select>
<select id="tn" style="width:96px;background:#1b2330;color:#dfe7f3;border:1px solid #2c3a52;border-radius:9px;padding:9px;font-size:14px">
<option value="10">10 下</option><option value="15" selected>15 下</option>
<option value="30">30 下</option><option value="60">60 下</option>
</select>
</div>
<div class="row"><button onclick="tapGo()" style="background:#2e5a33">开始点按</button><button onclick="sweepStop()" style="background:#4a2430">停</button></div>
<div class="lbl">单组点按（诊断：只点某一组 5 下）</div>
<div class="row">
<select id="hs" style="flex:1;background:#1b2330;color:#dfe7f3;border:1px solid #2c3a52;border-radius:9px;padding:9px;font-size:14px">
<option value="1">1 byte1 组0</option><option value="2">2 byte1 组1</option>
<option value="3">3 byte1 组2</option><option value="4">4 byte1 组3</option>
<option value="5">5 byte2 组0</option><option value="6">6 byte2 组1</option>
<option value="7">7 byte2 组2</option><option value="8">8 byte2 组3</option>
<option value="9">9 byte3 下</option><option value="10">10 byte3 上</option>
<option value="11">11 byte3 内</option><option value="12">12 byte3 外</option>
</select>
<button onclick="oneGo()" style="background:#24406e">点这一组</button>
</div>
<div class="lbl">自动扫位（12 组 × 5 下，约 40 秒）</div>''',
        path)

    # 4) 页面脚本：holdGo -> tapGo + oneGo
    t = one(t,
        '''function holdGo(){
 var g=parseInt(document.getElementById('hs').value,10)||1;
 var s=parseInt(document.getElementById('hd').value,10)||10;
 var L=document.getElementById('sw');L.textContent='发送…';
 fetch('/api/cmd',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({cmd:'hold_sec',value:s})})
 .then(function(){return fetch('/api/cmd',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({cmd:'hold',value:g})})})
 .then(function(r){return r.text()}).then(function(){L.textContent='第 '+g+' 组，按住 '+s+' 秒';})
 .catch(function(){L.textContent='发送失败';});
}''',
        '''function tapGo(){
 var n=parseInt(document.getElementById('tn').value,10)||15;
 var d=parseInt(document.getElementById('td').value,10)||0;
 var L=document.getElementById('sw');L.textContent='发送…';
 fetch('/api/cmd',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({cmd:'tap_dir',value:d})})
 .then(function(){return fetch('/api/cmd',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({cmd:'tap',value:n})})})
 .then(function(r){return r.text()}).then(function(){L.textContent='点按 '+n+' 下，已开始';})
 .catch(function(){L.textContent='发送失败';});
}
function oneGo(){
 var g=parseInt(document.getElementById('hs').value,10)||1;
 var L=document.getElementById('sw');L.textContent='发送…';
 fetch('/api/cmd',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({cmd:'tap_one',value:g})})
 .then(function(r){return r.text()}).then(function(){L.textContent='第 '+g+' 组，点 5 下';})
 .catch(function(){L.textContent='发送失败';});
}''',
        path)

    # 5) 进度显示：扫位显示组数、点按显示下数
    t = one(t,
        '''   var lb = (NM[s.sw_idx]||'?');
   sw.textContent = s.sw_on ? ((s.sw_single?'单组长按中：':'扫位进行中：')+lb
                              +(s.sw_single?'':'（第 '+((s.sw_idx|0)+1)+'/12 组）')
                              +'　剩 '+(s.sw_left!==undefined?s.sw_left:0)+' 秒')
                            : (s.sw_cnt ? ('已按完 '+(s.sw_cnt|0)+' 组（听到响声就记下是哪一组）') : '未开始');''',
        '''   var lb = (NM[s.sw_idx]||'?');
   var md = s.sw_mode|0;
   var tag = (md===2) ? '点按按摩中：' : ((md===1) ? '单组点按中：' : '扫位进行中：');
   sw.textContent = s.sw_on
     ? (tag + lb + (md===0 ? ('（第 '+((s.sw_idx|0)+1)+'/12 组）') : '')
        + '　已点 ' + (s.sw_cnt|0) + (md===0 ? ' 组' : ' 下')
        + (md===0 ? '' : ('　剩 ' + ((s.sw_left!==undefined?s.sw_left:0)|0) + ' 下')))
     : (s.sw_cnt ? ('已点 ' + (s.sw_cnt|0) + ' 下') : '未开始');''',
        path)

    write(path, t)
    print("web_dashboard.cpp OK")


def main(root):
    if not os.path.isdir(os.path.join(root, "esp32", ".firmware")):
        raise SystemExit("no %s/esp32/.firmware" % root)
    patch_main(root)
    patch_web(root)
    print("v13.29 patch applied")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
