#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.26 腰托：0x3C2 实时底片化（修掉误报「主驾未系安全带」）+ 跟车真帧插帧

v13.25 刷进板子后现场现象：点 /massage 任意方向键，车机屏幕就弹
「主驾未系安全带 / 请系安全带」并跟着循环一直闪，座椅气囊仍然不动。

翻了 10 份现场抓包，这个副作用的根因找到了，是我们自己抄错了字节：

0x3C2 VCLEFT_switchStatus mux0 静止帧是 00 55 55 55 00 00 59 45，
其中 byte6 的 bit0-1 是 frontBuckleSwitch（主驾安全带插扣，DBC 48|2）。
所有抓包里 byte6 全是 0x59，因为录的时候用户都没系安全带。

v13.21 起 mm_send_3c2() 在「按住」时整帧复读 g_mm_learn[dir]，
在「松开」时整帧复读 g_mm_learn_idle —— 也就是说，我们把一份
「没系安全带」的旧帧一帧一帧地灌回总线。VCLEFT 认了，屏幕就弹提示，
而且是跟着我们的循环在弹，看起来像循环闪烁。

修法：不再复读旧帧。每次发送都把底片换成「车此刻刚发的那一帧」
（g_mm_3c2_m0，8 个字节全抄），只翻 byte3 里目标那两位。
这样 byte6 永远是当下真值：人在车里系着安全带，发出去的就是「已系」。

配套两处节奏调整：

1. 按住期间先「跟帧」——车每发一帧真帧（g_mm_m0_seq 变化），我们紧跟一帧，
   贴住它的节拍插进去，比按固定间隔硬灌更容易被认。
2. 兜底补帧间隔 10ms -> 50ms。v13.25 的 10ms 属于硬灌，一辆车 100ms 才
   报一帧状态，10ms 发 10 帧只是把总线塞满，反而容易被判成异常节点。

另外加一个发送保护：自己刚发出去的帧（<150ms）不存进底片。
否则下一帧的底片就带着我们伪造的按键位，越跟越偏。

网页 /massage 顶部加一行实时读数：底片 byte3 / byte6（含安全带状态）/ 新鲜度 /
已发帧数。用户在现场就能看到「现在发的是车当下的真帧」，不用猜。
"""
import io
import os
import sys

MARK = "[v13.26]"


def read(p):
    with io.open(p, "r", encoding="utf-8") as f:
        return f.read()


def write(p, s):
    with io.open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(s)


def one(text, old, new, path):
    n = text.count(old)
    if n != 1:
        raise SystemExit("%s: 锚点命中 %d 次（应为 1）：%s" % (path, n, old[:60]))
    return text.replace(old, new, 1)


# ── main.cpp ────────────────────────────────────────────────────────────────
def patch_main(root):
    path = os.path.join(root, "esp32", ".firmware", "main.cpp")
    t = read(path)

    # 1) 发送保护 + 新鲜度变量（必须在 mm_capture 之前声明）
    t = one(t,
        "static uint32_t g_mm_m0_seq = 0;   // [v13.19] mux0 帧序号（按摩跟帧用）",
        """static uint32_t g_mm_m0_seq = 0;   // [v13.19] mux0 帧序号（按摩跟帧用）
// """ + MARK + """ 自己刚发过 0x3C2 的时间点：防止自己的回环帧被当成"车的真帧"存进底片，
// 否则下一帧底片就带着我们伪造的按键位，越跟越偏。
static uint32_t g_mm_tx_guard_ms = 0;
static uint32_t g_mm_live_ms     = 0;   // 最近一次真正用到"车当下真帧"的时刻""",
        path)

    # 2) 抓帧时过滤自己刚发的帧
    t = one(t,
        """    if (frame->id == CAN_ID_VCLEFT_SWITCH) {
        if (frame->dlc < 4) return;
        if ((frame->data[0] & 0x03u) != 0u) return;
        memcpy(g_mm_3c2_m0, frame->data, CAN_FRAME_MAX_DATA_LEN);""",
        """    if (frame->id == CAN_ID_VCLEFT_SWITCH) {
        if (frame->dlc < 4) return;
        if ((frame->data[0] & 0x03u) != 0u) return;
        // """ + MARK + """ 自己刚发出去的帧（<150ms）不进底片，只有车自己发的那一帧才算真底片
        if ((uint32_t)(millis() - g_mm_tx_guard_ms) < 150u) return;
        memcpy(g_mm_3c2_m0, frame->data, CAN_FRAME_MAX_DATA_LEN);""",
        path)

    # 3) mm_send_3c2 整块替换：不再复读旧学帧，一律实时底片 + 只翻目标两位
    old_send = """// val: 2 = SWITCH_ON（按住），1 = SWITCH_OFF（松开）；dir 选哪一格
static bool mm_send_3c2(uint8_t dir, uint8_t val) {
    if (!g_mm_m0_ok) { g_mm_block = 1u; return false; }
    if ((uint32_t)(millis() - g_mm_m0_ms) > 3000u) { g_mm_block = 1u; return false; }
    CanFrame f = {};
    f.id  = CAN_ID_VCLEFT_SWITCH;
    f.ext = 0; f.req = 0;
    f.dlc = CAN_FRAME_MAX_DATA_LEN;
    if (val == 2u && g_mm_learn_ok[dir & 0x03u]) {      // [v13.21] 按住：原样复读人按的那一帧
        memcpy(f.data, g_mm_learn[dir & 0x03u], CAN_FRAME_MAX_DATA_LEN);
    } else if (val == 1u && g_mm_learn_idle_ok) {       // 松开：原样复读原车静止帧
        memcpy(f.data, g_mm_learn_idle, CAN_FRAME_MAX_DATA_LEN);
    } else {                                            // 没学过：退回 v13.20 造帧
        memcpy(f.data, g_mm_3c2_m0, CAN_FRAME_MAX_DATA_LEN);
        f.data[0] = (uint8_t)(f.data[0] & 0xFCu);
        uint8_t sh = (uint8_t)((dir & 0x03u) * 2u);
        f.data[3] = (uint8_t)((g_mm_3c2_m0[3] & (uint8_t)~(3u << sh)) |
                              (uint8_t)((val & 0x03u) << sh));
    }
    if (!send_on_bus(g_mm_m0_bus, f)) { g_mm_block = 3u; return false; }
    g_mm_frames++;
    g_mm_block = 0u;
    return true;
}"""

    new_send = """// val: 2 = SWITCH_ON（按住），1 = SWITCH_OFF（松开）；dir 选哪一格
// """ + MARK + """ 实时底片化：每帧都抄"车此刻刚发的那一帧"，只翻目标那两位。
// v13.25 之前是复读早年学到的旧帧，而旧帧的 byte6 bit0-1 是当年的 frontBuckleSwitch
// （录的时候没系安全带 = 0x59），一复读就等于告诉 VCLEFT"主驾没系安全带"，
// 屏幕就弹"请系安全带"并跟着我们的循环一直闪 —— 这就是那个副作用的根因，这里彻底去掉。
static bool mm_send_3c2(uint8_t dir, uint8_t val) {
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
}"""
    t = one(t, old_send, new_send, path)

    # 4) 兜底补帧 10ms -> 50ms
    t = one(t,
        "#define MT_DENSE_MS  10u                    // [v13.25] 按住期间补帧间隔",
        "#define MT_DENSE_MS  50u                    // " + MARK + " 按住期间兜底补帧间隔（10ms 太狠，车不认）",
        path)

    # 5) mt_begin 里重置跟帧序号
    t = one(t,
        """    g_mt_done     = 0u;
    g_mt_frames   = 0u;
    g_mt_on       = true;
    mt_stage_set(1u, now);""",
        """    g_mt_done     = 0u;
    g_mt_frames   = 0u;
    g_mt_seq      = g_mm_m0_seq;   // """ + MARK + """ 从车当下这一帧开始跟
    g_mt_on       = true;
    mt_stage_set(1u, now);""",
        path)

    # 6) 按住阶段：先跟车的真帧插一帧，再靠 50ms 兜底
    t = one(t,
        """    if (g_mt_stage == 1u) {                     // [v13.25] 按住：每 10ms 补一帧，压过网关 20Hz 的「没按」
        if ((int32_t)(now - g_mt_next_tx) >= 0) {
            mm_send_3c2(g_mt_dir, 2u);""",
        """    if (g_mt_stage == 1u) {                     // """ + MARK + """ 按住：车每发一帧真帧就跟一帧，另加 50ms 兜底
        if (g_mm_m0_seq != g_mt_seq) {          // 车的真帧来了，紧跟着插一帧，贴住它的节拍
            g_mt_seq     = g_mm_m0_seq;
            mm_send_3c2(g_mt_dir, 2u);
            g_mt_frames++;
            g_mt_next_tx = now + g_mt_dense_ms;
        } else if ((int32_t)(now - g_mt_next_tx) >= 0) {
            mm_send_3c2(g_mt_dir, 2u);""",
        path)

    # 7) 新增 getter
    t = one(t,
        "uint8_t  mm_b3_get(void)    { return (uint8_t)g_mm_3c2_m0[3]; }",
        """uint8_t  mm_b3_get(void)    { return (uint8_t)g_mm_3c2_m0[3]; }
// """ + MARK + """ 当下真帧的 byte6（bit0-1 = frontBuckleSwitch 主驾安全带）+ 底片新鲜度
uint8_t  mm_b6_get(void)      { return (uint8_t)g_mm_3c2_m0[6]; }
uint32_t mm_live_age_ms(void) { return g_mm_m0_ok ? (uint32_t)(millis() - g_mm_m0_ms) : 0xFFFFFFFFu; }""",
        path)

    write(path, t)
    print("main.cpp OK")


# ── web_dashboard.cpp ───────────────────────────────────────────────────────
def patch_web(root):
    path = os.path.join(root, "esp32", ".firmware", "web_dashboard.cpp")
    t = read(path)

    t = one(t,
        "                extern uint8_t  mm_b3_get(void);",
        """                extern uint8_t  mm_b3_get(void);
                extern uint8_t  mm_b6_get(void);
                extern uint32_t mm_live_age_ms(void);""",
        path)

    t = one(t,
        """                j += "\\"mm_b3\\":";    j += (int)mm_b3_get();    j += ',';""",
        """                j += "\\"mm_b3\\":";    j += (int)mm_b3_get();    j += ',';
                j += "\\"mm_b6\\":";    j += (int)mm_b6_get();    j += ',';
                j += "\\"mm_live\\":";  j += (int)mm_live_age_ms(); j += ',';""",
        path)

    t = one(t,
        '<div class="lbl">节奏</div>',
        """<div id="dm" style="font-size:12px;color:#8fa3c0;margin:0 0 12px;line-height:1.7">底片：读取中…</div>
<div class="lbl">节奏</div>""",
        path)

    t = one(t,
        """<script>
function go(d){""",
        """<script>
function hex2(v){var s=(v&0xFF).toString(16).toUpperCase();return s.length<2?'0'+s:s;}
function tick(){
 fetch('/api/status').then(function(r){return r.json()}).then(function(s){
  var el=document.getElementById('dm'); if(!el) return;
  var live=(s.mm_live===undefined||s.mm_live>60000)?'无真帧':'车真帧 '+(s.mm_live<1000?s.mm_live+'ms 前':(s.mm_live/1000).toFixed(1)+'s 前');
  var b6=(s.mm_b6===undefined)?'--':hex2(s.mm_b6);
  var buckle='?';
  if(s.mm_b6!==undefined){ var v=s.mm_b6&3; buckle=(v===1?'已系':(v===2?'未系':v)); }
  el.innerHTML='底片 byte3='+(s.mm_b3!==undefined?hex2(s.mm_b3):'--')+
   '　byte6='+b6+'（安全带 '+buckle+'）<br>'+live+
   '　已发 '+(s.mt_frames!==undefined?s.mt_frames:0)+' 帧　触发 '+(s.mt_cnt!==undefined?s.mt_cnt:0)+' 次';
 }).catch(function(){});}
tick(); setInterval(tick, 1000);
function go(d){""",
        path)

    write(path, t)
    print("web_dashboard.cpp OK")


def main(root):
    if not os.path.isdir(os.path.join(root, "esp32", ".firmware")):
        raise SystemExit("找不到 %s/esp32/.firmware" % root)
    patch_main(root)
    patch_web(root)
    print("v13.26 patch applied")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
