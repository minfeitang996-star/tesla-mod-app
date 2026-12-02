# -*- coding: utf-8 -*-
"""v14.4：把网页/WebSocket/下载全部挪到 core 0 的独立任务，主循环只做 CAN。
   打补丁顺序：… → v142 → v143 → 本脚本。只改运行归属，不改协议与业务。"""
import io, os, sys

ROOT = sys.argv[1].rstrip("/\\")
FW = os.path.join(ROOT, "esp32", ".firmware")


def load(name):
    with io.open(os.path.join(FW, name), encoding="utf-8") as f:
        return f.read()


def save(name, text):
    with io.open(os.path.join(FW, name), "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def sub(text, old, new, label):
    if text.count(old) != 1:
        raise SystemExit("锚点不唯一或缺失：%s（出现 %d 次）" % (label, text.count(old)))
    print("%-46s OK" % label)
    return text.replace(old, new)


# ── 1) prefs.cpp：webtask 强制开（NVS 里存 false 也不再吃它）────────────
t = load("prefs.cpp")
t = sub(t,
        '    state->web_second_core         = g_prefs.getBool("webtask", false);  // web server on core 0 (restart to apply)',
        '    // [v14.4] 强制开，不再读 NVS：网页 / WebSocket / 黑匣子下载搬到 core 0 的\n'
        '    // 独立任务，core 1 的主循环只做 CAN。旧结构里手机一离开热点，loop() 就会\n'
        '    // 卡在一次 socket 写里等 10 秒，整块板子的收发和状态机跟着停摆。\n'
        '    state->web_second_core         = true;  // [v14.4] forced on (core-0 web task)',
        "prefs.cpp  webtask 强制开")
save("prefs.cpp", t)

# ── 2) main.cpp：web 任务栈 12K → 16K（build_json + WS 推送留余量）──────
t = load("main.cpp")
t = sub(t,
        '            if (xTaskCreatePinnedToCore(web_task_entry, "webtask", 12288, nullptr, 1,',
        '            // [v14.4] 16K：build_json + WebSocket 推送 + 页面 gzip 都在这条栈上。\n'
        '            if (xTaskCreatePinnedToCore(web_task_entry, "webtask", 16384, nullptr, 1,',
        "main.cpp  web 任务栈 16K")
save("main.cpp", t)

# ── 2b) main.cpp：串口发送不等待（车上没接 USB 主机时 Serial 会空等）──────
t = load("main.cpp")
t = sub(t,
        '    disableLoopWDT();\n    Serial.println("[PWR] loop watchdog detached (v14.3-nb)");',
        '    // [v14.4] 车上没有 USB 主机：HWCDC 的写会等 FIFO，断网时\n'
        '    // "[Web] page cut" 这类日志正好落在最敏感的时刻。0 = 从不等待。\n'
        '    Serial.setTxTimeoutMs(0);\n'
        '    disableLoopWDT();\n'
        '    Serial.println("[PWR] loop watchdog detached (v14.3-nb)");',
        "main.cpp  串口不等待")
save("main.cpp", t)

# ── 3) power_log.h/.cpp：暴露芯片原始复位码 ─────────────────────────────
t = load("power_log.h")
t = sub(t,
        'int         power_log_reset_code(void);     /* PWR_RST_* */',
        'int         power_log_reset_code(void);     /* PWR_RST_* */\n'
        'int         power_log_raw_reset_code(void); /* [v14.4] RTC 原始复位码（0x??） */',
        "power_log.h  原始复位码声明")
save("power_log.h", t)

t = load("power_log.cpp")
t = sub(t,
        'void power_log_init(void) {\n    esp_reset_reason_t r = esp_reset_reason();',
        '// [v14.4] 芯片自己的 RTC 复位码：esp_reset_reason() 在 IDF 4.4 上会把 USB 复位、\n'
        '// 部分 S3 专有原因报成 UNKNOWN，账本因此漏计；这个数字不会。0x07 欠压 /\n'
        '// 0x08 中断看门狗 / 0x09 任务看门狗 / 0x0C RTC 看门狗 / 0x03 软件 / 0x15 USB。\n'
        'int power_log_raw_reset_code(void) { return g_rtc_reason; }\n\n'
        'void power_log_init(void) {\n    esp_reset_reason_t r = esp_reset_reason();',
        "power_log.cpp 原始复位码实现")
save("power_log.cpp", t)

# ── 4) web_dashboard.cpp：状态加 rst_raw / wtask ────────────────────────
t = load("web_dashboard.cpp")
t = sub(t,
        '    j += "\\"reset_reason\\":";  j += power_log_reset_code();            j += \',\';',
        '    j += "\\"reset_reason\\":";  j += power_log_reset_code();            j += \',\';\n'
        '    // [v14.4] 原始复位码：IDF 4.4 的 esp_reset_reason() 会把 USB 复位和部分\n'
        '    // S3 专有原因报成 UNKNOWN，账本因此漏计；这个数字不会漏。\n'
        '    j += "\\"rst_raw\\":";      j += power_log_raw_reset_code();        j += \',\';',
        "web_dashboard.cpp  rst_raw / wtask")
save("web_dashboard.cpp", t)

# ── 5) 自查 ────────────────────────────────────────────────────────────
p = load("prefs.cpp")
m = load("main.cpp")
h = load("power_log.h")
c = load("power_log.cpp")
w = load("web_dashboard.cpp")
assert p.count("state->web_second_core         = true;") == 1
assert p.count('getBool("webtask", false)') == 0
assert m.count('"webtask", 16384') == 1 and m.count("12288") == 0
assert h.count("power_log_raw_reset_code") == 1
assert c.count("int power_log_raw_reset_code(void) { return g_rtc_reason; }") == 1
assert w.count("rst_raw") == 1
assert m.count("disableLoopWDT();") == 1          # v14.3 的改动还在
assert m.count("Serial.setTxTimeoutMs(0);") == 1
assert w.count("low_heap") == 2                 # v14.3 的低堆保护还在
print("self-check                          OK")
print("done: v14.4 web/WS/download on core 0, loop CAN-only, raw reset code exposed")
