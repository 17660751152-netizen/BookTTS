import SwiftUI

struct PlayerView: View {
    let book: LocalBook
    @EnvironmentObject var servers: ServerStore
    @StateObject private var player: BookPlayer
    @State private var useLive = false
    @State private var started = false

    init(book: LocalBook, chapter: Int) {
        self.book = book
        _player = StateObject(wrappedValue: BookPlayer(book: book, library: .shared, chapter: chapter))
    }

    var chapterTitle: String {
        let chapters = book.manifest.chapters
        let i = min(max(player.chapterIndex, 0), chapters.count - 1)
        return chapters.isEmpty ? "" : chapters[i].title
    }

    var body: some View {
        VStack(spacing: 14) {
            Text(book.manifest.title)
                .font(.caption)
                .foregroundColor(.secondary)
            Text("第 \(player.chapterIndex + 1) 章 · \(chapterTitle)")
                .font(.headline)
                .multilineTextAlignment(.center)

            ScrollView {
                Text(player.currentText)
                    .font(.title3)
                    .lineSpacing(9)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding()
            }
            .frame(maxHeight: .infinity)

            ProgressView(value: min(1, max(0, player.progress)))
                .padding(.horizontal, 24)

            if player.isLoading {
                HStack(spacing: 8) {
                    ProgressView()
                    Text("电脑合成中…").font(.footnote).foregroundColor(.secondary)
                }
            }

            HStack(spacing: 44) {
                Button { player.prevChapter() } label: {
                    Image(systemName: "backward.end.fill").font(.title2)
                }
                Button { player.toggle() } label: {
                    Image(systemName: player.isPlaying ? "pause.circle.fill" : "play.circle.fill")
                        .font(.system(size: 68))
                }
                Button { player.nextChapter() } label: {
                    Image(systemName: "forward.end.fill").font(.title2)
                }
            }

            Text(player.statusText)
                .font(.caption)
                .foregroundColor(.secondary)
                .multilineTextAlignment(.center)
                .padding(.horizontal)

            Picker("模式", selection: $useLive) {
                Text("离线播放").tag(false)
                Text("实时朗读（局域网）").tag(true)
            }
            .pickerStyle(.segmented)
            .padding(.horizontal)
            .padding(.bottom, 8)
        }
        .padding(.top, 8)
        .navigationBarTitleDisplayMode(.inline)
        .onAppear {
            AudioSessionHelper.configure()
            if !started {
                started = true
                player.startOffline()
            }
        }
        .onChange(of: useLive) { live in
            player.stop()
            if live {
                player.startLive()
            } else {
                player.startOffline()
            }
        }
        .onDisappear {
            player.stop()
        }
    }
}
