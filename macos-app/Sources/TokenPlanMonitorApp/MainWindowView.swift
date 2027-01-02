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
    static let hookupMaxWidth: CGFloat = 1080
    static let toolbarHeight: CGFloat = 52
}

private struct DetailPaneWidthPreferenceKey: PreferenceKey {
    static let defaultValue: CGFloat = 0
    static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) {
        let next = nextValue()
        if next > 0 { value = next }
    }
}

/// Shared cross-window UI preferences and Hookup navigation bridge.
@MainActor
final class AppNavigationState: ObservableObject {
    @Published var selectedPage: MainPage
    @Published var selectedPalette: DashboardPaletteKind
    @Published var selectedDensity: DashboardDensityKind
    @Published var preselectedHookupClis: [String]? = nil
    @Published var preselectionRevision: Int = 0
    @Published var windowWidth: CGFloat = MainWindowMetrics.defaultWidth

    init(
        selectedPage: MainPage = .overview,
        selectedPalette: DashboardPaletteKind = .blue,
        selectedDensity: DashboardDensityKind = .bento
    ) {
        self.selectedPage = selectedPage
        self.selectedPalette = selectedPalette
        self.selectedDensity = selectedDensity
    }

    func switchToHookup(preselecting clis: [String]) {
        preselectedHookupClis = clis
        preselectionRevision &+= 1
        selectedPage = .hookup
    }
}

struct MainWindowView: View {
    let snapshot: DashboardSnapshot
    let abiVersion: UInt32
    var previewMode: Bool = false
    var initialPage: MainPage = .overview
    var previewSidebarCollapsed: Bool = false
    var runtime: FFIBridge.Runtime? = nil
    @ObservedObject var navState: AppNavigationState
    var onOpenSettings: () -> Void = {}
    var onOpenSettingsTab: ((SettingsTab) -> Void)? = nil

    @TPMTheme private var theme
    @State private var sidebarCollapsed: Bool
    @State private var detailPaneWidth: CGFloat = MainWindowMetrics.defaultWidth - SidebarWidthPolicy.expandedWidth
    @State private var columnVisibility: NavigationSplitViewVisibility = .all

    init(
        snapshot: DashboardSnapshot,
        abiVersion: UInt32,
        previewMode: Bool = false,
        initialPage: MainPage = .overview,
        previewSidebarCollapsed: Bool = false,
        runtime: FFIBridge.Runtime? = nil,
        navState: AppNavigationState? = nil,
        onOpenSettings: @escaping () -> Void = {},
        onOpenSettingsTab: ((SettingsTab) -> Void)? = nil
    ) {
        self.snapshot = snapshot
        self.abiVersion = abiVersion
        self.previewMode = previewMode
        self.initialPage = initialPage
        self.previewSidebarCollapsed = previewSidebarCollapsed
        self.runtime = runtime
        self.onOpenSettings = onOpenSettings
        self.onOpenSettingsTab = onOpenSettingsTab
        let resolvedNav = navState ?? AppNavigationState(
            selectedPage: initialPage,
            selectedPalette: snapshot.appearancePalette,
            selectedDensity: snapshot.appearanceDensity
        )
        _navState = ObservedObject(wrappedValue: resolvedNav)
        _sidebarCollapsed = State(initialValue: previewSidebarCollapsed)
    }

    private var activePage: MainPage { navState.selectedPage }
    private var activePalette: DashboardPaletteKind { navState.selectedPalette }
    private var activeDensity: DashboardDensityKind { navState.selectedDensity }

    private var pageMaxWidth: CGFloat {
        activePage == .hookup ? MainWindowMetrics.hookupMaxWidth : MainWindowMetrics.dashboardMaxWidth
    }

    private func setPage(_ next: MainPage) {
        navState.selectedPage = next
    }

    private func setDensity(_ next: DashboardDensityKind) {
        navState.selectedDensity = next
        runtime?.saveAppearancePrefs(density: next)
    }

    var body: some View {
        let resolvedPalette = SchemeAPalette.resolve(selected: activePalette, theme: theme)
        let pageBinding = Binding<MainPage>(
            get: { activePage },
            set: { setPage($0) }
        )
        Group {
            if previewMode {
                GeometryReader { geometry in
                    let railWidth = sidebarCollapsed ? SidebarWidthPolicy.collapsedWidth : SidebarWidthPolicy.expandedWidth
                    let contentWidth = max(360, geometry.size.width - railWidth - 40)
                    previewLayout(collapsed: sidebarCollapsed, contentWidth: contentWidth, pageBinding: pageBinding)
                }
            } else {
                nativeLayout(
                    collapsed: sidebarCollapsed,
                    contentWidth: max(360, detailPaneWidth - 40),
                    pageBinding: pageBinding
                )
                .onChange(of: navState.windowWidth) { _, newWidth in
                    let next = SidebarWidthPolicy.resolve(
                        windowWidth: newWidth,
                        currentlyCollapsed: sidebarCollapsed
                    )
                    if next != sidebarCollapsed {
                        sidebarCollapsed = next
                    }
                }
            }
        }
        .background(resolvedPalette.surface.color)
        .environment(\.tpmPaletteId, activePalette)
        .tpmNoAnimationOnPaletteChange(activePalette)
    }

    private func previewLayout(collapsed: Bool, contentWidth: CGFloat, pageBinding: Binding<MainPage>) -> some View {
        HStack(alignment: .top, spacing: 0) {
            SidebarView(
                selectedPage: pageBinding,
                collapsed: collapsed,
                previewChrome: true,
                onToggleCollapse: { sidebarCollapsed.toggle() }
            )
            .frame(width: collapsed ? SidebarWidthPolicy.collapsedWidth : SidebarWidthPolicy.expandedWidth)
            .frame(maxHeight: .infinity)
            VStack(spacing: 0) {
                ToolbarStripView(
                    title: activePage.title,
                    snapshot: snapshot,
                    abiVersion: abiVersion,
                    previewChrome: true,
                    activePage: activePage
                )
                .frame(height: MainWindowMetrics.toolbarHeight)
                detailContent(contentWidth: contentWidth)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        }
    }

    private func nativeLayout(collapsed: Bool, contentWidth: CGFloat, pageBinding: Binding<MainPage>) -> some View {
        let targetRailWidth = collapsed ? SidebarWidthPolicy.collapsedWidth : SidebarWidthPolicy.expandedWidth
        return NavigationSplitView(columnVisibility: $columnVisibility) {
            SidebarView(
                selectedPage: pageBinding,
                collapsed: collapsed,
                previewChrome: false,
                onToggleCollapse: { sidebarCollapsed.toggle() }
            )
            .frame(maxHeight: .infinity)
            .navigationSplitViewColumnWidth(ideal: targetRailWidth)
        } detail: {
            VStack(spacing: 0) {
                ToolbarStripView(
                    title: activePage.title,
                    snapshot: snapshot,
                    abiVersion: abiVersion,
                    previewChrome: false,
                    activePage: activePage
                )
                .frame(height: MainWindowMetrics.toolbarHeight)
                detailContent(contentWidth: contentWidth)
            }
            .background(
                GeometryReader { proxy in
                    Color.clear
                        .preference(key: DetailPaneWidthPreferenceKey.self, value: proxy.size.width)
                }
            )
            .onPreferenceChange(DetailPaneWidthPreferenceKey.self) { newWidth in
                guard newWidth > 0, abs(newWidth - detailPaneWidth) >= 1.0 else { return }
                DispatchQueue.main.async {
                    if abs(newWidth - detailPaneWidth) >= 1.0 {
                        detailPaneWidth = newWidth
                    }
                }
            }
        }
        .navigationSplitViewStyle(.balanced)
    }

    private func detailContent(contentWidth: CGFloat) -> some View {
        Group {
            if previewMode {
                VStack(alignment: .leading, spacing: 16) {
                    pageContent(contentWidth: contentWidth)
                }
                .padding(20)
                .frame(maxWidth: pageMaxWidth, alignment: .leading)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
            } else {
                ScrollView {
                    VStack(alignment: .leading, spacing: 16) {
                        pageContent(contentWidth: contentWidth)
                    }
                    .padding(20)
                    .frame(maxWidth: pageMaxWidth, alignment: .leading)
                    .frame(maxWidth: .infinity, alignment: .center)
                }
                .tpmScrollEdgeSoft()
            }
        }
        .background(SchemeAPalette.resolve(selected: activePalette, theme: theme).surface.color)
    }

    @ViewBuilder
    private func pageContent(contentWidth: CGFloat) -> some View {
        switch activePage {
        case .overview:
            OverviewPage(
                snapshot: snapshot,
                forceStaticPhases: previewMode,
                contentWidth: contentWidth,
                selectedDensity: activeDensity,
                selectedPalette: activePalette,
                onSelectDensity: { setDensity($0) },
                onSwitchToTokens: { setPage(.tokens) },
                onOpenAgents: {
                    if let onOpenSettingsTab {
                        onOpenSettingsTab(.agentMonitor)
                    } else {
                        onOpenSettings()
                    }
                }
            )
        case .tokens:
            TokensPage(
                snapshot: snapshot,
                contentWidth: contentWidth,
                selectedDensity: activeDensity,
                selectedPalette: activePalette,
                runtime: runtime,
                onSelectDensity: { setDensity($0) }
            )
        case .history:
            HistoryPage(snapshot: snapshot, runtime: runtime)
        case .hookup:
            HookupPage(
                snapshot: snapshot,
                runtime: runtime,
                previewMode: previewMode,
                preselectedTargetIds: navState.preselectedHookupClis,
                preselectionRevision: navState.preselectionRevision,
                contentWidth: contentWidth
            )
            .frame(maxWidth: SettingsWindowMetrics.contentColumnMaxWidth, alignment: .leading)
            .frame(maxWidth: .infinity, alignment: .center)
        case .settings:
            SettingsSummaryPage(abiVersion: abiVersion, onOpenSettings: onOpenSettings)
                .frame(maxWidth: SettingsWindowMetrics.contentColumnMaxWidth, alignment: .leading)
                .frame(maxWidth: .infinity, alignment: .center)
        }
    }
}

struct SidebarView: View {
    @Binding var selectedPage: MainPage
    let collapsed: Bool
    var previewChrome: Bool = false
    let onToggleCollapse: () -> Void
    @TPMTheme private var theme
    @Environment(\.tpmPaletteId) private var paletteId
    @Environment(\.accessibilityReduceTransparency) private var systemReduceTransparency

    private var palette: SchemeAPalette {
        SchemeAPalette.resolve(selected: paletteId, theme: theme)
    }

    private var useSolidRT: Bool {
        theme.reduceTransparency || systemReduceTransparency
    }

    var body: some View {
        VStack(alignment: collapsed ? .center : .leading, spacing: 6) {
            HStack(spacing: 8) {
                AppIconView(size: 22, dark: theme.isDark)
                if !collapsed {
                    VStack(alignment: .leading, spacing: 1) {
                        Text("Token Plan")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(palette.text.color)
                        Text("Monitor")
                            .font(.system(size: 10, weight: .medium))
                            .foregroundStyle(palette.muted.color)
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
                    .foregroundStyle(palette.muted.color)
                    .frame(width: 28, height: 28)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help(collapsed ? "展开侧栏" : "折叠侧栏")
            .accessibilityLabel(collapsed ? "展开侧栏" : "折叠侧栏")
            .accessibilityValue(collapsed ? "已折叠" : "已展开")
            .padding(.bottom, 10)
        }
        .padding(.horizontal, 8)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: collapsed ? .top : .topLeading)
        .background(sidebarChrome)
    }

    @ViewBuilder
    private var sidebarChrome: some View {
        if useSolidRT {
            ZStack {
                GlassSurfaceHelper.reduceTransparencyFill(for: theme.mode).color
                if let border = GlassSurfaceHelper.reduceTransparencyBorder(for: theme.mode) {
                    Rectangle().strokeBorder(border.color, lineWidth: 1)
                }
            }
        } else if previewChrome {
            GlassSurfaceBackdrop(kind: .sidebar, cornerRadius: 0, theme: theme)
        } else if GlassSurfaceHelper.liquidGlassRuntimeAvailable {
            Color.clear
        } else {
            GlassSurfaceBackdrop(kind: .sidebar, cornerRadius: 0, theme: theme)
        }
    }

    private func sidebarButton(_ page: MainPage) -> some View {
        let selected = page == selectedPage
        return Button {
            selectedPage = page
        } label: {
            HStack(spacing: 8) {
                if selected {
                    RoundedRectangle(cornerRadius: 1.5, style: .continuous)
                        .fill(palette.accent.color)
                        .frame(width: 3, height: 16)
                } else if !collapsed {
                    Color.clear.frame(width: 3, height: 16)
                }
                Image(systemName: page.symbolName)
                    .font(.system(size: 13, weight: .medium))
                    .frame(width: 18, height: 18)
                    .foregroundStyle(selected ? palette.text.color : palette.muted.color)
                if !collapsed {
                    Text(page.title)
                        .font(.system(size: 12, weight: selected ? .semibold : .regular))
                        .foregroundStyle(
                            selected ? palette.text.color : palette.textSecondary.color
                        )
                        .lineLimit(1)
                    Spacer(minLength: 0)
                }
            }
            .padding(.horizontal, collapsed ? 0 : 8)
            .frame(width: collapsed ? 40 : nil, height: 34, alignment: collapsed ? .center : .leading)
            .background(
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .fill(selected ? palette.card.color : Color.clear)
            )
            .overlay(
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .strokeBorder(
                        selected ? palette.cardOuterBorder.color : Color.clear,
                        lineWidth: 1
                    )
            )
        }
        .buttonStyle(.plain)
        .help(page.title)
        .accessibilityLabel(page.title)
        .accessibilityValue(selected ? "当前页面" : "未选中")
        .accessibilityAddTraits(selected ? .isSelected : [])
        .frame(maxWidth: .infinity, alignment: collapsed ? .center : .leading)
    }
}

struct ToolbarStripView: View {
    let title: String
    let snapshot: DashboardSnapshot
    let abiVersion: UInt32
    var previewChrome: Bool = false
    var activePage: MainPage = .overview
    @TPMTheme private var theme
    @Environment(\.accessibilityReduceTransparency) private var systemReduceTransparency

    private var useSolidRT: Bool {
        theme.reduceTransparency || systemReduceTransparency
    }

    var body: some View {
        let content = HStack(spacing: 10) {
            Text("Token Plan Monitor")
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(theme.tokens.sub.color)
            Text("/")
                .foregroundStyle(SemanticTokens.toolbarSlashColor(for: theme.mode).color)
            Text(title)
                .font(.system(size: 13, weight: .semibold))
                .foregroundStyle(theme.tokens.text.color)
            Spacer(minLength: 8)
            if snapshot.resetPending {
                ResetPendingPill(theme: theme, height: R10CTokens.mainResetPillHeight, fontSize: 11)
            }
            if snapshot.showsToolbarOfflineSummary || (activePage != .overview && (snapshot.isStale || snapshot.offline)) {
                CacheStatusPill(
                    text: snapshot.cachePillLabel,
                    theme: theme,
                    height: R10CTokens.mainCachePillHeight,
                    fontSize: 11
                )
                .help(snapshot.staleDetail)
            }
            Text(AppVersionInfo.versionLabel)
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
        } else if useSolidRT {
            content
                .background(GlassSurfaceHelper.reduceTransparencyFill(for: theme.mode).color)
                .overlay(alignment: .bottom) {
                    Rectangle()
                        .fill((GlassSurfaceHelper.reduceTransparencyBorder(for: theme.mode) ?? theme.tokens.cardBorder).color)
                        .frame(height: theme.isHighContrast ? 1 : 0.5)
                }
        } else if GlassSurfaceHelper.liquidGlassRuntimeAvailable {
            content
                .background(Color.clear)
                .overlay(alignment: .bottom) {
                    Rectangle()
                        .fill(theme.tokens.cardBorder.color.opacity(0.6))
                        .frame(height: theme.isHighContrast ? 1 : 0.5)
                }
        } else {
            content
                .background(
                    GlassSurfaceBackdrop(kind: .toolbar, cornerRadius: 0, theme: theme)
                )
                .overlay(alignment: .bottom) {
                    Rectangle()
                        .fill(theme.tokens.cardBorder.color.opacity(theme.isHighContrast ? 1.0 : 0.55))
                        .frame(height: theme.isHighContrast ? 1 : 0.5)
                }
        }
    }
}
