import SwiftUI
import UIKit
import WebKit

/// 完整板子网页（黑匣子 / OTA / WiFi / 进阶信号配置等都在这里）。
struct WebPanelView: View {
    @ObservedObject var client: BoardClient
    @State private var html: String?
    @State private var error: String?
    @State private var reloadToken = 0

    private var url: URL {
        var h = client.host.trimmingCharacters(in: .whitespacesAndNewlines)
        if h.isEmpty { h = "192.168.4.1" }
        if !h.hasPrefix("http://") && !h.hasPrefix("https://") {
            h = "http://" + h
        }
        return URL(string: h) ?? URL(string: "http://192.168.4.1/")!
    }

    var body: some View {
        NavigationStack {
            ZStack {
                BoardWebView(url: url, html: html, reloadToken: reloadToken, error: $error)
                if let msg = error {
                    errorOverlay(msg)
                }
            }
            .navigationTitle("网页面板")
            .navigationBarTitleDisplayMode(.inline)
            .onAppear { load() }
            .onChange(of: client.reachable) { reachable in
                if reachable { load() }
            }
        }
    }

    private func load() {
        error = nil
        client.fetchRootHTML { html, err in
            self.html = html
            if let err = err { self.error = err }
        }
    }

    private func errorOverlay(_ msg: String) -> some View {
        VStack(spacing: 12) {
            Image(systemName: "wifi.slash")
                .font(.system(size: 34))
                .foregroundColor(AppTheme.text3)
            Text("网页加载失败")
                .font(.system(size: 16, weight: .semibold))
                .foregroundColor(AppTheme.text)
            Text(msg)
                .font(.system(size: 13))
                .foregroundColor(AppTheme.text2)
                .multilineTextAlignment(.center)
                .padding(.horizontal, 24)
            HStack(spacing: 10) {
                Button {
                    error = nil
                    reloadToken += 1
                } label: {
                    Text("重试")
                        .font(.system(size: 14, weight: .semibold))
                        .padding(.horizontal, 18).padding(.vertical, 10)
                        .background(AppTheme.accent.opacity(0.16), in: Capsule())
                        .foregroundColor(AppTheme.accent)
                }
                Button {
                    WifiConnector.shared.openSettings()
                } label: {
                    Text("设置 WiFi")
                        .font(.system(size: 14, weight: .semibold))
                        .padding(.horizontal, 18).padding(.vertical, 10)
                        .background(AppTheme.card2, in: Capsule())
                        .foregroundColor(AppTheme.text2)
                }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(AppTheme.bg)
    }
}

/// 直连板子 Web 控制台的 WKWebView 壳。
struct BoardWebView: UIViewRepresentable {
    let url: URL
    let html: String?
    var reloadToken: Int
    @Binding var error: String?

    /// 与板子 AP 密码一致（Basic Auth 用户名固定 admin）。
    private let authUser = "admin"
    private let authPass = "12345678"

    func makeCoordinator() -> Coordinator {
        Coordinator(parent: self)
    }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()

        let web = WKWebView(frame: .zero, configuration: config)
        web.allowsBackForwardNavigationGestures = false
        web.navigationDelegate = context.coordinator
        web.uiDelegate = context.coordinator
        web.scrollView.contentInsetAdjustmentBehavior = .never
        web.backgroundColor = UIColor(AppTheme.bg)
        web.isOpaque = false
        context.coordinator.lastToken = reloadToken
        context.coordinator.lastHTML = html
        load(web)
        return web
    }

    func updateUIView(_ uiView: WKWebView, context: Context) {
        if context.coordinator.lastToken != reloadToken ||
            context.coordinator.lastHTML != html {
            context.coordinator.lastToken = reloadToken
            context.coordinator.lastHTML = html
            load(uiView)
        }
    }

    private func load(_ web: WKWebView) {
        if let html = html, !html.isEmpty {
            error = nil
            web.loadHTMLString(html, baseURL: url)
        } else {
            var req = URLRequest(url: url)
            let cred = Data("\(authUser):\(authPass)".utf8).base64EncodedString()
            req.setValue("Basic \(cred)", forHTTPHeaderField: "Authorization")
            error = nil
            web.load(req)
        }
    }

    final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate {
        let parent: BoardWebView
        var lastToken = -1
        var lastHTML: String?

        init(parent: BoardWebView) {
            self.parent = parent
        }

        func webView(_ webView: WKWebView,
                     didReceive challenge: URLAuthenticationChallenge,
                     completionHandler: @escaping (URLSession.AuthChallengeDisposition,
                                                    URLCredential?) -> Void) {
            let method = challenge.protectionSpace.authenticationMethod
            if method == NSURLAuthenticationMethodHTTPBasic ||
                method == NSURLAuthenticationMethodHTTPDigest {
                let cred = URLCredential(user: parent.authUser,
                                         password: parent.authPass,
                                         persistence: .forSession)
                completionHandler(.useCredential, cred)
            } else {
                completionHandler(.performDefaultHandling, nil)
            }
        }

        func webView(_ webView: WKWebView,
                     decidePolicyFor navigationAction: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            decisionHandler(.allow)
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            DispatchQueue.main.async { self.parent.error = nil }
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
                     withError error: Error) {
            report(error)
        }

        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!,
                     withError error: Error) {
            report(error)
        }

        private func report(_ error: Error) {
            let ns = error as NSError
            guard ns.code != NSURLErrorCancelled else { return }
            let msg: String
            switch ns.code {
            case NSURLErrorCannotConnectToHost, NSURLErrorTimedOut,
                 NSURLErrorNotConnectedToInternet, NSURLErrorNetworkConnectionLost:
                msg = "连不上板子（\(parent.url.host ?? "192.168.4.1")）：确认手机已连接 \(WifiConnector.shared.ssid) 热点、板子已开机。"
            case NSURLErrorUserCancelledAuthentication, NSURLErrorSecureConnectionFailed:
                msg = "登录认证未通过：用户名 admin，密码为板子 AP 密码（默认 12345678）。"
            default:
                msg = error.localizedDescription
            }
            DispatchQueue.main.async { self.parent.error = msg }
        }

        func webView(_ webView: WKWebView,
                     runJavaScriptAlertPanelWithMessage message: String,
                     initiatedByFrame frame: WKFrameInfo,
                     completionHandler: @escaping () -> Void) {
            let alert = UIAlertController(title: nil, message: message,
                                          preferredStyle: .alert)
            alert.addAction(UIAlertAction(title: "好", style: .default) { _ in
                completionHandler()
            })
            if let top = UIApplication.shared.connectedScenes
                .compactMap({ $0 as? UIWindowScene })
                .flatMap({ $0.windows })
                .first(where: { $0.isKeyWindow })?.rootViewController {
                top.present(alert, animated: true)
            } else {
                completionHandler()
            }
        }
    }
}
