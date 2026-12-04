#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
v13.17 — 远光快闪改「模仿人点射」：一下一个 PULL 帧、120ms 后松手回 IDLE，
间隔 330ms 补一下（3s≈9 下、5s≈15 下），counter 跟着原车 +1，不顶死不抢帧。

堆叠在 v13.16 之后（CI 顺序：v1314 → v1315 → v1316 → 本脚本）。
基线仍是 v13.6：模块里零 Serial / ets_printf 逐帧打印，不碰 WiFi、网页服务、灯语、换挡。

为什么改：v13.16 实车反馈「已发送 201 帧、已捕获 2699 帧、无拦截码」但灯不亮，
且真人拨杆时偶发失灵。根因是 mm_hb_burst 在整段窗口里 50ms 连发 PULL、从不发 IDLE，
车身判定拨杆卡死；固定节奏还跟原车 249 流抢帧。真人录帧里一次点闪＝1 个 PULL 帧
紧接回 IDLE（按住才连续 2~5 帧，两次点闪间隔约 0.4s），所以本版：
  1) 每拍只发 1 个 PULL，120ms 后发 1 个 IDLE 松手，形成干净的上升/下降沿；
  2) 拍间隔 330ms（3s 约 9 下、5s 约 15 下），不再 20Hz 灌帧；
  3) counter 优先跟随原车最近一帧 +1（600ms 内新鲜才算），否则板子自走单调 +1；
  4) 改成非阻塞状态机（mm_hb_tick 在 loop 里跑），不再 delay 卡住 loop 3~10 秒；
  5) 状态 JSON 增 flash_taps（补拨次数）与 flash_mode（0 自走 / 1 跟随）。
"""
import io
import os
import sys

MARK = "[v13.17]"

# ── main.cpp：构造帧带 counter 参数 ─────────────────────────────────────────

BUILD_OLD = '''static void mm_build_249(CanFrame *f, uint8_t hb) {
    f->id  = 0x249u; f->ext = 0; f->req = 0; f->dlc = 4;   // [v13.15] 原车 DLC=4
    uint8_t counter = (uint8_t)(g_mm_249_counter & 0x0Fu);
'''
BUILD_NEW = '''static void mm_build_249(CanFrame *f, uint8_t counter, uint8_t hb) {
    f->id  = 0x249u; f->ext = 0; f->req = 0; f->dlc = 4;   // [v13.15] 原车 DLC=4
'''

# ── main.cpp：burst + flash 整段替换成点射状态机 ─────────────────────────────

BURST_OLD = '''static void mm_hb_burst(uint32_t dur_ms, uint8_t hb) {
    g_flash_tx = 0;
    if (!g_mm_249_ok) { g_flash_block = 4u; return; }
    if ((uint32_t)(millis() - g_mm_249_ms) > MM249_TTL_MS) { g_flash_block = 5u; return; }
    uint8_t gate = mm_tx_gate_block();
    if (gate) { g_flash_block = gate; return; }

    uint32_t t0 = millis();
    while ((uint32_t)(millis() - t0) < dur_ms) {
        if ((uint32_t)(millis() - g_mm_249_ms) > MM249_TTL_MS) { g_flash_block = 5u; break; }
        CanFrame f = {};
        mm_build_249(&f, hb);
        if (!send_on_bus(g_mm_249_bus, f)) {
            g_flash_block = 6u;                          // 挡位板无 FSD 静默期符号，失败统一记 tx_failed
            break;
        }
        g_flash_tx++;
        g_mm_249_counter = (uint8_t)((g_mm_249_counter + 1u) & 0x0Fu);
        delay(50);                                     // [v13.15] 原车 ~20Hz / 50ms
    }
    CanFrame e = {};                                  // 收尾回零位
    mm_build_249(&e, 0u);
    if (send_on_bus(g_mm_249_bus, e)) g_flash_tx++;
}

void mm_flash(uint32_t ms) {
    g_flash_last = (uint8_t)(ms > 10000u ? 10000u : ms);
    g_flash_block = 0u;
    mm_hb_burst(ms, 1u);
}
'''

BURST_NEW = '''// ''' + MARK + ''' 模仿人点射：一下 = 1 个 PULL 帧 + 120ms 后 1 个 IDLE 松手，
// 拍间隔 330ms（3s≈9 下 / 5s≈15 下 / 10s≈30 下）。非阻塞状态机，由 loop 驱动。
#define MM249_TAP_PERIOD_MS 330u
#define MM249_PULL_HOLD_MS  120u
#define MM249_FOLLOW_AGE_MS 600u

static bool     g_hb_active = false;
static bool     g_hb_rel_pending = false;
static uint32_t g_hb_deadline_ms = 0;
static uint32_t g_hb_next_ms = 0;
static uint32_t g_hb_rel_ms = 0;
static uint8_t  g_hb_free_counter = 0;

// 下一帧 counter：原车 600ms 内新鲜就跟随 +1，否则板子自走 +1（不回 0）
static uint8_t mm_next_counter(uint32_t now) {
    bool follow = g_mm_249_ok && (uint32_t)(now - g_mm_249_ms) <= MM249_FOLLOW_AGE_MS;
    uint8_t c;
    if (follow) {
        c = (uint8_t)((g_mm_249_counter + 1u) & 0x0Fu);
        g_flash_mode = 1u;
    } else {
        g_hb_free_counter = (uint8_t)((g_hb_free_counter + 1u) & 0x0Fu);
        c = g_hb_free_counter;
        g_flash_mode = 0u;
    }
    g_mm_249_counter = c;
    return c;
}

// hb: 1 = PULL 点闪，0 = IDLE 松手
static bool mm_hb_send(uint32_t now, uint8_t hb) {
    CanFrame f = {};
    mm_build_249(&f, mm_next_counter(now), hb);
    if (!send_on_bus(g_mm_249_bus, f)) {
        g_flash_block = 6u;                          // 挡位板无 FSD 静默期符号，失败统一记 tx_failed
        return false;
    }
    g_flash_tx++;
    return true;
}

void mm_hb_tick(uint32_t now) {
    if (!g_hb_active) return;

    uint8_t gate = mm_tx_gate_block();
    if (gate) { g_flash_block = gate; g_hb_active = false; return; }

    // 先松手（PULL 后 120ms 的回位帧）
    if (g_hb_rel_pending && (int32_t)(now - g_hb_rel_ms) >= 0) {
        g_hb_rel_pending = false;
        mm_hb_send(now, 0u);
    }
    // 窗口到点：有没松的手就先松，然后停
    if ((int32_t)(now - g_hb_deadline_ms) >= 0) {
        if (g_hb_rel_pending) { g_hb_rel_pending = false; mm_hb_send(now, 0u); }
        g_hb_active = false;
        return;
    }
    if ((int32_t)(now - g_hb_next_ms) < 0) return;

    if (!mm_hb_send(now, 1u)) { g_hb_active = false; return; }
    g_flash_taps++;
    g_hb_rel_pending = true;
    g_hb_rel_ms = now + MM249_PULL_HOLD_MS;
    g_hb_next_ms = now + MM249_TAP_PERIOD_MS;
}

void mm_flash(uint32_t ms) {
    uint32_t now = millis();
    g_flash_last = (uint8_t)(ms > 10000u ? 10000u : ms);
    g_flash_block = 0u;
    g_flash_tx = 0u;
    g_flash_taps = 0u;
    g_hb_rel_pending = false;
    g_hb_deadline_ms = now + ms;
    g_hb_next_ms = now;                              // 立刻第一下
    g_hb_active = true;
}
'''

# ── main.cpp：新增 flash_taps / flash_mode 全局 ─────────────────────────────

GLOB_OLD = '''uint8_t   g_flash_block = 0;                                   // [v13.15] 拦截原因码
'''
GLOB_NEW = '''uint8_t   g_flash_block = 0;                                   // [v13.15] 拦截原因码
uint32_t  g_flash_taps = 0;                                    // ''' + MARK + ''' 本窗口补拨次数
uint8_t   g_flash_mode = 0;                                    // ''' + MARK + ''' 0=自走 1=跟随原车 counter
'''

# ── main.cpp：loop 里驱动 ───────────────────────────────────────────────────

LOOP_OLD = '''    gear_nag_tick(now);                        // [v13.6] AP 免打扰
'''
LOOP_NEW = '''    gear_nag_tick(now);                        // [v13.6] AP 免打扰
    mm_hb_tick(now);                           // ''' + MARK + ''' 远光点射状态机
'''

# ── web_dashboard.cpp：状态 JSON 补 taps / mode ─────────────────────────────

DECL_OLD = '''                extern uint32_t mm_249_cap_count(void);
'''
DECL_NEW = '''                extern uint32_t mm_249_cap_count(void);
                extern uint32_t g_flash_taps;
                extern uint8_t  g_flash_mode;
'''

JSON_OLD = '''                j += "\\"flash_age\\":";  j += (int)mm_249_age_ms(); j += ',';
'''
JSON_NEW = '''                j += "\\"flash_age\\":";  j += (int)mm_249_age_ms(); j += ',';
                j += "\\"flash_taps\\":"; j += (int)g_flash_taps; j += ',';
                j += "\\"flash_mode\\":"; j += (int)g_flash_mode; j += ',';
'''


def read(path):
    with io.open(path, encoding="utf-8") as f:
        return f.read()


def write(path, text):
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def one(text, old, new, path):
    if text.count(old) != 1:
        raise SystemExit("anchor count=%d in %s: %r" % (text.count(old), path, old[:70]))
    return text.replace(old, new)


def main(root):
    fw = os.path.join(root, "esp32", ".firmware")
    main_cpp = os.path.join(fw, "main.cpp")
    web_cpp = os.path.join(fw, "web_dashboard.cpp")

    m = read(main_cpp)
    w = read(web_cpp)
    if MARK in m and MARK in w:
        print("v13.17 already applied, skip")
        return 0

    m = one(m, GLOB_OLD, GLOB_NEW, "main.cpp/globals")
    m = one(m, BUILD_OLD, BUILD_NEW, "main.cpp/build sig")
    m = one(m, BURST_OLD, BURST_NEW, "main.cpp/burst")
    m = one(m, LOOP_OLD, LOOP_NEW, "main.cpp/loop tick")
    w = one(w, DECL_OLD, DECL_NEW, "web/externs")
    w = one(w, JSON_OLD, JSON_NEW, "web/json")

    write(main_cpp, m)
    write(web_cpp, w)
    print("v13.17 patch OK: main.cpp + web_dashboard.cpp")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
