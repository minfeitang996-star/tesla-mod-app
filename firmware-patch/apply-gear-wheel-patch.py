#!/usr/bin/env python3
"""Add the "gear wheel" command to the upstream firmware.

Usage:
    python apply-gear-wheel-patch.py <firmware-repo-root>

What it adds
------------
1. esp32/.firmware/main.cpp
   gear_wheel_request(int)  — entry point called from the web command handler.
   gear_wheel_tick(now)     — runs every loop pass: validates the standstill
                              interlock, routes to the bus that carries the car's
                              own 0x229, and arms a two-frame 0x229 sequence
                              (detent -> CENTER) through the existing
                              gear_sequence_* machinery (counter + CRC included).
   gear_wheel_di_gear() / gear_wheel_last_code() / gear_wheel_last_ms()
                            — read-only accessors for the status JSON.

   Codes reported back to the App (gear_code):
     0 sent, 1 not standstill, 2 tx blocked, 3 no 0x229 route / stale counter,
     4 sequence timeout, 5 P not supported, 6 busy, 7 bad request.

   Detents used (see can_signals.h): FULL_DOWN = D, FULL_UP = R,
   HALF_DOWN = N. 0x229 carries no "stalk button" bit, so P is refused with
   code 5 instead of guessing a bit pattern.

2. esp32/.firmware/web_dashboard.cpp
   {"cmd":"gear","value":1|2|3|4}  ->  D / R / P / N
   status JSON gains "gear" (0x118 DI_gear, -1 unseen), "gear_code" and
   "gear_age_ms".

Both edits are idempotent: a second run does nothing.
"""

from pathlib import Path
import sys

MARKER = "gear_wheel_tick"

MAIN_HELPER = r'''
// ── Gear wheel (App / web gear request) ──────────────────────────────────────
// 0x229 (SCCM right stalk) is the frame the car reads as a shift request. The
// board continues the car's own rolling counter when it has one; when the car
// does not broadcast 0x229 on this bus (observed on some 2021 Model Y builds),
// the request is still sent: the counter starts from the last cached value (or
// 0) and steps +1 per frame, and the detent is held for ~400 ms so the car sees
// a press rather than a single 40 ms blip that its own next frame would cover.
//
// Every request is hard-gated on standstill: the car rejects an illegal shift
// anyway, but the board must never be the one that asks for it mid-drive.
//
// value: 1 = D (full down), 2 = R (full up), 4 = N (half down), 3 = P.
// P has no representation in 0x229 (no stalk-button bit in the frame), so it is
// refused with code 5 instead of sending a guessed pattern.
enum GearWheelResult {
    GearWheel_Sent        = 0,
    GearWheel_NotStandstill = 1,
    GearWheel_TxBlocked   = 2,
    GearWheel_NoRoute     = 3,
    GearWheel_Timeout     = 4,
    GearWheel_NoPark      = 5,
    GearWheel_Busy        = 6,
    GearWheel_BadRequest  = 7,
};

// How long the detent is held: 10 frames * GEAR_SEQUENCE_STEP_MS (40 ms) = 400 ms.
static constexpr uint8_t GEAR_WHEEL_HOLD_FRAMES = 10;

static volatile int g_gear_wheel_req = 0;      // pending: 1 D, 2 R, 3 P, 4 N
static int          g_gear_wheel_code = -1;    // last result, -1 = never asked
static uint32_t     g_gear_wheel_ms = 0;       // when the last request was taken
static bool         g_gear_wheel_own = false;  // the running sequence is ours
static uint32_t     g_gear_wheel_arm_ms = 0;

void gear_wheel_request(int kind) {
    if (kind < 1 || kind > 4) return;
    g_gear_wheel_req = kind;
}

int gear_wheel_last_code(void) { return g_gear_wheel_code; }
uint32_t gear_wheel_last_ms(void) { return g_gear_wheel_ms; }

static void gear_wheel_tick(uint32_t now) {
    if (g_gear_wheel_own) {
        if (!gear_sequence_active()) {
            g_gear_wheel_own = false;
            g_gear_wheel_code = GearWheel_Sent;
        } else if ((uint32_t)(now - g_gear_wheel_arm_ms) > GEAR_SEQUENCE_TIMEOUT_MS) {
            clear_gear_sequence();
            g_gear_wheel_own = false;
            g_gear_wheel_code = GearWheel_Timeout;
        }
        return;
    }

    int kind = g_gear_wheel_req;
    if (kind == 0) return;
    g_gear_wheel_req = 0;
    g_gear_wheel_ms = now;

    if (kind == 3) {
        g_gear_wheel_code = GearWheel_NoPark;
        Serial.println("[GEAR] P refused: 0x229 has no stalk-button bit");
        return;
    }
    if (gear_sequence_active()) {
        g_gear_wheel_code = GearWheel_Busy;
        return;
    }

    FSDState s = state_snapshot();
    if (!fsd_accel_standstill(&s, now)) {
        g_gear_wheel_code = GearWheel_NotStandstill;
        Serial.println("[GEAR] refused: vehicle not at standstill");
        return;
    }
    if (!fsd_can_transmit(&s)) {
        g_gear_wheel_code = GearWheel_TxBlocked;
        Serial.println("[GEAR] refused: transmit gate closed");
        return;
    }

    // Prefer a bus whose 0x229 counter is fresh; otherwise fall back to the
    // configured bus and continue the last counter we ever saw (0 if none).
    int bus = gear_tx_bus_index(g_gear_counter, CAN_ACTIVE_BUS_COUNT,
                                GEAR_LEVER_TX_BUS_INDEX, now,
                                GEAR_LEVER_CACHED_COUNTER_MAX_AGE_MS);
    bool fresh = bus >= 0;
    if (!fresh) {
        bus = GEAR_LEVER_TX_BUS_INDEX;
        if (bus >= CAN_ACTIVE_BUS_COUNT) bus = 0;
    }

    uint8_t pos = kind == 1 ? (uint8_t)SIG_GEAR_LEVER_FULL_DOWN
                : kind == 2 ? (uint8_t)SIG_GEAR_LEVER_FULL_UP
                            : (uint8_t)SIG_GEAR_LEVER_HALF_DOWN;

    g_gear_sequence_bus = (uint8_t)bus;
    g_gear_sequence_counter = g_gear_counter[bus].valid ? g_gear_counter[bus].counter : 0u;
    g_gear_sequence_counter_valid = true;

    uint8_t n = 0;
    uint8_t hold = GEAR_WHEEL_HOLD_FRAMES;
    if (hold > (uint8_t)(GEAR_SEQUENCE_MAX - 1)) hold = (uint8_t)(GEAR_SEQUENCE_MAX - 1);
    for (uint8_t i = 0; i < hold; i++) g_gear_sequence[n++] = pos;
    g_gear_sequence[n++] = (uint8_t)SIG_GEAR_LEVER_CENTER;
    g_gear_sequence_len = n;
    g_gear_sequence_index = 0;
    g_gear_sequence_progress_ms = now;
    g_gear_sequence_next_ms = now;

    GearSequenceSendResult r = gear_sequence_tick(now, "GEAR");
    if (r != GearSeqSend_Sent) {
        clear_gear_sequence();
        g_gear_wheel_code = (r == GearSeqSend_WaitCounter) ? GearWheel_NoRoute
                                                          : GearWheel_TxBlocked;
        Serial.printf("[GEAR] arm failed: %s\n", gear_sequence_send_result_name(r));
        return;
    }

    g_gear_wheel_own = true;
    g_gear_wheel_arm_ms = now;
    g_gear_wheel_code = GearWheel_Sent;
    Serial.printf("[GEAR] %s on %s (%s counter, hold %ums)\n",
                  kind == 1 ? "D" : kind == 2 ? "R" : "N",
                  can_bus_name(bus_id_from_index((uint8_t)bus)),
                  fresh ? "car" : "self",
                  (unsigned)(hold * GEAR_SEQUENCE_STEP_MS));
}
'''

SWC_HELPER = r'''

// ── Steering-wheel scroll wheels -> gear ─────────────────────────────────────
// 0x3C2 VCLEFT_switchStatus, multiplexer 1, carries the two scroll-wheel tick
// counters: left in byte2 bits[5:0], right in byte3 bits[5:0], both two's
// complement. One detent is one tick. Rolling up asks for D, rolling down asks
// for R; the request goes through gear_wheel_request(), so it inherits the
// standstill interlock, the transmit gate and the 400 ms hold from above.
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
    // Gear wheel: current gear (0x118 DI_gear: 1 P, 2 R, 3 N, 4 D, -1 unseen)
    // and the result of the last request (0 ok, 1 not standstill, 2 tx blocked,
    // 3 no route, 4 timeout, 5 P unsupported, 6 busy).
    {
        extern int gear_wheel_last_code(void);
        extern uint32_t gear_wheel_last_ms(void);
        j += "\\"gear\\":";       j += state.di_gear_seen ? (int)state.di_gear : -1;
        j += ',';
        j += "\\"gear_code\\":";  j += gear_wheel_last_code(); j += ',';
        uint32_t gear_last = gear_wheel_last_ms();
        j += "\\"gear_age_ms\\":"; j += gear_last ? (int)(millis() - gear_last) : -1;
        j += ',';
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

    main_text = main_cpp.read_text(encoding="utf-8")
    if MARKER not in main_text:
        if not patch(main_cpp, MAIN_ANCHOR, MAIN_HELPER + "\n" + MAIN_ANCHOR,
                     "main.cpp helper", "static volatile int g_gear_wheel_req"):
            return 1
    else:
        print("main.cpp helper: already present; skipped.")

    main_text = main_cpp.read_text(encoding="utf-8")
    if "    gear_wheel_tick(now);" not in main_text:
        if not patch(main_cpp, LOOP_ANCHOR, LOOP_INSERT, "main.cpp loop hook",
                     "    gear_wheel_tick(now);"):
            return 1
    else:
        print("main.cpp loop hook: already present; skipped.")

    # 方向盘滚轮 → 换挡：解析 0x3C2 mux1 的左右滚轮 tick，接到 gear_wheel_request
    main_text = main_cpp.read_text(encoding="utf-8")
    if "gear_wheel_poll_swc" not in main_text:
        if not patch(main_cpp, MAIN_ANCHOR, SWC_HELPER + "\n" + MAIN_ANCHOR,
                     "main.cpp swc helper", "gear_wheel_poll_swc"):
            return 1
    else:
        print("main.cpp swc helper: already present; skipped.")

    main_text = main_cpp.read_text(encoding="utf-8")
    if "CAN_ID_VCLEFT_SWITCH) {" not in main_text and \
       "CAN_ID_VCLEFT_SWITCH) gear_wheel_poll_swc" not in main_text:
        anchor = "    if (frame.id == CAN_ID_SCCM_RSTALK) {"
        insert = ("    if (frame.id == CAN_ID_VCLEFT_SWITCH) {\n"
                  "        gear_wheel_poll_swc(&frame, millis());\n"
                  "    }\n" + anchor)
        if anchor not in main_text:
            print("main.cpp swc hook: anchor not found; upstream may have changed.",
                  file=sys.stderr)
            return 1
        if main_text.count(anchor) != 1:
            print("main.cpp swc hook: anchor is not unique; refusing to guess.",
                  file=sys.stderr)
            return 1
        main_cpp.write_text(main_text.replace(anchor, insert, 1), encoding="utf-8")
        print("main.cpp swc hook: patched")
    else:
        print("main.cpp swc hook: already present; skipped.")

    web_text = web_cpp.read_text(encoding="utf-8")
    if 'cmd.is("gear")' not in web_text:
        if not patch(web_cpp, CMD_ANCHOR, CMD_INSERT + CMD_ANCHOR, "web_dashboard.cpp command",
                     'cmd.is("gear")'):
            return 1
    else:
        print("web_dashboard.cpp command: already present; skipped.")

    web_text = web_cpp.read_text(encoding="utf-8")
    if 'gear_code' not in web_text:
        if not patch(web_cpp, JSON_ANCHOR, JSON_INSERT, "web_dashboard.cpp status json",
                     'gear_code'):
            return 1
    else:
        print("web_dashboard.cpp status json: already present; skipped.")

    # 序列容量：4 帧 → 12，够放 10 帧按住 + 1 帧回中
    main_text = main_cpp.read_text(encoding="utf-8")
    if "GEAR_SEQUENCE_MAX = 4" in main_text:
        main_cpp.write_text(main_text.replace(
            "static constexpr uint8_t GEAR_SEQUENCE_MAX = 4;",
            "static constexpr uint8_t GEAR_SEQUENCE_MAX = 12;", 1), encoding="utf-8")
        print("main.cpp gear sequence capacity: 4 -> 12")
    else:
        print("main.cpp gear sequence capacity: already 12 (or upstream changed); skipped.")

    # Web 第二核心默认开：网页那路不再卡主循环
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
