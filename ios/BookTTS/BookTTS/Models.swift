import Foundation
import UniformTypeIdentifiers

extension UTType {
    static let bookpack = UTType(importedAs: "com.booktts.bookpack")
    static let epubBook = UTType(filenameExtension: "epub") ?? UTType(importedAs: "org.idpf.epub-container")
}

struct ServerConfig: Codable, Equatable, Identifiable {
    var id: UUID = UUID()
    var host: String
    var port: Int
    var token: String
    var name: String
}

struct ChapterInfo: Codable, Identifiable, Hashable {
    var index: Int
    var title: String
    var audio: String
    var timeline: String
    var duration: Double
    var paragraphs: [String]?
    var id: Int { index }
}

struct BookPackManifest: Codable {
    var format: String
    var version: Int
    var id: String
    var title: String
    var author: String?
    var voice: String?
    var language: String?
    var created_at: String?
    var cover: String?
    var total_duration: Double?
    var chapters: [ChapterInfo]
}

struct Segment: Codable {
    var text: String
    var start: Double
    var duration: Double
}

struct Timeline: Codable {
    var chapter: Int?
    var title: String?
    var duration: Double?
    var segments: [Segment]
    var paragraphs: [String]?
}

struct LocalBook: Identifiable {
    var id: String
    var dir: URL
    var manifest: BookPackManifest
}
