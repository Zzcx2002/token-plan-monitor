import Foundation
import SwiftUI

private struct TPMPreviewExpandHeatmapKey: EnvironmentKey {
    static let defaultValue = false
}

private struct TPMPreviewTooltipHostKey: EnvironmentKey {
    static let defaultValue: String? = nil
}

extension EnvironmentValues {
    /// Preview-only flag to expand the 12-week heatmap in offscreen snapshots.
    var tpmPreviewExpandHeatmap: Bool {
        get { self[TPMPreviewExpandHeatmapKey.self] }
        set { self[TPMPreviewExpandHeatmapKey.self] = newValue }
    }

    /// Preview-only flag to display the remote host tooltip bubble statically.
    var tpmPreviewTooltipHost: String? {
        get { self[TPMPreviewTooltipHostKey.self] }
        set { self[TPMPreviewTooltipHostKey.self] = newValue }
    }
}

/// Deterministic preview-only fixture factory for Phase M2 snapshot exports.
/// Never referenced by normal runtime flows.
enum PreviewM2Fixtures {
    static let remoteHostSample = "gpu-box-01"
    static let hookupDetectedClis = ["claude", "codex", "hermes", "openclaw", "opencode"]

    static let defaultModels: [ModelShare] = [
        ModelShare(name: "doubao-seed-1.6", share: 0.42, tokens: 498_000),
        ModelShare(name: "deepseek-v3.2", share: 0.29, tokens: 336_000),
        ModelShare(name: "claude-sonnet-4", share: 0.17, tokens: 201_000),
        ModelShare(name: "glm-4.7", share: 0.12, tokens: 130_100)
    ]

    static let defaultHistory: [HistoryPoint] = [
        HistoryPoint(label: "12-24", input: 12_400, output: 4_200, cacheRead: 56_000),
        HistoryPoint(label: "12-25", input: 18_600, output: 5_100, cacheRead: 71_000),
        HistoryPoint(label: "12-26", input: 15_200, output: 4_800, cacheRead: 64_000),
        HistoryPoint(label: "12-27", input: 22_400, output: 7_200, cacheRead: 96_500),
        HistoryPoint(label: "12-28", input: 19_800, output: 6_100, cacheRead: 84_000),
        HistoryPoint(label: "12-29", input: 26_500, output: 8_300, cacheRead: 118_000),
        HistoryPoint(label: "12-30", input: 18_200, output: 5_900, cacheRead: 79_000)
    ]

    static func heatmapCells() -> [HeatmapDayCellModel] {
        let levels: [HeatmapTierKind] = [.zero, .level1, .level2, .level3, .level4]
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd"
        let baseDate = formatter.date(from: "2026-10-08") ?? Date(timeIntervalSince1970: 1_791_417_600)
        var cells: [HeatmapDayCellModel] = []
        for idx in 0..<84 {
            let day = Calendar(identifier: .gregorian).date(byAdding: .day, value: idx, to: baseDate) ?? baseDate
            let dateStr = formatter.string(from: day)
            if idx < 14 {
                cells.append(HeatmapDayCellModel(
                    date: dateStr,
                    totalTokens: 0,
                    costF64: 0,
                    requests: 0,
                    tier: .beforeCollection
                ))
            } else {
                let offset = idx - 14
                let pattern = (offset * 7 + (offset / 5) * 3) % 11
                let tierIdx: Int
                if pattern == 0 || pattern == 5 { tierIdx = 0 }
                else if pattern <= 2 { tierIdx = 1 }
                else if pattern <= 6 { tierIdx = 2 }
                else if pattern <= 8 { tierIdx = 3 }
                else { tierIdx = 4 }
                let tier = levels[tierIdx]
                let tokens: Int
                let cost: Double
                let reqs: Int
                switch tier {
                case .zero: tokens = 0; cost = 0; reqs = 0
                case .level1: tokens = 42_000 + offset * 410; cost = 0.86; reqs = 18
                case .level2: tokens = 128_000 + offset * 620; cost = 2.45; reqs = 46
                case .level3: tokens = 256_000 + offset * 950; cost = 5.12; reqs = 91
                case .level4: tokens = offset == 58 ? 482_000 : 374_000 + offset * 700; cost = 8.94; reqs = 142
                case .beforeCollection: tokens = 0; cost = 0; reqs = 0
                }
                cells.append(HeatmapDayCellModel(
                    date: dateStr,
                    totalTokens: tokens,
                    costF64: cost,
                    requests: reqs,
                    tier: tier
                ))
            }
        }
        return cells
    }

    static func tokenModelRows() -> [TokenModelRowModel] {
        [
            TokenModelRowModel(
                modelKey: "doubao-seed-1.6",
                displayName: "doubao-seed-1.6",
                brandId: "doubao",
                sourceId: "volcengine",
                sourceLabel: "火山方舟",
                requests: 312,
                dims: DashboardDimsModel(input: 82_400, output: 28_600, cacheRead: 387_000, total: 498_000)
            ),
            TokenModelRowModel(
                modelKey: "deepseek-v3.2",
                displayName: "deepseek-v3.2",
                brandId: "deepseek",
                sourceId: "local_claude",
                sourceLabel: "本地日志",
                requests: 204,
                dims: DashboardDimsModel(input: 56_200, output: 19_400, cacheRead: 260_400, total: 336_000)
            ),
            TokenModelRowModel(
                modelKey: "claude-sonnet-4",
                displayName: "claude-sonnet-4",
                brandId: "claude",
                sourceId: "local_claude",
                sourceLabel: "本地日志",
                requests: 128,
                dims: DashboardDimsModel(input: 31_800, output: 10_200, cacheRead: 159_000, total: 201_000)
            ),
            TokenModelRowModel(
                modelKey: "glm-4.7",
                displayName: "glm-4.7",
                brandId: "glm",
                sourceId: "volcengine",
                sourceLabel: "火山方舟",
                requests: 86,
                dims: DashboardDimsModel(input: 19_600, output: 7_400, cacheRead: 103_100, total: 130_100)
            )
        ]
    }

    static func bentoDashboard(palette: DashboardPaletteKind, groups: [AgentGroupModel] = []) -> DashboardViewModel {
        let flat = flattenAgents(groups)
        let activeCount = groups.isEmpty ? 3 : flat.filter { $0.phase == .running }.count
        let subCount = groups.isEmpty ? 2 : groups.flatMap(\.subagents).filter(\.phase.isActive).count
        let totalCount = groups.isEmpty ? 5 : flat.count
        let hero = HeroDashboardSummaryModel(
            effectiveDailyBudget: "20.00",
            todayCost: "6.42",
            todayCacheSaved: "14.85",
            dailyBudgetPct: 32.1,
            lowestRemainingPct: 37,
            lowestAccountName: "火山方舟 Agent Plan",
            lowestWindowLabel: "每月",
            lowestTone: "ok",
            nearestResetLabel: "2h15m后重置",
            activeAgentCount: activeCount,
            activeSubagentCount: subCount,
            totalAgentCount: totalCount
        )
        let sparkTok: [Double] = [72, 94, 88, 126, 114, 152, 138, 169]
        let sparkCost: [Double] = [3.1, 4.4, 3.8, 5.2, 4.9, 6.8, 5.9, 6.4]
        let sparkHit: [Double] = [74, 78, 76, 81, 79, 84, 82, 85]
        let sparkAct: [Double] = [2, 3, 2, 4, 3, 4, 3, 4]
        let windows = [
            WindowKpiSummaryModel(
                dims: DashboardDimsModel(input: 190_000, output: 65_600, cacheRead: 909_500, total: 1_165_100),
                totalTokens: 1_165_100, requests: 730, cost: "6.42", cacheSavedCost: "14.85",
                cacheHitRatePct: 82.7, activeModels: 4, activeSources: 2,
                tokensDeltaPct: 14, costDeltaPct: -8, cacheHitDeltaPct: 3, activeModelsDeltaPct: 2,
                dailyAvgCost: "6.42",
                sparkTokens: sparkTok, sparkCost: sparkCost, sparkCacheHit: sparkHit, sparkActivity: sparkAct
            ),
            WindowKpiSummaryModel(
                dims: DashboardDimsModel(input: 1_240_000, output: 412_000, cacheRead: 5_820_000, total: 7_472_000),
                totalTokens: 7_472_000, requests: 4_120, cost: "42.60", cacheSavedCost: "96.20",
                cacheHitRatePct: 82.4, activeModels: 4, activeSources: 2,
                tokensDeltaPct: 11, costDeltaPct: -5, cacheHitDeltaPct: 2, activeModelsDeltaPct: 1,
                dailyAvgCost: "6.09",
                sparkTokens: sparkTok, sparkCost: sparkCost, sparkCacheHit: sparkHit, sparkActivity: sparkAct
            ),
            WindowKpiSummaryModel(
                dims: DashboardDimsModel(input: 4_920_000, output: 1_610_000, cacheRead: 22_400_000, total: 28_930_000),
                totalTokens: 28_930_000, requests: 16_400, cost: "142.80", cacheSavedCost: "348.40",
                cacheHitRatePct: 81.9, activeModels: 4, activeSources: 2,
                tokensDeltaPct: 18, costDeltaPct: 4, cacheHitDeltaPct: 4, activeModelsDeltaPct: 1,
                dailyAvgCost: "4.76",
                sparkTokens: sparkTok, sparkCost: sparkCost, sparkCacheHit: sparkHit, sparkActivity: sparkAct
            ),
            WindowKpiSummaryModel(
                dims: DashboardDimsModel(input: 12_100_000, output: 3_890_000, cacheRead: 55_300_000, total: 71_290_000),
                totalTokens: 71_290_000, requests: 41_900, cost: "364.20", cacheSavedCost: "812.00",
                cacheHitRatePct: 82.1, activeModels: 4, activeSources: 2,
                tokensDeltaPct: 22, costDeltaPct: 7, cacheHitDeltaPct: 5, activeModelsDeltaPct: 2,
                dailyAvgCost: "4.05",
                sparkTokens: sparkTok, sparkCost: sparkCost, sparkCacheHit: sparkHit, sparkActivity: sparkAct
            )
        ]
        let modelDict = [
            ModelDictEntryModel(modelKey: "doubao-seed-1.6", displayName: "doubao-seed-1.6", brandId: "doubao"),
            ModelDictEntryModel(modelKey: "deepseek-v3.2", displayName: "deepseek-v3.2", brandId: "deepseek"),
            ModelDictEntryModel(modelKey: "claude-sonnet-4", displayName: "claude-sonnet-4", brandId: "claude"),
            ModelDictEntryModel(modelKey: "glm-4.7", displayName: "glm-4.7", brandId: "glm")
        ]
        let sourceDict = [
            SourceDictEntryModel(sourceId: "volcengine", label: "火山方舟"),
            SourceDictEntryModel(sourceId: "local_claude", label: "本地日志")
        ]
        let dailyCells = [
            DailyModelSourceCellModel(dayOffset: 0, sourceIdx: 0, modelIdx: 0, requests: 312, dims: DashboardDimsModel(input: 82_400, output: 28_600, cacheRead: 387_000, total: 498_000), costF64: 2.64, cacheSavedF64: 6.10),
            DailyModelSourceCellModel(dayOffset: 0, sourceIdx: 1, modelIdx: 1, requests: 204, dims: DashboardDimsModel(input: 56_200, output: 19_400, cacheRead: 260_400, total: 336_000), costF64: 1.72, cacheSavedF64: 4.35),
            DailyModelSourceCellModel(dayOffset: 0, sourceIdx: 1, modelIdx: 2, requests: 128, dims: DashboardDimsModel(input: 31_800, output: 10_200, cacheRead: 159_000, total: 201_000), costF64: 1.48, cacheSavedF64: 3.12),
            DailyModelSourceCellModel(dayOffset: 0, sourceIdx: 0, modelIdx: 3, requests: 86, dims: DashboardDimsModel(input: 19_600, output: 7_400, cacheRead: 103_100, total: 130_100), costF64: 0.58, cacheSavedF64: 1.28)
        ]
        return DashboardViewModel(
            uiPrefs: DashboardUIPrefsModel(density: .bento, palette: palette),
            hero: hero,
            windows: windows,
            todayHourly: [],
            earliestDay: "2026-10-22",
            heatmap: heatmapCells(),
            modelDict: modelDict,
            sourceDict: sourceDict,
            dailyCells: dailyCells,
            hourlyCells: []
        )
    }

    static func meteredSummary() -> MeteredSummary {
        MeteredSummary(
            enabled: true,
            todayCost: "6.42",
            monthCost: "142.80",
            currencySymbol: "¥",
            currencyCode: "CNY",
            todayTokens: 1_165_100,
            liveTokS: 84,
            accounts: ["火山方舟"]
        )
    }

    static func makeGroup(parent: AgentModel?, children: [AgentModel], id: String, orphan: Bool = false) -> AgentGroupModel {
        let phase = parent?.phase ?? children.first?.phase ?? .idle
        return AgentGroupModel(
            id: id,
            parent: parent,
            subagents: children,
            collapsedPhase: phase,
            rawStatus: phase.rawValue,
            displayStatus: phase.statusLabel,
            waitingForSubagents: false,
            isOrphan: orphan
        )
    }

    static func flattenAgents(_ groups: [AgentGroupModel]) -> [AgentModel] {
        groups.flatMap { group in
            var out: [AgentModel] = []
            if let parent = group.parent { out.append(parent) }
            out.append(contentsOf: group.subagents)
            return out
        }
    }

    static func overviewBentoSnapshot(palette: DashboardPaletteKind, fixturePath: String? = nil) -> DashboardSnapshot {
        let base = PreviewScenario.loadFixture(at: fixturePath)
        let accounts = [
            AccountSnapshot(
                id: "volc_main", name: "Agent Plan", brandId: "volcengine", provider: "volcengine",
                windows: [
                    QuotaWindowModel(id: "5h", label: "5 小时", remainingPercent: 68, usedPercent: 32, resetLabel: "2h15m后重置", resetPending: false, tone: "ok", risk: "ok", thresholdPercent: 10, burnRatePctPerHour: 8.4, etaSeconds: 28_800, timeProgress: 0.55),
                    QuotaWindowModel(id: "7d", label: "每周", remainingPercent: 54, usedPercent: 46, resetLabel: "3d8h后重置", resetPending: false, tone: "ok", risk: "ok", thresholdPercent: 10, timeProgress: 0.52)
                ],
                isStale: false, updatedHint: "上次更新 12-30 09:30",
                planName: "Agent Plan", planTier: "Pro", planTierSource: "parsed"
            ),
            AccountSnapshot(
                id: "bailian_main", name: "百炼 Coding", brandId: "bailian", provider: "bailian",
                windows: [
                    QuotaWindowModel(id: "5h", label: "5 小时", remainingPercent: 76, usedPercent: 24, resetLabel: "1h40m后重置", resetPending: false, tone: "ok", risk: "ok", thresholdPercent: 10, timeProgress: 0.66),
                    QuotaWindowModel(id: "7d", label: "每周", remainingPercent: 41, usedPercent: 59, resetLabel: "2d12h后重置", resetPending: false, tone: "ok", risk: "ok", thresholdPercent: 10, timeProgress: 0.64)
                ],
                isStale: false, updatedHint: "上次更新 12-30 09:29",
                planName: "百炼 Coding", planTier: "Max", planTierSource: "parsed"
            )
        ]
        let parent = AgentModel(id: "claude-main", title: "Claude Code · 主任务", brandId: "claude_code", role: "主代理", roleBadge: "主代理", workspace: "token-plan-monitor", phase: .running, elapsedLabel: "02:14", elapsedBaseSecs: 134, isBot: true, isBotDirect: true, subagentCount: palette == .hc ? 2 : 1, summary: palette == .hc ? "2 个子代理活跃" : "1 个子代理活跃")
        let child = AgentModel(id: "codex-check", title: "Codex · 检查", brandId: "codex", role: "审查", roleBadge: "审查", workspace: "token-plan-monitor", phase: .waitingApproval, elapsedLabel: "00:45", elapsedBaseSecs: 45, isSubagent: true)
        var children = [child]
        if palette == .hc {
            children.append(AgentModel(id: "opencode-wait", title: "OpenCode · 排队等待", brandId: "opencode", role: "验证", roleBadge: "验证", workspace: "token-plan-monitor", phase: .waiting, isSubagent: true))
        }
        let groups = [makeGroup(parent: parent, children: children, id: "g-bento")]
        return DashboardSnapshot(
            planName: "Agent Plan", provider: "volcengine", offline: false, updatedAt: "2026-12-30 09:30",
            quotaUsed: 3.42, quotaTotal: 5.0,
            tokens: base?.tokens ?? TokenTotals(input: 190_000, output: 65_600, cacheRead: 909_500),
            history: base?.history ?? defaultHistory,
            agents: flattenAgents(groups),
            models: base?.models ?? defaultModels,
            accounts: accounts, agentGroups: groups, metered: meteredSummary(),
            abiVersion: FFIBridge.expectedABIVersion,
            dashboard: bentoDashboard(palette: palette, groups: groups),
            appearancePalette: palette, appearanceDensity: .bento,
            tokenModelRows: tokenModelRows()
        )
    }

    static func overviewUltrawideSnapshot() -> DashboardSnapshot {
        let accounts = [
            AccountSnapshot(
                id: "mimo_lite", name: "小米 MiMo", brandId: "xiaomi_mimo", provider: "xiaomi_mimo",
                windows: [
                    QuotaWindowModel(id: "5h", label: "5 小时", remainingPercent: 84, usedPercent: 16, resetLabel: "3h05m后重置", resetPending: false, tone: "ok", risk: "ok", thresholdPercent: 10, timeProgress: 0.38),
                    QuotaWindowModel(id: "7d", label: "每周", remainingPercent: 62, usedPercent: 38, resetLabel: "4d2h后重置", resetPending: false, tone: "ok", risk: "ok", thresholdPercent: 10, timeProgress: 0.41)
                ],
                isStale: false, updatedHint: "上次更新 12-30 09:30",
                planName: "MiMo Lite", planTier: "Lite", planTierSource: "parsed"
            ),
            AccountSnapshot(
                id: "volc_pro", name: "Agent Plan", brandId: "volcengine", provider: "volcengine",
                windows: [
                    QuotaWindowModel(id: "5h", label: "5 小时", remainingPercent: 52, usedPercent: 48, resetLabel: "2h10m后重置", resetPending: false, tone: "ok", risk: "ok", thresholdPercent: 10, timeProgress: 0.56),
                    QuotaWindowModel(id: "30d", label: "每月", remainingPercent: 37, usedPercent: 63, resetLabel: "11d6h后重置", resetPending: false, tone: "ok", risk: "ok", thresholdPercent: 10, timeProgress: 0.62)
                ],
                isStale: true, staleHint: "离线缓存：当前显示最近一次成功查询结果", updatedHint: "上次更新 12-30 09:18",
                planName: "Agent Plan", planTier: "Pro", planTierSource: "parsed"
            ),
            AccountSnapshot(
                id: "bailian_max", name: "百炼 Coding", brandId: "bailian", provider: "bailian",
                windows: [
                    QuotaWindowModel(id: "5h", label: "5 小时", remainingPercent: 26, usedPercent: 74, resetLabel: "1h12m后重置", resetPending: false, tone: "warning", risk: "warning", thresholdPercent: 10, timeProgress: 0.76),
                    QuotaWindowModel(id: "7d", label: "每周", remainingPercent: 58, usedPercent: 42, resetLabel: "2d18h后重置", resetPending: false, tone: "ok", risk: "ok", thresholdPercent: 10, timeProgress: 0.60)
                ],
                isStale: false, updatedHint: "上次更新 12-30 09:30",
                planName: "百炼 Coding", planTier: "Max", planTierSource: "parsed"
            ),
            AccountSnapshot(
                id: "volc_coding_hidden", name: "Coding Plan", brandId: "volcengine", provider: "volcengine",
                windows: [
                    QuotaWindowModel(id: "5h", label: "5 小时", remainingPercent: 12, usedPercent: 88, resetLabel: "2h45m后重置", resetPending: false, tone: "error", risk: "error", thresholdPercent: 10, timeProgress: 0.45),
                    QuotaWindowModel(id: "7d", label: "每周", remainingPercent: 49, usedPercent: 51, resetLabel: "3d4h后重置", resetPending: false, tone: "ok", risk: "ok", thresholdPercent: 10, timeProgress: 0.54)
                ],
                isStale: false, updatedHint: "上次更新 12-30 09:30",
                planName: "Coding Plan", planTier: "Lite", planTierSource: "parsed"
            )
        ]
        let hermes = AgentModel(id: "hermes-uw", title: "Hermes · 编排主会话", brandId: "hermes", role: "主代理", roleBadge: "主代理", workspace: "phase-m2", phase: .running, elapsedLabel: "03:42", elapsedBaseSecs: 222, isBot: true, isBotDirect: true, subagentCount: 2, summary: "2 个子代理活跃")
        let codex = AgentModel(id: "codex-uw", title: "Codex · 编译校验", brandId: "codex", role: "执行", roleBadge: "执行", workspace: "phase-m2", phase: .waitingApproval, elapsedLabel: "00:54", elapsedBaseSecs: 54, isSubagent: true)
        let opencode = AgentModel(id: "opencode-uw", title: "OpenCode · 测试检查", brandId: "opencode", role: "验证", roleBadge: "验证", workspace: "phase-m2", phase: .waiting, isSubagent: true)
        let customBot = AgentModel(id: "custom-uw", title: "MyBot · nightly", brandId: "custom:mybot", role: "执行", roleBadge: "执行", workspace: "phase-m2", phase: .waiting)
        let groups = [
            makeGroup(parent: hermes, children: [codex, opencode], id: "g-uw"),
            makeGroup(parent: customBot, children: [], id: "g-uw-custom")
        ]
        return DashboardSnapshot(
            planName: "Agent Plan", provider: "volcengine", offline: true, updatedAt: "2026-12-30 09:30",
            quotaUsed: 3.42, quotaTotal: 5.0,
            tokens: TokenTotals(input: 190_000, output: 65_600, cacheRead: 909_500),
            history: defaultHistory, agents: flattenAgents(groups), models: defaultModels,
            accounts: accounts, agentGroups: groups, metered: meteredSummary(),
            abiVersion: FFIBridge.expectedABIVersion,
            dashboard: bentoDashboard(palette: .blue, groups: groups),
            appearancePalette: .blue, appearanceDensity: .bento,
            tokenModelRows: tokenModelRows()
        )
    }

    static func tokensBentoSnapshot(palette: DashboardPaletteKind) -> DashboardSnapshot {
        let rows = tokenModelRows()
        return DashboardSnapshot(
            planName: "Agent Plan", provider: "volcengine", offline: false, updatedAt: "2026-12-30 09:30",
            quotaUsed: 3.42, quotaTotal: 5.0,
            tokens: TokenTotals(input: 190_000, output: 65_600, cacheRead: 909_500),
            history: defaultHistory, agents: [], models: defaultModels,
            accounts: [], agentGroups: [], metered: meteredSummary(),
            abiVersion: FFIBridge.expectedABIVersion,
            dashboard: bentoDashboard(palette: palette),
            appearancePalette: palette, appearanceDensity: .bento,
            tokenModelRows: rows,
            tokenModelsByRange: [rows, rows, rows, rows]
        )
    }

    static func remoteAndD62Snapshot() -> DashboardSnapshot {
        let accounts = [
            AccountSnapshot(
                id: "volc_d62", name: "Agent Plan", brandId: "volcengine", provider: "volcengine",
                windows: [QuotaWindowModel(id: "5h", label: "5 小时", remainingPercent: 64, usedPercent: 36, resetLabel: "2h15m后重置", resetPending: false, tone: "ok", risk: "ok", thresholdPercent: 10, timeProgress: 0.55)],
                isStale: false, updatedHint: "上次更新 12-30 09:30",
                planName: "Agent Plan", planTier: "Pro", planTierSource: "parsed"
            ),
            AccountSnapshot(
                id: "bailian_d62", name: "百炼 Coding", brandId: "bailian", provider: "bailian",
                windows: [QuotaWindowModel(id: "5h", label: "5 小时", remainingPercent: 48, usedPercent: 52, resetLabel: "1h50m后重置", resetPending: false, tone: "ok", risk: "ok", thresholdPercent: 10, timeProgress: 0.63)],
                isStale: false, updatedHint: "上次更新 12-30 09:30",
                planName: "百炼 Coding", planTier: "Max", planTierSource: "parsed"
            ),
            AccountSnapshot(
                id: "agy_headless", name: "Antigravity", brandId: "antigravity", provider: "antigravity",
                windows: [QuotaWindowModel(id: "5h", label: "5 小时", remainingPercent: 12, usedPercent: 88, resetLabel: "45m后重置", resetPending: false, tone: "error", risk: "error", thresholdPercent: 10, timeProgress: 0.85)],
                isStale: false, updatedHint: "上次更新 12-30 09:30",
                planName: "Antigravity", planTier: "Pro", planTierSource: nil
            )
        ]
        let dshRemote = AgentModel(id: "dsh-remote", title: "DeepSeek Harness · 远程推理", brandId: "dsh", role: "执行", roleBadge: "执行", workspace: "remote-gpu", phase: .running, elapsedLabel: "04:18", elapsedBaseSecs: 258, isBot: true, isBotDirect: true, subagentCount: 2, summary: "2 个子代理活跃", remoteHost: remoteHostSample)
        let approvalChild = AgentModel(id: "approval-child", title: "Cline · 等待确认写入", brandId: "cline", role: "审查", roleBadge: "审查", workspace: "phase-m2", phase: .waitingApproval, elapsedLabel: "01:05", elapsedBaseSecs: 65, isSubagent: true)
        let waitingChild = AgentModel(id: "waiting-child", title: "Roo Code · 排队等待", brandId: "roo_code", role: "验证", roleBadge: "验证", workspace: "phase-m2", phase: .waiting, isSubagent: true)
        let completedParent = AgentModel(id: "completed-parent", title: "GitHub Copilot CLI · 单元测试", brandId: "github_copilot", role: "验证", roleBadge: "验证", workspace: "phase-m2", phase: .completed)
        let errorParent = AgentModel(id: "error-parent", title: "OpenCode · 鉴权异常", brandId: "opencode", role: "调试", roleBadge: "调试", workspace: "phase-m2", phase: .waitingApproval)
        let groups = [
            makeGroup(parent: dshRemote, children: [approvalChild, waitingChild], id: "g-d62-1"),
            makeGroup(parent: completedParent, children: [], id: "g-d62-2"),
            makeGroup(parent: errorParent, children: [], id: "g-d62-3")
        ]
        return DashboardSnapshot(
            planName: "Agent Plan", provider: "volcengine", offline: false, updatedAt: "2026-12-30 09:30",
            quotaUsed: 3.42, quotaTotal: 5.0,
            tokens: TokenTotals(input: 190_000, output: 65_600, cacheRead: 909_500),
            history: defaultHistory, agents: flattenAgents(groups), models: defaultModels,
            accounts: accounts, agentGroups: groups, metered: meteredSummary(),
            abiVersion: FFIBridge.expectedABIVersion,
            dashboard: bentoDashboard(palette: .blue, groups: groups),
            appearancePalette: .blue, appearanceDensity: .bento,
            tokenModelRows: tokenModelRows()
        )
    }

    static func islandCollapsedSnapshot() -> DashboardSnapshot {
        let lead = AgentModel(id: "copilot-lead", title: "GitHub Copilot CLI · fix-auth", brandId: "github_copilot", role: "执行", roleBadge: "执行", workspace: "phase-m2", phase: .running, elapsedLabel: "01:12", elapsedBaseSecs: 72, remoteHost: remoteHostSample)
        let groups = [makeGroup(parent: lead, children: [], id: "g-isl-col")]
        return DashboardSnapshot(
            planName: "Agent Plan", provider: "volcengine", offline: false, updatedAt: "2026-12-30 09:30",
            quotaUsed: 3.42, quotaTotal: 5.0,
            tokens: TokenTotals(input: 182_400, output: 64_200, cacheRead: 918_500),
            history: defaultHistory, agents: [lead], models: defaultModels,
            accounts: [], agentGroups: groups, abiVersion: FFIBridge.expectedABIVersion
        )
    }

    static func islandExpandedSnapshot() -> DashboardSnapshot {
        let p1 = AgentModel(id: "cline-bare", title: "Cline", brandId: "cline", role: "主代理", roleBadge: "主代理", workspace: "phase-m2", phase: .running, elapsedLabel: "02:35", elapsedBaseSecs: 155, isBot: true, isBotDirect: true, subagentCount: 1, summary: "1 个子代理活跃", remoteHost: remoteHostSample)
        let c1 = AgentModel(id: "roo-sub", title: "Roo Code · 审查差异", brandId: "roo_code", role: "审查", roleBadge: "审查", workspace: "phase-m2", phase: .waitingApproval, elapsedLabel: "00:48", elapsedBaseSecs: 48, isSubagent: true)
        let p2 = AgentModel(id: "copilot-exp", title: "GitHub Copilot CLI · deploy-check", brandId: "github_copilot", role: "验证", roleBadge: "验证", workspace: "phase-m2", phase: .waiting)
        let groups = [makeGroup(parent: p1, children: [c1], id: "g-isl-1"), makeGroup(parent: p2, children: [], id: "g-isl-2")]
        return DashboardSnapshot(
            planName: "Agent Plan", provider: "volcengine", offline: false, updatedAt: "2026-12-30 09:30",
            quotaUsed: 3.42, quotaTotal: 5.0,
            tokens: TokenTotals(input: 182_400, output: 64_200, cacheRead: 918_500),
            history: defaultHistory, agents: flattenAgents(groups), models: defaultModels,
            accounts: [], agentGroups: groups, abiVersion: FFIBridge.expectedABIVersion
        )
    }

    static func desktopCardSnapshot() -> DashboardSnapshot {
        let accounts = [
            AccountSnapshot(
                id: "bailian_card", name: "百炼 Coding", brandId: "bailian", provider: "bailian",
                windows: [QuotaWindowModel(id: "5h", label: "5 小时", remainingPercent: 62, usedPercent: 38, resetLabel: "2h10m后重置", resetPending: false, tone: "ok", risk: "ok", thresholdPercent: 10)],
                isStale: true, staleHint: "离线缓存", updatedHint: "上次更新 12-30 09:30",
                planName: "百炼 Coding", planTier: "Max", planTierSource: "parsed"
            ),
            AccountSnapshot(
                id: "volc_coding_card_hidden", name: "Coding Plan", brandId: "volcengine", provider: "volcengine",
                windows: [], isStale: false, planName: "Coding Plan", planTier: "Lite", planTierSource: "parsed"
            )
        ]
        let r1 = AgentModel(id: "cline-card", title: "Cline · refactor", brandId: "cline", role: "执行", roleBadge: "执行", phase: .running, elapsedLabel: "02:10", elapsedBaseSecs: 130, remoteHost: remoteHostSample)
        let r2 = AgentModel(id: "copilot-card", title: "GitHub Copilot CLI · audit", brandId: "github_copilot", role: "审查", roleBadge: "审查", phase: .waitingApproval, elapsedLabel: "00:32", elapsedBaseSecs: 32)
        let r3 = AgentModel(id: "roo-card", title: "Roo Code · build", brandId: "roo_code", role: "验证", roleBadge: "验证", phase: .waiting)
        let groups = [makeGroup(parent: r1, children: [r2, r3], id: "g-card")]
        return DashboardSnapshot(
            planName: "百炼 Coding", provider: "bailian", offline: true, updatedAt: "2026-12-30 09:30",
            quotaUsed: 3.42, quotaTotal: 5.0,
            tokens: TokenTotals(input: 182_400, output: 64_200, cacheRead: 918_500),
            history: defaultHistory, agents: flattenAgents(groups), models: defaultModels,
            accounts: accounts, agentGroups: groups, resetPending: false,
            abiVersion: FFIBridge.expectedABIVersion
        )
    }

    static func settingsAgentsSnapshot(palette: DashboardPaletteKind) -> DashboardSnapshot {
        let scan = InstallScanSnapshotModel(
            ok: true,
            agents: [
                InstalledAgentRecordModel(agentId: "claude_code", displayName: "Claude Code", installed: true, running: true, detectedChannel: "Hook", primaryTrack: "cli", version: "2.1.4", versionSource: "cli", cliVersion: "2.1.4", desktopVersion: nil, binaryPath: "/usr/local/bin/claude", hookInstalled: false, hookSupported: true, hookupCliId: "claude"),
                InstalledAgentRecordModel(agentId: "codex", displayName: "Codex", installed: true, running: true, detectedChannel: "CLI", primaryTrack: "cli", version: "0.42.1", versionSource: "cli", cliVersion: "0.42.1", desktopVersion: nil, binaryPath: "/usr/local/bin/codex", hookInstalled: false, hookSupported: false, hookupCliId: "codex"),
                InstalledAgentRecordModel(agentId: "hermes", displayName: "Hermes", installed: true, running: false, detectedChannel: "CLI", primaryTrack: "cli", version: "1.3.0", versionSource: "cli", cliVersion: "1.3.0", desktopVersion: nil, binaryPath: "/usr/local/bin/hermes", hookInstalled: false, hookSupported: false, hookupCliId: "hermes"),
                InstalledAgentRecordModel(agentId: "cursor", displayName: "Cursor", installed: true, running: true, detectedChannel: "桌面", primaryTrack: "desktop", version: "0.48.2", versionSource: "app", cliVersion: nil, desktopVersion: "0.48.2", binaryPath: nil, hookInstalled: false, hookSupported: false, hookupCliId: nil),
                InstalledAgentRecordModel(agentId: "openclaw", displayName: "OpenClaw", installed: true, running: false, detectedChannel: "CLI", primaryTrack: "cli", version: "0.9.5", versionSource: "cli", cliVersion: "0.9.5", desktopVersion: nil, binaryPath: "/usr/local/bin/openclaw", hookInstalled: false, hookSupported: false, hookupCliId: "openclaw"),
                InstalledAgentRecordModel(agentId: "cline", displayName: "Cline", installed: true, running: false, detectedChannel: "扩展", primaryTrack: "extension", version: "3.11.0", versionSource: "ext", cliVersion: nil, desktopVersion: nil, binaryPath: nil, hookInstalled: false, hookSupported: false, hookupCliId: nil)
            ],
            detectedHookupClis: ["claude", "codex", "hermes", "openclaw"],
            spawnCount: 0, tierAUs: 1200, tierBUs: 2400, tierCUs: 800
        )
        let updates = AgentUpdateReportModel(
            ok: true, checkedAtSecs: 1_798_600_000, httpRequestsSent: 0,
            results: [
                AgentUpdateResultModel(agentId: "claude_code", status: "update_available", installedVersion: "2.1.4", latestVersion: "2.2.0", updateCommand: "npm i -g @anthropic-ai/claude-code@latest", releaseUrl: nil, fromCache: true, httpStatus: 200, errorReason: nil, checkedAtSecs: 1_798_600_000),
                AgentUpdateResultModel(agentId: "codex", status: "up_to_date", installedVersion: "0.42.1", latestVersion: "0.42.1", updateCommand: nil, releaseUrl: nil, fromCache: true, httpStatus: 200, errorReason: nil, checkedAtSecs: 1_798_600_000),
                AgentUpdateResultModel(agentId: "hermes", status: "check_failed", installedVersion: "1.3.0", latestVersion: nil, updateCommand: nil, releaseUrl: nil, fromCache: false, httpStatus: 504, errorReason: "远端超时", checkedAtSecs: 1_798_600_000),
                AgentUpdateResultModel(agentId: "cursor", status: "local_only", installedVersion: "0.48.2", latestVersion: nil, updateCommand: nil, releaseUrl: nil, fromCache: false, httpStatus: nil, errorReason: nil, checkedAtSecs: nil),
                AgentUpdateResultModel(agentId: "openclaw", status: "update_available", installedVersion: "0.9.5", latestVersion: "0.10.0", updateCommand: "npm i -g openclaw@latest", releaseUrl: nil, fromCache: true, httpStatus: 200, errorReason: nil, checkedAtSecs: 1_798_600_000),
                AgentUpdateResultModel(agentId: "cline", status: "up_to_date", installedVersion: "3.11.0", latestVersion: "3.11.0", updateCommand: nil, releaseUrl: nil, fromCache: true, httpStatus: 200, errorReason: nil, checkedAtSecs: 1_798_600_000)
            ]
        )
        return DashboardSnapshot(
            planName: "Agent Plan", provider: "volcengine", offline: false, updatedAt: "2026-12-30 09:30",
            quotaUsed: 3.42, quotaTotal: 5.0,
            tokens: TokenTotals(input: 182_400, output: 64_200, cacheRead: 918_500),
            history: defaultHistory, agents: [], models: defaultModels,
            accounts: [], agentGroups: [], abiVersion: FFIBridge.expectedABIVersion,
            installedAgentsScan: scan, agentUpdates: updates,
            appearancePalette: palette, appearanceDensity: .bento
        )
    }

    static func hookupBlockedSnapshot() -> DashboardSnapshot {
        let base = PreviewScenario.snapshot(variant: .hookupLight)
        var snap = base
        snap.installedAgentsScan = InstallScanSnapshotModel(
            ok: true, agents: [], detectedHookupClis: hookupDetectedClis,
            spawnCount: 0, tierAUs: 0, tierBUs: 0, tierCUs: 0
        )
        snap.configSettings = ConfigSettingsModel(
            provider: "bailian",
            region: "cn-beijing",
            refreshMinutes: 15,
            alert: AlertSettingsModel(enabled: true, thresholdPercent: 10, notifyOnReset: false),
            accounts: [
                PlanAccountConfigModel(
                    accountId: "bailian_coding_1",
                    provider: "bailian",
                    region: "cn-beijing",
                    label: "百炼 Coding 个人",
                    enabled: true,
                    planScope: "coding_plan",
                    planTierOverride: "Pro"
                ),
                PlanAccountConfigModel(
                    accountId: "volc_coding_1",
                    provider: "volcengine",
                    region: "cn-beijing",
                    label: "方舟 Coding 个人",
                    enabled: true,
                    planScope: "coding_plan",
                    planTierOverride: nil
                )
            ],
            activeTargetId: "claude",
            overviewMode: "all",
            rawDictionaryData: nil
        )
        return snap
    }
}
