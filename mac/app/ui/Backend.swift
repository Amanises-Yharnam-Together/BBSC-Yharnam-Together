// SPDX-FileCopyrightText: Copyright 2026 shadNet Project
// SPDX-License-Identifier: GPL-2.0-or-later

// Runs coop_app.py: one program per command, the request as a line of JSON on its standard input
// (never an argument: it may hold a password), its answers as lines of JSON.
import Foundation

struct AppState: Decodable {
    struct Settings: Decodable {
        var mode: Mode
        var game: String
        var friend: String
        var fps: String
        var hideGlow: Bool
    }
    /// The game's own picture settings (coop_app.py, picture): each by its name in the game's file.
    struct Picture: Decodable {
        var values: [String: String]
        var outputs: [String: [String]] // of each aspect ratio, smallest first
        var drawn: String // the size drawn before the upscaler fills the output
    }
    struct Game: Decodable {
        var ok: Bool
        var folder: String
        var edition: String
        var problems: [String]
        var note: String
    }
    struct Address: Decodable, Hashable {
        var address: String
        var kind: String
    }
    struct Host: Decodable {
        var running: Bool
        var ok: Bool
        var addresses: [Address]
        var firewall: String
        var localOnly: Bool
    }
    struct Public: Decodable {
        var signedIn: Bool
        var name: String
        var recoveryCode: String // a file that holds it, once
    }
    struct Saves: Decodable {
        var any: Bool
        var files: Int
        var partyFiles: Int
        var newest: String
        var edited: Bool
    }
    struct Build: Decodable {
        var release: String
        var problem: String
    }
    struct Folders: Decodable {
        var home: String
        var user: String
        var log: String
    }
    var settings: Settings
    var picture: Picture
    var game: Game
    var host: Host
    var `public`: Public
    var saves: Saves
    var running: Int
    var build: Build
    var folders: Folders
}

enum Mode: String, Decodable, CaseIterable {
    case host, join
    case publicServer = "public"
}

struct JoinAnswer: Decodable {
    var ok: Bool
    var text: String
    var otherKey: Bool
}

struct SavesFound: Decodable {
    var folder: String
    var files: Int
    var partyFiles: Int
    var newest: String
    var edited: Bool
    var hasId: Bool
    var mine: AppState.Saves
}

struct SavesCopied: Decodable {
    var copied: Int
    var needsReplace: Bool
    var kept: String
}

struct Stopping: Decodable {
    var stopping: Bool
}

struct GameEvent: Decodable {
    var event: String?
    var text: String?
    var ok: Bool?
    var lines: [String]?
    var error: String?
}

struct Refusal: LocalizedError {
    var text: String
    var errorDescription: String? { text }
}

struct Backend: Sendable {
    var contents: URL
    var home: String?

    private var python: URL {
        let carried = contents.appending(path: "Resources/python/bin/python3")
        return FileManager.default.isExecutableFile(atPath: carried.path)
            ? carried : URL(filePath: "/usr/bin/python3")
    }

    private func start(_ command: String, _ request: [String: Any]) throws -> FileHandle {
        let process = Process()
        process.executableURL = python
        process.arguments = ["-B", "-E", "-s", contents.appending(path: "Resources/coop/app/coop_app.py").path,
                             command, "--contents", contents.path] + (home.map { ["--home", $0] } ?? [])
        let input = Pipe(), output = Pipe()
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        do {
            try process.run()
        } catch {
            throw Refusal(text: "This copy of the app is damaged: its Python does not start. Download it again.")
        }
        var line = try JSONSerialization.data(withJSONObject: request)
        line.append(0x0A)
        try? input.fileHandleForWriting.write(contentsOf: line)
        try? input.fileHandleForWriting.close()
        return output.fileHandleForReading
    }

    static func decoded<T: Decodable>(_ type: T.Type, _ line: Data) throws -> T {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        if let refused = try? decoder.decode(GameEvent.self, from: line), let error = refused.error {
            throw Refusal(text: error)
        }
        do {
            return try decoder.decode(type, from: line)
        } catch {
            throw Refusal(text: "This copy of the app is damaged: it does not understand its own answer. "
                + "Download it again.")
        }
    }

    /// The one answer of a command.
    func ask<T: Decodable & Sendable>(_ command: String, _ request: [String: Any] = [:]) async throws -> T {
        let output = try start(command, request)
        let answer = await Task.detached { (try? output.readToEnd()) ?? Data() }.value
        return try Self.decoded(T.self, answer)
    }

    /// `play`: every line as it comes, until the game has ended.
    func play(_ heard: @MainActor (GameEvent) -> Void) async throws {
        let output = try start("play", [:])
        for try await line in output.bytes.lines {
            await heard(try Self.decoded(GameEvent.self, Data(line.utf8)))
        }
    }
}
