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
    let snapshot: DashboardSnapshot
    let abiVersion: UInt32
    var previewMode: Bool = false
    var initialPage: MainPage = .overview
    var previewSidebarCollapsed: Bool = false
    var runtime: FFIBridge.Runtime? = nil
    var onOpenSettings: () -> Void = {}

    @TPMTheme private var theme
    @State private var selectedPage: MainPage
    @State private var sidebarCollapsed: Bool
    @State private var columnVisibility: NavigationSplitViewVisibility = .all

    init(
        snapshot: DashboardSnapshot,
        abiVersion: UInt32,
        previewMode: Bool = false,
        initialPage: MainPage = .overview,
        previewSidebarCollapsed: Bool = false,
        runtime: FFIBridge.Runtime? = nil,
        onOpenSettings: @escaping () -> Void = {}
    ) {
        self.snapshot = snapshot
        self.abiVersion = abiVersion
        self.previewMode = previewMode
        self.initialPage = initialPage
        self.previewSidebarCollapsed = previewSidebarCollapsed
        self.runtime = runtime
        self.onOpenSettings = onOpenSettings
        _selectedPage = State(initialValue: initialPage)
        _sidebarCollapsed = State(initialValue: previewSidebarCollapsed)
    }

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
                if !previewMode {
                    sidebarCollapsed = SidebarWidthPolicy.resolve(
                        windowWidth: geometry.size.width,
                        currentlyCollapsed: sidebarCollapsed
                    )
                }
            }
            .onChange(of: geometry.size.width) { _, newWidth in
                guard !previewMode else { return }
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
                ToolbarStripView(
                    title: selectedPage.title,
                    snapshot: snapshot,
                    abiVersion: abiVersion,
                    previewChrome: false
                )
                .frame(height: MainWindowMetrics.toolbarHeight)
                detailContent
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
            HookupPage(snapshot: snapshot, runtime: runtime, previewMode: previewMode)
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
                        .foregroundStyle(
                            selected ? theme.tokens.text.color : theme.tokens.text.color.opacity(0.82)
                        )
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
    let snapshot: DashboardSnapshot
    let abiVersion: UInt32
    var previewChrome: Bool = false
    @TPMTheme private var theme

    var body: some View {
        let content = HStack(spacing: 10) {
            Text("Token Plan Monitor")
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(theme.tokens.sub.color)
            Text("/")
                .foregroundStyle(theme.tokens.sub.color.opacity(0.7))
            Text(title)
                .font(.system(size: 13, weight: .semibold))
                .foregroundStyle(theme.tokens.text.color)
            Spacer(minLength: 8)
            if snapshot.resetPending {
                ResetPendingPill(theme: theme, height: R10CTokens.mainResetPillHeight, fontSize: 11)
            }
            if snapshot.isStale || snapshot.offline {
                CacheStatusPill(
                    text: snapshot.cachePillLabel,
                    theme: theme,
                    height: R10CTokens.mainCachePillHeight,
                    fontSize: 11
                )
                .help(snapshot.staleDetail)
            }
            Text(snapshot.updatedLineLabel)
                .font(.system(size: R10CTokens.updatedLabelFontSize, weight: .medium).monospacedDigit())
                .foregroundStyle(theme.tokens.sub.color)
                .lineLimit(1)
                .help(snapshot.isStale ? snapshot.staleDetail : "")
            Text("ABI v\(abiVersion)")
                .font(.system(size: 10, weight: .medium).monospacedDigit())
                .foregroundStyle(theme.tokens.sub.color)
        }
        .padding(.horizontal, 16)
        .frame(maxWidth: .infinity, maxHeight: .infinity)

        if previewChrome {
            content
                .background(
                    GlassSurfaceBackdrop(kind: .toolbar, cornerRadius: 10, theme: theme)
                        .padding(6)
                )
        } else {
            content
                .background(
                    GlassSurfaceBackdrop(kind: .toolbar, cornerRadius: 0, theme: theme)
                )
        }
    }
}
