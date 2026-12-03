#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.7 — 挡位板加「按键抓包」，只读不发，换挡/免打扰逻辑一行不动。

目的：前雾灯、远光快闪、座椅按摩、维修模式这四样，9/10 上现在没有任何已知帧。
先把车上真实帧录下来，再写正式功能，避免盲发帧触发灯光故障码。

做法：
  1) main.cpp 顶层加 cap_* 模块：一张 48 条的 ID 表，窗口内记录每个 ID 的
     帧数 / 首帧 / 末帧 / 首次与末次时间，窗口到点自动停并打到串口。
  2) process_frame 入口调 cap_note()，窗口内全部帧都喂进去（只读、不改、不发）。
  3) 网页加「抓包 15 / 30 秒」按钮（cmd('cap', ms)），结果框列出全部 ID；
     /api/status 出 cap_* 字段，PC 上也能直接 curl 取。
"""
import io
import os
import sys

MARK = "[v13.7]"

MODULE = r'''
// ═══════════════════════════════════════════════════════════════════════════
// ''' + MARK + r''' 按键抓包 —— 只读（不发送任何帧）
//
// 为什么要有这版：雾灯 / 远光快闪 / 座椅按摩 / 维修模式都在 9/10 上，但固件里
// 一条相关帧都没有。盲发帧可能触发车身控制器灯光故障码，所以先录：
// 点「抓包」后你在车上做动作（屏幕开雾灯、拉一下远光、按腰托上键、进出维修模式），
// 这里把窗口内出现过的每个 ID 的帧数、首帧、末帧全列出来，据此再写正式功能。
//
// 不设固定名单，全部记：48 条表足够装下 9/10 总线一次动作里出现的所有 ID。
// ═══════════════════════════════════════════════════════════════════════════
#define CAP_MAX 48

struct CapSlot {
    uint16_t id;
    uint8_t  dlc;
    uint8_t  first[CAN_FRAME_MAX_DATA_LEN];
    uint8_t  last[CAN_FRAME_MAX_DATA_LEN];
    uint32_t n;
    uint32_t t_first;
    uint32_t t_last;
};

static CapSlot  g_cap[CAP_MAX];
static uint16_t g_cap_used   = 0;
static bool     g_cap_on     = false;
static bool     g_cap_result = false;
static bool     g_cap_auto   = false;
static uint32_t g_cap_until  = 0;
static uint32_t g_cap_start  = 0;

static void cap_reset(void) {
    g_cap_used   = 0;
    g_cap_result = false;
    for (uint16_t i = 0; i < CAP_MAX; i++) {
        g_cap[i].id  = 0;
        g_cap[i].dlc = 0;
        g_cap[i].n   = 0;
        g_cap[i].t_first = 0;
        g_cap[i].t_last  = 0;
        memset(g_cap[i].first, 0, CAN_FRAME_MAX_DATA_LEN);
        memset(g_cap[i].last,  0, CAN_FRAME_MAX_DATA_LEN);
    }
}

static void cap_print_one(uint16_t i) {
    CapSlot &s = g_cap[i];
    if (s.n == 0) return;
    Serial.printf("[CAP] %03X n=%lu t=%lu..%lu first=", s.id, (unsigned long)s.n,
                  (unsigned long)s.t_first, (unsigned long)s.t_last);
    for (uint8_t b = 0; b < s.dlc; b++) Serial.printf("%02X", s.first[b]);
    Serial.print(" last=");
    for (uint8_t b = 0; b < s.dlc; b++) Serial.printf("%02X", s.last[b]);
    Serial.print(" xor=");
    for (uint8_t b = 0; b < s.dlc; b++) Serial.printf("%02X", (uint8_t)(s.first[b] ^ s.last[b]));
    Serial.println();
}

void cap_begin(uint32_t ms) {
    cap_reset();
    if (ms < 2000u)  ms = 2000u;
    if (ms > 60000u) ms = 60000u;
    g_cap_start = millis();
    g_cap_until = g_cap_start + ms;
    g_cap_on    = true;
    Serial.printf("[CAP] start %lu ms\n", (unsigned long)ms);
}

void cap_end(void) {
    if (!g_cap_on) return;
    g_cap_on     = false;
    g_cap_result = true;
    Serial.printf("[CAP] stop, ids=%u, span=%lu ms\n", (unsigned)g_cap_used,
                  (unsigned long)(millis() - g_cap_start));
    for (uint16_t i = 0; i < g_cap_used; i++) cap_print_one(i);
}

bool cap_active(void) { return g_cap_on; }

int cap_left_ms(void) {
    if (!g_cap_on) return 0;
    int32_t left = (int32_t)(g_cap_until - millis());
    return left > 0 ? (int)left : 0;
}

uint16_t cap_count(void) { return g_cap_used; }

// "3F5|n|first|last"，App / 网页 / curl 都直接用，不额外开接口
String cap_slot_text(uint16_t i) {    if (i >= g_cap_used) return String();
    CapSlot &s = g_cap[i];
    String t;
    t.reserve(80);
    t += String((unsigned long)s.id, HEX);
    t += '|';
    t += String((unsigned long)s.n);
    t += '|';
    for (uint8_t b = 0; b < s.dlc; b++) { if (b) t += ' '; t += String((unsigned int)s.first[b], HEX); }
    t += '|';
    for (uint8_t b = 0; b < s.dlc; b++) { if (b) t += ' '; t += String((unsigned int)s.last[b], HEX); }
    return t;
}

// 上电 5 秒后自动抓 90 秒：不依赖 WiFi，插 USB 看串口就行
void cap_auto_tick(uint32_t now) {
    if (g_cap_auto) return;
    if ((int32_t)(now - 5000) < 0) return;
    g_cap_auto = true;
    cap_begin(90000u);
    Serial.println("[CAP] auto 90s, no wifi needed");
}

// process_frame 入口调用：只记，不改，不发
void cap_note(uint32_t id, const uint8_t *data, uint8_t dlc) {
    if (!g_cap_on) return;
    if ((int32_t)(millis() - g_cap_until) >= 0) { cap_end(); return; }
    uint8_t n = dlc > CAN_FRAME_MAX_DATA_LEN ? CAN_FRAME_MAX_DATA_LEN : dlc;
    for (uint16_t i = 0; i < g_cap_used; i++) {
        CapSlot &s = g_cap[i];
        if (s.id != (uint16_t)id) continue;
        if (n > s.dlc) s.dlc = n;
        for (uint8_t b = 0; b < n; b++) s.last[b] = data[b];
        s.n++;
        s.t_last = millis() - g_cap_start;
        return;
    }
    if (g_cap_used >= CAP_MAX) return;
    CapSlot &s = g_cap[g_cap_used++];
    s.id  = (uint16_t)id;
    s.dlc = n;
    s.n   = 1;
    s.t_first = millis() - g_cap_start;
    s.t_last  = s.t_first;
    memcpy(s.first, data, n);
    memcpy(s.last,  data, n);
}
'''

RX_OLD = '''static NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {
    uint32_t now = millis();
'''

RX_NEW = '''static NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {
    // ''' + MARK + ''' 按键抓包：只读，窗口内记每个 ID 的帧数/首帧/末帧
    cap_note(frame.id, frame.data, frame.dlc);
    uint32_t now = millis();
'''

# 上电自动抓一把：插 USB 就能录，不依赖 WiFi
LOOP_OLD = '''    gear_nag_tick(now);                        // [v13.6] AP 免打扰
'''

LOOP_NEW = '''    gear_nag_tick(now);                        // [v13.6] AP 免打扰

    cap_auto_tick(now);                        // ''' + MARK + ''' 上电 5 秒后自动抓 90 秒（不依赖 WiFi）
'''

# ── web_dashboard.cpp ───────────────────────────────────────────────────────
HTML_OLD = '''  <div class="row">
    <span class="lbl">免打扰总开关</span>
'''

HTML_NEW = '''  <div class="row">
    <span class="lbl">按键抓包 ''' + MARK + '''<br><small style="color:var(--muted)">点下面按钮，然后 15/30 秒内做动作：屏幕开/关雾灯、拉一下远光、按腰托上键、进出维修模式。做完看下面结果框（也可在电脑上直接取 /api/status 的 cap_* 字段）。</small></span>
    <div style="display:flex;gap:8px;flex-wrap:wrap">
      <button type="button" class="btn-main btn-blue" onclick="cmd('cap',15000)">抓包 15 秒</button>
      <button type="button" class="btn-main btn-blue" onclick="cmd('cap',30000)">抓包 30 秒</button>
      <button type="button" class="btn-main" onclick="cmd('cap',0)">停止</button>
    </div>
  </div>
  <div class="row" style="display:block">
    <span id="capSt" style="font-size:.8em;color:var(--text2)">空闲</span>
    <pre id="capBox" style="white-space:pre-wrap;font-size:.72em;color:var(--text2);max-height:300px;overflow:auto;margin:6px 0 0">（空）</pre>
  </div>
''' + HTML_OLD

JS_OLD = """if(document.getElementById('selNagInt')) document.getElementById('selNagInt').value=String(d.nag_int);
"""

JS_NEW = JS_OLD + """// """ + MARK + """ 按键抓包结果框
(function(){
  var box=document.getElementById('capBox'); if(!box) return;
  var st=document.getElementById('capSt');
  if(st) st.textContent=d.cap_on?('抓包中，剩 '+d.cap_left+' ms'):(d.cap_n?('抓完，共 '+d.cap_n+' 个 ID'):'空闲');
  var lines=[];
  for(var i=0;i<d.cap_n;i++){ var s=d['cap_'+i]; if(s) lines.push(s); }
  box.textContent=lines.length?lines.join('\\n'):'（空）';
})();
"""

STATUS_OLD = '''            j += "\\"nag_tpl\\":";    j += gear_nag_template_ok() ? 1 : 0; j += ',';
'''

STATUS_NEW = STATUS_OLD + '''            // ''' + MARK + ''' 按键抓包状态（只读）
            extern bool cap_active(void);
            extern int  cap_left_ms(void);
            extern uint16_t cap_count(void);
            extern String cap_slot_text(uint16_t i);
            j += "\\"cap_on\\":";   j += cap_active() ? 1 : 0; j += ',';
            j += "\\"cap_left\\":"; j += cap_left_ms();          j += ',';
            j += "\\"cap_n\\":";    j += (int)cap_count();       j += ',';
            for (uint16_t ci = 0; ci < cap_count(); ci++) {
                String ct = cap_slot_text(ci);
                j += "\\"cap_"; j += (int)ci; j += "\\":";
                if (ct.length()) { j += '"'; j += ct; j += '"'; }
                j += ',';
            }
'''

CMD_OLD = '''    } else if (cmd.is("continuous_ap")) {
'''

CMD_NEW = '''    } else if (cmd.is("cap")) {
        // ''' + MARK + ''' 按键抓包：value = 抓多少毫秒（<=0 停止）
        int ms = 0;
        if (cmd.integer(&ms)) {
            extern void cap_begin(uint32_t ms);
            extern void cap_end(void);
            if (ms <= 0) cap_end();
            else         cap_begin((uint32_t)ms);
            Serial.printf("[Web] 按键抓包: %d ms\\n", ms);
        }
    } else if (cmd.is("continuous_ap")) {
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
        print("v13.7 already applied, skip")
        return 0

    m = one(m, "static NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {\n",
            MODULE + "\nstatic NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {\n",
            "main.cpp/module")
    m = one(m, RX_OLD, RX_NEW, "main.cpp/rx")
    m = one(m, LOOP_OLD, LOOP_NEW, "main.cpp/loop")

    w = one(w, HTML_OLD, HTML_NEW, "web/html")
    w = one(w, JS_OLD, JS_NEW, "web/js")
    w = one(w, STATUS_OLD, STATUS_NEW, "web/status")
    w = one(w, CMD_OLD, CMD_NEW, "web/cmd")

    write(main_cpp, m)
    write(web_cpp, w)
    print("v13.7 patch OK: main.cpp + web_dashboard.cpp")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
