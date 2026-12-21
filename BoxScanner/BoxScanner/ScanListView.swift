//
//  ScanListView.swift
//  扫描列表：主动发现周围 BLE 外设，点进详情看服务/特征。
//  聚焦辅助：断电基线对比、备注排除已知、弱信号过滤、按信号排序、私有/标准标识。
//

import SwiftUI

struct ScanListView: View {
    @ObservedObject var ble: BleManager

    private var newCount: Int {
        ble.devices.filter { ble.isNew($0.id) }.count
    }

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

                // MARK: 聚焦控制
                Section("对照与过滤") {
                    HStack {
                        Button("存为基线") { ble.saveBaseline() }
                        Spacer()
                        Button("清基线") { ble.clearBaseline() }
                    }
                    Toggle("隐藏弱信号（低于 -85 dBm）", isOn: $ble.hideWeak)
                    if !ble.baseline.isEmpty {
                        Text("基线 \(ble.baseline.count) · 新增 \(newCount) · 消失 \(ble.goneCount)")
                            .font(.caption)
                            .foregroundColor(.secondary)
                    }
                }

                // MARK: 主列表（未备注、按信号由强到弱）
                Section("候选设备（\(ble.visibleDevices.count)）") {
                    if ble.visibleDevices.isEmpty {
                        Text(ble.devices.isEmpty ? "点下方按钮开始扫描" : "已全部备注或被弱信号过滤")
                            .foregroundColor(.secondary)
                    }
                    ForEach(ble.visibleDevices) { device in
                        NavigationLink {
                            DeviceDetailView(ble: ble, device: device)
                        } label: {
                            deviceRow(device)
                        }
                    }
                }

                // MARK: 已备注已知设备（沉底）
                if !ble.notedDevices.isEmpty {
                    Section("已备注（\(ble.notedDevices.count)）") {
                        ForEach(ble.notedDevices) { device in
                            NavigationLink {
                                DeviceDetailView(ble: ble, device: device)
                            } label: {
                                deviceRow(device)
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

    @ViewBuilder
    private func deviceRow(_ device: DiscoveredDevice) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(title(device)).font(.headline)
                if ble.isNew(device.id) {
                    Text("新增")
                        .font(.caption2)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(.green.opacity(0.2))
                        .foregroundColor(.green)
                        .clipShape(Capsule())
                }
                if !device.advServiceUUIDs.isEmpty {
                    Text(device.hasPrivateService ? "私有" : "标准")
                        .font(.caption2)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background((device.hasPrivateService ? Color.orange : Color.blue).opacity(0.2))
                        .foregroundColor(device.hasPrivateService ? .orange : .blue)
                        .clipShape(Capsule())
                }
            }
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

    private func title(_ device: DiscoveredDevice) -> String {
        ble.note(for: device.id) ?? device.displayName
    }
}
