import SwiftUI

enum PlanTierBucket: Equatable {
    case entry
    case standard
    case top
}

/// Port of `tpm-core::providers::plan_tier` plus Gate 0 honesty filtering (`D-60c`).
enum PlanTierClassifier {
    private static let canonicalTokens: [String: String] = [
        "free": "Free", "lite": "Lite", "small": "Small", "go": "Go", "basic": "Basic",
        "plus": "Plus", "essential": "Essential", "standard": "Standard", "medium": "Medium",
        "pro": "Pro", "edu": "Edu",
        "ultra": "Ultra", "max": "Max", "large": "Large",
        "team": "Team", "teams": "Team", "business": "Business", "enterprise": "Enterprise"
    ]

    static func canonicalToken(_ raw: String) -> String? {
        canonicalTokens[raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()]
    }

    static func classify(_ tier: String) -> PlanTierBucket {
        switch tier.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
        case "free", "lite", "small", "go", "basic":
            return .entry
        case "ultra", "max", "large", "team", "teams", "business", "enterprise":
            return .top
        default:
            return .standard
        }
    }

    static func sanitizeOverride(_ raw: String) -> String? {
        let filtered = raw.unicodeScalars.filter { !CharacterSet.controlCharacters.contains($0) }
        let collapsed = String(String.UnicodeScalarView(filtered))
            .split(whereSeparator: { $0.isWhitespace })
            .joined(separator: " ")
        let bounded = String(collapsed.prefix(16))
        if bounded.isEmpty || bounded.contains("_") || bounded.contains("\u{2192}") {
            return nil
        }
        return canonicalToken(bounded) ?? bounded
    }

    /// Gate 0 (`D4-P2-11`): route `volcengine` Coding Plan suppression on `plan_scope` first,
    /// falling back to plan name only when `plan_scope` is absent.
    static func visibleTier(for account: AccountSnapshot) -> String? {
        let tier = (account.planTier ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !tier.isEmpty else { return nil }
        let source = (account.planTierSource ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if source == "user" {
            return sanitizeOverride(tier) ?? tier
        }
        let provider = account.provider.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let scope = (account.planScope ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let isVolcCodingScope: Bool = {
            if !scope.isEmpty {
                return scope == "coding_plan" || scope == "coding_plan_team"
            }
            return (account.planName ?? account.name).lowercased().contains("coding")
        }()
        if provider == "volcengine" && isVolcCodingScope && source == "parsed" {
            return nil
        }
        if provider == "antigravity" && source.isEmpty {
            return nil
        }
        return tier
    }
}

/// Borderless tonal 3-tier plan badge (Main `18pt`, Desktop Card `15pt`; HC adds `1pt` border).
struct PlanTierBadgeView: View {
    let tier: String
    let palette: SchemeAPalette
    var height: CGFloat = 18
    var fontSize: CGFloat = 11

    var body: some View {
        let bucket = PlanTierClassifier.classify(tier)
        let colors = palette.tierColors(for: bucket)
        let pad: CGFloat = fontSize >= 11 ? 7 : 6
        Text(tier)
            .font(.system(size: max(10, fontSize), weight: .medium))
            .foregroundStyle(colors.fg.color)
            .lineLimit(1)
            .padding(.horizontal, pad)
            .frame(height: height)
            .background(
                Capsule(style: .continuous)
                    .fill(colors.bg.color)
            )
            .overlay(
                Capsule(style: .continuous)
                    .strokeBorder(colors.border?.color ?? Color.clear, lineWidth: 1)
            )
    }
}
