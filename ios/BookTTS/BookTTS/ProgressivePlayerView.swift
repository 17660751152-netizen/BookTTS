import SwiftUI
import AVFoundation

/// 边生成边听播放器：轮询电脑端已合成好的章节，逐章下载到临时文件并顺序播放；
/// 没生成完的章节在电脑合成出来后自动接上。支持点章节列表跳到任意已生成章节。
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
    @Published var jumpTarget: Int? = nil

    private let player = AVQueuePlayer()
    private var queue: [(item: AVPlayerItem, index: Int)] = []
    private var fetched = Set<Int>()
    private var localFiles: [Int: URL] = [:]
    /// 用户点选的起始章节，小于它的章节不再自动加入播放队列
    private var startIndex = 0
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

    /// 跳到指定章节开始播放（从该章及其后面的章节顺播）
    func jump(to index: Int) {
        startIndex = index
        jumpTarget = index
        player.pause()
        player.removeAllItems()
        queue = []
        currentIndex = nil
        wantPlaying = true
        let keys = localFiles.keys.filter { $0 >= index }.sorted()
        if keys.isEmpty {
            status = "正在下载第 \(index + 1) 章…"
        } else {
            for k in keys {
                if let u = localFiles[k] { enqueue(url: u, index: k) }
            }
            jumpTarget = nil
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
                    if self.currentIndex == nil && self.queue.isEmpty && self.jumpTarget == nil {
                        self.status = done > 0 ? "正在下载第 \(self.startIndex + 1) 章…" : "等电脑生成第 1 章中，生成完会自动开始播放…"
                    }
                }
                let minIdx = await MainActor.run { self.startIndex }
                let fetchedNow = await MainActor.run { self.fetched }
                let target = await MainActor.run { self.jumpTarget }
                let pending = info.chapters.filter { !fetchedNow.contains($0.index) && $0.index >= minIdx }
                var ordered = pending
                if let t = target, let first = pending.first(where: { $0.index == t }) {
                    ordered = [first] + pending.filter { $0.index != t }
                } else if target != nil {
                    // 目标章节此时还未生成完，按顺序等后面的章节；等它出现时会被优先下载
                }
                for ch in ordered {
                    if Task.isCancelled { return }
                    do {
                        let data = try await client.chapterAudio(id: jobID, index: ch.index)
                        if data.isEmpty { continue }
                        let url = tempDir.appendingPathComponent(String(format: "c%04d.m4a", ch.index))
                        try data.write(to: url, options: .atomic)
                        await MainActor.run {
                            self.fetched.insert(ch.index)
                            self.localFiles[ch.index] = url
                            if ch.index >= self.startIndex {
                                self.enqueue(url: url, index: ch.index)
                                if self.jumpTarget == ch.index { self.jumpTarget = nil }
                            }
                        }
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
        // 避免重复入队
        if queue.contains(where: { $0.index == index }) { return }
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
            VStack(spacing: 12) {
                VStack(spacing: 8) {
                    ProgressView(value: Double(ctl.doneChapters), total: Double(max(ctl.totalChapters, 1)))
                        .padding(.horizontal, 32)
                    Text("已生成 \(ctl.doneChapters)/\(ctl.totalChapters) 章 · 点下面任意章节可跳到那一章听")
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
                            .font(.system(size: 48))
                    }
                    if let f = ctl.failure {
                        Text(f).font(.footnote).foregroundColor(.red)
                    }
                }
                .padding(.top, 12)

                Divider()

                if ctl.chapters.isEmpty {
                    Spacer()
                    Text("电脑还在生成第 1 章，生成完会自动出现在这里…")
                        .font(.footnote).foregroundColor(.secondary)
                        .multilineTextAlignment(.center).padding(.horizontal, 24)
                    Spacer()
                } else {
                    ScrollViewReader { proxy in
                        ScrollView {
                            LazyVStack(spacing: 0) {
                                ForEach(ctl.chapters) { ch in
                                    Button {
                                        ctl.jump(to: ch.index)
                                    } label: {
                                        HStack(spacing: 10) {
                                            Text("\(ch.index + 1)")
                                                .font(.caption.monospacedDigit())
                                                .foregroundColor(.secondary)
                                                .frame(width: 30, alignment: .trailing)
                                            Text(ch.title.isEmpty ? "第 \(ch.index + 1) 节" : ch.title)
                                                .font(.subheadline)
                                                .lineLimit(1)
                                                .foregroundColor(ctl.currentIndex == ch.index ? .accentColor : .primary)
                                            Spacer()
                                            if let d = ch.duration, d > 0 {
                                                Text(String(format: "%d:%02d", Int(d) / 60, Int(d) % 60))
                                                    .font(.caption.monospacedDigit())
                                                    .foregroundColor(.secondary)
                                            }
                                            if ctl.currentIndex == ch.index {
                                                Image(systemName: "waveform")
                                                    .foregroundColor(.accentColor)
                                            }
                                        }
                                        .padding(.horizontal, 16)
                                        .padding(.vertical, 10)
                                        .contentShape(Rectangle())
                                    }
                                    .buttonStyle(.plain)
                                    .id(ch.index)
                                    Divider().padding(.leading, 56)
                                }
                            }
                        }
                        .onChange(of: ctl.currentIndex) { newValue in
                            if let i = newValue {
                                withAnimation { proxy.scrollTo(i, anchor: .center) }
                            }
                        }
                    }
                }

                Text("电脑每合成完一章会自动接在后面；整本生成完会出现在书架「电脑上的有声书」里，点下载即可离线听。")
                    .font(.caption2).foregroundColor(.secondary)
                    .multilineTextAlignment(.center).padding(.horizontal, 16).padding(.bottom, 8)
            }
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
