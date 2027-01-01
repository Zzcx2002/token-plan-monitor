import AppKit
import CryptoKit
import SwiftUI

/// Exports the 7 Wave H3 macOS diff-only verification PNGs with deterministic fixed clock.
@MainActor
enum PreviewExporterH3 {
    nonisolated static let expectedFileNames: [String] = [
        "h3_mac_desktop_card_4layouts_grid.png",
        "h3_mac_tokens_62_38_crossfilter_dark.png",
        "h3_mac_history_live_ranges_and_table_light.png",
        "h3_mac_island_384_top3_open_notch_dark.png",
        "h3_mac_hookup_1040_3col_catalog_light.png",
        "h3_mac_overview_hero_equal_height_light_dark.png",
        "h3_mac_menubar_3shapes_and_settings_chrome.png"
    ]

    static func exportAll(to directory: URL) throws {
        try PreviewDeterministicClock.withFixedClock {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            var entries: [[String: Any]] = []

            try append(
                directory: directory,
                fileName: expectedFileNames[0],
                view: desktopCardFourLayoutsView(),
                size: CGSize(width: 960, height: 680),
                scale: 2,
                opaque: true,
                mode: "standardDark",
                into: &entries
            )
            try append(
                directory: directory,
                fileName: expectedFileNames[1],
                view: tokens6238CrossFilterDarkView(),
                size: CGSize(width: 1120, height: 900),
                scale: 2,
                opaque: true,
                mode: "standardDark",
                into: &entries
            )
            try append(
                directory: directory,
                fileName: expectedFileNames[2],
                view: historyLiveLightView(),
                size: CGSize(width: 1000, height: 760),
                scale: 2,
                opaque: true,
                mode: "standardLight",
                into: &entries
            )
            try append(
                directory: directory,
                fileName: expectedFileNames[3],
                view: island384OpenNotchDarkView(),
                size: CGSize(width: 920, height: 640),
                scale: 2,
                opaque: true,
                mode: "darkAndHCDark",
                into: &entries
            )
            try append(
                directory: directory,
                fileName: expectedFileNames[4],
                view: hookup1040ThreeColLightView(),
                size: CGSize(width: 1140, height: 1180),
                scale: 2,
                opaque: true,
                mode: "standardLight",
                into: &entries
            )
            try append(
                directory: directory,
                fileName: expectedFileNames[5],
                view: overviewHeroEqualHeightView(),
                size: CGSize(width: 900, height: 960),
                scale: 2,
                opaque: true,
                mode: "dual",
                into: &entries
            )
            try append(
                directory: directory,
                fileName: expectedFileNames[6],
                view: menuBarThreeShapesAndSettingsView(),
                size: CGSize(width: 920, height: 760),
                scale: 2,
                opaque: true,
                mode: "dual",
                into: &entries
            )

            let manifest: [String: Any] = [
                "phase": "Wave H3 C4 (macOS)",
                "abi_version": FFIBridge.expectedABIVersion,
                "generated_at": PreviewDeterministicClock.iso8601String(),
                "preview_count": entries.count,
                "previews": entries
            ]
            let data = try JSONSerialization.data(
                withJSONObject: manifest,
                options: [.prettyPrinted, .sortedKeys]
            )
            try data.write(to: directory.appendingPathComponent("manifest_h3.json"))
        }
    }

    private static func enrichedSnapshot(
        variant: PreviewScenarioVariant,
        palette: DashboardPaletteKind = .blue,
        offline: Bool = false,
        hasCachedQuota: Bool = true
    ) -> DashboardSnapshot {
        let base = PreviewScenario.snapshot(variant: variant)
        let baseVM = PreviewM2Fixtures.bentoDashboard(palette: palette, groups: base.agentGroups)
        let hours: [HourlyModelSourceCellModel] = [
            (0, 12_000, 3_800, 52_000), (2, 18_400, 5_600, 74_000), (4, 9_200, 2_900, 41_000),
            (6, 22_000, 7_100, 98_000), (8, 34_800, 11_400, 152_000), (10, 41_200, 14_000, 186_000),
            (12, 28_600, 9_200, 121_000), (14, 37_400, 12_500, 168_000), (16, 46_000, 15_200, 204_000),
            (18, 31_000, 10_400, 140_000), (20, 24_500, 7_800, 109_000), (22, 16_200, 5_100, 68_000)
        ].enumerated().map { idx, tuple in
            let (h, inp, out, cr) = tuple
            return HourlyModelSourceCellModel(
                hour: h, sourceIdx: idx % 2, modelIdx: idx % 4, requests: 20 + h * 2,
                dims: DashboardDimsModel(input: inp, output: out, cacheRead: cr, total: inp + out + cr),
                costF64: Double(inp + out) * 0.00004, cacheSavedF64: Double(cr) * 0.00001
            )
        }
        let vm = DashboardViewModel(
            uiPrefs: baseVM.uiPrefs, hero: baseVM.hero, windows: baseVM.windows,
            todayHourly: baseVM.todayHourly, earliestDay: baseVM.earliestDay,
            heatmap: baseVM.heatmap, modelDict: baseVM.modelDict, sourceDict: baseVM.sourceDict,
            dailyCells: baseVM.dailyCells, hourlyCells: hours
        )
        let cycle1 = HistoryCycleModel(
            accountId: "acc_volc",
            samples: [
                HistoryCycleSampleModel(timestampLabel: "12-24", xNorm: 0.02, remainingPct: 96, usedPct: 4, absoluteLabel: "96%"),
                HistoryCycleSampleModel(timestampLabel: "12-25", xNorm: 0.16, remainingPct: 78, usedPct: 22, absoluteLabel: "78%"),
                HistoryCycleSampleModel(timestampLabel: "12-26", xNorm: 0.31, remainingPct: 46, usedPct: 54, absoluteLabel: "46%"),
                HistoryCycleSampleModel(timestampLabel: "12-27", xNorm: 0.44, remainingPct: 18, usedPct: 82, absoluteLabel: "18%")
            ]
        )
        let cycle2 = HistoryCycleModel(
            accountId: "acc_volc",
            samples: [
                HistoryCycleSampleModel(timestampLabel: "12-27", xNorm: 0.48, remainingPct: 98, usedPct: 2, absoluteLabel: "98%"),
                HistoryCycleSampleModel(timestampLabel: "12-28", xNorm: 0.65, remainingPct: 74, usedPct: 26, absoluteLabel: "74%"),
                HistoryCycleSampleModel(timestampLabel: "12-29", xNorm: 0.82, remainingPct: 52, usedPct: 48, absoluteLabel: "52%"),
                HistoryCycleSampleModel(timestampLabel: "12-30", xNorm: 0.98, remainingPct: 38, usedPct: 62, absoluteLabel: "38%")
            ]
        )
        let histDetail = HistoryDetailModel(
            currencySymbol: "¥", cycles: [cycle1, cycle2], resetMarksX: [0.46],
            thresholdPct: 20.0, meteredPoints: [], meteredPointsByAccount: [:],
            meteredAccountOptions: [], dailyBudget: 20.0, unitLabel: "%"
        )
        let metered = PreviewM2Fixtures.meteredSummary()
        let acctOffline = AccountSnapshot(
            id: "acc_volc", name: "火山方舟", brandId: "volcengine", provider: "volcengine",
            windows: [],
            isStale: true, staleHint: "无本地缓存", updatedHint: "",
            planName: "Coding Plan Pro", planScope: "coding_plan"
        )
        let acct1 = AccountSnapshot(
            id: "acc_volc", name: "火山方舟", brandId: "volcengine", provider: "volcengine",
            windows: [QuotaWindowModel(id: "monthly", label: "每月", remainingPercent: 37.6, usedPercent: 62.4, resetLabel: "03:00 重置", resetPending: false, tone: "ok", risk: "low", thresholdPercent: 80.0, quota: 100.0, used: 62.4)],
            updatedHint: "刚刚", planName: "Coding Plan Pro", planScope: "coding_plan"
        )
        let acct2 = AccountSnapshot(
            id: "acc_bailian", name: "阿里云百炼", brandId: "bailian", provider: "bailian",
            windows: [QuotaWindowModel(id: "weekly", label: "每周", remainingPercent: 58.8, usedPercent: 41.2, resetLabel: "周一重置", resetPending: false, tone: "ok", risk: "low", thresholdPercent: 80.0, quota: 100.0, used: 41.2)],
            updatedHint: "1 分钟前", planName: "Token Plan", planScope: "token_plan"
        )
        let activeAcct = hasCachedQuota ? acct1 : acctOffline
        let snapTokens = hasCachedQuota
            ? TokenTotals(input: 182_400, output: 64_200, cacheRead: 918_500, cacheWrite: 12_400)
            : TokenTotals(input: 0, output: 0, cacheRead: 0)
        return DashboardSnapshot(
            planName: activeAcct.planName ?? "Coding Plan Pro",
            provider: activeAcct.provider,
            offline: offline,
            updatedAt: hasCachedQuota ? "2026-12-30 12:00" : "",
            quotaUsed: hasCachedQuota ? 62.4 : 0,
            quotaTotal: hasCachedQuota ? 100.0 : 0,
            tokens: snapTokens,
            history: base.history,
            agents: base.agents,
            models: base.models,
            meteredModels: [
                ModelShare(name: "doubao-seed-1.6", share: 0.48, tokens: 498_000),
                ModelShare(name: "deepseek-v3.2", share: 0.32, tokens: 336_000),
                ModelShare(name: "claude-sonnet-4", share: 0.20, tokens: 201_000)
            ],
            todayCacheHitRatePct: 82.5,
            accounts: offline ? [acctOffline] : [acct1, acct2],
            agentGroups: base.agentGroups,
            staleHint: offline ? "无本地缓存" : nil,
            resetPending: base.resetPending,
            metered: offline ? nil : metered,
            appearanceTheme: palette == .blue ? "system" : "dark",
            dashboard: vm,
            historyDetail: offline ? nil : histDetail,
            appearancePalette: palette,
            appearanceDensity: .bento,
            tokenModelRows: PreviewM2Fixtures.tokenModelRows(),
            widgetVisible: true,
            widgetConfig: base.widgetConfig
        )
    }

    private static func desktopCardFourLayoutsView() -> some View {
        let darkTheme = ResolvedTheme.fixed(.standardDark)
        let p = SchemeAPalette.blueDark
        let liveSnap = enrichedSnapshot(variant: .desktopCard, palette: .blue)
        let offlineSnap = enrichedSnapshot(variant: .desktopCard, palette: .blue, offline: true, hasCachedQuota: false)

        return VStack(alignment: .leading, spacing: 18) {
            Text("DesktopCardPanel 4 布局 + 离线无缓存诚实占位 (P1-1 / P2-MAC-03)")
                .font(.system(size: 16, weight: .bold))
                .foregroundStyle(p.text.color)
            LazyVGrid(columns: [GridItem(.flexible(), spacing: 24), GridItem(.flexible(), spacing: 24)], spacing: 22) {
                layoutCell("1. 条形布局 (bar · >=280x116pt)", palette: p) {
                    DesktopCardView(
                        snapshot: liveSnap,
                        forceStaticPhases: true,
                        layoutOverride: .bar,
                        cardSize: CGSize(width: 384, height: 146)
                    )
                }
                layoutCell("2. 环形布局 (ring · >=280x136pt)", palette: p) {
                    DesktopCardView(
                        snapshot: liveSnap,
                        forceStaticPhases: true,
                        layoutOverride: .ring,
                        cardSize: CGSize(width: 384, height: 164)
                    )
                }
                layoutCell("3. 多套餐堆叠 (stacked_plans · >=300x168pt)", palette: p) {
                    DesktopCardView(
                        snapshot: liveSnap,
                        forceStaticPhases: true,
                        layoutOverride: .stackedPlans,
                        cardSize: CGSize(width: 384, height: 210)
                    )
                }
                layoutCell("4. 按量堆叠 + 离线无缓存 \"—\"", palette: p) {
                    DesktopCardView(
                        snapshot: offlineSnap,
                        forceStaticPhases: true,
                        layoutOverride: .stackedMetered,
                        cardSize: CGSize(width: 384, height: 210)
                    )
                }
            }
            Spacer(minLength: 0)
        }
        .padding(24)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(p.surface.color)
        .environment(\.colorScheme, .dark)
        .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: darkTheme.mode, reduceTransparency: false))
        .environment(\.tpmPreviewRendering, true)
    }

    private static func layoutCell<V: View>(_ title: String, palette: SchemeAPalette, @ViewBuilder content: () -> V) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title)
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(palette.muted.color)
            content()
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private static func tokens6238CrossFilterDarkView() -> some View {
        let darkTheme = ResolvedTheme.fixed(.standardDark)
        let p = SchemeAPalette.blueDark
        let snap = enrichedSnapshot(variant: .overviewLiveDark, palette: .blue)
        return VStack(alignment: .leading, spacing: 14) {
            Text("BentoTokensViews 62/38 趋势 + 占比 + 16 来源 + 交叉筛选 (P1-2 / HIG-40)")
                .font(.system(size: 16, weight: .bold))
                .foregroundStyle(p.text.color)
            BentoTokensSection(
                snapshot: snap,
                contentWidth: 1060,
                theme: darkTheme,
                palette: p
            )
            Spacer(minLength: 0)
        }
        .padding(24)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(p.surface.color)
        .environment(\.colorScheme, .dark)
        .environment(\.tpmPaletteId, .blue)
        .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: darkTheme.mode, reduceTransparency: false))
        .environment(\.tpmPreviewRendering, true)
    }

    private static func historyLiveLightView() -> some View {
        let lightTheme = ResolvedTheme.fixed(.standardLight)
        let p = SchemeAPalette.blueLight
        let snap = enrichedSnapshot(variant: .overviewStaleLight, palette: .blue)
        return VStack(alignment: .leading, spacing: 14) {
            Text("HistoryView 套餐/按量 + 周期档位 + 重置线/告警线 + 折叠明细 (P1-3)")
                .font(.system(size: 16, weight: .bold))
                .foregroundStyle(p.text.color)
            HistoryPage(snapshot: snap)
            Spacer(minLength: 0)
        }
        .padding(24)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(p.surface.color)
        .environment(\.colorScheme, .light)
        .environment(\.tpmPaletteId, .blue)
        .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: lightTheme.mode, reduceTransparency: false))
        .environment(\.tpmPreviewRendering, true)
    }

    private static func island384OpenNotchDarkView() -> some View {
        let darkTheme = ResolvedTheme.fixed(.standardDark)
        let hcTheme = ResolvedTheme.fixed(.hcDark)
        let snap = enrichedSnapshot(variant: .island, palette: .blue)
        let hcAgent = AgentModel(
            id: "hc-sample",
            title: "Claude Code",
            brandId: "claude_code",
            role: "主代理",
            roleBadge: "主代理",
            workspace: "token-plan-monitor",
            phase: .waitingApproval,
            elapsedLabel: "",
            tokens: TokenTotals(input: 182_400, output: 64_200, cacheRead: 918_500)
        )
        let hairline = R10DTokens.islandFooterHairline(highContrast: true).color
        let elapsedColor = R10DTokens.islandElapsedInactive(highContrast: true).color
        let errColor = R10DTokens.islandStatusError(highContrast: true).color

        return VStack(alignment: .leading, spacing: 18) {
            Text("384pt 展开灵动岛 · 开口顶边刘海 · L 形连接线 · Top-3 命中率底栏 (P1-4 / HIG-30/32/36 / L-2)")
                .font(.system(size: 15, weight: .bold))
                .foregroundStyle(Color(white: 0.96))
            HStack(alignment: .top, spacing: 24) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("Standard Dark · hasNotch=true (y=0 开口顶边)")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(RGBA(hex: "#9AA3B5").color)
                    IslandView(snapshot: snap, hasNotch: true, forceStaticPhases: true)
                }
                VStack(alignment: .leading, spacing: 8) {
                    Text("HC Dark 页脚全宽对齐样本 (L-2)")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(elapsedColor)
                    VStack(alignment: .leading, spacing: 8) {
                        AgentRowGridView(
                            agent: hcAgent, mode: .island, theme: hcTheme,
                            rowWidth: IslandGridMetrics.expandedRowWidth, nested: false,
                            phaseU: 0.2, elapsedTickSeconds: 0
                        )
                        .frame(maxWidth: .infinity, alignment: .leading)
                        HStack(spacing: 8) {
                            Text("异常提示")
                                .font(.system(size: 10, weight: .semibold))
                                .foregroundStyle(errColor)
                            Text("非计时 —")
                                .font(.system(size: 10, weight: .medium).monospacedDigit())
                                .foregroundStyle(elapsedColor)
                            Spacer(minLength: 0)
                            Text("命中 82.5% · 3 模型")
                                .font(.system(size: 10, weight: .medium).monospacedDigit())
                                .foregroundStyle(R10DTokens.islandTokenWellText.color)
                        }
                        .padding(.horizontal, 10)
                        .frame(height: 28)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(R10DTokens.islandTokenWellBackground.color))
                        .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(hairline, lineWidth: 1))
                    }
                    .padding(10)
                    .frame(width: IslandGridMetrics.expandedWidth, alignment: .leading)
                    .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(SemanticTokens.islandShell.color))
                    .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(hairline, lineWidth: 1))
                    .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .hcDark, reduceTransparency: false))
                }
            }
            Spacer(minLength: 0)
        }
        .padding(24)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(RGBA(hex: "#0D1117").color)
        .environment(\.colorScheme, .dark)
        .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: darkTheme.mode, reduceTransparency: false))
        .environment(\.tpmPreviewRendering, true)
    }

    private static func hookup1040ThreeColLightView() -> some View {
        let lightTheme = ResolvedTheme.fixed(.standardLight)
        let p = SchemeAPalette.blueLight
        let snap = enrichedSnapshot(variant: .hookupLight, palette: .blue)
        let badgeColors = HookupCatalogBadgeColors.cacheBadge(for: .standardLight)

        return VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text("Hookup 1040pt 3x3 网格 + 24h models.json 缓存徽章 + 640pt Base URL (P1-5 / L-1)")
                    .font(.system(size: 15, weight: .bold))
                    .foregroundStyle(p.text.color)
                Spacer()
                Text("24h 缓存 · 2h 前")
                    .font(.system(size: 10, weight: .semibold).monospacedDigit())
                    .foregroundStyle(badgeColors.foreground.color)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 3)
                    .background(Capsule(style: .continuous).fill(badgeColors.background.color))
            }
            HookupPage(
                snapshot: snap,
                previewMode: true,
                previewForceZCodeRunning: false,
                contentWidth: 1080
            )
            Divider().overlay(p.border.color.opacity(0.6))
            Text("窄窗 640pt 堆叠校验（L-1：Base URL 完整可读零截断）")
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(p.muted.color)
            VStack(alignment: .leading, spacing: 6) {
                Text("模型：ark-code-latest")
                    .font(.system(size: 11, weight: .medium, design: .monospaced))
                    .foregroundStyle(p.text.color)
                Text("Base URL：https://ark.cn-beijing.volces.com/api/coding")
                    .font(.system(size: 11, weight: .medium, design: .monospaced))
                    .foregroundStyle(p.text.color)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(10)
            .frame(width: 600, alignment: .leading)
            .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(p.wellInset.color))
            Spacer(minLength: 0)
        }
        .padding(24)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(p.surface.color)
        .environment(\.colorScheme, .light)
        .environment(\.tpmPaletteId, .blue)
        .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: lightTheme.mode, reduceTransparency: false))
        .environment(\.tpmPreviewRendering, true)
    }

    private static func overviewHeroEqualHeightView() -> some View {
        let lightSnap = enrichedSnapshot(variant: .overviewStaleLight, palette: .blue)
        let darkSnap = enrichedSnapshot(variant: .overviewLiveDark, palette: .blue)
        return VStack(alignment: .leading, spacing: 16) {
            VStack(alignment: .leading, spacing: 10) {
                Text("Light: well #EAEEF5 < page #F2F4F8 < card #FFFFFF (HIG-33/38)")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(SchemeAPalette.blueLight.muted.color)
                BentoOverviewSection(
                    snapshot: lightSnap,
                    contentWidth: 820,
                    theme: ResolvedTheme.fixed(.standardLight),
                    palette: .blueLight
                )
            }
            .padding(16)
            .frame(maxWidth: .infinity, alignment: .topLeading)
            .background(SchemeAPalette.blueLight.surface.color)
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            .environment(\.colorScheme, .light)
            .environment(\.tpmPaletteId, .blue)
            .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardLight, reduceTransparency: false))

            VStack(alignment: .leading, spacing: 10) {
                Text("Dark: well #14161B < page #181A1F < card #22252C (HIG-31/38)")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(SchemeAPalette.blueDark.muted.color)
                BentoOverviewSection(
                    snapshot: darkSnap,
                    contentWidth: 820,
                    theme: ResolvedTheme.fixed(.standardDark),
                    palette: .blueDark
                )
            }
            .padding(16)
            .frame(maxWidth: .infinity, alignment: .topLeading)
            .background(SchemeAPalette.blueDark.surface.color)
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            .environment(\.colorScheme, .dark)
            .environment(\.tpmPaletteId, .blue)
            .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark, reduceTransparency: false))
        }
        .padding(20)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(RGBA(hex: "#0F1115").color)
        .environment(\.tpmPreviewRendering, true)
    }

    private static func menuBarThreeShapesAndSettingsView() -> some View {
        let lightTheme = ResolvedTheme.fixed(.standardLight)
        let p = SchemeAPalette.blueLight
        let snap = enrichedSnapshot(variant: .settings, palette: .blue)
        let shapeStates: [(MenuBarStatusState, String)] = [
            (.ok, "正常 (实心圆)"),
            (.warning, "告警 (三角)"),
            (.error, "异常 (菱形)")
        ]
        return VStack(alignment: .leading, spacing: 16) {
            HStack {
                Text("菜单栏 3 状态非纯色形状区分 (P2-MAC-02) + 设置窗口原生外观 (HIG-39 / P2-1)")
                    .font(.system(size: 14, weight: .bold))
                    .foregroundStyle(p.text.color)
                Spacer()
                Text(AppVersionInfo.versionLabel)
                    .font(.system(size: 11, weight: .semibold).monospacedDigit())
                    .foregroundStyle(p.muted.color)
            }
            HStack(spacing: 16) {
                ForEach(shapeStates, id: \.0.labelZh) { item in
                    HStack(spacing: 8) {
                        menuBarShapeBadge(state: item.0, isDark: false)
                        menuBarShapeBadge(state: item.0, isDark: true)
                        Text(item.1)
                            .font(.system(size: 11, weight: .semibold))
                            .foregroundStyle(p.text.color)
                    }
                    .padding(.horizontal, 12)
                    .padding(.vertical, 8)
                    .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(p.card.color))
                    .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(p.border.color, lineWidth: 1))
                }
            }
            SettingsWindowView(
                initialTab: .agentMonitor,
                previewMode: true,
                snapshot: snap,
                showInlineTabBar: true
            )
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(p.border.color, lineWidth: 1))
            Spacer(minLength: 0)
        }
        .padding(24)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(p.surface.color)
        .environment(\.colorScheme, .light)
        .environment(\.tpmPaletteId, .blue)
        .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: lightTheme.mode, reduceTransparency: false))
        .environment(\.tpmPreviewRendering, true)
    }

    private static func menuBarShapeBadge(state: MenuBarStatusState, isDark: Bool) -> some View {
        let bg = isDark ? RGBA(hex: "#1C1C1E").color : RGBA(hex: "#F5F5F7").color
        let fill = Color(nsColor: MenuBarStatusColor.color(for: state, isDark: isDark))
        let stroke = Color(nsColor: MenuBarStatusColor.strokeColor(isDark: isDark))
        return Canvas { ctx, size in
            let rect = CGRect(x: 4, y: 4, width: size.width - 8, height: size.height - 8)
            let path = Path(MenuBarStatusColor.badgePath(for: state, in: rect))
            ctx.fill(path, with: .color(fill))
            ctx.stroke(path, with: .color(stroke), lineWidth: 0.75)
        }
        .frame(width: 22, height: 22)
        .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(bg))
    }

    private static func append<V: View>(
        directory: URL,
        fileName: String,
        view: V,
        size: CGSize,
        scale: CGFloat,
        opaque: Bool,
        mode: String,
        into entries: inout [[String: Any]]
    ) throws {
        let (cgImage, data) = try PreviewExporter.renderPNG(
            view, size: size, scale: scale, opaque: opaque, fileName: fileName
        )
        try data.write(to: directory.appendingPathComponent(fileName))
        let digest = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
        entries.append([
            "file": fileName,
            "bytes": data.count,
            "sha256": digest,
            "width": cgImage.width,
            "height": cgImage.height,
            "scale": Int(scale),
            "mode": mode
        ])
    }
}
