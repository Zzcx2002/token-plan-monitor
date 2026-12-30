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

struct HistoryPoint: Codable, Equatable, Identifiable {
    let label: String
    let input: Int
    let output: Int
    let cacheRead: Int

    var id: String { label }

    enum CodingKeys: String, CodingKey {
        case label
        case input
        case output
        case cacheRead = "cache_read"
    }

    var total: Int { input + output + cacheRead }
}

struct ModelShare: Codable, Equatable, Identifiable {
    let name: String
    let share: Double
    let tokens: Int

    var id: String { name }
}

enum AgentPhaseKind: String, Codable, CaseIterable {
    case running
    case waitingApproval = "waiting_approval"
    case waiting
    case completed
    case error
    case idle

    init(rawStatus: String?) {
        let normalized = (rawStatus ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        switch normalized {
        case "running", "active", "thinking", "working":
            self = .running
        case "waiting_approval", "waitingapproval", "approval", "waiting-approval":
            self = .waitingApproval
        case "waiting":
            self = .waiting
        case "completed", "done", "finished":
            self = .completed
        case "error", "failed":
            self = .error
        default:
            self = .idle
        }
    }

    var statusLabel: String {
        switch self {
        case .running: return "运行中"
        case .waitingApproval: return "等待审批"
        case .waiting: return "等待中"
        case .completed: return "已完成"
        case .error: return "错误"
        case .idle: return "空闲"
        }
    }

    /// Only running / waiting_approval tick the elapsed clock (`D-53a`).
    var isTicking: Bool {
        self == .running || self == .waitingApproval
    }

    var isActive: Bool {
        self == .running || self == .waitingApproval || self == .waiting
    }

    var phaseIconKind: PhaseIconKind {
        switch self {
        case .running: return .runningArc
        case .waitingApproval: return .waitingApprovalSonar
        case .waiting: return .waitingCompact
        case .error: return .errorCross
        case .completed, .idle: return .idleStatic
        }
    }
}

struct AgentModel: Decodable, Equatable, Identifiable {
    let id: String
    let title: String
    let brandId: String
    let role: String
    let roleBadge: String
    let workspace: String
    let statusText: String
    let phase: AgentPhaseKind
    let elapsedLabel: String
    let elapsedBaseSecs: Int?
    let tokens: TokenTotals
    let isBot: Bool
    let isBotDirect: Bool
    let isSubagent: Bool
    let isOrca: Bool
    let isOrphan: Bool
    let subagentCount: Int
    let summary: String
    let source: String

    enum CodingKeys: String, CodingKey {
        case id
        case name
        case title
        case brandId = "brand_id"
        case role
        case roleBadge = "role_badge"
        case workspace
        case status
        case phase
        case statusText = "status_text"
        case elapsed
        case elapsedLabel = "elapsed_label"
        case elapsedBaseSecs = "elapsed_base_secs"
        case tokens
        case isBot = "is_bot"
        case isBotDirect = "is_bot_direct"
        case isSubagent = "is_subagent"
        case isOrca = "is_orca"
        case isOrphan = "is_orphan"
        case subagentCount = "subagent_count"
        case summary
        case source
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let decodedId = try c.decodeIfPresent(String.self, forKey: .id) ?? "agent"
        id = decodedId
        let decodedTitle = try c.decodeIfPresent(String.self, forKey: .title)
            ?? c.decodeIfPresent(String.self, forKey: .name)
            ?? decodedId
        title = decodedTitle
        brandId = try c.decodeIfPresent(String.self, forKey: .brandId) ?? decodedId
        let decodedRole = try c.decodeIfPresent(String.self, forKey: .role) ?? ""
        role = decodedRole
        roleBadge = try c.decodeIfPresent(String.self, forKey: .roleBadge)
            ?? AgentRoleBadge.derive(role: decodedRole, isOrphan: false)
        workspace = try c.decodeIfPresent(String.self, forKey: .workspace) ?? ""
        let phaseRaw = try c.decodeIfPresent(String.self, forKey: .phase)
            ?? c.decodeIfPresent(String.self, forKey: .status)
            ?? "idle"
        phase = AgentPhaseKind(rawStatus: phaseRaw)
        let decodedElapsed = try c.decodeIfPresent(String.self, forKey: .elapsedLabel)
            ?? c.decodeIfPresent(String.self, forKey: .elapsed)
            ?? ""
        elapsedLabel = decodedElapsed
        elapsedBaseSecs = try c.decodeIfPresent(Int.self, forKey: .elapsedBaseSecs)
        tokens = try c.decodeIfPresent(TokenTotals.self, forKey: .tokens) ?? .zero
        let decodedBot = try c.decodeIfPresent(Bool.self, forKey: .isBot) ?? false
        isBot = decodedBot
        isBotDirect = try c.decodeIfPresent(Bool.self, forKey: .isBotDirect) ?? decodedBot
        isSubagent = try c.decodeIfPresent(Bool.self, forKey: .isSubagent) ?? false
        isOrca = try c.decodeIfPresent(Bool.self, forKey: .isOrca) ?? false
        isOrphan = try c.decodeIfPresent(Bool.self, forKey: .isOrphan) ?? false
        subagentCount = try c.decodeIfPresent(Int.self, forKey: .subagentCount) ?? 0
        summary = try c.decodeIfPresent(String.self, forKey: .summary) ?? ""
        statusText = try c.decodeIfPresent(String.self, forKey: .statusText) ?? phase.statusLabel
        source = try c.decodeIfPresent(String.self, forKey: .source) ?? ""
    }

    init(
        id: String,
        title: String,
        brandId: String? = nil,
        role: String,
        roleBadge: String? = nil,
        workspace: String = "",
        statusText: String? = nil,
        phase: AgentPhaseKind,
        elapsedLabel: String = "",
        elapsedBaseSecs: Int? = nil,
        tokens: TokenTotals = .zero,
        isBot: Bool = false,
        isBotDirect: Bool? = nil,
        isSubagent: Bool = false,
        isOrca: Bool = false,
        isOrphan: Bool = false,
        subagentCount: Int = 0,
        summary: String = "",
        source: String = ""
    ) {
        self.id = id
        self.title = title
        self.brandId = brandId ?? id
        self.role = role
        self.roleBadge = roleBadge ?? AgentRoleBadge.derive(role: role, isOrphan: isOrphan)
        self.workspace = workspace
        self.phase = phase
        self.statusText = statusText ?? phase.statusLabel
        self.elapsedLabel = elapsedLabel
        self.elapsedBaseSecs = elapsedBaseSecs
        self.tokens = tokens
        self.isBot = isBot
        self.isBotDirect = isBotDirect ?? isBot
        self.isSubagent = isSubagent
        self.isOrca = isOrca
        self.isOrphan = isOrphan
        self.subagentCount = subagentCount
        self.summary = summary
        self.source = source
    }

    var elapsedSecondsBase: Int? {
        if let base = elapsedBaseSecs { return base }
        return AgentElapsedFormatter.parse(elapsedLabel)
    }
}

enum AgentRoleBadge {
    private static let chineseAlias: [String: String] = [
        "explore": "探索", "explorer": "探索", "search": "探索",
        "research": "调研", "investigator": "调研",
        "plan": "规划", "planner": "规划", "architect": "规划",
        "review": "审查", "reviewer": "审查", "audit": "审查",
        "verify": "验证", "verifier": "验证", "qa": "验证",
        "debug": "调试", "debugger": "调试",
        "worker": "执行", "exec": "执行", "coder": "执行", "general": "执行",
        "command": "命令", "shell": "命令", "cli": "命令",
        "product": "产品", "pm": "产品",
        "design": "设计", "designer": "设计", "ui": "设计"
    ]

    /// Pure Chinese 2–3 character badge; never emits a bare single `"主"` placeholder.
    static func derive(role: String, isOrphan: Bool) -> String {
        let trimmed = role.trimmingCharacters(in: .whitespacesAndNewlines)
        if (2...3).contains(trimmed.count),
           trimmed.unicodeScalars.allSatisfy({ (0x4E00...0x9FFF).contains($0.value) })
        {
            if trimmed == "主" { return isOrphan ? "子代理" : "主代理" }
            return trimmed
        }
        if trimmed == "主代理" || trimmed == "子代理" { return trimmed }
        let lower = trimmed.lowercased()
        if let mapped = chineseAlias[lower] { return mapped }
        for word in lower.split(whereSeparator: { !$0.isLetter }) {
            if let mapped = chineseAlias[String(word)] { return mapped }
        }
        return isOrphan ? "子代理" : "子代理"
    }
}

enum AgentElapsedFormatter {
    /// Format elapsed seconds as `MM:SS` or `HhMM` (`D-53a`).
    static func format(totalSeconds: Int) -> String {
        let clamped = max(0, totalSeconds)
        if clamped < 3600 {
            return String(format: "%02d:%02d", clamped / 60, clamped % 60)
        }
        return "\(clamped / 3600)h\(String(format: "%02d", (clamped % 3600) / 60))"
    }

    static func parse(_ label: String) -> Int? {
        let trimmed = label.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        if let hRange = trimmed.range(of: "h") {
            let hours = Int(trimmed[..<hRange.lowerBound]) ?? 0
            let mins = Int(trimmed[hRange.upperBound...]) ?? 0
            return hours * 3600 + mins * 60
        }
        let parts = trimmed.split(separator: ":")
        if parts.count == 2, let m = Int(parts[0]), let s = Int(parts[1]) {
            return m * 60 + s
        }
        return nil
    }

    static func liveLabel(for agent: AgentModel, tickDeltaSeconds: Int) -> String {
        guard agent.phase.isTicking else { return "—" }
        if let base = agent.elapsedSecondsBase {
            return format(totalSeconds: base + max(0, tickDeltaSeconds))
        }
        if !agent.elapsedLabel.isEmpty { return agent.elapsedLabel }
        return format(totalSeconds: max(0, tickDeltaSeconds))
    }
}

struct AgentGroupModel: Equatable, Identifiable {
    let id: String
    var parent: AgentModel?
    var subagents: [AgentModel]
    var collapsedPhase: AgentPhaseKind
    var rawStatus: String
    var displayStatus: String
    var waitingForSubagents: Bool
    var isOrphan: Bool

    var activeSubagentCount: Int {
        subagents.filter { $0.phase.isActive }.count
    }

    var summaryLine: String {
        if let parentSummary = parent?.summary, !parentSummary.isEmpty, parent?.subagentCount ?? 0 > 0 {
            return parentSummary
        }
        if subagents.isEmpty { return "" }
        return "\(subagents.count) 个子代理活跃"
    }

    var isSilentOrca: Bool {
        if let parent, parent.isOrca, !parent.phase.isActive {
            return subagents.allSatisfy { !$0.phase.isActive }
        }
        if parent == nil {
            return subagents.allSatisfy { $0.isOrca && !$0.phase.isActive }
        }
        return false
    }
}

/// 5-layer silent Orca Bot defense (`D-27`): silent bots never occupy Overview / Island / Desktop Card.
enum OrcaVisibility {
    static let defenseLayers = 5

    static func isSilent(_ agent: AgentModel) -> Bool {
        agent.isOrca && !agent.phase.isActive
    }

    static func visibleGroups(_ groups: [AgentGroupModel]) -> [AgentGroupModel] {
        // Layer 1: silent Orca parent with all silent children drops the entire group.
        var filtered = groups.filter { !$0.isSilentOrca }
        // Layer 2: drop silent direct Orca agents from parent slots.
        filtered = filtered.compactMap { group in
            var next = group
            if let parent = next.parent, isSilent(parent), !parent.isBotDirect {
                next.parent = nil
                next.isOrphan = next.isOrphan || next.subagents.isEmpty
            }
            if let parent = next.parent, isSilent(parent) {
                next.parent = nil
                next.isOrphan = true
            }
            return next
        }
        // Layer 3: filter silent Orca children.
        filtered = filtered.map { group in
            var next = group
            next.subagents = next.subagents.filter { !isSilent($0) }
            return next
        }
        // Layer 4: drop groups with no parent and no visible children.
        filtered = filtered.filter { $0.parent != nil || !$0.subagents.isEmpty }
        // Layer 5: orphan rows keep zero fake parent and are represented by their real children only.
        return filtered.map { group in
            var next = group
            if next.isOrphan, let parent = next.parent, parent.isOrphan {
                next.parent = nil
            }
            return next
        }
    }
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

    enum CodingKeys: String, CodingKey {
        case id, label, tone, risk
        case remainingPercent = "remaining_percent"
        case usedPercent = "used_percent"
        case resetLabel = "reset_label"
        case resetPending = "reset_pending"
        case thresholdPercent = "threshold_percent"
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
        thresholdPercent: Double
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
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let label = try c.decodeIfPresent(String.self, forKey: .label) ?? "窗口"
        id = try c.decodeIfPresent(String.self, forKey: .id) ?? label
        self.label = label
        let used = try c.decodeIfPresent(Double.self, forKey: .usedPercent) ?? 0
        usedPercent = used
        remainingPercent = try c.decodeIfPresent(Double.self, forKey: .remainingPercent)
            ?? max(0, 100 - used)
        let reset = try c.decodeIfPresent(String.self, forKey: .resetLabel) ?? ""
        resetLabel = reset
        resetPending = try c.decodeIfPresent(Bool.self, forKey: .resetPending)
            ?? reset.contains("待确认")
        tone = try c.decodeIfPresent(String.self, forKey: .tone) ?? "ok"
        risk = try c.decodeIfPresent(String.self, forKey: .risk) ?? "ok"
        thresholdPercent = try c.decodeIfPresent(Double.self, forKey: .thresholdPercent) ?? 10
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

    enum CodingKeys: String, CodingKey {
        case id, name, brandId = "brand_id", provider, windows, lastError = "last_error"
        case isStale = "is_stale"
        case staleHint = "stale_hint"
        case updatedHint = "updated_hint"
        case vaultSaved = "vault_saved"
        case vaultMaskedSuffix = "vault_masked_suffix"
        case vaultAkMaskedSuffix = "vault_ak_masked_suffix"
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
        vaultAkMaskedSuffix: String? = nil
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
    }
}

struct MeteredSummary: Equatable {
    var enabled: Bool
    var todayCost: String
    var currencySymbol: String
    var todayTokens: Int
    var liveTokS: Int
    var accounts: [String]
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
        abiVersion: UInt32 = FFIBridge.expectedABIVersion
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
    }

    var quotaFraction: Double {
        guard quotaTotal > 0 else { return 0 }
        return min(1.0, max(0.0, quotaUsed / quotaTotal))
    }

    var isStale: Bool {
        offline || (staleHint?.isEmpty == false) || accounts.contains(where: { $0.isStale })
    }

    var primaryAccount: AccountSnapshot? { accounts.first }

    var staleDetail: String {
        if let hint = staleHint, !hint.isEmpty { return hint }
        if let accountHint = primaryAccount?.staleHint, !accountHint.isEmpty { return accountHint }
        return "当前显示为最近一次成功查询的缓存数据"
    }

    var updatedLineLabel: String {
        if let hint = primaryAccount?.updatedHint, !hint.isEmpty { return hint }
        return "上次更新 \(DateLabelFormat.mmddHHmm(updatedAt))"
    }

    var desktopCacheLabel: String {
        "缓存 · \(DateLabelFormat.hhmm(updatedAt))"
    }

    var cachePillLabel: String { "缓存" }
    var resetPendingLabel: String { "重置待确认" }

    func quotaWindows() -> [QuotaWindowModel] {
        if let acc = accounts.first, !acc.windows.isEmpty {
            return acc.windows
        }
        let remaining = max(0, min(100, (1.0 - quotaFraction) * 100))
        return [
            QuotaWindowModel(
                id: "5h", label: "5 小时", remainingPercent: remaining,
                usedPercent: 100 - remaining, resetLabel: "重置待确认",
                resetPending: resetPending, tone: "ok", risk: remaining < 20 ? "warning" : "ok",
                thresholdPercent: 10
            ),
            QuotaWindowModel(
                id: "7d", label: "每周", remainingPercent: max(0, remaining - 12),
                usedPercent: min(100, 100 - max(0, remaining - 12)), resetLabel: "重置待确认",
                resetPending: resetPending, tone: "ok", risk: "ok", thresholdPercent: 10
            ),
            QuotaWindowModel(
                id: "30d", label: "每月", remainingPercent: max(0, remaining - 24),
                usedPercent: min(100, 100 - max(0, remaining - 24)), resetLabel: "重置待确认",
                resetPending: resetPending, tone: "ok", risk: "ok", thresholdPercent: 10
            )
        ]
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
        formatter.timeZone = TimeZone.current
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
        formatter.timeZone = TimeZone.current
        formatter.dateFormat = "MM-dd HH:mm"
        return formatter.string(from: date)
    }

    static func hhmm(_ raw: String) -> String {
        guard let date = parse(raw) else { return "--:--" }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = TimeZone.current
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
