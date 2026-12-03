#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
v13.10 — 座椅腰托双击（按摩）+ 远光快闪（挡位板 / 9-10）

为什么这两项有戏，雾灯没有：
  车对 0x3C2（VCLEFT_switchStatus，按键状态帧）是**认的**：v13.6 里往 0x3C2 注滚轮
  tick，车真的换挡，说明车身侧确实在消费我们注入的按键帧。所以往 0x3C2 mux0 里把
  腰托上键(bit26|2)置"按下"，车端应当把它当成本人按了腰托键。
  远光在 0x249（SCCM_leftStalk）的 bit12|2，但这条帧带 CRC+counter，我们不会算它的
  CRC —— 所以本版是"照抄实时模板、只改远光位、CRC 用模板原值"，属于一次探测：
  如果车认，远光会亮；如果不认，就说明 DAS 校 CRC，这条也得放弃。

上电脚本（不用 WiFi、不用网页、不用手机）：
  20 秒  → 腰托上键 双击（按摩开）
  40 秒  → 远光快闪 3 秒（远光位=1）
  55 秒  → 远光快闪 3 秒（远光位=3）
  70 秒  → 腰托上键 双击（按摩关）
每一步都打 UART0 日志，串口能看见。
"""
import io
import os
import sys

MARK = "[v13.10]"

MODULE = r'''
// ────────────────────────────────────────────────────────────────────────────
// ''' + MARK + r''' 座椅按摩（腰托双击）+ 远光快闪
//
// 0x3C2 是 mux 帧：data[0] 低 2 位 = mux 号。mux0 里放座椅按键，mux1 里放滚轮 tick。
// 注入照抄车上实时模板（同一 mux），只改目标那几位 —— 和 v13.6 滚轮 tick 一模一样的套路。
// 0x249 远光位在 byte1 的 bit4|2；CRC 是 byte0，本版照抄模板，不改。
// ────────────────────────────────────────────────────────────────────────────

static uint8_t  g_mm_3c2_m0[8];
static bool     g_mm_m0_ok = false;
static CanBusId g_mm_m0_bus = CAN_BUS_PRIMARY;
static uint32_t g_mm_m0_ms = 0;

static uint8_t  g_mm_249[3];
static bool     g_mm_249_ok = false;
static CanBusId g_mm_249_bus = CAN_BUS_PRIMARY;
static uint32_t g_mm_249_ms = 0;

// process_frame 里每帧调一次（只抄模板，不发任何东西）
void mm_capture(const CanFrame *frame, CanBusId bus) {
    if (!frame) return;
    if (frame->id == CAN_ID_VCLEFT_SWITCH) {
        if (frame->dlc < 4) return;
        if ((frame->data[0] & 0x03u) != 0u) return;      // 只要 mux0（座椅按键那格）
        memcpy(g_mm_3c2_m0, frame->data, CAN_FRAME_MAX_DATA_LEN);
        g_mm_m0_bus = bus; g_mm_m0_ms = millis(); g_mm_m0_ok = true;
    } else if (frame->id == 0x249u) {
        if (frame->dlc < 3) return;
        memcpy(g_mm_249, frame->data, 3);
        g_mm_249_bus = bus; g_mm_249_ms = millis(); g_mm_249_ok = true;
    }
}

static bool mm_send_3c2(uint8_t byte3_val) {
    if (!g_mm_m0_ok) return false;
    if ((uint32_t)(millis() - g_mm_m0_ms) > 3000u) return false;
    CanFrame f = {};
    f.id  = CAN_ID_VCLEFT_SWITCH;
    f.ext = 0;
    f.req = 0;
    f.dlc = CAN_FRAME_MAX_DATA_LEN;
    memcpy(f.data, g_mm_3c2_m0, CAN_FRAME_MAX_DATA_LEN);
    f.data[0] = (uint8_t)(f.data[0] & 0xFCu);            // 锁死 mux0
    f.data[3] = (uint8_t)((f.data[3] & 0xF3u) | ((byte3_val & 0x03u) << 2)); // 腰托上 bit26|2
    // 直发驱动：send_on_bus 的白名单只在免打扰模式 1/2 时放 0x3C2，这里必须绕开
    CanDriver *drv = can_for_bus(g_mm_m0_bus);
    if (!drv) return false;
    drv->send(f);
    return true;
}

// 腰托上键双击：按下 150 ms → 松开 250 ms → 再按下 150 ms → 松开
static void mm_lumbar_double(void) {
    for (uint8_t i = 0; i < 2; i++) {
        mm_send_3c2(1); delay(150);
        mm_send_3c2(0); delay(250);
    }
    ets_printf("[MM] lumbar double-click sent\n");
}

// 远光快闪：按模板发 0x249，byte1 的 bit4|2 = hb
static void mm_hb_burst(uint32_t dur_ms, uint8_t hb) {
    if (!g_mm_249_ok) { ets_printf("[MM] no 0x249 template yet, skip\n"); return; }
    uint32_t t0 = millis();
    while ((uint32_t)(millis() - t0) < dur_ms) {
        if ((uint32_t)(millis() - g_mm_249_ms) > 3000u) break;   // 模板太旧就停
        CanFrame f = {};
        f.id  = 0x249u;
        f.ext = 0;
        f.req = 0;
        f.dlc = 3;
        memcpy(f.data, g_mm_249, 3);
        f.data[1] = (uint8_t)((f.data[1] & 0xCFu) | ((hb & 0x03u) << 4));
        CanDriver *drv = can_for_bus(g_mm_249_bus);
        if (!drv) break;
        drv->send(f);
        delay(12);
    }
    // 收尾：把模板原样发一次，保证不残留"远光按着"的状态
    CanFrame e = {};
    e.id = 0x249u; e.ext = 0; e.req = 0; e.dlc = 3;
    memcpy(e.data, g_mm_249, 3);
    CanDriver *drv2 = can_for_bus(g_mm_249_bus);
    if (drv2) drv2->send(e);
    ets_printf("[MM] hb burst done hb=%u\n", (unsigned)hb);
}

static bool g_mm_s1 = false, g_mm_s2 = false, g_mm_s3 = false, g_mm_s4 = false;
void mm_auto_tick(uint32_t now) {
    if (!g_mm_s1 && (int32_t)(now - 20000u) >= 0) {
        g_mm_s1 = true;
        ets_printf("[MM] step1 lumbar double-click (massage ON)\n");
        mm_lumbar_double();
        return;
    }
    if (g_mm_s1 && !g_mm_s2 && (int32_t)(now - 40000u) >= 0) {
        g_mm_s2 = true;
        ets_printf("[MM] step2 high beam 3s hb=1\n");
        mm_hb_burst(3000u, 1u);
        return;
    }
    if (g_mm_s2 && !g_mm_s3 && (int32_t)(now - 55000u) >= 0) {
        g_mm_s3 = true;
        ets_printf("[MM] step3 high beam 3s hb=3\n");
        mm_hb_burst(3000u, 3u);
        return;
    }
    if (g_mm_s3 && !g_mm_s4 && (int32_t)(now - 70000u) >= 0) {
        g_mm_s4 = true;
        ets_printf("[MM] step4 lumbar double-click (massage OFF)\n");
        mm_lumbar_double();
        return;
    }
}
'''

CAPTURE_OLD = '''static NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {
'''

CAPTURE_NEW = '''static NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {
    mm_capture(&frame, bus);                   // ''' + MARK + ''' 抄 0x3C2/mux0 与 0x249 模板（只读）
'''

LOOP_ANCHOR_OLD = '''    fog_auto_tick(now);'''

LOOP_ANCHOR_NEW = '''    fog_auto_tick(now);

    mm_auto_tick(now);                         // ''' + MARK + ''' 按摩 + 远光快闪上电脚本
'''


def read(path):
    with io.open(path, encoding="utf-8") as f:
        return f.read()


def write(path, text):
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def one(text, old, new, path):
    if text.count(old) != 1:
        raise SystemExit("anchor count=%d in %s: %r" % (text.count(old), path, old[:60]))
    return text.replace(old, new)


def main(root):
    fw = os.path.join(root, "esp32", ".firmware")
    main_cpp = os.path.join(fw, "main.cpp")

    m = read(main_cpp)
    if MARK in m:
        print("v13.10 already applied, skip")
        return 0

    m = one(m,
            "static NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {\n",
            MODULE + "\nstatic NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {\n"
            "    mm_capture(&frame, bus);                   // " + MARK + " 抄 0x3C2/mux0 与 0x249 模板（只读）\n",
            "main.cpp/module+capture")
    m = one(m, LOOP_ANCHOR_OLD, LOOP_ANCHOR_NEW, "main.cpp/loop")

    write(main_cpp, m)
    print("v13.10 patch OK: main.cpp")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
