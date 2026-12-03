#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.7f — 走 UART0 的串口变化记录（只读）

v13.7c 用 Serial.printf，但这块板子 Serial 编成了 USB-CDC（ARDUINO_USB_CDC_ON_BOOT=1），
CH340 那条线是 UART0，所以日志全丢。这版改成 ets_printf（ROM 控制台，直接写 UART0），
外加 1 秒一次的心跳，能同时看到：
  [TR] <sec>.<ms> <ID> old=.. new=..   某个 ID 的字节变了
  [TR] t=<sec> rx=<n>                    每秒心跳 + 已收帧数（n=0 说明总线没东西）
"""
import io
import os
import sys

MARK = "[v13.7f]"

MODULE = r'''
// ═══════════════════════════════════════════════════════════════════════════
// ''' + MARK + r''' 串口全程记录（写 UART0，CH340 能看见）
// ═══════════════════════════════════════════════════════════════════════════
extern "C" int ets_printf(const char *fmt, ...);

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
static uint32_t g_tr_frames = 0;
static uint32_t g_tr_tick_ms = 0;
static uint32_t g_tr_sec = 0;

static void tr_hex(char *dst, const uint8_t *d, uint8_t n) {
    static const char HEXD[] = "0123456789ABCDEF";
    for (uint8_t b = 0; b < n; b++) {
        uint8_t v = d[b];
        dst[b * 2]     = HEXD[v >> 4];
        dst[b * 2 + 1] = HEXD[v & 0x0F];
    }
    dst[n * 2] = 0;
}

static void tr_line(uint32_t ms, uint32_t id, const uint8_t *old, uint8_t on,
                    const uint8_t *nw, uint8_t nn) {
    char line[96];
    char hx[20];
    id &= 0x1FFFFFFFu;
    int p = snprintf(line, sizeof(line), "[TR] %u.%03u %08X",
                     (unsigned)(ms / 1000), (unsigned)(ms % 1000), (unsigned)id);
    tr_hex(hx, old, on);
    p += snprintf(line + p, sizeof(line) - p, " old=%s", hx);
    tr_hex(hx, nw, nn);
    p += snprintf(line + p, sizeof(line) - p, " new=%s", hx);
    (void)p;
    ets_printf("%s\n", line);
}

void tr_note(uint32_t id, const uint8_t *data, uint8_t dlc) {
    g_tr_frames++;
    if (!g_tr_on) return;
    uint8_t n = dlc > CAN_FRAME_MAX_DATA_LEN ? CAN_FRAME_MAX_DATA_LEN : dlc;
    for (uint16_t i = 0; i < g_tr_used; i++) {
        TrSlot &s = g_tr[i];
        if (s.id != (uint16_t)id) continue;
        bool diff = (n != s.dlc);
        for (uint8_t b = 0; b < n && !diff; b++) if (s.last[b] != data[b]) diff = true;
        if (!diff) { s.n++; return; }
        tr_line(millis(), id, s.last, s.dlc, data, n);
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
    tr_line(millis(), id, s.last, n, data, n);
}

void tr_tick(uint32_t now) {
    if (now - g_tr_tick_ms < 1000) return;
    g_tr_tick_ms = now;
    g_tr_sec++;
    char l[48];
    snprintf(l, sizeof(l), "[TR] t=%u rx=%u ids=%u", (unsigned)g_tr_sec,
             (unsigned)g_tr_frames, (unsigned)g_tr_used);
    ets_printf("%s\n", l);
}
'''

RX_OLD = '''static NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {
'''

RX_NEW = '''static NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {
    // ''' + MARK + ''' 串口记录（只读，写 UART0）
    tr_note(frame.id, frame.data, frame.dlc);
'''

LOOP_OLD = '''    gear_wheel_tick(now);
'''

LOOP_NEW = '''    gear_wheel_tick(now);
    tr_tick(now);                              // ''' + MARK + ''' 心跳
'''

BOOT_OLD = '''    Serial.println("[GEAR-BOARD] AP \\"Tesla-Gear\\" 192.168.5.1 | TX = 0x229 only");
'''

BOOT_NEW = '''    Serial.println("[GEAR-BOARD] AP \\"Tesla-Gear\\" 192.168.5.1 | TX = 0x229 only");
    ets_printf("\\n[TR] ==== v13.7f UART trace ready (CH340 115200) ====\\n");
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
    m = read(mp)
    if MARK in m:
        print("already applied")
        return 0
    m = one(m, RX_OLD, MODULE + "\n" + RX_NEW, "module+rx")
    m = one(m, LOOP_OLD, LOOP_NEW, "loop")
    m = one(m, BOOT_OLD, BOOT_NEW, "boot")
    write(mp, m)
    print("v13.7f OK")
    return 0


sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
