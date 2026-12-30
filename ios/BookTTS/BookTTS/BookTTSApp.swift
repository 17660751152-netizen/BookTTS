import SwiftUI
import AVFoundation

@main
struct BookTTSApp: App {
    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(LibraryStore.shared)
                .environmentObject(ServerStore.shared)
                .onAppear { AudioSessionHelper.configure() }
        }
    }
}

enum AudioSessionHelper {
    static func configure() {
        do {
            let s = AVAudioSession.sharedInstance()
            try s.setCategory(.playback, mode: .spokenAudio, options: [])
            try s.setActive(true)
        } catch {
            print("audio session error:", error)
        }
    }
}
