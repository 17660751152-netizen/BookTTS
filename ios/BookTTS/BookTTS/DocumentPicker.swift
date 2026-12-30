import SwiftUI
import UIKit
import UniformTypeIdentifiers

/// 系统文件选择器（复制到 App 内模式）。
/// 不使用 SwiftUI 的 fileImporter：它走 open-in-place 模式，在这台手机上点选本地文件无响应。
/// asCopy: true 会让系统先把 iCloud 文件下载下来并拷贝到 App 临时目录，选中的 URL 可直接读取。
final class DocumentPickerCoordinator: NSObject, UIDocumentPickerDelegate, ObservableObject {
    var onPick: ((URL) -> Void)?
    var onCancel: (() -> Void)?

    func documentPicker(_ controller: UIDocumentPickerViewController, didPickDocumentsAt urls: [URL]) {
        if let u = urls.first {
            onPick?(u)
        } else {
            onCancel?()
        }
    }

    func documentPickerWasCancelled(_ controller: UIDocumentPickerViewController) {
        onCancel?()
    }
}

enum DocumentPickerPresenter {
    @MainActor
    static func present(coordinator: DocumentPickerCoordinator,
                        onPick: @escaping (URL) -> Void,
                        onCancel: @escaping () -> Void = {}) {
        coordinator.onPick = onPick
        coordinator.onCancel = onCancel

        let picker = UIDocumentPickerViewController(forOpeningContentTypes: [.data], asCopy: true)
        picker.delegate = coordinator
        picker.allowsMultipleSelection = false

        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        guard let scene = scenes.first(where: { $0.activationState == .foregroundActive }) ?? scenes.first,
              let window = scene.windows.first(where: { $0.isKeyWindow }) ?? scene.windows.first,
              var top = window.rootViewController else { return }
        while let p = top.presentedViewController { top = p }
        top.present(picker, animated: true)
    }
}
