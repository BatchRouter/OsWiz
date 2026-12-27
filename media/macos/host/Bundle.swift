import Foundation
import Virtualization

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

    func configuration(_ identity: Identity, for purpose: Purpose) throws -> VZVirtualMachineConfiguration {
        let limits = VZVirtualMachineConfiguration.self
        try identity.checkResources(cpus: limits.minimumAllowedCPUCount...limits.maximumAllowedCPUCount,
                                    memory: limits.minimumAllowedMemorySize...limits.maximumAllowedMemorySize)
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
