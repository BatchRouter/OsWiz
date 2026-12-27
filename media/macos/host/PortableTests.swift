import Foundation

// No frameworks, restore media or VM are required for these checks.
@main
struct PortableTests {
    static func reject(_ reason: String, _ operation: () throws -> Void) throws {
        do { try operation() } catch { return }
        throw HostError("Unexpectedly accepted \(reason)")
    }

    static func run(_ root: URL) throws {
        let files = FileManager.default
        let image = root.appendingPathComponent("Synthetic restore.IPSW")
        let vm = root.appendingPathComponent("Fresh.vm")
        let link = root.appendingPathComponent("linked.ipsw")
        try reject("missing arguments") { _ = try Command(["install"]) }
        try reject("empty path") { _ = try Command(["boot", ""]) }
        try reject("wrong extension") { _ = try Command(["inspect", vm.path]) }
        try reject("missing media") { _ = try Command(["inspect", image.path]) }
        try Data().write(to: image)
        try reject("empty media") { _ = try Command(["inspect", image.path]) }
        try Data([1]).write(to: image)
        try files.createSymbolicLink(at: link, withDestinationURL: image)
        try reject("linked media") { _ = try Command(["inspect", link.path]) }
        guard case .capabilities = try Command(["capabilities"]),
              case .inspect(let input) = try Command(["inspect", image.path]), input.path == image.path,
              case .install(let source, let destination) = try Command(["install", image.path, vm.path]),
              source.path == image.path, destination.path == vm.path,
              case .boot(let target) = try Command(["boot", vm.path]), target.path == vm.path,
              !files.fileExists(atPath: vm.path) else { throw HostError("Invalid command parsing") }
        print("PASS command parsing and local file validation")

        let record = Identity(hardware: Data([2]), machine: Data([3]), address: "02:00:00:00:00:01",
                              cpus: 2, memory: 4_294_967_296)
        do {
            let store = try GuestBundle(vm, create: true)
            try reject("existing destination") { _ = try GuestBundle(vm, create: true) }
            try reject("concurrent lock") { _ = try GuestBundle(vm, create: false) }
            try reject("incomplete bundle") { _ = try store.load() }
            // Exercise the refusal path using a one-byte disk sentinel.
            try Data([4]).write(to: store.disk)
            try reject("disk overwrite") { try store.createDisk() }
            guard try Data(contentsOf: store.disk) == Data([4]) else { throw HostError("Disk changed") }
            try store.markInstalled(record)
            try reject("manifest overwrite") { try store.markInstalled(record) }
        }
        let manifest = vm.appendingPathComponent("Installed.plist")
        do {
            let store = try GuestBundle(vm, create: false)
            let read = try store.load()
            guard read.hardware == record.hardware, read.machine == record.machine,
                  read.cpus == record.cpus, read.memory == record.memory,
                  read.address == record.address else { throw HostError("Identity mismatch") }
            try files.linkItem(at: manifest, to: root.appendingPathComponent("alias"))
            try reject("shared manifest") { _ = try store.load() }
        }
        try files.setAttributes([.posixPermissions: 0o755], ofItemAtPath: vm.path)
        try reject("public bundle") { _ = try GuestBundle(vm, create: false) }
        try files.setAttributes([.posixPermissions: 0o700], ofItemAtPath: vm.path)
        try files.linkItem(at: vm.appendingPathComponent(".lock"), to: root.appendingPathComponent("lock"))
        try reject("shared lock") { _ = try GuestBundle(vm, create: false) }
        print("PASS exclusive ownership, persistence, no overwrite and private bundle checks")
    }

    static func main() {
        do {
            let files = FileManager.default
            let root = files.temporaryDirectory.appendingPathComponent(UUID().uuidString)
            try files.createDirectory(at: root, withIntermediateDirectories: false,
                                      attributes: [.posixPermissions: 0o700])
            defer { try? files.removeItem(at: root) }
            try run(root)
        } catch {
            FileHandle.standardError.write(Data("FAIL \(error.localizedDescription)\n".utf8))
            exit(1)
        }
    }
}
