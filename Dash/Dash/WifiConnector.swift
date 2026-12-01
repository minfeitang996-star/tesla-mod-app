import Foundation
import UIKit
import NetworkExtension

/// 记住板子热点信息，并在未连接时尝试调用系统热点配置加入特斯拉热点。
/// v2.3：默认挡位板热点 Tesla-Gear（192.168.5.1），EAP 板仍是 Tesla-FSD（192.168.4.1）。
/// 说明：iOS 不允许普通 App 后台强制切换 WiFi；这里先尝试 NEHotspotConfiguration，
/// 若系统未授权则退回打开设置页手动选择一次，之后由系统记住自动回连。
@MainActor
final class WifiConnector: ObservableObject {
    static let shared = WifiConnector()

    @Published var message: String?

    private let ssidKey = "board_wifi_ssid"
    private let passKey = "board_wifi_pass"

    var ssid: String {
        UserDefaults.standard.string(forKey: ssidKey) ?? "Tesla-Gear"
    }

    var pass: String {
        UserDefaults.standard.string(forKey: passKey) ?? "12345678"
    }

    func remember(ssid: String, pass: String) {
        UserDefaults.standard.set(ssid, forKey: ssidKey)
        UserDefaults.standard.set(pass, forKey: passKey)
    }

    /// 尝试加入板子热点（持久配置，joinOnce = false）。
    func joinBoardWifi() {
        guard #available(iOS 11.0, *) else {
            message = "当前系统版本不支持自动连接，请手动选择 WiFi"
            return
        }
        let config = NEHotspotConfiguration(ssid: ssid, passphrase: pass, isWEP: false)
        config.joinOnce = false
        NEHotspotConfigurationManager.shared.apply(config) { [weak self] error in
            DispatchQueue.main.async {
                guard let self = self else { return }
                if let error = error {
                    self.message = "系统未授权自动连 WiFi，请在设置里手动选择 \(self.ssid)"
                } else {
                    self.message = "已尝试加入 \(self.ssid)，等待连接…"
                }
            }
        }
    }

    /// 打开本 App 的系统设置页（iOS 不提供直达 WiFi 列表的公开入口）。
    func openSettings() {
        if let url = URL(string: UIApplication.openSettingsURLString) {
            UIApplication.shared.open(url)
        }
    }
}
