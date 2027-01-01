import Foundation

struct TokenTotals: Codable, Equatable, Hashable {
    let input: Int
    let output: Int
    let cacheRead: Int

    enum CodingKeys: String, CodingKey {
        case input
        case output
        case cacheRead = "cache_read"
    }

    var total: Int { input + output + cacheRead }

    static let zero = TokenTotals(input: 0, output: 0, cacheRead: 0)
}

struct SparklineModelSlice: Codable, Equatable, Hashable {
    let modelKey: String
    let tokens: Int
}

struct HistoryPoint: Codable, Equatable, Identifiable {
    let label: String
    let input: Int
    let output: Int
    let cacheRead: Int
    var byModel: [SparklineModelSlice] = []

    var id: String { label }

    enum CodingKeys: String, CodingKey {
        case label
        case input
        case output
        case cacheRead = "cache_read"
    }

    init(
        label: String,
        input: Int,
        output: Int,
        cacheRead: Int,
        byModel: [SparklineModelSlice] = []
    ) {
        self.label = label
        self.input = input
        self.output = output
        self.cacheRead = cacheRead
        self.byModel = byModel
    }

    var total: Int { input + output + cacheRead }
}

struct ModelShare: Codable, Equatable, Identifiable {
    let name: String
    let share: Double
    let tokens: Int

    var id: String { name }
}

struct QuotaWindowModel: Decodable, Equatable, Identifiable {
    let id: String
    let label: String
    let remainingPercent: Double
    let usedPercent: Double
    let resetLabel: String
    let resetPending: Bool
    let tone: String
    let risk: String
    let thresholdPercent: Double
    let quota: Double?
    let used: Double?
    let burnRatePctPerHour: Double?
    let etaSeconds: UInt64?
    let timeProgress: Double?

    enum CodingKeys: String, CodingKey {
        case id, label, tone, risk, quota, used
        case remainingPercent = "remaining_percent"
        case usedPercent = "used_percent"
        case resetLabel = "reset_label"
        case resetPending = "reset_pending"
        case thresholdPercent = "threshold_percent"
        case burnRatePctPerHour = "burn_rate_pct_per_hour"
        case etaSeconds = "eta_seconds"
        case timeProgress = "time_progress"
    }

    init(
        id: String,
        label: String,
        remainingPercent: Double,
        usedPercent: Double,
        resetLabel: String,
        resetPending: Bool,
        tone: String,
        risk: String,
        thresholdPercent: Double,
        quota: Double? = nil,
        used: Double? = nil,
        burnRatePctPerHour: Double? = nil,
        etaSeconds: UInt64? = nil,
        timeProgress: Double? = nil
    ) {
        self.id = id
        self.label = label
        self.remainingPercent = remainingPercent
        self.usedPercent = usedPercent
        self.resetLabel = resetLabel
        self.resetPending = resetPending
        self.tone = tone
        self.risk = risk
        self.thresholdPercent = thresholdPercent
        self.quota = quota
        self.used = used
        self.burnRatePctPerHour = burnRatePctPerHour
        self.etaSeconds = etaSeconds
        self.timeProgress = timeProgress
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let label = try c.decodeIfPresent(String.self, forKey: .label) ?? "窗口"
        id = try c.decodeIfPresent(String.self, forKey: .id) ?? label
        self.label = label
        let usedPct = try c.decodeIfPresent(Double.self, forKey: .usedPercent) ?? 0
        usedPercent = usedPct
        remainingPercent = try c.decodeIfPresent(Double.self, forKey: .remainingPercent)
            ?? max(0, 100 - usedPct)
        let reset = try c.decodeIfPresent(String.self, forKey: .resetLabel) ?? ""
        resetLabel = reset
        resetPending = try c.decodeIfPresent(Bool.self, forKey: .resetPending)
            ?? reset.contains("待确认")
        tone = try c.decodeIfPresent(String.self, forKey: .tone) ?? "ok"
        risk = try c.decodeIfPresent(String.self, forKey: .risk) ?? "ok"
        thresholdPercent = try c.decodeIfPresent(Double.self, forKey: .thresholdPercent) ?? 10
        quota = try c.decodeIfPresent(Double.self, forKey: .quota)
        used = try c.decodeIfPresent(Double.self, forKey: .used)
        burnRatePctPerHour = try c.decodeIfPresent(Double.self, forKey: .burnRatePctPerHour)
        etaSeconds = try c.decodeIfPresent(UInt64.self, forKey: .etaSeconds)
        timeProgress = try c.decodeIfPresent(Double.self, forKey: .timeProgress)
    }
}

struct AccountSnapshot: Decodable, Equatable, Identifiable {
    let id: String
    let name: String
    let brandId: String
    let provider: String
    let windows: [QuotaWindowModel]
    let lastError: String?
    let isStale: Bool
    let staleHint: String?
    let updatedHint: String?
    let vaultSaved: Bool
    let vaultMaskedSuffix: String?
    let vaultAkMaskedSuffix: String?
    let vaultErrorZh: String?
    let planName: String?
    let planTier: String?
    let planTierSource: String?

    enum CodingKeys: String, CodingKey {
        case id, name, brandId = "brand_id", provider, windows, lastError = "last_error"
        case isStale = "is_stale"
        case staleHint = "stale_hint"
        case updatedHint = "updated_hint"
        case vaultSaved = "vault_saved"
        case vaultMaskedSuffix = "vault_masked_suffix"
        case vaultAkMaskedSuffix = "vault_ak_masked_suffix"
        case vaultErrorZh = "vault_error_zh"
        case planName = "plan_name"
        case planTier = "plan_tier"
        case planTierSource = "plan_tier_source"
    }

    init(
        id: String,
        name: String,
        brandId: String,
        provider: String,
        windows: [QuotaWindowModel],
        lastError: String? = nil,
        isStale: Bool = false,
        staleHint: String? = nil,
        updatedHint: String? = nil,
        vaultSaved: Bool = false,
        vaultMaskedSuffix: String? = nil,
        vaultAkMaskedSuffix: String? = nil,
        vaultErrorZh: String? = nil,
        planName: String? = nil,
        planTier: String? = nil,
        planTierSource: String? = nil
    ) {
        self.id = id
        self.name = name
        self.brandId = brandId
        self.provider = provider
        self.windows = windows
        self.lastError = lastError
        self.isStale = isStale
        self.staleHint = staleHint
        self.updatedHint = updatedHint
        self.vaultSaved = vaultSaved
        self.vaultMaskedSuffix = vaultMaskedSuffix
        self.vaultAkMaskedSuffix = vaultAkMaskedSuffix
        self.vaultErrorZh = vaultErrorZh
        self.planName = planName
        self.planTier = planTier
        self.planTierSource = planTierSource
    }
}

struct MeteredAccountDetailModel: Equatable, Identifiable {
    let name: String
    let brandId: String
    let todayCost: String
    let todayTokens: Int
    let balance: String?
    let pointsBalance: String?
    let isEstimated: Bool

    var id: String { "\(brandId):\(name)" }
}

struct MeteredVaultStatusModel: Equatable, Identifiable {
    let accountId: String
    let provider: String
    let label: String
    let enabled: Bool
    let vaultSaved: Bool
    let vaultMaskedSuffix: String?
    let vaultErrorZh: String?

    var id: String { accountId }
}

struct MeteredSummary: Equatable {
    var enabled: Bool
    var todayCost: String
    var monthCost: String = "0"
    var currencySymbol: String
    var currencyCode: String = "CNY"
    var todayTokens: Int
    var liveTokS: Int
    var accounts: [String]
    var accountDetails: [MeteredAccountDetailModel] = []
    var vaultStatuses: [MeteredVaultStatusModel] = []
}

struct DashboardSnapshot: Decodable, Equatable {
    let planName: String
    let provider: String
    let offline: Bool
    let updatedAt: String
    let quotaUsed: Double
    let quotaTotal: Double
    let tokens: TokenTotals
    let history: [HistoryPoint]
    let agents: [AgentModel]
    let models: [ModelShare]
    var accounts: [AccountSnapshot]
    var agentGroups: [AgentGroupModel]
    var staleHint: String?
    var resetPending: Bool
    var metered: MeteredSummary?
    var appearanceTheme: String
    var abiVersion: UInt32
    var dashboard: DashboardViewModel?
    var historyDetail: HistoryDetailModel?
    var configSettings: ConfigSettingsModel?
    var meteredPrefs: MeteredPrefsModel?
    var installedAgentsScan: InstallScanSnapshotModel?
    var agentUpdates: AgentUpdateReportModel?
    var agentsConfig: AgentsConfigModel?
    var appearancePalette: DashboardPaletteKind
    var appearanceDensity: DashboardDensityKind
    var appearanceShowOfflineBadge: Bool
    var appearanceReduceMotionInApp: Bool
    var tokenModelRows: [TokenModelRowModel]
    var tokenModelsByRange: [[TokenModelRowModel]]
    var widgetVisible: Bool
    var widgetConfig: WidgetConfigModel
    var widgetRawData: Data?
    var revision: UInt64
    var vaultErrorZh: String?
    var prefsWarningZh: String?

    enum CodingKeys: String, CodingKey {
        case planName = "plan_name"
        case provider
        case offline
        case updatedAt = "updated_at"
        case quotaUsed = "quota_used"
        case quotaTotal = "quota_total"
        case tokens
        case history
        case agents
        case models
        case accounts
        case agentGroups = "agent_groups"
        case staleHint = "stale_hint"
        case resetPending = "reset_pending"
        case metered
        case appearanceTheme = "appearance_theme"
        case abiVersion = "abi_version"
        case vaultErrorZh = "vault_error_zh"
        case prefsWarningZh = "prefs_warning_zh"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        planName = try c.decodeIfPresent(String.self, forKey: .planName) ?? "Agent Plan"
        provider = try c.decodeIfPresent(String.self, forKey: .provider) ?? "volcengine"
        offline = try c.decodeIfPresent(Bool.self, forKey: .offline) ?? false
        updatedAt = try c.decodeIfPresent(String.self, forKey: .updatedAt) ?? ""
        quotaUsed = try c.decodeIfPresent(Double.self, forKey: .quotaUsed) ?? 0
        quotaTotal = try c.decodeIfPresent(Double.self, forKey: .quotaTotal) ?? 0
        tokens = try c.decodeIfPresent(TokenTotals.self, forKey: .tokens) ?? .zero
        history = try c.decodeIfPresent([HistoryPoint].self, forKey: .history) ?? []
        agents = try c.decodeIfPresent([AgentModel].self, forKey: .agents) ?? []
        models = try c.decodeIfPresent([ModelShare].self, forKey: .models) ?? []
        accounts = try c.decodeIfPresent([AccountSnapshot].self, forKey: .accounts) ?? []
        agentGroups = []
        staleHint = try c.decodeIfPresent(String.self, forKey: .staleHint)
        resetPending = try c.decodeIfPresent(Bool.self, forKey: .resetPending) ?? false
        metered = nil
        appearanceTheme = try c.decodeIfPresent(String.self, forKey: .appearanceTheme) ?? "system"
        abiVersion = try c.decodeIfPresent(UInt32.self, forKey: .abiVersion) ?? FFIBridge.expectedABIVersion
        dashboard = nil
        historyDetail = nil
        configSettings = nil
        meteredPrefs = nil
        installedAgentsScan = nil
        agentUpdates = nil
        agentsConfig = nil
        appearancePalette = .blue
        appearanceDensity = .bento
        appearanceShowOfflineBadge = true
        appearanceReduceMotionInApp = false
        tokenModelRows = []
        tokenModelsByRange = []
        widgetVisible = true
        widgetConfig = .default
        widgetRawData = nil
        revision = 0
        vaultErrorZh = try c.decodeIfPresent(String.self, forKey: .vaultErrorZh)
        prefsWarningZh = try c.decodeIfPresent(String.self, forKey: .prefsWarningZh)
    }

    init(
        planName: String,
        provider: String,
        offline: Bool,
        updatedAt: String,
        quotaUsed: Double,
        quotaTotal: Double,
        tokens: TokenTotals,
        history: [HistoryPoint],
        agents: [AgentModel],
        models: [ModelShare],
        accounts: [AccountSnapshot] = [],
        agentGroups: [AgentGroupModel] = [],
        staleHint: String? = nil,
        resetPending: Bool = false,
        metered: MeteredSummary? = nil,
        appearanceTheme: String = "system",
        abiVersion: UInt32 = FFIBridge.expectedABIVersion,
        dashboard: DashboardViewModel? = nil,
        historyDetail: HistoryDetailModel? = nil,
        configSettings: ConfigSettingsModel? = nil,
        meteredPrefs: MeteredPrefsModel? = nil,
        installedAgentsScan: InstallScanSnapshotModel? = nil,
        agentUpdates: AgentUpdateReportModel? = nil,
        agentsConfig: AgentsConfigModel? = nil,
        appearancePalette: DashboardPaletteKind = .blue,
        appearanceDensity: DashboardDensityKind = .bento,
        appearanceShowOfflineBadge: Bool = true,
        appearanceReduceMotionInApp: Bool = false,
        tokenModelRows: [TokenModelRowModel] = [],
        tokenModelsByRange: [[TokenModelRowModel]] = [],
        widgetVisible: Bool = true,
        widgetConfig: WidgetConfigModel? = nil,
        widgetRawData: Data? = nil,
        revision: UInt64 = 0,
        vaultErrorZh: String? = nil,
        prefsWarningZh: String? = nil
    ) {
        self.planName = planName
        self.provider = provider
        self.offline = offline
        self.updatedAt = updatedAt
        self.quotaUsed = quotaUsed
        self.quotaTotal = quotaTotal
        self.tokens = tokens
        self.history = history
        self.agents = agents
        self.models = models
        self.accounts = accounts
        self.agentGroups = agentGroups
        self.staleHint = staleHint
        self.resetPending = resetPending
        self.metered = metered
        self.appearanceTheme = appearanceTheme
        self.abiVersion = abiVersion
        self.dashboard = dashboard
        self.historyDetail = historyDetail
        self.configSettings = configSettings
        self.meteredPrefs = meteredPrefs
        self.installedAgentsScan = installedAgentsScan
        self.agentUpdates = agentUpdates
        self.agentsConfig = agentsConfig
        self.appearancePalette = appearancePalette
        self.appearanceDensity = appearanceDensity
        self.appearanceShowOfflineBadge = appearanceShowOfflineBadge
        self.appearanceReduceMotionInApp = appearanceReduceMotionInApp
        self.tokenModelRows = tokenModelRows
        self.tokenModelsByRange = tokenModelsByRange
        let resolvedWidget = widgetConfig ?? WidgetConfigModel(
            visible: widgetVisible, layout: .bar, x: nil, y: nil, width: nil, height: nil
        )
        self.widgetVisible = resolvedWidget.visible
        self.widgetConfig = resolvedWidget
        self.widgetRawData = widgetRawData
        self.revision = revision
        self.vaultErrorZh = vaultErrorZh
        self.prefsWarningZh = prefsWarningZh
    }

    var hasCachedQuotaData: Bool {
        let hasTimestamp = !updatedAt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        return hasTimestamp && (quotaTotal > 0 || !accounts.isEmpty || tokens.total > 0 || !history.isEmpty)
    }

    var quotaFraction: Double {
        guard quotaTotal > 0 else { return 0 }
        return min(1.0, max(0.0, quotaUsed / quotaTotal))
    }

    var isStale: Bool {
        offline || (staleHint?.isEmpty == false) || accounts.contains(where: { $0.isStale })
    }

    /// True only when multiple accounts exist and every single account is offline/stale.
    var allAccountsOfflineAggregate: Bool {
        accounts.count > 1 && accounts.allSatisfy { $0.isStale }
    }

    /// Toolbar displays aggregate offline pill only when all multi-accounts are offline.
    var showsToolbarOfflineSummary: Bool {
        allAccountsOfflineAggregate
    }

    /// Plan card owns the single-account cache pill & timestamp to avoid duplication.
    var showsPlanCardCachePill: Bool {
        isStale || offline
    }

    var primaryAccount: AccountSnapshot? { accounts.first }

    var staleDetail: String {
        if let hint = staleHint, !hint.isEmpty { return hint }
        if let accountHint = primaryAccount?.staleHint, !accountHint.isEmpty { return accountHint }
        if offline && !hasCachedQuotaData { return "当前处于离线状态且暂无可用缓存数据" }
        return "当前显示为最近一次成功查询的缓存数据"
    }

    var updatedLineLabel: String {
        if let hint = primaryAccount?.updatedHint, !hint.isEmpty { return hint }
        return "上次更新 \(DateLabelFormat.mmddHHmm(updatedAt))"
    }

    var desktopCacheLabel: String {
        if offline && !hasCachedQuotaData { return "离线（无缓存）" }
        return "缓存 · \(DateLabelFormat.hhmm(updatedAt))"
    }

    var cachePillLabel: String {
        if offline && !hasCachedQuotaData { return "离线（无缓存）" }
        return "缓存"
    }
    var resetPendingLabel: String { "重置待确认" }

    func quotaWindows() -> [QuotaWindowModel] {
        accounts.first?.windows ?? []
    }

    var effectiveAgentGroups: [AgentGroupModel] {
        let base: [AgentGroupModel]
        if !agentGroups.isEmpty {
            base = agentGroups
        } else {
            base = agents.map { agent in
                AgentGroupModel(
                    id: agent.id,
                    parent: agent,
                    subagents: [],
                    collapsedPhase: agent.phase,
                    rawStatus: agent.phase.rawValue,
                    displayStatus: agent.statusText,
                    waitingForSubagents: false,
                    isOrphan: false
                )
            }
        }
        return OrcaVisibility.visibleGroups(base)
    }
}

enum DateLabelFormat {
    private static let inputFormats: [String] = [
        "yyyy-MM-dd HH:mm", "yyyy-MM-dd HH:mm:ss", "yyyy/MM/dd HH:mm",
        "yyyy-MM-dd'T'HH:mm:ss", "MM-dd HH:mm", "HH:mm"
    ]

    private static func parse(_ raw: String) -> Date? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        let iso = ISO8601DateFormatter()
        if let date = iso.date(from: trimmed) { return date }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = PreviewDeterministicClock.currentTimeZone()
        for format in inputFormats {
            formatter.dateFormat = format
            if let date = formatter.date(from: trimmed) { return date }
        }
        return nil
    }

    static func mmddHHmm(_ raw: String) -> String {
        guard let date = parse(raw) else { return raw.isEmpty ? "-- --:--" : raw }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = PreviewDeterministicClock.currentTimeZone()
        formatter.dateFormat = "MM-dd HH:mm"
        return formatter.string(from: date)
    }

    static func hhmm(_ raw: String) -> String {
        guard let date = parse(raw) else { return "--:--" }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = PreviewDeterministicClock.currentTimeZone()
        formatter.dateFormat = "HH:mm"
        return formatter.string(from: date)
    }
}


/// User-facing Chinese provider labels (never expose raw lowercase provider IDs).
enum ProviderDisplay {
    static func localizedName(_ raw: String) -> String {
        switch raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
        case "volcengine": return "火山方舟"
        case "bailian": return "阿里云百炼"
        case "xiaomi_mimo": return "小米 MiMo"
        case "antigravity": return "Antigravity"
        case "codex": return "Codex"
        case "openai": return "OpenAI"
        case "anthropic": return "Anthropic"
        case "deepseek": return "DeepSeek"
        case "zhipu": return "智谱 GLM"
        case "minimax": return "MiniMax"
        case "": return "未配置"
        default: return "自定义服务商"
        }
    }
}
