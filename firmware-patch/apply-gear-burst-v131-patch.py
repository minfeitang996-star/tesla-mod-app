# -*- coding: utf-8 -*-
"""挡位板 v13.1 补丁：让「一格 = 6 帧满下 + 1 帧回中」真的整束发出去。

v13.0 的病灶（实测：滚一格，诊断页「发送」只 +1，脉冲只有一帧就没了）：
  · 序列靠 loop 兜底按 20ms 节拍推，但车自己的 0x229 是 50Hz（20ms），
    两边一撞，「下一步」的闸门刚好把车帧带来那一次机会挡掉；
  · 单帧发送失败（总线在 2800fps 满载时仲裁丢失很常见）被算进
    GEAR_WHEEL_TX_RETRY_BUDGET=6 的预算里，几帧之后就整束放弃。
  · g_gw_frames 只在独立任务的路径里加，follow 模式一直是 0，
    所以 App 上根本看不出这一格到底发了几帧。

v13.1 的改法：
  1. 车帧一到就发（forced）：RX 钩子不再踩 20ms 闸门，每条车的 0x229
     后面立刻补我们的一帧，节奏天然就是 20ms，一束 7 帧约 120ms；
  2. 预算 6 → 24，仲裁丢失这种单帧失败不再那么快把整束判死；
  3. 新增 gear_seq_tx（这一格实际发出去几帧，供 App/网页回读），
     一眼能看出是「发了 7 帧」还是「只发了 1 帧」。

用法：python apply-gear-burst-v131-patch.py <firmware 仓根目录>
必须在 apply-gear-swc-v13-patch.py 之后执行。
"""
import sys, os, io

ROOT = sys.argv[1] if len(sys.argv) > 1 else "firmware"
MAIN = os.path.join(ROOT, "esp32", ".firmware", "main.cpp")
WEBD = os.path.join(ROOT, "esp32", ".firmware", "web_dashboard.cpp")


def read(p):
    with io.open(p, encoding="utf-8", newline="") as f:
        return f.read()


def write(p, s):
    with io.open(p, "w", encoding="utf-8", newline="") as f:
        f.write(s)


def sub_once(s, old, new, label):
    n = s.count(old)
    if n != 1:
        raise SystemExit("[FAIL] %s：命中 %d 次（应为 1）" % (label, n))
    return s.replace(old, new)


main = read(MAIN)
webd = read(WEBD)

# ── 1) 计数器：这一格实际发了几帧 ────────────────────────────────────────────
main = sub_once(
    main,
    "static uint32_t g_gear_sequence_send_fail_count = 0;\n",
    "static uint32_t g_gear_sequence_send_fail_count = 0;\n"
    "// v13.1：这一束真正发出去几帧（App/网页回读，用来证明不是只发了一帧）\n"
    "static uint8_t  g_gear_sequence_tx_last  = 0;\n"
    "static uint32_t g_gear_sequence_tx_total = 0;\n"
    "uint8_t  gear_seq_tx_last(void)  { return g_gear_sequence_tx_last; }\n"
    "uint32_t gear_seq_tx_total(void) { return g_gear_sequence_tx_total; }\n",
    "计数器声明")

# 发成功一帧就 +1
main = sub_once(
    main,
    "        bus_counter.valid = true;\n        return GearSeqSend_Sent;\n",
    "        bus_counter.valid = true;\n"
    "        g_gear_sequence_tx_last = (uint8_t)(g_gear_sequence_tx_last + 1u);\n"
    "        g_gear_sequence_tx_total = g_gear_sequence_tx_total + 1u;\n"
    "        return GearSeqSend_Sent;\n",
    "发成功计数")

# 每次起一束就清零（滚轮/App 的 follow 起束点）
main = sub_once(
    main,
    "        g_gear_sequence_send_fail_count = 0;\n"
    "        g_gear_sequence_progress_ms = now;\n",
    "        g_gear_sequence_send_fail_count = 0;\n"
    "        g_gear_sequence_tx_last = 0;   // v13.1：新的一束，帧数从头数\n"
    "        g_gear_sequence_progress_ms = now;\n",
    "起束清零")

# ── 2) 车帧一到就发：RX 钩子绕开 20ms 闸门 ──────────────────────────────────
main = sub_once(
    main,
    """static GearSequenceSendResult gear_sequence_tick(uint32_t now, const char *name) {
    if (!gear_sequence_active()) return GearSeqSend_Inactive;
    if (g_gear_sequence_next_ms != 0u &&
        (int32_t)(now - g_gear_sequence_next_ms) < 0) {
        return GearSeqSend_WaitStep;
    }
    return send_next_gear_sequence_frame(name);
}
""",
    """static GearSequenceSendResult gear_sequence_tick_forced(uint32_t now, const char *name,
                                                       bool force);

static GearSequenceSendResult gear_sequence_tick(uint32_t now, const char *name) {
    return gear_sequence_tick_forced(now, name, false);
}

// v13.1：force=true 时不管 20ms 闸门 —— 车帧刚进来就补我们的一帧，
// 这样每一条车的 0x229 后面都跟一条我们的，一束 6 帧 120ms 内必然发完。
static GearSequenceSendResult gear_sequence_tick_forced(uint32_t now, const char *name,
                                                       bool force) {
    if (!gear_sequence_active()) return GearSeqSend_Inactive;
    if (!force && g_gear_sequence_next_ms != 0u &&
        (int32_t)(now - g_gear_sequence_next_ms) < 0) {
        return GearSeqSend_WaitStep;
    }
    return send_next_gear_sequence_frame(name);
}
""",
    "tick 加 forced")

main = sub_once(
    main,
    """        // Only the car's 0x229 on the press's own bus paces the press.
        if (frame.dlc > SIG_GEAR_LEVER_COUNTER_BYTE && bi == g_gear_sequence_bus) {
            if (gear_sequence_active() && fsd_can_transmit(&s)) gear_sequence_tick(now_ms, "CONT-AP");
        }
""",
    """        // Only the car's 0x229 on the press's own bus paces the press.
        // v13.1：车帧到手立刻补一帧（force），不再等 20ms 闸门 —— 50Hz 的车帧
        // 和 20ms 的闸门一撞就会漏步，这是「滚一格只发一帧」的根因。
        if (frame.dlc > SIG_GEAR_LEVER_COUNTER_BYTE && bi == g_gear_sequence_bus) {
            if (gear_sequence_active() && fsd_can_transmit(&s))
                gear_sequence_tick_forced(now_ms, "CONT-AP", true);
        }
""",
    "RX 钩子强制推进")

# ── 3) 重试预算 6 → 24 ────────────────────────────────────────────────────────
main = sub_once(
    main,
    "static constexpr uint32_t GEAR_WHEEL_TX_RETRY_BUDGET = 6u;\n",
    "static constexpr uint32_t GEAR_WHEEL_TX_RETRY_BUDGET = 24u;  // v13.1：6→24，仲裁丢失不再一撞就判死\n",
    "重试预算")

# ── 4) /api/status 暴露 gear_seq_tx ─────────────────────────────────────────
webd = sub_once(
    webd,
    'extern uint8_t gear_wheel_last_frames(void);\n',
    'extern uint8_t gear_wheel_last_frames(void);\n'
    'extern uint8_t gear_seq_tx_last(void);      // v13.1\n'
    'extern uint32_t gear_seq_tx_total(void);    // v13.1\n',
    "web extern")

webd = sub_once(
    webd,
    '    j += "\\"gear_frames\\":"; j += (int)gear_wheel_last_frames(); j += \',\';\n',
    '    j += "\\"gear_frames\\":"; j += (int)gear_wheel_last_frames(); j += \',\';\n'
    '    j += "\\"gear_seq_tx\\":"; j += (int)gear_seq_tx_last(); j += \',\';          // v13.1\n'
    '    j += "\\"gear_seq_tx_total\\":"; j += (int)gear_seq_tx_total(); j += \',\';   // v13.1\n',
    "web json")

write(MAIN, main)
write(WEBD, webd)
print("[OK] v13.1 补丁打好：main.cpp + web_dashboard.cpp")
print("     gear_seq_tx / gear_seq_tx_total 已进 /api/status，RX 改为车帧到达即发")
