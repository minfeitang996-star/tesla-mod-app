#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.56：雾灯命令帧改成「边沿单发」，并且急刹把前后雾灯一起带起来

v13.55 拿 12-06 12:41 那份录帧判「0x3F5 / 0x3F6 必须持续持有」，实车结果是
图标全出来、灯泡一帧不亮。回头重看那份录帧的毫秒表，其实写得明明白白：

    9.465  车发 0x3F5 byte4=84            灭
    9.481  盒子插一帧 0x3F5 byte4=C4      ← 车帧之后 16ms，只这一帧
    9.566  车自己发 C4                    ← 9.481 之后车就开始自己带新值
    9.665 9.766 9.868 9.967 10.066 ...    ← 每 99ms 一次，全是车自己播的
   10.382  车自己回 84

所以车是「锁存」的：插一帧它就记住并自己往下播。后面那一串 C4 不是盒子发的，
是车自己发的。v13.55 把「车自己播」误读成「命令要持续持有」，等于白白每 99ms
跟车抢一次同 ID 的仲裁——抢不到，还把自己那帧顶掉。

本版改法：
  1. 车每来一帧真 0x3F5 / 0x3F6，比一次「车报的位」和「我们要的位」。
     一样就什么都不做；不一样才排一帧，定在车帧之后 12ms 发出去。
  2. 只插一帧，插完静默。同一个目标最多插 2 帧，车还是不认就收手，不灌帧。
  3. 主循环那一拍错过了窗口（>30ms）就丢掉这一拍，等车下一帧重排，不硬发。
  4. 转向补光因此天然变成「常亮」：车回显亮了就没人和它不一样了，不再插帧。
     间隔闪才是「一亮一灭」，每翻一次排一帧——两种模式各走各的，不再混。
  5. 急刹命中时，除了原来的双闪，同时把前后雾灯按同一个亮灭节奏带起来。
其余功能（换挡、双闪、门把手、远光快闪、AP 免打扰、前后备箱）一律不动。
"""
import os
import sys

ROOT = None


def locate():
    global ROOT
    base = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for cand in (os.path.join(base, "esp32", ".firmware"), base,
                 os.path.join(base, "firmware", "esp32", ".firmware")):
        if os.path.isfile(os.path.join(cand, "main.cpp")):
            ROOT = cand
            return
    raise SystemExit("main.cpp not found under %s" % base)


def load():
    p = os.path.join(ROOT, "main.cpp")
    return p, open(p, encoding="utf-8").read()


def save(p, s):
    open(p, "w", encoding="utf-8", newline="\n").write(s)


def sub(s, old, new, tag):
    n = s.count(old)
    if n != 1:
        raise SystemExit("[%s] anchor matched %d:\n%s" % (tag, n, old[:240]))
    return s.replace(old, new, 1)


def cut_func(s, header, tag):
    """从 header 起做花括号配平，切掉整个函数，返回 (前, 函数体, 后)。"""
    i = s.find(header)
    if i < 0:
        raise SystemExit("[%s] header not found: %s" % (tag, header))
    j = s.find("{", i)
    if j < 0:
        raise SystemExit("[%s] no brace after header" % tag)
    depth = 0
    k = j
    while k < len(s):
        c = s[k]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return s[:i], s[i:k + 1], s[k + 1:]
        k += 1
    raise SystemExit("[%s] unbalanced braces" % tag)


VARS = '''
// ── [v13.56] 命令边沿单发：只跟车自己的回显走 ──────────────────────────────
// v13.55 的「每 99ms 持一次」被实车否定（图标出、灯泡不亮）。录帧的真实时序是
// 盒子在车帧之后 16ms 插一帧，车自己下一帧就带新值并一直保持 —— 车会锁存。
// 所以我们只在「车报的和我们要的不一样」时插一帧，插完就静默。
#define FCMD_EDGE_MS   12u   // 车帧之后多少毫秒发（录帧实测 16ms，留 4ms 余量）
#define FCMD_LATE_MS   30u   // 主循环错过这个点就丢掉这一拍，等车下一帧
#define FCMD_RETRY_MAX  2u   // 同一个目标最多插几帧；车还不认就收手，不灌帧
static bool     g_fcmd_edge_pend = false;   // 有一条排好的命令帧
static uint32_t g_fcmd_edge_at   = 0u;      // 定在这一刻发
static uint8_t  g_fcmd_edge_id   = 0u;      // HZ_ID(0x3F5) 或 0x3F6
static CanBusId g_fcmd_edge_bus  = CAN_BUS_PRIMARY;
static uint8_t  g_fcmd_edge_data[8] = {};
static uint8_t  g_fcmd_edge_dlc  = 8u;
static bool     g_fcmd_edge_on   = false;   // 这次是置亮还是撤掉
static uint8_t  g_fcmd_retry     = 0u;      // 同一目标已插几帧
static uint32_t g_ess_fog_until  = 0u;      // [v13.56] 急刹要求雾灯闪到这一刻

// 现在到底要不要雾灯亮着。三种来源：间隔闪的亮相位、转向补光按着的那一下、
// 急刹那几秒。三者任一成立就要亮，全都不成立就要灭。
static bool fcmd_want(void) {
    if ((g_ff_on || g_rf_on) && g_fog_lit) return true;
    if (g_fc_on && g_fc_live)              return true;
    if (g_ess_fog_until != 0u &&
        (int32_t)(millis() - g_ess_fog_until) < 0) return true;
    return false;
}

// 车每来一帧真 0x3F5 / 0x3F6 就在这里判一次。车报的和要的一致：清账、不发；
// 不一致：排一帧在车帧 +12ms 发出去。只排一次，插完等车自己回话。
static void fcmd_on_car_frame(uint32_t now, uint16_t id,
                              const uint8_t *data, uint8_t dlc, CanBusId bus) {
    bool want = fcmd_want();
    bool have;
    if (id == HZ_ID) {
        if (dlc < 5u) return;
        have = (data[4] & FOG_BIT_FRONT) != 0u;                 // 车报前雾灯亮没亮
    } else {
        if (dlc < 2u) return;
        have = (data[1] & 0x50u) == 0x50u;                      // 3F6 的那两位
    }
    if (want == have) {                                        // 车已经对上了，收手
        g_fcmd_retry     = 0u;
        g_fcmd_edge_pend = false;
        return;
    }
    if (g_fcmd_retry >= FCMD_RETRY_MAX) return;                // 插够了还不认，别灌帧
    if (g_fcmd_edge_pend) return;                              // 上一条还没发，等它
    uint8_t dl = (dlc > 8u) ? 8u : dlc;
    memcpy(g_fcmd_edge_data, data, dl);
    g_fcmd_edge_dlc  = dl;
    g_fcmd_edge_id   = id;
    g_fcmd_edge_bus  = bus;
    g_fcmd_edge_on   = want;
    g_fcmd_edge_at   = now + FCMD_EDGE_MS;
    g_fcmd_edge_pend = true;
}
'''

NEW_TICK = '''// ── [v13.56] 命令泵：只发排好的那一帧，发完就静默 ──────────────────────────
static void fog_cmd_tick(uint32_t now) {
    if (!g_fcmd_edge_pend) return;
    int32_t d = (int32_t)(now - g_fcmd_edge_at);
    if (d < 0) return;                                   // 还没到车帧后 12ms
    if (d > (int32_t)FCMD_LATE_MS) {                      // 这一拍错过了，等车下一帧重排
        g_fcmd_edge_pend = false;
        g_fcmd_block     = 6u;
        return;
    }
    {   // 只读 / 自动泊车 / OTA 时驱动直接拒发，别白写
        uint8_t gate = mm_tx_gate_block();
        if (gate != 0u) {
            g_fcmd_block     = (uint8_t)(10u + gate);
            g_fcmd_edge_pend = false;
            return;
        }
    }
    CanFrame f = {};
    f.id   = g_fcmd_edge_id;
    f.ext  = 0u;
    f.req  = 0u;
    f.dlc  = g_fcmd_edge_dlc;
    memcpy(f.data, g_fcmd_edge_data, g_fcmd_edge_dlc);
    if (g_fcmd_edge_id == HZ_ID) {
        if (g_fcmd_edge_dlc <= 4u) { g_fcmd_edge_pend = false; return; }
        if (g_fcmd_edge_on) f.data[4] |=  FOG_BIT_FRONT;
        else                f.data[4] &= (uint8_t)~FOG_BIT_FRONT;
        g_fcmd_3f5_tx = now;                             // 自己的回环 12ms 内不当底片
    } else {
        if (g_fcmd_edge_dlc > 1u) {
            if (g_fcmd_edge_on) f.data[1] |=  0x50u;
            else                f.data[1] &= (uint8_t)~0x50u;
        }
        if (g_fcmd_edge_dlc > 2u) {
            if (g_fcmd_edge_on) f.data[2] |=  0x01u;
            else                f.data[2] &= (uint8_t)~0x01u;
        }
        g_fcmd_3f6_tx = now;
    }
    g_fcmd_edge_pend = false;
    if (send_on_bus(g_fcmd_edge_bus, f)) {
        g_fcmd_n++;
        g_fcmd_block = 0u;
        g_fcmd_retry++;
    } else {
        g_fcmd_block = 5u;
    }
}'''

MAIN = []


def main():
    locate()
    p, s = load()

    # 1) 变量区：在 g_fcmd_block 之后插新变量 + fcmd_want + fcmd_on_car_frame
    anchor = "static uint8_t  g_fcmd_block   = 0u;   // 0 \u6b63\u5e38 4 \u5e95\u7247\u8fc7\u671f 5 \u603b\u7ebf\u62d2\u53d1\n"
    s = sub(s, anchor, anchor + VARS, "vars")

    # 2) 0x3F5 捕获：车真帧到了，交给边沿判定
    old = "        g_fcmd_3f5_ms = millis();\n"
    new = ("        g_fcmd_3f5_ms = millis();\n"
           "        {   // [v13.56] 车帧到：要改位就排一帧在 +12ms\n"
           "            uint8_t dl = (frame->dlc > 8u) ? 8u : frame->dlc;\n"
           "            fcmd_on_car_frame(millis(), HZ_ID, frame->data, dl, bus);\n"
           "        }\n")
    s = sub(s, old, new, "cap3f5")

    # 3) 0x3F6 捕获：同上
    old = "            g_fcmd_3f6_ms  = millis();\n"
    new = ("            g_fcmd_3f6_ms  = millis();\n"
           "            fcmd_on_car_frame(millis(), 0x3F6u, frame->data, dl, bus);\n")
    s = sub(s, old, new, "cap3f6")

    # 4) 砍掉旧的 g_fcmd_want，换掉整个 fog_cmd_tick
    pre, body, post = cut_func(s, "static bool g_fcmd_want(void)", "cutwant")
    pre2, tick, post2 = cut_func(post, "static void fog_cmd_tick(uint32_t now)", "cuttick")
    s = pre + pre2 + NEW_TICK + post2

    # 5) 白名单里那处引用改名
    s = sub(s, "if (id == HZ_ID || id == 0x3F6u) return g_fcmd_want();",
            "if (id == HZ_ID || id == 0x3F6u) return fcmd_want();", "allow")

    # 6) 雾灯间隔闪的目标位把「急刹那几秒」也算进来
    s = sub(s, "        bool want_on = g_ff_on || g_rf_on;",
            "        bool want_on = g_ff_on || g_rf_on ||\n"
            "                       (g_ess_fog_until != 0u &&\n"
            "                        (int32_t)(now - g_ess_fog_until) < 0);", "fogtick")

    # 7) 急刹命中：双闪照旧，同时把前后雾灯带起来
    old = ("    if (hz_req_start(dur, 4u)) {\n"
           "        g_ess_cool = now + dur + ESS_COOL_MS;\n"
           "        g_ess_n++;\n"
           "    }\n")
    new = ("    if (hz_req_start(dur, 4u)) {\n"
           "        g_ess_cool = now + dur + ESS_COOL_MS;\n"
           "        g_ess_n++;\n"
           "        g_ess_fog_until = now + dur;   // [v13.56] 前后雾灯跟双闪同节奏\n"
           "    }\n")
    s = sub(s, old, new, "essfog")

    # 8) 转向补光：已经把位按上去了就别再每 150ms 撞一次，交给车锁存
    old = "    if ((uint32_t)(now - g_fc_last) < 150u) return;    // 自己别连撞，给车身模块留处理时间"
    new = ("    // [v13.56] 已经按上去过就别再撞：车锁存后自己会保持，越撞越闪。\n"
           "    // 这也是转向补光从「一闪一闪」变回「常亮」的关键。\n"
           "    if (g_fc_live && (uint32_t)(now - g_fc_last) > 400u) return;\n"
           "    if ((uint32_t)(now - g_fc_last) < 150u) return;    // 自己别连撞，给车身模块留处理时间")
    s = sub(s, old, new, "fcedge")

    save(p, s)
    print("patched main.cpp (v13.56 edge command + ESS fog)")


if __name__ == "__main__":
    main()
