#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
v13.18 — 拨杆触发自动补闪：人往上抬一下杆（原车 0x249 出现 PULL 上升沿），
板子自动补 5 下；600ms 内连拨两下 → 长闪 20 秒（App 可切 25 秒）。

堆叠在 v13.17 之后（CI 顺序：v1314 → v1315 → v1316 → v1317 → 本脚本）。
基线仍是 v13.6：模块里零 Serial / ets_printf 逐帧打印，不碰 WiFi、网页服务、灯语、换挡。

判定与防误触：
  1) 只在 g_hb_active == false 时接受触发；补闪期间不接新触发。
  2) 上升沿判定（上一帧不是 PULL 才认），按住时的连续 PULL 帧不会重复计数。
  3) 第一下先进 600ms 确认窗，窗口内不发任何帧；窗口内再出现一次上升沿 → 判双拨走长闪；
     窗口到点没等到第二下 → 单拨补 5 下（330ms 一下）。
  4) 补闪结束留 800ms 冷却，期间不接触发，避免自己发的帧回环又触发一遍。
  5) stalk_auto 可在 App 关掉，关掉后拨杆只走原车行为，板子不补。
"""
import io
import os
import sys

MARK = "[v13.18]"

# ── main.cpp：全局 + 前置声明 ────────────────────────────────────────────────

GLOB_OLD = '''uint32_t  g_flash_taps = 0;                                    // [v13.17] 本窗口补拨次数
uint8_t   g_flash_mode = 0;                                    // [v13.17] 0=自走 1=跟随原车 counter
'''
GLOB_NEW = '''uint32_t  g_flash_taps = 0;                                    // [v13.17] 本窗口补拨次数
uint8_t   g_flash_mode = 0;                                    // [v13.17] 0=自走 1=跟随原车 counter
uint8_t   g_flash_src = 0;                                     // ''' + MARK + ''' 0=App 按钮 1=拨杆触发
bool      g_stalk_auto = true;                                 // ''' + MARK + ''' 拨杆一拉自动补闪开关
uint16_t  g_stalk_long_s = 20;                                 // ''' + MARK + ''' 双拨长闪秒数 20/25
static bool     g_stalk_pending = false;                       // ''' + MARK + ''' 已接到第一下，等第二下
static uint32_t g_stalk_pending_ms = 0;
static uint32_t g_stalk_cool_ms = 0;
static bool     g_stalk_prev_pull = false;                     // ''' + MARK + ''' 上一帧是否 PULL（上升沿判定）
#define MM249_STALK_CONFIRM_MS  600u      // ''' + MARK + ''' 单拨/双拨确认窗
#define MM249_STALK_SINGLE_TAPS 5u        // ''' + MARK + ''' 单拨补 5 下
#define MM249_STALK_COOL_MS     800u      // ''' + MARK + ''' 结束后冷却
#define MM249_STALK_SINGLE_SPAN (uint32_t)(MM249_TAP_PERIOD_MS * (MM249_STALK_SINGLE_TAPS - 1u) + MM249_PULL_HOLD_MS + 40u)
static void mm_stalk_pull(uint32_t now);
static void mm_flash_start(uint32_t now, uint32_t dur_ms, uint8_t src);
'''

# ── main.cpp：0x249 接收里认拨杆 ─────────────────────────────────────────────

CAP_OLD = '''        g_mm_249_bus = bus; g_mm_249_ms = millis(); g_mm_249_ok = true;
        g_mm_249_cap++;                                      // [v13.16]
'''
CAP_NEW = '''        g_mm_249_bus = bus; g_mm_249_ms = millis(); g_mm_249_ok = true;
        g_mm_249_cap++;                                      // [v13.16]
        {                                                    // ''' + MARK + ''' 拨杆上升沿触发
            bool pull = (((g_mm_249[1] >> 4) & 0x03u) == 1u);
            if (pull && !g_stalk_prev_pull) mm_stalk_pull(millis());
            g_stalk_prev_pull = pull;
        }
'''

# ── main.cpp：mm_flash 拆出 arm + 拨杆判定 ───────────────────────────────────

FLASH_OLD = '''void mm_flash(uint32_t ms) {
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

FLASH_NEW = '''static void mm_flash_start(uint32_t now, uint32_t dur_ms, uint8_t src) {
    g_flash_last = (uint8_t)(dur_ms > 10000u ? 10000u : dur_ms);
    g_flash_block = 0u;
    g_flash_tx = 0u;
    g_flash_taps = 0u;
    g_hb_rel_pending = false;
    g_hb_deadline_ms = now + dur_ms;
    g_hb_next_ms = now + (src ? 60u : 0u);           // 拨杆触发先让真人那一帧过去
    g_hb_active = true;
    g_flash_src = src;
}

static void mm_stalk_pull(uint32_t now) {
    if (!g_stalk_auto) return;
    if (g_hb_active) return;                                     // 补闪中不接新触发
    if ((int32_t)(now - g_stalk_cool_ms) < 0) return;            // 冷却中

    if (g_stalk_pending && (int32_t)(now - g_stalk_pending_ms) >= 0) g_stalk_pending = false;

    if (!g_stalk_pending) {
        g_stalk_pending = true;
        g_stalk_pending_ms = now + MM249_STALK_CONFIRM_MS;       // 等第二下
        return;
    }
    g_stalk_pending = false;                                     // 600ms 内第二下 → 长闪
    uint32_t dur = (uint32_t)g_stalk_long_s * 1000u;
    mm_flash_start(now, dur, 1u);
    g_stalk_cool_ms = now + dur + MM249_STALK_COOL_MS;
}

void mm_flash(uint32_t ms) {
    uint32_t now = millis();
    mm_flash_start(now, ms, 0u);
    g_stalk_cool_ms = now + ms + MM249_STALK_COOL_MS;            // 按钮期间也不接拨杆触发
}
'''

# ── main.cpp：tick 顶部处理单拨超时 ──────────────────────────────────────────

TICK_OLD = '''void mm_hb_tick(uint32_t now) {
    if (!g_hb_active) return;
'''
TICK_NEW = '''void mm_hb_tick(uint32_t now) {
    // ''' + MARK + ''' 确认窗到点没等到第二下 → 判单拨，补 5 下
    if (g_stalk_pending && (int32_t)(now - g_stalk_pending_ms) >= 0) {
        g_stalk_pending = false;
        if (g_stalk_auto && !g_hb_active && (int32_t)(now - g_stalk_cool_ms) >= 0) {
            mm_flash_start(now, MM249_STALK_SINGLE_SPAN, 1u);
            g_stalk_cool_ms = now + MM249_STALK_SINGLE_SPAN + MM249_STALK_COOL_MS;
        }
    }
    if (!g_hb_active) return;
'''

# ── web_dashboard.cpp：状态与指令 ────────────────────────────────────────────

DECL_OLD = '''                extern uint32_t g_flash_taps;
                extern uint8_t  g_flash_mode;
'''
DECL_NEW = '''                extern uint32_t g_flash_taps;
                extern uint8_t  g_flash_mode;
                extern uint8_t  g_flash_src;
                extern bool     g_stalk_auto;
                extern uint16_t g_stalk_long_s;
'''

JSON_OLD = '''                j += "\\"flash_mode\\":"; j += (int)g_flash_mode; j += ',';
'''
JSON_NEW = '''                j += "\\"flash_mode\\":"; j += (int)g_flash_mode; j += ',';
                j += "\\"flash_src\\":";  j += (int)g_flash_src; j += ',';
                j += "\\"stalk_auto\\":"; j += g_stalk_auto ? 1 : 0; j += ',';
                j += "\\"stalk_long\\":"; j += (int)g_stalk_long_s; j += ',';
'''

CMD_OLD = '''    } else if (cmd.is("flash")) {
'''
CMD_NEW = '''    } else if (cmd.is("stalkauto")) {
        // ''' + MARK + ''' 拨杆一拉自动补闪开关
        bool on;
        if (cmd.boolean(&on)) {
            extern bool g_stalk_auto;
            g_stalk_auto = on;
        }
    } else if (cmd.is("stalklong")) {
        // ''' + MARK + ''' 双拨长闪秒数（20 / 25）
        int sec = 0;
        if (cmd.integer(&sec) && (sec == 20 || sec == 25)) {
            extern uint16_t g_stalk_long_s;
            g_stalk_long_s = (uint16_t)sec;
        }
    } else if (cmd.is("flash")) {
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
        print("v13.18 already applied, skip")
        return 0

    m = one(m, GLOB_OLD, GLOB_NEW, "main.cpp/globals")
    m = one(m, CAP_OLD, CAP_NEW, "main.cpp/capture stalk edge")
    m = one(m, FLASH_OLD, FLASH_NEW, "main.cpp/flash arm")
    m = one(m, TICK_OLD, TICK_NEW, "main.cpp/tick pending")
    w = one(w, DECL_OLD, DECL_NEW, "web/externs")
    w = one(w, JSON_OLD, JSON_NEW, "web/json")
    w = one(w, CMD_OLD, CMD_NEW, "web/cmd")

    write(main_cpp, m)
    write(web_cpp, w)
    print("v13.18 patch OK: main.cpp + web_dashboard.cpp")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
