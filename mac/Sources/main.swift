import AppKit

if let at = CommandLine.arguments.firstIndex(of: "--draw"), CommandLine.arguments.count > at + 1 {
    MainActor.assumeIsolated { Pictures.draw(into: URL(fileURLWithPath: CommandLine.arguments[at + 1])) }
} else {
    let app = NSApplication.shared
    let delegate = MainActor.assumeIsolated { AppDelegate() }
    app.delegate = delegate
    app.run()
}
