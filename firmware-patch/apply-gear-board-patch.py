#!/usr/bin/env python3
"""Turn the already-patched firmware into the GEAR-ONLY board build (v12.9).

Usage:
    python apply-gear-board-patch.py <firmware-repo-root>

Run it AFTER apply-chip-temp-patch.py / apply-gear-wheel-patch.py /
apply-led-ui-patch.py, and build with -DGEAR_BOARD_ONLY=1
(e.g. PLATFORMIO_BUILD_FLAGS=-DGEAR_BOARD_ONLY=1).

Everything it adds is inside #ifdef GEAR_BOARD_ONLY, so a build without that
flag is byte-for-byte the old firmware.

Why a separate board
--------------------
0x229 (SCCM right stalk) lives on the Vehicle CAN pair (X179 pins 9/10), while
the EAP/FSD frames live on another pair (13/14). One single-bus Waveshare board
cannot do both at once, so this second board carries the gear work only and the
first board keeps EAP. They must be told apart on the phone, hence a different
hotspot name, a different subnet and a hard ban on every non-0x229 frame.

What it changes
------------------------
1. esp32/.firmware/main.cpp — send_on_bus(): single TX chokepoint where every
   injected/modified frame is handed to the driver. Under the flag only 0x229
   passes; 0x3FD autopilot control, 0x3EE, the 0x370 nag echo, track-mode,
   precondition and the rewritten car frames are dropped before the driver,
   so the car cannot receive one EAP/FSD frame from this board.

2. esp32/.firmware/main.cpp — right after prefs_load(): fixed identity, no
   matter what NVS the board already holds:
       AP name  Tesla-Gear   (FSD board keeps Tesla-FSD)
       AP pass  unchanged (default 12345678)
       no STA attempt, hostname tesla-gear
       op_mode Active, every FSD feature disarmed

3. esp32/.firmware/wifi_manager.cpp — softAPConfig(192.168.5.1/24) before the
   AP comes up. ESP-IDF's DHCP server follows the AP subnet automatically, so
   phones land on 192.168.5.x and never collide with the FSD board's 192.168.4.x.

4. esp32/.firmware/web_dashboard.cpp + http_can_stream.cpp — the hardcoded
   192.168.4.1 fallbacks become 192.168.5.1 so the page/log tells the truth.

The edits are idempotent: a second run does nothing.
"""

from pathlib import Path
import sys

MARKER = "GEAR_BOARD_ONLY"

TX_GUARD_ANCHOR = "static bool send_on_bus(CanBusId bus, const CanFrame &frame) {\n"
TX_GUARD_INSERT = '''static bool send_on_bus(CanBusId bus, const CanFrame &frame) {
#ifdef GEAR_BOARD_ONLY
    // Gear board: this ESP32 is the shift-lever sender and nothing else. Every
    // FSD/EAP frame the upstream feature builds (0x3FD autopilot control, 0x3EE,
    // the 0x370 nag echo, track-mode, precondition, the rewritten car frames)
    // is dropped here, before the driver, so the car can never receive an
    // EAP/FSD frame from this board. 0x229 alone passes.
    if (frame.id != CAN_ID_SCCM_RSTALK) return false;
#endif
'''

IDENTITY_ANCHOR = "    prefs_load(&g_state);\n"
IDENTITY_INSERT = '''    prefs_load(&g_state);
#ifdef GEAR_BOARD_ONLY
    // Fixed identity: whatever NVS this board already holds, it comes up as the
    // gear board. Its own AP name so the phone never confuses it with the FSD
    // board, and 192.168.5.x so both boards can be powered at the same time.
    strlcpy(g_state.wifi_ssid, "Tesla-Gear", sizeof(g_state.wifi_ssid));
    strlcpy(g_state.wifi_hostname, "tesla-gear", sizeof(g_state.wifi_hostname));
    g_state.wifi_sta_ssid[0] = '\\0';   // never try to join a router
    g_state.wifi_sta_pass[0] = '\\0';
    g_state.wifi_hidden     = false;
    // The App gates its D/R/N buttons on op_mode == 1, and the gear burst needs
    // the transmit gate open. Both are true here by design; the chokepoint in
    // send_on_bus() is what actually keeps the bus clean.
    g_state.op_mode                 = OpMode_Active;
    g_state.nag_killer              = false;
    g_state.suppress_speed_chime    = false;
    g_state.fsd_unlock              = false;
    g_state.force_fsd               = false;
    g_state.continuous_ap           = false;
    g_state.precondition            = false;
    g_state.track_mode_inject       = false;
    g_state.hw3_speed_override      = false;
    Serial.println("[GEAR-BOARD] AP \\"Tesla-Gear\\" 192.168.5.1 | TX = 0x229 only");
#endif
'''

AP_ANCHOR = "    WiFi.mode(WIFI_AP);\n"
AP_INSERT = '''    WiFi.mode(WIFI_AP);
#ifdef GEAR_BOARD_ONLY
    // Fixed subnet 192.168.5.1/24 — the ESP-IDF DHCP server derives its lease
    // range from this netif address, so phones get 192.168.5.x and never clash
    // with the FSD board sitting on 192.168.4.1.
    {
        IPAddress ap_ip(192, 168, 5, 1);
        IPAddress ap_gw(192, 168, 5, 1);
        IPAddress ap_mask(255, 255, 255, 0);
        if (!WiFi.softAPConfig(ap_ip, ap_gw, ap_mask)) {
            Serial.println("[WiFi] softAPConfig(192.168.5.1) failed");
        }
    }
#endif
'''

WEB_HOST_OLD = "location.host||location.hostname||'192.168.4.1'"
WEB_HOST_NEW = "location.host||location.hostname||'192.168.5.1'"

STREAM_HOST_OLD = "http://192.168.4.1:%u/stream"
STREAM_HOST_NEW = "http://192.168.5.1:%u/stream"


def patch_once(path: Path, anchor: str, insert: str, label: str, marker: str) -> bool:
    text = path.read_text(encoding="utf-8")
    if marker in text:
        print(f"{label}: already present; skipped.")
        return True
    if anchor not in text:
        print(f"{label}: anchor not found; upstream may have changed.", file=sys.stderr)
        return False
    if text.count(anchor) != 1:
        print(f"{label}: anchor is not unique ({text.count(anchor)}); refusing to guess.",
              file=sys.stderr)
        return False
    path.write_text(text.replace(anchor, insert, 1), encoding="utf-8")
    print(f"{label}: patched {path.name}")
    return True


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: apply-gear-board-patch.py <firmware-repo-root>", file=sys.stderr)
        return 2

    root = Path(sys.argv[1]).resolve()
    fw = root / "esp32" / ".firmware"
    main_cpp = fw / "main.cpp"
    wifi_cpp = fw / "wifi_manager.cpp"
    web_cpp = fw / "web_dashboard.cpp"
    stream_cpp = fw / "http_can_stream.cpp"
    for p in (main_cpp, wifi_cpp):
        if not p.is_file():
            print(f"firmware file not found: {p}", file=sys.stderr)
            return 1

    # 1. TX chokepoint: 0x229 only
    if not patch_once(main_cpp, TX_GUARD_ANCHOR, TX_GUARD_INSERT,
                      "main.cpp tx chokepoint", "frame.id != CAN_ID_SCCM_RSTALK"):
        return 1

    # 2. Fixed identity after NVS load
    if not patch_once(main_cpp, IDENTITY_ANCHOR, IDENTITY_INSERT,
                      "main.cpp fixed identity", 'strlcpy(g_state.wifi_ssid, "Tesla-Gear"'):
        return 1

    # 3. Fixed AP subnet
    if not patch_once(wifi_cpp, AP_ANCHOR, AP_INSERT,
                      "wifi_manager.cpp fixed subnet", "softAPConfig(ap_ip, ap_gw, ap_mask)"):
        return 1

    # 4. Cosmetic: hardcoded 192.168.4.1 fallbacks -> the gear board's address
    if web_cpp.is_file():
        t = web_cpp.read_text(encoding="utf-8")
        if WEB_HOST_OLD in t:
            web_cpp.write_text(t.replace(WEB_HOST_OLD, WEB_HOST_NEW, 1), encoding="utf-8")
            print("web_dashboard.cpp host fallback: 192.168.4.1 -> 192.168.5.1")
        else:
            print("web_dashboard.cpp host fallback: nothing to change; skipped.")
    if stream_cpp.is_file():
        t = stream_cpp.read_text(encoding="utf-8")
        if STREAM_HOST_OLD in t:
            stream_cpp.write_text(t.replace(STREAM_HOST_OLD, STREAM_HOST_NEW, 1), encoding="utf-8")
            print("http_can_stream.cpp serial url: 192.168.4.1 -> 192.168.5.1")
        else:
            print("http_can_stream.cpp serial url: nothing to change; skipped.")

    print("gear-board patch done. Build needs -D" + MARKER + "=1")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
