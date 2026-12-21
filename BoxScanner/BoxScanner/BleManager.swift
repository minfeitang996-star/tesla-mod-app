//
//  BleManager.swift
//  BoxScanner —— 独立 BLE 扫描 / 连接 / 服务特征读取管理器
//  纯新增，不依赖车控仪表 App，不经过 ESP32。
//

import Foundation
import CoreBluetooth
import SwiftUI

/// 发现的一个 BLE 外设
final class DiscoveredDevice: Identifiable, ObservableObject {
    let id: UUID
    @Published var name: String?
    @Published var rssi: Int
    @Published var advData: [String: Any]
    @Published var services: [DiscoveredService] = []
    let peripheral: CBPeripheral
    let scheme: LinkScheme

    init(peripheral: CBPeripheral, rssi: Int, adv: [String: Any], scheme: LinkScheme = .ble) {
        self.id = peripheral.identifier
        self.peripheral = peripheral
        self.rssi = rssi
        self.advData = adv
        self.name = peripheral.name
        self.scheme = scheme
    }

    /// 广播包里的服务 UUID 列表（展示用）
    var advServiceUUIDs: [CBUUID] {
        (advData[CBAdvertisementDataServiceUUIDsKey] as? [CBUUID]) ?? []
    }

    /// 展示名：优先 peripheral.name，其次广播本地名
    var displayName: String {
        if let n = name, !n.isEmpty { return n }
        if let n = advData[CBAdvertisementDataLocalNameKey] as? String, !n.isEmpty { return n }
        return "未命名 \(id.uuidString.prefix(8))"
    }

    /// 是否含厂家私有 128 位服务 UUID（4 位短 UUID 视为标准 GATT）
    var hasPrivateService: Bool {
        advServiceUUIDs.contains { $0.uuidString.count > 4 }
    }
}

/// 一个服务
final class DiscoveredService: Identifiable {
    let id: UUID
    let uuid: CBUUID
    var chars: [DiscoveredChar]
    init(uuid: CBUUID, chars: [DiscoveredChar] = []) {
        self.id = UUID()
        self.uuid = uuid
        self.chars = chars
    }
}

/// 一个特征
final class DiscoveredChar: Identifiable, ObservableObject {
    let id: UUID
    let uuid: CBUUID
    let properties: CBCharacteristicProperties
    weak var characteristic: CBCharacteristic?
    @Published var value: Data?

    init(char: CBCharacteristic) {
        self.id = UUID()
        self.uuid = char.uuid
        self.properties = char.properties
        self.characteristic = char
        self.value = char.value
    }

    var propText: String {
        var p: [String] = []
        if properties.contains(.read) { p.append("读") }
        if properties.contains(.write) { p.append("写") }
        if properties.contains(.writeWithoutResponse) { p.append("写无响应") }
        if properties.contains(.notify) { p.append("通知") }
        if properties.contains(.indicate) { p.append("指示") }
        return p.isEmpty ? "—" : p.joined(separator: "/")
    }

    var valueHex: String {
        guard let v = value else { return "—" }
        return v.map { String(format: "%02X", $0) }.joined(separator: " ")
    }
}

@MainActor
final class BleManager: NSObject, ObservableObject {
    @Published var devices: [DiscoveredDevice] = []
    @Published var isScanning = false
    @Published var connectedId: UUID?
    @Published var authText: String = "初始化中…"
    @Published var logText: String = ""

    // MARK: - 聚焦辅助（纯新增，不影响扫描/连接逻辑）
    /// 断电对照基线：存基线时在场的设备 UUID；之后不在基线里的标「新增」
    @Published var baseline: Set<UUID> = []
    /// 隐藏弱信号（RSSI 低于 -85）
    @Published var hideWeak = false
    /// 备注（按 UUID 持久化），备注非空视为已知设备、沉底排除
    private var notes: [UUID: String] = [:]
    private let notesKey = "boxscanner.notes"
    /// 弱信号阈值（dBm）
    private let weakThreshold = -85

    private var central: CBCentralManager!
    private var deviceMap: [UUID: DiscoveredDevice] = [:]

    override init() {
        super.init()
        central = CBCentralManager(delegate: self, queue: nil,
                                   options: [CBCentralManagerOptionShowPowerAlertKey: true])
        if let dict = UserDefaults.standard.dictionary(forKey: notesKey) as? [String: String] {
            notes = Dictionary(uniqueKeysWithValues: dict.compactMap { k, v in
                UUID(uuidString: k).map { ($0, v) }
            })
        }
    }

    private var stateText: String {
        switch central.state {
        case .unknown: return "unknown"
        case .resetting: return "resetting"
        case .unsupported: return "unsupported"
        case .unauthorized: return "unauthorized"
        case .poweredOff: return "poweredOff"
        case .poweredOn: return "poweredOn"
        @unknown default: return "?"
        }
    }

    func startScan() {
        guard central.state == .poweredOn else {
            log("蓝牙未就绪（\(stateText)），请先在系统设置打开蓝牙并授权本 App。")
            return
        }
        deviceMap.removeAll()
        devices.removeAll()
        central.scanForPeripherals(withServices: nil,
                                   options: [CBCentralManagerScanOptionAllowDuplicatesKey: false])
        isScanning = true
        log("开始扫描周围 BLE 外设…")
    }

    func stopScan() {
        central.stopScan()
        isScanning = false
        log("已停止扫描。")
    }

    func connect(_ device: DiscoveredDevice) {
        central.connect(device.peripheral, options: nil)
        log("连接 \(device.displayName) …")
    }

    func disconnect(_ device: DiscoveredDevice) {
        central.cancelPeripheralConnection(device.peripheral)
    }

    func read(_ char: DiscoveredChar, on device: DiscoveredDevice) {
        guard let c = char.characteristic else { return }
        device.peripheral.readValue(for: c)
    }

    func write(_ char: DiscoveredChar, data: Data, on device: DiscoveredDevice,
               type: CBCharacteristicWriteType) {
        guard let c = char.characteristic else { return }
        device.peripheral.writeValue(data, for: c, type: type)
        log("写入 \(char.uuid.uuidString)：\(data.map { String(format: "%02X", $0) }.joined())")
    }

    // MARK: - 基线 / 备注 / 过滤 / 排序

    /// 把当前在场设备存为断电对照基线
    func saveBaseline() {
        baseline = Set(devices.map { $0.id })
        log("已存基线 \(baseline.count) 个设备；之后新冒出来的会标「新增」。")
    }

    func clearBaseline() {
        baseline.removeAll()
        log("已清空基线。")
    }

    func isNew(_ id: UUID) -> Bool { !baseline.contains(id) }

    /// 基线里有、当前已消失的设备数
    var goneCount: Int {
        baseline.subtracting(Set(devices.map { $0.id })).count
    }

    func note(for id: UUID) -> String? { notes[id] }

    func setNote(_ note: String?, for id: UUID) {
        if let n = note, !n.isEmpty {
            notes[id] = n
        } else {
            notes.removeValue(forKey: id)
        }
        let dict = Dictionary(uniqueKeysWithValues: notes.map { ($0.uuidString, $1) })
        UserDefaults.standard.set(dict, forKey: notesKey)
    }

    /// 是否通过聚焦过滤（未备注、未被弱信号过滤掉）
    func passesFilter(_ d: DiscoveredDevice) -> Bool {
        if notes[d.id] != nil { return false }
        if hideWeak, d.rssi < weakThreshold { return false }
        return true
    }

    /// 主列表：通过过滤的，按信号由强到弱
    var visibleDevices: [DiscoveredDevice] {
        devices.filter { passesFilter($0) }.sorted { $0.rssi > $1.rssi }
    }

    /// 已备注的已知设备，沉底单独列出
    var notedDevices: [DiscoveredDevice] {
        devices.filter { notes[$0.id] != nil }.sorted { $0.rssi > $1.rssi }
    }

    private func log(_ s: String) {
        logText = s
        print("[BoxScanner] \(s)")
    }
}

// MARK: - CBCentralManagerDelegate
extension BleManager: CBCentralManagerDelegate {
    nonisolated func centralManagerDidUpdateState(_ central: CBCentralManager) {
        Task { @MainActor in
            switch central.state {
            case .poweredOn:
                authText = "蓝牙已开启"
                log("蓝牙已就绪。")
            case .unauthorized:
                authText = "未授权蓝牙"
                log("本 App 未被授权使用蓝牙，请在系统设置 → 隐私与安全 → 蓝牙 打开。")
            case .poweredOff:
                authText = "蓝牙已关闭"
                log("蓝牙已关闭，请先打开蓝牙。")
            default:
                authText = "蓝牙状态：\(stateText)"
            }
        }
    }

    nonisolated func centralManager(_ central: CBCentralManager,
                                    didDiscover peripheral: CBPeripheral,
                                    advertisementData: [String: Any],
                                    rssi RSSI: NSNumber) {
        Task { @MainActor in
            if let d = deviceMap[peripheral.identifier] {
                d.rssi = RSSI.intValue
                d.advData = advertisementData
                if let n = peripheral.name, !n.isEmpty { d.name = n }
            } else {
                let d = DiscoveredDevice(peripheral: peripheral, rssi: RSSI.intValue, adv: advertisementData)
                deviceMap[peripheral.identifier] = d
                devices.append(d)
            }
        }
    }

    nonisolated func centralManager(_ central: CBCentralManager,
                                    didConnect peripheral: CBPeripheral) {
        Task { @MainActor in
            connectedId = peripheral.identifier
            log("已连接 \(peripheral.name ?? peripheral.identifier.uuidString)，正在读取服务…")
            peripheral.discoverServices(nil)
        }
    }

    nonisolated func centralManager(_ central: CBCentralManager,
                                    didDisconnectPeripheral peripheral: CBPeripheral,
                                    error: (any Error)?) {
        Task { @MainActor in
            if connectedId == peripheral.identifier { connectedId = nil }
            log("已断开 \(peripheral.name ?? peripheral.identifier.uuidString)。\(error.map { " 错误：\($0.localizedDescription)" } ?? "")")
        }
    }

    nonisolated func centralManager(_ central: CBCentralManager,
                                    didFailToConnect peripheral: CBPeripheral,
                                    error: (any Error)?) {
        Task { @MainActor in
            log("连接失败 \(peripheral.name ?? peripheral.identifier.uuidString)：\(error?.localizedDescription ?? "未知错误")")
        }
    }
}

// MARK: - CBPeripheralDelegate
extension BleManager: CBPeripheralDelegate {
    nonisolated func peripheral(_ peripheral: CBPeripheral,
                                didDiscoverServices error: (any Error)?) {
        Task { @MainActor in
            guard let services = peripheral.services else { return }
            guard let device = deviceMap[peripheral.identifier] else { return }
            device.services = services.map { DiscoveredService(uuid: $0.uuid) }
            for svc in services {
                peripheral.discoverCharacteristics(nil, for: svc)
            }
        }
    }

    nonisolated func peripheral(_ peripheral: CBPeripheral,
                                didDiscoverCharacteristicsFor service: CBService,
                                error: (any Error)?) {
        Task { @MainActor in
            guard let chars = service.characteristics else { return }
            guard let device = deviceMap[peripheral.identifier] else { return }
            if let idx = device.services.firstIndex(where: { $0.uuid == service.uuid }) {
                device.services[idx].chars = chars.map { DiscoveredChar(char: $0) }
                for c in chars {
                    if c.properties.contains(.notify) || c.properties.contains(.indicate) {
                        peripheral.setNotifyValue(true, for: c)
                    }
                }
            }
        }
    }

    nonisolated func peripheral(_ peripheral: CBPeripheral,
                                didUpdateValueFor characteristic: CBCharacteristic,
                                error: (any Error)?) {
        Task { @MainActor in
            guard let device = deviceMap[peripheral.identifier] else { return }
            for svc in device.services {
                if let idx = svc.chars.firstIndex(where: { $0.characteristic == characteristic }) {
                    svc.chars[idx].value = characteristic.value
                }
            }
        }
    }

    nonisolated func peripheral(_ peripheral: CBPeripheral,
                                didWriteValueFor characteristic: CBCharacteristic,
                                error: (any Error)?) {
        Task { @MainActor in
            if let e = error { log("写入失败：\(e.localizedDescription)") }
        }
    }
}
