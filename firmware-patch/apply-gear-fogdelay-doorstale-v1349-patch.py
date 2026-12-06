import io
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
    return p, raw.replace(b"\r\n", b"\n").decode("utf-8"), crlf


def save(p, s, crlf):
    data = s.encode("utf-8")
    if crlf:
        data = data.replace(b"\n", b"\r\n")
    with open(p, "wb") as f:
        f.write(data)


def patch_main():
    p, s, crlf = load("main.cpp")
    jobs = []

    jobs.append((
        "fog-sched",
        r"static void hz_capture\(const CanFrame \*frame, CanBusId bus\) \{",
        "// [v13.49] 雾灯补发排程：盒子录帧里是「车发完 6 ms 才补一帧」。\n"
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
    jobs.append((
        "fog-capture",
        r"fog_enforce\(slot, bus\);[^\n]*",
        "        fog_sched(slot);               // [v13.49] 车发完 6 ms 再补，抄盒子时序",
    ))
    jobs.append((
        "fog-pump-call",
        r"\n([ \t]*)fog_tick\(now\);[^\n]*",
        "\n"
        r"\1fog_pump(now);                             // [v13.49] 6 ms 后排程补雾灯帧"
        "\n"
        r"\1fog_tick(now);                             // [v13.42] 前雾灯间隔闪",
    ))
    jobs.append((
        "door-ms-var",
        r"static uint8_t  g_hz_doors    = 0u;[^\n]*",
        "static uint8_t  g_hz_doors    = 0u;      // bit0 左前 bit1 左后 bit2 右前 bit3 右后 bit4 后备箱\n"
        "static uint32_t g_door_ms     = 0u;      // [v13.49] 最近一次收到 0x102 / 0x103 的时刻",
    ))
    jobs.append((
        "door-ms-102",
        r"\n([ \t]*)if \(hz_door_open\(lf\)\) g_hz_doors \|= 0x01u;",
        "\n"
        r"\1g_door_ms = millis();                      // [v13.49] 门状态帧到了"
        "\n"
        r"\1if (hz_door_open(lf)) g_hz_doors |= 0x01u;",
    ))
    jobs.append((
        "door-ms-103",
        r"\n([ \t]*)if \(hz_door_open\(rf\)\) g_hz_doors \|= 0x04u;",
        "\n"
        r"\1g_door_ms = millis();                      // [v13.49] 门状态帧到了"
        "\n"
        r"\1if (hz_door_open(rf)) g_hz_doors |= 0x04u;",
    ))
    jobs.append((
        "door-stale",
        r"static void hz_tick\(uint32_t now\) \{\n([ \t]*)if \(g_hz_active && g_hz_step\) \{[^\n]*",
        "static void hz_tick(uint32_t now) {\n"
        "    // [v13.49] 车睡后 0x102 / 0x103 会停发，门状态位是粘滞值。\n"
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
    jobs.append((
        "fog-bits-getter",
        r"uint32_t fog_rx_get\(void\)[^\n]*",
        "uint32_t fog_rx_get(void)      { return g_fog_rx; }     // [v13.46] 收到车 0x3E3 的帧数\n"
        "uint8_t  fog_e3_get(void)      { return (g_fog_base[0].ok && (g_fog_base[0].data[1] & 0x01u)) ? 1u : 0u; }  // [v13.49] 车回的 0x3E3 前雾灯位\n"
        "uint8_t  fog_e2_get(void)      { return (g_fog_base[1].ok && (g_fog_base[1].data[3] & 0x04u)) ? 1u : 0u; }  // [v13.49] 车回的 0x3E2 后雾灯位",
    ))

    done = 0
    for tag, pattern, repl in jobs:
        hits = re.findall(pattern, s)
        if len(hits) != 1:
            raise SystemExit("[%s] matched %d times; pattern=%s" % (tag, len(hits), pattern[:120]))
        s = re.sub(pattern, repl, s, count=1)
        done += 1
    save(p, s, crlf)
    print("patched main.cpp (%d/%d, %s)" % (done, len(jobs), "CRLF" if crlf else "LF"))


def patch_web():
    p, s, crlf = load("web_dashboard.cpp")

    # extern 两个新 getter（跟在 txg 的 extern 后面）
    anchor = "extern uint8_t  tx_gate_get(void);"
    if "fog_e3_get" not in s:
        if s.count(anchor) != 1:
            raise SystemExit("tx_gate_get extern anchor count=%d" % s.count(anchor))
        lines = s.split("\n")
        for i, ln in enumerate(lines):
            if anchor in ln:
                lines[i + 1:i + 1] = [
                    "extern uint8_t  fog_e3_get(void);    // [v13.49] 车回的 0x3E3 前雾灯位",
                    "extern uint8_t  fog_e2_get(void);    // [v13.49] 车回的 0x3E2 后雾灯位",
                ]
                break
        s = "\n".join(lines)
        print("added extern decls")
    else:
        print("extern decls already present")

    # JSON 两个字段：严格按行插入，绝不碰 txg 那一行本身
    KEY = 'j += "\\"txg\\":";'
    if "f3e3" in s:
        print("json fields already present")
    else:
        lines = s.split("\n")
        idx = [i for i, ln in enumerate(lines) if KEY in ln]
        if len(idx) != 1:
            raise SystemExit("txg json line found %d times" % len(idx))
        i = idx[0]
        lines[i + 1:i + 1] = [
            '                j += "\\"f3e3\\":";       j += (int)fog_e3_get();       j += \',\';   // [v13.49] 车回的 0x3E3 前雾灯位',
            '                j += "\\"f3e2\\":";       j += (int)fog_e2_get();       j += \',\';   // [v13.49] 车回的 0x3E2 后雾灯位',
        ]
        s = "\n".join(lines)
        print("inserted json fields after txg line %d" % (i + 1))

    save(p, s, crlf)
    print("patched web_dashboard.cpp (%s)" % ("CRLF" if crlf else "LF"))


def main():
    locate()
    patch_main()
    patch_web()
    print("v13.49 patch OK")


if __name__ == "__main__":
    main()
