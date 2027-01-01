import Testing
@testable import TokenPlanMonitorApp

@Suite struct DesignTokensTests {
    @Test func exactFourModeSolidTokens() {
        let light = DesignTokens.tokens(for: .standardLight)
        #expect(light.page == RGBA(hex: "#F2F2F5"))
        #expect(light.card == RGBA(hex: "#FFFFFF"))
        #expect(light.cardBorder == RGBA(r255: 15, g255: 23, b255: 42, alpha: 0.08))
        #expect(light.well == RGBA(hex: "#F5F6F9"))
        #expect(light.wellBorder == RGBA(hex: "#757D8F"))
        #expect(light.rtFill == RGBA(hex: "#ECEEF2"))
        #expect(light.text == RGBA(hex: "#171A21"))
        #expect(light.sub == RGBA(hex: "#5A6272"))
        #expect(light.link == RGBA(hex: "#0055C4"))
        #expect(light.buttonFill == RGBA(hex: "#0055C4"))
        #expect(light.buttonText == RGBA(hex: "#FFFFFF"))
        #expect(light.accentNonText == RGBA(hex: "#007AFF"))

        let dark = DesignTokens.tokens(for: .standardDark)
        #expect(dark.page == RGBA(hex: "#1C1C1E"))
        #expect(dark.card == RGBA(hex: "#25262B"))
        #expect(dark.cardBorder == RGBA(r255: 255, g255: 255, b255: 255, alpha: 0.09))
        #expect(dark.well == RGBA(hex: "#181A20"))
        #expect(dark.wellBorder == RGBA(hex: "#6F7788"))
        #expect(dark.hudSlot == RGBA(hex: "#1A1D24"))
        #expect(dark.rtFill == RGBA(hex: "#18191D"))
        #expect(dark.text == RGBA(hex: "#F2F4F8"))
        #expect(dark.sub == RGBA(hex: "#9BA3B4"))
        #expect(dark.link == RGBA(hex: "#70BEFF"))
        #expect(dark.buttonFill == RGBA(hex: "#60A5FA"))
        #expect(dark.buttonText == RGBA(hex: "#11141B"))

        let hcLight = DesignTokens.tokens(for: .hcLight)
        #expect(hcLight.page == RGBA(hex: "#EBEBF0"))
        #expect(hcLight.card == RGBA(hex: "#FFFFFF"))
        #expect(hcLight.cardBorder == RGBA(hex: "#5E626E"))
        #expect(hcLight.well == RGBA(hex: "#F0F1F5"))
        #expect(hcLight.wellBorder == RGBA(hex: "#353840"))
        #expect(hcLight.rtFill == RGBA(hex: "#E0E0E6"))
        #expect(hcLight.text == RGBA(hex: "#000000"))
        #expect(hcLight.sub == RGBA(hex: "#353840"))
        #expect(hcLight.link == RGBA(hex: "#083EA0"))
        #expect(hcLight.buttonFill == RGBA(hex: "#083EA0"))
        #expect(hcLight.buttonText == RGBA(hex: "#FFFFFF"))

        let hcDark = DesignTokens.tokens(for: .hcDark)
        #expect(hcDark.page == RGBA(hex: "#141416"))
        #expect(hcDark.card == RGBA(hex: "#1E1F24"))
        #expect(hcDark.cardBorder == RGBA(hex: "#8E94A4"))
        #expect(hcDark.well == RGBA(hex: "#121317"))
        #expect(hcDark.wellBorder == RGBA(hex: "#9BA3B4"))
        #expect(hcDark.hudSlot == RGBA(hex: "#15161B"))
        #expect(hcDark.rtFill == RGBA(hex: "#0E0E10"))
        #expect(hcDark.text == RGBA(hex: "#FFFFFF"))
        #expect(hcDark.sub == RGBA(hex: "#CBD2DF"))
        #expect(hcDark.link == RGBA(hex: "#8CD0FF"))
        #expect(hcDark.buttonFill == RGBA(hex: "#78C8FF"))
        #expect(hcDark.buttonText == RGBA(hex: "#000000"))
    }

    @Test func luminanceHierarchyWellAndPageBelowCardInAllFourModes() {
        for mode in TPMThemeMode.allCases {
            let tokens = DesignTokens.tokens(for: mode)
            let lPage = tokens.page.relativeLuminance()
            let lCard = tokens.card.relativeLuminance()
            let lWell = tokens.well.relativeLuminance()
            #expect(lWell < lCard, "\(mode) well < card")
            #expect(lPage < lCard, "\(mode) page < card")
        }
    }

    @Test func textContrastMeetsAAInAllFourModes() {
        let light = DesignTokens.tokens(for: .standardLight)
        let dark = DesignTokens.tokens(for: .standardDark)
        let hcLight = DesignTokens.tokens(for: .hcLight)
        let hcDark = DesignTokens.tokens(for: .hcDark)
        #expect(abs(light.hudSlot.contrastRatio(against: light.rtFill) - 1.12) < 0.005)
        #expect(dark.hudSlot.relativeLuminance() < dark.card.relativeLuminance())
        #expect(hcDark.hudSlot.relativeLuminance() < hcDark.card.relativeLuminance())
        #expect(hcLight.hudSlot.alpha == 1.0)
        #expect(hcDark.hudSlot.alpha == 1.0)
        for mode in TPMThemeMode.allCases {
            let tokens = DesignTokens.tokens(for: mode)
            #expect(tokens.text.contrastRatio(against: tokens.card) >= 4.5, "\(mode) text/card")
            #expect(tokens.text.contrastRatio(against: tokens.well) >= 4.5, "\(mode) text/well")
            #expect(tokens.hudSlot.alpha == 1.0, "\(mode) hudSlot opaque")
            #expect(tokens.text.contrastRatio(against: tokens.hudSlot) >= 4.5, "\(mode) hud text")
            #expect(tokens.link.contrastRatio(against: tokens.card) >= 4.5, "\(mode) link/card")
            #expect(tokens.buttonText.contrastRatio(against: tokens.buttonFill) >= 4.5, "\(mode) button")
        }
    }

    @Test func constantSemanticTokens() {
        #expect(SemanticTokens.islandShell == RGBA(hex: "#14161B"))
        #expect(SemanticTokens.islandShell.alpha == 1.0)
        #expect(SemanticTokens.islandText == RGBA(hex: "#F8FAFC"))
        #expect(SemanticTokens.islandSub == RGBA(hex: "#B4BAC6"))
        #expect(SemanticTokens.botBadgeLight.foreground == RGBA(hex: "#0D5C56"))
        #expect(SemanticTokens.botBadgeLight.effectiveBackground == RGBA(hex: "#E0F2F1"))
        #expect(!SemanticTokens.botBadgeLight.hasBorder)
        #expect(SemanticTokens.botBadgeDark.foreground == RGBA(hex: "#67E8F9"))
        #expect(SemanticTokens.botBadgeDark.effectiveBackground == RGBA(hex: "#153438"))
        #expect(SemanticTokens.botBadgeIsland == SemanticTokens.botBadgeDark)
        #expect(!SemanticTokens.botBadgeIsland.hasBorder)

        let offLight = SemanticTokens.offlinePillLight
        #expect(offLight.foreground == RGBA(hex: "#92400E"))
        #expect(offLight.backgroundBase == RGBA(hex: "#FFFFFF"))
        #expect(offLight.backgroundTint == RGBA(r255: 217, g255: 119, b255: 6, alpha: 0.12))
        let offDark = SemanticTokens.offlinePillDark
        #expect(offDark.foreground == RGBA(hex: "#FFBE63"))
        #expect(offDark.backgroundBase == RGBA(hex: "#25262B"))
        #expect(offDark.backgroundTint == RGBA(r255: 255, g255: 159, b255: 10, alpha: 0.16))

        #expect(SemanticTokens.openclawDarkBacking == RGBA(r255: 255, g255: 255, b255: 255, alpha: 0.35))
        #expect(abs(SemanticTokens.openclawDarkBacking.alpha - 0.35) < 1e-9)
    }

    @Test func reduceTransparencySolidFillsAndResolver() {
        #expect(ResolvedTheme.fixed(.standardLight, reduceTransparency: true).tokens.rtFill == RGBA(hex: "#ECEEF2"))
        #expect(ResolvedTheme.fixed(.standardDark, reduceTransparency: true).tokens.rtFill == RGBA(hex: "#18191D"))
        #expect(ResolvedTheme.fixed(.hcLight, reduceTransparency: true).tokens.rtFill == RGBA(hex: "#E0E0E6"))
        #expect(ResolvedTheme.fixed(.hcDark, reduceTransparency: true).tokens.rtFill == RGBA(hex: "#0E0E10"))

        let darkTheme = ResolvedTheme.fixed(.standardDark, reduceTransparency: true, reduceMotion: true)
        #expect(darkTheme.isDark)
        #expect(darkTheme.reduceTransparency)
        #expect(darkTheme.reduceMotion)
    }
}

extension DesignTokensTests {
    @Test func d51SavedBadgeTokensAndRatios() {
        let light = VaultUXTokens.savedBadge(for: .standardLight)
        #expect(light.foreground == RGBA(hex: "#166534"))
        #expect(light.backgroundBase == RGBA(hex: "#FFFFFF"))
        #expect(light.backgroundTint == RGBA(r255: 22, g255: 163, b255: 74, alpha: 0.12))
        #expect(!light.hasBorder)
        #expect(abs(light.foreground.contrastRatio(against: light.effectiveBackground) - 6.24) < 0.05)

        let dark = VaultUXTokens.savedBadge(for: .standardDark)
        #expect(dark.foreground == RGBA(hex: "#6EE79C"))
        #expect(dark.backgroundBase == RGBA(hex: "#25262B"))
        #expect(dark.backgroundTint == RGBA(r255: 48, g255: 209, b255: 88, alpha: 0.16))
        #expect(!dark.hasBorder)
        #expect(abs(dark.foreground.contrastRatio(against: dark.effectiveBackground) - 7.16) < 0.05)

        let hcLight = VaultUXTokens.savedBadge(for: .hcLight)
        #expect(hcLight.foreground == RGBA(hex: "#0D4F26"))
        #expect(hcLight.backgroundBase == RGBA(hex: "#E3F4E9"))
        #expect(hcLight.hasBorder)
        #expect(hcLight.foreground.contrastRatio(against: hcLight.effectiveBackground) >= 7.0)

        let hcDark = VaultUXTokens.savedBadge(for: .hcDark)
        #expect(hcDark.foreground == RGBA(hex: "#86EFAC"))
        #expect(hcDark.backgroundBase == RGBA(hex: "#213E2D"))
        #expect(hcDark.hasBorder)
        #expect(hcDark.foreground.contrastRatio(against: hcDark.effectiveBackground) >= 7.0)
        #expect(VaultUXTokens.savedBadgeHeight == 22)
        #expect(VaultUXTokens.savedSuffixMinWidth == 180)
    }

    @Test func d51ClearConfirmAndRevealTokensRatios() {
        let light = VaultUXTokens.clearConfirm(for: .standardLight)
        #expect(light.text == RGBA(hex: "#B91C1C"))
        #expect(light.textBackgroundTint == RGBA(r255: 220, g255: 38, b255: 38, alpha: 0.08))
        #expect(light.primaryButtonBackground == RGBA(hex: "#C81E2B"))
        #expect(light.primaryButtonText == RGBA(hex: "#FFFFFF"))
        #expect(abs(light.text.contrastRatio(against: light.effectiveBackground) - 5.72) < 0.05)
        #expect(abs(light.primaryButtonText.contrastRatio(against: light.primaryButtonBackground) - 5.71) < 0.05)

        let dark = VaultUXTokens.clearConfirm(for: .standardDark)
        #expect(dark.text == RGBA(hex: "#FCA5A5"))
        #expect(dark.primaryButtonBackground == RGBA(hex: "#FF6961"))
        #expect(dark.primaryButtonText == RGBA(hex: "#11141B"))
        #expect(abs(dark.text.contrastRatio(against: dark.effectiveBackground) - 6.85) < 0.05)
        #expect(abs(dark.primaryButtonText.contrastRatio(against: dark.primaryButtonBackground) - 6.53) < 0.05)

        let hcLight = VaultUXTokens.clearConfirm(for: .hcLight)
        #expect(hcLight.text == RGBA(hex: "#7F1D1D"))
        #expect(hcLight.primaryButtonBackground == RGBA(hex: "#991B1B"))
        #expect(abs(hcLight.text.contrastRatio(against: hcLight.effectiveBackground) - 8.58) < 0.05)
        #expect(abs(hcLight.primaryButtonText.contrastRatio(against: hcLight.primaryButtonBackground) - 8.31) < 0.05)

        let hcDark = VaultUXTokens.clearConfirm(for: .hcDark)
        #expect(hcDark.text == RGBA(hex: "#FECACA"))
        #expect(hcDark.primaryButtonBackground == RGBA(hex: "#FF8A80"))
        #expect(hcDark.primaryButtonText == RGBA(hex: "#000000"))
        #expect(abs(hcDark.text.contrastRatio(against: hcDark.effectiveBackground) - 9.25) < 0.05)
        #expect(abs(hcDark.primaryButtonText.contrastRatio(against: hcDark.primaryButtonBackground) - 9.20) < 0.05)

        let revealLight = VaultUXTokens.revealToggle(for: .standardLight)
        #expect(revealLight.text == RGBA(hex: "#0055C4"))
        #expect(revealLight.background == RGBA(hex: "#F5F6F9"))
        let revealDark = VaultUXTokens.revealToggle(for: .standardDark)
        #expect(revealDark.text == RGBA(hex: "#70BEFF"))
        #expect(revealDark.background == RGBA(hex: "#181A20"))
        let revealHCLight = VaultUXTokens.revealToggle(for: .hcLight)
        #expect(revealHCLight.text == RGBA(hex: "#083EA0"))
        #expect(revealHCLight.background == RGBA(hex: "#F0F1F5"))
        let revealHCDark = VaultUXTokens.revealToggle(for: .hcDark)
        #expect(revealHCDark.text == RGBA(hex: "#8CD0FF"))
        #expect(revealHCDark.background == RGBA(hex: "#121317"))
        #expect(VaultUXTokens.revealSlotWidth == 30)
    }

    @Test func r10cCacheAndAmberPillTokensRatios() {
        let light = R10CTokens.cachePill(for: .standardLight)
        #expect(light.foreground == RGBA(hex: "#474D59"))
        #expect(light.backgroundBase == RGBA(hex: "#F5F6F9"))
        #expect(abs(light.foreground.contrastRatio(against: light.effectiveBackground) - 7.86) < 0.05)
        let dark = R10CTokens.cachePill(for: .standardDark)
        #expect(dark.foreground == RGBA(hex: "#B4BAC6"))
        #expect(dark.backgroundBase == RGBA(hex: "#181A20"))
        #expect(abs(dark.foreground.contrastRatio(against: dark.effectiveBackground) - 8.93) < 0.05)
        let hcLight = R10CTokens.cachePill(for: .hcLight)
        #expect(hcLight.foreground == RGBA(hex: "#353840"))
        #expect(hcLight.backgroundBase == RGBA(hex: "#F0F1F5"))
        #expect(abs(hcLight.foreground.contrastRatio(against: hcLight.effectiveBackground) - 10.39) < 0.05)
        let hcDark = R10CTokens.cachePill(for: .hcDark)
        #expect(hcDark.foreground == RGBA(hex: "#CBD2DF"))
        #expect(hcDark.backgroundBase == RGBA(hex: "#121317"))
        #expect(abs(hcDark.foreground.contrastRatio(against: hcDark.effectiveBackground) - 12.22) < 0.05)

        let amberLight = R10CTokens.resetPendingPill(for: .standardLight)
        #expect(amberLight.foreground == RGBA(hex: "#92400E"))
        #expect(amberLight.backgroundTint == RGBA(r255: 217, g255: 119, b255: 6, alpha: 0.12))
        #expect(!amberLight.hasBorder)
        #expect(abs(amberLight.foreground.contrastRatio(against: amberLight.effectiveBackground) - 6.24) < 0.05)
        let amberDark = R10CTokens.resetPendingPill(for: .standardDark)
        #expect(amberDark.foreground == RGBA(hex: "#FFBE63"))
        #expect(amberDark.backgroundTint == RGBA(r255: 255, g255: 159, b255: 10, alpha: 0.16))
        #expect(abs(amberDark.foreground.contrastRatio(against: amberDark.effectiveBackground) - 6.75) < 0.05)
        let amberHCLight = R10CTokens.resetPendingPill(for: .hcLight)
        #expect(amberHCLight.foreground == RGBA(hex: "#6B2D05"))
        #expect(amberHCLight.hasBorder)
        #expect(abs(amberHCLight.foreground.contrastRatio(against: amberHCLight.effectiveBackground) - 9.23) < 0.05)
        let amberHCDark = R10CTokens.resetPendingPill(for: .hcDark)
        #expect(amberHCDark.foreground == RGBA(hex: "#FFD28A"))
        #expect(amberHCDark.backgroundBase == RGBA(hex: "#1E1F24"))
        #expect(amberHCDark.hasBorder)
        #expect(abs(amberHCDark.foreground.contrastRatio(against: amberHCDark.effectiveBackground) - 8.19) < 0.05)
        #expect(R10CTokens.mainCachePillHeight == 22)
        #expect(R10CTokens.mainResetPillHeight == 22)
        #expect(R10CTokens.desktopResetPillHeight == 18)
        #expect(R10CTokens.desktopCacheFontSize == 10.5)
        #expect(R10CTokens.updatedLabelFontSize == 11)
        #expect(R10CTokens.cacheLabel == "缓存")
        #expect(R10CTokens.resetPendingLabel == "重置待确认")
    }

    @Test func r10dAndOpenclawBackingTokens() {
        #expect(R10DTokens.parentRowBackground == RGBA(hex: "#1D2028"))
        #expect(R10DTokens.nestedRowBackground == RGBA(hex: "#1A1D24"))
        #expect(R10DTokens.islandRoleBadgeForeground == RGBA(hex: "#CBD5E1"))
        #expect(R10DTokens.islandRoleBadgeBackground == RGBA(hex: "#252A36"))
        #expect(R10DTokens.islandBotForeground == RGBA(hex: "#67E8F9"))
        #expect(R10DTokens.islandBotBackground == RGBA(hex: "#153438"))
        #expect(R10DTokens.islandElapsedInactive == RGBA(hex: "#8891A4"))
        #expect(R10DTokens.islandTokenWellBackground == RGBA(hex: "#0E1015"))
        #expect(R10DTokens.islandTokenWellText == RGBA(hex: "#D5D9E2"))
        #expect(R10DTokens.inactiveDash == "\u{2014}")
        #expect(R10DTokens.overviewRoleBadgeLightForeground == RGBA(hex: "#334155"))
        #expect(R10DTokens.overviewRoleBadgeDarkForeground == RGBA(hex: "#CBD5E1"))

        #expect(OpenClawBackingTokens.iconScale == 0.80)
        #expect(OpenClawBackingTokens.minDiameter == 20)
        #expect(OpenClawBackingTokens.maxDiameter == 24)
        #expect(OpenClawBackingTokens.backingColor == RGBA(r255: 255, g255: 255, b255: 255, alpha: 0.35))
        for hexSurface in ["#25262B", "#1E1F24", "#14161B"] {
            let ratio = OpenClawBackingTokens.backingContrast(over: RGBA(hex: hexSurface))
            #expect(ratio >= 3.0, "M0 MEDIUM-1 backing contrast on \(hexSurface): \(ratio)")
        }
    }
}
