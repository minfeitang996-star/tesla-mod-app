#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.33 上推立刻取消

现状（v13.32）：
  下拨一下 -> 等 600ms 没第二下 -> 补闪（MM249_STALK_SINGLE_SPAN ≈ 1.48s）
  下拨两下 -> 长闪 g_stalk_long_s（默认 20s）
  一旦开闪，只能等它自己闪完，中途没法停。

本版只做一件事：上推 = 立刻停。

为什么这次能做成：
  DBC 里 SCCM_highBeamStalkStatus = 0x249 byte1 的 bit4-5，取值表写得明明白白
    0 = IDLE   1 = PULL（往自己这边拉）   2 = PUSH（往上/往前推）
  所以「上推」不是要猜的东西，是一个确定的值 2。
  而「停」不需要发 PUSH 帧 —— 只要停发 + 补一帧 IDLE（hb=0）让车知道杆回位了。
  IDLE 的 byte0 就在现成的 MM249_CRC 表里，不用重算任何校验。

判据：闪灯过程中上推一下，灯立刻停；页面/App 的「上推取消」计数 +1。
"""

import os
import sys


def N(s):
    return s.replace("\r\n", "\n")


def read(path):
    with open(path, "r", encoding="utf-8", newline="") as f:
        return f.read()


def write(path, text):
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def one(text, old, new, path):
    old = N(old)
    new = N(new)
    n = text.count(old)
    if n != 1:
        raise SystemExit("anchor hit %d times (expect 1): %r @ %s" % (n, old[:80], path))
    return text.replace(old, new, 1)


def locate(base):
    for c in (base, os.path.join(base, "esp32", ".firmware")):
        m = os.path.join(c, "main.cpp")
        w = os.path.join(c, "web_dashboard.cpp")
        if os.path.isfile(m) and os.path.isfile(w):
            return m, w
    raise SystemExit("main.cpp / web_dashboard.cpp not found under %r" % base)


MARK = "[v13.33]"

# ── 1) 状态位与前向声明 ────────────────────────────────────────────────────
OLD_STATE = """static bool     g_stalk_prev_pull = false;                     // [v13.18] 上一帧是否 PULL（上升沿判定）"""

NEW_STATE = """static bool     g_stalk_prev_pull = false;                     // [v13.18] 上一帧是否 PULL（上升沿判定）
static bool     g_stalk_prev_push = false;                     // [v13.33] 上一帧是否 PUSH（上推）
uint32_t        g_stalk_cancel = 0;                            // [v13.33] 上推取消次数（页面对账用）"""

OLD_FWD = """static void mm_stalk_pull(uint32_t now);
static void mm_flash_start(uint32_t now, uint32_t dur_ms, uint8_t src);"""

NEW_FWD = """static void mm_stalk_pull(uint32_t now);
static void mm_flash_start(uint32_t now, uint32_t dur_ms, uint8_t src);
void        mm_flash_cancel(uint32_t now);                     // [v13.33] 上推立刻取消"""

# ── 2) 0x249 上升沿判定：补上 PUSH 分支 ────────────────────────────────────
OLD_EDGE = """        {                                                    // [v13.18] 拨杆上升沿触发
            bool pull = (((g_mm_249[1] >> 4) & 0x03u) == 1u);
            if (pull && !g_stalk_prev_pull) mm_stalk_pull(millis());
            g_stalk_prev_pull = pull;
        }"""

NEW_EDGE = """        {   // [v13.18] 拨杆上升沿触发；[v13.33] 补 PUSH（上推）分支
            // DBC: SCCM_highBeamStalkStatus = 0x249 byte1 bit4-5
            //      0=IDLE 1=PULL(往自己拉) 2=PUSH(往上推) 3=SNA
            uint8_t hbs = (uint8_t)((g_mm_249[1] >> 4) & 0x03u);
            bool pull = (hbs == 1u);
            bool push = (hbs == 2u);
            if (pull && !g_stalk_prev_pull) mm_stalk_pull(millis());
            if (push && !g_stalk_prev_push) mm_flash_cancel(millis());
            g_stalk_prev_pull = pull;
            g_stalk_prev_push = push;
        }"""

# ── 3) 取消函数 ────────────────────────────────────────────────────────────
OLD_FLASH = """void mm_flash(uint32_t ms) {
    uint32_t now = millis();
    mm_flash_start(now, ms, 0u);
    g_stalk_cool_ms = now + ms + MM249_STALK_COOL_MS;            // 按钮期间也不接拨杆触发
}"""

NEW_FLASH = """void mm_flash(uint32_t ms) {
    uint32_t now = millis();
    mm_flash_start(now, ms, 0u);
    g_stalk_cool_ms = now + ms + MM249_STALK_COOL_MS;            // 按钮期间也不接拨杆触发
}

// ── [v13.33] 上推立刻取消 ──────────────────────────────────────────────────
// 不管闪到第几秒，上推一下马上停：
//   1) 清掉「等第二下」的待定窗（避免上推之后又被补闪拉起来）
//   2) 停发循环
//   3) 补一帧 IDLE（hb=0）告诉车杆回位了，别把灯卡在“按住”状态
// 只发 IDLE，byte0 直接查 MM249_CRC 表现成，不碰 PUSH 的校验值。
void mm_flash_cancel(uint32_t now) {
    g_stalk_pending = false;
    if (g_hb_active || g_hb_rel_pending) {
        g_hb_rel_pending = false;
        g_hb_active = false;
        mm_hb_send(now, 0u);
        g_stalk_cancel++;
    }
    g_stalk_cool_ms = now + MM249_STALK_COOL_MS;
    g_flash_last   = 0u;                       // 页面上不再显示还在闪
}"""

# ── 4) 状态 JSON 加一个字段 ────────────────────────────────────────────────
OLD_JSON = """                j += "\\"stalk_long\\":"; j += (int)g_stalk_long_s; j += ',';"""

NEW_JSON = """                j += "\\"stalk_long\\":"; j += (int)g_stalk_long_s; j += ',';
                extern uint32_t g_stalk_cancel;
                j += "\\"stalk_cancel\\":"; j += (int)g_stalk_cancel; j += ',';   // [v13.33]"""


def main(base):
    main_cpp, web_cpp = locate(base)
    m = read(main_cpp)
    w = read(web_cpp)

    if MARK in m:
        print("v13.33 already applied, skip")
        return 0

    m = one(m, OLD_STATE, NEW_STATE, "main.cpp/state")
    m = one(m, OLD_FWD, NEW_FWD, "main.cpp/fwd")
    m = one(m, OLD_EDGE, NEW_EDGE, "main.cpp/edge")
    m = one(m, OLD_FLASH, NEW_FLASH, "main.cpp/cancel")

    w = one(w, OLD_JSON, NEW_JSON, "web_dashboard.cpp/json")

    write(main_cpp, m)
    write(web_cpp, w)
    print("v13.33 patch OK: main.cpp + web_dashboard.cpp")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
