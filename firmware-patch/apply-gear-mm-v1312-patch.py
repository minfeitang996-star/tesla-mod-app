#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
v13.12 — 座椅腰托双击按摩 + 远光快闪，App 指令触发（挡位板 / 9-10）

不再挂上电自动脚本，和滚轮开关一样：App 点开关 / 按钮，板子才发帧。
  /api/cmd  massage  bool   开/关按摩（各双击腰托上键一次；20 分钟自动停）
  /api/cmd  flash    int   远光快闪多少毫秒（3000 / 5000 / 10000）
  /api/status massage_on / flash_last

0x3C2 mux0 腰托上键 bit26|2；0x249 远光位 byte1 bit4|2（CRC 照抄模板）。
"""
import io
import os
import sys

MARK = "[v13.12]"

MODULE = r'''
// ────────────────────────────────────────────────────────────────────────────
// ''' + MARK + r''' 按摩（腰托双击）+ 远光快闪，App 指令触发
// ────────────────────────────────────────────────────────────────────────────

static uint8_t  g_mm_3c2_m0[8];
static bool     g_mm_m0_ok = false;
static CanBusId g_mm_m0_bus = CAN_BUS_PRIMARY;
static uint32_t g_mm_m0_ms = 0;

static uint8_t  g_mm_249[3];
static bool     g_mm_249_ok = false;
static CanBusId g_mm_249_bus = CAN_BUS_PRIMARY;
static uint32_t g_mm_249_ms = 0;

bool      g_mm_on = false;
uint8_t   g_flash_last = 0;
static TaskHandle_t g_mm_watch = nullptr;

void mm_capture(const CanFrame *frame, CanBusId bus) {
    if (!frame) return;
    if (frame->id == CAN_ID_VCLEFT_SWITCH) {
        if (frame->dlc < 4) return;
        if ((frame->data[0] & 0x03u) != 0u) return;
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
    f.ext = 0; f.req = 0;
    f.dlc = CAN_FRAME_MAX_DATA_LEN;
    memcpy(f.data, g_mm_3c2_m0, CAN_FRAME_MAX_DATA_LEN);
    f.data[0] = (uint8_t)(f.data[0] & 0xFCu);
    f.data[3] = (uint8_t)((f.data[3] & 0xF3u) | ((byte3_val & 0x03u) << 2));
    CanDriver *drv = can_for_bus(g_mm_m0_bus);
    if (!drv) return false;
    drv->send(f);
    return true;
}

static void mm_lumbar_double(void) {
    for (uint8_t i = 0; i < 2; i++) {
        mm_send_3c2(1); delay(150);
        mm_send_3c2(0); delay(250);
    }
}

static void mm_watch_task(void *arg) {
    (void)arg;
    vTaskDelay(pdMS_TO_TICKS(20u * 60u * 1000u));   // 20 分钟自动停
    if (g_mm_on) {
        g_mm_on = false;
        mm_lumbar_double();
        ets_printf("[MM] massage auto-off after 20min\n");
    }
    g_mm_watch = nullptr;
    vTaskDelete(nullptr);
}

void mm_massage(bool on) {
    g_mm_on = on;
    mm_lumbar_double();
    if (on) {
        if (g_mm_watch == nullptr)
            xTaskCreatePinnedToCore(mm_watch_task, "mmwatch", 3072, nullptr, 2,
                                    &g_mm_watch, 1);
    }
    ets_printf("[MM] massage %s\n", on ? "ON" : "OFF");
}

static void mm_hb_burst(uint32_t dur_ms, uint8_t hb) {
    if (!g_mm_249_ok) { ets_printf("[MM] no 0x249 template yet\n"); return; }
    uint32_t t0 = millis();
    while ((uint32_t)(millis() - t0) < dur_ms) {
        if ((uint32_t)(millis() - g_mm_249_ms) > 3000u) break;
        CanFrame f = {};
        f.id = 0x249u; f.ext = 0; f.req = 0; f.dlc = 3;
        memcpy(f.data, g_mm_249, 3);
        f.data[1] = (uint8_t)((f.data[1] & 0xCFu) | ((hb & 0x03u) << 4));
        CanDriver *drv = can_for_bus(g_mm_249_bus);
        if (!drv) break;
        drv->send(f);
        delay(12);
    }
    CanFrame e = {};
    e.id = 0x249u; e.ext = 0; e.req = 0; e.dlc = 3;
    memcpy(e.data, g_mm_249, 3);
    CanDriver *drv2 = can_for_bus(g_mm_249_bus);
    if (drv2) drv2->send(e);
}

void mm_flash(uint32_t ms) {
    g_flash_last = (uint8_t)(ms > 10000u ? 10000u : ms);
    mm_hb_burst(ms, 1u);
    ets_printf("[MM] flash %u ms\n", (unsigned)ms);
}
'''

CAPTURE_OLD = '''static NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {
'''

CMD_OLD = '''    } else if (cmd.is("fogtest")) {
'''

CMD_NEW = '''    } else if (cmd.is("massage")) {
        // ''' + MARK + ''' 按摩开/关
        bool on;
        if (cmd.boolean(&on)) {
            extern void mm_massage(bool on);
            mm_massage(on);
        }
    } else if (cmd.is("flash")) {
        // ''' + MARK + ''' 远光快闪（毫秒）
        int ms = 0;
        if (cmd.integer(&ms)) {
            extern void mm_flash(uint32_t ms);
            mm_flash((uint32_t)ms);
        }
    } else if (cmd.is("fogtest")) {
'''

STATUS_OLD = '''            // [v13.8] 最近一次雾灯测试
            {
                extern uint8_t g_fog_last;
                j += "\\"fog_last\\":"; j += (int)g_fog_last; j += ',';
            }
'''

STATUS_NEW = STATUS_OLD + '''            // ''' + MARK + ''' 按摩 / 远光快闪状态
            {
                extern bool    g_mm_on;
                extern uint8_t g_flash_last;
                j += "\\"massage_on\\":";  j += g_mm_on ? 1 : 0; j += ',';
                j += "\\"flash_last\\":"; j += (int)g_flash_last;  j += ',';
            }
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
    web_cpp = os.path.join(fw, "web_dashboard.cpp")

    m = read(main_cpp)
    w = read(web_cpp)
    if MARK in m and MARK in w:
        print("v13.12 already applied, skip")
        return 0

    m = one(m, CAPTURE_OLD,
            MODULE + "\nstatic NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {\n"
            "    mm_capture(&frame, bus);                   // " + MARK + " 抄 0x3C2/mux0 与 0x249 模板（只读）\n",
            "main.cpp/module+capture")
    w = one(w, CMD_OLD, CMD_NEW, "web/cmd")
    w = one(w, STATUS_OLD, STATUS_NEW, "web/status")

    write(main_cpp, m)
    write(web_cpp, w)
    print("v13.12 patch OK: main.cpp + web_dashboard.cpp")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
