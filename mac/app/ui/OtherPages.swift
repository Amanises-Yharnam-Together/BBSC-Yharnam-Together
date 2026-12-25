// SPDX-FileCopyrightText: Copyright 2026 shadNet Project
// SPDX-License-Identifier: GPL-2.0-or-later
import SwiftUI

struct SavesPage: View {
    @Environment(Launcher.self) private var launcher

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Card(title: "Your saves on this Mac") {
                if let saves = launcher.state?.saves {
                    if saves.any {
                        Say(kind: .good, text: "Last played \(saves.newest).")
                    } else {
                        Text("None yet. Start a new character, or copy your save from Windows.")
                    }
                    if saves.edited {
                        Say(kind: .bad, text: "This save was changed with a save editor, so it cannot be played online.")
                    }
                    Button("Show in Finder") {
                        NSWorkspace.shared.open(URL(filePath: launcher.state?.folders.user ?? "/"))
                    }
                    .buttonStyle(Quiet())
                    .disabled(!saves.any)
                    .accessibilityLabel("Show the saves in Finder")
                }
            }
            Card(title: "Copy my save from a Windows install") {
                Text("Choose the folder of Yharnam Together from your Windows computer, on a drive or copied to this Mac. "
                    + "It is only read, never changed.")
                    .fixedSize(horizontal: false, vertical: true)
                Button(launcher.found == nil ? "Choose Folder…" : "Choose Another Folder…") {
                    if let folder = askForFolder("Choose the Yharnam Together folder from Windows (the one with a \"user\" "
                        + "folder in it).", button: "Look") {
                        Task { await launcher.lookAtSaves(folder) }
                    }
                }
                .buttonStyle(Quiet())
                .disabled(launcher.playing || launcher.busy != nil)
                if let found = launcher.found { copying(found) }
            }
            if let found = launcher.found, found.hasId, launcher.copied != nil { playerId }
        }
    }

    @ViewBuilder private func copying(_ found: SavesFound) -> some View {
        Divider()
        if let copied = launcher.copied {
            Say(kind: .good, text: "Copied. Your Windows character is ready to play here.")
            if !copied.kept.isEmpty {
                Faint("What was here before is kept in \"\(URL(filePath: copied.kept).lastPathComponent)\".")
                Button("Show the Old Saves") { NSWorkspace.shared.open(URL(filePath: copied.kept)) }.buttonStyle(Quiet())
            }
        } else {
            Say(kind: .plain, text: "Found a save, last played \(found.newest), with \(found.partyFiles) co-op "
                + (found.partyFiles == 1 ? "file." : "files."))
            if found.edited {
                Say(kind: .care, text: "It was changed with a save editor, so it cannot be played online.")
            }
            if launcher.askReplace {
                Say(kind: .care, text: "You already have a save on this Mac, last played \(found.mine.newest). It will be moved "
                    + "to a dated folder and kept. Replace it with the one from Windows?")
                HStack {
                    Button("Replace, and Keep the Old One") { Task { await launcher.copySaves(replace: true) } }
                        .buttonStyle(Primary())
                    Button("Cancel") { launcher.askReplace = false }
                        .buttonStyle(Quiet()).keyboardShortcut(.cancelAction)
                }
                .disabled(launcher.busy != nil)
            } else {
                Button("Copy This Save") { Task { await launcher.copySaves() } }
                    .buttonStyle(Primary())
                    .disabled(launcher.playing || launcher.busy != nil)
            }
        }
        Faint("Team worlds are not in a save: they stay on the server that hosted them.")
    }

    private var playerId: some View {
        Card(title: "Also use your Windows player id?") {
            if launcher.tookId {
                Say(kind: .good, text: "This Mac now plays with your Windows player id.")
            } else {
                Text("Your friends' servers know you by a player id, not by your save. This Mac has an id of its own, so to them "
                    + "you are a new player. With your Windows id they give you back your teams and worlds.")
                    .fixedSize(horizontal: false, vertical: true)
                Say(kind: .care, text: "Do not play on both computers at the same time then: a server lets one id in once.")
                Button("Use My Windows Player Id") { Task { await launcher.takePlayerId() } }
                    .buttonStyle(Quiet())
                    .disabled(launcher.playing || launcher.busy != nil)
            }
        }
    }
}

struct AboutPage: View {
    @Environment(Launcher.self) private var launcher

    private let parts: [(String, String, String, String)] = [
        ("Yharnam Together (BBSC)", "The seamless co-op and its server, by Kaniel, AMANISES and Supermedo",
         "GPL-2.0-or-later", "https://github.com/Amanises-Yharnam-Together/BBSC-Yharnam-Together"),
        ("bloodborne-mac", "The native Mac runtime of the game", "GPL-3.0-or-later",
         "https://github.com/bloodborne-native/bloodborne-mac"),
        ("bbport", "Bloodborne PC by deadinside28, the port both come from", "GPL-2.0-or-later",
         "https://github.com/deadinside28/bloodborne_pc"),
        ("shadPS4", "The PS4 emulator whose renderer and network code they use", "GPL-2.0-or-later",
         "https://github.com/shadps4-emu/shadPS4"),
        ("shadNet", "The online service the co-op server is built from", "GPL-2.0-or-later",
         "https://github.com/Wozzardman/shadnet-p2p"),
    ]

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Card(title: "Yharnam Together \(launcher.state?.build.release ?? "") for Mac") {
                Say(kind: .care, text: "This is an unofficial Mac build. Neither the Yharnam Together project nor bloodborne-mac "
                    + "made it: please do not send them its problems.")
                Faint("No game files are included. Bloodborne is a trademark of Sony Interactive Entertainment. This app is "
                    + "not affiliated with Sony or FromSoftware.")
            }
            Card(title: "Built from") {
                ForEach(parts, id: \.0) { name, what, license, link in
                    HStack(alignment: .firstTextBaseline) {
                        VStack(alignment: .leading, spacing: 1) {
                            Link(name, destination: URL(string: link)!)
                                .foregroundStyle(Color.link).fontWeight(.semibold)
                                .accessibilityLabel("\(name), opens its page")
                            Faint(what)
                        }
                        Spacer(minLength: 12)
                        Text(license).font(.system(.caption, design: .monospaced)).foregroundStyle(Color.faint)
                    }
                }
            }
            Card {
                Text("This app as a whole is free software under the GNU General Public License, version 3 or later. All "
                    + "credits and licences, and where to get the source, are in its licenses folder.")
                    .fixedSize(horizontal: false, vertical: true)
                Button("Show Credits and Licenses") {
                    NSWorkspace.shared.open(Bundle.main.bundleURL.appending(path: "Contents/Resources/licenses"))
                }
                .buttonStyle(Quiet())
            }
        }
    }
}
