import SwiftUI

@main
struct TeslaModApp: App {
    @StateObject private var client = BoardClient()

    var body: some Scene {
        WindowGroup {
            TabView {
                DashboardView(client: client)
                    .tabItem { Label("主控", systemImage: "slider.horizontal.3") }
                WebPanelView(client: client)
                    .tabItem { Label("网页", systemImage: "globe") }
            }
            .preferredColorScheme(.dark)
        }
    }
}
