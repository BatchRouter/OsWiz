import AppKit

// Two disposable windows for a manual guest-only test. No capture code.
#if !OSWIZ_APPKIT_TEST
@main
#endif
@MainActor
final class Sample: NSObject, NSApplicationDelegate {
    private var panels: [NSWindow] = []

    @objc private func addOne(_ sender: NSButton) {
        sender.tag += 1
        sender.title = "Press count: \(sender.tag)"
    }

    static func main() {
        let delegate = Sample()
        let app = NSApplication.shared
        app.setActivationPolicy(.regular)
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        for (panel, _) in makePanels() {
            panels.append(panel)
            panel.makeKeyAndOrderFront(nil)
        }
        NSApp.activate()
    }

    func makePanels() -> [(NSWindow, NSButton)] {
        var result: [(NSWindow, NSButton)] = []
        for index in 0...1 {
            let frame = NSRect(x: CGFloat(80 + index * 400), y: 200, width: 340, height: 170)
            let panel = NSWindow(contentRect: frame, styleMask: [.titled, .closable, .resizable, .miniaturizable],
                                 backing: .buffered, defer: false)
            panel.title = index == 0 ? "OsWiz • Blue" : "OsWiz • Green"
            panel.isReleasedWhenClosed = false
            panel.minSize = NSSize(width: 260, height: 130)
            let label = NSTextField(labelWithString: "Move this slider, resize or close this window.")
            let slider = NSSlider(frame: .zero)
            slider.minValue = 0
            slider.maxValue = 100
            slider.doubleValue = Double(25 + index * 50)
            slider.trackFillColor = index == 0 ? .systemBlue : .systemGreen
            let counter = NSButton(title: "Press count: 0", target: self, action: #selector(addOne(_:)))
            counter.tag = 0
            let stack = NSStackView(views: [label, slider, counter])
            stack.orientation = .vertical
            stack.spacing = 16
            stack.translatesAutoresizingMaskIntoConstraints = false
            if let content = panel.contentView {
                content.addSubview(stack)
                NSLayoutConstraint.activate([
                    stack.centerXAnchor.constraint(equalTo: content.centerXAnchor),
                    stack.centerYAnchor.constraint(equalTo: content.centerYAnchor),
                    slider.widthAnchor.constraint(equalTo: content.widthAnchor, multiplier: 0.8)
                ])
            }
            result.append((panel, counter))
        }
        return result
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}
