import SwiftUI

/// Solid non-clickable plan summary card extracted from `BentoOverviewViews.swift` (`HIG-41`, `D4-P2-14`).
struct BentoPlanCardView: View {
    let account: AccountSnapshot
    let snapshot: DashboardSnapshot
    let theme: ResolvedTheme
    let palette: SchemeAPalette

    static func singleWindowSummaryNote(for window: QuotaWindowModel) -> String {
        if let proj = TinyProjectionFormatter.projectionNote(for: window) {
            return proj
        }
        let cleanReset = window.resetLabel.trimmingCharacters(in: .whitespacesAndNewlines)
        if cleanReset.isEmpty || cleanReset == "—" {
            return "单窗口余量"
        }
        return cleanReset.contains("重置") ? cleanReset : "周期重置 \(cleanReset)"
    }

    var body: some View {
        SchemeACard(palette: palette, padding: 12) {
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 6) {
                    BrandIconView(id: account.brandId, size: 16, theme: theme, nonCircularDarkSurface: true)
                    Text(account.name)
                        .tpmTextStyle(.t3)
                        .foregroundStyle(palette.text.color)
                        .lineLimit(1)
                    if let tier = PlanTierClassifier.visibleTier(for: account) {
                        PlanTierBadgeView(tier: tier, palette: palette, height: 18, fontSize: 11)
                    }
                    Spacer(minLength: 4)
                    if account.isStale {
                        CacheStatusPill(text: snapshot.cachePillLabel, theme: theme, height: 20, fontSize: 10)
                            .help(account.staleHint ?? snapshot.staleDetail)
                    }
                }
                Rectangle().fill(palette.seam.color).frame(height: palette.isHighContrast ? 1 : 0.5)
                ForEach(Array(account.windows.enumerated()), id: \.element.id) { idx, win in
                    windowRow(win, index: idx)
                }
                if account.windows.count == 1, let only = account.windows.first {
                    let note = Self.singleWindowSummaryNote(for: only)
                    Text("单窗口摘要 · \(note)")
                        .font(.system(size: 10, weight: .medium))
                        .foregroundStyle(palette.muted.color)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(RoundedRectangle(cornerRadius: 6).fill(palette.wellInset.color))
                }
                Spacer(minLength: 0)
                Rectangle().fill(palette.seam.color).frame(height: palette.isHighContrast ? 1 : 0.5)
                Text(account.updatedHint ?? snapshot.updatedLineLabel)
                    .font(.system(size: 10).monospacedDigit())
                    .foregroundStyle(palette.muted.color)
                    .lineLimit(1)
            }
            .frame(maxHeight: .infinity, alignment: .topLeading)
        }
    }

    private func windowRow(_ win: QuotaWindowModel, index: Int) -> some View {
        let barColor = palette.quotaBarColor(
            windowLabel: win.label, windowIndex: index,
            remainingPercent: win.remainingPercent, tone: win.tone, risk: win.risk
        )
        let timeProg = TinyProjectionFormatter.fallbackTimeProgress(for: win)
        return VStack(alignment: .leading, spacing: 3) {
            HStack(spacing: 6) {
                Text(win.label)
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(palette.textSecondary.color)
                    .lineLimit(1)
                Spacer(minLength: 4)
                Text(String(format: "剩余 %.0f%%", max(0, win.remainingPercent)))
                    .font(.system(size: 11, weight: .semibold).monospacedDigit())
                    .foregroundStyle(palette.textSecondary.color)
                if win.resetPending {
                    ResetPendingPill(theme: theme, height: 18, fontSize: 10)
                } else if !win.resetLabel.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && win.resetLabel != "—" {
                    Text(win.resetLabel)
                        .font(.system(size: 10).monospacedDigit())
                        .foregroundStyle(palette.muted.color)
                        .lineLimit(1)
                }
            }
            GeometryReader { geo in
                let fraction = max(0, min(1, win.remainingPercent / 100.0))
                ZStack(alignment: .leading) {
                    RoundedRectangle(cornerRadius: 3).fill(palette.wellInset.color)
                    RoundedRectangle(cornerRadius: 3)
                        .fill(barColor.color)
                        .frame(width: max(2, geo.size.width * CGFloat(fraction)))
                    if let tp = timeProg {
                        Rectangle()
                            .fill(palette.text.color.opacity(0.75))
                            .frame(width: 1.5, height: 8)
                            .offset(x: geo.size.width * CGFloat(tp))
                    }
                }
            }
            .frame(height: 6)
            if let note = TinyProjectionFormatter.projectionNote(for: win) {
                Text(note)
                    .font(.system(size: 10).monospacedDigit())
                    .foregroundStyle(palette.muted.color)
                    .lineLimit(1)
            }
        }
    }
}
