# -*- coding: utf-8 -*-
"""把 Arduino 内核的 socket 写超时硬性压下来（v14.5）。

WiFiClient::write 的两次常数在 libraries/WiFi/src/WiFiClient.cpp 里：
    #define WIFI_CLIENT_MAX_WRITE_RETRY      (10)        → 改成 (1)
    #define WIFI_CLIENT_SELECT_TIMEOUT_US    (1000000)   → 改成 (100000)
原逻辑：select 等 1 秒 → 没就绪就重试，最多 10 次；发出去一部分还会把重试数清零。
一个已经消失的连接上写 4KB，实测能拖 12.6 秒。改成 100 毫秒 / 1 次以后，
任何一次 socket 写最多卡 0.1 秒左右，不管是网页、WebSocket、黑匣子还是以后新加的接口。

必须在 Arduino 内核包已经装好之后跑（工作流里是先跑一遍 build、再跑本脚本、再 build）。
找不到文件就直接报错退出，绝不悄悄出一版没生效的固件。
"""
import glob, io, os, sys


def find():
    home = os.path.expanduser("~")
    pats = [
        os.path.join(home, ".platformio", "packages", "*", "libraries", "WiFi", "src", "WiFiClient.cpp"),
        os.path.join(home, ".platformio", "packages", "*", "*", "libraries", "WiFi", "src", "WiFiClient.cpp"),
    ]
    for p in pats:
        hits = glob.glob(p)
        if hits:
            return hits
    return []


hits = find()
if not hits:
    raise SystemExit("找不到 Arduino 内核的 WiFiClient.cpp，本步必须失败（不要出没打上的包）")
print("framework:", hits[0])

p = hits[0]
src = io.open(p, encoding="utf-8", errors="replace").read()

PAIRS = [
    ("#define WIFI_CLIENT_MAX_WRITE_RETRY      (10)",
     "#define WIFI_CLIENT_MAX_WRITE_RETRY      (1)      // [v14.5] 一次没写成就算了"),
    ("#define WIFI_CLIENT_SELECT_TIMEOUT_US    (1000000)",
     "#define WIFI_CLIENT_SELECT_TIMEOUT_US    (100000) // [v14.5] 等 100ms，不再等 1s"),
]

for old, new in PAIRS:
    if src.count(old) != 1:
        raise SystemExit("锚点不唯一或缺失：%s（出现 %d 次）" % (old.strip(), src.count(old)))
    src = src.replace(old, new)

io.open(p, "w", encoding="utf-8", newline="\n").write(src)

chk = io.open(p, encoding="utf-8", errors="replace").read()
assert "#define WIFI_CLIENT_MAX_WRITE_RETRY      (1)" in chk
assert "#define WIFI_CLIENT_SELECT_TIMEOUT_US    (100000)" in chk
print("core patch OK: write retry 1, select 100ms")
print("file:", p)
