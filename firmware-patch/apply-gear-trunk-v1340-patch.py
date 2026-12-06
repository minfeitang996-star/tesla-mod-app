#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
v13.40 补丁（基于 v13.39 树）：
  1) 开门双闪「关上门不停」修复
     - 根因一：hz_tick 里门关只重新武装，从来没调用 hz_req_stop(1u)，
       闪灯只能等「闪几秒」到点才关 → 用户设 5 秒才停不得、实际靠车自己超时。
     - 根因二：0x3C2 是 VCLEFT 每 100ms 自己发的，我们按同一节拍注入，
       同 ID 仲裁撞车 → 「松开」帧丢 → 车认为还按着 → 再按一下关不掉。
  2) 开后备箱：注入 0x3B3 byte0 bit1（录帧里比锁舌早 98ms 的唯一事件位）
  3) 左后门把手长拉 → 联动开后备箱
"""
import os
import sys

ROOT = None


def locate():
    global ROOT
    if len(sys.argv) > 1:
        base = sys.argv[1]
    else:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for cand in (os.path.join(base, "esp32", ".firmware"),
                 base,
                 os.path.join(base, "firmware", "esp32", ".firmware")):
        if os.path.isfile(os.path.join(cand, "main.cpp")):
            ROOT = cand
            return
    raise SystemExit("main.cpp not found under %s" % base)


def patch(fn, pairs):
    p = os.path.join(ROOT, fn)
    with open(p, "r", encoding="utf-8") as f:
        s = f.read()
    for i, (old, new) in enumerate(pairs):
        n = s.count(old)
        if n != 1:
            raise SystemExit("[%s] anchor %d matched %d times:\n%s" % (fn, i, n, old[:200]))
        s = s.replace(old, new, 1)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(s)
    print("patched %s (%d anchors)" % (fn, len(pairs)))


MAIN = []

# ── 1) 状态块：后备箱 + 门关下降沿 + 硬关状态 ─────────────────────────────
MAIN.append((
"""uint32_t g_fr_cnt = 0u;                  // 累计成功次数""",
"""uint32_t g_fr_cnt = 0u;                  // 累计成功次数

// ── [v13.40] 开后备箱：0x3B3 byte0 bit1 ───────────────────────────────────
static uint8_t  g_tr_3b3[8];
static bool     g_tr_3b3_ok = false;
static uint32_t g_tr_3b3_ms = 0u;
static CanBusId g_tr_bus    = CAN_BUS_PRIMARY;
static bool     g_tr_active = false;
static uint32_t g_tr_t0     = 0u;
static uint32_t g_tr_next   = 0u;
static uint32_t g_tr_tx     = 0u;
static uint8_t  g_tr_block  = 0u;        // 0=无 3=超时没反应 4=没底片 6=发失败
static uint32_t g_tr_cnt    = 0u;        // 累计成功次数
uint8_t  g_tr_latch = 0xFFu;             // 0x103 byte7 低4位（2关 4开中 1已开）

#define TR_ID          0x3B3u
#define TR_GAP_MS      100u      // 车自己 500ms 一帧，我们发密一点压住
#define TR_END_MS      1500u
#define TR_TIMEOUT_MS  4500u"""))

# ── 2) 按钮宏：跟随保护窗口 ────────────────────────────────────────────────
MAIN.append((
"""#define HZ_BTN_PER     100u         // 与车自己 0x3C2 同频""",
"""#define HZ_BTN_PER     100u         // 与车自己 0x3C2 同频
#define HZ_BTN_GUARD_MS  12u        // [v13.40] 车帧后 12ms 再发，避开同 ID 仲裁撞车"""))

# ── 3) 枚举加硬关状态 ──────────────────────────────────────────────────────
MAIN.append((
"""enum { HZB_IDLE = 0, HZB_PRESS, HZB_REL, HZB_WAIT, HZB_RUN, HZB_OFF, HZB_OFFW, HZB_FAIL };""",
"""enum { HZB_IDLE = 0, HZB_PRESS, HZB_REL, HZB_WAIT, HZB_RUN, HZB_OFF, HZB_OFFW, HZB_FAIL,
       HZB_HARD, HZB_HARDW };                                   // [v13.40] 硬关兜底"""))

MAIN.append((
"""static uint32_t g_hz_closed_ms = 0;""",
"""static uint32_t g_hz_closed_ms = 0;
static bool     g_hz_was_open  = false;   // [v13.40] 门全开→全关的下降沿"""))

# ── 4) 前置声明：tr_req ────────────────────────────────────────────────────
MAIN.append((
"""static void hz_capture(const CanFrame *frame, CanBusId bus);
static void hz_tick(uint32_t now);
static bool hz_send(uint32_t now, uint8_t on);""",
"""static void hz_capture(const CanFrame *frame, CanBusId bus);
static void hz_tick(uint32_t now);
static bool hz_send(uint32_t now, uint8_t on);
void tr_req(void);                                    // [v13.40] 开后备箱"""))

# ── 5) 白名单 ──────────────────────────────────────────────────────────────
MAIN.append((
"""bool gear_fr_allow(uint32_t id);                              // [v13.37] 开前备箱重放""",
"""bool gear_fr_allow(uint32_t id);                              // [v13.37] 开前备箱重放
bool gear_tr_allow(uint32_t id);                              // [v13.40] 开后备箱 0x3B3"""))

MAIN.append((
"""        !gear_fr_allow(frame.id))                             // [v13.37] 开前备箱帧""",
"""        !gear_fr_allow(frame.id) &&                           // [v13.37] 开前备箱帧
        !gear_tr_allow(frame.id))                             // [v13.40] 开后备箱帧"""))

MAIN.append((
"""bool gear_fr_allow(uint32_t id) { return id == FR_ID && g_fr_active; }""",
"""bool gear_fr_allow(uint32_t id) { return id == FR_ID && g_fr_active; }
bool gear_tr_allow(uint32_t id) { return id == TR_ID && g_tr_active; }   // [v13.40]"""))

# ── 6) 双闪白名单放行硬关阶段 ──────────────────────────────────────────────
MAIN.append((
"""    if (id == HZ_BTN_ID) {                                 // [v13.35] 双闪按钮帧
        return g_btn_st == HZB_PRESS || g_btn_st == HZB_REL ||
               g_btn_st == HZB_OFF   || g_btn_st == HZB_OFFW;
    }
    return id == HZ_ID && g_hz_active;""",
"""    if (id == HZ_BTN_ID) {                                 // [v13.35] 双闪按钮帧
        return g_btn_st == HZB_PRESS || g_btn_st == HZB_REL ||
               g_btn_st == HZB_OFF   || g_btn_st == HZB_OFFW ||
               g_btn_st == HZB_HARD  || g_btn_st == HZB_HARDW;   // [v13.40] 硬关
    }
    if (id == HZ_ID) return g_hz_active || g_btn_st == HZB_HARD ||
                            g_btn_st == HZB_HARDW;              // [v13.40] 硬关也发 0x3F5
    return false;"""))

# ── 7) 捕获：0x3B3 底片 + 0x103 后备箱锁舌 ─────────────────────────────────
MAIN.append((
"""    } else if (frame->id == 0x103u) {                      // 右侧门锁 + 后备箱
        if (frame->dlc < 3) return;""",
"""    } else if (frame->id == 0x3B3u) {                      // [v13.40] 后备箱请求底片
        if (frame->dlc < 8) return;
        if (g_tr_active) return;                           // 自己发的时候别抄自己的
        memcpy(g_tr_3b3, frame->data, 8);
        g_tr_3b3_ok = true;
        g_tr_3b3_ms = millis();
        g_tr_bus    = bus;
        return;
    } else if (frame->id == 0x103u) {                      // 右侧门锁 + 后备箱
        if (frame->dlc < 3) return;"""))

MAIN.append((
"""        if (frame->dlc >= 8) {
            if (hz_door_open((uint8_t)(frame->data[7] & 0x0Fu))) g_hz_doors |= 0x10u;
            else g_hz_doors &= (uint8_t)~0x10u;
        }""",
"""        if (frame->dlc >= 8) {
            g_tr_latch = (uint8_t)(frame->data[7] & 0x0Fu);     // [v13.40] 后备箱锁舌
            if (hz_door_open((uint8_t)(frame->data[7] & 0x0Fu))) g_hz_doors |= 0x10u;
            else g_hz_doors &= (uint8_t)~0x10u;
        }"""))

# ── 8) 左后把手长拉 → 开后备箱（去掉 App 开关门控，与前备箱一致）──────────
MAIN.append((
"""        if (g_th_on && !g_th_hot && g_th_ms >= (uint32_t)g_ts_s * 1000u) {
            g_th_hot = true;
            g_th_cnt++;                                    // 只记数：开后备箱的命令帧还没录到
        }""",
"""        if (!g_th_hot && g_th_ms >= (uint32_t)g_ts_s * 1000u) {   // [v13.40] 常开
            g_th_hot = true;
            g_th_cnt++;
            tr_req();                                      // [v13.40] 长拉 → 开后备箱
        }"""))

# ── 9) 跟随注入：避开同 ID 撞车 ────────────────────────────────────────────
MAIN.append((
"""static void hz_btn_tick(uint32_t now) {
    if (g_btn_st == HZB_IDLE || g_btn_st == HZB_FAIL) return;
""",
"""static void hz_btn_tick(uint32_t now) {
    if (g_btn_st == HZB_IDLE || g_btn_st == HZB_FAIL) return;

    // [v13.40] 跟随注入：车自己的 0x3C2 刚过去 12ms 内绝不抢，
    // 否则同 ID 仲裁撞车，「松开」帧丢掉 → 车以为一直按着 → 关不掉。
    if (g_btn_3c2_ok && (uint32_t)(now - g_btn_3c2_ms) < HZ_BTN_GUARD_MS) return;
"""))

# ── 10) OFFW 用尽 → 进硬关 ────────────────────────────────────────────────
MAIN.append((
"""        g_btn_block = 5u;                                   // 5 = 按了几次都没关掉
        g_btn_st = HZB_IDLE; g_btn_busy = false;
        return;
    }
}""",
"""        g_btn_st = HZB_HARD; g_btn_n = 0u; g_btn_next = now;   // [v13.40] 按钮关不掉 → 硬关
        g_btn_t0 = now; g_btn_offtry = 0u;
        return;
    }
    if (g_btn_st == HZB_HARD) {                            // [v13.40] 按钮 + 0x3F5 撤请求 一起上
        if ((int32_t)(now - g_btn_next) < 0) return;
        hz_btn_send(now, 1u);
        hz_send(now, 0u);
        g_btn_next = now + HZ_BTN_PER;
        if (++g_btn_n >= HZ_BTN_CNT) {
            g_btn_st = HZB_HARDW; g_btn_n = 0u; g_btn_t0 = now; g_btn_next = now + HZ_BTN_PER;
        }
        return;
    }
    if (g_btn_st == HZB_HARDW) {
        if (g_btn_n < HZ_BTN_REL_CNT) {
            if ((int32_t)(now - g_btn_next) < 0) return;
            hz_btn_send(now, 0u);
            hz_send(now, 0u);
            g_btn_next = now + HZ_BTN_PER;
            g_btn_n++;
            return;
        }
        if (g_hz_car_hz == 0u) { g_btn_st = HZB_IDLE; g_btn_busy = false; g_btn_block = 0u; return; }
        if ((uint32_t)(now - g_btn_t0) < 600u) return;
        if (++g_btn_offtry < 12u) {
            g_btn_st = HZB_HARD; g_btn_n = 0u; g_btn_next = now; g_btn_t0 = now;
            return;
        }
        g_btn_block = 7u;                                   // 7 = 硬关也没关掉
        g_btn_st = HZB_IDLE; g_btn_busy = false;
        return;
    }
}"""))

# ── 11) 门全关 → 立刻停闪（核心修复）─────────────────────────────────────
MAIN.append((
"""    bool any_open = (g_hz_doors & 0x1Fu) != 0u;
    if (any_open) g_hz_closed_ms = now;
    else if ((uint32_t)(now - g_hz_closed_ms) >= HZ_REARM_MS) g_hz_armed = true;""",
"""    bool any_open = (g_hz_doors & 0x1Fu) != 0u;
    if (any_open) {
        g_hz_closed_ms = now;
        g_hz_was_open  = true;
    } else {
        if (g_hz_was_open) {                               // [v13.40] 门刚全关 → 立刻收手
            g_hz_was_open = false;
            hz_req_stop(1u);
        }
        if ((uint32_t)(now - g_hz_closed_ms) >= HZ_REARM_MS) g_hz_armed = true;
    }"""))

# ── 12) tr 实体：插在 fr_ec_get 之后 ─────────────────────────────────────
MAIN.append((
"""uint8_t  fr_ec_get(void)     { return g_fr_ec; }""",
"""uint8_t  fr_ec_get(void)     { return g_fr_ec; }

// ── [v13.40] 开后备箱：注入 0x3B3 byte0 bit1 ───────────────────────────────
static bool tr_send(uint32_t now) {
    CanFrame f;
    memset(&f, 0, sizeof(f));
    f.id  = TR_ID;
    f.ext = 0; f.req = 0; f.dlc = 8;
    bool fresh = g_tr_3b3_ok && (uint32_t)(now - g_tr_3b3_ms) <= 5000u;
    if (fresh) {
        memcpy(f.data, g_tr_3b3, 8);                    // 抄车当下真帧，其它状态位原样保留
    } else {                                            // 兜底：实车「后备箱关着」常态帧
        const uint8_t d[8] = {0x80u, 0x86u, 0x05u, 0x30u, 0x00u, 0x00u, 0xA8u, 0x80u};
        memcpy(f.data, d, 8);
    }
    f.data[0] = (uint8_t)(f.data[0] | 0x02u);
    if (!send_on_bus(g_tr_bus, f)) { g_tr_block = 6u; return false; }
    g_tr_tx++;
    return true;
}

static void tr_start(uint32_t now) {
    g_tr_active = true;
    g_tr_t0     = now;
    g_tr_next   = now;
    g_tr_tx     = 0u;
    g_tr_block  = 0u;
}

void tr_stop(void) { g_tr_active = false; }

static void tr_tick_gear(uint32_t now) {
    if (!g_tr_active) return;
    uint8_t l = g_tr_latch;
    if (l == 4u || l == 1u) {                           // 车已在开/已开 → 立刻收手
        tr_stop();
        g_tr_cnt++;
        return;
    }
    if ((uint32_t)(now - g_tr_t0) > TR_TIMEOUT_MS) { tr_stop(); g_tr_block = 3u; return; }
    if ((int32_t)(now - g_tr_next) < 0) return;
    if (!tr_send(now)) { tr_stop(); g_tr_block = 6u; return; }
    g_tr_next = now + TR_GAP_MS;
    if ((uint32_t)(now - g_tr_t0) >= TR_END_MS) { tr_stop(); g_tr_block = 3u; }
}

void tr_req(void) {
    if (g_tr_active) { tr_stop(); return; }              // 再点一次 = 取消
    if (!g_tr_3b3_ok) { g_tr_block = 4u; return; }       // 还没见过车发 0x3B3
    tr_start(millis());
}

uint8_t  tr_active_get(void) { return g_tr_active ? 1u : 0u; }
uint32_t tr_tx_get(void)     { return g_tr_tx; }
uint8_t  tr_block_get(void)  { return g_tr_block; }
uint8_t  tr_latch_get(void)  { return g_tr_latch; }
uint32_t tr_cnt_get(void)    { return g_tr_cnt; }"""))

# ── 13) loop 挂 tr_tick ────────────────────────────────────────────────────
MAIN.append((
"""    fr_tick(now);                              // [v13.38] 开前备箱（0x1F9）""",
"""    fr_tick(now);                              // [v13.38] 开前备箱（0x1F9）
    tr_tick_gear(now);                         // [v13.40] 开后备箱（0x3B3）"""))

WEB = []

WEB.append((
"""extern uint32_t fr_cnt_get(void);""",
"""extern uint32_t fr_cnt_get(void);
extern uint8_t  tr_active_get(void);                      // [v13.40]
extern uint32_t tr_tx_get(void);
extern uint8_t  tr_block_get(void);
extern uint8_t  tr_latch_get(void);
extern uint32_t tr_cnt_get(void);"""))

WEB.append((
"""    j += "\\"fr_cnt\\":";   j += (int)fr_cnt_get();     j += ',';""",
"""    j += "\\"fr_cnt\\":";   j += (int)fr_cnt_get();     j += ',';
    j += "\\"tr_act\\":";   j += (int)tr_active_get();  j += ',';
    j += "\\"tr_tx\\":";    j += (int)tr_tx_get();      j += ',';
    j += "\\"tr_bb\\":";    j += (int)tr_block_get();   j += ',';
    j += "\\"tr_latch\\":"; j += (int)tr_latch_get();   j += ',';
    j += "\\"tr_cnt\\":";   j += (int)tr_cnt_get();     j += ',';"""))

WEB.append((
"""    } else if (cmd.is("frunk")) {""",
"""    } else if (cmd.is("trunk")) {                       // [v13.40] 一键开后备箱
        extern void tr_req(void);
        tr_req();
    } else if (cmd.is("frunk")) {"""))


if __name__ == "__main__":
    locate()
    patch("main.cpp", MAIN)
    patch("web_dashboard.cpp", WEB)
    print("v13.40 patch applied ->", ROOT)
