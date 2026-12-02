#!/usr/bin/env python3
"""v13.5：滚轮换挡收尾修 —— byte2 归零 + 净和/首拍判向 + 700ms 反向锁 + 闭环修正 1 次。

跑在 v13.4 已经打过补丁的树上（CI 顺序：v13 → v131 → v132 → v133 → v134 → v135）。
用法：python apply-gear-burst-v135-patch.py <工程根>（默认 = 本脚本上一级目录）
"""
import io
import os
import sys

FWREL = os.path.join("esp32", ".firmware")

FAILS = []


def load(path):
    with io.open(path, "r", encoding="utf-8", newline="") as f:
        return f.read()


def save(path, text):
    with io.open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def sub(text, old, new, tag, count=1):
    n = text.count(old)
    if n != count:
        FAILS.append("%s: 期望命中 %d 处，实际 %d 处" % (tag, count, n))
        return text
    print("OK   %s" % tag)
    return text.replace(old, new)


def block(lines):
    return "\n".join(lines) + "\n"


def main(root):
    fw = os.path.join(root, FWREL)
    main_c = os.path.join(fw, "main.cpp")
    web_c = os.path.join(fw, "web_dashboard.cpp")

    src = load(main_c)

    # ── 1. 常量 ────────────────────────────────────────────────────────────
    C_ANCHOR = "static constexpr uint32_t GEAR_WHEEL_TX_RETRY_BUDGET = 6u;   // v13.4：不撞帧了，重试预算收回 6\n"
    # ── 1b. gear_wheel_request 里复位修正额度（App 直发也覆盖）────────────
    Q_OLD = block([
        "void gear_wheel_request(int kind) {",
        "    if (kind < 1 || kind > 4) return;",
        "    g_gw_req = kind;",
        "}",
    ])
    Q_NEW = block([
        "void gear_wheel_request(int kind) {",
        "    if (kind < 1 || kind > 4) return;",
        "    g_gw_req = kind;",
        "    g_gw_fix_used   = false;   // v13.5：每一次新请求都重开修正额度",
        "    g_gw_req_is_fix = false;   // 闭环补发会在这之后把它重新置位",
        "}",
    ])
    src = sub(src, Q_OLD, Q_NEW, "request()：复位修正额度")

    C_NEW = C_ANCHOR + "\n" + block([
        "// v13.5：判向不再「来一拍就发」。滚轮一格会先吐一拍、再回弹一拍，谁最后到听谁的",
        "// 就等于让回弹说了算 —— 挂 D 有时变 R、挂 R 有时变 D 就是这么来的。",
        "// 改成攒一小段窗口取正负净和，定完方向锁一段时间丢所有拍子。",
        "static constexpr uint32_t GEAR_SWC_SETTLE_MS   = 80u;   // 窗口：攒这么久再判",
        "static constexpr uint32_t GEAR_SWC_LOCK_MS     = 700u;  // 判完这段时间丢掉所有 tick",
        "static constexpr int      GEAR_SWC_COMMIT_N    = 2;     // 净和到 ±2 就是干脆的一格，立即判",
        "static constexpr uint32_t GEAR_SWC_VERIFY_MS   = 300u;  // 发完多久去读车实际挡位",
        "static constexpr uint32_t GEAR_SWC_VERIFY_AGE  = 2000u; // 车报挡位的新鲜度要求",
        "// 车自己报的挡位：DI_gear 0 INVALID / 1 P / 2 R / 3 N / 4 D / 7 SNA",
        "static constexpr uint8_t  DI_GEAR_R            = 2u;",
        "static constexpr uint8_t  DI_GEAR_D            = 4u;",
    ]) + "\n"
    src = sub(src, C_ANCHOR, C_NEW, "常量：判向窗口/反向锁/闭环校验")

    # ── 2. 状态 ────────────────────────────────────────────────────────────
    S_ANCHOR = "static volatile uint8_t  g_gw_step_i     = 0;\n"
    S_NEW = S_ANCHOR + "\n" + block([
        "// v13.5：滚轮判向的净和累加器、反向锁、以及发完的闭环核对。",
        "static int      g_swc_net        = 0;    // 当前窗口的正负净和",
        "static int      g_swc_first_sig  = 0;    // 窗口第一拍的方向（回弹把它抵消到 0 也不丢）",
        "static uint32_t g_swc_net_ms     = 0;    // 窗口第一拍的时刻",
        "static uint32_t g_swc_lock_until = 0;    // 这段时间内丢掉所有 tick",
        "static uint8_t  g_gw_last_kind   = 0;    // 上一束是 D(1) 还是 R(2)",
        "static uint8_t  g_gw_verify_kind = 0;    // 待核对的方向，0 = 没有",
        "static uint32_t g_gw_verify_ms   = 0;",
        "static uint8_t  g_gw_expect      = 0;    // 期望 di_gear（2 = R，4 = D）",
        "static uint8_t  g_gw_actual      = 0;    // 核对时车报的挡位",
        "static uint8_t  g_gw_fix_count   = 0;    // 本 boot 一共修正了几次",
        "static bool     g_gw_fix_used    = false;",
        "static bool     g_gw_req_is_fix   = false;   // 这一格是不是闭环补发的",
    ]) + "\n"
    src = sub(src, S_ANCHOR, S_NEW, "状态：净和/锁/闭环")

    # ── 3. 对外暴露修正次数 ─────────────────────────────────────────────────
    A_ANCHOR = "const char *gear_trace_last(void)         { return g_gear_trace; }\n"
    A_NEW = A_ANCHOR + "uint8_t  gear_wheel_fix_count(void)      { return g_gw_fix_count; }   // v13.5\n"
    src = sub(src, A_ANCHOR, A_NEW, "对外：gear_wheel_fix_count()")

    # ── 4. byte2 归零 ──────────────────────────────────────────────────────
    B_OLD = block([
        "    // v13.4：不再写死 byte2 / 保留位，照抄车最近一帧（CRC 只跟位置和计数器有关，",
        "    // 所以改了这两处校验仍然成立）。",
        "    if (g_gw_live_valid) {",
        "        f.data[1] = (uint8_t)((f.data[1] & (uint8_t)~0x80u) | (g_gw_live_b1 & 0x80u));",
        "        if (f.dlc > 2) f.data[2] = g_gw_live_b2;",
        "    }",
    ])
    B_NEW = block([
        "    // v13.5：byte2 一律写 0。0x229 的 byte2 bits[1:0] 是 SCCM_parkButtonStatus，",
        "    // v13.4 整段照抄车那一帧，等于把「驻车键按下」重放一遍 —— 车自己进 P，",
        "    // 用户看到的就是「挂 R 会自己驻停」。byte1 只保留最高位（跟车对齐）。",
        "    if (g_gw_live_valid) {",
        "        f.data[1] = (uint8_t)((f.data[1] & (uint8_t)~0x80u) | (g_gw_live_b1 & 0x80u));",
        "    }",
        "    if (f.dlc > 2) f.data[2] = 0x00u;",
    ])
    src = sub(src, B_OLD, B_NEW, "tx_one：byte2 写死 0x00")

    # ── 5. 发完排核对 + verify 本体 ────────────────────────────────────────
    T_OLD = block([
        "        g_gw_own = false;",
        "        g_gw_req = 0;",
        "    }",
        "}",
    ])
    T_NEW = block([
        "        g_gw_own = false;",
        "        g_gw_req = 0;",
        "        // v13.5：整束发完了，记下该核对的方向，300ms 后读一次车实际挡位。",
        "        if (g_gw_code == GearWheel_Sent && g_gw_last_kind != 0) {",
        "            g_gw_verify_kind = g_gw_last_kind;",
        "            g_gw_verify_ms   = millis();",
        "            g_gw_expect      = g_gw_last_kind == 1 ? DI_GEAR_D : DI_GEAR_R;",
        "        }",
        "    }",
        "}",
        "",
        "// v13.5：闭环。挡杆脉冲到底有没有被车认，只有车自己报的 DI_gear 说了算",
        "// （1 P / 2 R / 3 N / 4 D）。发完 300ms 读一次，对不上就补一束，整格最多补 1 次。",
        "static void gear_wheel_verify(uint32_t now) {",
        "    if (g_gw_verify_kind == 0) return;",
        "    if ((uint32_t)(now - g_gw_verify_ms) < GEAR_SWC_VERIFY_MS) return;",
        "    uint8_t kind   = g_gw_verify_kind;",
        "    uint8_t expect = g_gw_expect;",
        "    g_gw_verify_kind = 0;",
        "    if (g_gw_req != 0) return;                 // 手上已经有一格在等，别掺进去",
        "    uint8_t  actual = 0;",
        "    bool     seen   = false;",
        "    uint32_t tick   = 0;",
        "    state_enter();",
        "    actual = g_state.di_gear;",
        "    seen   = g_state.di_gear_seen;",
        "    tick   = g_state.last_gear_tick_ms;",
        "    state_exit();",
        "    g_gw_actual = actual;",
        "    if (!seen || (uint32_t)(now - tick) > GEAR_SWC_VERIFY_AGE) return;   // 车没报，不瞎修",
        "    if (actual == expect) return;              // 对上了",
        "    if (g_gw_fix_used) return;                 // 这一格已经补过一次，不再纠缠",
        "    g_gw_fix_count = (uint8_t)(g_gw_fix_count + 1u);",
        "    Serial.printf(\"[GEAR] verify: asked %s, car says %u -> one correction\\n\",",
        "                  kind == 1 ? \"D\" : \"R\", (unsigned)actual);",
        "    gear_wheel_request(kind);                  // 重发同一方向一束",
        "    g_gw_req_is_fix = true;                    // 标记：这不是用户的新一格",
        "    g_gw_fix_used = true;                      // 整格只补一次，补完后的核对也不再补",
        "}",
    ])
    src = sub(src, T_OLD, T_NEW, "task 收尾排核对 + gear_wheel_verify()")

    # ── 6. tick 里调核对 ───────────────────────────────────────────────────
    K_OLD = block([
        "        return;",
        "    }",
        "",
        "    int kind = g_gw_req;",
    ])
    K_NEW = block([
        "        return;",
        "    }",
        "",
        "    gear_wheel_verify(now);        // v13.5：上一束发完的闭环核对",
        "",
        "    int kind = g_gw_req;",
    ])
    src = sub(src, K_OLD, K_NEW, "tick：调用 gear_wheel_verify()")

    # ── 7. 记下这一束的方向 ────────────────────────────────────────────────
    R_OLD = block([
        "    int kind = g_gw_req;",
        "    if (kind == 0) return;",
        "    g_gw_req = 0;",
        "    g_gw_ms = now;",
    ])
    R_NEW = block([
        "    int kind = g_gw_req;",
        "    if (kind == 0) return;",
        "    g_gw_req = 0;",
        "    g_gw_ms = now;",
        "    g_gw_last_kind = (uint8_t)kind;      // v13.5：给闭环核对留方向",
        "    bool is_fix = g_gw_req_is_fix;        // v13.5：补发那一束不重开额度",
        "    g_gw_req_is_fix = false;",
        "    if (!is_fix) g_gw_fix_used = false;  // 新的一格，修正额度重新给",
    ])
    src = sub(src, R_OLD, R_NEW, "tick：记录方向 + 复位修正额度")

    # ── 8. 判向：净和 + 首拍 + 反向锁 ──────────────────────────────────────
    L_OLD = block([
        "    if (dl == 0 && dr == 0) return;",
        "",
        "    // A wheel that reports \"ticks since resting\" falls back to zero after a",
        "    // detent; treat that return as the end of the gesture, not a shift the",
        "    // other way. (A car that reports a running tally never sits at 0 here.)",
        "    if ((left == 0 && dl < 0) || (right == 0 && dr < 0)) return;",
        "    if (dl > 4 || dl < -4 || dr > 4 || dr < -4) return;   // fast spin / bogus",
        "",
        "    // Only the wheel(s) the user bound to shifting may move the gear.",
        "    if (!g_swc_on) return;",
        "    if (!g_swc_left_on)  dl = 0;",
        "    if (!g_swc_right_on) dr = 0;",
        "    if (dl == 0 && dr == 0) return;",
        "",
        "    int dir = (dl != 0) ? (dl > 0 ? 1 : -1) : (dr > 0 ? 1 : -1);",
        "    // v13.3：500ms 去抖会把你连滚的第二、第三格吃掉，而一束本身只跑 500ms。",
        "    // 改成 150ms：一束还没跑完时的额外格数由 g_gw_own 的 Busy 挡掉，不会连跳。",
        "    if ((uint32_t)(now_ms - g_swc_last_ms) < 150u && g_swc_last_ms != 0u) return;",
        "    g_swc_last_ms = now_ms;",
        "    gear_wheel_request(dir > 0 ? 1 : 2);   // 1 = D (roll up), 2 = R (roll down)",
        "    Serial.printf(\"[GEAR] swc %s roll -> %s (L=%d R=%d)\\n\",",
        "                  dl != 0 ? \"left\" : \"right\", dir > 0 ? \"D\" : \"R\", left, right);",
    ])
    L_NEW = block([
        "    // Only the wheel(s) the user bound to shifting may move the gear.",
        "    if (!g_swc_on) { g_swc_net = 0; g_swc_first_sig = 0; return; }",
        "    if (!g_swc_left_on)  dl = 0;",
        "    if (!g_swc_right_on) dr = 0;",
        "",
        "    if (dl == 0 && dr == 0) {",
        "        // 这一帧没拍子：窗口到点就在这里收掉（0x3C2 自己在推，不会卡住）。",
        "        gear_wheel_commit(now_ms, left, right);",
        "        return;",
        "    }",
        "",
        "    // A wheel that reports \"ticks since resting\" falls back to zero after a",
        "    // detent; treat that return as the end of the gesture, not a shift the",
        "    // other way. (A car that reports a running tally never sits at 0 here.)",
        "    if ((left == 0 && dl < 0) || (right == 0 && dr < 0)) {",
        "        gear_wheel_commit(now_ms, left, right);",
        "        return;",
        "    }",
        "    if (dl > 4 || dl < -4 || dr > 4 || dr < -4) {",
        "        g_swc_net = 0;                        // 狂转 / 假计数，整窗作废",
        "        g_swc_first_sig = 0;",
        "        return;",
        "    }",
        "",
        "    // v13.5：攒净和再判，回弹自己抵消；判完锁 700ms，锁内所有拍子丢掉。",
        "    bool locked = g_swc_lock_until != 0u && (int32_t)(now_ms - g_swc_lock_until) < 0;",
        "    if (locked) { g_swc_net = 0; g_swc_first_sig = 0; return; }",
        "    int tick = (dl != 0) ? dl : dr;",
        "    if (g_swc_net == 0 && g_swc_first_sig == 0) {",
        "        g_swc_net_ms    = now_ms;             // 窗口第一拍",
        "        g_swc_first_sig = tick > 0 ? 1 : -1;   // 一格的\"第一个方向\"记死",
        "    }",
        "    g_swc_net += tick;",
        "    gear_wheel_commit(now_ms, left, right);",
    ])
    src = sub(src, L_OLD, L_NEW, "poll_swc：净和判向 + 反向锁")

    # ── 9. commit 本体（放在 poll_swc 前面）───────────────────────────────
    P_ANCHOR = "static void gear_wheel_poll_swc(const CanFrame *frame, uint32_t now_ms) {\n"
    P_NEW = block([
        "// v13.5：净和到 ±2 就是干脆的一格，立即判；只有半拍就先等满窗口（80ms）。",
        "// 关键一条：窗口里哪怕只剩回弹、净和归零，方向也按「第一拍」走 —— 真挡杆的",
        "// 第一拍永远是对的，后面那拍是回弹。这样既不会被回弹翻方向，也不会整格丢掉。",
        "static void gear_wheel_commit(uint32_t now_ms, int left, int right) {",
        "    if (g_swc_net == 0 && g_swc_first_sig == 0) return;",
        "    bool strong = g_swc_net >= GEAR_SWC_COMMIT_N || g_swc_net <= -GEAR_SWC_COMMIT_N;",
        "    if (!strong && (uint32_t)(now_ms - g_swc_net_ms) < GEAR_SWC_SETTLE_MS) return;",
        "    int net = g_swc_net;",
        "    int sig = g_swc_first_sig;",
        "    g_swc_net = 0;",
        "    g_swc_first_sig = 0;",
        "    int dir = net != 0 ? (net > 0 ? 1 : -1) : (sig > 0 ? 1 : -1);",
        "    g_swc_lock_until = now_ms + GEAR_SWC_LOCK_MS;",
        "    g_swc_last_ms = now_ms;",
        "    gear_wheel_request(dir > 0 ? 1 : 2);      // 1 = D，2 = R",
        "    Serial.printf(\"[GEAR] swc net %+d first %+d -> %s (L=%d R=%d)\\n\",",
        "                  net, sig, dir > 0 ? \"D\" : \"R\", left, right);",
        "}",
        "",
    ]) + P_ANCHOR
    src = sub(src, P_ANCHOR, P_NEW, "新增 gear_wheel_commit()")

    save(main_c, src)

    # ── 10. 状态 JSON 暴露修正次数 ──────────────────────────────────────────
    web = load(web_c)
    W_ANCHOR = "extern const char *gear_trace_last(void);   // v13.3\n"
    W_NEW = W_ANCHOR + "extern uint8_t gear_wheel_fix_count(void);  // v13.5\n"
    web = sub(web, W_ANCHOR, W_NEW, "web：extern 修正次数")

    J_ANCHOR = "    j += \"\\\"gear_trace\\\":\\\"\"; j += gear_trace_last(); j += \"\\\",\";              // v13.3\n"
    J_NEW = J_ANCHOR + "    j += \"\\\"gear_fix\\\":\"; j += (int)gear_wheel_fix_count(); j += \",\";     // v13.5\n"
    web = sub(web, J_ANCHOR, J_NEW, "web：status 加 gear_fix")

    save(web_c, web)

    if FAILS:
        print("\n".join(["FAIL " + f for f in FAILS]))
        return 1
    print("v13.5 patch applied")
    return 0


if __name__ == "__main__":
    root = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.exit(main(root))
