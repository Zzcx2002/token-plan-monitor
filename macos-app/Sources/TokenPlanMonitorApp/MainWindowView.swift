import SwiftUI

enum MainPage: String, CaseIterable, Identifiable {
    case overview
    case tokens
    case history
    case hookup
    case settings

    var id: String { rawValue }

    var title: String {
        switch self {
        case .overview: return "概览"
        case .tokens: return "Token 统计"
        case .history: return "用量历史"
        case .hookup: return "Agent 接入"
        case .settings: return "设置"
        }
    }

    var symbolName: String {
        switch self {
        case .overview: return "gauge.with.dots.needle.50percent"
        case .tokens: return "chart.bar.fill"
        case .history: return "clock.arrow.circlepath"
        case .hookup: return "link"
        case .settings: return "gearshape"
        }
    }
}

enum SidebarWidthPolicy {
    static let collapseThreshold: CGFloat = 800
    static let restoreThreshold: CGFloat = 840
    static let hysteresis: CGFloat = 40
    static let expandedWidth: CGFloat = 184
    static let collapsedWidth: CGFloat = 56

    /// Hysteresis: collapse below 800pt, restore at/above 840pt.
    static func resolve(windowWidth: CGFloat, currentlyCollapsed: Bool) -> Bool {
        if currentlyCollapsed {
            return windowWidth >= restoreThreshold ? false : true
        }
        return windowWidth < collapseThreshold ? true : false
    }
}

enum MainWindowMetrics {
    static let defaultWidth: CGFloat = 920
    static let defaultHeight: CGFloat = 640
    static let minWidth: CGFloat = 640
    static let minHeight: CGFloat = 520
    static let dashboardMaxWidth: CGFloat = 1440
    static let hookupMaxWidth: CGFloat = 1040
    static let toolbarHeight: CGFloat = 52
}

struct MainWindowView: View {
    let snapshot: MockSnapshot
    let abiVersion: UInt32
    var previewMode: Bool = false
    var onOpenSettings: () -> Void = {}

    @TPMTheme private var theme
    @State private var selectedPage: MainPage = .overview
    @State private var sidebarCollapsed: Bool = false
    @State private var columnVisibility: NavigationSplitViewVisibility = .all

    private var pageMaxWidth: CGFloat {
        selectedPage == .hookup ? MainWindowMetrics.hookupMaxWidth : MainWindowMetrics.dashboardMaxWidth
    }

    var body: some View {
        GeometryReader { geometry in
            Group {
                if previewMode {
                    previewLayout(collapsed: sidebarCollapsed)
                } else {
                    nativeLayout(collapsed: sidebarCollapsed)
                }
            }
            .onAppear {
                sidebarCollapsed = SidebarWidthPolicy.resolve(
                    windowWidth: geometry.size.width,
                    currentlyCollapsed: sidebarCollapsed
                )
            }
            .onChange(of: geometry.size.width) { _, newWidth in
                let next = SidebarWidthPolicy.resolve(
                    windowWidth: newWidth,
                    currentlyCollapsed: sidebarCollapsed
                )
                if next != sidebarCollapsed {
                    sidebarCollapsed = next
                }
            }
        }
        .background(theme.tokens.page.color)
    }

    private func previewLayout(collapsed: Bool) -> some View {
        HStack(alignment: .top, spacing: 0) {
            SidebarView(
                selectedPage: $selectedPage,
                collapsed: collapsed,
                onToggleCollapse: { sidebarCollapsed.toggle() }
            )
            .frame(width: collapsed ? SidebarWidthPolicy.collapsedWidth : SidebarWidthPolicy.expandedWidth)
            .frame(maxHeight: .infinity)
            VStack(spacing: 0) {
                ToolbarStripView(
                    title: selectedPage.title,
                    snapshot: snapshot,
                    abiVersion: abiVersion,
                    previewChrome: true
                )
                .frame(height: MainWindowMetrics.toolbarHeight)
                detailContent
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        }
    }

    private func nativeLayout(collapsed: Bool) -> some View {
        NavigationSplitView(columnVisibility: $columnVisibility) {
            SidebarView(
                selectedPage: $selectedPage,
                collapsed: collapsed,
                onToggleCollapse: { sidebarCollapsed.toggle() }
            )
            .frame(maxHeight: .infinity)
            .navigationSplitViewColumnWidth(
                min: collapsed ? SidebarWidthPolicy.collapsedWidth : SidebarWidthPolicy.expandedWidth,
                ideal: collapsed ? SidebarWidthPolicy.collapsedWidth : SidebarWidthPolicy.expandedWidth,
                max: collapsed ? SidebarWidthPolicy.collapsedWidth : SidebarWidthPolicy.expandedWidth
            )
        } detail: {
            VStack(spacing: 0) {
                detailContent
            }
            .toolbar {
                ToolbarItem(placement: .principal) {
                    Text(selectedPage.title)
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(theme.tokens.text.color)
                }
                ToolbarItem(placement: .primaryAction) {
                    HStack(spacing: 8) {
                        if snapshot.offline {
                            OfflinePill(theme: theme)
                        }
                        Text("ABI v\(abiVersion)")
                            .font(.system(size: 10, weight: .medium).monospacedDigit())
                            .foregroundStyle(theme.tokens.sub.color)
                    }
                }
            }
        }
        .navigationSplitViewStyle(.balanced)
    }

    private var detailContent: some View {
        Group {
            if previewMode {
                VStack(alignment: .leading, spacing: 16) {
                    pageContent
                }
                .padding(20)
                .frame(maxWidth: pageMaxWidth, alignment: .leading)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
            } else {
                ScrollView {
                    VStack(alignment: .leading, spacing: 16) {
                        pageContent
                    }
                    .padding(20)
                    .frame(maxWidth: pageMaxWidth, alignment: .leading)
                    .frame(maxWidth: .infinity, alignment: .center)
                }
            }
        }
        .background(theme.tokens.page.color)
    }

    @ViewBuilder
    private var pageContent: some View {
        switch selectedPage {
        case .overview:
            OverviewPage(snapshot: snapshot)
        case .tokens:
            TokensPage(snapshot: snapshot)
        case .history:
            HistoryPage(snapshot: snapshot)
        case .hookup:
            HookupPage(theme: theme)
        case .settings:
            SettingsSummaryPage(abiVersion: abiVersion, onOpenSettings: onOpenSettings)
        }
    }
}

struct SidebarView: View {
    @Binding var selectedPage: MainPage
    let collapsed: Bool
    let onToggleCollapse: () -> Void
    @TPMTheme private var theme

    var body: some View {
        VStack(alignment: collapsed ? .center : .leading, spacing: 6) {
            HStack(spacing: 8) {
                BrandIconView(id: "orca", size: 22, theme: theme)
                if !collapsed {
                    VStack(alignment: .leading, spacing: 1) {
                        Text("Token Plan")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(theme.tokens.text.color)
                        Text("Monitor")
                            .font(.system(size: 10, weight: .medium))
                            .foregroundStyle(theme.tokens.sub.color)
                    }
                }
                Spacer(minLength: 0)
            }
            .padding(.horizontal, collapsed ? 0 : 12)
            .padding(.top, 14)
            .padding(.bottom, 10)

            ForEach(MainPage.allCases) { page in
                sidebarButton(page)
            }
            Spacer(minLength: 0)
            Button(action: onToggleCollapse) {
                Image(systemName: collapsed ? "chevron.right" : "chevron.left")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(theme.tokens.sub.color)
                    .frame(width: 28, height: 28)
            }
            .buttonStyle(.plain)
            .help(collapsed ? "展开侧栏" : "折叠侧栏")
            .padding(.bottom, 10)
        }
        .padding(.horizontal, 8)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: collapsed ? .top : .topLeading)
        .background(
            GlassSurfaceBackdrop(kind: .sidebar, cornerRadius: 0, theme: theme)
        )
    }

    private func sidebarButton(_ page: MainPage) -> some View {
        let selected = page == selectedPage
        return Button {
            selectedPage = page
        } label: {
            HStack(spacing: 8) {
                if selected {
                    RoundedRectangle(cornerRadius: 1.5, style: .continuous)
                        .fill(theme.tokens.accentNonText.color)
                        .frame(width: 3, height: 16)
                } else if !collapsed {
                    Color.clear.frame(width: 3, height: 16)
                }
                Image(systemName: page.symbolName)
                    .font(.system(size: 13, weight: .medium))
                    .frame(width: 18, height: 18)
                    .foregroundStyle(selected ? theme.tokens.text.color : theme.tokens.sub.color)
                if !collapsed {
                    Text(page.title)
                        .font(.system(size: 12, weight: selected ? .semibold : .regular))
                        .foregroundStyle(selected ? theme.tokens.text.color : theme.tokens.text.color.opacity(0.82))
                        .lineLimit(1)
                    Spacer(minLength: 0)
                }
            }
            .padding(.horizontal, collapsed ? 0 : 8)
            .frame(width: collapsed ? 40 : nil, height: 34, alignment: collapsed ? .center : .leading)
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
        }
        .buttonStyle(.plain)
        .help(page.title)
        .frame(maxWidth: .infinity, alignment: collapsed ? .center : .leading)
    }
}

struct ToolbarStripView: View {
    let title: String
    let snapshot: MockSnapshot
    let abiVersion: UInt32
    var previewChrome: Bool = false
    @TPMTheme private var theme

    var body: some View {
        HStack(spacing: 10) {
            Text("Token Plan Monitor")
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(theme.tokens.sub.color)
            Text("/")
                .foregroundStyle(theme.tokens.sub.color.opacity(0.7))
            Text(title)
                .font(.system(size: 13, weight: .semibold))
                .foregroundStyle(theme.tokens.text.color)
            Spacer(minLength: 8)
            if snapshot.offline {
                OfflinePill(theme: theme)
            }
            Text("ABI v\(abiVersion)")
                .font(.system(size: 10, weight: .medium).monospacedDigit())
                .foregroundStyle(theme.tokens.sub.color)
        }
        .padding(.horizontal, 16)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(
            previewChrome
                ? AnyView(GlassSurfaceBackdrop(kind: .toolbar, cornerRadius: 10, theme: theme).padding(6))
                : AnyView(Color.clear)
        )
    }
}

struct OverviewPage: View {
    let snapshot: MockSnapshot
    @TPMTheme private var theme

    private var totalsMax: Int {
        max(1, [snapshot.tokens.input, snapshot.tokens.output, snapshot.tokens.cacheRead].max() ?? 1)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(alignment: .top, spacing: 16) {
                CardContainer(theme: theme) {
                    HStack(spacing: 16) {
                        QuotaRing(fraction: snapshot.quotaFraction, theme: theme)
                        VStack(alignment: .leading, spacing: 6) {
                            HStack(spacing: 8) {
                                Text(snapshot.planName)
                                    .font(.system(size: 15, weight: .bold))
                                    .foregroundStyle(theme.tokens.text.color)
                                if snapshot.offline {
                                    OfflinePill(theme: theme)
                                }
                            }
                            Text("服务商 \(snapshot.provider)")
                                .font(.system(size: 11, weight: .medium))
                                .foregroundStyle(theme.tokens.sub.color)
                            Text("上次更新 \(snapshot.updatedAt)")
                                .font(.system(size: 11, weight: .regular))
                                .foregroundStyle(theme.tokens.sub.color)
                            Text(String(format: "已用 %.2f / %.2f", snapshot.quotaUsed, snapshot.quotaTotal))
                                .font(.system(size: 12, weight: .semibold).monospacedDigit())
                                .foregroundStyle(theme.tokens.text.color)
                        }
                        Spacer(minLength: 0)
                    }
                }
                .frame(maxWidth: .infinity)

                CardContainer(theme: theme) {
                    VStack(alignment: .leading, spacing: 10) {
                        Text("Token 用量")
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(theme.tokens.text.color)
                        WellContainer(theme: theme) {
                            VStack(alignment: .leading, spacing: 9) {
                                ForEach(TokenCategory.allCases) { category in
                                    TokenBar(
                                        title: category.title,
                                        value: category.value(in: snapshot.tokens),
                                        maxValue: totalsMax,
                                        barColor: category == .cacheRead ? theme.tokens.link : theme.tokens.accentNonText,
                                        theme: theme
                                    )
                                }
                            }
                        }
                    }
                }
                .frame(maxWidth: .infinity)
            }

            HStack(alignment: .top, spacing: 16) {
                CardContainer(theme: theme) {
                    VStack(alignment: .leading, spacing: 10) {
                        Text("本地 AI Agent")
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(theme.tokens.text.color)
                        ForEach(snapshot.agents) { agent in
                            AgentRowView(agent: agent, theme: theme)
                        }
                    }
                }
                .frame(maxWidth: .infinity)

                CardContainer(theme: theme) {
                    VStack(alignment: .leading, spacing: 10) {
                        Text("模型占比")
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(theme.tokens.text.color)
                        ForEach(snapshot.models) { model in
                            VStack(alignment: .leading, spacing: 5) {
                                HStack {
                                    Text(model.name)
                                        .font(.system(size: 11, weight: .medium))
                                        .foregroundStyle(theme.tokens.text.color)
                                    Spacer()
                                    Text("\(Int((model.share * 100).rounded()))%")
                                        .font(.system(size: 11, weight: .semibold).monospacedDigit())
                                        .foregroundStyle(theme.tokens.sub.color)
                                }
                                GeometryReader { geo in
                                    ZStack(alignment: .leading) {
                                        RoundedRectangle(cornerRadius: 3)
                                            .fill(theme.tokens.well.color)
                                        RoundedRectangle(cornerRadius: 3)
                                            .fill(theme.tokens.accentNonText.color)
                                            .frame(width: max(2, geo.size.width * CGFloat(model.share)))
                                    }
                                }
                                .frame(height: 6)
                            }
                        }
                    }
                }
                .frame(maxWidth: .infinity)
            }
        }
    }
}

struct AgentRowView: View {
    let agent: MockAgent
    let theme: ResolvedTheme
    var island: Bool = false

    var body: some View {
        HStack(spacing: 8) {
            BrandIconView(id: agent.id, size: 18, theme: theme, island: island)
            VStack(alignment: .leading, spacing: 1) {
                Text(agent.name)
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(island ? SemanticTokens.islandText.color : theme.tokens.text.color)
                Text(agent.role)
                    .font(.system(size: 10, weight: .regular))
                    .foregroundStyle(island ? SemanticTokens.islandSub.color : theme.tokens.sub.color)
            }
            if agent.isBot {
                BotBadge(theme: theme, island: island)
            }
            Spacer(minLength: 6)
            PillLabel(
                text: agent.statusLabel,
                tokens: statusPill,
                fixedWidth: island ? IslandGridMetrics.statusPillWidth : 56,
                fontSize: 10
            )
            Text(agent.elapsedDisplay)
                .font(.system(size: 11, weight: .medium).monospacedDigit())
                .foregroundStyle(
                    agent.elapsed.isEmpty
                        ? (island ? SemanticTokens.islandSub.color : theme.tokens.sub.color)
                        : (island ? SemanticTokens.islandText.color : theme.tokens.text.color)
                )
                .frame(width: 42, alignment: .trailing)
        }
    }

    private var statusPill: PillTokens {
        if island {
            switch agent.status {
            case "running":
                return PillTokens.solid(foreground: SemanticTokens.islandLink, background: SemanticTokens.islandWell)
            case "waiting":
                return SemanticTokens.offlinePillIsland
            default:
                return PillTokens.solid(foreground: SemanticTokens.islandSub, background: SemanticTokens.islandWell)
            }
        }
        switch agent.status {
        case "running":
            return PillTokens.solid(foreground: theme.tokens.link, background: theme.tokens.well)
        case "waiting":
            return theme.offlinePill
        default:
            return PillTokens.solid(foreground: theme.tokens.sub, background: theme.tokens.well)
        }
    }
}

struct TokensPage: View {
    let snapshot: MockSnapshot
    @TPMTheme private var theme

    private var totalsMax: Int {
        max(1, [snapshot.tokens.input, snapshot.tokens.output, snapshot.tokens.cacheRead].max() ?? 1)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 16) {
                ForEach(TokenCategory.allCases) { category in
                    CardContainer(theme: theme) {
                        VStack(alignment: .leading, spacing: 8) {
                            Text(category.title)
                                .font(.system(size: 12, weight: .semibold))
                                .foregroundStyle(theme.tokens.sub.color)
                            Text(TokenFormat.compact(category.value(in: snapshot.tokens)))
                                .font(.system(size: 18, weight: .bold).monospacedDigit())
                                .foregroundStyle(theme.tokens.text.color)
                            WellContainer(theme: theme, padding: 8) {
                                TokenBar(
                                    title: category.title,
                                    value: category.value(in: snapshot.tokens),
                                    maxValue: totalsMax,
                                    barColor: category == .cacheRead ? theme.tokens.link : theme.tokens.accentNonText,
                                    theme: theme
                                )
                            }
                        }
                    }
                }
            }
            CardContainer(theme: theme) {
                VStack(alignment: .leading, spacing: 10) {
                    Text("三日用量明细")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(theme.tokens.text.color)
                    WellContainer(theme: theme, padding: 0) {
                        VStack(spacing: 0) {
                            ForEach(Array(snapshot.history.suffix(3))) { point in
                                HStack {
                                    Text(point.label)
                                        .font(.system(size: 11, weight: .medium).monospacedDigit())
                                        .foregroundStyle(theme.tokens.text.color)
                                    Spacer()
                                    Text("输入 \(TokenFormat.compact(point.input))")
                                        .font(.system(size: 11).monospacedDigit())
                                        .foregroundStyle(theme.tokens.sub.color)
                                    Text("输出 \(TokenFormat.compact(point.output))")
                                        .font(.system(size: 11).monospacedDigit())
                                        .foregroundStyle(theme.tokens.sub.color)
                                    Text("缓存读 \(TokenFormat.compact(point.cacheRead))")
                                        .font(.system(size: 11).monospacedDigit())
                                        .foregroundStyle(theme.tokens.sub.color)
                                }
                                .padding(.horizontal, 12)
                                .padding(.vertical, 9)
                                Divider().overlay(theme.tokens.wellBorder.color.opacity(0.3))
                            }
                        }
                    }
                }
            }
        }
    }
}

struct HistoryPage: View {
    let snapshot: MockSnapshot
    @TPMTheme private var theme

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            CardContainer(theme: theme) {
                VStack(alignment: .leading, spacing: 10) {
                    HStack {
                        Text("用量历史")
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(theme.tokens.text.color)
                        Spacer()
                        HStack(spacing: 10) {
                            ForEach(TokenCategory.allCases) { category in
                                HStack(spacing: 4) {
                                    Circle()
                                        .fill((category == .cacheRead ? theme.tokens.link : theme.tokens.accentNonText).color)
                                        .frame(width: 6, height: 6)
                                    Text(category.title)
                                        .font(.system(size: 10, weight: .medium))
                                        .foregroundStyle(theme.tokens.sub.color)
                                }
                            }
                        }
                    }
                    WellContainer(theme: theme, padding: 8) {
                        HistoryChart(points: snapshot.history, theme: theme)
                            .frame(height: 170)
                    }
                }
            }
            CardContainer(theme: theme) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("每日记录")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(theme.tokens.text.color)
                    ForEach(snapshot.history.reversed()) { point in
                        HStack {
                            Text(point.label)
                                .font(.system(size: 11, weight: .semibold).monospacedDigit())
                                .foregroundStyle(theme.tokens.text.color)
                            Spacer()
                            Text(TokenFormat.compact(point.total))
                                .font(.system(size: 11, weight: .semibold).monospacedDigit())
                                .foregroundStyle(theme.tokens.link.color)
                        }
                        .padding(.vertical, 4)
                    }
                }
            }
        }
    }
}

struct HookupPage: View {
    let theme: ResolvedTheme

    private let targets: [(id: String, title: String, detail: String)] = [
        ("claude_code", "Claude Code", "官方套餐直连"),
        ("codex", "Codex", "多模型目录同步"),
        ("hermes", "Hermes", "本地配置写入"),
        ("openclaw", "OpenClaw", "会话读取与接入"),
        ("opencode", "OpenCode", "批量同步"),
        ("zcode", "ZCode", "运行中自动拦截"),
        ("kimi", "Kimi Code", "声明式接入"),
        ("qwen", "Qwen Code", "配置文件同步")
    ]

    private let columns = [
        GridItem(.adaptive(minimum: 250), spacing: 12)
    ]

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Agent 接入")
                .font(.system(size: 15, weight: .bold))
                .foregroundStyle(theme.tokens.text.color)
            LazyVGrid(columns: columns, spacing: 12) {
                ForEach(targets, id: \.id) { target in
                    CardContainer(theme: theme) {
                        HStack(spacing: 10) {
                            BrandIconView(id: target.id, size: 22, theme: theme)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(target.title)
                                    .font(.system(size: 12, weight: .semibold))
                                    .foregroundStyle(theme.tokens.text.color)
                                Text(target.detail)
                                    .font(.system(size: 10, weight: .regular))
                                    .foregroundStyle(theme.tokens.sub.color)
                            }
                            Spacer(minLength: 6)
                            Button("接入") {}
                                .buttonStyle(PrimaryButtonStyle(theme: theme))
                        }
                    }
                }
            }
            WellContainer(theme: theme) {
                Text("凭证仅保存在本机钥匙串，配置写入前执行只读预检。")
                    .font(.system(size: 11, weight: .regular))
                    .foregroundStyle(theme.tokens.sub.color)
            }
        }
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
                    Text("套餐、按量、偏好与 Agent 监控在独立设置窗口中配置，快捷键 ⌘,")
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
