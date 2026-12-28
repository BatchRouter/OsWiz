import AppKit
import ApplicationServices
import CoreGraphics
import CoreMedia
import CoreVideo
import Darwin
import ScreenCaptureKit

#if !OSWIZ_APPKIT_TEST
@main
#endif
@MainActor
struct Capture {
    static func main() async {
        signal(SIGPIPE, SIG_IGN)
        do {
            let args = Array(CommandLine.arguments.dropFirst())
            guard geteuid() != 0 else { throw WindowError("Use a regular guest login.") }
            if args == ["request-access"] {
                guard CGRequestScreenCaptureAccess() else {
                    throw WindowError("Capture permission unavailable. Check guest Privacy & Security settings.")
                }
                return
            }
            if args.count == 2, args[0] == "list", Selection.validBundle(args[1]) {
                let windows = try await available(args[1])
                guard !windows.isEmpty else { throw WindowError("No matching on-screen windows.") }
                for window in windows {
                    guard let owner = window.owningApplication else { continue }
                    let f = window.frame
                    print("pid=\(owner.processID) window=\(window.windowID) x=\(f.minX) y=\(f.minY) width=\(f.width) height=\(f.height)")
                }
                return
            }
            let choice = try Selection(args)
            if choice.link == nil {
                var info = stat()
                guard fstat(STDOUT_FILENO, &info) == 0,
                      info.st_mode & S_IFMT == S_IFIFO || info.st_mode & S_IFMT == S_IFSOCK else {
                    throw WindowError("Use a trusted pipe or socket for the binary output.")
                }
            }
            try await publish(choice)
        } catch {
            let message = (error as? WindowError)?.errorDescription ??
                (error as? LinkFailure)?.errorDescription ?? "Window capture or output failed."
            FileHandle.standardError.write(Data("oswiz-windows: \(message)\n".utf8))
            exit(1)
        }
    }

    private static func available(_ bundle: String) async throws -> [SCWindow] {
        guard CGPreflightScreenCaptureAccess() else {
            throw WindowError("Permission missing. Review guest access before using request-access.")
        }
        let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
        return content.windows.filter {
            $0.isOnScreen && $0.windowLayer == 0 && $0.owningApplication?.bundleIdentifier == bundle
        }
    }

    private static func bounds(_ window: SCWindow) throws -> Bounds {
        let f = window.frame
        guard let x = Int32(exactly: f.minX.rounded()), let y = Int32(exactly: f.minY.rounded()),
              let width = Int(exactly: f.width.rounded()), let height = Int(exactly: f.height.rounded()) else {
            throw WindowError("Invalid window geometry.")
        }
        return try Bounds(x, y, width, height)
    }

    private static func selected(_ windows: [SCWindow], _ id: UInt32, _ publisher: Publisher) -> SCWindow? {
        let matches = windows.filter { $0.windowID == id }
        guard matches.count == 1, let window = matches.first, let owner = window.owningApplication,
              owner.processID > 0,
              publisher.accepts(id, bundle: owner.bundleIdentifier, pid: UInt32(owner.processID),
                                layer: window.windowLayer, onScreen: window.isOnScreen) else { return nil }
        return window
    }

    private static func snapshot(_ window: SCWindow, frame: Bounds) async throws -> CMSampleBuffer {
        // This is the only capture filter. Never substitute a display or an app-wide capture.
        let filter = SCContentFilter(desktopIndependentWindow: window)
        let config = SCStreamConfiguration()
        config.width = frame.width
        config.height = frame.height
        config.scalesToFit = true
        config.ignoreShadowsSingleWindow = true
        config.includeChildWindows = false
        config.showsCursor = false
        config.capturesAudio = false
        config.shouldBeOpaque = true
        config.pixelFormat = kCVPixelFormatType_32BGRA
        return try await SCScreenshotManager.captureSampleBuffer(contentFilter: filter, configuration: config)
    }

    static func encode(_ sample: CMSampleBuffer, id: UInt32, frame: Bounds,
                       publisher: inout Publisher) throws -> Data? {
        guard CMSampleBufferIsValid(sample), CMSampleBufferDataIsReady(sample),
              let image = sample.imageBuffer, !CVPixelBufferIsPlanar(image),
              CVPixelBufferGetPixelFormatType(image) == kCVPixelFormatType_32BGRA,
              CVPixelBufferGetWidth(image) == frame.width, CVPixelBufferGetHeight(image) == frame.height,
              CVPixelBufferLockBaseAddress(image, .readOnly) == kCVReturnSuccess else {
            throw WindowError("Invalid captured window buffer.")
        }
        defer { CVPixelBufferUnlockBaseAddress(image, .readOnly) }
        guard let base = CVPixelBufferGetBaseAddress(image) else { throw WindowError("Missing pixels.") }
        let rows = UnsafeRawBufferPointer(start: base, count: CVPixelBufferGetDataSize(image))
        return try publisher.update(id, frame: frame, rows: rows, stride: CVPixelBufferGetBytesPerRow(image))
    }

    private static func authorize(_ choice: Selection) throws -> Bool {
        var info = stat()
        if choice.buttons && !AXIsProcessTrusted() {
            throw WindowError("Button mode needs guest Accessibility permission.")
        }
        if choice.needsButtonPipe {
            guard fstat(STDIN_FILENO, &info) == 0, info.st_mode & S_IFMT == S_IFIFO,
                  fcntl(STDIN_FILENO, F_GETFL) & O_ACCMODE == O_RDONLY else {
                throw WindowError("Button mode needs a private input pipe.")
            }
        }
        let application = NSApplication.shared
        application.setActivationPolicy(.accessory)
        application.activate()
        let alert = NSAlert()
        let recipient = choice.link == nil ? "the pipe reader" : "the Mac host and its pipe reader"
        alert.messageText = "Share selected windows of \(choice.bundle) with \(recipient)?"
        alert.informativeText = """
        Process \(choice.pid), windows \(choice.windows), up to \(choice.samples) rounds.
        The reader can save visible content. Control-C ends this session.
        """
        if choice.link == nil && !choice.buttons {
            alert.informativeText += "\nWait for the intended viewer to be ready before sharing."
        }
        if choice.buttons {
            alert.informativeText += "\nThe reader can press buttons and change data for up to two minutes. Bring the chosen window to the front after allowing."
        }
        alert.addButton(withTitle: "Cancel")
        alert.addButton(withTitle: choice.buttons ? "Allow Buttons" : "Share Windows")
        let approved = alert.runModal() == .alertSecondButtonReturn
        application.hide(nil)
        return approved
    }

    private static func readButton(_ pending: inout Data, from fd: Int32) throws -> ButtonRequest? {
        var source = pollfd(fd: fd, events: Int16(POLLIN), revents: 0)
        let ready = poll(&source, 1, 0)
        if ready == 0 { return nil }
        guard ready > 0 else { throw WindowError("Cannot poll the button pipe.") }
        let remaining = 20 - pending.count
        var bytes = [UInt8](repeating: 0, count: remaining)
        let n = read(fd, &bytes, remaining)
        guard n > 0 else { throw WindowError("Button sender disconnected.") }
        pending.append(contentsOf: bytes.prefix(n))
        guard pending.count == 20 else { return nil }
        defer { pending.removeAll(keepingCapacity: true) }
        return try ButtonRequest(pending)
    }

    private static func attribute(_ element: AXUIElement, _ key: String) -> CFTypeRef? {
        var result: CFTypeRef?
        guard AXUIElementCopyAttributeValue(element, key as CFString, &result) == .success else { return nil }
        return result
    }

    private static func press(_ button: ButtonRequest, app: NSRunningApplication,
                              current: [SCWindow], publisher: inout Publisher) throws {
        guard AXIsProcessTrusted(), !app.isTerminated, app.isActive,
              let window = selected(current, button.id, publisher) else { return }
        let frame = try bounds(window)
        let point = CGPoint(x: window.frame.minX + CGFloat(button.x) + 0.5,
                            y: window.frame.minY + CGFloat(button.y) + 0.5)
        guard button.y >= 32, window.frame.contains(point),
              current.filter({ $0.owningApplication?.processID == app.processIdentifier &&
                  $0.frame.contains(point) }).count == 1,
              publisher.consume(button, current: frame) else { return }
        // Use the chosen process's hit test and a specific AX button. Never
        // post mouse events, dispatch keys or activate a background process.
        let target = AXUIElementCreateApplication(app.processIdentifier)
        var hit: AXUIElement?
        var pid: pid_t = 0
        guard AXUIElementCopyElementAtPosition(target, Float(point.x), Float(point.y), &hit) == .success,
              let hit, AXUIElementGetPid(hit, &pid) == .success, pid == app.processIdentifier,
              attribute(hit, kAXRoleAttribute) as? String == kAXButtonRole,
              attribute(hit, kAXEnabledAttribute) as? Bool == true,
              let owner = attribute(hit, kAXWindowAttribute), CFGetTypeID(owner) == AXUIElementGetTypeID(),
              let focused = attribute(target, kAXFocusedWindowAttribute), CFEqual(owner, focused) else { return }
        let axWindow = owner as! AXUIElement
        var origin = CGPoint.zero
        var size = CGSize.zero
        guard let position = attribute(axWindow, kAXPositionAttribute),
              let extent = attribute(axWindow, kAXSizeAttribute),
              CFGetTypeID(position) == AXValueGetTypeID(), CFGetTypeID(extent) == AXValueGetTypeID(),
              AXValueGetValue(position as! AXValue, .cgPoint, &origin),
              AXValueGetValue(extent as! AXValue, .cgSize, &size),
              CGRect(origin: origin, size: size) == window.frame,
              !app.isTerminated, app.isActive else { return }
        // Do not retry. The app can complete a press even if AX times out.
        _ = AXUIElementPerformAction(hit, kAXPressAction as CFString)
    }

    private static func publish(_ choice: Selection) async throws {
        guard let app = NSRunningApplication(processIdentifier: pid_t(choice.pid)),
              app.bundleIdentifier == choice.bundle, !app.isTerminated else {
            throw WindowError("The chosen app instance is unavailable.")
        }
        var publisher = Publisher(choice)
        let initial = try await available(choice.bundle)
        for id in choice.windows {
            guard let window = selected(initial, id, publisher) else {
                throw WindowError("A requested window is missing or belongs to a different app.")
            }
            _ = try bounds(window)
        }
        try choice.approveIfNeeded { try authorize($0) }
        let connection = try choice.link?.connectHost()
        defer { try? connection?.close() }
        let destination = connection ?? FileHandle.standardOutput
        func write(_ data: Data?) throws {
            if let data { try destination.write(contentsOf: data) }
        }
        let deadline = ContinuousClock.now + .seconds(120)
        var pending = Data()
        // Keep only the last raster per window. Blocking writes apply backpressure.
        for round in 0..<choice.samples {
            if round > 0 { try await Task.sleep(nanoseconds: 200_000_000) }
            if choice.buttons && ContinuousClock.now >= deadline { break }
            guard !app.isTerminated, NSRunningApplication(processIdentifier: pid_t(choice.pid)) == app else { break }
            let candidates = try await available(choice.bundle)
            for id in publisher.active {
                guard let window = selected(candidates, id, publisher), !app.isTerminated else {
                    try write(publisher.close(id))
                    continue
                }
                let frame = try bounds(window)
                let sample = try? await snapshot(window, frame: frame)
                // Never publish a stale frame after the owner or window disappears.
                let current = try await available(choice.bundle)
                guard !app.isTerminated, NSRunningApplication(processIdentifier: pid_t(choice.pid)) == app,
                      let live = selected(current, id, publisher) else {
                    try write(publisher.close(id))
                    continue
                }
                guard let sample else { throw WindowError("ScreenCaptureKit rejected a window capture.") }
                if try bounds(live) != frame { continue }
                try write(encode(sample, id: id, frame: frame, publisher: &publisher))
            }
            if publisher.active.isEmpty { break }
            if choice.buttons, let button = try readButton(&pending, from: connection?.fileDescriptor ?? STDIN_FILENO) {
                let current = try await available(choice.bundle)
                guard ContinuousClock.now < deadline else { break }
                try press(button, app: app, current: current, publisher: &publisher)
            }
        }
        for id in publisher.active { try write(publisher.close(id)) }
    }
}
