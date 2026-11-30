import SwiftUI

@main
struct DashApp: App {
    @StateObject private var client = BoardClient()

    var body: some Scene {
        WindowGroup {
            DashView(client: client)
                .preferredColorScheme(.dark)
        }
    }
}
