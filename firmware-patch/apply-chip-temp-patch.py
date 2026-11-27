#!/usr/bin/env python3
"""Apply the ESP32-S3 internal temperature reporting patch to upstream firmware.

Usage:
    python apply-chip-temp-patch.py <firmware-repo-root>

The script is idempotent: if chip_temp_c is already present, it leaves the file
alone. It only edits esp32/.firmware/web_dashboard.cpp.
"""

from pathlib import Path
import sys

GUARD = "defined(CONFIG_IDF_TARGET_ESP32S3) || defined(ARDUINO_ESP32S3_DEV)"

INCLUDE_BLOCK = f"""#if {GUARD}
#include <driver/temp_sensor.h>
#endif
"""

HELPER_BLOCK = f"""#if {GUARD}
static bool  g_chip_temp_ok = false;
static float g_chip_temp_c  = 0.0f;

static void update_chip_temp_c(void) {{
    static bool sensor_inited = false;

    if (!sensor_inited) {{
        temp_sensor_config_t cfg = TSENS_CONFIG_DEFAULT();
        cfg.dac_offset = TSENS_DAC_L2;  // -10 ℃ ~ 80 ℃，误差约 <1 ℃
        cfg.clk_div = 6;

        if (temp_sensor_set_config(cfg) != ESP_OK ||
            temp_sensor_start() != ESP_OK) {{
            return;
        }}
        sensor_inited = true;
    }}

    float c = 0.0f;
    if (temp_sensor_read_celsius(&c) == ESP_OK) {{
        g_chip_temp_c = c;
        g_chip_temp_ok = true;
    }}
}}
#endif

"""

JSON_BLOCK = f"""#if {GUARD}
    update_chip_temp_c();
    j += "\\\"chip_temp_c\\\":";
    if (g_chip_temp_ok) {{
        j += String(g_chip_temp_c, 1);
    }} else {{
        j += "null";
    }}
    j += ',';
#else
    j += "\\\"chip_temp_c\\\":null,";
#endif
"""


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: apply-chip-temp-patch.py <firmware-repo-root>", file=sys.stderr)
        return 2

    root = Path(sys.argv[1]).resolve()
    target = root / "esp32" / ".firmware" / "web_dashboard.cpp"
    if not target.is_file():
        print(f"firmware file not found: {target}", file=sys.stderr)
        return 1

    text = target.read_text(encoding="utf-8")

    if "chip_temp_c" in text:
        print("chip_temp_c patch already present; no edit needed.")
        return 0

    include_anchor = "#include <lwip/sockets.h>\n#include <errno.h>\n"
    if include_anchor not in text:
        print("include anchor not found; upstream web_dashboard.cpp may have changed.", file=sys.stderr)
        return 1
    text = text.replace(include_anchor, include_anchor + INCLUDE_BLOCK, 1)

    helper_anchor = "static String build_json() {"
    if helper_anchor not in text:
        print("build_json anchor not found; upstream web_dashboard.cpp may have changed.", file=sys.stderr)
        return 1
    text = text.replace(helper_anchor, HELPER_BLOCK + helper_anchor, 1)

    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if "ESP.getMinFreeHeap()" in line:
            lines.insert(i + 1, JSON_BLOCK)
            break
    else:
        print("heap_min JSON anchor not found; upstream web_dashboard.cpp may have changed.", file=sys.stderr)
        return 1

    target.write_text("".join(lines), encoding="utf-8")
    print(f"patched: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
