import SwiftUI

struct SettingsPlanCrudView: View {
    @ObservedObject var vm: SettingsLiveViewModel
    let runtime: FFIBridge.Runtime?
    let snapshot: DashboardSnapshot?
    let theme: ResolvedTheme

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                TextField("新账号 ID（留空更新当前）", text: $vm.newPlanAccountId)
                    .textFieldStyle(.roundedBorder)
                TextField("显示名称", text: $vm.planLabel)
                    .textFieldStyle(.roundedBorder)
                TextField("区域", text: $vm.planRegion)
                    .textFieldStyle(.roundedBorder)
                    .frame(width: 96)
            }
            HStack(spacing: 8) {
                Button("新增/更新套餐账号") {
                    _ = vm.savePlanAccount(runtime: runtime, snapshot: snapshot)
                }
                .buttonStyle(SecondaryButtonStyle(theme: theme))
                Button("删除当前账号", role: .destructive) {
                    _ = vm.deleteSelectedPlanAccount(runtime: runtime)
                }
                .buttonStyle(SecondaryButtonStyle(theme: theme))
                .disabled(vm.selectedPlanAccountId.isEmpty)
                if let fb = vm.accountFeedback {
                    Text(fb).font(.system(size: 10.5)).foregroundStyle(theme.tokens.sub.color)
                }
            }
        }
    }
}

struct SettingsMeteredCrudView: View {
    @ObservedObject var vm: SettingsLiveViewModel
    let runtime: FFIBridge.Runtime?
    let theme: ResolvedTheme

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                TextField("新按量 ID（留空更新当前）", text: $vm.newMeteredAccountId)
                    .textFieldStyle(.roundedBorder)
                TextField("显示名称", text: $vm.meteredLabel)
                    .textFieldStyle(.roundedBorder)
                TextField("按量端点 URL", text: $vm.meteredBaseUrl)
                    .textFieldStyle(.roundedBorder)
            }
            HStack(spacing: 8) {
                Button("新增/更新按量账号") {
                    _ = vm.saveMeteredAccount(runtime: runtime)
                }
                .buttonStyle(SecondaryButtonStyle(theme: theme))
                Button("删除按量账号", role: .destructive) {
                    _ = vm.deleteSelectedMeteredAccount(runtime: runtime)
                }
                .buttonStyle(SecondaryButtonStyle(theme: theme))
                .disabled(vm.selectedMeteredAccountId.isEmpty)
                if let fb = vm.meteredFeedback {
                    Text(fb).font(.system(size: 10.5)).foregroundStyle(theme.tokens.sub.color)
                }
            }
        }
    }
}

struct SettingsTierOverrideRow: View {
    @ObservedObject var vm: SettingsLiveViewModel
    let runtime: FFIBridge.Runtime?
    let snapshot: DashboardSnapshot?
    let theme: ResolvedTheme
    @Environment(\.tpmPreviewRendering) private var previewRendering

    var body: some View {
        HStack(spacing: 8) {
            Text("手动档位覆写（可选）")
                .font(.system(size: 12))
                .foregroundStyle(theme.tokens.text.color)
            Spacer(minLength: 4)
            if previewRendering {
                Text(vm.planTierOverrideInput.isEmpty ? "例如 Pro / Max" : vm.planTierOverrideInput)
                    .font(.system(size: 11.5))
                    .foregroundStyle(vm.planTierOverrideInput.isEmpty ? theme.tokens.sub.color : theme.tokens.text.color)
                    .padding(.horizontal, 8)
                    .frame(width: 140, height: 24, alignment: .leading)
                    .background(
                        RoundedRectangle(cornerRadius: 6, style: .continuous)
                            .fill(theme.tokens.well.color)
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: 6, style: .continuous)
                            .strokeBorder(theme.tokens.wellBorder.color, lineWidth: 1)
                    )
            } else {
                TextField("例如 Pro / Max", text: $vm.planTierOverrideInput)
                    .textFieldStyle(.roundedBorder)
                    .frame(width: 140)
            }
            Button("保存档位") {
                _ = vm.savePlanTierOverride(runtime: runtime, snapshot: snapshot)
            }
            .buttonStyle(SecondaryButtonStyle(theme: theme))
            .disabled(vm.selectedPlanAccountId.isEmpty)
            if let feedback = vm.tierFeedback {
                Text(feedback)
                    .font(.system(size: 10))
                    .foregroundStyle(theme.tokens.sub.color)
            }
        }
    }
}

struct SettingsAppearanceSelectors: View {
    @Binding var selectedPalette: DashboardPaletteKind
    @Binding var selectedDensity: DashboardDensityKind
    let runtime: FFIBridge.Runtime?
    let onPaletteChange: (DashboardPaletteKind) -> Void
    let onDensityChange: (DashboardDensityKind) -> Void
    let theme: ResolvedTheme

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                Text("配色预设")
                    .font(.system(size: 12))
                    .foregroundStyle(theme.tokens.text.color)
                Spacer(minLength: 4)
                ForEach(DashboardPaletteKind.allCases, id: \.self) { kind in
                    Button(kind.displayName) {
                        selectedPalette = kind
                        onPaletteChange(kind)
                        runtime?.saveAppearancePrefs(palette: kind)
                    }
                    .font(.system(size: 10, weight: selectedPalette == kind ? .semibold : .regular))
                    .buttonStyle(.plain)
                    .foregroundStyle(selectedPalette == kind ? theme.tokens.buttonText.color : theme.tokens.text.color)
                    .padding(.horizontal, 7)
                    .padding(.vertical, 4)
                    .background(
                        RoundedRectangle(cornerRadius: 6, style: .continuous)
                            .fill(selectedPalette == kind ? theme.tokens.buttonFill.color : theme.tokens.well.color)
                    )
                }
            }
            HStack(spacing: 8) {
                Text("仪表盘密度")
                    .font(.system(size: 12))
                    .foregroundStyle(theme.tokens.text.color)
                Spacer(minLength: 4)
                ForEach([DashboardDensityKind.bento, .classic], id: \.self) { kind in
                    let label = kind == .bento ? "Bento" : "经典"
                    Button(label) {
                        selectedDensity = kind
                        onDensityChange(kind)
                        runtime?.saveAppearancePrefs(density: kind)
                    }
                    .font(.system(size: 11, weight: selectedDensity == kind ? .semibold : .regular))
                    .buttonStyle(.plain)
                    .foregroundStyle(selectedDensity == kind ? theme.tokens.buttonText.color : theme.tokens.text.color)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 4)
                    .background(
                        RoundedRectangle(cornerRadius: 6, style: .continuous)
                            .fill(selectedDensity == kind ? theme.tokens.buttonFill.color : theme.tokens.well.color)
                    )
                }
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
                        Text("本地核心组件版本 v\(AppVersionInfo.displayVersion())")
                            .font(.system(size: 11, weight: .medium).monospacedDigit())
                            .foregroundStyle(theme.tokens.text.color)
                    }
                }
            }
        }
    }
}
