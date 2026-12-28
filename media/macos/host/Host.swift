import AppKit
import Darwin
import Virtualization

func fail(_ error: Error) -> Never {
    FileHandle.standardError.write(Data("oswiz-mac: \(error.localizedDescription)\n".utf8))
    exit(1)
}

@main
@MainActor
final class Host: NSObject, NSApplicationDelegate, NSWindowDelegate, VZVirtualMachineDelegate {
    private let command: Command
    private var bundle: GuestBundle?
    private var installer: VZMacOSInstaller?
    private var installationProgress: NSKeyValueObservation?
    private var lastProgress = -1
    private var vm: VZVirtualMachine?
    private var window: NSWindow?

    init(_ command: Command) {
        self.command = command
        super.init()
    }

    static func main() {
        do {
            guard geteuid() != 0 else { throw HostError("Run as a regular Mac user.") }
            umask(0o077)
            let command = try Command(Array(CommandLine.arguments.dropFirst()))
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
            let host = Host(command)
            let app = NSApplication.shared
            app.delegate = host
            if case .boot = host.command { app.setActivationPolicy(.regular) }
            withExtendedLifetime(host) { app.run() }
        } catch { fail(error) }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        switch command {
        case .capabilities, .check: exit(1) // Handled before starting AppKit.
        case .inspect(let source): load(source, destination: nil)
        case .install(let source, let destination): load(source, destination: destination)
        case .boot(let destination, let mode):
            do { try boot(destination, mode: mode) } catch { fail(error) }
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
        print("Installing macOS. Leave this process running until installation completes.")
        installationProgress = restore.progress.observe(\.fractionCompleted, options: [.initial, .new]) {
            [weak self] progress, _ in
            let fraction = progress.fractionCompleted
            guard (0.0...1.0).contains(fraction) else { return }
            let percent = Int(fraction * 100)
            DispatchQueue.main.async {
                guard let self, percent > self.lastProgress else { return }
                self.lastProgress = percent
                FileHandle.standardError.write(Data("Restore progress \(percent)%\n".utf8))
            }
        }
        restore.install { result in
            do {
                try result.get()
                try store.markInstalled(identity)
                print("Restore complete. Use boot to open Setup Assistant.")
                exit(0)
            } catch { fail(error) }
        }
    }

    private func boot(_ destination: URL, mode: BootMode) throws {
        let store = try GuestBundle(destination, create: false)
        bundle = store
        let identity = try store.load()
        let config = try store.configuration(identity, for: .boot)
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
        vm = machine
        machine.delegate = self

        let frame = NSRect(x: 0, y: 0, width: 1120, height: 700)
        let view = VZVirtualMachineView(frame: frame)
        view.virtualMachine = machine
        view.automaticallyReconfiguresDisplay = true
        let panel = NSWindow(contentRect: frame,
                             styleMask: [.titled, .closable, .miniaturizable, .resizable],
                             backing: .buffered, defer: false)
        window = panel
        panel.delegate = self
        let recovery = mode == .recovery
        let title = recovery ? "macOS Recovery" : (mode == .guestTools ? "macOS · Read-only guest tools" : "macOS")
        panel.title = "OsWiz · \(title) · \(destination.lastPathComponent)"
        panel.contentView = view
        panel.center()
        panel.makeKeyAndOrderFront(nil)
        panel.makeFirstResponder(view)
        NSApp.activate()
        let options = VZMacOSVirtualMachineStartOptions()
        options.startUpFromMacOSRecovery = recovery
        machine.start(options: options) { error in
            if let error { fail(error) }
            print("\(title) VM started. NAT adapter \(identity.address).")
            if !recovery {
                print("For ShellWiz, confirm the guest IP and Screen Sharing inside macOS.")
            }
        }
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
        requestShutdown()
        return false
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if case .boot = command { requestShutdown() }
        return .terminateCancel
    }

    func guestDidStop(_ virtualMachine: VZVirtualMachine) {
        print("Guest shut down.")
        exit(0)
    }

    func virtualMachine(_ virtualMachine: VZVirtualMachine, didStopWithError error: Error) {
        fail(error)
    }
}
