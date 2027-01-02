import AppKit
import SwiftUI

/// 1-col Inset Grouped `Settings -> Agents` view (`row_h = 36pt`, `>= 10pt`,
/// sole primary CTA `保存监控设置`, manual-only update checks, L2 `agents:extended` 2-col grid).
struct SettingsAgentsInstalledView: View {
    @ObservedObject var store: SettingsAgentsStore
    let theme: ResolvedTheme
    let palette: SchemeAPalette
    var onBringToHookup: ([String]) -> Void = { _ in }
    @State private var extendedExpanded: Bool = false

    static let installedRowHeight: CGFloat = 36

    var body: some View {
        let partitioned = store.partitionCatalog()
        return VStack(alignment: .leading, spacing: 12) {
            masterTogglesCard
            installedHeader(count: partitioned.installed.count)
            installedCard(entries: partitioned.installed)
            hookBlocksSection
            if let feedback = store.statusFeedback, !feedback.isEmpty {
                Text(feedback)
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(store.statusFeedbackIsError ? palette.error.color : palette.accentLink.color)
                    .textSelection(.enabled)
            }
            extendedSection(entries: partitioned.uninstalled)
        }
        .alert(
            store.pendingConfirmSpec?.title ?? "",
            isPresented: Binding(
                get: { store.pendingConfirmSpec != nil },
                set: { if !$0 { store.pendingConfirmSpec = nil } }
            ),
            presenting: store.pendingConfirmSpec
        ) { _ in
            Button("取消", role: .cancel) {
                store.pendingConfirmSpec = nil
            }
            Button("确认安装") {
                store.applyConfirmedL1Hooks()
            }
        } message: { spec in
            Text(spec.body)
        }
        .alert(
            store.pendingUninstallSpec?.title ?? "",
            isPresented: Binding(
                get: { store.pendingUninstallSpec != nil },
                set: { if !$0 { store.pendingUninstallSpec = nil } }
            ),
            presenting: store.pendingUninstallSpec
        ) { _ in
            Button("取消", role: .cancel) {
                store.pendingUninstallSpec = nil
            }
            Button("确认移除", role: .destructive) {
                store.applyConfirmedUninstallClaudeHook()
            }
        } message: { spec in
            Text(spec.body)
        }
    }

    private var masterTogglesCard: some View {
        SchemeACard(palette: palette, padding: 12) {
            VStack(spacing: 8) {
                TPMPreviewSafeToggle(title: "启用 Agent 监控", isOn: $store.masterEnabled, theme: theme)
                TPMPreviewSafeToggle(title: "显示桌面灵动岛", isOn: $store.showIsland, theme: theme)
                TPMPreviewSafeToggle(title: "在悬浮卡底部显示 Agent 条", isOn: $store.showOnCard, theme: theme)
                TPMPreviewSafeToggle(title: "待机时保持显示灵动岛", isOn: $store.islandShowIdle, theme: theme)
            }
        }
    }

    private func installedHeader(count: Int) -> some View {
        HStack(spacing: 6) {
            Text("监控的 Agent (\(count) 已装)")
                .font(.system(size: 13, weight: .semibold))
                .foregroundStyle(palette.text.color)
                .lineLimit(1)
            Spacer(minLength: 8)
            Button(store.isScanning ? "扫描中…" : "扫描已装") {
                store.scanInstalled()
            }
            .buttonStyle(SecondaryButtonStyle(theme: theme))
            Button(store.isCheckingUpdates ? "检查中…" : "检查更新") {
                store.checkUpdatesManual(forceRefresh: false)
            }
            .buttonStyle(SecondaryButtonStyle(theme: theme))
            Button("保存监控设置") {
                store.saveMonitoringSettings()
            }
            .buttonStyle(PrimaryButtonStyle(theme: theme))
        }
    }

    private func installedCard(entries: [AgentCatalogItem]) -> some View {
        SchemeACard(palette: palette, padding: 0) {
            VStack(spacing: 0) {
                if entries.isEmpty {
                    Text("暂未检测到已装 Agent，点击「扫描已装」刷新")
                        .font(.system(size: 11))
                        .foregroundStyle(palette.muted.color)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal, 14)
                        .frame(height: Self.installedRowHeight)
                } else {
                    ForEach(Array(entries.enumerated()), id: \.element.id) { idx, entry in
                        if idx > 0 {
                            Rectangle()
                                .fill(palette.seam.color)
                                .frame(height: 1)
                                .padding(.leading, 14)
                        }
                        installedRow(entry)
                    }
                }
                Rectangle().fill(palette.seam.color).frame(height: 1)
                cardFooter
            }
        }
    }

    private func installedRow(_ entry: AgentCatalogItem) -> some View {
        let rec = store.scanRecord(for: entry.agentId)
        let channel = (rec?.detectedChannel.isEmpty == false ? rec?.detectedChannel : nil) ?? "进程"
        let versionLabel = SettingsAgentsStore.formatVersionLabel(rec?.version)
        let badge = store.resolveStatusBadge(for: entry.agentId)
        let neutral = SettingsAgentsBadgeColors.resolve(kind: .neutral, isDark: palette.isDark, paletteId: palette.id)
        let isEnabled = store.enabledAgents.contains(entry.agentId)
        let hasAction = (store.updateResult(for: entry.agentId)?.updateCommand ?? entry.defaultUpdateCommand) != nil
            || (store.updateResult(for: entry.agentId)?.releaseUrl ?? entry.defaultReleaseURL) != nil

        return HStack(spacing: 6) {
            BrandIconView(id: entry.brandIcon, size: 16, theme: theme, nonCircularDarkSurface: true)
            Button {
                if isEnabled { store.enabledAgents.remove(entry.agentId) }
                else { store.enabledAgents.insert(entry.agentId) }
            } label: {
                HStack(spacing: 5) {
                    Image(systemName: isEnabled ? "checkmark.square.fill" : "square")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(isEnabled ? palette.accent.color : palette.muted.color)
                    Text(entry.label)
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(palette.text.color)
                        .lineLimit(1)
                }
                .frame(minHeight: 24)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("启用监控 \(entry.label)")
            .accessibilityValue(isEnabled ? "已启用" : "未启用")
            .accessibilityAddTraits(isEnabled ? .isSelected : [])
            Spacer(minLength: 4)
            slotPill(channel, colors: neutral, width: 56, mono: false)
            slotPill(versionLabel, colors: neutral, width: 68, mono: true)
            if let badge {
                let colors = SettingsAgentsBadgeColors.resolve(kind: badge.kind, isDark: palette.isDark, paletteId: palette.id)
                if badge.clickable {
                    Button {
                        triggerUpdateAction(entry.agentId)
                    } label: {
                        slotPill(badge.label, colors: colors, width: 96, mono: false)
                            .frame(minWidth: 24, minHeight: 24)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .help(badge.tooltip)
                    .accessibilityLabel("\(entry.label) \(badge.label)")
                    .accessibilityHint("点击执行手动更新指引")
                    .tpmLinkPointer()
                } else {
                    slotPill(badge.label, colors: colors, width: 96, mono: false)
                        .help(badge.tooltip)
                }
            } else {
                Color.clear.frame(width: 96, height: 18)
            }
            if hasAction {
                let isLinkOnly = (store.updateResult(for: entry.agentId)?.updateCommand ?? entry.defaultUpdateCommand) == nil
                Button {
                    triggerUpdateAction(entry.agentId)
                } label: {
                    Image(systemName: isLinkOnly ? "arrow.up.right.square" : "doc.on.doc")
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(palette.muted.color)
                        .frame(minWidth: 24, minHeight: 24)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .help(isLinkOnly ? "点击打开并复制 Release 链接" : "点击复制官方更新命令（不静默升级）")
                .accessibilityLabel(isLinkOnly ? "打开 \(entry.label) Release 链接" : "复制 \(entry.label) 更新命令")
                .tpmLinkPointer()
            } else {
                Color.clear.frame(width: 24, height: 24)
            }
        }
        .padding(.horizontal, 14)
        .frame(height: Self.installedRowHeight)
    }

    private func triggerUpdateAction(_ agentId: String) {
        store.performManualUpdateAction(
            for: agentId,
            copyHandler: { text in
                let pb = NSPasteboard.general
                pb.clearContents()
                pb.setString(text, forType: .string)
            },
            openURLHandler: { url in
                NSWorkspace.shared.open(url)
            }
        )
    }

    private func slotPill(_ label: String, colors: SettingsAgentsBadgeColors, width: CGFloat, mono: Bool) -> some View {
        Text(label)
            .font(mono ? .system(size: 10, design: .monospaced) : .system(size: 10, weight: .medium))
            .foregroundStyle(colors.foreground.color)
            .lineLimit(1)
            .frame(width: width, height: 18)
            .background(Capsule(style: .continuous).fill(colors.background.color))
            .overlay(Capsule(style: .continuous).strokeBorder(colors.border?.color ?? Color.clear, lineWidth: 1))
    }

    private var cardFooter: some View {
        let pendingCount = store.pendingHookInstallTargets().count
        let cliCount = store.detectedHookupClis().count
        return HStack(spacing: 8) {
            if pendingCount > 0 {
                Button("安装状态 Hook (\(pendingCount))") {
                    store.pendingConfirmSpec = store.makeHookConfirmSpec()
                }
                .buttonStyle(SecondaryButtonStyle(theme: theme))
            }
            Spacer(minLength: 8)
            Button(store.step2FooterLabel()) {
                store.bringDetectedClisToHookup(onSwitchToHookup: onBringToHookup)
            }
            .buttonStyle(SecondaryButtonStyle(theme: theme))
            .disabled(cliCount == 0)
        }
        .padding(.horizontal, 14)
        .frame(height: 40)
    }

    static let claudeHookSecondaryLabel = "移除 Hook"
    static let antigravityHookSecondaryLabel = "重新检测"

    static func antigravityHookCommand(executablePath: String? = Bundle.main.executablePath) -> String {
        let trimmed = executablePath?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let exe = trimmed.isEmpty ? "TokenPlanMonitor" : trimmed
        let escaped = exe
            .replacingOccurrences(of: "\\", with: "\\\\")
            .replacingOccurrences(of: "\"", with: "\\\"")
        return "\"\(escaped)\" agent-hook --agent antigravity"
    }

    private var hookBlocksSection: some View {
        let agCmd = Self.antigravityHookCommand()
        return VStack(alignment: .leading, spacing: 8) {
            Text("Hook 精确状态接入")
                .font(.system(size: 13, weight: .semibold))
                .foregroundStyle(palette.text.color)
            hookWell(
                "claude_code",
                "Claude Code",
                "本地状态 Hook 配置",
                "安装 Hook",
                Self.claudeHookSecondaryLabel,
                primaryAction: {
                    if let spec = store.makeHookConfirmSpec() {
                        store.pendingConfirmSpec = spec
                    } else {
                        store.statusFeedback = "已安装或暂无待安装的状态 Hook，请先扫描。"
                        store.statusFeedbackIsError = false
                    }
                },
                secondaryAction: {
                    store.pendingUninstallSpec = store.makeClaudeUninstallConfirmSpec()
                }
            )
            hookWell(
                "antigravity",
                "Antigravity",
                agCmd,
                "复制 Hook 命令",
                Self.antigravityHookSecondaryLabel,
                primaryAction: {
                    let pb = NSPasteboard.general
                    pb.clearContents()
                    pb.setString(agCmd, forType: .string)
                    store.statusFeedback = "已复制 Antigravity Hook 命令。"
                },
                secondaryAction: { store.scanInstalled() }
            )
        }
    }

    private func hookWell(
        _ icon: String,
        _ name: String,
        _ detail: String,
        _ btn1: String,
        _ btn2: String,
        primaryAction: @escaping () -> Void,
        secondaryAction: @escaping () -> Void
    ) -> some View {
        let borderColor = (palette.hcBorder ?? palette.cardOuterBorder).color
        return HStack(spacing: 8) {
            BrandIconView(id: icon, size: 16, theme: theme, nonCircularDarkSurface: true)
            VStack(alignment: .leading, spacing: 2) {
                Text(name).font(.system(size: 12, weight: .semibold)).foregroundStyle(palette.text.color)
                Text(detail).font(.system(size: 10, design: .monospaced)).foregroundStyle(palette.muted.color).lineLimit(1)
            }
            Spacer(minLength: 8)
            Button(btn1, action: primaryAction).buttonStyle(SecondaryButtonStyle(theme: theme))
            Button(btn2, action: secondaryAction).buttonStyle(SecondaryButtonStyle(theme: theme))
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .fill(palette.wellInset.color)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .strokeBorder(borderColor, lineWidth: 1)
        )
    }

    private func extendedSection(entries: [AgentCatalogItem]) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Button {
                extendedExpanded.toggle()
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: extendedExpanded ? "chevron.down" : "chevron.right")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(palette.muted.color)
                    Text("扩展 Agent、自定义进程与通用 Hook")
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(palette.text.color)
                        .lineLimit(1)
                    Spacer(minLength: 12)
                    Text("其余 \(entries.count) 项")
                        .font(.system(size: 11, weight: .medium).monospacedDigit())
                        .foregroundStyle(palette.muted.color)
                        .lineLimit(1)
                }
                .padding(.vertical, 4)
                .frame(minHeight: 24)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("扩展 Agent、自定义进程与通用 Hook")
            .accessibilityValue(extendedExpanded ? "已展开" : "已折叠")

            if extendedExpanded {
                SchemeACard(palette: palette, padding: 12) {
                    VStack(alignment: .leading, spacing: 10) {
                        LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 8) {
                            ForEach(entries) { entry in
                                let enabled = store.enabledAgents.contains(entry.agentId)
                                Button {
                                    if enabled { store.enabledAgents.remove(entry.agentId) }
                                    else { store.enabledAgents.insert(entry.agentId) }
                                } label: {
                                    HStack(spacing: 6) {
                                        BrandIconView(id: entry.brandIcon, size: 15, theme: theme, nonCircularDarkSurface: true)
                                        Image(systemName: enabled ? "checkmark.square.fill" : "square")
                                            .font(.system(size: 12))
                                            .foregroundStyle(enabled ? palette.accent.color : palette.muted.color)
                                        Text(entry.label)
                                            .font(.system(size: 11, weight: .medium))
                                            .foregroundStyle(palette.text.color)
                                            .lineLimit(1)
                                        Spacer(minLength: 0)
                                    }
                                    .frame(minHeight: 26)
                                    .contentShape(Rectangle())
                                }
                                .buttonStyle(.plain)
                                .accessibilityLabel("启用监控 \(entry.label)")
                                .accessibilityValue(enabled ? "已启用" : "未启用")
                                .accessibilityAddTraits(enabled ? .isSelected : [])
                            }
                        }
                        TPMPreviewSafeToggle(title: "监控 Orca 托管会话（只读本地数据库）", isOn: $store.monitorOrca, theme: theme)
                        TPMPreviewTextField(title: "自定义进程关键字（逗号分隔）", text: $store.customKeywords, theme: theme)
                    }
                }
            }
        }
    }
}
