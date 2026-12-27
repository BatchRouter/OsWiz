import Foundation

#if os(Linux) && IMPORT_TESTS
import TestOpenSSL

// Linux has no CryptoKit. Bind the system digest API solely in the test
// executable so the same streaming and verification code runs on both OSes.
final class LinuxTestSHA256 {
    private let context: OpaquePointer

    init() {
        guard let ctx = EVP_MD_CTX_new(), EVP_DigestInit_ex(ctx, EVP_sha256(), nil) == 1 else {
            fatalError("Cannot initialize the Linux test digest")
        }
        context = ctx
    }

    deinit { EVP_MD_CTX_free(context) }

    func update(data: Data) {
        let result = data.withUnsafeBytes { (bytes: UnsafeRawBufferPointer) in
            EVP_DigestUpdate(context, bytes.baseAddress, bytes.count)
        }
        guard result == 1 else { fatalError("Cannot update the Linux test digest") }
    }

    func finalize() -> [UInt8] {
        var digest = [UInt8](repeating: 0, count: 32)
        var count: UInt32 = 0
        guard EVP_DigestFinal_ex(context, &digest, &count) == 1, count == 32 else {
            fatalError("Cannot finalize the Linux test digest")
        }
        return digest
    }
}
#endif

// The payload is one MiB of ASCII A followed by xyz. The expected digest
// was calculated independently. These are transport tests, not Apple media.
@main
struct ImportTests {
    static let block = 2048
    static let expected = "555409a4596359b528f1520b2231f6083f3a90a46bf36fe0f314f958c5e0f14a"
    static let payload = Data(repeating: 65, count: 1 << 20) + Data("xyz".utf8)

    static func dual(_ value: Int, _ width: Int = 4) -> Data {
        let bytes = (0..<width).map { UInt8(truncatingIfNeeded: value >> (8 * $0)) }
        return Data(bytes + Array(bytes.reversed()))
    }

    static func entry(_ name: String, _ lba: Int, _ length: Int, _ flags: UInt8) -> Data {
        let id = Data(name.utf8)
        var record = Data(count: 33 + id.count + (1 - id.count % 2))
        record[0] = UInt8(record.count)
        record[2..<10] = dual(lba)
        record[10..<18] = dual(length)
        record[25] = flags
        record[28..<32] = dual(1, 2)
        record[32] = UInt8(id.count)
        record[33..<(33 + id.count)] = id
        return record
    }

    static func fixture(duplicate: Bool = false, single: Bool = false, profile: String = "ShellWiz") -> Data {
        let field = duplicate ? "\"format\":1," : ""
        let manifest = Data("""
        {\(field)"format":1,"boot":["GRUB BIOS","KernelWiz","Linux"],"profile":"\(profile)",
        "files":{"macos/restore.ipsw":{"bytes":\(payload.count),"sha256":"\(expected)"}},
        "macos":{"bytes":\(payload.count),"sha256":"\(expected)","status":"candidate",
        "backend":"apple-virtualization","digest_checked":true}}
        """.utf8)
        var iso = Data(count: 534 * block)
        func put(_ at: Int, _ data: Data) { iso[at..<(at + data.count)] = data }
        let pvd = block * 16
        put(pvd, Data([1, 67, 68, 48, 48, 49, 1]))
        put(pvd + 40, Data(("OSWIZ" + String(repeating: " ", count: 27)).utf8))
        put(pvd + 80, dual(534))
        put(pvd + 128, dual(block, 2))
        put(pvd + 156, entry("\0", 17, block, 2))
        put(block * 17, entry("MACOS", 18, block, 2) + entry("MANIFEST.JSON;1", 19, manifest.count, 0))
        let file = "RESTORE.IPSW;1"
        if single {
            put(block * 18, entry(file, 20, payload.count, 0))
        } else {
            put(block * 18, entry(file, 20, 1 << 20, 128) + entry(file, 532, 3, 0))
        }
        put(block * 19, manifest)
        put(block * 20, payload)
        return iso
    }

    static func run(_ root: URL) throws {
        let fm = FileManager.default
        let image = root.appendingPathComponent("Synthetic.iso")
        let out = root.appendingPathComponent("New copy.ipsw")
        let valid = fixture()
        func reject(_ reason: String, _ attempt: () throws -> Void) throws {
            do { try attempt() } catch {
                let children = try fm.contentsOfDirectory(atPath: root.path)
                guard !children.contains(where: { $0.hasSuffix(".partial") }) else {
                    throw ImportFailure("Leaked partial file after \(reason)")
                }
                return
            }
            throw ImportFailure("Unexpectedly accepted \(reason)")
        }
        func runImport(_ digest: String = expected) throws {
            try importRestore(iso: image, output: out, digest: digest) { _ in }
        }
        for data in [valid, fixture(single: true), fixture(profile: "ShellWiz-UEFI-probe")] {
            try data.write(to: image)
            var seen: [Int] = []
            try importRestore(iso: image, output: out, digest: expected.uppercased()) { seen.append($0) }
            guard try Data(contentsOf: out) == payload, seen == [0, 99, 100] else {
                throw ImportFailure("Incorrect copy or progress")
            }
            try fm.removeItem(at: out)
        }
        print("PASS single and contiguous multi-extent imports")
        try valid.write(to: image)
        try reject("invalid digest") { try runImport("bad") }
        try reject("wrong digest") { try runImport(String(repeating: "0", count: 64)) }
        try fixture(profile: "unknown").write(to: image)
        try reject("unknown profile") { try runImport() }
        for offset in [16 * block + 40, 16 * block + 84, 18 * block + 25] {
            var damaged = valid
            damaged[offset] ^= 1
            try damaged.write(to: image)
            try reject("damage at \(offset)") { try runImport() }
        }
        // Change just the last byte in the second extent. A failure during
        // metadata validation would not demonstrate streaming verification.
        var tampered = valid
        tampered[532 * block + 2] ^= 1
        try tampered.write(to: image)
        var seen: [Int] = []
        do {
            try importRestore(iso: image, output: out, digest: expected) { seen.append($0) }
            throw ImportFailure("Published corrupted IPSW")
        } catch let error as ImportFailure {
            guard error.errorDescription == "IPSW content failed SHA-256 verification",
                  seen == [0, 99] else { throw error }
        }
        var fragmented = valid
        let second = 18 * block + Int(valid[18 * block])
        fragmented[(second + 2)..<(second + 10)] = dual(533)
        try fragmented.write(to: image)
        try reject("fragmentation") { try runImport() }
        try fixture(duplicate: true).write(to: image)
        try reject("duplicate keys") { try runImport() }
        try valid.prefix(18 * block).write(to: image)
        try reject("truncation") { try runImport() }
        guard !fm.fileExists(atPath: out.path) else { throw ImportFailure("Failed import published output") }
        print("PASS digest, metadata, corruption and boundary checks")

        try valid.write(to: image)
        let sentinel = Data("existing".utf8)
        try reject("destination race") {
            try importRestore(iso: image, output: out, digest: expected) { percent in
                if percent == 0 { _ = fm.createFile(atPath: out.path, contents: sentinel) }
            }
        }
        try reject("existing file") { try runImport() }
        guard try Data(contentsOf: out) == sentinel else { throw ImportFailure("Destination replaced") }
        try fm.removeItem(at: out)
        try fm.createSymbolicLink(at: out, withDestinationURL: image)
        try reject("destination symlink") { try runImport() }
        try fm.removeItem(at: out)
        try reject("source replacement") {
            try importRestore(iso: image, output: out, digest: expected) { percent in
                if percent == 0 { try? valid.write(to: image, options: .atomic) }
            }
        }
        guard !fm.fileExists(atPath: out.path) else { throw ImportFailure("Source change ignored") }
        print("PASS exclusive output, source replacement and cleanup")
    }

    static func main() throws {
        let fm = FileManager.default
        let root = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try fm.createDirectory(at: root, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        defer { try? fm.removeItem(at: root) }
        try run(root)
    }
}
