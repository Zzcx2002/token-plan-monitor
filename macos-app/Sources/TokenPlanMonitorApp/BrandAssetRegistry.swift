import AppKit
import SwiftUI

/// Registers all 48 bundled brand PNGs (29 base incl. `zcode`, `cline`,
/// `github_copilot`, `roo_code` + 19 `DARK_PAIR_IDS`).
enum BrandAssetRegistry {
    static let baseIDs: [String] = [
        "antigravity", "bailian", "claude", "claude_code", "cline", "codex", "cursor",
        "deepseek", "doubao", "gemini", "gemini_cli", "github_copilot", "glm", "hermes",
        "kimi", "kiro", "minimax", "openai", "openclaw", "opencode", "orca", "qoder",
        "qwen", "roo_code", "trae", "volcengine", "windsurf", "xiaomi_mimo", "zcode"
    ]

    static let darkPairIDs: Set<String> = [
        "cline", "codex", "cursor", "gemini_cli", "github_copilot", "hermes", "kimi",
        "kiro", "openai", "openclaw", "opencode", "orca", "qoder", "qwen", "roo_code",
        "trae", "windsurf", "xiaomi_mimo", "zcode"
    ]

    static let brandAliases: [String: String] = [
        "dsh": "deepseek",
        "deepseek_harness": "deepseek",
        "local_dsh_log": "deepseek"
    ]

    static func canonicalID(_ rawID: String) -> String {
        let key = rawID.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return brandAliases[key] ?? key
    }

    static var allPNGFileNames: [String] {
        var names = baseIDs.map { "\($0).png" }
        names.append(contentsOf: darkPairIDs.sorted().map { "\($0)_dark.png" })
        return names
    }

    static var expectedPNGCount: Int { allPNGFileNames.count }

    static var brandIconsDirectory: URL? {
        let fm = FileManager.default
        if let env = ProcessInfo.processInfo.environment["TPM_BRAND_ICONS_DIR"],
           !env.isEmpty
        {
            let url = URL(fileURLWithPath: env, isDirectory: true)
            if fm.fileExists(atPath: url.path) { return url }
        }
        if let res = Bundle.main.resourceURL {
            let direct = res.appendingPathComponent("brand_icons", isDirectory: true)
            if fm.fileExists(atPath: direct.path) { return direct }
            let bundled = res.appendingPathComponent(
                "TokenPlanMonitor_TokenPlanMonitorApp.bundle/Contents/Resources/brand_icons",
                isDirectory: true
            )
            if fm.fileExists(atPath: bundled.path) { return bundled }
        }
        let sourceDir = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .appendingPathComponent("Resources/brand_icons", isDirectory: true)
        if fm.fileExists(atPath: sourceDir.path) { return sourceDir }
        let macosAppDir = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        let repoAssets = macosAppDir
            .appendingPathComponent("assets/brand_icons", isDirectory: true)
        if fm.fileExists(atPath: repoAssets.path) { return repoAssets }
        return nil
    }

    private static let cache: NSCache<NSString, NSImage> = {
        let c = NSCache<NSString, NSImage>()
        c.countLimit = 64
        c.totalCostLimit = 4 * 1024 * 1024
        return c
    }()

    static func resetCache() {
        cache.removeAllObjects()
    }

    static func isCached(fileName: String) -> Bool {
        cache.object(forKey: fileName as NSString) != nil
    }

    static func image(named fileName: String) -> NSImage? {
        let key = fileName as NSString
        if let cached = cache.object(forKey: key) { return cached }
        guard let dir = brandIconsDirectory else { return nil }
        let url = dir.appendingPathComponent(fileName)
        guard let image = NSImage(contentsOf: url) else { return nil }
        image.size = NSSize(width: 32, height: 32)
        cache.setObject(image, forKey: key, cost: 16_384)
        return image
    }

    /// Resolve which PNG asset is used for a surface.
    /// `M0 MEDIUM-1`: `openclaw` on dark / obsidian surfaces is forced to the light
    /// `openclaw.png` variant inside a `rgba(255,255,255,0.35)` circular backing.
    static func assetFileName(for rawID: String, dark: Bool, island: Bool = false) -> String {
        let id = canonicalID(rawID)
        let preferDark = dark || island
        if id == "openclaw" && preferDark {
            return "openclaw.png"
        }
        if preferDark && darkPairIDs.contains(id) {
            return "\(id)_dark.png"
        }
        return "\(id).png"
    }

    /// Dark mode and Island prefer the `*_dark.png` variant when available.
    static func iconImage(for rawID: String, dark: Bool, island: Bool = false) -> NSImage? {
        let id = canonicalID(rawID)
        let fileName = assetFileName(for: id, dark: dark, island: island)
        if let loaded = image(named: fileName) {
            return loaded
        }
        return image(named: "\(id).png")
    }

    static func hasDarkVariant(_ rawID: String) -> Bool {
        darkPairIDs.contains(canonicalID(rawID))
    }

    /// `openclaw` keeps a circular `rgba(255,255,255,0.35)` backing on dark surfaces.
    static func usesOpenclawDarkBacking(id rawID: String, dark: Bool, island: Bool) -> Bool {
        canonicalID(rawID) == "openclaw" && (dark || island)
    }

    static func openclawBackingDiameter(forIconSize size: CGFloat) -> CGFloat {
        OpenClawBackingTokens.diameter(for: size)
    }

    static func openclawIconDiameter(forBackingDiameter diameter: CGFloat) -> CGFloat {
        OpenClawBackingTokens.iconDiameter(for: diameter)
    }

    /// 18×18pt (`@2x` 36×36px) monochrome template status icon from the D-46 optical outline.
    static func menuBarTemplateIcon() -> NSImage {
        let pixels = 36
        let rep = NSBitmapImageRep(
            bitmapDataPlanes: nil,
            pixelsWide: pixels,
            pixelsHigh: pixels,
            bitsPerSample: 8,
            samplesPerPixel: 4,
            hasAlpha: true,
            isPlanar: false,
            colorSpaceName: .deviceRGB,
            bytesPerRow: 0,
            bitsPerPixel: 0
        )
        guard let rep = rep,
              let context = NSGraphicsContext(bitmapImageRep: rep)?.cgContext
        else {
            return NSImage(size: NSSize(width: 18, height: 18))
        }
        context.clear(CGRect(x: 0, y: 0, width: pixels, height: pixels))
        context.scaleBy(x: 2, y: 2)
        context.setStrokeColor(NSColor.black.cgColor)
        context.setFillColor(NSColor.black.cgColor)
        context.setLineCap(.round)
        context.setLineWidth(1.7)

        let center = CGPoint(x: 9, y: 9)
        let radius: CGFloat = 5.6
        // Optical 270° gauge outline (D-46).
        context.addArc(
            center: center,
            radius: radius,
            startAngle: CGFloat.pi * 0.75,
            endAngle: CGFloat.pi * 2.25,
            clockwise: false
        )
        context.strokePath()
        // "T" glyph.
        context.setLineWidth(1.6)
        context.move(to: CGPoint(x: 6.2, y: 9.4))
        context.addLine(to: CGPoint(x: 11.8, y: 9.4))
        context.move(to: CGPoint(x: 9, y: 9.4))
        context.addLine(to: CGPoint(x: 9, y: 12.8))
        context.strokePath()
        // Six-o'clock optical dot.
        context.fillEllipse(in: CGRect(x: 7.4, y: 2.2, width: 3.2, height: 3.2))

        let image = NSImage(size: NSSize(width: 18, height: 18))
        image.addRepresentation(rep)
        image.isTemplate = true
        return image
    }
}

/// Brand icon with the `M0 MEDIUM-1` dark circular backing for `openclaw`.
struct BrandIconView: View {
    let id: String
    let size: CGFloat
    let theme: ResolvedTheme
    var island: Bool = false

    var body: some View {
        let darkSurface = theme.isDark || island
        let usesOpenClawBacking = BrandAssetRegistry.usesOpenclawDarkBacking(
            id: id,
            dark: darkSurface,
            island: island
        )
        let backingDiameter = usesOpenClawBacking
            ? BrandAssetRegistry.openclawBackingDiameter(forIconSize: size)
            : size
        let glyphSize = usesOpenClawBacking
            ? BrandAssetRegistry.openclawIconDiameter(forBackingDiameter: backingDiameter)
            : size
        ZStack {
            if usesOpenClawBacking {
                Circle()
                    .fill(OpenClawBackingTokens.backingColor.color)
                    .frame(width: backingDiameter, height: backingDiameter)
            }
            if let image = BrandAssetRegistry.iconImage(for: id, dark: darkSurface, island: island) {
                Image(nsImage: image)
                    .resizable()
                    .interpolation(.high)
                    .aspectRatio(contentMode: .fit)
                    .frame(width: glyphSize, height: glyphSize)
            } else {
                RoundedRectangle(cornerRadius: 4, style: .continuous)
                    .fill(theme.tokens.rtFill.color)
                    .frame(width: glyphSize, height: glyphSize)
            }
        }
        .frame(width: backingDiameter, height: backingDiameter)
    }
}
