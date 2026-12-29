// Test-only consumer for clip.py through VLC's RV32 or I420 video output.
// No capture, input forwarding, frame files, or control of other windows.
import Accelerate
import AppKit
import CoreGraphics
import Darwin

private let width = 1920, height = 1080, strideBytes = 1920 * 4
private let frameBytes = strideBytes * height

private func fail(_ reason: String) -> Never {
    FileHandle.standardError.write(Data("AppKit sample: \(reason)\n".utf8))
    exit(1)
}

private func openSample(_ path: String) -> Int32 {
    guard path.hasPrefix("/"), !path.hasSuffix("/"), !path.contains("//"),
          !path.split(separator: "/").contains(where: { $0 == "." || $0 == ".." }) else {
        fail("expected an absolute FIFO path")
    }
    let parent = (path as NSString).deletingLastPathComponent
    let name = (path as NSString).lastPathComponent
    let dir = open(parent, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
    guard dir >= 0 else { fail("cannot open sample directory") }
    defer { close(dir) }
    var folder = stat(), before = stat(), after = stat()
    func valid(_ entry: stat) -> Bool {
        entry.st_uid == geteuid() && entry.st_nlink == 1 &&
            entry.st_mode & S_IFMT == S_IFIFO && entry.st_mode & 0o7777 == 0o600
    }
    guard fstat(dir, &folder) == 0, folder.st_uid == geteuid(), folder.st_mode & 0o7777 == 0o700,
          fstatat(dir, name, &before, AT_SYMLINK_NOFOLLOW) == 0, valid(before) else {
        fail("expected a private 0600 FIFO in a private 0700 directory")
    }
    // Blocking open waits for the writer instead of mistaking startup for EOF.
    let fd = openat(dir, name, O_RDONLY | O_NOFOLLOW | O_CLOEXEC)
    guard fd >= 0, fstat(fd, &after) == 0, valid(after),
          after.st_dev == before.st_dev, after.st_ino == before.st_ino else {
        fail("cannot open original FIFO")
    }
    return fd
}

// VLC 3.0.x modules/video_output/yuv.c writes its own stream header
// and FRAME lines even when YUV4MPEG2 is disabled.
private func line(_ fd: Int32) -> String? {
    var chars = [UInt8]()
    while chars.count < 128 {
        var ch: UInt8 = 0
        let n = Darwin.read(fd, &ch, 1)
        if n < 0 && errno == EINTR { continue }
        if n == 0 && chars.isEmpty { return nil }
        guard n == 1 else { fail("truncated sample header") }
        if ch == 10 { return String(decoding: chars, as: UTF8.self) }
        guard ch >= 32 && ch < 127 else { fail("invalid header character") }
        chars.append(ch)
    }
    fail("header too long")
}

// The VLC header doesn't carry a color matrix. Use BT.709 video range for
// this HD fixture and emit the same little-endian BGRX bytes as RV32.
private final class PlanarConverter {
    private var info = vImage_YpCbCrToARGB()
    private let bgra: [UInt8] = [3, 2, 1, 0]
    private var planes = Data(count: width * height * 3 / 2)

    init() {
        var range = vImage_YpCbCrPixelRange(Yp_bias: 16, CbCr_bias: 128,
                                            YpRangeMax: 235, CbCrRangeMax: 240,
                                            YpMax: 235, YpMin: 16, CbCrMax: 240, CbCrMin: 16)
        let status = vImageConvert_YpCbCrToARGB_GenerateConversion(
            kvImage_YpCbCrToARGBMatrix_ITU_R_709_2, &range, &info,
            kvImage420Yp8_Cb8_Cr8, kvImageARGB8888, vImage_Flags(kvImageNoFlags))
        guard status == kvImageNoError else { fail("cannot configure I420 conversion") }
    }

    func read(_ fd: Int32) -> Data {
        // The input stays on the reader queue. Only the converted frame is
        // published, so the tightly packed planes can be reused immediately.
        readPayload(fd, into: &planes)
        var packed = Data(count: frameBytes)
        let status = planes.withUnsafeMutableBytes { (source: UnsafeMutableRawBufferPointer) in
            packed.withUnsafeMutableBytes { (output: UnsafeMutableRawBufferPointer) in
                func plane(_ offset: Int, _ divisor: Int) -> vImage_Buffer {
                    vImage_Buffer(data: source.baseAddress!.advanced(by: offset),
                                  height: vImagePixelCount(height / divisor),
                                  width: vImagePixelCount(width / divisor), rowBytes: width / divisor)
                }
                let area = width * height
                var y = plane(0, 1), cb = plane(area, 2), cr = plane(area + area / 4, 2)
                var dest = vImage_Buffer(data: output.baseAddress!, height: vImagePixelCount(height),
                                         width: vImagePixelCount(width), rowBytes: strideBytes)
                return vImageConvert_420Yp8_Cb8_Cr8ToARGB8888(
                    &y, &cb, &cr, &dest, &info, bgra, 255, vImage_Flags(kvImageNoFlags))
            }
        }
        guard status == kvImageNoError else { fail("I420 conversion failed") }
        return packed
    }
}

private func readFrame(_ fd: Int32, converter: PlanarConverter?) -> Data? {
    guard let prefix = line(fd) else { return nil }
    guard prefix == "FRAME" else { fail("missing frame marker") }
    if let converter { return converter.read(fd) }
    var bytes = Data(count: frameBytes)
    readPayload(fd, into: &bytes)
    return bytes
}

private func readPayload(_ fd: Int32, into bytes: inout Data) {
    bytes.withUnsafeMutableBytes { (buffer: UnsafeMutableRawBufferPointer) in
        var offset = 0
        while offset < buffer.count {
            let n = Darwin.read(fd, buffer.baseAddress!.advanced(by: offset), buffer.count - offset)
            if n < 0 && errno == EINTR { continue }
            if n < 0 { fail("FIFO read failed") }
            if n == 0 { fail("truncated video frame") }
            offset += n
        }
    }
}

// Inspect B, G and R, ignoring the unused fourth byte. Check the entire
// center line and sample the stripe's vertical extent against the dark band.
private func marker(_ bytes: Data) -> Int? {
    bytes.withUnsafeBytes { (p: UnsafeRawBufferPointer) -> Int? in
        func matches(_ x: Int, _ y: Int, white: Bool) -> Bool {
            let i = y * strideBytes + x * 4
            if white { return p[i] >= 200 && p[i+1] >= 200 && p[i+2] >= 200 }
            return p[i] <= 60 && p[i+1] <= 60 && p[i+2] <= 60
        }
        var left = 0
        while left < width && matches(left, 48, white: false) { left += 1 }
        guard left < 1824, left.isMultiple(of: 8) else { return nil }
        for x in left..<width {
            guard matches(x, 48, white: x < left + 96) else { return nil }
        }
        for y in [8, 16, 79, 88] {
            for x in stride(from: 4, to: width, by: 8) {
                let white = (16..<80).contains(y) && (left..<(left + 96)).contains(x)
                guard matches(x, y, white: white) else { return nil }
            }
        }
        return left
    }
}

private struct Frame {
    let number: Int
    let bytes: Data
    let position: Int?
}

private struct Samples {
    var received = 0, valid = 0, exact = 0
    var positions = Set<Int>()

    mutating func record(_ bytes: Data) -> Frame {
        let position = marker(bytes)
        if let position {
            valid += 1
            positions.insert(position)
            if position == (received % 228) * 8 { exact += 1 }
        }
        received += 1
        return Frame(number: received, bytes: bytes, position: position)
    }
}

// Only an empty-to-full transition queues a main-thread draw. A slow draw
// can leave one newer frame pending, never a queue of captured Data values.
private final class Mailbox: @unchecked Sendable {
    private let lock = NSLock()
    private var latest: Frame?

    func offer(_ frame: Frame) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        let notify = latest == nil
        latest = frame
        return notify
    }

    func take() -> Frame? {
        lock.lock()
        defer { lock.unlock() }
        defer { latest = nil }
        return latest
    }
}

// A separate one-slot mailbox keeps the viewer's pacing and pipe writes
// off both the FIFO reader and the AppKit thread. Never send a window grab.
private final class VideoStream: @unchecked Sendable {
    private let pending = Mailbox()
    private let ready = DispatchSemaphore(value: 0)
    private let finished = DispatchSemaphore(value: 0)
    private let w = 960, h = 540
    // Written by the stream worker and read only after finished.wait().
    private var sent = 0

    func offer(_ frame: Frame) {
        if pending.offer(frame) { ready.signal() }
    }

    func end() -> Int {
        // One final wakeup with no new frame denotes EOF, after any pending
        // frame. Don't leave the reader waiting forever for a disconnected peer.
        ready.signal()
        guard finished.wait(timeout: .now() + .seconds(10)) == .success else {
            fail("stream completion timeout")
        }
        return sent
    }

    private func control() -> String {
        var command = Data(count: 4)
        readPayload(STDIN_FILENO, into: &command)
        return String(decoding: command, as: UTF8.self)
    }

    private func header(end: Bool) -> Data {
        var bytes = Data((end ? "WZVE" : "WZVR").utf8)
        func append<T: FixedWidthInteger>(_ value: T) {
            withUnsafeBytes(of: value.littleEndian) { bytes.append(contentsOf: $0) }
        }
        append(UInt32(sent + 1))
        append(UInt16(end ? 0 : w))
        append(UInt16(end ? 0 : h))
        return bytes
    }

    private func pack(_ frame: Frame, into runs: inout Data) -> Int {
        // Same runs as video.rs, directly from the 2:1 point sample. Each
        // little-endian word holds B, G, R, repeat-minus-one. Runs can cross
        // rows but never exceed 256 pixels. Reserve the first word for length.
        frame.bytes.withUnsafeBytes { (src: UnsafeRawBufferPointer) in
            runs.withUnsafeMutableBytes { (dst: UnsafeMutableRawBufferPointer) in
                var offset = 4
                var color: UInt32 = 0
                var count: UInt32 = 0
                for y in 0..<h {
                    let row = 2 * y * strideBytes
                    for x in 0..<w {
                        let bgr = src.loadUnaligned(fromByteOffset: row + 8 * x, as: UInt32.self) & 0x00ff_ffff
                        if bgr == color && count < 256 {
                            count += 1
                            continue
                        }
                        if count > 0 {
                            dst.storeBytes(of: color | ((count - 1) << 24), toByteOffset: offset, as: UInt32.self)
                            offset += 4
                        }
                        color = bgr
                        count = 1
                    }
                }
                dst.storeBytes(of: color | ((count - 1) << 24), toByteOffset: offset, as: UInt32.self)
                // offset is the last run's byte index, equal to payload size.
                dst.storeBytes(of: UInt32(offset).littleEndian, as: UInt32.self)
                return offset + 4
            }
        }
    }

    func run() {
        defer { finished.signal() }
        let output = FileHandle.standardOutput
        do {
            try output.write(contentsOf: Data("WVR1".utf8))
            guard control() == "PLAY" else { fail("expected PLAY") }
            var runs = Data(count: 4 + w * h * 4)
            var next = DispatchTime.now()
            while true {
                ready.wait()
                let now = DispatchTime.now().uptimeNanoseconds
                if next.uptimeNanoseconds > now {
                    Thread.sleep(forTimeInterval: Double(next.uptimeNanoseconds - now) / 1e9)
                }
                guard let frame = pending.take() else {
                    guard sent > 0 else { fail("empty video stream") }
                    try output.write(contentsOf: header(end: true))
                    return
                }
                guard sent < 10_000 else { fail("video stream too long") }
                next = .now() + .milliseconds(16)
                let length = pack(frame, into: &runs)
                try output.write(contentsOf: header(end: false))
                try output.write(contentsOf: runs.prefix(length))
                sent += 1
                switch control() {
                case "NEXT": continue
                case "STOP": return
                default: fail("expected NEXT or STOP")
                }
            }
        } catch { fail("stream output failed") }
    }
}

@MainActor
private final class VideoView: NSView {
    private let rgb = CGColorSpaceCreateDeviceRGB()
    private var current: Frame?
    private var lastDrawn = 0
    private(set) var drawn = 0
    private(set) var positions = Set<Int>()
    private(set) var firstDraw: UInt64?

    func present(_ frame: Frame) {
        current = frame
        display()
    }

    override func draw(_ dirtyRect: NSRect) {
        guard let frame = current else {
            NSColor.black.setFill()
            bounds.fill()
            return
        }
        let flags = CGBitmapInfo.byteOrder32Little.rawValue | CGImageAlphaInfo.noneSkipFirst.rawValue
        guard let context = NSGraphicsContext.current?.cgContext,
              let provider = CGDataProvider(data: frame.bytes as CFData),
              let image = CGImage(width: width, height: height, bitsPerComponent: 8,
                                  bitsPerPixel: 32, bytesPerRow: strideBytes, space: rgb,
                                  bitmapInfo: CGBitmapInfo(rawValue: flags), provider: provider,
                                  decode: nil, shouldInterpolate: false, intent: .defaultIntent) else {
            fail("cannot draw RV32 image")
        }
        context.interpolationQuality = .low
        context.draw(image, in: bounds)
        // A window exposure can repaint the same frame. Count it only once.
        if frame.number != lastDrawn {
            if firstDraw == nil { firstDraw = DispatchTime.now().uptimeNanoseconds }
            lastDrawn = frame.number
            drawn += 1
            if let position = frame.position { positions.insert(position) }
        }
    }
}

@main
@MainActor
private final class DisplaySample: NSObject, NSApplicationDelegate {
    private let start = DispatchTime.now().uptimeNanoseconds
    private var panel: NSWindow?

    static func main() {
        let delegate = DisplaySample()
        let args = CommandLine.arguments
        guard (args.count == 3 || (args.count == 4 && args[3] == "--stream-stdio")),
              args[1] == "--sample" else {
            fail("usage: reader --sample /absolute/path/to/frames [--stream-stdio]")
        }
        if args.count == 4 {
            guard isatty(STDOUT_FILENO) == 0, isatty(STDIN_FILENO) == 0 else {
                fail("streaming requires redirected standard input and output")
            }
            signal(SIGPIPE, SIG_IGN)
        }
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        guard let screen = NSScreen.main else { fail("no graphical session") }
        let area = screen.visibleFrame
        let unit = min(120, floor((area.width - 24) / 16), floor((area.height - 64) / 9))
        guard unit > 0 else { fail("display too small") }
        let rect = NSRect(x: 0, y: 0, width: 16 * unit, height: 9 * unit)
        let view = VideoView(frame: rect)
        let window = NSWindow(contentRect: rect, styleMask: [.titled], backing: .buffered, defer: false)
        panel = window
        window.title = "OsWiz • VLC video sample"
        window.ignoresMouseEvents = true
        window.contentView = view
        window.center()
        window.orderFrontRegardless()

        let mailbox = Mailbox()
        let path = CommandLine.arguments[2]
        let stream = CommandLine.arguments.count == 4 ? VideoStream() : nil
        if let stream { DispatchQueue.global(qos: .utility).async { stream.run() } }
        DispatchQueue.global(qos: .userInitiated).async {
            let fd = openSample(path)
            guard let header = line(fd),
                  header.range(of: #"^(RV32|I420) W1920 H1080 F[0-9]+:[0-9]+ Ip A[0-9]+:[0-9]+$"#,
                               options: .regularExpression) != nil else { fail("unexpected video header") }
            FileHandle.standardError.write(Data("OSWIZ_VLC_STREAM \(header)\n".utf8))
            let converter = header.hasPrefix("I420 ") ? PlanarConverter() : nil
            var samples = Samples()
            while let bytes = readFrame(fd, converter: converter) {
                let frame = samples.record(bytes)
                stream?.offer(frame)
                if mailbox.offer(frame) {
                    DispatchQueue.main.async {
                        if let frame = mailbox.take() { view.present(frame) }
                    }
                }
                if samples.received == 1 || samples.received.isMultiple(of: 300) {
                    FileHandle.standardError.write(Data("OSWIZ_VLC_FRAMES \(samples.received) valid \(samples.valid)\n".utf8))
                }
            }
            close(fd)
            let totals = samples
            let transmitted = stream?.end()
            // Same producer and serial main queue guarantee the last draw
            // request runs before EOF is reported.
            DispatchQueue.main.async { self.finish(view, totals, transmitted: transmitted) }
        }
    }

    private func finish(_ view: VideoView, _ samples: Samples, transmitted: Int?) -> Never {
        guard samples.received > 0 else { fail("empty video") }
        guard let first = view.firstDraw, view.drawn > 0 else { fail("no AppKit draw") }
        var report: [String: Int] = [
            "received": samples.received, "drawn": view.drawn, "valid_markers": samples.valid,
            "distinct_positions": samples.positions.count, "drawn_positions": view.positions.count,
            "sequence_matches": samples.exact, "first_draw_ms": Int((first - start) / 1_000_000),
            "elapsed_ms": Int((DispatchTime.now().uptimeNanoseconds - start) / 1_000_000),
            "width": Int(view.bounds.width), "height": Int(view.bounds.height)
        ]
        if let transmitted { report["transmitted"] = transmitted }
        guard let json = try? JSONSerialization.data(withJSONObject: report, options: [.sortedKeys]) else {
            fail("cannot encode playback measurements")
        }
        let line = "OSWIZ_APPKIT_VIDEO " + String(decoding: json, as: UTF8.self)
        if transmitted != nil { FileHandle.standardError.write(Data((line + "\n").utf8)) }
        else { print(line) }
        exit(0)
    }
}
