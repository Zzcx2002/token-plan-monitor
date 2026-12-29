import AppKit
import SwiftUI

enum DesktopCardMetrics {
    static let width: CGFloat = 384
    static let height: CGFloat = 168
    static let outerCornerRadius: CGFloat = 14
    static let innerCornerRadius: CGFloat = 10
    static let outerInset: CGFloat = 4
}

/// Non-activating borderless panel for the desktop card (Liquid Glass outer chrome).
final class DesktopCardPanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

struct DesktopCardView: View {
    let snapshot: MockSnapshot
    @TPMTheme private var theme

    var body: some View {
        FloatingPanelChrome(
            kind: .hud,
            cornerRadius: DesktopCardMetrics.outerCornerRadius,
            theme: theme
        ) {
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 6) {
                    BrandIconView(id: "orca", size: 16, theme: theme)
                    Text("Token Plan Monitor")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(theme.tokens.text.color)
                    Spacer(minLength: 4)
                    if snapshot.offline {
                        OfflinePill(theme: theme)
                    }
                }
                HStack(spacing: 8) {
                    ForEach(TokenCategory.allCases) { category in
                        hudSlot(category)
                    }
                }
            }
            .padding(10)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .background(
                RoundedRectangle(cornerRadius: DesktopCardMetrics.innerCornerRadius, style: .continuous)
                    .fill(theme.tokens.card.color)
            )
            .overlay(
                RoundedRectangle(cornerRadius: DesktopCardMetrics.innerCornerRadius, style: .continuous)
                    .strokeBorder(theme.tokens.cardBorder.color, lineWidth: 1)
            )
            .padding(DesktopCardMetrics.outerInset)
        }
        .frame(width: DesktopCardMetrics.width, height: DesktopCardMetrics.height)
    }

    private func hudSlot(_ category: TokenCategory) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(category.title)
                .font(.system(size: 10, weight: .medium))
                .foregroundStyle(theme.tokens.sub.color)
            Text(TokenFormat.compact(category.value(in: snapshot.tokens)))
                .font(.system(size: 13, weight: .bold).monospacedDigit())
                .foregroundStyle(theme.tokens.text.color)
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 7)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .fill(theme.tokens.hudSlot.color)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .strokeBorder(theme.tokens.wellBorder.color, lineWidth: 1)
        )
    }
}

@MainActor
final class DesktopCardController: NSWindowController {
    init(snapshot: MockSnapshot) {
        let size = CGSize(width: DesktopCardMetrics.width, height: DesktopCardMetrics.height)
        let frame = CGRect(origin: CGPoint(x: 120, y: 120), size: size)
        let panel = DesktopCardPanel(
            contentRect: frame,
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.hidesOnDeactivate = false
        panel.becomesKeyOnlyIfNeeded = true
        panel.isFloatingPanel = true
        panel.level = .floating
        panel.collectionBehavior = [.stationary, .canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
        let appearance = NSApp.effectiveAppearance
        let isDark = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
        let resolved = ResolvedTheme.resolve(
            colorScheme: isDark ? .dark : .light,
            increaseContrast: NSWorkspace.shared.accessibilityDisplayShouldIncreaseContrast,
            reduceTransparency: NSWorkspace.shared.accessibilityDisplayShouldReduceTransparency,
            reduceMotion: NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
        )
        let overrides = TPMEnvironmentOverrides(
            mode: resolved.mode,
            reduceTransparency: resolved.reduceTransparency,
            reduceMotion: resolved.reduceMotion
        )
        let host = NSHostingView(
            rootView: DesktopCardView(snapshot: snapshot)
                .environment(\.tpmOverrides, overrides)
        )
        host.frame = CGRect(origin: .zero, size: size)
        panel.contentView = host
        super.init(window: panel)
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) is not supported")
    }
}
