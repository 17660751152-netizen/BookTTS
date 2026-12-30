import Foundation
import Combine
import ZIPFoundation
import UIKit

final class LibraryStore: ObservableObject {
    static let shared = LibraryStore()
    @Published var books: [LocalBook] = []
    let root: URL

    init() {
        let docs = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        root = docs.appendingPathComponent("Books", isDirectory: true)
        try? FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        refresh()
    }

    func refresh() {
        var out: [LocalBook] = []
        let fm = FileManager.default
        if let dirs = try? fm.contentsOfDirectory(at: root, includingPropertiesForKeys: nil) {
            for d in dirs {
                let m = d.appendingPathComponent("manifest.json")
                if let data = try? Data(contentsOf: m),
                   let man = try? JSONDecoder().decode(BookPackManifest.self, from: data) {
                    out.append(LocalBook(id: man.id, dir: d, manifest: man))
                }
            }
        }
        out.sort { ($0.manifest.created_at ?? "") > ($1.manifest.created_at ?? "") }
        DispatchQueue.main.async { self.books = out }
    }

    /// 从外部 .bookpack（Files / AirDrop / 分享）导入
    func importBookpack(from url: URL) throws {
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        let tmp = FileManager.default.temporaryDirectory
            .appendingPathComponent("imp-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
        try FileManager.default.unzipItem(at: url, to: tmp)
        try installExtracted(tmp)
    }

    /// 把已解压的目录安装到书架
    func installExtracted(_ dir: URL) throws {
        let m = dir.appendingPathComponent("manifest.json")
        guard let data = try? Data(contentsOf: m),
              let man = try? JSONDecoder().decode(BookPackManifest.self, from: data) else {
            throw NSError(domain: "BookTTS", code: 1,
                          userInfo: [NSLocalizedDescriptionKey: "不是有效的 bookpack（缺少 manifest.json）"])
        }
        let dest = root.appendingPathComponent(man.id, isDirectory: true)
        let fm = FileManager.default
        if fm.fileExists(atPath: dest.path) { try fm.removeItem(at: dest) }
        try fm.moveItem(at: dir, to: dest)
        refresh()
    }

    func delete(_ book: LocalBook) {
        try? FileManager.default.removeItem(at: book.dir)
        refresh()
    }

    func audioURL(_ book: LocalBook, _ ch: ChapterInfo) -> URL {
        book.dir.appendingPathComponent(ch.audio)
    }

    func timelineURL(_ book: LocalBook, _ ch: ChapterInfo) -> URL {
        book.dir.appendingPathComponent(ch.timeline)
    }

    func coverImage(_ book: LocalBook) -> UIImage? {
        guard let c = book.manifest.cover else { return nil }
        return UIImage(contentsOfFile: book.dir.appendingPathComponent(c).path)
    }

    func loadTimeline(_ book: LocalBook, _ ch: ChapterInfo) -> Timeline? {
        guard let d = try? Data(contentsOf: timelineURL(book, ch)) else { return nil }
        return try? JSONDecoder().decode(Timeline.self, from: d)
    }
}
