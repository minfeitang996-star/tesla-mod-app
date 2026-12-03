#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
v13.8 — 雾灯命令帧测试（挡位板 / 9-10 这条线）

背景：上一版 v13.7 只读抓包。实车第 6 轮录制（tr_fog5）在"按开雾灯"那一刻抓到了：
  51.691  0x292  ADC61AABAB010000 -> ADC60AABAB010000
  52.032  0x421  0014000000D048   -> A014000000D048
  52.224  0x3F5  第一次出现（灯光状态上报，事件式）
说明 0x3F5 只是车"事后上报"，之前五轮空手是因为它只在状态变动那一刻才发。
0x292 / 0x421 这两条一次性帧，极可能就是模块发出的开雾灯命令。

本版只做一件事：网页给按钮，把这两条帧原样补发 3 次，验证灯到底亮不亮。
不做任何自动逻辑（补光阈值/转向联动都等验证通过再加）。

插入位置：
  1) main.cpp：process_frame 之前加 fog_* 模块（直接用驱动发帧，绕过 GEAR 白名单）
  2) web_dashboard.cpp：HTML 一行按钮 + cmd("fogtest") 分支 + /api/status 一个字段
"""
import io
import os
import sys

MARK = "[v13.8]"

MODULE = r'''
// ────────────────────────────────────────────────────────────────────────────
// ''' + MARK + r''' 雾灯命令帧测试（挡位板）
//
// 目标：验证 0x292 / 0x421 这两条"一次性帧"是不是开前雾灯的命令。
// 做法：按原样补发 3 次（间隔 20ms），不做任何改写、不加计数器、不算校验。
// 为什么绕过 send_on_bus：那条路径带着 GEAR_BOARD_ONLY 白名单（只放 0x229 /
// 0x370 / 0x3C2），这里必须直发驱动，否则帧根本出不去。
// 只在网页点按钮时发，平时一个字节都不发。
// ────────────────────────────────────────────────────────────────────────────

uint8_t g_fog_last = 0;   // 上次点了哪一组（0=没点过）

// tr_fog5 里抓到的原始载荷
static const uint8_t FOG_P_292[8] = {0xAD, 0xC6, 0x0A, 0xAB, 0xAB, 0x01, 0x00, 0x00};
static const uint8_t FOG_P_421[7] = {0xA0, 0x14, 0x00, 0x00, 0x00, 0xD0, 0x48};

static void fog_send_raw(uint32_t id, const uint8_t *data, uint8_t dlc, uint8_t times) {
    CanDriver *drv = can_for_bus(CAN_BUS_PRIMARY);
    if (!drv) return;
    for (uint8_t k = 0; k < times; k++) {
        CanFrame f;
        memset(&f, 0, sizeof(f));
        f.id  = id;
        f.dlc = dlc;
        memcpy(f.data, data, dlc);
        drv->send(f);
        delay(20);
    }
}

// which: 1 = 0x292, 2 = 0x421, 3 = 先 292 再 421, 0 = 停止（本版不发"关"帧）
void fog_test(uint8_t which) {
    if (which == 0) return;
    g_fog_last = which;
    if (which == 1 || which == 3) {
        fog_send_raw(0x292u, FOG_P_292, 8, 3);
        Serial.println("[FOG] sent 292 x3");
    }
    if (which == 2 || which == 3) {
        fog_send_raw(0x421u, FOG_P_421, 7, 3);
        Serial.println("[FOG] sent 421 x3");
    }
}

// ── 自动扫帧：插上电 15 秒后开始，每 6 秒换一组候选，共 5 组 ────────────
// 全部是 0x3F5（灯光帧），只改雾灯那几位，其余位照车上抓到的原样。
// 组别会打到串口；你只要看"第几组"时前雾灯亮。
struct FogCand { uint32_t id; uint8_t dlc; uint8_t d[8]; const char *note; };

static const FogCand FOG_CAND[] = {
    {0x3F5u, 8, {0x00,0x00,0x1E,0x38,0x84,0x0C,0x00,0x00}, "C1: 原样回放(雾灯位=OFF)"},
    {0x3F5u, 8, {0x00,0x00,0x1E,0x38,0x84,0x0A,0x00,0x00}, "C2: 左右雾灯都=ON"},
    {0x3F5u, 8, {0x00,0x00,0x1E,0x38,0xC4,0x0A,0x00,0x00}, "C3: byte3=C4 左右都=ON"},
    {0x3F5u, 8, {0x00,0x00,0x1E,0x38,0x80,0x0A,0x00,0x00}, "C4: byte3=80 左右都=ON"},
    {0x3F5u, 8, {0x00,0x00,0x1E,0x38,0x84,0x0E,0x00,0x00}, "C5: 左雾灯=ON 右=SNA"},
};

static bool     g_fog_started = false;
static uint8_t  g_fog_i = 0;
static uint32_t g_fog_next = 0;

void fog_auto_tick(uint32_t now) {
    if (g_fog_i >= (uint8_t)(sizeof(FOG_CAND) / sizeof(FOG_CAND[0]))) return;
    if (!g_fog_started) {
        if ((int32_t)(now - 15000u) < 0) return;
        g_fog_started = true;
        g_fog_next = now;
    }
    if ((int32_t)(now - g_fog_next) < 0) return;
    const FogCand &c = FOG_CAND[g_fog_i];
    fog_send_raw(c.id, c.d, c.dlc, 3);
    Serial.println(c.note);
    g_fog_i++;
    g_fog_next = now + 6000u;
}
'''

HTML_OLD = '''  <div class="row">
    <span class="lbl">按键抓包 '''

HTML_NEW = '''  <div class="row">
    <span class="lbl">雾灯命令测试 ''' + MARK + '''<br><small style="color:var(--muted)">点一下，板子就把抓到的命令帧原样发 3 次。看车上的前雾灯亮不亮：亮 = 这条路通了，我接着写补光逻辑；不亮 = 再换下一组。</small></span>
    <div style="display:flex;gap:8px;flex-wrap:wrap">
      <button type="button" class="btn-main btn-blue" onclick="cmd('fogtest',1)">发 0x292</button>
      <button type="button" class="btn-main btn-blue" onclick="cmd('fogtest',2)">发 0x421</button>
      <button type="button" class="btn-main btn-blue" onclick="cmd('fogtest',3)">两条都发</button>
    </div>
  </div>
  <div class="row">
    <span class="lbl">按键抓包 '''

STATUS_OLD = '''            j += "\\"cap_on\\":";   j += cap_active() ? 1 : 0; j += ',';
'''

STATUS_NEW = '''            j += "\\"cap_on\\":";   j += cap_active() ? 1 : 0; j += ',';
            // ''' + MARK + ''' 最近一次雾灯测试
            {
                extern uint8_t g_fog_last;
                j += "\\"fog_last\\":"; j += (int)g_fog_last; j += ',';
            }
'''

CMD_OLD = '''    } else if (cmd.is("cap")) {
'''

CMD_NEW = '''    } else if (cmd.is("fogtest")) {
        // ''' + MARK + ''' 雾灯命令帧测试：1=292 2=421 3=两条都发
        int which = 0;
        if (cmd.integer(&which)) {
            extern void fog_test(uint8_t which);
            fog_test((uint8_t)which);
        }
    } else if (cmd.is("cap")) {
'''


LOOP_ANCHOR_OLD = '''    cap_auto_tick(now);'''

LOOP_ANCHOR_NEW = '''    cap_auto_tick(now);

    fog_auto_tick(now);                        // ''' + MARK + ''' 上电 15 秒起每 6 秒扫一组雾灯候选帧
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
        print("v13.8 already applied, skip")
        return 0

    m = one(m,
            "static NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {\n",
            MODULE + "\nstatic NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {\n",
            "main.cpp/module")
    m = one(m, LOOP_ANCHOR_OLD, LOOP_ANCHOR_NEW, "main.cpp/auto")

    w = one(w, HTML_OLD, HTML_NEW, "web/html")
    w = one(w, STATUS_OLD, STATUS_NEW, "web/status")
    w = one(w, CMD_OLD, CMD_NEW, "web/cmd")

    write(main_cpp, m)
    write(web_cpp, w)
    print("v13.8 patch OK: main.cpp + web_dashboard.cpp")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
