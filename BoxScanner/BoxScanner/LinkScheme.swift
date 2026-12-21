//
//  LinkScheme.swift
//  链路方案分类：判断盒子可能走哪种无线，以及手机侧能否直连。
//

import Foundation

enum LinkScheme: String, Identifiable, CaseIterable {
    /// BLE GATT：手机自带蓝牙可直连、可读写特征
    case ble
    /// 经典蓝牙 BR/EDR（SPP 串口）：iPhone 受限，普通 SPP 需 MFi 认证
    case classic
    /// 2.4G 私有协议：手机无对应射频与协议栈，需外置 2.4G 接收器/dongle 或板子中转
    case proprietary

    var id: String { rawValue }

    var title: String {
        switch self {
        case .ble: return "BLE 低功耗蓝牙"
        case .classic: return "经典蓝牙 BR/EDR"
        case .proprietary: return "2.4G 私有协议"
        }
    }

    /// 手机 App 能否不依赖额外硬件直连
    var phoneDirectlyFeasible: Bool {
        switch self {
        case .ble: return true
        case .classic, .proprietary: return false
        }
    }

    var badge: String {
        phoneDirectlyFeasible ? "手机可连" : "手机不可直连"
    }

    var detail: String {
        switch self {
        case .ble:
            return "手机做中心设备主动扫描、连接，读写 GATT 特征。原车小程序控制基本就是这套链路。"
        case .classic:
            return "走 RFCOMM/SPP 串口。安卓可连普通串口；iPhone 对普通 SPP 受限，需 MFi/iAP 认证芯片。"
        case .proprietary:
            return "厂家私有 2.4G 数据包。手机蓝牙协议栈收发不了，必须外加 2.4G 接收 dongle，或由兼容 2.4G 的板子中转，App 只做上位机界面。"
        }
    }

    /// 摸底时怎么区分
    var howToTell: String {
        switch self {
        case .ble:
            return "手机 BLE 扫描能看到设备名/服务 UUID；连上后能列出服务特征。"
        case .classic:
            return "BLE 扫不到，但系统蓝牙列表里能看到经典设备名，通常需要配对码。"
        case .proprietary:
            return "BLE 和经典蓝牙都扫不到、连不上；只能靠专用 2.4G 抓包或原厂主盒链路分析。"
        }
    }
}
