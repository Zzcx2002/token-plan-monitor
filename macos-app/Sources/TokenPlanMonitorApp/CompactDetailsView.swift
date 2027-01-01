import AppKit
import SwiftUI

/// `M21` compact details geometry: 480×338pt stale viewport with 3 fully-contained `QuotaBar`s
/// and no inline connect-agent row inside the scroll content.
enum CompactDetailsMetrics {
    static let viewportSize = CGSize(width: 480, height: 338)
    static let horizontalPadding: CGFloat = 16
    static let headerHeight: CGFloat = 52
    static let barHeight: CGFloat = 64
    static let barSpacing: CGFloat = 10
    static let bottomInset: CGFloat = 16
    static let quotaBarCount = 3

    static func quotaBarRects(viewport: CGSize = viewportSize) -> [CGRect] {
        let barWidth = viewport.width - horizontalPadding * 2
        return (0..<quotaBarCount).map { index in
            CGRect(
                x: horizontalPadding,
                y: headerHeight + CGFloat(index) * (barHeight + barSpacing),
                width: barWidth,
                height: barHeight
            )
        }
    }

    static func remainingHeightInViewport(viewport: CGSize = viewportSize) -> CGFloat {
        guard let last = quotaBarRects(viewport: viewport).last else { return 0 }
        return viewport.height - last.maxY - bottomInset
    }

    static func allQuotaBarsContained(viewport: CGSize = viewportSize) -> Bool {
        let viewportRect = CGRect(origin: .zero, size: viewport)
        return quotaBarRects(viewport: viewport).allSatisfy { barRect in
            NSContainsRect(viewportRect, barRect)
        }
    }
}

struct CompactDetailsView: View {
    let snapshot: DashboardSnapshot
    var forceStale: Bool = false
    @TPMTheme private var theme

    private var windows: [QuotaWindowModel] {
        Array(snapshot.quotaWindows().prefix(CompactDetailsMetrics.quotaBarCount))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header
                .frame(height: CompactDetailsMetrics.headerHeight)
                .padding(.horizontal, CompactDetailsMetrics.horizontalPadding)
            VStack(spacing: CompactDetailsMetrics.barSpacing) {
                if windows.isEmpty {
                    VStack(spacing: 6) {
                        Text("—")
                            .font(.system(size: 20, weight: .semibold).monospacedDigit())
                            .foregroundStyle(theme.tokens.sub.color)
                        Text("暂无套餐窗口数据，请在设置中配置账号")
                            .font(.system(size: 12))
                            .foregroundStyle(theme.tokens.sub.color)
                    }
                    .frame(maxWidth: .infinity, minHeight: CompactDetailsMetrics.barHeight * 2)
                } else {
                    ForEach(windows) { window in
                        QuotaBarView(
                            window: window,
                            theme: theme,
                            showResetPending: window.resetPending
                        )
                        .frame(height: CompactDetailsMetrics.barHeight)
                        .background(
                            RoundedRectangle(cornerRadius: 10, style: .continuous)
                                .fill(theme.tokens.card.color)
                        )
                        .overlay(
                            RoundedRectangle(cornerRadius: 10, style: .continuous)
                                .strokeBorder(theme.tokens.cardBorder.color, lineWidth: 1)
                        )
                    }
                }
            }
            .padding(.horizontal, CompactDetailsMetrics.horizontalPadding)
            Spacer(minLength: 0)
        }
        .frame(
            width: CompactDetailsMetrics.viewportSize.width,
            height: CompactDetailsMetrics.viewportSize.height,
            alignment: .topLeading
        )
        .background(theme.tokens.page.color)
        .accessibilityLabel("用量详情紧凑视图")
    }

    private var header: some View {
        HStack(spacing: 8) {
            VStack(alignment: .leading, spacing: 2) {
                Text(snapshot.planName)
                    .font(.system(size: 14, weight: .bold))
                    .foregroundStyle(theme.tokens.text.color)
                    .lineLimit(1)
                Text(snapshot.updatedLineLabel)
                    .font(.system(size: 10.5, weight: .medium).monospacedDigit())
                    .foregroundStyle(theme.tokens.sub.color)
                    .lineLimit(1)
            }
            Spacer(minLength: 4)
            if forceStale || snapshot.isStale || snapshot.offline {
                CacheStatusPill(text: snapshot.cachePillLabel, theme: theme, height: 22, fontSize: 11)
                    .help(snapshot.staleDetail)
            }
            if windows.contains(where: { $0.resetPending }) {
                ResetPendingPill(theme: theme, height: 22, fontSize: 11)
            }
        }
    }
}
