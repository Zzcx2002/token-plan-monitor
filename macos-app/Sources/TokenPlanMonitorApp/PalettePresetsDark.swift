import SwiftUI

extension SchemeAPalette {
    static func darkPreset(_ id: DashboardPaletteKind) -> SchemeAPalette {
        switch id {
        case .blue: return blueDark
        case .graphite: return graphiteDark
        case .indigo: return indigoDark
        case .teal: return tealDark
        case .warm: return warmDark
        case .hc: return hcDark
        }
    }

    static let blueDark = SchemeAPalette(
        id: .blue, isDark: true,
        surface: RGBA(hex: "#181A1F"), card: RGBA(hex: "#22252C"),
        cardElevated: RGBA(hex: "#2A2E38"), wellInset: RGBA(hex: "#1A1D24"),
        field: RGBA(hex: "#1A1D24"), hudSlotActive: RGBA(hex: "#1C314D"),
        hover: RGBA(hex: "#282E3A"), border: RGBA(hex: "#2B2D34"),
        seam: RGBA(r255: 255, g255: 255, b255: 255, alpha: 0.09),
        cardOuterBorder: RGBA(hex: "#2B2D34"),
        softTint: RGBA(r255: 96, g255: 165, b255: 250, alpha: 41.0 / 255.0),
        text: RGBA(hex: "#F8FAFC"), textSecondary: RGBA(hex: "#DCE3EE"),
        muted: RGBA(hex: "#ABB6C9"),
        accent: RGBA(hex: "#5AA8FF"), accentActive: RGBA(hex: "#4D9EFF"),
        accentStart: RGBA(hex: "#38BDF8"), accentLink: RGBA(hex: "#7CC0FF"),
        buttonFill: RGBA(hex: "#4D9EFF"), buttonText: RGBA(hex: "#0B1220"),
        warning: RGBA(hex: "#FFC46B"), warningSurface: RGBA(hex: "#382A18"),
        error: RGBA(hex: "#FF9AA2"),
        statusOkTint: RGBA(hex: "#153226"), statusOkText: RGBA(hex: "#6EE79C"),
        statusWarningTint: RGBA(hex: "#382A18"), statusWarningDot: RGBA(hex: "#F59E0B"),
        statusWarningText: RGBA(hex: "#FFC46B"),
        statusErrorTint: RGBA(hex: "#3D2024"), statusErrorDot: RGBA(hex: "#F87171"),
        statusErrorText: RGBA(hex: "#FF9AA2"),
        statusWaitingTint: RGBA(hex: "#393B42"), statusWaitingDot: RGBA(hex: "#A3ACBC"),
        statusWaitingText: RGBA(hex: "#B8C0CE"),
        headroomTight: RGBA(hex: "#F59E0B"), headroomCritical: RGBA(hex: "#F87171"),
        headroomThreshold: RGBA(hex: "#FFC46B"),
        chartColors: [RGBA(hex: "#5AA8FF"), RGBA(hex: "#38BDF8"), RGBA(hex: "#8FB8F6"), RGBA(hex: "#7FA0CE"), RGBA(hex: "#94A3B8")],
        heatmapColors: [RGBA(hex: "#2E313A"), RGBA(hex: "#1E3A5F"), RGBA(hex: "#2563EB"), RGBA(hex: "#60A5FA"), RGBA(hex: "#93C5FD")],
        tierBadgeBg: RGBA(hex: "#1C314D"), tierBadgeFg: RGBA(hex: "#93C5FD"), tierBadgeBorder: nil
    )

    static let graphiteDark = SchemeAPalette(
        id: .graphite, isDark: true,
        surface: RGBA(hex: "#18191C"), card: RGBA(hex: "#23252A"),
        cardElevated: RGBA(hex: "#2C2F36"), wellInset: RGBA(hex: "#1B1D22"),
        field: RGBA(hex: "#1B1D22"), hudSlotActive: RGBA(hex: "#2E323D"),
        hover: RGBA(hex: "#2C2F36"), border: RGBA(hex: "#2B2D34"),
        seam: RGBA(r255: 255, g255: 255, b255: 255, alpha: 0.09),
        cardOuterBorder: RGBA(hex: "#2B2D34"),
        softTint: RGBA(r255: 155, g255: 163, b255: 180, alpha: 41.0 / 255.0),
        text: RGBA(hex: "#F4F6FA"), textSecondary: RGBA(hex: "#D9DEE8"),
        muted: RGBA(hex: "#ACB4C4"),
        accent: RGBA(hex: "#C2C9D6"), accentActive: RGBA(hex: "#CBD2DF"),
        accentStart: RGBA(hex: "#97A1B5"), accentLink: RGBA(hex: "#CBD2DF"),
        buttonFill: RGBA(hex: "#B8C0CF"), buttonText: RGBA(hex: "#11141B"),
        warning: RGBA(hex: "#FFC46B"), warningSurface: RGBA(hex: "#382A18"),
        error: RGBA(hex: "#FF9AA2"),
        statusOkTint: RGBA(hex: "#153226"), statusOkText: RGBA(hex: "#6EE79C"),
        statusWarningTint: RGBA(hex: "#382A18"), statusWarningDot: RGBA(hex: "#F59E0B"),
        statusWarningText: RGBA(hex: "#FFC46B"),
        statusErrorTint: RGBA(hex: "#3D2024"), statusErrorDot: RGBA(hex: "#F87171"),
        statusErrorText: RGBA(hex: "#FF9AA2"),
        statusWaitingTint: RGBA(hex: "#393B42"), statusWaitingDot: RGBA(hex: "#A3ACBC"),
        statusWaitingText: RGBA(hex: "#B8C0CE"),
        headroomTight: RGBA(hex: "#F59E0B"), headroomCritical: RGBA(hex: "#F87171"),
        headroomThreshold: RGBA(hex: "#FFC46B"),
        chartColors: [RGBA(hex: "#C2C9D6"), RGBA(hex: "#97A1B5"), RGBA(hex: "#7D8AA1"), RGBA(hex: "#8A93A6"), RGBA(hex: "#737C8F")],
        heatmapColors: [RGBA(hex: "#2E313A"), RGBA(hex: "#3E434E"), RGBA(hex: "#636B7C"), RGBA(hex: "#9BA3B4"), RGBA(hex: "#D3D8E2")],
        tierBadgeBg: RGBA(hex: "#2E323D"), tierBadgeFg: RGBA(hex: "#DCE2EE"), tierBadgeBorder: nil
    )

    static let indigoDark = SchemeAPalette(
        id: .indigo, isDark: true,
        surface: RGBA(hex: "#171822"), card: RGBA(hex: "#222432"),
        cardElevated: RGBA(hex: "#2B2E42"), wellInset: RGBA(hex: "#1A1C28"),
        field: RGBA(hex: "#1A1C28"), hudSlotActive: RGBA(hex: "#292C4A"),
        hover: RGBA(hex: "#2B2E42"), border: RGBA(hex: "#2C2E3C"),
        seam: RGBA(r255: 255, g255: 255, b255: 255, alpha: 0.09),
        cardOuterBorder: RGBA(hex: "#2C2E3C"),
        softTint: RGBA(r255: 129, g255: 140, b255: 248, alpha: 46.0 / 255.0),
        text: RGBA(hex: "#F5F6FC"), textSecondary: RGBA(hex: "#D6DAF0"),
        muted: RGBA(hex: "#A8AECA"),
        accent: RGBA(hex: "#8B95FF"), accentActive: RGBA(hex: "#8A94FF"),
        accentStart: RGBA(hex: "#A78BFA"), accentLink: RGBA(hex: "#B2BAFF"),
        buttonFill: RGBA(hex: "#8A94FF"), buttonText: RGBA(hex: "#111324"),
        warning: RGBA(hex: "#FFC46B"), warningSurface: RGBA(hex: "#382A18"),
        error: RGBA(hex: "#FF9AA2"),
        statusOkTint: RGBA(hex: "#153226"), statusOkText: RGBA(hex: "#6EE79C"),
        statusWarningTint: RGBA(hex: "#382A18"), statusWarningDot: RGBA(hex: "#F59E0B"),
        statusWarningText: RGBA(hex: "#FFC46B"),
        statusErrorTint: RGBA(hex: "#3D2024"), statusErrorDot: RGBA(hex: "#F87171"),
        statusErrorText: RGBA(hex: "#FF9AA2"),
        statusWaitingTint: RGBA(hex: "#393B42"), statusWaitingDot: RGBA(hex: "#A3ACBC"),
        statusWaitingText: RGBA(hex: "#B8C0CE"),
        headroomTight: RGBA(hex: "#F59E0B"), headroomCritical: RGBA(hex: "#F87171"),
        headroomThreshold: RGBA(hex: "#FFC46B"),
        chartColors: [RGBA(hex: "#8B95FF"), RGBA(hex: "#A78BFA"), RGBA(hex: "#7699E8"), RGBA(hex: "#9E8CE8"), RGBA(hex: "#8C93B8")],
        heatmapColors: [RGBA(hex: "#2E3040"), RGBA(hex: "#3730A3"), RGBA(hex: "#4F46E5"), RGBA(hex: "#818CF8"), RGBA(hex: "#C7D2FE")],
        tierBadgeBg: RGBA(hex: "#292C4A"), tierBadgeFg: RGBA(hex: "#C7CEFF"), tierBadgeBorder: nil
    )

    static let tealDark = SchemeAPalette(
        id: .teal, isDark: true,
        surface: RGBA(hex: "#161C1C"), card: RGBA(hex: "#202929"),
        cardElevated: RGBA(hex: "#273434"), wellInset: RGBA(hex: "#182020"),
        field: RGBA(hex: "#182020"), hudSlotActive: RGBA(hex: "#183634"),
        hover: RGBA(hex: "#273434"), border: RGBA(hex: "#273332"),
        seam: RGBA(r255: 255, g255: 255, b255: 255, alpha: 0.09),
        cardOuterBorder: RGBA(hex: "#273332"),
        softTint: RGBA(r255: 45, g255: 212, b255: 191, alpha: 41.0 / 255.0),
        text: RGBA(hex: "#F1F8F7"), textSecondary: RGBA(hex: "#CFE2DF"),
        muted: RGBA(hex: "#A0B9B5"),
        accent: RGBA(hex: "#2DD4BF"), accentActive: RGBA(hex: "#34D8C3"),
        accentStart: RGBA(hex: "#38BDF8"), accentLink: RGBA(hex: "#6EEBD9"),
        buttonFill: RGBA(hex: "#34D8C3"), buttonText: RGBA(hex: "#0B1716"),
        warning: RGBA(hex: "#FFC46B"), warningSurface: RGBA(hex: "#382A18"),
        error: RGBA(hex: "#FF9AA2"),
        statusOkTint: RGBA(hex: "#153226"), statusOkText: RGBA(hex: "#6EE79C"),
        statusWarningTint: RGBA(hex: "#382A18"), statusWarningDot: RGBA(hex: "#F59E0B"),
        statusWarningText: RGBA(hex: "#FFC46B"),
        statusErrorTint: RGBA(hex: "#3D2024"), statusErrorDot: RGBA(hex: "#F87171"),
        statusErrorText: RGBA(hex: "#FF9AA2"),
        statusWaitingTint: RGBA(hex: "#393B42"), statusWaitingDot: RGBA(hex: "#A3ACBC"),
        statusWaitingText: RGBA(hex: "#B8C0CE"),
        headroomTight: RGBA(hex: "#F59E0B"), headroomCritical: RGBA(hex: "#F87171"),
        headroomThreshold: RGBA(hex: "#FFC46B"),
        chartColors: [RGBA(hex: "#2DD4BF"), RGBA(hex: "#38BDF8"), RGBA(hex: "#5EE2A0"), RGBA(hex: "#6EC4BC"), RGBA(hex: "#82ACA7")],
        heatmapColors: [RGBA(hex: "#283434"), RGBA(hex: "#115E59"), RGBA(hex: "#0D9488"), RGBA(hex: "#2DD4BF"), RGBA(hex: "#99F6E4")],
        tierBadgeBg: RGBA(hex: "#183634"), tierBadgeFg: RGBA(hex: "#7CF0DF"), tierBadgeBorder: nil
    )

    static let warmDark = SchemeAPalette(
        id: .warm, isDark: true,
        surface: RGBA(hex: "#1A1816"), card: RGBA(hex: "#25221E"),
        cardElevated: RGBA(hex: "#2F2A25"), wellInset: RGBA(hex: "#1D1A17"),
        field: RGBA(hex: "#1D1A17"), hudSlotActive: RGBA(hex: "#213830"),
        hover: RGBA(hex: "#2F2A25"), border: RGBA(hex: "#332F2A"),
        seam: RGBA(r255: 255, g255: 255, b255: 255, alpha: 0.09),
        cardOuterBorder: RGBA(hex: "#332F2A"),
        softTint: RGBA(r255: 88, g255: 184, b255: 156, alpha: 43.0 / 255.0),
        text: RGBA(hex: "#F7F3EC"), textSecondary: RGBA(hex: "#DFD7CC"),
        muted: RGBA(hex: "#B7AEA2"),
        accent: RGBA(hex: "#5CC4A5"), accentActive: RGBA(hex: "#62C7A9"),
        accentStart: RGBA(hex: "#B8C468"), accentLink: RGBA(hex: "#88DFC4"),
        buttonFill: RGBA(hex: "#62C7A9"), buttonText: RGBA(hex: "#121411"),
        warning: RGBA(hex: "#FFC46B"), warningSurface: RGBA(hex: "#382A18"),
        error: RGBA(hex: "#FF9AA2"),
        statusOkTint: RGBA(hex: "#153226"), statusOkText: RGBA(hex: "#6EE79C"),
        statusWarningTint: RGBA(hex: "#382A18"), statusWarningDot: RGBA(hex: "#F59E0B"),
        statusWarningText: RGBA(hex: "#FFC46B"),
        statusErrorTint: RGBA(hex: "#3D2024"), statusErrorDot: RGBA(hex: "#F87171"),
        statusErrorText: RGBA(hex: "#FF9AA2"),
        statusWaitingTint: RGBA(hex: "#393B42"), statusWaitingDot: RGBA(hex: "#A3ACBC"),
        statusWaitingText: RGBA(hex: "#B8C0CE"),
        headroomTight: RGBA(hex: "#F59E0B"), headroomCritical: RGBA(hex: "#F87171"),
        headroomThreshold: RGBA(hex: "#FFC46B"),
        chartColors: [RGBA(hex: "#5CC4A5"), RGBA(hex: "#B8C468"), RGBA(hex: "#DFAD68"), RGBA(hex: "#8BBF9A"), RGBA(hex: "#B4A592")],
        heatmapColors: [RGBA(hex: "#2E2A26"), RGBA(hex: "#214A3E"), RGBA(hex: "#2E6F5E"), RGBA(hex: "#58B89C"), RGBA(hex: "#9BE0CB")],
        tierBadgeBg: RGBA(hex: "#213830"), tierBadgeFg: RGBA(hex: "#8DE2C8"), tierBadgeBorder: nil
    )

    static let hcDark = SchemeAPalette(
        id: .hc, isDark: true,
        surface: RGBA(hex: "#121316"), card: RGBA(hex: "#1D1E24"),
        cardElevated: RGBA(hex: "#252A36"), wellInset: RGBA(hex: "#15161B"),
        field: RGBA(hex: "#15161B"), hudSlotActive: RGBA(hex: "#162C47"),
        hover: RGBA(hex: "#252A36"), border: RGBA(hex: "#8E94A4"),
        seam: RGBA(hex: "#8E94A4"), cardOuterBorder: RGBA(hex: "#8E94A4"),
        softTint: RGBA(r255: 120, g255: 200, b255: 255, alpha: 56.0 / 255.0),
        text: RGBA(hex: "#FFFFFF"), textSecondary: RGBA(hex: "#ECF0F7"),
        muted: RGBA(hex: "#CFD6E4"),
        accent: RGBA(hex: "#7CC9FF"), accentActive: RGBA(hex: "#94D4FF"),
        accentStart: RGBA(hex: "#5CE1F5"), accentLink: RGBA(hex: "#94D4FF"),
        buttonFill: RGBA(hex: "#7CC9FF"), buttonText: RGBA(hex: "#000000"),
        warning: RGBA(hex: "#FFE08A"), warningSurface: RGBA(hex: "#3A2910"),
        error: RGBA(hex: "#FFA8AF"),
        statusOkTint: RGBA(hex: "#163022"), statusOkText: RGBA(hex: "#7EEFA6"),
        statusWarningTint: RGBA(hex: "#3A2910"), statusWarningDot: RGBA(hex: "#FFD166"),
        statusWarningText: RGBA(hex: "#FFE08A"),
        statusErrorTint: RGBA(hex: "#3E1A1F"), statusErrorDot: RGBA(hex: "#FF8A93"),
        statusErrorText: RGBA(hex: "#FFA8AF"),
        statusWaitingTint: RGBA(hex: "#3D3F46"), statusWaitingDot: RGBA(hex: "#CBD2DF"),
        statusWaitingText: RGBA(hex: "#DCE2EE"),
        headroomTight: RGBA(hex: "#FFD166"), headroomCritical: RGBA(hex: "#FF8A93"),
        headroomThreshold: RGBA(hex: "#FFE08A"),
        chartColors: [RGBA(hex: "#7CC9FF"), RGBA(hex: "#5CE1F5"), RGBA(hex: "#A6C4FF"), RGBA(hex: "#90B4F0"), RGBA(hex: "#B8C3D6")],
        heatmapColors: [RGBA(hex: "#282A33"), RGBA(hex: "#1A4D8A"), RGBA(hex: "#2B7DE9"), RGBA(hex: "#5CB8FF"), RGBA(hex: "#A8DBFF")],
        tierBadgeBg: RGBA(hex: "#162C47"), tierBadgeFg: RGBA(hex: "#A8DCFF"), tierBadgeBorder: RGBA(hex: "#8E94A4")
    )
}
