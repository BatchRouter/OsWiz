import Foundation

// No frameworks, restore media or VM are required for these checks.
@main
struct PortableTests {
    static func reject(_ reason: String, _ operation: () throws -> Void) throws {
        do { try operation() } catch { return }
        throw HostError("Unexpectedly accepted \(reason)")
    }

    static func testBootResources(_ saved: Identity, _ custom: BootResources, _ cpuOnly: BootResources) throws {
        let gib = BootResources.gib
        let boosted = try custom.resolve(saved, activeCPUs: 8, physical: 12 * gib, available: 10 * gib)
        let justCPU = try cpuOnly.resolve(saved, activeCPUs: 8, physical: 8 * gib, available: nil)
        let justRAM = try BootResources(memory: 8 * gib).resolve(
            saved, activeCPUs: 2, physical: 12 * gib, available: 10 * gib)
        let unchanged = try BootResources().resolve(saved, activeCPUs: 2, physical: 4 * gib, available: nil)
        guard boosted.cpus == 6, boosted.memory == 8 * gib,
              boosted.machine == saved.machine, boosted.hardware == saved.hardware, boosted.address == saved.address,
              justCPU.memory == saved.memory, justRAM.cpus == saved.cpus,
              unchanged.cpus == 2, unchanged.memory == 4 * gib else {
            throw HostError("Boot overrides changed the saved baseline or identity.")
        }
        try reject("effective framework limits") {
            try boosted.checkResources(cpus: 1...5, memory: 1...(12 * gib))
        }
        for request in [BootResources(cpus: 1), BootResources(memory: 3 * gib), BootResources(cpus: 7)] {
            try reject("reduction or CPU reserve") {
                _ = try request.resolve(saved, activeCPUs: 8, physical: 16 * gib, available: 12 * gib)
            }
        }
        try reject("quarter of CPUs reserved") {
            _ = try BootResources(cpus: 10).resolve(saved, activeCPUs: 12, physical: 32 * gib, available: nil)
        }
        try reject("quarter of physical RAM reserved") {
            _ = try BootResources(memory: 25 * gib).resolve(
                saved, activeCPUs: 8, physical: 32 * gib, available: 30 * gib)
        }
        try reject("minimum physical reserve") {
            _ = try custom.resolve(saved, activeCPUs: 8, physical: 12 * gib - 1, available: 10 * gib)
        }
        for available: UInt64? in [nil, 0, 10 * gib - 1] {
            try reject("missing or insufficient current memory") {
                _ = try custom.resolve(saved, activeCPUs: 8, physical: 16 * gib, available: available)
            }
        }
        print("PASS per-boot resources, host reserves, framework limits and unchanged identity")
    }

    static func run(_ root: URL) throws {
        let initial = CGSize(width: 1600, height: 1000)
        let resized = CGSize(width: 2240, height: 1400)
        guard DisplayTrace(setting: nil, now: 0) == nil,
              DisplayTrace(setting: "true", now: 0) == nil,
              let trace = DisplayTrace(setting: "1", now: 10_000_000),
              trace.line(.attached, size: initial, now: 10_000_000) ==
                "oswiz-display +0ms attached pixels=1600x1000\n",
              trace.line(.started, size: initial, now: 15_900_000) ==
                "oswiz-display +5ms started pixels=1600x1000\n",
              trace.line(.reconfigured, size: resized, now: 30_000_000) ==
                "oswiz-display +20ms reconfigured pixels=2240x1400\n",
              trace.line(.reconfigured, size: resized, now: 32_000_000) ==
                "oswiz-display +22ms reconfigured pixels=2240x1400\n",
              trace.line(.attached, size: nil, now: 0) ==
                "oswiz-display +0ms attached pixels=unavailable\n",
              trace.line(.started, size: CGSize(width: 0, height: 0), now: 11_000_000) ==
                "oswiz-display +1ms started pixels=unavailable\n"
        else { throw HostError("Invalid local display diagnostics") }
        print("PASS opt-in display timing, repeated resize and missing display")

        try reject("unknown packet type") { _ = try FeedPacket.encode(0, Data([1])) }
        try reject("oversized event") { _ = try FeedPacket.encode(77, Data(count: 513)) }
        try reject("oversized PNG") { _ = try FeedPacket.encode(80, Data(count: (4 << 20) + 1)) }
        try reject("empty frame") { _ = try FeedPacket.encode(80, Data()) }
        let prefix = Data("OSWIZ_MAC_EVENT ".utf8)
        for stage: MacEvent.Stage in [.installing, .installed, .setup, .running, .stopped, .failed] {
            let line = try MacEvent(stage, fraction: 0.12345).line()
            let expected = stage == .installing || stage == .failed ? 0.12345 : 1
            guard line.starts(with: prefix), line.last == 10, line.filter({ $0 == 10 }).count == 1,
                  let fields = try JSONSerialization.jsonObject(with: Data(line.dropFirst(prefix.count)))
                    as? [String: Any], fields.count == 3,
                  fields["stage"] as? String == stage.rawValue, fields["progress"] as? Double == expected,
                  let message = fields["message"] as? String, !message.isEmpty else {
                throw HostError("Invalid installer event for \(stage)")
            }
        }
        for value in [Double.nan, .infinity, -1, 1.1] {
            try reject("invalid progress") { _ = try MacEvent(.installing, fraction: value).line() }
        }
        _ = try MacEvent(.installing, fraction: 0).line()
        _ = try MacEvent(.installing, fraction: 1).line()
        print("PASS installer events, unrounded fractions and manual handoff")

        let files = FileManager.default
        let image = root.appendingPathComponent("Synthetic restore.IPSW")
        let vm = root.appendingPathComponent("Fresh.vm")
        let link = root.appendingPathComponent("linked.ipsw")
        try reject("missing arguments") { _ = try Command(["install"]) }
        try reject("empty path") { _ = try Command(["boot", ""]) }
        try reject("missing bundle") { _ = try Command(["boot", "--recovery"]) }
        try reject("unknown boot flag") { _ = try Command(["boot", vm.path, "--unknown"]) }
        try reject("recovery flag for check") { _ = try Command(["check", vm.path, "--recovery"]) }
        try reject("recovery flag for install") { _ = try Command(["install", image.path, vm.path, "--recovery"]) }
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
              case .check(let check) = try Command(["check", vm.path]), check.path == vm.path,
              case .boot(let target, .standard, let defaults) = try Command(["boot", vm.path]),
              target.path == vm.path, !defaults.requested,
              case .boot(let tools, .guestTools, _) = try Command(["boot", vm.path, "--guest-tools"]),
              tools.path == vm.path,
              case .boot(let recovery, .recovery, _) = try Command(["boot", vm.path, "--recovery"]),
              recovery.path == vm.path,
              !files.fileExists(atPath: vm.path) else { throw HostError("Invalid command parsing") }
        print("PASS command parsing and local file validation")

        guard case .boot(_, .appWindows, let custom) = try Command(
            ["boot", vm.path, "--memory-gib", "8", "--app-windows", "--cpus", "6"]),
              custom.memory == 8 * BootResources.gib, custom.cpus == 6,
              case .boot(_, .appButtons, let cpuOnly) = try Command(
                ["boot", vm.path, "--app-buttons", "--cpus", "6"]),
              cpuOnly.cpus == 6, cpuOnly.memory == nil else { throw HostError("Invalid resource parsing") }
        for invalid in [["--cpus"], ["--cpus", "0"], ["--cpus", "+2"], ["--cpus", "-1"],
                        ["--cpus", "9223372036854775808"], ["--cpus", "2", "--cpus", "3"],
                        ["--memory-gib", "17179869184"], ["--memory-gib", "4.5"],
                        ["--memory-gib", "0"], ["--memory-gib", "4", "--memory-gib", "4"],
                        ["--app-buttons", "--cpus", "6", "--app-windows"]] {
            try reject("invalid boot options") { _ = try Command(["boot", vm.path] + invalid) }
        }
        try reject("install resources") { _ = try Command(["install", image.path, vm.path, "--cpus", "6"]) }
        try reject("check resources") { _ = try Command(["check", vm.path, "--memory-gib", "8"]) }

        try reject("multiple boot modes") { _ = try Command(["boot", vm.path, "--guest-tools", "--recovery"]) }
        try reject("custom share") { _ = try Command(["boot", vm.path, "--guest-tools", root.path]) }
        let host = root.appendingPathComponent("oswiz-mac")
        let share = root.appendingPathComponent("OsWiz Tools", isDirectory: true)
        func validateShare() throws { _ = try guestToolsDirectory(for: host) }
        try reject("missing tools", validateShare)
        try files.createDirectory(at: share, withIntermediateDirectories: false,
                                  attributes: [.posixPermissions: 0o700])
        for name in ["oswiz-windows", "oswiz-guest-ip", "WindowSample.zip"] {
            try Data([1]).write(to: share.appendingPathComponent(name))
        }
        guard try guestToolsDirectory(for: host).path == share.path else { throw HostError("Wrong share") }
        let hidden = share.appendingPathComponent(".private")
        try Data([1]).write(to: hidden)
        try reject("hidden extra file", validateShare)
        try files.removeItem(at: hidden)
        try files.setAttributes([.posixPermissions: 0o777], ofItemAtPath: share.path)
        try reject("publicly writable share", validateShare)
        try files.setAttributes([.posixPermissions: 0o700], ofItemAtPath: share.path)
        let sample = share.appendingPathComponent("WindowSample.zip")
        try files.removeItem(at: sample)
        try reject("incomplete staging", validateShare)
        try files.linkItem(at: image, to: sample)
        try reject("hard-linked sample", validateShare)
        try files.removeItem(at: sample)
        try files.createSymbolicLink(at: sample, withDestinationURL: image)
        try reject("symbolic link in share", validateShare)
        try files.removeItem(at: sample)
        try Data([1]).write(to: sample)
        let moved = root.appendingPathComponent("other")
        try files.moveItem(at: share, to: moved)
        try files.createSymbolicLink(at: share, withDestinationURL: moved)
        try reject("linked staging directory", validateShare)
        print("PASS opt-in guest tools and strict share contents")

        let record = Identity(hardware: Data([2]), machine: Data([3]), address: "02:00:00:00:00:01",
                              cpus: 2, memory: 4_294_967_296)
        try record.checkResources(cpus: 1...2, memory: record.memory...record.memory)
        try testBootResources(record, custom, cpuOnly)
        // A restore can legitimately need more than the default CPU/RAM target.
        let large = Identity(hardware: record.hardware, machine: record.machine, address: record.address,
                             cpus: 8, memory: 10 * 1024 * 1024 * 1024)
        try large.checkResources(cpus: 1...8, memory: record.memory...large.memory)
        try reject("unsupported CPU count") {
            try large.checkResources(cpus: 1...4, memory: record.memory...large.memory)
        }
        try reject("insufficient memory limit") {
            try large.checkResources(cpus: 1...8, memory: 1...record.memory)
        }
        try reject("unaligned RAM") {
            let bad = Identity(hardware: record.hardware, machine: record.machine, address: record.address,
                               cpus: 2, memory: record.memory + 1)
            try bad.checkResources(cpus: 1...8, memory: record.memory...large.memory)
        }
        guard let report = try JSONSerialization.jsonObject(with: record.checkReport()) as? [String: Any],
              Set(report.keys) == ["status", "network", "mac_address", "cpu_count", "memory_bytes", "disk_bytes"],
              report["mac_address"] as? String == record.address, report["network"] as? String == "nat",
              report["memory_bytes"] as? UInt64 == record.memory, report["cpu_count"] as? Int == record.cpus,
              report["disk_bytes"] as? Int64 == 137_438_953_472 else { throw HostError("Invalid check report") }
        print("PASS boot modes, saved resources and limited NAT adapter report")
        do {
            let store = try GuestBundle(vm, create: true)
            try reject("existing destination") { _ = try GuestBundle(vm, create: true) }
            try reject("concurrent lock") { _ = try GuestBundle(vm, create: false) }
            try reject("incomplete bundle") { _ = try store.load() }
            // Exercise the refusal path using a one-byte disk sentinel.
            try Data([4]).write(to: store.disk)
            try reject("missing auxiliary storage") { try store.checkStorage() }
            try Data([5]).write(to: store.auxiliary)
            try reject("truncated raw disk") { try store.checkStorage() }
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
        if CommandLine.arguments.dropFirst().first == "--feed-fixture" {
            signal(SIGPIPE, SIG_IGN)
            let feed = InstallerFeed.shared
            // A single synthetic RGB pixel, never captured from a machine.
            let pixel = Data(base64Encoded: "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGPQTl4IAAHsATARCAPIAAAAAElFTkSuQmCC")!
            feed.event(MacEvent(.installing, fraction: 0.125))
            feed.frame(pixel)
            for stage: MacEvent.Stage in [.installed, .setup, .running, .stopped, .failed] {
                feed.event(MacEvent(stage, fraction: 0.125))
            }
            return
        }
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
