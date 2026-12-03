#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
v13.14 — 座椅腰托双击按摩 + 远光快闪（挡位板 / 9-10），在 v13.13 基础上修两处：

基线 = v13.6（AP 免打扰三模式，已实测 App 能连上）。模块里零 Serial / ets_printf，
不逐帧往串口吐日志，不碰 WiFi、网页服务、灯语。

修复点（相对 v13.13）：
  1) 0x249 远光帧 byte0 CRC：v13.13 直接照抄模板 CRC、只翻远光位，CRC 被破坏被车拒。
     用录帧 2526 条反推：turn=0/wipe=0 下 byte0 = CRC[counter]，远光拉起再 XOR 0x76。
     CRC 基准表 16 项见 MM249_CRC；counter 每帧滚动 0..15。
  2) 0x3C2 腰托按键电平：DBC 取值 ON=2 / OFF=1 / SNA=0。v13.13 按下置 1（OFF）、
     松开置 0（SNA），电平写反；v13.14 按下置 2、松开置 1。

  /api/cmd  massage  bool   开/关按摩（各双击腰托上键一次；20 分钟自动停）
  /api/cmd  flash    int    远光快闪多少毫秒（3000 / 5000 / 10000）
  /api/status massage_on / flash_last
"""
import io
import os
import sys

MARK = "[v13.14]"

MODULE = r'''
// ────────────────────────────────────────────────────────────────────────────
// ''' + MARK + r''' 按摩（腰托双击）+ 远光快闪，App 指令触发
// 基线 v13.6：不带任何逐帧串口打印，不碰 WiFi / 网页 / 灯。
// ────────────────────────────────────────────────────────────────────────────
static uint8_t  g_mm_3c2_m0[CAN_FRAME_MAX_DATA_LEN];
static bool     g_mm_m0_ok = false;
static CanBusId g_mm_m0_bus = CAN_BUS_PRIMARY;
static uint32_t g_mm_m0_ms = 0;

static uint8_t  g_mm_249[3];
static bool     g_mm_249_ok = false;
static CanBusId g_mm_249_bus = CAN_BUS_PRIMARY;
static uint32_t g_mm_249_ms = 0;
static uint8_t  g_mm_249_counter = 0;

// 0x249 byte0 反推表（录帧 2526 条，turn=0/wipe=0）：CRC[counter]；远光拉起 XOR 0x76。
static const uint8_t MM249_CRC[16] = {
    0x9Bu, 0xE8u, 0x2Au, 0xD3u, 0xD3u, 0x83u, 0x4Cu, 0x5Eu,
    0x3Fu, 0x5Eu, 0xE2u, 0x28u, 0x3Au, 0x13u, 0xAFu, 0xCEu
};
#define MM249_HB_ON_XOR 0x76u

bool      g_mm_on = false;
uint8_t   g_flash_last = 0;
static TaskHandle_t g_mm_watch = nullptr;

static void mm_capture(const CanFrame *frame, CanBusId bus) {
    if (!frame) return;
    if (frame->id == CAN_ID_VCLEFT_SWITCH) {
        if (frame->dlc < 4) return;
        if ((frame->data[0] & 0x03u) != 0u) return;
        memcpy(g_mm_3c2_m0, frame->data, CAN_FRAME_MAX_DATA_LEN);
        g_mm_m0_bus = bus; g_mm_m0_ms = millis(); g_mm_m0_ok = true;
    } else if (frame->id == 0x249u) {
        if (frame->dlc < 3) return;
        memcpy(g_mm_249, frame->data, 3);
        g_mm_249_counter = (uint8_t)(g_mm_249[1] & 0x0Fu);
        g_mm_249_bus = bus; g_mm_249_ms = millis(); g_mm_249_ok = true;
    }
}

// val: 2 = SWITCH_ON（按住），1 = SWITCH_OFF（松开）
static bool mm_send_3c2(uint8_t val) {
    if (!g_mm_m0_ok) return false;
    if ((uint32_t)(millis() - g_mm_m0_ms) > 3000u) return false;
    CanFrame f = {};
    f.id  = CAN_ID_VCLEFT_SWITCH;
    f.ext = 0; f.req = 0;
    f.dlc = CAN_FRAME_MAX_DATA_LEN;
    memcpy(f.data, g_mm_3c2_m0, CAN_FRAME_MAX_DATA_LEN);
    f.data[0] = (uint8_t)(f.data[0] & 0xFCu);
    f.data[3] = (uint8_t)((f.data[3] & 0xF3u) | ((val & 0x03u) << 2));
    CanDriver *drv = can_for_bus(g_mm_m0_bus);
    if (!drv) return false;
    drv->send(f);
    return true;
}

static void mm_lumbar_double(void) {
    for (uint8_t i = 0; i < 2; i++) {
        mm_send_3c2(2u); delay(150);   // ON
        mm_send_3c2(1u); delay(250);    // OFF
    }
}

static void mm_watch_task(void *arg) {
    (void)arg;
    vTaskDelay(pdMS_TO_TICKS(20u * 60u * 1000u));   // 20 分钟自动停
    if (g_mm_on) {
        g_mm_on = false;
        mm_lumbar_double();
    }
    g_mm_watch = nullptr;
    vTaskDelete(nullptr);
}

void mm_massage(bool on) {
    g_mm_on = on;
    mm_lumbar_double();
    if (on && g_mm_watch == nullptr)
        xTaskCreatePinnedToCore(mm_watch_task, "mmwatch", 3072, nullptr, 2,
                                &g_mm_watch, 1);
}

static void mm_build_249(CanFrame *f, uint8_t hb) {
    f->id  = 0x249u; f->ext = 0; f->req = 0; f->dlc = 3;
    uint8_t counter = (uint8_t)(g_mm_249_counter & 0x0Fu);
    f->data[1] = (uint8_t)(((hb & 0x03u) << 4) | counter);
    f->data[2]  = g_mm_249[2];                       // 转向位照抄模板（快闪时为 0）
    f->data[0]  = (uint8_t)(MM249_CRC[counter] ^ (hb ? MM249_HB_ON_XOR : 0u));
}

static void mm_hb_burst(uint32_t dur_ms, uint8_t hb) {
    if (!g_mm_249_ok) return;
    uint32_t t0 = millis();
    while ((uint32_t)(millis() - t0) < dur_ms) {
        if ((uint32_t)(millis() - g_mm_249_ms) > 3000u) break;
        CanFrame f = {};
        mm_build_249(&f, hb);
        CanDriver *drv = can_for_bus(g_mm_249_bus);
        if (!drv) break;
        drv->send(f);
        g_mm_249_counter = (uint8_t)((g_mm_249_counter + 1u) & 0x0Fu);
        delay(12);
    }
    CanFrame e = {};                                  // 收尾回零位
    mm_build_249(&e, 0u);
    CanDriver *drv2 = can_for_bus(g_mm_249_bus);
    if (drv2) drv2->send(e);
}

void mm_flash(uint32_t ms) {
    g_flash_last = (uint8_t)(ms > 10000u ? 10000u : ms);
    mm_hb_burst(ms, 1u);
}
'''

MAIN_SIG_OLD = '''static NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {
'''

MAIN_SIG_NEW = (
    MODULE + "\n"
    + '''static NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {
    mm_capture(&frame, bus);                   // ''' + MARK + ''' 抄 0x3C2/mux0 与 0x249 模板（只读）
'''
)

CMD_OLD = '''    } else if (cmd.is("continuous_ap")) {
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
    } else if (cmd.is("continuous_ap")) {
'''

STATUS_OLD = '''            j += "\\"swc_right\\":";   j += gear_swc_right_enabled() ? 1 : 0; j += ',';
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
        print("v13.14 already applied, skip")
        return 0

    m = one(m, MAIN_SIG_OLD, MAIN_SIG_NEW, "main.cpp/module+capture")
    w = one(w, CMD_OLD, CMD_NEW, "web/cmd")
    w = one(w, STATUS_OLD, STATUS_NEW, "web/status")

    write(main_cpp, m)
    write(web_cpp, w)
    print("v13.14 patch OK: main.cpp + web_dashboard.cpp")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
