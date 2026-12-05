#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.28 腰托：扫位按住时间拉长到 10 秒 + 单组长按

v13.27 十二组全扫，实车第一次有物理响应：扫到第 2、3 组附近听见「滴答」一声。
但 1.2 秒太短，气泵刚吸合就松开了，还没建压把气囊顶起来。

所以这一版只改时间，不改位置、不改接线：

1. 全扫每组按住 1200ms -> 10000ms（12 组一轮约 2 分 10 秒）。
   按住期间每 200ms 补发一次「按下」帧，等于一直按着实体键不松手；
   200ms 刻意大于 mm_capture 的 150ms 保护窗，保证底片还能跟着车真帧刷新。
2. 新增「单组长按」：锁定某一组，只按它，时长 5/10/15/20 秒可选（默认 10 秒）。
   听声分辨更快——不对就换下一组，不用等整整一轮。
3. 网页进度显示当前组 + 剩余秒数。

现场怎么读：
   坐下，点「按住这一组」，听泵有没有持续嗡嗡/嗒嗒，气囊有没有顶起来。
   哪一组按住时气囊动，那一组就是腰托；记下组名，下一版做成一点即按摩。
"""

import os
import sys


def N(s):
    """统一换行，避免 .py 被存成 CRLF 导致锚点匹配不上。"""
    return s.replace("\r\n", "\n")


def read(path):
    with open(path, "r", encoding="utf-8", newline="") as f:
        return f.read()


def write(path, text):
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def one(text, old, new, path):
    old = N(old)
    new = N(new)
    n = text.count(old)
    if n != 1:
        raise SystemExit("anchor hit %d times (expect 1): %r @ %s" % (n, old[:70], path))
    return text.replace(old, new, 1)


# ── main.cpp ────────────────────────────────────────────────────────────────

OLD_SW = '''// ── [v13.27] 0x3C2 全字段自动扫位 ───────────────────────────────────────────
// 抓包实证（press7，12,652 帧）：实体按键时 byte1/byte2/byte3 各是一组四向开关，
// 编码 01 = 松、10 = 按；一次按键只有「一帧按下 + 一帧松开」，中间不发。
// 这里把这三字节里的 12 组四向依次模拟按一遍，谁动了一眼就能看出来。
#define SW_PRESS_MS   1200u
#define SW_GAP_MS      500u
#define SW_DENSE_MS    250u
#define SW_GROUPS       12u
static bool     g_sw_on    = false;
static uint8_t  g_sw_idx   = 0u;      // 当前第几组 0..11
static uint8_t  g_sw_stage = 0u;      // 0=起手 1=按住 2=松开间隔
static uint32_t g_sw_end   = 0u;
static uint32_t g_sw_next  = 0u;
static uint32_t g_sw_seq   = 0u;
static uint32_t g_sw_cnt   = 0u;      // 已经按过几组
static const uint8_t SW_BYTE[SW_GROUPS]  = {1,1,1,1, 2,2,2,2, 3,3,3,3};
static const uint8_t SW_SHIFT[SW_GROUPS] = {0,2,4,6, 0,2,4,6, 0,2,4,6};

void sw_start(void) {
    if (!g_mm_m0_ok) return;          // 还没收到车的真帧，先别动
    g_sw_on    = true;
    g_sw_idx   = 0u;
    g_sw_stage = 0u;
    g_sw_cnt   = 0u;
    g_sw_end   = millis();
}

void sw_stop(void) {
    if (g_sw_on && g_sw_stage == 1u)
        mm_send_at(SW_BYTE[g_sw_idx], SW_SHIFT[g_sw_idx], 1u);   // 手抬起来
    g_sw_on    = false;
    g_sw_stage = 0u;
}

uint8_t  sw_on_get(void)  { return g_sw_on ? 1u : 0u; }
uint8_t  sw_idx_get(void) { return g_sw_idx; }
uint32_t sw_cnt_get(void) { return g_sw_cnt; }

void sw_tick(uint32_t now) {
    if (!g_sw_on) return;
    if (mm_tx_gate_block() != 0u) { g_sw_on = false; g_sw_stage = 0u; return; }  // 只读/OTA 时不发

    if (g_sw_stage == 1u) {                                  // 按住阶段：贴车真帧补发
        if (g_mm_m0_seq != g_sw_seq) {
            g_sw_seq = g_mm_m0_seq;
            mm_send_at(SW_BYTE[g_sw_idx], SW_SHIFT[g_sw_idx], 2u);
            g_sw_next = now + SW_DENSE_MS;
        } else if ((int32_t)(now - g_sw_next) >= 0) {
            mm_send_at(SW_BYTE[g_sw_idx], SW_SHIFT[g_sw_idx], 2u);
            g_sw_next = now + SW_DENSE_MS;
        }
        if ((int32_t)(now - g_sw_end) < 0) return;
        mm_send_at(SW_BYTE[g_sw_idx], SW_SHIFT[g_sw_idx], 1u);   // 松开一帧
        g_sw_stage = 2u;
        g_sw_end   = now + SW_GAP_MS;
        return;
    }

    if (g_sw_stage == 2u) {                                   // 组间间隔
        if ((int32_t)(now - g_sw_end) < 0) return;
        g_sw_idx++;
        if (g_sw_idx >= SW_GROUPS) { g_sw_on = false; g_sw_stage = 0u; return; }
        g_sw_stage = 0u;
    }

    mm_send_at(SW_BYTE[g_sw_idx], SW_SHIFT[g_sw_idx], 2u);     // 起手第一帧
    g_sw_seq   = g_mm_m0_seq;
    g_sw_next  = now + SW_DENSE_MS;
    g_sw_stage = 1u;
    g_sw_end   = now + SW_PRESS_MS;
    g_sw_cnt++;
}
'''

NEW_SW = '''// ── [v13.28] 0x3C2 全字段自动扫位 + 单组长按 ─────────────────────────────────
// v13.27 实车第一次有物理响应：第 2、3 组附近「滴答」一声，但 1.2 秒太短，
// 泵刚吸合就被松开，没等建压。这一版只把时间拉长，位置和接线一个字都不动。
//
// 按住阶段每 SW_DENSE_MS 补发一帧「按下」，等于一直按着实体键不松手。
// SW_DENSE_MS 必须大于 mm_capture 的 150ms 保护窗，否则底片就刷不进来了。
#define SW_PRESS_MS  10000u     // 全扫：每组按住 10 秒
#define SW_GAP_MS      800u     // 组与组之间松开 0.8 秒
#define SW_DENSE_MS    200u     // 按住期间 5Hz 补发
#define SW_GROUPS       12u
#define SW_HOLD_DEF  10000u     // 单组长按默认 10 秒
static bool     g_sw_on     = false;
static uint8_t  g_sw_idx    = 0u;      // 当前第几组 0..11
static uint8_t  g_sw_stage  = 0u;      // 0=起手 1=按住 2=松开间隔
static uint8_t  g_sw_single = 0u;      // 1 = 单组模式，按完就停
static uint32_t g_sw_end    = 0u;
static uint32_t g_sw_next   = 0u;
static uint32_t g_sw_cnt    = 0u;      // 已经按过几组
static uint32_t g_sw_cur    = SW_PRESS_MS;   // 这一组要按住多久
static uint32_t g_sw_hold   = SW_HOLD_DEF;   // 单组模式的时长
static const uint8_t SW_BYTE[SW_GROUPS]  = {1,1,1,1, 2,2,2,2, 3,3,3,3};
static const uint8_t SW_SHIFT[SW_GROUPS] = {0,2,4,6, 0,2,4,6, 0,2,4,6};

void sw_start(void) {
    if (!g_mm_m0_ok) return;          // 还没收到车的真帧，先别动
    g_sw_on     = true;
    g_sw_single = 0u;
    g_sw_cur    = SW_PRESS_MS;
    g_sw_idx    = 0u;
    g_sw_stage  = 0u;
    g_sw_cnt    = 0u;
    g_sw_end    = millis();
}

// [v13.28] 只按住某一组，按住 ms 毫秒后自己松开
void sw_hold_start(uint8_t idx, uint32_t ms) {
    if (!g_mm_m0_ok) return;
    if (idx >= SW_GROUPS) idx = 0u;
    if (ms < 1000u)  ms = 1000u;
    if (ms > 30000u) ms = 30000u;
    g_sw_on     = true;
    g_sw_single = 1u;
    g_sw_cur    = ms;
    g_sw_idx    = idx;
    g_sw_stage  = 0u;
    g_sw_cnt    = 0u;
    g_sw_end    = millis();
}

void sw_set_hold_ms(uint32_t ms) {
    if (ms < 1000u)  ms = 1000u;
    if (ms > 30000u) ms = 30000u;
    g_sw_hold = ms;
}

void sw_stop(void) {
    if (g_sw_on && g_sw_stage == 1u)
        mm_send_at(SW_BYTE[g_sw_idx], SW_SHIFT[g_sw_idx], 1u);   // 手抬起来
    g_sw_on    = false;
    g_sw_stage = 0u;
}

uint8_t  sw_on_get(void)     { return g_sw_on ? 1u : 0u; }
uint8_t  sw_idx_get(void)    { return g_sw_idx; }
uint8_t  sw_single_get(void) { return g_sw_single; }
uint32_t sw_cnt_get(void)    { return g_sw_cnt; }
uint32_t sw_hold_get(void)   { return g_sw_hold; }

uint32_t sw_left_get(void) {          // 这一组还剩几秒
    if (!g_sw_on || g_sw_stage != 1u) return 0u;
    int32_t d = (int32_t)(g_sw_end - millis());
    if (d <= 0) return 0u;
    return (uint32_t)((d + 999) / 1000);
}

void sw_tick(uint32_t now) {
    if (!g_sw_on) return;
    if (mm_tx_gate_block() != 0u) { g_sw_on = false; g_sw_stage = 0u; return; }  // 只读/OTA 时不发

    if (g_sw_stage == 1u) {                                  // 按住阶段：贴车真帧，5Hz 补发
        if ((int32_t)(now - g_sw_next) >= 0) {
            mm_send_at(SW_BYTE[g_sw_idx], SW_SHIFT[g_sw_idx], 2u);
            g_sw_next = now + SW_DENSE_MS;
        }
        if ((int32_t)(now - g_sw_end) < 0) return;
        mm_send_at(SW_BYTE[g_sw_idx], SW_SHIFT[g_sw_idx], 1u);   // 松开一帧
        if (g_sw_single) { g_sw_on = false; g_sw_stage = 0u; return; }  // 单组模式到此为止
        g_sw_stage = 2u;
        g_sw_end   = now + SW_GAP_MS;
        return;
    }

    if (g_sw_stage == 2u) {                                   // 组间间隔
        if ((int32_t)(now - g_sw_end) < 0) return;
        g_sw_idx++;
        if (g_sw_idx >= SW_GROUPS) { g_sw_on = false; g_sw_stage = 0u; return; }
        g_sw_stage = 0u;
    }

    mm_send_at(SW_BYTE[g_sw_idx], SW_SHIFT[g_sw_idx], 2u);     // 起手第一帧
    g_sw_next  = now + SW_DENSE_MS;
    g_sw_stage = 1u;
    g_sw_end   = now + g_sw_cur;
    g_sw_cnt++;
}
'''


def patch_main(root):
    path = os.path.join(root, "esp32", ".firmware", "main.cpp")
    t = read(path)
    t = one(t, OLD_SW, NEW_SW, path)
    write(path, t)
    print("main.cpp OK")


def patch_web(root):
    path = os.path.join(root, "esp32", ".firmware", "web_dashboard.cpp")
    t = read(path)

    # 1) 状态 JSON：补 sw_single / sw_left
    t = one(t,
        '''                j += "\\"sw_on\\":";  j += (int)sw_on_get();  j += ',';
                j += "\\"sw_idx\\":"; j += (int)sw_idx_get(); j += ',';
                j += "\\"sw_cnt\\":"; j += (int)sw_cnt_get(); j += ',';''',
        '''                j += "\\"sw_on\\":";  j += (int)sw_on_get();  j += ',';
                j += "\\"sw_idx\\":"; j += (int)sw_idx_get(); j += ',';
                j += "\\"sw_cnt\\":"; j += (int)sw_cnt_get(); j += ',';
                extern uint8_t  sw_single_get(void);
                extern uint32_t sw_left_get(void);
                j += "\\"sw_single\\":"; j += (int)sw_single_get(); j += ',';
                j += "\\"sw_left\\":";   j += (int)sw_left_get();   j += ',';''',
        path)

    # 2) 命令：单组长按 + 时长设置
    t = one(t,
        '''    } else if (cmd.is("sweep")) {''',
        '''    } else if (cmd.is("hold")) {
        // [v13.28] 单组长按：value = 组号 1..12，按住时长用上次 hold_sec 设的（默认 10 秒）
        int g = 0;
        if (cmd.integer(&g) && g >= 1 && g <= 12) {
            extern void sw_hold_start(uint8_t idx, uint32_t ms);
            extern uint32_t sw_hold_get(void);
            sw_hold_start((uint8_t)(g - 1), sw_hold_get());
            Serial.printf("[Web] single hold group %d\\n", g);
        }
    } else if (cmd.is("hold_sec")) {
        int sec = 0;
        if (cmd.integer(&sec) && sec >= 1 && sec <= 30) {
            extern void sw_set_hold_ms(uint32_t ms);
            sw_set_hold_ms((uint32_t)sec * 1000u);
            Serial.printf("[Web] hold sec %d\\n", sec);
        }
    } else if (cmd.is("sweep")) {''',
        path)

    # 3) 页面：改说明 + 加单组行
    t = one(t,
        '''<div class="lbl">自动扫位（12 组，约 20 秒扫完）</div>
<div class="row"><button onclick="sweep()" style="background:#24406e">开始扫位</button><button onclick="sweepStop()" style="background:#4a2430">停</button></div>
<div id="sw" style="font-size:13px;color:#ffd479;margin:0 0 14px;line-height:1.6">未开始</div>''',
        '''<div class="lbl">单组长按（一次只按一组，10 秒建压）</div>
<div class="row">
<select id="hs" style="flex:1;background:#1b2330;color:#dfe7f3;border:1px solid #2c3a52;border-radius:9px;padding:9px;font-size:14px">
<option value="1">1 byte1 组0</option><option value="2">2 byte1 组1</option>
<option value="3">3 byte1 组2</option><option value="4">4 byte1 组3</option>
<option value="5">5 byte2 组0</option><option value="6">6 byte2 组1</option>
<option value="7">7 byte2 组2</option><option value="8">8 byte2 组3</option>
<option value="9">9 byte3 下</option><option value="10">10 byte3 上</option>
<option value="11">11 byte3 内</option><option value="12">12 byte3 外</option>
</select>
<select id="hd" style="width:96px;background:#1b2330;color:#dfe7f3;border:1px solid #2c3a52;border-radius:9px;padding:9px;font-size:14px">
<option value="5">5 秒</option><option value="10" selected>10 秒</option>
<option value="15">15 秒</option><option value="20">20 秒</option>
</select>
</div>
<div class="row"><button onclick="holdGo()" style="background:#2e5a33">按住这一组</button><button onclick="sweepStop()" style="background:#4a2430">停</button></div>
<div class="lbl">自动扫位（12 组 × 10 秒，约 2 分 10 秒）</div>
<div class="row"><button onclick="sweep()" style="background:#24406e">开始扫位</button><button onclick="sweepStop()" style="background:#4a2430">停</button></div>
<div id="sw" style="font-size:13px;color:#ffd479;margin:0 0 14px;line-height:1.6">未开始</div>''',
        path)

    # 4) 页面脚本：holdGo
    t = one(t,
        '''function sweepStop(){var L=document.getElementById('sw');''',
        '''function holdGo(){
 var g=parseInt(document.getElementById('hs').value,10)||1;
 var s=parseInt(document.getElementById('hd').value,10)||10;
 var L=document.getElementById('sw');L.textContent='发送…';
 fetch('/api/cmd',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({cmd:'hold_sec',value:s})})
 .then(function(){return fetch('/api/cmd',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({cmd:'hold',value:g})})})
 .then(function(r){return r.text()}).then(function(){L.textContent='第 '+g+' 组，按住 '+s+' 秒';})
 .catch(function(){L.textContent='发送失败';});
}
function sweepStop(){var L=document.getElementById('sw');''',
        path)

    # 5) 进度显示：单组/全扫 + 剩余秒
    t = one(t,
        '''   sw.textContent = s.sw_on ? ('扫位进行中：'+(NM[s.sw_idx]||'?')+'（第 '+((s.sw_idx|0)+1)+'/12 组）')
                            : (s.sw_cnt ? ('扫位结束，共按 '+(s.sw_cnt|0)+' 组') : '未开始');''',
        '''   var lb = (NM[s.sw_idx]||'?');
   sw.textContent = s.sw_on ? ((s.sw_single?'单组长按中：':'扫位进行中：')+lb
                              +(s.sw_single?'':'（第 '+((s.sw_idx|0)+1)+'/12 组）')
                              +'　剩 '+(s.sw_left!==undefined?s.sw_left:0)+' 秒')
                            : (s.sw_cnt ? ('已按完 '+(s.sw_cnt|0)+' 组（听到响声就记下是哪一组）') : '未开始');''',
        path)

    write(path, t)
    print("web_dashboard.cpp OK")


def main(root):
    if not os.path.isdir(os.path.join(root, "esp32", ".firmware")):
        raise SystemExit("no %s/esp32/.firmware" % root)
    patch_main(root)
    patch_web(root)
    print("v13.28 patch applied")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
