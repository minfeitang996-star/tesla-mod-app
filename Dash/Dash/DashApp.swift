import SwiftUI

@main
struct DashApp: App {
    @StateObject private var client = BoardClient()

    var body: some Scene {
        WindowGroup {
            DashRootView(client: client)
                .preferredColorScheme(.dark)
        }
    }
}
