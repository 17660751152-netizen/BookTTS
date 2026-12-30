import Foundation
import Combine

struct DiscoveredServer: Identifiable, Hashable {
    var id: String { "\(name)|\(host)|\(port)" }
    var name: String
    var host: String
    var port: Int
}

final class BonjourDiscovery: NSObject, ObservableObject, NetServiceBrowserDelegate, NetServiceDelegate {
    @Published var found: [DiscoveredServer] = []
    @Published var searching = false

    private var browser: NetServiceBrowser?
    private var resolving: [NetService] = []

    func start() {
        stop()
        found = []
        let b = NetServiceBrowser()
        b.delegate = self
        b.searchForServices(ofType: "_booktts._tcp.", inDomain: "local.")
        browser = b
        searching = true
    }

    func stop() {
        browser?.stop()
        browser = nil
        resolving.forEach { $0.stop() }
        resolving = []
        searching = false
    }

    func netServiceBrowser(_ browser: NetServiceBrowser, didFind service: NetService, moreComing: Bool) {
        resolving.append(service)
        service.delegate = self
        service.resolve(withTimeout: 5)
    }

    func netServiceDidResolveAddress(_ sender: NetService) {
        var host = sender.hostName ?? ""
        if host.hasSuffix(".") { host.removeLast() }
        guard !host.isEmpty, sender.port > 0 else { return }
        let s = DiscoveredServer(name: sender.name, host: host, port: sender.port)
        DispatchQueue.main.async {
            if !self.found.contains(where: { $0.host == s.host && $0.port == s.port }) {
                self.found.append(s)
            }
        }
    }

    func netService(_ sender: NetService, didNotResolve errorDict: [String: NSNumber]) {
    }

    func netServiceBrowser(_ browser: NetServiceBrowser, didNotSearch errorDict: [String: NSNumber]) {
        DispatchQueue.main.async { self.searching = false }
    }

    func netServiceBrowserDidStopSearch(_ browser: NetServiceBrowser) {
        DispatchQueue.main.async { self.searching = false }
    }
}
