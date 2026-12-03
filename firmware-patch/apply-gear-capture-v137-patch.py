#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.7 — 挡位板加「按键抓包」，只读不发，换挡/免打扰逻辑一行不动。

目的：雾灯、远光快闪、座椅按摩、维修模式这四样，9/10 上现在没有任何已知帧。
先把车上真实帧录下来，再写正式功能，避免盲发帧触发灯光故障码。

做法：
  1) main.cpp 顶层加 cap_* 模块：固定跟踪 8 个 ID，记录窗口内每帧的
     首帧 / 末帧 / 变化位（XOR）/ 帧数；窗口到点自动停并打到串口。
  2) process_frame 入口调 cap_note()，窗口内全部帧都喂进去（只读）。
  3) 网页加「按键抓包」按钮（cmd('cap', ms)）和结果框，/api/status 出 cap_* 字段。
"""
import io
import os
import sys

MARK = "[v13.7]"

PROTO = '''
// ── ''' + MARK + ''' 按键抓包（只读，不发送任何帧） ─────────────────────
bool     cap_active(void);
int      cap_left_ms(void);
String   cap_slot_text(int i);
'''

MODULE = r'''
// ═══════════════════════════════════════════════════════════════════════════
// ''' + MARK + r''' 按键抓包 —— 只读
//
// 为什么要有这版：雾灯 / 远光快闪 / 座椅按摩 / 维修模式都在 9/10 上，但
// 固件里一条相关帧都没有。盲发帧可能触发车身控制器的灯光故障码，所以先录：
// 你在车上做动作（开雾灯、拉远光、按腰托上键、进出维修模式），这里把窗口内
// 每帧的首帧、末帧和变化的位列出来，据此再写正式功能。
//
// 跟踪的 8 个 ID 都在 9/10（Vehicle）上：
//   0x3F5 VCFRONT_lighting   —— 转向灯/灯光请求
//   0x3C2 VCLEFT_switchStatus—— 左车身开关（拨杆、滚轮）
//   0x3E9 DAS_bodyControls   —— DAS 灯光/雨刷请求
//   0x3F8 DAS_followDistance —— 同总线常发帧，做对照
//   0x229 GearLever          —— 右拨杆（换挡用，做对照）
//   0x102 VCLEFT_doorStatus  —— 左车身门状态，做对照
//   0x370 EPAS               —— 免打扰用，做对照
//   0x399 AutopilotStatus    —— DAS 状态，做对照
// ═══════════════════════════════════════════════════════════════════════════
#define CAP_SLOTS 8

struct CapSlot {
    uint16_t id;
    uint8_t  first[CAN_FRAME_MAX_DATA_LEN];
    uint8_t  last[CAN_FRAME_MAX_DATA_LEN];
    uint8_t  dlc;
    uint32_t n;
};

static const uint16_t CAP_IDS[CAP_SLOTS] = {
    0x3F5u, 0x3C2u, 0x3E9u, 0x3F8u, 0x229u, 0x102u, 0x370u, 0x399u
};

static CapSlot  g_cap[CAP_SLOTS];
static bool     g_cap_on     = false;
static bool     g_cap_inited = false;
static uint32_t g_cap_until  = 0;
static uint32_t g_cap_ms_set = 10000u;

static void cap_init(void) {
    if (g_cap_inited) return;
    g_cap_inited = true;
    for (uint8_t i = 0; i < CAP_SLOTS; i++) {
        g_cap[i].id  = CAP_IDS[i];
        g_cap[i].dlc = 0;
        g_cap[i].n   = 0;
        memset(g_cap[i].first, 0, CAN_FRAME_MAX_DATA_LEN);
        memset(g_cap[i].last,  0, CAN_FRAME_MAX_DATA_LEN);
    }
}

static void cap_reset(void) {
    cap_init();
    for (uint8_t i = 0; i < CAP_SLOTS; i++) {
        g_cap[i].dlc = 0;
        g_cap[i].n   = 0;
        memset(g_cap[i].first, 0, CAN_FRAME_MAX_DATA_LEN);
        memset(g_cap[i].last,  0, CAN_FRAME_MAX_DATA_LEN);
    }
}

static void cap_print_one(uint8_t i) {
    CapSlot &s = g_cap[i];
    if (s.n == 0) return;
    Serial.printf("[CAP] %03X n=%lu first=", s.id, (unsigned long)s.n);
    for (uint8_t b = 0; b < s.dlc; b++) Serial.printf("%02X", s.first[b]);
    Serial.print(" last=");
    for (uint8_t b = 0; b < s.dlc; b++) Serial.printf("%02X", s.last[b]);
    Serial.print(" xor=");
    for (uint8_t b = 0; b < s.dlc; b++) Serial.printf("%02X", (uint8_t)(s.first[b] ^ s.last[b]));
    Serial.println();
}

void cap_begin(uint32_t ms) {
    cap_reset();
    if (ms < 1000u)   ms = 1000u;
    if (ms > 60000u)  ms = 60000u;
    g_cap_ms_set = ms;
    g_cap_until  = millis() + ms;
    g_cap_on     = true;
    Serial.printf("[CAP] start %lu ms, tracking %u ids\n",
                  (unsigned long)ms, (unsigned)CAP_SLOTS);
}

void cap_end(void) {
    if (!g_cap_on) return;
    g_cap_on = false;
    Serial.println("[CAP] stop");
    for (uint8_t i = 0; i < CAP_SLOTS; i++) cap_print_one(i);
}

bool cap_active(void) { return g_cap_on; }

int cap_left_ms(void) {
    if (!g_cap_on) return 0;
    int32_t left = (int32_t)(g_cap_until - millis());
    return left > 0 ? (int)left : 0;
}

// "3F5|AABBCC..|112233..|000100..|n"，App/网页直接显示，不用额外接口
String cap_slot_text(int i) {
    if (i < 0 || i >= CAP_SLOTS) return String();
    CapSlot &s = g_cap[i];
    if (s.n == 0) return String();
    String t;
    t.reserve(64);
    t += String((unsigned long)s.id, HEX);
    t += '|';
    for (uint8_t b = 0; b < s.dlc; b++) { if (b) t += ' '; t += String((unsigned int)s.first[b], HEX); }
    t += '|';
    for (uint8_t b = 0; b < s.dlc; b++) { if (b) t += ' '; t += String((unsigned int)s.last[b], HEX); }
    t += '|';
    for (uint8_t b = 0; b < s.dlc; b++) { if (b) t += ' '; t += String((unsigned int)(uint8_t)(s.first[b] ^ s.last[b]), HEX); }
    t += '|';
    t += String((unsigned long)s.n);
    return t;
}

// process_frame 入口调用：只记，不改，不发
void cap_note(uint32_t id, const uint8_t *data, uint8_t dlc) {
    if (!g_cap_on) return;
    if ((int32_t)(millis() - g_cap_until) >= 0) { cap_end(); return; }
    cap_init();
    for (uint8_t i = 0; i < CAP_SLOTS; i++) {
        if (g_cap[i].id != (uint16_t)id) continue;
        CapSlot &s = g_cap[i];
        uint8_t n = dlc > CAN_FRAME_MAX_DATA_LEN ? CAN_FRAME_MAX_DATA_LEN : dlc;
        if (s.n == 0) {
            s.dlc = n;
            memcpy(s.first, data, n);
            memcpy(s.last,  data, n);
        } else {
            if (n > s.dlc) s.dlc = n;
            for (uint8_t b = 0; b < n; b++) s.last[b] = data[b];
        }
        s.n++;
        return;
    }
}
'''

RX_OLD = '''static NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {
    uint32_t now = millis();
'''

RX_NEW = '''static NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {
    ''' + MARK + ''' 按键抓包：只读，窗口内记首帧/末帧/变化位
    cap_note(frame.id, frame.data, frame.dlc);
    uint32_t now = millis();
'''

# ── web_dashboard.cpp ───────────────────────────────────────────────────────
HTML_OLD = '''  <div class="row">
    <span class="lbl">免打扰总开关</span>
'''

HTML_NEW = '''  <div class="row">
    <span class="lbl">按键抓包 ''' + MARK + '''<br><small style="color:var(--muted)">点开始后 10 秒内做动作（开/关雾灯、拉一下远光、按腰托上键、进出维修模式）。结束后下面列出每个 ID 的首帧 / 末帧 / 变化位，截图发给开发即可。</small></span>
    <button type="button" class="btn-main btn-blue" onclick="cmd('cap',10000)">抓包 10 秒</button>
  </div>
  <div class="row" style="display:block">
    <span id="capSt" style="font-size:.8em;color:var(--text2)">空闲</span>
    <pre id="capBox" style="white-space:pre-wrap;font-size:.72em;color:var(--text2);max-height:240px;overflow:auto;margin:6px 0 0">（空）</pre>
  </div>
''' + HTML_OLD

JS_OLD = """if(document.getElementById('selNagInt')) document.getElementById('selNagInt').value=String(d.nag_int);
"""

JS_NEW = JS_OLD + """// """ + MARK + """ 按键抓包结果框
(function(){
  var box=document.getElementById('capBox'); if(!box) return;
  var st=document.getElementById('capSt');
  if(st) st.textContent=d.cap_on?('抓包中，剩 '+d.cap_left+' ms'):'空闲';
  var lines=[];
  for(var i=0;i<8;i++){ var s=d['cap_'+i]; if(s) lines.push(s); }
  box.textContent=lines.length?lines.join('\\n'):'（空）';
})();
"""

STATUS_OLD = '''            j += "\\"nag_tpl\\":";    j += gear_nag_template_ok() ? 1 : 0; j += ',';
'''

STATUS_NEW = STATUS_OLD + '''            // ''' + MARK + ''' 按键抓包状态（只读）
            extern bool cap_active(void);
            extern int  cap_left_ms(void);
            extern String cap_slot_text(int i);
            j += "\\"cap_on\\":";   j += cap_active() ? 1 : 0; j += ',';
            j += "\\"cap_left\\":"; j += cap_left_ms();          j += ',';
            for (int ci = 0; ci < 8; ci++) {
                String ct = cap_slot_text(ci);
                j += "\\"cap_"; j += ci; j += "\\":";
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
            MODULE + "\n" + PROTO + "\nstatic NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {\n",
            "main.cpp/module")
    m = one(m, RX_OLD, RX_NEW, "main.cpp/rx")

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
