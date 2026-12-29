import Foundation
#if canImport(Darwin)
import Darwin
#else
import Glibc
#endif

// Local diagnostics only. A display update cannot establish guest readiness.
struct DisplayTrace {
    enum Phase: String { case attached, started, reconfigured }
    private let origin: UInt64

    init?(setting: String?, now: UInt64) {
        guard setting == "1" else { return nil }
        origin = now
    }

    func line(_ phase: Phase, size: CGSize?, now: UInt64) -> String {
        let milliseconds = (max(origin, now) - origin) / 1_000_000
        let pixels: String
        if let size, let width = Int(exactly: size.width), let height = Int(exactly: size.height),
           width > 0, height > 0 {
            pixels = "\(width)x\(height)"
        } else {
            pixels = "unavailable"
        }
        return "oswiz-display +\(milliseconds)ms \(phase.rawValue) pixels=\(pixels)\n"
    }
}

// Emit only fixed text. Framework errors, local paths and guest identifiers
// belong in local diagnostics, never in the installer's event stream.
struct MacEvent: Encodable {
    enum Stage: String, Encodable {
        case installing, installed, setup, running, stopped, failed
    }

    let stage: Stage
    let progress: Double
    let message: String

    init(_ stage: Stage, fraction: Double = 0) {
        self.stage = stage
        switch stage {
        case .installing:
            progress = fraction
            message = "Restoring macOS on the Mac."
        case .failed:
            progress = fraction
            message = "Mac operation failed. Check the Mac terminal for details."
        case .installed:
            progress = 1
            message = "Restore complete. Boot the VM to continue setup."
        case .setup:
            progress = 1
            message = "VM started. Complete Setup Assistant in the Mac window when it appears."
        case .running:
            progress = 1
            message = "Mac VM started."
        case .stopped:
            progress = 1
            message = "Mac VM shut down."
        }
    }

    func line() throws -> Data {
        guard (0.0...1.0).contains(progress) else { throw HostError("Invalid installer fraction.") }
        return try Data("OSWIZ_MAC_EVENT ".utf8) + JSONEncoder().encode(self) + Data([10])
    }

    func emit() {
        guard let data = try? line() else { return }
        fflush(stdout)
        // A disconnected monitor must not abort a restore.
        try? FileHandle.standardOutput.write(contentsOf: data)
    }
}

enum BootMode: String {
    case standard = ""
    case recovery = "--recovery"
    case guestTools = "--guest-tools"
    case appWindows = "--app-windows"
    case appButtons = "--app-buttons"
}

// Never encode these launch-only settings in Installed.plist.
struct BootResources {
    static let gib: UInt64 = 1 << 30
    var cpus: Int?
    var memory: UInt64?
    var requested: Bool { cpus != nil || memory != nil }

    func resolve(_ saved: Identity, activeCPUs: Int, physical: UInt64,
                 available: @autoclosure () -> UInt64?) throws -> Identity {
        let count = cpus ?? saved.cpus
        let bytes = memory ?? saved.memory
        guard count >= saved.cpus, bytes >= saved.memory else {
            throw HostError("Cannot reduce saved resources (\(saved.cpus) CPUs, \(saved.memory) bytes).")
        }
        if count > saved.cpus {
            let active = max(0, activeCPUs)
            let quarter = active / 4 + (active.isMultiple(of: 4) ? 0 : 1)
            let limit = max(0, active - max(2, quarter))
            guard count <= limit else {
                throw HostError("CPU increase would leave too little for the Mac. Limit: \(limit) CPUs.")
            }
        }
        if bytes > saved.memory {
            guard let estimate = available() else {
                throw HostError("Cannot estimate available Mac memory. Omit --memory-gib to boot as saved.")
            }
            let reserve = max(4 * Self.gib, physical / 4)
            let limit = min(physical - min(physical, reserve), estimate - min(estimate, 2 * Self.gib))
            guard bytes <= limit else {
                throw HostError("Memory increase would leave too little for the Mac. Current limit: \(limit / Self.gib) GiB.")
            }
        }
        return Identity(hardware: saved.hardware, machine: saved.machine, address: saved.address,
                        cpus: count, memory: bytes)
    }
}

enum Command {
    case capabilities
    case inspect(URL)
    case install(URL, URL)
    case check(URL)
    case boot(URL, mode: BootMode, resources: BootResources)

    init(_ args: [String]) throws {
        if args == ["capabilities"] {
            self = .capabilities
            return
        }
        guard !args.contains("") else { throw HostError("Empty file path.") }
        if args.count == 2 && args[0] == "check" {
            self = .check(URL(fileURLWithPath: args[1]))
            return
        }
        let usage = HostError("Usage: oswiz-mac capabilities | inspect IMAGE.ipsw | install IMAGE.ipsw NEW_BUNDLE | check BUNDLE | boot BUNDLE [--recovery | --guest-tools | --app-windows | --app-buttons] [--cpus N] [--memory-gib N]")
        if args.first == "boot", args.count >= 2, !args[1].hasPrefix("--") {
            var mode = BootMode.standard
            var resources = BootResources()
            var options = args.dropFirst(2).makeIterator()
            while let flag = options.next() {
                if let selected = BootMode(rawValue: flag), mode == .standard {
                    mode = selected
                    continue
                }
                guard let raw = options.next(), raw.utf8.allSatisfy({ (48...57).contains($0) }),
                      let value = UInt64(raw), value > 0 else { throw usage }
                switch flag {
                case "--cpus" where resources.cpus == nil && value <= UInt64(Int.max):
                    resources.cpus = Int(value)
                case "--memory-gib" where resources.memory == nil && value <= UInt64.max / BootResources.gib:
                    resources.memory = value * BootResources.gib
                default: throw usage
                }
            }
            self = .boot(URL(fileURLWithPath: args[1]), mode: mode, resources: resources)
            return
        }
        guard (args.count == 2 && args[0] == "inspect") ||
              (args.count == 3 && args[0] == "install") else {
            throw usage
        }
        let image = URL(fileURLWithPath: args[1])
        guard image.pathExtension.lowercased() == "ipsw" else {
            throw HostError("Supply a local Apple silicon restore image (.ipsw).")
        }
        try checkFile(image)
        if args.count == 2 {
            self = .inspect(image)
        } else {
            self = .install(image, URL(fileURLWithPath: args[2]))
        }
    }
}

struct HostError: LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}

@discardableResult
func checkFile(_ url: URL, privateFile: Bool = false) throws -> off_t {
    var info = stat()
    guard lstat(url.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG,
          info.st_size > 0 else {
        throw HostError("Expected a nonempty regular file at \(url.path)")
    }
    if privateFile && (info.st_uid != geteuid() || info.st_nlink != 1) {
        throw HostError("Expected a privately owned file without hard links at \(url.path)")
    }
    return info.st_size
}

// The launcher stages these files beside its temporary host executable.
// Never expose the build directory, VM bundle or a caller-selected folder.
func guestToolsDirectory(for executable: URL) throws -> URL {
    let folder = executable.deletingLastPathComponent().appendingPathComponent("OsWiz Tools", isDirectory: true)
    let expected: Set<String> = ["oswiz-guest-ip", "oswiz-windows", "WindowSample.zip"]
    var info = stat()
    guard lstat(folder.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFDIR,
          info.st_uid == geteuid(), info.st_mode & 0o022 == 0,
          Set(try FileManager.default.contentsOfDirectory(atPath: folder.path)) == expected else {
        throw HostError("Missing or unexpected guest tools. Use launch.sh boot BUNDLE --guest-tools.")
    }
    for name in expected {
        try checkFile(folder.appendingPathComponent(name), privateFile: true)
    }
    return folder
}

// This file is written last. An interrupted restore must never look bootable.
struct Identity: Codable {
    let hardware: Data
    let machine: Data
    let address: String
    let cpus: Int
    let memory: UInt64

    func checkResources(cpus allowedCPUs: ClosedRange<Int>, memory allowedMemory: ClosedRange<UInt64>) throws {
        guard allowedCPUs.contains(cpus), allowedMemory.contains(memory), memory.isMultiple(of: 1 << 20) else {
            throw HostError("CPU count or memory size is unsupported on this Mac.")
        }
    }

    // Keep platform data, machine identifiers and local paths out of the report.
    func checkReport() throws -> Data {
        try JSONSerialization.data(withJSONObject: [
            "status": "configuration-validated", "network": "nat", "mac_address": address,
            "cpu_count": cpus, "memory_bytes": memory, "disk_bytes": GuestBundle.diskSize
        ], options: .sortedKeys)
    }
}

final class GuestBundle {
    private let lock: Int32
    private let root: URL
    var disk: URL { root.appendingPathComponent("Disk.img") }
    var auxiliary: URL { root.appendingPathComponent("AuxiliaryStorage") }
    private var manifest: URL { root.appendingPathComponent("Installed.plist") }
    static let diskSize: off_t = 128 * 1024 * 1024 * 1024

    init(_ url: URL, create: Bool) throws {
        if create && mkdir(url.path, 0o700) != 0 {
            throw HostError("Cannot create a new bundle: \(String(cString: strerror(errno)))")
        }
        var info = stat()
        guard lstat(url.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFDIR,
              info.st_uid == geteuid(), info.st_mode & 0o077 == 0 else {
            throw HostError("Expected your own private bundle directory (mode 0700).")
        }
        root = url
        let flags = O_RDWR | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW
        let fd = open(url.appendingPathComponent(".lock").path,
                      flags | (create ? O_CREAT | O_EXCL : 0), 0o600)
        guard fd >= 0 else { throw HostError("Cannot open the bundle lock file.") }
        guard fstat(fd, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG,
              info.st_uid == geteuid(), info.st_nlink == 1, flock(fd, LOCK_EX | LOCK_NB) == 0 else {
            close(fd)
            throw HostError("Bundle busy or invalid lock file.")
        }
        lock = fd
    }

    deinit { close(lock) }

    func markInstalled(_ identity: Identity) throws {
        try PropertyListEncoder().encode(identity).write(to: manifest, options: .withoutOverwriting)
    }

    func load() throws -> Identity {
        try checkFile(manifest, privateFile: true)
        return try PropertyListDecoder().decode(Identity.self, from: Data(contentsOf: manifest))
    }

    func checkStorage() throws {
        let length = try checkFile(disk, privateFile: true)
        try checkFile(auxiliary, privateFile: true)
        guard length == Self.diskSize else {
            throw HostError("Disk.img must be the original 128 GiB raw image. Check your backup before booting.")
        }
        for file in [disk, auxiliary] {
            guard access(file.path, R_OK | W_OK) == 0 else {
                throw HostError("Boot needs read and write access to \(file.lastPathComponent).")
            }
        }
    }

    func createDisk() throws {
        let fd = open(disk.path, O_RDWR | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)
        guard fd >= 0 else { throw HostError("Cannot create fresh VM disk.") }
        defer { close(fd) }
        guard ftruncate(fd, Self.diskSize) == 0 else {
            throw HostError("Cannot create a 128 GiB sparse disk.")
        }
    }
}
