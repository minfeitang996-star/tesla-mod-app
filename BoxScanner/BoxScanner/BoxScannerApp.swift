//
//  BoxScannerApp.swift
//  BoxScanner —— 独立 App 入口
//  专门用手机蓝牙扫描车内四个氛围灯副盒，不经过 ESP32，不依赖车控仪表 App。
//

import SwiftUI

@main
struct BoxScannerApp: App {
    @StateObject private var ble = BleManager()

    var body: some Scene {
        WindowGroup {
            ScanListView(ble: ble)
                .preferredColorScheme(.dark)
        }
    }
}
