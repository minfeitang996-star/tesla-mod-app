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

    # ── 1) fog_enforce 之前：边沿锁 + 保持期 ─────────────────────────
    a = "static void fog_enforce(uint8_t slot, CanBusId bus) {"
    if s.count(a) != 1:
        raise SystemExit("fog_enforce anchor %d" % s.count(a))
    s = s.replace(a,
        "// [v13.50] 前车身（VCFRONT）对 0x3E3 有位去抖：\n"
        "// 盒子录帧里，它只在切换的那一下补一帧，车随后自己锁存并连续广播 0.9 秒。\n"
        "// 我们原来每来一帧车帧就跟补一次（5 秒档下 ≈25 次同一位），\n"
        "// 前车身把反复灌的同一位当噪声吃掉 —— 所以后雾灯（无去抖）会闪、前雾灯一次不亮。\n"
        "// 改法：同一次边沿只发一帧，发完静默 500ms，给前车身留执行时间。\n"
        "static uint8_t  g_fog_sent_want[2] = {0xFFu, 0xFFu};   // 上次真正发出去的目标位\n"
        "static uint32_t g_fog_hold_ms[2]   = {0u, 0u};         // 保持期，期内不重复发\n"
        "\n"
        + a, 1)

    # ── 2) cur == want 分支：记住边沿 ────────────────────────────────
    b = "    if (cur == want) { g_fog_same++; return; }"
    if s.count(b) != 1:
        raise SystemExit("cur==want anchor %d" % s.count(b))
    s = s.replace(b,
        "    if (cur == want) {\n"
        "        g_fog_same++;\n"
        "        g_fog_sent_want[slot] = want;   // 车位已经对了，边沿视为已达成\n"
        "        return;\n"
        "    }\n"
        "    // [v13.50] 同一次边沿已经发过、还在保持期里：绝不重复灌，交给前车身执行\n"
        "    if (g_fog_sent_want[slot] == want &&\n"
        "        (int32_t)(millis() - g_fog_hold_ms[slot]) < 0) {\n"
        "        g_fog_same++;\n"
        "        g_fog_block = 0u;\n"
        "        return;\n"
        "    }", 1)

    # ── 3) 发送成功分支：记边沿 + 0x3E3 补一帧 8 字节版 ──────────────
    c = ("    if (send_on_bus(bus, f)) {\n"
         "        b->data[bi] = f.data[bi];      // 记住刚写进去的位，别对同一帧连补\n"
         "        g_fog_sent++;\n"
         "        g_fog_block = 0u;")
    if s.count(c) != 1:
        raise SystemExit("send-ok anchor %d" % s.count(c))
    s = s.replace(c,
        "    if (send_on_bus(bus, f)) {\n"
        "        b->data[bi] = f.data[bi];      // 记住刚写进去的位，别对同一帧连补\n"
        "        g_fog_sent++;\n"
        "        g_fog_block  = 0u;\n"
        "        g_fog_sent_want[slot] = want;  // [v13.50] 锁住这次边沿\n"
        "        g_fog_hold_ms[slot]   = millis() + 500u;\n"
        "        // [v13.50] 0x3E3 在录帧里是 4 字节，但车上这条可能按 8 字节收：\n"
        "        // 真帧 4 字节先发（上面那帧），这里再补一帧 8 字节的同样内容，\n"
        "        // 两条并存，哪条才是车要的都能落地，不会互相顶掉。\n"
        "        if (slot == 0u && f.dlc < 8u) {\n"
        "            CanFrame f8 = {};\n"
        "            f8.id = f.id; f8.ext = 0u; f8.req = 0u; f8.dlc = 8u;\n"
        "            memcpy(f8.data, f.data, f.dlc);\n"
        "            for (uint8_t k = f.dlc; k < 8u; ++k) f8.data[k] = 0u;\n"
        "            if (send_on_bus(bus, f8)) g_fog_sent++;\n"
        "        }", 1)

    save(p, s, crlf)
    print("patched main.cpp (%s)" % ("CRLF" if crlf else "LF"))


if __name__ == "__main__":
    locate()
    patch_main()
    print("v13.50 patch OK")
