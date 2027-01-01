import Foundation
import SwiftUI

struct AgentCatalogItem: Equatable, Identifiable {
    let agentId: String
    let label: String
    let shortLabel: String
    let brandIcon: String
    let hookupCliId: String?
    let isLocalOnly: Bool
    let isDeferred: Bool
    let defaultUpdateCommand: String?
    let defaultReleaseURL: String?

    var id: String { agentId }
}

/// Complete 21-agent registry mirroring `catalog.rs` and `version_endpoints.rs`.
enum AgentCatalogRegistry {
    static let closedSourceIdeAgents: Set<String> = [
        "cursor", "windsurf", "trae", "qoder", "kiro", "antigravity"
    ]
    static let hookInstallTargetIds: Set<String> = [
        "claude_code", "qwen_code", "gemini_cli", "copilot_cli"
    ]
    static let batchCliOrder: [String] = [
        "claude", "codex", "hermes", "openclaw", "opencode",
        "kimi_code", "minimax_code", "qwen_code", "zcode"
    ]
    static let localOnlyAgentIds: Set<String> = [
        "zcode", "antigravity", "trae", "qoder", "cursor", "windsurf", "kiro"
    ]
    static let deferredAgentIds: Set<String> = [
        "mimo_code", "minimax_code", "dsh"
    ]

    static let allEntries: [AgentCatalogItem] = [
        AgentCatalogItem(agentId: "claude_code", label: "Claude Code", shortLabel: "Claude", brandIcon: "claude_code", hookupCliId: "claude", isLocalOnly: false, isDeferred: false, defaultUpdateCommand: "npm i -g @anthropic-ai/claude-code@latest", defaultReleaseURL: "https://www.npmjs.com/package/@anthropic-ai/claude-code"),
        AgentCatalogItem(agentId: "codex", label: "Codex", shortLabel: "Codex", brandIcon: "codex", hookupCliId: "codex", isLocalOnly: false, isDeferred: false, defaultUpdateCommand: "npm i -g @openai/codex@latest", defaultReleaseURL: "https://www.npmjs.com/package/@openai/codex"),
        AgentCatalogItem(agentId: "antigravity", label: "Antigravity", shortLabel: "Antigravity", brandIcon: "antigravity", hookupCliId: nil, isLocalOnly: true, isDeferred: false, defaultUpdateCommand: nil, defaultReleaseURL: nil),
        AgentCatalogItem(agentId: "mimo_code", label: "MiMo Code", shortLabel: "MiMo", brandIcon: "xiaomi_mimo", hookupCliId: nil, isLocalOnly: false, isDeferred: true, defaultUpdateCommand: nil, defaultReleaseURL: nil),
        AgentCatalogItem(agentId: "cursor", label: "Cursor", shortLabel: "Cursor", brandIcon: "cursor", hookupCliId: nil, isLocalOnly: true, isDeferred: false, defaultUpdateCommand: nil, defaultReleaseURL: nil),
        AgentCatalogItem(agentId: "opencode", label: "OpenCode", shortLabel: "OpenCode", brandIcon: "opencode", hookupCliId: "opencode", isLocalOnly: false, isDeferred: false, defaultUpdateCommand: "npm i -g @opencode/cli@latest", defaultReleaseURL: "https://github.com/anomalyco/opencode/releases/latest"),
        AgentCatalogItem(agentId: "gemini_cli", label: "Gemini CLI", shortLabel: "Gemini", brandIcon: "gemini_cli", hookupCliId: nil, isLocalOnly: false, isDeferred: false, defaultUpdateCommand: "npm i -g @google/gemini-cli@latest", defaultReleaseURL: "https://www.npmjs.com/package/@google/gemini-cli"),
        AgentCatalogItem(agentId: "hermes", label: "Hermes", shortLabel: "Hermes", brandIcon: "hermes", hookupCliId: "hermes", isLocalOnly: false, isDeferred: false, defaultUpdateCommand: "hermes update", defaultReleaseURL: "https://github.com/NousResearch/hermes-agent/releases/latest"),
        AgentCatalogItem(agentId: "trae", label: "Trae", shortLabel: "Trae", brandIcon: "trae", hookupCliId: nil, isLocalOnly: true, isDeferred: false, defaultUpdateCommand: nil, defaultReleaseURL: nil),
        AgentCatalogItem(agentId: "qoder", label: "Qoder", shortLabel: "Qoder", brandIcon: "qoder", hookupCliId: nil, isLocalOnly: true, isDeferred: false, defaultUpdateCommand: nil, defaultReleaseURL: nil),
        AgentCatalogItem(agentId: "openclaw", label: "OpenClaw", shortLabel: "OpenClaw", brandIcon: "openclaw", hookupCliId: "openclaw", isLocalOnly: false, isDeferred: false, defaultUpdateCommand: "npm i -g openclaw@latest", defaultReleaseURL: "https://www.npmjs.com/package/openclaw"),
        AgentCatalogItem(agentId: "windsurf", label: "Windsurf", shortLabel: "Windsurf", brandIcon: "windsurf", hookupCliId: nil, isLocalOnly: true, isDeferred: false, defaultUpdateCommand: nil, defaultReleaseURL: nil),
        AgentCatalogItem(agentId: "kiro", label: "Kiro", shortLabel: "Kiro", brandIcon: "kiro", hookupCliId: nil, isLocalOnly: true, isDeferred: false, defaultUpdateCommand: nil, defaultReleaseURL: nil),
        AgentCatalogItem(agentId: "qwen_code", label: "Qwen Code", shortLabel: "Qwen", brandIcon: "qwen", hookupCliId: "qwen_code", isLocalOnly: false, isDeferred: false, defaultUpdateCommand: "npm i -g @qwen-code/qwen-code@latest", defaultReleaseURL: "https://www.npmjs.com/package/@qwen-code/qwen-code"),
        AgentCatalogItem(agentId: "kimi_code", label: "Kimi Code", shortLabel: "Kimi", brandIcon: "kimi", hookupCliId: "kimi_code", isLocalOnly: false, isDeferred: false, defaultUpdateCommand: "npm i -g @moonshot-ai/kimi-code@latest", defaultReleaseURL: "https://www.npmjs.com/package/@moonshot-ai/kimi-code"),
        AgentCatalogItem(agentId: "zcode", label: "ZCode", shortLabel: "ZCode", brandIcon: "zcode", hookupCliId: "zcode", isLocalOnly: true, isDeferred: false, defaultUpdateCommand: nil, defaultReleaseURL: nil),
        AgentCatalogItem(agentId: "minimax_code", label: "MiniMax Code", shortLabel: "MiniMax", brandIcon: "minimax", hookupCliId: "minimax_code", isLocalOnly: false, isDeferred: true, defaultUpdateCommand: nil, defaultReleaseURL: nil),
        AgentCatalogItem(agentId: "dsh", label: "DeepSeek Harness", shortLabel: "DSH", brandIcon: "deepseek", hookupCliId: nil, isLocalOnly: false, isDeferred: true, defaultUpdateCommand: nil, defaultReleaseURL: nil),
        AgentCatalogItem(agentId: "copilot_cli", label: "GitHub Copilot CLI", shortLabel: "Copilot", brandIcon: "github_copilot", hookupCliId: nil, isLocalOnly: false, isDeferred: false, defaultUpdateCommand: "npm i -g @github/copilot@latest", defaultReleaseURL: "https://www.npmjs.com/package/@github/copilot"),
        AgentCatalogItem(agentId: "cline", label: "Cline", shortLabel: "Cline", brandIcon: "cline", hookupCliId: nil, isLocalOnly: false, isDeferred: false, defaultUpdateCommand: nil, defaultReleaseURL: "https://github.com/cline/cline/releases/latest"),
        AgentCatalogItem(agentId: "roo_code", label: "Roo Code", shortLabel: "Roo", brandIcon: "roo_code", hookupCliId: nil, isLocalOnly: false, isDeferred: false, defaultUpdateCommand: nil, defaultReleaseURL: "https://github.com/RooCodeInc/Roo-Code/releases/latest")
    ]

    static func entry(for agentId: String) -> AgentCatalogItem? {
        allEntries.first { $0.agentId == agentId }
    }

    static func displayLabel(for agentId: String) -> String {
        entry(for: agentId)?.label ?? agentId.replacingOccurrences(of: "_", with: " ")
    }

    static func isLocalOnly(_ agentId: String) -> Bool {
        localOnlyAgentIds.contains(agentId)
    }
}

enum SettingsAgentsBadgeKind: Equatable {
    case amberUpdate
    case neutral
    case honestFailure
}

struct SettingsAgentsBadgeColors: Equatable {
    let foreground: RGBA
    let background: RGBA
    let border: RGBA?

    /// Exact `agents_r12b_state.rs` §2.3 contrast-verified badge colors.
    static func resolve(kind: SettingsAgentsBadgeKind, isDark: Bool, paletteId: DashboardPaletteKind) -> SettingsAgentsBadgeColors {
        let isHC = paletteId == .hc
        let isWarm = paletteId == .warm
        let border = isHC ? RGBA(hex: isDark ? "#8E94A4" : "#5E626E") : nil
        switch (kind, isDark, isHC, isWarm) {
        case (.amberUpdate, false, true, _): return .init(foreground: RGBA(hex: "#783500"), background: RGBA(hex: "#FEF1DC"), border: border)
        case (.amberUpdate, true, true, _): return .init(foreground: RGBA(hex: "#FFE08A"), background: RGBA(hex: "#3A2910"), border: border)
        case (.amberUpdate, false, false, true): return .init(foreground: RGBA(hex: "#8F4200"), background: RGBA(hex: "#FBF0DF"), border: nil)
        case (.amberUpdate, false, false, false): return .init(foreground: RGBA(hex: "#9A4600"), background: RGBA(hex: "#FEF3E2"), border: nil)
        case (.amberUpdate, true, false, _): return .init(foreground: RGBA(hex: "#FFC46B"), background: RGBA(hex: "#382A18"), border: nil)
        case (.neutral, false, true, _): return .init(foreground: RGBA(hex: "#11141B"), background: RGBA(hex: "#EDEEF3"), border: border)
        case (.neutral, true, true, _): return .init(foreground: RGBA(hex: "#ECF0F7"), background: RGBA(hex: "#15161B"), border: border)
        case (.neutral, false, false, _): return .init(foreground: RGBA(hex: "#334155"), background: RGBA(hex: "#EAEEF5"), border: nil)
        case (.neutral, true, false, _): return .init(foreground: RGBA(hex: "#DCE3EE"), background: RGBA(hex: "#1A1D24"), border: nil)
        case (.honestFailure, false, true, _): return .init(foreground: RGBA(hex: "#931422"), background: RGBA(hex: "#FDE8EA"), border: border)
        case (.honestFailure, true, true, _): return .init(foreground: RGBA(hex: "#FFA8AF"), background: RGBA(hex: "#3E1A1F"), border: border)
        case (.honestFailure, false, false, _): return .init(foreground: RGBA(hex: "#B41F2D"), background: RGBA(hex: "#FDECEC"), border: nil)
        case (.honestFailure, true, false, _): return .init(foreground: RGBA(hex: "#FF9AA2"), background: RGBA(hex: "#3D2024"), border: nil)
        }
    }
}

struct AgentStatusBadgeModel: Equatable {
    let label: String
    let kind: SettingsAgentsBadgeKind
    let tooltip: String
    let clickable: Bool
}

struct HookInstallConfirmSpec: Equatable {
    let title: String
    let body: String
    let targets: [String]
}

@MainActor
final class SettingsAgentsStore: ObservableObject {
    @Published var scanSnapshot: InstallScanSnapshotModel? = nil
    @Published var updateReport: AgentUpdateReportModel? = nil
    @Published var enabledAgents: Set<String> = ["claude_code", "codex", "hermes", "openclaw"]
    @Published var masterEnabled: Bool = true
    @Published var showIsland: Bool = true
    @Published var showOnCard: Bool = true
    @Published var islandShowIdle: Bool = true
    @Published var monitorOrca: Bool = true
    @Published var customKeywords: String = ""
    @Published var existingCustomAgents: [CustomAgentConfigModel] = []
    @Published var statusFeedback: String? = nil
    @Published var statusFeedbackIsError: Bool = false
    @Published var isScanning: Bool = false
    @Published var isCheckingUpdates: Bool = false
    @Published var pendingConfirmSpec: HookInstallConfirmSpec? = nil
    @Published private(set) var updateCheckCallCount: Int = 0
    @Published private(set) var lastUpdateCheckForceRefresh: Bool? = nil

    let runtime: FFIBridge.Runtime?

    init(
        runtime: FFIBridge.Runtime? = nil,
        initialScan: InstallScanSnapshotModel? = nil,
        initialUpdates: AgentUpdateReportModel? = nil,
        initialConfig: AgentsConfigModel? = nil
    ) {
        self.runtime = runtime
        self.scanSnapshot = initialScan
        // Strictly nil on startup when caller passes no cached report -> 0 startup HTTP requests.
        self.updateReport = initialUpdates
        if let initialConfig {
            applyConfig(initialConfig)
        }
    }

    func applyConfig(_ config: AgentsConfigModel) {
        masterEnabled = config.enabled
        showIsland = config.showFloatingIsland
        showOnCard = config.showOnCard
        islandShowIdle = config.islandShowIdle
        monitorOrca = config.monitorOrcaSessions
        customKeywords = config.customKeywordsCSV
        existingCustomAgents = config.customAgents
        if !config.enabledAgents.isEmpty {
            enabledAgents = Set(config.enabledAgents)
        }
    }

    func scanRecord(for agentId: String) -> InstalledAgentRecordModel? {
        scanSnapshot?.agents.first { $0.agentId == agentId }
    }

    func updateResult(for agentId: String) -> AgentUpdateResultModel? {
        updateReport?.results.first { $0.agentId == agentId }
    }

    func detectedHookupClis() -> [String] {
        let source = scanSnapshot?.detectedHookupClis ?? []
        return AgentCatalogRegistry.batchCliOrder.filter { source.contains($0) }
    }

    func partitionCatalog() -> (installed: [AgentCatalogItem], uninstalled: [AgentCatalogItem]) {
        var detectedIds: Set<String> = []
        if let snap = scanSnapshot {
            for rec in snap.agents where rec.installed || rec.running {
                detectedIds.insert(rec.agentId)
            }
        }
        var installed: [AgentCatalogItem] = []
        var uninstalled: [AgentCatalogItem] = []
        for entry in AgentCatalogRegistry.allEntries {
            if detectedIds.contains(entry.agentId) {
                installed.append(entry)
            } else {
                uninstalled.append(entry)
            }
        }
        return (installed, uninstalled)
    }

    func pendingHookInstallTargets() -> [String] {
        guard let snap = scanSnapshot else { return [] }
        return snap.agents.compactMap { rec in
            guard (rec.installed || rec.running),
                  rec.hookSupported,
                  !rec.hookInstalled,
                  !AgentCatalogRegistry.closedSourceIdeAgents.contains(rec.agentId),
                  AgentCatalogRegistry.hookInstallTargetIds.contains(rec.agentId)
            else { return nil }
            return rec.agentId
        }
    }

    func makeHookConfirmSpec() -> HookInstallConfirmSpec? {
        let targets = pendingHookInstallTargets()
        guard !targets.isEmpty else { return nil }
        let labels = targets.map { AgentCatalogRegistry.displayLabel(for: $0) }
        return HookInstallConfirmSpec(
            title: "安装 \(targets.count) 个 L1 Hook？",
            body: "将为以下已检测 Agent 原子写入状态 Hook（自动备份 .bak 并支持失败回滚，不修改模型端点）：\n\(labels.joined(separator: "、"))",
            targets: targets
        )
    }

    func step2FooterLabel() -> String {
        "一键带入 9-CLI 接入 (\(detectedHookupClis().count))"
    }

    func installedVersionsMap() -> [String: String] {
        var map: [String: String] = [:]
        guard let snap = scanSnapshot else { return map }
        for rec in snap.agents where (rec.installed || rec.running) {
            if let v = rec.version, !v.isEmpty {
                map[rec.agentId] = v
            }
        }
        return map
    }

    func scanInstalled(homeOverride: String? = nil) {
        isScanning = true
        defer { isScanning = false }
        guard let runtime else {
            statusFeedback = "隔离预览模式，未执行扫描。"
            statusFeedbackIsError = false
            return
        }
        if let snap = runtime.scanInstalledAgents(homeOverride: homeOverride, includeProcesses: true) {
            scanSnapshot = snap
            statusFeedback = "已完成扫描，检测到 \(partitionCatalog().installed.count) 个已装 Agent。"
            statusFeedbackIsError = false
        } else {
            statusFeedback = "扫描已装 Agent 失败。"
            statusFeedbackIsError = true
        }
    }

    /// Manual-only update check (`forceRefresh: false` honors 12h TTL). Never called at startup/idle.
    func checkUpdatesManual(forceRefresh: Bool = false) {
        isCheckingUpdates = true
        defer { isCheckingUpdates = false }
        updateCheckCallCount += 1
        lastUpdateCheckForceRefresh = forceRefresh
        guard let runtime else { return }
        if let report = runtime.checkAgentUpdates(
            installedVersions: installedVersionsMap(),
            forceRefresh: forceRefresh
        ) {
            updateReport = report
            statusFeedback = report.httpRequestsSent > 0
                ? "已完成更新检查。"
                : "已读取本地缓存（12 小时内无需重复联网）。"
            statusFeedbackIsError = false
        } else {
            statusFeedback = "检查更新失败，请检查网络连接。"
            statusFeedbackIsError = true
        }
    }

    @discardableResult
    func applyConfirmedL1Hooks(homeOverride: String? = nil) -> Bool {
        let targets = pendingHookInstallTargets()
        pendingConfirmSpec = nil
        guard !targets.isEmpty else {
            statusFeedback = "没有待安装的 L1 Hook。"
            statusFeedbackIsError = false
            return false
        }
        guard let runtime else {
            statusFeedback = "当前为只读模式，未执行写入。"
            statusFeedbackIsError = true
            return false
        }
        guard let res = runtime.applyAgentOnboard(
            enableAgentIds: targets,
            installHookAgentIds: targets,
            confirmedHookInstall: true,
            homeOverride: homeOverride
        ) else {
            statusFeedback = "安装 L1 Hook 失败，已执行回滚。"
            statusFeedbackIsError = true
            return false
        }
        if res.ok {
            for id in res.enabledAgents {
                enabledAgents.insert(id)
            }
            let count = res.hookReport?.installedAgents.count ?? res.enabledAgents.count
            statusFeedback = "已原子安装 \(count) 个 L1 Hook。"
            statusFeedbackIsError = false
            return true
        }
        statusFeedback = sanitizeErrorZh(res.errorZh)
        statusFeedbackIsError = true
        return false
    }

    func sanitizeErrorZh(_ raw: String?, fallback: String = "安装 L1 Hook 失败，已执行回滚。") -> String {
        guard let raw, !raw.isEmpty else { return fallback }
        let lower = raw.lowercased()
        let rawMarkers = [
            "d-40", "d-62", "_", "os error", "access is denied", "permissiondenied",
            "httperror", "http error", "timed out", "timeout", "connection refused",
            "connectionrefused", "dns", "tls", "ssl", "reqwest", "hyper", "ureq",
            "io::error", "broken pipe", "eof", "no such file"
        ]
        if rawMarkers.contains(where: { lower.contains($0) }) {
            return fallback
        }
        let hasCJK = raw.unicodeScalars.contains { (0x4E00...0x9FFF).contains($0.value) }
        return hasCJK ? raw : fallback
    }

    func resolveStatusBadge(for agentId: String) -> AgentStatusBadgeModel? {
        if let res = updateResult(for: agentId) {
            switch res.status.lowercased() {
            case "update_available":
                let ver = res.latestVersion ?? ""
                let label = ver.isEmpty ? "有更新" : "有更新 v\(ver)"
                let tip = res.updateCommand.map { "发现新版本，点击复制命令：\($0)" }
                    ?? res.releaseUrl.map { "发现新版本，点击打开 Release：\($0)" }
                    ?? "发现新版本（不静默升级）"
                return AgentStatusBadgeModel(label: label, kind: .amberUpdate, tooltip: tip, clickable: true)
            case "up_to_date":
                return AgentStatusBadgeModel(label: "已是最新", kind: .neutral, tooltip: "已向官方源核验", clickable: false)
            case "latest_only":
                let ver = res.latestVersion ?? ""
                return AgentStatusBadgeModel(label: ver.isEmpty ? "已查最新" : "最新 v\(ver)", kind: .neutral, tooltip: "仅查询最新版本", clickable: false)
            case "local_only":
                return AgentStatusBadgeModel(label: "仅本地", kind: .neutral, tooltip: "闭源桌面应用，零联网更新检查", clickable: false)
            case "deferred":
                return AgentStatusBadgeModel(label: "暂缓", kind: .neutral, tooltip: "公开更新源待核实，暂不联网请求", clickable: false)
            case "offline":
                let reason = sanitizeErrorZh(res.errorReason, fallback: "网络不可达或超时")
                return AgentStatusBadgeModel(label: "离线", kind: .honestFailure, tooltip: "原因：\(reason)", clickable: false)
            case "check_failed":
                let reason = sanitizeErrorZh(res.errorReason, fallback: "远端返回异常响应")
                return AgentStatusBadgeModel(label: "检查失败", kind: .honestFailure, tooltip: "原因：\(reason)", clickable: false)
            default:
                break
            }
        }
        if AgentCatalogRegistry.isLocalOnly(agentId) {
            return AgentStatusBadgeModel(label: "仅本地", kind: .neutral, tooltip: "闭源桌面应用，仅本地状态监控", clickable: false)
        }
        return nil
    }

    @discardableResult
    func performManualUpdateAction(
        for agentId: String,
        copyHandler: (String) -> Void,
        openURLHandler: (URL) -> Bool
    ) -> Bool {
        let upd = updateResult(for: agentId)
        let entry = AgentCatalogRegistry.entry(for: agentId)
        if let cmd = (upd?.updateCommand ?? entry?.defaultUpdateCommand)?.trimmingCharacters(in: .whitespacesAndNewlines),
           !cmd.isEmpty
        {
            copyHandler(cmd)
            statusFeedback = "已复制更新命令：\(cmd)"
            statusFeedbackIsError = false
            return true
        }
        if let rawURL = (upd?.releaseUrl ?? entry?.defaultReleaseURL)?.trimmingCharacters(in: .whitespacesAndNewlines),
           rawURL.hasPrefix("https://"),
           let url = URL(string: rawURL)
        {
            copyHandler(rawURL)
            let opened = openURLHandler(url)
            statusFeedback = opened ? "已打开并复制 Release 链接" : "已复制 Release 链接"
            statusFeedbackIsError = false
            return true
        }
        statusFeedback = "该应用暂无可用更新命令或公开 Release 链接。"
        statusFeedbackIsError = false
        return false
    }

    @discardableResult
    func bringDetectedClisToHookup(
        hookupStore: HookupStore? = nil,
        onSwitchToHookup: (([String]) -> Void)? = nil
    ) -> Bool {
        let detected = detectedHookupClis()
        guard !detected.isEmpty else { return false }
        if let hookupStore {
            hookupStore.selectedIds = Set(detected)
            hookupStore.resultBannerText = "已从 Agent 监控带入 \(detected.count) 个已装 CLI。"
            hookupStore.resultBannerTone = "ok"
        }
        onSwitchToHookup?(detected)
        return true
    }

    func saveMonitoringSettings() {
        guard let runtime else {
            statusFeedback = "隔离预览模式，已更新界面状态。"
            statusFeedbackIsError = false
            return
        }
        let resp = runtime.saveAgentsMonitoringConfig(
            enabledAgents: Array(enabledAgents),
            masterEnabled: masterEnabled,
            showIsland: showIsland,
            showOnCard: showOnCard,
            islandShowIdle: islandShowIdle,
            monitorOrca: monitorOrca,
            customKeywords: customKeywords,
            existingCustomAgents: existingCustomAgents
        )
        if (resp["ok"] as? Bool) == true {
            statusFeedback = "已保存监控设置。"
            statusFeedbackIsError = false
        } else {
            statusFeedback = sanitizeErrorZh(resp["error_zh"] as? String)
            statusFeedbackIsError = true
        }
    }

    static func formatVersionLabel(_ raw: String?) -> String {
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines),
              !trimmed.isEmpty
        else { return "—" }
        return (trimmed.hasPrefix("v") || trimmed.hasPrefix("V")) ? trimmed : "v\(trimmed)"
    }
}
