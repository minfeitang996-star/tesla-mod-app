# -*- coding: utf-8 -*-
"""
apply-gear-burst-v134-patch.py — 换挡束改成「车时隙跟随」（v13.4）

为什么是这一版：
  车自己的 0x229 是它按自己的计数器一帧帧发的。我们前几版（v13.0/v13.1/v13.2/v13.3）
  都是「自己定节拍」往外发，20ms / 100ms 一帧，不管车什么时候发 —— 于是就出现
  两件事：一，和车那一帧撞在同一时刻发，CAN 仲裁撕掉双方，帧根本没出去（车机诊断页
  CAN 错误 3413 / 13269 / 33960 就是这些撞帧留下的）；二，撞掉后计数器跳号，网关
  判异常，把车道偏离这些 ADAS 功能降级到下次上电。

  实车抓包给的节奏：车一次挡杆动作是「半挡 → 全挡」，帧间隔约 100ms，全挡保持约
  400ms；但车自己那一帧本来就一直在发，所以我们不需要"模拟节奏"，只需要"占它的时隙"。

v13.4 的做法（不再自己定节拍）：
  1. 收到车自己的 0x229（不是我们自己发出去回读的），立刻在它的空隙里补一帧：
     计数器取「车这一帧 + 1」，位置取本束的下一步。
  2. 一束 = 半挡 1 帧 + 全挡 3 帧，共 4 个车时隙；发完立刻收手，回中由车自己的帧接上。
  3. 车断流（40ms 内不来帧）才自己按 20ms 走，且整束硬上限 400ms。
  4. byte1 的保留位(bit7) 和 byte2（按键位）照抄车那一帧，不再写死 0。

用 regex 打补丁，换掉 6 处 + 1 处版本号。
"""
import io, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..")

MAIN = os.path.join(TARGET, "esp32", ".firmware", "main.cpp")
CFG = os.path.join(TARGET, "esp32", ".firmware", "config.h")

stats = []


def sub(name, pattern, repl, text, count=1):
    new, n = re.subn(pattern, repl, text, count=count, flags=re.S)
    stats.append((name, n))
    return new


src = io.open(MAIN, encoding="utf-8").read()

# ── 1. 常量 ────────────────────────────────────────────────────────────────
src = sub("pos_frames",
          r"static constexpr uint8_t  GEAR_WHEEL_POS_FRAMES(\s*)= 4;.*?// v13\.3：全挡保持 4 帧（≈400ms）",
          "static constexpr uint8_t  GEAR_WHEEL_POS_FRAMES\\1= 3;   // v13.4：全挡 3 个车时隙",
          src)

src = sub("slot_consts",
          r"static constexpr uint32_t GEAR_WHEEL_STEP_MS(\s*)= 100u;",
          "static constexpr uint32_t GEAR_WHEEL_SLOT_MS\\1= 20u;    // v13.4：车不来帧时的自走节拍\n"
          "static constexpr uint32_t GEAR_WHEEL_SLOT_WAIT_MS   = 40u;    // 等下一个车时隙最多等这么久",
          src)

src = sub("guard",
          r"static constexpr uint32_t GEAR_WHEEL_BURST_GUARD_MS(\s*)= 900u;",
          "static constexpr uint32_t GEAR_WHEEL_BURST_GUARD_MS\\1= 400u;   // v13.4：整束硬上限 400ms",
          src)

src = sub("retry_budget",
          r"static constexpr uint32_t GEAR_WHEEL_TX_RETRY_BUDGET(\s*)= 24u;.*?// v13\.1：6→24，仲裁丢失不再一撞就判死",
          "static constexpr uint32_t GEAR_WHEEL_TX_RETRY_BUDGET\\1= 6u;   // v13.4：不撞帧了，重试预算收回 6",
          src)

# ── 2. 新状态：车最近一帧的头字节 + 束的步序 ────────────────────────────────
src = sub("state_vars",
          r"(static uint8_t           g_gear_trace_len = 0;\n)",
          r"""\1// v13.4：车最近一帧的 byte1(bit7) 和 byte2（按键位）——我们发帧时照抄，
// 不再写死 0；以及这一束的步序（半挡 1 + 全挡 N），一格一步，一帧一个车时隙。
static volatile uint8_t  g_gw_live_b1    = 0;
static volatile uint8_t  g_gw_live_b2    = 0;
static volatile bool     g_gw_live_valid = false;
static volatile uint8_t  g_gw_steps[8]   = {};
static volatile uint8_t  g_gw_step_n     = 0;
static volatile uint8_t  g_gw_step_i     = 0;
""",
          src)

# ── 3. RX 钩子：记下车的头字节、把时隙通知给 geartx 任务 ────────────────────
note_new = r"""static void gear_wheel_note_229_frame(const CanFrame *frame, uint32_t now_ms,
                                      uint8_t bus) {
    g_gw_last229_ms = now_ms;
    g_gw_229_rx = g_gw_229_rx + 1u;
    if (frame->dlc >= 2) {
        g_gw_229_last = (int)(frame->data[1] & SIG_GEAR_LEVER_COUNTER_MASK);
    } else {
        g_gw_229_last = -1;
    }
    // v13.4：车这一帧就是我们的时隙。自己刚发出去的帧回读回来不算（8ms 内）。
    bool self_echo = g_gear_seq_last_tx_ms != 0u &&
                     (uint32_t)(now_ms - g_gear_seq_last_tx_ms) < 8u;
    if (self_echo) return;
    if (bus < CAN_ACTIVE_BUS_COUNT && frame->dlc > SIG_GEAR_LEVER_COUNTER_BYTE) {
        g_gear_counter[bus].counter =
            frame->data[SIG_GEAR_LEVER_COUNTER_BYTE] & SIG_GEAR_LEVER_COUNTER_MASK;
        g_gear_counter[bus].valid = true;
        g_gear_counter[bus].ms = now_ms;
    }
    if (frame->dlc > 2) {
        g_gw_live_b1 = frame->data[1];
        g_gw_live_b2 = frame->data[2];
        g_gw_live_valid = true;
    }
    if (g_gw_own && g_gw_mode == 1 && g_gw_task != nullptr &&
        g_gw_step_i < g_gw_step_n) {
        xTaskNotifyGive(g_gw_task);   // 车让出一个时隙，任务在里面补我们的一帧
    }
}
"""
src = sub("note_fn",
          r"static void gear_wheel_note_229_frame\(const CanFrame \*frame, uint32_t now_ms\) \{[\s\S]*?\n\}\n",
          note_new,
          src)

# ── 4. 发帧：照抄车的保留位与按键位 ────────────────────────────────────────
src = sub("tx_one_override",
          r"(    if \(!fsd_build_gear_lever_frame\(&f, pos, next\)\)[^\n]*\n)    if \(!send_generated_frame",
          "    if (!fsd_build_gear_lever_frame(&f, pos, next)) return false;\n"
          "    // v13.4：不再写死 byte2 / 保留位，照抄车最近一帧（CRC 只跟位置和计数器有关，\n"
          "    // 所以改了这两处校验仍然成立）。\n"
          "    if (g_gw_live_valid) {\n"
          "        f.data[1] = (uint8_t)((f.data[1] & (uint8_t)~0x80u) | (g_gw_live_b1 & 0x80u));\n"
          "        if (f.dlc > 2) f.data[2] = g_gw_live_b2;\n"
          "    }\n"
          "    if (!send_generated_frame",
          src)

# ── 5. geartx 任务：时隙驱动 ───────────────────────────────────────────────
task_new = r"""static void gear_wheel_task(void *arg) {
    (void)arg;
    for (;;) {
        ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
        // v13.4：一格一步，一步一个车时隙。车来帧就通知（上面 RX 钩子），
        // 车不来帧最多等 40ms 再自己补，绝不自己按 100ms 傻等。
        while (g_gw_own && g_gw_step_i < g_gw_step_n) {
            uint8_t i   = g_gw_step_i;
            uint8_t pos = g_gw_steps[i];
            uint8_t bus = g_gw_bus;
            bool sent = gear_wheel_tx_one(pos, bus);
            char code = (pos == SIG_GEAR_LEVER_HALF_DOWN || pos == SIG_GEAR_LEVER_HALF_UP) ? 'H'
                      : (pos == SIG_GEAR_LEVER_CENTER) ? 'C' : 'F';
            if (g_gear_trace_len + 2u < sizeof(g_gear_trace)) {
                g_gear_trace[g_gear_trace_len++] = sent ? code : '!';
                g_gear_trace[g_gear_trace_len++] = (char)('1' + (i % 9));
                g_gear_trace[g_gear_trace_len] = 0;
            }
            if (!sent) {
                if (g_gw_code == GearWheel_Sent) g_gw_code = GearWheel_TxBlocked;
                Serial.println("[GEAR] burst aborted: frame refused");
                break;
            }
            g_gw_step_i = (uint8_t)(i + 1u);
            if (g_gw_step_i >= g_gw_step_n) break;          // 发完了，回中交给车自己的帧
            if ((uint32_t)(millis() - g_gw_arm_ms) > GEAR_WHEEL_BURST_GUARD_MS) break;
            if (g_gw_mode == 2) {
                vTaskDelay(pdMS_TO_TICKS(GEAR_WHEEL_SLOT_MS));   // 车不说话，自己按节拍走
            } else if (ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(GEAR_WHEEL_SLOT_WAIT_MS)) == 0) {
                // 40ms 没等到车帧（车断流了），这一帧自己补，别把整束卡死
            }
        }
        g_gw_own = false;
        g_gw_req = 0;
    }
}
"""
src = sub("task_fn",
          r"static void gear_wheel_task\(void \*arg\) \{[\s\S]*?\n\}\n\nstatic void gear_wheel_tick",
          task_new + "\nstatic void gear_wheel_tick",
          src)

# ── 6. loop 里的这一束：只留超时兜底 ────────────────────────────────────────
tick_new = r"""        // v13.4：发帧全在 geartx 任务里按车时隙推，loop 只做超时兜底。
        if ((uint32_t)(now - g_gw_arm_ms) > GEAR_WHEEL_BURST_GUARD_MS + GEAR_SEQUENCE_TIMEOUT_MS) {
            g_gw_step_i = g_gw_step_n;
            g_gw_own = false;
            g_gw_code = GearWheel_Timeout;
            Serial.println("[GEAR] burst timed out");
        }"""
src = sub("tick_branch",
          r"        if \(g_gw_mode == 1\) \{[\s\S]*?Serial\.println\(\"\[GEAR\] takeover burst did not finish\"\);\n        \}",
          tick_new,
          src)

# ── 7. 起束：按「半挡 1 + 全挡 N」建步序 ───────────────────────────────────
steps_new = r"""    // v13.4：束结构 = 半挡 1 帧 + 全挡 GEAR_WHEEL_POS_FRAMES 帧，一帧一个车时隙。
    uint8_t half = pos == SIG_GEAR_LEVER_FULL_DOWN ? (uint8_t)SIG_GEAR_LEVER_HALF_DOWN
                 : pos == SIG_GEAR_LEVER_FULL_UP   ? (uint8_t)SIG_GEAR_LEVER_HALF_UP
                                                   : pos;
    g_gw_steps[0] = half;
    for (uint8_t i = 0; i < GEAR_WHEEL_POS_FRAMES; i++) g_gw_steps[1 + i] = pos;
    g_gw_step_n = (uint8_t)(1 + GEAR_WHEEL_POS_FRAMES);
    g_gw_step_i = 0;
    g_gear_sequence_tx_last = 0;
    g_gear_trace[0] = 0;
    g_gear_trace_len = 0;"""
src = sub("arm_steps",
          r"    // v13\.3：follow 和 takeover 都走同一个 geartx 任务[\s\S]*?    g_gear_trace_len = 0;",
          steps_new,
          src)

# ── 8. 调用点：把总线号传进去（计数缓存要在通知之前更新） ──────────────────
src = sub("callsite",
          r"gear_wheel_note_229_frame\(&frame, millis\(\)\);",
          "gear_wheel_note_229_frame(&frame, millis(), bus_index(bus));",
          src)

# ── 9. 版本号放在最后 ──────────────────────────────────────────────────────
io.open(MAIN, "w", encoding="utf-8", newline="\n").write(src)

# ── 10. 版本号：让 /api/status 的 fw_version 报 v13.4 ───────────────────────
cfg = io.open(CFG, encoding="utf-8").read()
cfg2, n = re.subn(r'#define FW_VERSION "dev"', '#define FW_VERSION "v13.4"', cfg, count=1)
stats.append(("fw_version", n))
if n:
    io.open(CFG, "w", encoding="utf-8", newline="\n").write(cfg2)

bad = [s for s in stats if s[1] != 1]
for name, n in stats:
    print("%-20s %s" % (name, "OK" if n == 1 else "FAIL(%d)" % n))
if bad:
    sys.exit(1)
print("patched:", MAIN)
