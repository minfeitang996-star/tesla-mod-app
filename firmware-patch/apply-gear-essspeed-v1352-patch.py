#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.52：车速不再只认一条帧

用户的判断是对的 —— 488 那个盒子就接在同一条线上（9/10），急刹能用，
说明速度一定在总线里发着。所以我们之前「只认 0x257、收不到就整个功能不进入判定」的写法太窄。

DBC 里一共有三条帧带整车速度：
    0x257 DI_speed     DI_vehicleSpeed 12|12 @1+  0.08 kph  -40   （原来唯一来源）
    0x116 DI_torque2   DI_vehicleSpeed 16|12 @1+  0.05 mph  -25
    0x256 DI_state     DI_analogSpeed  16|12 @1+  0.1  kph   0-150

本版把这三条都接进急刹判定：哪条在总线上就吃哪条，各自计数一起上报。
判据完全不动，只把「速度从哪来」这件事放开。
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

MAIN.append((
"""static uint32_t g_ess_brk_n = 0u;        // 因刹车兜底触发的次数""",
"""static uint32_t g_ess_brk_n = 0u;        // 因刹车兜底触发的次数
// ── [v13.52] 车速多源：0x257 只是一条，0x116 / 0x256 也带整车速度 ─────────
static float    g_ess_kph   = 0.0f;      // 最近一条能解出有效速度的帧
static uint32_t g_ess_spd_t = 0u;        // 这条帧的到达时刻
static uint32_t g_ess_n257  = 0u;        // 各来源帧计数，界面上直接看哪条在
static uint32_t g_ess_n116  = 0u;
static uint32_t g_ess_n256  = 0u;"""))

MAIN.append((
"""static void mm_capture(const CanFrame *frame, CanBusId bus) {
    if (!frame) return;
    hz_capture(frame, bus);                    // [v13.34] 门状态与灯光底稿（只读）""",
"""// ── [v13.52] 车速多源 ─────────────────────────────────────────────────────
// 商业盒子在同一条线上能把急刹做出来，说明速度帧一定发着，只是我们之前只认一条。
static void ess_speed_capture(const CanFrame *frame) {
    if (!frame) return;
    float kph = -1.0f;
    if (frame->id == 0x257u) {                              // DI_speed 12|12 0.08 -40
        if (frame->dlc < 4) return;
        uint16_t raw = (uint16_t)(((uint16_t)frame->data[2] << 4) | (frame->data[1] >> 4));
        kph = (float)raw * 0.08f - 40.0f;
        g_ess_n257++;
    } else if (frame->id == 0x116u) {                        // DI_torque2 16|12 0.05 mph -25
        if (frame->dlc < 4) return;
        uint16_t raw = (uint16_t)(frame->data[2] | (((uint16_t)frame->data[3] & 0x0Fu) << 8));
        kph = ((float)raw * 0.05f - 25.0f) * 1.609344f;
        g_ess_n116++;
    } else if (frame->id == 0x256u) {                        // DI_state analogSpeed 16|12 0.1
        if (frame->dlc < 4) return;
        uint16_t raw = (uint16_t)(frame->data[2] | (((uint16_t)frame->data[3] & 0x0Fu) << 8));
        kph = (float)raw * 0.1f;
        g_ess_n256++;
    } else {
        return;
    }
    if (kph < 0.0f || kph > 260.0f) return;                  // SNA / 溢出值不参与
    g_ess_kph   = kph;
    g_ess_spd_t = millis();
}

static void mm_capture(const CanFrame *frame, CanBusId bus) {
    if (!frame) return;
    ess_speed_capture(frame);                  // [v13.52] 多源车速（只读）
    hz_capture(frame, bus);                    // [v13.34] 门状态与灯光底稿（只读）"""))

MAIN.append((
"""    if (g_state.last_speed_tick_ms == 0u ||
        (uint32_t)(now - g_state.last_speed_tick_ms) > 1500u) { g_ess_t0 = 0u; return; }
    float v = g_state.vehicle_speed_kph;""",
"""    if (g_ess_spd_t == 0u ||
        (uint32_t)(now - g_ess_spd_t) > 1500u) { g_ess_t0 = 0u; return; }
    float v = g_ess_kph;                       // [v13.52] 三条帧哪条在就用哪条"""))

MAIN.append((
"""uint32_t ess_win_get(void)     { return g_ess_win; }""",
"""uint32_t ess_win_get(void)     { return g_ess_win; }
uint32_t ess_n257_get(void)    { return g_ess_n257; }               // [v13.52]
uint32_t ess_n116_get(void)    { return g_ess_n116; }
uint32_t ess_n256_get(void)    { return g_ess_n256; }
uint32_t ess_kph_get(void)     { return (uint32_t)(g_ess_kph < 0.0f ? 0.0f : g_ess_kph); }"""))

MAIN.append((
"""uint32_t ess_age_get(void)     { return g_state.last_speed_tick_ms == 0u ? 0xFFFFFFFFu
                                        : (uint32_t)(millis() - g_state.last_speed_tick_ms); }""",
"""uint32_t ess_age_get(void)     { return g_ess_spd_t == 0u ? 0xFFFFFFFFu
                                        : (uint32_t)(millis() - g_ess_spd_t); }"""))

WEB = []

WEB.append((
"""extern uint32_t ess_age_get(void);""",
"""extern uint32_t ess_age_get(void);
extern uint32_t ess_n257_get(void);                        // [v13.52]
extern uint32_t ess_n116_get(void);
extern uint32_t ess_n256_get(void);
extern uint32_t ess_kph_get(void);"""))

WEB.append((
r"""                j += "\"ess_age\":";   j += (int)ess_age_get();      j += ',';   // [v13.51]""",
r"""                j += "\"ess_age\":";   j += (int)ess_age_get();      j += ',';   // [v13.51]
                j += "\"spd257\":";    j += (int)ess_n257_get();     j += ',';   // [v13.52]
                j += "\"spd116\":";    j += (int)ess_n116_get();     j += ',';
                j += "\"spd256\":";    j += (int)ess_n256_get();     j += ',';
                j += "\"vnow\":";      j += (int)ess_kph_get();      j += ',';"""))

if __name__ == "__main__":
    locate()
    patch("main.cpp", MAIN)
    patch("web_dashboard.cpp", WEB)
    print("v13.52 patch OK")
