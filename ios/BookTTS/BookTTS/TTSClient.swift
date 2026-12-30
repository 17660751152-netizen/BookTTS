import Foundation

struct ServerInfo: Codable {
    var ready: Bool?
    var loading: Bool?
    var error: String?
    var voices: [String]?
    var languages: [String]?
    var sample_rate: Int?
    var lan_ip: String?
    var port: Int?
}

struct JobInfo: Codable, Identifiable {
    var job_id: String?
    var stage: String?
    var percent: Double?
    var progress_text: String?
    var title: String?
    var filename: String?
    var author: String?
    var size: Int64?
    var duration: Double?
    var error: String?
    var done_chapters: Int?
    var total_chapters: Int?
    var eta_seconds: Double?
    var pack_id: String?
    var chapter_titles: [String]?
    var id: String { job_id ?? "" }
}

struct JobChapterInfo: Codable, Identifiable {
    var index: Int
    var title: String
    var duration: Double?
    var generated: Bool?
    var id: Int { index }
}

struct JobChaptersInfo: Codable {
    var job_id: String?
    var stage: String?
    var filename: String?
    var title: String?
    var total_chapters: Int?
    var done_chapters: Int?
    var chapters: [JobChapterInfo]
}

struct PackInfo: Codable, Identifiable {
    var id: String
    var title: String
    var author: String?
    var size: Int64?
    var duration: Double?
    var created_at: String?
    var voice: String?
}

struct TTSClient {
    let config: ServerConfig

    var baseURL: URL {
        URL(string: "http://\(config.host):\(config.port)") ?? URL(string: "http://127.0.0.1")!
    }

    private func req(_ path: String, method: String = "GET") -> URLRequest {
        var url = baseURL
        for comp in path.split(separator: "/") {
            url = url.appendingPathComponent(String(comp))
        }
        var r = URLRequest(url: url)
        r.httpMethod = method
        r.setValue("Bearer \(config.token)", forHTTPHeaderField: "Authorization")
        return r
    }

    private func check(_ data: Data, _ resp: URLResponse) throws {
        guard let http = resp as? HTTPURLResponse else {
            throw NSError(domain: "BookTTS", code: -1, userInfo: [NSLocalizedDescriptionKey: "服务器无响应"])
        }
        guard (200..<300).contains(http.statusCode) else {
            let msg = String(data: data, encoding: .utf8) ?? ""
            throw NSError(domain: "BookTTS", code: http.statusCode,
                          userInfo: [NSLocalizedDescriptionKey: "HTTP \(http.statusCode): \(msg.prefix(200))"])
        }
    }

    func info() async throws -> ServerInfo {
        var r = req("/v1/info")
        r.timeoutInterval = 10
        let (d, resp) = try await URLSession.shared.data(for: r)
        try check(d, resp)
        return try JSONDecoder().decode(ServerInfo.self, from: d)
    }

    func synthesize(text: String, voice: String) async throws -> Data {
        var r = req("/v1/audio/speech", method: "POST")
        r.timeoutInterval = 240
        r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let body: [String: Any] = ["input": text, "voice": voice, "language": "Chinese",
                                   "format": "m4a", "bitrate": "64k"]
        r.httpBody = try JSONSerialization.data(withJSONObject: body)
        let (d, resp) = try await URLSession.shared.data(for: r)
        try check(d, resp)
        return d
    }

    /// 一次请求多段文本，服务器批处理合成，返回每段的音频（m4a）
    func synthesizeBatch(texts: [String], voice: String) async throws -> [Data] {
        var r = req("/v1/audio/speech/batch", method: "POST")
        r.timeoutInterval = 600
        r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let body: [String: Any] = ["inputs": texts, "voice": voice, "language": "Chinese",
                                   "format": "m4a", "bitrate": "64k"]
        r.httpBody = try JSONSerialization.data(withJSONObject: body)
        let (d, resp) = try await URLSession.shared.data(for: r)
        try check(d, resp)
        struct Item: Codable {
            var audio: String
            var duration: Double?
            var text: String?
        }
        struct R: Codable { var items: [Item] }
        let parsed = try JSONDecoder().decode(R.self, from: d)
        return parsed.items.map { Data(base64Encoded: $0.audio) ?? Data() }
    }

    func uploadEpub(data: Data, filename: String, voice: String = "vivian") async throws -> String {
        var r = req("/v1/bookpack/build", method: "POST")
        r.timeoutInterval = 300
        let boundary = "----BookTTS\(UUID().uuidString)"
        r.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        var body = Data()
        func appendField(_ name: String, _ value: String) {
            let s = "--\(boundary)\r\nContent-Disposition: form-data; name=\"\(name)\"\r\n\r\n\(value)\r\n"
            body.append(s.data(using: .utf8)!)
        }
        appendField("voice", voice)
        appendField("language", "Chinese")
        let header = "--\(boundary)\r\nContent-Disposition: form-data; name=\"file\"; filename=\"\(filename)\"\r\nContent-Type: application/epub+zip\r\n\r\n"
        body.append(header.data(using: .utf8)!)
        body.append(data)
        body.append("\r\n--\(boundary)--\r\n".data(using: .utf8)!)
        let (d, resp) = try await URLSession.shared.upload(for: r, from: body)
        try check(d, resp)
        struct R: Codable { var job_id: String }
        return try JSONDecoder().decode(R.self, from: d).job_id
    }

    /// 电脑端所有生成任务（含正在生成和已完成的）
    func jobs() async throws -> [JobInfo] {
        var r = req("/v1/bookpack/jobs")
        r.timeoutInterval = 10
        let (d, resp) = try await URLSession.shared.data(for: r)
        try check(d, resp)
        struct R: Codable { var jobs: [JobInfo] }
        return try JSONDecoder().decode(R.self, from: d).jobs
    }

    func job(id: String) async throws -> JobInfo {
        var r = req("/v1/bookpack/jobs/\(id)")
        r.timeoutInterval = 15
        let (d, resp) = try await URLSession.shared.data(for: r)
        try check(d, resp)
        return try JSONDecoder().decode(JobInfo.self, from: d)
    }

    /// 取消电脑上正在生成的任务
    func cancelJob(id: String) async throws {
        var r = req("/v1/bookpack/jobs/\(id)/cancel", method: "POST")
        r.timeoutInterval = 12
        let (d, resp) = try await URLSession.shared.data(for: r)
        try check(d, resp)
    }

    /// 边生成边听：已生成完毕的章节列表
    func jobChapters(id: String) async throws -> JobChaptersInfo {
        var r = req("/v1/bookpack/jobs/\(id)/chapters")
        r.timeoutInterval = 12
        let (d, resp) = try await URLSession.shared.data(for: r)
        try check(d, resp)
        return try JSONDecoder().decode(JobChaptersInfo.self, from: d)
    }

    /// 边生成边听：下载某一章已生成的 m4a
    func chapterAudio(id: String, index: Int) async throws -> Data {
        var r = req("/v1/bookpack/jobs/\(id)/chapters/\(index)/audio")
        r.timeoutInterval = 120
        let (d, resp) = try await URLSession.shared.data(for: r)
        try check(d, resp)
        return d
    }

    func packs() async throws -> [PackInfo] {
        var r = req("/v1/bookpack/list")
        r.timeoutInterval = 10
        let (d, resp) = try await URLSession.shared.data(for: r)
        try check(d, resp)
        struct R: Codable { var packs: [PackInfo] }
        return try JSONDecoder().decode(R.self, from: d).packs
    }

    func downloadPack(id: String) async throws -> URL {
        var r = req("/v1/bookpack/download/\(id)")
        r.timeoutInterval = 3600
        let (tmp, resp) = try await URLSession.shared.download(for: r)
        if let http = resp as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
            throw NSError(domain: "BookTTS", code: http.statusCode,
                          userInfo: [NSLocalizedDescriptionKey: "下载失败 HTTP \(http.statusCode)"])
        }
        let dest = FileManager.default.temporaryDirectory
            .appendingPathComponent("\(id)-\(UUID().uuidString).bookpack")
        try? FileManager.default.removeItem(at: dest)
        try FileManager.default.moveItem(at: tmp, to: dest)
        return dest
    }
}
