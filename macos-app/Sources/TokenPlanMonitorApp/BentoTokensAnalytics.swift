import Foundation
import SwiftUI

struct BentoTrendBucket: Equatable, Identifiable {
    let id: Int
    let label: String
    var input: Int
    var output: Int
    var cacheRead: Int
    var cost: Double
    var requests: Int

    var total: Int { input + output + cacheRead }
}

struct BentoModelShareSlice: Equatable, Identifiable {
    let id: String
    let modelKey: String?
    let displayName: String
    let brandId: String
    let tokens: Int
    let sharePct: Double
}

struct BentoFilteredKpiTotals: Equatable {
    let tokens: Int
    let cost: Double
    let cacheHitPct: Double
    let activeModels: Int
}

/// Pure range-, source-, and model-scoped analytics + JSON export builder for `BentoTokensViews` (`P1-2`).
enum BentoTokensAnalytics {
    static let rangeLabels = ["24h", "7d", "30d", "90d"]

    static func rangeDaySpan(selectedRange: Int) -> Int {
        switch selectedRange {
        case 0: return 1
        case 1: return 7
        case 2: return 30
        default: return 90
        }
    }

    static func rangeLabel(selectedRange: Int) -> String {
        guard selectedRange >= 0, selectedRange < rangeLabels.count else { return "90d" }
        return rangeLabels[selectedRange]
    }

    private static func matchesSource(
        sourceIdx: Int,
        sourceDict: [SourceDictEntryModel],
        sourceFilter: String
    ) -> Bool {
        if sourceFilter.isEmpty || sourceFilter == "all" { return true }
        guard sourceIdx >= 0, sourceIdx < sourceDict.count else { return false }
        return sourceDict[sourceIdx].sourceId == sourceFilter
    }

    private static func matchesModel(
        modelIdx: Int,
        modelDict: [ModelDictEntryModel],
        modelFilter: String?
    ) -> Bool {
        guard let filter = modelFilter, !filter.isEmpty else { return true }
        guard modelIdx >= 0, modelIdx < modelDict.count else { return false }
        return modelDict[modelIdx].modelKey == filter
    }

    /// Strictly range- and source-scoped cost aggregation (`P1-2`).
    static func costByModel(
        snapshot: DashboardSnapshot,
        selectedRange: Int,
        sourceFilter: String = "all"
    ) -> [String: Double] {
        guard let dash = snapshot.dashboard else { return [:] }
        var map: [String: Double] = [:]
        if selectedRange == 0 && !dash.hourlyCells.isEmpty {
            for cell in dash.hourlyCells {
                guard matchesSource(sourceIdx: cell.sourceIdx, sourceDict: dash.sourceDict, sourceFilter: sourceFilter),
                      cell.modelIdx >= 0, cell.modelIdx < dash.modelDict.count
                else { continue }
                if cell.costF64.isFinite && cell.costF64 > 0 {
                    map[dash.modelDict[cell.modelIdx].modelKey, default: 0] += cell.costF64
                }
            }
            return map
        }
        let span = rangeDaySpan(selectedRange: selectedRange)
        for cell in dash.dailyCells {
            guard cell.dayOffset >= 0, cell.dayOffset < span,
                  matchesSource(sourceIdx: cell.sourceIdx, sourceDict: dash.sourceDict, sourceFilter: sourceFilter),
                  cell.modelIdx >= 0, cell.modelIdx < dash.modelDict.count
            else { continue }
            if cell.costF64.isFinite && cell.costF64 > 0 {
                map[dash.modelDict[cell.modelIdx].modelKey, default: 0] += cell.costF64
            }
        }
        return map
    }

    /// Range- and source-filtered attribution rows built from dashboard cells when available.
    static func filteredRows(
        snapshot: DashboardSnapshot,
        selectedRange: Int,
        sourceFilter: String = "all"
    ) -> [TokenModelRowModel] {
        if let dash = snapshot.dashboard {
            struct Key: Hashable {
                let sourceIdx: Int
                let modelIdx: Int
            }
            var agg: [Key: (req: Int, input: Int, output: Int, cache: Int, total: Int)] = [:]
            if selectedRange == 0 && !dash.hourlyCells.isEmpty {
                for cell in dash.hourlyCells {
                    guard matchesSource(sourceIdx: cell.sourceIdx, sourceDict: dash.sourceDict, sourceFilter: sourceFilter),
                          cell.sourceIdx >= 0, cell.sourceIdx < dash.sourceDict.count,
                          cell.modelIdx >= 0, cell.modelIdx < dash.modelDict.count
                    else { continue }
                    let k = Key(sourceIdx: cell.sourceIdx, modelIdx: cell.modelIdx)
                    var cur = agg[k] ?? (0, 0, 0, 0, 0)
                    cur.req += cell.requests
                    cur.input += cell.dims.input
                    cur.output += cell.dims.output
                    cur.cache += cell.dims.cacheRead
                    cur.total += cell.dims.total
                    agg[k] = cur
                }
            } else if !dash.dailyCells.isEmpty {
                let span = rangeDaySpan(selectedRange: selectedRange)
                for cell in dash.dailyCells {
                    guard cell.dayOffset >= 0, cell.dayOffset < span,
                          matchesSource(sourceIdx: cell.sourceIdx, sourceDict: dash.sourceDict, sourceFilter: sourceFilter),
                          cell.sourceIdx >= 0, cell.sourceIdx < dash.sourceDict.count,
                          cell.modelIdx >= 0, cell.modelIdx < dash.modelDict.count
                    else { continue }
                    let k = Key(sourceIdx: cell.sourceIdx, modelIdx: cell.modelIdx)
                    var cur = agg[k] ?? (0, 0, 0, 0, 0)
                    cur.req += cell.requests
                    cur.input += cell.dims.input
                    cur.output += cell.dims.output
                    cur.cache += cell.dims.cacheRead
                    cur.total += cell.dims.total
                    agg[k] = cur
                }
            }
            if !agg.isEmpty || sourceFilter != "all" {
                return agg.map { key, v in
                    let src = dash.sourceDict[key.sourceIdx]
                    let mdl = dash.modelDict[key.modelIdx]
                    return TokenModelRowModel(
                        modelKey: mdl.modelKey,
                        displayName: mdl.displayName,
                        brandId: mdl.brandId,
                        sourceId: src.sourceId,
                        sourceLabel: src.label,
                        requests: v.req,
                        dims: DashboardDimsModel(
                            input: v.input, output: v.output, cacheRead: v.cache, total: v.total
                        )
                    )
                }.sorted { $0.dims.total > $1.dims.total }
            }
        }

        let base: [TokenModelRowModel]
        if selectedRange >= 0, selectedRange < snapshot.tokenModelsByRange.count,
           !snapshot.tokenModelsByRange[selectedRange].isEmpty
        {
            base = snapshot.tokenModelsByRange[selectedRange]
        } else {
            base = snapshot.tokenModelRows
        }
        if sourceFilter.isEmpty || sourceFilter == "all" {
            return base
        }
        return base.filter { $0.sourceId == sourceFilter }
    }

    static func trendBuckets(
        snapshot: DashboardSnapshot,
        selectedRange: Int,
        sourceFilter: String = "all",
        modelFilter: String? = nil
    ) -> [BentoTrendBucket] {
        guard let dash = snapshot.dashboard else { return [] }
        if selectedRange == 0 {
            if !dash.hourlyCells.isEmpty {
                var buckets = (0..<24).map { h in
                    BentoTrendBucket(
                        id: h, label: String(format: "%02d:00", h),
                        input: 0, output: 0, cacheRead: 0, cost: 0, requests: 0
                    )
                }
                for cell in dash.hourlyCells {
                    guard cell.hour >= 0, cell.hour < 24,
                          matchesSource(sourceIdx: cell.sourceIdx, sourceDict: dash.sourceDict, sourceFilter: sourceFilter),
                          matchesModel(modelIdx: cell.modelIdx, modelDict: dash.modelDict, modelFilter: modelFilter)
                    else { continue }
                    buckets[cell.hour].input += cell.dims.input
                    buckets[cell.hour].output += cell.dims.output
                    buckets[cell.hour].cacheRead += cell.dims.cacheRead
                    buckets[cell.hour].requests += cell.requests
                    if cell.costF64.isFinite && cell.costF64 > 0 {
                        buckets[cell.hour].cost += cell.costF64
                    }
                }
                return buckets.filter { $0.total > 0 || $0.requests > 0 }.isEmpty ? [] : buckets
            }
            if sourceFilter == "all" && modelFilter == nil && !dash.todayHourly.isEmpty {
                let buckets = dash.todayHourly.enumerated().map { h, p in
                    BentoTrendBucket(
                        id: h, label: String(format: "%02d:00", h),
                        input: p.dims.input, output: p.dims.output, cacheRead: p.dims.cacheRead,
                        cost: Double(p.cost) ?? 0, requests: p.requests
                    )
                }
                return buckets.contains(where: { $0.total > 0 }) ? buckets : []
            }
        }

        let span = rangeDaySpan(selectedRange: selectedRange)
        if dash.dailyCells.isEmpty { return [] }
        var byDay = [Int: BentoTrendBucket]()
        var anyData = false
        for cell in dash.dailyCells {
            guard cell.dayOffset >= 0, cell.dayOffset < span,
                  matchesSource(sourceIdx: cell.sourceIdx, sourceDict: dash.sourceDict, sourceFilter: sourceFilter),
                  matchesModel(modelIdx: cell.modelIdx, modelDict: dash.modelDict, modelFilter: modelFilter)
            else { continue }
            var b = byDay[cell.dayOffset] ?? BentoTrendBucket(
                id: cell.dayOffset,
                label: cell.dayOffset == 0 ? "今日" : "-\(cell.dayOffset)d",
                input: 0, output: 0, cacheRead: 0, cost: 0, requests: 0
            )
            b.input += cell.dims.input
            b.output += cell.dims.output
            b.cacheRead += cell.dims.cacheRead
            b.requests += cell.requests
            if cell.costF64.isFinite && cell.costF64 > 0 {
                b.cost += cell.costF64
            }
            byDay[cell.dayOffset] = b
            anyData = true
        }
        guard anyData else { return [] }
        let orderedOffsets = (0..<min(span, max(1, (byDay.keys.max() ?? 0) + 1))).reversed()
        return orderedOffsets.map { off in
            byDay[off] ?? BentoTrendBucket(
                id: off,
                label: off == 0 ? "今日" : "-\(off)d",
                input: 0, output: 0, cacheRead: 0, cost: 0, requests: 0
            )
        }
    }

    static func modelShares(from rows: [TokenModelRowModel]) -> [BentoModelShareSlice] {
        var grouped: [String: (name: String, brandId: String, tokens: Int)] = [:]
        for row in rows {
            let cur = grouped[row.modelKey] ?? (row.displayName, row.brandId, 0)
            grouped[row.modelKey] = (cur.name, cur.brandId, cur.tokens + max(0, row.dims.total))
        }
        let sorted = grouped.sorted { $0.value.tokens > $1.value.tokens }
        let grandTotal = sorted.reduce(0) { $0 + $1.value.tokens }
        guard grandTotal > 0 else { return [] }
        var slices: [BentoModelShareSlice] = sorted.prefix(5).map { key, val in
            BentoModelShareSlice(
                id: key,
                modelKey: key,
                displayName: val.name,
                brandId: val.brandId,
                tokens: val.tokens,
                sharePct: Double(val.tokens) / Double(grandTotal) * 100.0
            )
        }
        if sorted.count > 5 {
            let otherTokens = sorted.dropFirst(5).reduce(0) { $0 + $1.value.tokens }
            if otherTokens > 0 {
                slices.append(BentoModelShareSlice(
                    id: "__other__",
                    modelKey: nil,
                    displayName: "其他模型",
                    brandId: "orca",
                    tokens: otherTokens,
                    sharePct: Double(otherTokens) / Double(grandTotal) * 100.0
                ))
            }
        }
        return slices
    }

    static func filteredKpiTotals(
        snapshot: DashboardSnapshot,
        selectedRange: Int,
        sourceFilter: String,
        modelFilter: String?
    ) -> BentoFilteredKpiTotals? {
        if (sourceFilter.isEmpty || sourceFilter == "all") && (modelFilter == nil || modelFilter?.isEmpty == true) {
            return nil
        }
        let rows = filteredRows(snapshot: snapshot, selectedRange: selectedRange, sourceFilter: sourceFilter)
            .filter { row in
                guard let filter = modelFilter, !filter.isEmpty else { return true }
                return row.modelKey == filter
            }
        let costs = costByModel(snapshot: snapshot, selectedRange: selectedRange, sourceFilter: sourceFilter)
        var totalInput = 0
        var totalOutput = 0
        var totalCache = 0
        var modelKeys: Set<String> = []
        for row in rows {
            totalInput += row.dims.input
            totalOutput += row.dims.output
            totalCache += row.dims.cacheRead
            modelKeys.insert(row.modelKey)
        }
        let cost = modelKeys.reduce(0.0) { $0 + (costs[$1] ?? 0) }
        let hitDenom = totalInput + totalCache
        let hitPct = hitDenom > 0 ? Double(totalCache) / Double(hitDenom) * 100.0 : 0.0
        return BentoFilteredKpiTotals(
            tokens: totalInput + totalOutput + totalCache,
            cost: cost,
            cacheHitPct: hitPct,
            activeModels: modelKeys.count
        )
    }

    static func buildExportJSON(
        selectedRange: Int,
        sourceFilter: String,
        modelFilter: String?,
        currencySymbol: String,
        rows: [TokenModelRowModel],
        costs: [String: Double],
        buckets: [BentoTrendBucket]
    ) throws -> Data {
        let modelItems: [[String: Any]] = rows.map { row in
            [
                "model_key": row.modelKey,
                "display_name": row.displayName,
                "source_id": row.sourceId,
                "source_label": row.sourceLabel,
                "requests": row.requests,
                "input": row.dims.input,
                "output": row.dims.output,
                "cache_read": row.dims.cacheRead,
                "total": row.dims.total,
                "cache_hit_rate_pct": (row.cacheHitRatePct * 10).rounded() / 10,
                "cost": ((costs[row.modelKey] ?? 0) * 100).rounded() / 100
            ]
        }
        let bucketItems: [[String: Any]] = buckets.map { b in
            [
                "label": b.label,
                "input": b.input,
                "output": b.output,
                "cache_read": b.cacheRead,
                "total": b.total,
                "requests": b.requests,
                "cost": (b.cost * 100).rounded() / 100
            ]
        }
        var payload: [String: Any] = [
            "range": rangeLabel(selectedRange: selectedRange),
            "days": rangeDaySpan(selectedRange: selectedRange),
            "source_filter": sourceFilter,
            "currency_symbol": currencySymbol,
            "models": modelItems,
            "trend": bucketItems
        ]
        if let modelFilter, !modelFilter.isEmpty {
            payload["model_filter"] = modelFilter
        }
        return try JSONSerialization.data(withJSONObject: payload, options: [.prettyPrinted, .sortedKeys])
    }
}
