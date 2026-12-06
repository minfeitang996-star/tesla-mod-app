#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
v13.48 补丁：雾灯补发改成「车发完 6 ms 再补」+ 开门双闪门状态超时自愈

背景（两条实测现象）
------------------
一、后雾灯闪了，前雾灯不闪。
    v13.47 已把 0x3E3 / 0x3E2 加进发送白名单，后雾灯（0x3E2 byte3 bit2）
    实车能闪，说明发送链路已经通了。前雾灯（0x3E3 byte1 bit0）不闪，
    问题在「补发时机」：v13.46 是收到车帧当刻（0 ms）就补，
    盒子录帧里是「车发完这一帧 6 ms 之后」才补（见 tesla_can_20261206_124021）：
        11.367  车  发 0x3E3 = 04 00 00 00
        11.373  盒子补 0x3E3 = 04 01 00 00     (+6 ms)
        11.378  车  发 0x3E2 = 04 00 00 05 00 F0 00
        11.382  车  发 0x3F5 = ...C4            (前雾灯位翻转)
    0 ms 贴着发，同一个 ID 在仲裁上正好和车自己那一帧的收尾撞在一起，
    车把自己的帧当重复帧丢掉，于是白跑了五版。现在改成 6 ms 后由主循环发，
    发不出去每 4 ms 重试，最多 3 次。

二、开门双闪久放后不触发，挂一次挡或重启板子又好了。
    0x102 / 0x103 是门状态帧，车一睡就停发。板子里的 g_hz_doors 是粘滞值，
    车睡前最后一帧如果是「门开着」（刚下车还没关到底就睡了），这个位就一直
    停在「开」。回来再开门，没有「关 → 开」的跳变，双闪就不触发。
    挂挡把车唤醒、帧恢复之后，位才被刷新成「关」，于是又能闪。
    现在给门状态帧加 5 秒超时：超时就当门状态未知，清零并重新武装。

改动清单（main.cpp）
------------------
 1. 新增 g_fog_pend_ms[2] / g_fog_pend_try[2] + fog_sched() + fog_pump()
 2. 0x3E3 / 0x3E2 捕获分支：fog_enforce(slot,bus) → fog_sched(slot)
 3. loop() 里在 fog_tick 之前调 fog_pump(now)
 4. 新增 g_door_ms，0x102 / 0x103 分支各记一次时间戳
 5. hz_tick() 开头加门状态帧 5 秒超时 → 清零 + 重新武装
 6. 新增 fog_e3_get() / fog_e2_get()，把车回的 0x3E3 bit0、0x3E2 bit2 报上去

改动清单（web_dashboard.cpp）
------------------
 7. extern 声明两个新 getter
 8. status JSON 增加 "f3e3" / "f3e2"
"""

import os
import re
import sys

ROOT = ""


def locate():
    global ROOT
    base = sys.argv[1] if len(sys.argv) > 1 else "."
    for cand in (base, os.path.join(base, "esp32", ".firmware"),
                 os.path.join(base, ".firmware"), os.path.join(base, "firmware")):
        if os.path.isfile(os.path.join(cand, "main.cpp")):
            ROOT = cand
            return
    raise SystemExit("main.cpp not found under %s" % base)


def load(fn):
    p = os.path.join(ROOT, fn)
    with open(p, "rb") as f:
        raw = f.read()
    crlf = b"\r\n" in raw
    s = raw.replace(b"\r\n", b"\n").decode("utf-8")
    return p, s, crlf


def save(p, s, crlf):
    data = s.encode("utf-8")
    if crlf:
        data = data.replace(b"\n", b"\r\n")
    with open(p, "wb") as f:
        f.write(data)


OPTIONAL = {"web-extern", "web-json"}

PROBE = {
    "web-extern": "tx_gate_get",
    "web-json": "txg",
}


def show_context(s, probe):
    print("    --- lines containing %r ---" % probe)
    n = 0
    for i, ln in enumerate(s.split("\n"), 1):
        if probe in ln:
            print("    %5d | %s" % (i, ln[:150]))
            n += 1
            if n >= 6:
                break
    if n == 0:
        print("    (none)")


def patch_file(fn, jobs):
    p, s, crlf = load(fn)
    done = 0
    for tag, pattern, repl in jobs:
        optional = tag in OPTIONAL
        hits = re.findall(pattern, s)
        if len(hits) == 0:
            if optional:
                print("  [skip] %s: not found (optional)" % tag)
                show_context(s, PROBE.get(tag, tag))
                continue
            show_context(s, PROBE.get(tag, tag))
            raise SystemExit("[%s] required job matched 0 times; pattern=%s" % (tag, pattern[:160]))
        if len(hits) != 1:
            raise SystemExit("[%s] matched %d times (want 1)" % (tag, len(hits)))
        s = re.sub(pattern, repl, s, count=1)
        done += 1
    save(p, s, crlf)
    print("patched %s (%d/%d jobs, %s)" % (fn, done, len(jobs), "CRLF" if crlf else "LF"))


def main():
    locate()

    main_jobs = []

    # ── 1) 排程器 + 变量，插在 hz_capture 定义之前 ────────────────────────
    main_jobs.append((
        "fog-sched",
        r"static void hz_capture\(const CanFrame \*frame, CanBusId bus\) \{",
        "// [v13.48] 雾灯补发排程：盒子录帧里是「车发完 6 ms 才补一帧」。\n"
        "// v13.46 是 0 ms 贴着发，同 ID 抢先，车把自己那一帧当重复帧丢掉，前雾灯五版没动。\n"
        "// 改成延时 6 ms 由主循环发；发不出去每 4 ms 再试，最多 3 次。\n"
        "static uint32_t g_fog_pend_ms[2]  = {0u, 0u};\n"
        "static uint8_t  g_fog_pend_try[2] = {0u, 0u};\n"
        "\n"
        "static void fog_sched(uint8_t slot) {\n"
        "    if (slot > 1u) return;\n"
        "    if (!g_fog_base[slot].ok) return;\n"
        "    g_fog_pend_ms[slot]  = millis() + 6u;   // 抄盒子：车这一帧落地 6 ms 后再补\n"
        "    g_fog_pend_try[slot] = 0u;\n"
        "}\n"
        "\n"
        "static void fog_pump(uint32_t now) {\n"
        "    for (uint8_t i = 0; i < 2u; ++i) {\n"
        "        if (g_fog_pend_ms[i] == 0u) continue;\n"
        "        if ((int32_t)(now - g_fog_pend_ms[i]) < 0) continue;\n"
        "        fog_enforce(i, g_fog_base[i].bus);\n"
        "        if (g_fog_block == 0u) {\n"
        "            g_fog_pend_ms[i] = 0u;              // 发出去了，或者车位本来就是对的不必补\n"
        "        } else if (g_fog_pend_try[i] >= 3u) {\n"
        "            g_fog_pend_ms[i] = 0u;              // 试够了，交给界面报是哪道门\n"
        "        } else {\n"
        "            g_fog_pend_try[i]++;\n"
        "            g_fog_pend_ms[i] = now + 4u;        // 4 ms 后再试\n"
        "        }\n"
        "    }\n"
        "}\n"
        "\n"
        "static void hz_capture(const CanFrame *frame, CanBusId bus) {",
    ))

    # ── 2) 捕获分支改用排程 ──────────────────────────────────────────────
    main_jobs.append((
        "fog-capture",
        r"fog_enforce\(slot, bus\);[^\n]*",
        "        fog_sched(slot);               // [v13.48] 车发完 6 ms 再补，抄盒子时序",
    ))

    # ── 3) loop 里泵一下 ────────────────────────────────────────────────
    main_jobs.append((
        "fog-pump-call",
        r"\n([ \t]*)fog_tick\(now\);[^\n]*",
        "\n"
        r"\1fog_pump(now);                             // [v13.48] 6 ms 后排程补雾灯帧"
        "\n"
        r"\1fog_tick(now);                             // [v13.42] 前雾灯间隔闪",
    ))

    # ── 4) 门状态时间戳变量 ──────────────────────────────────────────────
    main_jobs.append((
        "door-ms-var",
        r"static uint8_t  g_hz_doors    = 0u;[^\n]*",
        "static uint8_t  g_hz_doors    = 0u;      // bit0 左前 bit1 左后 bit2 右前 bit3 右后 bit4 后备箱\n"
        "static uint32_t g_door_ms     = 0u;      // [v13.48] 最近一次收到 0x102 / 0x103 的时刻",
    ))

    # ── 5) 0x102 记时间戳 ───────────────────────────────────────────────
    main_jobs.append((
        "door-ms-102",
        r"\n([ \t]*)if \(hz_door_open\(lf\)\) g_hz_doors \|= 0x01u;",
        "\n"
        r"\1g_door_ms = millis();                      // [v13.48] 门状态帧到了"
        "\n"
        r"\1if (hz_door_open(lf)) g_hz_doors |= 0x01u;",
    ))

    # ── 6) 0x103 记时间戳 ───────────────────────────────────────────────
    main_jobs.append((
        "door-ms-103",
        r"\n([ \t]*)if \(hz_door_open\(rf\)\) g_hz_doors \|= 0x04u;",
        "\n"
        r"\1g_door_ms = millis();                      // [v13.48] 门状态帧到了"
        "\n"
        r"\1if (hz_door_open(rf)) g_hz_doors |= 0x04u;",
    ))

    # ── 7) hz_tick 门状态超时自愈 ────────────────────────────────────────
    main_jobs.append((
        "door-stale",
        r"static void hz_tick\(uint32_t now\) \{\n([ \t]*)if \(g_hz_active && g_hz_step\) \{[^\n]*",
        "static void hz_tick(uint32_t now) {\n"
        "    // [v13.48] 车睡后 0x102 / 0x103 会停发，门状态位是粘滞值。\n"
        "    // 睡前最后一帧若是「门开着」，这个位就一直停在开，回来再开门没有\n"
        "    // 「关 -> 开」跳变，双闪就不触发（挂一次挡唤醒车又能用，正是这个原因）。\n"
        "    // 5 秒收不到门帧就当门状态未知：清零并重新武装。\n"
        "    if (g_door_ms != 0u && (uint32_t)(millis() - g_door_ms) > 5000u) {\n"
        "        g_door_ms = 0u;\n"
        "        if ((g_hz_doors & 0x1Fu) != 0u) {\n"
        "            g_hz_doors     = 0u;\n"
        "            g_hz_was_open  = false;\n"
        "            g_hz_armed     = true;\n"
        "            g_hz_closed_ms = millis();\n"
        "        }\n"
        "    }\n"
        r"\1if (g_hz_active && g_hz_step) {                        // 收尾：撤请求，补两帧",
    ))

    # ── 8) 车回显位 getter ──────────────────────────────────────────────
    main_jobs.append((
        "fog-bits-getter",
        r"uint32_t fog_rx_get\(void\)[^\n]*",
        "uint32_t fog_rx_get(void)      { return g_fog_rx; }     // [v13.46] 收到车 0x3E3 的帧数\n"
        "uint8_t  fog_e3_get(void)      { return (g_fog_base[0].ok && (g_fog_base[0].data[1] & 0x01u)) ? 1u : 0u; }  // [v13.48] 车回的 0x3E3 前雾灯位\n"
        "uint8_t  fog_e2_get(void)      { return (g_fog_base[1].ok && (g_fog_base[1].data[3] & 0x04u)) ? 1u : 0u; }  // [v13.48] 车回的 0x3E2 后雾灯位",
    ))

    patch_file("main.cpp", main_jobs)

    web_jobs = []

    web_jobs.append((
        "web-extern",
        r"extern uint8_t  tx_gate_get\(void\);[^\n]*",
        "extern uint8_t  tx_gate_get(void);   // [v13.47] 最后卡在哪道门\n"
        "extern uint8_t  fog_e3_get(void);    // [v13.48] 车回的 0x3E3 前雾灯位\n"
        "extern uint8_t  fog_e2_get(void);    // [v13.48] 车回的 0x3E2 后雾灯位",
    ))

    web_jobs.append((
        "web-json",
        r"[ \t]*j \+= \(int\)tx_gate_get\(\);[^\n]*",
        "                j += \"\\\"txg\\\":\";        j += (int)tx_gate_get();      j += ',';   // [v13.47] 0 放行 1 白名单 2 静默 3 驱动\n"
        "                j += \"\\\"f3e3\\\":\";       j += (int)fog_e3_get();       j += ',';   // [v13.48] 车回的 0x3E3 前雾灯位\n"
        "                j += \"\\\"f3e2\\\":\";       j += (int)fog_e2_get();       j += ',';   // [v13.48] 车回的 0x3E2 后雾灯位",
    ))

    patch_file("web_dashboard.cpp", web_jobs)

    print("v13.48 patch OK")


if __name__ == "__main__":
    main()
