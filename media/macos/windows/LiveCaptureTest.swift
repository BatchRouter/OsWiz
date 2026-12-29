// Opt-in only. No display capture, other processes, permission requests or input.
import AppKit
import Darwin
import ScreenCaptureKit

@MainActor
private final class Swatch: NSView {
    var color: NSColor = .red

    override func draw(_ dirtyRect: NSRect) {
        NSColor.black.setFill()
        NSBezierPath(rect: bounds).fill()
        color.setFill()
        NSBezierPath(rect: bounds.insetBy(dx: 20, dy: 16)).fill()
    }
}

@main
@MainActor
struct LiveCaptureTest {
    // macOS 15 fixed current-process discovery for multiple instances.
    // Only the two test-owned panels below are eligible. Never enumerate
    // other apps or fall back to requesting general Screen Recording.
    private static var canCheckPanels: Bool {
        if #available(macOS 15, *) { return true }
        return CGPreflightScreenCaptureAccess()
    }

    private static func owned(_ panel: NSWindow, _ view: Swatch, _ id: CGWindowID) async throws -> SCWindow {
        guard canCheckPanels else { throw WindowError("Access changed.") }
        let content = try await SCShareableContent.currentProcess
        let matches = content.windows.filter {
            $0.windowID == id && $0.owningApplication?.processID == getpid() &&
                $0.isOnScreen && $0.windowLayer == 0
        }
        guard matches.count == 1, let match = matches.first,
              panel.windowNumber == Int(id), panel.contentView === view, panel.isVisible,
              !panel.isMiniaturized, panel.childWindows?.isEmpty != false,
              match.frame.size == NSSize(width: 160, height: 96) else {
            throw WindowError("Expected the owned sample panel.")
        }
        return match
    }

    private static func emit(_ data: Data?) throws {
        guard let data else { throw WindowError("Missing update.") }
        try FileHandle.standardOutput.write(contentsOf: data)
    }

    private static func exercise(_ area: NSRect) async throws {
        var panels = [NSWindow]()
        var views = [Swatch]()
        var ids = [CGWindowID]()
        defer { for panel in panels { panel.orderOut(nil) } }
        for i in 0..<2 {
            let rect = NSRect(x: area.midX.rounded() - 172 + CGFloat(i * 184),
                              y: area.midY.rounded() - 48, width: 160, height: 96)
            let panel = NSWindow(contentRect: rect, styleMask: .borderless, backing: .buffered, defer: false)
            let view = Swatch(frame: NSRect(origin: .zero, size: rect.size))
            view.color = i == 0 ? .red : .green
            panel.contentView = view
            panel.hasShadow = false
            panel.isOpaque = true
            panel.ignoresMouseEvents = true
            panel.isReleasedWhenClosed = false
            panels.append(panel)
            views.append(view)
            panel.orderFront(nil)
            panel.display()
            guard let id = CGWindowID(exactly: panel.windowNumber), id != 0, !ids.contains(id) else {
                throw WindowError("Invalid sample window ID.")
            }
            ids.append(id)
        }
        // Use fixed transport identities and positions. Never publish host metadata.
        var publisher = Publisher(try Selection(["capture", "org.oswiz.Swatch", "71", "11,12", "3"]))
        for (step, index) in [0, 1, 0].enumerated() {
            if step == 2 {
                views[0].color = .blue
                views[0].needsDisplay = true
                panels[0].display()
            }
            try await Task.sleep(nanoseconds: 300_000_000)
            let window = try await owned(panels[index], views[index], ids[index])
            let frame = try Bounds(Int32(index * 184), 0, 160, 96)
            let sample = try await Capture.snapshot(window, frame: frame)
            _ = try await owned(panels[index], views[index], ids[index])
            try emit(Capture.encode(sample, id: UInt32(11 + index), frame: frame, publisher: &publisher))
        }
        for i in 0..<2 {
            panels[i].orderOut(nil)
            try emit(publisher.close(UInt32(11 + i)))
        }
    }

    static func main() async {
        var info = stat()
        guard CommandLine.arguments.dropFirst().elementsEqual(["--owned-panels"]), geteuid() != 0,
              fstat(STDOUT_FILENO, &info) == 0, info.st_mode & S_IFMT == S_IFIFO else { exit(2) }
        guard let session = CGSessionCopyCurrentDictionary() as? [String: Any],
              session[kCGSessionOnConsoleKey] as? Bool == true,
              session[kCGSessionLoginDoneKey] as? Bool == true,
              canCheckPanels else { exit(77) }
        let app = NSApplication.shared
        guard app.setActivationPolicy(.accessory), let area = NSScreen.main?.visibleFrame,
              area.width >= 360, area.height >= 120 else { exit(77) }
        app.finishLaunching()
        do { try await exercise(area) }
        catch { exit(1) }
    }
}
