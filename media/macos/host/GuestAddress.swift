import Foundation
#if os(macOS)
import Darwin
import SystemConfiguration
#elseif os(Linux) && GUEST_ADDRESS_TESTS
import Glibc
#else
#error("Build this helper for the macOS guest.")
#endif

struct AddressFailure: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

struct GuestAdapter {
    let name: String
    let mac: String
    let addresses: [String]

    private static func validMAC(_ value: String) -> Bool {
        let octets = value.split(separator: ":", omittingEmptySubsequences: false)
        guard value.utf8.count == 17, octets.count == 6, octets.allSatisfy({ part in
            part.utf8.count == 2 && part.allSatisfy { $0.isASCII && $0.isHexDigit }
        }), let first = UInt8(octets[0], radix: 16) else { return false }
        // OsWiz assigns a locally administered unicast address when installing.
        return first & 3 == 2
    }

    private static func privateIP(_ value: String) -> Bool {
        let parts = value.split(separator: ".", omittingEmptySubsequences: false)
        guard parts.count == 4 else { return false }
        var octets: [UInt8] = []
        for part in parts {
            guard let byte = UInt8(part), String(byte) == part else { return false }
            octets.append(byte)
        }
        return octets[0] == 10 ||
            (octets[0] == 172 && (16...31).contains(octets[1])) ||
            (octets[0] == 192 && octets[1] == 168)
    }

    static func resolve(_ arguments: [String], collect: () throws -> [GuestAdapter]) throws -> String {
        guard arguments.count == 1, validMAC(arguments[0]) else {
            throw AddressFailure("Usage: oswiz-guest-ip MAC_ADDRESS_FROM_OSWIZ_MAC")
        }
        let expected = arguments[0].lowercased()
        let matches = try collect().filter {
            $0.mac.lowercased() == expected && $0.name.hasPrefix("en") && $0.name.count > 2 &&
            $0.name.dropFirst(2).utf8.allSatisfy { (48...57).contains($0) }
        }
        guard matches.count == 1 else {
            throw AddressFailure("Expected one Ethernet adapter matching the VM MAC address.")
        }
        let addresses = Set(matches[0].addresses.filter(privateIP))
        guard addresses.count == 1, let ip = addresses.first else {
            throw AddressFailure("Expected one active private IPv4 address on the matching adapter.")
        }
        return ip
    }

    static func usable(_ flags: UInt32) -> Bool {
        flags & UInt32(IFF_UP) != 0 && flags & UInt32(IFF_RUNNING) != 0 &&
            flags & UInt32(IFF_LOOPBACK | IFF_POINTOPOINT) == 0
    }

    #if os(macOS)
    static func localAdapters() throws -> [GuestAdapter] {
        var head: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&head) == 0, let first = head else {
            throw AddressFailure("Cannot read local network interface addresses.")
        }
        defer { freeifaddrs(first) }
        var ips: [String: [String]] = [:]
        var cursor: UnsafeMutablePointer<ifaddrs>? = first
        while let node = cursor {
            let item = node.pointee
            cursor = item.ifa_next
            guard let addr = item.ifa_addr, Int32(addr.pointee.sa_family) == AF_INET,
                  usable(item.ifa_flags) else { continue }
            var host = [CChar](repeating: 0, count: Int(NI_MAXHOST))
            let result = getnameinfo(addr, socklen_t(addr.pointee.sa_len), &host, socklen_t(NI_MAXHOST),
                                     nil, 0, NI_NUMERICHOST)
            guard result == 0 else { throw AddressFailure("Cannot read local IPv4 address.") }
            ips[String(cString: item.ifa_name), default: []].append(String(cString: host))
        }
        guard let devices = SCNetworkInterfaceCopyAll() as NSArray as? [SCNetworkInterface] else {
            throw AddressFailure("Cannot read local network adapters.")
        }
        return devices.compactMap { device in
            guard let name = SCNetworkInterfaceGetBSDName(device) as String?,
                  let mac = SCNetworkInterfaceGetHardwareAddressString(device) as String? else { return nil }
            return GuestAdapter(name: name, mac: mac, addresses: ips[name] ?? [])
        }
    }
    #endif
}

#if !GUEST_ADDRESS_TESTS
@main
struct GuestAddressCLI {
    static func main() {
        do {
            print(try GuestAdapter.resolve(Array(CommandLine.arguments.dropFirst()), collect: GuestAdapter.localAdapters))
        } catch {
            FileHandle.standardError.write(Data("oswiz-guest-ip: \(error.localizedDescription)\n".utf8))
            exit(1)
        }
    }
}
#endif
