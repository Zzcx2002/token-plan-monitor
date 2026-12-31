import Foundation

enum IslandTitleSurface: Equatable {
    case collapsed
    case expanded
}

/// Shared dynamic brand-prefix stripping for `macOS 灵动岛` and Desktop Card chips.
/// Port of `rust/crates/tpm-win/src/surfaces/island_title.rs`.
enum IslandTitleFormatter {
    static func cleanTitle(_ raw: String) -> String {
        let replaced = raw
            .replacingOccurrences(of: "_", with: " ")
            .split(whereSeparator: { $0.isWhitespace })
            .joined(separator: " ")
        if replaced.caseInsensitiveCompare("waiting rate limit") == .orderedSame {
            return "触发限流，等待重试"
        }
        return replaced
    }

    static func hasBrandIconPNG(brandId: String) -> Bool {
        let trimmed = brandId.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if trimmed.isEmpty || trimmed.hasPrefix("custom:") {
            return false
        }
        let canon = BrandAssetRegistry.canonicalID(trimmed)
        return BrandAssetRegistry.baseIDs.contains(canon)
    }

    private static func pushUnique(_ out: inout [String], _ candidate: String) {
        let t = candidate.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return }
        if !out.contains(where: { $0.caseInsensitiveCompare(t) == .orderedSame }) {
            out.append(t)
        }
    }

    static func dynamicBrandPrefixes(brandId: String) -> [String] {
        let lower = brandId.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let canon = BrandAssetRegistry.canonicalID(lower)
        var out: [String] = []
        for entry in AgentCatalogRegistry.allEntries {
            if entry.agentId.lowercased() == lower
                || entry.brandIcon.lowercased() == canon
                || entry.agentId.lowercased() == canon
            {
                pushUnique(&out, entry.label)
                pushUnique(&out, entry.shortLabel)
            }
        }
        pushUnique(&out, ProviderDisplay.localizedName(lower))
        if canon == "claude_code" { pushUnique(&out, "Claude Code"); pushUnique(&out, "Claude") }
        if canon == "qwen" { pushUnique(&out, "Qwen Code"); pushUnique(&out, "Qwen") }
        if canon == "gemini_cli" { pushUnique(&out, "Gemini CLI"); pushUnique(&out, "Gemini") }
        if canon == "kimi" { pushUnique(&out, "Kimi Code"); pushUnique(&out, "Kimi") }
        if canon == "minimax" { pushUnique(&out, "MiniMax Code"); pushUnique(&out, "MiniMax") }
        if canon == "xiaomi_mimo" { pushUnique(&out, "MiMo Code"); pushUnique(&out, "MiMo") }
        out.sort { a, b in
            if a.count != b.count { return a.count > b.count }
            return a < b
        }
        return out
    }

    private static func isSeparator(_ ch: Character) -> Bool {
        ch.isWhitespace || ch == "·" || ch == "-" || ch == "—" || ch == ":" || ch == "/"
    }

    static func stripBrandPrefix(cleaned: String, prefixes: [String]) -> String {
        let trimmed = cleaned.trimmingCharacters(in: .whitespacesAndNewlines)
        let lower = trimmed.lowercased()
        for pref in prefixes {
            let pLower = pref.lowercased()
            if lower == pLower {
                return ""
            }
            if lower.hasPrefix(pLower) {
                let idx = trimmed.index(trimmed.startIndex, offsetBy: pref.count, limitedBy: trimmed.endIndex)
                if let idx, idx < trimmed.endIndex, isSeparator(trimmed[idx]) {
                    var cursor = idx
                    while cursor < trimmed.endIndex && isSeparator(trimmed[cursor]) {
                        cursor = trimmed.index(after: cursor)
                    }
                    return String(trimmed[cursor...]).trimmingCharacters(in: .whitespacesAndNewlines)
                }
            }
        }
        return trimmed
    }

    static func actionSuffix(from statusText: String) -> String? {
        let cleaned = statusText.trimmingCharacters(in: .whitespacesAndNewlines)
        let parts = cleaned.components(separatedBy: "·")
        if parts.count >= 2 {
            let tail = parts.last?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            if !tail.isEmpty { return tail }
        }
        return nil
    }

    static func displayTitle(
        for agent: AgentModel,
        surface: IslandTitleSurface,
        hasBrandPNG: Bool? = nil
    ) -> String {
        let cleaned = cleanTitle(agent.title)
        let pngAvailable = hasBrandPNG ?? hasBrandIconPNG(brandId: agent.brandId)
        let stripped = pngAvailable
            ? stripBrandPrefix(cleaned: cleaned, prefixes: dynamicBrandPrefixes(brandId: agent.brandId))
            : cleaned
        switch surface {
        case .collapsed:
            if !stripped.isEmpty { return stripped }
            if agent.isSubagent {
                return actionSuffix(from: agent.statusText) ?? agent.roleBadge
            }
            return ""
        case .expanded:
            if agent.isSubagent {
                let action = actionSuffix(from: agent.statusText)
                if !stripped.isEmpty {
                    if let action, !stripped.contains(action) {
                        return "\(stripped) · \(action)"
                    }
                    return stripped
                }
                return action ?? ""
            }
            return stripped.isEmpty ? "主会话" : stripped
        }
    }

    /// Tooltip / VoiceOver keeps the full cleaned name (never stripped).
    static func fullAccessibleTitle(for agent: AgentModel) -> String {
        let cleaned = cleanTitle(agent.title)
        return cleaned.isEmpty ? "主会话" : cleaned
    }
}
