#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
v13.47 补丁（基于 v13.46 树）：把雾灯帧从 GEAR 发送白名单里放出来

== 这一版找到的根因 ==

v13.46 实车报「车发 3E3 375 帧 · 补 266 帧成 0 帧 · 补发被总线挡住」。

266 次一次都没成，是 100% 确定性拒发。把 send_on_bus() 从头上读一遍：

    static bool send_on_bus(CanBusId bus, const CanFrame &frame) {
    #ifdef GEAR_BOARD_ONLY
        if (frame.id != CAN_ID_SCCM_RSTALK &&
            frame.id != 0x249u &&
            !(frame.id == CAN_ID_EPAS_STATUS && gear_nag_allow_370()) &&
            !(frame.id == CAN_ID_VCLEFT_SWITCH && (gear_nag_allow_3c2() || gear_mm_active())) &&
            !gear_st_allow(frame.id) &&
            !gear_hz_allow(frame.id) &&
            !gear_sg_allow(frame.id) &&
            !gear_fr_allow(frame.id) &&
            !gear_tr_allow(frame.id))
            return false;
    #endif

这是 v13.6 建「AP 免打扰」时立的闸：这块板子只能在白名单内的 ID 上发声，
防它往车上灌 EAP/FSD 帧。每加一个功能就往这里加一条 gear_xx_allow()。

逐条查这几个函数放行的 ID：
    gear_st_allow    -> 0x7A0 / 0x3C2
    gear_hz_allow    -> 0x3C2 / 0x3F5
    gear_sg_allow    -> 0x3C2
    gear_fr_allow    -> 0x1F9
    gear_tr_allow    -> 0x3B3
    （另有 0x229 / 0x249 / 0x370 / 0x3C2 直通）

0x3E3 / 0x3E2 一个都不在里面。而全文搜「0x3E3」，只出现在雾灯自己的
代码里，从没出现在白名单里。

所以 fog_enforce() 里那行 send_on_bus(bus, f) 走到第一道 if 就直接
return false —— driver->send() 根本没被调用过，一个字节都没上过总线。
车当然一点反应都没有。

这一条同时解释了此前所有看不懂的现象：
    * 收帧 375 帧正常      —— 接收路径没有白名单
    * 补发触发 266 次      —— fog_enforce() 确实跑起来了（v13.46 的功劳）
    * 成功 0 帧            —— 白名单 100% 拦下
    * 开箱/开前备箱能用    —— 0x1F9 / 0x3B3 在白名单里
    * 断电重启毫无变化     —— 跟驱动模式、跟 listen_only_ 一点关系都没有
    * v13.42/43/44 也全灭  —— 那时写 0x3F5，同样不在放行状态里

v13.42 到 v13.46 五版全部死在同一个地方。前面一直按「总线闸门 / 驱动只读 /
时间窗口」查，方向是错的：失败码 5「驱动拒发」本身就是误报，因为它记的是
send_on_bus() 的返回值，而那一层根本没把帧交给驱动。

== 这一版改什么 ==

1. 新增 gear_ff_allow(id)：雾灯功能开着时放行 0x3E3 / 0x3E2；关掉后只留
   1.5 秒收尾窗口（把灯收回来），之后彻底收手，不跟用户手动开灯对着干。
2. send_on_bus() 的白名单末尾接上它 —— 这是真正的修复。
3. 新增 g_tx_gate，记下最后一帧是被哪道门挡的：
       0 放行 / 1 GEAR 白名单 / 2 上电静默 / 3 驱动拒发
   失败码据此细分：6 = 被白名单挡住，7 = 上电静默，5 = 驱动真的拒发。
   v13.46 把三者一律记成 5，正是这个误报把排查带偏了五版。
4. 上报 g_tx_gate 到网页 / App，以后再出问题一眼能看出卡在哪一层。

== 关于实现方式 ==

这个脚本不依赖注释文本，也不依赖行尾：先把 \r\n 归一成 \n 再按代码结构
匹配，最后按原文件的行尾风格写回。CI 是 LF、本机经常是 CRLF，两边都能打。
"""
import os
import re
import sys

ROOT = None


def locate():
    global ROOT
    base = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for cand in (os.path.join(base, "esp32", ".firmware"),
                 base,
                 os.path.join(base, "firmware", "esp32", ".firmware")):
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


# 可选 job：只影响诊断精度，不影响雾灯能不能发出去。失配就跳过，不报错。
# 必选 job：少一个就编译不过或功能不生效，失配必须报错并打印上下文。
OPTIONAL = {"quiet-gate", "driver-gate", "block-split", "web-extern", "web-json"}

PROBE = {
    "quiet-gate": "g_tx_blocked",
    "driver-gate": "driver->send(frame)",
    "block-split": "g_fog_block = 5u",
    "web-extern": "fog_same_get",
    "web-json": "fog_same_get",
}


def show_context(s, probe):
    """诊断：把含 probe 的行连同行号打出来，方便下次一眼看出 CI 树到底长什么样。"""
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
            raise SystemExit("[%s] matched %d times (want 1); pattern=%s" % (tag, len(hits), pattern[:160]))
        s = re.sub(pattern, repl, s, count=1)
        done += 1
    save(p, s, crlf)
    print("patched %s (%d/%d jobs, %s)" % (fn, done, len(jobs), "CRLF" if crlf else "LF"))


def main():
    locate()

    # ── main.cpp ────────────────────────────────────────────────────────────
    main_jobs = []

    # 1) 关卡记录变量：插在 send_on_bus 定义之前（函数签名从很早就有，不会变）
    main_jobs.append((
        "gate-var",
        r"static bool send_on_bus\(CanBusId bus, const CanFrame &frame\) \{",
        "// [v13.47] 最后一帧被哪道门挡下的：0 放行 / 1 GEAR 白名单 / 2 上电静默 / 3 驱动拒发\n"
        "static uint8_t g_tx_gate = 0u;\n"
        "\n"
        "static bool send_on_bus(CanBusId bus, const CanFrame &frame) {",
    ))

    # 2) 前置声明（只匹配带分号的声明，定义是花括号不会误中）
    main_jobs.append((
        "ff-decl",
        r"bool gear_tr_allow\(uint32_t id\);[^\n]*",
        "bool gear_tr_allow(uint32_t id);                              // [v13.40] 开后备箱 0x3B3\n"
        "bool gear_ff_allow(uint32_t id);                              // [v13.47] 雾灯 0x3E3/0x3E2",
    ))

    # 3) 白名单末尾接上雾灯 —— 真正的修复
    main_jobs.append((
        "whitelist",
        r"\n([ \t]*)!gear_tr_allow\(frame\.id\)\)[^\n]*\n([ \t]*)return false;",
        "\n"
        r"\1!gear_tr_allow(frame.id) &&                           // [v13.40] 开后备箱帧"
        "\n"
        r"\1!gear_ff_allow(frame.id)) {                           // [v13.47] 雾灯 0x3E3/0x3E2"
        "\n"
        r"\1g_tx_gate = 1u;                                       // [v13.47] 被白名单挡的"
        "\n"
        r"\2return false;"
        "\n"
        "    }",
    ))

    # 4) 上电静默这道门也记一笔
    main_jobs.append((
        "quiet-gate",
        r"(\n([ \t]*)g_tx_blocked\+\+;)",
        r"\1\n\2g_tx_gate = 2u;                                       // [v13.47]",
    ))

    # 5) 驱动这道门：成功 0 / 失败 3
    main_jobs.append((
        "driver-gate",
        r"bool ok = driver \? driver->send\(frame\) : false;",
        "bool ok = driver ? driver->send(frame) : false;\n"
        "    g_tx_gate = ok ? 0u : 3u;                                 // [v13.47] 驱动到底放没放行",
    ))

    # 6) gear_ff_allow 的定义（放行规则本体）
    main_jobs.append((
        "ff-def",
        r"bool gear_tr_allow\(uint32_t id\) \{ return id == TR_ID && g_tr_active; \}([^\n]*)",
        r"bool gear_tr_allow(uint32_t id) { return id == TR_ID && g_tr_active; }\1"
        "\n"
        "\n"
        "// [v13.47] 雾灯 0x3E3 / 0x3E2 是「原因帧」，必须真的能出去。\n"
        "// 之前这里漏了，send_on_bus() 的前置白名单把它们挡掉，五版雾灯一帧都没上过总线。\n"
        "bool gear_ff_allow(uint32_t id) {\n"
        "    if (id != 0x3E3u && id != 0x3E2u) return false;\n"
        "    if (g_ff_on || g_rf_on) return true;                    // 功能开着就放行\n"
        "    return (int32_t)(millis() - g_fog_clear_until) < 0;     // 关了只留 1.5 秒收尾窗口\n"
        "}",
    ))

    # 7) 失败码细分：6 白名单 / 7 静默 / 5 驱动
    main_jobs.append((
        "block-split",
        r"(if \(send_on_bus\(bus, f\)\) \{[^}]*\}[ \t]*else \{)\s*g_fog_block = 5u;[^\n]*",
        r"\1\n"
        "        // [v13.47] 分清哪道门挡的：6=白名单 / 7=上电静默 / 5=驱动真的拒发\n"
        "        g_fog_block = (g_tx_gate == 1u) ? 6u : ((g_tx_gate == 2u) ? 7u : 5u);",
    ))

    # 8) getter
    main_jobs.append((
        "getter",
        r"uint32_t fog_same_get\(void\)\s*\{ return g_fog_same; \}[^\n]*",
        "uint32_t fog_same_get(void)    { return g_fog_same; }   // [v13.46] 车已达标、跳过次数\n"
        "uint8_t  tx_gate_get(void)     { return g_tx_gate; }    // [v13.47] 最后卡在哪道门",
    ))

    patch_file("main.cpp", main_jobs)

    # ── web_dashboard.cpp ──────────────────────────────────────────────────
    web_jobs = []

    web_jobs.append((
        "web-extern",
        r"extern uint32_t fog_same_get\(void\);[^\n]*",
        "extern uint32_t fog_same_get(void);   // [v13.46] 车已达标、跳过次数\n"
        "extern uint8_t  tx_gate_get(void);   // [v13.47] 最后卡在哪道门",
    ))

    web_jobs.append((
        "web-json",
        r"j \+= \(int\)fog_same_get\(\);[^\n]*",
        "j += (int)fog_same_get();     j += ',';   // [v13.46] 已达标跳过\n"
        '                j += "\\"txg\\":";        j += (int)tx_gate_get();      j += \',\';   // [v13.47] 0 放行 1 白名单 2 静默 3 驱动',
    ))

    patch_file("web_dashboard.cpp", web_jobs)

    print("v13.47 patch OK")


if __name__ == "__main__":
    main()
