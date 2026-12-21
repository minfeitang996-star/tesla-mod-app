//
//  SchemeInfoView.swift
//  三种无线链路在手机侧的可行性与判断方法说明。
//

import SwiftUI

struct SchemeInfoView: View {
    var body: some View {
        List {
            ForEach(LinkScheme.allCases) { scheme in
                Section(scheme.title) {
                    HStack {
                        Text(scheme.badge)
                            .foregroundColor(scheme.phoneDirectlyFeasible ? .green : .orange)
                        Spacer()
                    }
                    Text(scheme.detail).font(.caption)
                    Text("判断：\(scheme.howToTell)").font(.caption2)
                        .foregroundColor(.secondary)
                }
            }

            Section("摸底顺序") {
                Text("1. 先 BLE 扫描；2. 扫不到再查系统蓝牙里的经典设备；3. 两者都没有，才按 2.4G 私有处理——那时必须外加 2.4G 接收器或由板子中转，手机 App 不能直接收发私有 2.4G 包。")
                    .font(.caption)
            }
        }
        .navigationTitle("链路方案")
    }
}
