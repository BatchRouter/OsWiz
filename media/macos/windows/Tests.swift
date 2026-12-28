import Foundation

private func reject<T>(_ operation: () throws -> T) throws {
    do { _ = try operation() } catch is WindowError { return }
    throw WindowError("Invalid input accepted.")
}

private func equal<T: Equatable>(_ actual: T, _ expected: T) throws {
    guard actual == expected else { throw WindowError("Unexpected value \(actual), expected \(expected).") }
}

private func update(_ publisher: inout Publisher, _ id: UInt32, _ frame: Bounds,
                    _ data: Data, stride: Int? = nil) throws -> Data? {
    try data.withUnsafeBytes { bytes in
        try publisher.update(id, frame: frame, rows: bytes, stride: stride ?? frame.width * 4)
    }
}

private func solid(_ bounds: Bounds, _ bgra: UInt32) -> Data {
    var data = Data(count: bounds.width * bounds.height * 4)
    data.withUnsafeMutableBytes { (bytes: UnsafeMutableRawBufferPointer) in
        for offset in stride(from: 0, to: bytes.count, by: 4) {
            bytes.storeBytes(of: bgra.littleEndian, toByteOffset: offset, as: UInt32.self)
        }
    }
    return data
}

private func fixture() throws -> Data {
    var p = Publisher(try Selection(["capture", "org.example.Fixture", "2145", "101,202", "5"]))
    let a = try Bounds(50, 80, 320, 176), b = try Bounds(430, 100, 240, 160)
    let moved = try Bounds(422, 340, 240, 160), resized = try Bounds(422, 340, 300, 180)
    var blue = solid(a, 0xff2869af)
    let green = solid(b, 0xff179677)
    var data = try update(&p, 101, a, blue)!
    data.append(try update(&p, 202, b, green)!)
    for y in 40..<80 {
        for x in 20..<110 {
            let at = (y * 320 + x) * 4
            blue[at..<(at + 4)] = Data([0x38, 0xce, 0xff, 0xff])
        }
    }
    data.append(try update(&p, 101, a, blue)!)
    data.append(try update(&p, 202, moved, green)!)
    data.append(try update(&p, 202, resized, solid(resized, 0xff8a508e))!)
    data.append(p.close(101)!)
    data.append(p.close(202)!)
    return data
}

@main
struct Tests {
    static func main() throws {
        let args = ["capture", "org.example.Test", "123", "92,93", "2"]
        for mode in ["capture", "share", "capture-buttons", "vsock", "vsock-buttons"] {
            let choice = try Selection([mode] + args.dropFirst())
            try equal(choice.needsButtonPipe, mode == "capture-buttons")
            var prompts = 0
            try choice.approveIfNeeded { _ in prompts += 1; return true }
            try equal(prompts, mode == "capture" ? 0 : 1)
            if mode != "capture" {
                try reject { try choice.approveIfNeeded { _ in false } }
                try reject { try choice.approveIfNeeded { _ in throw WindowError("Unavailable.") } }
            }
        }
        let shared = try Selection(["share"] + args.dropFirst())
        try equal(shared.buttons, false)
        try equal(shared.link, nil)
        try reject { try Selection(["share-buttons"] + args.dropFirst()) }
        print("PASS view-only pipe sharing, cancellation, local capture and button pipe policy")
        try equal(try Selection(args).link, nil)
        try equal(try Selection(["vsock"] + args.dropFirst()).link, .view)
        let linked = try Selection(["vsock-buttons"] + args.dropFirst())
        try equal(linked.link, .buttons)
        try equal(linked.buttons, true)
        try equal(WindowLink.view.address(family: 40), Data([12,40,0,0,47,194,0,0,2,0,0,0]))
        try equal(WindowLink.buttons.address(family: 40), Data([12,40,0,0,48,194,0,0,2,0,0,0]))
        print("PASS guest socket selection and packed Darwin guest-to-host addresses")
        for (index, bad) in [(0, "all"), (1, "*"), (1, "bad..name"), (2, "0"), (2, "-1"),
                             (3, "0"), (3, "1,2,3,4,5"), (3, "1,1"), (3, "1,"), (3, "9;rm"),
                             (4, "0"), (4, "301")] {
            var invalid = args
            invalid[index] = bad
            try reject { try Selection(invalid) }
        }
        var p = Publisher(try Selection(args))
        try equal(p.accepts(92, bundle: args[1], pid: 123, layer: 0, onScreen: true), true)
        for (id, app, pid, layer, visible) in [(UInt32(94), args[1], UInt32(123), 0, true),
                                                (92, "org.example.Other", 123, 0, true),
                                                (92, args[1], 124, 0, true), (92, args[1], 123, 1, true),
                                                (92, args[1], 123, 0, false)] {
            try equal(p.accepts(id, bundle: app, pid: pid, layer: layer, onScreen: visible), false)
        }
        print("PASS explicit application, process, window, visibility and layer selection")
        try reject { try Bounds(0, 0, 2049, 1) }
        try reject { try Bounds(0, 0, 1, 1537) }
        let bounds = try Bounds(-8, 24, 2, 2)
        var pixels = Data(0..<24)
        try reject { try update(&p, 92, bounds, Data(count: 15)) }
        try reject { try update(&p, 92, bounds, pixels, stride: 7) }
        let full = try update(&p, 92, bounds, pixels, stride: 12)!
        func button(_ pid: UInt32 = 123, _ id: UInt32 = 92, _ revision: UInt32 = 1,
                    _ xy: UInt32 = 0x10001) throws -> ButtonRequest {
            var data = Data("WZB1".utf8)
            for value in [pid, id, revision, xy] {
                var word = value.littleEndian
                withUnsafeBytes(of: &word) { data.append(contentsOf: $0) }
            }
            return try ButtonRequest(data)
        }
        try reject { try ButtonRequest(Data(count: 20)) }
        try reject { try ButtonRequest(Data("WZB1".utf8)) }
        try equal(p.consume(try button(), current: bounds), false)
        var interactive = Publisher(try Selection(["capture-buttons"] + args.dropFirst()))
        _ = try update(&interactive, 92, bounds, pixels, stride: 12)
        _ = try update(&interactive, 93, bounds, pixels, stride: 12)
        for invalid in try [button(99), button(123, 94), button(123, 93), button(123, 92, 0),
                            button(123, 92, 1, 2), button(123, 92, 1, 0x20000)] {
            try equal(interactive.consume(invalid, current: bounds), false)
        }
        try equal(interactive.consume(try button(), current: Bounds(-7, 24, 2, 2)), false)
        try equal(interactive.consume(try button(), current: bounds), true)
        try equal(interactive.consume(try button(), current: bounds), false)
        _ = interactive.close(93)
        try equal(interactive.consume(try button(123, 93, 3), current: bounds), false)
        print("PASS opt-in button routing, bounds, stale revisions, replay and retirement")
        try equal(full.count, 56)
        try equal(full[16..<20], Data([248, 255, 255, 255]))
        try equal(full.suffix(16), Data(0..<8) + Data(12..<20))
        pixels[8] = 88
        try equal(try update(&p, 92, bounds, pixels, stride: 12), nil)
        pixels[19] = 77
        let patch = try update(&p, 92, bounds, pixels, stride: 12)!
        try equal(patch[12], 2)
        try equal(patch[28..<40], Data([1,0,1,0,1,0,1,0,2,0,0,0]))
        try equal(patch.suffix(4), Data([16,17,18,77]))
        try equal(p.close(92)?.count, 40)
        try equal(p.close(92), nil)
        try reject { try update(&p, 92, bounds, pixels) }
        try equal(p.active, [93])
        print("PASS signed geometry, bounded reads, row padding, suppression, patch and retirement")
        let stream = try fixture()
        var at = 0
        for (i, op) in [1, 1, 2, 3, 1, 4, 4].enumerated() {
            try equal(stream[at..<(at + 4)], Data("WZM1".utf8))
            try equal(stream[at + 12], UInt8(i + 1))
            try equal(stream[at + 36], UInt8(op))
            at += 40 + [320 * 176, 240 * 160, 90 * 40, 0, 300 * 180, 0, 0][i] * 4
        }
        try equal(at, stream.count)
        print("PASS two synthetic windows, movement, resize, independent closure and sequence")
        if CommandLine.arguments.count == 3 && CommandLine.arguments[1] == "--fixture" {
            try stream.write(to: URL(fileURLWithPath: CommandLine.arguments[2]), options: .withoutOverwriting)
        }
    }
}
