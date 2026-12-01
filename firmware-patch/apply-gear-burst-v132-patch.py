# -*- coding: utf-8 -*-
"""v13.2：滚一格 = 跟着车帧连发 10 帧（每帧都用车最新计数器+1）+ 上报帧数。

病灶（v13.0 / v13.1 为什么还是只出 1 帧）：
  车自己以 50Hz 推 0x229，计数器每 20ms +1。板子这边是一路自增（c+1, c+2, ...），
  于是第二帧开始就和车的计数器撞号 —— 网关只认「紧接车那一帧之后的 +1」，
  撞号/跳号的帧直接被丢。表现就是：滚一格只落 1 帧，要多滚很多下才偶尔凑够。
  真解：每发一帧都重新取车的最新计数器、发「车+1」，并且车帧一到就发。
"""
import sys
from pathlib import Path

root = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
main = root / "esp32" / ".firmware" / "main.cpp"
if not main.exists():
    sys.exit("[FAIL] 找不到 %s" % main)
s = main.read_text(encoding="utf-8")
orig = s


def replace_once(old, new, tag):
    global s
    n = s.count(old)
    if n != 1:
        sys.exit("[FAIL] %s 命中 %d 次（应为 1）" % (tag, n))
    s = s.replace(old, new)
    print("  ok:", tag)


# ── 1. 常量：帧数 6→10，新增「车帧新鲜度」窗口 ─────────────────────────────
replace_once(
    "static constexpr uint8_t GEAR_SEQUENCE_MAX = 8;   // 6 detent frames + CENTER, head-room for retries",
    "static constexpr uint8_t GEAR_SEQUENCE_MAX = 14;  // v13.2：10 detent + CENTER + 余量\n"
    "static uint32_t g_gear_seq_last_tx_ms = 0;        // v13.2：自己上一次发 0x229 的时刻\n"
    "// v13.2：\"车帧新鲜\"的判定窗口。车 0x229 是 50Hz（20ms 一帧），60ms 内收到算新鲜，\n"
    "// 此时每帧都按「车的最新计数器 + 1」重算，绝不自增撞号。\n"
    "static constexpr uint32_t GEAR_LEVER_FOLLOW_AGE_MS = 60u;",
    "常量 GEAR_SEQUENCE_MAX → 14 + FOLLOW_AGE_MS",
)

replace_once(
    "static constexpr uint8_t  GEAR_WHEEL_POS_FRAMES     = 6;",
    "static constexpr uint8_t  GEAR_WHEEL_POS_FRAMES     = 10;  // v13.2：6→10，一束更厚",
    "常量 POS_FRAMES → 10",
)

# ── 2. 每帧重新对齐车的计数器 ─────────────────────────────────────────────
replace_once(
    """    GearCounterCache &bus_counter = g_gear_counter[g_gear_sequence_bus];
    if (!g_gear_sequence_counter_valid) {
        if (!gear_counter_fresh(bus_counter, now, GEAR_LEVER_CACHED_COUNTER_MAX_AGE_MS))
            return GearSeqSend_WaitCounter;
        g_gear_sequence_counter = bus_counter.counter;
        g_gear_sequence_counter_valid = true;
    }
""",
    """    GearCounterCache &bus_counter = g_gear_counter[g_gear_sequence_bus];
    // v13.2：每一帧都重新对齐车的最新计数器，而不是自己一路 +1。
    // 车也在 50Hz 推 0x229，一路自增会跟车的计数撞号（重复/跳号），网关只认
    // 「紧接车那一帧之后的 +1」，撞号的那几帧全部被丢 —— 这才是「滚一格只落
    // 1 帧、要多滚好几下才偶尔挂上」的真相。
    bool aligned = gear_counter_fresh(bus_counter, now, GEAR_LEVER_FOLLOW_AGE_MS);
    uint8_t base;
    if (aligned) {
        base = bus_counter.counter;
    } else if (g_gear_sequence_counter_valid) {
        base = g_gear_sequence_counter;
    } else {
        return GearSeqSend_WaitCounter;
    }
""",
    "send_gear_position_for_sequence 每帧对齐",
)

replace_once(
    """    uint8_t next_counter =
        (uint8_t)((g_gear_sequence_counter + 1u) & SIG_GEAR_LEVER_COUNTER_MASK);""",
    """    uint8_t next_counter =
        (uint8_t)((base + 1u) & SIG_GEAR_LEVER_COUNTER_MASK);""",
    "next_counter 用 base",
)

replace_once(
    """    if (sent) {
        g_gear_sequence_counter = next_counter;
        bus_counter.counter = next_counter;
        bus_counter.ms = now;
        bus_counter.valid = true;
        g_gear_sequence_tx_last = (uint8_t)(g_gear_sequence_tx_last + 1u);""",
    """    if (sent) {
        g_gear_sequence_counter = next_counter;
        // 对齐模式下不要把自己发的值写回车计数器缓存：缓存是「车说到哪了」的
        // 参照，写进去就等于自己跟自己对齐，下一帧又会撞号。只有车断流、
        // 我们自己领跑时才把缓存推上去。
        if (!aligned) {
            bus_counter.counter = next_counter;
            bus_counter.ms = now;
            bus_counter.valid = true;
        }
        g_gear_seq_last_tx_ms = now;
        g_gear_sequence_tx_last = (uint8_t)(g_gear_sequence_tx_last + 1u);""",
    "发送后回写规则",
)

# ── 3. RX 钩子：车帧一到就补一帧（滚轮束也走这里）────────────────────────
replace_once(
    """        // Only the car's 0x229 on the press's own bus paces the press.
        // v13.1：车帧到手立刻补一帧（force），不再等 20ms 闸门 —— 50Hz 的车帧
        // 和 20ms 的闸门一撞就会漏步，这是「滚一格只发一帧」的根因。
        if (frame.dlc > SIG_GEAR_LEVER_COUNTER_BYTE && bi == g_gear_sequence_bus) {
            if (gear_sequence_active() && fsd_can_transmit(&s))
                gear_sequence_tick_forced(now_ms, "CONT-AP", true);
        }""",
    """        // Only the car's 0x229 on the press's own bus paces the press.
        // v13.2：车帧一到就补一帧（force）。滚轮那一束和 CONT-AP 那一束共用
        // 同一个序列，按当前谁在跑取名字，日志里能分清。
        if (frame.dlc > SIG_GEAR_LEVER_COUNTER_BYTE && bi == g_gear_sequence_bus) {
            // 自己发出去的帧会被自己收回来（自发自收）。若把它当车帧再补一帧，
            // 一束会无限翻倍刷屏 —— 8ms 内刚发过就跳过。
            bool self_echo = g_gear_seq_last_tx_ms != 0u &&
                             (uint32_t)(now_ms - g_gear_seq_last_tx_ms) < 8u;
            if (!self_echo && gear_sequence_active() && fsd_can_transmit(&s)) {
                const char *seq_name = (g_gw_mode == 1 && g_gw_own) ? "GEAR" : "CONT-AP";
                gear_sequence_tick_forced(now_ms, seq_name, true);
            }
        }""",
    "RX 钩子给滚轮束补帧",
)

# ── 4. loop 的 follow 分支不再自己补帧（只在车断流时兜底）──────────────────
replace_once(
    """            FSDState fs = state_snapshot();
            if (fsd_can_transmit(&fs)) {
                GearSequenceSendResult fr = gear_sequence_tick(now, "GEAR");
                // TxFailed is retried on the next step (bus arbitration loss is
                // normal at ~2.8k fps); only a hard refusal aborts the burst.
                if (fr == GearSeqSend_BuildFailed || fr == GearSeqSend_TxBlocked) {
                    clear_gear_sequence();
                    g_gw_own = false;
                    g_gw_code = GearWheel_TxBlocked;
                    Serial.println("[GEAR] follow burst stopped: send refused");
                }
            }""",
    """            // v13.2：节奏交给 RX 钩子（车帧一到补一帧）。loop() 不再自己补，
            // 否则会在两帧车帧之间多塞一帧、带着过期计数器撞号被网关丢掉。
            // 只有车帧断流时才用 20ms 闸门兜底，避免干等超时。
            if (g_gw_last229_ms == 0u ||
                (uint32_t)(now - g_gw_last229_ms) > GEAR_LEVER_FOLLOW_AGE_MS) {
                FSDState fs = state_snapshot();
                if (fsd_can_transmit(&fs)) {
                    GearSequenceSendResult fr = gear_sequence_tick(now, "GEAR");
                    if (fr == GearSeqSend_BuildFailed || fr == GearSeqSend_TxBlocked) {
                        clear_gear_sequence();
                        g_gw_own = false;
                        g_gw_code = GearWheel_TxBlocked;
                        Serial.println("[GEAR] follow burst stopped: send refused");
                    }
                }
            }""",
    "loop follow 分支改为兜底",
)

if s == orig:
    sys.exit("[FAIL] 没有任何改动")
main.write_text(s, encoding="utf-8", newline="\n")
print("OK  main.cpp 已打 v13.2 补丁")
