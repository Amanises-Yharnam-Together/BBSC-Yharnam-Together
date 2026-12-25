// SPDX-FileCopyrightText: Copyright 2026 shadNet Project
// SPDX-License-Identifier: GPL-2.0-or-later

// Yharnam Together.app. For its tests, and never opening a window:
//   --snapshot DIR           pictures of every page and state (Snapshots.swift)
//   --check GAME             drives the real backend through a whole session (Check.swift)
//   --home DIR               another folder than ~/Library/Application Support/YharnamTogetherMac
import SwiftUI

@main struct Main {
    static func option(_ name: String) -> String? {
        let arguments = CommandLine.arguments
        guard let at = arguments.firstIndex(of: name), at + 1 < arguments.count else { return nil }
        return arguments[at + 1]
    }

    @MainActor static func main() {
        signal(SIGPIPE, SIG_IGN) // a backend that ended early is an error to show, not the end of the app
        if let folder = option("--snapshot") {
            Snapshots.write(to: URL(filePath: folder))
        } else if let game = option("--check") {
            Check.run(game: game, windows: option("--windows"), waiting: option("--waiting"))
        } else {
            YharnamTogetherApp.main()
        }
    }

    static var backend: Backend {
        Backend(contents: Bundle.main.bundleURL.appending(path: "Contents"), home: option("--home"))
    }
}

struct YharnamTogetherApp: App {
    @NSApplicationDelegateAdaptor(Delegate.self) private var delegate

    var body: some Scene {
        Window("Yharnam Together", id: "main") {
            MainView()
                .environment(delegate.launcher)
                .task { await delegate.launcher.refresh() }
                .task {
                    // A server that stopped, a VPN that came up, a game started before: every 10 seconds.
                    while !Task.isCancelled {
                        try? await Task.sleep(for: .seconds(10))
                        let launcher = delegate.launcher
                        if NSApp.isActive || launcher.state?.host.running == true, launcher.phase == .idle {
                            await launcher.refresh()
                        }
                    }
                }
        }
        .defaultSize(MainView.size)
        .commands { Commands(launcher: delegate.launcher) }
    }
}

struct Commands: SwiftUI.Commands {
    var launcher: Launcher

    var body: some SwiftUI.Commands {
        CommandGroup(replacing: .newItem) {}
        CommandGroup(replacing: .appInfo) {
            Button("About Yharnam Together") { launcher.page = .about }
        }
        CommandMenu("Game") {
            Button("Play") { Task { await launcher.play() } }
                .keyboardShortcut("p").disabled(launcher.playing || launcher.missing != nil || launcher.busy != nil)
            Button("Stop Game") { Task { await launcher.stop() } }
                .keyboardShortcut(".").disabled(launcher.phase != .running && launcher.state?.running ?? 0 == 0)
            Divider()
            Button("Choose Bloodborne Folder…") { chooseGame(launcher) }
                .keyboardShortcut("o").disabled(launcher.playing || launcher.busy != nil)
            Button(launcher.state?.host.running == true ? "Stop Hosting" : "Start Hosting") {
                Task {
                    if launcher.state?.host.running == true { await launcher.stopHosting() } else { await launcher.startHosting() }
                }
            }
            .keyboardShortcut("h", modifiers: [.command, .shift])
            .disabled(launcher.playing || launcher.busy != nil || launcher.state == nil)
        }
        CommandGroup(before: .windowList) {
            ForEach(Array(Page.allCases.enumerated()), id: \.element) { number, page in
                Button(page.rawValue) { launcher.page = page }
                    .keyboardShortcut(KeyEquivalent(Character("\(number + 1)")))
            }
            Divider()
        }
    }
}

@MainActor final class Delegate: NSObject, NSApplicationDelegate {
    let launcher = Launcher(backend: Main.backend)

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    /// The server is a program of its own: it would go on without the window, unseen.
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard launcher.state?.host.running == true else { return .terminateNow }
        let alert = NSAlert()
        alert.messageText = "You are still hosting."
        alert.informativeText = launcher.playing
            ? "Close the game first to stop hosting. If you quit now, your server keeps running for you and your friends."
            : "Stop hosting? Friends in your world are disconnected. If you keep hosting, your server runs until you open "
            + "Yharnam Together again and stop it."
        if !launcher.playing { alert.addButton(withTitle: "Stop Hosting and Quit") }
        alert.addButton(withTitle: "Quit and Keep Hosting")
        alert.addButton(withTitle: "Cancel").keyEquivalent = "\u{1b}"
        let answer = alert.runModal().rawValue - NSApplication.ModalResponse.alertFirstButtonReturn.rawValue
            + (launcher.playing ? 1 : 0)
        switch answer {
        case 0:
            Task {
                await launcher.stopHosting()
                sender.reply(toApplicationShouldTerminate: launcher.state?.host.running != true)
            }
            return .terminateLater
        case 1: return .terminateNow
        default: return .terminateCancel
        }
    }
}
