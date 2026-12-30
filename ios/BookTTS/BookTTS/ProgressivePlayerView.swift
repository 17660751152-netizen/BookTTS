import SwiftUI
import AVFoundation

/// 边生成边听播放器：轮询电脑端已合成好的章节，逐章下载到临时文件并顺序播放；
/// 没生成完的章节在电脑合成出来后自动接上。
final class ProgressivePlayer: ObservableObject {
    let config: ServerConfig
    let jobID: String

    @Published var chapters: [JobChapterInfo] = []
    @Published var totalChapters: Int = 0
    @Published var doneChapters: Int = 0
    @Published var currentIndex: Int? = nil
    @Published var isPlaying: Bool = false
    @Published var status: String = "正在连接电脑…"
    @Published var failure: String? = nil

    private let player = AVQueuePlayer()
    private var queue: [(item: AVPlayerItem, index: Int)] = []
    private var fetched = Set<Int>()
    private var wantPlaying = true
    private var tempDir: URL
    private var pollTask: Task<Void, Never>?
    private var monitorTask: Task<Void, Never>?

    init(config: ServerConfig, jobID: String) {
        self.config = config
        self.jobID = jobID
        tempDir = FileManager.default.temporaryDirectory.appendingPathComponent("prog-\(jobID)")
        try? FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
    }

    func start() {
        try? AVAudioSession.sharedInstance().setCategory(.playback, mode: .spokenAudio)
        try? AVAudioSession.sharedInstance().setActive(true)
        pollTask = Task { await pollLoop() }
        monitorTask = Task { await monitorLoop() }
    }

    func stop() {
        pollTask?.cancel()
        monitorTask?.cancel()
        player.pause()
        player.removeAllItems()
    }

    func toggle() {
        if player.timeControlStatus == .playing || wantPlaying {
            wantPlaying = false
            player.pause()
            isPlaying = false
        } else {
            wantPlaying = true
            player.play()
            isPlaying = true
        }
    }

    private func pollLoop() async {
        let client = TTSClient(config: config)
        var fails = 0
        while !Task.isCancelled {
            do {
                let info = try await client.jobChapters(id: jobID)
                fails = 0
                let done = info.done_chapters ?? info.chapters.count
                let total = info.total_chapters ?? 0
                await MainActor.run {
                    self.chapters = info.chapters
                    self.doneChapters = done
                    self.totalChapters = max(total, done)
                    if info.stage == "error" { self.failure = "电脑端合成失败，请回书架重新导入" }
                    if info.stage == "cancelled" { self.failure = "电脑端已取消这个任务" }
                    if self.currentIndex == nil && self.queue.isEmpty {
                        self.status = done > 0 ? "正在下载第 1 章…" : "等电脑生成第 1 章中，生成完会自动开始播放…"
                    }
                }
                for ch in info.chapters where !fetched.contains(ch.index) {
                    if Task.isCancelled { return }
                    do {
                        let data = try await client.chapterAudio(id: jobID, index: ch.index)
                        if data.isEmpty { continue }
                        let url = tempDir.appendingPathComponent(String(format: "c%04d.m4a", ch.index))
                        try data.write(to: url, options: .atomic)
                        fetched.insert(ch.index)
                        await MainActor.run { self.enqueue(url: url, index: ch.index) }
                    } catch {
                        // 单章下载失败，下一轮再试
                    }
                }
            } catch {
                fails += 1
                if fails >= 10 {
                    await MainActor.run { self.status = "连不上电脑：\(error.localizedDescription)" }
                }
            }
            try? await Task.sleep(nanoseconds: 2_000_000_000)
        }
    }

    private func enqueue(url: URL, index: Int) {
        let item = AVPlayerItem(url: url)
        queue.append((item, index))
        player.insert(item, after: nil)
        if player.currentItem == nil { player.play() }
        else if wantPlaying && player.timeControlStatus != .playing { player.play() }
    }

    private func monitorLoop() async {
        while !Task.isCancelled {
            await MainActor.run {
                if let cur = self.player.currentItem, let pair = self.queue.first(where: { $0.item === cur }) {
                    self.currentIndex = pair.index
                    self.isPlaying = self.player.timeControlStatus == .playing
                } else {
                    self.currentIndex = nil
                    self.isPlaying = false
                }
            }
            try? await Task.sleep(nanoseconds: 1_000_000_000)
        }
    }
}

struct ProgressivePlayerView: View {
    @StateObject private var ctl: ProgressivePlayer
    @Environment(\.dismiss) private var dismiss

    init(jobID: String, config: ServerConfig) {
        _ctl = StateObject(wrappedValue: ProgressivePlayer(config: config, jobID: jobID))
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 16) {
                Text("边生成边听").font(.headline)
                ProgressView(value: Double(ctl.doneChapters), total: Double(max(ctl.totalChapters, 1)))
                    .padding(.horizontal, 32)
                Text("已生成 \(ctl.doneChapters)/\(ctl.totalChapters) 章")
                    .font(.footnote).foregroundColor(.secondary)
                if let i = ctl.currentIndex {
                    VStack(spacing: 4) {
                        Text("正在播放第 \(i + 1) 章")
                            .font(.caption).foregroundColor(.secondary)
                        Text(ctl.chapters.first(where: { $0.index == i })?.title ?? "")
                            .font(.headline).multilineTextAlignment(.center)
                    }
                    .padding(.horizontal, 24)
                } else {
                    Text(ctl.status)
                        .font(.footnote).foregroundColor(.secondary)
                        .multilineTextAlignment(.center).padding(.horizontal, 24)
                }
                Button { ctl.toggle() } label: {
                    Image(systemName: ctl.isPlaying ? "pause.circle.fill" : "play.circle.fill")
                        .font(.system(size: 56))
                }
                if let f = ctl.failure {
                    Text(f).font(.footnote).foregroundColor(.red)
                }
                Spacer()
                Text("电脑每合成完一章，这里会自动播下一章；关闭本页后可在书架「正在生成」里继续查看进度和收听，整本生成完会出现在「电脑上的有声书」里，点下载即可离线听。")
                    .font(.caption).foregroundColor(.secondary)
                    .multilineTextAlignment(.center).padding(.horizontal, 24)
            }
            .padding(.top, 24)
            .navigationTitle("边生成边听")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭") { dismiss() }
                }
            }
            .onAppear { ctl.start() }
            .onDisappear { ctl.stop() }
        }
    }
}
