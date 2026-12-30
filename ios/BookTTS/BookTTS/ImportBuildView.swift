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
        }
    }

    func start() {
        guard let cfg = servers.current() else {
            errorText = "请先在「电脑」页添加并选中一台电脑"
            return
        }
        running = true
        Task {
            do {
                let scoped = fileURL.startAccessingSecurityScopedResource()
                defer { if scoped { fileURL.stopAccessingSecurityScopedResource() } }
                let data = try Data(contentsOf: fileURL)
                let client = TTSClient(config: cfg)
                let jobID = try await client.uploadEpub(data: data, filename: fileURL.lastPathComponent)
                while true {
                    try await Task.sleep(nanoseconds: 1_500_000_000)
                    let j = try await client.job(id: jobID)
                    await MainActor.run {
                        progress = min(1, max(0, (j.percent ?? 0) / 100.0))
                        if let pt = j.progress_text, !pt.isEmpty { status = pt }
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
                        let tmp = try await client.downloadPack(id: j.pack_id ?? jobID)
                        await MainActor.run {
                            do {
                                try library.importBookpack(from: tmp)
                                try? FileManager.default.removeItem(at: tmp)
                                doneTitle = j.title ?? fileURL.lastPathComponent
                                status = "已存入书架，可离线收听"
                                running = false
                                onDone()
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
