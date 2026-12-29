// Synthetic Linux counterpart of LiveCaptureTest. No Mac capture data is used.
import Foundation

@main
struct PanelSequence {
    private static func write(_ data: Data?) throws {
        guard let data else { throw WindowError("Expected a visible panel update.") }
        try FileHandle.standardOutput.write(contentsOf: data)
    }

    static func main() throws {
        guard CommandLine.arguments.dropFirst().elementsEqual(["--synthetic-panels"]) else {
            throw WindowError("Pass --synthetic-panels to emit the test stream.")
        }
        var publisher = Publisher(try Selection(["capture", "org.oswiz.Swatch", "71", "11,12", "3"]))
        for (index, channel) in [(0, 2), (1, 1), (0, 0)] {
            let frame = try Bounds(Int32(index * 184), 0, 160, 96)
            let stride = frame.width * 4
            var bgra = [UInt8](repeating: 0, count: stride * frame.height)
            for y in 0..<frame.height {
                for x in 0..<frame.width {
                    let offset = y * stride + x * 4
                    bgra[offset + 3] = 255
                    if (20..<140).contains(x) && (16..<80).contains(y) {
                        bgra[offset + channel] = 255
                    }
                }
            }
            try bgra.withUnsafeBytes { (rows: UnsafeRawBufferPointer) in
                try write(publisher.update(UInt32(11 + index), frame: frame, rows: rows, stride: stride))
            }
        }
        try write(publisher.close(11))
        try write(publisher.close(12))
    }
}
