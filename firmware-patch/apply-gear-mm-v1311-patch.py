#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
v13.11 — 座椅腰托双击（按摩）+ 远光快闪，独立 FreeRTOS 任务版（挡位板 / 9-10）

v13.10 把脚本挂在 loop() 段里，实测那段没被跑到（串口心跳也没出）。
本版改成和 geartx 一样的独立任务：setup 里拉起，自己按时间戳跑，不等主循环。

上电脚本（任务内 vTaskDelay，不用 WiFi、不用网页、不用手机）：
  20 秒  → 腰托上键 双击（按摩开）
  40 秒  → 远光快闪 3 秒（远光位=1）
  55 秒  → 远光快闪 3 秒（远光位=3）
  70 秒  → 腰托上键 双击（按摩关）
"""
import io
import os
import sys

MARK = "[v13.11]"

MODULE = r'''
// ────────────────────────────────────────────────────────────────────────────
// ''' + MARK + r''' 座椅按摩（腰托双击）+ 远光快闪（独立任务）
//
// 0x3C2 是 mux 帧：data[0] 低 2 位 = mux 号。mux0 里放座椅按键，mux1 里放滚轮 tick。
// 注入照抄车上实时模板（同一 mux），只改目标那几位 —— 和 v13.6 滚轮 tick 同一套路。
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

static TaskHandle_t g_mm_task = nullptr;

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
    // 直发驱动：send_on_bus 的白名单只在免打扰模式 1/2 时放 0x3C2，这里绕开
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

static void mm_task(void *arg) {
    (void)arg;
    ets_printf("[MM] task up\n");
    vTaskDelay(pdMS_TO_TICKS(20000));
    ets_printf("[MM] step1 lumbar double-click (massage ON)\n");
    mm_lumbar_double();
    vTaskDelay(pdMS_TO_TICKS(20000));          // 40s
    ets_printf("[MM] step2 high beam 3s hb=1\n");
    mm_hb_burst(3000u, 1u);
    vTaskDelay(pdMS_TO_TICKS(15000));          // 55s
    ets_printf("[MM] step3 high beam 3s hb=3\n");
    mm_hb_burst(3000u, 3u);
    vTaskDelay(pdMS_TO_TICKS(15000));          // 70s
    ets_printf("[MM] step4 lumbar double-click (massage OFF)\n");
    mm_lumbar_double();
    g_mm_task = nullptr;
    vTaskDelete(nullptr);
}

static void mm_start(void) {
    if (g_mm_task != nullptr) return;
    if (xTaskCreatePinnedToCore(mm_task, "mmtest", 4096, nullptr, 2,
                                &g_mm_task, 1) != pdPASS) {
        g_mm_task = nullptr;
        ets_printf("[MM] task create failed\n");
    }
}
'''

CAPTURE_OLD = '''static NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {
'''

SETUP_ANCHOR_OLD = '''    ets_printf("\\n[TR] ==== v13.7f UART trace ready (CH340 115200) ====\\n");
'''

SETUP_ANCHOR_NEW = '''    ets_printf("\\n[TR] ==== v13.7f UART trace ready (CH340 115200) ====\\n");
    mm_start();                                // ''' + MARK + ''' 按摩 + 远光快闪独立任务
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
        print("v13.11 already applied, skip")
        return 0

    m = one(m,
            CAPTURE_OLD,
            MODULE + "\nstatic NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {\n"
            "    mm_capture(&frame, bus);                   // " + MARK + " 抄 0x3C2/mux0 与 0x249 模板（只读）\n",
            "main.cpp/module+capture")
    m = one(m, SETUP_ANCHOR_OLD, SETUP_ANCHOR_NEW, "main.cpp/setup")

    write(main_cpp, m)
    print("v13.11 patch OK: main.cpp")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
