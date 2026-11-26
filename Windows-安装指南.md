# 车控助手 出包 + 安装 操作单

Windows 不能编译 iOS App（Xcode 只有 macOS 版）。流程：**GitHub Actions 云端编译出未签名 IPA** → **巨魔商店直接装**。不用开发者账号、不用证书、不会 7 天过期。

---

## 第一段：云端编译出 IPA（约 5 分钟，只做一次）

1. 打开 github.com，注册/登录账号。
2. 右上角 `+` → `New repository`，名字随便填（比如 `tesla-mod`），选 **Private**，点 `Create repository`。
3. 进入新仓库，点 `uploading an existing file`（或 `Add file → Upload files`）。
   把解压出来的 `TeslaMod-iOS` 文件夹里的这几样拖进去：
   - `TeslaMod/`（整个文件夹）
   - `TeslaMod.xcodeproj/`（整个文件夹）
   - `README.md`
   拖完点下方 `Commit changes`。
4. 还要单独建 workflow 文件（`.github` 是隐藏目录，拖拽会漏）：
   - 仓库页 `Add file → Create new file`
   - 文件名输入框填 `.github/workflows/build-ipa.yml`（输入 `/` 会自动建目录）
   - 把工程里 `.github/workflows/build-ipa.yml` 的内容整段粘贴进去
   - `Commit changes`
5. 点仓库顶部 `Actions` → 左侧选 `Build IPA` → 右侧 `Run workflow` → 绿色按钮确认。
6. 等 3~5 分钟，列表出现绿色对勾。点进去，拉到最下面 `Artifacts` → 下载 `TeslaMod-ipa.zip`。
7. 解压，里面就是 `TeslaMod.ipa`。

> 若 Actions 提示 "workflows 未启用"：仓库 `Settings → Actions → General`，选 `Allow all actions`，保存后再跑一次。
> 若编译报错红了，把红色日志里 `error:` 那几行发回来，改代码后重跑。

---

## 第二段：巨魔商店装进 iPhone（约 3 分钟）

1. 先把 `TeslaMod.ipa` 弄到手机上：电脑微信/QQ 传手机、网盘、或隔空投送都行，存到「文件」App 里。
2. 打开 **巨魔商店（TrollStore）**，右上角 `+`，在文件里选中 `TeslaMod.ipa`，点安装。
   （也可以在「文件」App 里长按 IPA → 分享 → 用巨魔打开。）
3. 装完桌面出现 **「车控助手」** 图标，点开即可。

### 打开前必做

1. 手机 WiFi 先连板子热点：`Tesla-FSD`，密码 `12345678`。
2. 再打开「车控助手」。底部两个标签：**主控**（原生面板，开关/状态直连）、**网页**（板子完整控制台）。默认地址 `192.168.4.1`，账号 `admin`、密码 `12345678`（已自动填，若页面弹出登录框手输一次即可）。
3. 若板子改成了 STA 模式（连家里 WiFi），在主控页顶栏把地址改成它分到的局域网 IP，点刷新重连。

> App 只能在板子局域网内控制，不联网、不上云。

---

## 备用：巨魔装不上时用 Sideloadly 自签（7 天有效）

1. 电脑装 iTunes（官网 Windows 版，不要微软商店版）和 Sideloadly（sideloadly.io）。
2. 数据线连手机并信任电脑；Sideloadly 拖入 `TeslaMod.ipa`，填 Apple ID，`Start`，按提示输密码/验证码。
3. 手机 `设置 → 隐私与安全性 → 开发者模式` 打开并重启；`设置 → 通用 → VPN 与设备管理` 信任证书。
4. 免费签名 7 天过期，到期重签一次即可。

---

## 常见问题

**Q：打开是白屏 / 转圈？**
先确认手机已连上 `Tesla-FSD` 热点；点顶栏刷新按钮重连。连错 WiFi（走了手机流量/家里 WiFi）就访问不到板子。

**Q：提示连不上 / 一直登录？**
确认板子已上电、热点已发出；地址栏核对是 `192.168.4.1`；密码与板子 AP 密码一致。

**Q：编译红了**
把 Actions 日志里 `error:` 开头的几行发回来。

**Q：想改 App 名字**
改 `TeslaMod/Info.plist` 里的 `CFBundleDisplayName`，重新走第一段出包。
