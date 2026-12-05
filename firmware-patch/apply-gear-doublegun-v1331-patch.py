#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.31 双枪对照：8ms 打两下，同时把车上的回显抓回来

用户点破的一句是这版的全部依据：「人按的这个两次间隔是快速的，它这个是快速
按两下才能起作用。」

数据也支持他：人手按腰托键，0x3C2 mux0 的 byte3 从 55 跳到 95，保持 1~2 帧
再回 55。同一批「按下」相邻两次的时间差，实测恒定在 97~101ms —— 不是手慢，
是 0x3C2 的 mux0 本身就是车每 100ms 才轮到一次，手再快也被这个节拍卡住。

所以要「快速按两下」，只能比车还快：在车的两个采样点之间把两次按下塞进去。
这版就是 8ms 一帧：95 -> 55 -> 95，16ms 内打完两下，停 200ms 再来一轮，共 15 轮。

但光发不够——十一版都是「发完看车动没动」，动不了就不知道卡在哪。这版同时
把车回的 0x3C2 mux0 byte3 逐帧记下来（时间戳 + 值），和我们发的并排显示，
车到底认不认我们的帧，一眼能判：

  回显一次都没出现 95     -> 车不理外部的 0x3C2，9/10 上没有座椅命令入口
  回显 95 只活 1 帧就回55 -> 车拿物理开关的状态把我们的注入顶掉了
  回显连着几帧保持 95     -> 车收下了，问题在更后面的执行环节

安全：TEC 涨到 96 自己停（不把控制器打进 bus-off）；没有车的底片就不发；
全程 15 轮约 3.4 秒。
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
    """接仓库根（firmware）也行，接 esp32/.firmware 目录也行。"""
    for c in (base, os.path.join(base, "esp32", ".firmware")):
        m = os.path.join(c, "main.cpp")
        w = os.path.join(c, "web_dashboard.cpp")
        if os.path.isfile(m) and os.path.isfile(w):
            return m, w
    return None, None


MAIN, WEB = locate(sys.argv[1] if len(sys.argv) > 1 else ".")


# ── main.cpp ────────────────────────────────────────────────────────────────

OLD_DECL = '''bool gear_st_allow(uint32_t id);                              // [v13.30] 发送自测'''

NEW_DECL = '''bool gear_st_allow(uint32_t id);                              // [v13.30] 发送自测
bool gear_sg_allow(uint32_t id);                              // [v13.31] 双枪
void sg_echo_push(uint8_t b3);                                // [v13.31] 车上回显'''

OLD_WL = '''        !gear_st_allow(frame.id))                             // [v13.30] 自测帧
        return false;'''

NEW_WL = '''        !gear_st_allow(frame.id) &&                           // [v13.30] 自测帧
        !gear_sg_allow(frame.id))                             // [v13.31] 双枪帧
        return false;'''

OLD_CAP = '''        if (frame->dlc < 4) return;
        if ((frame->data[0] & 0x03u) != 0u) return;
        // [v13.26] 自己刚发出去的帧（<150ms）不进底片，只有车自己发的那一帧才算真底片'''

NEW_CAP = '''        if (frame->dlc < 4) return;
        if ((frame->data[0] & 0x03u) != 0u) return;
        sg_echo_push((uint8_t)frame->data[3]);      // [v13.31] 先把车这一帧记进回显
        // [v13.26] 自己刚发出去的帧（<150ms）不进底片，只有车自己发的那一帧才算真底片'''

SG_BLOCK = '''uint32_t st_be1_get(void)   { return g_st_be1;   }

// ── [v13.31] 双枪对照：8ms 打两下，同时把车上的回显抓回来 ─────────────────
// 用户点破的一句：「人按的这个两次间隔是快速的，它这个是快速按两下才能起作用。」
// 数据也对得上：人手按下时 byte3 从 55 跳到 95、保持 1~2 帧再回 55，而相邻两次
// 按下的时间差实测恒定在 97~101ms —— 不是手慢，是 0x3C2 的 mux0 车每 100ms
// 才轮到一次，手再快也被这个节拍卡住。
//
// 所以要「快速按两下」，只能比车还快：在车的两个采样点之间把两次按下塞进去。
// 8ms 一帧：95 -> 55 -> 95，16ms 打完，停 200ms 再来一轮，共 15 轮。
//
// 光发不够，得能判。这版同时把车回的 0x3C2 mux0 的 byte3 逐帧记下来，
// 页面上和我们发的时间线并排显示，车认不认我们的帧一眼就能看出来：
//   回显一次都没 95      -> 车不理外部 0x3C2，9/10 上没有座椅命令入口
//   回显 95 只活 1 帧    -> 车拿物理开关的状态把我们的注入顶掉了
//   回显连着几帧保持 95  -> 车收下了，问题在更后面的执行环节
#define SG_ROUNDS     15u
#define SG_HI_MS       8u      // 按下保持
#define SG_LO_MS       8u      // 松开保持
#define SG_REST_MS   200u      // 轮间隔
#define SG_TEC_ABORT  96u      // 到这就停，别把控制器打进 bus-off
#define SG_ECHO_MAX   64u

static bool     g_sg_run    = false;
static uint8_t  g_sg_phase  = 0u;   // 0=待机 1=跑 2=跑完 3=中止
static uint8_t  g_sg_step   = 0u;   // 0=按下 1=松开 2=再按下 3=轮间停
static uint8_t  g_sg_abort  = 0u;
static uint32_t g_sg_round  = 0u;
static uint32_t g_sg_frames = 0u;
static uint32_t g_sg_ok     = 0u;
static uint32_t g_sg_fail   = 0u;
static uint32_t g_sg_next   = 0u;
static uint32_t g_sg_t0     = 0u;
static uint32_t g_sg_tec0   = 0u, g_sg_tec1 = 0u;

static uint8_t  g_sg_e_b3[SG_ECHO_MAX];
static uint16_t g_sg_e_dt[SG_ECHO_MAX];
static uint8_t  g_sg_e_n    = 0u;
static uint8_t  g_sg_e_w    = 0u;
static uint8_t  g_sg_e_hi   = 0u;   // 回显里「按下」出现几帧
static uint8_t  g_sg_e_stay = 0u;   // 「按下」最多连着几帧
static uint8_t  g_sg_e_cur  = 0u;

static void sg_echo_clear(void) {
    g_sg_e_n = g_sg_e_w = g_sg_e_hi = 0u;
    g_sg_e_stay = g_sg_e_cur = 0u;
}

// 车回的每一帧 mux0 都记一条（只在这版跑着的时候记）
void sg_echo_push(uint8_t b3) {
    if (!g_sg_run) return;
    uint32_t dt = millis() - g_sg_t0;
    if (dt > 60000u) dt = 60000u;
    g_sg_e_b3[g_sg_e_w] = b3;
    g_sg_e_dt[g_sg_e_w] = (uint16_t)dt;
    g_sg_e_w = (uint8_t)((g_sg_e_w + 1u) % SG_ECHO_MAX);
    if (g_sg_e_n < SG_ECHO_MAX) g_sg_e_n++;
    if (((b3 >> 6) & 0x03u) == 2u) {        // LumbarOut = SWITCH_ON
        if (g_sg_e_hi < 250u) g_sg_e_hi++;
        if (g_sg_e_cur < 250u) g_sg_e_cur++;
        if (g_sg_e_cur > g_sg_e_stay) g_sg_e_stay = g_sg_e_cur;
    } else {
        g_sg_e_cur = 0u;
    }
}

// 白名单：只在这版跑着的时候放行 0x3C2
bool gear_sg_allow(uint32_t id) {
    return g_sg_run && id == CAN_ID_VCLEFT_SWITCH;
}

static void sg_send_b3(uint8_t b3) {
    CanFrame f = {};
    f.ext = 0u; f.req = 0u; f.dlc = CAN_FRAME_MAX_DATA_LEN;
    f.id  = CAN_ID_VCLEFT_SWITCH;
    memcpy(f.data, g_mm_3c2_m0, CAN_FRAME_MAX_DATA_LEN);   // 底片 = 车当下真帧
    f.data[3] = b3;
    if (send_on_bus(CAN_BUS_PRIMARY, f)) g_sg_ok++;
    else                                 g_sg_fail++;
    g_sg_frames++;
}

static void sg_finish(void) {
    uint32_t r = 0u;
    st_tec_rec(&g_sg_tec1, &r);
    g_sg_run   = false;
    g_sg_phase = g_sg_abort ? 3u : 2u;
    Serial.printf("[SG] done rounds=%lu frames=%lu ok=%lu fail=%lu abort=%u echo=%u hi=%u stay=%u TEC %lu->%lu\\n",
                  (unsigned long)g_sg_round, (unsigned long)g_sg_frames,
                  (unsigned long)g_sg_ok, (unsigned long)g_sg_fail,
                  (unsigned)g_sg_abort, (unsigned)g_sg_e_n,
                  (unsigned)g_sg_e_hi, (unsigned)g_sg_e_stay,
                  (unsigned long)g_sg_tec0, (unsigned long)g_sg_tec1);
}

void sg_start(void) {
    if (g_sg_run) return;
    if (!g_mm_m0_ok) return;                 // 没有车的底片就不发
    sg_echo_clear();
    g_sg_round = g_sg_frames = g_sg_ok = g_sg_fail = 0u;
    g_sg_abort = 0u;
    g_sg_step  = 0u;
    g_sg_phase = 1u;
    g_sg_t0    = millis();
    g_sg_next  = g_sg_t0;
    { uint32_t r = 0u; st_tec_rec(&g_sg_tec0, &r); }
    g_sg_run   = true;
    Serial.printf("[SG] start\\n");
}

void sg_tick(uint32_t now) {
    if (!g_sg_run) return;
    if ((int32_t)(now - g_sg_next) < 0) return;
    switch (g_sg_step) {
    case 0u:
        sg_send_b3(0x95u);                   // 按下
        g_sg_next = now + SG_HI_MS; g_sg_step = 1u;
        break;
    case 1u:
        sg_send_b3(0x55u);                   // 松开
        g_sg_next = now + SG_LO_MS; g_sg_step = 2u;
        break;
    case 2u:
        sg_send_b3(0x95u);                   // 第二下
        g_sg_next = now + SG_HI_MS; g_sg_step = 3u;
        break;
    default:
        g_sg_round++;
        if (g_sg_round >= SG_ROUNDS) { sg_finish(); return; }
        {
            uint32_t t = 0u, r = 0u;
            st_tec_rec(&t, &r);
            if (t >= SG_TEC_ABORT) { g_sg_abort = 1u; sg_finish(); return; }
        }
        g_sg_next = now + SG_REST_MS;
        g_sg_step = 0u;
        break;
    }
}

uint8_t  sg_phase_get(void)     { return g_sg_phase;  }
uint32_t sg_round_get(void)     { return g_sg_round;  }
uint32_t sg_frames_get(void)    { return g_sg_frames; }
uint32_t sg_ok_get(void)        { return g_sg_ok;     }
uint32_t sg_fail_get(void)      { return g_sg_fail;   }
uint8_t  sg_echo_n_get(void)    { return g_sg_e_n;    }
uint8_t  sg_echo_hi_get(void)   { return g_sg_e_hi;   }
uint8_t  sg_echo_stay_get(void) { return g_sg_e_stay; }

// 第 i 条回显（按时间顺序）：返回 (dt << 8) | byte3，越界返回 0xFFFFFFFF
uint32_t sg_echo_pack(uint32_t i) {
    if (i >= (uint32_t)g_sg_e_n) return 0xFFFFFFFFu;
    uint8_t start = (uint8_t)((g_sg_e_w + SG_ECHO_MAX - g_sg_e_n) % SG_ECHO_MAX);
    uint8_t k = (uint8_t)((start + (uint8_t)i) % SG_ECHO_MAX);
    return ((uint32_t)g_sg_e_dt[k] << 8) | (uint32_t)g_sg_e_b3[k];
}'''

OLD_TICK = '''    { extern void st_tick(uint32_t now); st_tick(now); }            // [v13.30] 发送自测'''

NEW_TICK = '''    { extern void st_tick(uint32_t now); st_tick(now); }            // [v13.30] 发送自测
    { extern void sg_tick(uint32_t now); sg_tick(now); }            // [v13.31] 双枪'''


# ── web_dashboard.cpp ───────────────────────────────────────────────────────

OLD_JSON = '''                    j += "\\"st_be1\\":";   j += (int)st_be1_get();   j += ',';
                }'''

NEW_JSON = '''                    j += "\\"st_be1\\":";   j += (int)st_be1_get();   j += ',';
                }
                {
                    extern uint8_t  sg_phase_get(void);
                    extern uint32_t sg_round_get(void);
                    extern uint32_t sg_frames_get(void);
                    extern uint32_t sg_ok_get(void);
                    extern uint32_t sg_fail_get(void);
                    extern uint8_t  sg_echo_n_get(void);
                    extern uint8_t  sg_echo_hi_get(void);
                    extern uint8_t  sg_echo_stay_get(void);
                    extern uint32_t sg_echo_pack(uint32_t i);
                    j += "\\"sg_phase\\":";     j += (int)sg_phase_get();     j += ',';
                    j += "\\"sg_round\\":";     j += (int)sg_round_get();     j += ',';
                    j += "\\"sg_frames\\":";    j += (int)sg_frames_get();    j += ',';
                    j += "\\"sg_ok\\":";        j += (int)sg_ok_get();        j += ',';
                    j += "\\"sg_fail\\":";      j += (int)sg_fail_get();      j += ',';
                    j += "\\"sg_echo_hi\\":";   j += (int)sg_echo_hi_get();   j += ',';
                    j += "\\"sg_echo_stay\\":"; j += (int)sg_echo_stay_get(); j += ',';
                    j += "\\"sg_echo_n\\":";    j += (int)sg_echo_n_get();    j += ',';
                    {
                        String e;
                        uint32_t nn = (uint32_t)sg_echo_n_get();
                        for (uint32_t i = 0; i < nn; i++) {
                            uint32_t v = sg_echo_pack(i);
                            if (v == 0xFFFFFFFFu) break;
                            if (i) e += ' ';
                            e += String((unsigned long)((v >> 8) & 0xFFFFu));
                            e += ':';
                            e += String((unsigned long)(v & 0xFFu));
                        }
                        j += "\\"sg_echo\\":\\""; j += e; j += "\\",";
                    }
                }'''

OLD_CMD = '''    } else if (cmd.is("sweep")) {
        // [v13.27] 自动扫位：把 0x3C2 的 12 组四向依次模拟按一遍'''

NEW_CMD = '''    } else if (cmd.is("sg")) {
        // [v13.31] 双枪对照：8ms 打两下，同时记录车上的回显
        extern void sg_start(void);
        sg_start();
        Serial.printf("[Web] double gun\\n");
    } else if (cmd.is("sweep")) {
        // [v13.27] 自动扫位：把 0x3C2 的 12 组四向依次模拟按一遍'''

OLD_HTML = '''<div id="st" style="font-size:13px;color:#9fd0ff;margin:0 0 14px;line-height:1.6">未测</div>
<div class="lbl">节奏</div>'''

NEW_HTML = '''<div id="st" style="font-size:13px;color:#9fd0ff;margin:0 0 14px;line-height:1.6">未测</div>
<div class="lbl">双枪对照（v13.31：8ms 打两下，同时看车怎么回）</div>
<div class="row"><button onclick="sgGo()" style="background:#2a4a2a">打双枪 15 轮</button></div>
<div id="sg" style="font-size:13px;color:#9fd0ff;margin:0 0 10px;line-height:1.6">未开始</div>
<div id="sge" style="font-size:12px;color:#8fa8c8;margin:0 0 14px;line-height:1.5;word-break:break-all">回显待记录</div>
<div class="lbl">节奏</div>'''

OLD_JS_TICK = '''  var stEl=document.getElementById('st');
  if(stEl && s.st_phase!==undefined){'''

NEW_JS_TICK = '''  var sgEl=document.getElementById('sg');
  if(sgEl && s.sg_phase!==undefined){
   if(s.sg_phase===1){
     sgEl.innerHTML='双枪中\\u2026 第 '+(s.sg_round|0)+'/15 轮\\u3000已发 '+(s.sg_frames|0)+' 帧';
   } else if(s.sg_phase===2||s.sg_phase===3){
     var eh=(s.sg_echo_hi|0), es=(s.sg_echo_stay|0), en=(s.sg_echo_n|0);
     var concl;
     if(s.sg_phase===3) concl='<b style="color:#ff8f8f">TEC 涨到头，中途收手了</b>';
     else if(eh===0)    concl='<b style="color:#ff8f8f">车一次都没回 95 \\u2192 它不认外部的 0x3C2，9/10 上没有座椅命令入口</b>';
     else if(es<=1)     concl='<b style="color:#ffd479">回的 95 只活 1 帧就被顶回 55 \\u2192 车用物理开关的状态盖掉了我们的注入</b>';
     else               concl='<b style="color:#6fe3b0">车把 95 收下了（连着 '+es+' 帧）\\u2192 命令进去了，卡在后面的执行环节</b>';
     sgEl.innerHTML='已发 '+(s.sg_frames|0)+' 帧（失败 '+(s.sg_fail|0)+'）\\u3000车回 '+(en|0)
       +' 帧：其中 95 共 '+(eh|0)+' 帧，最长连 '+(es|0)+' 帧<br>'+concl;
     if(s.sg_echo){ document.getElementById('sge').textContent='车回显（ms:byte3）\\u3000'+s.sg_echo; }
   }
  }
  var stEl=document.getElementById('st');
  if(stEl && s.st_phase!==undefined){'''

OLD_JS_FN = '''function sweepStop(){var L=document.getElementById('sw');'''

NEW_JS_FN = '''function sgGo(){
 var L=document.getElementById('sg');
 L.textContent='开始\\u2026';
 fetch('/api/cmd',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({cmd:'sg',value:1})})
 .then(function(r){return r.text()}).then(function(){L.textContent='双枪中\\u2026';})
 .catch(function(){L.textContent='发送失败';});
}
function sweepStop(){var L=document.getElementById('sw');'''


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
    t = one(t, OLD_WL, NEW_WL, MAIN)
    t = one(t, OLD_CAP, NEW_CAP, MAIN)
    t = one(t, "uint32_t st_be1_get(void)   { return g_st_be1;   }", SG_BLOCK, MAIN)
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
    print("OK v13.31")


if __name__ == "__main__":
    main()
