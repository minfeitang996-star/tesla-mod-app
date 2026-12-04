#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.19 座椅腰托按摩：照人手的节奏一下一下按键（上/下/内/外 轮换，一组 3 下，20 分钟）

- 0x3C2 mux0 byte3 = 腰托四向开关（DBC：下 24|2、上 26|2、内 28|2、外 30|2），
  每格 2 = SWITCH_ON（按住）、1 = SWITCH_OFF（松开）。
- 按住期间跟着原车每一帧 mux0 后面补一帧“按住”，让座椅一直看到“手在按”；
  按住 450ms 回一帧“松开”，隔 250ms 再按第二下；一组 3 下，换方向前停 2s；
  上 → 下 → 内 → 外 循环，20 分钟自动停。全程非阻塞。
"""
import io
import os
import re
import sys

MARK = "[v13.19]"


def read(path):
    with io.open(path, "r", encoding="utf-8") as f:
        return f.read()


def write(path, text):
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def one(text, old, new, path):
    n = text.count(old)
    if n != 1:
        raise SystemExit("命中 %d 次（应为 1）：%s ... @ %s" % (n, old[:60], path))
    return text.replace(old, new, 1)


MAIN_NEW = r'''// ── [v13.19] 座椅腰托按摩：照人手的节奏一下一下按键 ──────────────────────────
// 0x3C2 mux0 的 byte3 是腰托四向开关（DBC：下 24|2、上 26|2、内 28|2、外 30|2），
// 每格 2 = SWITCH_ON（按住）、1 = SWITCH_OFF（松开）、0 = SNA。
// 真人按腰托键时，VCLEFT 会按自己的节拍持续回报“按住”，松手才回“松开”。
// 所以这里不单发一帧：按住期间每收到一帧原车 mux0，就紧跟一帧同样的“按住”；
// 按住 450ms 回一帧“松开”，隔 250ms 按第二下；一组 3 下，换方向前停 2s。
// 上 → 下 → 内 → 外 循环，20 分钟自动停。全程非阻塞，loop 里 tick。
enum { MM_DIR_DOWN = 0, MM_DIR_UP = 1, MM_DIR_IN = 2, MM_DIR_OUT = 3 };
#define MM_TAP_HOLD_MS     450u
#define MM_TAP_GAP_MS      250u
#define MM_TAPS_PER_GROUP    3u
#define MM_GROUP_GAP_MS   2000u
#define MM_TOTAL_MS       (20u * 60u * 1000u)

static uint8_t  g_mm_dir       = MM_DIR_UP;
static uint8_t  g_mm_state     = 0;     // 0=待机 1=按住 2=松手间隔 3=组间停
static uint8_t  g_mm_tap       = 0;     // 本组已按几下
static uint8_t  g_mm_block     = 0;     // 0=正常 1=没模板 2=闸门 3=发送失败
static uint32_t g_mm_hold_end  = 0;
static uint32_t g_mm_gap_end   = 0;
static uint32_t g_mm_stop_ms   = 0;
static uint32_t g_mm_last_seq  = 0;     // 上次跟到哪一帧 mux0
static uint32_t g_mm_group_cnt = 0;     // 已完成组数
static uint32_t g_mm_frames    = 0;     // 已发 3C2 帧数
static uint32_t g_mm_taps      = 0;     // 已按键次数

static uint8_t mm_tx_gate_block(void);  // [v13.19] 前向声明（定义在下面）

// val: 2 = SWITCH_ON（按住），1 = SWITCH_OFF（松开）；dir 选哪一格
static bool mm_send_3c2(uint8_t dir, uint8_t val) {
    if (!g_mm_m0_ok) { g_mm_block = 1u; return false; }
    if ((uint32_t)(millis() - g_mm_m0_ms) > 3000u) { g_mm_block = 1u; return false; }
    CanFrame f = {};
    f.id  = CAN_ID_VCLEFT_SWITCH;
    f.ext = 0; f.req = 0;
    f.dlc = CAN_FRAME_MAX_DATA_LEN;
    memcpy(f.data, g_mm_3c2_m0, CAN_FRAME_MAX_DATA_LEN);
    f.data[0] = (uint8_t)(f.data[0] & 0xFCu);
    f.data[3] = (uint8_t)((val & 0x03u) << ((dir & 0x03u) * 2u));   // [v13.19] 只按这一格
    if (!send_on_bus(g_mm_m0_bus, f)) { g_mm_block = 3u; return false; }
    g_mm_frames++;
    g_mm_block = 0u;
    return true;
}

static void mm_begin_tap(uint32_t now) {
    g_mm_state    = 1u;
    g_mm_hold_end = now + MM_TAP_HOLD_MS;
    mm_send_3c2(g_mm_dir, 2u);                  // 第一帧立刻按住
    g_mm_last_seq = g_mm_m0_seq;
}

static void mm_massage_stop(void) {
    if (g_mm_state == 1u) mm_send_3c2(g_mm_dir, 1u);    // 松手
    g_mm_on    = false;
    g_mm_state = 0u;
    g_mm_tap   = 0u;
}

void mm_massage_tick(uint32_t now) {
    if (!g_mm_on) return;
    if (mm_tx_gate_block() != 0u) { g_mm_block = 2u; mm_massage_stop(); return; }
    if ((int32_t)(now - g_mm_stop_ms) >= 0) { mm_massage_stop(); return; }

    if (g_mm_state == 1u) {                     // 按住：跟着原车每帧补一帧“按住”
        if (g_mm_m0_seq != g_mm_last_seq) {
            g_mm_last_seq = g_mm_m0_seq;
            mm_send_3c2(g_mm_dir, 2u);
        }
        if ((int32_t)(now - g_mm_hold_end) >= 0) {
            mm_send_3c2(g_mm_dir, 1u);          // 松手
            g_mm_taps++;
            g_mm_state   = 2u;
            g_mm_gap_end = now + MM_TAP_GAP_MS;
        }
        return;
    }
    if ((int32_t)(now - g_mm_gap_end) < 0) return;

    if (g_mm_state == 2u) {                     // 松手间隔到点
        g_mm_tap++;
        if (g_mm_tap >= MM_TAPS_PER_GROUP) {    // 一组按完，换方向前停 2s
            g_mm_group_cnt++;
            g_mm_tap     = 0u;
            g_mm_state   = 3u;
            g_mm_gap_end = now + MM_GROUP_GAP_MS;
        } else {
            mm_begin_tap(now);
        }
        return;
    }
    if (g_mm_state == 3u) {                     // 组间停到点，换下一个方向
        g_mm_dir = (uint8_t)((g_mm_dir + 1u) & 0x03u);
        mm_begin_tap(now);
    }
}

void mm_massage(bool on) {
    uint32_t now = millis();
    if (!on) { if (g_mm_on) mm_massage_stop(); return; }
    g_mm_on        = true;
    g_mm_dir       = MM_DIR_UP;
    g_mm_tap       = 0u;
    g_mm_group_cnt = 0u;
    g_mm_frames    = 0u;
    g_mm_taps      = 0u;
    g_mm_block     = 0u;
    g_mm_stop_ms   = now + MM_TOTAL_MS;
    mm_begin_tap(now);
}

uint8_t  mm_dir_get(void)    { return g_mm_dir; }
uint8_t  mm_state_get(void)  { return g_mm_state; }
uint8_t  mm_tap_get(void)    { return g_mm_tap; }
uint32_t mm_group_get(void)  { return g_mm_group_cnt; }
uint32_t mm_frames_get(void) { return g_mm_frames; }
uint32_t mm_taps_get(void)   { return g_mm_taps; }
uint8_t  mm_block_get(void)  { return g_mm_block; }
uint32_t mm_left_s_get(void) {
    if (!g_mm_on) return 0u;
    int32_t left = (int32_t)(g_mm_stop_ms - millis());
    return left > 0 ? (uint32_t)left / 1000u : 0u;
}

static void mm_build_249(CanFrame *f, uint8_t counter, uint8_t hb) {'''


def patch_main(root):
    path = os.path.join(root, "esp32", ".firmware", "main.cpp")
    m = read(path)
    if MARK in m:
        print("main.cpp 已含 %s，跳过" % MARK)
        return
    w = m

    # 1) mux0 帧序号
    w = one(w,
            "static uint32_t g_mm_m0_ms = 0;\n\nstatic uint8_t  g_mm_249[4];",
            "static uint32_t g_mm_m0_ms = 0;\n"
            "static uint32_t g_mm_m0_seq = 0;   // [v13.19] mux0 帧序号（按摩跟帧用）\n\n"
            "static uint8_t  g_mm_249[4];",
            path)

    # 2) 收到 mux0 就加序号
    w = one(w,
            "        g_mm_m0_bus = bus; g_mm_m0_ms = millis(); g_mm_m0_ok = true;",
            "        g_mm_m0_bus = bus; g_mm_m0_ms = millis(); g_mm_m0_ok = true;\n"
            "        g_mm_m0_seq++;                              // [v13.19]",
            path)

    # 3) 去掉旧的按摩 watch task 句柄
    w = one(w, "static TaskHandle_t g_mm_watch = nullptr;\n", "", path)

    # 4) 整块换掉 mm_send_3c2 / mm_lumbar_double / mm_watch_task / mm_massage
    pat = re.compile(r"// val: 2 = SWITCH_ON（按住），1 = SWITCH_OFF（松开）\n"
                     r"static bool mm_send_3c2\(uint8_t val\) \{.*?"
                     r"static void mm_build_249\(CanFrame \*f, uint8_t counter, uint8_t hb\) \{",
                     re.S)
    hits = pat.findall(w)
    if len(hits) != 1:
        raise SystemExit("旧按摩块命中 %d 次（应为 1）" % len(hits))
    w = pat.sub(lambda _m: MAIN_NEW, w, count=1)

    # 5) loop 里挂 tick
    w = one(w,
            "    mm_hb_tick(now);                           // [v13.17] 远光点射状态机",
            "    mm_hb_tick(now);                           // [v13.17] 远光点射状态机\n"
            "    mm_massage_tick(now);                      // [v13.19] 座椅按摩按键节奏",
            path)

    write(path, w)
    print("main.cpp OK")


def patch_web(root):
    path = os.path.join(root, "esp32", ".firmware", "web_dashboard.cpp")
    m = read(path)
    if "mm_group\"" in m:
        print("web_dashboard.cpp 已含按摩状态，跳过")
        return
    old = '                j += "\\"stalk_long\\":"; j += (int)g_stalk_long_s; j += \',\';'
    new = old + "\n" + r'''                extern uint8_t  mm_dir_get(void);
                extern uint8_t  mm_state_get(void);
                extern uint8_t  mm_tap_get(void);
                extern uint32_t mm_group_get(void);
                extern uint32_t mm_frames_get(void);
                extern uint32_t mm_taps_get(void);
                extern uint8_t  mm_block_get(void);
                extern uint32_t mm_left_s_get(void);
                j += "\"mm_dir\":";    j += (int)mm_dir_get();    j += ',';
                j += "\"mm_state\":";  j += (int)mm_state_get();  j += ',';
                j += "\"mm_tap\":";    j += (int)mm_tap_get();    j += ',';
                j += "\"mm_group\":";  j += (int)mm_group_get();  j += ',';
                j += "\"mm_frames\":"; j += (int)mm_frames_get(); j += ',';
                j += "\"mm_taps\":";   j += (int)mm_taps_get();   j += ',';
                j += "\"mm_block\":";  j += (int)mm_block_get();  j += ',';
                j += "\"mm_left\":";   j += (int)mm_left_s_get(); j += ',';'''
    w = one(m, old, new, path)
    write(path, w)
    print("web_dashboard.cpp OK")


def main(root):
    fw = os.path.join(root, "esp32", ".firmware")
    if not os.path.isdir(fw):
        raise SystemExit("找不到 %s" % fw)
    patch_main(root)
    patch_web(root)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
