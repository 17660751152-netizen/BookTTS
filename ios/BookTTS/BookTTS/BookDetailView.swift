import SwiftUI
import UIKit

struct BookDetailView: View {
    let book: LocalBook
    @EnvironmentObject var library: LibraryStore
    @EnvironmentObject var servers: ServerStore

    var body: some View {
        List {
            Section {
                HStack(alignment: .top, spacing: 12) {
                    if let img = library.coverImage(book) {
                        Image(uiImage: img)
                            .resizable()
                            .scaledToFit()
                            .frame(width: 80, height: 112)
                            .cornerRadius(6)
                    }
                    VStack(alignment: .leading, spacing: 4) {
                        Text(book.manifest.title).font(.title3.bold())
                        if let a = book.manifest.author, !a.isEmpty {
                            Text(a).foregroundColor(.secondary)
                        }
                        Text(String(format: "%.1f 分钟 · %d 章",
                                    (book.manifest.total_duration ?? 0) / 60,
                                    book.manifest.chapters.count))
                            .font(.caption)
                            .foregroundColor(.secondary)
                    }
                }
            }
            Section("章节") {
                ForEach(book.manifest.chapters) { ch in
                    NavigationLink {
                        PlayerView(book: book, chapter: ch.index)
                    } label: {
                        HStack {
                            Text(ch.title).lineLimit(1)
                            Spacer()
                            Text(String(format: "%.1f′", ch.duration / 60))
                                .font(.caption)
                                .foregroundColor(.secondary)
                        }
                    }
                }
            }
        }
        .navigationTitle(book.manifest.title)
        .navigationBarTitleDisplayMode(.inline)
    }
}
