// SPDX-FileCopyrightText: Copyright 2026 shadNet Project
// SPDX-License-Identifier: GPL-2.0-or-later

// What the window shows and what its buttons ask of coop_app.py.
import AppKit
import Observation

enum Page: String, CaseIterable {
    case play = "Play"
    case saves = "Saves"
    case settings = "Settings"
    case about = "About"
}

@MainActor @Observable final class Launcher {
    struct Ending {
        var ok: Bool
        var text: String
        var lines: [String]
    }
    enum Phase {
        case idle, starting, running, stopping
    }

    let backend: Backend? // nil: a picture of a state (Snapshots.swift)
    var state: AppState?
    var page = Page.play
    var busy: String? // what is under way, in words
    var problem: String? // why the last thing asked for did not happen

    // The game
    var phase = Phase.idle
    var status: String?
    var ending: Ending?
    var canForce = false

    // Picture settings on their way to the game's file
    private var unsaved: [String: String] = [:]
    private var saving: Task<Void, Never>?

    // Join a friend
    var friend = ""
    var answer: JoinAnswer?

    // The public server
    var name = ""
    var password = ""
    var creating = false

    // Saves
    var found: SavesFound?
    var askReplace = false
    var copied: SavesCopied?
    var tookId = false

    init(backend: Backend?) {
        self.backend = backend
    }

    // MARK: What can be done now

    var mode: Mode { state?.settings.mode ?? .host }
    var playing: Bool { phase != .idle || (state?.running ?? 0) != 0 }

    /// What is still missing before Play; nil when nothing is.
    var missing: String? {
        guard let state else { return "Starting…" }
        if !state.build.problem.isEmpty { return state.build.problem }
        if !state.game.ok { return "Choose your Bloodborne folder first." }
        if state.saves.edited { return "This save was changed with a save editor: it cannot be played online." }
        switch mode {
        case .host: return state.host.running ? nil : "Start hosting first."
        case .join:
            if friend.trimmingCharacters(in: .whitespaces).isEmpty { return "Type your friend's address first." }
            return answer?.otherKey == true ? "Ask your friend whether their server is new." : nil
        case .publicServer:
            if !state.public.recoveryCode.isEmpty { return "Save your recovery code first." }
            return state.public.signedIn ? nil : "Sign in first."
        }
    }

    // MARK: Asking

    /// `work` while `busy` says what goes on; a refusal is shown in the player's words.
    @discardableResult
    func doing(_ what: String, _ work: () async throws -> Void) async -> Bool {
        guard busy == nil else { return false }
        busy = what
        problem = nil
        // macOS asks once before an app reads the Desktop, Documents, Downloads or another drive, and
        // everything waits for the answer.
        let hint = Task {
            try? await Task.sleep(for: .seconds(4))
            if !Task.isCancelled { busy = what + " If macOS asks to access a folder, choose Allow." }
        }
        defer {
            hint.cancel()
            busy = nil
        }
        do {
            try await work()
            return true
        } catch {
            problem = error.localizedDescription
            return false
        }
    }

    private func take(_ command: String, _ request: [String: Any] = [:]) async throws {
        guard let backend else { return }
        var new: AppState = try await backend.ask(command, request)
        if state == nil { friend = new.settings.friend }
        if saving != nil, let shown = state?.picture { new.picture = shown } // newer than the answer
        state = new
    }

    /// Quietly: the server may have stopped, a VPN come up, the game ended.
    func refresh() async {
        guard busy == nil else { return }
        do {
            try await take("state")
        } catch {
            problem = error.localizedDescription
        }
    }

    func set(_ changes: [String: Any]) async {
        await doing("Saving…") { try await take("set", changes) }
    }

    /// Picture settings: shown at once and saved behind it, so that quick changes are none too many.
    func picture(_ changes: [String: String]) {
        state?.picture.values.merge(changes) { $1 }
        unsaved.merge(changes) { $1 }
        guard let backend, saving == nil else { return }
        problem = nil
        saving = Task {
            while !unsaved.isEmpty {
                let changes = unsaved
                unsaved = [:]
                do {
                    let saved: AppState.Picture = try await backend.ask("picture", changes)
                    if unsaved.isEmpty { state?.picture = saved }
                } catch {
                    (problem, unsaved) = (error.localizedDescription, [:])
                }
            }
            saving = nil
            if problem != nil { await refresh() } // what is really kept
        }
    }

    func resetPicture() async {
        await savedPicture()
        await doing("Saving…") {
            guard let backend else { return }
            let first: AppState.Picture = try await backend.ask("picture", ["reset": true])
            state?.picture = first
        }
    }

    /// Returns when every picture setting is in the game's file.
    func savedPicture() async { await saving?.value }

    func choose(_ mode: Mode) async {
        answer = nil
        await set(["mode": mode.rawValue])
    }

    func chooseGame(_ folder: String) async {
        await doing("Looking at the game…") { try await take("set", ["game": folder]) }
    }

    func startHosting() async {
        await doing("Starting the server…") { try await take("host-start") }
    }

    func stopHosting() async {
        await doing("Stopping the server…") { try await take("host-stop") }
    }

    func checkFriend(trustNewKey: Bool = false) async {
        answer = nil
        await doing("Asking your friend's server…") {
            guard let backend else { return }
            try await take("set", ["friend": friend])
            answer = try await backend.ask("join-check", ["trust_new_key": trustNewKey])
        }
    }

    func signIn() async {
        let request = ["name": name, "password": password]
        password = ""
        let command = creating ? "sign-up" : "sign-in"
        if await doing(creating ? "Making your account…" : "Signing in…", { try await take(command, request) }) {
            creating = false
        }
    }

    func signOut() async {
        await doing("Signing out…") { try await take("sign-out") }
    }

    func savedRecoveryCode() async {
        await doing("Saving…") { try await take("recovery-code-saved") }
    }

    var recoveryCode: String {
        guard let path = state?.public.recoveryCode, !path.isEmpty else { return "" }
        return ((try? String(contentsOfFile: path, encoding: .utf8)) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    }

    // MARK: Saves

    func lookAtSaves(_ folder: String) async {
        (found, copied, askReplace, tookId) = (nil, nil, false, false)
        await doing("Looking for saves…") { found = try await backend?.ask("saves-look", ["source": folder]) }
    }

    func copySaves(replace: Bool = false) async {
        guard let found else { return }
        await doing("Copying the saves…") {
            guard let backend else { return }
            let done: SavesCopied = try await backend.ask("saves-copy", ["source": found.folder, "replace": replace])
            askReplace = done.needsReplace
            if !done.needsReplace { copied = done }
            try await take("state")
        }
    }

    func takePlayerId() async {
        guard let found else { return }
        tookId = await doing("Copying your player id…") {
            try await take("account-copy", ["source": found.folder])
        }
    }

    // MARK: The game

    func play() async {
        guard let backend, !playing, missing == nil else { return }
        (phase, ending, status, canForce) = (.starting, nil, nil, false)
        await savedPicture()
        if mode == .join {
            await doing("Asking your friend's server…") { try await take("set", ["friend": friend]) }
        }
        if problem == nil || mode != .join {
            problem = nil
            do {
                try await backend.play { heard($0) }
            } catch {
                problem = error.localizedDescription
            }
        }
        phase = .idle
        await refresh()
    }

    private func heard(_ event: GameEvent) {
        switch event.event {
        case "started": phase = .running
        case "status": status = event.text
        case "ended": ending = Ending(ok: event.ok ?? true, text: event.text ?? "", lines: event.lines ?? [])
        default: break
        }
    }

    /// Asks the game to quit, as closing its window does; after a while it may be ended by force.
    func stop(force: Bool = false) async {
        guard let backend else { return }
        if phase == .running { phase = .stopping }
        do {
            let _: Stopping = try await backend.ask("stop", ["force": force])
            if !force {
                try? await Task.sleep(for: .seconds(12))
                canForce = phase == .stopping || (phase == .idle && playing)
            }
        } catch {
            problem = error.localizedDescription
        }
        if phase == .idle { await refresh() }
    }
}
