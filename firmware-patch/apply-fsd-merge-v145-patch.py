# -*- coding: utf-8 -*-
"""v14.5：把「写死连接的 socket」这条链彻底掐断，两处改动。
   1) 手机上最后一个客户端走了（热点 station 数 = 0），网页这一摊先收手：
      没人看页面，就不该再往可能已经死掉的 socket 里写。
   2) 空闲任务也从任务看门狗上退订：长写挤住 IDLE 同样会复位（v14.3 只摘了 loop）。
   另：网页设备卡把芯片原始复位码 rst_raw 显示出来（0x??），复位原因不再只靠猜。
   打补丁顺序：… → v142 → v143 → v144 → 本脚本。"""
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


# ── 1) main.cpp：空闲任务退订看门狗 ─────────────────────────────────────
t = load("main.cpp")
t = sub(t,
        '#include <esp_sleep.h>\n#include <esp_ota_ops.h>',
        '#include <esp_sleep.h>\n#include <esp_ota_ops.h>\n'
        '#include <esp_task_wdt.h>   // [v14.5] 空闲任务从看门狗退订',
        "main.cpp  include esp_task_wdt")
t = sub(t,
        '    disableLoopWDT();\n    Serial.println("[PWR] loop watchdog detached (v14.3-nb)");',
        '    disableLoopWDT();\n'
        '    // [v14.5] 只摘 loop 还不够：一次卡在 socket 写里十几秒的长阻塞，会把\n'
        '    // 同一颗核上的空闲任务也饿到 5 秒，IDLE 看门狗照样复位。两颗核的空闲\n'
        '    // 任务一起退订，这一整类「卡住 → 复位」就没有了。\n'
        '    esp_task_wdt_delete(xTaskGetIdleTaskHandleForCPU(0));\n'
        '    esp_task_wdt_delete(xTaskGetIdleTaskHandleForCPU(1));\n'
        '    Serial.println("[PWR] loop watchdog detached (v14.3-nb)");\n'
        '    Serial.println("[PWR] idle watchdog detached (v14.5)");',
        "main.cpp  空闲任务退订看门狗")
save("main.cpp", t)

# ── 2) web_dashboard.cpp：没有客户端就不碰 socket ───────────────────────
t = load("web_dashboard.cpp")
t = sub(t,
        'void web_dashboard_update() {\n'
        '    if (g_state == nullptr) return;   // init was never called (WiFi failed)\n',
        'void web_dashboard_update() {\n'
        '    if (g_state == nullptr) return;   // init was never called (WiFi failed)\n'
        '\n'
        '    // [v14.5] 手机上最后一个客户端离开热点时，板子手里那些连接已经名存实亡；\n'
        '    // 这时候还去写，内核会一次等 1 秒、最多重试 10 次（实测最长 12.6 秒的\n'
        '    // 慢帧就是这么来的），手机那头看着就是「板子卡死 / 像重启」。\n'
        '    // 没人在看，就先不干：一个字节都不往死连接里写。手机回来（station 数\n'
        '    // 变 1）立刻恢复。只在 AP 模式下判断，STA 模式不受影响。\n'
        '    if (WiFi.getMode() == WIFI_MODE_AP && WiFi.softAPgetStationNum() == 0) {\n'
        '        return;\n'
        '    }\n',
        "web_dashboard.cpp  无客户端不服务")
save("web_dashboard.cpp", t)

# ── 3) web_dashboard.cpp：网页设备卡显示原始复位码 ──────────────────────
t = load("web_dashboard.cpp")
t = sub(t,
        "    if(d.restart_count!==undefined) h+=' · <span>restarts since power-on</span> '+d.restart_count;",
        "    if(d.restart_count!==undefined) h+=' · <span>restarts since power-on</span> '+d.restart_count;\n"
        "    if(d.rst_raw!==undefined) h+=' · <span>reset raw</span> 0x'+('0'+((d.rst_raw<0?d.rst_raw+0x100:d.rst_raw)&0xFF).toString(16)).slice(-2);",
        "web_dashboard.cpp  网页显示 rst_raw")
save("web_dashboard.cpp", t)

# ── 4) 自查 ────────────────────────────────────────────────────────────
m = load("main.cpp")
w = load("web_dashboard.cpp")
assert m.count("#include <esp_task_wdt.h>") == 1
assert m.count("esp_task_wdt_delete(xTaskGetIdleTaskHandleForCPU(0));") == 1
assert m.count("esp_task_wdt_delete(xTaskGetIdleTaskHandleForCPU(1));") == 1
assert m.count("disableLoopWDT();") == 1                       # v14.3 还在
assert m.count("Serial.setTxTimeoutMs(0);") == 1               # v14.4 还在
assert m.count('"webtask", 16384') == 1                        # v14.4 还在
assert w.count("WiFi.softAPgetStationNum() == 0") == 1
assert w.count("reset raw") == 1
assert w.count("rst_raw") == 5                                  # JSON 字段 1 + 页面 JS 4
assert w.count("low_heap") == 2                                 # v14.3 还在
print("self-check                          OK")
print("done: v14.5 no socket work without a client, idle watchdog detached, rst_raw on page")
