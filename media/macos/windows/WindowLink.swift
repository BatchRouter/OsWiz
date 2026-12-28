import Foundation
#if os(macOS)
import Darwin
#else
import Glibc
#endif

// Only these two VM-local services exist. No address or port is supplied
// by a command, guest frame or environment variable.
enum WindowLink {
    case view, buttons

    var port: UInt32 { self == .buttons ? 49712 : 49711 }
    var greeting: Data { Data((self == .buttons ? "WZB1" : "WZM1").utf8) }

    // Darwin's packed sockaddr_vm (bsd/sys/vsock.h) uses host byte order.
    // Do not substitute Linux's larger sockaddr_vm layout.
    func address(family: UInt8) -> Data {
        var data = Data([12, family, 0, 0])
        for var word: UInt32 in [port, 2] { // VMADDR_CID_HOST
            withUnsafeBytes(of: &word) { data.append(contentsOf: $0) }
        }
        return data
    }

    func verifyGreeting(_ fd: Int32) throws {
        var pending = Data()
        while pending.count < 4 {
            var source = pollfd(fd: fd, events: Int16(POLLIN), revents: 0)
            var byte: UInt8 = 0
            guard poll(&source, 1, 3000) == 1, read(fd, &byte, 1) == 1 else {
                throw LinkFailure("No Mac host response.")
            }
            pending.append(byte)
        }
        guard pending == greeting else { throw LinkFailure("Mac host mode mismatch.") }
    }

    #if os(macOS)
    func connectHost() throws -> FileHandle {
        #if arch(arm64)
        let fd = socket(AF_VSOCK, SOCK_STREAM, 0)
        guard fd >= 0 else { throw LinkFailure("Guest VirtIO sockets unavailable.") }
        let file = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        var target = sockaddr()
        let packed = address(family: UInt8(AF_VSOCK))
        withUnsafeMutableBytes(of: &target) { $0.copyBytes(from: packed) }
        guard connect(fd, &target, socklen_t(packed.count)) == 0 else {
            throw LinkFailure("Start this VM with matching app-window mode on the Mac.")
        }
        try verifyGreeting(fd)
        return file
        #else
        throw LinkFailure("The Intel provider requires a local capture pipe. Use capture in the guest.")
        #endif
    }
    #endif
}

struct LinkFailure: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}
