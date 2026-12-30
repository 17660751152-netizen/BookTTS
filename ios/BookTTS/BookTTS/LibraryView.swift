import SwiftUI
import UIKit
import Combine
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
    @State private var remoteJobs: [JobInfo] = []
    @State private var listeningJob: JobInfo?
    @State private var downloading: String?
    @State private var remoteMessage: String?

    private let timer = Timer.publish(every: 5, on: .main, in: .common).autoconnect()

    /// 还在电脑上生成中的任务；已经打包完成的（出现在 packs 里）不重复显示
    private var generatingJobs: [JobInfo] {
        remoteJobs.filter { j in
            let stage = j.stage ?? ""
            if stage == "done" || stage == "cancelled" { return false }
            let jid = j.job_id ?? ""
            return !remotePacks.contains { $0.id == jid }
        }
    }

    var body: some View {
        NavigationStack {
            List {
                if library.books.isEmpty && remotePacks.isEmpty && generatingJobs.isEmpty {
                    Section {
                        Text("书架是空的。点右上角 + 导入 .bookpack，或导入 .epub / .mobi / .azw3 / .txt（会发给电脑生成有声书，生成中也能在这里点进去边生成边听）。")
                            .foregroundColor(.secondary)
                            .font(.footnote)
                    }
                }
                if !library.books.isEmpty {
                    Section("本地书籍（可离线收听）") {
                        ForEach(library.books) { book in
                            NavigationLink {
                                ListenView(source: .local(book))
                            } label: {
                                BookRow(book: book, library: library)
                            }
                        }
                        .onDelete { idx in
                            idx.map { library.books[$0] }.forEach { library.delete($0) }
                        }
                    }
                }
                if !generatingJobs.isEmpty {
                    Section("正在生成（点进去边生成边听）") {
                        ForEach(generatingJobs) { j in
                            Button {
                                listeningJob = j
                            } label: {
                                JobProgressRow(job: j)
                            }
                            .buttonStyle(.plain)
                            .swipeActions(edge: .trailing) {
                                Button(role: .destructive) {
                                    cancelJob(j)
                                } label: {
                                    Label("取消生成", systemImage: "xmark.circle")
                                }
                            }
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
            .onReceive(timer) { _ in
                // 书架上有生成中的书时，每 5 秒自动刷新一次进度
                if !generatingJobs.isEmpty {
                    refreshRemote()
                }
            }
            .sheet(isPresented: $showImportSheet, onDismiss: {
                library.refresh()
                refreshRemote()
            }) {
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
            .fullScreenCover(item: $listeningJob, onDismiss: {
                refreshRemote()
                library.refresh()
            }) { j in
                if let cfg = servers.current(), let jid = j.job_id, !jid.isEmpty {
                    NavigationStack {
                        ListenView(source: .job(jobID: jid, config: cfg), onClose: { listeningJob = nil })
                    }
                } else {
                    Text("电脑配置丢失，请回「电脑」页重新选择")
                        .padding()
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
            remoteJobs = []
            return
        }
        let client = TTSClient(config: cfg)
        Task {
            var failures: [String] = []
            do {
                let packs = try await client.packs()
                await MainActor.run { remotePacks = packs }
            } catch {
                failures.append("有声书列表：\(error.localizedDescription)")
            }
            do {
                let jobs = try await client.jobs()
                await MainActor.run { remoteJobs = jobs }
            } catch {
                failures.append("生成进度：\(error.localizedDescription)")
            }
            await MainActor.run {
                if remotePacks.isEmpty && remoteJobs.isEmpty {
                    remoteMessage = failures.isEmpty ? nil : "未连上电脑：" + failures.joined(separator: "；")
                } else {
                    remoteMessage = nil
                }
            }
        }
    }

    func cancelJob(_ j: JobInfo) {
        guard let cfg = servers.current(), let jid = j.job_id, !jid.isEmpty else { return }
        Task {
            do {
                try await TTSClient(config: cfg).cancelJob(id: jid)
            } catch {
                await MainActor.run { importError = "取消失败：\(error.localizedDescription)" }
            }
            refreshRemote()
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

struct JobProgressRow: View {
    let job: JobInfo

    private var displayTitle: String {
        if let t = job.title, !t.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return t
        }
        if let f = job.filename, !f.isEmpty {
            return (f as NSString).deletingPathExtension
        }
        return "未命名"
    }

    private var stageText: String {
        let stage = job.stage ?? ""
        if stage == "error" { return "生成失败" + (job.error.map { "：\($0)" } ?? "") }
        if stage == "cancelling" { return "正在取消…" }
        if stage == "cancelled" { return "已取消" }
        if stage == "queued" { return "排队中…" }
        if stage == "parsing" { return "正在解析书籍…" }
        if let done = job.done_chapters, let total = job.total_chapters, total > 0 {
            return "已完成 \(done)/\(total) 章 · 点进去可边生成边听"
        }
        return job.progress_text ?? "准备中…"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(displayTitle).font(.headline).lineLimit(2)
                Spacer()
                Image(systemName: "headphones").foregroundColor(.accentColor)
            }
            if let done = job.done_chapters, let total = job.total_chapters, total > 0,
               (job.stage ?? "") != "error" {
                ProgressView(value: Double(done), total: Double(total))
            } else if (job.stage ?? "") != "error" {
                ProgressView()
            }
            Text(stageText)
                .font(.caption)
                .foregroundColor((job.stage ?? "") == "error" ? .red : .secondary)
                .lineLimit(2)
        }
        .padding(.vertical, 2)
        .contentShape(Rectangle())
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
