import Foundation
#if os(macOS)
import Darwin
import Virtualization
#else
import Glibc
#endif

// The VM is untrusted. Only publish complete, bounded WZM1 records. Never
// forward host input unless it targets an already published window revision.
struct AppRelay {
    let mode: WindowLink
    let frames: Int32
    let buttons: Int32?
    private var owner: UInt32?
    private var sequence: UInt32 = 0
    private var sizes: [UInt32: (width: Int, height: Int, revision: UInt32)] = [:]
    private var pending = Data()

    init(mode: WindowLink, frames: Int32 = 4, buttons: Int32 = 5) throws {
        self.mode = mode
        self.frames = frames
        self.buttons = mode == .buttons ? buttons : nil
        func check(_ fd: Int32, _ direction: Int32) throws {
            var info = stat()
            let flags = fcntl(fd, F_GETFL)
            guard flags >= 0, flags & O_ACCMODE == direction,
                  fstat(fd, &info) == 0, info.st_mode & S_IFMT == S_IFIFO else {
                throw LinkFailure("Window mode needs a dedicated pipe on descriptor \(fd).")
            }
        }
        try check(frames, O_WRONLY)
        if let input = self.buttons { try check(input, O_RDONLY) }
    }

    private func send(_ data: Data, to fd: Int32) throws {
        try data.withUnsafeBytes { (bytes: UnsafeRawBufferPointer) in
            var offset = 0
            while offset < bytes.count {
                var sink = pollfd(fd: fd, events: Int16(POLLOUT), revents: 0)
                guard poll(&sink, 1, 15000) == 1 else { throw LinkFailure("Window output stalled.") }
                let count = write(fd, bytes.baseAddress!.advanced(by: offset), bytes.count - offset)
                if count < 0 && (errno == EINTR || errno == EAGAIN) { continue }
                guard count > 0 else { throw LinkFailure("Window output closed.") }
                offset += count
            }
        }
    }

    private mutating func reverse(_ fd: Int32, to socket: Int32) throws {
        let remaining = 20 - pending.count
        var buffer = [UInt8](repeating: 0, count: remaining)
        let count = read(fd, &buffer, remaining)
        guard count > 0 else { throw LinkFailure("Button pipe closed.") }
        pending.append(contentsOf: buffer.prefix(count))
        guard pending.count == 20 else { return }
        defer { pending.removeAll(keepingCapacity: true) }
        let request = try ButtonRequest(pending)
        guard request.pid == owner, let target = sizes[request.id],
              target.revision == request.revision, request.x < target.width,
              request.y < target.height else { return }
        try send(pending, to: socket)
    }

    private mutating func readPart(_ fd: Int32, count: Int) throws -> Data? {
        var data = Data(count: count)
        var offset = 0
        while offset < count {
            var sources = [pollfd(fd: fd, events: Int16(POLLIN), revents: 0),
                           pollfd(fd: buttons ?? -1, events: Int16(POLLIN), revents: 0)]
            let ready = poll(&sources, 2, 150000)
            if ready < 0 && errno == EINTR { continue }
            guard ready > 0 else { throw LinkFailure("Window provider unavailable.") }
            if sources[0].revents == 0 {
                if let buttons { try reverse(buttons, to: fd) }
                continue
            }
            if let buttons, sources[1].revents & Int16(POLLIN) != 0 { try reverse(buttons, to: fd) }
            let n = data.withUnsafeMutableBytes { (raw: UnsafeMutableRawBufferPointer) in
                read(fd, raw.baseAddress!.advanced(by: offset), count - offset)
            }
            if n < 0 && (errno == EINTR || errno == EAGAIN) { continue }
            if n == 0 && offset == 0 { return nil }
            guard n > 0 else { throw LinkFailure("Truncated input.") }
            offset += n
        }
        return data
    }

    mutating func run(_ socket: Int32) throws {
        for fd in [socket, frames] {
            let flags = fcntl(fd, F_GETFL)
            guard flags >= 0, fcntl(fd, F_SETFL, flags | O_NONBLOCK) == 0 else {
                throw LinkFailure("Cannot configure window transport.")
            }
        }
        try send(mode.greeting, to: socket)
        while let header = try readPart(socket, count: 40) {
            func u32(_ i: Int) -> UInt32 {
                header.withUnsafeBytes { UInt32(littleEndian: $0.loadUnaligned(fromByteOffset: i, as: UInt32.self)) }
            }
            func u16(_ i: Int) -> Int { Int(header[i]) | Int(header[i + 1]) << 8 }
            let pid = u32(4), id = u32(8), seq = u32(12), op = u32(36)
            let w = u16(24), h = u16(26), x = u16(28), y = u16(30), dw = u16(32), dh = u16(34)
            let old = sizes[id]
            guard header.starts(with: "WZM1".utf8), pid > 0, id > 0, owner == nil || owner == pid,
                  sequence < UInt32.max, seq == sequence + 1, (1...4).contains(op),
                  old == nil ? (op == 1 && sizes.count < 4) : old!.width > 0 else {
                throw LinkFailure("Invalid window identity or sequence.")
            }
            if op == 4 {
                guard header[16..<36].allSatisfy({ $0 == 0 }) else { throw LinkFailure("Invalid close.") }
            } else {
                guard (1...2048).contains(w), (1...1536).contains(h),
                      op == 1 ? (w == dw && h == dh) : (old?.width == w && old?.height == h),
                      x + dw <= w, y + dh <= h,
                      op == 3 ? (x + y + dw + dh == 0) : (dw > 0 && dh > 0) else {
                    throw LinkFailure("Invalid window geometry.")
                }
            }
            let length = dw * dh * 4
            guard let body = try readPart(socket, count: length) else { throw LinkFailure("Missing pixels.") }
            try send(header, to: frames)
            try send(body, to: frames)
            owner = pid
            sequence = seq
            sizes[id] = (w, h, seq)
        }
        guard sequence > 0, sizes.values.allSatisfy({ $0.width == 0 }) else {
            throw LinkFailure("Window provider disconnected early.")
        }
    }
}

#if os(macOS)
final class AppListener: NSObject, VZVirtioSocketListenerDelegate {
    private let listener = VZVirtioSocketListener()
    private let relay: AppRelay
    private var accepted = false

    init(_ relay: AppRelay, device: VZVirtioSocketDevice) {
        self.relay = relay
        super.init()
        listener.delegate = self
        device.setSocketListener(listener, forPort: relay.mode.port)
    }

    func listener(_ sender: VZVirtioSocketListener, shouldAcceptNewConnection connection: VZVirtioSocketConnection,
                  from device: VZVirtioSocketDevice) -> Bool {
        guard !accepted, sender === listener, connection.destinationPort == relay.mode.port else { return false }
        accepted = true
        // Return before using the accepted connection. Keep its owning VZ
        // object alive until all background I/O has stopped.
        DispatchQueue.main.async {
            device.removeSocketListener(forPort: self.relay.mode.port)
            let fd = connection.fileDescriptor
            DispatchQueue.global(qos: .userInitiated).async {
                var session = self.relay
                do {
                    try session.run(fd)
                    print("Mac window session complete.")
                } catch {
                    FileHandle.standardError.write(Data("Mac window session ended early.\n".utf8))
                }
                close(session.frames)
                if let input = session.buttons { close(input) }
                DispatchQueue.main.async { connection.close() }
            }
        }
        return true
    }
}
#endif
