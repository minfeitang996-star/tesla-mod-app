import SwiftUI
import UIKit
import WebKit

/// 直连板子 Web 控制台的 WKWebView 壳。
/// 板子 Web 页面 / HTTP 接口在 80 端口，WebSocket 在 81 端口，
/// 页面内部按 location.hostname 自动取 WS 地址，所以这里只要打开根地址即可。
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

        // 处理板子弹出的 HTTP Basic 认证，自动填上 admin / 密码。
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

        // 所有跳转都留在壳内打开，不跳系统浏览器。
        func webView(_ webView: WKWebView,
                     decidePolicyFor navigationAction: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            decisionHandler(.allow)
        }

        // 兼容页面里的 alert / confirm 弹窗。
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
