#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
v13.45 补丁（基于 v13.44 树）：雾灯改写「原因帧」

依据：盒子录帧 tesla_can_20261206_124021.dump.txt（25.573 s / 57,932 帧）

关键时序（同一段里反复出现，不是巧合）：

    关灯 10.366  车发 0x3E3 = 04000000   （旧值，灯还开着）
         10.376  盒子补 0x3E3 = 04000000   <- 注入点，早 6 ms
         10.382  车把 0x3F5 改成 84，3F6 跟着改   <- 车的响应

    开灯 11.367  车发 0x3E3 = 04000000
         11.373  盒子补 0x3E3 = 04010000   <- 注入点，早 9 ms
         11.382  车把 0x3F5 改成 C4

3E3 每 200 ms 一帧，正常不会 10 ms 内连发两帧；切换点每次都出现这种
「紧挨着的第二帧」，而且稳定比 3F5 早 5~9 ms。状态上报不会比响应还快，
所以第二帧只能是外部注入的。

结论：
    0x3E3 / 0x3E2  = 原因（盒子写的是它们）
    0x3F5 / 0x3F6  = 结果（车认了以后自己发）

v13.42 / 43 / 44 一直在写 0x3F5 -- 那只是状态回显，车当然不理。
这就是「点了没反应」的真正原因。

位定义（两条同刻翻转，前后雾灯一起亮）：
    0x3E3 byte1 bit0   前后雾灯
    0x3E2 byte3 bit2   前后雾灯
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


locate()
MAIN = []

# 1) 两个底片槽 + 跟随宏
MAIN.append((
"""static uint8_t  g_hz_3f5[8];
static bool     g_hz_3f5_ok   = false;
static uint32_t g_hz_3f5_ms   = 0;
static CanBusId g_hz_3f5_bus  = CAN_BUS_PRIMARY;""",
"""static uint8_t  g_hz_3f5[8];
static bool     g_hz_3f5_ok   = false;
static uint32_t g_hz_3f5_ms   = 0;
static CanBusId g_hz_3f5_bus  = CAN_BUS_PRIMARY;

// [v13.45] 雾灯写的是「原因帧」0x3E3 / 0x3E2，不是结果帧 0x3F5。
// 录帧实测：盒子在车发完 0x3E3 之后 6~10 ms 补一帧改过位的，车再花 6~9 ms
// 自己把 0x3F5 改成 C4。0x3F5 是回显，写它没用。
#define FOG_FOLLOW_MIN_MS   4u    // 车刚发完，给它几毫秒过仲裁
#define FOG_FOLLOW_WIN_MS 150u    // 主循环偶有卡顿，窗口给宽点别漏帧

struct FogBase {
    uint16_t id      = 0;
    uint8_t  dlc     = 8;
    uint8_t  data[8] = {};
    bool     ok      = false;
    CanBusId bus     = CAN_BUS_PRIMARY;
    uint32_t ms      = 0;     // 车这一帧的到达时刻
    uint32_t used_ms = 0;     // 这一帧已经跟过了（== ms 即跟过）
};
static FogBase g_fog_base[2];   // 0:0x3E3  1:0x3E2"""))

# 2) 两条原因帧的捕获
MAIN.append((
"""    } else if (frame->id == HZ_BTN_ID) {                   // [v13.35] 双闪按钮底片""",
"""    } else if (frame->id == 0x3E3u || frame->id == 0x3E2u) {
        // [v13.45] 雾灯的原因帧：盒子写的就是这两条，录帧里它们同刻翻转
        uint8_t slot = (frame->id == 0x3E3u) ? 0u : 1u;
        uint8_t need = (frame->id == 0x3E3u) ? 2u : 4u;
        if (frame->dlc < need) return;
        memcpy(g_fog_base[slot].data, frame->data, frame->dlc);
        g_fog_base[slot].id  = frame->id;
        g_fog_base[slot].dlc = frame->dlc;
        g_fog_base[slot].ok  = true;
        g_fog_base[slot].bus = bus;
        g_fog_base[slot].ms  = millis();
    } else if (frame->id == HZ_BTN_ID) {                   // [v13.35] 双闪按钮底片"""))

# 3) 跟随引擎，插在 fog_tx 之前
MAIN.append((
"""static bool fog_tx(uint32_t now, uint8_t on) {
    if (!g_hz_3f5_ok || (uint32_t)(now - g_hz_3f5_ms) > 3000u) { g_fog_block = 4u; return false; }""",
"""// [v13.45] 跟随引擎：车每来一帧原因帧，跟一帧改造版
//   0x3E3 byte1 bit0   前后雾灯
//   0x3E2 byte3 bit2   前后雾灯
struct FogRule { uint16_t id; uint8_t bidx; uint8_t mask; };
static const FogRule kFogRule[2] = {
    {0x3E3u, 1u, 0x01u},
    {0x3E2u, 3u, 0x04u},
};

static bool fog_follow(uint32_t now, uint8_t on) {
    bool any = false;
    for (uint8_t i = 0; i < 2u; i++) {
        FogBase *b = &g_fog_base[i];
        if (!b->ok) continue;
        if (b->used_ms == b->ms) continue;                     // 这一帧已经跟过
        uint32_t age = (uint32_t)(now - b->ms);
        if (age < FOG_FOLLOW_MIN_MS || age > FOG_FOLLOW_WIN_MS) continue;
        CanFrame f = {};
        f.id = b->id; f.ext = 0; f.req = 0; f.dlc = b->dlc;
        memcpy(f.data, b->data, b->dlc);
        uint8_t bi = kFogRule[i].bidx;
        if (bi < b->dlc) {
            if (on) f.data[bi] |=  kFogRule[i].mask;
            else    f.data[bi] &= (uint8_t)~kFogRule[i].mask;
        }
        if (send_on_bus(b->bus, f)) {
            b->used_ms   = b->ms;
            any          = true;
            g_fog_sent++;
            g_fog_block  = 0u;
        } else {
            g_fog_block  = 5u;
        }
    }
    return any;
}

static bool fog_tx(uint32_t now, uint8_t on) {
    if (!g_hz_3f5_ok || (uint32_t)(now - g_hz_3f5_ms) > 3000u) { g_fog_block = 4u; return false; }"""))

# 4) fog_tick 开头插入跟随逻辑（旧逻辑保留但不可达）
MAIN.append((
"""static void fog_tick(uint32_t now) {
    if (!g_ff_on) {                          // App 关了：收手清账""",
"""static void fog_tick(uint32_t now) {
    // [v13.45] 跟随式：车每来一帧 3E3/3E2，跟一帧改过位的
    {
        if (!g_ff_on) {
            if (g_fog_lit) fog_follow(now, 0u);
            g_fog_lit    = false;
            g_fog_lit_t0 = now;
            g_fog_block  = 0u;
            g_fog_sent   = 0u;
            g_fog_verdict = 0u;
            return;
        }
        uint8_t gate = mm_tx_gate_block();
        if (gate != 0u) { g_fog_block = (uint8_t)(10u + gate); return; }
        if (!g_fog_base[0].ok || (uint32_t)(now - g_fog_base[0].ms) > 3000u) {
            if (g_fog_sent == 0u) g_fog_block = 4u;
            return;
        }
        g_fog_lowbeam = (g_hz_3f5[4] & FOG_BIT_LOWBEAM) ? 1u : 0u;

        uint32_t period = (uint32_t)g_ff_gap * 1000u;
        if (period < 400u) period = 1000u;                 // 配置丢了就当 1 秒
        uint32_t lit_ms = period / 2u;
        if (lit_ms < 200u) lit_ms = 200u;

        // 自检：亮了以后看车的回显位（0x3F5 byte4 bit6）跟没跟上来
        if (g_fog_lit && g_fog_verdict == 0u &&
            (uint32_t)(now - g_fog_lit_t0) >= 300u) {
            g_fog_verdict = (g_hz_3f5[4] & FOG_BIT_FRONT) ? 1u : 2u;
        }

        if (g_fog_lit) {
            fog_follow(now, 1u);
            if ((uint32_t)(now - g_fog_lit_t0) >= lit_ms) {
                fog_follow(now, 0u);
                g_fog_lit    = false;
                g_fog_lit_t0 = now;
                g_fog_verdict = 0u;
                g_ff_cnt++;
            }
        } else {
            fog_follow(now, 0u);
            if ((uint32_t)(now - g_fog_lit_t0) >= (period - lit_ms)) {
                g_fog_lit    = true;
                g_fog_lit_t0 = now;
            }
        }
        return;
    }
    if (!g_ff_on) {                          // App 关了：收手清账"""))

patch("main.cpp", MAIN)
print("done")