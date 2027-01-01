import SwiftUI

struct SettingsWindowView: View {
    @State private var selectedTab: SettingsTab
    let onTabChange: (SettingsTab) -> Void
    var previewMode: Bool = false
    var runtime: FFIBridge.Runtime? = nil
    var snapshot: DashboardSnapshot? = nil
    var tabCoordinator: SettingsTabCoordinator? = nil
    var showInlineTabBar: Bool = true
    var onPaletteChange: (DashboardPaletteKind) -> Void = { _ in }
    var onDensityChange: (DashboardDensityKind) -> Void = { _ in }
    var onBringToHookup: ([String]) -> Void = { _ in }
    @TPMTheme private var theme
    @StateObject private var vm: SettingsLiveViewModel
    @StateObject private var agentsStore: SettingsAgentsStore
    @State private var selectedPalette: DashboardPaletteKind
    @State private var selectedDensity: DashboardDensityKind
    @State private var draftCenterToken: UUID?

    init(
        initialTab: SettingsTab = .plan,
        previewMode: Bool = false,
        runtime: FFIBridge.Runtime? = nil,
        snapshot: DashboardSnapshot? = nil,
        tabCoordinator: SettingsTabCoordinator? = nil,
        showInlineTabBar: Bool = true,
        onPaletteChange: @escaping (DashboardPaletteKind) -> Void = { _ in },
        onDensityChange: @escaping (DashboardDensityKind) -> Void = { _ in },
        onBringToHookup: @escaping ([String]) -> Void = { _ in },
        onTabChange: @escaping (SettingsTab) -> Void = { _ in }
    ) {
        _selectedTab = State(initialValue: initialTab)
        self.onTabChange = onTabChange
        self.previewMode = previewMode
        self.runtime = runtime
        self.snapshot = snapshot
        self.tabCoordinator = tabCoordinator
        self.showInlineTabBar = showInlineTabBar
        self.onPaletteChange = onPaletteChange
        self.onDensityChange = onDensityChange
        self.onBringToHookup = onBringToHookup

        let model = SettingsLiveViewModel()
        model.hydrate(from: snapshot, runtime: runtime)
        if previewMode {
            if model.selectedPlanAccountId.isEmpty { model.selectedPlanAccountId = "default_volcengine" }
            if model.selectedMeteredAccountId.isEmpty { model.selectedMeteredAccountId = "metered_default" }
            if snapshot?.accounts.isEmpty ?? true {
                switch model.planProvider {
                case "bailian":
                    if model.planScope == "token_plan" {
                        model.planKeyPoolHint = "请填入阿里云百炼 Token Plan 专属密钥，避免混用 Coding Plan 或按量 Key。"
                        model.planKeyPlaceholder = "阿里云百炼 Token Plan 专属密钥"
                    } else {
                        model.planKeyPoolHint = "请使用百炼 Coding Plan 专属密钥（sk-sp-...），禁止混用按量或 Token Plan 密钥。"
                        model.planKeyPlaceholder = "sk-sp-..."
                    }
                case "xiaomi_mimo":
                    model.planKeyPoolHint = "小米 MiMo Token Plan 专属密钥池（tp- / ttp- / tpp-...），禁止混用监控 Key。"
                    model.planKeyPlaceholder = "tp- / ttp- / tpp-..."
                default:
                    model.planKeyPoolHint = "请填入对应套餐（Coding Plan）专属密钥，避免混用按量 Key。"
                    model.planKeyPlaceholder = "UUID / ARK Key（方舟 API Key）"
                }
            }
        }
        _vm = StateObject(wrappedValue: model)
        _agentsStore = StateObject(
            wrappedValue: SettingsAgentsStore(
                runtime: runtime,
                initialScan: snapshot?.installedAgentsScan,
                initialUpdates: snapshot?.agentUpdates,
                initialConfig: snapshot?.agentsConfig
            )
        )
        _selectedPalette = State(initialValue: snapshot?.appearancePalette ?? .blue)
        _selectedDensity = State(initialValue: snapshot?.appearanceDensity ?? .bento)
    }

    private var activePalette: SchemeAPalette {
        SchemeAPalette.resolve(selected: selectedPalette, theme: theme)
    }

    private var planAccounts: [PlanAccountConfigModel] {
        snapshot?.configSettings?.accounts ?? []
    }

    private var meteredAccounts: [MeteredAccountConfigModel] {
        snapshot?.meteredPrefs?.accounts ?? []
    }

    private var activePlanName: String {
        if let live = snapshot?.accounts.first(where: { $0.id == vm.selectedPlanAccountId }) {
            return live.planName ?? live.name
        }
        if let name = snapshot?.planName, !name.isEmpty { return name }
        return "—"
    }

    var body: some View {
        VStack(spacing: 0) {
            if showInlineTabBar {
                tabBar
            } else {
                Spacer().frame(height: 12)
            }
            if let prefsWarn = snapshot?.prefsWarningZh, !prefsWarn.isEmpty {
                HonestWarningBannerView(title: "配置读取提示", message: prefsWarn, theme: theme)
                    .padding(.horizontal, 20)
                    .padding(.bottom, 6)
            }
            if let vaultErr = snapshot?.vaultErrorZh, !vaultErr.isEmpty {
                HonestWarningBannerView(title: "凭据库读取失败", message: vaultErr, theme: theme)
                    .padding(.horizontal, 20)
                    .padding(.bottom, 6)
            }
            if previewMode { previewContent } else { tabContent }
        }
        .background(theme.tokens.page.color)
        .onAppear {
            if let coord = tabCoordinator { selectedTab = coord.selectedTab }
            draftCenterToken = VaultDraftCenter.shared.register { vm.vaultPool.lockAndClearAll() }
        }
        .onDisappear {
            if let token = draftCenterToken {
                VaultDraftCenter.shared.unregister(token)
                draftCenterToken = nil
            }
        }
        .onChange(of: tabCoordinator?.selectedTab) { _, next in
            if let next, next != selectedTab {
                selectedTab = next
            }
        }
        .onChange(of: selectedTab) { _, next in
            if let coord = tabCoordinator, coord.selectedTab != next {
                coord.selectedTab = next
            }
            vm.vaultPool.lockAndClearAll()
        }
        .onChange(of: snapshot) { _, next in vm.hydrate(from: next, runtime: runtime) }
    }

    private var tabBar: some View {
        HStack(spacing: 8) {
            ForEach(SettingsTab.allCases) { tab in
                let selected = selectedTab == tab
                Button {
                    selectedTab = tab
                    tabCoordinator?.selectedTab = tab
                    onTabChange(tab)
                } label: {
                    Text(tab.title)
                        .font(.system(size: 12, weight: selected ? .semibold : .regular))
                        .foregroundStyle(selected ? theme.tokens.text.color : theme.tokens.sub.color)
                        .padding(.horizontal, 12)
                        .frame(minHeight: 28)
                        .background(
                            RoundedRectangle(cornerRadius: 8, style: .continuous)
                                .fill(selected ? theme.tokens.card.color : Color.clear)
                        )
                        .overlay(
                            RoundedRectangle(cornerRadius: 8, style: .continuous)
                                .strokeBorder(
                                    selected ? theme.tokens.cardBorder.color : Color.clear,
                                    lineWidth: 1
                                )
                        )
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel(tab.title)
                .accessibilityValue(selected ? "当前标签页" : "未选中")
                .accessibilityAddTraits(selected ? .isSelected : [])
            }
            Spacer()
        }
        .padding(.top, 30)
        .padding(.horizontal, 20)
        .padding(.bottom, 8)
    }

    @ViewBuilder
    private var previewContent: some View {
        HStack(alignment: .top, spacing: 0) {
            Spacer(minLength: 0)
            VStack(alignment: .leading, spacing: 14) {
                switch selectedTab {
                case .plan:
                    previewCard("套餐与凭据") {
                        planAccountSelectorRow
                        providerSelector
                        scopeSelectorRow
                        previewRow("套餐名称", activePlanName)
                        previewRow("套餐额度", vm.planQuotaText(snapshot: snapshot))
                        previewRow("上次更新", vm.planUpdatedText(snapshot: snapshot))
                        SettingsTierOverrideRow(vm: vm, runtime: runtime, snapshot: snapshot, theme: theme)
                    }
                    previewVaultCard
                case .metered:
                    previewCard("按量") {
                        meteredAccountSelectorRow
                        previewRow("余额", vm.meteredBalanceText(snapshot: snapshot))
                        previewRow("今日花费", vm.meteredTodayCostText(snapshot: snapshot))
                        previewRow("随应用启动本地代理", vm.proxyAutoStart ? "开" : "关")
                    }
                    previewMeteredVaultCard
                case .preferences:
                    previewCard("偏好") {
                        previewRow("外观", "跟随系统")
                        previewRow("显示离线徽章", vm.showOfflineBadge ? "开" : "关")
                        previewRow("减弱界面动效", vm.reduceMotionInApp ? "开" : "关")
                        previewRow("降低透明度实色表面", "开")
                    }
                    previewCard("说明") {
                        Text("外观默认跟随系统，不在主窗口提供主题切换按钮。")
                            .font(.system(size: 11))
                            .foregroundStyle(theme.tokens.sub.color)
                    }
                case .agentMonitor:
                    SettingsAgentsInstalledView(
                        store: agentsStore,
                        theme: theme,
                        palette: activePalette,
                        onBringToHookup: onBringToHookup
                    )
                }
            }
            .padding(.horizontal, 20)
            .padding(.bottom, 18)
            .frame(maxWidth: SettingsWindowMetrics.contentColumnMaxWidth, alignment: .leading)
            Spacer(minLength: 0)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        .background(theme.tokens.page.color)
    }

    private var previewVaultCard: some View {
        previewCard("凭据（零回填）") {
            VaultKeyFieldView(
                model: vm.activePlanControlVault(),
                theme: theme,
                label: "套餐控制面凭据",
                unsavedPlaceholder: "请输入 SK / 控制面密钥"
            )
            Divider().overlay(theme.tokens.cardBorder.color)
            VaultKeyFieldView(
                model: vm.activePlanInferenceVault(),
                theme: theme,
                label: "推理 API Key",
                unsavedPlaceholder: vm.planKeyPlaceholder,
                keyPoolHint: vm.planKeyPoolHint
            )
        }
    }

    private var previewMeteredVaultCard: some View {
        previewCard("按量凭据（独立槽位 · 零回填）") {
            VaultKeyFieldView(
                model: vm.activeMeteredVault(),
                theme: theme,
                label: "按量 API Key",
                unsavedPlaceholder: "请输入按量 API Key（如 sk-...）",
                keyPoolHint: vm.meteredKeyPoolHint
            )
        }
    }

    private var providerSelector: some View {
        HStack(spacing: 8) {
            Text("服务商")
                .font(.system(size: 12, weight: .regular))
                .foregroundStyle(theme.tokens.text.color)
            Spacer()
            ForEach(["volcengine", "bailian", "xiaomi_mimo"], id: \.self) { value in
                Button(ProviderDisplay.localizedName(value)) {
                    vm.planProvider = value
                    vm.planScope = SettingsLiveViewModel.defaultPlanScope(for: value)
                    vm.refreshPlanContext(runtime: runtime)
                }
                .font(.system(size: 11, weight: vm.planProvider == value ? .semibold : .regular))
                .buttonStyle(.plain)
                .foregroundStyle(vm.planProvider == value ? theme.tokens.buttonText.color : theme.tokens.text.color)
                .padding(.horizontal, 8)
                .padding(.vertical, 4)
                .background(
                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                        .fill(vm.planProvider == value ? theme.tokens.buttonFill.color : theme.tokens.well.color)
                )
            }
        }
    }

    private var planAccountSelectorRow: some View {
        HStack(spacing: 8) {
            Text("当前账号").font(.system(size: 12)).foregroundStyle(theme.tokens.text.color)
            Spacer()
            if planAccounts.isEmpty {
                Text("暂无套餐账号").font(.system(size: 11)).foregroundStyle(theme.tokens.sub.color)
            } else {
                Picker("套餐账号", selection: Binding(
                    get: { vm.selectedPlanAccountId },
                    set: { vm.selectPlanAccount($0, snapshot: snapshot, runtime: runtime) }
                )) {
                    ForEach(planAccounts, id: \.accountId) { acc in
                        let title = acc.label.isEmpty ? acc.accountId : "\(acc.label) (\(acc.accountId))"
                        Text(title).tag(acc.accountId)
                    }
                }
                .labelsHidden()
                .frame(maxWidth: 260)
            }
        }
    }

    private var meteredAccountSelectorRow: some View {
        HStack(spacing: 8) {
            Text("按量账号").font(.system(size: 12)).foregroundStyle(theme.tokens.text.color)
            Spacer()
            if meteredAccounts.isEmpty {
                Text("暂无按量账号").font(.system(size: 11)).foregroundStyle(theme.tokens.sub.color)
            } else {
                Picker("按量账号", selection: Binding(
                    get: { vm.selectedMeteredAccountId },
                    set: { vm.selectMeteredAccount($0, snapshot: snapshot) }
                )) {
                    ForEach(meteredAccounts, id: \.accountId) { acc in
                        let title = acc.label.isEmpty ? acc.accountId : "\(acc.label) (\(acc.accountId))"
                        Text(title).tag(acc.accountId)
                    }
                }
                .labelsHidden()
                .frame(maxWidth: 260)
            }
        }
    }

    private var scopeSelectorRow: some View {
        HStack(spacing: 6) {
            Text("套餐范围").font(.system(size: 12)).foregroundStyle(theme.tokens.text.color)
            Spacer()
            ForEach(SettingsLiveViewModel.availablePlanScopes(for: vm.planProvider), id: \.slug) { item in
                let selected = vm.planScope == item.slug
                Button(item.title) {
                    vm.planScope = item.slug
                    vm.refreshPlanContext(runtime: runtime)
                }
                .font(.system(size: 10.5, weight: selected ? .semibold : .regular))
                .buttonStyle(.plain)
                .foregroundStyle(selected ? theme.tokens.buttonText.color : theme.tokens.text.color)
                .padding(.horizontal, 7)
                .padding(.vertical, 4)
                .background(
                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                        .fill(selected ? theme.tokens.buttonFill.color : theme.tokens.well.color)
                )
            }
        }
    }

    private func previewCard<Content: View>(
        _ title: String,
        @ViewBuilder rows: @escaping () -> Content
    ) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title).font(.system(size: 12, weight: .semibold)).foregroundStyle(theme.tokens.sub.color)
            CardContainer(theme: theme, padding: 12) {
                VStack(alignment: .leading, spacing: 9) { rows() }
            }
        }
    }

    private func previewRow(_ label: String, _ value: String) -> some View {
        HStack {
            Text(label).font(.system(size: 12)).foregroundStyle(theme.tokens.text.color)
            Spacer()
            Text(value).font(.system(size: 12, weight: .medium)).foregroundStyle(theme.tokens.sub.color)
        }
    }

    @ViewBuilder
    private var tabContent: some View {
        switch selectedTab {
        case .plan:
            SettingsForm {
                Section("套餐") {
                    planAccountSelectorRow
                    providerSelector
                    scopeSelectorRow
                    LabeledContent("套餐名称", value: activePlanName)
                    LabeledContent("套餐额度", value: vm.planQuotaText(snapshot: snapshot))
                    LabeledContent("上次更新", value: vm.planUpdatedText(snapshot: snapshot))
                    if snapshot?.accounts.isEmpty ?? true {
                        Text("尚未获取套餐实时数据，请在下方填写账号与凭据并刷新。")
                            .font(.system(size: 11)).foregroundStyle(theme.tokens.sub.color)
                    }
                    SettingsTierOverrideRow(vm: vm, runtime: runtime, snapshot: snapshot, theme: theme)
                    SettingsPlanCrudView(vm: vm, runtime: runtime, snapshot: snapshot, theme: theme)
                }
                Section("凭据（零回填）") {
                    TextField("Access Key ID（可选）", text: $vm.planAkDraft).textFieldStyle(.roundedBorder)
                    VaultKeyFieldView(
                        model: vm.activePlanControlVault(), theme: theme,
                        label: "套餐控制面凭据", unsavedPlaceholder: "请输入 SK / 控制面密钥",
                        onConfirmClear: { _ = vm.deletePlanControlCredentials(runtime: runtime) }
                    )
                    Button("保存套餐控制面凭据") { _ = vm.savePlanControlCredentials(runtime: runtime) }
                        .buttonStyle(SecondaryButtonStyle(theme: theme))
                    VaultKeyFieldView(
                        model: vm.activePlanInferenceVault(), theme: theme,
                        label: "推理 API Key", unsavedPlaceholder: vm.planKeyPlaceholder,
                        keyPoolHint: vm.planKeyPoolHint,
                        onConfirmClear: {
                            _ = vm.clearSavedInferenceKey(
                                accountId: vm.selectedPlanAccountId, scopeSlug: vm.planScope,
                                snapshot: snapshot, runtime: runtime
                            )
                        }
                    )
                    Button("保存推理 API Key") { _ = vm.savePlanInferenceKey(runtime: runtime) }
                        .buttonStyle(SecondaryButtonStyle(theme: theme))
                    Text("凭据仅保存在本机钥匙串（首次解锁后仅本机可用），界面不回填已保存明文。")
                        .font(.system(size: 11)).foregroundStyle(theme.tokens.sub.color)
                }
            }
        case .metered:
            SettingsForm {
                Section("按量") {
                    meteredAccountSelectorRow
                    LabeledContent("余额", value: vm.meteredBalanceText(snapshot: snapshot))
                    LabeledContent("今日花费", value: vm.meteredTodayCostText(snapshot: snapshot))
                    if snapshot?.metered?.accountDetails.isEmpty ?? true {
                        Text("暂无按量余额与账单数据，请先配置按量账号与官方端点。")
                            .font(.system(size: 11)).foregroundStyle(theme.tokens.sub.color)
                    }
                    SettingsMeteredCrudView(vm: vm, runtime: runtime, theme: theme)
                    Toggle("随应用启动本地代理", isOn: Binding(
                        get: { vm.proxyAutoStart },
                        set: { vm.updateProxyAutoStart($0, runtime: runtime, snapshot: snapshot) }
                    ))
                    VaultKeyFieldView(
                        model: vm.activeMeteredVault(), theme: theme,
                        label: "按量 API Key", unsavedPlaceholder: "请输入按量 API Key（如 sk-...）",
                        keyPoolHint: vm.meteredKeyPoolHint,
                        onConfirmClear: { _ = vm.clearMeteredKey(runtime: runtime) }
                    )
                    Button("保存按量 API Key") { _ = vm.saveMeteredKey(runtime: runtime) }
                        .buttonStyle(SecondaryButtonStyle(theme: theme))
                }
                Section("缓存") {
                    Toggle("显示离线徽章", isOn: Binding(
                        get: { vm.showOfflineBadge },
                        set: { vm.updateShowOfflineBadge($0, runtime: runtime) }
                    ))
                }
            }
        case .preferences:
            SettingsForm {
                Section("偏好") {
                    LabeledContent("外观", value: "跟随系统")
                    SettingsAppearanceSelectors(
                        selectedPalette: $selectedPalette, selectedDensity: $selectedDensity,
                        runtime: runtime, onPaletteChange: onPaletteChange,
                        onDensityChange: onDensityChange, theme: theme
                    )
                    Toggle("显示离线徽章", isOn: Binding(
                        get: { vm.showOfflineBadge },
                        set: { vm.updateShowOfflineBadge($0, runtime: runtime) }
                    ))
                    Toggle("减弱界面动效", isOn: Binding(
                        get: { vm.reduceMotionInApp },
                        set: { vm.updateReduceMotionInApp($0, runtime: runtime) }
                    ))
                    LabeledContent("降低透明度时使用实色表面", value: "已启用（系统策略）")
                    if let feedback = vm.prefsFeedback {
                        Text(feedback).font(.system(size: 10.5)).foregroundStyle(theme.tokens.sub.color)
                    }
                }
                Section("说明") {
                    Text("外观默认跟随系统，不在主窗口提供主题切换按钮。")
                        .font(.system(size: 11)).foregroundStyle(theme.tokens.sub.color)
                }
            }
        case .agentMonitor:
            ScrollView {
                SettingsAgentsInstalledView(
                    store: agentsStore, theme: theme, palette: activePalette, onBringToHookup: onBringToHookup
                )
                .padding(.horizontal, 20)
                .padding(.vertical, 12)
                .frame(maxWidth: SettingsWindowMetrics.contentColumnMaxWidth, alignment: .leading)
                .frame(maxWidth: .infinity, alignment: .center)
            }
            .background(theme.tokens.page.color)
        }
    }
}

/// Grouped Form with the required solid-content modifiers and 880pt centered column.
struct SettingsForm<Content: View>: View {
    @ViewBuilder let content: () -> Content
    @TPMTheme private var theme

    var body: some View {
        HStack(spacing: 0) {
            Spacer(minLength: 0)
            Form {
                content()
            }
            .formStyle(.grouped)
            .scrollContentBackground(.hidden)
            .contentMargins(.top, 8, for: .scrollContent)
            .frame(maxWidth: SettingsWindowMetrics.contentColumnMaxWidth)
            .tint(theme.tokens.buttonFill.color)
            Spacer(minLength: 0)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(theme.tokens.page.color)
    }
}
