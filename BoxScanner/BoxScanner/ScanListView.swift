//
//  ScanListView.swift
//  扫描列表：主动发现周围 BLE 外设，点进详情看服务/特征。
//

import SwiftUI

struct ScanListView: View {
    @ObservedObject var ble: BleManager

    var body: some View {
        NavigationStack {
            List {
                Section {
                    HStack {
                        Text(ble.authText)
                        Spacer()
                        if ble.isScanning { ProgressView() }
                    }
                }

                Section("发现的外设（\(ble.devices.count)）") {
                    if ble.devices.isEmpty {
                        Text("点下方按钮开始扫描").foregroundColor(.secondary)
                    }
                    ForEach(ble.devices) { device in
                        NavigationLink {
                            DeviceDetailView(ble: ble, device: device)
                        } label: {
                            VStack(alignment: .leading, spacing: 4) {
                                Text(device.displayName).font(.headline)
                                Text("RSSI \(device.rssi) · \(device.id.uuidString.prefix(8))")
                                    .font(.caption)
                                    .foregroundColor(.secondary)
                                if !device.advServiceUUIDs.isEmpty {
                                    Text(device.advServiceUUIDs.map { $0.uuidString }.joined(separator: ", "))
                                        .font(.caption2)
                                        .foregroundColor(.blue)
                                }
                                Text(device.scheme.badge)
                                    .font(.caption2)
                                    .foregroundColor(device.scheme.phoneDirectlyFeasible ? .green : .orange)
                            }
                        }
                    }
                }

                if !ble.logText.isEmpty {
                    Section("状态") {
                        Text(ble.logText).font(.caption)
                    }
                }
            }
            .navigationTitle("氛围灯盒子扫描")
            .toolbar {
                ToolbarItem(placement: .navigationBarTrailing) {
                    NavigationLink("方案") {
                        SchemeInfoView()
                    }
                }
                ToolbarItem(placement: .bottomBar) {
                    Button {
                        ble.isScanning ? ble.stopScan() : ble.startScan()
                    } label: {
                        Label(ble.isScanning ? "停止" : "开始扫描",
                              systemImage: ble.isScanning ? "stop.circle" : "antenna.radiowaves.left.and.right")
                    }
                }
            }
        }
    }
}
