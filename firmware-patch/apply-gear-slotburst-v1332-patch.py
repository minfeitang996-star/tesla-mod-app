#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.32 抢空档：不跟车抢，只用车留出来的那 48ms

v13.31 的双枪把根因测出来了：
  - v13.30 测撞号，发 50 帧、值原封不动抄车（00555555...）-> TEC 0->0，50 帧全成
  - v13.31 双枪，才发 3 帧、只把 byte3 改成 0x95          -> TEC 直接涨到头，3 帧就自己停
同一个号，只改一个字节，从「50 帧没事」变成「3 帧就废」。

这就是 CAN 的规矩：同 ID 的两个节点同时发，仲裁段只看 ID，ID 一样分不出胜负；
进到数据段只要有一位不一样，双方都判位错误、各自发错误帧 —— 谁的帧都进不去。
v13.30 值抄得一模一样，所以看不出撞；值一变，立刻暴露。

所以前面十一版失败跟按得快不快、像不像人没有关系：帧根本没进车。

换思路：不撞门，等人开门。
车每 50ms 发一帧 0x3C2（mux0/mux1 交替），发完之后总线空着将近 50ms。
我们在它刚发完 2ms 时插一帧 0x95（一帧只占 130 微秒），插完立刻闭嘴等下一帧。
每 100ms（mux0 的周期）一个「按下」，车在总线上一来一回看到 55/95 交替 —— 这就是连按。

判据（页面直接给结论）：
  TEC 不涨 + 回显出现 95   -> 帧真进车了（第一次做到）
  TEC 不涨 + 回显还是 55   -> 帧上了总线，车收下了但不采纳
  TEC 涨                  -> 连空档都抢不到，9/10 这条到此为止

安全：TEC 涨到 96 立刻停；3 秒自动结束（约 30 个空档）；没有车的底片不发；
只改 byte3 的方向位，其余 7 字节全抄车当下那一帧真帧。
"""

import os
import sys


def N(s):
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


def locate(base):
    for c in (base, os.path.join(base, "esp32", ".firmware")):
        m = os.path.join(c, "main.cpp")
        w = os.path.join(c, "web_dashboard.cpp")
        if os.path.isfile(m) and os.path.isfile(w):
            return m, w
    return None, None


MAIN, WEB = locate(sys.argv[1] if len(sys.argv) > 1 else ".")


# ── main.cpp ────────────────────────────────────────────────────────────────

OLD_DECL = '''void sg_echo_push(uint8_t b3);                                // [v13.31] 车上回显'''

NEW_DECL = '''void sg_echo_push(uint8_t b3);                                // [v13.31] 车上回显
void sb_on_echo(void);                                        // [v13.32] 抢空档'''

OLD_VARS = '''static bool     g_sg_run    = false;'''

NEW_VARS = '''static bool     g_sg_run    = false;

// [v13.32] 抢空档：不跟车抢，等它发完再插（和双枪共用同一套回显缓冲）
static bool     g_sb_run    = false;
static bool     g_sb_pend   = false;
static uint8_t  g_sb_phase  = 0u;
static uint8_t  g_sb_abort  = 0u;
static uint32_t g_sb_round  = 0u;
static uint32_t g_sb_ok     = 0u;
static uint32_t g_sb_fail   = 0u;
static uint32_t g_sb_t0     = 0u;
static uint32_t g_sb_end    = 0u;
static uint32_t g_sb_due    = 0u;
static uint32_t g_sb_tec0   = 0u, g_sb_tec1 = 0u;'''

OLD_PUSH = '''void sg_echo_push(uint8_t b3) {
    if (!g_sg_run) return;
    uint32_t dt = millis() - g_sg_t0;'''

NEW_PUSH = '''void sg_echo_push(uint8_t b3) {
    if (!g_sg_run && !g_sb_run) return;                 // [v13.32] 抢空档也记回显
    uint32_t dt = millis() - (g_sg_run ? g_sg_t0 : g_sb_t0);'''

OLD_ALLOW = '''bool gear_sg_allow(uint32_t id) {
    return g_sg_run && id == CAN_ID_VCLEFT_SWITCH;
}'''

NEW_ALLOW = '''bool gear_sg_allow(uint32_t id) {
    return (g_sg_run || g_sb_run) && id == CAN_ID_VCLEFT_SWITCH;   // [v13.32] 两个都放行
}'''

OLD_CAP = '''        sg_echo_push((uint8_t)frame->data[3]);      // [v13.31] 先把车这一帧记进回显'''

NEW_CAP = '''        sg_echo_push((uint8_t)frame->data[3]);      // [v13.31] 先把车这一帧记进回显
        sb_on_echo();                               // [v13.32] 车刚发完，该抢空档了'''

SB_BLOCK = '''// 第 i 条回显（按时间顺序）：返回 (dt << 8) | byte3，越界返回 0xFFFFFFFF
uint32_t sg_echo_pack(uint32_t i) {
    if (i >= (uint32_t)g_sg_e_n) return 0xFFFFFFFFu;
    uint8_t start = (uint8_t)((g_sg_e_w + SG_ECHO_MAX - g_sg_e_n) % SG_ECHO_MAX);
    uint8_t k = (uint8_t)((start + (uint8_t)i) % SG_ECHO_MAX);
    return ((uint32_t)g_sg_e_dt[k] << 8) | (uint32_t)g_sg_e_b3[k];
}

// ── [v13.32] 抢空档：不跟车抢，只用车留出来的那 48ms ───────────────────────
// v13.31 把根因测出来了：才发 3 帧、只把 byte3 改成 0x95，TEC 就涨到头；
// 而 v13.30 发同样 50 帧、值原封不动抄车，TEC 一点不涨。同一个号、只改一个
// 字节，就从「50 帧没事」变成「3 帧就废」—— 这就是 CAN 的规矩：同 ID 的两个
// 节点同时发，仲裁段只看 ID，分不出胜负；数据段一位不同，双方都判位错误，
// 各自的帧谁也进不去。前面十一版不是节奏不对，是帧根本没进车。
//
// 所以不撞门，等人开门：车每 50ms 发一帧 0x3C2（mux0/mux1 交替），发完之后
// 总线空着将近 50ms。在它刚发完 2ms 时插一帧 0x95（一帧只占 130 微秒），
// 插完立刻闭嘴等下一帧。每 100ms 一个「按下」，车看到的就是 55/95 交替 ——
// 这就是连按。
//
//   TEC 不涨 + 回显出现 95  -> 帧真进车了
//   TEC 不涨 + 回显还是 55  -> 帧上了总线，车收下但不采纳
//   TEC 涨                 -> 连空档都抢不到，9/10 这条到此为止
#define SB_RUN_MS     3000u     // 跑 3 秒（约 30 个空档）
#define SB_DELAY_MS      2u     // 车发完多久插进去
#define SB_TEC_ABORT    96u

static void sb_finish(void) {
    uint32_t r = 0u;
    st_tec_rec(&g_sb_tec1, &r);
    g_sb_run   = false;
    g_sb_pend  = false;
    g_sb_phase = g_sb_abort ? 3u : 2u;
    Serial.printf("[SB] done rounds=%lu ok=%lu fail=%lu abort=%u echo=%u hi=%u stay=%u TEC %lu->%lu\\n",
                  (unsigned long)g_sb_round, (unsigned long)g_sb_ok,
                  (unsigned long)g_sb_fail, (unsigned)g_sb_abort,
                  (unsigned)g_sg_e_n, (unsigned)g_sg_e_hi, (unsigned)g_sg_e_stay,
                  (unsigned long)g_sb_tec0, (unsigned long)g_sb_tec1);
}

// 车刚发完一帧 mux0：只在 RX 路径里落个标记，不发帧（RX 里不能阻塞）
void sb_on_echo(void) {
    if (!g_sb_run) return;
    if (g_sb_pend) return;                  // 上一帧还没插，别叠
    g_sb_pend = true;
    g_sb_due  = millis() + SB_DELAY_MS;
}

void sb_start(void) {
    if (g_sb_run) return;
    if (!g_mm_m0_ok) return;                // 没有车的底片不发
    sg_echo_clear();
    g_sb_round = g_sb_ok = g_sb_fail = 0u;
    g_sb_abort = 0u;
    g_sb_pend  = false;
    g_sb_phase = 1u;
    g_sb_t0    = millis();
    g_sb_end   = g_sb_t0 + SB_RUN_MS;
    { uint32_t r = 0u; st_tec_rec(&g_sb_tec0, &r); }
    g_sb_run   = true;
    Serial.printf("[SB] start\\n");
}

void sb_tick(uint32_t now) {
    if (!g_sb_run) return;
    if ((int32_t)(now - g_sb_end) >= 0) { sb_finish(); return; }
    if (!g_sb_pend) return;
    if ((int32_t)(now - g_sb_due) < 0) return;
    g_sb_pend = false;

    CanFrame f = {};
    f.ext = 0u; f.req = 0u; f.dlc = CAN_FRAME_MAX_DATA_LEN;
    f.id  = CAN_ID_VCLEFT_SWITCH;
    memcpy(f.data, g_mm_3c2_m0, CAN_FRAME_MAX_DATA_LEN);
    f.data[3] = 0x95u;                      // 只发按下这一帧，其余字节全抄车
    if (send_on_bus(CAN_BUS_PRIMARY, f)) g_sb_ok++;
    else                                 g_sb_fail++;
    g_sb_round++;

    {   // 每个空档看一眼 TEC，涨了就立刻收手
        uint32_t t = 0u, r = 0u;
        st_tec_rec(&t, &r);
        if (t >= SB_TEC_ABORT) { g_sb_abort = 1u; sb_finish(); }
    }
}

uint8_t  sb_phase_get(void) { return g_sb_phase; }
uint32_t sb_round_get(void) { return g_sb_round; }
uint32_t sb_ok_get(void)    { return g_sb_ok;    }
uint32_t sb_fail_get(void)  { return g_sb_fail;  }
uint32_t sb_tec0_get(void)  { return g_sb_tec0;  }
uint32_t sb_tec1_get(void)  { return g_sb_tec1;  }'''

OLD_TICK = '''    { extern void sg_tick(uint32_t now); sg_tick(now); }            // [v13.31] 双枪'''

NEW_TICK = '''    { extern void sg_tick(uint32_t now); sg_tick(now); }            // [v13.31] 双枪
    { extern void sb_tick(uint32_t now); sb_tick(now); }            // [v13.32] 抢空档'''


# ── web_dashboard.cpp ───────────────────────────────────────────────────────

OLD_JSON = '''                        j += "\\"sg_echo\\":\\""; j += e; j += "\\",";
                    }
                }'''

NEW_JSON = '''                        j += "\\"sg_echo\\":\\""; j += e; j += "\\",";
                    }
                }
                {
                    extern uint8_t  sb_phase_get(void);
                    extern uint32_t sb_round_get(void);
                    extern uint32_t sb_ok_get(void);
                    extern uint32_t sb_fail_get(void);
                    extern uint32_t sb_tec0_get(void);
                    extern uint32_t sb_tec1_get(void);
                    j += "\\"sb_phase\\":"; j += (int)sb_phase_get(); j += ',';
                    j += "\\"sb_round\\":"; j += (int)sb_round_get(); j += ',';
                    j += "\\"sb_ok\\":";    j += (int)sb_ok_get();    j += ',';
                    j += "\\"sb_fail\\":";  j += (int)sb_fail_get();  j += ',';
                    j += "\\"sb_tec0\\":";  j += (int)sb_tec0_get();  j += ',';
                    j += "\\"sb_tec1\\":";  j += (int)sb_tec1_get();  j += ',';
                }'''

OLD_CMD = '''    } else if (cmd.is("sweep")) {
        // [v13.27] 自动扫位：把 0x3C2 的 12 组四向依次模拟按一遍'''

NEW_CMD = '''    } else if (cmd.is("slotburst")) {
        // [v13.32] 抢空档：等车发完 0x3C2，在它的空档里插一帧 0x95
        extern void sb_start(void);
        sb_start();
        Serial.printf("[Web] slot burst\\n");
    } else if (cmd.is("sweep")) {
        // [v13.27] 自动扫位：把 0x3C2 的 12 组四向依次模拟按一遍'''

OLD_HTML = '''<div id="sge" style="font-size:12px;color:#8fa8c8;margin:0 0 14px;line-height:1.5;word-break:break-all">回显待记录</div>
<div class="lbl">节奏</div>'''

NEW_HTML = '''<div id="sge" style="font-size:12px;color:#8fa8c8;margin:0 0 14px;line-height:1.5;word-break:break-all">回显待记录</div>
<div class="lbl">抢空档（v13.32：不跟车抢，等它发完再插，3 秒）</div>
<div class="row"><button onclick="sbGo()" style="background:#2a4a5a">抢空档 3 秒</button></div>
<div id="sb" style="font-size:13px;color:#9fd0ff;margin:0 0 14px;line-height:1.6">未开始</div>
<div class="lbl">节奏</div>'''

OLD_JS_TICK = '''  var stEl=document.getElementById('st');
  if(stEl && s.st_phase!==undefined){'''

NEW_JS_TICK = '''  var sbEl=document.getElementById('sb');
  if(sbEl && s.sb_phase!==undefined){
   if(s.sb_phase===1){
     sbEl.innerHTML='抢空档中\\u2026 已插 '+(s.sb_round|0)+' 帧（失败 '+(s.sb_fail|0)+'）';
   } else if(s.sb_phase===2||s.sb_phase===3){
     var bh=(s.sg_echo_hi|0), bt=((s.sb_tec1|0)-(s.sb_tec0|0));
     var bconcl;
     if(s.sb_phase===3) bconcl='<b style="color:#ff8f8f">TEC 还是涨 \\u2192 连空档都抢不到，9/10 这条到此为止</b>';
     else if(bh===0)    bconcl='<b style="color:#ffd479">TEC 没涨，车回的还是 55 \\u2192 帧上了总线，车收下但不采纳</b>';
     else               bconcl='<b style="color:#6fe3b0">TEC 没涨，车回了 '+bh+' 帧 95 \\u2192 帧真进车了</b>';
     sbEl.innerHTML='已插 '+(s.sb_round|0)+' 帧（失败 '+(s.sb_fail|0)+'）\\u3000TEC '
       +(s.sb_tec0|0)+'\\u2192'+(s.sb_tec1|0)+(bt>0?('（+'+bt+'）'):'（没涨）')
       +'\\u3000车回 95 共 '+bh+' 帧<br>'+bconcl;
   }
  }
  var stEl=document.getElementById('st');
  if(stEl && s.st_phase!==undefined){'''

OLD_JS_FN = '''function sgGo(){'''

NEW_JS_FN = '''function sbGo(){
 var L=document.getElementById('sb');
 L.textContent='开始\\u2026';
 fetch('/api/cmd',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({cmd:'slotburst',value:1})})
 .then(function(r){return r.text()}).then(function(){L.textContent='抢空档中\\u2026';})
 .catch(function(){L.textContent='发送失败';});
}
function sgGo(){'''


def main():
    if not MAIN or not os.path.isfile(MAIN):
        raise SystemExit("main.cpp not found under %s"
                         % (sys.argv[1] if len(sys.argv) > 1 else "."))
    if not WEB or not os.path.isfile(WEB):
        raise SystemExit("web_dashboard.cpp not found under %s"
                         % (sys.argv[1] if len(sys.argv) > 1 else "."))
    print("target: %s" % os.path.dirname(MAIN))

    t = read(MAIN)
    t = one(t, OLD_DECL, NEW_DECL, MAIN)
    t = one(t, OLD_VARS, NEW_VARS, MAIN)
    t = one(t, OLD_PUSH, NEW_PUSH, MAIN)
    t = one(t, OLD_ALLOW, NEW_ALLOW, MAIN)
    t = one(t, OLD_CAP, NEW_CAP, MAIN)
    t = one(t, '''// 第 i 条回显（按时间顺序）：返回 (dt << 8) | byte3，越界返回 0xFFFFFFFF
uint32_t sg_echo_pack(uint32_t i) {
    if (i >= (uint32_t)g_sg_e_n) return 0xFFFFFFFFu;
    uint8_t start = (uint8_t)((g_sg_e_w + SG_ECHO_MAX - g_sg_e_n) % SG_ECHO_MAX);
    uint8_t k = (uint8_t)((start + (uint8_t)i) % SG_ECHO_MAX);
    return ((uint32_t)g_sg_e_dt[k] << 8) | (uint32_t)g_sg_e_b3[k];
}''', SB_BLOCK, MAIN)
    t = one(t, OLD_TICK, NEW_TICK, MAIN)
    write(MAIN, t)
    print("main.cpp patched  (%d bytes)" % len(t))

    w = read(WEB)
    w = one(w, OLD_JSON, NEW_JSON, WEB)
    w = one(w, OLD_CMD, NEW_CMD, WEB)
    w = one(w, OLD_HTML, NEW_HTML, WEB)
    w = one(w, OLD_JS_TICK, NEW_JS_TICK, WEB)
    w = one(w, OLD_JS_FN, NEW_JS_FN, WEB)
    write(WEB, w)
    print("web_dashboard.cpp patched  (%d bytes)" % len(w))
    print("OK v13.32")


if __name__ == "__main__":
    main()
