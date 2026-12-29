import SwiftUI

struct SettingsWindowView: View {
    @State private var selectedTab: SettingsTab
    let onTabChange: (SettingsTab) -> Void
    var previewMode: Bool = false
    @TPMTheme private var theme
    @State private var adaptiveMonitoring = true
    @State private var reduceMotionInApp = false
    @State private var showOfflineBadge = true
    @State private var proxyAutoStart = false

    init(
        initialTab: SettingsTab = .plan,
        previewMode: Bool = false,
        onTabChange: @escaping (SettingsTab) -> Void = { _ in }
    ) {
        _selectedTab = State(initialValue: initialTab)
        self.onTabChange = onTabChange
        self.previewMode = previewMode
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
    }

    @ViewBuilder
    private var previewContent: some View {
        HStack(spacing: 0) {
            Spacer(minLength: 0)
            VStack(alignment: .leading, spacing: 14) {
                switch selectedTab {
                case .plan:
                    previewCard("套餐") {
                        previewRow("服务商", "火山引擎")
                        previewRow("套餐名称", "Agent Plan")
                        previewRow("套餐额度", "3.42 / 5.00")
                        previewRow("上次更新", "2026-12-30 09:30")
                    }
                    previewCard("账户") {
                        previewRow("默认账户", "default_volcengine")
                        previewRow("凭据存储", "本机钥匙串")
                    }
                case .metered:
                    previewCard("按量") {
                        previewRow("余额", "¥ 48.60")
                        previewRow("今日花费", "¥ 1.28")
                        previewRow("启动本地代理", "关")
                    }
                    previewCard("缓存") {
                        previewRow("显示离线徽章", showOfflineBadge ? "开" : "关")
                    }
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
            .frame(maxWidth: SettingsWindowMetrics.contentColumnMaxWidth, alignment: .leading)
            Spacer(minLength: 0)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        .background(theme.tokens.page.color)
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
    private var tabContent: some View {
        switch selectedTab {
        case .plan:
            SettingsForm {
                Section("套餐") {
                    LabeledContent("服务商", value: "火山引擎")
                    LabeledContent("套餐名称", value: "Agent Plan")
                    LabeledContent("套餐额度", value: "3.42 / 5.00")
                    LabeledContent("上次更新", value: "2026-12-30 09:30")
                }
                Section("账户") {
                    LabeledContent("默认账户", value: "default_volcengine")
                    LabeledContent("凭据存储", value: "本机钥匙串")
                }
            }
        case .metered:
            SettingsForm {
                Section("按量") {
                    LabeledContent("余额", value: "¥ 48.60")
                    LabeledContent("今日花费", value: "¥ 1.28")
                    Toggle("随应用启动本地代理", isOn: $proxyAutoStart)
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
