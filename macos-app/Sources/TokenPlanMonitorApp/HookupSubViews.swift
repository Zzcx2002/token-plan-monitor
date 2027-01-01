import SwiftUI

struct HookupProbeBlockBanner: View {
    let message: String
    let theme: ResolvedTheme

    var body: some View {
        let style = HookupBannerTokens.probeAuthBlock(for: theme.mode)
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: "xmark.octagon.fill")
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(style.foreground.color)
            Text(message)
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(style.foreground.color)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .padding(.vertical, 6)
        .padding(.horizontal, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 6, style: .continuous)
                .fill(style.background.color)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 6, style: .continuous)
                .strokeBorder(style.border?.color ?? Color.clear, lineWidth: style.border != nil ? 1 : 0)
        )
        .accessibilityIdentifier("hookup_probe_block_banner")
    }
}

struct HookupDiffPreviewPanel: View {
    let lines: [HookupDiffLineModel]
    let theme: ResolvedTheme
    @Environment(\.tpmPreviewRendering) private var previewRendering

    private var lineStack: some View {
        let addedStyle = HookupBannerTokens.diffAddedLine(for: theme.mode)
        let neutralStyle = HookupBannerTokens.diffNeutralLine(for: theme.mode)
        return VStack(alignment: .leading, spacing: 2) {
            ForEach(lines) { line in
                let style = line.kind == .added ? addedStyle : neutralStyle
                Text(line.text)
                    .font(.system(size: 11, weight: .regular, design: .monospaced))
                    .foregroundStyle(style.foreground.color)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 2)
                    .background(style.background.color)
            }
        }
        .padding(.vertical, 4)
    }

    var body: some View {
        let neutralStyle = HookupBannerTokens.diffNeutralLine(for: theme.mode)
        VStack(alignment: .leading, spacing: 6) {
            Text("变更差异预览（已脱敏）")
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(theme.tokens.text.color)
            Group {
                if previewRendering {
                    lineStack
                } else {
                    ScrollView {
                        lineStack
                    }
                    .frame(maxHeight: 180)
                }
            }
            .background(
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .fill(neutralStyle.background.color)
            )
            .overlay(
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .strokeBorder(theme.tokens.wellBorder.color, lineWidth: 1)
            )
        }
        .accessibilityIdentifier("hookup_diff_preview_panel")
    }
}

struct HookupConfirmDisclosureCard: View {
    let title: String
    let message: String
    let theme: ResolvedTheme

    var body: some View {
        let style = HookupBannerTokens.keyPoolHint(for: theme.mode)
        VStack(alignment: .leading, spacing: 4) {
            Text(title)
                .font(.system(size: 11.5, weight: .semibold))
                .foregroundStyle(style.foreground.color)
            Text(message)
                .font(.system(size: 10.5, weight: .regular))
                .foregroundStyle(style.foreground.color)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.vertical, 7)
        .padding(.horizontal, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 6, style: .continuous)
                .fill(style.background.color)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 6, style: .continuous)
                .strokeBorder(style.border?.color ?? theme.tokens.cardBorder.color, lineWidth: 1)
        )
        .accessibilityIdentifier("hookup_confirm_disclosure_card")
    }
}

struct HookupSourceSelectorsView: View {
    @ObservedObject var store: HookupStore
    let theme: ResolvedTheme

    static func accountPickerOptions(
        configuredAccounts: [PlanAccountConfigModel],
        selectedAccountId: String
    ) -> [(id: String, label: String)] {
        var options: [(id: String, label: String)] = configuredAccounts.map { acc in
            let label = acc.label.isEmpty ? acc.accountId : "\(acc.label) (\(acc.accountId))"
            return (id: acc.accountId, label: label)
        }
        if !configuredAccounts.contains(where: { $0.accountId == selectedAccountId }) {
            options.append((id: selectedAccountId, label: "未配置（默认模板）"))
        }
        return options
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if !store.configuredAccounts.isEmpty {
                let options = Self.accountPickerOptions(
                    configuredAccounts: store.configuredAccounts,
                    selectedAccountId: store.accountId
                )
                HStack(spacing: 8) {
                    Text("当前账号")
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(theme.tokens.text.color)
                    Spacer(minLength: 4)
                    Picker("当前账号", selection: Binding(
                        get: { store.accountId },
                        set: { id in
                            if let acc = store.configuredAccounts.first(where: { $0.accountId == id }) {
                                store.selectAccount(acc)
                            }
                        }
                    )) {
                        ForEach(options, id: \.id) { opt in
                            Text(opt.label).tag(opt.id)
                        }
                    }
                    .labelsHidden()
                    .frame(maxWidth: 280)
                    .accessibilityIdentifier("hookup_account_picker")
                }
            }
            HStack(spacing: 8) {
                Text("套餐来源")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(theme.tokens.text.color)
                Spacer(minLength: 4)
                providerButton("volcengine", title: "火山方舟")
                providerButton("bailian", title: "阿里云百炼")
                providerButton("xiaomi_mimo", title: "小米 MiMo")
            }
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 6) {
                    scopeLabel
                    Spacer(minLength: 4)
                    scopeButtons
                }
                VStack(alignment: .leading, spacing: 6) {
                    scopeLabel
                    scopeButtons
                }
            }
            .accessibilityIdentifier("hookup_plan_scope_selector")
            if store.provider == "bailian" && store.planScope == "coding_plan" {
                BailianCodingEndpointSelectorView(store: store, theme: theme)
            }
        }
    }

    private var scopeLabel: some View {
        Text("套餐范围")
            .font(.system(size: 12, weight: .medium))
            .foregroundStyle(theme.tokens.text.color)
    }

    private var scopeButtons: some View {
        HStack(spacing: 6) {
            ForEach(HookupTargets.availablePlanScopes(for: store.provider), id: \.slug) { item in
                let selected = store.planScope == item.slug
                Button {
                    store.updatePlanScope(item.slug)
                } label: {
                    Text(item.title)
                        .font(.system(size: 11, weight: selected ? .semibold : .regular))
                        .foregroundStyle(selected ? theme.tokens.buttonText.color : theme.tokens.text.color)
                        .lineLimit(1)
                        .padding(.horizontal, 8)
                        .frame(minHeight: 24)
                        .background(
                            RoundedRectangle(cornerRadius: 6, style: .continuous)
                                .fill(selected ? theme.tokens.buttonFill.color : theme.tokens.well.color)
                        )
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("套餐范围 \(item.title)")
                .accessibilityValue(selected ? "已选中" : "未选中")
                .accessibilityAddTraits(selected ? .isSelected : [])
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
                .lineLimit(1)
                .padding(.horizontal, 8)
                .frame(minHeight: 24)
                .background(
                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                        .fill(selected ? theme.tokens.buttonFill.color : theme.tokens.well.color)
                )
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("套餐来源 \(title)")
        .accessibilityValue(selected ? "已选中" : "未选中")
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}

struct HookupDrawerPanel: View {
    @ObservedObject var store: HookupStore
    let target: HookupTargetModel
    let theme: ResolvedTheme

    var body: some View {
        let resolved = store.resolvedTargets[target.id]
        WellContainer(theme: theme, cornerRadius: 10, padding: 10) {
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 6) {
                    Text("\(target.displayName) 高级选项")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(theme.tokens.text.color)
                    Spacer()
                    let envHint = resolved?.envOverrideUsed ?? target.envOverrideHint
                    Text("路径覆写 \(envHint)")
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
                if let resolved {
                    Text("目标路径：\(HookupRedactor.redactPath(resolved.configPath, home: store.homeDirectory))")
                        .font(.system(size: 10, design: .monospaced))
                        .foregroundStyle(theme.tokens.sub.color)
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
