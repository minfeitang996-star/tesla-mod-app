# -*- coding: utf-8 -*-
"""v13.38：开前备箱改走 0x1F9 —— 不再碰 0x102

v13.37 实车失败复盘（用户截图：已发 94 帧 / 前备箱关着 / 成功 0 次，
且车门被认成开、开门双闪一直闪）。用三份录帧交叉验证：

1) 真人拉把手（d201602，4.3 s 没开箱）
   0x102 稳态帧 = 21268904FE422148，和我们发的逐字节相同 → 载荷没错。

2) 前后备箱都开的那次（d203330，14.9 s）
   0x102 全程 22B38804FE422108 一动不动 —— 把手一次都没拉，
   前备箱照样弹开。→ 0x102 根本不是开箱的必要条件。

3) 两处开箱唯一的共同点：0x1F9
   d203330  2.168 → 3.440 s  0000000000008801  （比锁舌早 61 ms）
   d211308  8.635 → 9.246 s  0000000000008801  （比锁舌早 143 ms）
   d201602 20.406 s 是 0100000000000200，前备箱没开；61 s 全流程包（tc1205）
   613 帧里 8801 一次没出现、前备箱也没开。
   → 0000000000008801 = 前备箱释放请求，10 Hz、无 counter 无 CRC，静止载荷可重放。

结论与做法：
  · 只发 0x1F9 = 00 00 00 00 00 00 88 01，50 ms 一帧，最多 2 s
  · 完全不再注入 0x102 —— 顺带根治「门被认成开、双闪一直闪」
  · 读到 0x2E1 frunkLatchStatus = OPENING/OPENED 立刻收手并记成功
  · 4 s 没反应报「超时没反应」
"""
import io, os, sys

MARK = "[v13.38]"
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
        raise SystemExit("main.cpp anchor %s hit %d" % (tag, n))
    src = src.replace(old, new, 1)


# ── 1) 状态块 + FR_SEQ → 换成 0x1F9 方案 ─────────────────────────────────
one(
    "// ── [v13.37] 开前备箱：重放盒子那份 0x102 序列 ──────────────────────────\n"
    "bool     g_fr_active = false;            // 正在重放（白名单开关）\n"
    "uint32_t g_fr_tx  = 0u;                  // 已发帧数\n"
    "uint8_t  g_fr_block = 0u;                // 0=无 3=超时没反应 6=发失败\n"
    "static uint8_t  g_fr_step = 0u;          // 当前阶段\n"
    "static uint32_t g_fr_t0   = 0u;          // 本轮起点\n"
    "static uint32_t g_fr_next = 0u;          // 下一帧时刻\n"
    "static CanBusId g_fr_bus  = CAN_BUS_PRIMARY;   // 跟随车帧的总线\n"
    "static bool     g_fr_seen = false;       // 收到过真实 0x102\n"
    "uint8_t  g_fr_latch = 0xFFu;             // 0x2E1 前备箱锁舌最近值\n"
    "uint32_t g_fr_cnt = 0u;                  // 累计成功次数\n"
    "static uint32_t g_fr_guard = 0u;         // 自己发帧后屏蔽解析\n"
    "\n"
    "typedef struct { const char *hex; uint16_t at_ms; } FR_STEP;\n"
    "static const FR_STEP FR_SEQ[] = {\n"
    "    {\"22B78804FE422148\",    0},   // 前把手位拉起\n"
    "    {\"21378904FE422148\",  120},   // 前锁舌报 OPENED\n"
    "    {\"2127890400452148\",  220},\n"
    "    {\"21268904FE422148\",  320},   // 稳态按住，一直到 9.1 s\n"
    "    {\"21228904FE422148\", 9120},   // 松手\n"
    "    {\"21328904FE422148\", 9220},\n"
    "    {\"2132890400452148\", 9320},\n"
    "    {\"2172880400452148\", 9420},\n"
    "    {\"21728804FE422148\", 9520},\n"
    "};\n"
    "#define FR_N           9u        // FR_SEQ 条数\n"
    "#define FR_END_MS      9600u\n"
    "#define FR_TIMEOUT_MS  13000u\n"
    "#define FR_GAP_MS      100u      // 与车同周期\n"
    "#define FR_FOLLOW_MS   6u        // 跟随时最小间隔\n",

    "// ── " + MARK + " 开前备箱：发 0x1F9 释放请求（不再碰 0x102）───────────────\n"
    "bool     g_fr_active = false;            // 正在发（白名单开关）\n"
    "uint32_t g_fr_tx  = 0u;                  // 已发帧数\n"
    "uint8_t  g_fr_block = 0u;                // 0=无 3=超时没反应 6=发失败\n"
    "static uint32_t g_fr_t0   = 0u;          // 本轮起点\n"
    "static uint32_t g_fr_next = 0u;          // 下一帧时刻\n"
    "static CanBusId g_fr_bus  = CAN_BUS_PRIMARY;   // 跟随车帧的总线\n"
    "static bool     g_fr_seen = false;       // 见过车发 0x1F9\n"
    "uint8_t  g_fr_latch = 0xFFu;             // 0x2E1 前备箱锁舌最近值\n"
    "uint8_t  g_fr_ec    = 0u;                // 0x1F9 最近一次 byte7 回显\n"
    "uint32_t g_fr_cnt = 0u;                  // 累计成功次数\n"
    "\n"
    "#define FR_ID          0x1F9u\n"
    "#define FR_GAP_MS      50u       // 车自己也在发 0x1F9(全 0)，我们发密一点压住\n"
    "#define FR_END_MS      2000u     // 发满 2 s 就停\n"
    "#define FR_TIMEOUT_MS  4000u     // 4 s 车没反应 → 超时\n"
    "static const uint8_t FR_RELEASE[8] =\n"
    "    {0x00u, 0x00u, 0x00u, 0x00u, 0x00u, 0x00u, 0x88u, 0x01u};\n",
    "vars")

# ── 2) 0x102 分支：去掉 v13.37 注入相关，只保留门状态解析 ─────────────────
one(
    "    } else if (frame->id == 0x102u) {                             // 左侧门锁\n"
    "        if (frame->dlc < 3) return;\n"
    "        if ((uint32_t)(millis() - g_fr_guard) < 30u) return;  // [v13.37] 自己发的帧，别当门状态\n"
    "        g_fr_seen = true;\n"
    "        g_fr_bus  = bus;\n"
    "        if (g_fr_active && (int32_t)(millis() - g_fr_next) > -FR_GAP_MS + FR_FOLLOW_MS)\n"
    "            g_fr_next = millis() + FR_FOLLOW_MS;              // [v13.37] 车刚发完，紧跟一帧盖住它\n"
    "        uint8_t lf = (uint8_t)((frame->data[1] >> 6) | ((frame->data[2] & 0x03u) << 2));\n",

    "    } else if (frame->id == 0x102u) {                             // 左侧门锁\n"
    "        if (frame->dlc < 3) return;\n"
    "        uint8_t lf = (uint8_t)((frame->data[1] >> 6) | ((frame->data[2] & 0x03u) << 2));\n",
    "102_clean")

# ── 3) 0x1F9 回显采集（放在 0x2E1 分支前）────────────────────────────────
one(
    "    if (frame->id == 0x2E1u) {                             // [v13.37] 前备箱锁舌\n",
    "    if (frame->id == 0x1F9u) {                             // " + MARK + " 释放请求回显\n"
    "        if (frame->dlc < 8) return;\n"
    "        g_fr_ec   = frame->data[7];\n"
    "        g_fr_bus  = bus;\n"
    "        g_fr_seen = true;\n"
    "        return;\n"
    "    } else if (frame->id == 0x2E1u) {                       // 前备箱锁舌\n",
    "capture_1f9")

# ── 4) 主体：白名单 + 发送 + 时序 ────────────────────────────────────────
one(
    "// ── [v13.37] 开前备箱重放 ────────────────────────────────────────────────\n"
    "bool gear_fr_allow(uint32_t id) { return id == 0x102u && g_fr_active; }\n"
    "\n"
    "static uint8_t fr_hexval(char c) {\n"
    "    if (c >= '0' && c <= '9') return (uint8_t)(c - '0');\n"
    "    if (c >= 'A' && c <= 'F') return (uint8_t)(c - 'A' + 10);\n"
    "    if (c >= 'a' && c <= 'f') return (uint8_t)(c - 'a' + 10);\n"
    "    return 0u;\n"
    "}\n"
    "\n"
    "static bool fr_send_text(uint32_t now, const char *hex) {\n"
    "    CanFrame f;\n"
    "    memset(&f, 0, sizeof(f));\n"
    "    f.id  = 0x102u;\n"
    "    f.dlc = 8u;\n"
    "    for (uint8_t i = 0; i < 8u; ++i)\n"
    "        f.data[i] = (uint8_t)((fr_hexval(hex[i * 2]) << 4) | fr_hexval(hex[i * 2 + 1]));\n"
    "    g_fr_guard = now + 30u;\n"
    "    if (!send_on_bus(g_fr_bus, f)) return false;\n"
    "    g_fr_tx++;\n"
    "    return true;\n"
    "}\n"
    "\n"
    "void fr_start(uint32_t now) {\n"
    "    g_fr_active = true;\n"
    "    g_fr_step   = 0u;\n"
    "    g_fr_t0     = now;\n"
    "    g_fr_next   = now;\n"
    "    g_fr_block  = 0u;\n"
    "    g_fr_tx     = 0u;\n"
    "}\n"
    "\n"
    "void fr_stop(void) {\n"
    "    g_fr_active = false;\n"
    "    g_fr_step   = 0u;\n"
    "    g_fr_guard  = 0u;\n"
    "}\n"
    "\n"
    "static void fr_tick(uint32_t now) {\n"
    "    if (!g_fr_active) return;\n"
    "    uint8_t l = g_fr_latch;\n"
    "    if (l == 4u || l == 1u) {                       // 车已经在开了，立刻收手\n"
    "        fr_stop();\n"
    "        g_fr_cnt++;\n"
    "        return;\n"
    "    }\n"
    "    uint32_t el = now - g_fr_t0;\n"
    "    if (el > FR_TIMEOUT_MS) { fr_stop(); g_fr_block = 3u; return; }\n"
    "    while (g_fr_step + 1u < FR_N && el >= FR_SEQ[g_fr_step + 1u].at_ms) g_fr_step++;\n"
    "    if ((int32_t)(now - g_fr_next) < 0) return;\n"
    "    if (!fr_send_text(now, FR_SEQ[g_fr_step].hex)) { fr_stop(); g_fr_block = 6u; return; }\n"
    "    g_fr_next = now + FR_GAP_MS;\n"
    "    if (el >= FR_END_MS) { fr_stop(); g_fr_block = 3u; }\n"
    "}\n"
    "\n"
    "void fr_req(void) {\n"
    "    if (g_fr_active) { fr_stop(); return; }            // 再点一次 = 取消\n"
    "    if (!g_fr_seen) { g_fr_block = 3u; return; }       // 还没见过车发 0x102\n"
    "    fr_start(millis());\n"
    "}\n"
    "\n"
    "uint8_t  fr_active_get(void) { return g_fr_active ? 1u : 0u; }\n"
    "uint32_t fr_tx_get(void)     { return g_fr_tx; }\n"
    "uint8_t  fr_block_get(void)  { return g_fr_block; }\n"
    "uint8_t  fr_latch_get(void)  { return g_fr_latch; }\n"
    "uint32_t fr_cnt_get(void)    { return g_fr_cnt; }\n",

    "// ── " + MARK + " 开前备箱：发 0x1F9 释放请求 ─────────────────────────────\n"
    "bool gear_fr_allow(uint32_t id) { return id == FR_ID && g_fr_active; }\n"
    "\n"
    "static bool fr_send(uint32_t now) {\n"
    "    CanFrame f;\n"
    "    memset(&f, 0, sizeof(f));\n"
    "    f.id  = FR_ID;\n"
    "    f.dlc = 8u;\n"
    "    for (uint8_t i = 0; i < 8u; ++i) f.data[i] = FR_RELEASE[i];\n"
    "    if (!send_on_bus(g_fr_bus, f)) return false;\n"
    "    g_fr_tx++;\n"
    "    return true;\n"
    "}\n"
    "\n"
    "void fr_start(uint32_t now) {\n"
    "    g_fr_active = true;\n"
    "    g_fr_t0     = now;\n"
    "    g_fr_next   = now;\n"
    "    g_fr_block  = 0u;\n"
    "    g_fr_tx     = 0u;\n"
    "}\n"
    "\n"
    "void fr_stop(void) {\n"
    "    g_fr_active = false;                             // 帧数保留给回执\n"
    "}\n"
    "\n"
    "static void fr_tick(uint32_t now) {\n"
    "    if (!g_fr_active) return;\n"
    "    uint8_t l = g_fr_latch;\n"
    "    if (l == 4u || l == 1u) {                       // 车已经在开了，立刻收手\n"
    "        fr_stop();\n"
    "        g_fr_cnt++;\n"
    "        return;\n"
    "    }\n"
    "    uint32_t el = now - g_fr_t0;\n"
    "    if (el > FR_TIMEOUT_MS) { fr_stop(); g_fr_block = 3u; return; }\n"
    "    if ((int32_t)(now - g_fr_next) < 0) return;\n"
    "    if (!fr_send(now)) { fr_stop(); g_fr_block = 6u; return; }\n"
    "    g_fr_next = now + FR_GAP_MS;\n"
    "    if (el >= FR_END_MS) { fr_stop(); g_fr_block = 3u; }\n"
    "}\n"
    "\n"
    "void fr_req(void) {\n"
    "    if (g_fr_active) { fr_stop(); return; }            // 再点一次 = 取消\n"
    "    if (!g_fr_seen) { g_fr_block = 3u; return; }       // 还没见过车发 0x1F9\n"
    "    fr_start(millis());\n"
    "}\n"
    "\n"
    "uint8_t  fr_active_get(void) { return g_fr_active ? 1u : 0u; }\n"
    "uint32_t fr_tx_get(void)     { return g_fr_tx; }\n"
    "uint8_t  fr_block_get(void)  { return g_fr_block; }\n"
    "uint8_t  fr_latch_get(void)  { return g_fr_latch; }\n"
    "uint32_t fr_cnt_get(void)    { return g_fr_cnt; }\n"
    "uint8_t  fr_ec_get(void)     { return g_fr_ec; }\n",
    "body")

# ── 5) loop 注释改名 ─────────────────────────────────────────────────────
one(
    "    fr_tick(now);                              // [v13.37] 开前备箱重放\n",
    "    fr_tick(now);                              // " + MARK + " 开前备箱（0x1F9）\n",
    "loop")

io.open(M, "w", encoding="utf-8", newline="\n").write(src)
print("main.cpp OK -> v13.38")

# ── web：回执补 0x1F9 回显 ────────────────────────────────────────────────
w = io.open(W, encoding="utf-8").read()


def wone(old, new, tag):
    global w
    n = w.count(old)
    if n != 1:
        raise SystemExit("web anchor %s hit %d" % (tag, n))
    w = w.replace(old, new, 1)


wone(
    "extern uint32_t fr_cnt_get(void);\n",
    "extern uint32_t fr_cnt_get(void);\n"
    "extern uint8_t  fr_ec_get(void);                                   // " + MARK + "\n",
    "web_extern")

wone(
    '    j += "\\"fr_cnt\\":";   j += (int)fr_cnt_get();     j += \',\';\n',
    '    j += "\\"fr_cnt\\":";   j += (int)fr_cnt_get();     j += \',\';   // ' + MARK + '\n'
    '    j += "\\"fr_ec\\":";    j += (int)fr_ec_get();      j += \',\';\n',
    "web_json")

io.open(W, "w", encoding="utf-8", newline="\n").write(w)
print("web_dashboard.cpp OK -> v13.38")
