import SwiftUI
import AVFoundation
import MediaPlayer

enum ListenSource {
    case local(LocalBook)
    case job(jobID: String, config: ServerConfig)
}

struct ListenChapter: Identifiable {
    let index: Int
    var title: String
    var duration: Double?
    var generated: Bool
    var id: Int { index }
}

/// 统一听书播放器：本地离线书和电脑生成中的书共用。
/// 支持章节列表任意点播（未生成的章节灰色可提前点，生成后自动开播）、章节内拖动、倍速、定时关闭、记住上次进度、锁屏控制。
final class ListenPlayer: NSObject, ObservableObject {
    let source: ListenSource

    @Published var bookTitle: String = ""
    @Published var author: String = ""
    @Published var chapters: [ListenChapter] = []
    @Published var currentIndex: Int = 0
    @Published var currentTime: Double = 0
    @Published var duration: Double = 0
    @Published var isPlaying: Bool = false
    @Published var isLoading: Bool = false
    @Published var isWaitingForChapter: Bool = false
    @Published var rate: Float = 1.0
    @Published var status: String = ""
    @Published var failure: String? = nil
    @Published var doneChapters: Int = 0
    @Published var totalChapters: Int = 0
    @Published var sleepModeLabel: String? = nil
    @Published var sleepRemaining: TimeInterval? = nil

    static let rateOptions: [Float] = [1.0, 1.25, 1.5, 2.0]
    static let sleepMinuteOptions: [Int] = [10, 20, 30, 45, 60, 90]

    private let player = AVPlayer()
    private var timeObserver: Any?
    private var pollTask: Task<Void, Never>?
    private var sleepTimer: Timer?
    private var sleepDeadline: Date?
    private var sleepAtChapterEnd = false
    private var progressRestored = false
    private var wantAutoPlay = false
    private var lastSavedWholeSecond = -1
    private var lastChapterSignature = ""
    private var prefetching = Set<Int>()

    private var tempDir: URL {
        FileManager.default.temporaryDirectory.appendingPathComponent("listen-\(jobIDKey)")
    }
    private var jobIDKey: String {
        if case .job(let jid, _) = source { return jid }
        return "local"
    }
    private var jobConfig: ServerConfig? {
        if case .job(_, let cfg) = source { return cfg }
        return nil
    }
    private var progressKey: String {
        switch source {
        case .local(let b): return "listen.progress.local.\(b.id)"
        case .job(let jid, _): return "listen.progress.job.\(jid)"
        }
    }
    private var currentChapter: ListenChapter? {
        guard chapters.indices.contains(currentIndex) else { return nil }
        return chapters[currentIndex]
    }

    init(source: ListenSource) {
        self.source = source
        super.init()
        let saved = UserDefaults.standard.object(forKey: "listen.rate") as? Double
        self.rate = Float(saved ?? 1.0)
        configureAudio()
        setupRemoteCommands()
        addTimeObserver()
        NotificationCenter.default.addObserver(self, selector: #selector(itemDidEnd(_:)),
                                               name: .AVPlayerItemDidPlayToEndTime, object: nil)
        switch source {
        case .local(let book):
            self.bookTitle = book.manifest.title
            self.author = book.manifest.author ?? ""
            self.chapters = book.manifest.chapters.map {
                ListenChapter(index: $0.index, title: $0.title, duration: $0.duration, generated: true)
            }
            self.totalChapters = self.chapters.count
            self.doneChapters = self.chapters.count
        case .job:
            self.bookTitle = ""
            try? FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
        }
    }

    deinit {
        pollTask?.cancel()
        sleepTimer?.invalidate()
        if let ob = timeObserver { player.removeTimeObserver(ob) }
        NotificationCenter.default.removeObserver(self)
    }

    // MARK: - life cycle

    func start() {
        switch source {
        case .local:
            let (si, st) = savedProgress()
            let idx = min(max(si, 0), max(chapters.count - 1, 0))
            currentIndex = idx
            loadChapter(idx, autoplay: false, startAt: st)
        case .job:
            status = "正在连接电脑…"
            pollTask = Task { await pollJob() }
        }
    }

    func stop() {
        pollTask?.cancel()
        pollTask = nil
        saveProgress()
        if isPlaying { player.pause() }
        isPlaying = false
    }

    private func configureAudio() {
        let s = AVAudioSession.sharedInstance()
        try? s.setCategory(.playback, mode: .spokenAudio)
        try? s.setActive(true)
    }

    // MARK: - job polling

    private func pollJob() async {
        guard case .job(let jid, let cfg) = source else { return }
        let client = TTSClient(config: cfg)
        var fails = 0
        while !Task.isCancelled {
            do {
                let job = try await client.job(id: jid)
                let info = try await client.jobChapters(id: jid)
                fails = 0
                await MainActor.run { self.applyJob(job: job, info: info) }
            } catch {
                fails += 1
                if fails >= 6 {
                    await MainActor.run {
                        if self.chapters.isEmpty { self.failure = "连不上电脑：\(error.localizedDescription)" }
                    }
                }
            }
            try? await Task.sleep(nanoseconds: 1_500_000_000)
        }
    }

    private func applyJob(job: JobInfo, info: JobChaptersInfo) {
        if let t = job.title, !t.isEmpty {
            bookTitle = t
        } else if bookTitle.isEmpty {
            if let f = job.filename, !f.isEmpty {
                bookTitle = (f as NSString).deletingPathExtension
            } else if let f = info.filename, !f.isEmpty {
                bookTitle = (f as NSString).deletingPathExtension
            }
        }
        if let a = job.author, !a.isEmpty { author = a }

        let stage = info.stage ?? job.stage ?? ""
        if stage == "error" {
            failure = "电脑端合成失败" + (job.error.map { "：\($0)" } ?? "")
        } else if stage == "cancelled" {
            failure = "电脑端已取消这个任务"
        }

        var doneMap: [Int: JobChapterInfo] = [:]
        for ch in info.chapters {
            if ch.generated ?? true { doneMap[ch.index] = ch }
        }
        let titles = job.chapter_titles ?? []
        let total = max(job.total_chapters ?? 0, info.total_chapters ?? 0, info.chapters.count, titles.count)
        if total == 0 { return }
        var arr: [ListenChapter] = []
        arr.reserveCapacity(total)
        for i in 0..<total {
            let d = doneMap[i]
            let fallbackTitle: String
            if i < titles.count && !titles[i].isEmpty {
                fallbackTitle = titles[i]
            } else {
                fallbackTitle = "第 \(i + 1) 节"
            }
            let title = (d != nil && !(d?.title.isEmpty ?? true)) ? d!.title : fallbackTitle
            arr.append(ListenChapter(index: i, title: title, duration: d?.duration, generated: d != nil))
        }
        let sig = "\(arr.count)-\(arr.filter { $0.generated }.count)"
        if sig != lastChapterSignature || chapters.count != arr.count {
            // 只在章数和已生成数变化时整体替换，减少 SwiftUI 刷新的抖动
            chapters = arr
            lastChapterSignature = sig
        } else {
            // 更新章节标题/时长（如后生成的章节补齐了标题和时长）
            chapters = arr
        }
        totalChapters = total
        doneChapters = arr.filter { $0.generated }.count

        if !progressRestored {
            progressRestored = true
            let (si, st) = savedProgress()
            let idx = min(max(si, 0), max(chapters.count - 1, 0))
            currentIndex = idx
            if chapters.indices.contains(idx) && chapters[idx].generated {
                loadChapter(idx, autoplay: false, startAt: st)
            } else {
                isWaitingForChapter = true
                wantAutoPlay = false
                status = "第 \(idx + 1) 章还没生成，生成到会自动准备好"
            }
            return
        }
        if isWaitingForChapter && chapters.indices.contains(currentIndex) && chapters[currentIndex].generated {
            let idx = currentIndex
            isWaitingForChapter = false
            let auto = wantAutoPlay
            loadChapter(idx, autoplay: auto, startAt: currentTime, forceGeneratedCheck: false)
        }
        if let ch = currentChapter, duration <= 0, let d = ch.duration, d > 0 {
            duration = d
            updateNowPlaying()
        }
    }

    // MARK: - chapter loading

    /// 用户在章节列表点选章节
    func selectChapter(_ index: Int) {
        guard chapters.indices.contains(index) else { return }
        loadChapter(index, autoplay: true, startAt: 0)
    }

    private func loadChapter(_ index: Int, autoplay: Bool, startAt: Double, forceGeneratedCheck: Bool = true) {
        guard chapters.indices.contains(index) else { return }
        let ch = chapters[index]
        currentIndex = index
        currentTime = max(0, startAt)
        duration = ch.duration ?? 0
        status = ""
        if forceGeneratedCheck && !ch.generated {
            player.pause()
            isPlaying = false
            isWaitingForChapter = true
            wantAutoPlay = autoplay
            isLoading = false
            status = "电脑还没生成到第 \(index + 1) 章，生成到会自动开始播放"
            saveProgress()
            return
        }
        isWaitingForChapter = false
        wantAutoPlay = autoplay
        switch source {
        case .local(let book):
            let cur = chapters[index]
            guard let manifestCh = book.manifest.chapters.first(where: { $0.index == cur.index }) else {
                failure = "这本离线书缺少第 \(index + 1) 章"
                return
            }
            let url = book.dir.appendingPathComponent(manifestCh.audio)
            beginPlayback(url: url, index: index, autoplay: autoplay, startAt: startAt)
        case .job(let jid, let cfg):
            isLoading = true
            status = "正在下载第 \(index + 1) 章…"
            Task {
                let client = TTSClient(config: cfg)
                let url = await self.jobAudioURL(client: client, jobID: jid, index: index)
                await MainActor.run {
                    self.isLoading = false
                    if let url = url {
                        self.beginPlayback(url: url, index: index, autoplay: autoplay, startAt: startAt)
                    } else {
                        // 可能刚好还没写完，转为等待
                        self.isWaitingForChapter = true
                        self.wantAutoPlay = autoplay
                        self.status = "第 \(index + 1) 章还没准备好，生成到会自动播放"
                    }
                }
            }
        }
    }

    private func beginPlayback(url: URL, index: Int, autoplay: Bool, startAt: Double) {
        let item = AVPlayerItem(url: url)
        player.pause()
        player.replaceCurrentItem(with: item)
        let t = max(0, startAt)
        if t > 0 {
            player.seek(to: CMTime(seconds: t, preferredTimescale: 600),
                        toleranceBefore: .zero, toleranceAfter: .zero)
        }
        currentTime = t
        if let ch = currentChapter, let d = ch.duration, d > 0 { duration = d }
        lastSavedWholeSecond = Int(t)
        if autoplay {
            player.playImmediately(atRate: rate)
            isPlaying = true
        } else {
            isPlaying = false
        }
        updateNowPlaying()
        saveProgress()
        if case .job = source { prefetchNext(after: index) }
    }

    private func jobAudioURL(client: TTSClient, jobID: String, index: Int) async -> URL? {
        let url = tempDir.appendingPathComponent(String(format: "c%04d.m4a", index))
        if FileManager.default.fileExists(atPath: url.path),
           let sz = (try? Data(contentsOf: url))?.count, sz > 512 {
            return url
        }
        do {
            let data = try await client.chapterAudio(id: jobID, index: index)
            guard !data.isEmpty else { return nil }
            try? FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
            try data.write(to: url, options: .atomic)
            return url
        } catch {
            return nil
        }
    }

    /// 预取下一章（已生成的）到本地临时目录，切下一章时更快
    private func prefetchNext(after index: Int) {
        guard case .job(let jid, let cfg) = source else { return }
        let next = index + 1
        guard chapters.indices.contains(next), chapters[next].generated, !prefetching.contains(next) else { return }
        prefetching.insert(next)
        Task {
            let client = TTSClient(config: cfg)
            _ = await self.jobAudioURL(client: client, jobID: jid, index: next)
            await MainActor.run { self.prefetching.remove(next) }
        }
    }

    // MARK: - transport

    func toggle() {
        if isWaitingForChapter {
            wantAutoPlay = true
            status = "等待电脑生成第 \(currentIndex + 1) 章…"
            return
        }
        if isPlaying {
            pause()
        } else {
            if player.currentItem == nil && currentChapter?.generated == true {
                loadChapter(currentIndex, autoplay: true, startAt: currentTime)
            } else {
                player.playImmediately(atRate: rate)
                isPlaying = true
                updateNowPlaying()
            }
        }
    }

    func pause() {
        player.pause()
        isPlaying = false
        updateNowPlaying()
        saveProgress()
    }

    func nextChapter() {
        let n = currentIndex + 1
        guard n < chapters.count else {
            status = "已经是最后一章了"
            return
        }
        loadChapter(n, autoplay: true, startAt: 0)
    }

    func prevChapter() {
        if currentTime > 3 || currentIndex == 0 {
            seek(to: 0)
            return
        }
        loadChapter(currentIndex - 1, autoplay: true, startAt: 0)
    }

    func seek(to t: Double) {
        let maxT = max(duration, 0)
        let target = min(max(t, 0), maxT > 0 ? maxT : t)
        player.seek(to: CMTime(seconds: target, preferredTimescale: 600),
                    toleranceBefore: .zero, toleranceAfter: .zero)
        currentTime = target
        updateNowPlaying()
        saveProgress()
    }

    func setRate(_ r: Float) {
        rate = r
        UserDefaults.standard.set(Double(r), forKey: "listen.rate")
        if isPlaying {
            player.rate = r
        }
        updateNowPlaying()
    }

    @objc private func itemDidEnd(_ note: Notification) {
        DispatchQueue.main.async { [weak self] in
            guard let self = self else { return }
            guard let obj = note.object as? AVPlayerItem, obj === self.player.currentItem else { return }
            if self.sleepAtChapterEnd {
                self.clearSleep()
                self.pause()
                return
            }
            let n = self.currentIndex + 1
            if n < self.chapters.count {
                self.loadChapter(n, autoplay: true, startAt: 0)
            } else {
                self.isPlaying = false
                self.currentTime = self.duration
                self.status = "全书播放完毕"
                self.updateNowPlaying()
                self.saveProgress()
            }
        }
    }

    // MARK: - sleep timer

    func setSleep(minutes: Int) {
        clearSleep()
        sleepDeadline = Date().addingTimeInterval(Double(minutes) * 60)
        sleepRemaining = Double(minutes) * 60
        sleepModeLabel = "\(minutes) 分钟后关闭"
        sleepTimer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in
            guard let self = self, let dl = self.sleepDeadline else { return }
            let rem = dl.timeIntervalSinceNow
            if rem <= 0 {
                self.clearSleep()
                self.pause()
                self.status = "定时关闭：已暂停播放"
            } else {
                self.sleepRemaining = rem
                let m = Int(rem) / 60
                let s = Int(rem) % 60
                self.sleepModeLabel = String(format: "还剩 %d:%02d 自动暂停", m, s)
            }
        }
    }

    func setSleepEndOfChapter() {
        clearSleep()
        sleepAtChapterEnd = true
        sleepModeLabel = "本章播完后自动暂停"
    }

    func clearSleep() {
        sleepTimer?.invalidate()
        sleepTimer = nil
        sleepDeadline = nil
        sleepAtChapterEnd = false
        sleepRemaining = nil
        sleepModeLabel = nil
    }

    // MARK: - time observation / persistence

    private func addTimeObserver() {
        let ob = player.addPeriodicTimeObserver(forInterval: CMTime(seconds: 0.5, preferredTimescale: 600),
                                                queue: .main) { [weak self] t in
            guard let self = self else { return }
            let sec = t.seconds
            if sec.isFinite { self.currentTime = max(0, sec) }
            let itemDur = self.player.currentItem?.duration.seconds ?? 0
            if itemDur.isFinite && itemDur > 0 {
                self.duration = itemDur
            }
            if self.isPlaying {
                let whole = Int(self.currentTime)
                if whole != self.lastSavedWholeSecond && whole % 3 == 0 {
                    self.lastSavedWholeSecond = whole
                    self.saveProgress()
                }
            }
        }
        timeObserver = ob
    }

    func saveProgress() {
        guard !chapters.isEmpty else { return }
        let d = UserDefaults.standard
        d.set(currentIndex, forKey: progressKey + ".index")
        d.set(currentTime, forKey: progressKey + ".time")
    }

    private func savedProgress() -> (Int, Double) {
        let d = UserDefaults.standard
        return (d.integer(forKey: progressKey + ".index"), d.double(forKey: progressKey + ".time"))
    }

    // MARK: - remote commands / now playing

    private func setupRemoteCommands() {
        let cc = MPRemoteCommandCenter.shared()
        cc.playCommand.addTarget { [weak self] _ in
            guard let self = self else { return .commandFailed }
            if !self.isPlaying { self.toggle() }
            return .success
        }
        cc.pauseCommand.addTarget { [weak self] _ in
            guard let self = self else { return .commandFailed }
            if self.isPlaying { self.pause() }
            return .success
        }
        cc.togglePlayPauseCommand.addTarget { [weak self] _ in
            self?.toggle()
            return .success
        }
        cc.nextTrackCommand.addTarget { [weak self] _ in
            self?.nextChapter()
            return .success
        }
        cc.previousTrackCommand.addTarget { [weak self] _ in
            self?.prevChapter()
            return .success
        }
        cc.changePlaybackPositionCommand.addTarget { [weak self] event in
            guard let self = self, let e = event as? MPChangePlaybackPositionCommandEvent else {
                return .commandFailed
            }
            self.seek(to: e.positionTime)
            return .success
        }
    }

    func updateNowPlaying() {
        var info: [String: Any] = [:]
        info[MPMediaItemPropertyAlbumTitle] = bookTitle
        info[MPMediaItemPropertyTitle] = currentChapter?.title ?? bookTitle
        info[MPMediaItemPropertyArtist] = author.isEmpty ? "BookTTS" : author
        info[MPMediaItemPropertyPlaybackDuration] = duration
        info[MPNowPlayingInfoPropertyElapsedPlaybackTime] = currentTime
        info[MPNowPlayingInfoPropertyPlaybackRate] = isPlaying ? Double(rate) : 0.0
        MPNowPlayingInfoCenter.default().nowPlayingInfo = info
    }
}

// MARK: - View

struct ListenView: View {
    let source: ListenSource
    var onClose: (() -> Void)? = nil
    @StateObject private var player: ListenPlayer
    @State private var scrubValue: Double = 0
    @State private var isScrubbing = false

    init(source: ListenSource, onClose: (() -> Void)? = nil) {
        self.source = source
        self.onClose = onClose
        _player = StateObject(wrappedValue: ListenPlayer(source: source))
    }

    private var displayTitle: String {
        let t = player.bookTitle.trimmingCharacters(in: .whitespacesAndNewlines)
        return t.isEmpty ? "生成中的书" : t
    }

    private var progressBinding: Binding<Double> {
        Binding(get: { isScrubbing ? scrubValue : player.currentTime },
                set: { newVal in
                    scrubValue = newVal
                })
    }

    func fmt(_ t: Double) -> String {
        let ti = Int(max(0, t.isFinite ? t : 0))
        return String(format: "%d:%02d", ti / 60, ti % 60)
    }

    var body: some View {
        VStack(spacing: 0) {
            // 头部信息
            VStack(spacing: 6) {
                Text(displayTitle)
                    .font(.headline)
                    .lineLimit(2)
                    .multilineTextAlignment(.center)
                if !player.author.isEmpty {
                    Text(player.author).font(.caption).foregroundColor(.secondary)
                }
                Text("第 \(player.currentIndex + 1) 章 · \(player.currentChapterTitle)")
                    .font(.subheadline)
                    .lineLimit(1)
                    .foregroundColor(.secondary)
                if !player.status.isEmpty {
                    Text(player.status)
                        .font(.caption)
                        .foregroundColor(.secondary)
                        .multilineTextAlignment(.center)
                }
                if let f = player.failure {
                    Text(f).font(.caption).foregroundColor(.red)
                }
            }
            .padding(.horizontal, 16)
            .padding(.top, 10)

            // 进度条
            VStack(spacing: 4) {
                Slider(value: progressBinding,
                       in: 0...max(player.duration, 0.1),
                       onEditingChanged: { editing in
                           if editing {
                               isScrubbing = true
                               scrubValue = player.currentTime
                           } else {
                               player.seek(to: scrubValue)
                               isScrubbing = false
                           }
                       })
                    .padding(.horizontal, 20)
                HStack {
                    Text(fmt(isScrubbing ? scrubValue : player.currentTime))
                    Spacer()
                    Text(fmt(player.duration))
                }
                .font(.caption2.monospacedDigit())
                .foregroundColor(.secondary)
                .padding(.horizontal, 24)
            }
            .padding(.top, 8)

            // 播放控制
            HStack(spacing: 38) {
                Button { player.prevChapter() } label: {
                    Image(systemName: "backward.end.fill").font(.title2)
                }
                Button { player.toggle() } label: {
                    if player.isLoading {
                        ProgressView()
                    } else {
                        Image(systemName: player.isPlaying ? "pause.circle.fill" : "play.circle.fill")
                            .font(.system(size: 58))
                    }
                }
                Button { player.nextChapter() } label: {
                    Image(systemName: "forward.end.fill").font(.title2)
                }
            }
            .padding(.vertical, 8)

            // 倍速 / 定时关闭
            HStack(spacing: 12) {
                Menu {
                    ForEach(ListenPlayer.rateOptions, id: \.self) { r in
                        Button {
                            player.setRate(r)
                        } label: {
                            if abs(player.rate - r) < 0.001 {
                                Label(rateLabel(r), systemImage: "checkmark")
                            } else {
                                Text(rateLabel(r))
                            }
                        }
                    }
                } label: {
                    Text("倍速 \(rateLabel(player.rate))")
                        .font(.footnote)
                        .padding(.horizontal, 12).padding(.vertical, 6)
                        .background(Color.secondary.opacity(0.15))
                        .cornerRadius(14)
                }

                Menu {
                    ForEach(ListenPlayer.sleepMinuteOptions, id: \.self) { m in
                        Button("\(m) 分钟后关闭") { player.setSleep(minutes: m) }
                    }
                    Button("本章结束后关闭") { player.setSleepEndOfChapter() }
                    if player.sleepModeLabel != nil {
                        Divider()
                        Button("关闭定时", role: .destructive) { player.clearSleep() }
                    }
                } label: {
                    Text(player.sleepModeLabel ?? "定时关闭")
                        .font(.footnote)
                        .padding(.horizontal, 12).padding(.vertical, 6)
                        .background(Color.secondary.opacity(0.15))
                        .cornerRadius(14)
                }
            }
            .padding(.bottom, 8)

            Divider()

            // 章节列表
            HStack {
                Text("章节（已生成 \(player.doneChapters)/\(player.totalChapters)）")
                    .font(.caption)
                    .foregroundColor(.secondary)
                Spacer()
                Text("点任意章节可切换，灰色章节生成后自动播")
                    .font(.caption2)
                    .foregroundColor(.secondary)
            }
            .padding(.horizontal, 16).padding(.vertical, 6)

            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(spacing: 0) {
                        ForEach(player.chapters) { ch in
                            Button {
                                player.selectChapter(ch.index)
                            } label: {
                                HStack(spacing: 10) {
                                    if player.currentIndex == ch.index && player.isPlaying {
                                        Image(systemName: "waveform")
                                            .font(.caption)
                                            .foregroundColor(.accentColor)
                                            .frame(width: 18)
                                    } else if player.currentIndex == ch.index {
                                        Image(systemName: "speaker.wave.1")
                                            .font(.caption)
                                            .foregroundColor(.accentColor)
                                            .frame(width: 18)
                                    } else {
                                        Text("\(ch.index + 1)")
                                            .font(.caption.monospacedDigit())
                                            .foregroundColor(ch.generated ? .secondary : .secondary.opacity(0.5))
                                            .frame(width: 18, alignment: .trailing)
                                    }
                                    Text(ch.title)
                                        .font(.subheadline)
                                        .lineLimit(1)
                                        .foregroundColor(ch.generated
                                                         ? (player.currentIndex == ch.index ? .accentColor : .primary)
                                                         : .secondary.opacity(0.45))
                                    Spacer()
                                    if ch.generated {
                                        if let d = ch.duration, d > 0 {
                                            Text(fmt(d))
                                                .font(.caption2.monospacedDigit())
                                                .foregroundColor(.secondary)
                                        }
                                    } else {
                                        Text("生成中…")
                                            .font(.caption2)
                                            .foregroundColor(.secondary.opacity(0.6))
                                    }
                                }
                                .padding(.horizontal, 16)
                                .padding(.vertical, 10)
                                .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .id(ch.index)
                            Divider().padding(.leading, 44)
                        }
                    }
                }
                .onChange(of: player.currentIndex) { newValue in
                    withAnimation { proxy.scrollTo(newValue, anchor: .center) }
                }
            }
        }
        .navigationTitle("听书")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            if let onClose = onClose {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭") { onClose() }
                }
            }
        }
        .onAppear { player.start() }
        .onDisappear { player.stop() }
    }

    func rateLabel(_ r: Float) -> String {
        if abs(r - r.rounded()) < 0.001 {
            return "\(Int(r.rounded()))x"
        }
        return String(format: "%.2gx", r)
    }
}

extension ListenPlayer {
    var currentChapterTitle: String {
        guard chapters.indices.contains(currentIndex) else { return "" }
        return chapters[currentIndex].title
    }
}
