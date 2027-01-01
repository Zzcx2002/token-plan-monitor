import Foundation

struct InstalledAgentRecordModel: Equatable, Identifiable {
    let agentId: String
    let displayName: String
    let installed: Bool
    let running: Bool
    let detectedChannel: String
    let primaryTrack: String
    let version: String?
    let versionSource: String?
    let cliVersion: String?
    let desktopVersion: String?
    let binaryPath: String?
    let hookInstalled: Bool
    let hookSupported: Bool
    let hookupCliId: String?

    var id: String { agentId }
}

struct InstallScanSnapshotModel: Equatable {
    let ok: Bool
    let agents: [InstalledAgentRecordModel]
    let detectedHookupClis: [String]
    let spawnCount: Int
    let tierAUs: Int
    let tierBUs: Int
    let tierCUs: Int
}

struct AgentUpdateResultModel: Equatable, Identifiable {
    let agentId: String
    let status: String
    let installedVersion: String?
    let latestVersion: String?
    let updateCommand: String?
    let releaseUrl: String?
    let fromCache: Bool
    let httpStatus: Int?
    let errorReason: String?
    let checkedAtSecs: Double?

    var id: String { agentId }
}

struct AgentUpdateReportModel: Equatable {
    let ok: Bool
    let checkedAtSecs: Double
    let httpRequestsSent: Int
    let results: [AgentUpdateResultModel]
}

struct HookInstallReportModel: Equatable {
    let succeeded: Bool
    let installedAgents: [String]
    let failedAgent: String?
    let errorZh: String?
    let rolledBack: Bool
    let rollbackErrors: [String]
}

struct AgentOnboardResultModel: Equatable {
    let ok: Bool
    let enabledAgents: [String]
    let hookReport: HookInstallReportModel?
    let uninstallHookReport: HookInstallReportModel?
    let detectedHookupClis: [String]
    let zcodeRunning: Bool
    let zcodeBlockMessage: String?
    let revision: UInt64?
    let errorZh: String?

    init(
        ok: Bool,
        enabledAgents: [String],
        hookReport: HookInstallReportModel?,
        uninstallHookReport: HookInstallReportModel? = nil,
        detectedHookupClis: [String],
        zcodeRunning: Bool,
        zcodeBlockMessage: String?,
        revision: UInt64?,
        errorZh: String?
    ) {
        self.ok = ok
        self.enabledAgents = enabledAgents
        self.hookReport = hookReport
        self.uninstallHookReport = uninstallHookReport
        self.detectedHookupClis = detectedHookupClis
        self.zcodeRunning = zcodeRunning
        self.zcodeBlockMessage = zcodeBlockMessage
        self.revision = revision
        self.errorZh = errorZh
    }
}

struct CustomAgentConfigModel: Equatable {
    let agentId: String
    let label: String
    let pattern: String
    var rawDictionaryData: Data? = nil
}

struct AgentsConfigModel: Equatable {
    let enabled: Bool
    let showFloatingIsland: Bool
    let showOnCard: Bool
    let islandShowIdle: Bool
    let monitorOrcaSessions: Bool
    let enabledAgents: [String]
    let customAgents: [CustomAgentConfigModel]

    var customKeywordsCSV: String {
        customAgents.map(\.pattern).filter { !$0.isEmpty }.joined(separator: ", ")
    }
}
