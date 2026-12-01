# -*- coding: utf-8 -*-
"""v13.3：把滚轮换挡那一束改成实车节奏（半挡 1 帧 → 全挡 4 帧、100ms 一帧），
并由 geartx 任务自己推，不再依赖 RX 钩子。逐帧按车最新计数器 +1 对齐。

用法：python apply-gear-burst-v133-patch.py <firmware 根目录>
"""
import sys
from pathlib import Path


def replace_once(text, old, new, tag):
    if text.count(old) != 1:
        raise SystemExit("[FAIL] 锚点不唯一/未命中：%s（命中 %d 次）" % (tag, text.count(old)))
    print("  ok: %s" % tag)
    return text.replace(old, new)


root = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
main_cpp = root / "esp32/.firmware/main.cpp"
dash_cpp = root / "esp32/.firmware/web_dashboard.cpp"
s = main_cpp.read_text(encoding="utf-8")

# ── 1. 常量：节奏 100ms、全挡 4 帧、束上限 900ms ───────────────────────────
s = replace_once(
    s,
    """static constexpr uint8_t  GEAR_WHEEL_POS_FRAMES     = 10;  // v13.2：6→10，一束更厚
// Hard stop for the whole burst, whatever the pacing task is doing.
static constexpr uint32_t GEAR_WHEEL_BURST_GUARD_MS = 600u;""",
    """static constexpr uint8_t  GEAR_WHEEL_POS_FRAMES     = 4;    // v13.3：全挡保持 4 帧（≈400ms）
// v13.3：实车节奏。真实 0x229 抓包里，一次挡杆动作约 100ms 一帧、全挡连续保持
// 约 400ms，而且是「半挡 → 全挡」两段。前几版一直是 20ms 一帧、200ms 就结束，
// 比实车快 5 倍还缺半挡过渡 —— 这才是网关不认的原因，跟帧数、计数器无关。
static constexpr uint32_t GEAR_WHEEL_STEP_MS        = 100u;
// Hard stop for the whole burst, whatever the pacing task is doing.
static constexpr uint32_t GEAR_WHEEL_BURST_GUARD_MS = 900u;""",
    "常量：4 帧 / 100ms / 900ms",
)

# ── 2. 诊断用 trace ────────────────────────────────────────────────────────
s = replace_once(
    s,
    """static volatile uint8_t  g_gw_frames     = 0;
static TaskHandle_t      g_gw_task       = nullptr;""",
    """static volatile uint8_t  g_gw_frames     = 0;
static TaskHandle_t      g_gw_task       = nullptr;
// v13.3：这一束逐帧走到哪了。每个字符一帧：H=半挡 F=全挡 C=回中，后面跟序号，
// 例如 "F1F2F3F4C5"；发送失败记 "!"，被拒记 "x"。网页/App 直接读 gear_trace。
static char              g_gear_trace[16] = "-";
static uint8_t           g_gear_trace_len = 0;""",
    "trace 变量",
)

s = replace_once(
    s,
    """uint8_t  gear_wheel_last_frames(void)   { return g_gw_frames; }""",
    """uint8_t  gear_wheel_last_frames(void)   { return g_gw_frames; }
const char *gear_trace_last(void)         { return g_gear_trace; }""",
    "trace 访问器",
)

# ── 3. 单帧发送：逐帧按车最新计数器 +1 ─────────────────────────────────────
s = replace_once(
    s,
    """static bool gear_wheel_tx_one(uint8_t pos, uint8_t bus) {
    FSDState s = state_snapshot();
    if (!fsd_can_transmit(&s)) return false;
    uint8_t next = (uint8_t)((g_gw_counter + 1u) & SIG_GEAR_LEVER_COUNTER_MASK);
    CanFrame f;
    if (!fsd_build_gear_lever_frame(&f, pos, next)) return false;
    if (!send_generated_frame(bus_id_from_index(bus), f)) return false;
    g_gw_counter = next;
    if (g_gw_mode == 2) {   // takeover: our counter is the only reference left
        GearCounterCache &c = g_gear_counter[bus];
        c.counter = next;
        c.ms = millis();
        c.valid = true;
    }
    g_gw_frames = (uint8_t)(g_gw_frames + 1u);
    return true;
}""",
    """static bool gear_wheel_tx_one(uint8_t pos, uint8_t bus) {
    FSDState s = state_snapshot();
    if (!fsd_can_transmit(&s)) return false;
    // v13.3：每一帧都重新取「车的最新计数器 + 1」。车自己在推 0x229，隔 100ms
    // 发一帧时车已经走了 5 帧，沿用上一帧的计数就是跳号，网关照样丢。
    GearCounterCache &c = g_gear_counter[bus];
    uint32_t now = millis();
    bool aligned = gear_counter_fresh(c, now, GEAR_LEVER_FOLLOW_AGE_MS);
    uint8_t base = aligned ? c.counter : g_gw_counter;
    uint8_t next = (uint8_t)((base + 1u) & SIG_GEAR_LEVER_COUNTER_MASK);
    CanFrame f;
    if (!fsd_build_gear_lever_frame(&f, pos, next)) return false;
    if (!send_generated_frame(bus_id_from_index(bus), f)) return false;
    g_gw_counter = next;
    if (!aligned) {         // 车断流时我们自己领跑，把缓存推上去
        c.counter = next;
        c.ms = now;
        c.valid = true;
    }
    g_gear_seq_last_tx_ms = now;   // 自发自收过滤也要认滚轮束发的帧
    g_gear_sequence_tx_last = (uint8_t)(g_gear_sequence_tx_last + 1u);
    g_gear_sequence_tx_total = g_gear_sequence_tx_total + 1u;
    g_gw_frames = (uint8_t)(g_gw_frames + 1u);
    return true;
}""",
    "单帧：逐帧对齐车计数器",
)

# ── 4. 束：半挡 → 全挡 4 帧 → 回中，100ms 一帧 ────────────────────────────
s = replace_once(
    s,
    """        uint32_t t0 = millis();
        bool ok = true;
        for (uint8_t i = 0; i < GEAR_WHEEL_POS_FRAMES; i++) {
            if (!gear_wheel_tx_one(pos, bus)) { ok = false; break; }
            vTaskDelay(pdMS_TO_TICKS(GEAR_SEQUENCE_STEP_MS));
            if ((uint32_t)(millis() - t0) > GEAR_WHEEL_BURST_GUARD_MS) { ok = false; break; }
        }
        if (ok) ok = gear_wheel_tx_one((uint8_t)SIG_GEAR_LEVER_CENTER, bus);""",
    """        uint32_t t0 = millis();
        bool ok = true;
        // v13.3：照实车动作走「半挡 1 帧 → 全挡 4 帧 → 回中 1 帧」，帧间隔 100ms，
        // 全挡保持约 400ms。实车抓包里就是这个节奏，之前 20ms 的瞬闪不被认。
        uint8_t half = (pos == SIG_GEAR_LEVER_FULL_DOWN) ? (uint8_t)SIG_GEAR_LEVER_HALF_DOWN
                     : (pos == SIG_GEAR_LEVER_FULL_UP)   ? (uint8_t)SIG_GEAR_LEVER_HALF_UP
                                                         : pos;
        uint8_t steps[GEAR_WHEEL_POS_FRAMES + 2];
        uint8_t n = 0;
        steps[n++] = half;
        for (uint8_t i = 0; i < GEAR_WHEEL_POS_FRAMES; i++) steps[n++] = pos;
        steps[n++] = (uint8_t)SIG_GEAR_LEVER_CENTER;
        for (uint8_t i = 0; i < n; i++) {
            if (!gear_wheel_tx_one(steps[i], bus)) {
                ok = false;
                if (g_gear_trace_len + 2u < sizeof(g_gear_trace)) {
                    g_gear_trace[g_gear_trace_len++] = '!';
                    g_gear_trace[g_gear_trace_len] = 0;
                }
                break;
            }
            char code = steps[i] == SIG_GEAR_LEVER_CENTER ? 'C'
                      : (steps[i] == SIG_GEAR_LEVER_HALF_DOWN ||
                         steps[i] == SIG_GEAR_LEVER_HALF_UP) ? 'H' : 'F';
            if (g_gear_trace_len + 2u < sizeof(g_gear_trace)) {
                g_gear_trace[g_gear_trace_len++] = code;
                g_gear_trace[g_gear_trace_len++] = (char)('0' + (i % 10));
                g_gear_trace[g_gear_trace_len] = 0;
            }
            if ((uint32_t)(millis() - t0) > GEAR_WHEEL_BURST_GUARD_MS) { ok = false; break; }
            if (i + 1u < n) vTaskDelay(pdMS_TO_TICKS(GEAR_WHEEL_STEP_MS));
        }""",
    "束：半挡→全挡→回中 / 100ms",
)

# ── 5. loop 的 follow 分支不再自己发帧（全部交给 geartx 任务）───────────────
s = replace_once(
    s,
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
    """            // v13.3：这一束改由 geartx 任务按 100ms 节奏自己推，loop 不再发帧，
            // 否则两边同时发会把一束塞成两倍、节奏也乱掉。这里只保留超时判定。""",
    "loop：remove 发帧兜底",
)

# ── 6. 起束：两种模式都交给 geartx 任务，不再用 20ms 序列 ───────────────────
s = replace_once(
    s,
    """    if (follow) {
        // Car-paced: the RX hook pulls one frame out per real 0x229, so our
        // frame lands in the gap right after the car's and carries its +1.
        uint8_t n = 0;
        for (uint8_t i = 0; i < GEAR_WHEEL_POS_FRAMES; i++) g_gear_sequence[n++] = pos;
        g_gear_sequence[n++] = (uint8_t)SIG_GEAR_LEVER_CENTER;
        g_gear_sequence_len = n;
        g_gear_sequence_index = 0;
        g_gear_sequence_bus = (uint8_t)bus;
        g_gear_sequence_counter = g_gw_counter;
        g_gear_sequence_counter_valid = true;
        g_gear_sequence_send_fail_count = 0;
        g_gear_sequence_tx_last = 0;   // v13.1：新的一束，帧数从头数
        g_gear_sequence_progress_ms = now;
        g_gear_sequence_next_ms = now;
        GearSequenceSendResult r = gear_sequence_tick(now, "GEAR");
        if (r != GearSeqSend_Sent) {
            clear_gear_sequence();
            g_gw_own = false;
            g_gw_code = GearWheel_TxBlocked;
            Serial.println("[GEAR] follow arm failed");
            return;
        }
    } else {
        if (g_gw_task == nullptr) {
            if (xTaskCreatePinnedToCore(gear_wheel_task, "geartx", 6144, nullptr, 3,
                                        &g_gw_task, 1) != pdPASS) {
                g_gw_task = nullptr;
                g_gw_own = false;
                g_gw_code = GearWheel_TxBlocked;
                Serial.println("[GEAR] pacing task create failed");
                return;
            }
        }
        xTaskNotifyGive(g_gw_task);
    }""",
    """    // v13.3：follow 和 takeover 都走同一个 geartx 任务 —— 束的节奏由我们自己
    // 按 100ms 控制（实车就是这样），不再「车帧一到补一帧」。counter 仍逐帧取
    // 车最新 +1，所以 follow 的对齐能力没有丢。
    g_gear_sequence_tx_last = 0;   // 新的一束，帧数从头数
    g_gear_trace[0] = 0;
    g_gear_trace_len = 0;
    if (g_gw_task == nullptr) {
        if (xTaskCreatePinnedToCore(gear_wheel_task, "geartx", 6144, nullptr, 3,
                                    &g_gw_task, 1) != pdPASS) {
            g_gw_task = nullptr;
            g_gw_own = false;
            g_gw_code = GearWheel_TxBlocked;
            Serial.println("[GEAR] pacing task create failed");
            return;
        }
    }
    xTaskNotifyGive(g_gw_task);""",
    "起束：统一交给 geartx 任务",
)

# ── 7. RX 钩子只给 CONT-AP 补帧，滚轮束运行时不插手 ────────────────────────
s = replace_once(
    s,
    """            // 自己发出去的帧会被自己收回来（自发自收）。若把它当车帧再补一帧，
            // 一束会无限翻倍刷屏 —— 8ms 内刚发过就跳过。
            bool self_echo = g_gear_seq_last_tx_ms != 0u &&
                             (uint32_t)(now_ms - g_gear_seq_last_tx_ms) < 8u;
            if (!self_echo && gear_sequence_active() && fsd_can_transmit(&s)) {
                const char *seq_name = (g_gw_mode == 1 && g_gw_own) ? "GEAR" : "CONT-AP";
                gear_sequence_tick_forced(now_ms, seq_name, true);
            }""",
    """            // 自己发出去的帧会被自己收回来（自发自收）。若把它当车帧再补一帧，
            // 一束会无限翻倍刷屏 —— 8ms 内刚发过就跳过。
            // v13.3：滚轮换挡束由 geartx 任务按自己的 100ms 节奏推，这里只服务
            // Continuous-AP 那一束（它们在跑的时候不重叠）。
            bool self_echo = g_gear_seq_last_tx_ms != 0u &&
                             (uint32_t)(now_ms - g_gear_seq_last_tx_ms) < 8u;
            if (!self_echo && !g_gw_own && gear_sequence_active() &&
                fsd_can_transmit(&s)) {
                gear_sequence_tick_forced(now_ms, "CONT-AP", true);
            }""",
    "RX 钩子只管 CONT-AP",
)

s = replace_once(
    s,
    """            if (!gear_sequence_active()) {
                g_gw_own = false;
                return;
            }""",
    """            // v13.3：滚轮束不再走 0x229 序列（改由 geartx 任务按 100ms 推），
            // 所以不能再用「序列空了」判断束结束，否则一帧刚发完就自己收旗。""",
    "loop：去掉「序列空即结束」",
)

# ── 8. 滚轮去抖 500ms → 150ms（连滚也要一格格都认）────────────────────────
s = replace_once(
    s,
    """    if ((uint32_t)(now_ms - g_swc_last_ms) < 500u && g_swc_last_ms != 0u) return;""",
    """    // v13.3：500ms 去抖会把你连滚的第二、第三格吃掉，而一束本身只跑 500ms。
    // 改成 150ms：一束还没跑完时的额外格数由 g_gw_own 的 Busy 挡掉，不会连跳。
    if ((uint32_t)(now_ms - g_swc_last_ms) < 150u && g_swc_last_ms != 0u) return;""",
    "SWC 去抖 500→150ms",
)

main_cpp.write_text(s, encoding="utf-8", newline="\n")

# ── 9. /api/status 增加 gear_trace ─────────────────────────────────────────
d = dash_cpp.read_text(encoding="utf-8")
d = replace_once(
    d,
    """extern uint32_t gear_seq_tx_total(void);    // v13.1""",
    """extern uint32_t gear_seq_tx_total(void);    // v13.1
extern const char *gear_trace_last(void);   // v13.3""",
    "web：声明 trace",
)
d = replace_once(
    d,
    """    j += "\\"gear_seq_tx_total\\":"; j += (int)gear_seq_tx_total(); j += ',';   // v13.1""",
    """    j += "\\"gear_seq_tx_total\\":"; j += (int)gear_seq_tx_total(); j += ',';   // v13.1
    j += "\\"gear_trace\\":\\""; j += gear_trace_last(); j += "\\",";              // v13.3""",
    "web：输出 trace",
)
dash_cpp.write_text(d, encoding="utf-8", newline="\n")

print("OK  main.cpp + web_dashboard.cpp 已打 v13.3 补丁")
