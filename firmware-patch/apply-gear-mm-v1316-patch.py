#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
v13.16 — 远光 249 模板有效期放宽 + 捕获计数/龄期上报。

堆叠在 v13.15 之后（CI 先跑 v1315 补丁，再跑本脚本）。基线仍是 v13.6，
模块里零 Serial / ets_printf，不碰 WiFi、网页服务、灯语、换挡、AP 免打扰。

背景：原车 249 约 1.2~2Hz 来一帧（干净录制最大间隔 0.82s），v13.15 的 3s
活模板窗口遇到偶发 RX 丢帧就判过期，点快闪时 block=5 一帧不发。本版：
  1) 模板 TTL 3000ms → 15000ms；底稿只借总线，CRC/counter 现场按表重算，
     转向位在构造帧时强制 0，不借模板里的转向位，放久也不会带转向。
  2) 新增 g_mm_249_cap 捕获计数、mm_249_age_ms 龄期；状态 JSON 出
     flash_cap / flash_age，用来判断板子到底收没收到 249。

  /api/status 既有字段 massage_on / flash_last / flash_ready / flash_tx /
  flash_block 名字不变；新增 flash_cap（累计抓到的 249 帧数）、
  flash_age（距上次捕获毫秒，从未捕获为 -1）。
"""
import io
import os
import sys

MARK = "[v13.16]"

# ── main.cpp：捕获计数 ──────────────────────────────────────────────────────

CAP_GLOB_OLD = 'static uint8_t  g_mm_249_counter = 0;\n'
CAP_GLOB_NEW = ('static uint8_t  g_mm_249_counter = 0;\n'
                'static uint32_t g_mm_249_cap = 0;                            // ' + MARK + ' 249 捕获计数（判 RX 死活）\n')

CAP_HIT_OLD = '        g_mm_249_bus = bus; g_mm_249_ms = millis(); g_mm_249_ok = true;\n'
CAP_HIT_NEW = ('        g_mm_249_bus = bus; g_mm_249_ms = millis(); g_mm_249_ok = true;\n'
               '        g_mm_249_cap++;                                      // ' + MARK + '\n')

# ── main.cpp：构造帧转向位恒 0，不借模板位 ──────────────────────────────────

TURN_OLD = '    f->data[2]  = g_mm_249[2];                       // 转向位照抄模板（快闪时为 0）\n'
TURN_NEW = '    f->data[2]  = 0u;                                // ' + MARK + ' 快闪场景转向位恒 0，不借模板位\n'

# ── main.cpp：TTL 放宽 + 龄期/计数访问器 ──────────────────────────────────────

FRESH_OLD = '''// [v13.15] 249 活模板是否在 3000ms 有效期内（状态页 flash_ready 用）
bool mm_249_fresh(void) {
    return g_mm_249_ok && (uint32_t)(millis() - g_mm_249_ms) <= 3000u;
}
'''
FRESH_NEW = '''// ''' + MARK + ''' 模板有效期放宽到 15s：249 原车约 2Hz，3s 窗口遇到偶发丢帧就过期；
// 底稿只借总线，CRC/counter 现场重算，转向位已在构造时强制 0。
#define MM249_TTL_MS 15000u
bool mm_249_fresh(void) {
    return g_mm_249_ok && (uint32_t)(millis() - g_mm_249_ms) <= MM249_TTL_MS;
}
uint32_t mm_249_age_ms(void) { return g_mm_249_ok ? (uint32_t)(millis() - g_mm_249_ms) : 0xFFFFFFFFu; }
uint32_t mm_249_cap_count(void) { return g_mm_249_cap; }
'''

STALE_ENTRY_OLD = '    if ((uint32_t)(millis() - g_mm_249_ms) > 3000u) { g_flash_block = 5u; return; }\n'
STALE_ENTRY_NEW = '    if ((uint32_t)(millis() - g_mm_249_ms) > MM249_TTL_MS) { g_flash_block = 5u; return; }\n'

STALE_LOOP_OLD = '        if ((uint32_t)(millis() - g_mm_249_ms) > 3000u) { g_flash_block = 5u; break; }\n'
STALE_LOOP_NEW = '        if ((uint32_t)(millis() - g_mm_249_ms) > MM249_TTL_MS) { g_flash_block = 5u; break; }\n'

# ── web_dashboard.cpp：状态 JSON 补 cap / age ───────────────────────────────

STATUS_OLD = '''            // [v13.15] 按摩 / 远光快闪状态（含发送实况）
            {
                extern bool     g_mm_on;
                extern uint8_t  g_flash_last;
                extern uint32_t g_flash_tx;
                extern uint8_t  g_flash_block;
                extern bool     mm_249_fresh(void);
                j += "\\"massage_on\\":";  j += g_mm_on ? 1 : 0; j += ',';
                j += "\\"flash_last\\":"; j += (int)g_flash_last;  j += ',';
                j += "\\"flash_ready\\":"; j += mm_249_fresh() ? 1 : 0; j += ',';
                j += "\\"flash_tx\\":";    j += (int)g_flash_tx;  j += ',';
                j += "\\"flash_block\\":"; j += (int)g_flash_block; j += ',';
            }
'''

STATUS_NEW = '''            // ''' + MARK + ''' 按摩 / 远光快闪状态（含发送实况 + 捕获计数/龄期）
            {
                extern bool     g_mm_on;
                extern uint8_t  g_flash_last;
                extern uint32_t g_flash_tx;
                extern uint8_t  g_flash_block;
                extern bool     mm_249_fresh(void);
                extern uint32_t mm_249_age_ms(void);
                extern uint32_t mm_249_cap_count(void);
                j += "\\"massage_on\\":";  j += g_mm_on ? 1 : 0; j += ',';
                j += "\\"flash_last\\":"; j += (int)g_flash_last;  j += ',';
                j += "\\"flash_ready\\":"; j += mm_249_fresh() ? 1 : 0; j += ',';
                j += "\\"flash_tx\\":";    j += (int)g_flash_tx;  j += ',';
                j += "\\"flash_block\\":"; j += (int)g_flash_block; j += ',';
                j += "\\"flash_cap\\":";  j += (int)mm_249_cap_count(); j += ',';
                j += "\\"flash_age\\":";  j += (int)mm_249_age_ms(); j += ',';
            }
'''


def read(path):
    with io.open(path, encoding="utf-8") as f:
        return f.read()


def write(path, text):
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def one(text, old, new, path):
    if text.count(old) != 1:
        raise SystemExit("anchor count=%d in %s: %r" % (text.count(old), path, old[:60]))
    return text.replace(old, new)


def main(root):
    fw = os.path.join(root, "esp32", ".firmware")
    main_cpp = os.path.join(fw, "main.cpp")
    web_cpp = os.path.join(fw, "web_dashboard.cpp")

    m = read(main_cpp)
    w = read(web_cpp)
    if MARK in m and MARK in w:
        print("v13.16 already applied, skip")
        return 0

    m = one(m, CAP_GLOB_OLD, CAP_GLOB_NEW, "main.cpp/cap global")
    m = one(m, CAP_HIT_OLD, CAP_HIT_NEW, "main.cpp/capture hit")
    m = one(m, TURN_OLD, TURN_NEW, "main.cpp/turn bit")
    m = one(m, FRESH_OLD, FRESH_NEW, "main.cpp/fresh ttl")
    m = one(m, STALE_ENTRY_OLD, STALE_ENTRY_NEW, "main.cpp/stale entry")
    m = one(m, STALE_LOOP_OLD, STALE_LOOP_NEW, "main.cpp/stale loop")
    w = one(w, STATUS_OLD, STATUS_NEW, "web/status")

    write(main_cpp, m)
    write(web_cpp, w)
    print("v13.16 patch OK: main.cpp + web_dashboard.cpp")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
