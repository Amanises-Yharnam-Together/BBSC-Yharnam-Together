// SPDX-FileCopyrightText: Copyright 2026 shadNet Project
// SPDX-License-Identifier: GPL-2.0-or-later

// Draws the app's icon, a folder of PNGs for iconutil: a moon over roofs, and two lanterns. Our own
// drawing: no picture of the game or of either project.
import AppKit

func draw(_ pixels: Int) -> Data {
    let image = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels, bitsPerSample: 8,
                                 samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                                 bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: image)
    let context = NSGraphicsContext.current!.cgContext
    context.scaleBy(x: CGFloat(pixels) / 1024, y: CGFloat(pixels) / 1024)
    func color(_ hex: Int, _ alpha: CGFloat = 1) -> CGColor {
        CGColor(srgbRed: CGFloat(hex >> 16 & 255) / 255, green: CGFloat(hex >> 8 & 255) / 255, blue: CGFloat(hex & 255) / 255,
                alpha: alpha)
    }
    func glow(_ x: CGFloat, _ y: CGFloat, _ radius: CGFloat, _ hex: Int, _ alpha: CGFloat) {
        let fade = CGGradient(colorsSpace: nil, colors: [color(hex, alpha), color(hex, 0)] as CFArray, locations: nil)!
        context.drawRadialGradient(fade, startCenter: CGPoint(x: x, y: y), startRadius: 0, endCenter: CGPoint(x: x, y: y),
                                   endRadius: radius, options: [])
    }
    // macOS' icon shape: 824 points of 1024.
    context.addPath(CGPath(roundedRect: CGRect(x: 100, y: 100, width: 824, height: 824), cornerWidth: 186, cornerHeight: 186,
                           transform: nil))
    context.clip()
    let sky = CGGradient(colorsSpace: nil, colors: [color(0x1A0E14), color(0x5A1620), color(0xA3323A)] as CFArray,
                         locations: [0, 0.55, 1])!
    context.drawLinearGradient(sky, start: CGPoint(x: 512, y: 924), end: CGPoint(x: 512, y: 220), options: [])
    glow(512, 600, 420, 0xF6D9B8, 0.5)
    context.setFillColor(color(0xF4E4CC))
    context.fillEllipse(in: CGRect(x: 512 - 205, y: 600 - 205, width: 410, height: 410))
    // The roofs: each a wall, a steep roof and a finial.
    context.setFillColor(color(0x120A0E))
    context.fill(CGRect(x: 100, y: 100, width: 824, height: 170))
    for (x, width, wall, top) in [(170, 130, 380, 560), (300, 100, 330, 450), (655, 110, 340, 480), (770, 140, 400, 610)]
        as [(CGFloat, CGFloat, CGFloat, CGFloat)] {
        context.fill(CGRect(x: x - width / 2, y: 100, width: width, height: wall - 100))
        context.move(to: CGPoint(x: x - width / 2 - 16, y: wall))
        context.addLine(to: CGPoint(x: x, y: top))
        context.addLine(to: CGPoint(x: x + width / 2 + 16, y: wall))
        context.fillPath()
        context.fill(CGRect(x: x - 5, y: top - 30, width: 10, height: 80))
    }
    // Two lanterns side by side: together.
    for x in [430, 594] as [CGFloat] {
        glow(x, 330, 150, 0xFFC46B, 0.75)
        context.setFillColor(color(0x120A0E))
        context.fill(CGRect(x: x - 7, y: 100, width: 14, height: 190))
        context.addPath(CGPath(roundedRect: CGRect(x: x - 38, y: 282, width: 76, height: 104), cornerWidth: 12, cornerHeight: 12,
                               transform: nil))
        context.fillPath()
        context.move(to: CGPoint(x: x - 48, y: 384))
        context.addLine(to: CGPoint(x: x, y: 432))
        context.addLine(to: CGPoint(x: x + 48, y: 384))
        context.fillPath()
        context.setFillColor(color(0xFFD890))
        context.fill(CGRect(x: x - 25, y: 296, width: 50, height: 76))
    }
    return image.representation(using: .png, properties: [:])!
}

let folder = URL(fileURLWithPath: CommandLine.arguments[1])
try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
for size in [16, 32, 128, 256, 512] {
    try draw(size).write(to: folder.appendingPathComponent("icon_\(size)x\(size).png"))
    try draw(size * 2).write(to: folder.appendingPathComponent("icon_\(size)x\(size)@2x.png"))
}
