import Darwin
import Foundation
import Virtualization

struct HostError: LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}

func checkFile(_ url: URL, privateFile: Bool = false) throws {
    var info = stat()
    guard lstat(url.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG,
          info.st_size > 0 else {
        throw HostError("Expected a nonempty regular file at \(url.path)")
    }
    if privateFile && (info.st_uid != geteuid() || info.st_nlink != 1) {
        throw HostError("Expected a privately owned file without hard links at \(url.path)")
    }
}

// This file is written last. An interrupted restore must never look bootable.
struct Identity: Codable {
    let hardware: Data
    let machine: Data
    let address: String
    let cpus: Int
    let memory: UInt64

    init(_ requirements: VZMacOSConfigurationRequirements) throws {
        let config = VZVirtualMachineConfiguration.self
        cpus = max(config.minimumAllowedCPUCount, requirements.minimumSupportedCPUCount,
                   min(4, config.maximumAllowedCPUCount))
        memory = max(config.minimumAllowedMemorySize, requirements.minimumSupportedMemorySize,
                     min(4 * 1024 * 1024 * 1024, config.maximumAllowedMemorySize))
        guard cpus <= config.maximumAllowedCPUCount, memory <= config.maximumAllowedMemorySize,
              requirements.hardwareModel.isSupported else {
            throw HostError("The host cannot satisfy the restore image requirements.")
        }
        hardware = requirements.hardwareModel.dataRepresentation
        machine = VZMacMachineIdentifier().dataRepresentation
        address = VZMACAddress.randomLocallyAdministered().string
    }
}

final class GuestBundle {
    private let lock: Int32
    private let root: URL
    private var disk: URL { root.appendingPathComponent("Disk.img") }
    private var auxiliary: URL { root.appendingPathComponent("AuxiliaryStorage") }
    private var manifest: URL { root.appendingPathComponent("Installed.plist") }
    private static let diskSize: off_t = 128 * 1024 * 1024 * 1024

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
        let flags = O_RDWR | O_EXLOCK | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW
        lock = open(url.appendingPathComponent(".lock").path,
                    flags | (create ? O_CREAT | O_EXCL : 0), 0o600)
        guard lock >= 0 else { throw HostError("Bundle busy or missing its lock file.") }
    }

    deinit { close(lock) }

    func markInstalled(_ identity: Identity) throws {
        try PropertyListEncoder().encode(identity).write(to: manifest, options: .withoutOverwriting)
    }

    func load() throws -> Identity {
        try checkFile(manifest, privateFile: true)
        return try PropertyListDecoder().decode(Identity.self, from: Data(contentsOf: manifest))
    }

    private func createDisk() throws {
        let fd = open(disk.path, O_RDWR | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)
        guard fd >= 0 else { throw HostError("Cannot create fresh VM disk.") }
        defer { close(fd) }
        guard ftruncate(fd, Self.diskSize) == 0 else {
            throw HostError("Cannot create a 128 GiB sparse disk.")
        }
    }

    func configuration(_ identity: Identity, fresh: Bool) throws -> VZVirtualMachineConfiguration {
        guard let model = VZMacHardwareModel(dataRepresentation: identity.hardware), model.isSupported,
              let id = VZMacMachineIdentifier(dataRepresentation: identity.machine),
              let address = VZMACAddress(string: identity.address) else {
            throw HostError("Invalid VM identity or unsupported hardware model.")
        }
        let platform = VZMacPlatformConfiguration()
        platform.hardwareModel = model
        platform.machineIdentifier = id
        if fresh {
            try createDisk()
            platform.auxiliaryStorage = try VZMacAuxiliaryStorage(
                creatingStorageAt: auxiliary, hardwareModel: model, options: [])
        } else {
            try checkFile(disk, privateFile: true)
            try checkFile(auxiliary, privateFile: true)
            platform.auxiliaryStorage = VZMacAuxiliaryStorage(contentsOf: auxiliary)
        }

        let attachment = try VZDiskImageStorageDeviceAttachment(url: disk, readOnly: false)
        let graphics = VZMacGraphicsDeviceConfiguration()
        graphics.displays = [
            VZMacGraphicsDisplayConfiguration(widthInPixels: 1600, heightInPixels: 1000, pixelsPerInch: 110)
        ]
        let network = VZVirtioNetworkDeviceConfiguration()
        network.macAddress = address
        network.attachment = VZNATNetworkDeviceAttachment()
        let config = VZVirtualMachineConfiguration()
        config.platform = platform
        config.bootLoader = VZMacOSBootLoader()
        config.cpuCount = identity.cpus
        config.memorySize = identity.memory
        config.storageDevices = [VZVirtioBlockDeviceConfiguration(attachment: attachment)]
        config.graphicsDevices = [graphics]
        config.keyboards = [VZUSBKeyboardConfiguration()]
        config.pointingDevices = [VZUSBScreenCoordinatePointingDeviceConfiguration()]
        config.networkDevices = [network]
        try config.validate()
        return config
    }
}
