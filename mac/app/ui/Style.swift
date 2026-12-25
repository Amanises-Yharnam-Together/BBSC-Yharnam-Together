// SPDX-FileCopyrightText: Copyright 2026 shadNet Project
// SPDX-License-Identifier: GPL-2.0-or-later

// The window's few building blocks. Colours follow light and dark; every button is a real button, so
// the keyboard and VoiceOver reach it.
import SwiftUI

extension Color {
    static func adaptive(_ light: UInt32, _ dark: UInt32) -> Color {
        func color(_ hex: UInt32) -> NSColor {
            NSColor(srgbRed: CGFloat(hex >> 16 & 0xFF) / 255, green: CGFloat(hex >> 8 & 0xFF) / 255,
                    blue: CGFloat(hex & 0xFF) / 255, alpha: 1)
        }
        return Color(nsColor: NSColor(name: nil) {
            color($0.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? dark : light)
        })
    }
    static let page = adaptive(0xF5F2EC, 0x17171A)
    static let side = adaptive(0xEAE5DB, 0x101012)
    static let card = adaptive(0xFFFFFF, 0x212126)
    static let line = adaptive(0xD8D1C3, 0x3A3A42)
    static let ink = adaptive(0x24211C, 0xECE8E0)
    static let faint = adaptive(0x665F52, 0xA9A397)
    static let blood = adaptive(0x8A1C24, 0xB23A42)
    static let link = adaptive(0x8A1C24, 0xEE9A9F)
    static let good = adaptive(0x2C6E3F, 0x7CC48E)
    static let bad = adaptive(0xA3231F, 0xF08A80)
    static let amber = adaptive(0x8A5A00, 0xE5B45A)
}

struct Primary: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.body.weight(.semibold))
            .foregroundStyle(enabled ? Color.white : Color.faint)
            .padding(.horizontal, 18).padding(.vertical, 8)
            .background(enabled ? Color.blood : Color.line.opacity(0.6), in: .rect(cornerRadius: 8))
            .opacity(configuration.isPressed ? 0.75 : 1)
            .contentShape(.rect(cornerRadius: 8))
    }
}

struct Quiet: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .foregroundStyle(enabled ? Color.ink : Color.faint.opacity(0.7))
            .padding(.horizontal, 12).padding(.vertical, 6)
            .background(Color.page, in: .rect(cornerRadius: 7))
            .overlay(RoundedRectangle(cornerRadius: 7).stroke(Color.line))
            .opacity(configuration.isPressed ? 0.6 : 1)
            .contentShape(.rect(cornerRadius: 7))
    }
}

struct Card<Content: View>: View {
    var title: String?
    @ViewBuilder var content: Content
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let title {
                Text(title).font(.headline).accessibilityAddTraits(.isHeader)
            }
            content
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(16)
        .background(Color.card, in: .rect(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(Color.line))
    }
}

/// A sentence with what it means as a sign: colour alone never says it.
struct Say: View {
    enum Kind { case good, bad, care, plain }
    var kind: Kind
    var text: String
    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 7) {
            switch kind {
            case .good: Image(systemName: "checkmark.circle.fill").foregroundStyle(Color.good).accessibilityLabel("Good")
            case .bad: Image(systemName: "xmark.octagon.fill").foregroundStyle(Color.bad).accessibilityLabel("Problem")
            case .care: Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(Color.amber)
                    .accessibilityLabel("Careful")
            case .plain: Image(systemName: "info.circle").foregroundStyle(Color.faint).accessibilityHidden(true)
            }
            Text(text).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
        }
        .accessibilityElement(children: .combine)
    }
}

struct Faint: View {
    var text: String
    init(_ text: String) { self.text = text }
    var body: some View {
        Text(text).font(.callout).foregroundStyle(Color.faint).fixedSize(horizontal: false, vertical: true)
    }
}

struct CopyButton: View {
    var text: String
    var what: String
    @State private var done = false
    var body: some View {
        Button(done ? "Copied" : "Copy") {
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(text, forType: .string)
            done = true
            Task {
                try? await Task.sleep(for: .seconds(2))
                done = false
            }
        }
        .buttonStyle(Quiet())
        .accessibilityLabel(done ? "Copied" : "Copy \(what)")
    }
}

/// The folder the player chooses, or nil.
@MainActor func askForFolder(_ message: String, button: String) -> String? {
    let panel = NSOpenPanel()
    panel.canChooseDirectories = true
    panel.canChooseFiles = false
    panel.message = message
    panel.prompt = button
    return panel.runModal() == .OK ? panel.url?.path : nil
}
