// The Phrase DJ icon (logo option 03, the twelve-colour record): drawn at every size macOS asks for, into
// app/AppIcon.iconset, then `iconutil -c icns` makes app/AppIcon.icns (app/build.sh puts it in the app).
//   arch -arm64 swift tools/make_icon.swift && iconutil -c icns app/AppIcon.iconset -o app/AppIcon.icns
// The design is on a 1024 grid; the macOS rounded square is 824 of it, centred (Apple's icon margin).
import AppKit

let SITE: [String] = ["#2531F5", "#EF8732", "#75FB4C", "#964B00", "#737F8F", "#FFFFFF", "#E93423", "#3A3A3A", "#FFFF55", "#8218F6", "#ED72B1", "#75FBFE"]
func color(_ hex: String) -> CGColor {
    let v = Int(hex.dropFirst(), radix: 16)!
    return CGColor(red: CGFloat((v >> 16) & 255) / 255, green: CGFloat((v >> 8) & 255) / 255, blue: CGFloat(v & 255) / 255, alpha: 1)
}

func draw(size px: Int) -> Data {
    let cs = CGColorSpace(name: CGColorSpace.sRGB)!
    let ctx = CGContext(data: nil, width: px, height: px, bitsPerComponent: 8, bytesPerRow: 0, space: cs,
                        bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    // the 1024 design grid, y down (as the SVG), the icon square inset to 824
    let s = CGFloat(px) / 1024
    ctx.translateBy(x: 0, y: CGFloat(px)); ctx.scaleBy(x: s, y: -s)
    ctx.translateBy(x: 100, y: 100); ctx.scaleBy(x: 824 / 1024, y: 824 / 1024)
    // yellow rounded square
    ctx.addPath(CGPath(roundedRect: CGRect(x: 0, y: 0, width: 1024, height: 1024), cornerWidth: 230, cornerHeight: 230, transform: nil))
    ctx.setFillColor(color("#FFFF55")); ctx.fillPath()
    let c = CGPoint(x: 512, y: 512)
    // the record and its grooves
    ctx.setFillColor(color("#000000")); ctx.fillEllipse(in: CGRect(x: 112, y: 112, width: 800, height: 800))
    ctx.setStrokeColor(color("#2A2A2A")); ctx.setLineWidth(6)
    for r in [360.0, 315, 270, 225] { ctx.strokeEllipse(in: CGRect(x: 512 - r, y: 512 - r, width: 2 * r, height: 2 * r)) }
    // the label: twelve wedges, clockwise from the top
    for (i, hex) in SITE.enumerated() {
        let a0 = -CGFloat.pi / 2 + CGFloat(i) * .pi / 6, a1 = a0 + .pi / 6
        let p = CGMutablePath(); p.move(to: c); p.addArc(center: c, radius: 170, startAngle: a0, endAngle: a1, clockwise: false); p.closeSubpath()
        ctx.addPath(p); ctx.setFillColor(color(hex)); ctx.fillPath()
    }
    ctx.setFillColor(color("#000000")); ctx.fillEllipse(in: CGRect(x: 494, y: 494, width: 36, height: 36))   // the spindle hole
    let rep = NSBitmapImageRep(cgImage: ctx.makeImage()!)
    return rep.representation(using: .png, properties: [:])!
}

let dir = URL(fileURLWithPath: "app/AppIcon.iconset")
try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
for (base, scales) in [(16, [1, 2]), (32, [1, 2]), (128, [1, 2]), (256, [1, 2]), (512, [1, 2])] {
    for k in scales {
        let name = "icon_\(base)x\(base)\(k == 2 ? "@2x" : "").png"
        try draw(size: base * k).write(to: dir.appendingPathComponent(name))
    }
}
try draw(size: 1024).write(to: URL(fileURLWithPath: "app/AppIcon-1024.png"))
print("drew app/AppIcon.iconset and app/AppIcon-1024.png")
