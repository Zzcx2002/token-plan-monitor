import AppKit
import SwiftUI

struct HookupPage: View {
    let snapshot: DashboardSnapshot
    var runtime: FFIBridge.Runtime? = nil
    var previewMode: Bool = false
    var previewForceZCodeRunning: Bool = true
    var preselectedTargetIds: [String]? = nil
    var preselectionRevision: Int = 0
    var contentWidth: CGFloat? = nil
    var previewDiffLines: [HookupDiffLineModel]? = nil
    var previewConfirmDisclosure: (title: String, message: String)? = nil
    var previewProbeBlockMessage: String? = nil
    var previewProvider: String? = nil
    var previewPlanScope: String? = nil
    var previewModel: String? = nil
    var previewBaseUrl: String? = nil
    var previewKeyPoolHint: String? = nil
    var previewKeyPlaceholder: String? = nil
    var previewVaultSaved: Bool? = nil
    var previewVaultSuffix: String? = nil
    @TPMTheme private var theme
    @StateObject private var store: HookupStore
    @State private var closedIDEsExpanded: Bool = false
    @State private var copiedClosedIDEId: String? = nil
    @Environment(\.tpmPreviewRendering) private var previewRendering

    static func makeInitialStore(
        snapshot: DashboardSnapshot,
        runtime: FFIBridge.Runtime? = nil,
        previewMode: Bool = false,
        previewForceZCodeRunning: Bool = true,
        preselectedTargetIds: [String]? = nil,
        previewDiffLines: [HookupDiffLineModel]? = nil,
        previewProbeBlockMessage: String? = nil,
        previewProvider: String? = nil,
        previewPlanScope: String? = nil,
        previewModel: String? = nil,
        previewBaseUrl: String? = nil,
        previewKeyPoolHint: String? = nil,
        previewKeyPlaceholder: String? = nil,
        previewVaultSaved: Bool? = nil,
        previewVaultSuffix: String? = nil
    ) -> HookupStore {
        let initialStore = HookupStore(
            runtime: runtime,
            previewMode: previewMode,
            forceZCodeRunning: previewMode && previewForceZCodeRunning
        )
        initialStore.hydrateFromSnapshot(snapshot)
        if let previewProvider {
            let defaults = HookupTargets.defaultContext(for: previewProvider, scope: previewPlanScope)
            initialStore.provider = previewProvider
            initialStore.planScope = previewPlanScope ?? defaults.scope
            initialStore.accountPlanScope = initialStore.planScope
            initialStore.canonicalScopeSlug = initialStore.planScope
            initialStore.accountId = initialStore.configuredAccounts
                .first(where: { $0.provider == previewProvider })?.accountId
                ?? defaults.accountId
            initialStore.region = defaults.region
            initialStore.model = previewModel ?? defaults.model
            initialStore.baseUrl = previewBaseUrl ?? defaults.baseUrl
            initialStore.keyPoolHint = previewKeyPoolHint ?? defaults.keyPoolHint
            initialStore.keyPlaceholder = previewKeyPlaceholder ?? defaults.keyPlaceholder
        } else {
            if let previewPlanScope {
                initialStore.planScope = previewPlanScope
                initialStore.accountPlanScope = previewPlanScope
                initialStore.canonicalScopeSlug = previewPlanScope
            }
            if let previewModel { initialStore.model = previewModel }
            if let previewBaseUrl { initialStore.baseUrl = previewBaseUrl }
            if let previewKeyPoolHint { initialStore.keyPoolHint = previewKeyPoolHint }
            if let previewKeyPlaceholder { initialStore.keyPlaceholder = previewKeyPlaceholder }
        }
        if let previewVaultSaved {
            initialStore.vaultSaved = previewVaultSaved
            initialStore.keyVault.saved = previewVaultSaved
            initialStore.vaultMaskedSuffix = previewVaultSaved ? previewVaultSuffix : nil
            initialStore.keyVault.maskedSuffix = previewVaultSaved ? previewVaultSuffix : nil
        }
        if let previewDiffLines {
            initialStore.diffLines = previewDiffLines
        }
        if let previewProbeBlockMessage {
            initialStore.probeAuthResult = HookupProbeAuthResult(
                status: "auth_failed",
                httpStatus: 401,
                endpointProbed: nil,
                latencyMs: 120,
                errorKind: nil,
                vaultErrorZh: nil,
                messageZh: previewProbeBlockMessage
            )
        }
        initialStore.applyPreselection(preselectedTargetIds)
        return initialStore
    }

    init(
        snapshot: DashboardSnapshot,
        runtime: FFIBridge.Runtime? = nil,
        previewMode: Bool = false,
        previewForceZCodeRunning: Bool = true,
        preselectedTargetIds: [String]? = nil,
        preselectionRevision: Int = 0,
        contentWidth: CGFloat? = nil,
        previewDiffLines: [HookupDiffLineModel]? = nil,
        previewConfirmDisclosure: (title: String, message: String)? = nil,
        previewProbeBlockMessage: String? = nil,
        previewProvider: String? = nil,
        previewPlanScope: String? = nil,
        previewModel: String? = nil,
        previewBaseUrl: String? = nil,
        previewKeyPoolHint: String? = nil,
        previewKeyPlaceholder: String? = nil,
        previewVaultSaved: Bool? = nil,
        previewVaultSuffix: String? = nil
    ) {
        self.snapshot = snapshot
        self.runtime = runtime
        self.previewMode = previewMode
        self.previewForceZCodeRunning = previewForceZCodeRunning
        self.preselectedTargetIds = preselectedTargetIds
        self.preselectionRevision = preselectionRevision
        self.contentWidth = contentWidth
        self.previewDiffLines = previewDiffLines
        self.previewConfirmDisclosure = previewConfirmDisclosure
        self.previewProbeBlockMessage = previewProbeBlockMessage
        self.previewProvider = previewProvider
        self.previewPlanScope = previewPlanScope
        self.previewModel = previewModel
        self.previewBaseUrl = previewBaseUrl
        self.previewKeyPoolHint = previewKeyPoolHint
        self.previewKeyPlaceholder = previewKeyPlaceholder
        self.previewVaultSaved = previewVaultSaved
        self.previewVaultSuffix = previewVaultSuffix
        let initialStore = Self.makeInitialStore(
            snapshot: snapshot,
            runtime: runtime,
            previewMode: previewMode,
            previewForceZCodeRunning: previewForceZCodeRunning,
            preselectedTargetIds: preselectedTargetIds,
            previewDiffLines: previewDiffLines,
            previewProbeBlockMessage: previewProbeBlockMessage,
            previewProvider: previewProvider,
            previewPlanScope: previewPlanScope,
            previewModel: previewModel,
            previewBaseUrl: previewBaseUrl,
            previewKeyPoolHint: previewKeyPoolHint,
            previewKeyPlaceholder: previewKeyPlaceholder,
            previewVaultSaved: previewVaultSaved,
            previewVaultSuffix: previewVaultSuffix
        )
        _store = StateObject(wrappedValue: initialStore)
    }

    private var confirmTitle: String {
        guard let action = store.pendingConfirmAction else { return "" }
        return store.confirmationSummary(for: action).title
    }

    private var confirmMessage: String {
        guard let action = store.pendingConfirmAction else { return "" }
        return store.confirmationSummary(for: action).message
    }

    private var confirmButtonLabel: String {
        guard let action = store.pendingConfirmAction else { return "确认" }
        return store.confirmationSummary(for: action).confirmLabel
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            header
            sourceCard
            if let prefsWarn = store.prefsWarningZh, !prefsWarn.isEmpty {
                HonestWarningBannerView(title: "配置读取提示", message: prefsWarn, theme: theme)
            }
            if let probe = store.probeAuthResult, probe.isBlockingFailure {
                HookupProbeBlockBanner(message: probe.messageZh, theme: theme)
            } else if let readErr = store.vaultReadError, !readErr.isEmpty {
                HonestWarningBannerView(title: "凭据库读取失败", message: readErr, theme: theme)
            }
            if store.zcodeRunning {
                zcodeBlockBar
            }
            d39Notice
            if !store.diffLines.isEmpty {
                HookupDiffPreviewPanel(lines: store.diffLines, theme: theme)
            }
            if let disc = previewConfirmDisclosure {
                HookupConfirmDisclosureCard(title: disc.title, message: disc.message, theme: theme)
            }
            targetGrid
            if let drawerId = store.expandedDrawerId,
               let target = store.targets.first(where: { $0.id == drawerId })
            {
                HookupDrawerPanel(store: store, target: target, theme: theme)
            }
            actionBar
            if let banner = store.resultBannerText {
                resultBanner(banner)
            }
            if let error = store.lastError, !error.isEmpty {
                Text(error)
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(SchemeAPalette.resolve(selected: .blue, theme: theme).error.color)
                    .lineLimit(2)
                    .textSelection(.enabled)
            }
            closedIDESection
        }
        .confirmationDialog(
            confirmTitle,
            isPresented: Binding(
                get: { store.pendingConfirmAction != nil },
                set: { if !$0 { store.pendingConfirmAction = nil } }
            ),
            titleVisibility: .visible
        ) {
            Button(confirmButtonLabel, role: .destructive) {
                let action = store.pendingConfirmAction
                store.pendingConfirmAction = nil
                switch action {
                case .apply: _ = store.applyBatch()
                case .rollback: _ = store.rollbackBatch()
                case .restoreClaude: _ = store.restoreClaude()
                case .none: break
                }
            }
            Button("取消", role: .cancel) {
                store.pendingConfirmAction = nil
            }
        } message: {
            Text(confirmMessage)
        }
        .onAppear {
            store.hydrateFromSnapshot(snapshot)
            if !previewMode {
                store.probeTargets()
            }
            store.applyPreselection(preselectedTargetIds)
        }
        .onChange(of: snapshot) { _, next in
            store.hydrateFromSnapshot(next)
        }
        .onChange(of: preselectedTargetIds) { _, next in
            store.applyPreselection(next)
        }
        .onChange(of: preselectionRevision) { _, _ in
            store.applyPreselection(preselectedTargetIds)
        }
    }

    private var subtitleColor: Color {
        theme.mode == .standardDark ? RGBA(hex: "#B8C0CE").color : theme.tokens.sub.color
    }

    private var header: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text("Agent 接入")
                .font(.system(size: 15, weight: .bold))
                .foregroundStyle(theme.tokens.text.color)
            Text("一键接入本地命令行工具")
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(subtitleColor)
            Spacer(minLength: 4)
            Text("可写入 \(store.writableSelectedCount) / \(store.targets.count)")
                .font(.system(size: 11, weight: .semibold).monospacedDigit())
                .foregroundStyle(subtitleColor)
        }
    }

    private var sourceCard: some View {
        CardContainer(theme: theme, padding: 12) {
            VStack(alignment: .leading, spacing: 10) {
                HookupSourceSelectorsView(store: store, theme: theme)
                if store.mimoProviderSelected {
                    Text(HookupNotices.mimoDHM3SingleLine)
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(subtitleColor)
                        .lineLimit(1)
                }
                if (contentWidth ?? 800) < 760 {
                    VStack(spacing: 8) {
                        labeledField("模型", text: $store.model)
                        labeledField("Base URL", text: $store.baseUrl)
                    }
                } else {
                    HStack(spacing: 8) {
                        labeledField("模型", text: $store.model)
                        labeledField("Base URL", text: $store.baseUrl)
                    }
                }
                HookupCatalogControlBar(store: store, theme: theme)
                TPMPreviewSafeToggle(
                    title: "保存推理 Key 到本机凭据库（默认开启）",
                    isOn: $store.saveInferenceKey,
                    theme: theme
                )
                VaultKeyFieldView(
                    model: store.keyVault,
                    theme: theme,
                    label: "推理 API Key",
                    unsavedPlaceholder: store.keyPlaceholder,
                    keyPoolHint: store.keyPoolHint,
                    onConfirmClear: { _ = store.clearSavedInferenceKey() }
                )
            }
        }
    }

    private func labeledField(_ title: String, text: Binding<String>) -> some View {
        TPMPreviewTextField(title: title, text: text, theme: theme)
    }

    private var zcodeBlockBar: some View {
        let amber = R10CTokens.resetPendingPill(for: theme.mode)
        return HStack(spacing: 8) {
            Image(systemName: "exclamationmark.triangle.fill")
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(amber.foreground.color)
            Text(HookupNotices.displayZCodeBlockMessage)
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(amber.foreground.color)
                .lineLimit(2)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 4)
            Button(HookupNotices.recheckLabel) {
                store.recheckZCode()
            }
            .font(.system(size: 11, weight: .semibold))
            .buttonStyle(.plain)
            .foregroundStyle(amber.foreground.color)
            .padding(.horizontal, 10)
            .frame(height: 26)
            .background(
                Capsule(style: .continuous)
                    .fill(amber.effectiveBackground.color)
            )
            .overlay(
                Capsule(style: .continuous)
                    .strokeBorder(amber.foreground.color.opacity(0.8), lineWidth: 1)
            )
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 7)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .fill(amber.effectiveBackground.color)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .strokeBorder(amber.foreground.color.opacity(0.75), lineWidth: 1)
        )
        .accessibilityIdentifier("zcode_running_block_bar")
    }

    private var d39Notice: some View {
        WellContainer(theme: theme, cornerRadius: 8, padding: 8) {
            HStack(alignment: .top, spacing: 6) {
                Image(systemName: "shield.lefthalf.filled")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(theme.tokens.link.color)
                Text(HookupNotices.d39HardBlock)
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(theme.tokens.text.color)
                    .lineLimit(2)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
            }
        }
        .accessibilityIdentifier("d39_hard_block_notice")
    }

    private var targetGridColumns: [GridItem] {
        if let contentWidth {
            let count = HookupGridMetrics.columnCount(forWidth: max(240, contentWidth))
            return Array(repeating: GridItem(.flexible(), spacing: HookupGridMetrics.gridSpacing), count: count)
        }
        return [GridItem(.adaptive(minimum: 220), spacing: HookupGridMetrics.gridSpacing)]
    }

    private var targetGrid: some View {
        CardContainer(theme: theme, padding: 12) {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text("目标工具（9 个可配置项）")
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(theme.tokens.text.color)
                    Spacer()
                    Text("闭源编辑器仅提供只读复制指引")
                        .font(.system(size: 10, weight: .medium))
                        .foregroundStyle(theme.tokens.sub.color)
                }
                LazyVGrid(columns: targetGridColumns, spacing: HookupGridMetrics.gridSpacing) {
                    ForEach(store.targets) { target in
                        HookupTargetCard(
                            target: target,
                            selected: store.isSelected(target.id),
                            zcodeRunning: store.zcodeRunning && target.id == "zcode",
                            drawerOpen: store.expandedDrawerId == target.id,
                            theme: theme,
                            onToggleSelect: { store.toggleSelection(target.id) },
                            onToggleDrawer: { store.toggleDrawer(target.id) }
                        )
                    }
                }
            }
        }
    }

    private var actionBar: some View {
        HStack(spacing: 8) {
            Button("预览配置变更 (\(store.writableSelectedCount))") {
                store.previewBatch()
            }
            .buttonStyle(SecondaryButtonStyle(theme: theme))
            .disabled(store.writableSelectedCount == 0 || store.isFullBatchBlockedByZCode)
            .help(store.isFullBatchBlockedByZCode ? "ZCode 运行中已阻断整批写入" : "预览脱敏配置差异")
            Button("确认写入") {
                store.pendingConfirmAction = .apply
            }
            .buttonStyle(PrimaryButtonStyle(theme: theme))
            .disabled(!store.canWriteBatch)
            .help(store.canWriteBatch ? "按安全顺序写入所选配置" : "请先点击“预览配置变更”核对差异")
            Button("回滚上次写入") {
                store.pendingConfirmAction = .rollback
            }
            .buttonStyle(SecondaryButtonStyle(theme: theme))
            .disabled(!store.canRollback)
            .help(store.canRollback ? "恢复最近一次写入前的配置备份" : "暂无可回滚的写入日志")
            Button("恢复 Claude 默认") {
                store.pendingConfirmAction = .restoreClaude
            }
            .buttonStyle(SecondaryButtonStyle(theme: theme))
            Spacer(minLength: 0)
            if !store.previewDisclosures.isEmpty {
                Text("合规披露 \(store.previewDisclosures.count) 项")
                    .font(.system(size: 10, weight: .medium))
                    .foregroundStyle(theme.tokens.sub.color)
            }
        }
    }

    static func resultBannerForeground(tone: String, mode: TPMThemeMode) -> RGBA {
        switch tone {
        case "ok":
            switch mode {
            case .standardLight: return RGBA(hex: "#0E5422")
            case .hcLight: return RGBA(hex: "#0D4F26")
            case .standardDark: return RGBA(hex: "#6EE79C")
            case .hcDark: return RGBA(hex: "#86EFAC")
            }
        case "rolled_back", "blocked":
            switch mode {
            case .standardLight: return RGBA(hex: "#7C2D12")
            case .hcLight: return RGBA(hex: "#783500")
            case .standardDark: return RGBA(hex: "#FCD34D")
            case .hcDark: return RGBA(hex: "#FDE68A")
            }
        default:
            switch mode {
            case .standardLight: return RGBA(hex: "#991B1B")
            case .hcLight: return RGBA(hex: "#8C101E")
            case .standardDark: return RGBA(hex: "#FCA5A5")
            case .hcDark: return RGBA(hex: "#FF9B95")
            }
        }
    }

    private func resultBanner(_ text: String) -> some View {
        let color = Self.resultBannerForeground(tone: store.resultBannerTone, mode: theme.mode)
        return HStack(spacing: 6) {
            Text(text)
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(color.color)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .background(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .fill(theme.tokens.well.color)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .strokeBorder(
                    theme.isHighContrast ? (theme.hcBorderColor ?? color).color : Color.clear,
                    lineWidth: 1
                )
        )
    }

    private var closedIDESection: some View {
        VStack(alignment: .leading, spacing: 6) {
            Button {
                closedIDEsExpanded.toggle()
            } label: {
                HStack(spacing: 4) {
                    Image(systemName: closedIDEsExpanded ? "chevron.down" : "chevron.right")
                        .font(.system(size: HookupGridMetrics.copyActionFontSize, weight: .semibold))
                    Text("闭源 IDE 只读复制指引")
                        .font(.system(size: 11, weight: .semibold))
                }
                .foregroundStyle(theme.tokens.sub.color)
                .frame(minHeight: 24)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("闭源 IDE 只读复制指引")
            .accessibilityValue(closedIDEsExpanded ? "已展开" : "已折叠")
            if closedIDEsExpanded {
                WellContainer(theme: theme, cornerRadius: 8, padding: 8) {
                    VStack(alignment: .leading, spacing: 5) {
                        ForEach(HookupTargets.closedIDEIDs, id: \.self) { id in
                            let displayName = HookupClosedIDECatalog.displayName(for: id)
                            let copied = copiedClosedIDEId == id
                            HStack(spacing: 6) {
                                BrandIconView(id: id, size: 14, theme: theme, nonCircularDarkSurface: true)
                                Text(displayName)
                                    .font(.system(size: 11, weight: .medium))
                                    .foregroundStyle(theme.tokens.text.color)
                                Spacer()
                                Button(copied ? "已复制" : "复制只读指引") {
                                    let guidance = HookupClosedIDECatalog.guidanceText(
                                        for: id, provider: store.provider, planScope: store.planScope,
                                        baseUrl: store.baseUrl, model: store.model, keyPlaceholder: store.keyPlaceholder
                                    )
                                    let pasteboard = NSPasteboard.general
                                    pasteboard.clearContents()
                                    pasteboard.setString(guidance, forType: .string)
                                    copiedClosedIDEId = id
                                }
                                .font(.system(size: 10, weight: .medium))
                                .buttonStyle(.plain)
                                .foregroundStyle(theme.tokens.link.color)
                                .frame(minWidth: 24, minHeight: 24)
                                .contentShape(Rectangle())
                                .accessibilityLabel("复制 \(displayName) 只读指引")
                                .accessibilityValue(copied ? "已复制到剪贴板" : "未复制")
                            }
                        }
                    }
                }
            }
            if !store.previewDisclosures.isEmpty {
                VStack(alignment: .leading, spacing: 3) {
                    ForEach(Array(store.previewDisclosures.enumerated()), id: \.offset) { _, line in
                        Text(line)
                            .font(.system(size: 10))
                            .foregroundStyle(theme.tokens.sub.color)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
        }
    }
}
