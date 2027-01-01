import SwiftUI

// MARK: - Feature-specific design tokens (`D-51`, `D-52`, `D-53`, `M0 MEDIUM-1`, `R12A`)

/// `D-51` green "已保存" credential badge tokens (22pt tall; HC adds a 1pt border).
struct SavedBadgeTokens: Equatable {
    let foreground: RGBA
    let backgroundBase: RGBA
    let backgroundTint: RGBA
    let hasBorder: Bool

    var effectiveBackground: RGBA {
        backgroundTint.alpha > 0 ? backgroundTint.composited(over: backgroundBase) : backgroundBase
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

struct InlineBannerStyle: Equatable {
    let foreground: RGBA
    let background: RGBA
    let border: RGBA?
}

enum HookupBannerTokens {
    static func keyPoolHint(for mode: TPMThemeMode) -> InlineBannerStyle {
        switch mode {
        case .standardLight:
            return InlineBannerStyle(
                foreground: RGBA(hex: "#1E3A8A"),
                background: RGBA(hex: "#EFF4FF"),
                border: nil
            )
        case .standardDark:
            return InlineBannerStyle(
                foreground: RGBA(hex: "#BFDBFE"),
                background: RGBA(hex: "#1A2438"),
                border: nil
            )
        case .hcLight:
            return InlineBannerStyle(
                foreground: RGBA(hex: "#083EA0"),
                background: RGBA(hex: "#EEF2FA"),
                border: RGBA(hex: "#083EA0")
            )
        case .hcDark:
            return InlineBannerStyle(
                foreground: RGBA(hex: "#B8E0FF"),
                background: RGBA(hex: "#141B29"),
                border: RGBA(hex: "#B8E0FF")
            )
        }
    }

    static func probeAuthBlock(for mode: TPMThemeMode) -> InlineBannerStyle {
        switch mode {
        case .standardLight:
            return InlineBannerStyle(
                foreground: RGBA(hex: "#B91C1C"),
                background: RGBA(hex: "#FEF2F2"),
                border: nil
            )
        case .standardDark:
            return InlineBannerStyle(
                foreground: RGBA(hex: "#FCA5A5"),
                background: RGBA(hex: "#2D1719"),
                border: nil
            )
        case .hcLight:
            return InlineBannerStyle(
                foreground: RGBA(hex: "#7F1D1D"),
                background: RGBA(hex: "#FEF2F2"),
                border: RGBA(hex: "#7F1D1D")
            )
        case .hcDark:
            return InlineBannerStyle(
                foreground: RGBA(hex: "#FECACA"),
                background: RGBA(hex: "#2A1214"),
                border: RGBA(hex: "#FECACA")
            )
        }
    }

    static func diffAddedLine(for mode: TPMThemeMode) -> InlineBannerStyle {
        switch mode {
        case .standardLight:
            return InlineBannerStyle(
                foreground: RGBA(hex: "#166534"),
                background: RGBA(hex: "#ECFDF5"),
                border: nil
            )
        case .standardDark:
            return InlineBannerStyle(
                foreground: RGBA(hex: "#6EE79C"),
                background: RGBA(hex: "#14291E"),
                border: nil
            )
        case .hcLight:
            return InlineBannerStyle(
                foreground: RGBA(hex: "#0D4F26"),
                background: RGBA(hex: "#EBF9F0"),
                border: nil
            )
        case .hcDark:
            return InlineBannerStyle(
                foreground: RGBA(hex: "#86EFAC"),
                background: RGBA(hex: "#10241A"),
                border: nil
            )
        }
    }

    static func diffNeutralLine(for mode: TPMThemeMode) -> InlineBannerStyle {
        switch mode {
        case .standardLight:
            return InlineBannerStyle(
                foreground: RGBA(hex: "#334155"),
                background: RGBA(hex: "#F5F6F9"),
                border: nil
            )
        case .standardDark:
            return InlineBannerStyle(
                foreground: RGBA(hex: "#DCE3EE"),
                background: RGBA(hex: "#181A20"),
                border: nil
            )
        case .hcLight:
            return InlineBannerStyle(
                foreground: RGBA(hex: "#1E2026"),
                background: RGBA(hex: "#EDEEF3"),
                border: nil
            )
        case .hcDark:
            return InlineBannerStyle(
                foreground: RGBA(hex: "#F1F5F9"),
                background: RGBA(hex: "#121316"),
                border: nil
            )
        }
    }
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

    static func displayPlaceholder(
        saved: Bool,
        unsavedPlaceholder: String,
        width: CGFloat
    ) -> String {
        if saved {
            return placeholder(forWidth: width)
        }
        let trimmed = unsavedPlaceholder.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "请输入 API Key" : trimmed
    }

    static func unsavedPlaceholderStyle(for mode: TPMThemeMode) -> InlineBannerStyle {
        switch mode {
        case .standardLight:
            return InlineBannerStyle(
                foreground: RGBA(hex: "#525D70"),
                background: RGBA(hex: "#F5F6F9"),
                border: nil
            )
        case .standardDark:
            return InlineBannerStyle(
                foreground: RGBA(hex: "#9AA3B5"),
                background: RGBA(hex: "#181A20"),
                border: nil
            )
        case .hcLight:
            return InlineBannerStyle(
                foreground: RGBA(hex: "#353840"),
                background: RGBA(hex: "#EDEEF3"),
                border: nil
            )
        case .hcDark:
            return InlineBannerStyle(
                foreground: RGBA(hex: "#CBD2DF"),
                background: RGBA(hex: "#121316"),
                border: nil
            )
        }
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
                backgroundBase: RGBA(hex: "#E3F4E9"),
                backgroundTint: .clear,
                hasBorder: true
            )
        case .hcDark:
            return SavedBadgeTokens(
                foreground: RGBA(hex: "#86EFAC"),
                backgroundBase: RGBA(hex: "#213E2D"),
                backgroundTint: .clear,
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
                background: RGBA(hex: "#EAEEF5"),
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
                background: RGBA(hex: "#E2E4EB"),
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
        backgroundTint.alpha > 0 ? backgroundTint.composited(over: backgroundBase) : backgroundBase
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
                backgroundBase: RGBA(hex: "#EAEEF5"),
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
                backgroundBase: RGBA(hex: "#E2E4EB"),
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
    static func islandElapsedInactive(highContrast: Bool) -> RGBA {
        highContrast ? RGBA(hex: "#B8C0CE") : islandElapsedInactive
    }
    static func islandStatusError(highContrast: Bool) -> RGBA {
        highContrast ? RGBA(hex: "#FF9B95") : PhaseIconSpec.errorDark
    }
    static func islandFooterHairline(highContrast: Bool) -> RGBA {
        highContrast ? RGBA(hex: "#8E94A4") : SemanticTokens.islandHairline
    }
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
    static let hcBackingColor = RGBA(hex: "#858A96")
    static func backingColor(highContrast: Bool) -> RGBA {
        highContrast ? hcBackingColor : backingColor
    }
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

/// Readable dimmed palette for blocked ZCode target card (never uses low opacity).
struct ZCodeBlockedCardStyle: Equatable {
    let text: RGBA
    let background: RGBA
    let border: RGBA
    let hasHighContrastBorder: Bool
}

enum ZCodeBlockedCardTokens {
    static let pillLabel = "运行中已阻断"

    static func style(for mode: TPMThemeMode) -> ZCodeBlockedCardStyle {
        switch mode {
        case .standardLight:
            return ZCodeBlockedCardStyle(
                text: RGBA(hex: "#4B5563"),
                background: RGBA(hex: "#EDEEF2"),
                border: RGBA(hex: "#7A8396"),
                hasHighContrastBorder: false
            )
        case .standardDark:
            return ZCodeBlockedCardStyle(
                text: RGBA(hex: "#9CA3AF"),
                background: RGBA(hex: "#1B1D22"),
                border: RGBA(hex: "#6E7687"),
                hasHighContrastBorder: false
            )
        case .hcLight:
            return ZCodeBlockedCardStyle(
                text: RGBA(hex: "#353840"),
                background: RGBA(hex: "#EDEEF3"),
                border: RGBA(hex: "#5E626E"),
                hasHighContrastBorder: true
            )
        case .hcDark:
            return ZCodeBlockedCardStyle(
                text: RGBA(hex: "#CFD6E4"),
                background: RGBA(hex: "#15161B"),
                border: RGBA(hex: "#8E94A4"),
                hasHighContrastBorder: true
            )
        }
    }
}
