#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.23 双击节奏可选：快 150/150、慢 500/500、标准 180/140

背景：抓包在 9/10 与 13/14 上都没抓到模块的任何报文，用户判定模块就在 9/10 上。
于是不再抓，改成让板子在 0x3C2 上把「连按两下」演出去 —— 模块看到两下就自己启动按摩。

模块判定双击的节奏我们不知道（可能按真人 150ms 快按，也可能按 500ms 慢按），
所以这一版把节奏做成可调，App 上三个按钮各试一次，哪个动起来就固定哪个。

帧还是走 v13.21 学到的真人帧原样复读（00 55 55 65 00 00 59 45 / 松松帧 00 55 55 55 00 00 59 45）。
新增状态：mt_mode（0=标准 1=快 2=慢）、mt_frames（本次触发发出去的帧数）。
"""
import io, os, sys

MARK = "[v13.23]"


def read(p):
    with io.open(p, "r", encoding="utf-8") as f:
        return f.read()


def write(p, t):
    with io.open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(t)


def one(t, old, new, path):
    n = t.count(old)
    if n != 1:
        raise SystemExit("命中 %d 次（应为 1）：%r @ %s" % (n, old[:90], path))
    return t.replace(old, new, 1)


OLD_STAGE_SET = (
    "// [v13.22] 双击触发 —— \u53ea\u53d1\u4eba\u624b\u90a3\u4e24\u4e0b\uff0c"
    "\u5269\u4e0b\u7684\u4ea4\u7ed9\u5ea7\u6905\u81ea\u5df1\u7684\u6309\u6469\u7a0b\u5e8f\n"
    "static void mt_stage_set(uint8_t st, uint32_t now) {\n"
    "    g_mt_stage = st;\n"
    "    if (st == 1u || st == 3u) {                 // \u6309\u4f4f\uff1a\u7acb\u523b\u4e00\u5e27\uff0c\u4e4b\u540e\u6bcf 100ms \u8865\n"
    "        g_mt_end     = now + MT_PRESS_MS;\n"
    "        g_mt_next_tx = now + MT_DENSE_MS;\n"
    "        g_mt_seq     = g_mm_m0_seq;\n"
    "        mm_send_3c2(MM_DIR_IN, 2u);\n"
    "    } else if (st == 2u) {                      // \u4e24\u4e0b\u4e4b\u95f4\u677e\u624b\n"
    "        g_mt_end = now + MT_GAP_MS;\n"
    "        mm_send_3c2(MM_DIR_IN, 1u);\n"
    "    } else if (st == 4u) {                      // \u7b2c\u4e8c\u4e0b\u4e4b\u540e\u677e\u624b\u505c\u4f4f\n"
    "        g_mt_end = now + MT_SETTLE_MS;\n"
    "        mm_send_3c2(MM_DIR_IN, 1u);\n"
    "    } else {\n"
    "        g_mt_on    = false;\n"
    "        g_mt_stage = 0u;\n"
    "    }\n"
    "}\n"
)

NEW_STAGE_SET = (
    "// [v13.22] \u53cc\u51fb\u89e6\u53d1 \u2014\u2014 \u53ea\u53d1\u4eba\u624b\u90a3\u4e24\u4e0b\uff0c"
    "\u5269\u4e0b\u7684\u4ea4\u7ed9\u5ea7\u6905\u81ea\u5df1\u7684\u6309\u6469\u7a0b\u5e8f\n"
    "// [v13.23] \u8282\u594f\u6539\u6210\u53d8\u91cf\uff0c\u5feb/\u6162/\u6807\u51c6\u4e09\u6863\u73b0\u573a\u8bd5\n"
    "static void mt_stage_set(uint8_t st, uint32_t now) {\n"
    "    g_mt_stage = st;\n"
    "    if (st == 1u || st == 3u) {                 // \u6309\u4f4f\uff1a\u7acb\u523b\u4e00\u5e27\uff0c\u4e4b\u540e\u5bc6\u53d1\u8865\n"
    "        g_mt_end     = now + g_mt_press_ms;\n"
    "        g_mt_next_tx = now + g_mt_dense_ms;\n"
    "        g_mt_seq     = g_mm_m0_seq;\n"
    "        mm_send_3c2(MM_DIR_IN, 2u);\n"
    "        g_mt_frames++;\n"
    "    } else if (st == 2u) {                      // \u4e24\u4e0b\u4e4b\u95f4\u677e\u624b\n"
    "        g_mt_end = now + g_mt_gap_ms;\n"
    "        mm_send_3c2(MM_DIR_IN, 1u);\n"
    "        g_mt_frames++;\n"
    "    } else if (st == 4u) {                      // \u7b2c\u4e8c\u4e0b\u4e4b\u540e\u677e\u624b\u505c\u4f4f\n"
    "        g_mt_end = now + MT_SETTLE_MS;\n"
    "        mm_send_3c2(MM_DIR_IN, 1u);\n"
    "        g_mt_frames++;\n"
    "    } else {\n"
    "        g_mt_on    = false;\n"
    "        g_mt_stage = 0u;\n"
    "    }\n"
    "}\n"
)

OLD_TICK = (
    "    if (g_mt_stage == 1u || g_mt_stage == 3u) {  // \u6309\u4f4f\u671f\u95f4\u5bc6\u53d1\n"
    "        if (g_mm_m0_seq != g_mt_seq) {\n"
    "            g_mt_seq     = g_mm_m0_seq;\n"
    "            mm_send_3c2(MM_DIR_IN, 2u);\n"
    "            g_mt_next_tx = now + MT_DENSE_MS;\n"
    "        } else if ((int32_t)(now - g_mt_next_tx) >= 0) {\n"
    "            mm_send_3c2(MM_DIR_IN, 2u);\n"
    "            g_mt_next_tx = now + MT_DENSE_MS;\n"
    "        }\n"
    "    }\n"
)

NEW_TICK = (
    "    if (g_mt_stage == 1u || g_mt_stage == 3u) {  // \u6309\u4f4f\u671f\u95f4\u5bc6\u53d1\n"
    "        if (g_mm_m0_seq != g_mt_seq) {\n"
    "            g_mt_seq     = g_mm_m0_seq;\n"
    "            mm_send_3c2(MM_DIR_IN, 2u);\n"
    "            g_mt_frames++;\n"
    "            g_mt_next_tx = now + g_mt_dense_ms;\n"
    "        } else if ((int32_t)(now - g_mt_next_tx) >= 0) {\n"
    "            mm_send_3c2(MM_DIR_IN, 2u);\n"
    "            g_mt_frames++;\n"
    "            g_mt_next_tx = now + g_mt_dense_ms;\n"
    "        }\n"
    "    }\n"
)


def patch_main(root):
    path = os.path.join(root, "esp32", ".firmware", "main.cpp")
    m = read(path)
    if MARK in m:
        print("main.cpp 已含 %s" % MARK)
        return
    w = m

    # 1) 新增节奏变量（必须在 mt_stage_set 之前）
    w = one(w,
            "static uint32_t g_mt_cnt     = 0;       // \u5df2\u89e6\u53d1\u591a\u5c11\u6b21\n",
            "static uint32_t g_mt_cnt     = 0;       // \u5df2\u89e6\u53d1\u591a\u5c11\u6b21\n"
            "\n"
            "// [v13.23] \u53cc\u51fb\u8282\u594f\u4e09\u6863\uff1a0=\u6807\u51c6180/140 1=\u5feb150/150 2=\u6162500/500\n"
            "static uint16_t g_mt_press_ms = MT_PRESS_MS;\n"
            "static uint16_t g_mt_gap_ms   = MT_GAP_MS;\n"
            "static uint16_t g_mt_dense_ms = MT_DENSE_MS;\n"
            "static uint8_t  g_mt_mode     = 0u;\n"
            "static uint32_t g_mt_frames   = 0;      // \u672c\u6b21\u89e6\u53d1\u4e00\u5171\u53d1\u51fa\u53bb\u591a\u5c11\u5e27\n",
            path)

    # 2) 状态机改用变量 + 计帧
    w = one(w, OLD_STAGE_SET, NEW_STAGE_SET, path)
    w = one(w, OLD_TICK, NEW_TICK, path)

    # 3) 带节奏参数的触发入口（放在读数之前，保证 mm_dtap_trigger 已声明）
    w = one(w,
            "// [v13.22] \u89e6\u53d1\u72b6\u6001\u8bfb\u6570\n",
            "// [v13.23] \u5e26\u8282\u594f\u53c2\u6570\u7684\u89e6\u53d1\uff1a1=\u5feb 2=\u6162 \u5176\u4ed6=\u6807\u51c6\n"
            "void mm_dtap_trigger2(uint8_t mode) {\n"
            "    if (mode == 1u) {          // \u5feb\u53cc\u51fb\uff1a\u6309 150 / \u677e 150\uff0c\u6309\u4f4f\u671f\u95f4\u6bcf 40ms \u8865\u4e00\u5e27\n"
            "        g_mt_press_ms = 150u;\n"
            "        g_mt_gap_ms   = 150u;\n"
            "        g_mt_dense_ms = 40u;\n"
            "    } else if (mode == 2u) {   // \u6162\u53cc\u51fb\uff1a\u6309 500 / \u677e 500\n"
            "        g_mt_press_ms = 500u;\n"
            "        g_mt_gap_ms   = 500u;\n"
            "        g_mt_dense_ms = 100u;\n"
            "    } else {                   // \u6807\u51c6\uff1av13.22 \u539f\u8282\u594f\n"
            "        g_mt_press_ms = MT_PRESS_MS;\n"
            "        g_mt_gap_ms   = MT_GAP_MS;\n"
            "        g_mt_dense_ms = MT_DENSE_MS;\n"
            "    }\n"
            "    g_mt_mode   = mode;\n"
            "    g_mt_frames = 0;\n"
            "    mm_dtap_trigger();\n"
            "}\n"
            "\n"
            "// [v13.22] \u89e6\u53d1\u72b6\u6001\u8bfb\u6570\n",
            path)

    # 4) 读数
    w = one(w,
            "uint32_t mt_cnt_get(void)   { return g_mt_cnt; }\n",
            "uint32_t mt_cnt_get(void)   { return g_mt_cnt; }\n"
            "uint8_t  mt_mode_get(void)   { return g_mt_mode; }      // [v13.23]\n"
            "uint32_t mt_frames_get(void) { return g_mt_frames; }    // [v13.23]\n",
            path)

    write(path, w)
    print("main.cpp OK")


def patch_web(root):
    path = os.path.join(root, "esp32", ".firmware", "web_dashboard.cpp")
    m = read(path)
    if "mt_frames_get" in m:
        print("web 已含 v13.23 字段")
        return
    w = m

    old = '                j += "\\"mt_cnt\\":";   j += (int)mt_cnt_get();   j += \',\';'
    new = (old + "\n"
           "                extern uint8_t  mt_mode_get(void);\n"
           "                extern uint32_t mt_frames_get(void);\n"
           "                j += \"\\\"mt_mode\\\":\";   j += (int)mt_mode_get();   j += ',';\n"
           "                j += \"\\\"mt_frames\\\":\"; j += (int)mt_frames_get(); j += ',';")
    w = one(w, old, new, path)

    old2 = ("        int v = 0;\n"
            "        bool b = false, go = false;\n"
            "        if (cmd.integer(&v)) go = (v != 0);\n"
            "        else if (cmd.boolean(&b)) go = b;\n"
            "        if (go) {\n"
            "            extern void mm_dtap_trigger(void);\n"
            "            mm_dtap_trigger();\n")
    new2 = ("        // [v13.23] 1=\u5feb150/150 2=\u6162500/500 3=\u6807\u51c6180/140\n"
            "        int v = 0;\n"
            "        bool b = false, go = false;\n"
            "        uint8_t mode = 0u;\n"
            "        if (cmd.integer(&v)) {\n"
            "            go = (v != 0);\n"
            "            if (v >= 1 && v <= 3) mode = (uint8_t)v;\n"
            "        } else if (cmd.boolean(&b)) go = b;\n"
            "        if (go) {\n"
            "            extern void mm_dtap_trigger2(uint8_t mode);\n"
            "            mm_dtap_trigger2(mode);\n")
    w = one(w, old2, new2, path)

    w = one(w,
            '            Serial.println("[Web] \u8170\u6258\u6309\u6469\uff1a\u53cc\u51fb\u89e6\u53d1");\n',
            '            Serial.printf("[Web] \u8170\u6258\u6309\u6469\uff1a\u53cc\u51fb\u89e6\u53d1 mode=%u\\n", (unsigned)mode);\n',
            path)

    write(path, w)
    print("web_dashboard.cpp OK")


def main(root):
    if not os.path.isdir(os.path.join(root, "esp32", ".firmware")):
        raise SystemExit("\u627e\u4e0d\u5230\u56fa\u4ef6\u76ee\u5f55\uff1a%s" % root)
    patch_main(root)
    patch_web(root)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
