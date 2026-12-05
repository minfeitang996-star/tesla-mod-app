# -*- coding: utf-8 -*-
"""v13.36：倒车闪灯
- 读 0x118 DI_gear（byte2 bit5|3，R=2），挂 R 触发、退出 R 收手
- 复用 v13.35 已经验收的按钮路径（0x3C2 hazardButtonPressed），前后一起亮
- 和开门闪灯共用一个双闪状态机，用 g_hz_src 标记谁在请求，互相让位不互踩
- App 键：rv=开关，rs=封顶秒数（0=一直闪到退出 R）
"""
import io, os, sys

MARK = "[v13.36]"

BASE = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")


def locate(base):
    for c in (base, os.path.join(base, "esp32", ".firmware")):
        m = os.path.join(c, "main.cpp")
        w = os.path.join(c, "web_dashboard.cpp")
        if os.path.isfile(m) and os.path.isfile(w):
            return m, w
    raise SystemExit("main.cpp / web_dashboard.cpp not found under %r" % base)


M, W = locate(BASE)

src = io.open(M, encoding="utf-8").read()


def one(old, new, tag):
    global src
    n = src.count(old)
    if n != 1:
        raise SystemExit("main.cpp anchor %s hit %d (expect 1)" % (tag, n))
    src = src.replace(old, new, 1)


# ── 1) 新增状态变量 ────────────────────────────────────────────────────────
one(
    "static uint32_t g_th_cnt  = 0;\n",
    "static uint32_t g_th_cnt  = 0;\n"
    "// ── " + MARK + " 倒车闪灯 ────────────────────────────────────────────────────\n"
    "bool     g_rv_on   = false;              // App：挂 R 就闪\n"
    "uint16_t g_rv_sec  = 0u;                 // 封顶秒数，0=一直闪到退出 R\n"
    "static uint8_t  g_rv_gear = 0u;          // 最近一次 DI_gear\n"
    "static bool     g_rv_seen = false;       // 收到过 0x118\n"
    "static bool     g_rv_hot  = false;       // 本轮已经因倒车触发过\n"
    "static uint8_t  g_rv_retry = 0u;         // 续闪次数（门闪完了还挂在 R 上）\n"
    "static uint32_t g_rv_next = 0;           // 续闪节流\n"
    "uint32_t g_rv_cnt  = 0;                  // 累计触发次数\n"
    "static uint8_t  g_hz_src  = 0u;          // 当前双闪请求源 1=门 2=倒车 3=手动\n"
    "static uint32_t g_btn_dur_ms = 8000u;    // 本次要求闪多久（毫秒，不受 60s 显示上限约束）\n",
    "vars")

# ── 2) hz_capture 里读挡位 ─────────────────────────────────────────────────
one(
    "static void hz_capture(const CanFrame *frame, CanBusId bus) {\n"
    "    if (frame->id == 0x102u) {",
    "static void hz_capture(const CanFrame *frame, CanBusId bus) {\n"
    "    if (frame->id == 0x118u) {                             // " + MARK + " 挡位 DI_gear\n"
    "        if (frame->dlc < 3) return;\n"
    "        g_rv_gear = (uint8_t)((frame->data[2] >> 5) & 0x07u);\n"
    "        g_rv_seen = true;\n"
    "        return;\n"
    "    } else if (frame->id == 0x102u) {",
    "capture_gear")

# ── 3) hz_btn_start 记下毫秒与来源（手动=3）────────────────────────────────
one(
    "    g_hz_dur_s  = (uint16_t)((dur_ms + 999u) / 1000u);\n"
    "    g_hz_armed  = false;",
    "    g_hz_dur_s  = (uint16_t)((dur_ms + 999u) / 1000u > 60u ? 60u : (dur_ms + 999u) / 1000u);\n"
    "    g_btn_dur_ms = dur_ms;                        // " + MARK + " 真实时长另存\n"
    "    g_hz_src    = 3u;                             // " + MARK + " 手动触发\n"
    "    g_hz_armed  = false;",
    "btnstart_vars")

# ── 4) HZB_WAIT 用真实时长 ─────────────────────────────────────────────────
one(
    "    if (dur_ms > 60000u) dur_ms = 60000u;\n"
    "    g_hz_dur_s  = (uint16_t)((dur_ms + 999u) / 1000u > 60u ? 60u : (dur_ms + 999u) / 1000u);",
    "    if (dur_ms > 600000u) dur_ms = 600000u;      // " + MARK + " 倒车要能挂很久\n"
    "    g_hz_dur_s  = (uint16_t)((dur_ms + 999u) / 1000u > 60u ? 60u : (dur_ms + 999u) / 1000u);",
    "btnstart_cap")

one(
    "            g_btn_end  = now + (uint32_t)g_hz_dur_s * 1000u;",
    "            g_btn_end  = now + g_btn_dur_ms;           // " + MARK + " 倒车可能很长，别被 60s 截断",
    "btn_end")

# ── 5) 请求源调度：放在 hz_force 之后（此时 hz_start / hz_btn_start 都已可见）──
one(
    "void hz_force(uint32_t ms) { hz_start(millis(), ms); }\n",
    "void hz_force(uint32_t ms) { hz_start(millis(), ms); }\n"
    "\n"
    "// ── " + MARK + " 双闪请求调度：门 / 倒车 / 手动共用一套，谁先来谁占 ──────────────\n"
    "static bool hz_req_start(uint32_t dur_ms, uint8_t src) {\n"
    "    if (dur_ms < 1000u)   dur_ms = 1000u;\n"
    "    if (dur_ms > 600000u) dur_ms = 600000u;\n"
    "    if (g_btn_busy || g_hz_active) {\n"
    "        if (g_hz_src == src) {                     // 同一个源：只续期，不重按\n"
    "            if (g_btn_busy && g_btn_st == HZB_RUN)      g_btn_end   = millis() + dur_ms;\n"
    "            else if (g_hz_active && !g_hz_step)         g_hz_end_ms = millis() + dur_ms;\n"
    "            return true;\n"
    "        }\n"
    "        return false;                              // 别人占着，别抢\n"
    "    }\n"
    "    if (g_btn_use) {\n"
    "        hz_btn_start(dur_ms);\n"
    "        g_hz_src = src;\n"
    "        return true;\n"
    "    }\n"
    "    hz_start(millis(), dur_ms);                    // 车不认按钮：退回灌帧\n"
    "    g_hz_src = src;\n"
    "    return true;\n"
    "}\n"
    "\n"
    "static void hz_req_stop(uint8_t src) {\n"
    "    if (g_hz_src != src) return;                   // 不是自己在占，别关别人的灯\n"
    "    if (g_btn_busy) {\n"
    "        if (g_btn_st == HZB_RUN) {\n"
    "            g_btn_st = HZB_OFF; g_btn_n = 0u; g_btn_next = millis();\n"
    "            g_btn_t0 = millis(); g_btn_offtry = 0u;\n"
    "        } else if (g_btn_st == HZB_PRESS || g_btn_st == HZB_REL || g_btn_st == HZB_WAIT) {\n"
    "            g_btn_dur_ms = 1u;              // 抬手走完流程，一进 RUN 立刻关，别留按下状态\n"
    "        }\n"
    "    } else if (g_hz_active) {\n"
    "        g_hz_step = 1u; g_hz_tail = 0u; g_hz_next_ms = millis();\n"
    "    }\n"
    "    g_hz_src = 0u;\n"
    "}\n"
    "\n"
    "// ── " + MARK + " 倒车闪灯：挂 R 触发，退出 R 收手 ────────────────────────────────\n"
    "static void hz_rev_tick(uint32_t now) {\n"
    "    bool rev = g_rv_seen && g_rv_gear == 2u;\n"
    "    if (!g_rv_on) {                                // App 关了：正在因倒车闪的立刻收\n"
    "        if (g_rv_hot) { g_rv_hot = false; g_rv_retry = 0u; hz_req_stop(2u); }\n"
    "        return;\n"
    "    }\n"
    "    if (rev) {\n"
    "        if (!g_rv_hot) {                           // 刚挂进 R\n"
    "            g_rv_hot = true; g_rv_retry = 0u; g_rv_cnt++;\n"
    "            uint32_t dur = g_rv_sec ? (uint32_t)g_rv_sec * 1000u : 600000u;\n"
    "            hz_req_start(dur, 2u);\n"
    "            g_rv_next = now + 500u;\n"
    "            return;\n"
    "        }\n"
    "        // 还挂在 R 上，但门那条闪完收手了 → 续上（最多续 3 次，防死循环）\n"
    "        if (g_rv_retry < 3u && g_hz_src == 0u && !g_btn_busy && !g_hz_active &&\n"
    "            g_hz_car_hz == 0u && (int32_t)(now - g_rv_next) >= 0) {\n"
    "            g_rv_next = now + 800u;\n"
    "            uint32_t dur = g_rv_sec ? (uint32_t)g_rv_sec * 1000u : 600000u;\n"
    "            if (hz_req_start(dur, 2u)) g_rv_retry++;\n"
    "        }\n"
    "        return;\n"
    "    }\n"
    "    if (g_rv_hot) {                                // 退出 R\n"
    "        g_rv_hot = false; g_rv_retry = 0u;\n"
    "        hz_req_stop(2u);\n"
    "    }\n"
    "}\n",
    "sched")

# ── 6) hz_tick 启动段改走调度 ──────────────────────────────────────────────
one(
    "    if (g_btn_use) {                                       // [v13.35] 先试按钮路径\n"
    "        g_btn_busy  = true;\n"
    "        g_btn_st    = HZB_PRESS;\n"
    "        g_btn_n     = 0u;\n"
    "        g_btn_next  = now;\n"
    "        g_btn_path  = 0u;\n"
    "        g_btn_block = 0u;\n"
    "        g_btn_zero_ms = 0u;\n"
    "        g_hz_armed  = false;\n"
    "        g_hz_trig++;\n"
    "        return;\n"
    "    }\n"
    "    hz_start(now, (uint32_t)g_hz_dur_s * 1000u);",
    "    if (hz_req_start((uint32_t)g_hz_dur_s * 1000u, 1u)) g_hz_armed = false;  // " + MARK + " 门走统一调度；被倒车占着就不清武装",
    "tick_start")

# ── 7) 状态机自己收工时释放来源标记 ────────────────────────────────────────
one(
    "    if (g_btn_st == HZB_FAIL) {              // 任何失败都收敛：放弃按钮路径，交给注入兜底\n"
    "        if (g_btn_path == 0u) g_btn_path = 2u;\n"
    "        g_btn_use  = false;                  // 本次上电不再反复按按钮\n"
    "        g_btn_st   = HZB_IDLE;\n"
    "        g_btn_busy = false;\n"
    "    }\n"
    "}",
    "    if (g_btn_st == HZB_FAIL) {              // 任何失败都收敛：放弃按钮路径，交给注入兜底\n"
    "        if (g_btn_path == 0u) g_btn_path = 2u;\n"
    "        g_btn_use  = false;                  // 本次上电不再反复按按钮\n"
    "        g_btn_st   = HZB_IDLE;\n"
    "        g_btn_busy = false;\n"
    "    }\n"
    "    if (!g_btn_busy && g_btn_st == HZB_IDLE && !g_hz_active && g_hz_src != 0u) {\n"
    "        g_hz_src = 0u;                       // " + MARK + " 到点/被关，释放来源\n"
    "    }\n"
    "}",
    "release")

# ── 8) 剩余秒数对按钮路径也算 ──────────────────────────────────────────────
one(
    "uint32_t hz_left_s_get(void) {\n"
    "    if (!g_hz_active || g_hz_step) return 0u;",
    "uint32_t hz_left_s_get(void) {\n"
    "    if (g_btn_busy && g_btn_st == HZB_RUN) {       // " + MARK + " 按钮路径接管后也报剩余\n"
    "        int32_t l = (int32_t)(g_btn_end - millis());\n"
    "        return l > 0 ? (uint32_t)l / 1000u : 0u;\n"
    "    }\n"
    "    if (!g_hz_active || g_hz_step) return 0u;",
    "left_s")

# ── 9) multicfg 认 rv / rs ─────────────────────────────────────────────────
one(
    "    g_fs_s = (uint16_t)fs;\n"
    "    g_ts_s = (uint16_t)ts;\n"
    "}",
    "    g_fs_s = (uint16_t)fs;\n"
    "    g_ts_s = (uint16_t)ts;\n"
    "    // " + MARK + " 倒车闪灯\n"
    "    g_rv_on = hz_cfg_int(s, \"rv\", g_rv_on ? 1 : 0) != 0;\n"
    "    int rs = hz_cfg_int(s, \"rs\", (int)g_rv_sec);\n"
    "    if (rs < 0)   rs = 0;\n"
    "    if (rs > 120) rs = 120;\n"
    "    g_rv_sec = (uint16_t)rs;\n"
    "}",
    "cfg")

# ── 10) 读口 ───────────────────────────────────────────────────────────────
one(
    "uint32_t hz_th_cnt_get(void)   { return g_th_cnt; }\n",
    "uint32_t hz_th_cnt_get(void)   { return g_th_cnt; }\n"
    "uint8_t  rv_on_get(void)       { return g_rv_on ? 1u : 0u; }        // " + MARK + "\n"
    "uint8_t  rv_gear_get(void)     { return g_rv_seen ? g_rv_gear : 0xFFu; }\n"
    "uint32_t rv_cnt_get(void)      { return g_rv_cnt; }\n"
    "uint8_t  hz_src_get(void)      { return g_hz_src; }\n",
    "getters")

# ── 11) loop 里跑倒车判定 ──────────────────────────────────────────────────
one(
    "    hz_btn_tick_pub(now);                      // [v13.35] 按钮路径 + 把手长拉\n",
    "    hz_btn_tick_pub(now);                      // [v13.35] 按钮路径 + 把手长拉\n"
    "    hz_rev_tick(now);                          // " + MARK + " 倒车闪灯\n",
    "loop")

io.open(M, "w", encoding="utf-8", newline="\n").write(src)
print("main.cpp OK -> v13.36")

# ── web_dashboard.cpp：回执字段 ────────────────────────────────────────────
w = io.open(W, encoding="utf-8").read()


def wone(old, new, tag):
    global w
    n = w.count(old)
    if n != 1:
        raise SystemExit("web anchor %s hit %d" % (tag, n))
    w = w.replace(old, new, 1)


wone(
    "extern uint32_t hz_th_cnt_get(void);\n",
    "extern uint32_t hz_th_cnt_get(void);\n"
    "extern uint8_t  rv_on_get(void);                                   // " + MARK + "\n"
    "extern uint8_t  rv_gear_get(void);\n"
    "extern uint32_t rv_cnt_get(void);\n"
    "extern uint8_t  hz_src_get(void);\n",
    "web_extern")

wone(
    '    j += "\\"th_cnt\\":";   j += (int)hz_th_cnt_get();  j += \',\';\n',
    '    j += "\\"th_cnt\\":";   j += (int)hz_th_cnt_get();  j += \',\';\n'
    '    j += "\\"rv_on\\":";    j += (int)rv_on_get();      j += \',\';   // ' + MARK + '\n'
    '    j += "\\"rv_gear\\":";  j += (int)rv_gear_get();    j += \',\';\n'
    '    j += "\\"rv_cnt\\":";   j += (int)rv_cnt_get();     j += \',\';\n'
    '    j += "\\"hz_src\\":";   j += (int)hz_src_get();     j += \',\';\n',
    "web_json")

io.open(W, "w", encoding="utf-8", newline="\n").write(w)
print("web_dashboard.cpp OK -> v13.36")
