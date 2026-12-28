// An opt-in integration test. Only draw views created by this process.
// No window enumeration, screen recording, accessibility or network access.
import AppKit
import CoreMedia
import CoreVideo

@main
@MainActor
struct AppKitTest {
    private static func draw(_ view: NSView, frame: Bounds) throws -> CMSampleBuffer {
        view.layoutSubtreeIfNeeded()
        guard let raster = view.bitmapImageRepForCachingDisplay(in: view.bounds) else {
            throw WindowError("Unable to allocate the sample view raster.")
        }
        view.cacheDisplay(in: view.bounds, to: raster)
        var storage: CVPixelBuffer?
        guard let image = raster.cgImage,
              CVPixelBufferCreate(nil, frame.width, frame.height, kCVPixelFormatType_32BGRA,
                                  nil, &storage) == kCVReturnSuccess, let pixels = storage,
              CVPixelBufferLockBaseAddress(pixels, []) == kCVReturnSuccess else {
            throw WindowError("Unable to allocate a BGRA frame.")
        }
        do {
            defer { CVPixelBufferUnlockBaseAddress(pixels, []) }
            let flags = CGBitmapInfo.byteOrder32Little.rawValue | CGImageAlphaInfo.premultipliedFirst.rawValue
            guard let base = CVPixelBufferGetBaseAddress(pixels),
                  let context = CGContext(data: base, width: frame.width, height: frame.height,
                                          bitsPerComponent: 8, bytesPerRow: CVPixelBufferGetBytesPerRow(pixels),
                                          space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: flags) else {
                throw WindowError("Unable to draw the sample views.")
            }
            let rect = CGRect(x: 0, y: 0, width: CGFloat(frame.width), height: CGFloat(frame.height))
            context.setFillColor(CGColor(gray: 1, alpha: 1))
            context.fill(rect)
            context.draw(image, in: rect)
        }
        var format: CMVideoFormatDescription?
        var sample: CMSampleBuffer?
        var timing = CMSampleTimingInfo(duration: .invalid, presentationTimeStamp: .zero, decodeTimeStamp: .invalid)
        guard CMVideoFormatDescriptionCreateForImageBuffer(allocator: nil, imageBuffer: pixels,
                                                            formatDescriptionOut: &format) == noErr,
              let format,
              CMSampleBufferCreateForImageBuffer(allocator: nil, imageBuffer: pixels, dataReady: true,
                                                  makeDataReadyCallback: nil, refcon: nil,
                                                  formatDescription: format, sampleTiming: &timing,
                                                  sampleBufferOut: &sample) == noErr, let sample else {
            throw WindowError("Unable to prepare a Core Media sample.")
        }
        return sample
    }

    private static func emit(_ data: Data?) throws {
        guard let data else { throw WindowError("Missing Mac window update.") }
        try FileHandle.standardOutput.write(contentsOf: data)
    }

    static func main() throws {
        _ = NSApplication.shared
        let sample = Sample()
        defer { withExtendedLifetime(sample) {} }
        let panels = sample.makePanels()
        guard panels.count == 2, let first = panels[0].0.contentView, let second = panels[1].0.contentView,
              panels.allSatisfy({ !$0.0.isVisible }) else { throw WindowError("Expected two offscreen views.") }
        // Fixed transport identities keep local process and window IDs off the pipe.
        var publisher = Publisher(try Selection(["capture-buttons", "org.oswiz.WindowSample", "71", "11,12", "5"]))
        let a = try Bounds(20, 40, 340, 170)
        let b = try Bounds(430, 40, 340, 170)
        let initial = try draw(first, frame: a)
        try emit(Capture.encode(initial, id: 11, frame: a, publisher: &publisher))
        guard try Capture.encode(initial, id: 11, frame: a, publisher: &publisher) == nil else {
            throw WindowError("An unchanged buffer produced a new frame.")
        }
        try emit(Capture.encode(draw(second, frame: b), id: 12, frame: b, publisher: &publisher))
        let button = panels[0].1
        let center = button.convert(NSPoint(x: button.bounds.midX, y: button.bounds.midY), to: first)
        let x = UInt16(center.x), y = UInt16(first.bounds.height - center.y)
        var packet = Data("WZB1".utf8)
        for word: UInt32 in [71, 11, 1, UInt32(x) | (UInt32(y) << 16)] {
            withUnsafeBytes(of: word.littleEndian) { packet.append(contentsOf: $0) }
        }
        let press = try ButtonRequest(packet)
        guard publisher.consume(press, current: a), !publisher.consume(press, current: a) else {
            throw WindowError("Expected one activation per revision.")
        }
        button.performClick(nil)
        guard button.tag == 1, panels[1].1.tag == 0 else { throw WindowError("Unexpected button target.") }
        try emit(Capture.encode(draw(first, frame: a), id: 11, frame: a, publisher: &publisher))
        panels[0].0.close()
        try emit(publisher.close(11))
        panels[1].0.setContentSize(NSSize(width: 380, height: 190))
        let resized = try Bounds(430, 40, 380, 190)
        guard second.bounds.size == NSSize(width: 380, height: 190) else { throw WindowError("Resize failed.") }
        try emit(Capture.encode(draw(second, frame: resized), id: 12, frame: resized, publisher: &publisher))
        panels[1].0.close()
        try emit(publisher.close(12))
    }
}
