// SPDX-FileCopyrightText: Copyright 2026 shadNet Project
// SPDX-License-Identifier: GPL-2.0-or-later
import SwiftUI

struct MainView: View {
    @Environment(Launcher.self) private var launcher
    static let size = CGSize(width: 860, height: 700)

    var body: some View {
        HStack(spacing: 0) {
            Sidebar()
            VStack(spacing: 0) {
                ScrollView {
                    page.padding(20).frame(maxWidth: .infinity, alignment: .topLeading)
                }
                BottomBar()
            }
        }
        .frame(minWidth: 760, minHeight: 560)
        .foregroundStyle(Color.ink)
        .tint(Color.blood)
        .background(Color.page)
    }

    @ViewBuilder private var page: some View {
        switch launcher.page {
        case .play: PlayPage()
        case .saves: SavesPage()
        case .settings: SettingsPage()
        case .about: AboutPage()
        }
    }
}

struct Sidebar: View {
    @Environment(Launcher.self) private var launcher

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("Yharnam\nTogether").font(.system(size: 23, weight: .semibold, design: .serif))
                .accessibilityLabel("Yharnam Together")
            Text("Unofficial Mac build").font(.caption).foregroundStyle(Color.faint).padding(.bottom, 14)
            ForEach(Page.allCases, id: \.self) { page in
                let chosen = launcher.page == page
                Button { launcher.page = page } label: {
                    HStack(spacing: 8) {
                        Image(systemName: ["Play": "play.fill", "Saves": "archivebox.fill", "Settings": "slider.horizontal.3",
                                           "About": "info.circle"][page.rawValue]!)
                            .frame(width: 20).foregroundStyle(chosen ? Color.blood : Color.faint)
                        Text(page.rawValue).fontWeight(chosen ? .semibold : .regular)
                        Spacer(minLength: 0)
                    }
                    .padding(.horizontal, 10).padding(.vertical, 7)
                    .background(chosen ? Color.card : Color.clear, in: .rect(cornerRadius: 7))
                    .contentShape(.rect(cornerRadius: 7))
                }
                .buttonStyle(.plain)
                .accessibilityLabel(page.rawValue)
                .accessibilityAddTraits(chosen ? [.isButton, .isSelected] : .isButton)
            }
            Spacer()
            if let release = launcher.state?.build.release {
                Text("BBSC release \(release)").font(.caption).foregroundStyle(Color.faint)
            }
        }
        .padding(16)
        .frame(width: 176, alignment: .leading)
        .frame(maxHeight: .infinity)
        .background(Color.side)
    }
}

/// Always there: what is going on, and Play.
struct BottomBar: View {
    @Environment(Launcher.self) private var launcher

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let ending = launcher.ending, !ending.ok { GameError(ending: ending) }
            if let problem = launcher.problem { Say(kind: .bad, text: problem) }
            HStack(spacing: 12) {
                if launcher.busy != nil || launcher.phase == .starting || launcher.phase == .stopping {
                    ProgressView().controlSize(.small).accessibilityHidden(true)
                }
                Text(line).foregroundStyle(Color.faint).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 12)
                if launcher.playing {
                    if launcher.canForce {
                        Button("Force Quit Game") { Task { await launcher.stop(force: true) } }.buttonStyle(Quiet())
                            .help("What was not saved yet is lost.")
                    }
                    Button("Stop Game") { Task { await launcher.stop() } }
                        .buttonStyle(Primary())
                        .disabled(launcher.phase == .stopping || launcher.phase == .starting)
                } else {
                    Button("Play") { Task { await launcher.play() } }
                        .buttonStyle(Primary())
                        .disabled(launcher.missing != nil || launcher.busy != nil)
                        .accessibilityHint(launcher.missing ?? "Starts the game")
                }
            }
        }
        .padding(.horizontal, 20).padding(.vertical, 14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.card)
        .overlay(alignment: .top) { Color.line.frame(height: 1) }
    }

    private var line: String {
        if let busy = launcher.busy { return busy }
        switch launcher.phase {
        case .starting: return "Starting the game…"
        case .stopping: return "Waiting for the game to save and quit…"
        case .running: return launcher.status
            ?? "The game has its own window. The first time, it takes a few minutes to appear."
        case .idle: break
        }
        if launcher.playing { return "The game is running in its own window." }
        return launcher.missing ?? "Ready to play."
    }
}

struct GameError: View {
    @Environment(Launcher.self) private var launcher
    var ending: Launcher.Ending

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Say(kind: .bad, text: ending.text)
            if !ending.lines.isEmpty {
                ScrollView {
                    Text(ending.lines.joined(separator: "\n")).font(.system(.caption, design: .monospaced))
                        .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                }
                .defaultScrollAnchor(.bottom) // the last lines say why
                .frame(maxHeight: 96)
                .padding(8)
                .background(Color.page, in: .rect(cornerRadius: 7))
                .accessibilityLabel("The last lines of the game's log")
            }
            HStack {
                Button("Show the Log Folder") {
                    NSWorkspace.shared.open(URL(filePath: launcher.state?.folders.log ?? "/"))
                }
                .buttonStyle(Quiet())
                Button("Dismiss") { launcher.ending = nil }.buttonStyle(Quiet())
            }
        }
    }
}
