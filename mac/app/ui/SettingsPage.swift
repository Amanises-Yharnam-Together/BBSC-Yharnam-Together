// SPDX-FileCopyrightText: Copyright 2026 shadNet Project
// SPDX-License-Identifier: GPL-2.0-or-later

// The settings a game starts with. Those of the picture are the game's own, the ones of its menu (F1), which
// keeps them while it runs.
import SwiftUI

struct SettingsPage: View {
    @Environment(Launcher.self) private var launcher

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            if launcher.playing {
                Say(kind: .plain, text: "The game is running. Press F1 in the game to change its picture now, or close it to "
                    + "change these.")
            }
            Group {
                DisplayCard()
                UpscalingCard()
                FrameRateCard()
                EffectsCard()
            }
            .disabled(launcher.playing)
            Card(title: "Teammates") {
                Toggle("Show teammates without the blue phantom glow",
                       isOn: Binding(get: { launcher.state?.settings.hideGlow ?? false },
                                     set: { new in Task { await launcher.set(["hide_glow": new]) } }))
                Faint("On your screen only.")
            }
            HStack(alignment: .firstTextBaseline) {
                Faint("All of these are for you alone: your friends keep their own. Finer settings are in the game, under F1.")
                Spacer(minLength: 12)
                Button("Reset Picture") { Task { await launcher.resetPicture() } }
                    .buttonStyle(Quiet())
                    .disabled(launcher.playing || launcher.busy != nil)
                    .help("Puts display, upscaling, the FPS counter and effects back as they were at first.")
            }
        }
    }
}

/// "1920x1200" as people write it.
private func size(_ text: String) -> String { text.replacing("x", with: " × ") }

private struct DisplayCard: View {
    @Environment(Launcher.self) private var launcher

    var body: some View {
        Card(title: "Display") {
            if let picture = launcher.state?.picture {
                let shape = picture.values["aspect_ratio"] ?? "16:9"
                Choice("Aspect ratio", "aspect_ratio", shapes(shape))
                Faint(["16:9": "The game's own shape.",
                       "16:10": "Shows a little more above and below.",
                       "4:3": "Shows more above and below.",
                       "auto": "The shape of the screen the game is on."][shape]
                    ?? "Shows more to the sides. On a narrower screen there are black bars above and below.")
                Choice("Resolution", "output_res", sizes(picture, shape))
                    .disabled(shape == "auto")
                Faint("Higher is sharper and slower. If the game runs slowly, choose a lower one or use upscaling.")
                Switch("Full screen", "fullscreen")
            }
        }
    }

    /// The screen's shape and pixels, without the strip beside a notch: a full-screen game does not get it.
    private var screen: CGSize? {
        guard let screen = NSScreen.main else { return nil }
        let scale = screen.backingScaleFactor
        return CGSize(width: screen.frame.width * scale, height: (screen.frame.height - screen.safeAreaInsets.top) * scale)
    }

    private func shapes(_ chosen: String) -> [(String, String)] {
        let all: [(String, Double)] = [("16:9", 16 / 9), ("16:10", 1.6), ("21:9", 64 / 27), ("32:9", 32 / 9), ("4:3", 4 / 3)]
        return all.map { name, ratio in
            let fits = screen.map { abs($0.width / $0.height / ratio - 1) < 0.02 } ?? false
            return (name, fits ? "\(name), fills this screen" : name)
        } + (chosen == "auto" ? [("auto", "Auto")] : []) // chosen in the game's menu
    }

    private func sizes(_ picture: AppState.Picture, _ shape: String) -> [(String, String)] {
        let chosen = picture.values["output_res"] ?? ""
        let all = (picture.outputs[shape] ?? []).filter { each in
            let parts = each.split(separator: "x").compactMap { Double($0) }
            guard let screen, parts.count == 2 else { return true }
            return each == chosen || (parts[0] <= screen.width && parts[1] <= screen.height)
        }
        return (all.contains(chosen) ? all : all + [chosen]).map { ($0, size($0)) }
    }
}

private struct UpscalingCard: View {
    @Environment(Launcher.self) private var launcher

    var body: some View {
        Card(title: "Upscaling") {
            if let picture = launcher.state?.picture {
                let upscaler = picture.values["upscaler"] ?? "off"
                Choice("Upscaler", "upscaler", [("off", "Off"), ("metalfx", "MetalFX (Apple)"), ("taa", "TAA")])
                if upscaler == "metalfx" {
                    Choice("Quality", "preset", [("0", "Full size, smoothed"), ("1", "Quality"), ("2", "Balanced"),
                                                 ("3", "Performance"), ("4", "Ultra Performance")])
                }
                Faint(["off": "The game is drawn at the resolution above.",
                       "taa": "Smooths edges at full size. It does not make the game faster."][upscaler]
                    ?? "Drawn at \(size(picture.drawn)), shown at \(size(picture.values["output_res"] ?? "")). Faster and softer; "
                    + "Performance helps most in heavy places.")
                if upscaler != "off" {
                    Switch("Sharpening", "sharpen")
                    if picture.values["sharpen"] == "1" { Sharpness() }
                    if upscaler == "metalfx" {
                        Switch("Less ghosting on moving characters (slower)", "object_motion")
                    }
                }
            }
        }
    }
}

private struct Sharpness: View {
    @Environment(Launcher.self) private var launcher

    var body: some View {
        Setting("Sharpness") {
            let value = Double(launcher.state?.picture.values["sharpness"] ?? "") ?? 0.3
            Slider(value: Binding(get: { value }, set: { new in
                launcher.picture(["sharpness": String(format: "%.2f", locale: Locale(identifier: "en_US_POSIX"), new)])
            }), in: 0...2)
            .frame(width: 180)
            .accessibilityLabel("Sharpness")
        }
    }
}

private struct FrameRateCard: View {
    @Environment(Launcher.self) private var launcher

    var body: some View {
        Card(title: "Frame rate") {
            Picker("Frame rate", selection: Binding(get: { launcher.state?.settings.fps ?? "60" },
                                                    set: { new in Task { await launcher.set(["fps": new]) } })) {
                Text("60 FPS").tag("60")
                Text("30 FPS").tag("30")
                Text("Unlocked").tag("uncap")
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .fixedSize()
            Faint(["60": "Recommended for co-op.",
                   "30": "As on the PS4. For a Mac that cannot hold 60.",
                   "uncap": "Experimental in co-op, up to 120 FPS. If other players stutter, go back to 60."][
                       launcher.state?.settings.fps ?? "60"] ?? "")
            Switch("Show the FPS counter", "show_fps")
            if launcher.state?.picture.values["show_fps"] == "1" {
                Switch("With CPU and GPU use", "fps_load")
                Switch("With CPU and GPU temperatures", "fps_temps")
                Switch("With 1% low, power and memory", "fps_more")
                Choice("Counter size", "fps_size", [("small", "Small"), ("big", "Big, with a graph")])
                Choice("Counter position", "fps_position", [
                    ("top_left", "Top left"), ("top_center", "Top center"), ("top_right", "Top right"),
                    ("bottom_left", "Bottom left"), ("bottom_center", "Bottom center"), ("bottom_right", "Bottom right"),
                ])
            }
        }
    }
}

private struct EffectsCard: View {
    private let effects = [
        ("effect_dynamic_shadows", "Shadows from moving lights"), ("effect_ssao", "Ambient occlusion"),
        ("effect_dof", "Depth of field"), ("effect_motion_blur", "Motion blur"), ("effect_bloom", "Bloom"),
        ("effect_chromatic_aberration", "Chromatic aberration"), ("effect_game_aa", "The game's own edge smoothing"),
        ("effect_ssr", "Screen reflections (not in the original)"),
    ]

    var body: some View {
        Card(title: "Effects") {
            Choice("Model detail", "model_lod", [("-2", "Highest"), ("0", "As in the game"), ("1", "Lower"), ("2", "Lowest")])
            LazyVGrid(columns: [GridItem(.flexible(), alignment: .leading), GridItem(.flexible(), alignment: .leading)],
                      alignment: .leading, spacing: 9) {
                ForEach(effects, id: \.0) { key, name in Switch(name, key) }
            }
            Divider()
            Switch("Skip the logos when the game starts", "skip_intro")
        }
    }
}

// MARK: One setting of the game's

/// Its name at the left, its control at the right.
private struct Setting<Control: View>: View {
    var name: String
    @ViewBuilder var control: Control
    init(_ name: String, @ViewBuilder control: () -> Control) {
        (self.name, self.control) = (name, control())
    }
    var body: some View {
        HStack {
            Text(name).accessibilityHidden(true) // the control has it
            Spacer(minLength: 12)
            control
        }
    }
}

private struct Choice: View {
    @Environment(Launcher.self) private var launcher
    var name: String, key: String, options: [(String, String)]
    init(_ name: String, _ key: String, _ options: [(String, String)]) {
        (self.name, self.key, self.options) = (name, key, options)
    }
    var body: some View {
        Setting(name) {
            Picker(name, selection: Binding(get: { launcher.state?.picture.values[key] ?? "" },
                                            set: { launcher.picture([key: $0]) })) {
                ForEach(options, id: \.0) { value, words in Text(words).tag(value) }
            }
            .labelsHidden()
            .fixedSize()
        }
    }
}

private struct Switch: View {
    @Environment(Launcher.self) private var launcher
    var name: String, key: String
    init(_ name: String, _ key: String) { (self.name, self.key) = (name, key) }
    var body: some View {
        Toggle(name, isOn: Binding(get: { launcher.state?.picture.values[key] == "1" },
                                   set: { launcher.picture([key: $0 ? "1" : "0"]) }))
    }
}
