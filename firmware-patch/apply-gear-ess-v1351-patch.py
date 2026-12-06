#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.51 补丁：急刹爆闪为什么一次都没触发 —— 降门槛 + 刹车踏板兜底 + 把判定过程露到界面上

现场：用户开出去试急刹，灯一下都没闪。

复核代码后，判据是这样卡死的：
  1) 判据唯一来源是 g_state.vehicle_speed_kph，它只由 0x257(DI_speed) 写入；
     而 g_state.last_speed_tick_ms == 0 时 ess_tick() 第一行就 return。
     也就是说：收不到 0x257，这个功能连一次判断都不会做。
  2) 就算 0x257 有，门槛也是「500ms 内掉 11kph 且掉之前 ≥35kph」。
     市区一脚从 35~40 踩停，起步速度就压在 35 这条线下，直接判不成急刹。
  3) 判定结果 ess_n / ess_dv 早就上报了，但 App 的「急刹爆闪」那一行
     只画了开关和秒数，根本没显示 —— 所以试完只能得到「没亮」，分不清
     是「没判到」还是「判到了但灯没闪」。

本版三件事：
  A. 门槛务实化：掉速 ≥8kph、起步 ≥22kph（市区常见的一脚刹能进窗口）。
  B. 加一条独立的兜底判据：0x118 的 DI_brakePedalState（刹车踏板，OFF→ON）
     + 车速帧新鲜 + 当前 ≥18kph。0x118 就是挡位板一直在用的那条帧，
     绕开 0x257 也能触发，同时说明「刹车确实读得到」。
  C. 把判定过程上报：ess_win(判了几个窗口) / ess_brk(刹车态) / ess_age(车速帧年龄)
     / ess_dv / ess_n，App 下面一并显示，一次实测就能定位到底卡在哪一环。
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
            raise SystemExit("[%s] anchor %d matched %d times:\n%s" % (fn, i, n, old[:220]))
        s = s.replace(old, new, 1)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(s)
    print("patched %s (%d anchors)" % (fn, len(pairs)))


MAIN = []

MAIN.append((
"""#define ESS_DROP_KPH     11.0f      // 窗口内掉速超过这个数才算急刹（≈0.62g）
#define ESS_MIN_KPH      35.0f      // 掉速前的速度下限，低速挪车不算""",
"""#define ESS_DROP_KPH     8.0f       // [v13.51] 11→8：市区一脚刹的掉速常压在 8~10
#define ESS_MIN_KPH      22.0f      // [v13.51] 35→22：起步速度本来就常在 30~40，35 这条线太高
#define ESS_BRK_MIN_KPH  18.0f      // [v13.51] 刹车兜底判据的速度下限，停车踩不触发
#define ESS_BRK_WIN_MS   700u       // [v13.51] 刹车踏板边沿的有效窗口"""))

MAIN.append((
"""static float    g_ess_dv   = 0.0f;       // 最近一次掉速（回执，看阈值准不准）""",
"""static float    g_ess_dv   = 0.0f;       // 最近一次掉速（回执，看阈值准不准）
// ── [v13.51] 急刹判定的可见化 + 刹车踏板兜底 ──────────────────────────────
static uint32_t g_ess_win   = 0u;        // 判过几个窗口（0 = 一次都没进过判定）
static uint8_t  g_ess_brake = 0u;        // 刹车踏板最新态（0x118 DI_brakePedalState，1=ON）
static uint32_t g_ess_brk_t = 0u;        // 最近一次 OFF→ON 的时刻
static uint32_t g_ess_brk_n = 0u;        // 因刹车兜底触发的次数"""))

MAIN.append((
"""        g_rv_gear = (uint8_t)((frame->data[2] >> 5) & 0x07u);
        g_rv_seen = true;
        return;""",
"""        g_rv_gear = (uint8_t)((frame->data[2] >> 5) & 0x07u);
        g_rv_seen = true;
        // [v13.51] DI_brakePedalState 19|2 → byte2 bit3..4，VAL 1=ON 0=OFF
        uint8_t brk = (uint8_t)((frame->data[2] >> 3) & 0x03u);
        if (brk == 1u && g_ess_brake != 1u) g_ess_brk_t = millis();
        g_ess_brake = brk;
        return;"""))

MAIN.append((
"""    float prev = g_ess_v0;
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
    }""",
"""    float prev = g_ess_v0;
    float dv   = prev - v;
    g_ess_t0  = now;
    g_ess_v0  = v;
    g_ess_dv  = dv;
    g_ess_win++;
    bool hit = false;
    if (dv >= ESS_DROP_KPH && prev >= ESS_MIN_KPH) hit = true;
    // [v13.51] 兜底：刹车踏板刚被踩下，且车速帧新鲜、当前还在动着的速度上。
    // 这条不依赖掉速，0x118 本来就是挡位板一直在收的帧，绕开 0x257 也能触发。
    if (!hit && g_ess_brk_t != 0u && (uint32_t)(now - g_ess_brk_t) <= ESS_BRK_WIN_MS &&
        v >= ESS_BRK_MIN_KPH) {
        hit = true;
        g_ess_brk_n++;
    }
    if (!hit) return;
    if ((int32_t)(now - g_ess_cool) < 0) return;

    uint32_t dur = (uint32_t)g_ess_s * 1000u;
    if (hz_req_start(dur, 4u)) {
        g_ess_cool = now + dur + ESS_COOL_MS;
        g_ess_n++;
    }"""))

MAIN.append((
"""uint32_t ess_cnt_get(void)     { return g_ess_n; }""",
"""uint32_t ess_cnt_get(void)     { return g_ess_n; }
// ── [v13.51] 判定过程可见化 ────────────────────────────────────────────────
uint32_t ess_win_get(void)     { return g_ess_win; }
uint32_t ess_brk_n_get(void)   { return g_ess_brk_n; }
uint8_t  ess_brk_get(void)     { return g_ess_brake ? 1u : 0u; }
uint32_t ess_age_get(void)     { return g_state.last_speed_tick_ms == 0u ? 0xFFFFFFFFu
                                        : (uint32_t)(millis() - g_state.last_speed_tick_ms); }"""))

WEB = []

WEB.append((
"""extern uint32_t ess_cnt_get(void);""",
"""extern uint32_t ess_cnt_get(void);
extern uint32_t ess_win_get(void);                         // [v13.51]
extern uint32_t ess_brk_n_get(void);
extern uint8_t  ess_brk_get(void);
extern uint32_t ess_age_get(void);"""))

WEB.append((
r"""                j += "\"ess_dv\":";    j += (int)ess_dv_get();       j += ',';   // [v13.42]""",
r"""                j += "\"ess_dv\":";    j += (int)ess_dv_get();       j += ',';   // [v13.42]
                j += "\"ess_win\":";   j += (int)ess_win_get();      j += ',';   // [v13.51]
                j += "\"ess_brk\":";   j += (int)ess_brk_get();      j += ',';   // [v13.51]
                j += "\"ess_brkn\":";  j += (int)ess_brk_n_get();    j += ',';   // [v13.51]
                j += "\"ess_age\":";   j += (int)ess_age_get();      j += ',';   // [v13.51]"""))

if __name__ == "__main__":
    locate()
    patch("main.cpp", MAIN)
    patch("web_dashboard.cpp", WEB)
    print("v13.51 patch OK")
