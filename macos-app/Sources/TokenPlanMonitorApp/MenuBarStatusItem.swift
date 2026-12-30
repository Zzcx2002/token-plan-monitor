import AppKit

enum MenuBarStatusMetrics {
    static let iconPointSize: CGFloat = 18
    static let iconPixelSize: Int = 36
    static let dotPointSize: CGFloat = 4
    static let animationFPS: Int = 0
}

enum MenuBarStatusColor {
    static let ok = NSColor(srgbRed: 0x30 / 255.0, green: 0xD1 / 255.0, blue: 0x58 / 255.0, alpha: 1)
    static let warning = NSColor(srgbRed: 0xFF / 255.0, green: 0x9F / 255.0, blue: 0x0A / 255.0, alpha: 1)
    static let error = NSColor(srgbRed: 0xFF / 255.0, green: 0x45 / 255.0, blue: 0x3A / 255.0, alpha: 1)
    static let active = NSColor(srgbRed: 0x38 / 255.0, green: 0x98 / 255.0, blue: 0xFF / 255.0, alpha: 1)
    static let muted = NSColor(srgbRed: 0x8E / 255.0, green: 0x8E / 255.0, blue: 0x93 / 255.0, alpha: 1)
}

@MainActor
final class MenuBarStatusItemController {
    static let animationFPS: Int = 0
    private var statusItem: NSStatusItem?

    init(snapshot: DashboardSnapshot, noTray: Bool) {
        guard !noTray else { return }
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        if let button = item.button {
            let icon = BrandAssetRegistry.menuBarTemplateIcon()
            icon.size = NSSize(
                width: MenuBarStatusMetrics.iconPointSize,
                height: MenuBarStatusMetrics.iconPointSize
            )
            button.image = icon
            button.imagePosition = .imageOnly
            button.toolTip = "Token Plan Monitor"
            button.wantsLayer = true
            let dot = CALayer()
            dot.backgroundColor = MenuBarStatusColor.ok.cgColor
            dot.cornerRadius = MenuBarStatusMetrics.dotPointSize / 2
            dot.frame = CGRect(x: 12.5, y: 1.5, width: 4, height: 4)
            button.layer?.addSublayer(dot)
        }
        statusItem = item
    }

    func remove() {
        if let statusItem = statusItem {
            NSStatusBar.system.removeStatusItem(statusItem)
        }
        statusItem = nil
    }
}

enum MenuBarStatusPreview {
    /// Non-activating preview renderer: 36×36px (`@2x`) template glyph + colored status dot.
    static func render(pixelSize: Int = MenuBarStatusMetrics.iconPixelSize) -> NSImage {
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
        guard let rep = rep,
              let context = NSGraphicsContext(bitmapImageRep: rep)?.cgContext
        else {
            return NSImage(size: NSSize(width: 18, height: 18))
        }
        let scale = CGFloat(pixelSize) / 18.0
        context.setFillColor(NSColor(srgbRed: 0.11, green: 0.12, blue: 0.14, alpha: 1).cgColor)
        context.fill(CGRect(x: 0, y: 0, width: pixelSize, height: pixelSize))
        context.scaleBy(x: scale, y: scale)
        let glyphColor = NSColor(srgbRed: 0.95, green: 0.96, blue: 0.97, alpha: 1).cgColor
        context.setStrokeColor(glyphColor)
        context.setFillColor(glyphColor)
        context.setLineCap(.round)
        context.setLineWidth(1.7)
        let center = CGPoint(x: 9, y: 9)
        context.addArc(
            center: center,
            radius: 5.6,
            startAngle: CGFloat.pi * 0.75,
            endAngle: CGFloat.pi * 2.25,
            clockwise: false
        )
        context.strokePath()
        context.setLineWidth(1.6)
        context.move(to: CGPoint(x: 6.2, y: 9.4))
        context.addLine(to: CGPoint(x: 11.8, y: 9.4))
        context.move(to: CGPoint(x: 9, y: 9.4))
        context.addLine(to: CGPoint(x: 9, y: 12.8))
        context.strokePath()
        context.fillEllipse(in: CGRect(x: 7.4, y: 2.2, width: 3.2, height: 3.2))
        // Colored status dot.
        context.setFillColor(MenuBarStatusColor.ok.cgColor)
        context.fillEllipse(in: CGRect(x: 12.5, y: 1.5, width: 4, height: 4))
        let image = NSImage(size: NSSize(width: 18, height: 18))
        image.addRepresentation(rep)
        return image
    }
}
