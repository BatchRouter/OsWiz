import Foundation

struct WindowError: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

struct Selection {
    private let requiresApproval: Bool
    let buttons: Bool
    let link: WindowLink?
    var needsButtonPipe: Bool { buttons && link == nil }
    let bundle: String
    let pid: UInt32
    let windows: [UInt32]
    let samples: Int

    static func validBundle(_ value: String) -> Bool {
        let segments = value.split(separator: ".", omittingEmptySubsequences: false)
        return value.utf8.count <= 255 && segments.count >= 2 && segments.allSatisfy {
            !$0.isEmpty && $0.utf8.allSatisfy {
                (65...90).contains($0) || (97...122).contains($0) || (48...57).contains($0) || $0 == 45
            }
        }
    }

    init(_ args: [String]) throws {
        guard args.count == 5, ["capture", "share", "capture-buttons", "vsock", "vsock-buttons"].contains(args[0]), Self.validBundle(args[1]),
              let process = Int32(args[2]), process > 0, String(process) == args[2],
              let count = Int(args[4]), (1...300).contains(count), String(count) == args[4] else {
            throw WindowError("Usage: oswiz-windows list BUNDLE_ID | capture|share|capture-buttons|vsock|vsock-buttons BUNDLE_ID PID WINDOW_IDS SAMPLES")
        }
        let ids = args[3].split(separator: ",", omittingEmptySubsequences: false)
        guard (1...4).contains(ids.count) else { throw WindowError("Select one to four windows.") }
        windows = try ids.map {
            guard let id = UInt32($0), id > 0, String(id) == $0 else { throw WindowError("Invalid window ID.") }
            return id
        }
        guard Set(windows).count == windows.count else { throw WindowError("Duplicate window ID.") }
        bundle = args[1]
        requiresApproval = args[0] != "capture"
        buttons = args[0].hasSuffix("-buttons")
        link = args[0].hasPrefix("vsock") ? (buttons ? .buttons : .view) : nil
        pid = UInt32(process)
        samples = count
    }

    func approveIfNeeded(_ prompt: (Selection) throws -> Bool) throws {
        if requiresApproval {
            guard try prompt(self) else { throw WindowError("Cancelled.") }
        }
    }
}

struct ButtonRequest {
    let pid, id, revision: UInt32
    let x, y: Int

    init(_ data: Data) throws {
        guard data.count == 20, data.starts(with: "WZB1".utf8) else {
            throw WindowError("Invalid button packet.")
        }
        func field(_ offset: Int) -> UInt32 {
            data.withUnsafeBytes { UInt32(littleEndian: $0.loadUnaligned(fromByteOffset: offset, as: UInt32.self)) }
        }
        pid = field(4)
        id = field(8)
        revision = field(12)
        x = Int(field(16) & 65535)
        y = Int(field(16) >> 16)
    }
}

struct Bounds: Equatable {
    let x, y: Int32
    let width, height: Int

    init(_ x: Int32, _ y: Int32, _ width: Int, _ height: Int) throws {
        guard (1...2048).contains(width), (1...1536).contains(height) else {
            throw WindowError("Resize the window to at most 2048 × 1536 points.")
        }
        self.x = x
        self.y = y
        self.width = width
        self.height = height
    }
}

private struct Snapshot {
    let frame: Bounds
    let bytes: Data

    // Strip every byte of row padding before retaining or publishing a frame.
    init(_ frame: Bounds, _ rows: UnsafeRawBufferPointer, stride: Int) throws {
        let pitch = frame.width * 4
        guard stride >= pitch, stride <= rows.count / frame.height,
              let base = rows.baseAddress?.assumingMemoryBound(to: UInt8.self) else {
            throw WindowError("Incomplete BGRA buffer.")
        }
        var result = Data(capacity: pitch * frame.height)
        for y in 0..<frame.height { result.append(base.advanced(by: y * stride), count: pitch) }
        self.frame = frame
        self.bytes = result
    }

    // One exact bounding box, even if several disjoint subregions changed.
    func difference(from old: Snapshot) -> (Int, Int, Int, Int)? {
        let w = frame.width, h = frame.height
        var left = w, right = -1, top = h, bottom = -1
        bytes.withUnsafeBytes { (a: UnsafeRawBufferPointer) in
            old.bytes.withUnsafeBytes { (b: UnsafeRawBufferPointer) in
                for y in 0..<h {
                    let offset = y * w * 4
                    guard memcmp(a.baseAddress! + offset, b.baseAddress! + offset, w * 4) != 0 else { continue }
                    top = min(top, y)
                    bottom = y
                    for x in 0..<w {
                        let pos = offset + x * 4
                        if a.loadUnaligned(fromByteOffset: pos, as: UInt32.self) !=
                            b.loadUnaligned(fromByteOffset: pos, as: UInt32.self) {
                            left = min(left, x)
                            right = max(right, x)
                        }
                    }
                }
            }
        }
        return right < left ? nil : (left, top, right - left + 1, bottom - top + 1)
    }
}

private extension Data {
    mutating func little<T: FixedWidthInteger>(_ n: T) {
        var value = n.littleEndian
        Swift.withUnsafeBytes(of: &value) { append(contentsOf: $0) }
    }
}

struct Publisher {
    let selection: Selection
    private var previous: [UInt32: Snapshot] = [:]
    private var revisions: [UInt32: UInt32] = [:]
    private var sequence: UInt32 = 0
    private(set) var active: [UInt32]

    init(_ selection: Selection) {
        self.selection = selection
        active = selection.windows
    }

    func accepts(_ id: UInt32, bundle: String, pid: UInt32, layer: Int, onScreen: Bool) -> Bool {
        active.contains(id) && selection.bundle == bundle && selection.pid == pid && layer == 0 && onScreen
    }

    private mutating func header(_ id: UInt32, op: UInt32, frame: Bounds?,
                                 damage: (Int, Int, Int, Int) = (0, 0, 0, 0)) -> Data {
        sequence += 1
        if selection.buttons { revisions[id] = sequence }
        var data = Data("WZM1".utf8)
        data.little(selection.pid)
        data.little(id)
        data.little(sequence)
        data.little(frame?.x ?? 0)
        data.little(frame?.y ?? 0)
        for value in [frame?.width ?? 0, frame?.height ?? 0, damage.0, damage.1, damage.2, damage.3] {
            data.little(UInt16(value))
        }
        data.little(op)
        return data
    }

    mutating func update(_ id: UInt32, frame: Bounds, rows: UnsafeRawBufferPointer, stride: Int) throws -> Data? {
        guard active.contains(id) else { throw WindowError("Unselected or retired window.") }
        let next = try Snapshot(frame, rows, stride: stride)
        let old = previous.updateValue(next, forKey: id)
        guard let old, old.frame.width == frame.width, old.frame.height == frame.height else {
            return header(id, op: 1, frame: frame, damage: (0, 0, frame.width, frame.height)) + next.bytes
        }
        guard let box = next.difference(from: old) else {
            return frame == old.frame ? nil : header(id, op: 3, frame: frame)
        }
        var data = header(id, op: 2, frame: frame, damage: box)
        for row in box.1..<(box.1 + box.3) {
            let start = (frame.width * row + box.0) * 4
            data.append(next.bytes[start..<(start + box.2 * 4)])
        }
        return data
    }

    mutating func close(_ id: UInt32) -> Data? {
        active.removeAll { $0 == id }
        guard previous.removeValue(forKey: id) != nil else { return nil }
        return header(id, op: 4, frame: nil)
    }

    // At most one activation attempt per displayed revision. A stale or
    // retired window must never inherit an action from a different surface.
    mutating func consume(_ button: ButtonRequest, current: Bounds) -> Bool {
        guard selection.buttons, selection.pid == button.pid, active.contains(button.id),
              revisions[button.id] == button.revision, previous[button.id]?.frame == current,
              button.x < current.width, button.y < current.height else { return false }
        revisions.removeValue(forKey: button.id)
        return true
    }
}
