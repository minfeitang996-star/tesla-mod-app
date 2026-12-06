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

逐条查这七个函数放行的 ID：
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

v13.42 到 v13.46 五版全部死在同一个地方。前面一直按「总线闸门/驱动只读/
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
"""
import os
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


def _read(fn):
    p = os.path.join(ROOT, fn)
    with open(p, "r", encoding="utf-8") as f:
        return p, f.read()


def _write(p, s):
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(s)


def patch(fn, pairs):
    p, s = _read(fn)
    for i, (old, new) in enumerate(pairs):
        n = s.count(old)
        if n != 1:
            raise SystemExit("[%s] anchor %d matched %d times:\n%s" % (fn, i, n, old[:300]))
        s = s.replace(old, new, 1)
    _write(p, s)
    print("patched %s (%d anchors)" % (fn, len(pairs)))


def main():
    locate()

    # ── main.cpp ────────────────────────────────────────────────────────────
    main_pairs = []

    # 1) 关卡记录变量：放在 g_tx_blocked 旁边，send_on_bus 之前
    main_pairs.append((
        "uint32_t g_tx_blocked = 0;                // 静默期挡掉的帧数（/api/status）",
        "uint32_t g_tx_blocked = 0;                // 静默期挡掉的帧数（/api/status）\n"
        "// [v13.47] 最后一帧被哪道门挡下的：0 放行 / 1 GEAR 白名单 / 2 上电静默 / 3 驱动拒发\n"
        "static uint8_t g_tx_gate = 0u;"
    ))

    # 2) 前置声明
    main_pairs.append((
        "bool gear_tr_allow(uint32_t id);                              // [v13.40] 开后备箱 0x3B3",
        "bool gear_tr_allow(uint32_t id);                              // [v13.40] 开后备箱 0x3B3\n"
        "bool gear_ff_allow(uint32_t id);                              // [v13.47] 雾灯 0x3E3/0x3E2"
    ))

    # 3) 白名单末尾接上雾灯 —— 真正的修复
    main_pairs.append((
        "        !gear_tr_allow(frame.id))                             // [v13.40] 开后备箱帧\n"
        "        return false;",
        "        !gear_tr_allow(frame.id) &&                           // [v13.40] 开后备箱帧\n"
        "        !gear_ff_allow(frame.id)) {                           // [v13.47] 雾灯 0x3E3/0x3E2\n"
        "        g_tx_gate = 1u;                                       // [v13.47] 被白名单挡的\n"
        "        return false;\n"
        "    }"
    ))

    # 4) 静默期与驱动两道门也各记一笔
    main_pairs.append((
        "    if (tx_quiet_hold()) {          // 上电静默：一个字节都不往总线放\n"
        "        g_tx_blocked++;\n"
        "        return false;\n"
        "    }\n"
        "    CanDriver *driver = can_for_bus(bus);\n"
        "    bool ok = driver ? driver->send(frame) : false;",
        "    if (tx_quiet_hold()) {          // 上电静默：一个字节都不往总线放\n"
        "        g_tx_blocked++;\n"
        "        g_tx_gate = 2u;                                       // [v13.47]\n"
        "        return false;\n"
        "    }\n"
        "    CanDriver *driver = can_for_bus(bus);\n"
        "    bool ok = driver ? driver->send(frame) : false;\n"
        "    g_tx_gate = ok ? 0u : 3u;                                 // [v13.47] 驱动到底放没放行"
    ))

    # 5) gear_ff_allow 的定义（放行规则本体）
    main_pairs.append((
        "bool gear_tr_allow(uint32_t id) { return id == TR_ID && g_tr_active; }   // [v13.40]",
        "bool gear_tr_allow(uint32_t id) { return id == TR_ID && g_tr_active; }   // [v13.40]\n"
        "\n"
        "// [v13.47] 雾灯 0x3E3 / 0x3E2 是「原因帧」，必须真的能出去。\n"
        "// 之前这里漏了，send_on_bus() 的前置白名单把它们挡掉，五版雾灯一帧都没上过总线。\n"
        "bool gear_ff_allow(uint32_t id) {\n"
        "    if (id != 0x3E3u && id != 0x3E2u) return false;\n"
        "    if (g_ff_on || g_rf_on) return true;                    // 功能开着就放行\n"
        "    return (int32_t)(millis() - g_fog_clear_until) < 0;     // 关了只留 1.5 秒收尾窗口\n"
        "}"
    ))

    # 6) 失败码细分：6 白名单 / 7 静默 / 5 驱动
    main_pairs.append((
        "    } else {\n"
        "        g_fog_block = 5u;              // 驱动拒发：总线挡住\n"
        "    }",
        "    } else {\n"
        "        // [v13.47] 分清哪道门挡的：6=白名单 / 7=上电静默 / 5=驱动真的拒发\n"
        "        g_fog_block = (g_tx_gate == 1u) ? 6u : ((g_tx_gate == 2u) ? 7u : 5u);\n"
        "    }"
    ))

    # 7) getter
    main_pairs.append((
        "uint32_t fog_same_get(void)    { return g_fog_same; }   // [v13.46] 车已达标、跳过次数",
        "uint32_t fog_same_get(void)    { return g_fog_same; }   // [v13.46] 车已达标、跳过次数\n"
        "uint8_t  tx_gate_get(void)     { return g_tx_gate; }    // [v13.47] 最后卡在哪道门"
    ))

    patch("main.cpp", main_pairs)

    # ── web_dashboard.cpp ──────────────────────────────────────────────────
    web_pairs = []

    web_pairs.append((
        "extern uint32_t fog_same_get(void);",
        "extern uint32_t fog_same_get(void);\n"
        "extern uint8_t  tx_gate_get(void);   // [v13.47] 最后卡在哪道门"
    ))

    web_pairs.append((
        "j += \"\\\"fog_sm\\\":\";    j += (int)fog_same_get();     j += ',';   // [v13.46] 已达标跳过",
        "j += \"\\\"fog_sm\\\":\";    j += (int)fog_same_get();     j += ',';   // [v13.46] 已达标跳过\n"
        "                j += \"\\\"txg\\\":\";       j += (int)tx_gate_get();      j += ',';   // [v13.47] 0 放行 1 白名单 2 静默 3 驱动"
    ))

    patch("web_dashboard.cpp", web_pairs)

    print("v13.47 patch OK")


if __name__ == "__main__":
    main()
