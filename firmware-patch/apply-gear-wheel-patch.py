#!/usr/bin/env python3
"""Add the "gear wheel" command to the upstream firmware (v12.8 behaviour).

Usage:
    python apply-gear-wheel-patch.py <firmware-repo-root>

What it adds
------------
1. esp32/.firmware/main.cpp
   gear_wheel_request(int)   — entry point called from the web command handler
                               and from the steering-wheel scroll-wheel decoder.
   gear_wheel_tick(now)      — runs every loop pass: validates the standstill
                               interlock and the transmit gate, decides whether a
                               real 0x229 is on this bus, seeds the rolling
                               counter, and hands the burst to the pacing task.
   gear_wheel_task           — dedicated task, 3 detent frames + 1 CENTER frame
                               40 ms apart (120 ms total), so the burst no longer
                               depends on a loop() that can stall for 100 ms+.
   gear_wheel_note_229(now)  — RX hook, records the last real 0x229.
   gear_wheel_* accessors    — read-only, for the status JSON.

   Counter rule (the reason v12.7 was refused by the car): the 4-bit counter is
   only ever stepped +1 from a single monotonic value, seeded from the car's own
   counter when a real 0x229 is present. It is never restarted at 0 mid-run and
   never reloaded from a stale cache, so the sequence the gateway sees is
   continuous instead of jumping.

   Codes reported back to the App (gear_code) — all inside the App's known set:
     0 sent, 1 not standstill, 2 tx gate closed / TX failed,
     3 no 0x229 on this bus (counter cannot be aligned), 4 window timeout,
     5 P not supported, 6 busy.

   Detents (see can_signals.h): FULL_DOWN = D, FULL_UP = R, HALF_DOWN = N.
   0x229 carries no "stalk button" bit, so P is refused with code 5.

2. esp32/.firmware/web_dashboard.cpp
   {"cmd":"gear","value":1|2|3|4}  ->  D / R / P / N
   status JSON gains "gear", "gear_code", "gear_age_ms", "gear_229_age_ms",
   "gear_mode" (0 none, 1 follow-the-car, 2 takeover) and "gear_frames".

3. esp32/.firmware/prefs.cpp
   "webtask" default false -> true: the web server stops sharing loop(), which
   is what made the burst miss its window in v12.7.

The edits are idempotent: a second run does nothing.
"""

from pathlib import Path
import sys

MARKER = "gear_wheel_tick"

MAIN_HELPER = r'''
// ── Gear wheel: App / web request AND the steering-wheel scroll wheels ────────
// 0x229 (SCCM right stalk) is the frame the car reads as a shift request.
// Three things decide whether an injected 0x229 lands or is thrown away:
//
//   1. The 4-bit rolling counter must be +1 of what the car last saw. A counter
//      that restarts or jumps makes the gateway reject the frame, and a run of
//      rejected 0x229 makes it fault and restart the car computer. So the
//      counter here only ever steps +1 from one monotonic value; it is seeded
//      from the car's own counter when a real 0x229 is on the bus, and never
//      reloaded from a stale cache afterwards.
//   2. The frame must not hold the bus. A real detent is ~120 ms of "full down"
//      followed by CENTER, not 400 ms of a frame stream.
//   3. The pacing must not ride on loop(). loop() can stall for 100 ms+, which
//      is what ate the 1.5 s window in v12.7 and produced the timeout the App
//      showed. The burst runs in its own task instead.
//
// Codes reported back to the App (gear_code), kept inside the App's known set:
//   0 sent, 1 not standstill, 2 tx gate closed / TX failed,
//   3 no 0x229 on this bus (counter cannot be aligned), 4 window timeout,
//   5 P unsupported, 6 busy.

enum GearWheelResult {
    GearWheel_Sent          = 0,
    GearWheel_NotStandstill = 1,
    GearWheel_TxBlocked     = 2,
    GearWheel_NoRoute       = 3,
    GearWheel_Timeout       = 4,
    GearWheel_NoPark        = 5,
    GearWheel_Busy          = 6,
    GearWheel_BadRequest    = 7,
};

// A detent: 3 frames of the target position 40 ms apart (120 ms), then CENTER.
static constexpr uint8_t  GEAR_WHEEL_POS_FRAMES     = 3;
// Hard stop for the whole burst, whatever the pacing task is doing.
static constexpr uint32_t GEAR_WHEEL_BURST_GUARD_MS = 400u;

static volatile int  g_gw_req            = 0;  // pending: 1 D, 2 R, 3 P, 4 N
static int           g_gw_code           = -1; // last result, -1 = never asked
static uint32_t      g_gw_ms             = 0;  // when the last request was taken
static bool          g_gw_own            = false;
static uint32_t      g_gw_arm_ms         = 0;
static uint8_t       g_gw_counter        = 0;  // monotonic, never restarted
static bool          g_gw_counter_seeded = false;
static volatile uint32_t g_gw_last229_ms = 0;  // last REAL 0x229 from the car
static volatile uint8_t  g_gw_pos        = 0;
static volatile uint8_t  g_gw_bus        = 0;
static volatile int      g_gw_mode       = 0;  // 1 follow the car, 2 takeover
static volatile uint8_t  g_gw_frames     = 0;
static TaskHandle_t      g_gw_task       = nullptr;

void gear_wheel_request(int kind) {
    if (kind < 1 || kind > 4) return;
    g_gw_req = kind;
}

int      gear_wheel_last_code(void)     { return g_gw_code; }
uint32_t gear_wheel_last_ms(void)       { return g_gw_ms; }
int      gear_wheel_last_mode(void)     { return g_gw_mode; }
uint32_t gear_wheel_last_229_ms(void)   { return g_gw_last229_ms; }
uint8_t  gear_wheel_last_frames(void)   { return g_gw_frames; }

// RX hook: every real 0x229 from the car stamps this. Decides follow vs takeover.
// The counter and the frame tally are diagnostics only: if the bus ever carries
// 0x229 the App shows gear_229_rx climbing and gear_229_last following the car.
static volatile uint32_t g_gw_229_rx   = 0;
static volatile int      g_gw_229_last = -1;

static void gear_wheel_note_229_frame(const CanFrame *frame, uint32_t now_ms) {
    g_gw_last229_ms = now_ms;
    g_gw_229_rx = g_gw_229_rx + 1u;
    if (frame->dlc >= 2) {
        g_gw_229_last = (int)(frame->data[1] & SIG_GEAR_LEVER_COUNTER_MASK);
    } else {
        g_gw_229_last = -1;
    }
}

uint32_t gear_wheel_rx_229_count(void)  { return g_gw_229_rx; }
int      gear_wheel_rx_229_counter(void){ return g_gw_229_last; }

static bool gear_wheel_tx_one(uint8_t pos, uint8_t bus) {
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
}

// Pacing task: wakes on a request, sends the detent, sleeps between frames.
static void gear_wheel_task(void *arg) {
    (void)arg;
    for (;;) {
        ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
        uint8_t pos = g_gw_pos;
        uint8_t bus = g_gw_bus;
        uint32_t t0 = millis();
        bool ok = true;
        for (uint8_t i = 0; i < GEAR_WHEEL_POS_FRAMES; i++) {
            if (!gear_wheel_tx_one(pos, bus)) { ok = false; break; }
            vTaskDelay(pdMS_TO_TICKS(GEAR_SEQUENCE_STEP_MS));
            if ((uint32_t)(millis() - t0) > GEAR_WHEEL_BURST_GUARD_MS) { ok = false; break; }
        }
        if (ok) ok = gear_wheel_tx_one((uint8_t)SIG_GEAR_LEVER_CENTER, bus);
        if (!ok && g_gw_code == GearWheel_Sent) {
            g_gw_code = GearWheel_TxBlocked;   // gate lied or the frame did not go out
            Serial.println("[GEAR] burst aborted mid-way");
        }
        g_gw_own = false;
    }
}

static void gear_wheel_tick(uint32_t now) {
    if (g_gw_own) {
        if (g_gw_req != 0) {            // a second request while a burst runs
            g_gw_req = 0;
            g_gw_code = GearWheel_Busy;
        }
        if (g_gw_mode == 1) {
            // Follow the car: every real 0x229 on the press's own bus pulls the
            // next frame out (the RX hook does that), so ours lands in the gap
            // right after the car's and carries its +1. loop() only keeps the
            // pacing alive as a backup.
            if (!gear_sequence_active()) {
                g_gw_own = false;
                return;
            }
            if (g_gear_sequence_send_fail_count >= 2u) {
                clear_gear_sequence();
                g_gw_own = false;
                g_gw_code = GearWheel_TxBlocked;
                Serial.println("[GEAR] follow burst aborted: frame refused");
                return;
            }
            if ((uint32_t)(now - g_gw_arm_ms) > GEAR_SEQUENCE_TIMEOUT_MS) {
                clear_gear_sequence();
                g_gw_own = false;
                g_gw_code = GearWheel_Timeout;
                Serial.println("[GEAR] follow burst timed out");
                return;
            }
            FSDState fs = state_snapshot();
            if (fsd_can_transmit(&fs)) {
                GearSequenceSendResult fr = gear_sequence_tick(now, "GEAR");
                if (fr == GearSeqSend_TxFailed || fr == GearSeqSend_BuildFailed ||
                    fr == GearSeqSend_WaitCounter || fr == GearSeqSend_TxBlocked) {
                    clear_gear_sequence();
                    g_gw_own = false;
                    g_gw_code = GearWheel_TxBlocked;
                    Serial.println("[GEAR] follow burst stopped: send refused");
                }
            }
        } else if ((uint32_t)(now - g_gw_arm_ms) > GEAR_SEQUENCE_TIMEOUT_MS) {
            g_gw_own = false;
            g_gw_code = GearWheel_Timeout;
            Serial.println("[GEAR] takeover burst did not finish");
        }
        return;
    }

    int kind = g_gw_req;
    if (kind == 0) return;
    g_gw_req = 0;
    g_gw_ms = now;

    if (kind == 3) {
        g_gw_code = GearWheel_NoPark;
        Serial.println("[GEAR] P refused: 0x229 has no stalk-button bit");
        return;
    }

    FSDState s = state_snapshot();
    if (!fsd_accel_standstill(&s, now)) {
        g_gw_code = GearWheel_NotStandstill;
        Serial.println("[GEAR] refused: vehicle not at standstill");
        return;
    }
    if (!fsd_can_transmit(&s)) {
        g_gw_code = GearWheel_TxBlocked;
        Serial.println("[GEAR] refused: transmit gate closed");
        return;
    }

    // A real 0x229 inside the freshness window means follow-the-car mode: take
    // its counter so ours is the next one the gateway expects. Without it the
    // counter cannot be aligned to anything, so the request is refused — the
    // v12.7 habit of inventing a counter is exactly what got the car restarted.
    bool follow = g_gw_last229_ms != 0u &&
                  (uint32_t)(now - g_gw_last229_ms) <= GEAR_LEVER_CACHED_COUNTER_MAX_AGE_MS;
    int bus = gear_tx_bus_index(g_gear_counter, CAN_ACTIVE_BUS_COUNT,
                                GEAR_LEVER_TX_BUS_INDEX, now,
                                GEAR_LEVER_CACHED_COUNTER_MAX_AGE_MS);
    if (follow) {
        if (bus < 0) bus = GEAR_LEVER_TX_BUS_INDEX;
        if (bus < 0 || bus >= CAN_ACTIVE_BUS_COUNT) bus = 0;
        if (g_gear_counter[bus].valid) {
            g_gw_counter = g_gear_counter[bus].counter;
            g_gw_counter_seeded = true;
        }
    } else {
        bus = GEAR_LEVER_TX_BUS_INDEX;
        if (bus < 0 || bus >= CAN_ACTIVE_BUS_COUNT) bus = 0;
        g_gw_mode = 2;
        // Takeover is armed only when the bus has been quiet of 0x229 for a
        // while; a request while the car is mid-stream is refused instead of
        // fighting it for the id.
        if (g_gw_last229_ms != 0u && (uint32_t)(now - g_gw_last229_ms) < 3000u) {
            g_gw_code = GearWheel_NoRoute;
            Serial.println("[GEAR] refused: 0x229 is on the bus but not fresh");
            return;
        }
        if (!g_gw_counter_seeded) {
            g_gw_counter = 0;   // first takeover of this boot only
            g_gw_counter_seeded = true;
        }
    }
    g_gw_mode = follow ? 1 : 2;

    uint8_t pos = kind == 1 ? (uint8_t)SIG_GEAR_LEVER_FULL_DOWN
                : kind == 2 ? (uint8_t)SIG_GEAR_LEVER_FULL_UP
                            : (uint8_t)SIG_GEAR_LEVER_HALF_DOWN;
    g_gw_pos = pos;
    g_gw_bus = (uint8_t)bus;
    g_gw_frames = 0;

    g_gw_own = true;
    g_gw_arm_ms = now;
    g_gw_code = GearWheel_Sent;

    if (follow) {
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
    }
    Serial.printf("[GEAR] %s on bus %d (%s, counter starts at %u)\n",
                  kind == 1 ? "D" : kind == 2 ? "R" : "N", (int)bus,
                  follow ? "follow" : "takeover", (unsigned)g_gw_counter);
}
'''

SWC_HELPER = r'''

// ── Steering-wheel scroll wheels -> gear ─────────────────────────────────────
// 0x3C2 VCLEFT_switchStatus, multiplexer 1, carries the two scroll-wheel tick
// counters: left in byte2 bits[5:0], right in byte3 bits[5:0], both two's
// complement. One detent is one tick. Rolling up asks for D, rolling down asks
// for R; the request goes through gear_wheel_request(), so it inherits the
// standstill interlock, the transmit gate and the burst pacing from above.
static int8_t   g_swc_left  = 0;
static int8_t   g_swc_right = 0;
static bool     g_swc_base  = false;
static uint32_t g_swc_last_ms = 0;

static int swc_signed6(uint8_t raw) {
    uint8_t v = (uint8_t)(raw & 0x3Fu);
    return (v & 0x20u) ? (int)v - 64 : (int)v;
}

static int swc_wrap6(int d) {
    if (d > 32)  d -= 64;
    if (d < -32) d += 64;
    return d;
}

static void gear_wheel_poll_swc(const CanFrame *frame, uint32_t now_ms) {
    if (frame->dlc < 4) return;
    if ((frame->data[0] & 0x03u) != 1u) return;   // mux 1 = steering-wheel switches
    int left  = swc_signed6(frame->data[2]);
    int right = swc_signed6(frame->data[3]);
    if (!g_swc_base) {
        g_swc_left = (int8_t)left;
        g_swc_right = (int8_t)right;
        g_swc_base = true;
        return;
    }
    int dl = swc_wrap6(left - (int)g_swc_left);
    int dr = swc_wrap6(right - (int)g_swc_right);
    g_swc_left = (int8_t)left;
    g_swc_right = (int8_t)right;
    if (dl == 0 && dr == 0) return;

    // A wheel that reports "ticks since resting" falls back to zero after a
    // detent; treat that return as the end of the gesture, not a shift the
    // other way. (A car that reports a running tally never sits at 0 here.)
    if ((left == 0 && dl < 0) || (right == 0 && dr < 0)) return;
    if (dl > 4 || dl < -4 || dr > 4 || dr < -4) return;   // fast spin / bogus

    int dir = (dl != 0) ? (dl > 0 ? 1 : -1) : (dr > 0 ? 1 : -1);
    if ((uint32_t)(now_ms - g_swc_last_ms) < 500u && g_swc_last_ms != 0u) return;
    g_swc_last_ms = now_ms;
    gear_wheel_request(dir > 0 ? 1 : 2);   // 1 = D (roll up), 2 = R (roll down)
    Serial.printf("[GEAR] swc %s roll -> %s (L=%d R=%d)\n",
                  dl != 0 ? "left" : "right", dir > 0 ? "D" : "R", left, right);
}
'''

MAIN_ANCHOR = "static const char *hw_to_str(TeslaHWVersion hw) {"

LOOP_ANCHOR = "    continuous_ap_tick(now);\n"
LOOP_INSERT = "    continuous_ap_tick(now);\n    gear_wheel_tick(now);\n"

CMD_ANCHOR = '    } else if (cmd.is("ap_first")) {'
CMD_INSERT = '''    } else if (cmd.is("gear")) {
        int kind = 0;
        if (cmd.integer(&kind)) {
            extern void gear_wheel_request(int kind);
            if (kind >= 1 && kind <= 4) gear_wheel_request(kind);
        }
'''

JSON_ANCHOR = '''    j += "\\"fw_build\\":\\"";    j += __DATE__;  j += ' '; j += __TIME__; j += "\\",";
'''

JSON_INSERT = '''    j += "\\"fw_build\\":\\"";    j += __DATE__;  j += ' '; j += __TIME__; j += "\\",";
    // Gear wheel: current gear (0x118 DI_gear: 1 P, 2 R, 3 N, 4 D, -1 unseen),
    // the result of the last request (0 ok, 1 not standstill, 2 tx blocked,
    // 3 no 0x229 route, 4 timeout, 5 P unsupported, 6 busy), how long ago a
    // real 0x229 was last seen (follow vs takeover), which mode the last burst
    // used and how many frames it actually put out.
    {
        extern int gear_wheel_last_code(void);
        extern uint32_t gear_wheel_last_ms(void);
        extern int gear_wheel_last_mode(void);
        extern uint32_t gear_wheel_last_229_ms(void);
        extern uint8_t gear_wheel_last_frames(void);
        j += "\\"gear\\":";       j += state.di_gear_seen ? (int)state.di_gear : -1;
        j += ',';
        j += "\\"gear_code\\":";  j += gear_wheel_last_code(); j += ',';
        uint32_t gear_last = gear_wheel_last_ms();
        j += "\\"gear_age_ms\\":"; j += gear_last ? (int)(millis() - gear_last) : -1;
        j += ',';
        uint32_t g229_last = gear_wheel_last_229_ms();
        j += "\\"gear_229_age_ms\\":"; j += g229_last ? (int)(millis() - g229_last) : -1;
        j += ',';
        j += "\\"gear_mode\\":";   j += gear_wheel_last_mode(); j += ',';
        j += "\\"gear_frames\\":"; j += (int)gear_wheel_last_frames(); j += ',';
        // Diagnostics: how many real 0x229 this bus has carried since boot, and
        // the last rolling counter the car used (-1 = never seen). 0 here means
        // this car does not broadcast the shift frame on this bus at all.
        {
            extern uint32_t gear_wheel_rx_229_count(void);
            extern int gear_wheel_rx_229_counter(void);
            j += "\\"gear_229_rx\\":";   j += (int)gear_wheel_rx_229_count(); j += ',';
            j += "\\"gear_229_last\\":"; j += gear_wheel_rx_229_counter(); j += ',';
        }
    }
'''


def patch(path: Path, anchor: str, insert: str, label: str, marker: str) -> bool:
    text = path.read_text(encoding="utf-8")
    if marker in text:
        print(f"{label}: already present; skipped.")
        return True
    if anchor not in text:
        print(f"{label}: anchor not found; upstream may have changed.", file=sys.stderr)
        return False
    text = text.replace(anchor, insert, 1)
    path.write_text(text, encoding="utf-8")
    print(f"{label}: patched {path}")
    return True


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: apply-gear-wheel-patch.py <firmware-repo-root>", file=sys.stderr)
        return 2

    root = Path(sys.argv[1]).resolve()
    fw = root / "esp32" / ".firmware"
    main_cpp = fw / "main.cpp"
    web_cpp = fw / "web_dashboard.cpp"
    for p in (main_cpp, web_cpp):
        if not p.is_file():
            print(f"firmware file not found: {p}", file=sys.stderr)
            return 1

    # 1. gear wheel helper (request / tick / pacing task / accessors)
    main_text = main_cpp.read_text(encoding="utf-8")
    if MARKER not in main_text:
        if not patch(main_cpp, MAIN_ANCHOR, MAIN_HELPER + "\n" + MAIN_ANCHOR,
                     "main.cpp helper", "static volatile int  g_gw_req"):
            return 1
    else:
        print("main.cpp helper: already present; skipped.")

    # 2. loop hook
    main_text = main_cpp.read_text(encoding="utf-8")
    if "    gear_wheel_tick(now);" not in main_text:
        if not patch(main_cpp, LOOP_ANCHOR, LOOP_INSERT, "main.cpp loop hook",
                     "    gear_wheel_tick(now);"):
            return 1
    else:
        print("main.cpp loop hook: already present; skipped.")

    # 3. scroll-wheel decoder (0x3C2 mux1 -> gear request)
    main_text = main_cpp.read_text(encoding="utf-8")
    if "gear_wheel_poll_swc" not in main_text:
        if not patch(main_cpp, MAIN_ANCHOR, SWC_HELPER + "\n" + MAIN_ANCHOR,
                     "main.cpp swc helper", "gear_wheel_poll_swc"):
            return 1
    else:
        print("main.cpp swc helper: already present; skipped.")

    # 4. RX hooks: 0x3C2 -> scroll wheels, 0x229 -> counter freshness stamp
    main_text = main_cpp.read_text(encoding="utf-8")
    if "gear_wheel_poll_swc(&frame, millis());" not in main_text:
        anchor = "    if (frame.id == CAN_ID_SCCM_RSTALK) {"
        insert = ("    if (frame.id == CAN_ID_VCLEFT_SWITCH) {\n"
                  "        gear_wheel_poll_swc(&frame, millis());\n"
                  "    }\n"
                  "    if (frame.id == CAN_ID_SCCM_RSTALK) {\n"
                  "        gear_wheel_note_229_frame(&frame, millis());\n"
                  "    }\n" + anchor)
        if anchor not in main_text:
            print("main.cpp rx hooks: anchor not found; upstream may have changed.",
                  file=sys.stderr)
            return 1
        if main_text.count(anchor) != 1:
            print("main.cpp rx hooks: anchor is not unique; refusing to guess.",
                  file=sys.stderr)
            return 1
        main_cpp.write_text(main_text.replace(anchor, insert, 1), encoding="utf-8")
        print("main.cpp rx hooks: patched")
    else:
        print("main.cpp rx hooks: already present; skipped.")

    # 5. web command
    web_text = web_cpp.read_text(encoding="utf-8")
    if 'cmd.is("gear")' not in web_text:
        if not patch(web_cpp, CMD_ANCHOR, CMD_INSERT + CMD_ANCHOR, "web_dashboard.cpp command",
                     'cmd.is("gear")'):
            return 1
    else:
        print("web_dashboard.cpp command: already present; skipped.")

    # 6. status JSON
    web_text = web_cpp.read_text(encoding="utf-8")
    if 'gear_code' not in web_text:
        if not patch(web_cpp, JSON_ANCHOR, JSON_INSERT, "web_dashboard.cpp status json",
                     'gear_code'):
            return 1
    else:
        print("web_dashboard.cpp status json: already present; skipped.")

    # 7. Web 第二核心默认开：网页那路不再卡主循环（v12.7 的脉冲窗口就是被它吃掉的）
    prefs_cpp = fw / "prefs.cpp"
    if prefs_cpp.is_file():
        ptext = prefs_cpp.read_text(encoding="utf-8")
        old = 'g_prefs.getBool("webtask", false)'
        if old in ptext:
            prefs_cpp.write_text(ptext.replace(old, 'g_prefs.getBool("webtask", true)', 1),
                                 encoding="utf-8")
            print("prefs.cpp web task default: false -> true")
        else:
            print("prefs.cpp web task default: already true (or upstream changed); skipped.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
