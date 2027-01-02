import SwiftUI

/// Exact Wave R12A Scheme A palette table (6 palettes x Light/Dark).
/// Dark presets live in `PalettePresetsDark.swift` to keep every file well under 600 LOC.
/// `DesignTokens.tokens(for: TPMThemeMode)` remains untouched for existing contract tests.
struct SchemeAPalette: Equatable {
    let id: DashboardPaletteKind
    let isDark: Bool
    let surface: RGBA
    let card: RGBA
    let cardElevated: RGBA
    let wellInset: RGBA
    let field: RGBA
    let hudSlotActive: RGBA
    let hover: RGBA
    let border: RGBA
    let seam: RGBA
    let cardOuterBorder: RGBA
    let softTint: RGBA
    let text: RGBA
    let textSecondary: RGBA
    let muted: RGBA
    let accent: RGBA
    let accentActive: RGBA
    let accentStart: RGBA
    let accentLink: RGBA
    let buttonFill: RGBA
    let buttonText: RGBA
    let warning: RGBA
    let warningSurface: RGBA
    let error: RGBA
    let statusOkTint: RGBA
    let statusOkText: RGBA
    let statusWarningTint: RGBA
    let statusWarningDot: RGBA
    let statusWarningText: RGBA
    let statusErrorTint: RGBA
    let statusErrorDot: RGBA
    let statusErrorText: RGBA
    let statusWaitingTint: RGBA
    let statusWaitingDot: RGBA
    let statusWaitingText: RGBA
    let headroomTight: RGBA
    let headroomCritical: RGBA
    let headroomThreshold: RGBA
    let chartColors: [RGBA]
    let heatmapColors: [RGBA]
    let tierBadgeBg: RGBA
    let tierBadgeFg: RGBA
    let tierBadgeBorder: RGBA?

    var isHighContrast: Bool { id == .hc }
    var hcBorder: RGBA? { isHighContrast ? border : nil }

    static func preset(_ id: DashboardPaletteKind, isDark: Bool) -> SchemeAPalette {
        if isDark {
            return darkPreset(id)
        }
        return lightPreset(id)
    }

    static func resolve(selected: DashboardPaletteKind, theme: ResolvedTheme) -> SchemeAPalette {
        let effectiveId: DashboardPaletteKind = (selected == .hc || theme.mode == .hcLight || theme.mode == .hcDark)
            ? .hc
            : selected
        return preset(effectiveId, isDark: theme.isDark)
    }

    /// 3-step monochromatic quota bar color (`Tone-1/2/3` for `5h / 周 / 月`),
    /// with universal amber (`< 30%`) and red (`< 15%`) alerts (no legacy bright green).
    func quotaBarColor(
        windowLabel: String,
        windowIndex: Int,
        remainingPercent: Double,
        tone: String,
        risk: String
    ) -> RGBA {
        if tone.caseInsensitiveCompare("error") == .orderedSame || remainingPercent < 15.0 {
            return headroomCritical
        }
        if tone.caseInsensitiveCompare("warning") == .orderedSame
            || risk == "重置待确认"
            || remainingPercent < 30.0
        {
            return headroomTight
        }
        let lbl = windowLabel.trimmingCharacters(in: .whitespacesAndNewlines)
        if lbl.contains("月") || lbl.contains("30d") || lbl.lowercased().contains("month") {
            return chartColors[2]
        }
        if lbl.contains("周") || lbl.contains("7d") || lbl.lowercased().contains("week") {
            return chartColors[1]
        }
        if lbl.lowercased().contains("5h") || lbl.contains("5小时") || lbl.contains("5 小时") || lbl.lowercased().contains("five") {
            return chartColors[0]
        }
        return chartColors[min(max(0, windowIndex), 2)]
    }

    /// Threshold-aligned alert color matching `bento_overview_hero.rs`.
    func alertColor(remainingPercent: Double?, tone: String) -> RGBA {
        guard let rem = remainingPercent else { return muted }
        if tone.caseInsensitiveCompare("error") == .orderedSame || rem < 15.0 {
            return error
        }
        if tone.caseInsensitiveCompare("warning") == .orderedSame || rem < 30.0 {
            return warning
        }
        return accentLink
    }

    static func lowestRemainingWindow(
        for account: AccountSnapshot
    ) -> (index: Int, window: QuotaWindowModel, remaining: Double)? {
        var best: (index: Int, window: QuotaWindowModel, remaining: Double)?
        for (idx, w) in account.windows.enumerated() {
            let rem = min(100.0, max(0.0, w.remainingPercent))
            if best == nil || rem < best!.remaining {
                best = (idx, w, rem)
            }
        }
        return best
    }

    /// Pulse card reads the minimum remaining window color source (not `windows.first`).
    func pulseAccountColor(for account: AccountSnapshot) -> RGBA {
        guard let lowest = Self.lowestRemainingWindow(for: account) else { return muted }
        return quotaBarColor(
            windowLabel: lowest.window.label,
            windowIndex: lowest.index,
            remainingPercent: lowest.remaining,
            tone: lowest.window.tone,
            risk: lowest.window.risk
        )
    }

    func tierColors(for bucket: PlanTierBucket) -> (bg: RGBA, fg: RGBA, border: RGBA?) {
        switch bucket {
        case .entry:
            return (wellInset, textSecondary, hcBorder)
        case .standard:
            return (tierBadgeBg, tierBadgeFg, tierBadgeBorder)
        case .top:
            return (buttonFill, buttonText, hcBorder)
        }
    }

    static func lightPreset(_ id: DashboardPaletteKind) -> SchemeAPalette {
        switch id {
        case .blue: return blueLight
        case .graphite: return graphiteLight
        case .indigo: return indigoLight
        case .teal: return tealLight
        case .warm: return warmLight
        case .hc: return hcLight
        }
    }

    static let blueLight = SchemeAPalette(
        id: .blue, isDark: false,
        surface: RGBA(hex: "#F2F4F8"), card: RGBA(hex: "#FFFFFF"),
        cardElevated: RGBA(hex: "#FFFFFF"), wellInset: RGBA(hex: "#EAEEF5"),
        field: RGBA(hex: "#F7F9FC"), hudSlotActive: RGBA(hex: "#E8F1FD"),
        hover: RGBA(hex: "#F3F7FE"), border: RGBA(hex: "#DCE0E7"),
        seam: RGBA(r255: 15, g255: 23, b255: 42, alpha: 0.08),
        cardOuterBorder: RGBA(hex: "#DCE0E7"),
        softTint: RGBA(r255: 0, g255: 122, b255: 255, alpha: 28.0 / 255.0),
        text: RGBA(hex: "#0F172A"), textSecondary: RGBA(hex: "#334155"),
        muted: RGBA(hex: "#525D70"),
        accent: RGBA(hex: "#0060D1"), accentActive: RGBA(hex: "#0056BD"),
        accentStart: RGBA(hex: "#0277B5"), accentLink: RGBA(hex: "#0056BD"),
        buttonFill: RGBA(hex: "#005EC9"), buttonText: RGBA(hex: "#FFFFFF"),
        warning: RGBA(hex: "#9A4600"), warningSurface: RGBA(hex: "#FEF3E2"),
        error: RGBA(hex: "#B91C1C"),
        statusOkTint: RGBA(hex: "#E7F6EC"), statusOkText: RGBA(hex: "#166534"),
        statusWarningTint: RGBA(hex: "#FEF3E2"), statusWarningDot: RGBA(hex: "#C76A00"),
        statusWarningText: RGBA(hex: "#9A4600"),
        statusErrorTint: RGBA(hex: "#FDECEC"), statusErrorDot: RGBA(hex: "#C92A39"),
        statusErrorText: RGBA(hex: "#B91C1C"),
        statusWaitingTint: RGBA(hex: "#ECEDEF"), statusWaitingDot: RGBA(hex: "#5E6776"),
        statusWaitingText: RGBA(hex: "#47505E"),
        headroomTight: RGBA(hex: "#C76A00"), headroomCritical: RGBA(hex: "#C92A39"),
        headroomThreshold: RGBA(hex: "#9A4600"),
        chartColors: [RGBA(hex: "#0060D1"), RGBA(hex: "#0277B5"), RGBA(hex: "#3B6EA5"), RGBA(hex: "#516B91"), RGBA(hex: "#6C7E99")],
        heatmapColors: [RGBA(hex: "#E8EBF0"), RGBA(hex: "#CFE4FF"), RGBA(hex: "#8CC0FF"), RGBA(hex: "#3D94F7"), RGBA(hex: "#0055C4")],
        tierBadgeBg: RGBA(hex: "#E8F1FD"), tierBadgeFg: RGBA(hex: "#004DA8"), tierBadgeBorder: nil
    )

    static let graphiteLight = SchemeAPalette(
        id: .graphite, isDark: false,
        surface: RGBA(hex: "#F2F3F6"), card: RGBA(hex: "#FFFFFF"),
        cardElevated: RGBA(hex: "#FFFFFF"), wellInset: RGBA(hex: "#EBEDF2"),
        field: RGBA(hex: "#F5F6F9"), hudSlotActive: RGBA(hex: "#ECEEF3"),
        hover: RGBA(hex: "#F5F6F9"), border: RGBA(hex: "#DADEE4"),
        seam: RGBA(r255: 15, g255: 23, b255: 42, alpha: 0.08),
        cardOuterBorder: RGBA(hex: "#DADEE4"),
        softTint: RGBA(r255: 94, g255: 102, b255: 117, alpha: 31.0 / 255.0),
        text: RGBA(hex: "#14171F"), textSecondary: RGBA(hex: "#303644"),
        muted: RGBA(hex: "#555E6F"),
        accent: RGBA(hex: "#3F4756"), accentActive: RGBA(hex: "#3A4252"),
        accentStart: RGBA(hex: "#5B667A"), accentLink: RGBA(hex: "#3A4252"),
        buttonFill: RGBA(hex: "#3B4252"), buttonText: RGBA(hex: "#FFFFFF"),
        warning: RGBA(hex: "#9A4600"), warningSurface: RGBA(hex: "#FEF3E2"),
        error: RGBA(hex: "#B91C1C"),
        statusOkTint: RGBA(hex: "#E7F6EC"), statusOkText: RGBA(hex: "#166534"),
        statusWarningTint: RGBA(hex: "#FEF3E2"), statusWarningDot: RGBA(hex: "#C76A00"),
        statusWarningText: RGBA(hex: "#9A4600"),
        statusErrorTint: RGBA(hex: "#FDECEC"), statusErrorDot: RGBA(hex: "#C92A39"),
        statusErrorText: RGBA(hex: "#B91C1C"),
        statusWaitingTint: RGBA(hex: "#ECEDEF"), statusWaitingDot: RGBA(hex: "#5E6776"),
        statusWaitingText: RGBA(hex: "#47505E"),
        headroomTight: RGBA(hex: "#C76A00"), headroomCritical: RGBA(hex: "#C92A39"),
        headroomThreshold: RGBA(hex: "#9A4600"),
        chartColors: [RGBA(hex: "#3F4756"), RGBA(hex: "#5B667A"), RGBA(hex: "#6E798D"), RGBA(hex: "#525B6C"), RGBA(hex: "#737D8F")],
        heatmapColors: [RGBA(hex: "#E9EBEF"), RGBA(hex: "#D5D9E2"), RGBA(hex: "#ABB3C2"), RGBA(hex: "#757F92"), RGBA(hex: "#434A57")],
        tierBadgeBg: RGBA(hex: "#ECEEF3"), tierBadgeFg: RGBA(hex: "#2F3645"), tierBadgeBorder: nil
    )

    static let indigoLight = SchemeAPalette(
        id: .indigo, isDark: false,
        surface: RGBA(hex: "#F3F3F9"), card: RGBA(hex: "#FFFFFF"),
        cardElevated: RGBA(hex: "#FFFFFF"), wellInset: RGBA(hex: "#ECECF6"),
        field: RGBA(hex: "#F6F5FE"), hudSlotActive: RGBA(hex: "#EDEDFD"),
        hover: RGBA(hex: "#F6F5FE"), border: RGBA(hex: "#DBDBE8"),
        seam: RGBA(r255: 23, g255: 24, b255: 36, alpha: 0.08),
        cardOuterBorder: RGBA(hex: "#DBDBE8"),
        softTint: RGBA(r255: 88, g255: 86, b255: 214, alpha: 28.0 / 255.0),
        text: RGBA(hex: "#161729"), textSecondary: RGBA(hex: "#323552"),
        muted: RGBA(hex: "#565A78"),
        accent: RGBA(hex: "#4F46E5"), accentActive: RGBA(hex: "#4338CA"),
        accentStart: RGBA(hex: "#6D4AFF"), accentLink: RGBA(hex: "#4338CA"),
        buttonFill: RGBA(hex: "#463FD4"), buttonText: RGBA(hex: "#FFFFFF"),
        warning: RGBA(hex: "#9A4600"), warningSurface: RGBA(hex: "#FEF3E2"),
        error: RGBA(hex: "#B91C1C"),
        statusOkTint: RGBA(hex: "#E7F6EC"), statusOkText: RGBA(hex: "#166534"),
        statusWarningTint: RGBA(hex: "#FEF3E2"), statusWarningDot: RGBA(hex: "#C76A00"),
        statusWarningText: RGBA(hex: "#9A4600"),
        statusErrorTint: RGBA(hex: "#FDECEC"), statusErrorDot: RGBA(hex: "#C92A39"),
        statusErrorText: RGBA(hex: "#B91C1C"),
        statusWaitingTint: RGBA(hex: "#ECEDEF"), statusWaitingDot: RGBA(hex: "#5E6776"),
        statusWaitingText: RGBA(hex: "#47505E"),
        headroomTight: RGBA(hex: "#C76A00"), headroomCritical: RGBA(hex: "#C92A39"),
        headroomThreshold: RGBA(hex: "#9A4600"),
        chartColors: [RGBA(hex: "#4F46E5"), RGBA(hex: "#6D4AFF"), RGBA(hex: "#6366B8"), RGBA(hex: "#6A5CA8"), RGBA(hex: "#757899")],
        heatmapColors: [RGBA(hex: "#ECECF4"), RGBA(hex: "#D6D5FB"), RGBA(hex: "#ABA8F7"), RGBA(hex: "#7471E3"), RGBA(hex: "#4642B8")],
        tierBadgeBg: RGBA(hex: "#EDEDFD"), tierBadgeFg: RGBA(hex: "#3F36B8"), tierBadgeBorder: nil
    )

    static let tealLight = SchemeAPalette(
        id: .teal, isDark: false,
        surface: RGBA(hex: "#F0F5F4"), card: RGBA(hex: "#FFFFFF"),
        cardElevated: RGBA(hex: "#FFFFFF"), wellInset: RGBA(hex: "#E7F0EE"),
        field: RGBA(hex: "#F2FAF8"), hudSlotActive: RGBA(hex: "#E4F5F2"),
        hover: RGBA(hex: "#F2FAF8"), border: RGBA(hex: "#D5E0DD"),
        seam: RGBA(r255: 21, g255: 29, b255: 28, alpha: 0.08),
        cardOuterBorder: RGBA(hex: "#D5E0DD"),
        softTint: RGBA(r255: 13, g255: 148, b255: 136, alpha: 28.0 / 255.0),
        text: RGBA(hex: "#131F1E"), textSecondary: RGBA(hex: "#2A403D"),
        muted: RGBA(hex: "#4A6360"),
        accent: RGBA(hex: "#0B7A70"), accentActive: RGBA(hex: "#0A665E"),
        accentStart: RGBA(hex: "#0E7490"), accentLink: RGBA(hex: "#0A665E"),
        buttonFill: RGBA(hex: "#0B6E65"), buttonText: RGBA(hex: "#FFFFFF"),
        warning: RGBA(hex: "#9A4600"), warningSurface: RGBA(hex: "#FEF3E2"),
        error: RGBA(hex: "#B91C1C"),
        statusOkTint: RGBA(hex: "#E7F6EC"), statusOkText: RGBA(hex: "#166534"),
        statusWarningTint: RGBA(hex: "#FEF3E2"), statusWarningDot: RGBA(hex: "#C76A00"),
        statusWarningText: RGBA(hex: "#9A4600"),
        statusErrorTint: RGBA(hex: "#FDECEC"), statusErrorDot: RGBA(hex: "#C92A39"),
        statusErrorText: RGBA(hex: "#B91C1C"),
        statusWaitingTint: RGBA(hex: "#ECEDEF"), statusWaitingDot: RGBA(hex: "#5E6776"),
        statusWaitingText: RGBA(hex: "#47505E"),
        headroomTight: RGBA(hex: "#C76A00"), headroomCritical: RGBA(hex: "#C92A39"),
        headroomThreshold: RGBA(hex: "#9A4600"),
        chartColors: [RGBA(hex: "#0B7A70"), RGBA(hex: "#0E7490"), RGBA(hex: "#2B7A5B"), RGBA(hex: "#3D7570"), RGBA(hex: "#5E7D79")],
        heatmapColors: [RGBA(hex: "#E6EFED"), RGBA(hex: "#CCFBF1"), RGBA(hex: "#5EEAD4"), RGBA(hex: "#14B8A6"), RGBA(hex: "#0B6E65")],
        tierBadgeBg: RGBA(hex: "#E4F5F2"), tierBadgeFg: RGBA(hex: "#085E56"), tierBadgeBorder: nil
    )

    static let warmLight = SchemeAPalette(
        id: .warm, isDark: false,
        surface: RGBA(hex: "#F5F1EA"), card: RGBA(hex: "#FCFBF8"),
        cardElevated: RGBA(hex: "#FCFBF8"), wellInset: RGBA(hex: "#EFE9DF"),
        field: RGBA(hex: "#F7F3EB"), hudSlotActive: RGBA(hex: "#E7F1EC"),
        hover: RGBA(hex: "#F7F3EB"), border: RGBA(hex: "#DFD8CC"),
        seam: RGBA(r255: 31, g255: 27, b255: 22, alpha: 0.08),
        cardOuterBorder: RGBA(hex: "#DFD8CC"),
        softTint: RGBA(r255: 46, g255: 111, b255: 94, alpha: 31.0 / 255.0),
        text: RGBA(hex: "#1E1A15"), textSecondary: RGBA(hex: "#3D352B"),
        muted: RGBA(hex: "#5E5447"),
        accent: RGBA(hex: "#246653"), accentActive: RGBA(hex: "#1F5747"),
        accentStart: RGBA(hex: "#686D2E"), accentLink: RGBA(hex: "#1F5747"),
        buttonFill: RGBA(hex: "#215A4A"), buttonText: RGBA(hex: "#FFFFFF"),
        warning: RGBA(hex: "#8F4200"), warningSurface: RGBA(hex: "#FBF0DF"),
        error: RGBA(hex: "#AB1D2B"),
        statusOkTint: RGBA(hex: "#E7F6EC"), statusOkText: RGBA(hex: "#166534"),
        statusWarningTint: RGBA(hex: "#FBF0DF"), statusWarningDot: RGBA(hex: "#B85E00"),
        statusWarningText: RGBA(hex: "#8F4200"),
        statusErrorTint: RGBA(hex: "#FCEAEA"), statusErrorDot: RGBA(hex: "#C22736"),
        statusErrorText: RGBA(hex: "#AB1D2B"),
        statusWaitingTint: RGBA(hex: "#ECEDEF"), statusWaitingDot: RGBA(hex: "#5E6776"),
        statusWaitingText: RGBA(hex: "#47505E"),
        headroomTight: RGBA(hex: "#B85E00"), headroomCritical: RGBA(hex: "#C22736"),
        headroomThreshold: RGBA(hex: "#8F4200"),
        chartColors: [RGBA(hex: "#246653"), RGBA(hex: "#686D2E"), RGBA(hex: "#8C5E2A"), RGBA(hex: "#55755B"), RGBA(hex: "#7D7262")],
        heatmapColors: [RGBA(hex: "#ECE6DC"), RGBA(hex: "#CEE3DC"), RGBA(hex: "#8CC0B0"), RGBA(hex: "#468976"), RGBA(hex: "#225548")],
        tierBadgeBg: RGBA(hex: "#E7F1EC"), tierBadgeFg: RGBA(hex: "#1C5242"), tierBadgeBorder: nil
    )

    static let hcLight = SchemeAPalette(
        id: .hc, isDark: false,
        surface: RGBA(hex: "#EAEAF0"), card: RGBA(hex: "#FFFFFF"),
        cardElevated: RGBA(hex: "#FFFFFF"), wellInset: RGBA(hex: "#E2E4EB"),
        field: RGBA(hex: "#E2E4EB"), hudSlotActive: RGBA(hex: "#E3ECFC"),
        hover: RGBA(hex: "#E4ECFA"), border: RGBA(hex: "#5E626E"),
        seam: RGBA(hex: "#5E626E"), cardOuterBorder: RGBA(hex: "#5E626E"),
        softTint: RGBA(r255: 8, g255: 62, b255: 160, alpha: 36.0 / 255.0),
        text: RGBA(hex: "#000000"), textSecondary: RGBA(hex: "#11141B"),
        muted: RGBA(hex: "#353840"),
        accent: RGBA(hex: "#083EA0"), accentActive: RGBA(hex: "#063282"),
        accentStart: RGBA(hex: "#005B78"), accentLink: RGBA(hex: "#083EA0"),
        buttonFill: RGBA(hex: "#083EA0"), buttonText: RGBA(hex: "#FFFFFF"),
        warning: RGBA(hex: "#783500"), warningSurface: RGBA(hex: "#FEF1DC"),
        error: RGBA(hex: "#8C101E"),
        statusOkTint: RGBA(hex: "#E6F5EC"), statusOkText: RGBA(hex: "#0E5422"),
        statusWarningTint: RGBA(hex: "#FEF1DC"), statusWarningDot: RGBA(hex: "#8C4300"),
        statusWarningText: RGBA(hex: "#783500"),
        statusErrorTint: RGBA(hex: "#FDE8EA"), statusErrorDot: RGBA(hex: "#A61B29"),
        statusErrorText: RGBA(hex: "#8C101E"),
        statusWaitingTint: RGBA(hex: "#E7E7E8"), statusWaitingDot: RGBA(hex: "#353840"),
        statusWaitingText: RGBA(hex: "#2B2E36"),
        headroomTight: RGBA(hex: "#8C4300"), headroomCritical: RGBA(hex: "#A61B29"),
        headroomThreshold: RGBA(hex: "#783500"),
        chartColors: [RGBA(hex: "#083EA0"), RGBA(hex: "#005B78"), RGBA(hex: "#364156"), RGBA(hex: "#29497A"), RGBA(hex: "#485060")],
        heatmapColors: [RGBA(hex: "#E2E4EB"), RGBA(hex: "#BFD7FF"), RGBA(hex: "#6AA3FF"), RGBA(hex: "#1E6EF4"), RGBA(hex: "#083EA0")],
        tierBadgeBg: RGBA(hex: "#E3ECFC"), tierBadgeFg: RGBA(hex: "#063282"), tierBadgeBorder: RGBA(hex: "#5E626E")
    )
}

extension DashboardPaletteKind {
    var displayName: String {
        switch self {
        case .blue: return "深海蓝"
        case .graphite: return "石墨灰"
        case .indigo: return "靛青紫"
        case .teal: return "青碧"
        case .warm: return "暖羊皮纸"
        case .hc: return "高对比 (AAA)"
        }
    }
}

private struct TPMPaletteIdKey: EnvironmentKey {
    static let defaultValue: DashboardPaletteKind = .blue
}

extension EnvironmentValues {
    var tpmPaletteId: DashboardPaletteKind {
        get { self[TPMPaletteIdKey.self] }
        set { self[TPMPaletteIdKey.self] = newValue }
    }
}

/// 5-step SF Pro optical type scale (`>= 10pt` floor across all CJK labels).
enum TPMTypeScale: CaseIterable, Equatable {
    case t1, t2, t3, t4, t5

    static let minFontSize: CGFloat = 10

    var size: CGFloat {
        switch self {
        case .t1: return 30
        case .t2: return 22
        case .t3: return 14
        case .t4: return 12
        case .t5: return 11
        }
    }

    var weight: Font.Weight {
        switch self {
        case .t1: return .bold
        case .t2, .t3: return .semibold
        case .t4: return .regular
        case .t5: return .medium
        }
    }

    var tracking: CGFloat {
        switch self {
        case .t1: return -0.66
        case .t2: return -0.33
        case .t3: return -0.11
        case .t4: return 0
        case .t5: return 0.13
        }
    }

    var usesMonospacedDigit: Bool {
        self == .t1 || self == .t2
    }

    var font: Font {
        let base = Font.system(size: size, weight: weight)
        return usesMonospacedDigit ? base.monospacedDigit() : base
    }
}

extension View {
    func tpmTextStyle(_ scale: TPMTypeScale) -> some View {
        self.font(scale.font).tracking(scale.tracking)
    }
}
