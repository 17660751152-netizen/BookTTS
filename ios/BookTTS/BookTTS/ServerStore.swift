import Foundation
import Combine

final class ServerStore: ObservableObject {
    static let shared = ServerStore()
    @Published var servers: [ServerConfig] = []
    @Published var selectedID: UUID?

    private let kServers = "booktts.servers"
    private let kSelected = "booktts.selectedServer"

    init() {
        load()
    }

    func load() {
        let d = UserDefaults.standard
        if let data = d.data(forKey: kServers), let list = try? JSONDecoder().decode([ServerConfig].self, from: data) {
            servers = list
        }
        if let s = d.string(forKey: kSelected), let id = UUID(uuidString: s) {
            selectedID = id
        }
    }

    func persist() {
        if let data = try? JSONEncoder().encode(servers) {
            UserDefaults.standard.set(data, forKey: kServers)
        }
        UserDefaults.standard.set(selectedID?.uuidString, forKey: kSelected)
    }

    func add(_ c: ServerConfig) {
        if let i = servers.firstIndex(where: { $0.host == c.host && $0.port == c.port }) {
            var cc = c
            cc.id = servers[i].id
            servers[i] = cc
            selectedID = cc.id
        } else {
            servers.append(c)
            selectedID = c.id
        }
        persist()
    }

    func select(_ c: ServerConfig) {
        selectedID = c.id
        persist()
    }

    func remove(_ c: ServerConfig) {
        servers.removeAll { $0.id == c.id }
        if selectedID == c.id { selectedID = servers.first?.id }
        persist()
    }

    func current() -> ServerConfig? {
        if let id = selectedID, let s = servers.first(where: { $0.id == id }) { return s }
        return servers.first
    }
}
