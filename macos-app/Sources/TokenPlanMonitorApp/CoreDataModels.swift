import Foundation

struct TokenTotals: Codable, Equatable, Hashable {
    let input: Int
    let output: Int
    let cacheRead: Int
    var cacheWrite: Int = 0

    enum CodingKeys: String, CodingKey {
        case input
        case output
        case cacheRead = "cache_read"
        case cacheWrite = "cache_write"
    }

    init(input: Int, output: Int, cacheRead: Int, cacheWrite: Int = 0) {
        self.input = input
        self.output = output
        self.cacheRead = cacheRead
        self.cacheWrite = cacheWrite
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        input = try c.decodeIfPresent(Int.self, forKey: .input) ?? 0
        output = try c.decodeIfPresent(Int.self, forKey: .output) ?? 0
        cacheRead = try c.decodeIfPresent(Int.self, forKey: .cacheRead) ?? 0
        cacheWrite = try c.decodeIfPresent(Int.self, forKey: .cacheWrite) ?? 0
    }

    var total: Int { input + output + cacheRead }

    /// Matches `tpm-core::runtime::state_m3::cache_hit_rate` (`D4-P2-14`): denominator includes `cache_write`.
    static func cacheHitRatePct(input: Int, cacheRead: Int, cacheWrite: Int = 0) -> Double {
        let denom = max(0, input) + max(0, cacheRead) + max(0, cacheWrite)
        guard denom > 0 else { return 0.0 }
        return Double(max(0, cacheRead)) / Double(denom) * 100.0
    }

    var cacheHitRatePct: Double {
        Self.cacheHitRatePct(input: input, cacheRead: cacheRead, cacheWrite: cacheWrite)
    }

    static let zero = TokenTotals(input: 0, output: 0, cacheRead: 0, cacheWrite: 0)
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
    var planScope: String? = nil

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
        case planScope = "plan_scope"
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
        planTierSource: String? = nil,
        planScope: String? = nil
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
        self.planScope = planScope
    }
}
