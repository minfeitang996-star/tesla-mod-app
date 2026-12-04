#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v13.25 腰托双击：方向改「外」+ 按住每 10ms 补帧 + 网页四方向实测页

前面五版（v13.19~v13.23）发 0x3C2 座椅都不动，回看现场抓包，是两个真错：

1. 方向错了。用户人手触发按摩的那两下，抓包里记的是「外」
   （00 55 55 95 00 00 59 45，3.294-3.495s / 3.799-3.995s 各一次）；
   而 v13.22 / v13.23 的 mm_dtap_* 里方向写死的是 MM_DIR_IN（「内」）。

2. 节奏太稀。原车网关每 50ms 自己发一帧「没按」的 0x3C2。我们按住期间
   每 100ms 才补一帧「按着」，中间全被网关的「没按」插进去 —— 盒子里看到
   的是一串闪烁，不是一次按住。真人按住 200ms，网关会连着报 4 帧「按着」；
   要复刻就得比网关密一个数量级，所以改成每 10ms 一帧。

另外加一个 /massage 网页：四个方向各一个键 + 6 档节奏，扫一遍就知道盒子
到底认哪个方向、哪个节奏，不用改 App、不用重刷网页缓存。
App 上原来那三个按钮（mtap 1/2/3）照旧能用，方向自动改成「外」。
"""
import io
import os
import sys

MARK = "[v13.25]"


def read(p):
    with io.open(p, "r", encoding="utf-8") as f:
        return f.read()


def write(p, s):
    with io.open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(s)


def one(text, old, new, path):
    n = text.count(old)
    if n != 1:
        raise SystemExit("%s: 锚点命中 %d 次（应为 1）：%s" % (path, n, old[:60]))
    return text.replace(old, new, 1)


# ── main.cpp ─────────────────────────────────────────────────────────────────
ANCHOR_GLOBALS = "static uint32_t g_mt_frames   = 0;      // 本次触发一共发出去多少帧\n"

NEW_GLOBALS = ANCHOR_GLOBALS + """
// """ + MARK + """ 方向 + 节奏 + 按几下，全部可现场换
// 抓包量到的真人节奏：按住 200ms、松 304ms、再按住 196ms，两次都是「外」。
static uint8_t  g_mt_dir    = MM_DIR_OUT;   // 默认「外」：人手触发用的就是它
static uint8_t  g_mt_taps   = 2u;           // 这一轮要按几下
static uint8_t  g_mt_done   = 0u;           // 已经按完几下
static uint8_t  g_mt_preset = 0u;           // 节奏预设
#define MT_DENSE_MS  10u                    // [v13.25] 按住期间补帧间隔

// 预设：按住 / 松手 / 按几下
static const uint16_t MT_PRESET_PRESS[6] = { 200u, 150u, 400u, 1500u, 200u, 250u };
static const uint16_t MT_PRESET_GAP[6]   = { 300u, 150u, 200u,    0u, 300u, 500u };
static const uint8_t  MT_PRESET_TAPS[6]  = {    2u,    2u,    2u,    1u,    3u,    2u };
"""

OLD_BLOCK_START = "// [v13.22] 双击触发 —— 只发人手那两下，剩下的交给座椅自己的按摩程序\n"
OLD_BLOCK_END = """    g_mt_mode   = mode;
    g_mt_frames = 0;
    mm_dtap_trigger();
}
"""

NEW_BLOCK = """// """ + MARK + """ 双击触发 —— 只发人手那两下，剩下的交给座椅自己的按摩程序
// 和 v13.22/23 的区别只有两点：方向改「外」、按住期间每 10ms 补一帧。
static void mt_stage_set(uint8_t st, uint32_t now) {
    g_mt_stage = st;
    if (st == 1u) {                             // 按住：先立刻出一帧
        g_mt_end     = now + g_mt_press_ms;
        g_mt_next_tx = now;
        mm_send_3c2(g_mt_dir, 2u);
        g_mt_frames++;
    } else if (st == 2u) {                      // 一下按完，松开歇一下
        g_mt_end = now + g_mt_gap_ms;
        mm_send_3c2(g_mt_dir, 1u);
        g_mt_frames++;
    } else if (st == 4u) {                      // 全部按完，松手停住等座椅接手
        g_mt_end = now + MT_SETTLE_MS;
        mm_send_3c2(g_mt_dir, 1u);
        g_mt_frames++;
    } else {
        g_mt_on    = false;
        g_mt_stage = 0u;
    }
}

static void mt_begin(uint32_t now) {
    uint8_t p = (uint8_t)(g_mt_preset % 6u);
    g_mt_press_ms = MT_PRESET_PRESS[p];
    g_mt_gap_ms   = MT_PRESET_GAP[p];
    g_mt_dense_ms = MT_DENSE_MS;
    g_mt_taps     = MT_PRESET_TAPS[p] ? MT_PRESET_TAPS[p] : 1u;
    g_mt_done     = 0u;
    g_mt_frames   = 0u;
    g_mt_on       = true;
    mt_stage_set(1u, now);
}

void mm_dtap_trigger(void) {
    uint32_t now = millis();
    if (g_mm_on) mm_massage_stop();             // 循环按让位，触发优先
    mt_begin(now);
}

// """ + MARK + """ 指定方向 + 节奏：dir 0=下 1=上 2=内 3=外，preset 0..5
void mm_dtap_trigger3(uint8_t dir, uint8_t preset) {
    g_mt_dir    = (uint8_t)(dir & 0x03u);
    g_mt_preset = (uint8_t)(preset % 6u);
    g_mt_mode   = g_mt_preset;
    mm_dtap_trigger();
}

// [v13.22/23 兼容] App 上那三个按钮：1=照人手(推荐) 2=重按 3=快连击，方向一律「外」
void mm_dtap_trigger2(uint8_t mode) {
    uint8_t p;
    if (mode == 2u)      p = 2u;
    else if (mode == 3u) p = 1u;
    else                 p = 0u;
    g_mt_mode = mode;
    mm_dtap_trigger3(MM_DIR_OUT, p);
}

void mm_dtap_tick(uint32_t now) {
    if (!g_mt_on) return;
    if (mm_tx_gate_block() != 0u) { mt_stage_set(0u, now); return; }
    if (g_mt_stage == 1u) {                     // """ + MARK + """ 按住：每 10ms 补一帧，压过网关 20Hz 的「没按」
        if ((int32_t)(now - g_mt_next_tx) >= 0) {
            mm_send_3c2(g_mt_dir, 2u);
            g_mt_frames++;
            g_mt_next_tx = now + g_mt_dense_ms;
        }
    }
    if ((int32_t)(now - g_mt_end) < 0) return;
    if (g_mt_stage == 1u) {
        g_mt_done++;
        if (g_mt_done >= g_mt_taps) mt_stage_set(4u, now);
        else                        mt_stage_set(2u, now);
    } else if (g_mt_stage == 2u) {
        mt_stage_set(1u, now);
    } else if (g_mt_stage == 4u) {
        mt_stage_set(0u, now);
        g_mt_cnt++;
    }
}
"""

ANCHOR_GETTER = "uint32_t mt_frames_get(void) { return g_mt_frames; }    // [v13.23]\n"
NEW_GETTER = ANCHOR_GETTER + """uint8_t  mt_dir_get(void)    { return g_mt_dir; }       // """ + MARK + """
uint8_t  mt_preset_get(void) { return g_mt_preset; }    // """ + MARK + """
"""


def patch_main(root):
    path = os.path.join(root, "esp32", ".firmware", "main.cpp")
    t = read(path)
    if MARK in t:
        raise SystemExit("main.cpp 已经打过 %s" % MARK)
    t = one(t, ANCHOR_GLOBALS, NEW_GLOBALS, path)

    i = t.find(OLD_BLOCK_START)
    j = t.find(OLD_BLOCK_END)
    if i < 0 or j < 0 or j < i:
        raise SystemExit("main.cpp: 找不到要替换的 mt_stage_set / mm_dtap_trigger2 区块")
    j += len(OLD_BLOCK_END)
    t = t[:i] + NEW_BLOCK + t[j:]

    t = one(t, ANCHOR_GETTER, NEW_GETTER, path)
    write(path, t)
    print("main.cpp OK")


# ── web_dashboard.cpp ───────────────────────────────────────────────────────
ANCHOR_JSON = '                j += "\\"mt_frames\\":"; j += (int)mt_frames_get(); j += \',\';\n'
NEW_JSON = ANCHOR_JSON + """                extern uint8_t  mt_dir_get(void);
                extern uint8_t  mt_preset_get(void);
                j += "\\"mt_dir\\":";    j += (int)mt_dir_get();    j += ',';
                j += "\\"mt_preset\\":"; j += (int)mt_preset_get(); j += ',';
"""

OLD_MTA = """    } else if (cmd.is("mtap")) {
        // [v13.22] 双击触发：板子替你连按两下「内」，座椅自己开始按摩
        // [v13.23] 1=快150/150 2=慢500/500 3=标准180/140
        int v = 0;
        bool b = false, go = false;
        uint8_t mode = 0u;
        if (cmd.integer(&v)) {
            go = (v != 0);
            if (v >= 1 && v <= 3) mode = (uint8_t)v;
        } else if (cmd.boolean(&b)) go = b;
        if (go) {
            extern void mm_dtap_trigger2(uint8_t mode);
            mm_dtap_trigger2(mode);
            Serial.printf("[Web] 腰托按摩：双击触发 mode=%u\\n", (unsigned)mode);
        }
"""

NEW_MTA = """    } else if (cmd.is("mtap") || cmd.is("mtap2")) {
        // """ + MARK + """ 腰托双击：板子替你连按两下，座椅自己的按摩程序接手。
        // mtap  1/2/3 = 照人手 / 重按 / 快连击，方向一律「外」（App 老按钮走这里）
        // mtap2 "方向,节奏"（方向 0下 1上 2内 3外，节奏 0..5），网页 /massage 走这里
        uint8_t dir = 3u, preset = 0u;
        bool go = false;
        if (cmd.is("mtap2")) {
            char csv[24];
            if (cmd.string(csv, sizeof(csv))) {
                char *c = strchr(csv, ',');
                int d = (int)strtol(csv, nullptr, 10);
                int p = c ? (int)strtol(c + 1, nullptr, 10) : 0;
                if (d >= 0 && d <= 3 && p >= 0) {
                    dir    = (uint8_t)d;
                    preset = (uint8_t)(p % 6);
                    go     = true;
                }
            }
        } else {
            int v = 0;
            bool b = false;
            uint8_t mode = 0u;
            if (cmd.integer(&v)) {
                go = (v != 0);
                if (v >= 1 && v <= 3) mode = (uint8_t)v;
            } else if (cmd.boolean(&b)) {
                go = b;
            }
            if (go) preset = (mode == 2u) ? 2u : ((mode == 3u) ? 1u : 0u);
            dir = 3u;                       // 一律「外」
        }
        if (go) {
            extern void mm_dtap_trigger3(uint8_t dir, uint8_t preset);
            mm_dtap_trigger3(dir, preset);
            Serial.printf("[Web] 腰托双击：dir=%u preset=%u\\n", (unsigned)dir, (unsigned)preset);
        }
"""

ANCHOR_ROUTE = '    g_http.on("/auth",       HTTP_GET,  handle_auth);\n'
NEW_ROUTE = ANCHOR_ROUTE + '    g_http.on("/massage",    HTTP_GET,  handle_massage_page);   // ' + MARK + '\n'

ANCHOR_ROOT = "static void handle_root() {\n"

MASSAGE_PAGE = """// """ + MARK + """ 腰托双击现场试页：四个方向各一个键 + 6 档节奏。
// 专治「到底哪个方向、哪个节奏能唤醒盒子」—— 点一下就是一次双击，不用改 App。
static const char MASSAGE_HTML[] PROGMEM = R"massagepage(<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>腰托双击 现场试</title>
<style>
body{background:#0f1115;color:#e8ecf3;font-family:-apple-system,system-ui,"PingFang SC",sans-serif;margin:0;padding:16px}
h1{font-size:18px;margin:2px 0 12px;font-weight:600}
p{font-size:13px;color:#93a0b4;line-height:1.6;margin:0 0 14px}
.lbl{font-size:12px;color:#7c8798;margin:16px 0 6px}
.row{display:flex;gap:10px;margin:0 0 10px}
button{flex:1;padding:20px 4px;font-size:20px;font-weight:600;border:0;border-radius:14px;background:#232a37;color:#e8ecf3}
button:active{background:#3d7bff;color:#fff}
select{width:100%;padding:13px;font-size:15px;border-radius:12px;background:#1a1f29;color:#e8ecf3;border:1px solid #2c3442}
#log{font-size:13px;color:#6fe3b0;margin-top:16px;min-height:22px;word-break:break-all}
</style></head><body>
<h1>腰托「按两下」现场试</h1>
<p>点方向 = 板子立刻按那个方向连按两下，节奏用下面选的。四个方向挨个点一遍，哪个能让座椅自己跑起来就是它。</p>
<div class="lbl">节奏</div>
<select id="p">
<option value="0">0 照人手 200 / 300 / 200（推荐）</option>
<option value="1">1 快连击 150 / 150 / 150</option>
<option value="2">2 重按 400 / 200 / 400</option>
<option value="3">3 单下长按 1500ms</option>
<option value="4">4 连按三下</option>
<option value="5">5 慢 250 / 500 / 250</option>
</select>
<div class="lbl">方向</div>
<div class="row"><button onclick="go(3)">外</button><button onclick="go(2)">内</button></div>
<div class="row"><button onclick="go(1)">上</button><button onclick="go(0)">下</button></div>
<div id="log">就绪</div>
<script>
function go(d){var p=document.getElementById('p').value;
 var L=document.getElementById('log');L.textContent='发送中…';
 fetch('/api/cmd',{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({cmd:'mtap2',value:d+','+p})})
 .then(function(r){return r.text()})
 .then(function(t){L.textContent='已发：方向'+d+' 节奏'+p+' → '+t;})
 .catch(function(e){L.textContent='失败：'+e;});}
</script></body></html>)massagepage";

static void handle_massage_page() {
    size_t len = sizeof(MASSAGE_HTML) - 1;
    g_http.setContentLength(len);
    g_http.send(200, "text/html", "");
    send_page_body((const uint8_t *)MASSAGE_HTML, len);
}

"""


def patch_web(root):
    path = os.path.join(root, "esp32", ".firmware", "web_dashboard.cpp")
    t = read(path)
    if MARK in t:
        raise SystemExit("web_dashboard.cpp 已经打过 %s" % MARK)
    t = one(t, ANCHOR_JSON, NEW_JSON, path)
    t = one(t, OLD_MTA, NEW_MTA, path)
    t = one(t, ANCHOR_ROUTE, NEW_ROUTE, path)
    t = one(t, ANCHOR_ROOT, MASSAGE_PAGE + ANCHOR_ROOT, path)
    write(path, t)
    print("web_dashboard.cpp OK")


def main(root):
    if not os.path.isdir(os.path.join(root, "esp32", ".firmware")):
        raise SystemExit("找不到固件目录：%s" % root)
    patch_main(root)
    patch_web(root)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
