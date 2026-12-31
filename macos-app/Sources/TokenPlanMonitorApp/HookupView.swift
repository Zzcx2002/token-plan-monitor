import AppKit
import SwiftUI

struct HookupPage: View {
    let snapshot: DashboardSnapshot
    var runtime: FFIBridge.Runtime? = nil
    var previewMode: Bool = false
    var previewForceZCodeRunning: Bool = true
    var preselectedTargetIds: [String]? = nil
    var preselectionRevision: Int = 0
    @TPMTheme private var theme
    @StateObject private var store: HookupStore
    @State private var closedIDEsExpanded: Bool = false
    @Environment(\.tpmPreviewRendering) private var previewRendering

    init(
        snapshot: DashboardSnapshot,
        runtime: FFIBridge.Runtime? = nil,
        previewMode: Bool = false,
        previewForceZCodeRunning: Bool = true,
        preselectedTargetIds: [String]? = nil,
        preselectionRevision: Int = 0
    ) {
        self.snapshot = snapshot
        self.runtime = runtime
        self.previewMode = previewMode
        self.previewForceZCodeRunning = previewForceZCodeRunning
        self.preselectedTargetIds = preselectedTargetIds
        self.preselectionRevision = preselectionRevision
        let initialStore = HookupStore(
            runtime: runtime,
            previewMode: previewMode,
            forceZCodeRunning: previewMode && previewForceZCodeRunning
        )
        initialStore.applyPreselection(preselectedTargetIds)
        _store = StateObject(wrappedValue: initialStore)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            header
            sourceCard
            if store.zcodeRunning {
                zcodeBlockBar
            }
            d39Notice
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
                    .foregroundStyle(theme.tokens.link.color)
                    .lineLimit(2)
                    .textSelection(.enabled)
            }
            closedIDESection
        }
        .onAppear {
            if !previewMode {
                store.probeTargets()
            }
            store.applyPreselection(preselectedTargetIds)
        }
        .onChange(of: preselectedTargetIds) { _, next in
            store.applyPreselection(next)
        }
        .onChange(of: preselectionRevision) { _, _ in
            store.applyPreselection(preselectedTargetIds)
        }
    }

    private var header: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text("Agent 接入")
                .font(.system(size: 15, weight: .bold))
                .foregroundStyle(theme.tokens.text.color)
            Text("一键接入本地命令行工具")
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(theme.tokens.sub.color)
            Spacer(minLength: 4)
            Text("可写入 \(store.writableSelectedCount) / \(store.targets.count)")
                .font(.system(size: 11, weight: .semibold).monospacedDigit())
                .foregroundStyle(theme.tokens.sub.color)
        }
    }

    private var sourceCard: some View {
        CardContainer(theme: theme, padding: 12) {
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 8) {
                    Text("套餐来源")
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(theme.tokens.text.color)
                    Spacer(minLength: 4)
                    providerButton("volcengine", title: "火山方舟")
                    providerButton("bailian", title: "阿里云百炼")
                    providerButton("xiaomi_mimo", title: "小米 MiMo")
                }
                if store.mimoProviderSelected {
                    Text(HookupNotices.mimoDHM3SingleLine)
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(theme.tokens.sub.color)
                        .lineLimit(1)
                }
                HStack(spacing: 8) {
                    labeledField("模型", text: $store.model)
                    labeledField("Base URL", text: $store.baseUrl)
                }
                TPMPreviewSafeToggle(
                    title: "保存推理 Key 到本机凭据库（默认开启）",
                    isOn: $store.saveInferenceKey,
                    theme: theme
                )
                VaultKeyFieldView(
                    model: store.keyVault,
                    theme: theme,
                    label: "推理 API Key",
                    onConfirmClear: { _ = store.clearSavedInferenceKey() }
                )
            }
        }
    }

    private func providerButton(_ value: String, title: String) -> some View {
        let selected = store.provider == value
        return Button {
            store.updateProvider(value)
        } label: {
            Text(title)
                .font(.system(size: 11, weight: selected ? .semibold : .regular))
                .foregroundStyle(selected ? theme.tokens.buttonText.color : theme.tokens.text.color)
                .padding(.horizontal, 8)
                .padding(.vertical, 4)
                .background(
                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                        .fill(selected ? theme.tokens.buttonFill.color : theme.tokens.well.color)
                )
        }
        .buttonStyle(.plain)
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
            Text(HookupNotices.zcodeBlockMessage)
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
                GeometryReader { geo in
                    let columns = HookupGridMetrics.columnCount(forWidth: geo.size.width)
                    let items = Array(repeating: GridItem(.flexible(), spacing: HookupGridMetrics.gridSpacing), count: columns)
                    LazyVGrid(columns: items, spacing: HookupGridMetrics.gridSpacing) {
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
                .frame(height: gridHeight)
            }
        }
    }

    private var gridHeight: CGFloat {
        let columns = HookupGridMetrics.columnCount(forWidth: 760)
        let rows = Int(ceil(Double(store.targets.count) / Double(columns)))
        return CGFloat(rows) * HookupGridMetrics.cardHeight
            + CGFloat(max(0, rows - 1)) * HookupGridMetrics.gridSpacing
    }

    private var actionBar: some View {
        HStack(spacing: 8) {
            Button("预览配置变更 (\(store.writableSelectedCount))") {
                store.previewBatch()
            }
            .buttonStyle(SecondaryButtonStyle(theme: theme))
            .disabled(store.writableSelectedCount == 0)
            Button("确认写入") {
                store.applyBatch()
            }
            .buttonStyle(PrimaryButtonStyle(theme: theme))
            .disabled(store.writableSelectedCount == 0)
            Button("回滚上次写入") {
                store.rollbackBatch()
            }
            .buttonStyle(SecondaryButtonStyle(theme: theme))
            Button("恢复 Claude 默认") {
                store.restoreClaude()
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
            return ResolvedTheme.fixed(mode).waitingApprovalPill.foreground
        default:
            return VaultUXTokens.clearConfirm(for: mode).text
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
            }
            .buttonStyle(.plain)
            if closedIDEsExpanded {
                WellContainer(theme: theme, cornerRadius: 8, padding: 8) {
                    VStack(alignment: .leading, spacing: 5) {
                        ForEach(HookupTargets.closedIDEIDs, id: \.self) { id in
                            HStack(spacing: 6) {
                                BrandIconView(id: id, size: 14, theme: theme)
                                Text(id)
                                    .font(.system(size: 11, weight: .medium))
                                    .foregroundStyle(theme.tokens.text.color)
                                Spacer()
                                Button("复制只读指引") {
                                    let pasteboard = NSPasteboard.general
                                    pasteboard.clearContents()
                                    pasteboard.setString("只读复制指引：\(id)", forType: .string)
                                }
                                .font(.system(size: 10, weight: .medium))
                                .buttonStyle(.plain)
                                .foregroundStyle(theme.tokens.link.color)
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

struct HookupTargetCard: View {
    let target: HookupTargetModel
    let selected: Bool
    let zcodeRunning: Bool
    let drawerOpen: Bool
    let theme: ResolvedTheme
    let onToggleSelect: () -> Void
    let onToggleDrawer: () -> Void

    var body: some View {
        let blockedStyle = ZCodeBlockedCardTokens.style(for: theme.mode)
        let visualSelected = zcodeRunning ? false : selected
        let primaryText = zcodeRunning ? blockedStyle.text.color : theme.tokens.text.color
        let secondaryText = zcodeRunning ? blockedStyle.text.color : theme.tokens.sub.color
        let fillColor = zcodeRunning ? blockedStyle.background.color : theme.tokens.card.color
        let borderColor: Color = zcodeRunning
            ? blockedStyle.border.color
            : (visualSelected ? theme.tokens.accentNonText.color.opacity(0.75) : theme.tokens.cardBorder.color)

        HStack(spacing: 8) {
            Button(action: onToggleSelect) {
                Image(systemName: visualSelected ? "checkmark.square.fill" : "square")
                    .font(.system(size: 14, weight: .semibold))
                    .foregroundStyle(
                        zcodeRunning
                            ? blockedStyle.text.color
                            : (visualSelected ? theme.tokens.accentNonText.color : theme.tokens.sub.color)
                    )
            }
            .buttonStyle(.plain)
            .disabled(zcodeRunning)
            .accessibilityLabel(target.displayName)
            BrandIconView(id: target.brandIcon, size: 20, theme: theme)
            VStack(alignment: .leading, spacing: 1) {
                HStack(spacing: 4) {
                    Text(target.displayName)
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(primaryText)
                        .lineLimit(1)
                    if zcodeRunning {
                        let zcodePill = R10CTokens.resetPendingPill(for: theme.mode)
                        Text(ZCodeBlockedCardTokens.pillLabel)
                            .font(.system(size: HookupGridMetrics.copyActionFontSize, weight: .semibold))
                            .foregroundStyle(zcodePill.foreground.color)
                            .padding(.horizontal, 5)
                            .frame(height: 14)
                            .background(
                                RoundedRectangle(cornerRadius: 4, style: .continuous)
                                    .fill(zcodePill.effectiveBackground.color)
                            )
                            .overlay(
                                RoundedRectangle(cornerRadius: 4, style: .continuous)
                                    .strokeBorder(
                                        zcodePill.hasBorder ? zcodePill.foreground.color : Color.clear,
                                        lineWidth: 1
                                    )
                            )
                    }
                }
                Text(target.subtitle)
                    .font(.system(size: HookupGridMetrics.subtitleFontSize, weight: .regular))
                    .foregroundStyle(secondaryText)
                    .lineLimit(1)
            }
            Spacer(minLength: 4)
            Button(action: onToggleDrawer) {
                Image(systemName: drawerOpen ? "chevron.up" : "chevron.down")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(secondaryText)
                    .frame(width: 22, height: 22)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("高级选项")
        }
        .padding(.horizontal, 10)
        .frame(height: HookupGridMetrics.cardHeight)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: HookupGridMetrics.cardCornerRadius, style: .continuous)
                .fill(fillColor)
        )
        .overlay(
            RoundedRectangle(cornerRadius: HookupGridMetrics.cardCornerRadius, style: .continuous)
                .strokeBorder(borderColor, lineWidth: 1)
        )
    }
}

struct HookupDrawerPanel: View {
    @ObservedObject var store: HookupStore
    let target: HookupTargetModel
    let theme: ResolvedTheme

    var body: some View {
        WellContainer(theme: theme, cornerRadius: 10, padding: 10) {
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 6) {
                    Text("\(target.displayName) 高级选项")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(theme.tokens.text.color)
                    Spacer()
                    Text("路径覆写 \(target.envOverrideHint)")
                        .font(.system(size: 10, weight: .medium))
                        .foregroundStyle(theme.tokens.sub.color)
                }
                HStack(spacing: 8) {
                    TPMPreviewTextField(title: "模型", text: $store.model, theme: theme)
                    TPMPreviewTextField(title: "Base URL", text: $store.baseUrl, theme: theme)
                    if target.showsEnvKeyField {
                        TPMPreviewTextField(title: "环境变量名", text: $store.envKey, theme: theme)
                    }
                }
                if store.mimoProviderSelected {
                    Text(HookupNotices.mimoDHM3SingleLine)
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(theme.tokens.sub.color)
                        .lineLimit(1)
                }
                Text("协议模式与鉴权方式按目标 CLI 自动匹配；推理 Key 仅经只写凭据入口保存。")
                    .font(.system(size: 10))
                    .foregroundStyle(theme.tokens.sub.color)
            }
        }
    }

}
