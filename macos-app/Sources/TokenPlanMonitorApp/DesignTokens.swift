import AppKit
import SwiftUI

/// sRGB color with alpha, exact hex/RGBA table backing the 4-mode solid content layer.
struct RGBA: Equatable, Hashable {
    let red: Double
    let green: Double
    let blue: Double
    let alpha: Double

    init(red: Double, green: Double, blue: Double, alpha: Double = 1.0) {
        self.red = red
        self.green = green
        self.blue = blue
        self.alpha = alpha
    }

    init(r255: Int, g255: Int, b255: Int, alpha: Double = 1.0) {
        self.init(
            red: Double(r255) / 255.0,
            green: Double(g255) / 255.0,
            blue: Double(b255) / 255.0,
            alpha: alpha
        )
    }

    init(hex: String, alpha: Double = 1.0) {
        let cleaned = hex.trimmingCharacters(in: CharacterSet(charactersIn: "#"))
        var value: UInt64 = 0
        Scanner(string: cleaned).scanHexInt64(&value)
        let r = Double((value >> 16) & 0xFF) / 255.0
        let g = Double((value >> 8) & 0xFF) / 255.0
        let b = Double(value & 0xFF) / 255.0
        self.init(red: r, green: g, blue: b, alpha: alpha)
    }

    static let clear = RGBA(red: 0, green: 0, blue: 0, alpha: 0)

    var color: Color {
        Color(.sRGB, red: red, green: green, blue: blue, opacity: alpha)
    }

    var nsColor: NSColor {
        NSColor(srgbRed: red, green: green, blue: blue, alpha: alpha)
    }

    /// Composite this (possibly translucent) color over an opaque `base`.
    func composited(over base: RGBA) -> RGBA {
        let outAlpha = alpha + base.alpha * (1.0 - alpha)
        guard outAlpha > 0 else { return .clear }
        let r = (red * alpha + base.red * base.alpha * (1.0 - alpha)) / outAlpha
        let g = (green * alpha + base.green * base.alpha * (1.0 - alpha)) / outAlpha
        let b = (blue * alpha + base.blue * base.alpha * (1.0 - alpha)) / outAlpha
        return RGBA(red: r, green: g, blue: b, alpha: outAlpha)
    }

    /// Relative luminance (WCAG 2.1) assuming alpha composited over `background`.
    func relativeLuminance(over background: RGBA = RGBA(hex: "#FFFFFF")) -> Double {
        let solid = alpha < 1.0 ? composited(over: background) : self
        func channel(_ c: Double) -> Double {
            c <= 0.04045 ? c / 12.92 : pow((c + 0.055) / 1.055, 2.4)
        }
        return 0.2126 * channel(solid.red) + 0.7152 * channel(solid.green) + 0.0722 * channel(solid.blue)
    }

    func contrastRatio(against other: RGBA) -> Double {
        let l1 = relativeLuminance(over: other)
        let l2 = other.relativeLuminance(over: self)
        let hi = max(l1, l2)
        let lo = min(l1, l2)
        return (hi + 0.05) / (lo + 0.05)
    }
}

enum TPMThemeMode: String, CaseIterable, Equatable {
    case standardLight
    case standardDark
    case hcLight
    case hcDark

    var displayName: String {
        switch self {
        case .standardLight: return "Standard Light"
        case .standardDark: return "Standard Dark"
        case .hcLight: return "HC Light (AAA)"
        case .hcDark: return "HC Dark (AAA)"
        }
    }

    var isDark: Bool {
        self == .standardDark || self == .hcDark
    }
}

/// Exact 4-mode solid content layer tokens (`well < card` and `page < card`).
struct DesignTokens: Equatable {
    let mode: TPMThemeMode
    let page: RGBA
    let card: RGBA
    let cardBorder: RGBA
    let well: RGBA
    let wellBorder: RGBA
    let hudSlot: RGBA
    let rtFill: RGBA
    let text: RGBA
    let sub: RGBA
    let link: RGBA
    let buttonFill: RGBA
    let buttonText: RGBA
    let accentNonText: RGBA

    static let cardBorderWidth: CGFloat = 1.0

    static func tokens(for mode: TPMThemeMode) -> DesignTokens {
        switch mode {
        case .standardLight:
            return DesignTokens(
                mode: mode,
                page: RGBA(hex: "#F2F2F5"),
                card: RGBA(hex: "#FFFFFF"),
                cardBorder: RGBA(r255: 15, g255: 23, b255: 42, alpha: 0.08),
                well: RGBA(hex: "#F5F6F9"),
                wellBorder: RGBA(hex: "#757D8F"),
                hudSlot: RGBA(r255: 255, g255: 255, b255: 255, alpha: 0.75)
                    .composited(over: RGBA(hex: "#ECEEF2")),
                rtFill: RGBA(hex: "#ECEEF2"),
                text: RGBA(hex: "#171A21"),
                sub: RGBA(hex: "#5A6272"),
                link: RGBA(hex: "#0055C4"),
                buttonFill: RGBA(hex: "#0055C4"),
                buttonText: RGBA(hex: "#FFFFFF"),
                accentNonText: RGBA(hex: "#007AFF")
            )
        case .standardDark:
            return DesignTokens(
                mode: mode,
                page: RGBA(hex: "#1C1C1E"),
                card: RGBA(hex: "#25262B"),
                cardBorder: RGBA(r255: 255, g255: 255, b255: 255, alpha: 0.09),
                well: RGBA(hex: "#181A20"),
                wellBorder: RGBA(hex: "#6F7788"),
                hudSlot: RGBA(hex: "#1A1D24"),
                rtFill: RGBA(hex: "#18191D"),
                text: RGBA(hex: "#F2F4F8"),
                sub: RGBA(hex: "#9BA3B4"),
                link: RGBA(hex: "#70BEFF"),
                buttonFill: RGBA(hex: "#60A5FA"),
                buttonText: RGBA(hex: "#11141B"),
                accentNonText: RGBA(hex: "#60A5FA")
            )
        case .hcLight:
            return DesignTokens(
                mode: mode,
                page: RGBA(hex: "#EBEBF0"),
                card: RGBA(hex: "#FFFFFF"),
                cardBorder: RGBA(hex: "#5E626E"),
                well: RGBA(hex: "#F0F1F5"),
                wellBorder: RGBA(hex: "#353840"),
                hudSlot: RGBA(hex: "#FFFFFF"),
                rtFill: RGBA(hex: "#E0E0E6"),
                text: RGBA(hex: "#000000"),
                sub: RGBA(hex: "#353840"),
                link: RGBA(hex: "#083EA0"),
                buttonFill: RGBA(hex: "#083EA0"),
                buttonText: RGBA(hex: "#FFFFFF"),
                accentNonText: RGBA(hex: "#083EA0")
            )
        case .hcDark:
            return DesignTokens(
                mode: mode,
                page: RGBA(hex: "#141416"),
                card: RGBA(hex: "#1E1F24"),
                cardBorder: RGBA(hex: "#8E94A4"),
                well: RGBA(hex: "#121317"),
                wellBorder: RGBA(hex: "#9BA3B4"),
                hudSlot: RGBA(hex: "#15161B"),
                rtFill: RGBA(hex: "#0E0E10"),
                text: RGBA(hex: "#FFFFFF"),
                sub: RGBA(hex: "#CBD2DF"),
                link: RGBA(hex: "#8CD0FF"),
                buttonFill: RGBA(hex: "#78C8FF"),
                buttonText: RGBA(hex: "#000000"),
                accentNonText: RGBA(hex: "#78C8FF")
            )
        }
    }
}

struct PillTokens: Equatable {
    let foreground: RGBA
    let backgroundBase: RGBA
    let backgroundTint: RGBA
    let hasBorder: Bool

    var effectiveBackground: RGBA {
        backgroundTint.alpha > 0 ? backgroundTint.composited(over: backgroundBase) : backgroundBase
    }

    static func solid(foreground: RGBA, background: RGBA) -> PillTokens {
        PillTokens(foreground: foreground, backgroundBase: background, backgroundTint: .clear, hasBorder: false)
    }
}

/// Constant semantic tokens that do not vary beyond the documented Light/Dark/Island rules.
enum SemanticTokens {
    static let islandShell = RGBA(hex: "#14161B")
    static let islandText = RGBA(hex: "#F8FAFC")
    static let islandSub = RGBA(hex: "#B4BAC6")
    static let islandLink = RGBA(hex: "#70BEFF")
    static let islandAccent = RGBA(hex: "#60A5FA")
    static let islandBotForeground = RGBA(hex: "#67E8F9")
    static let islandBotBackground = RGBA(hex: "#153438")
    static let islandWell = RGBA(hex: "#0E1015")
    static let islandHairline = RGBA(r255: 255, g255: 255, b255: 255, alpha: 0.12)

    static let botBadgeLight = PillTokens.solid(
        foreground: RGBA(hex: "#0D5C56"),
        background: RGBA(hex: "#E0F2F1")
    )
    static let botBadgeDark = PillTokens.solid(
        foreground: RGBA(hex: "#67E8F9"),
        background: RGBA(hex: "#153438")
    )
    static let botBadgeIsland = PillTokens.solid(
        foreground: RGBA(hex: "#67E8F9"),
        background: RGBA(hex: "#153438")
    )

    static let offlinePillLight = PillTokens(
        foreground: RGBA(hex: "#92400E"),
        backgroundBase: RGBA(hex: "#FFFFFF"),
        backgroundTint: RGBA(r255: 217, g255: 119, b255: 6, alpha: 0.12),
        hasBorder: false
    )
    static let offlinePillDark = PillTokens(
        foreground: RGBA(hex: "#FFBE63"),
        backgroundBase: RGBA(hex: "#25262B"),
        backgroundTint: RGBA(r255: 255, g255: 159, b255: 10, alpha: 0.16),
        hasBorder: false
    )
    static let offlinePillIsland = PillTokens(
        foreground: RGBA(hex: "#FFBE63"),
        backgroundBase: RGBA(hex: "#14161B"),
        backgroundTint: RGBA(r255: 255, g255: 159, b255: 10, alpha: 0.16),
        hasBorder: false
    )

    static let botBadgeHCLight = PillTokens(
        foreground: RGBA(hex: "#064E49"),
        backgroundBase: RGBA(hex: "#DDF3F1"),
        backgroundTint: .clear,
        hasBorder: true
    )
    static let botBadgeHCDark = PillTokens(
        foreground: RGBA(hex: "#7CF4FF"),
        backgroundBase: RGBA(hex: "#0F2A2E"),
        backgroundTint: .clear,
        hasBorder: true
    )
    static let offlinePillHCLight = PillTokens(
        foreground: RGBA(hex: "#6B2F04"),
        backgroundBase: RGBA(hex: "#FEF3C7"),
        backgroundTint: .clear,
        hasBorder: true
    )
    static let offlinePillHCDark = PillTokens(
        foreground: RGBA(hex: "#FFD27D"),
        backgroundBase: RGBA(hex: "#2A1E08"),
        backgroundTint: .clear,
        hasBorder: true
    )
    static func toolbarSlashColor(for mode: TPMThemeMode) -> RGBA {
        switch mode {
        case .standardLight: return RGBA(hex: "#525D70")
        case .standardDark: return RGBA(hex: "#ABB6C9")
        case .hcLight: return RGBA(hex: "#353840")
        case .hcDark: return RGBA(hex: "#CFD6E4")
        }
    }

    static let waitingApprovalPillHCLight = PillTokens(
        foreground: RGBA(hex: "#783500"),
        backgroundBase: RGBA(hex: "#FEF1DC"),
        backgroundTint: .clear,
        hasBorder: true
    )
    static let waitingApprovalPillHCDark = PillTokens(
        foreground: RGBA(hex: "#FFE08A"),
        backgroundBase: RGBA(hex: "#3A2910"),
        backgroundTint: .clear,
        hasBorder: true
    )

    /// `openclaw` dark circular backing: rgba(255,255,255,0.35), borderless.
    static let openclawDarkBacking = RGBA(r255: 255, g255: 255, b255: 255, alpha: 0.35)
}

struct TPMEnvironmentOverrides: Equatable {
    var mode: TPMThemeMode?
    var reduceTransparency: Bool?
    var reduceMotion: Bool?

    static let none = TPMEnvironmentOverrides()
}

private struct TPMOverridesKey: EnvironmentKey {
    static let defaultValue = TPMEnvironmentOverrides.none
}

private struct TPMPreviewRenderingKey: EnvironmentKey {
    static let defaultValue = false
}

extension EnvironmentValues {
    var tpmOverrides: TPMEnvironmentOverrides {
        get { self[TPMOverridesKey.self] }
        set { self[TPMOverridesKey.self] = newValue }
    }

    /// True only for offscreen `ImageRenderer` previews (never in the live app).
    var tpmPreviewRendering: Bool {
        get { self[TPMPreviewRenderingKey.self] }
        set { self[TPMPreviewRenderingKey.self] = newValue }
    }
}

struct ResolvedTheme: Equatable {
    let mode: TPMThemeMode
    let tokens: DesignTokens
    let reduceTransparency: Bool
    let reduceMotion: Bool

    static func fixed(
        _ mode: TPMThemeMode,
        reduceTransparency: Bool = false,
        reduceMotion: Bool = false
    ) -> ResolvedTheme {
        ResolvedTheme(
            mode: mode,
            tokens: DesignTokens.tokens(for: mode),
            reduceTransparency: reduceTransparency,
            reduceMotion: reduceMotion
        )
    }

    var isDark: Bool { mode.isDark }
    var isHighContrast: Bool { mode == .hcLight || mode == .hcDark }
    var hcBorderColor: RGBA? {
        switch mode {
        case .hcLight: return RGBA(hex: "#5E626E")
        case .hcDark: return RGBA(hex: "#8E94A4")
        default: return nil
        }
    }

    var botBadge: PillTokens {
        switch mode {
        case .standardLight: return SemanticTokens.botBadgeLight
        case .standardDark: return SemanticTokens.botBadgeDark
        case .hcLight: return SemanticTokens.botBadgeHCLight
        case .hcDark: return SemanticTokens.botBadgeHCDark
        }
    }
    var offlinePill: PillTokens {
        switch mode {
        case .standardLight: return SemanticTokens.offlinePillLight
        case .standardDark: return SemanticTokens.offlinePillDark
        case .hcLight: return SemanticTokens.offlinePillHCLight
        case .hcDark: return SemanticTokens.offlinePillHCDark
        }
    }
    var waitingApprovalPill: PillTokens {
        switch mode {
        case .hcLight: return SemanticTokens.waitingApprovalPillHCLight
        case .hcDark: return SemanticTokens.waitingApprovalPillHCDark
        case .standardLight: return SemanticTokens.offlinePillLight
        case .standardDark: return SemanticTokens.offlinePillDark
        }
    }

    static func resolve(
        colorScheme: ColorScheme,
        increaseContrast: Bool,
        reduceTransparency: Bool,
        reduceMotion: Bool
    ) -> ResolvedTheme {
        let mode: TPMThemeMode
        switch (colorScheme, increaseContrast) {
        case (.dark, true): mode = .hcDark
        case (.dark, false): mode = .standardDark
        case (_, true): mode = .hcLight
        default: mode = .standardLight
        }
        return ResolvedTheme(
            mode: mode,
            tokens: DesignTokens.tokens(for: mode),
            reduceTransparency: reduceTransparency,
            reduceMotion: reduceMotion
        )
    }

    /// Resolve runtime accessibility environment into concrete 4-mode tokens.
    @MainActor
    static func resolve(environment: EnvironmentValues) -> ResolvedTheme {
        let overrides = environment.tpmOverrides
        let mode: TPMThemeMode
        if let forced = overrides.mode {
            mode = forced
        } else {
            let increased = environment.colorSchemeContrast == .increased
            switch (environment.colorScheme, increased) {
            case (.dark, true): mode = .hcDark
            case (.dark, false): mode = .standardDark
            case (_, true): mode = .hcLight
            default: mode = .standardLight
            }
        }
        let reduceTransparency = overrides.reduceTransparency ?? environment.accessibilityReduceTransparency
        let reduceMotion = overrides.reduceMotion ?? environment.accessibilityReduceMotion
        return ResolvedTheme(
            mode: mode,
            tokens: DesignTokens.tokens(for: mode),
            reduceTransparency: reduceTransparency,
            reduceMotion: reduceMotion
        )
    }
}

/// Convenience environment reader used by all SwiftUI views.
@propertyWrapper
struct TPMTheme: DynamicProperty {
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.colorSchemeContrast) private var colorSchemeContrast
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.tpmOverrides) private var overrides

    var wrappedValue: ResolvedTheme {
        let mode: TPMThemeMode
        if let forced = overrides.mode {
            mode = forced
        } else {
            let increased = colorSchemeContrast == .increased
            switch (colorScheme, increased) {
            case (.dark, true): mode = .hcDark
            case (.dark, false): mode = .standardDark
            case (_, true): mode = .hcLight
            default: mode = .standardLight
            }
        }
        return ResolvedTheme(
            mode: mode,
            tokens: DesignTokens.tokens(for: mode),
            reduceTransparency: overrides.reduceTransparency ?? reduceTransparency,
            reduceMotion: overrides.reduceMotion ?? reduceMotion
        )
    }
}

extension DesignTokens {
    /// Visible unfilled progress-bar track distinct from well/card surfaces in all 4 modes.
    var progressTrack: RGBA {
        switch mode {
        case .standardLight: return RGBA(hex: "#8A92A3")
        case .standardDark: return RGBA(hex: "#6E7687")
        case .hcLight: return RGBA(hex: "#5E626E")
        case .hcDark: return RGBA(hex: "#8E94A4")
        }
    }
}
