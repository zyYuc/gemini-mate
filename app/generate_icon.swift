#!/usr/bin/env swift
import Cocoa
import CoreGraphics
import Foundation

func rgba(_ r: CGFloat, _ g: CGFloat, _ b: CGFloat, _ a: CGFloat = 1.0) -> CGColor {
    CGColor(colorSpace: CGColorSpaceCreateDeviceRGB(), components: [r / 255.0, g / 255.0, b / 255.0, a])!
}

func makeShieldPath() -> CGPath {
    let p = CGMutablePath()
    p.move(to: CGPoint(x: 512, y: 780))
    p.addCurve(to: CGPoint(x: 726, y: 700), control1: CGPoint(x: 590, y: 780), control2: CGPoint(x: 670, y: 738))
    p.addCurve(to: CGPoint(x: 732, y: 540), control1: CGPoint(x: 740, y: 690), control2: CGPoint(x: 738, y: 610))
    p.addCurve(to: CGPoint(x: 512, y: 236), control1: CGPoint(x: 722, y: 398), control2: CGPoint(x: 618, y: 284))
    p.addCurve(to: CGPoint(x: 292, y: 540), control1: CGPoint(x: 406, y: 284), control2: CGPoint(x: 302, y: 398))
    p.addCurve(to: CGPoint(x: 298, y: 700), control1: CGPoint(x: 286, y: 610), control2: CGPoint(x: 284, y: 690))
    p.addCurve(to: CGPoint(x: 512, y: 780), control1: CGPoint(x: 354, y: 738), control2: CGPoint(x: 434, y: 780))
    p.closeSubpath()
    return p
}

func drawIcon(size: Int) -> Data? {
    guard let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil, pixelsWide: size, pixelsHigh: size, bitsPerSample: 8,
        samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0
    ) else { return nil }
    rep.size = NSSize(width: size, height: size)
    guard let nsCtx = NSGraphicsContext(bitmapImageRep: rep) else { return nil }
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = nsCtx
    let ctx = nsCtx.cgContext
    ctx.setAllowsAntialiasing(true)
    ctx.setShouldAntialias(true)
    let scale = CGFloat(size) / 1024.0
    ctx.scaleBy(x: scale, y: scale)
    let cs = CGColorSpaceCreateDeviceRGB()

    let squircle = CGPath(roundedRect: CGRect(x: 100, y: 100, width: 824, height: 824), cornerWidth: 185, cornerHeight: 185, transform: nil)
    ctx.saveGState()
    ctx.addPath(squircle)
    ctx.clip()
    if let bg = CGGradient(colorsSpace: cs, colors: [rgba(0, 122, 255), rgba(37, 99, 235), rgba(29, 78, 216)] as CFArray, locations: [0.0, 0.55, 1.0]) {
        ctx.drawLinearGradient(bg, start: CGPoint(x: 150, y: 924), end: CGPoint(x: 880, y: 100), options: [])
    }
    let shield = makeShieldPath()
    ctx.setFillColor(rgba(255, 255, 255, 0.96))
    ctx.addPath(shield)
    ctx.fillPath()

    let prompt = CGMutablePath()
    prompt.move(to: CGPoint(x: 410, y: 585))
    prompt.addLine(to: CGPoint(x: 495, y: 515))
    prompt.addLine(to: CGPoint(x: 410, y: 445))
    prompt.move(to: CGPoint(x: 530, y: 445))
    prompt.addLine(to: CGPoint(x: 620, y: 445))
    ctx.addPath(prompt)
    ctx.setLineWidth(40)
    ctx.setLineCap(.round)
    ctx.setLineJoin(.round)
    ctx.setStrokeColor(rgba(0, 122, 255, 1.0))
    ctx.strokePath()

    ctx.setFillColor(rgba(16, 185, 129, 1.0))
    ctx.addArc(center: CGPoint(x: 730, y: 730), radius: 52, startAngle: 0, endAngle: .pi * 2, clockwise: false)
    ctx.fillPath()
    ctx.restoreGState()
    NSGraphicsContext.restoreGraphicsState()
    return rep.representation(using: .png, properties: [:])
}

let args = CommandLine.arguments
let outDir = URL(fileURLWithPath: args.count > 1 ? args[1] : FileManager.default.currentDirectoryPath)
let iconsetDir = outDir.appendingPathComponent("AppIcon.iconset")
let fm = FileManager.default
try? fm.removeItem(at: iconsetDir)
try fm.createDirectory(at: iconsetDir, withIntermediateDirectories: true)
let specs: [(String, Int)] = [
    ("icon_16x16.png", 16), ("icon_16x16@2x.png", 32), ("icon_32x32.png", 32), ("icon_32x32@2x.png", 64),
    ("icon_128x128.png", 128), ("icon_128x128@2x.png", 256), ("icon_256x256.png", 256), ("icon_256x256@2x.png", 512),
    ("icon_512x512.png", 512), ("icon_512x512@2x.png", 1024),
]
for (name, px) in specs {
    guard let data = drawIcon(size: px) else { exit(1) }
    try data.write(to: iconsetDir.appendingPathComponent(name))
}
let icnsURL = outDir.appendingPathComponent("AppIcon.icns")
let proc = Process()
proc.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
proc.arguments = ["-c", "icns", iconsetDir.path, "-o", icnsURL.path]
try proc.run()
proc.waitUntilExit()
try? fm.removeItem(at: iconsetDir)
if proc.terminationStatus != 0 { exit(1) }
