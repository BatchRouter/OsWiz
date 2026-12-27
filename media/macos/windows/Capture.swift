import AppKit
import CoreGraphics
import CoreMedia
import CoreVideo
import Darwin
import ScreenCaptureKit

@main
@MainActor
struct Capture {
    static func main() async {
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
            var info = stat()
            guard fstat(STDOUT_FILENO, &info) == 0,
                  info.st_mode & S_IFMT == S_IFIFO || info.st_mode & S_IFMT == S_IFSOCK else {
                throw WindowError("Use a trusted pipe or socket for the binary output.")
            }
            try await publish(choice)
        } catch {
            let message = (error as? WindowError)?.errorDescription ?? "Window capture or output failed."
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

    private static func encode(_ sample: CMSampleBuffer, id: UInt32, frame: Bounds,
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

    private static func write(_ data: Data?) throws {
        if let data { try FileHandle.standardOutput.write(contentsOf: data) }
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
        // Keep only the last raster per window. Blocking writes apply backpressure.
        for round in 0..<choice.samples {
            if round > 0 { try await Task.sleep(nanoseconds: 200_000_000) }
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
        }
        for id in publisher.active { try write(publisher.close(id)) }
    }
}
