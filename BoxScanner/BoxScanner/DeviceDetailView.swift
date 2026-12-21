//
//  DeviceDetailView.swift
//  外设详情：连接/断开，列出服务与特征，支持读值、按十六进制写值、自动订阅通知。
//

import SwiftUI
import CoreBluetooth

struct DeviceDetailView: View {
    @ObservedObject var ble: BleManager
    @ObservedObject var device: DiscoveredDevice
    @State private var writeHex: String = ""
    @State private var noteText: String = ""

    var body: some View {
        List {
            Section("外设信息") {
                row("名称", device.displayName)
                row("RSSI", "\(device.rssi)")
                row("UUID", device.id.uuidString)
                row("连接状态", ble.connectedId == device.id ? "已连接" : "未连接")
                Button {
                    ble.connectedId == device.id ? ble.disconnect(device) : ble.connect(device)
                } label: {
                    Label(ble.connectedId == device.id ? "断开连接" : "连接", systemImage: "link")
                }
            }

            Section("备注（已知设备标掉，沉底不干扰）") {
                TextField("例如：左前副盒 / 蓝牙耳机", text: $noteText)
                    .textFieldStyle(.roundedBorder)
                HStack {
                    Button("保存备注") { ble.setNote(noteText, for: device.id) }
                    Spacer()
                    if ble.note(for: device.id) != nil {
                        Button("清除备注", role: .destructive) {
                            noteText = ""
                            ble.setNote(nil, for: device.id)
                        }
                    }
                }
                if let n = ble.note(for: device.id) {
                    Text("已备注：\(n)").font(.caption2).foregroundColor(.secondary)
                }
            }

            ForEach(device.services) { svc in
                Section("服务 \(svc.uuid.uuidString)") {
                    ForEach(svc.chars) { ch in
                        VStack(alignment: .leading, spacing: 4) {
                            Text(ch.uuid.uuidString).font(.caption).foregroundColor(.blue)
                            Text("属性：\(ch.propText)").font(.caption2)
                            Text("值：\(ch.valueHex)").font(.caption2)

                            HStack {
                                if ch.properties.contains(.read) {
                                    Button("读") { ble.read(ch, on: device) }
                                }
                                if ch.properties.contains(.write)
                                    || ch.properties.contains(.writeWithoutResponse) {
                                    TextField("十六进制，如 FF 01", text: $writeHex)
                                        .font(.caption2)
                                        .textFieldStyle(.roundedBorder)
                                    Button("写") { sendWrite(ch) }
                                }
                            }
                        }
                    }
                }
            }
        }
        .navigationTitle("外设详情")
        .onAppear { noteText = ble.note(for: device.id) ?? "" }
    }

    private func row(_ k: String, _ v: String) -> some View {
        HStack {
            Text(k).foregroundColor(.secondary)
            Spacer()
            Text(v).font(.caption)
        }
    }

    private func sendWrite(_ ch: DiscoveredChar) {
        let bytes = writeHex.split(separator: " ").compactMap { UInt8($0, radix: 16) }
        guard !bytes.isEmpty else { return }
        let type: CBCharacteristicWriteType =
            ch.properties.contains(.write) ? .withResponse : .withoutResponse
        ble.write(ch, data: Data(bytes), on: device, type: type)
    }
}
