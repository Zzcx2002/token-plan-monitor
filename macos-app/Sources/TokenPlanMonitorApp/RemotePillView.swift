import SwiftUI

struct RemotePillColors: Equatable {
    let foreground: RGBA
    let background: RGBA
    let border: RGBA?

    static func forMain(isDark: Bool, isHC: Bool) -> RemotePillColors {
        switch (isDark, isHC) {
        case (false, false):
            return RemotePillColors(foreground: RGBA(hex: "#3F36B8"), background: RGBA(hex: "#EDEDFD"), border: nil)
        case (true, false):
            return RemotePillColors(foreground: RGBA(hex: "#C7CEFF"), background: RGBA(hex: "#292C4A"), border: nil)
        case (false, true):
            return RemotePillColors(foreground: RGBA(hex: "#2B228F"), background: RGBA(hex: "#EDEDFD"), border: RGBA(hex: "#5E626E"))
        case (true, true):
            return RemotePillColors(foreground: RGBA(hex: "#D8DEFF"), background: RGBA(hex: "#272B4A"), border: RGBA(hex: "#8E94A4"))
        }
    }

    static func forIslandShell() -> RemotePillColors {
        RemotePillColors(foreground: RGBA(hex: "#C7CEFF"), background: RGBA(hex: "#242847"), border: nil)
    }

    static func forIslandRowOrCard(isDark: Bool, isHC: Bool) -> RemotePillColors {
        if isDark {
            return RemotePillColors(
                foreground: RGBA(hex: isHC ? "#D8DEFF" : "#C7CEFF"),
                background: RGBA(hex: "#272B4A"),
                border: isHC ? RGBA(hex: "#8E94A4") : nil
            )
        }
        return forMain(isDark: false, isHC: isHC)
    }
}

enum RemotePillMetrics {
    static let label = "远程"
    static let mainWidth: CGFloat = 35
    static let mainHeight: CGFloat = 16
    static let surfaceWidth: CGFloat = 34
    static let surfaceHeight: CGFloat = 15
    static let fontSize: CGFloat = 10

    static func normalizedHost(_ raw: String?) -> String? {
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines),
              !trimmed.isEmpty
        else { return nil }
        return trimmed
    }

    /// Strict full-width colon (`U+FF1A`): `远程主机：<server_name>`.
    static func tooltipLine(host: String) -> String {
        "远程主机\u{FF1A}\(host)"
    }
}

/// Uniform pure-Chinese indigo `远程` capsule pill shared by Main Window, Island, and Desktop Card.
struct RemotePillView: View {
    let host: String
    let isDark: Bool
    let isHighContrast: Bool
    var compactSurface: Bool = false
    @Environment(\.tpmPreviewTooltipHost) private var previewTooltipHost

    var body: some View {
        let colors = compactSurface
            ? RemotePillColors.forIslandRowOrCard(isDark: isDark, isHC: isHighContrast)
            : RemotePillColors.forMain(isDark: isDark, isHC: isHighContrast)
        let width = compactSurface ? RemotePillMetrics.surfaceWidth : RemotePillMetrics.mainWidth
        let height = compactSurface ? RemotePillMetrics.surfaceHeight : RemotePillMetrics.mainHeight
        let tip = RemotePillMetrics.tooltipLine(host: host)
        Text(RemotePillMetrics.label)
            .font(.system(size: RemotePillMetrics.fontSize, weight: .semibold))
            .foregroundStyle(colors.foreground.color)
            .lineLimit(1)
            .frame(width: width, height: height)
            .background(
                Capsule(style: .continuous)
                    .fill(colors.background.color)
            )
            .overlay(
                Capsule(style: .continuous)
                    .strokeBorder(colors.border?.color ?? Color.clear, lineWidth: 1)
            )
            .overlay(alignment: .topLeading) {
                if previewTooltipHost == host {
                    Text(tip)
                        .font(.system(size: 10, weight: .medium))
                        .foregroundStyle(RGBA(hex: "#F2F4F8").color)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 4)
                        .background(
                            RoundedRectangle(cornerRadius: 6, style: .continuous)
                                .fill(RGBA(hex: "#1D1F26").color)
                        )
                        .overlay(
                            RoundedRectangle(cornerRadius: 6, style: .continuous)
                                .strokeBorder(RGBA(hex: "#4A4E5C").color, lineWidth: 1)
                        )
                        .shadow(color: .black.opacity(0.32), radius: 4, x: 0, y: 2)
                        .fixedSize()
                        .offset(x: 12, y: -26)
                }
            }
            .zIndex(previewTooltipHost == host ? 20 : 0)
            .help(tip)
            .accessibilityLabel(tip)
    }
}
