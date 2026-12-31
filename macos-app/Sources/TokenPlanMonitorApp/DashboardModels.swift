import Foundation

enum DashboardDensityKind: String, Equatable {
    case bento
    case classic

    init(raw: String?) {
        self = raw?.lowercased() == "classic" ? .classic : .bento
    }
}

enum DashboardPaletteKind: String, Equatable, CaseIterable {
    case blue, graphite, indigo, teal, warm, hc

    init(raw: String?) {
        self = Self(rawValue: (raw ?? "").lowercased()) ?? .blue
    }
}

struct DashboardUIPrefsModel: Equatable {
    var density: DashboardDensityKind = .bento
    var palette: DashboardPaletteKind = .blue
}

struct DashboardDimsModel: Equatable {
    let input: Int
    let output: Int
    let cacheRead: Int
    let total: Int

    static let zero = DashboardDimsModel(input: 0, output: 0, cacheRead: 0, total: 0)
}

struct HeroDashboardSummaryModel: Equatable {
    let effectiveDailyBudget: String?
    let todayCost: String
    let todayCacheSaved: String
    let dailyBudgetPct: Double?
    let lowestRemainingPct: Double?
    let lowestAccountName: String
    let lowestWindowLabel: String
    let lowestTone: String
    let nearestResetLabel: String
    let activeAgentCount: Int
    let activeSubagentCount: Int
    let totalAgentCount: Int
}

struct WindowKpiSummaryModel: Equatable {
    let dims: DashboardDimsModel
    let totalTokens: Int
    let requests: Int
    let cost: String
    let cacheSavedCost: String
    let cacheHitRatePct: Double
    let activeModels: Int
    let activeSources: Int
    let tokensDeltaPct: Double?
    let costDeltaPct: Double?
    let cacheHitDeltaPct: Double?
    let activeModelsDeltaPct: Double?
    let dailyAvgCost: String
    let sparkTokens: [Double]
    let sparkCost: [Double]
    let sparkCacheHit: [Double]
    let sparkActivity: [Double]
}

struct HourlyPointModel: Equatable {
    let dims: DashboardDimsModel
    let cost: String
    let cacheSaved: String
    let requests: Int
}

enum HeatmapTierKind: String, Equatable {
    case beforeCollection = "BeforeCollection"
    case zero = "Zero"
    case level1 = "Level1"
    case level2 = "Level2"
    case level3 = "Level3"
    case level4 = "Level4"

    init(raw: String?) {
        switch (raw ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
        case "zero": self = .zero
        case "level1", "level_1": self = .level1
        case "level2", "level_2": self = .level2
        case "level3", "level_3": self = .level3
        case "level4", "level_4": self = .level4
        default: self = .beforeCollection
        }
    }
}

struct HeatmapDayCellModel: Equatable {
    let date: String
    let totalTokens: Int
    let costF64: Double
    let requests: Int
    let tier: HeatmapTierKind
}

struct ModelDictEntryModel: Equatable {
    let modelKey: String
    let displayName: String
    let brandId: String
}

struct SourceDictEntryModel: Equatable {
    let sourceId: String
    let label: String
}

struct DailyModelSourceCellModel: Equatable {
    let dayOffset: Int
    let sourceIdx: Int
    let modelIdx: Int
    let requests: Int
    let dims: DashboardDimsModel
    let costF64: Double
    let cacheSavedF64: Double
}

struct HourlyModelSourceCellModel: Equatable {
    let hour: Int
    let sourceIdx: Int
    let modelIdx: Int
    let requests: Int
    let dims: DashboardDimsModel
    let costF64: Double
    let cacheSavedF64: Double
}

struct DashboardViewModel: Equatable {
    let uiPrefs: DashboardUIPrefsModel
    let hero: HeroDashboardSummaryModel
    let windows: [WindowKpiSummaryModel]
    let todayHourly: [HourlyPointModel]
    let earliestDay: String?
    let heatmap: [HeatmapDayCellModel]
    let modelDict: [ModelDictEntryModel]
    let sourceDict: [SourceDictEntryModel]
    let dailyCells: [DailyModelSourceCellModel]
    let hourlyCells: [HourlyModelSourceCellModel]
}

struct MeteredHistoryPointModel: Equatable {
    let bucket: String
    let isOfficial: Bool
    let cost: String
    let tokens: Int
    let cacheRatePct: Double
    let dims: TokenTotals
}

struct AccountOptionModel: Equatable {
    let id: String
    let label: String
}

struct HistoryCycleSampleModel: Equatable {
    let timestampLabel: String
    let xNorm: Double
    let remainingPct: Double
    let usedPct: Double
    let absoluteLabel: String?
}

struct HistoryCycleModel: Equatable {
    let accountId: String?
    let samples: [HistoryCycleSampleModel]
}

struct HistoryDetailModel: Equatable {
    let currencySymbol: String
    let cycles: [HistoryCycleModel]
    let resetMarksX: [Double]
    let thresholdPct: Double
    let meteredPoints: [MeteredHistoryPointModel]
    let meteredPointsByAccount: [String: [MeteredHistoryPointModel]]
    let meteredAccountOptions: [AccountOptionModel]
    let dailyBudget: Double?
    let unitLabel: String?
}

struct AlertSettingsModel: Equatable {
    let enabled: Bool
    let thresholdPercent: Int
    let notifyOnReset: Bool
}

struct TokenModelRowModel: Equatable, Identifiable {
    let modelKey: String
    let displayName: String
    let brandId: String
    let sourceId: String
    let sourceLabel: String
    let requests: Int
    let dims: DashboardDimsModel

    var id: String { "\(sourceId):\(modelKey)" }

    var cacheHitRatePct: Double {
        let denom = dims.input + dims.cacheRead
        guard denom > 0 else { return 0 }
        return Double(dims.cacheRead) / Double(denom) * 100.0
    }
}

struct PlanAccountConfigModel: Equatable {
    let accountId: String
    let provider: String
    let region: String
    let label: String
    let enabled: Bool
    let planScope: String
    var planTierOverride: String? = nil
}

struct ConfigSettingsModel: Equatable {
    let provider: String
    let region: String
    let refreshMinutes: Int
    let alert: AlertSettingsModel
    let accounts: [PlanAccountConfigModel]
    let activeTargetId: String
    let overviewMode: String
    let rawDictionaryData: Data?
}

struct MeteredAccountConfigModel: Equatable {
    let accountId: String
    let provider: String
    let label: String
    let enabled: Bool
    let region: String
    let baseUrl: String
    let reusePlanCredentials: Bool
    let currency: String
    let dailyBudget: String?
    let monthlyBudget: String?
    let balanceAlertThreshold: String?
    let spike10mThreshold: String?
    let proxyInjectKey: Bool
    let refreshMinutes: Int
    let allowUnauthenticatedPassthrough: Bool
}

struct MeteredProxyConfigModel: Equatable {
    let enabled: Bool
    let port: Int
    let injectStreamUsage: Bool
}

struct MeteredLogReaderConfigModel: Equatable {
    let enabled: Bool
    let claudeEnabled: Bool
    let codexEnabled: Bool
    let antigravityEnabled: Bool
    let mimocodeEnabled: Bool
    let opencodeEnabled: Bool
    let hermesEnabled: Bool
    let openclawEnabled: Bool
    let orcaEnabled: Bool
}

struct FxConversionConfigModel: Equatable {
    let enabled: Bool
    let targetCurrency: String
    let rates: [String: String]
}

struct MeteredPrefsModel: Equatable {
    let schemaVersion: Int
    let accounts: [MeteredAccountConfigModel]
    let proxy: MeteredProxyConfigModel
    let logReader: MeteredLogReaderConfigModel
    let fx: FxConversionConfigModel
    let alertEnabled: Bool
    let proxyRespectEnvProxy: Bool
    let rawDictionaryData: Data?
}
