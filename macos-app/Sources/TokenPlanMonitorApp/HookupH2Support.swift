import SwiftUI

enum HookupClosedIDECatalog {
    static func displayName(for id: String) -> String {
        switch id.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
        case "cursor": return "Cursor"
        case "windsurf": return "Windsurf"
        case "kiro": return "Kiro"
        case "qoder": return "Qoder"
        case "trae": return "Trae"
        default: return id
        }
    }

    static func guidanceText(
        for id: String,
        provider: String,
        planScope: String,
        baseUrl: String,
        model: String,
        keyPlaceholder: String
    ) -> String {
        let name = displayName(for: id)
        let providerLabel = ProviderDisplay.localizedName(provider)
        let cleanBase = baseUrl.trimmingCharacters(in: .whitespacesAndNewlines)
        let cleanModel = model.trimmingCharacters(in: .whitespacesAndNewlines)
        let placeholder = keyPlaceholder.trimmingCharacters(in: .whitespacesAndNewlines)
        return [
            "\(name) 只读接入指引（闭源 IDE，请手动粘贴配置）：",
            "服务商：\(providerLabel)（\(planScope)）",
            "Base URL：\(cleanBase)",
            "Model：\(cleanModel)",
            "API Key：请填入对应套餐专属密钥（\(placeholder.isEmpty ? "切勿混用按量 Key" : placeholder)）"
        ].joined(separator: "\n")
    }
}

struct HookupPrefsResult: Equatable {
    let ok: Bool
    let bailianCodingEndpoint: String
    let quotaRegionHintZh: String
    let prefsWarningZh: String?
    let errorKind: String?
    let errorZh: String?
}

extension HookupPayloadBuilder {
    static let defaultBailianQuotaHintZh = "配额监控仅支持阿里云百炼北京节点（cn-beijing），切换国际推理端点不会改变配额监控区域。"

    static func bailianCodingBaseUrl(endpoint: String) -> String {
        endpoint == "intl"
            ? "https://coding-intl.dashscope.aliyuncs.com/apps/anthropic"
            : "https://coding.dashscope.aliyuncs.com/apps/anthropic"
    }

    static func hookupPrefsGetCommand() -> [String: Any] {
        ["cmd": "hookup_prefs", "payload": ["action": "get"]]
    }

    static func hookupPrefsSetCommand(bailianCodingEndpoint: String) -> [String: Any] {
        [
            "cmd": "hookup_prefs",
            "payload": [
                "action": "set",
                "bailian_coding_endpoint": bailianCodingEndpoint
            ]
        ]
    }

    static func parseHookupPrefs(_ dict: [String: Any]) -> HookupPrefsResult {
        let ok = (dict["ok"] as? Bool) ?? false
        let epRaw = (dict["bailian_coding_endpoint"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? "cn"
        let ep = epRaw == "intl" ? "intl" : "cn"
        let hint = (dict["quota_region_hint_zh"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
        return HookupPrefsResult(
            ok: ok,
            bailianCodingEndpoint: ep,
            quotaRegionHintZh: (hint?.isEmpty == false ? hint! : defaultBailianQuotaHintZh),
            prefsWarningZh: HookupErrorText.clean(dict["prefs_warning_zh"] as? String),
            errorKind: dict["error_kind"] as? String,
            errorZh: HookupErrorText.clean(dict["error_zh"] as? String)
        )
    }
}

/// Reusable honest warning banner for `vault_error_zh` and `prefs_warning_zh`.
struct HonestWarningBannerView: View {
    let title: String
    let message: String
    let theme: ResolvedTheme

    var body: some View {
        let style = HookupBannerTokens.probeAuthBlock(for: theme.mode)
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: "exclamationmark.triangle.fill")
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(style.foreground.color)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(style.foreground.color)
                Text(message)
                    .font(.system(size: 11, weight: .regular))
                    .foregroundStyle(style.foreground.color)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 7)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 6, style: .continuous)
                .fill(style.background.color)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 6, style: .continuous)
                .strokeBorder(style.border?.color ?? Color.clear, lineWidth: style.border != nil ? 1 : 0)
        )
    }
}

/// Zone 1 Bailian Coding Plan Domestic / International endpoint toggle (`M7`).
struct BailianCodingEndpointSelectorView: View {
    @ObservedObject var store: HookupStore
    let theme: ResolvedTheme

    var body: some View {
        let hint = (store.quotaRegionHintZh?.isEmpty == false)
            ? store.quotaRegionHintZh!
            : HookupPayloadBuilder.defaultBailianQuotaHintZh
        VStack(alignment: .leading, spacing: 6) {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 8) {
                    labelText
                    Spacer(minLength: 4)
                    toggleButtons
                }
                VStack(alignment: .leading, spacing: 6) {
                    labelText
                    toggleButtons
                }
            }
            KeyPoolHintBar(text: hint, theme: theme)
                .accessibilityIdentifier("bailian_quota_region_hint")
        }
        .accessibilityIdentifier("bailian_coding_endpoint_selector")
    }

    private var labelText: some View {
        Text("Coding 端点")
            .font(.system(size: 12, weight: .medium))
            .foregroundStyle(theme.tokens.text.color)
    }

    private var toggleButtons: some View {
        HStack(spacing: 6) {
            endpointButton("cn", title: "国内节点")
            endpointButton("intl", title: "国际节点")
        }
    }

    private func endpointButton(_ value: String, title: String) -> some View {
        let selected = store.bailianCodingEndpoint == value
        let host = value == "intl" ? "coding-intl.dashscope.aliyuncs.com" : "coding.dashscope.aliyuncs.com"
        return Button {
            store.updateBailianCodingEndpoint(value)
        } label: {
            Text(title)
                .font(.system(size: 11, weight: selected ? .semibold : .regular))
                .foregroundStyle(selected ? theme.tokens.buttonText.color : theme.tokens.text.color)
                .lineLimit(1)
                .padding(.horizontal, 10)
                .frame(minHeight: 24)
                .background(
                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                        .fill(selected ? theme.tokens.buttonFill.color : theme.tokens.well.color)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                        .strokeBorder(
                            theme.isHighContrast ? (theme.hcBorderColor ?? theme.tokens.wellBorder).color : Color.clear,
                            lineWidth: 1
                        )
                )
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help(host)
        .accessibilityLabel("百炼 Coding \(title)")
        .accessibilityValue(selected ? "已选中（\(host)）" : host)
        .accessibilityAddTraits(selected ? .isSelected : [])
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
        let secondaryBase = theme.mode == .standardDark ? RGBA(hex: "#B8C0CE").color : theme.tokens.sub.color
        let secondaryText = zcodeRunning ? blockedStyle.text.color : secondaryBase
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
                    .frame(minWidth: 24, minHeight: 24)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .disabled(zcodeRunning)
            .accessibilityLabel(target.displayName)
            .accessibilityValue(zcodeRunning ? "运行中已阻断" : (visualSelected ? "已选中" : "未选中"))
            .accessibilityAddTraits(visualSelected ? .isSelected : [])
            BrandIconView(id: target.brandIcon, size: 20, theme: theme, nonCircularDarkSurface: true)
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
                Text(target.displaySubtitle)
                    .font(.system(size: HookupGridMetrics.subtitleFontSize, weight: .regular))
                    .foregroundStyle(secondaryText)
                    .lineLimit(1)
            }
            Spacer(minLength: 4)
            Button(action: onToggleDrawer) {
                Image(systemName: drawerOpen ? "chevron.up" : "chevron.down")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(secondaryText)
                    .frame(minWidth: 24, minHeight: 24)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("\(target.displayName) 高级选项")
            .accessibilityValue(drawerOpen ? "已展开" : "已折叠")
        }
        .padding(.horizontal, 10)
        .frame(height: HookupGridMetrics.cardHeight)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(fillColor)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .strokeBorder(borderColor, lineWidth: 1)
        )
    }
}
