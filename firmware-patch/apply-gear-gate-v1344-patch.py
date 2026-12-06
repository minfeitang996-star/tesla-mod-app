#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
v13.44 补丁（基于 v13.43 树）：把「发不出去」拆成说得清的原因

v13.43 实车界面报「发不出去（总线闸门挡住）」，一帧都没出去。追下去发现根因是
板子处在 Listen-Only（只读）模式：

    dispatch_clicks() 单击 → op_mode = OpMode_ListenOnly → prefs_save()
    → can_set_all_listen_only(true)
    → TwaiDriver::send() 第一行 `if (listen_only_) return false;`

只读模式还会写进 prefs，重启照样只读。于是所有注入（雾灯 / 双闪 / 开箱）全部
在第一行被拒，界面只能看到一句含糊的「发不出去」。

这一版不猜、不绕，直接把闸门原因摊到台面上：

  fog_tx 先问 mm_tx_gate_block()
     1 (Listen-Only)  -> block = 11  「板子在只读模式」
     2 (autopark)     -> block = 12  「自动泊车占着发送」
     3 (OTA)          -> block = 13  「OTA 升级中」

  真的发出去但被驱动拒了，仍旧是 5（总线拒收/没应答），跟只读区分开。

另外：只读模式不只卡雾灯，双闪和开箱一样发不出去。所以 App 顶部会把模式标出来，
不必等某个功能点不动才回头怀疑模式。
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

# ── 1) fog_tx：先问闸门，把原因分开 ───────────────────────────────────────
MAIN.append((
"""static bool fog_tx(uint32_t now, uint8_t on) {
    if (!g_hz_3f5_ok || (uint32_t)(now - g_hz_3f5_ms) > 3000u) { g_fog_block = 4u; return false; }""",
"""static bool fog_tx(uint32_t now, uint8_t on) {
    if (!g_hz_3f5_ok || (uint32_t)(now - g_hz_3f5_ms) > 3000u) { g_fog_block = 4u; return false; }
    // [v13.44] 发送闸门先问一句：只读 / 自动泊车 / OTA 这三种情况驱动会直接拒发，
    // 那时候发多少帧都是零，界面必须说清是哪一种，不能再含糊成「发不出去」。
    {
        uint8_t gate = mm_tx_gate_block();
        if (gate != 0u) { g_fog_block = (uint8_t)(10u + gate); return false; }
    }"""))

# ── 2) 注释补一句 block 码表 ──────────────────────────────────────────────
MAIN.append((
"""static uint8_t  g_fog_block  = 0;        // 0 正常 4 车没醒/底片过期 5 发不出去 6 大灯没开 7 车不认""",
"""static uint8_t  g_fog_block  = 0;        // 0 正常 4 车没醒/底片过期 5 总线拒收 6 大灯没开 7 车不认
                                         // [v13.44] 11 只读模式 12 自动泊车占发送 13 OTA 升级中"""))

patch("main.cpp", MAIN)
print("done")
