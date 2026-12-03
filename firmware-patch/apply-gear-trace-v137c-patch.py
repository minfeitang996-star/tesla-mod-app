#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.7c — 串口全程记录 CAN 变化（只读，不发帧）

v13.7b 的抓包只记「窗口首帧/末帧」，动作做完回到原状态就看不出来了。
这版改成串口实时打印：任何一个 ID 的字节跟上次不同，就打一行
  [TR] <ms> <ID> <旧字节> -> <新字节>
这样雾灯开关、远光闪、腰托双击全都能抓，不用管顺序和间隔。

只读：不动 send_on_bus 白名单，不发任何帧；换挡与免打扰逻辑零改动。
"""
import io
import os
import sys

MARK = "[v13.7c]"

MODULE = r'''
// ═══════════════════════════════════════════════════════════════════════════
// ''' + MARK + r''' 串口全程记录（只读）：某 ID 的字节一变就打一行
//   [TR] <ms> <ID> <旧> -> <新>
// 用来在台面上/车上按按钮时，直接看出雾灯、远光、座椅是哪一帧哪一位。
// ═══════════════════════════════════════════════════════════════════════════
#define TR_MAX 64

struct TrSlot {
    uint16_t id;
    uint8_t  dlc;
    uint8_t  last[CAN_FRAME_MAX_DATA_LEN];
    uint32_t n;
};

static TrSlot   g_tr[TR_MAX];
static uint16_t g_tr_used = 0;
static bool     g_tr_on   = true;

static void tr_dump(uint16_t id, uint8_t dlc, const uint8_t *d) {
    Serial.printf("[TR] %lu %03X", (unsigned long)millis(), id);
    for (uint8_t b = 0; b < dlc; b++) Serial.printf(" %02X", d[b]);
}

void tr_note(uint32_t id, const uint8_t *data, uint8_t dlc) {
    if (!g_tr_on) return;
    uint8_t n = dlc > CAN_FRAME_MAX_DATA_LEN ? CAN_FRAME_MAX_DATA_LEN : dlc;
    for (uint16_t i = 0; i < g_tr_used; i++) {
        TrSlot &s = g_tr[i];
        if (s.id != (uint16_t)id) continue;
        bool diff = (n != s.dlc);
        for (uint8_t b = 0; b < n && !diff; b++) if (s.last[b] != data[b]) diff = true;
        if (!diff) { s.n++; return; }
        Serial.printf("[TR] %lu %03X", (unsigned long)millis(), id);
        for (uint8_t b = 0; b < s.dlc; b++) Serial.printf("%s%02X", b ? "" : " old=", s.last[b]);
        for (uint8_t b = 0; b < n; b++)     Serial.printf("%s%02X", b ? "" : " new=", data[b]);
        Serial.println();
        for (uint8_t b = 0; b < n; b++) s.last[b] = data[b];
        s.dlc = n;
        s.n++;
        return;
    }
    if (g_tr_used >= TR_MAX) return;
    TrSlot &s = g_tr[g_tr_used++];
    s.id  = (uint16_t)id;
    s.dlc = n;
    s.n   = 1;
    for (uint8_t b = 0; b < n; b++) s.last[b] = data[b];
    tr_dump((uint16_t)id, n, data);
    Serial.println();
}

void tr_set(bool on) { g_tr_on = on; Serial.printf("[TR] trace %s\n", on ? "on" : "off"); }
'''

RX_OLD = '''static NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {
    // ''' + "[v13.7]" + ''' 按键抓包：只读，窗口内记每个 ID 的帧数/首帧/末帧
'''

RX_NEW = '''static NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {
    // ''' + MARK + ''' 串口全程记录（只读）
    tr_note(frame.id, frame.data, frame.dlc);
    // ''' + "[v13.7]" + ''' 按键抓包：只读，窗口内记每个 ID 的帧数/首帧/末帧
'''

CMD_OLD = '''    } else if (cmd.is("cap")) {
'''

CMD_NEW = '''    } else if (cmd.is("trace")) {
        // ''' + MARK + ''' 串口变化记录开关
        int v = 0;
        if (cmd.integer(&v)) {
            extern void tr_set(bool on);
            tr_set(v != 0);
        }
    } else if (cmd.is("cap")) {
'''


def read(p):
    with io.open(p, encoding="utf-8") as f:
        return f.read()


def write(p, t):
    with io.open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(t)


def one(text, old, new, tag):
    if text.count(old) != 1:
        raise SystemExit("anchor count=%d in %s: %r" % (text.count(old), tag, old[:60]))
    return text.replace(old, new)


def main(root):
    fw = os.path.join(root, "esp32", ".firmware")
    mp = os.path.join(fw, "main.cpp")
    wp = os.path.join(fw, "web_dashboard.cpp")
    m = read(mp)
    w = read(wp)
    if MARK in m:
        print("already applied")
        return 0
    m = one(m, "static NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {\n",
            MODULE + "\nstatic NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {\n",
            "module")
    m = one(m, RX_OLD, RX_NEW, "rx")
    w = one(w, CMD_OLD, CMD_NEW, "cmd")
    write(mp, m)
    write(wp, w)
    print("v13.7c OK")
    return 0


sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
