# -*- coding: utf-8 -*-
r"""v14.2-fsd：把"重启"这件事彻底治住 + 把补发链路修活。

必须打在 apply-fsd-merge-nr-v141-patch.py 之后（整条链：
chip-temp → led-ui → nr → nr-r1 → v141 → 本补丁）。

现场（v14.1 实机 12 小时）看到的三件事，这份补丁逐一处理：

1) "WiFi 一断一重连，板子就重启"。
   固件里能让板子重启的只有四处：OTA 完成、保存 WiFi 配置、网页"重启设备"、
   长按恢复出厂。没有"断线自动重启"。真正的原因是 wifi_cfg 保存完**无条件**
   重启：任何一端把同一份配置再下发一次，板子就会重启一遍，看起来像 WiFi 的锅。
   → 改成先比对，值没变就只回 OK，不写 NVS、不重启。

2) "明明重启两次，界面还显示 1"。
   次数挂在 RTC 内存，掉电就归零，最需要它的时候失效。
   → 新增 NVS 账本：启动序号、各类重启原因累计、上次运行时长，以及
     "是谁让板子重启的"标记（ota / web-ui / wifi-cfg / factory），掉电不丢。

3) "0x331 收到 148 次，缓存却一直未建立、补发 0/3"。
   v14.1 只在帧"被改写"时才写缓存；用户车上那帧本来就是目标值 →
   modified 恒为 false → 缓存永远建不起来 → 按需补发一次都跑不到。
   → 改成见到 0x331 就按"目标帧"建缓存（内容变了才写 NVS），
     再用现场帧和缓存比对决定补不补。

用法：python apply-fsd-merge-nr-v142-patch.py <firmware-repo-root>
"""
import io, sys
from pathlib import Path

if len(sys.argv) != 2:
    print("usage: apply-fsd-merge-nr-v142-patch.py <firmware-repo-root>", file=sys.stderr)
    raise SystemExit(2)

root = Path(sys.argv[1]).resolve()
fw = root / "esp32" / ".firmware"


def edit(path, pairs):
    p = fw / path
    text = io.open(p, encoding="utf-8").read()
    for label, old, new in pairs:
        n = text.count(old)
        print("%-58s %s" % (label, "OK" if n == 1 else "FAIL(%d)" % n))
        assert n == 1, label
        text = text.replace(old, new, 1)
    io.open(p, "w", encoding="utf-8", newline="\n").write(text)


# ═══════════════════════════════════════════════════════════════════════════
# 1. main.cpp —— 缓存建对、补发按需、工厂复位打标记
# ═══════════════════════════════════════════════════════════════════════════
edit("main.cpp", [
    # 1a) 缓存可见化：g_tnr_have 去掉 static（web 状态要读），加"缓存时间戳"
    (
        "main.cpp 缓存全局可见",
        """static constexpr uint8_t TNR_REPLAY_SHOTS = 3;   // 唤醒后头 N 次 0x331 都补发
static uint8_t  g_tnr_cache[CAN_FRAME_MAX_DATA_LEN];
static bool     g_tnr_have = false;""",
        """static constexpr uint8_t TNR_REPLAY_SHOTS = 3;   // 唤醒后头 N 次 0x331 都补发
static uint8_t  g_tnr_cache[CAN_FRAME_MAX_DATA_LEN];
bool     g_tnr_have = false;             // 外部可链接：状态里要显示"缓存建没建"
uint32_t g_tnr_cache_ms = 0;             // 缓存建立/更新的时刻（0=还没有）""",
    ),
    # 1b) 缓存改成"目标帧无条件入库、内容变了才写 NVS"
    (
        "main.cpp 缓存建立条件",
        """static void tnr_cache_store(const CanFrame &f) {
    if (f.dlc != CAN_FRAME_MAX_DATA_LEN) return;
    memcpy(g_tnr_cache, f.data, CAN_FRAME_MAX_DATA_LEN);
    if (!g_tnr_have) Serial.println("[TLSSC-NR] first patched 0x331 cached");
    g_tnr_have = true;
    prefs_tnr_save(g_tnr_cache, CAN_FRAME_MAX_DATA_LEN);
}""",
        """static void tnr_cache_store(const CanFrame &f) {
    if (f.dlc != CAN_FRAME_MAX_DATA_LEN) return;
    // v14.2：缓存代表"车应该带着的那帧"，与本次有没有被改写无关。
    // v14.1 只在 modified 时才存，车上本来就是目标值时缓存永远建不起来
    // （现场：0x331 收到 148 次、缓存未建立、补发 0/3，一次都没跑）。
    if (g_tnr_have && memcmp(g_tnr_cache, f.data, CAN_FRAME_MAX_DATA_LEN) == 0) return;
    memcpy(g_tnr_cache, f.data, CAN_FRAME_MAX_DATA_LEN);
    if (!g_tnr_have) Serial.println("[TLSSC-NR] 0x331 target payload cached (v14.2)");
    g_tnr_have = true;
    g_tnr_cache_ms = millis();
    prefs_tnr_save(g_tnr_cache, CAN_FRAME_MAX_DATA_LEN);
}""",
    ),
    # 1c) 0x331 分支：先建缓存（仅 TLSSC 开启时），再拿现场帧比对决定补不补
    (
        "main.cpp 0x331 建缓存顺序",
        """        tnr_replay_once(bus, tx && fresh, restore_on, frame.data);
        if (modified && tx && fresh) {
#ifdef TNR_CKSUM
            f.data[7] = tesla_additive_checksum(CAN_ID_DAS_AP_CONFIG, f.data, 7);
#endif
            send_on_bus(bus, f);
        }
        if (modified) tnr_cache_store(f);
        return;""",
        """        // v14.2：先把"目标帧"喂进缓存（TLSSC 关着就不建档），
        // 再用现场帧和缓存比对，一致→不补、不一致→补一帧。
        if (restore_on) tnr_cache_store(f);
        tnr_replay_once(bus, tx && fresh, restore_on, frame.data);
        if (modified && tx && fresh) {
#ifdef TNR_CKSUM
            f.data[7] = tesla_additive_checksum(CAN_ID_DAS_AP_CONFIG, f.data, 7);
#endif
            send_on_bus(bus, f);
        }
        return;""",
    ),
    # 1c-2) 补发判定改成"每次见到 0x331 都重新比一次"，不再一次成功就永久收手
    (
        "main.cpp 补发判定按次",
        """    if (g_tnr_satisfied || g_tnr_shots >= TNR_REPLAY_SHOTS) return;
    g_tnr_done = true;
    if (!g_tnr_have || !allow || !restore_on) return;
    if (tx_quiet_hold()) return;                    // 静默期不发，等放行再算
    if (cur && memcmp(cur, g_tnr_cache, CAN_FRAME_MAX_DATA_LEN) == 0) {
        // 车上那帧已经跟缓存一模一样：配置没丢，不用补、也不用撞一下 DAS
        g_tnr_satisfied = true;
        Serial.println("[TLSSC-NR] car already carries the cached payload — no replay");
        return;
    }""",
        """    g_tnr_done = true;
    if (!g_tnr_have || !allow || !restore_on || !cur) return;
    if (memcmp(cur, g_tnr_cache, CAN_FRAME_MAX_DATA_LEN) == 0) {
        // 车上那帧就是目标值：配额复位，不补、也不撞一下 DAS。
        // v14.2：这条每个唤醒都要重判一次。v14.1 是"这次上电成功就永久收手"，
        // 车睡一觉再醒、配置真丢了也不会再补。
        g_tnr_shots = 0;
        if (!g_tnr_satisfied) {
            g_tnr_satisfied = true;
            Serial.println("[TLSSC-NR] car already carries the cached payload — no replay");
        }
        return;
    }
    g_tnr_satisfied = false;                        // 车上不是目标值了：允许补
    if (g_tnr_shots >= TNR_REPLAY_SHOTS) return;    // 每次丢失最多补 3 次
    if (tx_quiet_hold()) return;                    // 静默期不发，等放行再算""",
    ),
    # 1d) 恢复出厂：留下"是谁的重启"标记
    (
        "main.cpp 工厂复位标记",
        """            can_shutdown_all(g_can, CAN_ACTIVE_BUS_COUNT);
            delay(200);
            ESP.restart();""",
        """            can_shutdown_all(g_can, CAN_ACTIVE_BUS_COUNT);
            power_log_note_intent("factory");
            delay(200);
            ESP.restart();""",
    ),
])

# ═══════════════════════════════════════════════════════════════════════════
# 2. web_dashboard.cpp —— WiFi 配置"没变就不重启" + 四个重启点打标记
# ═══════════════════════════════════════════════════════════════════════════
edit("web_dashboard.cpp", [
    # 2a) wifi_cfg：先比后存
    (
        "web wifi_cfg 先比后存",
        """        FSDState saved;
        state_enter();
        if (cfg.has_ssid)     strlcpy(g_state->wifi_ssid, cfg.ssid, sizeof(g_state->wifi_ssid));
        if (cfg.has_pass)     strlcpy(g_state->wifi_pass, cfg.pass, sizeof(g_state->wifi_pass));
        if (cfg.has_hidden)   g_state->wifi_hidden = cfg.hidden;
        if (cfg.has_sta_ssid) strlcpy(g_state->wifi_sta_ssid, cfg.sta_ssid, sizeof(g_state->wifi_sta_ssid));
        if (cfg.has_sta_pass) strlcpy(g_state->wifi_sta_pass, cfg.sta_pass, sizeof(g_state->wifi_sta_pass));
        if (cfg.has_host)     strlcpy(g_state->wifi_hostname, cfg.host[0] ? cfg.host : WIFI_HOSTNAME_DEFAULT,
                                      sizeof(g_state->wifi_hostname));
        saved = *g_state;
        state_exit();""",
        """        FSDState saved;
        FSDState before;
        state_enter();
        before = *g_state;          // v14.2：改之前留一份，用来判断"到底变没变"
        if (cfg.has_ssid)     strlcpy(g_state->wifi_ssid, cfg.ssid, sizeof(g_state->wifi_ssid));
        if (cfg.has_pass)     strlcpy(g_state->wifi_pass, cfg.pass, sizeof(g_state->wifi_pass));
        if (cfg.has_hidden)   g_state->wifi_hidden = cfg.hidden;
        if (cfg.has_sta_ssid) strlcpy(g_state->wifi_sta_ssid, cfg.sta_ssid, sizeof(g_state->wifi_sta_ssid));
        if (cfg.has_sta_pass) strlcpy(g_state->wifi_sta_pass, cfg.sta_pass, sizeof(g_state->wifi_sta_pass));
        if (cfg.has_host)     strlcpy(g_state->wifi_hostname, cfg.host[0] ? cfg.host : WIFI_HOSTNAME_DEFAULT,
                                      sizeof(g_state->wifi_hostname));
        saved = *g_state;
        state_exit();
        // v14.2：同一份配置再存一遍不再重启。v14.1 之前这里是无条件
        // return WEB_CMD_RESTART —— 任何一端（网页/App）重连后补发一次
        // wifi_cfg，板子就重启一次，看着就像"WiFi 一断就重启"。
        if (strcmp(before.wifi_ssid, saved.wifi_ssid) == 0 &&
            strcmp(before.wifi_pass, saved.wifi_pass) == 0 &&
            before.wifi_hidden == saved.wifi_hidden &&
            strcmp(before.wifi_sta_ssid, saved.wifi_sta_ssid) == 0 &&
            strcmp(before.wifi_sta_pass, saved.wifi_sta_pass) == 0 &&
            strcmp(before.wifi_hostname, saved.wifi_hostname) == 0) {
            Serial.println("[Web] WiFi config unchanged — nothing saved, no restart");
            return WEB_CMD_OK;
        }""",
    ),
    # 2b) WiFi 配置重启打标记
    (
        "web wifi_cfg 重启标记",
        """    ota_verify_confirm("WiFi config restart");
    can_shutdown_all(g_can_buses, g_can_count);
    delay(500);
    ESP.restart();""",
        """    ota_verify_confirm("WiFi config restart");
    can_shutdown_all(g_can_buses, g_can_count);
    power_log_note_intent("wifi-cfg");
    delay(500);
    ESP.restart();""",
    ),
    # 2c) 网页"重启设备"打标记
    (
        "web 手动重启标记",
        """    ota_verify_confirm("web restart");
    can_shutdown_all(g_can_buses, g_can_count);
    delay(500);
    ESP.restart();""",
        """    ota_verify_confirm("web restart");
    can_shutdown_all(g_can_buses, g_can_count);
    power_log_note_intent("web-ui");
    delay(500);
    ESP.restart();""",
    ),
    # 2d) OTA 完成重启打标记
    (
        "web OTA 重启标记",
        """    can_shutdown_all(g_can_buses, g_can_count);
    delay(2000);
    ESP.restart();""",
        """    can_shutdown_all(g_can_buses, g_can_count);
    power_log_note_intent("ota");
    delay(2000);
    ESP.restart();""",
    ),
    # 2e) /api/status：持久化重启账本 + 缓存是否建立
    (
        "web 重启账本字段",
        """    j += "\\"restart_count\\":"; j += power_log_restart_count();         j += ',';""",
        """    j += "\\"restart_count\\":"; j += power_log_restart_count();         j += ',';
    // [v14.2] 持久化重启账本（写 NVS，掉电不清）：第几次启动、上次跑了多久、
    // 各类重启累计、以及"是谁让板子重启的"。直接回答"重启了几次、为什么"。
    j += "\\"boot_seq\\":";  j += String((unsigned long)power_log_boot_seq());                    j += ',';
    j += "\\"prev_up_s\\":"; j += String((unsigned long)(power_log_prev_uptime_ms() / 1000u));     j += ',';
    j += "\\"rst_sw\\":";    j += String((unsigned long)power_log_reason_count(PWR_RST_SOFTWARE)); j += ',';
    j += "\\"rst_wdt\\":";   j += String((unsigned long)power_log_reason_count(PWR_RST_WATCHDOG)); j += ',';
    j += "\\"rst_panic\\":"; j += String((unsigned long)power_log_reason_count(PWR_RST_PANIC));    j += ',';
    j += "\\"rst_brown\\":"; j += String((unsigned long)power_log_reason_count(PWR_RST_BROWNOUT)); j += ',';
    j += "\\"rst_tag\\":\\""; j += power_log_last_tag();                                          j += "\\",";""",
    ),
    (
        "web 缓存状态字段",
        """            extern uint32_t g_tx_blocked;""",
        """            extern uint32_t g_tx_blocked;
            extern bool     g_tnr_have;      // v14.2：缓存到底建没建""",
    ),
    (
        "web 缓存状态输出",
        """            j += "\\"tx_held\\":";     j += String((unsigned long)g_tx_blocked);   j += ',';""",
        """            j += "\\"tx_held\\":";     j += String((unsigned long)g_tx_blocked);   j += ',';
            j += "\\"tnr_cache\\":";   j += g_tnr_have ? "true" : "false";            j += ',';""",
    ),
])

# ═══════════════════════════════════════════════════════════════════════════
# 3. power_log.h / power_log.cpp —— 重启账本落 NVS
# ═══════════════════════════════════════════════════════════════════════════
edit("power_log.h", [
    (
        "power_log.h 新接口",
        """uint32_t    power_log_restart_count(void);  /* restarts since power-on; a deep-sleep wake is not one */""",
        """uint32_t    power_log_restart_count(void);  /* restarts since power-on; a deep-sleep wake is not one */

/* ── v14.2：持久化重启账本（NVS，掉电不丢）─────────────────────────────────
 * 上面的 restart_count 挂在 RTC 内存，一次掉电就归零：现场才会出现
 * "明明重启两次、界面还显示 1"。下面这几个写 flash，回答的是"一共重启了
 * 几次、每次为什么、上一次跑了多久、是谁让板子重启的"。 */
void        power_log_note_intent(const char *tag);   /* 重启前调用：ota / web-ui / wifi-cfg / factory */
uint32_t    power_log_boot_seq(void);                 /* 第几次启动（NVS 累计） */
uint32_t    power_log_prev_uptime_ms(void);           /* 上一次会话记到的运行时长 */
uint32_t    power_log_reason_count(int reset_code);   /* 某类重启原因的累计次数 */
const char *power_log_last_tag(void);                 /* 上一次重启的发起者，空串=没有标记 */""",
    ),
])

edit("power_log.cpp", [
    (
        "power_log.cpp 全局",
        "static void print_minutes(const char *label, uint32_t ms) {",
        """// ── v14.2：持久化重启账本（见 power_log.h）───────────────────────────────
static uint32_t g_boot_seq  = 0;     // 第几次启动（NVS "seq"）
static uint32_t g_prev_up_ms = 0;    // 上一次会话的运行时长（NVS 检查点）
static uint32_t g_cnt[16]   = {};    // 各 PWR_RST_* 的累计次数（NVS "cNN"）
static char     g_last_tag[16] = {0};// 上一次重启的发起者（NVS "int"）

static void print_minutes(const char *label, uint32_t ms) {""",
    ),
    (
        "power_log.cpp 开机记账",
        """    g_rtc.slept_quiet = 0;  // this session has not slept yet
    g_ok = true;""",
        """    g_rtc.slept_quiet = 0;  // this session has not slept yet

    // v14.2：把"第几次启动 / 本次重启原因 / 上次跑了多久 / 谁让它重启的"
    // 写进 NVS。RTC 计数掉电就清零，这几项不会。
    g_prev_up_ms = prev.valid ? prev.uptime_ms : 0;
    {
        Preferences p;
        if (p.begin(NS, /*readOnly=*/false)) {
            g_boot_seq = p.getUInt("seq", 0) + 1;
            p.putUInt("seq", g_boot_seq);
            for (int i = 0; i < 16; i++) {
                char k[4];
                snprintf(k, sizeof(k), "c%02d", i);
                g_cnt[i] = p.getUInt(k, 0);
            }
            if (cat != FSD_PWR_RESET_DEEPSLEEP &&
                g_reset_code >= 0 && g_reset_code < 16) {
                g_cnt[g_reset_code]++;
                char k[4];
                snprintf(k, sizeof(k), "c%02d", g_reset_code);
                p.putUInt(k, g_cnt[g_reset_code]);
            }
            // 发起者标记读出来就清掉，免得下次误报成"又是它"
            if (p.isKey("int")) {
                String s = p.getString("int", "");
                strlcpy(g_last_tag, s.c_str(), sizeof(g_last_tag));
                p.remove("int");
            }
            p.end();
        }
    }
    Serial.println(String("[PWR] boot #") + String((unsigned long)g_boot_seq) +
                   " reason=" + power_log_reset_str() +
                   " tag=" + (g_last_tag[0] ? g_last_tag : "-") +
                   " prev_up=" + String((unsigned long)(g_prev_up_ms / 1000u)) + "s");

    g_ok = true;""",
    ),
])

p = fw / "power_log.cpp"
text = io.open(p, encoding="utf-8").read()
text += """
// ── v14.2：重启账本对外接口 ──────────────────────────────────────────────────
void power_log_note_intent(const char *tag) {
    if (!tag || !tag[0]) return;
    Preferences p;
    if (!p.begin(NS, /*readOnly=*/false)) return;
    p.putString("int", tag);
    p.end();
}

uint32_t power_log_boot_seq(void)        { return g_boot_seq; }
uint32_t power_log_prev_uptime_ms(void)  { return g_prev_up_ms; }
const char *power_log_last_tag(void)     { return g_last_tag; }

uint32_t power_log_reason_count(int reset_code) {
    if (reset_code < 0 || reset_code >= 16) return 0;
    return g_cnt[reset_code];
}
"""
io.open(p, "w", encoding="utf-8", newline="\n").write(text)
print("%-58s %s" % ("power_log.cpp 追加接口", "OK"))

print("done: v14.2 no-restart-on-unchanged-wifi + working 0x331 cache + NVS restart ledger")

# ── 收尾自检 ────────────────────────────────────────────────────────────────
m = io.open(fw / "main.cpp", encoding="utf-8").read()
assert m.count("if (restore_on) tnr_cache_store(f);") == 1, "cache store call missing"
assert m.count("0x331 target payload cached (v14.2)") == 1, "cache log missing"
assert m.count('power_log_note_intent("factory")') == 1, "factory tag missing"
w = io.open(fw / "web_dashboard.cpp", encoding="utf-8").read()
assert w.count("WiFi config unchanged") == 1, "wifi no-op path missing"
assert w.count('power_log_note_intent("wifi-cfg")') == 1, "wifi tag missing"
assert w.count('power_log_note_intent("web-ui")') == 1, "web tag missing"
assert w.count('power_log_note_intent("ota")') == 1, "ota tag missing"
assert w.count('\\"boot_seq\\"') == 1, "boot_seq field missing"
assert w.count('\\"tnr_cache\\"') == 1, "tnr_cache field missing"
pl = io.open(fw / "power_log.cpp", encoding="utf-8").read()
assert pl.count("g_boot_seq = p.getUInt") == 1, "boot seq write missing"
assert pl.count("void power_log_note_intent(") == 1, "intent impl missing"
print("self-check                          OK")
