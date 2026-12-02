# -*- coding: utf-8 -*-
"""v14.6：盲区提醒数据源（0x399 AutopilotStatus）。

Legacy/HW3 的 DAS_status 就是 0x399（921），byte0 高 4 位带左右盲区：
  bit4-5 = DAS_blindSpotRearLeft
  bit6-7 = DAS_blindSpotRearRight
  取值 0=无 1=一级 2=二级 3=SNA
（opendbc tesla_can.dbc：BO_ 921 AutopilotStatus，两信号均为 2 bit 小端）

改动三处：
  1) fsd_state.h   加 das_bl_left / das_bl_right / das_bl_seen / das_bl_ms
  2) fsd_handler     HW3 0x399 解析里读 byte0 高 4 位
  3) main.cpp        解析完盖时间戳（让 App 能判断这帧是不是新鲜的）
  4) web_dashboard   /api/status 与 WS 推送里加 bl_l / bl_r / bl_seen / bl_age_ms

打补丁顺序：… → v145 → 本脚本。
"""
import io, os, sys

ROOT = sys.argv[1].rstrip("/\\")
FW = os.path.join(ROOT, "esp32", ".firmware")


def load(rel):
    with io.open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


def save(rel, text):
    with io.open(os.path.join(ROOT, rel), "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def sub(text, old, new, label):
    if text.count(old) != 1:
        raise SystemExit("锚点不唯一或缺失：%s（出现 %d 次）" % (label, text.count(old)))
    print("%-46s OK" % label)
    return text.replace(old, new)


# ── 1) fsd_state.h：结构体字段 ─────────────────────────────────────────────
t = load("fsd_logic/fsd_state.h")
t = sub(t,
        '    bool das_hw4_status_seen;    // true once the HW4 0x39B DAS_status has been parsed\n'
        '                                 // (gate for the 0x399 hands-on fallback on HW4 trims\n'
        '                                 //  that never broadcast 0x39B, e.g. Juniper RWD on Bus 6)\n',
        '    bool das_hw4_status_seen;    // true once the HW4 0x39B DAS_status has been parsed\n'
        '                                 // (gate for the 0x399 hands-on fallback on HW4 trims\n'
        '                                 //  that never broadcast 0x39B, e.g. Juniper RWD on Bus 6)\n'
        '\n'
        '    // --- 盲区提醒 (v14.6) — 0x399 byte0 bits[5:4] 左 / bits[7:6] 右 ---\n'
        '    uint8_t  das_bl_left;        // 0=无 1=一级 2=二级 3=SNA\n'
        '    uint8_t  das_bl_right;       // 同上，右侧\n'
        '    bool     das_bl_seen;        // 已解析过 0x399 的盲区字段\n'
        '    uint32_t das_bl_ms;          // 最近一次解析的时间戳（main 里盖）\n',
        "fsd_state.h  盲区字段")
save("fsd_logic/fsd_state.h", t)

# ── 2) fsd_handler.cpp：HW3 0x399 解析 ─────────────────────────────────────
t = load("esp32/.firmware/fsd_handler.cpp")
t = sub(t,
        '    // Legacy/HW3 0x399 layout: DAS_autopilotState is byte0 low nibble.\n'
        '    state->das_ap_state =\n'
        '        frame->data[SIG_DAS_HW3_AP_STATE_BYTE] & SIG_DAS_HW3_AP_STATE_MASK;\n',
        '    // Legacy/HW3 0x399 layout: DAS_autopilotState is byte0 low nibble.\n'
        '    state->das_ap_state =\n'
        '        frame->data[SIG_DAS_HW3_AP_STATE_BYTE] & SIG_DAS_HW3_AP_STATE_MASK;\n'
        '\n'
        '    // [v14.6] 盲区提醒：同一帧 byte0 的高 4 位，左 bits[5:4] / 右 bits[7:6]。\n'
        '    // opendbc tesla_can.dbc BO_921：DAS_blindSpotRearLeft = 4|2@1+，\n'
        '    // DAS_blindSpotRearRight = 6|2@1+，0=无 1=一级 2=二级 3=SNA。\n'
        '    state->das_bl_left  = (uint8_t)((frame->data[0] >> 4) & 0x03);\n'
        '    state->das_bl_right = (uint8_t)((frame->data[0] >> 6) & 0x03);\n'
        '    state->das_bl_seen  = true;\n',
        "fsd_handler  0x399 盲区解析")
save("esp32/.firmware/fsd_handler.cpp", t)

# ── 3) main.cpp：解析完盖时间戳 ────────────────────────────────────────────
t = load("esp32/.firmware/main.cpp")
t = sub(t,
        '        state_enter();\n'
        '        fsd_handle_das_status_hw3(&g_state, &frame);\n'
        '        state_exit();\n',
        '        state_enter();\n'
        '        fsd_handle_das_status_hw3(&g_state, &frame);\n'
        '        g_state.das_bl_ms = now;   // [v14.6] 盲区新鲜度\n'
        '        state_exit();\n',
        "main.cpp     盲区时间戳")
save("esp32/.firmware/main.cpp", t)

# ── 4) web_dashboard.cpp：状态 JSON ───────────────────────────────────────
t = load("esp32/.firmware/web_dashboard.cpp")
t = sub(t,
        '    j += "\\"cp_type_tx\\":";     j += state.cp_type_tx_count;              j += \',\';\n',
        '    j += "\\"cp_type_tx\\":";     j += state.cp_type_tx_count;              j += \',\';\n'
        '    // [v14.6] 盲区提醒（0x399）：给车控助手左右两条灯条用。-1 = 还没收到过该帧。\n'
        '    j += "\\"bl_l\\":";          j += state.das_bl_seen ? (int)state.das_bl_left  : -1; j += \',\';\n'
        '    j += "\\"bl_r\\":";          j += state.das_bl_seen ? (int)state.das_bl_right : -1; j += \',\';\n'
        '    j += "\\"bl_seen\\":";       j += state.das_bl_seen ? "true" : "false"; j += \',\';\n'
        '    {\n'
        '        uint32_t bl_now_ms = millis();\n'
        '        j += "\\"bl_age_ms\\":"; j += state.das_bl_seen ? (long)(bl_now_ms - state.das_bl_ms) : -1L; j += \',\';\n'
        '    }\n',
        "web_dashboard 状态 JSON 加盲区字段")
save("esp32/.firmware/web_dashboard.cpp", t)

# ── 5) 自查 ───────────────────────────────────────────────────────────────
checks = [
    ("fsd_logic/fsd_state.h", "das_bl_left"),
    ("esp32/.firmware/fsd_handler.cpp", "das_bl_right = "),
    ("esp32/.firmware/main.cpp", "g_state.das_bl_ms = now"),
    ("esp32/.firmware/web_dashboard.cpp", "\\\"bl_l\\\":"),
]
for rel, needle in checks:
    body = load(rel)
    if needle not in body:
        raise SystemExit("自查失败：%s 里没有 %s" % (rel, needle))
print("自查：四处改动齐全")
