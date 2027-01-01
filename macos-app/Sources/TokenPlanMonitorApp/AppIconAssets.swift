import AppKit
import SwiftUI

/// Loads and caches the 14 C2 E-Glass runtime PNGs bundled under `Resources/app_icons/`.
enum AppIconAssets {
    static let allPNGFileNames: [String] = [
        "app_icon_dark.png",
        "app_icon_dark@2x.png",
        "app_icon_dark_16.png",
        "app_icon_dark_16@2x.png",
        "app_icon_light.png",
        "app_icon_light@2x.png",
        "app_icon_light_16.png",
        "app_icon_light_16@2x.png",
        "menubar_mono_dark.png",
        "menubar_mono_dark@2x.png",
        "menubar_template.png",
        "menubar_template@2x.png",
        "menubar_template_18.png",
        "menubar_template_18@2x.png"
    ]

    static var appIconsDirectory: URL? {
        let fm = FileManager.default
        if let env = ProcessInfo.processInfo.environment["TPM_APP_ICONS_DIR"], !env.isEmpty {
            let url = URL(fileURLWithPath: env, isDirectory: true)
            if fm.fileExists(atPath: url.path) { return url }
        }
        if let res = Bundle.main.resourceURL {
            let direct = res.appendingPathComponent("app_icons", isDirectory: true)
            if fm.fileExists(atPath: direct.path) { return direct }
            let bundled = res.appendingPathComponent(
                "TokenPlanMonitor_TokenPlanMonitorApp.bundle/Contents/Resources/app_icons",
                isDirectory: true
            )
            if fm.fileExists(atPath: bundled.path) { return bundled }
        }
        #if SWIFT_PACKAGE
        if let modRes = Bundle.module.resourceURL {
            let modDir = modRes.appendingPathComponent("app_icons", isDirectory: true)
            if fm.fileExists(atPath: modDir.path) { return modDir }
        }
        #endif
        let sibling = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .appendingPathComponent("Resources/app_icons", isDirectory: true)
        if fm.fileExists(atPath: sibling.path) { return sibling }
        let repoRes = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Resources/app_icons", isDirectory: true)
        if fm.fileExists(atPath: repoRes.path) { return repoRes }
        return nil
    }

    private static let cache: NSCache<NSString, NSImage> = {
        let c = NSCache<NSString, NSImage>()
        c.countLimit = 24
        c.totalCostLimit = 2 * 1024 * 1024
        return c
    }()

    static func image(named fileName: String, pointSize: NSSize? = nil) -> NSImage? {
        guard let dir = appIconsDirectory else { return nil }
        let key = "\(fileName):\(pointSize?.width ?? 0)x\(pointSize?.height ?? 0)" as NSString
        if let cached = cache.object(forKey: key) { return cached }
        let url = dir.appendingPathComponent(fileName)
        guard let data = try? Data(contentsOf: url),
              let rep = NSBitmapImageRep(data: data)
        else { return nil }
        let size = pointSize ?? NSSize(width: rep.pixelsWide, height: rep.pixelsHigh)
        let img = NSImage(size: size)
        img.addRepresentation(rep)
        cache.setObject(img, forKey: key, cost: max(1024, rep.bytesPerRow * rep.pixelsHigh))
        return img
    }

    static func menuBarTemplateIcon18() -> NSImage {
        if let loaded = image(named: "menubar_template_18@2x.png", pointSize: NSSize(width: 18, height: 18)) {
            loaded.isTemplate = true
            return loaded
        }
        return fallbackRoundedTTemplate(pointSize: 18, pixelSize: 36)
    }

    static func menuBarTemplateIcon16() -> NSImage {
        if let loaded = image(named: "menubar_template@2x.png", pointSize: NSSize(width: 16, height: 16)) {
            loaded.isTemplate = true
            return loaded
        }
        return fallbackRoundedTTemplate(pointSize: 16, pixelSize: 32)
    }

    static func menuBarMonoDarkImage() -> NSImage? {
        image(named: "menubar_mono_dark@2x.png", pointSize: NSSize(width: 16, height: 16))
    }

    static func appIconImage(dark: Bool, small16: Bool) -> NSImage? {
        let base = dark ? "app_icon_dark" : "app_icon_light"
        let fileName = small16 ? "\(base)_16@2x.png" : "\(base)@2x.png"
        let pt: CGFloat = small16 ? 16 : 64
        if let loaded = image(named: fileName, pointSize: NSSize(width: pt, height: pt)) {
            return loaded
        }
        let fallback = small16 ? "\(base)_16.png" : "\(base).png"
        return image(named: fallback, pointSize: NSSize(width: pt, height: pt))
    }

    /// Clean monochrome rounded-"T" fallback (zero double-dot clutter).
    private static func fallbackRoundedTTemplate(pointSize: CGFloat, pixelSize: Int) -> NSImage {
        let rep = NSBitmapImageRep(
            bitmapDataPlanes: nil,
            pixelsWide: pixelSize,
            pixelsHigh: pixelSize,
            bitsPerSample: 8,
            samplesPerPixel: 4,
            hasAlpha: true,
            isPlanar: false,
            colorSpaceName: .deviceRGB,
            bytesPerRow: 0,
            bitsPerPixel: 0
        )
        guard let rep,
              let ctx = NSGraphicsContext(bitmapImageRep: rep)?.cgContext
        else {
            let empty = NSImage(size: NSSize(width: pointSize, height: pointSize))
            empty.isTemplate = true
            return empty
        }
        ctx.clear(CGRect(x: 0, y: 0, width: pixelSize, height: pixelSize))
        let scale = CGFloat(pixelSize) / pointSize
        ctx.scaleBy(x: scale, y: scale)
        ctx.setFillColor(NSColor.black.cgColor)
        let s = pointSize
        let bar = CGRect(x: s * 0.16, y: s * 0.66, width: s * 0.68, height: s * 0.18)
        let stem = CGRect(x: s * 0.40, y: s * 0.16, width: s * 0.20, height: s * 0.62)
        ctx.addPath(CGPath(roundedRect: bar, cornerWidth: s * 0.08, cornerHeight: s * 0.08, transform: nil))
        ctx.addPath(CGPath(roundedRect: stem, cornerWidth: s * 0.08, cornerHeight: s * 0.08, transform: nil))
        ctx.fillPath()
        let img = NSImage(size: NSSize(width: pointSize, height: pointSize))
        img.addRepresentation(rep)
        img.isTemplate = true
        return img
    }
}

/// Decorative E-Glass app icon carrier for native Light / Dark / Island surfaces.
struct AppIconView: View {
    let size: CGFloat
    let dark: Bool
    var island: Bool = false

    var body: some View {
        let useDark = dark || island
        let small16 = size <= 18
        Group {
            if let img = AppIconAssets.appIconImage(dark: useDark, small16: small16) {
                Image(nsImage: img)
                    .resizable()
                    .interpolation(.high)
                    .aspectRatio(contentMode: .fit)
            } else {
                RoundedRectangle(cornerRadius: size * 0.24, style: .continuous)
                    .fill(useDark ? Color(white: 0.16) : Color(white: 0.92))
            }
        }
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }
}
