#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
v13.15 — 远光快闪注入走主 TX 通道并把发送实况上报到 /api/status。

堆叠在 v13.14 之后（CI 先跑 v1314 补丁，再跑本脚本）。基线仍是 v13.6，
模块里零 Serial / ets_printf，不碰 WiFi、网页服务、灯语。

相对 v13.14 的改动：
  1) 0x249 进挡位板白名单：v13.14 的 mm 路径绕过 send_on_bus 直发，帧被白名单
     挡在驱动之前也不计入 TX/黑匣子；本版 249 与按摩期 3C2 一律走 send_on_bus
     单一收口，成功帧进黑匣子、计入 tx 计数。
  2) 249 帧对齐原车录帧：DLC=4（byte3=00），burst 间隔 50ms（原车 ~20Hz），
     CRC 仍用 v13.14 已逐 counter 校验的 MM249_CRC 表 + PULL XOR 0x76。
  3) 发送前过 fsd_can_transmit 闸门（ListenOnly / 驻车拦截 / OTA 中），并把拦截
     原因、模板就绪与否、实发帧数上报，不再静默失败。

  /api/status 新增：
    flash_ready  1=249 活模板在 3000ms 有效期内；0=没抓到/已过期
    flash_tx     本次实际送上总线的 249 帧数（含收尾回零帧）
    flash_block  0=ok 1=listen_only 2=autopark 3=ota 4=no_template 5=stale
                 6=tx_failed（7=quiet_hold 为 FSD 板预留，挡位板不使用）
  既有 massage_on / flash_last 字段名不变。
"""
import io
import os
import sys

MARK = "[v13.15]"

# ── main.cpp：白名单放行 0x249 + 按摩期 3C2 ──────────────────────────────────

DECL_OLD = '''bool gear_nag_allow_370(void);
bool gear_nag_allow_3c2(void);
'''

DECL_NEW = '''bool gear_nag_allow_370(void);
bool gear_nag_allow_3c2(void);
bool gear_mm_active(void);                                    // ''' + MARK + '''
'''

IF_OLD = '''    if (frame.id != CAN_ID_SCCM_RSTALK &&
        !(frame.id == CAN_ID_EPAS_STATUS && gear_nag_allow_370()) &&
        !(frame.id == CAN_ID_VCLEFT_SWITCH && gear_nag_allow_3c2()))
        return false;
'''

IF_NEW = '''    if (frame.id != CAN_ID_SCCM_RSTALK &&
        frame.id != 0x249u &&                                  // ''' + MARK + ''' 远光拨杆帧
        !(frame.id == CAN_ID_EPAS_STATUS && gear_nag_allow_370()) &&
        !(frame.id == CAN_ID_VCLEFT_SWITCH && (gear_nag_allow_3c2() || gear_mm_active())))
        return false;
'''

# ── main.cpp：模块内状态量 ──────────────────────────────────────────────────

GLOB_OLD = '''bool      g_mm_on = false;
uint8_t   g_flash_last = 0;
static TaskHandle_t g_mm_watch = nullptr;
'''

GLOB_NEW = '''bool      g_mm_on = false;
uint8_t   g_flash_last = 0;
uint32_t  g_flash_tx = 0;                                      // ''' + MARK + ''' 实发 249 帧数
uint8_t   g_flash_block = 0;                                   // ''' + MARK + ''' 拦截原因码
static TaskHandle_t g_mm_watch = nullptr;
'''

BUF_OLD = 'static uint8_t  g_mm_249[3];'
BUF_NEW = 'static uint8_t  g_mm_249[4];                          // ' + MARK + ''' 原车 DLC=4'''

COPY_OLD = '        memcpy(g_mm_249, frame->data, 3);'
COPY_NEW = '        memcpy(g_mm_249, frame->data, 4);          // ' + MARK + ''' 保留第四字节'''

# ── main.cpp：按摩 3C2 改走主收口 ──────────────────────────────────────────

SEND3C2_OLD = '''    CanDriver *drv = can_for_bus(g_mm_m0_bus);
    if (!drv) return false;
    drv->send(f);
    return true;
'''

SEND3C2_NEW = '''    return send_on_bus(g_mm_m0_bus, f);                       // ''' + MARK + ''' 主收口计数/黑匣子
'''

# ── main.cpp：249 构造对齐原车 DLC=4 ──────────────────────────────────────

BUILD_OLD = '''static void mm_build_249(CanFrame *f, uint8_t hb) {
    f->id  = 0x249u; f->ext = 0; f->req = 0; f->dlc = 3;
    uint8_t counter = (uint8_t)(g_mm_249_counter & 0x0Fu);
    f->data[1] = (uint8_t)(((hb & 0x03u) << 4) | counter);
    f->data[2]  = g_mm_249[2];                       // 转向位照抄模板（快闪时为 0）
    f->data[0]  = (uint8_t)(MM249_CRC[counter] ^ (hb ? MM249_HB_ON_XOR : 0u));
}
'''

BUILD_NEW = '''static void mm_build_249(CanFrame *f, uint8_t hb) {
    f->id  = 0x249u; f->ext = 0; f->req = 0; f->dlc = 4;   // ''' + MARK + ''' 原车 DLC=4
    uint8_t counter = (uint8_t)(g_mm_249_counter & 0x0Fu);
    f->data[1] = (uint8_t)(((hb & 0x03u) << 4) | counter);
    f->data[2]  = g_mm_249[2];                       // 转向位照抄模板（快闪时为 0）
    f->data[3]  = 0u;                                // ''' + MARK + ''' 原车第四字节恒 0
    f->data[0]  = (uint8_t)(MM249_CRC[counter] ^ (hb ? MM249_HB_ON_XOR : 0u));
}
'''

# ── main.cpp：burst 改闸门 + 50ms + 主收口 + 实况计数 ───────────────────────

BURST_OLD = '''static void mm_hb_burst(uint32_t dur_ms, uint8_t hb) {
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

BURST_NEW = '''// ''' + MARK + ''' 发送闸门：回写拦截原因码（0=ok 1=listen_only 2=autopark 3=ota）
static uint8_t mm_tx_gate_block(void) {
    FSDState s = state_snapshot();
    if (s.op_mode == OpMode_ListenOnly) return 1u;
    if (s.autopark_tx_block) return 2u;
    if (s.tesla_ota_in_progress && !s.ignore_ota) return 3u;
    return 0u;
}

bool gear_mm_active(void) { return g_mm_on; }

// ''' + MARK + ''' 249 活模板是否在 3000ms 有效期内（状态页 flash_ready 用）
bool mm_249_fresh(void) {
    return g_mm_249_ok && (uint32_t)(millis() - g_mm_249_ms) <= 3000u;
}

static void mm_hb_burst(uint32_t dur_ms, uint8_t hb) {
    g_flash_tx = 0;
    if (!g_mm_249_ok) { g_flash_block = 4u; return; }
    if ((uint32_t)(millis() - g_mm_249_ms) > 3000u) { g_flash_block = 5u; return; }
    uint8_t gate = mm_tx_gate_block();
    if (gate) { g_flash_block = gate; return; }

    uint32_t t0 = millis();
    while ((uint32_t)(millis() - t0) < dur_ms) {
        if ((uint32_t)(millis() - g_mm_249_ms) > 3000u) { g_flash_block = 5u; break; }
        CanFrame f = {};
        mm_build_249(&f, hb);
        if (!send_on_bus(g_mm_249_bus, f)) {
            g_flash_block = 6u;                          // 挡位板无 FSD 静默期符号，失败统一记 tx_failed
            break;
        }
        g_flash_tx++;
        g_mm_249_counter = (uint8_t)((g_mm_249_counter + 1u) & 0x0Fu);
        delay(50);                                     // ''' + MARK + ''' 原车 ~20Hz / 50ms
    }
    CanFrame e = {};                                  // 收尾回零位
    mm_build_249(&e, 0u);
    if (send_on_bus(g_mm_249_bus, e)) g_flash_tx++;
}

void mm_flash(uint32_t ms) {
    g_flash_last = (uint8_t)(ms > 10000u ? 10000u : ms);
    g_flash_block = 0u;
    mm_hb_burst(ms, 1u);
}
'''

# ── web_dashboard.cpp：状态 JSON 补发送实况 ──────────────────────────────────

STATUS_OLD = '''            // [v13.14] 按摩 / 远光快闪状态
            {
                extern bool    g_mm_on;
                extern uint8_t g_flash_last;
                j += "\\"massage_on\\":";  j += g_mm_on ? 1 : 0; j += ',';
                j += "\\"flash_last\\":"; j += (int)g_flash_last;  j += ',';
            }
'''

STATUS_NEW = '''            // ''' + MARK + ''' 按摩 / 远光快闪状态（含发送实况）
            {
                extern bool     g_mm_on;
                extern uint8_t  g_flash_last;
                extern uint32_t g_flash_tx;
                extern uint8_t  g_flash_block;
                extern bool     mm_249_fresh(void);
                j += "\\"massage_on\\":";  j += g_mm_on ? 1 : 0; j += ',';
                j += "\\"flash_last\\":"; j += (int)g_flash_last;  j += ',';
                j += "\\"flash_ready\\":"; j += mm_249_fresh() ? 1 : 0; j += ',';
                j += "\\"flash_tx\\":";    j += (int)g_flash_tx;  j += ',';
                j += "\\"flash_block\\":"; j += (int)g_flash_block; j += ',';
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
        print("v13.15 already applied, skip")
        return 0

    m = one(m, DECL_OLD, DECL_NEW, "main.cpp/forward decl")
    m = one(m, IF_OLD, IF_NEW, "main.cpp/whitelist")
    m = one(m, GLOB_OLD, GLOB_NEW, "main.cpp/globals")
    m = one(m, BUF_OLD, BUF_NEW, "main.cpp/buffer")
    m = one(m, COPY_OLD, COPY_NEW, "main.cpp/capture")
    m = one(m, SEND3C2_OLD, SEND3C2_NEW, "main.cpp/3c2 route")
    m = one(m, BUILD_OLD, BUILD_NEW, "main.cpp/build 249")
    m = one(m, BURST_OLD, BURST_NEW, "main.cpp/burst")
    w = one(w, STATUS_OLD, STATUS_NEW, "web/status")

    write(main_cpp, m)
    write(web_cpp, w)
    print("v13.15 patch OK: main.cpp + web_dashboard.cpp")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
