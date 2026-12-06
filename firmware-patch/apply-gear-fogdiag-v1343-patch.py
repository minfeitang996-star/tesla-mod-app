#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
v13.43 补丁（基于 v13.42 树）：雾灯「发得出去 / 车认不认」自检 + 界面可见

实车反馈：近光已开、App 点「前雾灯间隔闪」，车灯没动静，界面上也看不到任何数字。

两件事一起改：

1) 为什么看不到 —— v13.42 只把 ess_n / fog_blk / ff_n 写进了 JSON，网页和 App
   都没有渲染它们的元素。这一版把结论直接写成一句话放在界面上，
   用户不用去看 JSON，也不用记 block 数字。

2) 为什么没反应 —— v13.42 里 fog_tx 有一道硬门：读不到近光位（0x3F5 byte4
   bit2）就 return，一帧都不发。用户车里要是「自动大灯 / 日行灯 / 示宽灯」而不是
   真正压到近光档，这道门会一直把帧拦下，表现就是「点了完全没动」。
   更根本的问题：0x3F5 是前车身自己上报的灯状态（v13.8 / v13.35 注释都这么写），
   注入它到底认不认，一直没有被观测过。所以这一版不再「闷头发帧 + 报个帧数」，
   而是发之前先记下车自己报的雾灯位，发够帧数后回来看这个位变没变：

     变  了 -> 车认账（注入有效，功能可用）
     没  变 -> 车不认（状态帧注入对前灯无效，必须去找命令帧）

   近光位从「硬拦」降级为「只做提示」，照发，不再让一帧都出不去。

3) 顺带把首轮注入改成连发 3 帧（间隔 10ms）。单帧容易被车身当成抖动丢掉，
   这个位没有 counter、没有 CRC，连发不会撞号。

判定值：g_fog_verdict  0 还没结论 / 1 车认了 / 2 车不认
阻值：  g_fog_block    0 正常 / 4 没收到灯光帧 / 5 发不出去 / 6 没读到近光 / 7 车不认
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

locate()

# ── 1) 宏 ──────────────────────────────────────────────────────────────────
MAIN.append((
"""#define FOG_BIT_LOWBEAM  0x04u      // 0x3F5 byte4 bit2 = 近光灯（雾灯只在大灯亮时生效）""",
"""#define FOG_BIT_LOWBEAM  0x04u      // 0x3F5 byte4 bit2 = 近光灯（雾灯只在大灯亮时生效）

// ── [v13.43] 雾灯自检 ──────────────────────────────────────────────────────
#define FOG_BURST        3u         // 首轮连发帧数（单帧容易被车身当抖动丢掉）
#define FOG_BURST_GAP_MS 10u        // 连发间隔
#define FOG_VERIFY_MS    900u       // 发出后多久回来查车自己报的灯位
#define FOG_VERIFY_MIN   4u         // 至少发到这么多帧才敢下「车不认」的结论"""))

# ── 2) 状态变量 ────────────────────────────────────────────────────────────
MAIN.append((
"""static uint8_t  g_fog_block  = 0;        // 0 正常 4 车没醒/底片过期 5 发不出去 6 大灯没开""",
"""static uint8_t  g_fog_block  = 0;        // 0 正常 4 车没醒/底片过期 5 发不出去 6 大灯没开 7 车不认
// ── [v13.43] 雾灯自检：发之前记下车报的位，发够帧数回来看变没变 ──────────────
static uint8_t  g_fog_seen0   = 0;       // 本轮第一帧发出前，车自己报的雾灯位
static uint32_t g_fog_try_t0  = 0;       // 本轮第一帧发出时刻
static uint32_t g_fog_sent    = 0;       // 本轮已发帧数
static uint32_t g_fog_last_tx = 0;       // 上一次往总线发雾灯帧的时刻（自己避让用）
static uint8_t  g_fog_burst   = 0;       // 还剩几帧连发
static uint8_t  g_fog_verdict = 0;       // 0 还没结论 1 车认了 2 车不认
static uint8_t  g_fog_lowbeam = 0;       // 发的时候近光位是不是 1（0 = 没读到近光，只提示不拦）"""))

# ── 3) fog_tx / fog_tick 整块替换 ──────────────────────────────────────────
OLD_FOG = """// ── [v13.42] 雾灯间隔闪：抄 0x3F5 真帧，只改 byte4 的雾灯位，跟随注入 ──────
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
}"""

NEW_FOG = """// ── [v13.42→v13.43] 雾灯间隔闪：抄 0x3F5 真帧，只改 byte4 的雾灯位 ──────────
// 0x3F5 是前车身自己上报的灯状态（v13.8 / v13.35 注释均已断言），注入它认不认
// 以前没观测过。v13.43 不再闷头发帧：发之前记下车报的雾灯位，发够帧数后回来
// 看这个位变没变——变了才算车认账，没变就是这条线上改不动前灯。
// 近光位从「硬拦」降级成「只提示」，因为硬拦会让一帧都出不去，表现为点了没反应。
static bool fog_tx(uint32_t now, uint8_t on) {
    if (!g_hz_3f5_ok || (uint32_t)(now - g_hz_3f5_ms) > 3000u) { g_fog_block = 4u; return false; }
    if (g_fog_burst == 0u && (uint32_t)(now - g_hz_3f5_ms) < HZ_BTN_GUARD_MS) return false;  // 车刚发过，别撞
    if ((uint32_t)(now - g_fog_last_tx) < FOG_BURST_GAP_MS) return false;                     // 自己别连撞
    CanFrame f = {};
    f.id = HZ_ID; f.ext = 0; f.req = 0; f.dlc = 8;
    memcpy(f.data, g_hz_3f5, 8);
    if (on) f.data[4] |= FOG_BIT_FRONT;
    else    f.data[4] &= (uint8_t)~FOG_BIT_FRONT;
    if (g_hz_active || g_btn_busy) f.data[0] |= 0x10u;   // 双闪正闪时把它的相位位保住
    if (!send_on_bus(g_hz_3f5_bus, f)) { g_fog_block = 5u; return false; }
    g_fog_last_tx = now;
    g_fog_block   = 0u;
    return true;
}

static void fog_tick(uint32_t now) {
    if (!g_ff_on) {                          // App 关了：收手清账
        if (g_fog_lit) { fog_tx(now, 0u); g_fog_lit = false; }
        g_fog_next = now; g_fog_lit_t0 = 0u; g_fog_block = 0u;
        g_fog_burst = 0u; g_fog_sent = 0u; g_fog_verdict = 0u;
        return;
    }
    if (!g_hz_3f5_ok || (uint32_t)(now - g_hz_3f5_ms) > 3000u) {
        g_fog_burst = 0u;
        if (g_fog_sent == 0u) g_fog_block = 4u;
        return;
    }

    // 第一帧：先记车报的位，再发
    if (g_fog_sent == 0u) {
        if ((int32_t)(now - g_fog_next) < 0) return;      // 失败后 300ms 再试，不空转
        g_fog_lowbeam = (g_hz_3f5[4] & FOG_BIT_LOWBEAM) ? 1u : 0u;
        g_fog_seen0   = (g_hz_3f5[4] & FOG_BIT_FRONT)   ? 1u : 0u;
        g_fog_verdict = 0u;
        if (!fog_tx(now, 1u)) { g_fog_next = now + 300u; return; }
        g_fog_try_t0 = now;
        g_fog_sent   = 1u;
        g_fog_burst  = (uint8_t)(FOG_BURST - 1u);
        g_fog_lit    = true;
        g_fog_lit_t0 = now;
        g_fog_next   = now + FOG_REFRESH_MS;
        g_ff_cnt++;
        return;
    }

    // 连发补强：头几帧贴着发，别让车身当抖动丢掉
    if (g_fog_burst > 0u && (uint32_t)(now - g_fog_last_tx) >= FOG_BURST_GAP_MS) {
        if (fog_tx(now, 1u)) { g_fog_sent++; g_fog_burst--; }
    }

    // 自检：发够帧数 + 等够时间，看车自己报的雾灯位有没有跟着变
    if (g_fog_verdict == 0u && g_fog_sent >= FOG_VERIFY_MIN &&
        (uint32_t)(now - g_fog_try_t0) >= FOG_VERIFY_MS) {
        uint8_t nowfront = (g_hz_3f5[4] & FOG_BIT_FRONT) ? 1u : 0u;
        if (nowfront != g_fog_seen0) {
            g_fog_verdict = 1u;              // 车认账
            g_fog_block   = 0u;
        } else {
            g_fog_verdict = 2u;              // 发了没反应
            g_fog_block   = 7u;
        }
    }

    // 亮灭循环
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
            g_fog_next = now + 300u;
        }
    }
}"""

MAIN.append((OLD_FOG, NEW_FOG))

# ── 4) 读口 ────────────────────────────────────────────────────────────────
MAIN.append((
"""uint32_t ff_cnt_get(void)      { return g_ff_cnt; }""",
"""uint32_t ff_cnt_get(void)      { return g_ff_cnt; }
// ── [v13.43] 雾灯自检回执：0 还没结论 1 车认了 2 车不认 ─────────────────────
uint8_t  fog_verdict_get(void) { return g_fog_verdict; }
uint32_t fog_sent_get(void)    { return g_fog_sent; }
uint8_t  fog_lowbeam_get(void) { return g_fog_lowbeam; }"""))

patch("main.cpp", MAIN)


WEB = []

# ── 5) web：extern + JSON ──────────────────────────────────────────────────
WEB.append((
"""extern uint8_t  fog_block_get(void);
extern uint32_t ff_cnt_get(void);""",
"""extern uint8_t  fog_block_get(void);
extern uint8_t  fog_verdict_get(void);      // [v13.43] 雾灯自检结论 0 待判 1 车认 2 车不认
extern uint32_t fog_sent_get(void);         // [v13.43] 本轮已发帧数
extern uint8_t  fog_lowbeam_get(void);      // [v13.43] 发的时候近光位有没有读到
extern uint32_t ff_cnt_get(void);"""))

WEB.append((
"""                j += "\\"ff_n\\":";      j += (int)ff_cnt_get();       j += ',';   // [v13.42]""",
"""                j += "\\"ff_n\\":";      j += (int)ff_cnt_get();       j += ',';   // [v13.42]
                j += "\\"fog_v\\":";     j += (int)fog_verdict_get();  j += ',';   // [v13.43] 0 待判 1 车认 2 车不认
                j += "\\"fog_s\\":";     j += (int)fog_sent_get();     j += ',';   // [v13.43] 本轮已发帧
                j += "\\"fog_lb\\":";    j += (int)fog_lowbeam_get();  j += ',';   // [v13.43] 近光位读到没"""))

patch("web_dashboard.cpp", WEB)

print("done")
