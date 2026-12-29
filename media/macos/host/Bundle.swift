import Foundation
import Darwin
import Virtualization

// Inactive pages are potentially reclaimable, not guaranteed free. The
// policy also leaves a margin and never counts speculative pages twice.
private func estimatedAvailableMemory() -> UInt64? {
    let host = mach_host_self()
    defer { mach_port_deallocate(mach_task_self_, host) }
    var stats = vm_statistics64_data_t()
    let capacity = MemoryLayout.size(ofValue: stats) / MemoryLayout<integer_t>.stride
    var count = mach_msg_type_number_t(capacity)
    let result = withUnsafeMutablePointer(to: &stats) { pointer in
        pointer.withMemoryRebound(to: integer_t.self, capacity: capacity) {
            host_statistics64(host, HOST_VM_INFO64, $0, &count)
        }
    }
    guard result == KERN_SUCCESS, count >= 3 else { return nil }
    return (UInt64(stats.free_count) + UInt64(stats.inactive_count)) * UInt64(getpagesize())
}

extension Identity {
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

extension GuestBundle {
    enum Purpose { case install, check, boot }

    func configuration(_ identity: Identity, for purpose: Purpose,
                       resources: BootResources = BootResources()) throws -> VZVirtualMachineConfiguration {
        let limits = VZVirtualMachineConfiguration.self
        let cpus = limits.minimumAllowedCPUCount...limits.maximumAllowedCPUCount
        let memory = limits.minimumAllowedMemorySize...limits.maximumAllowedMemorySize
        try identity.checkResources(cpus: cpus, memory: memory)
        var effective = identity
        if resources.requested {
            guard purpose == .boot else { throw HostError("Resource overrides require boot.") }
            let host = ProcessInfo.processInfo
            effective = try resources.resolve(identity, activeCPUs: host.activeProcessorCount,
                                              physical: host.physicalMemory, available: estimatedAvailableMemory())
            try effective.checkResources(cpus: cpus, memory: memory)
        }
        guard let model = VZMacHardwareModel(dataRepresentation: identity.hardware), model.isSupported,
              let id = VZMacMachineIdentifier(dataRepresentation: identity.machine),
              let address = VZMACAddress(string: identity.address) else {
            throw HostError("Invalid VM identity or unsupported hardware model.")
        }
        let platform = VZMacPlatformConfiguration()
        platform.hardwareModel = model
        platform.machineIdentifier = id
        if purpose == .install {
            try createDisk()
            platform.auxiliaryStorage = try VZMacAuxiliaryStorage(
                creatingStorageAt: auxiliary, hardwareModel: model, options: [])
        } else {
            try checkStorage()
            platform.auxiliaryStorage = VZMacAuxiliaryStorage(url: auxiliary)
        }

        let attachment = try VZDiskImageStorageDeviceAttachment(url: disk, readOnly: purpose == .check)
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
        config.cpuCount = effective.cpus
        config.memorySize = effective.memory
        config.storageDevices = [VZVirtioBlockDeviceConfiguration(attachment: attachment)]
        config.graphicsDevices = [graphics]
        config.keyboards = [VZUSBKeyboardConfiguration()]
        config.pointingDevices = [VZUSBScreenCoordinatePointingDeviceConfiguration()]
        config.networkDevices = [network]
        try config.validate()
        return config
    }
}
