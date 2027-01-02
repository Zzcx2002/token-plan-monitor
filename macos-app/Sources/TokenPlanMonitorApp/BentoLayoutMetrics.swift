import Foundation
import SwiftUI

/// Responsive Dashboard v2 Bento breakpoints and `Tiny-Projection` helpers.
enum BentoLayoutMetrics {
    static let minContentWidth: CGFloat = 580
    static let ultrawide3ColMinWidth: CGFloat = 1120
    static let twoColMinWidth: CGFloat = 700
    static let ultrawideCardMaxWidth: CGFloat = 460
    static let attribution9ColMinWidth: CGFloat = 800
    static let trendShareSplitMinWidth: CGFloat = 780
    static let settingsHookupMaxWidth: CGFloat = 880
    static let gridGap: CGFloat = 12
    static let collapsedRailWidth: CGFloat = 56
    static let heroCardHeight: CGFloat = 206

    static func canUseBento(density: DashboardDensityKind, contentWidth: CGFloat) -> Bool {
        density == .bento && contentWidth >= minContentWidth
    }

    static func heroColumns(contentWidth: CGFloat) -> Int {
        contentWidth >= twoColMinWidth ? 2 : 1
    }

    /// 3-col at `>= 1120pt` with `>= 3` plan cards, 2-col at `700..1119pt`, 1-col below `700pt`.
    static func planGridColumns(contentWidth: CGFloat, planCount: Int) -> Int {
        if contentWidth >= ultrawide3ColMinWidth && planCount >= 3 {
            return 3
        }
        if contentWidth >= twoColMinWidth {
            return 2
        }
        return 1
    }

    static func planCardWidth(contentWidth: CGFloat, planCount: Int, gap: CGFloat = gridGap) -> CGFloat {
        let cols = planGridColumns(contentWidth: contentWidth, planCount: planCount)
        if cols == 3 {
            return min(ultrawideCardMaxWidth, max(120, (contentWidth - gap * 2) / 3))
        }
        if cols == 2 {
            return max(120, (contentWidth - gap) / 2)
        }
        return max(120, contentWidth)
    }

    /// `>= 800pt` -> 9-column attribution table; `< 800pt` -> 6-column table.
    static func attributionColumnCount(contentWidth: CGFloat) -> Int {
        contentWidth >= attribution9ColMinWidth ? 9 : 6
    }

    static func usesCollapsedRail(contentWidth: CGFloat) -> Bool {
        contentWidth < twoColMinWidth
    }
}

/// Thread-safe deterministic clock override used exclusively by preview exporters (`D1-P1-07`).
enum PreviewDeterministicClock {
    private final class State: @unchecked Sendable {
        let lock = NSLock()
        var fixedDate: Date?
        var fixedTimeZone: TimeZone?
        var fixedCalendar: Calendar?
    }

    private static let state = State()

    static let defaultFixedDate = Date(timeIntervalSince1970: 1_798_594_200) // 2026-12-30T09:30:00+08:00
    static let defaultFixedTimeZone = TimeZone(secondsFromGMT: 8 * 3_600) ?? TimeZone(secondsFromGMT: 0)!

    static func withFixedClock<T>(
        date: Date = defaultFixedDate,
        timeZone: TimeZone = defaultFixedTimeZone,
        _ body: () throws -> T
    ) rethrows -> T {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = timeZone
        state.lock.lock()
        let prevDate = state.fixedDate
        let prevTZ = state.fixedTimeZone
        let prevCal = state.fixedCalendar
        state.fixedDate = date
        state.fixedTimeZone = timeZone
        state.fixedCalendar = cal
        state.lock.unlock()
        defer {
            state.lock.lock()
            state.fixedDate = prevDate
            state.fixedTimeZone = prevTZ
            state.fixedCalendar = prevCal
            state.lock.unlock()
        }
        return try body()
    }

    static func currentDate() -> Date {
        state.lock.lock()
        defer { state.lock.unlock() }
        return state.fixedDate ?? Date()
    }

    static func currentTimeZone() -> TimeZone {
        state.lock.lock()
        defer { state.lock.unlock() }
        return state.fixedTimeZone ?? TimeZone.current
    }

    static func currentCalendar() -> Calendar {
        state.lock.lock()
        defer { state.lock.unlock() }
        return state.fixedCalendar ?? Calendar.current
    }

    static func iso8601String() -> String {
        let fmt = ISO8601DateFormatter()
        fmt.timeZone = currentTimeZone()
        return fmt.string(from: currentDate())
    }
}

/// Port of `bento_overview_hero_right.rs` & `bento_plan_card.rs` projection formatting.
enum TinyProjectionFormatter {
    static let fiveHourSecs = 18_000.0
    static let weeklySecs = 604_800.0
    static let monthlySecs = 2_592_000.0

    static func resetCountdownSeconds(_ raw: String) -> Int? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty || trimmed == "—" { return nil }
        if trimmed == "即将重置" { return 0 }
        if trimmed == "重置待确认" || trimmed.contains("待确认") { return nil }
        let body = trimmed.hasSuffix("后重置")
            ? String(trimmed.dropLast(3)).trimmingCharacters(in: .whitespaces)
            : trimmed
        var total = 0
        var num = 0
        var hasDigit = false
        var units = 0
        let chars = Array(body)
        var i = 0
        while i < chars.count {
            let ch = chars[i]
            if let d = ch.wholeNumberValue, ch.isASCII {
                num = min(Int.max / 20, num * 10 + d)
                hasDigit = true
                i += 1
                continue
            }
            if ch.isWhitespace || ch == "<" {
                i += 1
                continue
            }
            guard hasDigit else { return nil }
            let mult: Int?
            switch ch {
            case "d", "D", "天":
                mult = 86_400
            case "h", "H", "时":
                mult = 3_600
            case "小" where i + 1 < chars.count && chars[i + 1] == "时":
                mult = 3_600
                i += 1
            case "分" where i + 1 < chars.count && chars[i + 1] == "钟":
                mult = 60
                i += 1
            case "m", "M", "分":
                mult = 60
            case "s", "S", "秒":
                mult = 1
            default:
                mult = nil
            }
            guard let m = mult else { return nil }
            total = total + num * m
            num = 0
            hasDigit = false
            units += 1
            i += 1
        }
        return (units > 0 && !hasDigit) ? total : nil
    }

    static func fallbackTimeProgress(for window: QuotaWindowModel) -> Double? {
        if let tp = window.timeProgress, tp.isFinite {
            return min(1.0, max(0.0, tp))
        }
        guard let remSecs = resetCountdownSeconds(window.resetLabel), remSecs > 0 else { return nil }
        let label = window.label.trimmingCharacters(in: .whitespacesAndNewlines)
        let duration: Double?
        if label.contains("月") || label.contains("30d") {
            duration = monthlySecs
        } else if label.contains("周") || label.contains("7d") {
            duration = weeklySecs
        } else if label.lowercased().contains("5h") || label.contains("5小时") || label.contains("5 小时") {
            duration = fiveHourSecs
        } else {
            duration = nil
        }
        guard let dur = duration, Double(remSecs) <= dur else { return nil }
        return min(1.0, max(0.0, (dur - Double(remSecs)) / dur))
    }

    static func formatETA(seconds: UInt64) -> String {
        if seconds < 60 { return "不足1m" }
        if seconds < 3_600 { return "\(seconds / 60)m" }
        if seconds < 86_400 {
            let h = seconds / 3_600
            let m = (seconds % 3_600) / 60
            return m > 0 ? "\(h)h\(m)m" : "\(h)h"
        }
        let d = seconds / 86_400
        let h = (seconds % 86_400) / 3_600
        return h > 0 ? "\(d)d\(h)h" : "\(d)d"
    }

    static func projectionNote(for window: QuotaWindowModel) -> String? {
        var parts: [String] = []
        if let used = window.used, let quota = window.quota,
           used.isFinite, quota.isFinite, quota > 0
        {
            parts.append(String(format: "%.0f/%.0f", used, quota))
        }
        if let rate = window.burnRatePctPerHour, rate.isFinite, rate > 0 {
            if let eta = window.etaSeconds {
                parts.append(String(format: "%.1f%%/h · 预计 %@", rate, formatETA(seconds: eta)))
            } else {
                parts.append(String(format: "%.1f%%/h", rate))
            }
        }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    static func dayPaceFraction(now: Date? = nil, calendar: Calendar? = nil) -> Double {
        let resolvedNow = now ?? PreviewDeterministicClock.currentDate()
        let resolvedCal = calendar ?? PreviewDeterministicClock.currentCalendar()
        let comps = resolvedCal.dateComponents([.hour, .minute, .second], from: resolvedNow)
        let elapsed = (comps.hour ?? 0) * 3_600 + (comps.minute ?? 0) * 60 + (comps.second ?? 0)
        return min(1.0, max(0.0, Double(elapsed) / 86_400.0))
    }

    static func shortestResetLabel(accounts: [AccountSnapshot], fallback: String) -> String {
        func isValid(_ s: String) -> Bool {
            !s.isEmpty && s != "—" && s != "重置待确认" && !s.contains("待确认")
        }
        var best: (Int, String)?
        let allLabels = accounts.flatMap { $0.windows.map { $0.resetLabel.trimmingCharacters(in: .whitespaces) } }
            + [fallback.trimmingCharacters(in: .whitespaces)]
        for label in allLabels where isValid(label) {
            let key = resetCountdownSeconds(label) ?? Int.max
            if best == nil || key < best!.0 {
                best = (key, label)
            }
        }
        return best?.1 ?? ""
    }
}

/// Shared solid L1 card backed by `SchemeAPalette` (never Liquid Glass).
struct SchemeACard<Content: View>: View {
    let palette: SchemeAPalette
    var padding: CGFloat = 14
    var cornerRadius: CGFloat = 12
    var fillHeight: Bool = false
    @ViewBuilder let content: () -> Content

    var body: some View {
        content()
            .padding(padding)
            .frame(maxWidth: .infinity, maxHeight: fillHeight ? .infinity : nil, alignment: fillHeight ? .topLeading : .leading)
            .background(
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .fill(palette.card.color)
            )
            .overlay(
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .strokeBorder(palette.cardOuterBorder.color, lineWidth: 1)
            )
    }
}
