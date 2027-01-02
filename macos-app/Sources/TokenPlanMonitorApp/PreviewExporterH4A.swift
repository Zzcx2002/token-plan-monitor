import AppKit
import CryptoKit
import SwiftUI

/// Exports the 2 Wave H4-A macOS diff-only verification PNGs with deterministic fixed clock.
@MainActor
enum PreviewExporterH4A {
    nonisolated static let expectedFileNames: [String] = [
        "h4a_mac_overview_ltree_and_settings_v050.png",
        "h4a_mac_history_xaxis_ticks_light_dark.png"
    ]

    static func exportAll(to directory: URL) throws {
        try PreviewDeterministicClock.withFixedClock {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            var entries: [[String: Any]] = []

            try append(
                directory: directory,
                fileName: expectedFileNames[0],
                view: overviewLTreeAndSettingsV050View(),
                size: CGSize(width: 1080, height: 1120),
                scale: 2,
                opaque: true,
                mode: "dualAndHC",
                into: &entries
            )
            try append(
                directory: directory,
                fileName: expectedFileNames[1],
                view: historyXAxisTicksGridView(),
                size: CGSize(width: 1160, height: 760),
                scale: 2,
                opaque: true,
                mode: "lightDarkHC",
                into: &entries
            )

            let manifest: [String: Any] = [
                "phase": "Wave H4-A C4b (macOS)",
                "version": AppVersionInfo.displayVersion(),
                "abi_version": FFIBridge.expectedABIVersion,
                "generated_at": PreviewDeterministicClock.iso8601String(),
                "preview_count": entries.count,
                "previews": entries
            ]
            let data = try JSONSerialization.data(
                withJSONObject: manifest,
                options: [.prettyPrinted, .sortedKeys]
            )
            try data.write(to: directory.appendingPathComponent("manifest_h4a.json"))
        }
    }

    private static func multiChildGroups() -> [AgentGroupModel] {
        let parent = AgentModel(
            id: "hermes-parent",
            title: "Hermes",
            brandId: "hermes",
            role: "主代理",
            roleBadge: "主代理",
            workspace: "wave-h4a-mac",
            phase: .running,
            elapsedLabel: "03:42",
            elapsedBaseSecs: 222,
            tokens: TokenTotals(input: 48_200, output: 12_600, cacheRead: 215_000),
            isBot: true,
            isBotDirect: true,
            subagentCount: 2,
            summary: "2 个子代理活跃"
        )
        let child1 = AgentModel(
            id: "explore-child-1",
            title: "探索子代理",
            brandId: "codex",
            role: "探索",
            roleBadge: "探索",
            workspace: "token-plan-monitor",
            phase: .waitingApproval,
            elapsedLabel: "01:20",
            elapsedBaseSecs: 80,
            tokens: TokenTotals(input: 22_100, output: 5_400, cacheRead: 148_000),
            isSubagent: true
        )
        let child2 = AgentModel(
            id: "verify-child-2",
            title: "OpenClaw 校验",
            brandId: "openclaw",
            role: "验证",
            roleBadge: "验证",
            workspace: "openclaw",
            phase: .waiting,
            elapsedLabel: "",
            tokens: TokenTotals(input: 8_400, output: 1_900, cacheRead: 26_000),
            isSubagent: true
        )
        return [
            PreviewM2Fixtures.makeGroup(parent: parent, children: [child1, child2], id: "group-hermes-h4a")
        ]
    }

    private static func islandSnapshot(groups: [AgentGroupModel]) -> DashboardSnapshot {
        let base = PreviewScenario.snapshot(variant: .island)
        return DashboardSnapshot(
            planName: "Coding Plan Pro",
            provider: "volcengine",
            offline: false,
            updatedAt: "刚刚",
            quotaUsed: 62.4,
            quotaTotal: 100.0,
            tokens: TokenTotals(input: 182_400, output: 64_200, cacheRead: 918_500, cacheWrite: 12_400),
            history: base.history,
            agents: base.agents,
            models: base.models,
            meteredModels: [
                ModelShare(name: "doubao-seed-1.6", share: 0.48, tokens: 498_000),
                ModelShare(name: "deepseek-v3.2", share: 0.32, tokens: 336_000),
                ModelShare(name: "claude-sonnet-4", share: 0.20, tokens: 201_000)
            ],
            todayCacheHitRatePct: 82.5,
            accounts: base.accounts,
            agentGroups: groups,
            resetPending: false,
            appearancePalette: .blue,
            appearanceDensity: .bento
        )
    }

    private static func offlineMeteredSnapshot(groups: [AgentGroupModel]) -> DashboardSnapshot {
        DashboardSnapshot(
            planName: "Coding Plan Pro",
            provider: "volcengine",
            offline: true,
            updatedAt: "",
            quotaUsed: 0,
            quotaTotal: 0,
            tokens: TokenTotals(input: 0, output: 0, cacheRead: 0),
            history: [],
            agents: groups.flatMap { [$0.parent].compactMap { $0 } + $0.subagents },
            models: [],
            accounts: [
                AccountSnapshot(
                    id: "acc_volc", name: "火山方舟", brandId: "volcengine", provider: "volcengine",
                    windows: [], isStale: true, staleHint: "无本地缓存", updatedHint: "",
                    planName: "Coding Plan Pro", planScope: "coding_plan"
                )
            ],
            agentGroups: groups,
            staleHint: "无本地缓存",
            metered: nil,
            appearancePalette: .blue,
            appearanceDensity: .bento
        )
    }

    private static func overviewLTreeAndSettingsV050View() -> some View {
        let groups = multiChildGroups()
        let islandSnap = islandSnapshot(groups: groups)
        let meteredOfflineSnap = offlineMeteredSnapshot(groups: groups)
        let lightTheme = ResolvedTheme.fixed(.standardLight)
        let darkTheme = ResolvedTheme.fixed(.standardDark)
        let hcDarkTheme = ResolvedTheme.fixed(.hcDark)
        let pLight = SchemeAPalette.blueLight
        let pDark = SchemeAPalette.blueDark

        return VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text("Wave H4-A · 连续 L 树连接线 + 非圆暗面品牌图标 + 动态版本 \(AppVersionInfo.displayVersion())")
                    .font(.system(size: 15, weight: .bold))
                    .foregroundStyle(Color(white: 0.96))
                Spacer()
                Text(AppVersionInfo.versionLabel)
                    .font(.system(size: 12, weight: .semibold).monospacedDigit())
                    .foregroundStyle(RGBA(hex: "#93C5FD").color)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 4)
                    .background(Capsule().fill(RGBA(hex: "#1C314D").color))
            }

            HStack(alignment: .top, spacing: 16) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("灵动岛展开 · 标准暗色 (1pt #7B8598 · 连续 ├ / 末项 └)")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(RGBA(hex: "#9AA3B5").color)
                    IslandView(snapshot: islandSnap, hasNotch: true, forceStaticPhases: true)
                }

                VStack(alignment: .leading, spacing: 8) {
                    Text("灵动岛高对比暗色 (1.5pt #9AA0B0) + 无活跃计时")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(RGBA(hex: "#CFD6E4").color)
                    VStack(alignment: .leading, spacing: 8) {
                        AgentGroupRowsView(
                            groups: groups,
                            mode: .island,
                            theme: hcDarkTheme,
                            rowWidth: IslandGridMetrics.expandedRowWidth,
                            forceStaticPhases: true,
                            staticReduceMotion: true
                        )
                        HStack(spacing: 8) {
                            Text("无活跃计时")
                                .font(.system(size: 10, weight: .medium).monospacedDigit())
                                .foregroundStyle(R10DTokens.islandElapsedInactive(highContrast: true).color)
                            Spacer()
                            Text("命中 82.5% · 3 模型")
                                .font(.system(size: 10, weight: .medium).monospacedDigit())
                                .foregroundStyle(R10DTokens.islandTokenWellText.color)
                        }
                        .padding(.horizontal, 10)
                        .frame(height: 26)
                        .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(R10DTokens.islandTokenWellBackground.color))
                        .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(RGBA(hex: "#8E94A4").color, lineWidth: 1))
                    }
                    .padding(10)
                    .frame(width: IslandGridMetrics.expandedWidth, alignment: .leading)
                    .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(SemanticTokens.islandShell.color))
                    .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(RGBA(hex: "#8E94A4").color, lineWidth: 1))
                    .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .hcDark, reduceTransparency: false))
                }
            }

            HStack(alignment: .top, spacing: 16) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("概览亮色 · 连续 ├ / └ (1pt #64748B)")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(pLight.textSecondary.color)
                    AgentGroupRowsView(
                        groups: groups,
                        mode: .overview,
                        theme: lightTheme,
                        rowWidth: 486,
                        forceStaticPhases: true,
                        staticReduceMotion: true
                    )
                }
                .padding(12)
                .frame(width: 510, alignment: .topLeading)
                .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(pLight.card.color))
                .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(pLight.cardOuterBorder.color, lineWidth: 1))
                .environment(\.colorScheme, .light)
                .environment(\.tpmPaletteId, .blue)
                .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardLight, reduceTransparency: false))

                VStack(alignment: .leading, spacing: 8) {
                    Text("概览暗色 · 连续 ├ / └ (1pt #7B8598) · openclaw_dark 非圆暗面")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(pDark.textSecondary.color)
                    AgentGroupRowsView(
                        groups: groups,
                        mode: .overview,
                        theme: darkTheme,
                        rowWidth: 486,
                        forceStaticPhases: true,
                        staticReduceMotion: true
                    )
                    HStack(spacing: 10) {
                        HStack(spacing: 6) {
                            BrandIconView(id: "openclaw", size: 18, theme: darkTheme, nonCircularDarkSurface: true)
                            Text("非圆暗面 openclaw_dark")
                                .font(.system(size: 10, weight: .medium))
                                .foregroundStyle(pDark.textSecondary.color)
                        }
                        Spacer()
                        HStack(spacing: 6) {
                            BrandIconView(id: "openclaw", size: 18, theme: darkTheme, island: true)
                            Text("灵动岛圆形背衬保留")
                                .font(.system(size: 10, weight: .medium))
                                .foregroundStyle(pDark.muted.color)
                        }
                    }
                    .padding(.top, 2)
                }
                .padding(12)
                .frame(width: 510, alignment: .topLeading)
                .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(pDark.card.color))
                .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(pDark.cardOuterBorder.color, lineWidth: 1))
                .environment(\.colorScheme, .dark)
                .environment(\.tpmPaletteId, .blue)
                .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark, reduceTransparency: false))
            }

            HStack(alignment: .top, spacing: 16) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("桌面卡暗色按量占位与子代理可读性")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(pDark.textSecondary.color)
                    DesktopCardView(
                        snapshot: meteredOfflineSnap,
                        forceStaticPhases: true,
                        layoutOverride: .stackedMetered,
                        cardSize: CGSize(width: 420, height: 158)
                    )
                }
                .environment(\.colorScheme, .dark)
                .environment(\.tpmPaletteId, .blue)
                .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark, reduceTransparency: false))

                VStack(alignment: .leading, spacing: 10) {
                    HStack {
                        Text("设置 · 版本与 Hook 边框协调")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(pLight.text.color)
                        Spacer()
                        Text(AppVersionInfo.versionLabel)
                            .font(.system(size: 11, weight: .semibold).monospacedDigit())
                            .foregroundStyle(pLight.accentLink.color)
                    }
                    VStack(alignment: .leading, spacing: 6) {
                        Text("本地核心组件版本 v\(AppVersionInfo.displayVersion())")
                            .font(.system(size: 11, weight: .medium, design: .monospaced))
                            .foregroundStyle(pLight.text.color)
                        Text("运行状态：动态读取 CFBundleShortVersionString")
                            .font(.system(size: 10))
                            .foregroundStyle(pLight.muted.color)
                    }
                    .padding(10)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(pLight.wellInset.color))
                    .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(pLight.cardOuterBorder.color, lineWidth: 1))

                    SettingsAgentsInstalledView(
                        store: SettingsAgentsStore(runtime: nil),
                        theme: lightTheme,
                        palette: pLight
                    )
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityHidden(true)
                }
                .padding(12)
                .frame(width: 600, alignment: .topLeading)
                .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(pLight.card.color))
                .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(pLight.cardOuterBorder.color, lineWidth: 1))
                .environment(\.colorScheme, .light)
                .environment(\.tpmPaletteId, .blue)
                .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardLight, reduceTransparency: false))
            }

            Spacer(minLength: 0)
        }
        .padding(22)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(RGBA(hex: "#0D1117").color)
        .environment(\.tpmPreviewRendering, true)
    }

    private static func cycleSeries(for range: String) -> ([HistoryCycleModel], [Double]) {
        let labels: [String]
        switch range {
        case "24h":
            labels = ["00:00", "04:00", "08:00", "12:00", "16:00", "20:00", "23:55"]
        case "7d":
            labels = ["12-24", "12-25", "12-26", "12-27", "12-28", "12-29", "12-30"]
        case "30d":
            labels = ["12-01", "12-06", "12-11", "12-16", "12-21", "12-26", "12-30"]
        default:
            labels = ["10-02", "10-18", "11-02", "11-17", "12-02", "12-16", "12-30"]
        }
        let c1Vals: [Double] = [96, 78, 49, 18]
        let c2Vals: [Double] = [97, 68, 39]
        let c1 = HistoryCycleModel(
            accountId: "acc_volc",
            samples: (0..<4).map { idx in
                HistoryCycleSampleModel(
                    timestampLabel: labels[idx],
                    xNorm: Double(idx) * 0.14 + 0.02,
                    remainingPct: c1Vals[idx],
                    usedPct: 100.0 - c1Vals[idx],
                    absoluteLabel: "\(Int(c1Vals[idx]))%"
                )
            }
        )
        let c2 = HistoryCycleModel(
            accountId: "acc_volc",
            samples: (0..<3).map { idx in
                HistoryCycleSampleModel(
                    timestampLabel: labels[idx + 4],
                    xNorm: 0.56 + Double(idx) * 0.21,
                    remainingPct: c2Vals[idx],
                    usedPct: 100.0 - c2Vals[idx],
                    absoluteLabel: "\(Int(c2Vals[idx]))%"
                )
            }
        )
        return ([c1, c2], [0.50])
    }

    private static func historyCard(
        title: String,
        rangeLabel: String,
        palette: SchemeAPalette,
        mode: TPMThemeMode
    ) -> some View {
        let (cycles, resets) = cycleSeries(for: rangeLabel)
        let thresholdPct = 20.0
        let tickColor = HistoryChartColors.axisTickColor(
            isDark: palette.isDark,
            isHighContrast: palette.isHighContrast
        )
        let tickHex = String(
            format: "#%02X%02X%02X",
            Int((tickColor.red * 255).rounded()),
            Int((tickColor.green * 255).rounded()),
            Int((tickColor.blue * 255).rounded())
        )
        let resetColor = HistoryChartColors.resetLineColor(
            isDark: palette.isDark,
            isHighContrast: palette.isHighContrast
        )
        let thresholdColor = HistoryChartColors.thresholdLineColor(
            isDark: palette.isDark,
            isHighContrast: palette.isHighContrast
        )

        return SchemeACard(palette: palette, padding: 14) {
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 10) {
                    Text(title)
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(palette.text.color)
                    Spacer(minLength: 4)
                    Text("重置断线")
                        .font(.system(size: 10, weight: .medium))
                        .foregroundStyle(resetColor.color)
                    Text("告警阈值 \(Int(thresholdPct.rounded()))%")
                        .font(.system(size: 10, weight: .medium).monospacedDigit())
                        .foregroundStyle(thresholdColor.color)
                }
                HistoryPlanChartView(
                    cycles: cycles,
                    resetMarksX: resets,
                    thresholdPct: thresholdPct,
                    rangeLabel: rangeLabel,
                    palette: palette
                )
                Text("刻度色 \(tickHex) · 字号 10pt 等宽数字 · 零重叠零截断")
                    .font(.system(size: 10, weight: .regular).monospacedDigit())
                    .foregroundStyle(palette.muted.color)
            }
        }
        .environment(\.colorScheme, palette.isDark ? .dark : .light)
        .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: mode, reduceTransparency: false))
    }

    private static func historyXAxisTicksGridView() -> some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Wave H4-A · 历史趋势 X 轴自适应刻度（24h / 7d / 30d / 90d · 明/暗/高对比）")
                .font(.system(size: 15, weight: .bold))
                .foregroundStyle(Color(white: 0.96))

            Grid(horizontalSpacing: 16, verticalSpacing: 16) {
                GridRow {
                    historyCard(title: "24h · 标准亮色 (HH:mm)", rangeLabel: "24h", palette: .blueLight, mode: .standardLight)
                    historyCard(title: "7d · 标准暗色 (MM-dd)", rangeLabel: "7d", palette: .blueDark, mode: .standardDark)
                }
                GridRow {
                    historyCard(title: "30d · 高对比亮色 (MM-dd)", rangeLabel: "30d", palette: .hcLight, mode: .hcLight)
                    historyCard(title: "90d · 高对比暗色 (MM-dd)", rangeLabel: "90d", palette: .hcDark, mode: .hcDark)
                }
            }

            Spacer(minLength: 0)
        }
        .padding(22)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(RGBA(hex: "#0D1117").color)
        .environment(\.tpmPreviewRendering, true)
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
