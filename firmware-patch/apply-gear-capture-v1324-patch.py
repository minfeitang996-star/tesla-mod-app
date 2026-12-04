#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.24 抓包吞吐修复（只改抓包链路，不动挡位/远光/按摩任何逻辑）

背景：抓包固件每帧一次 client.write()，一帧约 30 字节，WiFi 上实测只走得动
350~390 帧/秒，而这条总线满速一千多帧 —— 一半以上的帧根本没进文件，会被环形
缓冲的 drop-oldest 挤掉。模块那种「点一下发一两条」的命令被丢掉完全可能。

所以这一版不动业务逻辑，只修抓包这条路：
1. flush 不再每帧一次小包：先攒到 1KB 再一次性写（每批约 30 帧），
   单次 TCP 写的数据量提高 30 倍，吞吐跟着上一个量级；
2. 每次 flush 的预算 160 -> 320 帧；
3. write_all 处理部分写（原版只认「一次写完全部」，短写会直接丢帧）；
4. 网页抓包的 URL 带上 meta=1 —— dump 尾部会写一行
   `# end sent=... dropped=...`，抓完一眼就能看出这份文件丢了多少帧。

环形缓冲仍保持 3072 帧 / 72KB，不提高内存占用（避免开机分配失败）。
"""
import io
import os
import sys

MARK = "[v13.24]"


def read(p):
    with io.open(p, "r", encoding="utf-8") as f:
        return f.read()


def write(p, t):
    with io.open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(t)


def one(t, old, new, path):
    n = t.count(old)
    if n != 1:
        raise SystemExit("命中 %d 次（应为 1）：%r @ %s" % (n, old[:90], path))
    return t.replace(old, new, 1)


OLD_WRITE_ALL = (
    "static bool write_all(const char *line, size_t len) {\n"
    "    if (!g_active || !g_client.connected()) return false;\n"
    "    size_t written = g_client.write((const uint8_t *)line, len);\n"
    "    return written == len;\n"
    "}\n"
)

NEW_WRITE_ALL = (
    "// [v13.24] 处理部分写：原版只认「一次写完全部」，短写就把整帧丢了。\n"
    "static bool write_all(const char *line, size_t len) {\n"
    "    if (!g_active || !g_client.connected()) return false;\n"
    "    size_t done = 0;\n"
    "    while (done < len) {\n"
    "        size_t n = g_client.write((const uint8_t *)line + done, len - done);\n"
    "        if (n == 0) return false;\n"
    "        done += n;\n"
    "        if (!g_client.connected()) return false;\n"
    "    }\n"
    "    return true;\n"
    "}\n"
)

OLD_WRITE_FRAME = (
    "static bool write_frame(const StreamFrame &item) {\n"
    "    uint32_t sec = item.elapsed_ms / 1000u;\n"
    "    uint32_t usec = (item.elapsed_ms % 1000u) * 1000u;\n"
    "    uint8_t dlc = item.frame.dlc;\n"
    "    if (dlc > 8) dlc = 8;\n"
    "\n"
    "    char line[72];\n"
    "    int pos;\n"
    "    if (item.frame.id <= 0x7FFu) {\n"
    "        pos = snprintf(line, sizeof(line), \"(%lu.%06lu) %s %03lX#\",\n"
    "                       (unsigned long)sec,\n"
    "                       (unsigned long)usec,\n"
    "                       can_bus_name(item.bus),\n"
    "                       (unsigned long)item.frame.id);\n"
    "    } else {\n"
    "        pos = snprintf(line, sizeof(line), \"(%lu.%06lu) %s %08lX#\",\n"
    "                       (unsigned long)sec,\n"
    "                       (unsigned long)usec,\n"
    "                       can_bus_name(item.bus),\n"
    "                       (unsigned long)item.frame.id);\n"
    "    }\n"
    "    if (pos < 0 || pos >= (int)sizeof(line)) return false;\n"
    "\n"
    "    for (uint8_t i = 0; i < dlc; i++) {\n"
    "        int wrote = snprintf(line + pos, sizeof(line) - (size_t)pos,\n"
    "                             \"%02X\", item.frame.data[i]);\n"
    "        if (wrote != 2) return false;\n"
    "        pos += wrote;\n"
    "    }\n"
    "    if (pos >= (int)sizeof(line) - 2) return false;\n"
    "    line[pos++] = '\\r';\n"
    "    line[pos++] = '\\n';\n"
    "\n"
    "    return write_all(line, (size_t)pos);\n"
    "}\n"
)

NEW_WRITE_FRAME = (
    "// [v13.24] 只负责把一帧格式化成 candump 一行，写出去由 flush_stream 批量做。\n"
    "static bool format_frame(const StreamFrame &item, char *line, size_t room) {\n"
    "    uint32_t sec = item.elapsed_ms / 1000u;\n"
    "    uint32_t usec = (item.elapsed_ms % 1000u) * 1000u;\n"
    "    uint8_t dlc = item.frame.dlc;\n"
    "    if (dlc > 8) dlc = 8;\n"
    "\n"
    "    int pos;\n"
    "    if (item.frame.id <= 0x7FFu) {\n"
    "        pos = snprintf(line, room, \"(%lu.%06lu) %s %03lX#\",\n"
    "                       (unsigned long)sec,\n"
    "                       (unsigned long)usec,\n"
    "                       can_bus_name(item.bus),\n"
    "                       (unsigned long)item.frame.id);\n"
    "    } else {\n"
    "        pos = snprintf(line, room, \"(%lu.%06lu) %s %08lX#\",\n"
    "                       (unsigned long)sec,\n"
    "                       (unsigned long)usec,\n"
    "                       can_bus_name(item.bus),\n"
    "                       (unsigned long)item.frame.id);\n"
    "    }\n"
    "    if (pos < 0 || (size_t)pos >= room) return false;\n"
    "\n"
    "    for (uint8_t i = 0; i < dlc; i++) {\n"
    "        int wrote = snprintf(line + pos, room - (size_t)pos,\n"
    "                             \"%02X\", item.frame.data[i]);\n"
    "        if (wrote != 2) return false;\n"
    "        pos += wrote;\n"
    "    }\n"
    "    if ((size_t)pos + 2u >= room) return false;\n"
    "    line[pos++] = '\\r';\n"
    "    line[pos++] = '\\n';\n"
    "    line[pos] = '\\0';\n"
    "    return true;\n"
    "}\n"
)

OLD_FLUSH = (
    "static void flush_stream() {\n"
    "    if (!g_active) return;\n"
    "    if (!g_client.connected()) {\n"
    "        close_stream();\n"
    "        return;\n"
    "    }\n"
    "\n"
    "    uint16_t budget = HTTP_CAN_STREAM_FLUSH_BUDGET;\n"
    "    while (budget > 0) {\n"
    "        // Copy the oldest frame out under the lock so the producer can't\n"
    "        // overwrite the slot mid-send; advance g_tail (also under the lock)\n"
    "        // only after a successful write, so a busy client still back-pressures\n"
    "        // instead of losing the frame.\n"
    "        StreamFrame item;\n"
    "        portENTER_CRITICAL(&g_ring_mux);\n"
    "        bool have = !ring_empty();\n"
    "        if (have) item = g_ring[g_tail];\n"
    "        portEXIT_CRITICAL(&g_ring_mux);\n"
    "        if (!have) return;\n"
    "        if (!write_frame(item)) return;\n"
    "        portENTER_CRITICAL(&g_ring_mux);\n"
    "        g_tail = ring_next(g_tail);\n"
    "        portEXIT_CRITICAL(&g_ring_mux);\n"
    "        g_sent++;\n"
    "        budget--;\n"
    "    }\n"
    "}\n"
)

NEW_FLUSH = (
    "// [v13.24] 批量写：先把帧拼进 1KB 的批，攒不下再一次性 write。\n"
    "// 原版每帧一次 write（约 30 字节），WiFi 上只能跑到 350~390 帧/秒，\n"
    "// 总线满速一千多帧，剩下的全被环形缓冲 drop-oldest 挤掉。\n"
    "static void flush_stream() {\n"
    "    if (!g_active) return;\n"
    "    if (!g_client.connected()) {\n"
    "        close_stream();\n"
    "        return;\n"
    "    }\n"
    "\n"
    "    static char batch[HTTP_CAN_STREAM_WRITE_CHUNK];\n"
    "    size_t used = 0;\n"
    "    uint16_t budget = HTTP_CAN_STREAM_FLUSH_BUDGET;\n"
    "    bool failed = false;\n"
    "\n"
    "    while (budget > 0) {\n"
    "        // 拷贝出最老的一帧（锁内），拼进批再推进 g_tail；数据已经在批里，\n"
    "        // 即使后面的 TCP 写失败也不会把这一帧读成半个槽。\n"
    "        StreamFrame item;\n"
    "        portENTER_CRITICAL(&g_ring_mux);\n"
    "        bool have = !ring_empty();\n"
    "        if (have) item = g_ring[g_tail];\n"
    "        portEXIT_CRITICAL(&g_ring_mux);\n"
    "        if (!have) break;\n"
    "\n"
    "        char line[72];\n"
    "        if (!failed && format_frame(item, line, sizeof(line))) {\n"
    "            size_t len = strlen(line);\n"
    "            if (used + len > sizeof(batch)) {\n"
    "                if (!write_all(batch, used)) failed = true;\n"
    "                used = 0;\n"
    "            }\n"
    "            if (!failed) {\n"
    "                memcpy(batch + used, line, len);\n"
    "                used += len;\n"
    "                if (used >= sizeof(batch) - 96u) {      // 攒够一批就发\n"
    "                    if (!write_all(batch, used)) failed = true;\n"
    "                    used = 0;\n"
    "                }\n"
    "            }\n"
    "        }\n"
    "\n"
    "        portENTER_CRITICAL(&g_ring_mux);\n"
    "        g_tail = ring_next(g_tail);\n"
    "        portEXIT_CRITICAL(&g_ring_mux);\n"
    "        g_sent++;\n"
    "        budget--;\n"
    "    }\n"
    "\n"
    "    if (used > 0 && !failed) write_all(batch, used);\n"
    "    if (failed) close_stream();\n"
    "}\n"
)

OLD_BUDGET_DEFINE = "#define HTTP_CAN_STREAM_FLUSH_BUDGET 160u\n"

NEW_BUDGET_DEFINE = (
    "#define HTTP_CAN_STREAM_FLUSH_BUDGET 320u\n"
    "// [v13.24] 单次 TCP 写的缓冲：攒满这么多字节再一次性写，替掉原来每帧一个小包。\n"
    "#define HTTP_CAN_STREAM_WRITE_CHUNK 1024u\n"
)


def patch_stream(root):
    path = os.path.join(root, "esp32", ".firmware", "http_can_stream.cpp")
    t = read(path)
    if MARK in t:
        print("http_can_stream.cpp 已是 v13.24")
        return
    t = one(t, OLD_BUDGET_DEFINE, NEW_BUDGET_DEFINE, path)
    t = one(t, OLD_WRITE_ALL, NEW_WRITE_ALL, path)
    t = one(t, OLD_WRITE_FRAME, NEW_WRITE_FRAME, path)
    t = one(t, OLD_FLUSH, NEW_FLUSH, path)
    write(path, t)
    print("http_can_stream.cpp OK")


def patch_web(root):
    path = os.path.join(root, "esp32", ".firmware", "web_dashboard.cpp")
    t = read(path)
    if "stream?meta=1" in t:
        print("web_dashboard.cpp 已是 v13.24")
        return
    old = (
        "  var streamUrl='http://'+location.hostname+':82/stream';\n"
        "  var filterEl=document.getElementById('httpLogFilter');\n"
        "  var filter=(filterEl&&filterEl.value)?filterEl.value.trim():'';\n"
        "  if(filter)streamUrl+='?ids='+encodeURIComponent(filter);\n"
    )
    new = (
        "  // [v13.24] 带 meta=1：dump 尾部会有一行 '# end sent=.. dropped=..'，\n"
        "  // 抓完先看这行就知道这份文件丢了多少帧，不用再猜。\n"
        "  var streamUrl='http://'+location.hostname+':82/stream?meta=1';\n"
        "  var filterEl=document.getElementById('httpLogFilter');\n"
        "  var filter=(filterEl&&filterEl.value)?filterEl.value.trim():'';\n"
        "  if(filter)streamUrl+='&ids='+encodeURIComponent(filter);\n"
    )
    t = one(t, old, new, path)
    write(path, t)
    print("web_dashboard.cpp OK")


def main(root):
    if not os.path.isdir(os.path.join(root, "esp32", ".firmware")):
        raise SystemExit("找不到固件目录：%s" % root)
    patch_stream(root)
    patch_web(root)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
