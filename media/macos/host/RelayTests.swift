import Foundation
#if os(macOS)
import Darwin
#else
import Glibc
#endif

// Test-only adapter. Python supplies anonymous pipes and one end of a
// private socket pair in place of Virtualization.framework.
@main
struct RelayTests {
    static func main() {
        signal(SIGPIPE, SIG_IGN)
        let args = CommandLine.arguments
        let mode: WindowLink = args[1] == "buttons" ? .buttons : .view
        let socket = Int32(args[2])!
        do {
            if args[1] == "guest" {
                try mode.verifyGreeting(socket)
                return
            }
            var relay = try AppRelay(mode: mode, frames: Int32(args[3])!, buttons: Int32(args[4])!)
            try relay.run(socket)
        } catch { exit(1) }
    }
}
