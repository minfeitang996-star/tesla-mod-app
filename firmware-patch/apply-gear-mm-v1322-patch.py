#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.22 腰托按摩改成「双击触发」

用户确认：2021 Model Y 座椅模块自带按摩程序，往「内」（朝方向盘/向前顶）
连按两下腰托键，座椅自己就进入按摩，不需要人手一直按。

所以这一版不再“按 20 分钟”，只发一组人手双击：
按下(180ms) → 松(140ms) → 按下(180ms) → 松，按住期间每 100ms 补一帧，
全程 ~1 秒，发完就收手，剩下的交给座椅自己。
方向固定「内」(MM_DIR_IN)，帧用 v13.21 学到的真帧原样复读。

新增：指令 mtap、状态 mt_on / mt_stage / mt_cnt。
老的 20 分钟循环 massage 保留但默认不用，触发时自动让位。
"""
import io, os, sys

MARK = "[v13.22]"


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

    # 1) 常量与状态（放在按摩常量块之后，必须早于 gear_mm_active 使用）
    w = one(w,
            "#define MM_TOTAL_MS       (20u * 60u * 1000u)\n",
            "#define MM_TOTAL_MS       (20u * 60u * 1000u)\n"
            "\n"
            "// [v13.22] 双击触发：座椅模块自带按摩，连按两下「内」它自己开始，\n"
            "// 之后不需要我们一直按 —— 我们只负责把人手那两下按出去。\n"
            "#define MT_PRESS_MS       180u      // 一下按住多久\n"
            "#define MT_GAP_MS         140u      // 两下之间松多久\n"
            "#define MT_SETTLE_MS      600u      // 第二下之后松手停住，等座椅接手\n"
            "#define MT_DENSE_MS       100u      // 按住期间每 100ms 补一帧，防被原车 1.6Hz 盖掉\n"
            "static bool     g_mt_on      = false;\n"
            "static uint8_t  g_mt_stage   = 0u;      // 0=待机 1=第一下按住 2=中间松 3=第二下按住 4=收手\n"
            "static uint32_t g_mt_end     = 0;       // 本阶段结束时刻\n"
            "static uint32_t g_mt_next_tx = 0;       // 按住期间下一帧密发时刻\n"
            "static uint32_t g_mt_seq     = 0;       // 跟到哪一帧 mux0\n"
            "static uint32_t g_mt_cnt     = 0;       // 已触发多少次\n",
            path)

    # 2) 0x3C2 发送白名单要把触发模式也算上
    w = one(w,
            "bool gear_mm_active(void) { return g_mm_on; }\n",
            "bool gear_mm_active(void) { return g_mm_on || g_mt_on; }   // [v13.22] 触发时也要放行 0x3C2\n",
            path)

    # 3) 触发状态机（插在 mm_massage 之后，mm_dir_get 之前）
    w = one(w,
            "    g_mm_stop_ms   = now + MM_TOTAL_MS;\n"
            "    mm_begin_tap(now);\n"
            "}\n"
            "\n"
            "uint8_t  mm_dir_get(void)    { return g_mm_dir; }\n",
            "    g_mm_stop_ms   = now + MM_TOTAL_MS;\n"
            "    mm_begin_tap(now);\n"
            "}\n"
            "\n"
            "// [v13.22] 双击触发 —— 只发人手那两下，剩下的交给座椅自己的按摩程序\n"
            "static void mt_stage_set(uint8_t st, uint32_t now) {\n"
            "    g_mt_stage = st;\n"
            "    if (st == 1u || st == 3u) {                 // 按住：立刻一帧，之后每 100ms 补\n"
            "        g_mt_end     = now + MT_PRESS_MS;\n"
            "        g_mt_next_tx = now + MT_DENSE_MS;\n"
            "        g_mt_seq     = g_mm_m0_seq;\n"
            "        mm_send_3c2(MM_DIR_IN, 2u);\n"
            "    } else if (st == 2u) {                      // 两下之间松手\n"
            "        g_mt_end = now + MT_GAP_MS;\n"
            "        mm_send_3c2(MM_DIR_IN, 1u);\n"
            "    } else if (st == 4u) {                      // 第二下之后松手停住\n"
            "        g_mt_end = now + MT_SETTLE_MS;\n"
            "        mm_send_3c2(MM_DIR_IN, 1u);\n"
            "    } else {\n"
            "        g_mt_on    = false;\n"
            "        g_mt_stage = 0u;\n"
            "    }\n"
            "}\n"
            "\n"
            "void mm_dtap_trigger(void) {\n"
            "    uint32_t now = millis();\n"
            "    if (g_mm_on) mm_massage_stop();             // 循环按让位，触发优先\n"
            "    g_mt_on = true;\n"
            "    mt_stage_set(1u, now);\n"
            "}\n"
            "\n"
            "void mm_dtap_tick(uint32_t now) {\n"
            "    if (!g_mt_on) return;\n"
            "    if (mm_tx_gate_block() != 0u) { mt_stage_set(0u, now); return; }\n"
            "    if (g_mt_stage == 1u || g_mt_stage == 3u) {  // 按住期间密发\n"
            "        if (g_mm_m0_seq != g_mt_seq) {\n"
            "            g_mt_seq     = g_mm_m0_seq;\n"
            "            mm_send_3c2(MM_DIR_IN, 2u);\n"
            "            g_mt_next_tx = now + MT_DENSE_MS;\n"
            "        } else if ((int32_t)(now - g_mt_next_tx) >= 0) {\n"
            "            mm_send_3c2(MM_DIR_IN, 2u);\n"
            "            g_mt_next_tx = now + MT_DENSE_MS;\n"
            "        }\n"
            "    }\n"
            "    if ((int32_t)(now - g_mt_end) < 0) return;\n"
            "    if (g_mt_stage == 1u)      mt_stage_set(2u, now);\n"
            "    else if (g_mt_stage == 2u) mt_stage_set(3u, now);\n"
            "    else if (g_mt_stage == 3u) mt_stage_set(4u, now);\n"
            "    else if (g_mt_stage == 4u) { mt_stage_set(0u, now); g_mt_cnt++; }\n"
            "}\n"
            "\n"
            "// [v13.22] 触发状态读数\n"
            "uint8_t  mt_on_get(void)    { return g_mt_on ? 1u : 0u; }\n"
            "uint8_t  mt_stage_get(void) { return g_mt_stage; }\n"
            "uint32_t mt_cnt_get(void)   { return g_mt_cnt; }\n"
            "\n"
            "uint8_t  mm_dir_get(void)    { return g_mm_dir; }\n",
            path)

    # 4) loop 里驱动
    w = one(w,
            "    mm_massage_tick(now);                      // [v13.19] 座椅按摩按键节奏\n",
            "    mm_massage_tick(now);                      // [v13.19] 座椅按摩按键节奏\n"
            "    { extern void mm_dtap_tick(uint32_t now); mm_dtap_tick(now); }  // [v13.22] 双击触发\n",
            path)

    write(path, w)
    print("main.cpp OK")


def patch_web(root):
    path = os.path.join(root, "esp32", ".firmware", "web_dashboard.cpp")
    m = read(path)
    if "mt_stage" in m:
        print("web 已含 v13.22 字段")
        return
    w = m

    old = '                j += "\\"mm_learn_hex\\":\\""; j += mm_learn_hex(); j += "\\",";'
    new = (old + "\n"
           "                extern uint8_t  mt_on_get(void);\n"
           "                extern uint8_t  mt_stage_get(void);\n"
           "                extern uint32_t mt_cnt_get(void);\n"
           "                j += \"\\\"mt_on\\\":\";    j += (int)mt_on_get();    j += ',';\n"
           "                j += \"\\\"mt_stage\\\":\"; j += (int)mt_stage_get(); j += ',';\n"
           "                j += \"\\\"mt_cnt\\\":\";   j += (int)mt_cnt_get();   j += ',';")
    w = one(w, old, new, path)

    old2 = ("    } else if (cmd.is(\"massage\")) {\n"
            "        // [v13.14] 按摩开/关\n"
            "        bool on;\n"
            "        if (cmd.boolean(&on)) {\n"
            "            extern void mm_massage(bool on);\n"
            "            mm_massage(on);\n"
            "        }\n")
    new2 = (old2 +
            "    } else if (cmd.is(\"mtap\")) {\n"
            "        // [v13.22] 双击触发：板子替你连按两下「内」，座椅自己开始按摩\n"
            "        int v = 0;\n"
            "        bool b = false, go = false;\n"
            "        if (cmd.integer(&v)) go = (v != 0);\n"
            "        else if (cmd.boolean(&b)) go = b;\n"
            "        if (go) {\n"
            "            extern void mm_dtap_trigger(void);\n"
            "            mm_dtap_trigger();\n"
            "            Serial.println(\"[Web] 腰托按摩：双击触发\");\n"
            "        }\n")
    w = one(w, old2, new2, path)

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
