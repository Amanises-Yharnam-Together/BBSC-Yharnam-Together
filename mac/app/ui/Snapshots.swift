// SPDX-FileCopyrightText: Copyright 2026 shadNet Project
// SPDX-License-Identifier: GPL-2.0-or-later

// Every page and state as a picture, light and dark, for looking at the window without opening it: the
// window made here is never shown.
import SwiftUI

@MainActor enum Snapshots {
    private static func state() -> AppState {
        AppState(
            settings: .init(mode: .host, game: "/Users/hunter/Games/Bloodborne", friend: "", fps: "60", hideGlow: false),
            picture: picture([:]),
            game: .init(ok: true, folder: "/Users/hunter/Games/Bloodborne", edition: "CUSA03173, version 1.09", problems: [],
                        note: ""),
            host: .init(running: false, ok: false, addresses: [], firewall: "", localOnly: false),
            public: .init(signedIn: false, name: "", recoveryCode: ""),
            saves: .init(any: true, files: 14, partyFiles: 11, newest: "22 November 2026, 21:40", edited: false),
            running: 0, build: .init(release: "1.5.0", problem: ""),
            folders: .init(home: "/", user: "/", log: "/"))
    }

    private static func picture(_ changes: [String: String], drawn: String = "1920x1080") -> AppState.Picture {
        let first = ["aspect_ratio": "16:9", "output_res": "1920x1080", "upscaler": "off", "preset": "0", "sharpen": "1",
                     "sharpness": "0.30", "object_motion": "0", "model_lod": "0", "show_fps": "0", "fps_size": "small",
                     "fps_load": "1", "fps_temps": "1", "fps_more": "1", "fps_position": "top_left", "effect_chromatic_aberration": "1", "effect_dof": "1",
                     "effect_motion_blur": "1", "effect_ssao": "1", "effect_game_aa": "1", "effect_dynamic_shadows": "1",
                     "effect_bloom": "1", "effect_ssr": "0", "skip_intro": "0", "fullscreen": "0"]
        return .init(values: first.merging(changes) { $1 }, outputs: [
            "16:9": ["1280x720", "1600x900", "1920x1080", "2560x1440"], "16:10": ["1280x800", "1680x1050", "1920x1200", "2560x1600"],
        ], drawn: drawn)
    }

    private static let scenes: [(String, (Launcher) -> Void)] = [
        ("01-first-start", { $0.state!.game = .init(ok: false, folder: "", edition: "", problems: [], note: "") }),
        ("02-wrong-game", {
            $0.state!.game = .init(ok: false, folder: "/Users/hunter/Games/CUSA00900", edition: "", problems: [
                "Found CUSA00900 version 01.00 (sce_sys/param.sfo). This app needs the 1.09 update merged into the game folder: "
                    + "copy everything from the dumped 1.09 update (e.g. CUSA03173-patch) into the game folder, replacing files "
                    + "(eboot.bin and sce_sys too)."], note: "")
        }),
        ("03-host", { _ in }),
        ("04-hosting", { launcher in
            launcher.state!.host = .init(running: true, ok: true, addresses: [
                .init(address: "100.101.102.103", kind: "Tailscale"), .init(address: "192.168.1.20", kind: "local network"),
            ], firewall: "", localOnly: false)
        }),
        ("05-hosting-firewall", { launcher in
            launcher.state!.game.note = "Co-op is tested with the European edition (CUSA03173) only. CUSA00900 should work; "
                + "everyone in a team needs the same edition."
            launcher.state!.host = .init(running: true, ok: true, addresses: [
                .init(address: "192.168.1.20", kind: "local network"),
            ], firewall: "The macOS firewall is on. When macOS asks whether \"shadnet\" may accept incoming connections, press "
                + "Allow (or add it in System Settings > Network > Firewall > Options).", localOnly: false)
        }),
        ("06-join", { $0.state!.settings.mode = .join }),
        ("07-join-found", {
            $0.state!.settings.mode = .join
            $0.friend = "100.64.0.9"
            $0.answer = .init(ok: true, text: "100.64.0.9 answers. You can play.", otherKey: false)
        }),
        ("08-join-other-key", {
            $0.state!.settings.mode = .join
            $0.friend = "100.64.0.9"
            $0.answer = .init(ok: false, text: "The server at 100.64.0.9 is not the one you played on before: its key is another. "
                + "If your friend set the server up again, that is expected. If not, someone else may be answering.", otherKey: true)
        }),
        ("09-public", { $0.state!.settings.mode = .publicServer }),
        ("10-public-new-account", {
            $0.state!.settings.mode = .publicServer
            $0.creating = true
            $0.name = "Hunter"
            $0.password = "not a password"
            $0.problem = "That name is taken: choose another."
        }),
        ("11-public-signed-in", {
            $0.state!.settings.mode = .publicServer
            $0.state!.public = .init(signedIn: true, name: "Hunter", recoveryCode: "")
        }),
        ("12-starting", {
            $0.state!.host = .init(running: true, ok: true, addresses: [.init(address: "192.168.1.20", kind: "local network")],
                                   firewall: "", localOnly: false)
            $0.phase = .starting
        }),
        ("13-refused-while-playing", {
            $0.state!.settings.mode = .join
            $0.friend = "100.64.0.9"
            $0.phase = .running
            $0.canForce = true
            $0.status = "The co-op server refused this game: your game is version 1.5.0, the server runs 1.4.0: update in the "
                + "launcher"
        }),
        ("14-crashed", {
            $0.ending = .init(ok: false, text: "The game crashed (SIGSEGV).", lines: [
                "Runtime: arm64, bbcpu", "GPU: Apple M4", "Save data: mounted", "Window: 1920x1080", "Guest thread 14 started",
                "Runtime: fault in the guest at 0x20348b8", "Thread: BB main", "Report written to user/log"])
        }),
        ("15-recovery-code", {
            $0.state!.settings.mode = .publicServer
            $0.state!.public = .init(signedIn: true, name: "Hunter", recoveryCode: example)
        }),
        ("20-saves", { $0.page = .saves }),
        ("21-saves-none", {
            $0.page = .saves
            $0.state!.saves = .init(any: false, files: 0, partyFiles: 0, newest: "", edited: false)
        }),
        ("22-saves-replace", {
            $0.page = .saves
            $0.found = found
            $0.askReplace = true
        }),
        ("23-saves-copied", {
            $0.page = .saves
            $0.found = found
            $0.copied = .init(copied: 14, needsReplace: false, kept: "/Users/hunter/2026-12-23 11.45.30")
        }),
        ("30-settings", { $0.page = .settings }),
        ("31-settings-unlocked", {
            $0.page = .settings
            $0.state!.settings.fps = "uncap"
            $0.state!.settings.hideGlow = true
        }),
        ("32-settings-16-10", {
            $0.page = .settings
            $0.state!.picture = picture(["aspect_ratio": "16:10", "output_res": "1920x1200", "upscaler": "metalfx", "preset": "3",
                                         "fullscreen": "1", "show_fps": "1"], drawn: "960x600")
        }),
        ("33-settings-while-playing", {
            $0.page = .settings
            $0.phase = .running
        }),
        ("40-about", { $0.page = .about }),
    ]

    private static let found = SavesFound(
        folder: "/Volumes/USB/YharnamTogether/user", files: 14, partyFiles: 11, newest: "28 November 2026, 23:12", edited: false,
        hasId: true, mine: .init(any: true, files: 14, partyFiles: 11, newest: "22 November 2026, 21:40", edited: false))
    private static let example = FileManager.default.temporaryDirectory.appending(path: "example-code.txt").path

    static func write(to folder: URL) {
        NSApplication.shared.setActivationPolicy(.prohibited)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        try? "ABCD-EFGH-JKMN-PQRS-TVWX".write(toFile: example, atomically: true, encoding: .utf8)
        for (name, change) in scenes {
            for (look, appearance) in [("light", NSAppearance.Name.aqua), ("dark", .darkAqua)] {
                let launcher = Launcher(backend: nil)
                launcher.state = state()
                change(launcher)
                picture(MainView().environment(launcher), appearance, folder.appending(path: "\(name)-\(look).png"))
            }
        }
        try? FileManager.default.removeItem(atPath: example)
        print("\(scenes.count * 2) pictures in \(folder.path)")
    }

    private static func picture(_ view: some View, _ appearance: NSAppearance.Name, _ file: URL) {
        let host = NSHostingView(rootView: view)
        let window = NSWindow(contentRect: CGRect(origin: .zero, size: MainView.size), styleMask: [.titled], backing: .buffered,
                              defer: false)
        window.isReleasedWhenClosed = false
        window.appearance = NSAppearance(named: appearance)
        window.contentView = host
        host.frame = CGRect(origin: .zero, size: MainView.size)
        host.layoutSubtreeIfNeeded()
        RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.15))
        host.layoutSubtreeIfNeeded()
        let size = MainView.size
        guard let image = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size.width * 2), pixelsHigh: Int(size.height * 2),
                                           bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                           colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0) else { return }
        image.size = size
        host.cacheDisplay(in: host.bounds, to: image)
        try? image.representation(using: .png, properties: [:])?.write(to: file)
    }
}
