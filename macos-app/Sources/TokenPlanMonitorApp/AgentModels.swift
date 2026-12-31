import Foundation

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

    var shortPillLabel: String {
        switch self {
        case .running: return "运行中"
        case .waitingApproval: return "待审批"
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

    /// Only running / waiting_approval mount an active animation timeline.
    var isPulsing: Bool {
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

    /// Option B 5-state pure vector icon mapping.
    func d62IconKind(compact: Bool) -> PhaseIconKind {
        switch self {
        case .running: return .runningArc
        case .waitingApproval: return compact ? .waitingCompact : .waitingApprovalSonar
        case .waiting: return .waitingDots
        case .completed: return .completedCheck
        case .error: return .errorCross
        case .idle: return .idleStatic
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
    let remoteHost: String?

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
        case remoteHost = "remote_host"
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
        remoteHost = try c.decodeIfPresent(String.self, forKey: .remoteHost)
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
        source: String = "",
        remoteHost: String? = nil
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
        self.remoteHost = remoteHost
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
