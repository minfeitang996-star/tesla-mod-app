#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.20 座椅腰托按摩：按真实编码改写 + 按住期间密发 + 腰托通道诊断

v13.19 实车无效（帧发了 492 条，座椅不动）。查录帧发现原车 0x3C2 mux0 的
byte3 静止恒为 0x55（四格都是 01 = SWITCH_OFF），而 v13.19 是
    data[3] = (val & 3) << (dir*2)
等于把另外三格清成 00（SNA），松手时整字节变 0x00 —— 对座椅模块来说这一帧
可能直接当无效帧丢掉。本版改成“保留原车三格、只翻转目标格”，
松手就回到原样的 0x55；按住期间 100ms 密发一次，尽量把 ON 占满。

同时加诊断：统计“未开按摩时原车 byte3 相对静止值的变化次数”。
关掉按摩手按腰托键，若次数一直是 0，说明腰托开关根本不在这条 CAN 上。
"""
import io, os, sys

MARK = "[v13.20]"


def read(p):
    with io.open(p, "r", encoding="utf-8") as f:
        return f.read()


def write(p, t):
    with io.open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(t)


def one(t, old, new, path):
    n = t.count(old)
    if n != 1:
        raise SystemExit("命中 %d 次（应为 1）：%r @ %s" % (n, old[:80], path))
    return t.replace(old, new, 1)


def patch_main(root):
    path = os.path.join(root, "esp32", ".firmware", "main.cpp")
    m = read(path)
    if MARK in m:
        print("main.cpp 已含 %s" % MARK)
        return
    w = m

    w = one(w,
            "#define MM_TAP_HOLD_MS     450u\n"
            "#define MM_TAP_GAP_MS      250u\n",
            "#define MM_TAP_HOLD_MS     800u      // [v13.20] 真人一下约 0.7-0.9s\n"
            "#define MM_TAP_GAP_MS      350u      // [v13.20] 松手歇一下\n"
            "#define MM_TAP_DENSE_MS    100u      // [v13.20] 按住期间每 100ms 重发一帧“按住”\n",
            path)

    w = one(w,
            "static uint32_t g_mm_taps      = 0;     // 已按键次数\n",
            "static uint32_t g_mm_taps      = 0;     // 已按键次数\n"
            "static uint32_t g_mm_next_tx   = 0;     // [v13.20] 按住期间下一帧密发时刻\n",
            path)

    # 诊断变量必须声明在 mm_capture 之前（capture 在按摩段之前定义）
    w = one(w,
            "static uint32_t g_mm_m0_seq = 0;   // [v13.19] mux0 帧序号（按摩跟帧用）\n",
            "static uint32_t g_mm_m0_seq = 0;   // [v13.19] mux0 帧序号（按摩跟帧用）\n"
            "// [v13.20] 诊断：原车 mux0 的 byte3 静止恒为 0x55（四格都是 01=松开）。\n"
            "// 人按腰托键时这一字节必然变形；记变化次数与最后值，判“腰托开关在不在 CAN 上”。\n"
            "static uint8_t  g_mm_b3_last   = 0;\n"
            "static bool     g_mm_b3_init   = false;\n"
            "static uint32_t g_mm_sw_cnt    = 0;\n"
            "static uint32_t g_mm_sw_ms     = 0;\n"
            "static uint8_t  g_mm_sw_b3     = 0;\n",
            path)

    w = one(w,
            "        g_mm_m0_seq++;                              // [v13.19]\n",
            "        g_mm_m0_seq++;                              // [v13.19]\n"
            "        if (!g_mm_on) {                             // [v13.20] 只统计人手的帧，不算自己发的\n"
            "            uint8_t b3 = (uint8_t)(frame->data[3]);\n"
            "            if (!g_mm_b3_init) { g_mm_b3_init = true; g_mm_b3_last = b3; }\n"
            "            else if (b3 != g_mm_b3_last) {\n"
            "                g_mm_b3_last = b3;\n"
            "                g_mm_sw_cnt++;\n"
            "                g_mm_sw_ms = millis();\n"
            "                g_mm_sw_b3 = b3;\n"
            "            }\n"
            "        }\n",
            path)

    w = one(w,
            "    f.data[3] = (uint8_t)((val & 0x03u) << ((dir & 0x03u) * 2u));   // [v13.19] 只按这一格\n",
            "    {   // [v13.20] 只翻这一格，另外三格保留原车值（0x55 = 01=松开），不要清 0\n"
            "        uint8_t sh = (uint8_t)((dir & 0x03u) * 2u);\n"
            "        f.data[3] = (uint8_t)((g_mm_3c2_m0[3] & (uint8_t)~(3u << sh)) |\n"
            "                              (uint8_t)((val & 0x03u) << sh));\n"
            "    }\n",
            path)

    w = one(w,
            "    mm_send_3c2(g_mm_dir, 2u);                  // 第一帧立刻按住\n"
            "    g_mm_last_seq = g_mm_m0_seq;\n"
            "}\n",
            "    mm_send_3c2(g_mm_dir, 2u);                  // 第一帧立刻按住\n"
            "    g_mm_last_seq = g_mm_m0_seq;\n"
            "    g_mm_next_tx  = now + MM_TAP_DENSE_MS;      // [v13.20]\n"
            "}\n",
            path)

    w = one(w,
            "    if (g_mm_state == 1u) {                     // 按住：跟着原车每帧补一帧“按住”\n"
            "        if (g_mm_m0_seq != g_mm_last_seq) {\n"
            "            g_mm_last_seq = g_mm_m0_seq;\n"
            "            mm_send_3c2(g_mm_dir, 2u);\n"
            "        }\n",
            "    if (g_mm_state == 1u) {                     // [v13.20] 按住：原车每帧补一帧 + 每 100ms 密发\n"
            "        if (g_mm_m0_seq != g_mm_last_seq) {\n"
            "            g_mm_last_seq = g_mm_m0_seq;\n"
            "            mm_send_3c2(g_mm_dir, 2u);\n"
            "            g_mm_next_tx = now + MM_TAP_DENSE_MS;\n"
            "        } else if ((int32_t)(now - g_mm_next_tx) >= 0) {\n"
            "            mm_send_3c2(g_mm_dir, 2u);\n"
            "            g_mm_next_tx = now + MM_TAP_DENSE_MS;\n"
            "        }\n",
            path)

    w = one(w,
            "uint32_t mm_left_s_get(void) {",
            "// [v13.20] 诊断用的几个读数\n"
            "uint8_t  mm_b3_get(void)    { return (uint8_t)g_mm_3c2_m0[3]; }\n"
            "uint32_t mm_sw_cnt_get(void){ return g_mm_sw_cnt; }\n"
            "uint8_t  mm_sw_b3_get(void) { return g_mm_sw_b3; }\n"
            "uint32_t mm_sw_age_ms(void){ return g_mm_sw_cnt ? (uint32_t)(millis() - g_mm_sw_ms) : 60000u; }\n"
            "\n"
            "uint32_t mm_left_s_get(void) {",
            path)

    write(path, w)
    print("main.cpp OK")


def patch_web(root):
    path = os.path.join(root, "esp32", ".firmware", "web_dashboard.cpp")
    m = read(path)
    if "mm_sw_b3" in m:
        print("web 已含 v13.20 字段")
        return
    old = '                j += "\\"mm_left\\":";   j += (int)mm_left_s_get(); j += \',\';'
    new = (old + "\n"
           "                extern uint8_t  mm_b3_get(void);\n"
           "                extern uint32_t mm_sw_cnt_get(void);\n"
           "                extern uint8_t  mm_sw_b3_get(void);\n"
           "                extern uint32_t mm_sw_age_ms(void);\n"
           "                j += \"\\\"mm_b3\\\":\";    j += (int)mm_b3_get();    j += ',';\n"
           "                j += \"\\\"mm_sw\\\":\";    j += (int)mm_sw_cnt_get(); j += ',';\n"
           "                j += \"\\\"mm_sw_b3\\\":\"; j += (int)mm_sw_b3_get(); j += ',';\n"
           "                j += \"\\\"mm_sw_age\\\":\"; j += (int)mm_sw_age_ms(); j += ',';")
    w = one(m, old, new, path)
    write(path, w)
    print("web_dashboard.cpp OK")


def main(root):
    if not os.path.isdir(os.path.join(root, "esp32", ".firmware")):
        raise SystemExit("找不到固件目录：%s" % root)
    patch_main(root)
    patch_web(root)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
