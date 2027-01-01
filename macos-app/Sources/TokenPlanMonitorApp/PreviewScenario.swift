import Foundation

enum PreviewScenarioVariant {
    case overviewLiveDark
    case overviewStaleLight
    case compactStale
    case hookupLight
    case hookupDark
    case island
    case desktopCard
    case settings
}

enum PreviewScenario {
    static func loadFixture(at path: String?) -> DashboardSnapshot? {
        guard let path = path, !path.isEmpty else { return nil }
        guard let data = try? Data(contentsOf: URL(fileURLWithPath: path)) else { return nil }
        return try? JSONDecoder().decode(DashboardSnapshot.self, from: data)
    }

    static let defaultTokens = TokenTotals(input: 182400, output: 64200, cacheRead: 918500)

    static let defaultHistory: [HistoryPoint] = [
        HistoryPoint(label: "12-24", input: 12400, output: 4200, cacheRead: 56000),
        HistoryPoint(label: "12-25", input: 18600, output: 5100, cacheRead: 71000),
        HistoryPoint(label: "12-26", input: 15200, output: 4800, cacheRead: 64000),
        HistoryPoint(label: "12-27", input: 22400, output: 7200, cacheRead: 96500),
        HistoryPoint(label: "12-28", input: 19800, output: 6100, cacheRead: 84000),
        HistoryPoint(label: "12-29", input: 26500, output: 8300, cacheRead: 118000),
        HistoryPoint(label: "12-30", input: 18200, output: 5900, cacheRead: 79000)
    ]

    static let defaultModels: [ModelShare] = [
        ModelShare(name: "doubao-seed-1.6", share: 0.46, tokens: 498000),
        ModelShare(name: "deepseek-v3.2", share: 0.31, tokens: 336000),
        ModelShare(name: "glm-4.7", share: 0.23, tokens: 249000)
    ]

    static func activeGroups(tokens: TokenTotals) -> [AgentGroupModel] {
        let parentTokens = TokenTotals(input: 48200, output: 12600, cacheRead: 215000)
        let childTokens = TokenTotals(input: 22100, output: 5400, cacheRead: 148000)
        let claudeTokens = TokenTotals(input: 31600, output: 8900, cacheRead: 192000)

        let hermes = AgentModel(
            id: "hermes",
            title: "Hermes",
            brandId: "hermes",
            role: "主代理",
            roleBadge: "主代理",
            workspace: "Orca",
            phase: .running,
            elapsedLabel: "03:42",
            elapsedBaseSecs: 222,
            tokens: parentTokens,
            isBot: true,
            isBotDirect: true,
            subagentCount: 2,
            summary: "1 个子代理活跃"
        )
        let exploreChild = AgentModel(
            id: "explore-child",
            title: "探索子代理",
            brandId: "codex",
            role: "探索",
            roleBadge: "探索",
            workspace: "token-plan-monitor",
            phase: .waitingApproval,
            elapsedLabel: "01:20",
            elapsedBaseSecs: 80,
            tokens: childTokens,
            isSubagent: true
        )
        let errorChild = AgentModel(
            id: "hookup-error",
            title: "配置校验",
            brandId: "opencode",
            role: "验证",
            roleBadge: "验证",
            workspace: "openclaw",
            phase: .waitingApproval,
            elapsedLabel: "",
            tokens: TokenTotals(input: 4200, output: 900, cacheRead: 12000),
            isSubagent: true
        )
        let orphanOpenClaw = AgentModel(
            id: "openclaw",
            title: "OpenClaw",
            brandId: "openclaw",
            role: "执行",
            roleBadge: "执行",
            workspace: "openclaw",
            phase: .waiting,
            elapsedLabel: "",
            tokens: TokenTotals(input: 22100, output: 5400, cacheRead: 148000)
        )
        let claudeCode = AgentModel(
            id: "claude_code",
            title: "Claude Code",
            brandId: "claude_code",
            role: "主代理",
            roleBadge: "主代理",
            workspace: "workspace",
            phase: .running,
            elapsedLabel: "00:58",
            elapsedBaseSecs: 58,
            tokens: claudeTokens
        )

        let group1 = AgentGroupModel(
            id: "group-hermes",
            parent: hermes,
            subagents: [exploreChild, errorChild],
            collapsedPhase: .running,
            rawStatus: "running",
            displayStatus: "运行中",
            waitingForSubagents: false,
            isOrphan: false
        )
        let group2 = AgentGroupModel(
            id: "group-orphan-openclaw",
            parent: nil,
            subagents: [orphanOpenClaw],
            collapsedPhase: .waiting,
            rawStatus: "waiting",
            displayStatus: "等待中",
            waitingForSubagents: false,
            isOrphan: true
        )
        let group3 = AgentGroupModel(
            id: "group-claude",
            parent: claudeCode,
            subagents: [],
            collapsedPhase: .running,
            rawStatus: "running",
            displayStatus: "运行中",
            waitingForSubagents: false,
            isOrphan: false
        )
        _ = tokens
        return [group1, group2, group3]
    }

    static func silentOrcaGroups() -> [AgentGroupModel] {
        (0..<5).map { index in
            let bot = AgentModel(
                id: "silent-orca-\(index)",
                title: "静默 Bot \(index + 1)",
                brandId: "orca",
                role: "执行",
                roleBadge: "执行",
                workspace: "orca-workspace-\(index)",
                phase: .idle,
                elapsedLabel: "",
                isBot: false,
                isBotDirect: false,
                isOrca: true,
                subagentCount: 0,
                summary: ""
            )
            return AgentGroupModel(
                id: "silent-group-\(index)",
                parent: bot,
                subagents: [],
                collapsedPhase: .idle,
                rawStatus: "idle",
                displayStatus: "空闲",
                waitingForSubagents: false,
                isOrphan: false
            )
        }
    }

    static func snapshot(
        variant: PreviewScenarioVariant,
        fixturePath: String? = nil
    ) -> DashboardSnapshot {
        let fixture = loadFixture(at: fixturePath)
        let tokens = fixture?.tokens ?? defaultTokens
        let history = fixture?.history ?? defaultHistory
        let models = fixture?.models ?? defaultModels
        let stale: Bool
        let resetPending: Bool
        switch variant {
        case .overviewStaleLight, .compactStale, .desktopCard:
            stale = true
            resetPending = true
        case .overviewLiveDark, .hookupLight, .hookupDark, .island, .settings:
            stale = false
            resetPending = false
        }
        let windows: [QuotaWindowModel] = [
            QuotaWindowModel(
                id: "5h", label: "5 小时", remainingPercent: 68,
                usedPercent: 32, resetLabel: resetPending ? "重置待确认" : "12-31 08:00 重置",
                resetPending: resetPending, tone: "ok", risk: "ok", thresholdPercent: 10
            ),
            QuotaWindowModel(
                id: "7d", label: "每周", remainingPercent: 54,
                usedPercent: 46, resetLabel: resetPending ? "重置待确认" : "01-05 00:00 重置",
                resetPending: resetPending, tone: "ok", risk: "ok", thresholdPercent: 10
            ),
            QuotaWindowModel(
                id: "30d", label: "每月", remainingPercent: 37,
                usedPercent: 63, resetLabel: resetPending ? "重置待确认" : "01-01 00:00 重置",
                resetPending: resetPending, tone: "ok", risk: "ok", thresholdPercent: 10
            )
        ]
        let account = AccountSnapshot(
            id: "default_volcengine",
            name: "Agent Plan",
            brandId: "volcengine",
            provider: "volcengine",
            windows: windows,
            lastError: nil,
            isStale: stale,
            staleHint: stale ? "离线缓存：上次成功查询后超过刷新间隔，当前显示缓存数据" : nil,
            updatedHint: "上次更新 12-30 09:30",
            vaultSaved: true,
            vaultMaskedSuffix: "••••••••8f3c",
            vaultAkMaskedSuffix: "••••••••1a2b"
        )
        let groups = activeGroups(tokens: tokens) + silentOrcaGroups()
        let agents = groups.flatMap { group -> [AgentModel] in
            var result: [AgentModel] = []
            if let parent = group.parent { result.append(parent) }
            result.append(contentsOf: group.subagents)
            return result
        }
        return DashboardSnapshot(
            planName: "Agent Plan",
            provider: "volcengine",
            offline: stale,
            updatedAt: "2026-12-30 09:30",
            quotaUsed: 3.42,
            quotaTotal: 5.0,
            tokens: tokens,
            history: history,
            agents: agents,
            models: models,
            accounts: [account],
            agentGroups: groups,
            staleHint: stale ? "离线缓存：上次成功查询后超过刷新间隔，当前显示缓存数据" : nil,
            resetPending: resetPending,
            metered: MeteredSummary(
                enabled: false,
                todayCost: "1.28",
                currencySymbol: "¥",
                todayTokens: 286400,
                liveTokS: 0,
                accounts: ["默认按量账号"]
            ),
            appearanceTheme: "system",
            abiVersion: FFIBridge.expectedABIVersion
        )
    }
}
