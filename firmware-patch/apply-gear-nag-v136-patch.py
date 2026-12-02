#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.6 — 挡位板加「AP 免打扰」三种方式，换挡逻辑一行不动。

做法：
  1) send_on_bus 的 GEAR_BOARD_ONLY 白名单多放两帧：0x370（无感扭矩）与
     0x3C2（滚轮成对脉冲）。其余帧照旧全部丢弃。
  2) 新增 gear_nag 模块：NVS 存 开关 / 方式 / 间隔，AP 激活才动作。
       - 方式 0 无感：复用上游 0x370 扭矩回显（只在车要提醒时才发）
       - 方式 1 左滚轮：0x3C2 mux1 byte2 的 tick +1，1 秒后 -1，净零
       - 方式 2 右滚轮：同上，改 byte3（AP 速度 ±1 码）
  3) 网页加三个控件（总开关 / 方式 / 间隔），/api/status 出对应字段。
  4) 换挡相关函数一个字节都不改。
"""
import io
import os
import sys

MARK = "[v13.6]"

# ── main.cpp ────────────────────────────────────────────────────────────────
PROTO = '''
// ── v13.6 白名单：只有免打扰用到的两帧可以出去 ────────────────────────────
bool gear_nag_allow_370(void);
bool gear_nag_allow_3c2(void);
'''

SEND_OLD = '''    if (frame.id != CAN_ID_SCCM_RSTALK) return false;
'''

SEND_NEW = '''    if (frame.id != CAN_ID_SCCM_RSTALK &&
        !(frame.id == CAN_ID_EPAS_STATUS && gear_nag_allow_370()) &&
        !(frame.id == CAN_ID_VCLEFT_SWITCH && gear_nag_allow_3c2()))
        return false;
'''

MODULE = r'''
// ═══════════════════════════════════════════════════════════════════════════
// ''' + MARK + r''' AP 免打扰（NAG 静音）——三种方式，换挡逻辑不参与
//
// 目的：开 AP 后车会反复提示“请握方向盘”。这里用三种互不相同的办法让车
// 认为手在方向盘上，全都只在 AP 激活时动作，AP 一退立即停：
//   0 无感     —— 0x370 EPAS 扭矩回显（上游 nag killer 原逻辑，不产生任何
//                 可见变化：音量不跳、速度不跳、方向盘不抖）
//   1 左滚轮   —— 0x3C2 mux1 的 byte2（左滚轮 tick）+1，1 秒后 -1，净零，
//                 表现是音量条 +1 再 -1
//   2 右滚轮   —— 同上，改 byte3（右滚轮 tick），AP 速度 +1 码再 -1 码
//
// 0x3C2 的布局来自 DBC：BO_ 962 VCLEFT_switchStatus，mux1 才有滚轮 tick，
// 6 位二进制补码，一档 = 1 tick；该帧没有 counter / checksum，所以只改
// byte2/byte3，其余字节照抄车自己最近一帧，不会搅乱其他开关位。
// ═══════════════════════════════════════════════════════════════════════════
static Preferences g_nag_prefs;
static bool     g_nag_ready    = false;
static bool     g_nag_on       = true;   // 默认开：上车就静音
static uint8_t  g_nag_mode     = 0;      // 0 无感 / 1 左滚轮 / 2 右滚轮
static uint8_t  g_nag_int_s    = 3;      // 1 / 2 / 3 秒
static bool     g_nag_tpl_ok   = false;
static uint8_t  g_nag_tpl[CAN_FRAME_MAX_DATA_LEN];
static CanBusId g_nag_tpl_bus  = CAN_BUS_PRIMARY;
static uint32_t g_nag_tpl_ms   = 0;
static uint32_t g_nag_last_ms  = 0;      // 上一次向上脉冲
static uint32_t g_nag_down_at  = 0;      // 该回补的时刻（0 = 不回补）
static uint32_t g_nag_pulses   = 0;
static uint32_t g_nag_restores = 0;

static void gear_nag_prefs_load(void) {
    if (g_nag_ready) return;
    g_nag_ready = true;
    if (g_nag_prefs.begin("nagn", false)) {
        g_nag_on    = g_nag_prefs.getBool("on", true);
        g_nag_mode  = g_nag_prefs.getUChar("mode", 0);
        g_nag_int_s = g_nag_prefs.getUChar("int", 3);
        if (g_nag_mode > 2) g_nag_mode = 0;
        if (g_nag_int_s < 1 || g_nag_int_s > 3) g_nag_int_s = 3;
    }
}

static void gear_nag_prefs_store(void) {
    if (!g_nag_ready) return;
    g_nag_prefs.putBool("on", g_nag_on);
    g_nag_prefs.putUChar("mode", g_nag_mode);
    g_nag_prefs.putUChar("int", g_nag_int_s);
}

bool gear_nag_enabled(void)        { gear_nag_prefs_load(); return g_nag_on; }
int  gear_nag_mode_get(void)       { gear_nag_prefs_load(); return (int)g_nag_mode; }
int  gear_nag_interval_get(void)   { gear_nag_prefs_load(); return (int)g_nag_int_s; }
uint32_t gear_nag_pulse_count(void)   { return g_nag_pulses; }
uint32_t gear_nag_restore_count(void) { return g_nag_restores; }
bool gear_nag_template_ok(void)    { return g_nag_tpl_ok; }

void gear_nag_set_enabled(bool on) {
    gear_nag_prefs_load();
    g_nag_on = on;
    if (!on) { g_nag_last_ms = 0; g_nag_down_at = 0; }
    gear_nag_prefs_store();
}
void gear_nag_set_mode(int mode) {
    gear_nag_prefs_load();
    if (mode < 0 || mode > 2) return;
    if (g_nag_mode != (uint8_t)mode) { g_nag_last_ms = 0; g_nag_down_at = 0; }
    g_nag_mode = (uint8_t)mode;
    gear_nag_prefs_store();
}
void gear_nag_set_interval(int s) {
    gear_nag_prefs_load();
    if (s < 1 || s > 3) return;
    g_nag_int_s = (uint8_t)s;
    gear_nag_prefs_store();
}

// 白名单：方式 0 只放 0x370，方式 1/2 只放 0x3C2。关掉就一帧都不放。
bool gear_nag_allow_370(void) {
    gear_nag_prefs_load();
    return g_nag_on && g_nag_mode == 0;
}
bool gear_nag_allow_3c2(void) {
    gear_nag_prefs_load();
    return g_nag_on && (g_nag_mode == 1 || g_nag_mode == 2);
}

// 收 0x3C2 时留一份模板：以后注入就照抄车自己那帧，只改滚轮 tick。
void gear_nag_on_3c2(const CanFrame *frame, CanBusId bus) {
    if (frame->dlc < 4) return;
    if ((frame->data[0] & 0x03u) != 1u) return;   // 只要 mux1（滚轮那一格）
    uint8_t n = frame->dlc > CAN_FRAME_MAX_DATA_LEN ? CAN_FRAME_MAX_DATA_LEN : frame->dlc;
    memcpy(g_nag_tpl, frame->data, n);
    g_nag_tpl_bus = bus;
    g_nag_tpl_ms  = millis();
    g_nag_tpl_ok  = true;
}

static int gear_nag_signed6(uint8_t raw) {
    uint8_t v = (uint8_t)(raw & 0x3Fu);
    return (v & 0x20u) ? (int)v - 64 : (int)v;
}

static bool gear_nag_send_pulse(int delta) {
    if (!g_nag_tpl_ok) return false;
    if ((uint32_t)(millis() - g_nag_tpl_ms) > 3000u) return false;   // 模板太旧就不发
    CanFrame f = {};
    f.id  = CAN_ID_VCLEFT_SWITCH;
    f.ext = 0;
    f.req = 0;
    f.dlc = CAN_FRAME_MAX_DATA_LEN;
    memcpy(f.data, g_nag_tpl, CAN_FRAME_MAX_DATA_LEN);
    f.data[0] = (uint8_t)((f.data[0] & 0xFCu) | 0x01u);   // 锁死 mux1
    int8_t cur_byte = (g_nag_mode == 1) ? 2 : 3;
    int base = gear_nag_signed6(f.data[cur_byte]);
    int val  = base + delta;
    if (val > 31)  val -= 64;
    if (val < -32) val += 64;
    f.data[cur_byte] = (uint8_t)(val & 0x3Fu);
    bool ok = send_on_bus(g_nag_tpl_bus, f);
    if (ok) {
        Serial.printf("[NAG] %s wheel %+d tick (%d->%d) on bus %d\n",
                      g_nag_mode == 1 ? "left" : "right", delta, base, val,
                      (int)bus_index(g_nag_tpl_bus));
    }
    return ok;
}

// 主循环调用（gear_wheel_tick 旁边）。只在 AP 激活时动作，AP 一退立即清零。
void gear_nag_tick(uint32_t now_ms) {
    gear_nag_prefs_load();
    if (!g_nag_on) return;

    if (g_nag_mode == 0) {
        // 无感：上游 nag killer 只在车真要提醒（handsOn 0 或 3）才回显 0x370，
        // 这里只保证它开着；不额外发任何帧。
        if (!g_state.nag_killer) {
            state_enter();
            g_state.nag_killer = true;
            state_exit();
        }
        return;
    }

// ''' + MARK + r''' 滚轮两档要 AP 在才动，避免平时拨动音量/速度
    FSDState s = state_snapshot();
    if (!s.ap_active) {
        g_nag_last_ms = 0;
        g_nag_down_at = 0;
        return;
    }
    if (!g_nag_tpl_ok || (uint32_t)(now_ms - g_nag_tpl_ms) > 3000u) return;

    // 先回补：向上那一下之后 1 秒，发相反的一 tick，净值回 0
    if (g_nag_down_at != 0 && (int32_t)(now_ms - g_nag_down_at) >= 0) {
        g_nag_down_at = 0;
        if (gear_nag_send_pulse(-1)) g_nag_restores++;
    }
    if (g_nag_down_at != 0) return;    // 回补窗口内不叠新的

    uint32_t interval = (uint32_t)g_nag_int_s * 1000u;
    if (g_nag_last_ms == 0 || (uint32_t)(now_ms - g_nag_last_ms) >= interval) {
        if (gear_nag_send_pulse(+1)) {
            g_nag_last_ms = now_ms;
            g_nag_down_at = now_ms + 1000u;
            g_nag_pulses++;
        }
    }
}
'''

RX_OLD = '''    if (frame.id == CAN_ID_VCLEFT_SWITCH) {
        gear_wheel_poll_swc(&frame, millis());
    }'''

RX_NEW = '''    if (frame.id == CAN_ID_VCLEFT_SWITCH) {
        gear_nag_on_3c2(&frame, bus);          // ''' + MARK + ''' 留一份滚轮模板
        gear_wheel_poll_swc(&frame, millis());
    }'''

TICK_OLD = '''    gear_wheel_tick(now);
'''

TICK_NEW = '''    gear_wheel_tick(now);
    gear_nag_tick(now);                        // ''' + MARK + ''' AP 免打扰
'''

# ── web_dashboard.cpp ───────────────────────────────────────────────────────
HTML_OLD = '''  <div class="row">
    <span class="lbl">NAG Killer</span>
    <label class="sw"><input type="checkbox" id="swNag" onchange="cmd('nag',this.checked)"><span class="sl2"></span></label>
  </div>
'''

HTML_NEW = HTML_OLD + '''  <div class="row">
    <span class="lbl">AP 免打扰<br><small style="color:var(--muted)">开 AP 后不再提示“请握方向盘”。无感=什么都不动；滚轮=音量/速度滚一格再回一格。</small></span>
    <select id="selNagMode" onchange="cmd('nag_mode',parseInt(this.value,10))">
      <option value="0">无感（推荐）</option>
      <option value="1">左滚轮 · 音量</option>
      <option value="2">右滚轮 · 速度</option>
    </select>
  </div>
  <div class="row">
    <span class="lbl">免打扰间隔</span>
    <select id="selNagInt" onchange="cmd('nag_int',parseInt(this.value,10))">
      <option value="1">1 秒</option>
      <option value="2">2 秒</option>
      <option value="3">3 秒</option>
    </select>
  </div>
  <div class="row">
    <span class="lbl">免打扰总开关</span>
    <label class="sw"><input type="checkbox" id="swNagOn" onchange="cmd('nag_on',this.checked)"><span class="sl2"></span></label>
  </div>
'''

JS_OLD = """if(document.getElementById('swNag')) document.getElementById('swNag').checked=d.nag_killer;
"""

JS_NEW = JS_OLD + """if(document.getElementById('swNagOn')) document.getElementById('swNagOn').checked=d.nag_on;
if(document.getElementById('selNagMode')) document.getElementById('selNagMode').value=String(d.nag_mode);
if(document.getElementById('selNagInt')) document.getElementById('selNagInt').value=String(d.nag_int);
"""

STATUS_OLD = '''            j += "\\"swc_right\\":";   j += gear_swc_right_enabled() ? 1 : 0; j += ',';
'''

STATUS_NEW = STATUS_OLD + '''            // ''' + MARK + ''' AP 免打扰（NAG 静音）状态与计数
            extern bool gear_nag_enabled(void);
            extern int  gear_nag_mode_get(void);
            extern int  gear_nag_interval_get(void);
            extern uint32_t gear_nag_pulse_count(void);
            extern uint32_t gear_nag_restore_count(void);
            extern bool gear_nag_template_ok(void);
            j += "\\"nag_on\\":";     j += gear_nag_enabled() ? 1 : 0;  j += ',';
            j += "\\"nag_mode\\":";   j += gear_nag_mode_get();         j += ',';
            j += "\\"nag_int\\":";    j += gear_nag_interval_get();     j += ',';
            j += "\\"nag_pulses\\":"; j += (int)gear_nag_pulse_count();  j += ',';
            j += "\\"nag_restores\\":"; j += (int)gear_nag_restore_count(); j += ',';
            j += "\\"nag_tpl\\":";    j += gear_nag_template_ok() ? 1 : 0; j += ',';
'''

CMD_OLD = '''    } else if (cmd.is("continuous_ap")) {
'''

CMD_NEW = '''    } else if (cmd.is("nag_on")) {
        // ''' + MARK + ''' AP 免打扰总开关
        bool enabled;
        if (cmd.boolean(&enabled)) {
            extern void gear_nag_set_enabled(bool on);
            gear_nag_set_enabled(enabled);
            Serial.printf("[Web] AP 免打扰: %s\\n", enabled ? "ON" : "OFF");
        }
    } else if (cmd.is("nag_mode")) {
        // ''' + MARK + ''' 0 无感 / 1 左滚轮 / 2 右滚轮
        int mode = -1;
        if (cmd.integer(&mode)) {
            extern void gear_nag_set_mode(int m);
            gear_nag_set_mode(mode);
            Serial.printf("[Web] AP 免打扰方式: %d\\n", mode);
        }
    } else if (cmd.is("nag_int")) {
        // ''' + MARK + ''' 1 / 2 / 3 秒
        int sec = 0;
        if (cmd.integer(&sec)) {
            extern void gear_nag_set_interval(int s);
            gear_nag_set_interval(sec);
            Serial.printf("[Web] AP 免打扰间隔: %d s\\n", sec);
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
        print("v13.6 already applied, skip")
        return 0

    # 1) 白名单前置声明
    m = one(m, "static bool send_on_bus(CanBusId bus, const CanFrame &frame) {\n",
            PROTO + "\nstatic bool send_on_bus(CanBusId bus, const CanFrame &frame) {\n", "main.cpp/send decl")
    # 2) 白名单
    m = one(m, SEND_OLD, SEND_NEW, "main.cpp/send body")
    # 3) 模块
    m = one(m, "void gear_swc_set_right(bool on) {\n    gear_swc_prefs_load();\n    g_swc_right_on = on;\n    gear_swc_prefs_store();\n}\n",
            "void gear_swc_set_right(bool on) {\n    gear_swc_prefs_load();\n    g_swc_right_on = on;\n    gear_swc_prefs_store();\n}\n" + MODULE, "main.cpp/module")
    # 4) RX 模板
    m = one(m, RX_OLD, RX_NEW, "main.cpp/rx")
    # 5) 主循环
    m = one(m, TICK_OLD, TICK_NEW, "main.cpp/tick")

    # 6) 网页控件
    w = one(w, HTML_OLD, HTML_NEW, "web/html")
    # 7) JS 回填
    w = one(w, JS_OLD, JS_NEW, "web/js")
    # 8) 状态字段
    w = one(w, STATUS_OLD, STATUS_NEW, "web/status")
    # 9) 命令
    w = one(w, CMD_OLD, CMD_NEW, "web/cmd")

    write(main_cpp, m)
    write(web_cpp, w)
    print("v13.6 patch OK: main.cpp + web_dashboard.cpp")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
