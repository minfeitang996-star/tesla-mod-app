#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.54：前后雾灯绑成一对（同刻置位 / 同刻撤位）

依据 12-06 12:41 那份 25.5 秒录帧 tesla_can_20261206_124021.dump.txt
（57,932 帧 / 278 个 ID），开关前后雾灯的那一刻：

    9.481 s   0x3E3  byte1  0x00 → 0x01   （bit0 起）
    9.488 s   0x3E2  byte3  0x01 → 0x05   （bit2 起）
    10.382 s  两条同刻回落

也就是「前后雾灯」在车上是一对：两条帧差 7 ms，一起亮、一起灭。

我们 v13.53 及以前是各发各的 —— 0x3E3 这一帧到了就补 0x3E3，0x3E2 到了
才补 0x3E2，两条之间隔着几十到上百毫秒，前车身只认了一半，所以后雾灯亮、
前雾灯不亮。

本版只改一处：把两条绑成同一次发送（帧间 <1 ms），置位和撤位都成对。
其余一律不动：转向补光、急刹、双闪、门把手、换挡、远光快闪全部保持原样。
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

# ── 1. 成对发送函数：插在 fog_enforce 之前 ─────────────────────────────────
MAIN.append((
"""static uint8_t  g_fog_sent_want[2] = {0xFFu, 0xFFu};   // 上次真正发出去的目标位
static uint32_t g_fog_hold_ms[2]   = {0u, 0u};         // 保持期，期内不重复发

static void fog_enforce(uint8_t slot, CanBusId bus) {""",
"""static uint8_t  g_fog_sent_want[2] = {0xFFu, 0xFFu};   // 上次真正发出去的目标位
static uint32_t g_fog_hold_ms[2]   = {0u, 0u};         // 保持期，期内不重复发

// ── [v13.54] 前后雾灯是一对：两条帧必须同刻置位、同刻撤位 ───────────────────
// 12-06 12:41 录帧实测：开灯 9.481s 0x3E3 byte1 0x00→0x01、
//                       9.488s 0x3E2 byte3 0x01→0x05，两条差 7ms，一起亮一起灭。
// 以前是「哪条帧先到先补哪条」，两条经常差几十上百毫秒，前车身只认一半 ——
// 后雾灯亮、前雾灯不亮就是这么来的。这里把两条绑成一次发送。
static bool fog_pair_ready(void) {
    return g_fog_base[0].ok && g_fog_base[1].ok;
}

static bool fog_pair_force(uint8_t want) {
    if (!fog_pair_ready()) return false;
    uint32_t now = millis();
    bool sent_any = false;
    for (uint8_t i = 0; i < 2u; ++i) {
        FogBase *b = &g_fog_base[i];
        uint8_t bi   = (i == 0u) ? 1u : 3u;
        uint8_t mask = (i == 0u) ? 0x01u : 0x04u;
        if (bi >= b->dlc) continue;
        CanFrame f = {};
        f.id = b->id; f.ext = 0u; f.req = 0u; f.dlc = b->dlc;
        memcpy(f.data, b->data, b->dlc);
        if (want) f.data[bi] = (uint8_t)(f.data[bi] | mask);
        else      f.data[bi] = (uint8_t)(f.data[bi] & (uint8_t)~mask);
        g_fog_att++;
        bool ok = send_on_bus(b->bus, f);
        if (ok) {
            b->data[bi] = f.data[bi];
            g_fog_sent++;
            g_fog_sent_want[i] = want;
            g_fog_hold_ms[i]   = now + 500u;
            sent_any = true;
            // 0x3E3 录帧里是 4 字节，车上可能按 8 字节收：再补一条 8 字节同样内容
            if (i == 0u && f.dlc < 8u) {
                CanFrame f8 = {};
                f8.id = f.id; f8.ext = 0u; f8.req = 0u; f8.dlc = 8u;
                memcpy(f8.data, f.data, f.dlc);
                for (uint8_t k = f.dlc; k < 8u; ++k) f8.data[k] = 0u;
                if (send_on_bus(b->bus, f8)) g_fog_sent++;
            }
        }
    }
    if (!sent_any) {
        g_fog_block = (g_tx_gate == 1u) ? 6u : ((g_tx_gate == 2u) ? 7u : 5u);
        return false;
    }
    g_fog_block = 0u;
    return true;
}

static void fog_enforce(uint8_t slot, CanBusId bus) {"""))

# ── 2. 发送点：先走成对发送，两条底片没都收到才退回单发 ─────────────────────
MAIN.append((
"""    CanFrame f = {};
    f.id = b->id; f.ext = 0u; f.req = 0u; f.dlc = b->dlc;
    memcpy(f.data, b->data, b->dlc);
    if (want) f.data[bi] |= mask;
    else      f.data[bi] &= (uint8_t)~mask;
    g_fog_att++;
    if (send_on_bus(bus, f)) {""",
"""    // [v13.54] 两条底片都在：一次把前后雾灯绑着发，别各发各的
    if (fog_pair_force(want)) return;
    CanFrame f = {};
    f.id = b->id; f.ext = 0u; f.req = 0u; f.dlc = b->dlc;
    memcpy(f.data, b->data, b->dlc);
    if (want) f.data[bi] |= mask;
    else      f.data[bi] &= (uint8_t)~mask;
    g_fog_att++;
    if (send_on_bus(bus, f)) {"""))

locate()
patch("main.cpp", MAIN)
print("v13.54 patch OK")
