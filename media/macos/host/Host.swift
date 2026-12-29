import AppKit
import Darwin
import Virtualization

private extension MacEvent {
    func report() {
        emit()
        InstallerFeed.shared.event(self)
    }
}

func fail(_ error: Error, fraction: Double = 0) -> Never {
    if ["install", "boot"].contains(CommandLine.arguments.dropFirst().first ?? "") {
        MacEvent(.failed, fraction: fraction).report()
    }
    FileHandle.standardError.write(Data("oswiz-mac: \(error.localizedDescription)\n".utf8))
    exit(1)
}

// The VM uses the main queue. Retain the observer for the single boot session.
private final class BootDisplayObserver: NSObject, VZGraphicsDisplayObserver {
    private let trace: DisplayTrace
    private weak var screen: VZGraphicsDisplay?

    init(_ trace: DisplayTrace, machine: VZVirtualMachine) {
        self.trace = trace
        super.init()
        screen = machine.graphicsDevices.first?.displays.first
        screen?.addObserver(self)
        sample(.attached)
    }

    func displayDidEndReconfiguration(_ display: VZGraphicsDisplay) {
        sample(.reconfigured)
    }

    func sample(_ phase: DisplayTrace.Phase) {
        let line = trace.line(phase, size: screen?.sizeInPixels, now: DispatchTime.now().uptimeNanoseconds)
        try? FileHandle.standardError.write(contentsOf: Data(line.utf8))
    }
}

@main
@MainActor
final class Host: NSObject, NSApplicationDelegate, NSWindowDelegate, VZVirtualMachineDelegate {
    private let command: Command
    private let relay: AppRelay?
    private var bundle: GuestBundle?
    private var installer: VZMacOSInstaller?
    private var installationProgress: NSKeyValueObservation?
    private var lastFraction: Double?
    private var vm: VZVirtualMachine?
    private var window: NSWindow?
    private var displayObserver: BootDisplayObserver?
    private var video: Task<Void, Never>?
    private var appListener: AppListener?

    init(_ command: Command, relay: AppRelay?) {
        self.command = command
        self.relay = relay
        super.init()
    }

    static func main() {
        signal(SIGPIPE, SIG_IGN)
        do {
            guard geteuid() != 0 else { throw HostError("Run as a regular Mac user.") }
            umask(0o077)
            let command = try Command(Array(CommandLine.arguments.dropFirst()))
            // Validate inherited descriptors before AppKit or the VM can
            // allocate unrelated handles at those numbers.
            let relay: AppRelay?
            switch command {
            case .boot(_, .appWindows, _): relay = try AppRelay(mode: .view)
            case .boot(_, .appButtons, _): relay = try AppRelay(mode: .buttons)
            default: relay = nil
            }
            if case .capabilities = command {
                let supported = VZVirtualMachine.isSupported
                print(supported ? "virtualization=supported" : "virtualization=unavailable")
                exit(supported ? 0 : 3)
            }
            guard VZVirtualMachine.isSupported else {
                throw HostError("Virtualization is unavailable on this Mac.")
            }
            if case .check(let url) = command {
                let store = try GuestBundle(url, create: false)
                let identity = try store.load()
                _ = try store.configuration(identity, for: .check)
                FileHandle.standardOutput.write(try identity.checkReport() + Data([10]))
                return
            }
            let host = Host(command, relay: relay)
            let app = NSApplication.shared
            app.delegate = host
            switch host.command {
            case .install, .boot: app.setActivationPolicy(.regular)
            default: break
            }
            withExtendedLifetime(host) { app.run() }
        } catch { fail(error) }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        switch command {
        case .capabilities, .check: exit(1) // Handled before starting AppKit.
        case .inspect(let source): load(source, destination: nil)
        case .install(let source, let destination): load(source, destination: destination)
        case .boot(let destination, let mode, let resources):
            do { try boot(destination, mode: mode, resources: resources) } catch { fail(error) }
        }
    }

    private func load(_ source: URL, destination: URL?) {
        VZMacOSRestoreImage.load(from: source) { result in
            DispatchQueue.main.async {
                do {
                    let image = try result.get()
                    guard let requirements = image.mostFeaturefulSupportedConfiguration else {
                        throw HostError("No compatible Mac configuration for this restore image.")
                    }
                    let identity = try Identity(requirements)
                    print("Compatible restore build \(image.buildVersion), \(identity.cpus) CPUs, \(identity.memory) bytes RAM")
                    guard let destination else { exit(0) }
                    try self.install(source, destination: destination, identity: identity)
                } catch { fail(error) }
            }
        }
    }

    private func install(_ source: URL, destination: URL, identity: Identity) throws {
        let store = try GuestBundle(destination, create: true)
        bundle = store
        let machine = VZVirtualMachine(configuration: try store.configuration(identity, for: .install))
        vm = machine
        let restore = VZMacOSInstaller(virtualMachine: machine, restoringFromImageAt: source)
        installer = restore
        display(machine, title: "Installing macOS", installing: true)
        if let window { video = InstallerVideo.offer(window) }
        print("Installing macOS. Leave this process running until installation completes.")
        installationProgress = restore.progress.observe(\.fractionCompleted, options: [.initial, .new]) {
            [weak self] progress, _ in
            let fraction = progress.fractionCompleted
            guard (0.0...1.0).contains(fraction) else { return }
            let percent = Int(fraction * 100)
            DispatchQueue.main.async {
                guard let self, fraction != self.lastFraction else { return }
                let previous = self.lastFraction
                self.lastFraction = fraction
                MacEvent(.installing, fraction: fraction).report()
                if let previous, Int(previous * 100) == percent { return }
                self.window?.title = "OsWiz · Installing macOS · \(percent)%"
                FileHandle.standardError.write(Data("Restore progress \(percent)%\n".utf8))
            }
        }
        restore.install { result in
            DispatchQueue.main.async {
                self.video?.cancel()
                do {
                    try result.get()
                    try store.markInstalled(identity)
                    MacEvent(.installed).report()
                    print("Restore complete. Use boot to open Setup Assistant.")
                    exit(0)
                } catch { fail(error, fraction: self.lastFraction ?? 0) }
            }
        }
    }

    private func boot(_ destination: URL, mode: BootMode, resources: BootResources) throws {
        let store = try GuestBundle(destination, create: false)
        bundle = store
        let identity = try store.load()
        let config = try store.configuration(identity, for: .boot, resources: resources)
        if resources.requested {
            let text = "This boot only: \(config.cpuCount) CPUs, \(config.memorySize) bytes RAM.\n"
            try? FileHandle.standardError.write(contentsOf: Data(text.utf8))
        }
        if relay != nil {
            config.socketDevices = [VZVirtioSocketDeviceConfiguration()]
            try config.validate()
        }
        if mode == .guestTools {
            guard let executable = Bundle.main.executableURL else { throw HostError("Missing host executable.") }
            let folder = try guestToolsDirectory(for: executable)
            let device = VZVirtioFileSystemDeviceConfiguration(
                tag: VZVirtioFileSystemDeviceConfiguration.macOSGuestAutomountTag)
            device.share = VZSingleDirectoryShare(directory: VZSharedDirectory(url: folder, readOnly: true))
            config.directorySharingDevices = [device]
            try config.validate()
        }
        let machine = VZVirtualMachine(configuration: config)
        if let relay {
            guard let device = machine.socketDevices.first as? VZVirtioSocketDevice else {
                throw HostError("The VM has no VirtIO socket device.")
            }
            appListener = AppListener(relay, device: device)
        }
        vm = machine
        machine.delegate = self

        let recovery = mode == .recovery
        let title = recovery ? "macOS Recovery" : (mode == .guestTools ? "macOS · Read-only guest tools" : "macOS")
        let sharing = relay == nil ? "" : (mode == .appButtons ? " · Window buttons" : " · Window viewing")
        display(machine, title: "\(title)\(sharing) · \(destination.lastPathComponent)", installing: false)
        let setup = !recovery && ProcessInfo.processInfo.environment["OSWIZ_MAC_FIRST_BOOT"] == "1"
        let options = VZMacOSVirtualMachineStartOptions()
        options.startUpFromMacOSRecovery = recovery
        machine.start(options: options) { [relay, displayObserver] error in
            if let error { fail(error) }
            MacEvent(setup ? .setup : .running).report()
            displayObserver?.sample(.started)
            print("\(title) VM started. NAT adapter \(identity.address).")
            if let relay {
                let action = relay.mode == .buttons ? "vsock-buttons" : "vsock"
                print("Run oswiz-windows \(action) with your selection inside the guest.")
            } else if !recovery {
                print("For ShellWiz, confirm the guest IP and Screen Sharing inside macOS.")
            }
        }
    }

    private func display(_ machine: VZVirtualMachine, title: String, installing: Bool) {
        if !installing, let trace = DisplayTrace(
            setting: ProcessInfo.processInfo.environment["OSWIZ_MAC_DISPLAY_TRACE"],
            now: DispatchTime.now().uptimeNanoseconds) {
            displayObserver = BootDisplayObserver(trace, machine: machine)
        }
        let frame = NSRect(x: 0, y: 0, width: 1120, height: 700)
        let view = VZVirtualMachineView(frame: frame)
        view.virtualMachine = machine
        view.automaticallyReconfiguresDisplay = !installing
        let panel = NSWindow(contentRect: frame,
                             styleMask: [.titled, .closable, .miniaturizable, .resizable],
                             backing: .buffered, defer: false)
        window = panel
        panel.delegate = self
        panel.title = "OsWiz · \(title)"
        panel.contentView = view
        panel.center()
        panel.makeKeyAndOrderFront(nil)
        panel.makeFirstResponder(view)
        NSApp.activate()
    }

    private func requestShutdown() {
        guard let vm, vm.canRequestStop else {
            print("Finish installation or shut down from the guest's Apple menu.")
            return
        }
        do { try vm.requestStop() }
        catch { print("Shut down inside the guest: \(error.localizedDescription)") }
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        // Apple forbids interrupting the VM during a restore.
        video?.cancel()
        video = nil
        if case .boot = command { requestShutdown() }
        return false
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if case .boot = command { requestShutdown() }
        return .terminateCancel
    }

    func guestDidStop(_ virtualMachine: VZVirtualMachine) {
        MacEvent(.stopped).report()
        print("Guest shut down.")
        exit(0)
    }

    func virtualMachine(_ virtualMachine: VZVirtualMachine, didStopWithError error: Error) {
        fail(error)
    }
}
