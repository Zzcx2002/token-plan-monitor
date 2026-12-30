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
                hudSlot: RGBA(r255: 255, g255: 255, b255: 255, alpha: 0.08)
                    .composited(over: RGBA(hex: "#18191D")),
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
                cardBorder: RGBA(r255: 0, g255: 0, b255: 0, alpha: 0.45),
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
                cardBorder: RGBA(r255: 255, g255: 255, b255: 255, alpha: 0.42),
                well: RGBA(hex: "#121317"),
                wellBorder: RGBA(hex: "#9BA3B4"),
                hudSlot: RGBA(hex: "#1E1F24"),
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

    var botBadge: PillTokens { isDark ? SemanticTokens.botBadgeDark : SemanticTokens.botBadgeLight }
    var offlinePill: PillTokens { isDark ? SemanticTokens.offlinePillDark : SemanticTokens.offlinePillLight }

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

// MARK: - Phase M1-B design tokens (`D-51`, `D-52`, `D-53`, `M0 MEDIUM-1`)

/// `D-51` green "已保存" credential badge tokens (22pt tall; HC adds a 1pt border).
struct SavedBadgeTokens: Equatable {
    let foreground: RGBA
    let backgroundBase: RGBA
    let backgroundTint: RGBA
    let hasBorder: Bool

    var effectiveBackground: RGBA {
        backgroundTint.composited(over: backgroundBase)
    }
}

/// `D-51` two-step inline clear confirmation bar tokens.
struct ClearConfirmTokens: Equatable {
    let text: RGBA
    let textBackgroundBase: RGBA
    let textBackgroundTint: RGBA
    let primaryButtonBackground: RGBA
    let primaryButtonText: RGBA
    let secondaryButtonText: RGBA
    let hasBorder: Bool

    var effectiveBackground: RGBA {
        textBackgroundTint.composited(over: textBackgroundBase)
    }
}

/// `D-51` draft reveal toggle (`显示`/`隐藏`) text color tokens.
struct RevealToggleTokens: Equatable {
    let text: RGBA
    let background: RGBA
    let disabledText: RGBA
}

enum VaultUXTokens {
    static let savedBadgeHeight: CGFloat = 22
    static let savedSuffixMinWidth: CGFloat = 180
    static let placeholderWideThreshold: CGFloat = 320
    static let revealSlotWidth: CGFloat = 30
    static let placeholderWide = "已安全保存（留空保持不变，输入新密钥将覆盖）"
    static let placeholderCompact = "已安全保存 · 留空保持不变"
    static let clearConfirmQuestion = "确认清除凭据库中已保存的密钥？（仅删密钥，保留账号与配置）"
    static let clearCancelLabel = "取消"
    static let clearConfirmLabel = "确认清除"
    static let savedLabel = "已保存"
    static let revealLabel = "显示"
    static let hideLabel = "隐藏"

    static func placeholder(forWidth width: CGFloat) -> String {
        width >= placeholderWideThreshold ? placeholderWide : placeholderCompact
    }

    static func savedBadge(for mode: TPMThemeMode) -> SavedBadgeTokens {
        switch mode {
        case .standardLight:
            return SavedBadgeTokens(
                foreground: RGBA(hex: "#166534"),
                backgroundBase: RGBA(hex: "#FFFFFF"),
                backgroundTint: RGBA(r255: 22, g255: 163, b255: 74, alpha: 0.12),
                hasBorder: false
            )
        case .standardDark:
            return SavedBadgeTokens(
                foreground: RGBA(hex: "#6EE79C"),
                backgroundBase: RGBA(hex: "#25262B"),
                backgroundTint: RGBA(r255: 48, g255: 209, b255: 88, alpha: 0.16),
                hasBorder: false
            )
        case .hcLight:
            return SavedBadgeTokens(
                foreground: RGBA(hex: "#0D4F26"),
                backgroundBase: RGBA(hex: "#FFFFFF"),
                backgroundTint: RGBA(r255: 22, g255: 163, b255: 74, alpha: 0.12),
                hasBorder: true
            )
        case .hcDark:
            return SavedBadgeTokens(
                foreground: RGBA(hex: "#86EFAC"),
                backgroundBase: RGBA(hex: "#1E1F24"),
                backgroundTint: RGBA(r255: 48, g255: 209, b255: 88, alpha: 0.18),
                hasBorder: true
            )
        }
    }

    static func clearConfirm(for mode: TPMThemeMode) -> ClearConfirmTokens {
        switch mode {
        case .standardLight:
            return ClearConfirmTokens(
                text: RGBA(hex: "#B91C1C"),
                textBackgroundBase: RGBA(hex: "#FFFFFF"),
                textBackgroundTint: RGBA(r255: 220, g255: 38, b255: 38, alpha: 0.08),
                primaryButtonBackground: RGBA(hex: "#C81E2B"),
                primaryButtonText: RGBA(hex: "#FFFFFF"),
                secondaryButtonText: RGBA(hex: "#B91C1C"),
                hasBorder: false
            )
        case .standardDark:
            return ClearConfirmTokens(
                text: RGBA(hex: "#FCA5A5"),
                textBackgroundBase: RGBA(hex: "#25262B"),
                textBackgroundTint: RGBA(r255: 255, g255: 69, b255: 58, alpha: 0.14),
                primaryButtonBackground: RGBA(hex: "#FF6961"),
                primaryButtonText: RGBA(hex: "#11141B"),
                secondaryButtonText: RGBA(hex: "#FCA5A5"),
                hasBorder: false
            )
        case .hcLight:
            return ClearConfirmTokens(
                text: RGBA(hex: "#7F1D1D"),
                textBackgroundBase: RGBA(hex: "#FFFFFF"),
                textBackgroundTint: RGBA(r255: 220, g255: 38, b255: 38, alpha: 0.10),
                primaryButtonBackground: RGBA(hex: "#991B1B"),
                primaryButtonText: RGBA(hex: "#FFFFFF"),
                secondaryButtonText: RGBA(hex: "#7F1D1D"),
                hasBorder: true
            )
        case .hcDark:
            return ClearConfirmTokens(
                text: RGBA(hex: "#FECACA"),
                textBackgroundBase: RGBA(hex: "#1E1F24"),
                textBackgroundTint: RGBA(r255: 255, g255: 69, b255: 58, alpha: 0.18),
                primaryButtonBackground: RGBA(hex: "#FF8A80"),
                primaryButtonText: RGBA(hex: "#000000"),
                secondaryButtonText: RGBA(hex: "#FECACA"),
                hasBorder: true
            )
        }
    }

    static func revealToggle(for mode: TPMThemeMode) -> RevealToggleTokens {
        switch mode {
        case .standardLight:
            return RevealToggleTokens(
                text: RGBA(hex: "#0055C4"),
                background: RGBA(hex: "#F5F6F9"),
                disabledText: RGBA(hex: "#5A6272")
            )
        case .standardDark:
            return RevealToggleTokens(
                text: RGBA(hex: "#70BEFF"),
                background: RGBA(hex: "#181A20"),
                disabledText: RGBA(hex: "#9BA3B4")
            )
        case .hcLight:
            return RevealToggleTokens(
                text: RGBA(hex: "#083EA0"),
                background: RGBA(hex: "#F0F1F5"),
                disabledText: RGBA(hex: "#353840")
            )
        case .hcDark:
            return RevealToggleTokens(
                text: RGBA(hex: "#8CD0FF"),
                background: RGBA(hex: "#121317"),
                disabledText: RGBA(hex: "#CBD2DF")
            )
        }
    }
}

/// `R10C` (`D-52`) neutral offline-cache pill and amber "重置待确认" pill tokens.
struct StatusPillStyle: Equatable {
    let foreground: RGBA
    let backgroundBase: RGBA
    let backgroundTint: RGBA
    let hasBorder: Bool

    var effectiveBackground: RGBA {
        backgroundTint.composited(over: backgroundBase)
    }
}

enum R10CTokens {
    static let mainCachePillHeight: CGFloat = 22
    static let desktopResetPillHeight: CGFloat = 18
    static let mainResetPillHeight: CGFloat = 22
    static let desktopCacheFontSize: CGFloat = 10.5
    static let updatedLabelFontSize: CGFloat = 11
    static let cacheLabel = "缓存"
    static let resetPendingLabel = "重置待确认"

    static func cachePill(for mode: TPMThemeMode) -> StatusPillStyle {
        switch mode {
        case .standardLight:
            return StatusPillStyle(
                foreground: RGBA(hex: "#474D59"),
                backgroundBase: RGBA(hex: "#F5F6F9"),
                backgroundTint: .clear,
                hasBorder: false
            )
        case .standardDark:
            return StatusPillStyle(
                foreground: RGBA(hex: "#B4BAC6"),
                backgroundBase: RGBA(hex: "#181A20"),
                backgroundTint: .clear,
                hasBorder: false
            )
        case .hcLight:
            return StatusPillStyle(
                foreground: RGBA(hex: "#353840"),
                backgroundBase: RGBA(hex: "#F0F1F5"),
                backgroundTint: .clear,
                hasBorder: true
            )
        case .hcDark:
            return StatusPillStyle(
                foreground: RGBA(hex: "#CBD2DF"),
                backgroundBase: RGBA(hex: "#121317"),
                backgroundTint: .clear,
                hasBorder: true
            )
        }
    }

    static func resetPendingPill(for mode: TPMThemeMode) -> StatusPillStyle {
        switch mode {
        case .standardLight:
            return StatusPillStyle(
                foreground: RGBA(hex: "#92400E"),
                backgroundBase: RGBA(hex: "#FFFFFF"),
                backgroundTint: RGBA(r255: 217, g255: 119, b255: 6, alpha: 0.12),
                hasBorder: false
            )
        case .standardDark:
            return StatusPillStyle(
                foreground: RGBA(hex: "#FFBE63"),
                backgroundBase: RGBA(hex: "#25262B"),
                backgroundTint: RGBA(r255: 255, g255: 159, b255: 10, alpha: 0.16),
                hasBorder: false
            )
        case .hcLight:
            return StatusPillStyle(
                foreground: RGBA(hex: "#6B2D05"),
                backgroundBase: RGBA(hex: "#FFFFFF"),
                backgroundTint: RGBA(r255: 217, g255: 119, b255: 6, alpha: 0.12),
                hasBorder: true
            )
        case .hcDark:
            return StatusPillStyle(
                foreground: RGBA(hex: "#FFD28A"),
                backgroundBase: RGBA(hex: "#1E1F24"),
                backgroundTint: RGBA(r255: 255, g255: 159, b255: 10, alpha: 0.18),
                hasBorder: true
            )
        }
    }
}

/// `R10D` (`D-53`) fixed-grid geometry and surface tokens.
enum R10DTokens {
    static let islandParentRowBackground = RGBA(hex: "#1D2028")
    static let islandNestedRowBackground = RGBA(hex: "#1A1D24")
    static let islandRoleBadgeForeground = RGBA(hex: "#CBD5E1")
    static let islandRoleBadgeBackground = RGBA(hex: "#252A36")
    static let islandBotForeground = RGBA(hex: "#67E8F9")
    static let islandBotBackground = RGBA(hex: "#153438")
    static let islandElapsedInactive = RGBA(hex: "#8891A4")
    static let islandTokenWellBackground = RGBA(hex: "#0E1015")
    static let islandTokenWellText = RGBA(hex: "#D5D9E2")
    static let islandHairline = RGBA(r255: 255, g255: 255, b255: 255, alpha: 0.12)
    static let approvalGuard = RGBA(hex: "#F59E0B")
    static let inactiveDash = "\u{2014}"

    static let overviewRoleBadgeLightForeground = RGBA(hex: "#334155")
    static let overviewRoleBadgeLightBackground = RGBA(r255: 100, g255: 116, b255: 139, alpha: 0.12)
        .composited(over: RGBA(hex: "#FFFFFF"))
    static let overviewRoleBadgeDarkForeground = RGBA(hex: "#CBD5E1")
    static let overviewRoleBadgeDarkBackground = RGBA(r255: 148, g255: 163, b255: 184, alpha: 0.16)
        .composited(over: RGBA(hex: "#25262B"))

    static let parentRowBackground = RGBA(hex: "#1D2028")
    static let nestedRowBackground = RGBA(hex: "#1A1D24")
    static let roleBadgeHeight: CGFloat = 18
    static let roleBadgeMinWidth: CGFloat = 36
    static let roleBadgeMaxWidth: CGFloat = 48
    static let botBadgeWidth: CGFloat = 34
    static let statusPillWidth: CGFloat = 52
    static let overviewStatusWidth: CGFloat = 56
    static let elapsedWidth: CGFloat = 42
    static let columnGap: CGFloat = 6
    static let statusGap: CGFloat = 8
    static let islandColumnCount = 5
    static let overviewColumnCount = 6
    static let overviewSubWrapThreshold: CGFloat = 400
    static let overviewRoleSlotWidth: CGFloat = 48
}

/// `M0 MEDIUM-1`: OpenClaw circular backing geometry on dark / obsidian surfaces.
enum OpenClawBackingTokens {
    static let backingColor = RGBA(r255: 255, g255: 255, b255: 255, alpha: 0.35)
    static let iconScale: CGFloat = 0.80
    static let minDiameter: CGFloat = 20
    static let maxDiameter: CGFloat = 24
    static let minContrast: Double = 3.0

    static func diameter(for iconSize: CGFloat) -> CGFloat {
        min(maxDiameter, max(minDiameter, iconSize + 6))
    }

    static func iconDiameter(for backingDiameter: CGFloat) -> CGFloat {
        backingDiameter * iconScale
    }

    static func backingContrast(over surface: RGBA) -> Double {
        backingColor.contrastRatio(against: surface)
    }
}


extension DesignTokens {
    /// Visible unfilled progress-bar track distinct from well/card surfaces in all 4 modes.
    var progressTrack: RGBA {
        switch mode {
        case .standardLight: return RGBA(hex: "#DCE1E9")
        case .standardDark: return RGBA(hex: "#363943")
        case .hcLight: return RGBA(hex: "#C9D0DA")
        case .hcDark: return RGBA(hex: "#343842")
        }
    }
}
