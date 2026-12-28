import AppKit
import Virtualization
#if MAC_INSTALLER_VIDEO
import ScreenCaptureKit
#endif

@MainActor
enum InstallerVideo {
    static func offer(_ panel: NSWindow) -> Task<Void, Never>? {
        guard InstallerFeed.shared.active else { return nil }
        #if MAC_INSTALLER_VIDEO
        if #available(macOS 14.4, *) {
            let alert = NSAlert()
            alert.messageText = "Share the macOS restore window?"
            alert.informativeText = """
            The connected program can see and save this installer window once per second.
            Only share with a program you trust. Close the window to stop sharing without
            interrupting installation. Sharing ends before the first boot.
            """
            alert.addButton(withTitle: "Progress Only")
            alert.addButton(withTitle: "Share Restore Window")
            guard alert.runModal() == .alertSecondButtonReturn,
                  let id = CGWindowID(exactly: panel.windowNumber), id != 0,
                  let view = panel.contentView as? VZVirtualMachineView else { return nil }
            return Task {
                do {
                    while !Task.isCancelled && InstallerFeed.shared.active {
                        guard panel.isVisible, !panel.isMiniaturized,
                              panel.contentView === view, panel.windowNumber == Int(id) else { break }
                        try await capture(panel, view, id)
                        try await Task.sleep(nanoseconds: 1_000_000_000)
                    }
                } catch {
                    if !Task.isCancelled {
                        FileHandle.standardError.write(Data("Restore video unavailable. Continuing locally.\n".utf8))
                    }
                }
            }
        }
        #endif
        FileHandle.standardError.write(Data("Restore video requires a macOS 14.4+ SDK and host.\n".utf8))
        return nil
    }

    #if MAC_INSTALLER_VIDEO
    @available(macOS 14.4, *)
    private static func capture(_ panel: NSWindow, _ view: VZVirtualMachineView, _ id: CGWindowID) async throws {
        // Never enumerate other processes or fall back to a desktop filter.
        let content = try await SCShareableContent.currentProcess
        let matches = content.windows.filter {
            $0.windowID == id && $0.isOnScreen && $0.windowLayer == 0 &&
                $0.owningApplication?.processID == getpid()
        }
        guard matches.count == 1, let window = matches.first,
              panel.contentView === view, panel.windowNumber == Int(id),
              window.frame.width > 0, window.frame.height > 0 else {
            throw HostError("Installer window unavailable.")
        }
        try Task.checkCancellation()
        let filter = SCContentFilter(desktopIndependentWindow: window)
        let config = SCStreamConfiguration()
        let scale = min(960 / window.frame.width, 640 / window.frame.height, 1)
        config.width = max(1, Int(window.frame.width * scale))
        config.height = max(1, Int(window.frame.height * scale))
        config.scalesToFit = true
        config.ignoreShadowsSingleWindow = true
        config.includeChildWindows = false
        config.showsCursor = false
        config.capturesAudio = false
        config.shouldBeOpaque = true
        let image = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: config)
        try Task.checkCancellation()
        guard panel.isVisible, !panel.isMiniaturized, panel.contentView === view,
              panel.windowNumber == Int(id), image.width <= 960, image.height <= 640,
              let png = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:]) else {
            throw HostError("Invalid installer frame.")
        }
        InstallerFeed.shared.frame(png)
    }
    #endif
}
