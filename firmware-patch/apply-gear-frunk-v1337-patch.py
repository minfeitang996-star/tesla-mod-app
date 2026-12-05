# -*- coding: utf-8 -*-
"""v13.37：App 一键开前备箱 —— 冒充左车身，重放「门开着 + 把手摁住」的 0x102 序列

依据：2026-12-05 21:13 的盒子实录（12.5 s / 27,806 帧）
  0.03 s 平时      22 B3 88 04 FE 42 21 08
  2.506 s          22 B7 88 04 FE 42 21 48   ← 前把手位 bit10 置 1
  2.626 s          21 37 89 04 FE 42 21 48   ← 前锁舌 OPENED
  2.675 s          21 27 89 04 00 45 21 48
  2.821~11.674 s   21 26 89 04 FE 42 21 48 ×91 帧（100 ms 一帧）  ← 稳态按住
  8.778 s          0x2E1 frunkLatchStatus CLOSED(2) → OPENING(4)  ← 车自己弹开
  9.255 s          → OPENED(1)
全程 0x600 / 0x601 / 0x662 / 0x663 零帧 —— 它不是发命令，是让前车身
以为「主驾门开着、把手被摁住超过 6 秒」，然后车按自家逻辑开箱。

关键点：byte7 是逐帧变化的字节（08→48），整帧成套，必须原样照抄，不能只改 bit。

做法：
  · App 点「开前备箱」→ 按上表 100 ms 一帧重放约 9.6 s
  · 收到车真实的 0x102 就跟一帧（盖掉它的「把手=0」），尽量让前车身
    最后看到的是我们的帧
  · 一旦 0x2E1 变 OPENING/OPENED 立刻收手（不硬撑满 9.6 s）
  · 13 s 没反应就报失败，block 码进回执
  · 重放期间自己的 0x102 不参与门状态解析，避免误触发开门双闪
"""
import io, os, sys

MARK = "[v13.37]"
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


# ── 1) 前置声明（send_on_bus 白名单要用）──────────────────────────────────
one(
    "void sb_on_echo(void);                                        // [v13.32] 抢空档\n",
    "void sb_on_echo(void);                                        // [v13.32] 抢空档\n"
    "bool gear_fr_allow(uint32_t id);                              // " + MARK + " 开前备箱重放\n",
    "decl")

# ── 2) 白名单放行 ─────────────────────────────────────────────────────────
one(
    "        !gear_st_allow(frame.id) &&                           // [v13.30] 自测帧\n"
    "        !gear_hz_allow(frame.id) &&                           // [v13.34] 四门双闪帧\n"
    "        !gear_sg_allow(frame.id))                             // [v13.31] 双枪帧",
    "        !gear_st_allow(frame.id) &&                           // [v13.30] 自测帧\n"
    "        !gear_hz_allow(frame.id) &&                           // [v13.34] 四门双闪帧\n"
    "        !gear_sg_allow(frame.id) &&                           // [v13.31] 双枪帧\n"
    "        !gear_fr_allow(frame.id))                             // " + MARK + " 开前备箱帧",
    "allow")

# ── 3) 状态与帧表 ─────────────────────────────────────────────────────────
one(
    "static uint32_t g_btn_dur_ms = 8000u;    // 本次要求闪多久（毫秒，不受 60s 显示上限约束）\n",
    "static uint32_t g_btn_dur_ms = 8000u;    // 本次要求闪多久（毫秒，不受 60s 显示上限约束）\n"
    "\n"
    "// ── " + MARK + " 开前备箱：重放盒子那份 0x102 序列 ──────────────────────────\n"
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
    "vars")

# ── 4) 解析 0x2E1 前备箱锁舌 + 重放期间屏蔽自身 0x102 ──────────────────────
one(
    "static void hz_capture(const CanFrame *frame, CanBusId bus) {\n"
    "    if (frame->id == 0x118u) {",
    "static void hz_capture(const CanFrame *frame, CanBusId bus) {\n"
    "    if (frame->id == 0x2E1u) {                             // " + MARK + " 前备箱锁舌\n"
    "        if (frame->dlc < 1) return;\n"
    "        if ((frame->data[0] & 0x07u) == 0u) g_fr_latch = (uint8_t)((frame->data[0] >> 3) & 0x0Fu);\n"
    "        return;\n"
    "    } else if (frame->id == 0x118u) {",
    "capture_2e1")

one(
    "    } else if (frame->id == 0x102u) {                             // 左侧门锁\n"
    "        if (frame->dlc < 3) return;",
    "    } else if (frame->id == 0x102u) {                             // 左侧门锁\n"
    "        if (frame->dlc < 3) return;\n"
    "        if ((uint32_t)(millis() - g_fr_guard) < 30u) return;  // " + MARK + " 自己发的帧，别当门状态\n"
    "        g_fr_seen = true;\n"
    "        g_fr_bus  = bus;\n"
    "        if (g_fr_active && (int32_t)(millis() - g_fr_next) > -FR_GAP_MS + FR_FOLLOW_MS)\n"
    "            g_fr_next = millis() + FR_FOLLOW_MS;              // " + MARK + " 车刚发完，紧跟一帧盖住它",
    "capture_102")

# ── 5) 重放主体 ───────────────────────────────────────────────────────────
one(
    "// ── 对账读口（页面 JSON 用）────────────────────────────────────────────────\n",
    "// ── " + MARK + " 开前备箱重放 ────────────────────────────────────────────────\n"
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
    "uint32_t fr_cnt_get(void)    { return g_fr_cnt; }\n"
    "\n"
    "// ── 对账读口（页面 JSON 用）────────────────────────────────────────────────\n",
    "body")

# ── 5b) 门把手长拉 → 真正开前备箱（原来只计数）───────────────────────────
one(
    "static void hz_handle_tick(uint32_t now) {\n"
    "    if (g_fh_raw) {",
    "void fr_start(uint32_t now);                              // " + MARK + " 前置\n"
    "\n"
    "static void hz_handle_tick(uint32_t now) {\n"
    "    if (g_fr_active) {                             // " + MARK + " 重放期间不累计，防自触发\n"
    "        g_fh_t0 = 0u; g_fh_ms = 0u; g_fh_hot = false;\n"
    "        g_th_t0 = 0u; g_th_ms = 0u; g_th_hot = false;\n"
    "        return;\n"
    "    }\n"
    "    if (g_fh_raw) {",
    "handle_guard")

one(
    "        if (g_fh_on && !g_fh_hot && g_fh_ms >= (uint32_t)g_fs_s * 1000u) {\n"
    "            g_fh_hot = true;\n"
    "            g_fh_cnt++;                                    // 只记数：开前备箱的命令帧还没录到\n"
    "        }",
    "        if (g_fh_on && !g_fh_hot && g_fh_ms >= (uint32_t)g_fs_s * 1000u) {\n"
    "            g_fh_hot = true;\n"
    "            g_fh_cnt++;\n"
    "            fr_start(now);                                 // " + MARK + " 真开前备箱\n"
    "        }",
    "handle_fire")

# ── 6) loop ───────────────────────────────────────────────────────────────
one(
    "    hz_rev_tick(now);                          // [v13.36] 倒车闪灯\n",
    "    hz_rev_tick(now);                          // [v13.36] 倒车闪灯\n"
    "    fr_tick(now);                              // " + MARK + " 开前备箱重放\n",
    "loop")

io.open(M, "w", encoding="utf-8", newline="\n").write(src)
print("main.cpp OK -> v13.37")

# ── web：指令 + 回执 ──────────────────────────────────────────────────────
w = io.open(W, encoding="utf-8").read()


def wone(old, new, tag):
    global w
    n = w.count(old)
    if n != 1:
        raise SystemExit("web anchor %s hit %d" % (tag, n))
    w = w.replace(old, new, 1)


wone(
    "extern uint8_t  hz_src_get(void);\n",
    "extern uint8_t  hz_src_get(void);\n"
    "extern uint8_t  fr_active_get(void);                               // " + MARK + "\n"
    "extern uint32_t fr_tx_get(void);\n"
    "extern uint8_t  fr_block_get(void);\n"
    "extern uint8_t  fr_latch_get(void);\n"
    "extern uint32_t fr_cnt_get(void);\n"
    "extern void     fr_req(void);\n",
    "web_extern")

wone(
    "    } else if (cmd.is(\"hzb\")) {\n",
    "    } else if (cmd.is(\"frunk\")) {\n"
    "        // " + MARK + " 一键开前备箱（重放 0x102）\n"
    "        extern void fr_req(void);\n"
    "        fr_req();\n"
    "    } else if (cmd.is(\"hzb\")) {\n",
    "web_cmd")

wone(
    '    j += "\\"hz_src\\":";   j += (int)hz_src_get();     j += \',\';\n',
    '    j += "\\"hz_src\\":";   j += (int)hz_src_get();     j += \',\';   // ' + MARK + '\n'
    '    j += "\\"fr_act\\":";   j += (int)fr_active_get();  j += \',\';\n'
    '    j += "\\"fr_tx\\":";    j += (int)fr_tx_get();      j += \',\';\n'
    '    j += "\\"fr_bb\\":";    j += (int)fr_block_get();   j += \',\';\n'
    '    j += "\\"fr_latch\\":"; j += (int)fr_latch_get();   j += \',\';\n'
    '    j += "\\"fr_cnt\\":";   j += (int)fr_cnt_get();     j += \',\';\n',
    "web_json")

io.open(W, "w", encoding="utf-8", newline="\n").write(w)
print("web_dashboard.cpp OK -> v13.37")
