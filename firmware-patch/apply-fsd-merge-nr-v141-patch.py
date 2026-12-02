# -*- coding: utf-8 -*-
r"""v14.1-fsd：上电静默 + 按需补发 + 0x331/收帧可观测。

必须打在 apply-fsd-merge-nr-r1-patch.py 之后（整条链：
chip-temp → led-ui → nr → nr-r1 → 本补丁）。

本补丁只做四件事，全部围绕"上电别撞车、收不到能看见"：

1. 上电静默期（TX_BOOT_QUIET_MS=2000）。所有注入帧统一走 send_on_bus 这一个出口，
   静默期内在这里一律挡掉、只计数不发；同时取消"上电立刻切 Active"，
   到点再切。目的是：板子/车唤醒那一瞬间，总线上不会出现我们任何一帧，
   DAS 不会被我们撞重启。
2. 补发改为"按需"：
   - 车上那帧跟缓存一致 → 根本不补（说明车没丢配置）
   - 只有不一致（真丢了）才补；成功一次就收手，失败才重试，最小间隔 300ms
   - 仍是最多 3 次
3. 新增可观测字段（/api/status）：
   can331_seen / can331_age（见过 0x331 几次、距今多少秒，-1=从没见到）
   rx_total / rx_drop（收帧总数、控制器丢弃数）
   tx_held（静默期挡掉的帧数）
4. 上电先把 CAN TX 引脚置于输入上拉，避免收发器上电瞬间的总线毛刺（TWAI 板）。

用法：python apply-fsd-merge-nr-v141-patch.py <firmware-repo-root>
"""
import io, sys
from pathlib import Path

if len(sys.argv) != 2:
    print("usage: apply-fsd-merge-nr-v141-patch.py <firmware-repo-root>", file=sys.stderr)
    raise SystemExit(2)

root = Path(sys.argv[1]).resolve()
fw = root / "esp32" / ".firmware"


def edit(path, pairs):
    p = fw / path
    text = io.open(p, encoding="utf-8").read()
    for label, old, new in pairs:
        n = text.count(old)
        print("%-56s %s" % (label, "OK" if n == 1 else "FAIL(%d)" % n))
        assert n == 1, label
        text = text.replace(old, new, 1)
    io.open(p, "w", encoding="utf-8", newline="\n").write(text)


edit("main.cpp", [
    # ── 1) 静默期开关 + 计数（必须放在 send_on_bus 之前）────────────────────
    (
        "main.cpp 静默期全局",
        "static bool send_on_bus(CanBusId bus, const CanFrame &frame) {",
        """static constexpr uint32_t TX_BOOT_QUIET_MS = 2000;   // 上电/唤醒后先只听 2 秒
static uint32_t g_tx_hold_until_ms = 0;   // 非 0 = 静默期，到点才放行
uint32_t g_tx_blocked = 0;                // 静默期挡掉的帧数（/api/status）

static bool tx_quiet_hold() {
    return g_tx_hold_until_ms != 0 && (int32_t)(millis() - g_tx_hold_until_ms) < 0;
}

static bool send_on_bus(CanBusId bus, const CanFrame &frame) {""",
    ),
    (
        "main.cpp 静默期闸门",
        """    CanDriver *driver = can_for_bus(bus);
    bool ok = driver ? driver->send(frame) : false;
    // Single TX chokepoint""",
        """    if (tx_quiet_hold()) {          // 上电静默：一个字节都不往总线放
        g_tx_blocked++;
        return false;
    }
    CanDriver *driver = can_for_bus(bus);
    bool ok = driver ? driver->send(frame) : false;
    // Single TX chokepoint""",
    ),
    # ── 2) 收帧统计 helper + 0x331 计数全局 ────────────────────────────────
    (
        "main.cpp 收帧总计",
        "static uint32_t can_total_tx_count() {",
        """static uint32_t can_total_rx_count() {
    uint32_t total = 0;
    for (uint8_t i = 0; i < CAN_ACTIVE_BUS_COUNT; i++) {
        if (g_can[i]) total += g_can[i]->rxCount();
    }
    return total;
}

static uint32_t can_total_tx_count() {
        """ .rstrip() + "\n",
    ),
    (
        "main.cpp 0x331 计数全局",
        "static constexpr uint8_t TNR_REPLAY_SHOTS = 3;   // 唤醒后头 N 次 0x331 都补发",
        """// v14.1 可观测：0x331 到底上过总线没有 + 收帧质量
uint32_t g_can331_seen = 0;       // 本例见过 0x331 的帧数（上电算起）
uint32_t g_can331_last_ms = 0;    // 最后一次见到 0x331 的时刻（0=从没见到）
uint32_t g_can_rx_total = 0;      // 所有总线收帧累计
uint32_t g_can_rx_drop = 0;       // 控制器报的 RX 丢弃累计

static constexpr uint8_t TNR_REPLAY_SHOTS = 3;   // 唤醒后头 N 次 0x331 都补发""",
    ),
    # ── 3) 补发改"按需" ────────────────────────────────────────────────────
    (
        "main.cpp 补发前置判断",
        """static void tnr_replay_once(CanBusId bus, bool allow, bool restore_on) {
    if (g_tnr_shots >= TNR_REPLAY_SHOTS) return;   // 前 N 次都推，别指望第一帧就落地
    g_tnr_done = true;
    if (!g_tnr_have || !allow || !restore_on) return;""",
        """static constexpr uint32_t TNR_RETRY_GAP_MS = 300;   // 失败重试最小间隔
static uint32_t g_tnr_last_try_ms = 0;
static bool     g_tnr_satisfied = false;            // 本次上电已经补到位（或车上本来一致）

static void tnr_replay_once(CanBusId bus, bool allow, bool restore_on,
                           const uint8_t *cur) {
    if (g_tnr_satisfied || g_tnr_shots >= TNR_REPLAY_SHOTS) return;
    g_tnr_done = true;
    if (!g_tnr_have || !allow || !restore_on) return;
    if (tx_quiet_hold()) return;                    // 静默期不发，等放行再算
    if (cur && memcmp(cur, g_tnr_cache, CAN_FRAME_MAX_DATA_LEN) == 0) {
        // 车上那帧已经跟缓存一模一样：配置没丢，不用补、也不用撞一下 DAS
        g_tnr_satisfied = true;
        Serial.println("[TLSSC-NR] car already carries the cached payload — no replay");
        return;
    }
    if (g_tnr_shots > 0 && (millis() - g_tnr_last_try_ms) < TNR_RETRY_GAP_MS) return;
    g_tnr_last_try_ms = millis();""",
    ),
    (
        "main.cpp 成功后收手",
        """    g_tnr_shots++;
    if (sent) g_tnr_replay_ok++; else g_tnr_replay_fail++;""",
        """    g_tnr_shots++;
    if (sent) { g_tnr_replay_ok++; g_tnr_satisfied = true; }
    else       { g_tnr_replay_fail++; }""",
    ),
    (
        "main.cpp 调用点传当前帧",
        "        tnr_replay_once(bus, tx && fresh, restore_on);",
        "        tnr_replay_once(bus, tx && fresh, restore_on, frame.data);",
    ),
    # ── 4) 0x331 见到就计数 ───────────────────────────────────────────────
    (
        "main.cpp 0x331 计数",
        """    if (frame.id == CAN_ID_DAS_AP_CONFIG) {
        CanFrame f = frame;""",
        """    if (frame.id == CAN_ID_DAS_AP_CONFIG) {
        g_can331_seen++;
        g_can331_last_ms = millis();
        CanFrame f = frame;""",
    ),
    # ── 5) loop 里更新收帧统计 ─────────────────────────────────────────────
    (
        "main.cpp 收帧统计刷新",
        "    http_can_stream_note_rx_missed(rx_missed_total);",
        """    http_can_stream_note_rx_missed(rx_missed_total);
    g_can_rx_drop  = rx_missed_total;
    g_can_rx_total = can_total_rx_count();""",
    ),
    # ── 6) setup：TX 引脚预置 + 静默期就位 ─────────────────────────────────
    (
        "main.cpp TX 引脚预置+静默期",
        """    for (uint8_t i = 0; i < CAN_ACTIVE_BUS_COUNT; i++) {
        CanBusId bus = bus_id_from_index(i);
        g_can[i] = can_driver_create(bus);""",
        """#if defined(CAN_DRIVER_TWAI)
    // 上电先把 TX 引脚放到输入上拉：收发器上电那一瞬不会因为我们引脚悬空
    // 而在总线上打出 dominant 毛刺（这是"坐进车就挑一下"的常见来源）。
    pinMode(PIN_CAN_TX, INPUT_PULLUP);
#endif
    g_tx_hold_until_ms = millis() + TX_BOOT_QUIET_MS;
    for (uint8_t i = 0; i < CAN_ACTIVE_BUS_COUNT; i++) {
        CanBusId bus = bus_id_from_index(i);
        g_can[i] = can_driver_create(bus);""",
    ),
    (
        "main.cpp 不再上电即 Active",
        """        if (state_snapshot().op_mode == OpMode_Active) {
            can_set_all_listen_only(false);
            Serial.println("[CAN] 500 kbps — Active (restored from NVS)");
        } else {
            Serial.println("[CAN] 500 kbps — Listen-Only");
        }""",
        """        if (state_snapshot().op_mode == OpMode_Active) {
            // v14.1：先不开闸。静默 2 秒后由 loop() 切 Active，避免上电即注入。
            Serial.println("[CAN] 500 kbps — Listen-Only (boot quiet, Active later)");
        } else {
            Serial.println("[CAN] 500 kbps — Listen-Only");
        }""",
    ),
    # ── 7) loop 开头：静默期到点放行 ───────────────────────────────────────
    (
        "main.cpp 静默期放行",
        """void loop() {
    g_loop_health.begin_pass(micros());
    uint32_t now = millis();""",
        """void loop() {
    g_loop_health.begin_pass(micros());
    uint32_t now = millis();

    // v14.1 上电静默期结束：这时才允许注入，恢复 NVS 里的 Active 意图
    if (g_tx_hold_until_ms && (int32_t)(now - g_tx_hold_until_ms) >= 0) {
        g_tx_hold_until_ms = 0;
        bool was_active = (state_snapshot().op_mode == OpMode_Active);
        if (was_active) can_set_all_listen_only(false);
        Serial.println(String("[CAN] boot quiet done — TX enabled, was=") +
                       (was_active ? "Active" : "ListenOnly") +
                       " held=" + String((unsigned long)g_tx_blocked));
    }""",
    ),
])

edit("web_dashboard.cpp", [
    (
        "web_dashboard v14.1 状态字段",
        """        j += "\\"tnr_shots\\":"; j += String((unsigned long)g_tnr_shots);       j += ',';""",
        """        j += "\\"tnr_shots\\":"; j += String((unsigned long)g_tnr_shots);       j += ',';
        // [v14.1] 0x331 见到没有 / 收帧质量 / 静默期挡了多少
        {
            extern uint32_t g_can331_seen;
            extern uint32_t g_can331_last_ms;
            extern uint32_t g_can_rx_total;
            extern uint32_t g_can_rx_drop;
            extern uint32_t g_tx_blocked;
            j += "\\"can331_seen\\":"; j += String((unsigned long)g_can331_seen); j += ',';
            j += "\\"can331_age\\":";  j += String((long)(g_can331_last_ms
                    ? (long)((millis() - g_can331_last_ms) / 1000) : -1));       j += ',';
            j += "\\"rx_total\\":";    j += String((unsigned long)g_can_rx_total); j += ',';
            j += "\\"rx_drop\\":";     j += String((unsigned long)g_can_rx_drop);  j += ',';
            j += "\\"tx_held\\":";     j += String((unsigned long)g_tx_blocked);   j += ',';
        }""",
    ),
])

print("done: v14.1 boot-quiet + on-demand replay + observability")
# 收尾自检（防"改了没生效"）
m = io.open(fw / "main.cpp", encoding="utf-8").read()
assert m.count("if (tx_quiet_hold()) {") == 1, "tx gate missing"
assert m.count("tnr_replay_once(bus, tx && fresh, restore_on, frame.data);") == 1, "call site missing"
assert m.count("boot quiet done") == 1, "release log missing"
w = io.open(fw / "web_dashboard.cpp", encoding="utf-8").read()
assert w.count('\\"can331_age\\"') == 1, "status field missing"
print("self-check                          OK")
