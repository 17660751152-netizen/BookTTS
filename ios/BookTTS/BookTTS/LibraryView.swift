import SwiftUI
import UIKit
import UniformTypeIdentifiers

struct LibraryView: View {
    @EnvironmentObject var library: LibraryStore
    @EnvironmentObject var servers: ServerStore
    @State private var showImporter = false
    @StateObject private var pickerCoord = DocumentPickerCoordinator()
    @State private var importError: String?
    @State private var showImportSheet = false
    @State private var importURL: URL?
    @State private var remotePacks: [PackInfo] = []
    @State private var downloading: String?
    @State private var remoteMessage: String?

    var body: some View {
        NavigationStack {
            List {
                if library.books.isEmpty && remotePacks.isEmpty {
                    Section {
                        Text("书架是空的。点右上角 + 导入 .bookpack，或导入 .epub / .mobi / .azw3 / .txt（会发给电脑批量生成有声书后自动下载到本机）。")
                            .foregroundColor(.secondary)
                            .font(.footnote)
                    }
                }
                if !library.books.isEmpty {
                    Section("本地书籍（可离线收听）") {
                        ForEach(library.books) { book in
                            NavigationLink {
                                BookDetailView(book: book)
                            } label: {
                                BookRow(book: book, library: library)
                            }
                        }
                        .onDelete { idx in
                            idx.map { library.books[$0] }.forEach { library.delete($0) }
                        }
                    }
                }
                if !remotePacks.isEmpty {
                    Section("电脑上的有声书") {
                        ForEach(remotePacks) { p in
                            HStack {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(p.title).font(.body)
                                    Text(String(format: "%.1f 分钟 · %.1f MB",
                                                (p.duration ?? 0) / 60,
                                                Double(p.size ?? 0) / 1048576))
                                        .font(.caption)
                                        .foregroundColor(.secondary)
                                }
                                Spacer()
                                if downloading == p.id {
                                    ProgressView()
                                } else {
                                    Button("下载") { downloadPack(p) }
                                        .buttonStyle(.bordered)
                                }
                            }
                        }
                    }
                }
                if let m = remoteMessage {
                    Section {
                        Text(m).font(.footnote).foregroundColor(.secondary)
                    }
                }
            }
            .navigationTitle("书架")
            .toolbar {
                ToolbarItem(placement: .navigationBarLeading) {
                    Button { refreshRemote(); library.refresh() } label: {
                        Image(systemName: "arrow.clockwise")
                    }
                }
                ToolbarItem(placement: .navigationBarTrailing) {
                    Button { pickFile() } label: {
                        Image(systemName: "plus")
                    }
                }
            }
            .refreshable {
                refreshRemote()
                library.refresh()
            }
            .sheet(isPresented: $showImportSheet) {
                if let u = importURL {
                    ImportBuildView(fileURL: u, onDone: {
                        showImportSheet = false
                        importURL = nil
                        library.refresh()
                        refreshRemote()
                    })
                    .environmentObject(servers)
                    .environmentObject(library)
                }
            }
            .alert("导入失败", isPresented: Binding(get: { importError != nil },
                                                 set: { if !$0 { importError = nil } })) {
                Button("好", role: .cancel) {}
            } message: {
                Text(importError ?? "")
            }
            .onAppear {
                library.refresh()
                refreshRemote()
            }
        }
    }

    func pickFile() {
        DocumentPickerPresenter.present(coordinator: pickerCoord) { url in
            handleImport(.success(url))
        } onCancel: {}
    }

    func handleImport(_ res: Result<URL, Error>) {
        switch res {
        case .failure(let e):
            importError = e.localizedDescription
        case .success(let url):
            let ext = url.pathExtension.lowercased()
            if UTType.uploadBuildExts.contains(ext) {
                // 等系统文件选择器收起后再弹上传页面
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) {
                    importURL = url
                    showImportSheet = true
                }
            } else if ext == "bookpack" || ext == "zip" {
                do {
                    try library.importBookpack(from: url)
                } catch {
                    importError = error.localizedDescription
                }
            } else {
                importError = "不支持的文件类型：.\(ext)。目前支持 .epub / .mobi / .azw3 / .azw / .prc / .txt / .bookpack"
            }
        }
    }

    func refreshRemote() {
        guard let cfg = servers.current() else {
            remotePacks = []
            return
        }
        Task {
            do {
                let packs = try await TTSClient(config: cfg).packs()
                await MainActor.run {
                    remotePacks = packs
                    remoteMessage = nil
                }
            } catch {
                await MainActor.run {
                    remotePacks = []
                    remoteMessage = "未连上电脑：\(error.localizedDescription)"
                }
            }
        }
    }

    func downloadPack(_ p: PackInfo) {
        guard let cfg = servers.current() else { return }
        downloading = p.id
        Task {
            do {
                let tmp = try await TTSClient(config: cfg).downloadPack(id: p.id)
                try await MainActor.run {
                    try library.importBookpack(from: tmp)
                    downloading = nil
                    try? FileManager.default.removeItem(at: tmp)
                }
            } catch {
                await MainActor.run {
                    downloading = nil
                    importError = error.localizedDescription
                }
            }
        }
    }
}

struct BookRow: View {
    let book: LocalBook
    let library: LibraryStore

    var body: some View {
        HStack(spacing: 12) {
            if let img = library.coverImage(book) {
                Image(uiImage: img)
                    .resizable()
                    .scaledToFill()
                    .frame(width: 44, height: 62)
                    .clipped()
                    .cornerRadius(4)
            } else {
                RoundedRectangle(cornerRadius: 4)
                    .fill(Color.secondary.opacity(0.2))
                    .frame(width: 44, height: 62)
                    .overlay(Image(systemName: "book").foregroundColor(.secondary))
            }
            VStack(alignment: .leading, spacing: 4) {
                Text(book.manifest.title).font(.headline).lineLimit(2)
                if let a = book.manifest.author, !a.isEmpty {
                    Text(a).font(.caption).foregroundColor(.secondary)
                }
                Text(String(format: "%d 章 · %.1f 分钟", book.manifest.chapters.count,
                            (book.manifest.total_duration ?? 0) / 60))
                    .font(.caption2)
                    .foregroundColor(.secondary)
            }
        }
    }
}
