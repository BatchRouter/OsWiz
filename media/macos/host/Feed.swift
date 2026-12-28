import Foundation
#if canImport(Darwin)
import Darwin
#else
import Glibc
#endif

// Feed packets are independent. There is no input channel or listener.
enum FeedPacket {
    static func encode(_ kind: UInt8, _ body: Data) throws -> Data {
        let valid = (kind == 77 && (1...512).contains(body.count)) ||
                    (kind == 80 && (1...(4 << 20)).contains(body.count))
        guard valid else { throw HostError("Invalid installer feed packet.") }
        var length = UInt32(body.count).littleEndian
        var packet = Data([kind])
        withUnsafeBytes(of: &length) { packet.append(contentsOf: $0) }
        packet.append(body)
        return packet
    }
}

// One writer serializes status and video. A slow or absent reader must never
// hold up Apple's installer or leave an unbounded queue of screenshots.
final class InstallerFeed {
    static let shared = InstallerFeed()
    private let fd: Int32 = 3
    private let writer = DispatchQueue(label: "org.oswiz.install-feed")
    private let frameSlot = DispatchSemaphore(value: 1)
    private let eventSlots = DispatchSemaphore(value: 16)
    private let state = NSLock()
    private var connected = false

    var active: Bool {
        state.lock()
        defer { state.unlock() }
        return connected
    }

    private init() {
        guard ProcessInfo.processInfo.environment["OSWIZ_MAC_FEED"] == "1" else { return }
        var info = stat()
        let flags = fcntl(fd, F_GETFL)
        guard flags >= 0, (flags & O_ACCMODE) == O_WRONLY,
              fstat(fd, &info) == 0, info.st_mode & S_IFMT == S_IFIFO,
              fcntl(fd, F_SETFL, flags | O_NONBLOCK) == 0 else {
            FileHandle.standardError.write(Data("Mac feed disabled. Expected a write-only pipe on fd 3.\n".utf8))
            return
        }
        connected = true
    }

    private func send(_ packet: Data) {
        guard active else { return }
        let deadline = DispatchTime.now() + .seconds(2)
        let delivered = packet.withUnsafeBytes { (bytes: UnsafeRawBufferPointer) -> Bool in
            var offset = 0
            while offset < bytes.count {
                guard DispatchTime.now() < deadline else { return false }
                let count = write(fd, bytes.baseAddress!.advanced(by: offset), bytes.count - offset)
                if count > 0 { offset += count; continue }
                if count < 0 && errno == EINTR { continue }
                guard count < 0 && (errno == EAGAIN || errno == EWOULDBLOCK) else { return false }
                var sink = pollfd(fd: fd, events: Int16(POLLOUT), revents: 0)
                if poll(&sink, 1, 100) < 0 && errno != EINTR { return false }
            }
            return true
        }
        if !delivered {
            state.lock()
            connected = false
            state.unlock()
            FileHandle.standardError.write(Data("Mac feed disconnected. Continuing locally.\n".utf8))
        }
    }

    func frame(_ png: Data) {
        guard active, let packet = try? FeedPacket.encode(80, png),
              frameSlot.wait(timeout: .now()) == .success else { return }
        writer.async {
            defer { self.frameSlot.signal() }
            self.send(packet)
        }
    }

    func event(_ event: MacEvent) {
        guard active, let packet = try? FeedPacket.encode(77, event.line()) else { return }
        if event.stage == .installing {
            guard eventSlots.wait(timeout: .now()) == .success else { return }
            writer.async {
                defer { self.eventSlots.signal() }
                self.send(packet)
            }
        } else {
            // Terminal events precede process exit. Never wait indefinitely.
            let done = DispatchSemaphore(value: 0)
            writer.async { self.send(packet); done.signal() }
            _ = done.wait(timeout: .now() + .seconds(3))
        }
    }
}
