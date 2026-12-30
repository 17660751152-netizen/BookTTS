import SwiftUI

struct RootView: View {
    var body: some View {
        TabView {
            LibraryView()
                .tabItem { Label("书架", systemImage: "books.vertical") }
            ServerView()
                .tabItem { Label("电脑", systemImage: "desktopcomputer") }
        }
    }
}
