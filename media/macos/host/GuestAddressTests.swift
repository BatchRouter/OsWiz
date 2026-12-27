import Foundation
#if os(macOS)
import Darwin
#else
import Glibc
#endif

@main
struct GuestAddressTests {
    static func main() throws {
        let mac = "02:1b:3c:4d:aa:08"
        func adapter(_ ips: [String], name: String = "en0") -> GuestAdapter {
            GuestAdapter(name: name, mac: mac, addresses: ips)
        }
        let other = GuestAdapter(name: "en1", mac: "02:00:00:00:00:03", addresses: ["10.0.0.9"])
        for args in [[], ["--help"], ["../../bad"], [mac, "--extra"], [mac + "\n"],
                     ["01:00:00:00:00:00"], ["02:0g:00:00:00:00"], ["02:+0:00:00:00:00"]] {
            do {
                _ = try GuestAdapter.resolve(args) { fatalError("Interface scan before argument validation") }
                throw HostError("Accepted invalid MAC arguments")
            } catch is AddressFailure {}
        }
        let active = UInt32(IFF_UP | IFF_RUNNING)
        guard GuestAdapter.usable(active) else { throw HostError("Rejected active interface") }
        for flags in [0, UInt32(IFF_RUNNING), UInt32(IFF_UP), active | UInt32(IFF_POINTOPOINT),
                      active | UInt32(IFF_LOOPBACK)] {
            guard !GuestAdapter.usable(flags) else { throw HostError("Accepted invalid interface flags") }
        }
        for ip in ["10.0.0.1", "172.16.0.3", "172.31.254.8", "192.168.64.5"] {
            let selected = try GuestAdapter.resolve([mac.uppercased()]) {
                [other, adapter([ip, ip, "169.254.1.1", "fe80::7"], name: "en10")]
            }
            guard selected == ip else { throw HostError("Selected incorrect address") }
        }
        print("PASS guest adapter arguments, interface flags and private IPv4 ranges")
        func reject(_ adapters: [GuestAdapter]) throws {
            do {
                _ = try GuestAdapter.resolve([mac]) { adapters }
                throw HostError("Unexpected guest IP match")
            } catch is AddressFailure {}
        }
        for ip in ["127.0.0.1", "::1", "169.254.1.22", "224.1.2.3", "8.8.8.8", "172.15.0.9",
                   "172.32.0.9", "192.169.0.3", "10.0.0.256", "10.0.0.01", "10.0.0.1:5900",
                   "10.0.0.2\n", "10.0.0.3;exit", "10.0.0.1 --extra"] {
            try reject([adapter([ip])])
        }
        for name in ["lo0", "bridge0", "utun0", "en", "en0;exit", "en0.1"] {
            try reject([adapter(["10.0.0.8"], name: name)])
        }
        try reject([other])
        try reject([adapter([])])
        try reject([adapter(["10.0.0.1", "10.0.0.2"])])
        try reject([adapter(["10.0.0.1"]), adapter(["10.0.0.2"], name: "en2")])
        print("PASS ambiguous adapters and addresses, link-local, public and malformed address rejection")
    }
}
