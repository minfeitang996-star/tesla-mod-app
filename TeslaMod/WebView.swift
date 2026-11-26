import SwiftUI
import UIKit
import WebKit

/// 完整板子网页（黑匣子 / OTA / WiFi / 进阶信号配置等都在这里）。
struct WebPanelView: View {
    @ObservedObject var client: BoardClient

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
            BoardWebView(url: url)
                .navigationTitle("网页面板")
                .navigationBarTitleDisplayMode(.inline)
        }
    }
}

/// 直连板子 Web 控制台的 WKWebView 壳。
struct BoardWebView: UIViewRepresentable {
    let url: URL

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
        web.load(URLRequest(url: url))
        return web
    }

    func updateUIView(_ uiView: WKWebView, context: Context) {
        if uiView.url == nil || uiView.url?.host != url.host {
            uiView.load(URLRequest(url: url))
        }
    }

    final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate {
        let parent: BoardWebView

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
