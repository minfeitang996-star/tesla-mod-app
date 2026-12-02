# -*- coding: utf-8 -*-
"""v14.0 full-FSD merge patch.

Adds the one feature the sender's firmware has and upstream a0aa1ec does not:
TLSSC No-Reboot — cache the patched 0x331 (DAS AP config) payload in NVS and
re-send it once per boot on the first 0x331 sighting, so the restore survives
the car's sleep/wake cycle without touching the board.

Anchors are post-temp/led-patch text; run this after those two.
"""
import io, sys
from pathlib import Path

if len(sys.argv) != 2:
    print("usage: apply-fsd-merge-nr-patch.py <firmware-repo-root>", file=sys.stderr)
    raise SystemExit(2)

root = Path(sys.argv[1]).resolve()
fw = root / "esp32" / ".firmware"


def edit(path, pairs):
    p = fw / path
    text = io.open(p, encoding="utf-8").read()
    for label, old, new in pairs:
        n = text.count(old)
        print("%-52s %s" % (label, "OK" if n == 1 else "FAIL(%d)" % n))
        assert n == 1, label
        text = text.replace(old, new)
    io.open(p, "w", encoding="utf-8", newline="\n").write(text)


# ── 1. prefs.h：对外声明 ─────────────────────────────────────────────────────
edit("prefs.h", [(
    "prefs.h size_t 头",
    '#pragma once\n#include "fsd_handler.h"',
    '#pragma once\n#include <stddef.h>   // size_t for the TLSSC payload cache API\n#include "fsd_handler.h"'
), (
    "prefs.h 声明",
    "bool prefs_namespace_exists(const char *ns);",
    """bool prefs_namespace_exists(const char *ns);

/** TLSSC No-Reboot: cached patched 0x331 payload, survives reboot/deep sleep.
 *  Returns true only when a full 8-byte payload was stored by a previous boot. */
bool prefs_tnr_load(uint8_t *out, size_t n);

/** Store the patched 0x331 payload so the next boot can replay it. */
void prefs_tnr_save(const uint8_t *in, size_t n);"""
)])

# ── 2. prefs.cpp：实现（追加到文件末尾）──────────────────────────────────────
p = fw / "prefs.cpp"
text = io.open(p, encoding="utf-8").read()
text += """
// ── TLSSC No-Reboot payload cache (v14.0) ────────────────────────────────────
// Key "t331" in the same namespace as the toggles. 8 raw bytes, no checksum
// fix-up: the payload is the car's own frame with only byte0 rewritten, exactly
// what the RX-side TLSSC Restore already puts back on the bus.
bool prefs_tnr_load(uint8_t *out, size_t n) {
    if (!prefs_namespace_exists(NS)) return false;
    Preferences p;
    if (!p.begin(NS, /*readOnly=*/true)) return false;
    size_t len = p.getBytesLength("t331");
    bool ok = (len == n) && (p.getBytes("t331", out, n) == n);
    p.end();
    return ok;
}

void prefs_tnr_save(const uint8_t *in, size_t n) {
    Preferences p;
    if (!p.begin(NS, /*readOnly=*/false)) return;
    p.putBytes("t331", in, n);
    p.end();
}
"""
io.open(p, "w", encoding="utf-8", newline="\n").write(text)
print("%-52s %s" % ("prefs.cpp 追加实现", "OK"))

# ── 3. main.cpp：缓存 + 一次性回放 + 接线 ────────────────────────────────────
edit("main.cpp", [
    (
        "main.cpp 回放模块",
        """static bool send_generated_frame(CanBusId bus, const CanFrame &frame) {
    return send_on_bus(bus, frame);
}""",
        """static bool send_generated_frame(CanBusId bus, const CanFrame &frame) {
    return send_on_bus(bus, frame);
}

// ── TLSSC No-Reboot (v14.0) ──────────────────────────────────────────────────
// The car latches its DAS AP-config right after a sleep/wake, often before our
// first live 0x331 is parsed. TLSSC Restore alone only rewrites frames in flight,
// so after a wake the tier is lost until the user toggles again. We keep the last
// patched payload in NVS and put it back on the car's bus once per boot, on the
// first 0x331 sighting — same shape as the sender's "TLSSC No-Reboot".
static uint8_t  g_tnr_cache[CAN_FRAME_MAX_DATA_LEN];
static bool     g_tnr_have = false;
static bool     g_tnr_done = false;
static uint32_t g_tnr_replay_ok = 0;
static uint32_t g_tnr_replay_fail = 0;

static void tnr_cache_boot_load() {
    g_tnr_have = prefs_tnr_load(g_tnr_cache, CAN_FRAME_MAX_DATA_LEN);
    if (g_tnr_have)
        Serial.println("[TLSSC-NR] cached 0x331 payload loaded; will replay once on first sight");
}

static void tnr_cache_store(const CanFrame &f) {
    if (f.dlc != CAN_FRAME_MAX_DATA_LEN) return;
    memcpy(g_tnr_cache, f.data, CAN_FRAME_MAX_DATA_LEN);
    if (!g_tnr_have) Serial.println("[TLSSC-NR] first patched 0x331 cached");
    g_tnr_have = true;
    prefs_tnr_save(g_tnr_cache, CAN_FRAME_MAX_DATA_LEN);
}

static void tnr_replay_once(CanBusId bus, bool allow, bool restore_on) {
    if (g_tnr_done) return;
    g_tnr_done = true;                       // one attempt per boot, pass or fail
    if (!g_tnr_have || !allow || !restore_on) return;
    CanFrame out;
    memset(&out, 0, sizeof(out));
    out.id  = CAN_ID_DAS_AP_CONFIG;
    out.dlc = CAN_FRAME_MAX_DATA_LEN;
    memcpy(out.data, g_tnr_cache, CAN_FRAME_MAX_DATA_LEN);
    bool sent = send_on_bus(bus, out);
    if (sent) g_tnr_replay_ok++; else g_tnr_replay_fail++;
    Serial.printf("[TLSSC-NR] replay on boot/wake: %s (ok=%lu fail=%lu)\\n",
                  sent ? "sent" : "FAILED",
                  (unsigned long)g_tnr_replay_ok, (unsigned long)g_tnr_replay_fail);
}"""
    ),
    (
        "main.cpp 0x331 分支接线",
        """    if (frame.id == CAN_ID_DAS_AP_CONFIG) {
        CanFrame f = frame;
        state_enter();
        bool modified = fsd_handle_tlssc_restore(&g_state, &f);
        state_exit();
        if (modified && tx && fresh) send_on_bus(bus, f);
        return;
    }""",
        """    if (frame.id == CAN_ID_DAS_AP_CONFIG) {
        CanFrame f = frame;
        state_enter();
        bool modified = fsd_handle_tlssc_restore(&g_state, &f);
        bool restore_on = g_state.tlssc_restore;
        state_exit();
        tnr_replay_once(bus, tx && fresh, restore_on);
        if (modified && tx && fresh) send_on_bus(bus, f);
        if (modified) tnr_cache_store(f);
        return;
    }"""
    ),
    (
        "main.cpp 启动加载",
        "    prefs_load(&g_state);",
        "    prefs_load(&g_state);\n    tnr_cache_boot_load();   // TLSSC No-Reboot 缓存",
    ),
])

print("done: TLSSC No-Reboot merged")
