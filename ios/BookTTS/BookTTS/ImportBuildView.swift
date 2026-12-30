import SwiftUI

struct ImportBuildView: View {
    let fileURL: URL
    var onDone: () -> Void
    @EnvironmentObject var servers: ServerStore
    @EnvironmentObject var library: LibraryStore
    @Environment(\.dismiss) var dismiss
    @State private var status = "准备上传…"
    @State private var progress = 0.0
    @State private var running = false
    @State private var errorText: String?
    @State private var doneTitle: String?
    @State private var jobID: String?
    @State private var jobProgress: JobInfo?
    @State private var showPlayer = false
    @State private var jobDone = false

    var body: some View {
        NavigationStack {
            VStack(spacing: 16) {
                Text(doneTitle ?? fileURL.lastPathComponent)
                    .font(.headline)
                    .multilineTextAlignment(.center)
                ProgressView(value: progress)
                    .padding(.horizontal, 32)
                Text(status)
                    .font(.footnote)
                    .foregroundColor(.secondary)
                    .multilineTextAlignment(.center)
                if let j = jobProgress, let done = j.done_chapters, let total = j.total_chapters,
                   done > 0, total > done, j.stage != "done", j.stage != "error" {
                    Button("边生成边听：先听已生成的 \(done) 章") {
                        showPlayer = true
                    }
                    .buttonStyle(.borderedProminent)
                }
                if let e = errorText {
                    Text(e)
                        .font(.footnote)
                        .foregroundColor(.red)
                        .multilineTextAlignment(.center)
                }
                if running { ProgressView() }
            }
            .padding()
            .navigationTitle("生成有声书")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭") { dismiss() }
                }
            }
            .onAppear { start() }
            .fullScreenCover(isPresented: $showPlayer, onDismiss: {
                if jobDone { onDone() }
            }) {
                if let jid = jobID, let cfg = servers.current() {
                    NavigationStack {
                        ListenView(source: .job(jobID: jid, config: cfg), onClose: { showPlayer = false })
                    }
                }
            }
        }
    }

    /// 读取文件 App 选中的文件；iCloud 占位文件先触发并等待下载，再通过 NSFileCoordinator 读取
    func readPickedFile(_ url: URL) async throws -> Data {
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }

        if let v = try? url.resourceValues(forKeys: [.isUbiquitousItemKey, .ubiquitousItemDownloadingStatusKey]),
           v.isUbiquitousItem == true, v.ubiquitousItemDownloadingStatus != .current {
            try? FileManager.default.startDownloadingUbiquitousItem(at: url)
            let deadline = Date().addingTimeInterval(180)
            while Date() < deadline {
                if let st = try? url.resourceValues(forKeys: [.ubiquitousItemDownloadingStatusKey]),
                   st.ubiquitousItemDownloadingStatus == .current {
                    break
                }
                await MainActor.run { status = "这本书还在 iCloud，正在下载到手机…" }
                try await Task.sleep(nanoseconds: 500_000_000)
            }
            if let st = try? url.resourceValues(forKeys: [.ubiquitousItemDownloadingStatusKey]),
               st.ubiquitousItemDownloadingStatus != .current {
                throw NSError(domain: "BookTTS", code: 3, userInfo: [NSLocalizedDescriptionKey: "这本书还在 iCloud 里没下载到手机，App 没法读取。请先在「文件」App 里点文件旁的云朵图标等它下载完成（云朵消失），或把文件拷贝到「我的 iPhone」后再导入。"])
            }
        }

        await MainActor.run { status = "正在读取文件…" }
        var coordError: NSError?
        var result: Result<Data, Error>?
        NSFileCoordinator().coordinate(readingItemAt: url, options: [], error: &coordError) { tmpURL in
            result = Result { try Data(contentsOf: tmpURL) }
        }
        if let e = coordError { throw e }
        guard let r = result else {
            throw NSError(domain: "BookTTS", code: 4, userInfo: [NSLocalizedDescriptionKey: "读不到这个文件。如果它在 iCloud 里，请先下载到本机或拷贝到「我的 iPhone」后再试。"])
        }
        let data = try r.get()
        if data.isEmpty {
            throw NSError(domain: "BookTTS", code: 5, userInfo: [NSLocalizedDescriptionKey: "读到的文件是空的，可能还没下载完，请稍后再试。"])
        }
        await MainActor.run { status = "上传到电脑…" }
        return data
    }

    func start() {
        guard let cfg = servers.current() else {
            errorText = "请先在「电脑」页添加并选中一台电脑"
            return
        }
        running = true
        Task {
            do {
                let data = try await readPickedFile(fileURL)
                let client = TTSClient(config: cfg)
                let jid = try await client.uploadEpub(data: data, filename: fileURL.lastPathComponent)
                await MainActor.run { jobID = jid }
                var pollFails = 0
                while true {
                    try await Task.sleep(nanoseconds: 1_500_000_000)
                    let j: JobInfo
                    do {
                        j = try await client.job(id: jid)
                        pollFails = 0
                    } catch {
                        // 隧道偶尔抖一下，重试几次再报错
                        pollFails += 1
                        if pollFails >= 6 { throw error }
                        continue
                    }
                    await MainActor.run {
                        jobProgress = j
                        progress = min(1, max(0, (j.percent ?? 0) / 100.0))
                        if let done = j.done_chapters, let total = j.total_chapters, total > 0 {
                            status = "已完成 \(done)/\(total) 章" + (j.progress_text.map { " · \($0)" } ?? "")
                        } else if let pt = j.progress_text, !pt.isEmpty {
                            status = pt
                        }
                    }
                    if j.stage == "error" {
                        throw NSError(domain: "BookTTS", code: 2,
                                      userInfo: [NSLocalizedDescriptionKey: j.error ?? "生成失败"])
                    }
                    if j.stage == "done" {
                        await MainActor.run {
                            status = "下载有声书到本机…"
                            progress = 1
                        }
                        let tmp = try await client.downloadPack(id: j.pack_id ?? jid)
                        await MainActor.run {
                            do {
                                try library.importBookpack(from: tmp)
                                try? FileManager.default.removeItem(at: tmp)
                                doneTitle = j.title ?? fileURL.lastPathComponent
                                status = "已存入书架，可离线收听"
                                running = false
                                jobDone = true
                                if !showPlayer { onDone() }
                            } catch {
                                errorText = error.localizedDescription
                                running = false
                            }
                        }
                        return
                    }
                }
            } catch {
                await MainActor.run {
                    errorText = error.localizedDescription
                    running = false
                }
            }
        }
    }
}
