// SPDX-FileCopyrightText: Copyright 2026 shadNet Project
// SPDX-License-Identifier: GPL-2.0-or-later

// The buttons without the window: the same Launcher against the app's own backend, for mac/app/tests/test_app.py
// (a stubbed game). One line per step; exit code 0 when each did what the window would show.
import Foundation

@MainActor enum Check {
    static func run(game: String, windows: String?, waiting: String?) {
        Task {
            let ok = await session(game, windows, waiting)
            print(ok ? "session ok" : "session FAILED")
            exit(ok ? 0 : 1)
        }
        RunLoop.main.run()
    }

    private static var good = true

    private static func step(_ what: String, _ done: Bool, _ launcher: Launcher) {
        print("\(done ? "ok  " : "FAIL") \(what)" + (done ? "" : ": \(launcher.problem ?? launcher.missing ?? "")"))
        good = good && done
    }

    private static func until(_ so: () -> Bool) async {
        for _ in 0..<100 where !so() { try? await Task.sleep(for: .milliseconds(100)) }
    }

    private static func session(_ game: String, _ windows: String?, _ waiting: String?) async -> Bool {
        let launcher = Launcher(backend: Main.backend)
        await launcher.refresh()
        step("the first state", launcher.state != nil && launcher.missing == "Choose your Bloodborne folder first.", launcher)
        guard launcher.state != nil else { return false }
        await launcher.chooseGame("/usr/bin")
        step("a folder without the game is refused", launcher.problem?.contains("eboot.bin") == true, launcher)
        await launcher.chooseGame(game)
        step("the game", launcher.state?.game.ok == true && launcher.missing == "Start hosting first.", launcher)
        if let windows {
            await launcher.lookAtSaves(windows)
            await launcher.copySaves()
            step("the saves from Windows", launcher.copied != nil && launcher.state?.saves.any == true, launcher)
            await launcher.takePlayerId()
            step("the player id from Windows", launcher.tookId, launcher)
        }
        await launcher.set(["fps": "30", "hide_glow": true])
        step("the settings", launcher.state?.settings.fps == "30" && launcher.state?.settings.hideGlow == true, launcher)
        launcher.picture(["aspect_ratio": "16:10"])
        launcher.picture(["upscaler": "metalfx"]) // before the first is saved
        launcher.picture(["fullscreen": "1"])
        step("a picture setting shows at once", launcher.state?.picture.values["fullscreen"] == "1", launcher)
        await launcher.savedPicture()
        step("the picture settings are kept", launcher.state?.picture.values["output_res"] == "1680x1050"
            && launcher.state?.picture.values["preset"] == "1" && launcher.state?.picture.drawn == "1120x700", launcher)
        await launcher.startHosting()
        step("hosting", launcher.state?.host.ok == true && launcher.missing == nil, launcher)
        await launcher.play()
        step("a game played to its end", launcher.ending?.ok == true && launcher.phase == .idle, launcher)
        if let waiting { // a game that goes on until it is asked to quit
            await launcher.chooseGame(waiting)
            let played = Task { await launcher.play() }
            await until { launcher.phase == .running }
            step("the window hears that the game runs", launcher.phase == .running && launcher.playing, launcher)
            let stopped = Task { await launcher.stop() }
            await until { launcher.phase == .idle }
            step("Stop Game ends it", launcher.phase == .idle && launcher.ending?.ok == true, launcher)
            stopped.cancel()
            await played.value
            await launcher.chooseGame(game)
        }
        await launcher.choose(.join)
        launcher.friend = "127.0.0.1"
        await launcher.checkFriend()
        step("a friend's server is found", launcher.answer?.ok == true, launcher)
        await launcher.play()
        step("a game joined", launcher.ending?.ok == true && launcher.problem == nil, launcher)
        await launcher.stopHosting()
        step("the server stops", launcher.state?.host.running == false, launcher)
        await launcher.play()
        step("no server: no game, and why", launcher.problem?.hasPrefix("No answer from") == true, launcher)
        await launcher.choose(.publicServer)
        step("the public server asks for a sign-in", launcher.missing == "Sign in first.", launcher)
        return good
    }
}
