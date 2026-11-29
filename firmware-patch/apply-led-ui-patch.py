#!/usr/bin/env python3
"""Apply the on-board RGB status-LED ("breathing") patch to upstream firmware.

Usage:
    python apply-led-ui-patch.py <firmware-repo-root>

What it does
  1. led.h      : declares led_breath() / led_tick() / led_ui_enabled() /
                  led_ui_set_enabled() and the two breathing periods.
  2. led.cpp    : breathing pulses (triangle wave on the NeoPixel brightness),
                  NVS-persisted on/off flag (namespace "ledui", key "on").
  3. main.cpp   : update_led() drives breathing instead of a flat colour, and
                  loop() ticks the animation.
  4. web_dashboard.cpp: status field "led_ui" + command "led_ui" (on/off).

The script is idempotent: if led_ui_enabled is already present in main.cpp it
leaves everything alone. Run it after the chip-temp and gear-wheel patches.
"""

from pathlib import Path
import sys

LED_H_DECLS = """
// ── On-board RGB status LED ("breathing") ────────────────────────────────────
#define LED_BREATH_SLOW_MS  2600u   // phone NOT linked (red)
#define LED_BREATH_MID_MS   1500u   // phone linked (green)
#define LED_BREATH_TX_MS    1100u   // transmitting frames (blue)
#define LED_BREATH_FAST_MS   800u   // traffic was there, now lost (red)
#define LED_BREATH_LO          2u   // brightness floor  (2/255, nearly dark)
#define LED_BREATH_HI         70u   // brightness ceiling (70/255, clearly visible)
void led_breath(LedColor color, uint32_t period_ms);
void led_tick(uint32_t now_ms);
bool led_ui_enabled();
void led_ui_set_enabled(bool on);
void led_set_pin(int pin);          // runtime pin, persisted in NVS "ledui"/"pin"
int  led_pin_current();
void led_test_start(uint32_t ms, bool breath);   // ignores the on/off switch
void led_link_touch();              // called on every App /api/status poll
bool led_link_online();             // true while the App polled us recently
"""

LED_CPP_INCLUDES = """#include <Preferences.h>
"""

# Globals + accessors. Placed right after the includes so led_set() can clear
# the breath state for every board.
LED_CPP_GLOBALS = """
// [LED-UI] breathing state; the on/off flag survives a reboot in NVS "ledui".
static LedColor g_breath_color   = LED_OFF;
static uint32_t g_breath_period  = 0;
static uint32_t g_led_last_tick  = 0;
static bool     g_led_ui_on      = true;
static int      g_led_pin        = 48;      // YN038/DevKitC-1: RGB on GPIO48 (worked on this board)
static uint32_t g_led_test_until = 0;
static bool     g_led_test_breath = false;
"""

LED_CPP_BREATH = """
#if !defined(BOARD_TTGO_DISPLAY) && (PIN_LED >= 0)
static uint32_t led_pixel_color(LedColor color) {
    switch (color) {
        case LED_BLUE:   return g_strip.Color(  0,   0, 255);
        case LED_GREEN:  return g_strip.Color(  0, 255,   0);
        case LED_YELLOW: return g_strip.Color(255, 200,   0);
        case LED_RED:    return g_strip.Color(255,   0,   0);
        case LED_WHITE:  return g_strip.Color(255, 255, 255);
        default:         return 0;
    }
}

bool led_ui_enabled() { return g_led_ui_on; }

void led_ui_set_enabled(bool on) {
    g_led_ui_on     = on;
    g_breath_period = 0;
    if (!on) {
        g_strip.setBrightness(0);
        led_fill(0);
        g_strip.show();
    }
    Preferences p;
    if (p.begin("ledui", false)) {
        p.putBool("on", on);
        p.end();
    }
}

void led_set_pin(int pin) {
    if (pin < -1 || pin > 48) pin = -1;      // -1 = detached, no LED driven
    g_led_pin       = pin;
    g_breath_period = 0;
    g_led_test_until = 0;
    if (pin < 0) {
        g_strip.setBrightness(0);
        led_fill(0);
        g_strip.show();
    } else {
        g_strip.setPin((uint8_t)pin);        // rebind the data line at runtime
        g_strip.begin();
        g_strip.setBrightness(LED_BRIGHT_NORMAL);
        led_fill(0);
        g_strip.show();
    }
    Preferences p;
    if (p.begin("ledui", false)) {
        p.putInt("pin", pin);
        p.end();
    }
}

int  led_pin_current() { return g_led_pin; }

void led_test_start(uint32_t ms, bool breath) {
    g_led_test_until  = millis() + (ms ? ms : 3000u);
    if (g_led_test_until == 0) g_led_test_until = 1;
    g_led_test_breath = breath;
    g_led_last_tick = 0;
}

void led_breath(LedColor color, uint32_t period_ms) {
    if (!g_led_ui_on) return;
    if (g_led_pin < 0) return;
    if (period_ms == 0) { g_breath_period = 0; return; }
    if (g_breath_color != color || g_breath_period != period_ms) {
        g_breath_color  = color;
        g_breath_period = period_ms;
    }
}

void led_tick(uint32_t now_ms) {
    // Self test runs on its own, even with the user switch off.
    if (g_led_test_until != 0) {
        if ((int32_t)(now_ms - g_led_test_until) >= 0) {
            g_led_test_until = 0;
            g_led_last_tick  = 0;
        } else {
            if ((uint32_t)(now_ms - g_led_last_tick) < 25u) return;
            g_led_last_tick = now_ms;
            if (g_led_pin >= 0) {
                uint8_t b = LED_BRIGHT_FULL;
                if (g_led_test_breath) {
                    const uint32_t per = LED_BREATH_MID_MS;
                    float ph  = (float)(now_ms % per) / (float)per;
                    float tri = (ph < 0.5f) ? (ph * 2.0f) : (1.0f - ph) * 2.0f;
                    b = (uint8_t)(LED_BREATH_LO + tri * (LED_BREATH_HI - LED_BREATH_LO));
                }
                g_strip.setBrightness(b ? b : 1);
                led_fill(led_pixel_color(LED_WHITE));
                g_strip.show();
            }
            return;
        }
    }
    if (!g_led_ui_on || g_led_pin < 0 || g_breath_period == 0) return;
    // ~40 Hz is plenty for a breath and keeps the NeoPixel writes cheap.
    if ((uint32_t)(now_ms - g_led_last_tick) < 25u) return;
    g_led_last_tick = now_ms;
    float phase = (float)(now_ms % g_breath_period) / (float)g_breath_period;
    float tri   = (phase < 0.5f) ? (phase * 2.0f) : (1.0f - phase) * 2.0f;
    uint8_t b   = (uint8_t)(LED_BREATH_LO + tri * (LED_BREATH_HI - LED_BREATH_LO));
    g_strip.setBrightness(b ? b : 1);
    led_fill(led_pixel_color(g_breath_color));
    g_strip.show();
}
#else
bool led_ui_enabled() { return g_led_ui_on; }
void led_ui_set_enabled(bool on) { g_led_ui_on = on; }
void led_set_pin(int pin) { g_led_pin = pin; }
int  led_pin_current() { return g_led_pin; }
void led_test_start(uint32_t, bool) {}
void led_breath(LedColor, uint32_t) {}
void led_tick(uint32_t) {}
#endif
"""

LED_INIT_LOAD = """    {   // [LED-UI] restore the user's on/off choice + LED pin (default: on, env pin)
        Preferences p;
        if (p.begin("ledui", true)) {
            g_led_ui_on = p.getBool("on", true);
            g_led_pin   = p.getInt("pin", 48);
            p.end();
        }
    }
#if !defined(BOARD_TTGO_DISPLAY) && (PIN_LED >= 0)
    if (g_led_pin >= 0 && g_led_pin != PIN_LED) g_strip.setPin((uint8_t)g_led_pin);
#endif
"""

LED_SET_CLEAR = """    g_breath_period = 0;   // a flat colour ends any running breath
"""

UPDATE_LED_OLD = """static void update_led() {
    FSDState s = state_snapshot();
    if (g_factory_reset_armed) {
        led_set(LED_WHITE);
        return;
    }
    if (s.rx_count == 0 && millis() > WIRING_WARN_MS) {
        led_set(LED_RED);
    } else if (s.tesla_ota_in_progress) {
        led_set(LED_YELLOW);
    } else if (s.op_mode == OpMode_Active) {
        led_set(LED_GREEN);
    } else {
        led_set(LED_BLUE);
    }
}"""

UPDATE_LED_NEW = """static void update_led() {
    FSDState s = state_snapshot();

    if (!led_ui_enabled()) {           // user switched the LED off in the App
        led_set(LED_OFF);
        return;
    }
    if (g_factory_reset_armed) {
        led_set(LED_WHITE);            // solid white while reset is armed
        return;
    }
    if (s.tesla_ota_in_progress) {
        led_set(LED_YELLOW);           // OTA: solid amber
        return;
    }
    if (s.op_mode == OpMode_Active) {
        led_breath(LED_BLUE, LED_BREATH_TX_MS);      // transmitting frames: blue
        return;
    }
    if (led_link_online()) {
        led_breath(LED_GREEN, LED_BREATH_MID_MS);    // phone linked: green breath
        return;
    }
    led_breath(LED_RED, LED_BREATH_SLOW_MS);         // phone gone: slow red breath
}"""

WEB_INCLUDE = '#include "led.h"\n'

# Must live after <Arduino.h> (millis()); placed at file scope in web_dashboard.cpp.
WEB_LINK_FUNCS = """
// [LED-UI] "phone is linked" signal: the App polls /api/status every 2 s, so
// every status build refreshes this timestamp. No poll for 5 s = App gone.
static uint32_t g_led_link_ms = 0;
void led_link_touch() {
    g_led_link_ms = millis();
    if (g_led_link_ms == 0) g_led_link_ms = 1;
}
bool led_link_online() {
    return g_led_link_ms != 0 && (uint32_t)(millis() - g_led_link_ms) < 5000u;
}
"""

WEB_JSON = """    led_link_touch();   // [LED-UI] the App just polled us: mark the link alive
    // [LED-UI] on-board RGB status LED on/off + pin (user settings, persisted in NVS)
    j += "\\"led_ui\\":";       j += led_ui_enabled() ? "true" : "false";  j += ',';
    j += "\\"led_pin\\":";      j += led_pin_current();                  j += ',';
    j += "\\"led_link\\":";     j += led_link_online() ? "true" : "false"; j += ',';
"""

WEB_CMD = """    } else if (cmd.is("led_ui")) {
        bool enabled;
        if (cmd.boolean(&enabled)) {
            led_ui_set_enabled(enabled);
            Serial.printf("[Web] LED UI: %s\\n", enabled ? "ON" : "OFF");
        }
    } else if (cmd.is("led_pin")) {
        int pin;
        if (cmd.integer(&pin)) {
            led_set_pin(pin);
            Serial.printf("[Web] LED pin: %d\\n", pin);
        }
    } else if (cmd.is("led_test")) {
        int mode;
        if (cmd.integer(&mode)) {
            if (mode == 2)      led_test_start(6000u, true);    // 6 s breathing demo
            else if (mode == 1) led_test_start(3000u, false);   // 3 s solid white
            Serial.printf("[Web] LED test mode %d (pin %d)\\n", mode, led_pin_current());
        }
"""


def fail(msg: str) -> int:
    print(msg, file=sys.stderr)
    return 1


def find_line(lines, needle, start=0):
    for i in range(start, len(lines)):
        if needle in lines[i]:
            return i
    return -1


def main() -> int:
    if len(sys.argv) != 2:
        return fail("usage: apply-led-ui-patch.py <firmware-repo-root>")

    root = Path(sys.argv[1]).resolve()
    fw = root / "esp32" / ".firmware"
    led_h = fw / "led.h"
    led_cpp = fw / "led.cpp"
    main_cpp = fw / "main.cpp"
    web_cpp = fw / "web_dashboard.cpp"
    for f in (led_h, led_cpp, main_cpp, web_cpp):
        if not f.is_file():
            return fail(f"firmware file not found: {f}")

    main_text = main_cpp.read_text(encoding="utf-8")
    if "led_ui_enabled" in main_text:
        print("led-ui patch already present; no edit needed.")
        return 0

    # ── led.h: declarations ──────────────────────────────────────────────────
    text = led_h.read_text(encoding="utf-8")
    if "#include <stdint.h>" not in text:
        anchor = "#pragma once\n"
        if anchor not in text:
            return fail("led.h pragma anchor not found")
        text = text.replace(anchor, anchor + "\n#include <stdint.h>\n", 1)

    if "LED_BREATH_SLOW_MS" not in text:
        anchor = "void led_init();"
        if anchor not in text:
            return fail("led.h anchor not found")
        text = text.replace(anchor, LED_H_DECLS.strip("\n") + "\n\n" + anchor, 1)

    led_h_text = text

    # ── led.cpp: NVS include, globals, breath implementation, set() reset ────
    text = led_cpp.read_text(encoding="utf-8")
    if LED_CPP_INCLUDES.strip() not in text:
        anchor = "#include <Arduino.h>\n"
        if anchor not in text:
            return fail("led.cpp Arduino include anchor not found")
        text = text.replace(anchor, anchor + LED_CPP_INCLUDES, 1)

    if "g_breath_period" not in text:
        # Must live OUTSIDE the NeoPixel guard: the #else stub branch below
        # still reads the flag on boards without a smart LED.
        anchor = "#include <Preferences.h>\n"
        if anchor not in text:
            return fail("led.cpp globals anchor not found")
        text = text.replace(anchor, anchor + LED_CPP_GLOBALS, 1)

        # Cancel breathing whenever a flat colour is set.
        anchor = "void led_set(LedColor color) {\n"
        if anchor not in text:
            return fail("led.cpp led_set anchor not found")
        text = text.replace(anchor, anchor + LED_SET_CLEAR, 1)

        # Restore the persisted switch inside led_init().
        anchor = "void led_init() {\n"
        if anchor not in text:
            return fail("led.cpp led_init anchor not found")
        text = text.replace(anchor, anchor + LED_INIT_LOAD, 1)

        text = text.rstrip("\n") + "\n" + LED_CPP_BREATH

    led_cpp_text = text

    # ── main.cpp: breathing state machine + tick in loop() ───────────────────
    if UPDATE_LED_OLD not in main_text:
        return fail("main.cpp update_led() body not found (upstream may have changed)")
    main_text = main_text.replace(UPDATE_LED_OLD, UPDATE_LED_NEW, 1)

    lines = main_text.splitlines(keepends=True)
    i = find_line(lines, "    update_led();")
    if i < 0:
        return fail("main.cpp loop() update_led() call not found")
    if "led_tick" not in lines[i + 1]:
        lines.insert(i + 1, "    led_tick(now);\n")
    main_text = "".join(lines)

    # ── web_dashboard.cpp: status field + command ────────────────────────────
    text = web_cpp.read_text(encoding="utf-8")
    if '#include "led.h"' not in text:
        anchor = '#include "web_cmd.h"\n'
        if anchor not in text:
            return fail("web_dashboard.cpp include anchor not found")
        text = text.replace(anchor, anchor + WEB_INCLUDE, 1)

    lines = text.splitlines(keepends=True)

    if "led_link_touch" not in text:
        j = find_line(lines, "#include <Arduino.h>")
        if j < 0:
            return fail("web_dashboard.cpp Arduino.h anchor not found")
        lines.insert(j + 1, WEB_LINK_FUNCS)

    i = find_line(lines, "uptime_s;")   # JSON emitter line only (page JS uses d.uptime_s)
    if i < 0:
        return fail("web_dashboard.cpp uptime_s JSON anchor not found")
    lines.insert(i + 1, WEB_JSON)

    i = find_line(lines, 'cmd.is("mcp_rx_task")')
    if i < 0:
        return fail("web_dashboard.cpp mcp_rx_task command anchor not found")
    lines.insert(i, WEB_CMD)

    web_text = "".join(lines)

    # All edits succeeded: write everything, so a failure cannot leave the tree
    # half-patched.
    led_h.write_text(led_h_text, encoding="utf-8")
    led_cpp.write_text(led_cpp_text, encoding="utf-8")
    main_cpp.write_text(main_text, encoding="utf-8")
    web_cpp.write_text(web_text, encoding="utf-8")

    print("patched: led.h, led.cpp, main.cpp, web_dashboard.cpp")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
