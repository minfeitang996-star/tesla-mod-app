import SwiftUI

@main
struct TeslaModApp: App {
    var body: some Scene {
        WindowGroup {
            ControlView()
                .preferredColorScheme(.dark)
        }
    }
}

struct ControlView: View {
    /// 板子在 AP 模式下的默认地址；可在顶栏改成 STA 模式分到的地址。
    @AppStorage("board_host") private var host: String = "192.168.4.1"
    @State private var draft: String = ""
    @State private var reloadToken: Int = 0

    private var boardURL: URL {
        var h = host.trimmingCharacters(in: .whitespacesAndNewlines)
        if h.isEmpty { h = "192.168.4.1" }
        if !h.hasPrefix("http://") && !h.hasPrefix("https://") {
            h = "http://" + h
        }
        return URL(string: h) ?? URL(string: "http://192.168.4.1/")!
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                TextField("板子地址", text: $draft)
                    .textInputAutocapitalization(.never)
                    .disableAutocorrection(true)
                    .font(.system(size: 14, design: .monospaced))
                    .padding(8)
                    .background(Color.white.opacity(0.08),
                                in: RoundedRectangle(cornerRadius: 8))
                Button {
                    host = draft.isEmpty ? "192.168.4.1" : draft
                    reloadToken += 1
                } label: {
                    Text("连接")
                        .font(.system(size: 15, weight: .semibold))
                        .padding(.horizontal, 12)
                        .padding(.vertical, 8)
                        .background(Color.blue.opacity(0.85),
                                    in: RoundedRectangle(cornerRadius: 8))
                }
                Button {
                    reloadToken += 1
                } label: {
                    Image(systemName: "arrow.clockwise")
                        .font(.system(size: 16, weight: .semibold))
                        .padding(10)
                        .background(Color.white.opacity(0.08),
                                    in: RoundedRectangle(cornerRadius: 8))
                }
            }
            .padding(8)

            BoardWebView(url: boardURL)
                .id(reloadToken)
        }
        .background(Color.black.ignoresSafeArea())
        .onAppear {
            if draft.isEmpty { draft = host }
        }
    }
}
