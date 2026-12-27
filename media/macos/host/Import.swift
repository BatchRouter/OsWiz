import Foundation
#if os(macOS)
import CryptoKit
import Darwin
#elseif os(Linux) && IMPORT_TESTS
import Glibc
#else
#error("Build oswiz-import on macOS. Linux supports synthetic tests only.")
#endif

private let sector = 2048
private let chunkSize = 1024 * 1024

struct ImportFailure: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

private func require(_ ok: Bool, _ message: String) throws {
    if !ok { throw ImportFailure(message) }
}

private func systemError(_ operation: String) -> ImportFailure {
    ImportFailure("\(operation): \(String(cString: strerror(errno)))")
}

private struct Entry {
    let name: String
    let start: Int
    let count: Int
    let flags: UInt8
}

// ISO 9660 stores these integers in both byte orders.
private func dual(_ data: Data, _ pos: Int, width: Int = 4) throws -> Int {
    var value = 0
    for i in 0..<width {
        let byte = data[pos + i]
        try require(byte == data[pos + 2 * width - 1 - i], "Inconsistent ISO byte order")
        value |= Int(byte) << (8 * i)
    }
    return value
}

private func record(_ data: Data, at pos: Int, limit: Int) throws -> Entry {
    let size = Int(data[pos])
    try require(size >= 34 && pos + size <= data.count && pos % sector + size <= sector,
                "Invalid ISO directory boundary")
    let length = Int(data[pos + 32])
    let volume = try dual(data, pos + 28, width: 2)
    try require(length > 0 && 33 + length <= size && data[pos + 1] == 0 &&
                data[pos + 26] == 0 && data[pos + 27] == 0 && volume == 1, "Unsupported ISO record")
    let start = try dual(data, pos + 2) * sector
    let count = try dual(data, pos + 10)
    try require(start >= 17 * sector && count > 0 && start + count <= limit, "Extent outside volume")
    let bytes = data[(pos + 33)..<(pos + 33 + length)]
    guard var name = String(bytes: bytes, encoding: .ascii) else {
        throw ImportFailure("Invalid ISO identifier")
    }
    if name.hasSuffix(";1") { name.removeLast(2) }
    return Entry(name: name.lowercased(), start: start, count: count, flags: data[pos + 25])
}

private struct Manifest: Decodable {
    struct Payload: Decodable {
        let bytes: Int
        let sha256: String
    }
    struct Mac: Decodable {
        let bytes: Int
        let sha256: String
        let status: String
        let backend: String
        let digest_checked: Bool
    }
    let format: Int
    let profile: String
    let boot: [String]
    let files: [String: Payload]
    let macos: Mac

    static func validate(_ data: Data, bytes: Int, expected: String) throws {
        // make.py uses plain ASCII keys and values without escapes. A duplicate
        // key disappears during JSON parsing, reducing the number of colons.
        try require(!data.contains(92) && data.allSatisfy { $0 < 128 }, "Unsupported manifest encoding")
        let object = try JSONSerialization.jsonObject(with: data)
        try require(object is [String: Any], "Expected an object manifest")
        let normalized = try JSONSerialization.data(withJSONObject: object)
        try require(data.filter { $0 == 58 }.count == normalized.filter { $0 == 58 }.count,
                    "Duplicate manifest keys")
        let meta = try JSONDecoder().decode(Self.self, from: data)
        guard meta.format == 1, ["ShellWiz", "ShellWiz-UEFI-probe", "ShellWiz-UEFI-load", "ShellWiz-UEFI-start"].contains(meta.profile),
              meta.boot == ["GRUB BIOS", "KernelWiz", "Linux"],
              let file = meta.files["macos/restore.ipsw"],
              meta.macos.status == "candidate", meta.macos.backend == "apple-virtualization",
              meta.macos.digest_checked, file.bytes == bytes, meta.macos.bytes == bytes,
              file.sha256 == expected, meta.macos.sha256 == expected else {
            throw ImportFailure("OsWiz profile, IPSW size or trusted digest mismatch")
        }
    }
}

private struct Disc {
    let fd: Int32
    let size: Int

    func read(_ start: Int, _ count: Int) throws -> Data {
        try require(count > 0 && count <= chunkSize && start >= 0 && start <= size - count,
                    "Invalid or oversized optical read")
        var data = Data(count: count)
        try data.withUnsafeMutableBytes { (buffer: UnsafeMutableRawBufferPointer) in
            var done = 0
            while done < count {
                let n = pread(fd, buffer.baseAddress!.advanced(by: done), count - done, off_t(start + done))
                if n < 0 && errno == EINTR { continue }
                if n < 0 { throw systemError("Reading ISO") }
                try require(n > 0, "Short read from ISO")
                done += n
            }
        }
        return data
    }

    private func contents(_ dir: Entry, limit: Int) throws -> [Entry] {
        try require(dir.flags == 2, "Expected a single ISO directory")
        let data = try read(dir.start, dir.count)
        var entries: [Entry] = []
        var pos = 0
        while pos < data.count {
            let length = Int(data[pos])
            if length == 0 {
                let end = min(data.count, pos + sector - pos % sector)
                try require(data[pos..<end].allSatisfy { $0 == 0 }, "Invalid ISO padding")
                pos = end
            } else {
                entries.append(try record(data, at: pos, limit: limit))
                pos += length
            }
        }
        return entries
    }

    private func unique(_ entries: [Entry], _ name: String) throws -> Entry {
        let hits = entries.filter { $0.name == name }
        guard hits.count == 1 else { throw ImportFailure("Missing or duplicate \(name)") }
        return hits[0]
    }

    func restore(expected: String) throws -> Entry {
        let pvd = try read(16 * sector, sector)
        let block = try dual(pvd, 128, width: 2)
        let limit = try dual(pvd, 80) * sector
        let label = "OSWIZ" + String(repeating: " ", count: 27)
        try require(pvd.prefix(7) == Data([1, 67, 68, 48, 48, 49, 1]) &&
                    pvd[40..<72] == Data(label.utf8) && block == sector && limit <= size,
                    "Invalid or truncated OsWiz ISO")
        let root = try record(pvd, at: 156, limit: limit)
        let entries = try contents(root, limit: limit)
        let manifest = try unique(entries, "manifest.json")
        try require(manifest.flags == 0 && manifest.count <= 65536, "Unsupported manifest record")
        let directory = try unique(entries, "macos")
        let children = try contents(directory, limit: limit)
        let hits = children.indices.filter { children[$0].name == "restore.ipsw" }
        guard let first = hits.first, let last = hits.last, hits.count == last - first + 1 else {
            throw ImportFailure("Missing or interleaved IPSW")
        }
        let start = children[first].start
        var end = start
        for index in hits {
            let part = children[index]
            let more = index != last
            try require(part.start == end && part.flags == (more ? 128 : 0) &&
                        (!more || part.count % sector == 0), "Incomplete or fragmented IPSW")
            end += part.count
        }
        for item in [root, manifest, directory] {
            try require(end <= item.start || start >= item.start + item.count, "Overlapping ISO metadata")
        }
        try Manifest.validate(read(manifest.start, manifest.count), bytes: end - start, expected: expected)
        return Entry(name: "restore.ipsw", start: start, count: end - start, flags: 0)
    }
}

private func unchanged(_ before: stat, _ after: stat) -> Bool {
    #if os(macOS)
    let (m1, m2, c1, c2) = (before.st_mtimespec, after.st_mtimespec, before.st_ctimespec, after.st_ctimespec)
    #else
    let (m1, m2, c1, c2) = (before.st_mtim, after.st_mtim, before.st_ctim, after.st_ctim)
    #endif
    return before.st_dev == after.st_dev && before.st_ino == after.st_ino && before.st_size == after.st_size &&
        m1.tv_sec == m2.tv_sec && m1.tv_nsec == m2.tv_nsec && c1.tv_sec == c2.tv_sec && c1.tv_nsec == c2.tv_nsec
}

func importRestore(iso: URL, output: URL, digest: String, progress: (Int) -> Void) throws {
    try require(digest.utf8.count == 64 && digest.utf8.allSatisfy {
        (48...57).contains($0) || (65...70).contains($0) || (97...102).contains($0)
    }, "Supply an independent 64-digit hexadecimal SHA-256")
    let expected = digest.lowercased()
    try require(iso.isFileURL && output.isFileURL && output.pathExtension.lowercased() == "ipsw",
                "Expected a local ISO and new .ipsw destination")
    var before = stat()
    try require(lstat(iso.path, &before) == 0 && before.st_mode & S_IFMT == S_IFREG,
                "Expected a regular ISO file without a symlink")
    let fd = open(iso.path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK)
    guard fd >= 0 else { throw systemError("Opening ISO") }
    defer { close(fd) }
    var current = stat()
    try require(fstat(fd, &current) == 0 && unchanged(before, current), "ISO changed while opening")
    let disc = Disc(fd: fd, size: Int(before.st_size))
    let source = try disc.restore(expected: expected)

    let parent = output.deletingLastPathComponent()
    let dir = open(parent.path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
    guard dir >= 0 else { throw systemError("Opening destination directory") }
    defer { close(dir) }
    try require(fstat(dir, &current) == 0 && current.st_uid == geteuid() && current.st_mode & 0o022 == 0,
                "Choose a directory you own without group or public write access")
    let name = output.lastPathComponent
    try require(fstatat(dir, name, &current, AT_SYMLINK_NOFOLLOW) != 0 && errno == ENOENT,
                "Choose a new IPSW file")
    let temp = ".oswiz-\(UUID().uuidString).partial"
    let staged = openat(dir, temp, O_CREAT | O_EXCL | O_WRONLY | O_CLOEXEC | O_NOFOLLOW, 0o600)
    guard staged >= 0 else { throw systemError("Creating private staging file") }
    defer {
        close(staged)
        unlinkat(dir, temp, 0)
    }

    #if os(Linux) && IMPORT_TESTS
    let hash = LinuxTestSHA256()
    #else
    var hash = SHA256()
    #endif
    var done = 0
    var percent = 0
    progress(0)
    while done < source.count {
        let data = try disc.read(source.start + done, min(chunkSize, source.count - done))
        hash.update(data: data)
        try data.withUnsafeBytes { (buffer: UnsafeRawBufferPointer) in
            var offset = 0
            while offset < buffer.count {
                let n = write(staged, buffer.baseAddress!.advanced(by: offset), buffer.count - offset)
                if n < 0 && errno == EINTR { continue }
                if n < 0 { throw systemError("Writing IPSW") }
                try require(n > 0, "Short write to staging file")
                offset += n
            }
        }
        done += data.count
        let next = done * 100 / source.count
        if next > percent && next < 100 { percent = next; progress(next) }
    }
    let actual = hash.finalize().map { String(format: "%02x", $0) }.joined()
    try require(actual == expected, "IPSW content failed SHA-256 verification")
    guard fsync(staged) == 0 else { throw systemError("Synchronizing staging file") }
    var file = stat()
    try require(fstat(staged, &file) == 0 && file.st_size == off_t(source.count) && file.st_nlink == 1 &&
                fstatat(dir, temp, &current, AT_SYMLINK_NOFOLLOW) == 0 && unchanged(file, current),
                "Staging file changed")
    try require(fstat(fd, &current) == 0 && unchanged(before, current) &&
                lstat(iso.path, &current) == 0 && unchanged(before, current), "Source ISO changed")
    guard linkat(dir, temp, dir, name, 0) == 0 else { throw systemError("Publishing verified IPSW") }
    progress(100)
}

#if !IMPORT_TESTS
@main
struct ImportCLI {
    static func main() {
        do {
            let args = CommandLine.arguments
            try require(geteuid() != 0, "Run this helper as a regular user")
            try require(args.count == 5 && args[3] == "--sha256",
                        "Usage: oswiz-import IMAGE.iso NEW.ipsw --sha256 EXPECTED_IPSW_SHA256")
            try importRestore(iso: URL(fileURLWithPath: args[1]), output: URL(fileURLWithPath: args[2]),
                              digest: args[4]) { percent in
                FileHandle.standardError.write(Data("\rImporting IPSW \(percent)%".utf8))
            }
            print("\nVerified and exported \(args[2])")
        } catch {
            FileHandle.standardError.write(Data("\noswiz-import: \(error.localizedDescription)\n".utf8))
            exit(1)
        }
    }
}
#endif
