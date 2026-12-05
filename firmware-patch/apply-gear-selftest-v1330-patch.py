#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.30 发送自测：先证明「我们的帧有没有上总线」

九版实车（v13.19~v13.29）全无反应。接线、位置、节奏都试过了，剩一个从没验证过的
前提：我们发出去的帧，到底有没有真的进总线、有没有被车应答。

0x3C2 这个号是 VCLEFT 自己每 100ms 也在发的。两个节点同号：
  - 仲裁段完全相同，谁也没法靠 ID 取胜；
  - 进到数据段，只要有一位的值不一样，两边都判「位错误」，各自发错误帧再重发，
    谁的帧也到不了对方。
这就是「同号撞车」，一个只看代码看不出来的东西，只能用控制器自己的账来判。

自测两步，都不需要车有任何反应：
  A 空号 0x7A0（车上没人用这个号）发 50 帧：
       TEC 不涨、tx_failed 不涨  -> 总线有人在 ACK，我们的发送链路是通的
       TEC 一路涨 / 很快 error-passive -> 没人应答，物理层/接线/波特率有问题
  B 撞号 0x3C2（值用全松开的 0055555500005945，不按任何键）发 50 帧：
       A 干净、B 失败多/TEC 涨 -> 同号撞车成立，这就是九版失败的原因

安全：TEC 涨到 96 就自己停（不把控制器打到 bus-off），最多 50 帧、8ms 一帧，
全程不到半秒，不发任何「按住」值。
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


# ── main.cpp ────────────────────────────────────────────────────────────────

OLD_DECL = '''bool gear_nag_allow_370(void);
bool gear_nag_allow_3c2(void);
bool gear_mm_active(void);                                    // [v13.15]'''

NEW_DECL = '''bool gear_nag_allow_370(void);
bool gear_nag_allow_3c2(void);
bool gear_mm_active(void);                                    // [v13.15]
bool gear_st_allow(uint32_t id);                              // [v13.30] 发送自测'''

OLD_WL = '''        !(frame.id == CAN_ID_VCLEFT_SWITCH && (gear_nag_allow_3c2() || gear_mm_active())))
        return false;'''

NEW_WL = '''        !(frame.id == CAN_ID_VCLEFT_SWITCH && (gear_nag_allow_3c2() || gear_mm_active())) &&
        !gear_st_allow(frame.id))                             // [v13.30] 自测帧
        return false;'''

ST_BLOCK = '''// ── [v13.30] 发送自测：我们的帧到底有没有上总线 ─────────────────────────────
// 九版实车全无反应，还有一个前提从没验证过：发出去的帧根本没进总线。
// 0x3C2 是 VCLEFT 自己每 100ms 也在发的号；两个节点同号，仲裁段一模一样，
// 数据段只要有一位不同，两边都判位错误、各自发错误帧再重发 —— 谁的帧都到不了对方。
//
// 只看控制器自己的账，不需要车有任何反应：
//   A 空号 0x7A0：TEC 不涨 = 有人在 ACK，发送链路通；TEC 涨 = 没人应答。
//   B 撞号 0x3C2（全松开值，不按任何键）：A 干净而 B 涨 = 同号撞车成立。
#define ST_COUNT       50u
#define ST_PERIOD_MS    8u
#define ST_TEC_ABORT   96u      // TEC 到这就停，别把控制器打进 bus-off
#define ST_ID_FREE 0x7A0u
#define ST_ID_HIT  0x3C2u

static bool     g_st_run    = false;
static uint8_t  g_st_phase  = 0u;    // 0=没测 1=空号 2=撞号 3=已出结果
static uint8_t  g_st_kind   = 0u;    // 1=A 空号 2=B 撞号
static uint8_t  g_st_abort  = 0u;    // 1 = TEC 涨到头，提前收手
static uint32_t g_st_sent   = 0u;
static uint32_t g_st_ok     = 0u;
static uint32_t g_st_fail   = 0u;
static uint32_t g_st_next   = 0u;
static uint32_t g_st_tec0   = 0u, g_st_rec0 = 0u;
static uint32_t g_st_tec1   = 0u, g_st_rec1 = 0u;
static uint32_t g_st_tf0    = 0u, g_st_tf1 = 0u;
static uint32_t g_st_be0    = 0u, g_st_be1 = 0u;

static uint32_t st_txfail(void) {
    CanDriver *d = can_for_bus(CAN_BUS_PRIMARY);
    return d ? d->txFailedCount() : 0u;
}

static uint32_t st_buserr(void) {
    CanDriver *d = can_for_bus(CAN_BUS_PRIMARY);
    return d ? d->busErrorCount() : 0u;
}

// 从 describeState() 那一行里抠 TEC/REC（驱动自己的账，不另开后门）
static void st_tec_rec(uint32_t *tec, uint32_t *rec) {
    *tec = 0u; *rec = 0u;
    CanDriver *d = can_for_bus(CAN_BUS_PRIMARY);
    if (!d) return;
    char b[192];
    d->describeState(b, sizeof(b));
    const char *p = strstr(b, "TEC=");
    if (p) *tec = (uint32_t)strtoul(p + 4, nullptr, 10);
    p = strstr(b, "REC=");
    if (p) *rec = (uint32_t)strtoul(p + 4, nullptr, 10);
}

// 白名单放行：只在自测跑着的时候，放行这两个号
bool gear_st_allow(uint32_t id) {
    return g_st_run && (id == ST_ID_FREE || id == ST_ID_HIT);
}

static void st_finish(void) {
    st_tec_rec(&g_st_tec1, &g_st_rec1);
    g_st_tf1   = st_txfail();
    g_st_be1   = st_buserr();
    g_st_run   = false;
    g_st_phase = 3u;
    Serial.printf("[ST] kind=%u sent=%lu ok=%lu fail=%lu abort=%u TEC %lu->%lu REC %lu->%lu tx_fail %lu->%lu bus_err %lu->%lu\\n",
                  (unsigned)g_st_kind, (unsigned long)g_st_sent, (unsigned long)g_st_ok,
                  (unsigned long)g_st_fail, (unsigned)g_st_abort,
                  (unsigned long)g_st_tec0, (unsigned long)g_st_tec1,
                  (unsigned long)g_st_rec0, (unsigned long)g_st_rec1,
                  (unsigned long)g_st_tf0, (unsigned long)g_st_tf1,
                  (unsigned long)g_st_be0, (unsigned long)g_st_be1);
}

void st_start(uint8_t kind) {
    if (kind < 1u || kind > 2u) return;
    if (g_st_run) return;
    g_st_kind  = kind;
    g_st_phase = kind;
    g_st_sent = g_st_ok = g_st_fail = 0u;
    g_st_abort = 0u;
    st_tec_rec(&g_st_tec0, &g_st_rec0);
    g_st_tf0 = st_txfail();
    g_st_be0 = st_buserr();
    g_st_next = millis();
    g_st_run  = true;
    Serial.printf("[ST] start kind=%u\\n", (unsigned)kind);
}

void st_tick(uint32_t now) {
    if (!g_st_run) return;
    if ((int32_t)(now - g_st_next) < 0) return;
    if (g_st_sent >= ST_COUNT) { st_finish(); return; }

    CanFrame f = {};
    f.ext = 0u; f.req = 0u; f.dlc = CAN_FRAME_MAX_DATA_LEN;

    if (g_st_kind == 1u) {
        // 空号：带序号，抓包里一眼能认出来
        f.id = ST_ID_FREE;
        f.data[0] = 0x13u;
        f.data[1] = (uint8_t)(g_st_sent & 0xFFu);
        f.data[2] = 0x30u;
        f.data[3] = 0xC0u;
    } else {
        // 撞号：一字不差抄车自己的「全松开」帧，不按任何方向
        static const uint8_t idle[8] = { 0x00u, 0x55u, 0x55u, 0x55u, 0x00u, 0x00u, 0x59u, 0x45u };
        f.id = ST_ID_HIT;
        memcpy(f.data, idle, 8);
    }

    if (send_on_bus(CAN_BUS_PRIMARY, f)) g_st_ok++;
    else                                 g_st_fail++;
    g_st_sent++;
    g_st_next = now + ST_PERIOD_MS;

    if ((g_st_sent % 10u) == 0u) {                 // 每 10 帧看一眼 TEC
        uint32_t t = 0u, r = 0u;
        st_tec_rec(&t, &r);
        if (t >= ST_TEC_ABORT) { g_st_abort = 1u; st_finish(); }
    }
}

uint8_t  st_phase_get(void) { return g_st_phase; }
uint8_t  st_kind_get(void)  { return g_st_kind;  }
uint8_t  st_abort_get(void) { return g_st_abort; }
uint32_t st_sent_get(void)  { return g_st_sent;  }
uint32_t st_ok_get(void)    { return g_st_ok;    }
uint32_t st_fail_get(void)  { return g_st_fail;  }
uint32_t st_tec0_get(void)  { return g_st_tec0;  }
uint32_t st_tec1_get(void)  { return g_st_tec1;  }
uint32_t st_rec0_get(void)  { return g_st_rec0;  }
uint32_t st_rec1_get(void)  { return g_st_rec1;  }
uint32_t st_tf0_get(void)   { return g_st_tf0;   }
uint32_t st_tf1_get(void)   { return g_st_tf1;   }
uint32_t st_be0_get(void)   { return g_st_be0;   }
uint32_t st_be1_get(void)   { return g_st_be1;   }

'''

OLD_TICK = '''    { extern void sw_tick(uint32_t now); sw_tick(now); }            // [v13.27] 自动扫位'''

NEW_TICK = '''    { extern void sw_tick(uint32_t now); sw_tick(now); }            // [v13.27] 自动扫位
    { extern void st_tick(uint32_t now); st_tick(now); }            // [v13.30] 发送自测'''


def patch_main(root):
    path = os.path.join(root, "esp32", ".firmware", "main.cpp")
    t = read(path)
    t = one(t, OLD_DECL, NEW_DECL, path)
    t = one(t, OLD_WL, NEW_WL, path)
    t = one(t, "static void mm_begin_tap(uint32_t now) {", ST_BLOCK + "static void mm_begin_tap(uint32_t now) {", path)
    t = one(t, OLD_TICK, NEW_TICK, path)
    write(path, t)
    print("main.cpp OK")


# ── web_dashboard.cpp ───────────────────────────────────────────────────────

OLD_JSON = '''                j += "\\"sw_taps\\":"; j += (int)sw_taps_get(); j += ',';
                j += "\\"sw_left\\":"; j += (int)sw_left_get(); j += ',';'''

NEW_JSON = '''                j += "\\"sw_taps\\":"; j += (int)sw_taps_get(); j += ',';
                j += "\\"sw_left\\":"; j += (int)sw_left_get(); j += ',';
                {
                    extern uint8_t  st_phase_get(void);
                    extern uint8_t  st_kind_get(void);
                    extern uint8_t  st_abort_get(void);
                    extern uint32_t st_sent_get(void);
                    extern uint32_t st_ok_get(void);
                    extern uint32_t st_fail_get(void);
                    extern uint32_t st_tec0_get(void);
                    extern uint32_t st_tec1_get(void);
                    extern uint32_t st_rec0_get(void);
                    extern uint32_t st_rec1_get(void);
                    extern uint32_t st_tf0_get(void);
                    extern uint32_t st_tf1_get(void);
                    extern uint32_t st_be0_get(void);
                    extern uint32_t st_be1_get(void);
                    j += "\\"st_phase\\":"; j += (int)st_phase_get(); j += ',';
                    j += "\\"st_kind\\":";  j += (int)st_kind_get();  j += ',';
                    j += "\\"st_abort\\":"; j += (int)st_abort_get(); j += ',';
                    j += "\\"st_sent\\":";  j += (int)st_sent_get();  j += ',';
                    j += "\\"st_ok\\":";    j += (int)st_ok_get();    j += ',';
                    j += "\\"st_fail\\":";  j += (int)st_fail_get();  j += ',';
                    j += "\\"st_tec0\\":";  j += (int)st_tec0_get();  j += ',';
                    j += "\\"st_tec1\\":";  j += (int)st_tec1_get();  j += ',';
                    j += "\\"st_rec0\\":";  j += (int)st_rec0_get();  j += ',';
                    j += "\\"st_rec1\\":";  j += (int)st_rec1_get();  j += ',';
                    j += "\\"st_tf0\\":";   j += (int)st_tf0_get();   j += ',';
                    j += "\\"st_tf1\\":";   j += (int)st_tf1_get();   j += ',';
                    j += "\\"st_be0\\":";   j += (int)st_be0_get();   j += ',';
                    j += "\\"st_be1\\":";   j += (int)st_be1_get();   j += ',';
                }'''

OLD_CMD = '''    } else if (cmd.is("sweep")) {
        // [v13.27] 自动扫位：把 0x3C2 的 12 组四向依次模拟按一遍'''

NEW_CMD = '''    } else if (cmd.is("selftest")) {
        // [v13.30] 发送自测：1 = 空号 0x7A0，2 = 撞号 0x3C2
        int k = 0;
        if (cmd.integer(&k) && (k == 1 || k == 2)) {
            extern void st_start(uint8_t kind);
            st_start((uint8_t)k);
            Serial.printf("[Web] selftest %d\\n", k);
        }
    } else if (cmd.is("sweep")) {
        // [v13.27] 自动扫位：把 0x3C2 的 12 组四向依次模拟按一遍'''

OLD_HTML = '''<div class="lbl">节奏</div>'''

NEW_HTML = '''<div class="lbl">发送自测（v13.30：先证明我们的帧上得了总线，车不用动）</div>
<div class="row"><button onclick="stGo(1)" style="background:#24406e">测空号 0x7A0</button><button onclick="stGo(2)" style="background:#5a3a24">测撞号 0x3C2</button></div>
<div id="st" style="font-size:13px;color:#9fd0ff;margin:0 0 14px;line-height:1.6">未测</div>
<div class="lbl">节奏</div>'''

OLD_JS_TICK = '''     : (s.sw_cnt ? ('已点 ' + (s.sw_cnt|0) + ' 下') : '未开始');
  }
 }).catch(function(){});}'''

NEW_JS_TICK = '''     : (s.sw_cnt ? ('已点 ' + (s.sw_cnt|0) + ' 下') : '未开始');
  }
  var stEl=document.getElementById('st');
  if(stEl && s.st_phase!==undefined){
   if(!s.st_phase){ if(stEl.textContent==='未测'||stEl.textContent==='') stEl.textContent='未测'; }
   else if(s.st_phase===1||s.st_phase===2){
     stEl.textContent='测试中… '+(s.st_kind===1?'空号 0x7A0':'撞号 0x3C2')
       +'　已发 '+(s.st_sent|0)+'/50';
   } else if(s.st_phase===3){
     var nm=(s.st_kind===1?'空号 0x7A0':'撞号 0x3C2');
     var dt=(s.st_tec1|0)-(s.st_tec0|0);
     var txt=nm+'：成功 '+(s.st_ok|0)+' / 失败 '+(s.st_fail|0)+(s.st_abort?'（TEC 涨到头提前停）':'')
       +'<br>TEC '+(s.st_tec0|0)+'→'+(s.st_tec1|0)+(dt>0?('（+'+dt+'）'):'（没涨）')
       +'　REC '+(s.st_rec0|0)+'→'+(s.st_rec1|0)
       +'<br>tx_failed '+(s.st_tf0|0)+'→'+(s.st_tf1|0)+'　bus_err '+(s.st_be0|0)+'→'+(s.st_be1|0)+'<br>';
     if(s.st_kind===1){
       txt += (s.st_fail===0 && dt<=0 && !s.st_abort)
         ? '<b style="color:#6fe3b0">帧上了总线，车在应答 → 发送链路没问题</b>'
         : '<b style="color:#ff8f8f">帧没被应答（接线/波特率/物理层），这条先修</b>';
     } else {
       txt += (s.st_fail===0 && dt<=0 && !s.st_abort)
         ? '<b style="color:#ffd479">同号没撞车 → 撞号这条假设不成立</b>'
         : '<b style="color:#6fe3b0">同号撞车成立：VCLEFT 抢不到，我们的帧被错误帧吃掉</b>';
     }
     stEl.innerHTML=txt;
   }
  }
 }).catch(function(){});}'''

OLD_JS_FN = '''function sweepStop(){var L=document.getElementById('sw');'''

NEW_JS_FN = '''function stGo(k){
 var L=document.getElementById('st');
 L.textContent='开始…';
 fetch('/api/cmd',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({cmd:'selftest',value:k})})
 .then(function(r){return r.text()}).then(function(){L.textContent='测试中…';})
 .catch(function(){L.textContent='发送失败';});
}
function sweepStop(){var L=document.getElementById('sw');'''


def patch_web(root):
    path = os.path.join(root, "esp32", ".firmware", "web_dashboard.cpp")
    t = read(path)
    t = one(t, OLD_JSON, NEW_JSON, path)
    t = one(t, OLD_CMD, NEW_CMD, path)
    t = one(t, OLD_HTML, NEW_HTML, path)
    t = one(t, OLD_JS_TICK, NEW_JS_TICK, path)
    t = one(t, OLD_JS_FN, NEW_JS_FN, path)
    write(path, t)
    print("web_dashboard.cpp OK")


def main(root):
    if not os.path.isdir(os.path.join(root, "esp32", ".firmware")):
        raise SystemExit("no %s/esp32/.firmware" % root)
    patch_main(root)
    patch_web(root)
    print("v13.30 patch applied")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
