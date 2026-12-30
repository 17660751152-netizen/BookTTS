import SwiftUI

struct ServerView: View {
    @EnvironmentObject var servers: ServerStore
    @StateObject private var disco = BonjourDiscovery()
    @State private var host = ""
    @State private var port = "8000"
    @State private var token = ""
    @State private var name = ""
    @State private var testMessage = ""
    @State private var testing = false

    var body: some View {
        NavigationStack {
            Form {
                Section("已保存的电脑") {
                    if servers.servers.isEmpty {
                        Text("尚未添加").foregroundColor(.secondary)
                    }
                    ForEach(servers.servers) { s in
                        HStack {
                            VStack(alignment: .leading) {
                                Text(s.name).font(.headline)
                                Text("\(s.host):\(s.port)").font(.caption).foregroundColor(.secondary)
                            }
                            Spacer()
                            if servers.selectedID == s.id {
                                Image(systemName: "checkmark.circle.fill")
                                    .foregroundColor(.accentColor)
                            }
                        }
                        .contentShape(Rectangle())
                        .onTapGesture { servers.select(s) }
                    }
                    .onDelete { idx in
                        idx.map { servers.servers[$0] }.forEach { servers.remove($0) }
                    }
                }

                Section("附近发现的电脑（同一 Wi-Fi）") {
                    if disco.searching {
                        HStack {
                            ProgressView()
                            Text("搜索中…").foregroundColor(.secondary)
                        }
                    }
                    ForEach(disco.found) { s in
                        Button {
                            host = s.host
                            port = String(s.port)
                            name = s.name
                        } label: {
                            HStack {
                                Text(s.name).foregroundColor(.primary)
                                Spacer()
                                Text("\(s.host):\(s.port)")
                                    .font(.caption)
                                    .foregroundColor(.secondary)
                            }
                        }
                    }
                    Button(disco.searching ? "重新搜索" : "搜索") { disco.start() }
                }

                Section("手动添加 / 配对") {
                    TextField("名称（可选）", text: $name)
                    TextField("电脑 IP 或主机名", text: $host)
                        .autocapitalization(.none)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                    TextField("端口", text: $port)
                        .keyboardType(.numberPad)
                    TextField("令牌 token（电脑 /pair 页面可查看）", text: $token)
                        .autocapitalization(.none)
                        .autocorrectionDisabled()
                    Button("保存并测试连接") { saveAndTest() }
                        .disabled(host.isEmpty || token.isEmpty || testing)
                    if testing { ProgressView() }
                    if !testMessage.isEmpty {
                        Text(testMessage).font(.footnote).foregroundColor(.secondary)
                    }
                }
            }
            .navigationTitle("电脑")
            .onAppear { disco.start() }
            .onDisappear { disco.stop() }
        }
    }

    func saveAndTest() {
        guard let p = Int(port) else {
            testMessage = "端口无效"
            return
        }
        let h = host.trimmingCharacters(in: .whitespacesAndNewlines)
        let cfg = ServerConfig(host: h, port: p,
                               token: token.trimmingCharacters(in: .whitespacesAndNewlines),
                               name: name.isEmpty ? h : name)
        servers.add(cfg)
        testing = true
        testMessage = ""
        Task {
            do {
                let info = try await TTSClient(config: cfg).info()
                await MainActor.run {
                    testing = false
                    let ready = info.ready ?? false
                    if ready {
                        testMessage = "连接成功：\(info.lan_ip ?? cfg.host)，模型已就绪，可用音色 \(info.voices?.count ?? 0) 个"
                    } else if info.loading == true {
                        testMessage = "连接成功：\(info.lan_ip ?? cfg.host)，模型正在加载，请稍等"
                    } else if let e = info.error, !e.isEmpty {
                        testMessage = "已连上但模型加载失败：\(e)"
                    } else {
                        testMessage = "连接成功：\(info.lan_ip ?? cfg.host)"
                    }
                }
            } catch {
                await MainActor.run {
                    testing = false
                    testMessage = "连接失败：\(error.localizedDescription)"
                }
            }
        }
    }
}
