# -*- coding: utf-8 -*-
r"""v14.0-fsd-r1：给 TLSSC No-Reboot 加"多帧补发 + 可观测"。

背景：v14.0 只补发一次，若那一帧在车唤醒瞬间被丢，配置就又掉了；而且有没有成功
只能串口看。本补丁（必须打在 apply-fsd-merge-nr-patch.py 之后）：

1. 补发改成"唤醒后头 3 次见到 0x331 都补发一次"（TNR_REPLAY_SHOTS），不阻塞、不 delay。
2. 三个计数器 g_tnr_replay_ok / g_tnr_replay_fail / g_tnr_shots 变成外部可链接，
   并写进 /api/status：tnr_ok、tnr_fail、tnr_shots（App / 网页只读可见）。
3. 校验字节默认保持原样（跟上游 TLSSC Restore 一致）；要按协议重算 byte7 的变体，
   构建时加 -DTNR_CKSUM=1 即可，两种都留了代码路径。

用法：python apply-fsd-merge-nr-r1-patch.py <firmware-repo-root>
"""
import io, sys
from pathlib import Path

if len(sys.argv) != 2:
    print("usage: apply-fsd-merge-nr-r1-patch.py <firmware-repo-root>", file=sys.stderr)
    raise SystemExit(2)

root = Path(sys.argv[1]).resolve()
fw = root / "esp32" / ".firmware"


def edit(path, pairs):
    p = fw / path
    text = io.open(p, encoding="utf-8").read()
    for label, old, new in pairs:
        n = text.count(old)
        print("%-52s %s" % (label, "OK" if n == 1 else "FAIL(%d)" % n))
        assert n == 1, label
        text = text.replace(old, new, 1)
    io.open(p, "w", encoding="utf-8", newline="\n").write(text)


edit("main.cpp", [
    # 1) 校验工具头（只有 TNR_CKSUM 变体才用到重算，但头文件本身无害）
    (
        "main.cpp include fsd_checksum",
        '#include "prefs.h"',
        '#include "prefs.h"\n#include "../../fsd_logic/fsd_checksum.h"   // TNR_CKSUM variant',
    ),
    # 2) 计数器改成可外部链接 + 多次补发常量
    (
        "main.cpp 计数器导出",
        """static uint8_t  g_tnr_cache[CAN_FRAME_MAX_DATA_LEN];
static bool     g_tnr_have = false;
static bool     g_tnr_done = false;
static uint32_t g_tnr_replay_ok = 0;
static uint32_t g_tnr_replay_fail = 0;""",
        """static constexpr uint8_t TNR_REPLAY_SHOTS = 3;   // 唤醒后头 N 次 0x331 都补发
static uint8_t  g_tnr_cache[CAN_FRAME_MAX_DATA_LEN];
static bool     g_tnr_have = false;
bool     g_tnr_done = false;            // 至少补发过一次（只作状态展示）
uint32_t g_tnr_replay_ok = 0;           // 外部可链接：web /api/status 读
uint32_t g_tnr_replay_fail = 0;
uint32_t g_tnr_shots = 0;""",
    ),
    # 3) 不再"一次就收手"
    (
        "main.cpp 多次补发",
        """    if (g_tnr_done) return;
    g_tnr_done = true;                       // one attempt per boot, pass or fail""",
        """    if (g_tnr_shots >= TNR_REPLAY_SHOTS) return;   // 前 N 次都推，别指望第一帧就落地
    g_tnr_done = true;""",
    ),
    # 4) 发送前可选重算校验 + 计数
    (
        "main.cpp 发送+计数",
        """    memcpy(out.data, g_tnr_cache, CAN_FRAME_MAX_DATA_LEN);
    bool sent = send_on_bus(bus, out);
    if (sent) g_tnr_replay_ok++; else g_tnr_replay_fail++;""",
        """    memcpy(out.data, g_tnr_cache, CAN_FRAME_MAX_DATA_LEN);
#ifdef TNR_CKSUM
    // 按 Tesla 加和校验重算 byte7（sum(id_lo,id_hi,data[0..6]) & 0xFF）。
    // 默认不编进去：上游 TLSSC Restore 也是原样转发，社区实测可用；万一车端校验
    // 才需要这一版。
    out.data[7] = tesla_additive_checksum(CAN_ID_DAS_AP_CONFIG, out.data, 7);
#endif
    bool sent = send_on_bus(bus, out);
    g_tnr_shots++;
    if (sent) g_tnr_replay_ok++; else g_tnr_replay_fail++;""",
    ),
    # 5) 串口行：改成 String 拼接（printf 的格式串在 r1 首版包内被优化掉过，改用拼接可查）
    (
        "main.cpp 串口行改拼接",
        r'''    Serial.printf("[TLSSC-NR] replay on boot/wake: %s (ok=%lu fail=%lu)\n",
                  sent ? "sent" : "FAILED",
                  (unsigned long)g_tnr_replay_ok, (unsigned long)g_tnr_replay_fail);''',
        r'''    Serial.println(String("TLSSC-NR replay ") + String((unsigned)g_tnr_shots) + "/" +
                   String((unsigned)TNR_REPLAY_SHOTS) + (sent ? " sent" : " FAILED") +
                   " ok=" + String((unsigned long)g_tnr_replay_ok) +
                   " fail=" + String((unsigned long)g_tnr_replay_fail));''',
    ),
    # 5b) 启动打一行"r1 在位"，包内可核对
    (
        "main.cpp r1 在位标记",
        '''static void tnr_cache_boot_load() {
    g_tnr_have = prefs_tnr_load(g_tnr_cache, CAN_FRAME_MAX_DATA_LEN);''',
        '''static void tnr_cache_boot_load() {
    Serial.println("TLSSC-NR r1 in place (multi-shot)");
    g_tnr_have = prefs_tnr_load(g_tnr_cache, CAN_FRAME_MAX_DATA_LEN);''',
    ),
    # 6) 在途改写那帧也走同一套（可选重算）
    (
        "main.cpp 在途帧可选重算",
        """        tnr_replay_once(bus, tx && fresh, restore_on);
        if (modified && tx && fresh) send_on_bus(bus, f);""",
        """        tnr_replay_once(bus, tx && fresh, restore_on);
        if (modified && tx && fresh) {
#ifdef TNR_CKSUM
            f.data[7] = tesla_additive_checksum(CAN_ID_DAS_AP_CONFIG, f.data, 7);
#endif
            send_on_bus(bus, f);
        }""",
    ),
])

edit("web_dashboard.cpp", [
    (
        "web_dashboard 状态字段",
        '''    j += "\\"led_ui\\":";       j += led_ui_enabled() ? "true" : "false";  j += ',';''',
        '''    j += "\\"led_ui\\":";       j += led_ui_enabled() ? "true" : "false";  j += ',';
    // [TLSSC-NR] 免重启回放计数（只读；App 上"免重启回放"格子就读这三个）
    {
        extern uint32_t g_tnr_replay_ok;
        extern uint32_t g_tnr_replay_fail;
        extern uint32_t g_tnr_shots;
        j += "\\"tnr_ok\\":";    j += String((unsigned long)g_tnr_replay_ok);   j += ',';
        j += "\\"tnr_fail\\":";  j += String((unsigned long)g_tnr_replay_fail); j += ',';
        j += "\\"tnr_shots\\":"; j += String((unsigned long)g_tnr_shots);       j += ',';
    }''',
    ),
])

print("done: TLSSC No-Reboot r1 (multi-shot + status fields)")
# 收尾自检：0x331 分支必须仍然调用回放（历史坑：替换块把调用行吃掉，整段功能被优化掉）
_m = io.open(fw / "main.cpp", encoding="utf-8").read()
assert _m.count("tnr_replay_once(bus, tx && fresh, restore_on);") == 1, "replay call missing"
assert _m.count("TLSSC-NR replay ") == 1, "replay log missing"
print("self-check                          OK")
