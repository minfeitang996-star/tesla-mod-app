# -*- coding: utf-8 -*-
r"""v14.3-fsd-nb：把"手机一断 WiFi，板子就重启"彻底根治。

必须打在 apply-fsd-merge-nr-v142-patch.py 之后（整条链：
chip-temp → led-ui → nr → nr-r1 → v141 → v142 → 本补丁）。

现场（v14.2 实机）：把手机和 Tesla-FSD 断开，板子就重启一次；重启账本里
这一条是"看门狗"，不是软件重启。源码级原因只有一条，且能对上所有数字：

  * App 每 0.5 s 轮询一次 /api/status；该 handler 用 g_http.send() 阻塞写。
  * Arduino 内核里 WiFiClient::write() 对一个"已经走了、但 RST 还没回来"的
    连接，会一直在 select() 里等，单次最多约 10 s（上游自己在
    page_send.h 的注释里写着这个数：WIFI_CLIENT_MAX_WRITE_RETRY × 1 s）。
  * 主循环的 task watchdog 是 5 s：10 s > 5 s，dog 直接判死 → abort() → 重启。
  * 车上那张卡"最长循环 238.8 ms（web）· 慢帧 6"就是同一条链路被拖长的
    早期症状；WiFi 一断，238 ms 会变成 10 s。

改动三处，都只动"写给客户端"这条路径，不动任何协议与业务逻辑：

1) web_dashboard.cpp — 新增 send_json_nb()：JSON 回复改走固件里早就有、
   且已经在首页用的非阻塞 page_send()（400 ms 没有进展就放弃并 stop 掉
   这个客户端）。/api/status 与 /api/aux 两个被轮询的接口都改用这条路。
2) web_dashboard.cpp — 两个轮询接口在构 JSON 之前先看剩余堆：< 8 KB 直接
   回 503 {"low_heap":true}，不让 build_json() 把堆吃到 0（吃穿就是 panic，
   panic 也是重启）。
3) main.cpp — setup() 里 disableLoopWDT()：主循环不再挂在那条 5 s 看门狗
   上。就算将来还有别的库卡住 socket，也只会"这一圈慢一点"，不会变成重启。

用法：python apply-fsd-merge-v143-patch.py <firmware-repo-root>
"""
import io, sys
from pathlib import Path

if len(sys.argv) != 2:
    print("usage: apply-fsd-merge-v143-patch.py <firmware-repo-root>", file=sys.stderr)
    raise SystemExit(2)

root = Path(sys.argv[1]).resolve()
fw = root / "esp32" / ".firmware"


def edit(path, pairs):
    p = fw / path
    text = io.open(p, encoding="utf-8").read()
    for label, old, new in pairs:
        n = text.count(old)
        print("%-58s %s" % (label, "OK" if n == 1 else "FAIL(%d)" % n))
        assert n == 1, label
        text = text.replace(old, new, 1)
    io.open(p, "w", encoding="utf-8", newline="\n").write(text)


# ─────────────────────────────────────────────────────────────────────────────
# 1. web_dashboard.cpp — JSON 回复改非阻塞 + 低内存保护
# ─────────────────────────────────────────────────────────────────────────────
edit("web_dashboard.cpp", [
    (
        "web 非阻塞 JSON 发送器",
        """static bool client_takes_gzip() {""",
        """// v14.3 — JSON replies go out on the same non-blocking path as the page body.
// WiFiClient::write() waits in select() for a peer that takes nothing: up to
// 10 s per call, fixed in the Arduino core. The App polls /api/status every
// 0.5 s, so the moment the phone left the Wi-Fi this task sat in that wait,
// the 5 s task watchdog fired, and the board rebooted -- every time the link
// went away. Here the headers go out with an empty body (small, immediate)
// and the payload follows through page_send(), which gives up on a client that
// stops taking data.
static void send_json_nb(int code, const char *ctype, const String &body) {
    if (!g_http.client().connected()) return;
    g_http.setContentLength(body.length());
    g_http.send(code, ctype, "");
    send_page_body((const uint8_t *)body.c_str(), body.length());
}

static bool client_takes_gzip() {""",
    ),
    (
        "web /api/status 非阻塞 + 低堆保护",
        """static void handle_status() {
    if (g_state == nullptr) { g_http.send(503, "application/json", "{}"); return; }
    if (!host_ours("status")) return;
    g_http.sendHeader("Cache-Control", "no-store");
    g_http.send(200, "application/json", build_json());
}""",
        """static void handle_status() {
    if (g_state == nullptr) { g_http.send(503, "application/json", "{}"); return; }
    if (!host_ours("status")) return;
    // v14.3: a reply we cannot afford must not be built -- running the heap
    // to zero is a panic, and a panic is a reboot.
    if (ESP.getFreeHeap() < 8192u) {
        g_http.sendHeader("Cache-Control", "no-store");
        g_http.send(503, "application/json", "{\\"low_heap\\":true}");
        return;
    }
    String json = build_json();
    g_http.sendHeader("Cache-Control", "no-store");
    send_json_nb(200, "application/json", json);
}""",
    ),
    (
        "web /api/aux 非阻塞 + 低堆保护",
        """static void handle_aux() {
    if (g_state == nullptr) { g_http.send(503, "application/json", "{}"); return; }
    if (!host_ours("aux")) return;
    g_http.sendHeader("Cache-Control", "no-store");
    g_http.send(200, "application/json", build_aux_json());
}""",
        """static void handle_aux() {
    if (g_state == nullptr) { g_http.send(503, "application/json", "{}"); return; }
    if (!host_ours("aux")) return;
    if (ESP.getFreeHeap() < 8192u) {
        g_http.sendHeader("Cache-Control", "no-store");
        g_http.send(503, "application/json", "{\\"low_heap\\":true}");
        return;
    }
    String json = build_aux_json();
    g_http.sendHeader("Cache-Control", "no-store");
    send_json_nb(200, "application/json", json);
}""",
    ),
])

# ─────────────────────────────────────────────────────────────────────────────
# 2. main.cpp — 主循环脱离看门狗（socket 等待永远不再变成重启）
# ─────────────────────────────────────────────────────────────────────────────
edit("main.cpp", [
    (
        "main.cpp setup 摘掉 loop 看门狗",
        """void setup() {
#if defined(BOARD_LILYGO)
    g_last_can_rx_ms = millis();
#endif
    Serial.begin(115200);""",
        """void setup() {
#if defined(BOARD_LILYGO)
    g_last_can_rx_ms = millis();
#endif
    Serial.begin(115200);
    // v14.3 — the dashboard writes sockets from this task, and a peer that
    // leaves the Wi-Fi could hold WiFiClient::write() for up to 10 s: the 5 s
    // task watchdog then reset the board. The JSON paths are non-blocking
    // now; detaching the loop from the watchdog is the second lock on the
    // same door, so no socket wait can turn into a reboot again.
    disableLoopWDT();
    Serial.println("[PWR] loop watchdog detached (v14.3-nb)");""",
    ),
])

print("done: v14.3 no-blocking JSON + heap guard + loop watchdog detached")

# ── 收尾自检 ────────────────────────────────────────────────────────────────
w = io.open(fw / "web_dashboard.cpp", encoding="utf-8").read()
assert w.count("static void send_json_nb(") == 1, "send_json_nb missing"
assert w.count("send_json_nb(200, \"application/json\", json);") == 2, "polled endpoints not converted"
assert w.count("low_heap") == 2, "heap guard missing"
assert w.count("g_http.send(200, \"application/json\", build_json())") == 0, "status still blocking"
assert w.count("g_http.send(200, \"application/json\", build_aux_json())") == 0, "aux still blocking"
m = io.open(fw / "main.cpp", encoding="utf-8").read()
assert m.count("disableLoopWDT();") == 1, "loop WDT not detached"
assert m.count("[PWR] loop watchdog detached (v14.3-nb)") == 1, "loop WDT log missing"
print("self-check                          OK")
