import Foundation
import AVFoundation
import MediaPlayer
import Combine
import CryptoKit

enum PlayMode {
    case offline
    case live
}

final class BookPlayer: NSObject, ObservableObject, AVAudioPlayerDelegate {
    @Published var isPlaying = false
    @Published var isLoading = false
    @Published var chapterIndex: Int
    @Published var currentText: String = ""
    @Published var progress: Double = 0
    @Published var statusText: String = ""
    @Published var mode: PlayMode = .offline
    @Published var isFinished = false

    let book: LocalBook
    let library: LibraryStore
    var serverConfig: ServerConfig?

    private var timeline: Timeline?
    private var audioPlayer: AVAudioPlayer?
    private var timer: Timer?
    private var finishCont: CheckedContinuation<Void, Never>?
    private var liveTask: Task<Void, Never>?
    private var liveCacheDir: URL
    private var lastSegIndex = -1

    /// 实时朗读每批合成的段落数（服务器单次批处理 8 句时 RTF≈0.55）
    private let liveBatchSize = 8

    init(book: LocalBook, library: LibraryStore, chapter: Int) {
        self.book = book
        self.library = library
        self.chapterIndex = chapter
        self.serverConfig = ServerStore.shared.current()
        let c = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("LiveTTS", isDirectory: true)
        self.liveCacheDir = c
        super.init()
        try? FileManager.default.createDirectory(at: c, withIntermediateDirectories: true)
        setupRemoteCommands()
    }

    // MARK: - 离线模式

    func startOffline() {
        stop()
        mode = .offline
        loadOfflineChapter(chapterIndex, autoplay: true)
    }

    private func loadOfflineChapter(_ i: Int, autoplay: Bool) {
        let chapters = book.manifest.chapters
        guard i >= 0 && i < chapters.count else {
            isFinished = true
            return
        }
        chapterIndex = i
        let ch = chapters[i]
        timeline = library.loadTimeline(book, ch)
        lastSegIndex = -1
        let url = library.audioURL(book, ch)
        do {
            let p = try AVAudioPlayer(contentsOf: url)
            p.delegate = self
            p.prepareToPlay()
            audioPlayer = p
            progress = 0
            currentText = timeline?.segments.first?.text ?? ch.paragraphs?.first ?? ch.title
            statusText = "第 \(i + 1)/\(chapters.count) 章 · \(ch.title)"
            if autoplay { play() }
        } catch {
            statusText = "播放失败：\(error.localizedDescription)"
        }
    }

    func play() {
        audioPlayer?.play()
        isPlaying = true
        startTimer()
        updateNowPlaying()
    }

    func pause() {
        audioPlayer?.pause()
        isPlaying = false
        stopTimer()
        updateNowPlaying()
    }

    func toggle() {
        if mode == .live {
            toggleLive()
        } else {
            if isPlaying { pause() } else { play() }
        }
    }

    private func startTimer() {
        stopTimer()
        timer = Timer.scheduledTimer(withTimeInterval: 0.25, repeats: true) { [weak self] _ in
            self?.tick()
        }
    }

    private func stopTimer() {
        timer?.invalidate()
        timer = nil
    }

    private func tick() {
        guard mode == .offline, let p = audioPlayer else { return }
        if p.duration > 0 { progress = min(1, max(0, p.currentTime / p.duration)) }
        if let segs = timeline?.segments, !segs.isEmpty {
            let t = p.currentTime
            var idx = 0
            for (i, s) in segs.enumerated() {
                if s.start <= t { idx = i } else { break }
            }
            if idx != lastSegIndex {
                lastSegIndex = idx
                currentText = segs[idx].text
            }
        }
    }

    // MARK: - 实时朗读模式（局域网：每次批处理 8 段，边播边预取下一批）

    func startLive() {
        stop()
        mode = .live
        serverConfig = ServerStore.shared.current()
        liveTask = Task { await runLive() }
    }

    private func runLive() async {
        guard let server = serverConfig else {
            await MainActor.run { self.statusText = "请先在「电脑」页添加并选中一台电脑" }
            return
        }
        let client = TTSClient(config: server)
        let chapters = book.manifest.chapters
        var ci = chapterIndex
        while ci < chapters.count {
            if Task.isCancelled { return }
            let ch = chapters[ci]
            await MainActor.run {
                self.chapterIndex = ci
                self.statusText = "第 \(ci + 1)/\(chapters.count) 章 · \(ch.title)（实时朗读）"
            }
            let tl = library.loadTimeline(book, ch)
            var paras: [String] = []
            if let p = tl?.paragraphs, !p.isEmpty { paras = p }
            else if let s = tl?.segments, !s.isEmpty { paras = s.map { $0.text } }
            else if let p = ch.paragraphs, !p.isEmpty { paras = p }
            else { paras = [ch.title] }
            let voice = book.manifest.voice ?? "vivian"

            var fetchNext = 0
            var buffer: [(para: String, data: Data)] = []
            var producer: Task<[(para: String, data: Data)], Error>? = nil
            var played = 0

            while played < paras.count {
                if Task.isCancelled { return }
                // 缓冲不足 2 段且还有没取的段落 → 后台发起下一批合成
                if buffer.count < 2 && fetchNext < paras.count && producer == nil {
                    let start = fetchNext
                    let end = min(start + liveBatchSize, paras.count)
                    fetchNext = end
                    let texts = Array(paras[start..<end])
                    producer = Task {
                        try await self.fetchBatchCached(client: client, texts: texts, voice: voice)
                    }
                }
                if buffer.isEmpty {
                    guard let prod = producer else { break }
                    await MainActor.run {
                        self.isLoading = true
                        self.statusText = "电脑合成中（已请求到第 \(fetchNext)/\(paras.count) 段）…"
                    }
                    do {
                        let items = try await prod.value
                        producer = nil
                        buffer.append(contentsOf: items)
                        await MainActor.run { self.isLoading = false }
                    } catch {
                        producer = nil
                        await MainActor.run {
                            self.isLoading = false
                            self.statusText = "合成失败：\(error.localizedDescription)"
                        }
                        return
                    }
                }
                if Task.isCancelled { return }
                let item = buffer.removeFirst()
                await MainActor.run {
                    self.currentText = item.para
                    self.progress = Double(played) / Double(max(paras.count, 1))
                }
                do {
                    let p = try AVAudioPlayer(data: item.data)
                    p.delegate = self
                    p.prepareToPlay()
                    await MainActor.run {
                        self.audioPlayer = p
                        p.play()
                        self.isPlaying = true
                        self.updateNowPlaying()
                    }
                    await waitForFinish()
                } catch {
                    await MainActor.run {
                        self.statusText = "播放失败：\(error.localizedDescription)"
                    }
                    return
                }
                played += 1
            }
            producer?.cancel()
            producer = nil
            ci += 1
        }
        await MainActor.run {
            self.statusText = "全书播放完毕"
            self.isFinished = true
            self.progress = 1
        }
    }

    /// 一批文本：先查本机缓存，缺的合并成一次 /v1/audio/speech/batch 请求，返回顺序与输入一致
    private func fetchBatchCached(client: TTSClient, texts: [String], voice: String) async throws -> [(para: String, data: Data)] {
        var res = [Data?](repeating: nil, count: texts.count)
        var missingIdx: [Int] = []
        var missingTexts: [String] = []
        for (i, t) in texts.enumerated() {
            let url = cacheURL(text: t, voice: voice)
            if let d = try? Data(contentsOf: url), d.count > 100 {
                res[i] = d
            } else {
                missingIdx.append(i)
                missingTexts.append(t)
            }
        }
        if !missingTexts.isEmpty {
            let audios = try await client.synthesizeBatch(texts: missingTexts, voice: voice)
            for (k, i) in missingIdx.enumerated() where k < audios.count {
                res[i] = audios[k]
                let url = cacheURL(text: texts[i], voice: voice)
                try? audios[k].write(to: url, options: .atomic)
            }
        }
        var out: [(para: String, data: Data)] = []
        for (i, t) in texts.enumerated() {
            if let d = res[i] { out.append((para: t, data: d)) }
        }
        return out
    }

    private func waitForFinish() async {
        await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
            self.finishCont = cont
        }
    }

    private func cacheURL(text: String, voice: String) -> URL {
        let digest = SHA256.hash(data: Data((voice + "|" + text).utf8))
        let hex = digest.map { String(format: "%02x", $0) }.joined()
        return liveCacheDir.appendingPathComponent(hex + ".m4a")
    }

    private func toggleLive() {
        guard let p = audioPlayer else { return }
        if isPlaying {
            p.pause()
            isPlaying = false
        } else {
            p.play()
            isPlaying = true
        }
        updateNowPlaying()
    }

    // MARK: - 章节切换 / 停止

    func nextChapter() {
        let n = chapterIndex + 1
        guard n < book.manifest.chapters.count else { return }
        if mode == .offline {
            loadOfflineChapter(n, autoplay: true)
        } else {
            switchLiveChapter(n)
        }
    }

    func prevChapter() {
        let n = max(0, chapterIndex - 1)
        if mode == .offline {
            if n != chapterIndex || (audioPlayer?.currentTime ?? 0) > 3 {
                loadOfflineChapter(n, autoplay: true)
            }
        } else if n != chapterIndex {
            switchLiveChapter(n)
        }
    }

    private func switchLiveChapter(_ n: Int) {
        liveTask?.cancel()
        liveTask = nil
        audioPlayer?.stop()
        audioPlayer = nil
        if let c = finishCont {
            finishCont = nil
            c.resume()
        }
        chapterIndex = n
        isFinished = false
        liveTask = Task { await runLive() }
    }

    func stop() {
        liveTask?.cancel()
        liveTask = nil
        audioPlayer?.stop()
        audioPlayer = nil
        if let c = finishCont {
            finishCont = nil
            c.resume()
        }
        stopTimer()
        isPlaying = false
        isLoading = false
    }

    // MARK: - AVAudioPlayerDelegate

    func audioPlayerDidFinishPlaying(_ player: AVAudioPlayer, successfully flag: Bool) {
        DispatchQueue.main.async { [weak self] in
            guard let self = self else { return }
            self.isPlaying = false
            if self.mode == .live {
                if let c = self.finishCont {
                    self.finishCont = nil
                    c.resume()
                }
            } else {
                self.stopTimer()
                let next = self.chapterIndex + 1
                if next < self.book.manifest.chapters.count {
                    self.loadOfflineChapter(next, autoplay: true)
                } else {
                    self.isFinished = true
                    self.statusText = "全书播放完毕"
                    self.progress = 1
                    self.updateNowPlaying()
                }
            }
        }
    }

    // MARK: - 锁屏控制 / Now Playing

    private func updateNowPlaying() {
        var info: [String: Any] = [:]
        info[MPMediaItemPropertyTitle] = book.manifest.title
        info[MPMediaItemPropertyArtist] = book.manifest.author ?? "BookTTS"
        if chapterIndex < book.manifest.chapters.count {
            info[MPMediaItemPropertyAlbumTitle] = book.manifest.chapters[chapterIndex].title
        }
        info[MPNowPlayingInfoPropertyPlaybackRate] = isPlaying ? 1.0 : 0.0
        if mode == .offline, let p = audioPlayer, p.duration > 0 {
            info[MPMediaItemPropertyPlaybackDuration] = p.duration
            info[MPNowPlayingInfoPropertyElapsedPlaybackTime] = p.currentTime
        }
        MPNowPlayingInfoCenter.default().nowPlayingInfo = info
    }

    private func setupRemoteCommands() {
        let cc = MPRemoteCommandCenter.shared()
        cc.playCommand.addTarget { [weak self] _ in
            guard let self = self else { return .commandFailed }
            if !self.isPlaying { self.toggle() }
            return .success
        }
        cc.pauseCommand.addTarget { [weak self] _ in
            guard let self = self else { return .commandFailed }
            if self.isPlaying { self.toggle() }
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
    }
}
