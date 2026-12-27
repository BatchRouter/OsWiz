import AppKit
import Darwin
import Virtualization

enum Command {
    case inspect(URL)
    case install(URL, URL)
    case boot(URL)

    init(_ args: [String]) throws {
        if args.count == 2 && args[0] == "boot" {
            self = .boot(URL(fileURLWithPath: args[1]))
            return
        }
        guard (args.count == 2 && args[0] == "inspect") ||
              (args.count == 3 && args[0] == "install") else {
            throw HostError("Usage: oswiz-mac inspect IMAGE.ipsw | install IMAGE.ipsw NEW_BUNDLE | boot BUNDLE")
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
            let host = Host(try Command(Array(CommandLine.arguments.dropFirst())))
            guard VZVirtualMachine.isSupported else {
                throw HostError("Virtualization is unavailable on this Mac.")
            }
            let app = NSApplication.shared
            app.delegate = host
            if case .boot = host.command { app.setActivationPolicy(.regular) }
            withExtendedLifetime(host) { app.run() }
        } catch { fail(error) }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        switch command {
        case .inspect(let source): load(source, destination: nil)
        case .install(let source, let destination): load(source, destination: destination)
        case .boot(let destination):
            do { try boot(destination) } catch { fail(error) }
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
        let machine = VZVirtualMachine(configuration: try store.configuration(identity, fresh: true))
        vm = machine
        let restore = VZMacOSInstaller(virtualMachine: machine, restoringFromImageAt: source)
        installer = restore
        print("Installing macOS. Leave this process running until installation completes.")
        restore.install { result in
            do {
                try result.get()
                try store.markInstalled(identity)
                print("Restore complete. Use boot to open Setup Assistant.")
                exit(0)
            } catch { fail(error) }
        }
    }

    private func boot(_ destination: URL) throws {
        let store = try GuestBundle(destination, create: false)
        bundle = store
        let config = try store.configuration(store.load(), fresh: false)
        let machine = VZVirtualMachine(configuration: config)
        vm = machine
        machine.delegate = self

        let frame = NSRect(x: 0, y: 0, width: 1120, height: 700)
        let view = VZVirtualMachineView(frame: frame)
        view.virtualMachine = machine
        let panel = NSWindow(contentRect: frame,
                             styleMask: [.titled, .closable, .miniaturizable, .resizable],
                             backing: .buffered, defer: false)
        window = panel
        panel.delegate = self
        panel.title = "OsWiz · macOS · \(destination.lastPathComponent)"
        panel.contentView = view
        panel.center()
        panel.makeKeyAndOrderFront(nil)
        panel.makeFirstResponder(view)
        NSApp.activate()
        machine.start { result in
            if case .failure(let error) = result { fail(error) }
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
