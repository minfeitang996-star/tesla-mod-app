#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.21 座椅腰托按摩：学人手真帧 → 原样复读

v13.20 实车：按摩不动，但人手按腰托键时诊断计数会涨 ⇒ 腰托开关确实走这条 CAN，
问题在“我们造的帧座椅模块不认”。0x3C2 里 byte7（静止 0x45）很可能带 CRC/计数，
只改 byte3 会让整帧失效。

这一版不再自己造帧：按摩关着时，人手按四个方向各一次，板子把那一帧 8 字节整帧
原样存下来（人按 → 车自己认的帧，CRC 一定是对的）；按摩时把存下来的帧原样复读，
松开复读原车静止帧。学不会就退回 v13.20 的造帧方式，不退化。
"""
import io, os, sys

MARK = "[v13.21]"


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
            "static uint8_t  g_mm_sw_b3     = 0;\n",
            "static uint8_t  g_mm_sw_b3     = 0;\n"
            "// [v13.21] 学人手真帧：四个方向各存一帧原车 8 字节（人按的时候车自己认的）\n"
            "static uint8_t  g_mm_learn[4][CAN_FRAME_MAX_DATA_LEN];\n"
            "static bool     g_mm_learn_ok[4] = { false, false, false, false };\n"
            "static uint8_t  g_mm_learn_idle[CAN_FRAME_MAX_DATA_LEN];\n"
            "static bool     g_mm_learn_idle_ok = false;\n"
            "static uint8_t  g_mm_learn_last[CAN_FRAME_MAX_DATA_LEN];\n"
            "static uint32_t g_mm_learn_cnt = 0;\n"
            "\n"
            "// 静止基线（byte3 == 0x55）与四个方向的“按住帧”都只学一次；\n"
            "// 只在按摩关着时学，否则会把自己发的帧当成“人按的”。\n"
            "static void mm_learn_frame(const CanFrame *fr) {\n"
            "    uint8_t b3 = (uint8_t)(fr->data[3]);\n"
            "    if (b3 == 0x55u && !g_mm_learn_idle_ok) {\n"
            "        memcpy(g_mm_learn_idle, fr->data, CAN_FRAME_MAX_DATA_LEN);\n"
            "        g_mm_learn_idle_ok = true;\n"
            "    }\n"
            "    for (uint8_t d = 0u; d < 4u; d++) {\n"
            "        if (!g_mm_learn_ok[d] && (((b3 >> (d * 2u)) & 3u) == 2u)) {\n"
            "            memcpy(g_mm_learn[d], fr->data, CAN_FRAME_MAX_DATA_LEN);\n"
            "            g_mm_learn_ok[d] = true;\n"
            "            memcpy(g_mm_learn_last, fr->data, CAN_FRAME_MAX_DATA_LEN);\n"
            "            g_mm_learn_cnt++;\n"
            "        }\n"
            "    }\n"
            "}\n",
            path)

    w = one(w,
            "            uint8_t b3 = (uint8_t)(frame->data[3]);\n",
            "            uint8_t b3 = (uint8_t)(frame->data[3]);\n"
            "            mm_learn_frame(frame);                  // [v13.21] 顺手把人手真帧学下来\n",
            path)

    w = one(w,
            "    memcpy(f.data, g_mm_3c2_m0, CAN_FRAME_MAX_DATA_LEN);\n"
            "    f.data[0] = (uint8_t)(f.data[0] & 0xFCu);\n"
            "    {   // [v13.20] 只翻这一格，另外三格保留原车值（0x55 = 01=松开），不要清 0\n"
            "        uint8_t sh = (uint8_t)((dir & 0x03u) * 2u);\n"
            "        f.data[3] = (uint8_t)((g_mm_3c2_m0[3] & (uint8_t)~(3u << sh)) |\n"
            "                              (uint8_t)((val & 0x03u) << sh));\n"
            "    }\n",
            "    if (val == 2u && g_mm_learn_ok[dir & 0x03u]) {      // [v13.21] 按住：原样复读人按的那一帧\n"
            "        memcpy(f.data, g_mm_learn[dir & 0x03u], CAN_FRAME_MAX_DATA_LEN);\n"
            "    } else if (val == 1u && g_mm_learn_idle_ok) {       // 松开：原样复读原车静止帧\n"
            "        memcpy(f.data, g_mm_learn_idle, CAN_FRAME_MAX_DATA_LEN);\n"
            "    } else {                                            // 没学过：退回 v13.20 造帧\n"
            "        memcpy(f.data, g_mm_3c2_m0, CAN_FRAME_MAX_DATA_LEN);\n"
            "        f.data[0] = (uint8_t)(f.data[0] & 0xFCu);\n"
            "        uint8_t sh = (uint8_t)((dir & 0x03u) * 2u);\n"
            "        f.data[3] = (uint8_t)((g_mm_3c2_m0[3] & (uint8_t)~(3u << sh)) |\n"
            "                              (uint8_t)((val & 0x03u) << sh));\n"
            "    }\n",
            path)

    w = one(w,
            "// [v13.20] 诊断用的几个读数\n",
            "// [v13.21] 学会程度 + 最近学会帧\n"
            "uint8_t mm_learn_get(void) {\n"
            "    uint8_t m = 0u;\n"
            "    for (uint8_t d = 0u; d < 4u; d++) if (g_mm_learn_ok[d]) m = (uint8_t)(m | (1u << d));\n"
            "    return m;\n"
            "}\n"
            "uint32_t mm_learn_cnt_get(void) { return g_mm_learn_cnt; }\n"
            "const char *mm_learn_hex(void) {\n"
            "    static const char *H = \"0123456789ABCDEF\";\n"
            "    static char b[17];\n"
            "    for (int i = 0; i < 8; i++) {\n"
            "        b[i * 2] = H[(g_mm_learn_last[i] >> 4) & 0x0F];\n"
            "        b[i * 2 + 1] = H[g_mm_learn_last[i] & 0x0F];\n"
            "    }\n"
            "    b[16] = 0;\n"
            "    return b;\n"
            "}\n"
            "\n"
            "// [v13.20] 诊断用的几个读数\n",
            path)

    write(path, w)
    print("main.cpp OK")


def patch_web(root):
    path = os.path.join(root, "esp32", ".firmware", "web_dashboard.cpp")
    m = read(path)
    if "mm_learn_hex" in m:
        print("web 已含 v13.21 字段")
        return
    old = '                j += "\\"mm_sw_age\\":"; j += (int)mm_sw_age_ms(); j += \',\';'
    new = (old + "\n"
           "                extern uint8_t mm_learn_get(void);\n"
           "                extern uint32_t mm_learn_cnt_get(void);\n"
           "                extern const char *mm_learn_hex(void);\n"
           "                j += \"\\\"mm_learn\\\":\";    j += (int)mm_learn_get(); j += ',';\n"
           "                j += \"\\\"mm_learn_cnt\\\":\"; j += (int)mm_learn_cnt_get(); j += ',';\n"
           "                j += \"\\\"mm_learn_hex\\\":\\\"\"; j += mm_learn_hex(); j += \"\\\",\";")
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
