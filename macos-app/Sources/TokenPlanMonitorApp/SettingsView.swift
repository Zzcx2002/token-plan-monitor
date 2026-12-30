import SwiftUI

struct SettingsWindowView: View {
    @State private var selectedTab: SettingsTab
    let onTabChange: (SettingsTab) -> Void
    var previewMode: Bool = false
    @TPMTheme private var theme
    @StateObject private var planVault: VaultKeyFieldModel
    @StateObject private var inferenceVault: VaultKeyFieldModel
    @State private var provider: String = "volcengine"
    @State private var adaptiveMonitoring = true
    @State private var reduceMotionInApp = false
    @State private var showOfflineBadge = true
    @State private var proxyAutoStart = false
    @State private var draftCenterToken: UUID?

    init(
        initialTab: SettingsTab = .plan,
        previewMode: Bool = false,
        onTabChange: @escaping (SettingsTab) -> Void = { _ in }
    ) {
        _selectedTab = State(initialValue: initialTab)
        self.onTabChange = onTabChange
        self.previewMode = previewMode
        let plan = VaultKeyFieldModel()
        let inference = VaultKeyFieldModel()
        if previewMode {
            plan.saved = true
            plan.maskedSuffix = "••••••••8f3c"
            plan.confirmClearVisible = true
            inference.saved = true
            inference.maskedSuffix = "••••••••92ad"
        }
        _planVault = StateObject(wrappedValue: plan)
        _inferenceVault = StateObject(wrappedValue: inference)
    }

    var body: some View {
        VStack(spacing: 0) {
            tabBar
            if previewMode {
                previewContent
            } else {
                tabContent
            }
        }
        .background(theme.tokens.page.color)
        .onAppear {
            draftCenterToken = VaultDraftCenter.shared.register {
                planVault.windowHidden()
                inferenceVault.windowHidden()
            }
        }
        .onDisappear {
            if let token = draftCenterToken {
                VaultDraftCenter.shared.unregister(token)
                draftCenterToken = nil
            }
        }
        .onChange(of: selectedTab) { _, newTab in
            planVault.switchContext(to: "tab:\(newTab.rawValue)")
            inferenceVault.switchContext(to: "tab:\(newTab.rawValue)")
        }
    }

    private var tabBar: some View {
        HStack(spacing: 8) {
            ForEach(SettingsTab.allCases) { tab in
                Button {
                    selectedTab = tab
                    onTabChange(tab)
                } label: {
                    Text(tab.title)
                        .font(.system(size: 12, weight: selectedTab == tab ? .semibold : .regular))
                        .foregroundStyle(
                            selectedTab == tab ? theme.tokens.text.color : theme.tokens.sub.color
                        )
                        .padding(.horizontal, 12)
                        .padding(.vertical, 6)
                        .background(
                            RoundedRectangle(cornerRadius: 8, style: .continuous)
                                .fill(selectedTab == tab ? theme.tokens.card.color : Color.clear)
                        )
                        .overlay(
                            RoundedRectangle(cornerRadius: 8, style: .continuous)
                                .strokeBorder(
                                    selectedTab == tab ? theme.tokens.cardBorder.color : Color.clear,
                                    lineWidth: 1
                                )
                        )
                }
                .buttonStyle(.plain)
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
                        providerSelector
                        previewRow("服务商", providerDisplayName)
                        previewRow("套餐名称", "Agent Plan")
                        previewRow("套餐额度", "3.42 / 5.00")
                        previewRow("上次更新", "2026-12-30 09:30")
                    }
                    previewVaultCard
                case .metered:
                    previewCard("按量") {
                        previewRow("余额", "¥ 48.60")
                        previewRow("今日花费", "¥ 1.28")
                        previewRow("启动本地代理", "关")
                    }
                    previewVaultCard
                case .preferences:
                    previewCard("偏好") {
                        previewRow("外观", "跟随系统")
                        previewRow("减弱界面动效", reduceMotionInApp ? "开" : "关")
                        previewRow("降低透明度实色表面", "开")
                    }
                    previewCard("说明") {
                        Text("外观默认跟随系统，不在主窗口提供主题切换按钮。")
                            .font(.system(size: 11))
                            .foregroundStyle(theme.tokens.sub.color)
                    }
                case .agentMonitor:
                    previewCard("Agent 监控") {
                        previewAgentRow("hermes", "Hermes")
                        previewAgentRow("openclaw", "OpenClaw")
                        previewAgentRow("claude_code", "Claude Code")
                        previewAgentRow("codex", "Codex")
                        previewRow("启用自适应轮询", adaptiveMonitoring ? "开" : "关")
                    }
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
            providerSelector
            VaultKeyFieldView(
                model: planVault,
                theme: theme,
                label: "套餐控制面凭据"
            )
            Divider().overlay(theme.tokens.cardBorder.color)
            VaultKeyFieldView(
                model: inferenceVault,
                theme: theme,
                label: "推理 API Key"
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
                Button(providerTitle(value)) {
                    provider = value
                    planVault.switchContext(to: "provider:\(value)")
                    inferenceVault.switchContext(to: "provider:\(value)")
                }
                .font(.system(size: 11, weight: provider == value ? .semibold : .regular))
                .buttonStyle(.plain)
                .foregroundStyle(
                    provider == value ? theme.tokens.buttonText.color : theme.tokens.text.color
                )
                .padding(.horizontal, 8)
                .padding(.vertical, 4)
                .background(
                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                        .fill(
                            provider == value ? theme.tokens.buttonFill.color : theme.tokens.well.color
                        )
                )
            }
        }
    }

    private func providerTitle(_ value: String) -> String {
        switch value {
        case "volcengine": return "火山方舟"
        case "bailian": return "阿里云百炼"
        case "xiaomi_mimo": return "小米 MiMo"
        default: return value
        }
    }

    private var providerDisplayName: String {
        providerTitle(provider)
    }

    private func previewCard<Content: View>(
        _ title: String,
        @ViewBuilder rows: @escaping () -> Content
    ) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title)
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(theme.tokens.sub.color)
            CardContainer(theme: theme, padding: 12) {
                VStack(alignment: .leading, spacing: 9) {
                    rows()
                }
            }
        }
    }

    private func previewRow(_ label: String, _ value: String) -> some View {
        HStack {
            Text(label)
                .font(.system(size: 12, weight: .regular))
                .foregroundStyle(theme.tokens.text.color)
            Spacer()
            Text(value)
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(theme.tokens.sub.color)
        }
    }

    private func previewAgentRow(_ id: String, _ name: String) -> some View {
        HStack(spacing: 8) {
            BrandIconView(id: id, size: 16, theme: theme)
            Text(name)
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(theme.tokens.text.color)
            Spacer()
            Text("已启用")
                .font(.system(size: 11))
                .foregroundStyle(theme.tokens.sub.color)
        }
    }

    @ViewBuilder
    private var tabContent: some View {
        switch selectedTab {
        case .plan:
            SettingsForm {
                Section("套餐") {
                    LabeledContent("服务商", value: providerDisplayName)
                    LabeledContent("套餐名称", value: "Agent Plan")
                    LabeledContent("套餐额度", value: "3.42 / 5.00")
                    LabeledContent("上次更新", value: "2026-12-30 09:30")
                }
                Section("凭据（零回填）") {
                    providerSelector
                    VaultKeyFieldView(
                        model: planVault,
                        theme: theme,
                        label: "套餐控制面凭据"
                    )
                    VaultKeyFieldView(
                        model: inferenceVault,
                        theme: theme,
                        label: "推理 API Key"
                    )
                    Text("凭据仅保存在本机钥匙串（首次解锁后仅本机可用），界面不回填已保存明文。")
                        .font(.system(size: 11))
                        .foregroundStyle(theme.tokens.sub.color)
                }
            }
        case .metered:
            SettingsForm {
                Section("按量") {
                    LabeledContent("余额", value: "¥ 48.60")
                    LabeledContent("今日花费", value: "¥ 1.28")
                    Toggle("随应用启动本地代理", isOn: $proxyAutoStart)
                    VaultKeyFieldView(
                        model: inferenceVault,
                        theme: theme,
                        label: "按量凭据"
                    )
                }
                Section("缓存") {
                    Toggle("显示离线徽章", isOn: $showOfflineBadge)
                }
            }
        case .preferences:
            SettingsForm {
                Section("偏好") {
                    LabeledContent("外观", value: "跟随系统")
                    Toggle("减弱界面动效", isOn: $reduceMotionInApp)
                    Toggle("降低透明度时使用实色表面", isOn: .constant(true))
                        .disabled(true)
                }
                Section("说明") {
                    Text("外观默认跟随系统，不在主窗口提供主题切换按钮。")
                        .font(.system(size: 11))
                        .foregroundStyle(theme.tokens.sub.color)
                }
            }
        case .agentMonitor:
            SettingsForm {
                Section("Agent 监控") {
                    agentRow("hermes", "Hermes")
                    agentRow("openclaw", "OpenClaw")
                    agentRow("claude_code", "Claude Code")
                    agentRow("codex", "Codex")
                    Toggle("启用自适应轮询", isOn: $adaptiveMonitoring)
                }
            }
        }
    }

    private func agentRow(_ id: String, _ name: String) -> some View {
        HStack(spacing: 8) {
            BrandIconView(id: id, size: 18, theme: theme)
            Text(name)
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(theme.tokens.text.color)
            Spacer()
            Text("已启用")
                .font(.system(size: 11))
                .foregroundStyle(theme.tokens.sub.color)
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

struct SettingsSummaryPage: View {
    let abiVersion: UInt32
    let onOpenSettings: () -> Void
    @TPMTheme private var theme

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            CardContainer(theme: theme) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("设置")
                        .font(.system(size: 15, weight: .bold))
                        .foregroundStyle(theme.tokens.text.color)
                    Text("套餐、按量、偏好与 Agent 监控在独立设置窗口（760×560pt）中配置，快捷键 ⌘,")
                        .font(.system(size: 12, weight: .regular))
                        .foregroundStyle(theme.tokens.sub.color)
                    Button("打开设置窗口", action: onOpenSettings)
                        .buttonStyle(PrimaryButtonStyle(theme: theme))
                }
            }
            CardContainer(theme: theme) {
                VStack(alignment: .leading, spacing: 6) {
                    Text("共享核心")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(theme.tokens.text.color)
                    WellContainer(theme: theme) {
                        Text("libtpm_ffi.a ABI v\(abiVersion)")
                            .font(.system(size: 11, weight: .medium).monospacedDigit())
                            .foregroundStyle(theme.tokens.text.color)
                    }
                }
            }
        }
    }
}
