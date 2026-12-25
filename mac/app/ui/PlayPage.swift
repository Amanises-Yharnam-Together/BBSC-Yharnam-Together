// SPDX-FileCopyrightText: Copyright 2026 shadNet Project
// SPDX-License-Identifier: GPL-2.0-or-later
import SwiftUI

struct PlayPage: View {
    @Environment(Launcher.self) private var launcher

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            GameCard()
            ModeChoice()
            switch launcher.mode {
            case .host: HostCard()
            case .join: JoinCard()
            case .publicServer: PublicCard()
            }
        }
        .disabled(launcher.playing && launcher.mode != .host)
    }
}

@MainActor func chooseGame(_ launcher: Launcher) {
    if let folder = askForFolder("Choose the folder of your Bloodborne 1.09 dump (the one with eboot.bin). "
        + "It is only read, never changed.", button: "Choose") {
        Task { await launcher.chooseGame(folder) }
    }
}

struct GameCard: View {
    @Environment(Launcher.self) private var launcher

    var body: some View {
        if let game = launcher.state?.game {
            Card(title: "Your game") {
                HStack(alignment: .top) {
                    VStack(alignment: .leading, spacing: 6) {
                        if game.ok {
                            Say(kind: .good, text: "Bloodborne is ready (\(game.edition)).")
                            Faint(URL(filePath: game.folder).lastPathComponent).help(game.folder)
                            if !game.note.isEmpty { Say(kind: .care, text: game.note) }
                        } else if game.folder.isEmpty {
                            Text("Choose the folder of your own Bloodborne dump, with the 1.09 update merged into it.")
                                .fixedSize(horizontal: false, vertical: true)
                            Faint("The game's files are only read, never changed.")
                        } else {
                            ForEach(game.problems, id: \.self) { Say(kind: .bad, text: $0) }
                            Faint(game.folder)
                        }
                    }
                    Spacer(minLength: 12)
                    Button(game.folder.isEmpty ? "Choose…" : "Change…") { chooseGame(launcher) }
                        .buttonStyle(Quiet())
                        .accessibilityLabel("Choose the Bloodborne folder")
                        .disabled(launcher.playing || launcher.busy != nil)
                }
            }
        }
    }
}

struct ModeChoice: View {
    @Environment(Launcher.self) private var launcher

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("How do you want to play?").font(.headline).accessibilityAddTraits(.isHeader)
            HStack(spacing: 10) {
                option(.host, "Host on this Mac", "Friends join through this Mac.", "house")
                option(.join, "Join a friend", "A friend hosts. You type their address.", "person.2")
                option(.publicServer, "Public server", "Play with hunters from everywhere.", "globe")
            }
        }
    }

    private func option(_ mode: Mode, _ title: String, _ text: String, _ image: String) -> some View {
        let chosen = launcher.mode == mode
        return Button { Task { await launcher.choose(mode) } } label: {
            VStack(alignment: .leading, spacing: 5) {
                HStack {
                    Image(systemName: image).font(.title3).foregroundStyle(chosen ? Color.blood : Color.faint)
                    Spacer()
                    Image(systemName: chosen ? "largecircle.fill.circle" : "circle")
                        .foregroundStyle(chosen ? Color.blood : Color.faint)
                }
                Text(title).fontWeight(.semibold)
                Faint(text)
                Spacer(minLength: 0)
            }
            .padding(12)
            .frame(maxWidth: .infinity, minHeight: 104, alignment: .topLeading)
            .background(Color.card, in: .rect(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10)
                .stroke(chosen ? Color.blood : Color.line, lineWidth: chosen ? 2 : 1))
            .contentShape(.rect(cornerRadius: 10))
        }
        .buttonStyle(.plain)
        .disabled(launcher.playing || launcher.busy != nil)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(title). \(text)")
        .accessibilityAddTraits(chosen ? [.isButton, .isSelected] : .isButton)
        .accessibilityAction { Task { await launcher.choose(mode) } }
    }
}

struct HostCard: View {
    @Environment(Launcher.self) private var launcher

    var body: some View {
        if let host = launcher.state?.host {
            Card(title: "Host on this Mac") {
                if host.running {
                    running(host)
                } else {
                    Text("Start hosting, then give your friends the address that appears here.")
                    Button("Start Hosting") { Task { await launcher.startHosting() } }
                        .buttonStyle(Primary())
                        .disabled(launcher.busy != nil)
                }
            }
        }
    }

    @ViewBuilder private func running(_ host: AppState.Host) -> some View {
        HStack(alignment: .firstTextBaseline) {
            Say(kind: host.ok ? .good : .bad, text: host.ok ? "Your server is running."
                : "Your server is running but does not answer everywhere. Stop it, then start it again.")
            Spacer()
            Button("Stop Hosting") { Task { await launcher.stopHosting() } }
                .buttonStyle(Quiet())
                .disabled(launcher.playing || launcher.busy != nil)
                .help(launcher.playing ? "Close the game first." : "Friends in your world are disconnected.")
        }
        if host.localOnly {
            Say(kind: .care, text: "This server listens to this Mac only (a test).")
        } else if host.addresses.isEmpty {
            Say(kind: .care, text: "This Mac has no network address now, so friends cannot join.")
        }
        ForEach(host.addresses, id: \.self) { each in
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(each.address).font(.system(.title3, design: .monospaced).weight(.semibold))
                        .textSelection(.enabled)
                    Faint(meaning(each.kind))
                }
                Spacer()
                CopyButton(text: each.address, what: "the address \(each.address)")
            }
            .padding(10)
            .background(Color.page, in: .rect(cornerRadius: 8))
        }
        Faint("On Windows your friend opens Yharnam Together \(launcher.state?.build.release ?? ""), chooses Local, types this "
            + "address as Host's IP address and presses PLAY. On a Mac: Join a friend.")
        if !host.addresses.contains(where: { !["local network", "internet"].contains($0.kind) }) && !host.localOnly {
            Faint("Friends in another place need the same VPN as you, for example Tailscale or ZeroTier.")
        }
        if !host.firewall.isEmpty { Say(kind: .care, text: host.firewall) }
    }

    private func meaning(_ kind: String) -> String {
        switch kind {
        case "local network": "For friends on the same Wi-Fi or network."
        case "internet": "For anyone, if your router lets them in."
        case "VPN": "For friends in the same VPN."
        default: "For friends in your \(kind) network."
        }
    }
}

struct JoinCard: View {
    @Environment(Launcher.self) private var launcher

    var body: some View {
        @Bindable var launcher = launcher
        Card(title: "Join a friend") {
            Text("The address your friend gave you").accessibilityHidden(true)
            HStack {
                TextField("Your friend's address", text: $launcher.friend, prompt: Text("for example 100.64.0.9"))
                    .textFieldStyle(.roundedBorder)
                    .autocorrectionDisabled()
                    .frame(maxWidth: 300)
                    .onSubmit { Task { await launcher.checkFriend() } }
                    .onChange(of: launcher.friend) { launcher.answer = nil }
                Button("Check") { Task { await launcher.checkFriend() } }
                    .buttonStyle(Quiet())
                    .disabled(launcher.friend.isEmpty || launcher.busy != nil)
                    .accessibilityLabel("Check whether your friend's server answers")
            }
            if let answer = launcher.answer {
                Say(kind: answer.ok ? .good : .bad, text: answer.text)
                if answer.otherKey {
                    Button("My Friend Confirms It: Use the New Server") {
                        Task { await launcher.checkFriend(trustNewKey: true) }
                    }
                    .buttonStyle(Quiet())
                }
            } else {
                Faint("Your friend sees it after starting their server. You both need to be on one network or VPN, and "
                    + "your friend needs Yharnam Together \(launcher.state?.build.release ?? "").")
            }
        }
    }
}

struct PublicCard: View {
    @Environment(Launcher.self) private var launcher

    var body: some View {
        Card(title: "Public server") {
            if !launcher.recoveryCode.isEmpty {
                code
            } else if launcher.state?.public.signedIn == true {
                HStack(alignment: .firstTextBaseline) {
                    Say(kind: .good, text: "Signed in as \(launcher.state?.public.name ?? "").")
                    Spacer()
                    Button("Sign Out") { Task { await launcher.signOut() } }
                        .buttonStyle(Quiet())
                        .disabled(launcher.busy != nil)
                }
                Faint("The sign-in lasts a month. Find other hunters on the game's team screen.")
            } else {
                form
            }
        }
    }

    private var form: some View {
        @Bindable var launcher = launcher
        return VStack(alignment: .leading, spacing: 10) {
            Faint(launcher.creating
                ? "Choose a name and a password of at least 10 characters. They go to seamlesshunt.com only, encrypted. "
                + "The password is not kept on this Mac."
                : "Your Yharnam Together account, the same as on Windows. It goes to seamlesshunt.com only, encrypted. "
                + "The password is not kept on this Mac.")
            Grid(alignment: .leadingFirstTextBaseline, horizontalSpacing: 10, verticalSpacing: 8) {
                GridRow {
                    Text("Name").accessibilityHidden(true)
                    TextField("Account name", text: $launcher.name, prompt: Text(""))
                        .textFieldStyle(.roundedBorder).autocorrectionDisabled()
                }
                GridRow {
                    Text("Password").accessibilityHidden(true)
                    SecureField("Account password", text: $launcher.password, prompt: Text(""))
                        .textFieldStyle(.roundedBorder)
                        .onSubmit { Task { await launcher.signIn() } }
                }
            }
            .frame(maxWidth: 360)
            HStack(spacing: 10) {
                Button(launcher.creating ? "Create Account" : "Sign In") { Task { await launcher.signIn() } }
                    .buttonStyle(Primary())
                    .disabled(launcher.name.isEmpty || launcher.password.isEmpty || launcher.busy != nil)
                Button(launcher.creating ? "I Have an Account" : "New Here? Create an Account") {
                    launcher.creating.toggle()
                    launcher.problem = nil
                }
                .buttonStyle(Quiet())
            }
        }
    }

    @ViewBuilder private var code: some View {
        Say(kind: .care, text: "Write down this recovery code. It is the only way back into your account if you forget the "
            + "password, and it is shown only now.")
        HStack {
            Text(launcher.recoveryCode).font(.system(.title3, design: .monospaced).weight(.semibold)).textSelection(.enabled)
            Spacer()
            CopyButton(text: launcher.recoveryCode, what: "the recovery code")
        }
        .padding(10)
        .background(Color.page, in: .rect(cornerRadius: 8))
        Button("I Have Saved It") { Task { await launcher.savedRecoveryCode() } }
            .buttonStyle(Primary())
            .disabled(launcher.busy != nil)
    }
}
