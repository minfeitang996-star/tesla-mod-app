#!/usr/bin/env python3
"""Gear-board v13: per-wheel shift binding + a detent long enough to land.

Run AFTER apply-gear-wheel-patch.py and apply-gear-board-patch.py.

What it changes on the already-patched tree:

1. main.cpp — the App's 挡位滚轮 settings (总开关 / 左滚轮 / 右滚轮) are pushed
   to the board over /api/cmd and persisted in their own NVS namespace ("gear").
   Before this the firmware accepted a detent from *either* wheel, so picking a
   side in the App changed nothing, and 总开关 was phone-only.

2. main.cpp — the detent burst goes from 3 frames @40 ms to 6 frames @20 ms
   (~120 ms of held "full down", paced at the car's own 0x229 rate), and a
   transient send failure (lost arbitration / ALLTXBUSY on a ~2.8k fps bus) is
   retried on the next step instead of aborting the burst after the second
   failure. That abort is what made one scroll equal exactly one 0x229 on the
   wire ("发送 26 → 27") with nothing shifting.

3. config.h — GEAR_SEQUENCE_STEP_MS 40 -> 20.

4. web_dashboard.cpp — "swc_on" / "swc_left" / "swc_right" in /api/status, and
   the swc / swc_left / swc_right commands.

Idempotent: each replacement is keyed on a string that only exists in the
un-patched (v12.9) output or only in the patched one, so a second run is a
no-op.
"""

from pathlib import Path
import sys

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else "firmware")


def sub(path: Path, old: str, new: str, label: str) -> bool:
    text = path.read_text(encoding="utf-8")
    if new in text:                      # already patched
        return True
    if text.count(old) != 1:
        print(f"{label}: anchor count={text.count(old)}; upstream changed?",
              file=sys.stderr)
        return False
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    print(f"{label}: patched")
    return True


SWC_STATE = """// ── Which scroll wheel shifts (and whether the wheel path is on) ──────────────
// The App's 挡位滚轮 settings (总开关 / 左滚轮 / 右滚轮) are pushed here through
// /api/cmd and persisted in their own NVS namespace, so the board — not the
// phone — decides which detents may shift. Before this the firmware accepted
// every tick from either wheel, which is why picking one side in the App made
// no difference. Default: wheel path on, right wheel only.
static Preferences g_swc_prefs;
static bool g_swc_prefs_ready = false;
static bool g_swc_on          = true;
static bool g_swc_left_on     = false;
static bool g_swc_right_on    = true;

static void gear_swc_prefs_load() {
    if (g_swc_prefs_ready) return;
    g_swc_prefs_ready = true;
    if (g_swc_prefs.begin("gear", false)) {
        g_swc_on       = g_swc_prefs.getBool("on",   true);
        g_swc_left_on  = g_swc_prefs.getBool("swcL", false);
        g_swc_right_on = g_swc_prefs.getBool("swcR", true);
    }
}

static void gear_swc_prefs_store() {
    if (!g_swc_prefs_ready) return;
    g_swc_prefs.putBool("on",   g_swc_on);
    g_swc_prefs.putBool("swcL", g_swc_left_on);
    g_swc_prefs.putBool("swcR", g_swc_right_on);
}

bool gear_swc_enabled(void)       { gear_swc_prefs_load(); return g_swc_on; }
bool gear_swc_left_enabled(void)  { gear_swc_prefs_load(); return g_swc_on && g_swc_left_on; }
bool gear_swc_right_enabled(void) { gear_swc_prefs_load(); return g_swc_on && g_swc_right_on; }

void gear_swc_set_enabled(bool on) {
    gear_swc_prefs_load();
    g_swc_on = on;
    gear_swc_prefs_store();
}

void gear_swc_set_left(bool on) {
    gear_swc_prefs_load();
    g_swc_left_on = on;
    gear_swc_prefs_store();
}

void gear_swc_set_right(bool on) {
    gear_swc_prefs_load();
    g_swc_right_on = on;
    gear_swc_prefs_store();
}

static int8_t   g_swc_left  = 0;"""

CMD_SNIPPET = """    } else if (cmd.is("swc")) {
        // 挡位滚轮总开关：关掉后板子不再认任何滚轮档位（App 的开关真正落到板子上）
        bool enabled;
        if (cmd.boolean(&enabled)) {
            extern void gear_swc_set_enabled(bool on);
            gear_swc_set_enabled(enabled);
            Serial.printf("[Web] gear wheel: %s\\n", enabled ? "ON" : "OFF");
        }
    } else if (cmd.is("swc_left")) {
        bool enabled;
        if (cmd.boolean(&enabled)) {
            extern void gear_swc_set_left(bool on);
            gear_swc_set_left(enabled);
            Serial.printf("[Web] left scroll wheel shifts: %s\\n", enabled ? "ON" : "OFF");
        }
    } else if (cmd.is("swc_right")) {
        bool enabled;
        if (cmd.boolean(&enabled)) {
            extern void gear_swc_set_right(bool on);
            gear_swc_set_right(enabled);
            Serial.printf("[Web] right scroll wheel shifts: %s\\n", enabled ? "ON" : "OFF");
        }"""

JSON_SNIPPET = """        {
            extern bool gear_swc_enabled(void);
            extern bool gear_swc_left_enabled(void);
            extern bool gear_swc_right_enabled(void);
            j += "\\"swc_on\\":";      j += gear_swc_enabled() ? 1 : 0; j += ',';
            j += "\\"swc_left\\":";    j += gear_swc_left_enabled() ? 1 : 0; j += ',';
            j += "\\"swc_right\\":";   j += gear_swc_right_enabled() ? 1 : 0; j += ',';
        }"""


def main() -> int:
    ok = True
    main_cpp = ROOT / "esp32" / ".firmware" / "main.cpp"
    config_h = ROOT / "esp32" / ".firmware" / "config.h"
    web_cpp = ROOT / "esp32" / ".firmware" / "web_dashboard.cpp"

    for p in (main_cpp, config_h, web_cpp):
        if not p.exists():
            print(f"missing {p}", file=sys.stderr)
            return 1

    # 1) Preferences.h
    ok &= sub(main_cpp,
              '#include "prefs.h"\n#include "ota_verify.h"',
              '#include "prefs.h"\n#include <Preferences.h>   // gear-wheel side selection (own NVS namespace)\n#include "ota_verify.h"',
              "main.cpp Preferences include")

    # 2) sequence capacity
    ok &= sub(main_cpp,
              "static constexpr uint8_t GEAR_SEQUENCE_MAX = 4;",
              "static constexpr uint8_t GEAR_SEQUENCE_MAX = 8;   // 6 detent frames + CENTER, head-room for retries",
              "main.cpp sequence capacity")

    # 3) detent length + guard
    ok &= sub(main_cpp,
              "static constexpr uint8_t  GEAR_WHEEL_POS_FRAMES     = 3;\n"
              "// Hard stop for the whole burst, whatever the pacing task is doing.\n"
              "static constexpr uint32_t GEAR_WHEEL_BURST_GUARD_MS = 400u;",
              "// A detent: 6 frames of the target position at the car's own 0x229 rate (~20 ms),\n"
              "// i.e. ~120 ms of held \"full down\". Three frames silently became one on a busy\n"
              "// bus; six give the arbitration loss/retry budget room to still land a detent.\n"
              "static constexpr uint8_t  GEAR_WHEEL_POS_FRAMES     = 6;\n"
              "// Hard stop for the whole burst, whatever the pacing task is doing.\n"
              "static constexpr uint32_t GEAR_WHEEL_BURST_GUARD_MS = 600u;\n"
              "// How many failed sends one detent may absorb before it is given up on. A\n"
              "// loaded bus loses arbitration for a frame now and then; aborting after the\n"
              "// second failure is exactly what turned a detent back into \"one frame on the\n"
              "// wire, nothing shifts\".\n"
              "static constexpr uint32_t GEAR_WHEEL_TX_RETRY_BUDGET = 6u;",
              "main.cpp detent frames")

    # 4) retry pacing
    ok &= sub(main_cpp,
              "    GearSequenceSendResult result = send_gear_position_for_sequence(gear_pos, name);\n"
              "    if (result != GearSeqSend_Sent) {\n"
              "        g_gear_sequence_send_fail_count++;\n"
              "        return result;\n"
              "    }",
              "    GearSequenceSendResult result = send_gear_position_for_sequence(gear_pos, name);\n"
              "    if (result != GearSeqSend_Sent) {\n"
              "        g_gear_sequence_send_fail_count++;\n"
              "        // Retry the same frame on the next step instead of hammering the driver:\n"
              "        // a lost arbitration / ALLTXBUSY on a loaded bus is transient.\n"
              "        g_gear_sequence_next_ms = millis() + GEAR_SEQUENCE_STEP_MS;\n"
              "        return result;\n"
              "    }",
              "main.cpp retry pacing")

    # 5) follow burst tolerance
    ok &= sub(main_cpp,
              "            if (g_gear_sequence_send_fail_count >= 2u) {",
              "            if (g_gear_sequence_send_fail_count >= GEAR_WHEEL_TX_RETRY_BUDGET) {",
              "main.cpp follow retry budget")

    ok &= sub(main_cpp,
              "                GearSequenceSendResult fr = gear_sequence_tick(now, \"GEAR\");\n"
              "                if (fr == GearSeqSend_TxFailed || fr == GearSeqSend_BuildFailed ||\n"
              "                    fr == GearSeqSend_WaitCounter || fr == GearSeqSend_TxBlocked) {",
              "                GearSequenceSendResult fr = gear_sequence_tick(now, \"GEAR\");\n"
              "                // TxFailed is retried on the next step (bus arbitration loss is\n"
              "                // normal at ~2.8k fps); only a hard refusal aborts the burst.\n"
              "                if (fr == GearSeqSend_BuildFailed || fr == GearSeqSend_TxBlocked) {",
              "main.cpp follow abort condition")

    # 6) selection state block
    ok &= sub(main_cpp, "static int8_t   g_swc_left  = 0;", SWC_STATE, "main.cpp swc state")

    # 6b) load the binding at boot so the wheel filter is right before the first App call
    ok &= sub(main_cpp,
              "    prefs_load(&g_state);\n",
              "    prefs_load(&g_state);\n"
              "    gear_swc_prefs_load();   // 滚轮换挡绑定（独立 NVS 命名空间）\n",
              "main.cpp boot load")

    # 7) filter disabled wheels
    ok &= sub(main_cpp,
              "    int dir = (dl != 0) ? (dl > 0 ? 1 : -1) : (dr > 0 ? 1 : -1);",
              "    // Only the wheel(s) the user bound to shifting may move the gear.\n"
              "    if (!g_swc_on) return;\n"
              "    if (!g_swc_left_on)  dl = 0;\n"
              "    if (!g_swc_right_on) dr = 0;\n"
              "    if (dl == 0 && dr == 0) return;\n"
              "\n"
              "    int dir = (dl != 0) ? (dl > 0 ? 1 : -1) : (dr > 0 ? 1 : -1);",
              "main.cpp wheel filter")

    # 8) config step
    ok &= sub(config_h,
              "#define GEAR_SEQUENCE_STEP_MS 40u  // Gap between generated 0x229 press/release sequence frames",
              "#define GEAR_SEQUENCE_STEP_MS 20u  // Gap between generated 0x229 frames (= the car's own 50 Hz 0x229 rate)",
              "config.h step")

    # 9) status json
    ok &= sub(web_cpp,
              """        j += "\\"gear_mode\\":";   j += gear_wheel_last_mode(); j += ',';
        j += "\\"gear_frames\\":"; j += (int)gear_wheel_last_frames(); j += ',';""",
              """        j += "\\"gear_mode\\":";   j += gear_wheel_last_mode(); j += ',';
        j += "\\"gear_frames\\":"; j += (int)gear_wheel_last_frames(); j += ',';
""" + JSON_SNIPPET,
              "web status json")

    # 10) commands
    ok &= sub(web_cpp,
              """    } else if (cmd.is("gear")) {
        int kind = 0;
        if (cmd.integer(&kind)) {
            extern void gear_wheel_request(int kind);
            if (kind >= 1 && kind <= 4) gear_wheel_request(kind);
        }""",
              """    } else if (cmd.is("gear")) {
        int kind = 0;
        if (cmd.integer(&kind)) {
            extern void gear_wheel_request(int kind);
            if (kind >= 1 && kind <= 4) gear_wheel_request(kind);
        }
""" + CMD_SNIPPET,
              "web commands")

    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
