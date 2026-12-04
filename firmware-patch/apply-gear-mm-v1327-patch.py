#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.27 腰托：0x3C2 全字段「自动扫位」

v13.26 修掉了误报安全带，但气囊还是不动。用户反复强调「位置发错了，就在 9/10 上」。
于是把用户手里那份「人手按腰托 7 次」的抓包（12,652 帧 / 33.4 秒）重新拆了一遍，
这次不猜，直接看实体按键时 0x3C2 怎么变：

  按「外」  0055559500005945   byte3 55 -> 95
  按「内」  0055556500005945   byte3 55 -> 65
  按「上」  0055555900005945   byte3 55 -> 59
  按「下」  0055555600005945   byte3 55 -> 56

三个结论，全部有数据支撑：

1. byte3 就是腰托四向，DBC 起位 24/26/28/30 完全对，编码 01=松、10=按。
   （所以「位置」没错到安全带上去，位置对）
2. 一次按键 = 一帧「按下」+ 一帧「松开」，间隔约 800ms，中间一帧都不发。
   不是按住一直灌。
3. byte1 也在变（55->56、55->59），byte2 也变过一次（55->65）。
   也就是说 0x3C2 里不止一组四向，byte1/byte2 各有自己的四向（座椅前后/靠背/倾角）。

既然一帧里同时装着好几组开关，而腰托不动，那就别再猜是哪一组：
把 byte1/byte2/byte3 里的 12 组四向依次模拟按一遍，谁动了一眼就看出来。

实现：
- 新增 mm_send_at(byteIdx, shift, val)：通用版发送，底片全抄车当下的真帧
  （v13.26 的实时底片化保持不变），只改指定字节的指定两位。
  mm_send_3c2 退化成 mm_send_at(3, dir*2, val)，行为完全不变。
- 新增扫位状态机 sw_start / sw_stop / sw_tick：
  每组按住 1200ms（期间跟着车真帧插帧，250ms 兜底），松开一帧，间隔 500ms。
  12 组 x 1.7s ≈ 20 秒扫完。
- gear_mm_active() 把扫位也算作活动，否则 0x3C2 会被发送门闸挡掉。
- 网页 /massage 顶部加「开始扫位 / 停」两个按钮和一行进度，显示当前扫到哪一组。

现场怎么读结果：
  扫位跑一遍，人坐在座椅上看。哪一组按下时座椅/靠背/腰托动了，网页上那一组名字就是答案。
  一组都不动 -> 这条帧是只读回显，写不进去，那就不是「位置」的问题，是通道的问题。
"""

import os
import sys


def read(path):
    with open(path, "r", encoding="utf-8", newline="") as f:
        return f.read()


def write(path, text):
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def one(text, old, new, path):
    n = text.count(old)
    if n != 1:
        raise SystemExit("锚点命中 %d 次（应为 1）：%r  @ %s" % (n, old[:60], path))
    return text.replace(old, new, 1)


# ── main.cpp ────────────────────────────────────────────────────────────────

OLD_SEND = '''static bool mm_send_3c2(uint8_t dir, uint8_t val) {
    if (!g_mm_m0_ok) { g_mm_block = 1u; return false; }
    if ((uint32_t)(millis() - g_mm_m0_ms) > 3000u) { g_mm_block = 1u; return false; }
    CanFrame f = {};
    f.id  = CAN_ID_VCLEFT_SWITCH;
    f.ext = 0; f.req = 0;
    f.dlc = CAN_FRAME_MAX_DATA_LEN;
    memcpy(f.data, g_mm_3c2_m0, CAN_FRAME_MAX_DATA_LEN);   // 底片 = 车当下的真帧，8 字节全抄
    f.data[0] = (uint8_t)(f.data[0] & 0xFCu);              // mux 固定 0
    uint8_t sh = (uint8_t)((dir & 0x03u) * 2u);
    f.data[3] = (uint8_t)((g_mm_3c2_m0[3] & (uint8_t)~(3u << sh)) |
                          (uint8_t)((val & 0x03u) << sh));
    if (!send_on_bus(g_mm_m0_bus, f)) { g_mm_block = 3u; return false; }
    g_mm_frames++;
    g_mm_block = 0u;
    g_mm_tx_guard_ms = millis();
    g_mm_live_ms     = g_mm_m0_ms;
    return true;
}'''

NEW_SEND = '''// [v13.27] 通用版：底片全抄车当下的真帧，只改 byteIdx 的 shift 那两位。
// val: 2 = SWITCH_ON（按住），1 = SWITCH_OFF（松开）
static bool mm_send_at(uint8_t byteIdx, uint8_t shift, uint8_t val) {
    if (!g_mm_m0_ok) { g_mm_block = 1u; return false; }
    if ((uint32_t)(millis() - g_mm_m0_ms) > 3000u) { g_mm_block = 1u; return false; }
    CanFrame f = {};
    f.id  = CAN_ID_VCLEFT_SWITCH;
    f.ext = 0; f.req = 0;
    f.dlc = CAN_FRAME_MAX_DATA_LEN;
    memcpy(f.data, g_mm_3c2_m0, CAN_FRAME_MAX_DATA_LEN);   // 底片 = 车当下的真帧，8 字节全抄
    f.data[0] = (uint8_t)(f.data[0] & 0xFCu);              // mux 固定 0
    uint8_t b  = (uint8_t)(byteIdx & 0x07u);
    uint8_t sh = (uint8_t)(shift & 0x06u);
    f.data[b] = (uint8_t)((g_mm_3c2_m0[b] & (uint8_t)~(3u << sh)) |
                          (uint8_t)((val & 0x03u) << sh));
    if (!send_on_bus(g_mm_m0_bus, f)) { g_mm_block = 3u; return false; }
    g_mm_frames++;
    g_mm_block = 0u;
    g_mm_tx_guard_ms = millis();
    g_mm_live_ms     = g_mm_m0_ms;
    return true;
}

// 腰托版：固定 byte3（DBC 下 24|2 / 上 26|2 / 内 28|2 / 外 30|2）
static bool mm_send_3c2(uint8_t dir, uint8_t val) {
    return mm_send_at(3u, (uint8_t)((dir & 0x03u) * 2u), val);
}'''

SWEEPER = '''// ── [v13.27] 0x3C2 全字段自动扫位 ───────────────────────────────────────────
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


def patch_main(root):
    path = os.path.join(root, "esp32", ".firmware", "main.cpp")
    t = read(path)

    t = one(t, OLD_SEND, NEW_SEND, path)

    t = one(t, "void mm_dtap_tick(uint32_t now) {", SWEEPER + "void mm_dtap_tick(uint32_t now) {", path)

    t = one(t,
        "bool gear_mm_active(void) { return g_mm_on || g_mt_on; }",
        "bool gear_mm_active(void) { return g_mm_on || g_mt_on || g_sw_on; }",
        path)

    t = one(t,
        "    { extern void mm_dtap_tick(uint32_t now); mm_dtap_tick(now); }  // [v13.22] 双击触发",
        "    { extern void mm_dtap_tick(uint32_t now); mm_dtap_tick(now); }  // [v13.22] 双击触发\n"
        "    { extern void sw_tick(uint32_t now); sw_tick(now); }            // [v13.27] 自动扫位",
        path)

    write(path, t)
    print("main.cpp OK")


def patch_web(root):
    path = os.path.join(root, "esp32", ".firmware", "web_dashboard.cpp")
    t = read(path)

    # 1) 状态 JSON 加扫位字段
    t = one(t,
        '''                j += "\\"mm_learn_hex\\":\\""; j += mm_learn_hex(); j += "\\",";''',
        '''                j += "\\"mm_learn_hex\\":\\""; j += mm_learn_hex(); j += "\\",";
                extern uint8_t  sw_on_get(void);
                extern uint8_t  sw_idx_get(void);
                extern uint32_t sw_cnt_get(void);
                j += "\\"sw_on\\":";  j += (int)sw_on_get();  j += ',';
                j += "\\"sw_idx\\":"; j += (int)sw_idx_get(); j += ',';
                j += "\\"sw_cnt\\":"; j += (int)sw_cnt_get(); j += ',';''',
        path)

    # 2) 命令分发
    t = one(t,
        '''    } else if (cmd.is("massage")) {''',
        '''    } else if (cmd.is("sweep")) {
        // [v13.27] 自动扫位：把 0x3C2 的 12 组四向依次模拟按一遍
        extern void sw_start(void);
        sw_start();
    } else if (cmd.is("sweep_stop")) {
        extern void sw_stop(void);
        sw_stop();
    } else if (cmd.is("massage")) {''',
        path)

    # 3) 页面按钮
    t = one(t,
        '''<div class="lbl">节奏</div>''',
        '''<div class="lbl">自动扫位（12 组，约 20 秒扫完）</div>
<div class="row"><button onclick="sweep()" style="background:#24406e">开始扫位</button><button onclick="sweepStop()" style="background:#4a2430">停</button></div>
<div id="sw" style="font-size:13px;color:#ffd479;margin:0 0 14px;line-height:1.6">未开始</div>
<div class="lbl">节奏</div>''',
        path)

    # 4) 页面脚本
    t = one(t,
        '''tick(); setInterval(tick, 1000);
function go(d){''',
        '''tick(); setInterval(tick, 1000);
function sweep(){var L=document.getElementById('sw');L.textContent='开始…';
 fetch('/api/cmd',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({cmd:'sweep',value:1})})
 .then(function(r){return r.text()}).then(function(t){L.textContent=t;}).catch(function(){L.textContent='发送失败';});}
function sweepStop(){var L=document.getElementById('sw');
 fetch('/api/cmd',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({cmd:'sweep_stop',value:1})})
 .then(function(r){return r.text()}).then(function(t){L.textContent='已停';}).catch(function(){});}
function go(d){''',
        path)

    # 5) 进度显示
    t = one(t,
        """   '　已发 '+(s.mt_frames!==undefined?s.mt_frames:0)+' 帧　触发 '+(s.mt_cnt!==undefined?s.mt_cnt:0)+' 次';""",
        """   '　已发 '+(s.mt_frames!==undefined?s.mt_frames:0)+' 帧　触发 '+(s.mt_cnt!==undefined?s.mt_cnt:0)+' 次';
  var sw=document.getElementById('sw');
  if(sw && s.sw_on!==undefined){
   var NM=['byte1 组0','byte1 组1','byte1 组2','byte1 组3','byte2 组0','byte2 组1','byte2 组2','byte2 组3','byte3 下','byte3 上','byte3 内','byte3 外'];
   sw.textContent = s.sw_on ? ('扫位进行中：'+(NM[s.sw_idx]||'?')+'（第 '+((s.sw_idx|0)+1)+'/12 组）')
                            : (s.sw_cnt ? ('扫位结束，共按 '+(s.sw_cnt|0)+' 组') : '未开始');
  }""",
        path)

    write(path, t)
    print("web_dashboard.cpp OK")


def main(root):
    if not os.path.isdir(os.path.join(root, "esp32", ".firmware")):
        raise SystemExit("找不到 %s/esp32/.firmware" % root)
    patch_main(root)
    patch_web(root)
    print("v13.27 patch applied")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
