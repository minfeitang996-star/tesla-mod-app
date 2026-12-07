#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.55：雾灯改走「命令通道」0x3F5 / 0x3F6，并且持续持有

依据 12-06 12:41 那份 25.5 秒录帧 tesla_can_20261206_124021.dump.txt，
以后雾位 0x3E2 byte3 bit2 的上升沿为准做毫秒对齐（9.40~10.45s）：

    9.465  0x3F5 byte4 = 84                灭
    9.481  0x3F5 byte4 = C4   ← 第一个翻（开灯），和 0x3E3 同刻、比 0x3E2 早 7ms
    9.481  0x3F6 byte1 = 50  byte2 = 01、0x3E3 byte1 = 01
    9.488  0x3E2 byte3 = 05
    9.566 / 9.665 / 9.766 / 9.868 / 9.967 / 10.066
           0x3F5 每 99ms 广播一次，每次都是 C4      ← 命令是「持续持有」不是「戳一下」
   10.376  0x3E3 / 0x3E2 先回灭
   10.382  0x3F5 回 84、0x3F6 回 00（晚 6ms）

结论：3F5 / 3F6 是命令侧（上游灯光状态），3E3 / 3E2 只是显示侧。
v13.42 ~ v13.54 五版只改 3E3 / 3E2，所以「屏幕图标会闪、灯泡一帧没亮」，
前雾灯连图标都出不来（3E3 那条位它不认）。

本版做法：
  1. 车每来一帧真 0x3F5，抄下来，2~60ms 后写一版 byte4 |= 0x40（前雾灯位）；
     车 99ms 一帧，我们跟一帧，等于整段亮灯期间 3F5 一直持 C4。
  2. 车每来一帧真 0x3F6，抄下来，2~120ms 后写一版 byte1 |= 0x50、byte2 |= 0x01。
  3. 自己写出去的命令帧会回环回来，12ms 内的不当底片（否则越写越偏）。
  4. 灭灯就停手，不发任何东西，让车自己那帧把位带回去（录帧里车本来就是自己回 84）。
  5. 3E3 / 3E2 的成对置位保持不变，屏幕图标和灯泡同步。
其余功能（换挡、双闪、门把手、远光快闪、AP 免打扰、急刹）一律不动。
"""
import os
import sys

ROOT = None


def locate():
    global ROOT
    base = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for cand in (os.path.join(base, "esp32", ".firmware"), base,
                 os.path.join(base, "firmware", "esp32", ".firmware")):
        if os.path.isfile(os.path.join(cand, "main.cpp")):
            ROOT = cand
            return
    raise SystemExit("main.cpp not found under %s" % base)


def patch(fn, pairs):
    p = os.path.join(ROOT, fn)
    s = open(p, encoding="utf-8").read()
    for i, (old, new) in enumerate(pairs):
        n = s.count(old)
        if n != 1:
            raise SystemExit("[%s] anchor %d matched %d:\n%s" % (fn, i, n, old[:200]))
        s = s.replace(old, new, 1)
    open(p, "w", encoding="utf-8", newline="\n").write(s)
    print("patched %s (%d)" % (fn, len(pairs)))


MAIN = []

# ── 1. 命令通道的底片与计数：接在 v13.54 的保持期变量后面 ──────────────────
MAIN.append((
"""static uint32_t g_fog_hold_ms[2]   = {0u, 0u};         // 保持期，期内不重复发
""",
"""static uint32_t g_fog_hold_ms[2]   = {0u, 0u};         // 保持期，期内不重复发

// ── [v13.55] 雾灯「命令通道」：0x3F5 / 0x3F6 ───────────────────────────────
// 12-06 12:41 录帧毫秒对齐（以后雾位 0x3E2 byte3 bit2 的上升沿为准）：
//   9.465  0x3F5 byte4 = 84            灭
//   9.481  0x3F5 byte4 = C4  ← 第一个翻（开），和 0x3E3 同刻、比 0x3E2 早 7ms
//   9.481  0x3F6 byte1 50 byte2 01、0x3E3 byte1 01
//   9.488  0x3E2 byte3 05
//   9.566 9.665 9.766 9.868 9.967 10.066  0x3F5 每 99ms 一次、每次都是 C4
//  10.376  3E3/3E2 先回灭；10.382 0x3F5 回 84、0x3F6 回 00（晚 6ms）
// 命令侧是 3F5/3F6，而且必须持续持有；3E3/3E2 只是显示侧。
// 前五版只改 3E3/3E2 —— 屏幕图标动、灯泡不动，根子就在这。
static uint8_t  g_fcmd_3f5[8]  = {};
static bool     g_fcmd_3f5_ok  = false;
static uint32_t g_fcmd_3f5_ms  = 0u;   // 车这一帧的到达时刻
static uint32_t g_fcmd_3f5_tx  = 0u;   // 我们上一次写命令的时刻（回环过滤用）
static uint8_t  g_fcmd_3f6[8]  = {};
static uint8_t  g_fcmd_3f6_dlc = 8u;
static bool     g_fcmd_3f6_ok  = false;
static uint32_t g_fcmd_3f6_ms  = 0u;
static uint32_t g_fcmd_3f6_tx  = 0u;
static uint32_t g_fcmd_n       = 0u;   // 真正写出去的命令帧数
static uint8_t  g_fcmd_block   = 0u;   // 0 正常 4 底片过期 5 总线拒发
"""))

# ── 2. 捕获车帧：0x3F5 既当双闪底稿，也当命令底片；自己写的回环要滤掉 ──────
MAIN.append((
"""    } else if (frame->id == HZ_ID) {                       // 灯光底稿
        if (frame->dlc < 8) return;
        // [v13.35] 车的 hazard 位永远读（按钮路径要靠它判断认不认账）
        g_hz_car_hz = (uint8_t)((frame->data[0] >> 4) & 0x0Fu);
        g_hz_car_ms = millis();                            // [v13.41] 新鲜度时间戳
        if (g_hz_active || g_btn_st == HZB_RUN) return;    // 发的时候/车自己在闪，别当底片
""",
"""    } else if (frame->id == HZ_ID) {                       // 灯光底稿
        if (frame->dlc < 8) return;
        // [v13.55] 自己刚写出去的 0x3F5 会回环回来，12ms 内这条不能当车的真帧，
        // 否则拿自己的改写版当底片，位会越叠越偏，双闪相位也会被自己带跑。
        if ((uint32_t)(millis() - g_fcmd_3f5_tx) < 12u) return;
        // [v13.35] 车的 hazard 位永远读（按钮路径要靠它判断认不认账）
        g_hz_car_hz = (uint8_t)((frame->data[0] >> 4) & 0x0Fu);
        g_hz_car_ms = millis();                            // [v13.41] 新鲜度时间戳
        // [v13.55] 命令底片：车的真帧，一帧一抄
        memcpy(g_fcmd_3f5, frame->data, 8);
        g_fcmd_3f5_ok = true;
        g_fcmd_3f5_ms = millis();
        if (g_hz_active || g_btn_st == HZB_RUN) return;    // 发的时候/车自己在闪，别当底片
"""))

# ── 3. 捕获 0x3F6 底片：新分支，插在双闪按钮帧之前 ─────────────────────────
MAIN.append((
"""        if (slot == 0u) g_fog_rx++;
                fog_sched(slot);               // [v13.49] 车发完 6 ms 再补，抄盒子时序
    } else if (frame->id == HZ_BTN_ID) {                   // [v13.35] 双闪按钮底片
""",
"""        if (slot == 0u) g_fog_rx++;
                fog_sched(slot);               // [v13.49] 车发完 6 ms 再补，抄盒子时序
    } else if (frame->id == 0x3F6u) {                      // [v13.55] 雾灯命令第二帧
        if (frame->dlc < 3) return;
        if ((uint32_t)(millis() - g_fcmd_3f6_tx) < 12u) return;   // 自己的回环，别当底片
        {
            uint8_t dl = (frame->dlc > 8u) ? 8u : frame->dlc;
            memcpy(g_fcmd_3f6, frame->data, dl);
            g_fcmd_3f6_dlc = dl;
            g_fcmd_3f6_ok  = true;
            g_fcmd_3f6_ms  = millis();
        }
    } else if (frame->id == HZ_BTN_ID) {                   // [v13.35] 双闪按钮底片
"""))

# ── 4. 命令泵：插在 fog_tick 之后 ──────────────────────────────────────────
MAIN.append((
"""            g_fog_next = now + 300u;
        }
    }
}

// ── [v13.36] 倒车闪灯：挂 R 触发，退出 R 收手 ────────────────────────────────
""",
"""            g_fog_next = now + 300u;
        }
    }
}

// ── [v13.55] 命令泵：跟着车帧持续写 0x3F5 / 0x3F6 ──────────────────────────
// 要亮的时机：雾灯间隔闪的亮相位，或低速转向补光按着的那一下。
static bool g_fcmd_want(void) {
    if ((g_ff_on || g_rf_on) && g_fog_lit) return true;
    if (g_fc_on && g_fc_live)              return true;
    return false;
}

static void fog_cmd_tick(uint32_t now) {
    if (!g_fcmd_want()) { g_fcmd_block = 0u; return; }   // 不亮就收手：车自己的帧把位带回去
    {   // 只读 / 自动泊车 / OTA 时驱动直接拒发，别白写
        uint8_t gate = mm_tx_gate_block();
        if (gate != 0u) { g_fcmd_block = (uint8_t)(10u + gate); return; }
    }

    // 0x3F5：车 99ms 一帧。抄它当下的真帧，2~60ms 后写一版 bit6 置位。
    // 不贴着发（同 ID 抢仲裁会把车自己那帧顶掉），也不等满 99ms（车下一帧就覆盖）。
    if (g_fcmd_3f5_ok && g_hz_3f5_ok) {
        uint32_t age = (uint32_t)(now - g_fcmd_3f5_ms);
        if (age > 400u) {
            g_fcmd_block = 4u;                            // 车这帧停太久，别拿旧帧凑
        } else if (age >= 2u && age <= 60u &&
                   (uint32_t)(now - g_fcmd_3f5_tx) >= 60u) {
            CanFrame f = {};
            f.id = HZ_ID; f.ext = 0u; f.req = 0u; f.dlc = 8u;
            memcpy(f.data, g_fcmd_3f5, 8);
            f.data[4] |= FOG_BIT_FRONT;                   // byte4 bit6 = 前雾灯
            g_fcmd_3f5_tx = now;                          // 先记时刻，自己的回环才滤得掉
            if (send_on_bus(g_hz_3f5_bus, f)) { g_fcmd_n++; g_fcmd_block = 0u; }
            else g_fcmd_block = 5u;
        }
    } else if (!g_fcmd_3f5_ok) {
        g_fcmd_block = 4u;
    }

    // 0x3F6：车 ~3Hz 一帧。开灯那一拍 byte1 00→50、byte2 00→01 一起起。
    if (g_fcmd_3f6_ok) {
        uint32_t age = (uint32_t)(now - g_fcmd_3f6_ms);
        if (age >= 2u && age <= 120u &&
            (uint32_t)(now - g_fcmd_3f6_tx) >= 200u) {
            CanFrame f = {};
            f.id = 0x3F6u; f.ext = 0u; f.req = 0u;
            f.dlc = g_fcmd_3f6_dlc;
            memcpy(f.data, g_fcmd_3f6, g_fcmd_3f6_dlc);
            if (g_fcmd_3f6_dlc > 1u) f.data[1] |= 0x50u;
            if (g_fcmd_3f6_dlc > 2u) f.data[2] |= 0x01u;
            g_fcmd_3f6_tx = now;
            if (send_on_bus(CAN_BUS_PRIMARY, f)) { g_fcmd_n++; g_fcmd_block = 0u; }
        }
    }
}

// ── [v13.36] 倒车闪灯：挂 R 触发，退出 R 收手 ────────────────────────────────
"""))

# ── 5. 白名单：命令通道要能出总线（v13.47 只放了 3E3/3E2，3F5/3F6 一直被挡）──
MAIN.append((
"""bool gear_ff_allow(uint32_t id) {
    if (id != 0x3E3u && id != 0x3E2u) return false;
""",
"""bool gear_ff_allow(uint32_t id) {
    // [v13.55] 命令通道：0x3F5 / 0x3F6 以前根本出不去（白名单只放了 3E3/3E2），
    // 现在要在雾灯要亮的时候才放行，灭了立刻收回，不长期占这两条 ID。
    if (id == HZ_ID || id == 0x3F6u) return g_fcmd_want();
    if (id != 0x3E3u && id != 0x3E2u) return false;
"""))

# ── 6. 主循环挂上 ────────────────────────────────────────────────────────
MAIN.append((
"""    fog_tick(now);                             // [v13.42] 前雾灯间隔闪
    fc_tick(now);                              // [v13.53] 低速转向雾灯补光
""",
"""    fog_tick(now);                             // [v13.42] 前雾灯间隔闪
    fc_tick(now);                              // [v13.53] 低速转向雾灯补光
    fog_cmd_tick(now);                         // [v13.55] 命令通道：持续写 0x3F5/0x3F6
"""))

locate()
patch("main.cpp", MAIN)
print("v13.55 patch OK")
