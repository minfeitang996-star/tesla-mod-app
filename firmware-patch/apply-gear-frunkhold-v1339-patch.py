# -*- coding: utf-8 -*-
"""v13.39：门把手长拉真的能开前备箱

现场：v13.38 上按钮点一下就开（成功 1 次、只发 4 帧），但手拉把手 9 秒不开。

查代码，卡两道：
  1. main.cpp  g_fh_t0/g_fh_ms 只在 `g_fh_on` 为真时才调 fr_start()，
     而 g_fh_on 默认 false、只能由 App 的 mx_frunk_hold 打开（默认也 false）。
     → 拉多久都只是记数，一次都不会执行。
  2. g_fs_s 默认 15 秒。用户拉 9 秒，本来也够不着。

这一版：
  · 去掉开关依赖：按够秒数就直接开，App 上那个开关不再决定执不执行
  · 默认 6 秒（车自己的判定就是 ~6 秒：盒子那次 2.5 s 开始按、8.6 s 弹开）
  · 松手 300 ms 内再按住不清零 —— 真人手会抖（20:16 那份包里有 42 ms 的假松手）
  · 开完之后 3 秒冷却，防止接着拉又弹一次
  · 秒数上限收到 20，避免 App 里留着 60
"""
import io, os, sys

MARK = "[v13.39]"
BASE = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")


def locate(base):
    for c in (base, os.path.join(base, "esp32", ".firmware")):
        m = os.path.join(c, "main.cpp")
        w = os.path.join(c, "web_dashboard.cpp")
        if os.path.isfile(m) and os.path.isfile(w):
            return m, w
    raise SystemExit("main.cpp / web_dashboard.cpp not found under %r" % base)


M, W = locate(BASE)
src = io.open(M, encoding="utf-8").read()


def one(old, new, tag):
    global src
    n = src.count(old)
    if n != 1:
        raise SystemExit("main.cpp anchor %s hit %d" % (tag, n))
    src = src.replace(old, new, 1)


# ── 1) 默认秒数 15 → 6 ───────────────────────────────────────────────────
one(
    "uint16_t g_fs_s    = 15u;                // 长拉秒数（前）\n",
    "uint16_t g_fs_s    = 6u;                 // " + MARK + " 长拉秒数（前），默认 6 秒\n",
    "fs_default")

# ── 2) 抖动容错 / 冷却用的状态 ───────────────────────────────────────────
one(
    "static uint32_t g_fh_cnt  = 0;\n"
    "static uint32_t g_th_cnt  = 0;\n",
    "static uint32_t g_fh_cnt  = 0;\n"
    "#define HZ_FH_JITTER_MS  300u            // " + MARK + " 松手多久内再按住算连续\n"
    "#define HZ_FH_COOL_MS   3000u            // " + MARK + " 开完冷却，防连弹\n"
    "static uint32_t g_fh_rel  = 0;           // " + MARK + " 松手起点\n"
    "static uint32_t g_fh_cool = 0;           // " + MARK + " 冷却到期时刻\n"
    "static uint32_t g_th_cnt  = 0;\n",
    "jitter_vars")

# ── 3a) 发送期间冻结把手判定（别把自己发的那轮当成还在按）───────────────
one(
    "    if (g_fr_active) {                             // [v13.37] 重放期间不累计，防自触发\n"
    "        g_fh_t0 = 0u; g_fh_ms = 0u; g_fh_hot = false;\n"
    "        g_th_t0 = 0u; g_th_ms = 0u; g_th_hot = false;\n"
    "        return;\n"
    "    }\n",

    "    if (g_fr_active) {                             // " + MARK + " 发送期间冻结，防自己触发自己\n"
    "        g_fh_hot = true;                           // 这一轮用过了，松手才重新武装\n"
    "        g_th_t0 = 0u; g_th_ms = 0u; g_th_hot = false;\n"
    "        return;\n"
    "    }\n",
    "guard_block")

# ── 3) 主驾把手判定：去掉开关 + 抖动容错 + 冷却 ──────────────────────────
one(
    "    if (g_fh_raw) {\n"
    "        if (g_fh_t0 == 0u) g_fh_t0 = now;\n"
    "        g_fh_ms = (uint32_t)(now - g_fh_t0);\n"
    "        if (g_fh_on && !g_fh_hot && g_fh_ms >= (uint32_t)g_fs_s * 1000u) {\n"
    "            g_fh_hot = true;\n"
    "            g_fh_cnt++;\n"
    "            fr_start(now);                                 // [v13.37] 真开前备箱\n"
    "        }\n"
    "    } else {\n"
    "        g_fh_t0 = 0u; g_fh_ms = 0u; g_fh_hot = false;\n"
    "    }\n",

    "    // " + MARK + " 主驾把手：不再看 App 开关，按够秒数直接开\n"
    "    if (g_fh_raw) {\n"
    "        if (g_fh_t0 == 0u) g_fh_t0 = now;\n"
    "        g_fh_rel  = 0u;                                // 又按住了 → 松手计时清零\n"
    "        g_fh_ms   = (uint32_t)(now - g_fh_t0);\n"
    "        if (!g_fh_hot && (int32_t)(now - g_fh_cool) >= 0 &&\n"
    "            g_fh_ms >= (uint32_t)g_fs_s * 1000u) {\n"
    "            g_fh_hot  = true;\n"
    "            g_fh_cnt++;\n"
    "            g_fh_cool = now + HZ_FH_COOL_MS;\n"
    "            fr_start(now);                             // 走 0x1F9 开前备箱\n"
    "        }\n"
    "    } else {\n"
    "        if (g_fh_t0 == 0u) {\n"
    "            g_fh_hot = false;                          // 没在按着 → 重新武装\n"
    "            g_fh_rel = 0u;\n"
    "        } else if (g_fh_rel == 0u) {\n"
    "            g_fh_rel = now;\n"
    "        } else if ((uint32_t)(now - g_fh_rel) > HZ_FH_JITTER_MS) {\n"
    "            g_fh_t0  = 0u;                             // 松手超时 → 清零，下次重新计\n"
    "            g_fh_ms  = 0u;\n"
    "            g_fh_hot = false;\n"
    "            g_fh_rel = 0u;\n"
    "        }\n"
    "    }\n",
    "handle_block")

# ── 4) 开关常开 ─────────────────────────────────────────────────────────
one(
    "    g_fh_on = hz_cfg_int(s, \"fh\", g_fh_on ? 1 : 0) != 0;\n",
    "    g_fh_on = true;                                     // " + MARK + " 常开，App 开关不再决定执不执行\n",
    "fh_always")

# ── 5) 秒数上限收到 20 ───────────────────────────────────────────────────
one(
    "    if (fs > 60) fs = 60;\n",
    "    if (fs > 20) fs = 20;                               // " + MARK + " 再长没意义\n",
    "fs_cap")

io.open(M, "w", encoding="utf-8", newline="\n").write(src)
print("main.cpp OK -> v13.39")
