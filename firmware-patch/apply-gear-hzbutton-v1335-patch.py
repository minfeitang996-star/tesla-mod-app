#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.35 双闪改走「按钮按下」——让前灯也闪、节奏回到原厂

问题（v13.34 实车反馈）：开门双闪，后灯闪了，前灯不亮；而且节奏"滴滴滴"太快。

原因（2026-12-05 两份实车录帧逐帧核对，已定案）：
  1) 0x3F5 VCFRONT_lighting 是前车身控制器【自己报出来的灯状态】。
     我们 40Hz 注 hazardLightRequest，左右后灯控制器读这条广播 → 后灯亮；
     而前灯是前车身【自己点】的，它不读自己发的广播 → 前灯永远不亮。
     这跟接线无关，是报文性质决定的。
  2) "滴滴滴太快"：我们 40Hz（25ms）刷 hazard 请求，后灯控被高频重刷，
     视觉上成了频闪。真车是 10.8Hz 报状态、亮 360ms / 灭 360ms。

真正能让前灯亮的路（同一次录帧抓到的指纹）：
  0x3C2 VCLEFT_switchStatus 的 mux0 子帧，byte0 的 bit3 = hazardButtonPressed。
      0.023–36.909 常态帧  00 55 55 55 00 00 59 45
      1.611–1.909 按下帧  08 55 55 55 00 00 59 45   ← 连发 4 帧
      2.007       松手帧  00 55 55 55 00 00 59 45
  1.622 s（晚 11ms）0x3F5 的 hazard 就变 1，灯开始闪 —— 前机身就是听这条。
  这段 mux0 只有 3 种取值，byte7 恒 0x45、不随帧序递增，无 counter、无 CRC。

做法：
  · 首选路径：照抄车当下最新一帧 mux0，只把 bit3 置 1，按真人的节奏
    发 4 帧（100ms 一帧 = 按住 400ms），再发 2 帧松手。
    车认账（0x3F5 的 hazard 变 1）→ 交给车自己跑原厂双闪，前后一起亮、
    节奏天然 360/360，我们立刻收手不再发任何帧。
  · 到点了要关：双闪是"按一下开、再按一下关"的锁存，所以结束时要再按一次，
    按完读 hazard 确认关掉了；关不掉最多重试 3 次。
  · 兜底路径：车不认按钮（600ms 内 hazard 仍是 0）→ 退回 v13.34 的 0x3F5 注入，
    但节奏改成 亮 330ms / 灭 300ms（比真车稍快一点，按要求），
    发帧频率从 40Hz 降到 12Hz（83ms），不再刷成频闪。
  · 一次上电只试一次按钮路径，失败了本周期内不再重试，直接走兜底。

另外补上：
  · 门把手长拉：0x102 的 bit10 = 主驾前把手、bit11 = 左后把手，
    拉住的时长可读（实测可读到 4.36s / 5.96s，上一份录帧 7.9s / 8.16s），
    按 App 设的秒数（默认 15s）判长拉，只做判定 + 计数 + 上报，
    真正的"开前备箱 / 开后备箱"命令帧还没录到，等命令到了再接。
  · 0x3F5 底片在按钮路径接管期间不再刷新，避免把带 hazard 的帧当底片。

新增指令：
  hzb            —— 只走按钮路径试闪（验证前后是否一起亮）
  multicfg       —— 扩展认 fh/fs/th/ts/hd/hs
新增回执：
  hz_path (0=没走 1=按钮 2=注入)  hz_btn_tx  hz_3c2_age  hz_block 新码 7/8
  fh/fs/th/ts  fh_hold/th_hold  fh_cnt/th_cnt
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
        raise SystemExit("anchor hit %d times (expect 1): %r @ %s" % (n, old[:90], path))
    return text.replace(old, new, 1)


def locate(base):
    for c in (base, os.path.join(base, "esp32", ".firmware")):
        m = os.path.join(c, "main.cpp")
        w = os.path.join(c, "web_dashboard.cpp")
        if os.path.isfile(m) and os.path.isfile(w):
            return m, w
    raise SystemExit("main.cpp / web_dashboard.cpp not found under %r" % base)


MARK = "[v13.35]"

# ── 1) 节拍与按钮相关宏：插在 v13.34 的 TTL 之后 ────────────────────────────
OLD_MACRO = """#define HZ_TTL_MS      5000u        // 底稿新鲜度"""

NEW_MACRO = """#define HZ_TTL_MS      5000u        // 底稿新鲜度
// ── [v13.35] 双闪改走「按钮按下」，让前灯也亮 ──────────────────────────────
// 0x3C2 mux0 的 byte0 bit3 = hazardButtonPressed。真人按一次：连发 4 帧(100ms 一帧)、
// 松手 2 帧，总按住约 400ms；车在 11ms 后就自己起来闪了。
// 这段 mux0 只有 3 种取值，byte7 恒 0x45 不递增 —— 无 counter、无 CRC，可照帧改位。
#define HZ_BTN_ID       0x3C2u
#define HZ_BTN_PER     100u         // 与车自己 0x3C2 同频
#define HZ_BTN_CNT       3u         // 按住 3 帧 = 300ms（真人 396ms；帧越少越不易与车自身 0x3C2 撞车）
#define HZ_BTN_REL_CNT   2u         // 松手 2 帧
#define HZ_BTN_VERIFY_MS 600u       // 按下后等车认账的窗口
#define HZ_BTN_OFFTRIES  3u         // 关不掉最多重按几次
#define HZ_PHASE_ON_MS  330u        // 兜底路径：亮 330ms（真车 360，按要求稍快）
#define HZ_PHASE_OFF_MS 300u        // 兜底路径：灭 300ms"""

# ── 2) 状态位：插在 g_hz_car_hz 之后 ────────────────────────────────────────
OLD_STATE = """static uint8_t  g_hz_car_hz   = 0u;      // 车自己帧里 hazard 位

static void hz_capture(const CanFrame *frame, CanBusId bus);"""

NEW_STATE = """static uint8_t  g_hz_car_hz   = 0u;      // 车自己帧里 hazard 位
// ── [v13.35] 按钮路径 ──────────────────────────────────────────────────────
enum { HZB_IDLE = 0, HZB_PRESS, HZB_REL, HZB_WAIT, HZB_RUN, HZB_OFF, HZB_OFFW, HZB_FAIL };
static uint8_t  g_btn_st      = HZB_IDLE;
static uint8_t  g_btn_n       = 0u;
static uint32_t g_btn_next    = 0;
static uint32_t g_btn_t0      = 0;
static uint32_t g_btn_end     = 0;
static uint8_t  g_btn_offtry  = 0u;
static bool     g_btn_busy    = false;
static bool     g_btn_use     = true;    // 本次上电还愿不愿意走按钮路径
static uint8_t  g_btn_path    = 0u;      // 0=没走 1=按钮接管 2=退回注入
static uint32_t g_btn_tx      = 0;
static uint8_t  g_btn_block   = 0u;
static uint8_t  g_btn_3c2[8];
static bool     g_btn_3c2_ok  = false;
static uint32_t g_btn_3c2_ms  = 0;
static CanBusId g_btn_bus     = CAN_BUS_PRIMARY;
static uint32_t g_btn_guard_ms = 0;      // 自发帧回流窗口：别让它污染换挡回显
static uint32_t g_btn_zero_ms  = 0;      // 车自己停闪的去抖计时
// ── [v13.35] 门把手长拉 ────────────────────────────────────────────────────
bool     g_fh_on   = false;              // App：主驾把手长拉开前备箱
bool     g_th_on   = false;              // App：左后把手长拉开后备箱
uint16_t g_fs_s    = 15u;                // 长拉秒数（前）
uint16_t g_ts_s    = 15u;                // 长拉秒数（后）
static uint8_t  g_fh_raw  = 0u;          // 0x102 bit10
static uint8_t  g_th_raw  = 0u;          // 0x102 bit11
static uint32_t g_fh_t0   = 0;
static uint32_t g_th_t0   = 0;
static uint32_t g_fh_ms   = 0;
static uint32_t g_th_ms   = 0;
static bool     g_fh_hot  = false;
static bool     g_th_hot  = false;
static uint32_t g_fh_cnt  = 0;
static uint32_t g_th_cnt  = 0;

static void hz_capture(const CanFrame *frame, CanBusId bus);"""

# ── 3) 白名单：0x3C2 也要能过闸 ────────────────────────────────────────────
OLD_ALLOW = """bool gear_hz_allow(uint32_t id) { return id == HZ_ID && g_hz_active; }"""

NEW_ALLOW = """bool gear_hz_allow(uint32_t id) {
    if (id == HZ_BTN_ID) {                                 // [v13.35] 双闪按钮帧
        return g_btn_st == HZB_PRESS || g_btn_st == HZB_REL ||
               g_btn_st == HZB_OFF   || g_btn_st == HZB_OFFW;
    }
    return id == HZ_ID && g_hz_active;
}"""

# ── 4) 捕获：0x102 里抓把手位；新增 0x3C2 底片；0x3F5 读口与底片分开 ──────
OLD_CAP102 = """        if (hz_door_open(lf)) g_hz_doors |= 0x01u; else g_hz_doors &= (uint8_t)~0x01u;
        if (hz_door_open(lr)) g_hz_doors |= 0x02u; else g_hz_doors &= (uint8_t)~0x02u;"""

NEW_CAP102 = """        if (hz_door_open(lf)) g_hz_doors |= 0x01u; else g_hz_doors &= (uint8_t)~0x01u;
        if (hz_door_open(lr)) g_hz_doors |= 0x02u; else g_hz_doors &= (uint8_t)~0x02u;
        // [v13.35] 把手拉住位：bit10 = 主驾前把手，bit11 = 左后把手
        g_fh_raw = (uint8_t)((frame->data[1] >> 2) & 0x01u);
        g_th_raw = (uint8_t)((frame->data[1] >> 3) & 0x01u);"""

OLD_CAP3F5 = """    } else if (frame->id == HZ_ID) {                       // 灯光底稿
        if (g_hz_active) return;                           // 正在发的时候别把自己的帧当底片
        if (frame->dlc < 8) return;
        memcpy(g_hz_3f5, frame->data, 8);
        g_hz_3f5_ok   = true;
        g_hz_3f5_ms   = millis();
        g_hz_3f5_bus  = bus;
        g_hz_car_hz   = (uint8_t)((frame->data[0] >> 4) & 0x0Fu);
    }"""

NEW_CAP3F5 = """    } else if (frame->id == HZ_ID) {                       // 灯光底稿
        if (frame->dlc < 8) return;
        // [v13.35] 车的 hazard 位永远读（按钮路径要靠它判断认不认账）
        g_hz_car_hz = (uint8_t)((frame->data[0] >> 4) & 0x0Fu);
        if (g_hz_active || g_btn_st == HZB_RUN) return;    // 发的时候/车自己在闪，别当底片
        memcpy(g_hz_3f5, frame->data, 8);
        g_hz_3f5_ok   = true;
        g_hz_3f5_ms   = millis();
        g_hz_3f5_bus  = bus;
    } else if (frame->id == HZ_BTN_ID) {                   // [v13.35] 双闪按钮底片
        if (frame->dlc < 8) return;
        if ((frame->data[0] & 0x03u) != 0u) return;        // 只抄 mux0 子帧
        if ((frame->data[0] & 0x08u) != 0u) return;        // 车自己在按，别抄
        memcpy(g_btn_3c2, frame->data, 8);
        g_btn_3c2_ok  = true;
        g_btn_3c2_ms  = millis();
        g_btn_bus     = bus;
    }"""

# ── 5) 相位改成不对称（亮 330 / 灭 300）────────────────────────────────────
OLD_PHASE = """        if ((uint32_t)(now - g_hz_phase_ms) >= HZ_PHASE_MS) {
            g_hz_phase ^= 1u;
            g_hz_phase_ms = now;
        }"""

NEW_PHASE = """        uint32_t span = g_hz_phase ? HZ_PHASE_OFF_MS : HZ_PHASE_ON_MS;   // [v13.35] 亮暗不等
        if ((uint32_t)(now - g_hz_phase_ms) >= span) {
            g_hz_phase ^= 1u;
            g_hz_phase_ms = now;
        }"""

# ── 6) 发帧频率 40Hz → 12Hz ────────────────────────────────────────────────
OLD_PERIOD = """#define HZ_PERIOD_MS     25u        // 40Hz：车自己 10.8Hz，必须比它快才盖得住"""

NEW_PERIOD = """#define HZ_PERIOD_MS     83u        // [v13.35] 12Hz：与车自己 10.8Hz 同档，不再刷成频闪"""

# ── 7) 按钮实体 + 状态机 + 把手判定：插在 hz_send 之前 ─────────────────────
OLD_SEND = """// on=1 发双闪请求；on=0 把请求撤掉（收尾用）
static bool hz_send(uint32_t now, uint8_t on) {"""

NEW_SEND = """// ── [v13.35] 按钮路径：抄真人按双闪的时序，让前车身自己跑原厂双闪 ──────────
// down=1 按住（bit3 置 1）；down=0 松手
static bool hz_btn_send(uint32_t now, uint8_t down) {
    CanFrame f = {};
    f.id = HZ_BTN_ID; f.ext = 0; f.req = 0; f.dlc = 8;
    bool fresh = g_btn_3c2_ok && (uint32_t)(now - g_btn_3c2_ms) <= HZ_TTL_MS;
    if (fresh) {
        memcpy(f.data, g_btn_3c2, 8);                      // 抄车当下的 mux0，其余开关状态原样保留
    } else {                                               // 兜底：实车 mux0 常态帧
        f.data[0] = 0x00u; f.data[1] = 0x55u; f.data[2] = 0x55u; f.data[3] = 0x55u;
        f.data[4] = 0x00u; f.data[5] = 0x00u; f.data[6] = 0x55u; f.data[7] = 0x45u;
        g_btn_block = 9u;
    }
    if (down) f.data[0] = (uint8_t)(f.data[0] | 0x08u);
    else      f.data[0] = (uint8_t)(f.data[0] & (uint8_t)~0x08u);
    if (!send_on_bus(g_btn_bus, f)) { g_btn_block = 6u; return false; }
    g_btn_tx++;
    g_btn_guard_ms = now;                                  // 标记：接下来 10ms 内回流的 0x3C2 是我们的
    return true;
}

// ── [v13.35] 门把手长拉：只判定 + 计数，开前备箱/后备箱的执行等命令帧 ──────
static void hz_handle_tick(uint32_t now) {
    if (g_fh_raw) {
        if (g_fh_t0 == 0u) g_fh_t0 = now;
        g_fh_ms = (uint32_t)(now - g_fh_t0);
        if (g_fh_on && !g_fh_hot && g_fh_ms >= (uint32_t)g_fs_s * 1000u) {
            g_fh_hot = true;
            g_fh_cnt++;                                    // 只记数：开前备箱的命令帧还没录到
        }
    } else {
        g_fh_t0 = 0u; g_fh_ms = 0u; g_fh_hot = false;
    }
    if (g_th_raw) {
        if (g_th_t0 == 0u) g_th_t0 = now;
        g_th_ms = (uint32_t)(now - g_th_t0);
        if (g_th_on && !g_th_hot && g_th_ms >= (uint32_t)g_ts_s * 1000u) {
            g_th_hot = true;
            g_th_cnt++;                                    // 只记数：开后备箱的命令帧还没录到
        }
    } else {
        g_th_t0 = 0u; g_th_ms = 0u; g_th_hot = false;
    }
}

// ── [v13.35] 按钮状态机 ────────────────────────────────────────────────────
void hz_btn_start(uint32_t dur_ms) {
    if (dur_ms < 1000u)  dur_ms = 1000u;
    if (dur_ms > 60000u) dur_ms = 60000u;
    g_hz_dur_s  = (uint16_t)((dur_ms + 999u) / 1000u);
    g_hz_armed  = false;
    g_btn_use   = true;
    g_btn_busy  = true;
    g_btn_st    = HZB_PRESS;
    g_btn_n     = 0u;
    g_btn_next  = millis();
    g_btn_t0    = millis();
    g_btn_path  = 0u;
    g_btn_block = 0u;
    g_btn_zero_ms = 0u;
    g_hz_trig++;
}

static void hz_btn_tick(uint32_t now) {
    if (g_btn_st == HZB_IDLE || g_btn_st == HZB_FAIL) return;

    if (g_btn_st == HZB_PRESS) {
        if ((int32_t)(now - g_btn_next) < 0) return;
        if (!hz_btn_send(now, 1u)) { g_btn_block = 6u; g_btn_st = HZB_FAIL; return; }
        g_btn_next = now + HZ_BTN_PER;
        if (++g_btn_n >= HZ_BTN_CNT) { g_btn_st = HZB_REL; g_btn_n = 0u; }
        return;
    }
    if (g_btn_st == HZB_REL) {
        if ((int32_t)(now - g_btn_next) < 0) return;
        hz_btn_send(now, 0u);
        g_btn_next = now + HZ_BTN_PER;
        if (++g_btn_n >= HZ_BTN_REL_CNT) { g_btn_st = HZB_WAIT; g_btn_t0 = now; }
        return;
    }
    if (g_btn_st == HZB_WAIT) {
        if (g_hz_car_hz != 0u) {                           // 车认账了 → 交给它自己跑
            g_btn_st   = HZB_RUN;
            g_btn_end  = now + (uint32_t)g_hz_dur_s * 1000u;
            g_btn_path = 1u;
            g_btn_block = 0u;
            return;
        }
        if ((uint32_t)(now - g_btn_t0) >= HZ_BTN_VERIFY_MS) {
            g_btn_st   = HZB_FAIL;                         // 不认 → 退回注入
            g_btn_path = 2u;
            g_btn_use  = false;
            g_btn_block = 3u;
        }
        return;
    }
    if (g_btn_st == HZB_RUN) {
        if (g_hz_car_hz == 0u) {                           // 车不闪了？先怀疑丢帧，连续 800ms 才算被关
            if (g_btn_zero_ms == 0u) g_btn_zero_ms = now;
            if ((uint32_t)(now - g_btn_zero_ms) >= 800u) { // 用户自己关了 → 收工，绝不再按
                g_btn_st = HZB_IDLE; g_btn_busy = false; g_btn_zero_ms = 0u;
            }
            return;
        }
        g_btn_zero_ms = 0u;
        if ((int32_t)(now - g_btn_end) >= 0) {              // 到点了，再按一下关掉
            uint8_t gate = mm_tx_gate_block();
            if (gate) { g_btn_block = gate; return; }       // 门锁着关不了：保留状态等解锁，别丢
            g_btn_st = HZB_OFF; g_btn_n = 0u; g_btn_next = now;
            g_btn_t0 = now; g_btn_offtry = 0u;
        }
        return;
    }
    if (g_btn_st == HZB_OFF) {
        if ((int32_t)(now - g_btn_next) < 0) return;
        if (!hz_btn_send(now, 1u)) { g_btn_block = 6u; g_btn_st = HZB_FAIL; return; }
        g_btn_next = now + HZ_BTN_PER;
        if (++g_btn_n >= HZ_BTN_CNT) {
            g_btn_st = HZB_OFFW; g_btn_n = 0u; g_btn_t0 = now; g_btn_next = now + HZ_BTN_PER;
        }
        return;
    }
    if (g_btn_st == HZB_OFFW) {
        if (g_btn_n < HZ_BTN_REL_CNT) {                    // 先松手
            if ((int32_t)(now - g_btn_next) < 0) return;
            hz_btn_send(now, 0u);
            g_btn_next = now + HZ_BTN_PER;
            g_btn_n++;
            return;
        }
        if (g_hz_car_hz == 0u) {                            // 确认关掉了
            g_btn_st = HZB_IDLE; g_btn_busy = false; g_btn_block = 0u; return;
        }
        if ((uint32_t)(now - g_btn_t0) < HZ_BTN_VERIFY_MS) return;   // 再等等
        if (++g_btn_offtry < HZ_BTN_OFFTRIES) {             // 没关掉，再按一次
            g_btn_st = HZB_OFF; g_btn_n = 0u; g_btn_next = now; g_btn_t0 = now;
            return;
        }
        g_btn_block = 5u;                                   // 5 = 按了几次都没关掉
        g_btn_st = HZB_IDLE; g_btn_busy = false;
        return;
    }
}

void hz_btn_tick_pub(uint32_t now) {
    hz_handle_tick(now);
    hz_btn_tick(now);
    if (g_btn_st == HZB_FAIL) {              // 任何失败都收敛：放弃按钮路径，交给注入兜底
        if (g_btn_path == 0u) g_btn_path = 2u;
        g_btn_use  = false;                  // 本次上电不再反复按按钮
        g_btn_st   = HZB_IDLE;
        g_btn_busy = false;
    }
}

// on=1 发双闪请求；on=0 把请求撤掉（收尾用）
static bool hz_send(uint32_t now, uint8_t on) {"""

# ── 8) 主 tick：按钮路径优先，失败了才走注入 ───────────────────────────────
OLD_START = """    if (!g_hz_armed || !any_open) return;
    if (g_hz_car_hz != 0u) return;                         // 车自己已经在闪，不叠
    hz_start(now, (uint32_t)g_hz_dur_s * 1000u);"""

NEW_START = """    if (!g_hz_armed || !any_open) return;
    if (g_hz_car_hz != 0u) return;                         // 车自己已经在闪，不叠
    if (g_btn_busy) return;                                // [v13.35] 按钮路径在处理
    if (g_btn_use) {                                       // [v13.35] 先试按钮路径
        g_btn_busy  = true;
        g_btn_st    = HZB_PRESS;
        g_btn_n     = 0u;
        g_btn_next  = now;
        g_btn_path  = 0u;
        g_btn_block = 0u;
        g_btn_zero_ms = 0u;
        g_hz_armed  = false;
        g_hz_trig++;
        return;
    }
    hz_start(now, (uint32_t)g_hz_dur_s * 1000u);"""

# ── 9) loop 挂 tick ────────────────────────────────────────────────────────
OLD_LOOP2 = """    hz_tick(now);                              // [v13.34] 四门双闪状态机"""

NEW_LOOP2 = """    hz_tick(now);                              // [v13.34] 四门双闪状态机
    hz_btn_tick_pub(now);                      // [v13.35] 按钮路径 + 把手长拉"""

# ── 10) 读口 + 配置扩展：放在 hz_dur_get 之后 ──────────────────────────────
OLD_GET = """uint8_t  hz_on_get(void)    { return g_hz_on ? 1u : 0u; }
uint16_t hz_dur_get(void)   { return g_hz_dur_s; }"""

NEW_GET = """uint8_t  hz_on_get(void)    { return g_hz_on ? 1u : 0u; }
uint16_t hz_dur_get(void)   { return g_hz_dur_s; }

// ── [v13.35] 追加读口 ──────────────────────────────────────────────────────
uint8_t  hz_btn_path_get(void) { return g_btn_path; }
uint32_t hz_btn_tx_get(void)   { return g_btn_tx; }
uint8_t  hz_btn_block_get(void){ return g_btn_block; }
uint32_t hz_3c2_age(void)      { return g_btn_3c2_ok ? (uint32_t)(millis() - g_btn_3c2_ms) : 0xFFFFFFFFu; }
uint32_t hz_fh_hold(void)      { return g_fh_ms; }
uint32_t hz_th_hold(void)      { return g_th_ms; }
uint32_t hz_fh_cnt_get(void)   { return g_fh_cnt; }
uint32_t hz_th_cnt_get(void)   { return g_th_cnt; }"""

OLD_CFG = """void hz_cfg_apply(const char *s) {
    if (!s) return;
    g_hz_on = hz_cfg_int(s, "hd", g_hz_on ? 1 : 0) != 0;
    int sec = hz_cfg_int(s, "hs", (int)g_hz_dur_s);
    if (sec < 2)  sec = 2;
    if (sec > 60) sec = 60;
    g_hz_dur_s = (uint16_t)sec;
}"""

NEW_CFG = """void hz_cfg_apply(const char *s) {
    if (!s) return;
    g_hz_on = hz_cfg_int(s, "hd", g_hz_on ? 1 : 0) != 0;
    int sec = hz_cfg_int(s, "hs", (int)g_hz_dur_s);
    if (sec < 2)  sec = 2;
    if (sec > 60) sec = 60;
    g_hz_dur_s = (uint16_t)sec;
    // [v13.35] 门把手长拉
    g_fh_on = hz_cfg_int(s, "fh", g_fh_on ? 1 : 0) != 0;
    g_th_on = hz_cfg_int(s, "th", g_th_on ? 1 : 0) != 0;
    int fs = hz_cfg_int(s, "fs", (int)g_fs_s);
    int ts = hz_cfg_int(s, "ts", (int)g_ts_s);
    if (fs < 3)  fs = 3;
    if (fs > 60) fs = 60;
    if (ts < 3)  ts = 3;
    if (ts > 60) ts = 60;
    g_fs_s = (uint16_t)fs;
    g_ts_s = (uint16_t)ts;
}"""

# ── 11) 页面 JSON 追加 ─────────────────────────────────────────────────────
OLD_JSON = """                j += "\\"hz_age\\":";   j += (int)hz_age_ms();    j += ',';"""

NEW_JSON = """                j += "\\"hz_age\\":";   j += (int)hz_age_ms();    j += ',';
                // [v13.35] 按钮路径 + 把手长拉
                extern bool     g_fh_on;
                extern bool     g_th_on;
                extern uint16_t g_fs_s;
                extern uint16_t g_ts_s;
                extern uint8_t  hz_btn_path_get(void);
                extern uint32_t hz_btn_tx_get(void);
                extern uint8_t  hz_btn_block_get(void);
                extern uint32_t hz_3c2_age(void);
                extern uint32_t hz_fh_hold(void);
                extern uint32_t hz_th_hold(void);
                extern uint32_t hz_fh_cnt_get(void);
                extern uint32_t hz_th_cnt_get(void);
                j += "\\"hz_path\\":";  j += (int)hz_btn_path_get(); j += ',';
                j += "\\"hz_btntx\\":"; j += (int)hz_btn_tx_get();   j += ',';
                j += "\\"hz_bb\\":";    j += (int)hz_btn_block_get(); j += ',';
                j += "\\"hz_3c2\\":";   j += (int)hz_3c2_age();      j += ',';
                j += "\\"fh\\":";       j += g_fh_on ? 1 : 0;       j += ',';
                j += "\\"fs\\":";       j += (int)g_fs_s;           j += ',';
                j += "\\"fh_hold\\":";  j += (int)hz_fh_hold();     j += ',';
                j += "\\"fh_cnt\\":";   j += (int)hz_fh_cnt_get();  j += ',';
                j += "\\"th\\":";       j += g_th_on ? 1 : 0;       j += ',';
                j += "\\"ts\\":";       j += (int)g_ts_s;           j += ',';
                j += "\\"th_hold\\":";  j += (int)hz_th_hold();     j += ',';
                j += "\\"th_cnt\\":";   j += (int)hz_th_cnt_get();  j += ',';"""

# ── 12) 指令 hzb ───────────────────────────────────────────────────────────
OLD_CMD2 = """    } else if (cmd.is("flash")) {"""

NEW_CMD2 = """    } else if (cmd.is("hzb")) {
        // [v13.35] 只走按钮路径试闪（验证前灯是否一起亮）
        int ms = 0;
        extern void hz_btn_start(uint32_t dur_ms);
        if (cmd.integer(&ms) && ms > 0) hz_btn_start((uint32_t)ms);
        else hz_btn_start(8000u);
    } else if (cmd.is("flash")) {"""

# ── 13) （占位）────────────────────────────────────────────────────────────
OLD_HELP = """"""

NEW_HELP = """"""


# ── 14) 换挡守卫：伪造的 0x3C2 不许进换挡回显/抢空档 ──────────────────────
OLD_GEAR_SCR = """    if (frame->id == CAN_ID_VCLEFT_SWITCH) {
        if (frame->dlc < 4) return;
        if ((frame->data[0] & 0x03u) != 0u) return;"""

NEW_GEAR_SCR = """    if (frame->id == CAN_ID_VCLEFT_SWITCH) {
        if (frame->dlc < 4) return;
        if ((frame->data[0] & 0x03u) != 0u) return;
        // [v13.35] 双闪按钮伪造帧会回流：10ms 内的一律不当真车帧，免得误触换挡回显/抢空档
        if ((uint32_t)(millis() - g_btn_guard_ms) < 10u) return;"""


def main(base):
    main_cpp, web_cpp = locate(base)
    m = read(main_cpp)
    w = read(web_cpp)

    if MARK in m:
        print("v13.35 already applied, skip")
        return 0

    if "[v13.34]" not in m:
        raise SystemExit("v13.35 needs v13.34 applied first (main.cpp)")

    m = one(m, OLD_MACRO, NEW_MACRO, "main.cpp/macro")
    m = one(m, OLD_PERIOD, NEW_PERIOD, "main.cpp/period")
    m = one(m, OLD_STATE, NEW_STATE, "main.cpp/state")
    m = one(m, OLD_ALLOW, NEW_ALLOW, "main.cpp/allow")
    m = one(m, OLD_CAP102, NEW_CAP102, "main.cpp/cap102")
    m = one(m, OLD_CAP3F5, NEW_CAP3F5, "main.cpp/cap3f5")
    m = one(m, OLD_PHASE, NEW_PHASE, "main.cpp/phase")
    m = one(m, OLD_SEND, NEW_SEND, "main.cpp/btn+handle")
    m = one(m, OLD_START, NEW_START, "main.cpp/tick-start")
    m = one(m, OLD_LOOP2, NEW_LOOP2, "main.cpp/loop")
    m = one(m, OLD_GET, NEW_GET, "main.cpp/getters")
    m = one(m, OLD_CFG, NEW_CFG, "main.cpp/cfg")
    m = one(m, OLD_GEAR_SCR, NEW_GEAR_SCR, "main.cpp/gear-guard")

    w = one(w, OLD_JSON, NEW_JSON, "web_dashboard.cpp/json")
    w = one(w, OLD_CMD2, NEW_CMD2, "web_dashboard.cpp/cmd")

    write(main_cpp, m)
    write(web_cpp, w)
    print("v13.35 patch OK: main.cpp + web_dashboard.cpp")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
