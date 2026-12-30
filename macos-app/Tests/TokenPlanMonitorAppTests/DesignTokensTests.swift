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
        #expect(dark.rtFill == RGBA(hex: "#18191D"))
        #expect(dark.text == RGBA(hex: "#F2F4F8"))
        #expect(dark.sub == RGBA(hex: "#9BA3B4"))
        #expect(dark.link == RGBA(hex: "#70BEFF"))
        #expect(dark.buttonFill == RGBA(hex: "#60A5FA"))
        #expect(dark.buttonText == RGBA(hex: "#11141B"))

        let hcLight = DesignTokens.tokens(for: .hcLight)
        #expect(hcLight.page == RGBA(hex: "#EBEBF0"))
        #expect(hcLight.card == RGBA(hex: "#FFFFFF"))
        #expect(hcLight.cardBorder == RGBA(r255: 0, g255: 0, b255: 0, alpha: 0.45))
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
        #expect(hcDark.cardBorder == RGBA(r255: 255, g255: 255, b255: 255, alpha: 0.42))
        #expect(hcDark.well == RGBA(hex: "#121317"))
        #expect(hcDark.wellBorder == RGBA(hex: "#9BA3B4"))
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
        #expect(abs(dark.hudSlot.contrastRatio(against: dark.rtFill) - 1.25) < 0.005)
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
