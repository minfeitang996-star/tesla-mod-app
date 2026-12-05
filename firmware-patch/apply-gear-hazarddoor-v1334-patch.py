#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.34 四门双闪（对标 488 盒子的第 1 项「开门闪灯」）

现状（v13.33）：板子只会做两件事 —— 0x229 换挡、0x249 远光点射/上推取消。
              App v2.26 里那一整张「多功能（对标盒子）」的开关，板子一律不认识。

本版做第一件、也是最干净的一件：任一车门打开就闪双闪。

为什么这次能确定做成（2026-12-05 实车录帧 61.3s / 161,992 帧 / 2,644fps 实测）：

  1) 0x3F5 VCFRONT_lighting —— DLC=8，byte7 全程恒 0x00，没有 counter、没有校验，
     可以照着原帧改字节直接注入。这一条把以往所有「校验算不出来」的死路绕开了。

  2) 人按双闪时，车自己发的 0x3F5 的 byte0 是 0x1A / 0x15 两个值交替（约 360ms 一换）：
         0x1A = 0001 1010 → hazardLightRequest(bit4-7)=1，左请求(bit0-1)=2，右请求(bit2-3)=2
         0x15 = 0001 0101 → hazardLightRequest=1，左请求=1，右请求=1
     关掉双闪后回到 0x00。左转向只动低 2 位（0x02/0x01），右转向只动高 2 位（0x08/0x04）。
     同时 byte6 的左右转向状态位（turnSignalLeftStatus 50|2、RightStatus 52|2）跟着 2/1 变，
     且把这两个状态位换成一个已知值后，整帧与我们录到的原车帧逐字节一致 —— 说明这就是全部差异。

  3) 门锁状态在 0x102 / 0x103，10Hz，整段 613 帧都在：
         0x102：左前 pos14、左后 pos18
         0x103：右前 pos14、右后 pos18、后备箱 pos56
     每格 4 bit：1=OPENED 2=CLOSED 3=CLOSING 4=OPENING 5=AJAR
     实测主驾门 35.18s CLOSED→OPENING→35.77 OPENED；左后门 51.95s 同形；
     右门、后备箱全程 CLOSED —— 解码与手感完全对得上。

做法：
  · 抄车当下那一帧 0x3F5（保住自动大灯 / 示宽灯 / 亮度这些上下文），
    只把 byte0 换成双闪请求、byte6 的左右转向状态位换成同一相位，40Hz 连发。
    车自己只发 10.8Hz，必须比它快才盖得住。
  · 窗口到了补两帧「撤掉 hazard 请求」的原值收手，不让灯卡住。
  · 全部门关上满 3 秒才重新武装，避免门开着一直重复触发。

判据：App 里「开门双闪」打开后，随手开一扇门就闪，闪 8 秒（App 可调）自己停；
      板子回执 hz_tx 涨、hz_left 倒数、hz_doors 能看到是哪扇门开的。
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


MARK = "[v13.34]"

# ── 0) TX 白名单：0x3F5 要能过闸 ────────────────────────────────────────────
OLD_FWD = """bool gear_st_allow(uint32_t id);                              // [v13.30] 发送自测
bool gear_sg_allow(uint32_t id);                              // [v13.31] 双枪"""

NEW_FWD = """bool gear_st_allow(uint32_t id);                              // [v13.30] 发送自测
bool gear_sg_allow(uint32_t id);                              // [v13.31] 双枪
bool gear_hz_allow(uint32_t id);                              // [v13.34] 四门双闪 0x3F5"""

OLD_GATE = """        !gear_st_allow(frame.id) &&                           // [v13.30] 自测帧
        !gear_sg_allow(frame.id))                             // [v13.31] 双枪帧"""

NEW_GATE = """        !gear_st_allow(frame.id) &&                           // [v13.30] 自测帧
        !gear_hz_allow(frame.id) &&                           // [v13.34] 四门双闪帧
        !gear_sg_allow(frame.id))                             // [v13.31] 双枪帧"""

# ── 1) 状态位 + 前向声明（放在 mm_capture 之前，必须在 mm_capture 里能调用）──
OLD_CANCEL_FWD = """void        mm_flash_cancel(uint32_t now);                     // [v13.33] 上推立刻取消

static void mm_capture(const CanFrame *frame, CanBusId bus) {
    if (!frame) return;"""

NEW_CANCEL_FWD = """void        mm_flash_cancel(uint32_t now);                     // [v13.33] 上推立刻取消

// ── [v13.34] 四门双闪 ──────────────────────────────────────────────────────
// 依据 2026-12-05 实车录帧（61.3s / 161,992 帧 / 2,644fps）：
//   0x3F5 VCFRONT_lighting：DLC8，byte7 恒 0x00 —— 无 counter、无校验，可照原帧改字节注入。
//   人按双闪时车自己发的 byte0 = 0x1A / 0x15 交替（约 360ms 一换）：
//       0x1A → hazardLightRequest(bit4-7)=1、左请求=2、右请求=2
//       0x15 → hazardLightRequest=1、左请求=1、右请求=1
//   关掉后回 0x00；左转向只动低 2 位(0x02/0x01)，右转向只动高 2 位(0x08/0x04)。
//   门锁：0x102 左前 pos14 / 左后 pos18；0x103 右前 pos14 / 右后 pos18、后备箱 pos56，
//   每格 4bit：1=OPENED 2=CLOSED 3=CLOSING 4=OPENING 5=AJAR。
#define HZ_ID          0x3F5u
#define HZ_PERIOD_MS     25u        // 40Hz：车自己 10.8Hz，必须比它快才盖得住
#define HZ_PHASE_MS     360u        // 与车自己的双闪节拍一致
#define HZ_DEFAULT_S      8u
#define HZ_REARM_MS    3000u        // 全部门关够 3s 才重新武装
#define HZ_TTL_MS      5000u        // 底稿新鲜度

bool     g_hz_on    = false;
uint16_t g_hz_dur_s = HZ_DEFAULT_S;
uint32_t g_hz_tx    = 0;
uint32_t g_hz_trig  = 0;
uint8_t  g_hz_block = 0u;
static bool     g_hz_active   = false;
static uint8_t  g_hz_step     = 0u;      // 0=闪 1=收尾
static uint8_t  g_hz_tail     = 0u;
static uint32_t g_hz_end_ms   = 0;
static uint32_t g_hz_next_ms  = 0;
static uint32_t g_hz_phase_ms = 0;
static uint8_t  g_hz_phase    = 0u;      // 0 → 0x1A 相位，1 → 0x15 相位
static bool     g_hz_armed    = true;
static uint32_t g_hz_closed_ms = 0;
static uint8_t  g_hz_doors    = 0u;      // bit0 左前 bit1 左后 bit2 右前 bit3 右后 bit4 后备箱
static uint8_t  g_hz_3f5[8];
static bool     g_hz_3f5_ok   = false;
static uint32_t g_hz_3f5_ms   = 0;
static CanBusId g_hz_3f5_bus  = CAN_BUS_PRIMARY;
static uint8_t  g_hz_car_hz   = 0u;      // 车自己帧里 hazard 位

static void hz_capture(const CanFrame *frame, CanBusId bus);
static void hz_tick(uint32_t now);
static bool hz_send(uint32_t now, uint8_t on);

// 1=OPENED 4=OPENING 5=AJAR 都算「门是开的」（含开关过程中）
static bool hz_door_open(uint8_t v) { return v == 1u || v == 4u || v == 5u; }

bool gear_hz_allow(uint32_t id) { return id == HZ_ID && g_hz_active; }

static void mm_capture(const CanFrame *frame, CanBusId bus) {
    if (!frame) return;
    hz_capture(frame, bus);                    // [v13.34] 门状态与灯光底稿（只读）"""

# ── 2) 实体：门解码 / 组帧 / 状态机（放在 mm_flash_cancel 之后）────────────
OLD_TAIL = """    g_stalk_cool_ms = now + MM249_STALK_COOL_MS;
    g_flash_last   = 0u;                       // 页面上不再显示还在闪
}

static NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {"""

NEW_TAIL = """    g_stalk_cool_ms = now + MM249_STALK_COOL_MS;
    g_flash_last   = 0u;                       // 页面上不再显示还在闪
}

// ── [v13.34] 四门双闪：实体 ────────────────────────────────────────────────
static void hz_capture(const CanFrame *frame, CanBusId bus) {
    if (frame->id == 0x102u) {                             // 左侧门锁
        if (frame->dlc < 3) return;
        uint8_t lf = (uint8_t)((frame->data[1] >> 6) | ((frame->data[2] & 0x03u) << 2));
        uint8_t lr = (uint8_t)((frame->data[2] >> 2) & 0x0Fu);
        if (hz_door_open(lf)) g_hz_doors |= 0x01u; else g_hz_doors &= (uint8_t)~0x01u;
        if (hz_door_open(lr)) g_hz_doors |= 0x02u; else g_hz_doors &= (uint8_t)~0x02u;
    } else if (frame->id == 0x103u) {                      // 右侧门锁 + 后备箱
        if (frame->dlc < 3) return;
        uint8_t rf = (uint8_t)((frame->data[1] >> 6) | ((frame->data[2] & 0x03u) << 2));
        uint8_t rr = (uint8_t)((frame->data[2] >> 2) & 0x0Fu);
        if (hz_door_open(rf)) g_hz_doors |= 0x04u; else g_hz_doors &= (uint8_t)~0x04u;
        if (hz_door_open(rr)) g_hz_doors |= 0x08u; else g_hz_doors &= (uint8_t)~0x08u;
        if (frame->dlc >= 8) {
            if (hz_door_open((uint8_t)(frame->data[7] & 0x0Fu))) g_hz_doors |= 0x10u;
            else g_hz_doors &= (uint8_t)~0x10u;
        }
    } else if (frame->id == HZ_ID) {                       // 灯光底稿
        if (g_hz_active) return;                           // 正在发的时候别把自己的帧当底片
        if (frame->dlc < 8) return;
        memcpy(g_hz_3f5, frame->data, 8);
        g_hz_3f5_ok   = true;
        g_hz_3f5_ms   = millis();
        g_hz_3f5_bus  = bus;
        g_hz_car_hz   = (uint8_t)((frame->data[0] >> 4) & 0x0Fu);
    }
}

// on=1 发双闪请求；on=0 把请求撤掉（收尾用）
static bool hz_send(uint32_t now, uint8_t on) {
    CanFrame f = {};
    f.id = HZ_ID; f.ext = 0; f.req = 0; f.dlc = 8;
    bool fresh = g_hz_3f5_ok && (uint32_t)(now - g_hz_3f5_ms) <= HZ_TTL_MS;
    if (fresh) {
        memcpy(f.data, g_hz_3f5, 8);                       // 抄车当下的真帧，上下文全保住
    } else {                                               // 兜底：实车空闲帧 0022220884040000
        f.data[0] = 0x00u; f.data[1] = 0x22u; f.data[2] = 0x22u; f.data[3] = 0x08u;
        f.data[4] = 0x84u; f.data[5] = 0x04u; f.data[6] = 0x00u; f.data[7] = 0x00u;
        g_hz_block = 4u;
    }
    if (on) {
        uint8_t n = g_hz_phase ? 1u : 2u;                  // 0x15 相位=1，0x1A 相位=2
        f.data[0] = (uint8_t)(0x10u | (g_hz_phase ? 0x05u : 0x0Au));
        f.data[6] = (uint8_t)((f.data[6] & 0xC3u) | (uint8_t)(n << 2) | (uint8_t)(n << 4));
    } else {
        f.data[0] = (uint8_t)(f.data[0] & 0x0Fu);          // 撤掉 hazard 请求，保留转向低 4 位
        f.data[6] = (uint8_t)(f.data[6] & 0xC3u);          // 左右转向状态归零
    }
    if (!send_on_bus(g_hz_3f5_bus, f)) { g_hz_block = 5u; return false; }
    g_hz_tx++;
    if (on) g_hz_block = 0u;
    return true;
}

void hz_start(uint32_t now, uint32_t dur_ms) {
    if (dur_ms < 1000u)  dur_ms = 1000u;
    if (dur_ms > 60000u) dur_ms = 60000u;
    g_hz_armed    = false;
    g_hz_active   = true;
    g_hz_step     = 0u;
    g_hz_tail     = 0u;
    g_hz_phase    = 0u;
    g_hz_phase_ms = now;
    g_hz_end_ms   = now + dur_ms;
    g_hz_next_ms  = now;
    g_hz_block    = 0u;
    g_hz_trig++;
}

// 页面/App 的「立刻试一下」
void hz_force(uint32_t ms) { hz_start(millis(), ms); }

static void hz_tick(uint32_t now) {
    if (g_hz_active && g_hz_step) {                        // 收尾：撤请求，补两帧
        if ((int32_t)(now - g_hz_next_ms) >= 0) {
            hz_send(now, 0u);
            g_hz_next_ms = now + HZ_PERIOD_MS;
            if (++g_hz_tail >= 2u) { g_hz_active = false; g_hz_step = 0u; g_hz_tail = 0u; }
        }
        return;
    }
    bool any_open = (g_hz_doors & 0x1Fu) != 0u;
    if (any_open) g_hz_closed_ms = now;
    else if ((uint32_t)(now - g_hz_closed_ms) >= HZ_REARM_MS) g_hz_armed = true;

    if (!g_hz_on) return;

    if (g_hz_active) {
        uint8_t gate = mm_tx_gate_block();
        if (gate) { g_hz_block = gate; g_hz_active = false; return; }
        if ((int32_t)(now - g_hz_end_ms) >= 0) { g_hz_step = 1u; g_hz_tail = 0u; g_hz_next_ms = now; return; }
        if ((int32_t)(now - g_hz_next_ms) < 0) return;
        if ((uint32_t)(now - g_hz_phase_ms) >= HZ_PHASE_MS) {
            g_hz_phase ^= 1u;
            g_hz_phase_ms = now;
        }
        if (!hz_send(now, 1u)) { g_hz_active = false; return; }   // 发不出去就收手，不空转
        g_hz_next_ms = now + HZ_PERIOD_MS;
        return;
    }

    if (!g_hz_armed || !any_open) return;
    if (g_hz_car_hz != 0u) return;                         // 车自己已经在闪，不叠
    hz_start(now, (uint32_t)g_hz_dur_s * 1000u);
}

// ── 对账读口（页面 JSON 用）────────────────────────────────────────────────
bool     hz_active_get(void) { return g_hz_active; }
uint8_t  hz_doors_get(void)  { return g_hz_doors; }
uint8_t  hz_car_get(void)    { return g_hz_car_hz; }
uint32_t hz_left_s_get(void) {
    if (!g_hz_active || g_hz_step) return 0u;
    int32_t left = (int32_t)(g_hz_end_ms - millis());
    return left > 0 ? (uint32_t)left / 1000u : 0u;
}
uint32_t hz_age_ms(void) { return g_hz_3f5_ok ? (uint32_t)(millis() - g_hz_3f5_ms) : 0xFFFFFFFFu; }

// App 一次性下发：tf=1,hd=1,bf=0,bs=6,hb=0,fc=0,ff=0,fg=1,rf=0,rg=1,fh=0,fs=15,th=0,ts=15
// 本版只认 hd（开门双闪开关）和 hs（闪几秒）；其余键先收下不动作，等固件一条条接。
static int hz_cfg_int(const char *s, const char *key, int dflt) {
    size_t kl = strlen(key);
    for (const char *p = s; p && *p; ) {
        if (strncmp(p, key, kl) == 0 && p[kl] == '=') return (int)strtol(p + kl + 1, nullptr, 10);
        p = strchr(p, ',');
        if (p) p++;
    }
    return dflt;
}

void hz_cfg_apply(const char *s) {
    if (!s) return;
    g_hz_on = hz_cfg_int(s, "hd", g_hz_on ? 1 : 0) != 0;
    int sec = hz_cfg_int(s, "hs", (int)g_hz_dur_s);
    if (sec < 2)  sec = 2;
    if (sec > 60) sec = 60;
    g_hz_dur_s = (uint16_t)sec;
}

uint8_t  hz_on_get(void)    { return g_hz_on ? 1u : 0u; }
uint16_t hz_dur_get(void)   { return g_hz_dur_s; }

static NOINLINE void process_frame(CanBusId bus, const CanFrame &frame) {"""

# ── 3) loop 里挂上 tick ────────────────────────────────────────────────────
OLD_LOOP = """    mm_hb_tick(now);                           // [v13.17] 远光点射状态机"""

NEW_LOOP = """    mm_hb_tick(now);                           // [v13.17] 远光点射状态机
    hz_tick(now);                              // [v13.34] 四门双闪状态机"""

# ── 4) 状态 JSON ───────────────────────────────────────────────────────────
OLD_JSON = """                j += "\\"stalk_cancel\\":"; j += (int)g_stalk_cancel; j += ',';   // [v13.33]"""

NEW_JSON = """                j += "\\"stalk_cancel\\":"; j += (int)g_stalk_cancel; j += ',';   // [v13.33]
                // [v13.34] 四门双闪对账
                extern bool     g_hz_on;
                extern uint16_t g_hz_dur_s;
                extern uint32_t g_hz_tx;
                extern uint32_t g_hz_trig;
                extern uint8_t  g_hz_block;
                extern bool     hz_active_get(void);
                extern uint8_t  hz_doors_get(void);
                extern uint8_t  hz_car_get(void);
                extern uint32_t hz_left_s_get(void);
                extern uint32_t hz_age_ms(void);
                j += "\\"hz_on\\":";    j += g_hz_on ? 1 : 0;  j += ',';
                j += "\\"hz_sec\\":";   j += (int)g_hz_dur_s;  j += ',';
                j += "\\"hz_act\\":";   j += hz_active_get() ? 1 : 0; j += ',';
                j += "\\"hz_left\\":";  j += (int)hz_left_s_get(); j += ',';
                j += "\\"hz_tx\\":";    j += (int)g_hz_tx;     j += ',';
                j += "\\"hz_trig\\":";  j += (int)g_hz_trig;   j += ',';
                j += "\\"hz_block\\":"; j += (int)g_hz_block;  j += ',';
                j += "\\"hz_doors\\":"; j += (int)hz_doors_get(); j += ',';
                j += "\\"hz_car\\":";   j += (int)hz_car_get();   j += ',';
                j += "\\"hz_age\\":";   j += (int)hz_age_ms();    j += ',';"""

# ── 5) 指令：multicfg（App 全量开关）+ hz（立刻试一下）────────────────────
OLD_CMD = """    } else if (cmd.is("flash")) {"""

NEW_CMD = """    } else if (cmd.is("multicfg")) {
        // [v13.34] App 多功能开关一次性下发
        char cfg[224];
        if (cmd.string(cfg, sizeof(cfg))) {
            extern void hz_cfg_apply(const char *s);
            hz_cfg_apply(cfg);
            Serial.printf("[Web] multicfg: %s\\n", cfg);
        }
    } else if (cmd.is("hz")) {
        // [v13.34] 立刻试闪一下（毫秒；不带值默认 8 秒）
        int ms = 0;
        extern void hz_force(uint32_t ms);
        if (cmd.integer(&ms) && ms > 0) hz_force((uint32_t)ms);
        else hz_force(8000u);
    } else if (cmd.is("flash")) {"""


def main(base):
    main_cpp, web_cpp = locate(base)
    m = read(main_cpp)
    w = read(web_cpp)

    if MARK in m:
        print("v13.34 already applied, skip")
        return 0

    m = one(m, OLD_FWD, NEW_FWD, "main.cpp/tx-allow-decl")
    m = one(m, OLD_GATE, NEW_GATE, "main.cpp/tx-allow-gate")
    m = one(m, OLD_CANCEL_FWD, NEW_CANCEL_FWD, "main.cpp/state+capture")
    m = one(m, OLD_TAIL, NEW_TAIL, "main.cpp/impl")
    m = one(m, OLD_LOOP, NEW_LOOP, "main.cpp/loop")

    w = one(w, OLD_JSON, NEW_JSON, "web_dashboard.cpp/json")
    w = one(w, OLD_CMD, NEW_CMD, "web_dashboard.cpp/cmd")

    write(main_cpp, m)
    write(web_cpp, w)
    print("v13.34 patch OK: main.cpp + web_dashboard.cpp")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
