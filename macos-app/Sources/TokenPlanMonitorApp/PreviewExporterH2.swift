import AppKit
import CryptoKit
import SwiftUI

/// Exports the 6 Wave H2 diff-only verification PNGs with deterministic fixed clock.
@MainActor
enum PreviewExporterH2 {
    nonisolated static let expectedFileNames: [String] = [
        "h2_eglass_icon_menubar_island_grid.png",
        "h2_hookup_narrow_640_three_selectors_light.png",
        "h2_hookup_narrow_640_three_selectors_dark.png",
        "h2_history_chart_and_empty_dark.png",
        "h2_desktop_card_and_offline_honest_dark.png",
        "h2_hc_light_dark_a11y_surfaces.png"
    ]

    static func exportAll(to directory: URL) throws {
        try PreviewDeterministicClock.withFixedClock {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            var entries: [[String: Any]] = []

            try append(
                directory: directory,
                fileName: "h2_eglass_icon_menubar_island_grid.png",
                view: eGlassGridView(),
                size: CGSize(width: 960, height: 640),
                scale: 2,
                opaque: true,
                mode: "dual",
                into: &entries
            )
            try append(
                directory: directory,
                fileName: "h2_hookup_narrow_640_three_selectors_light.png",
                view: hookupNarrowView(mode: .standardLight, scheme: .light),
                size: CGSize(width: 640, height: 1480),
                scale: 2,
                opaque: true,
                mode: "standardLight",
                into: &entries
            )
            try append(
                directory: directory,
                fileName: "h2_hookup_narrow_640_three_selectors_dark.png",
                view: hookupNarrowView(mode: .standardDark, scheme: .dark),
                size: CGSize(width: 640, height: 1480),
                scale: 2,
                opaque: true,
                mode: "standardDark",
                into: &entries
            )
            try append(
                directory: directory,
                fileName: "h2_history_chart_and_empty_dark.png",
                view: historyChartAndEmptyView(),
                size: CGSize(width: 960, height: 1060),
                scale: 2,
                opaque: true,
                mode: "standardDark",
                into: &entries
            )
            try append(
                directory: directory,
                fileName: "h2_desktop_card_and_offline_honest_dark.png",
                view: desktopCardAndOfflineView(),
                size: CGSize(width: 920, height: 520),
                scale: 2,
                opaque: true,
                mode: "standardDark",
                into: &entries
            )
            try append(
                directory: directory,
                fileName: "h2_hc_light_dark_a11y_surfaces.png",
                view: hcA11ySurfacesView(),
                size: CGSize(width: 1080, height: 960),
                scale: 2,
                opaque: true,
                mode: "hcDual",
                into: &entries
            )

            let manifest: [String: Any] = [
                "phase": "Wave H2 C4 (macOS)",
                "abi_version": FFIBridge.expectedABIVersion,
                "generated_at": PreviewDeterministicClock.iso8601String(),
                "preview_count": entries.count,
                "previews": entries
            ]
            let data = try JSONSerialization.data(
                withJSONObject: manifest,
                options: [.prettyPrinted, .sortedKeys]
            )
            try data.write(to: directory.appendingPathComponent("manifest_h2.json"))
        }
    }

    private static func eGlassGridView() -> some View {
        let darkTheme = ResolvedTheme.fixed(.standardDark)
        let lightTheme = ResolvedTheme.fixed(.standardLight)
        let states: [(MenuBarStatusState, String)] = [
            (.ok, "正常"), (.active, "运行中"), (.warning, "待审批"), (.error, "异常"), (.muted, "离线")
        ]
        let sampleSnap = PreviewScenario.snapshot(variant: .desktopCard)
        return VStack(alignment: .leading, spacing: 18) {
            Text("D-64f E-Glass 运行时图标、菜单栏双面状态与灵动岛")
                .font(.system(size: 16, weight: .bold))
                .foregroundStyle(Color(white: 0.96))

            HStack(spacing: 16) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("Light 外观 (16/64)")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(lightTheme.tokens.text.color)
                    HStack(spacing: 14) {
                        AppIconView(size: 64, dark: false)
                        AppIconView(size: 32, dark: false)
                        AppIconView(size: 16, dark: false)
                    }
                }
                .padding(14)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(RoundedRectangle(cornerRadius: 12).fill(lightTheme.tokens.page.color))

                VStack(alignment: .leading, spacing: 8) {
                    Text("Dark / Island 外观 (16/64)")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(darkTheme.tokens.text.color)
                    HStack(spacing: 14) {
                        AppIconView(size: 64, dark: true)
                        AppIconView(size: 32, dark: true)
                        AppIconView(size: 16, dark: true, island: true)
                    }
                }
                .padding(14)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(RoundedRectangle(cornerRadius: 12).fill(SemanticTokens.islandShell.color))
            }

            HStack(spacing: 16) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("菜单栏 Light (#F5F5F7)")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(lightTheme.tokens.text.color)
                    HStack(spacing: 10) {
                        ForEach(states, id: \.1) { st, label in
                            VStack(spacing: 4) {
                                Image(nsImage: MenuBarStatusPreview.render(pixelSize: 72, state: st, isDark: false))
                                    .interpolation(.high)
                                    .resizable()
                                    .frame(width: 36, height: 36)
                                    .clipShape(RoundedRectangle(cornerRadius: 6))
                                Text(label)
                                    .font(.system(size: 10, weight: .medium))
                                    .foregroundStyle(lightTheme.tokens.sub.color)
                            }
                        }
                    }
                }
                .padding(12)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(RoundedRectangle(cornerRadius: 12).fill(RGBA(hex: "#F5F5F7").color))

                VStack(alignment: .leading, spacing: 8) {
                    Text("菜单栏 Dark (#1C1C1E)")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(darkTheme.tokens.text.color)
                    HStack(spacing: 10) {
                        ForEach(states, id: \.1) { st, label in
                            VStack(spacing: 4) {
                                Image(nsImage: MenuBarStatusPreview.render(pixelSize: 72, state: st, isDark: true))
                                    .interpolation(.high)
                                    .resizable()
                                    .frame(width: 36, height: 36)
                                    .clipShape(RoundedRectangle(cornerRadius: 6))
                                Text(label)
                                    .font(.system(size: 10, weight: .medium))
                                    .foregroundStyle(darkTheme.tokens.sub.color)
                            }
                        }
                    }
                }
                .padding(12)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(RoundedRectangle(cornerRadius: 12).fill(RGBA(hex: "#1C1C1E").color))
            }

            HStack(alignment: .top, spacing: 18) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("灵动岛展开态（含显式折叠按钮与 E-Glass 图标）")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(Color(white: 0.85))
                    IslandView(snapshot: sampleSnap, hasNotch: false, notchHeight: 0, forceStaticPhases: true)
                }
                VStack(alignment: .leading, spacing: 10) {
                    Text("非刘海胶囊（离线无缓存）")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(Color(white: 0.85))
                    IslandFloatingCapsuleView(snapshot: emptyOfflineCapsuleSnapshot())
                }
            }
            Spacer(minLength: 0)
        }
        .padding(20)
        .frame(width: 960, height: 640, alignment: .topLeading)
        .background(RGBA(hex: "#111318").color)
        .environment(\.tpmPreviewRendering, true)
    }

    private static func hookupNarrowView(mode: TPMThemeMode, scheme: ColorScheme) -> some View {
        let hookupSnap = PreviewM2Fixtures.hookupBlockedSnapshot()
        let diffLines = PreviewExporterH1.sampleHookupDiffLines()
        return VStack(alignment: .leading, spacing: 0) {
            HookupPage(
                snapshot: hookupSnap,
                previewMode: true,
                previewForceZCodeRunning: true,
                preselectedTargetIds: ["claude", "openclaw", "zcode"],
                contentWidth: 600,
                previewDiffLines: diffLines,
                previewProvider: "bailian",
                previewPlanScope: "coding_plan",
                previewModel: "qwen3-coder-plus",
                previewBaseUrl: HookupPayloadBuilder.bailianCodingBaseUrl(endpoint: "cn"),
                previewKeyPoolHint: "请使用百炼 Coding Plan 专属密钥（sk-sp-...），禁止混用按量或 Token Plan 密钥。",
                previewKeyPlaceholder: "sk-sp-...",
                previewVaultSaved: false
            )
            Spacer(minLength: 0)
        }
        .padding(16)
        .frame(width: 640, height: 1480, alignment: .topLeading)
        .background(ResolvedTheme.fixed(mode).tokens.page.color)
        .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: mode))
        .environment(\.colorScheme, scheme)
        .environment(\.tpmPreviewRendering, true)
    }

    private static func historyChartAndEmptyView() -> some View {
        let fullSnap = PreviewScenario.snapshot(variant: .desktopCard)
        let darkTheme = ResolvedTheme.fixed(.standardDark)
        let emptySnap = DashboardSnapshot(
            planName: "Agent Plan", provider: "volcengine", offline: false, updatedAt: "",
            quotaUsed: 0, quotaTotal: 0, tokens: .zero, history: [], agents: [], models: []
        )
        return VStack(alignment: .leading, spacing: 18) {
            Text("HIG-16 用量历史（3 序列 + 坐标轴）与空状态指引")
                .font(.system(size: 15, weight: .bold))
                .foregroundStyle(darkTheme.tokens.text.color)
            HistoryPage(snapshot: fullSnap)
            HistoryPage(snapshot: emptySnap)
            Spacer(minLength: 0)
        }
        .padding(20)
        .frame(width: 960, height: 1060, alignment: .topLeading)
        .background(darkTheme.tokens.page.color)
        .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark))
        .environment(\.colorScheme, .dark)
        .environment(\.tpmPaletteId, .blue)
        .environment(\.tpmPreviewRendering, true)
    }

    private static func desktopCardAndOfflineView() -> some View {
        let darkTheme = ResolvedTheme.fixed(.standardDark)
        let ocAgent = AgentModel(
            id: "oc1", title: "OpenClaw · sync", brandId: "openclaw", role: "执行",
            phase: .running, elapsedLabel: "02:14", elapsedBaseSecs: 134
        )
        let waitAgent = AgentModel(
            id: "ag2", title: "Codex · review", brandId: "codex", role: "审核",
            phase: .waitingApproval, elapsedLabel: "00:32", elapsedBaseSecs: 32
        )
        let cachedSnap = DashboardSnapshot(
            planName: "Agent Plan", provider: "volcengine", offline: true,
            updatedAt: "2026-12-30 09:30", quotaUsed: 3.1, quotaTotal: 5.0,
            tokens: TokenTotals(input: 120_400, output: 42_100, cacheRead: 390_000),
            history: [], agents: [ocAgent, waitAgent], models: [], resetPending: true
        )
        let emptyOfflineSnap = DashboardSnapshot(
            planName: "Agent Plan", provider: "volcengine", offline: true,
            updatedAt: "", quotaUsed: 0, quotaTotal: 0,
            tokens: .zero, history: [], agents: [ocAgent], models: [], resetPending: true
        )
        return VStack(alignment: .leading, spacing: 20) {
            Text("HIG-17 / HIG-18 桌面悬浮卡（118pt 同心圆角 · 暗色槽位）与诚实离线标签")
                .font(.system(size: 15, weight: .bold))
                .foregroundStyle(darkTheme.tokens.text.color)
            VStack(alignment: .leading, spacing: 8) {
                Text("离线有缓存 + OpenClaw 20pt 圆形衬底 + 重置待确认与缓存并行显示")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(darkTheme.tokens.sub.color)
                DesktopCardView(snapshot: cachedSnap, forceStaticPhases: true)
            }
            VStack(alignment: .leading, spacing: 8) {
                Text("离线无缓存（绝不伪装成“缓存”）")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(darkTheme.tokens.sub.color)
                DesktopCardView(snapshot: emptyOfflineSnap, forceStaticPhases: true)
            }
            ToolbarStripView(
                title: "Token 统计", snapshot: emptyOfflineSnap,
                abiVersion: FFIBridge.expectedABIVersion, previewChrome: true, activePage: .tokens
            )
            .frame(height: 44)
            Spacer(minLength: 0)
        }
        .padding(20)
        .frame(width: 920, height: 520, alignment: .topLeading)
        .background(darkTheme.tokens.page.color)
        .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark))
        .environment(\.colorScheme, .dark)
        .environment(\.tpmPreviewRendering, true)
    }

    private static func emptyOfflineCapsuleSnapshot() -> DashboardSnapshot {
        let lead = AgentModel(
            id: "oc-cap", title: "OpenClaw · sync", brandId: "openclaw",
            role: "执行", phase: .running, elapsedLabel: "00:12", elapsedBaseSecs: 12
        )
        return DashboardSnapshot(
            planName: "Agent Plan", provider: "volcengine", offline: true,
            updatedAt: "", quotaUsed: 0, quotaTotal: 0,
            tokens: .zero, history: [], agents: [lead], models: [], resetPending: false
        )
    }

    private static func hcA11ySurfacesView() -> some View {
        HStack(alignment: .top, spacing: 18) {
            hcColumn(mode: .hcLight, scheme: .light, title: "HC Light (AAA)")
            hcColumn(mode: .hcDark, scheme: .dark, title: "HC Dark (AAA)")
        }
        .padding(18)
        .frame(width: 1080, height: 960, alignment: .topLeading)
        .background(RGBA(hex: "#2C3038").color)
        .environment(\.tpmPreviewRendering, true)
    }

    private static func sampleHeatmapCells() -> [HeatmapDayCellModel] {
        let tiers: [HeatmapTierKind] = [
            .beforeCollection, .beforeCollection, .beforeCollection, .beforeCollection,
            .zero, .level1, .level2, .level3, .level4, .level2, .level1, .zero, .level3, .level4
        ]
        return tiers.enumerated().map { idx, tier in
            HeatmapDayCellModel(
                date: String(format: "2026-12-%02d", idx + 1),
                totalTokens: tier == .beforeCollection ? 0 : idx * 12_000,
                costF64: tier == .beforeCollection ? 0 : Double(idx) * 0.45,
                requests: tier == .beforeCollection ? 0 : idx + 2,
                tier: tier
            )
        }
    }

    private static func hcColumn(mode: TPMThemeMode, scheme: ColorScheme, title: String) -> some View {
        let theme = ResolvedTheme.fixed(mode)
        let palette = SchemeAPalette.preset(.hc, isDark: mode.isDark)
        let savedModel = VaultKeyFieldModel()
        savedModel.saved = true
        savedModel.maskedSuffix = "••••••••8f3c"
        savedModel.confirmClearVisible = true
        let emptyModel = VaultKeyFieldModel()
        let sampleWin = QuotaWindowModel(
            id: "w1", label: "5 小时窗口", remainingPercent: 62, usedPercent: 38,
            resetLabel: "02:15", resetPending: true, tone: "ok", risk: "ok", thresholdPercent: 10
        )
        let ocAgent = AgentModel(
            id: "oc-\(mode.rawValue)", title: "OpenClaw · hc", brandId: "openclaw",
            role: "执行", roleBadge: "执行", phase: .waitingApproval,
            elapsedLabel: "00:00", elapsedBaseSecs: 0, isBot: true, isBotDirect: true
        )
        return VStack(alignment: .leading, spacing: 12) {
            Text(title)
                .font(.system(size: 14, weight: .bold))
                .foregroundStyle(theme.tokens.text.color)
            ToolbarStripView(
                title: "概览", snapshot: .empty,
                abiVersion: FFIBridge.expectedABIVersion, previewChrome: true, activePage: .overview
            )
            .frame(height: 36)
            HStack(spacing: 8) {
                BotBadgeView(width: 40, darkStyle: mode.isDark, highContrast: true)
                OfflinePill(theme: theme)
                SavedBadgeView(theme: theme, maskedSuffix: "••••8f3c", availableWidth: 200)
                ResetPendingPill(theme: theme, height: 22, fontSize: 11)
            }
            QuotaBarView(window: sampleWin, theme: theme, showResetPending: true)
            BentoHeatmapView(cells: sampleHeatmapCells(), earliestDay: "2026-12-05", palette: palette)
                .environment(\.tpmPreviewExpandHeatmap, true)
            VaultKeyFieldView(model: emptyModel, theme: theme, label: "禁用态显隐按钮检查", unsavedPlaceholder: "sk-sp-...")
            VaultKeyFieldView(model: savedModel, theme: theme, label: "已保存待清除", unsavedPlaceholder: "sk-sp-...")
            HonestWarningBannerView(title: "配置读取提示", message: "config.json 读取失败，请检查文件权限。", theme: theme)
            AgentRowGridView(
                agent: ocAgent, mode: .overview, theme: theme,
                rowWidth: 484, nested: false, phaseU: 0.2, elapsedTickSeconds: 0
            )
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(theme.tokens.card.color))
            .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(theme.tokens.cardBorder.color, lineWidth: 1))
            if mode == .hcDark {
                hcDarkIslandSpecimen(agent: ocAgent, theme: theme)
            }
            Spacer(minLength: 0)
        }
        .padding(14)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(theme.tokens.page.color)
        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(theme.tokens.cardBorder.color, lineWidth: 1))
        .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: mode))
        .environment(\.colorScheme, scheme)
        .environment(\.tpmPaletteId, .hc)
    }

    private static func hcDarkIslandSpecimen(agent: AgentModel, theme: ResolvedTheme) -> some View {
        let hairline = R10DTokens.islandFooterHairline(highContrast: true).color
        let elapsedColor = R10DTokens.islandElapsedInactive(highContrast: true).color
        let errColor = R10DTokens.islandStatusError(highContrast: true).color
        return VStack(alignment: .leading, spacing: 8) {
            Text("HC Dark 灵动岛页脚（hairline #8E94A4 · elapsed #B8C0CE · err #FF9B95）")
                .font(.system(size: 10, weight: .semibold))
                .foregroundStyle(elapsedColor)
            AgentRowGridView(
                agent: agent, mode: .island, theme: theme,
                rowWidth: IslandGridMetrics.expandedRowWidth, nested: false, phaseU: 0.2, elapsedTickSeconds: 0
            )
            .frame(maxWidth: .infinity, alignment: .leading)
            HStack(spacing: 12) {
                Text("异常态 #FF9B95")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(errColor)
                Text("非计时 — #B8C0CE")
                    .font(.system(size: 10, weight: .medium).monospacedDigit())
                    .foregroundStyle(elapsedColor)
                Spacer(minLength: 0)
                Text("输入 182.4K · 缓存读 918.5K")
                    .font(.system(size: 10, weight: .medium).monospacedDigit())
                    .foregroundStyle(R10DTokens.islandTokenWellText.color)
            }
            .padding(.horizontal, 10)
            .frame(height: 28)
            .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(R10DTokens.islandTokenWellBackground.color))
            .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(hairline, lineWidth: 1))
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(SemanticTokens.islandShell.color))
        .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(hairline, lineWidth: 1))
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
