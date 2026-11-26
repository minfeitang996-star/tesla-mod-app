# 车控助手（TeslaMod）— iOS 控制板 App

一个巨魔商店 / 侧载可装的 iOS App，用来在手机上直接打开车内 ESP32-S3 控制板的 Web 控制台。

## 形态

- 原生 SwiftUI 双标签：**主控**为原生面板，直连 `GET /api/status`、`POST /api/cmd`；**网页**标签保留板子完整 Web 控制台。
- 主控页实时显示车辆/AP/硬件/帧速、CAN 统计、BMS、胎压；常用与进阶开关、动力模式、硬件覆盖原生直控。
- 网页标签直连 `http://192.168.4.1/`，黑匣子 / OTA / WiFi / 进阶信号配置等仍走固件自带页面。
- 已放行本地 HTTP（ATS 任意加载）、深色模式；Basic Auth 自动填 `admin` / 板子 WiFi 密码。
- 默认地址 `192.168.4.1`，主控页顶栏可改成 STA 模式下板子分到的其他地址。

## 前置条件

- 手机先连上板子热点：`Tesla-FSD`，密码 `12345678`。
- App 只在板子局域网内可用，不联网、不上云。

## 编译

本机 Windows 不编译；由 GitHub Actions（macos-15）云编译出未签名 IPA，巨魔安装。
工作流：`.github/workflows/build-ipa.yml`，出包名 `TeslaMod.ipa`。

## 目录

```
TeslaMod-iOS/
├── .github/workflows/build-ipa.yml
├── TeslaMod/
│   ├── Info.plist
│   ├── TeslaModApp.swift
│   ├── BoardClient.swift
│   ├── DashboardView.swift
│   ├── ControlsView.swift
│   ├── SystemView.swift
│   └── WebView.swift
├── TeslaMod.xcodeproj/
├── README.md
└── Windows-安装指南.md
```
