import Foundation
import Security
import SwiftUI

/// Keychain policy used by every credential slot (`D-51`).
enum KeychainPolicy {
    static let accessibility: CFString = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
    static let accessibilityName = "kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly"
}

/// Deterministic layout geometry for `D1` credential input well and reveal slot.
enum VaultFieldLayout {
    static let fieldToToggleSpacing: CGFloat = 8
    static let inputHeight: CGFloat = 32
    static let badgeAlignmentLeading = true

    static func inputFieldWidth(availableWidth: CGFloat) -> CGFloat {
        max(0, availableWidth - VaultUXTokens.revealSlotWidth - fieldToToggleSpacing)
    }

    static func fieldFillRatio(availableWidth: CGFloat) -> CGFloat {
        guard availableWidth > 0 else { return 0 }
        return inputFieldWidth(availableWidth: availableWidth) / availableWidth
    }
}

/// View model backing `D-51` zero-backfill credential fields.
@MainActor
final class VaultKeyFieldModel: ObservableObject {
    @Published var draft: String = ""
    @Published var revealed: Bool = false
    @Published var confirmClearVisible: Bool = false
    @Published var saved: Bool = false
    @Published var maskedSuffix: String? = nil
    @Published var akMaskedSuffix: String? = nil
    @Published var errorZh: String? = nil
    @Published private(set) var contextKey: String = ""

    var autoLockInterval: TimeInterval = 30
    var relockSleeper: @MainActor (TimeInterval) async throws -> Void = { interval in
        let nanoseconds = UInt64(max(0.0, interval) * 1_000_000_000)
        try await Task.sleep(nanoseconds: nanoseconds)
    }
    private var relockTask: Task<Void, Never>?
    private(set) var clearConfirmCount = 0
    private(set) var clearCancelCount = 0

    var hasDraft: Bool { !draft.isEmpty }
    var canReveal: Bool { hasDraft }

    func setDraft(_ value: String) {
        draft = value
        if value.isEmpty {
            revealed = false
            cancelRelockTimer()
        } else if revealed {
            scheduleRelockTimer()
        }
    }

    func toggleReveal() {
        guard canReveal else {
            revealed = false
            return
        }
        revealed.toggle()
        if revealed {
            scheduleRelockTimer()
        } else {
            cancelRelockTimer()
        }
    }

    func lock() {
        revealed = false
        cancelRelockTimer()
    }

    /// Blur / timeout re-lock without destroying the draft (`D-51`).
    func handleBlur() {
        lock()
    }

    func handleTimeout() {
        lock()
    }

    /// Submit: always re-lock and clear the plaintext draft from memory.
    func submitDraft() {
        lock()
        draft = ""
        confirmClearVisible = false
    }

    /// Switching account / provider / CLI / settings tab clears and re-locks.
    func switchContext(to newContext: String) {
        lock()
        draft = ""
        confirmClearVisible = false
        contextKey = newContext
    }

    /// Hiding the window re-locks and wipes the in-memory draft.
    func windowHidden() {
        lock()
        draft = ""
        confirmClearVisible = false
    }

    func markSaved(maskedSuffix: String?, akMaskedSuffix: String? = nil) {
        saved = true
        self.maskedSuffix = maskedSuffix
        self.akMaskedSuffix = akMaskedSuffix
        errorZh = nil
        lock()
        draft = ""
        confirmClearVisible = false
    }

    func markDeleted() {
        saved = false
        maskedSuffix = nil
        akMaskedSuffix = nil
        confirmClearVisible = false
        lock()
        draft = ""
    }

    /// Step 1 of the two-step inline clear confirmation.
    func beginClearConfirm() {
        guard saved else { return }
        lock()
        confirmClearVisible = true
    }

    func cancelClearConfirm() {
        if confirmClearVisible {
            clearCancelCount += 1
        }
        confirmClearVisible = false
    }

    /// Step 2: `[确认清除]` removes only the saved key, keeping account and config.
    func confirmClear() {
        if confirmClearVisible {
            clearConfirmCount += 1
        }
        confirmClearVisible = false
        saved = false
        maskedSuffix = nil
        akMaskedSuffix = nil
        errorZh = nil
        lock()
        draft = ""
    }

    private func scheduleRelockTimer() {
        cancelRelockTimer()
        let interval = max(0.05, autoLockInterval)
        let sleeper = relockSleeper
        relockTask = Task { @MainActor [weak self] in
            do {
                try await sleeper(interval)
            } catch {
                return
            }
            guard !Task.isCancelled else { return }
            self?.handleTimeout()
        }
    }

    private func cancelRelockTimer() {
        relockTask?.cancel()
        relockTask = nil
    }
}

/// `已保存` green badge (22pt tall; mask suffix only when width >= 180pt).
struct SavedBadgeView: View {
    let theme: ResolvedTheme
    let maskedSuffix: String?
    let availableWidth: CGFloat

    static func showsMaskedSuffix(availableWidth: CGFloat, maskedSuffix: String?) -> Bool {
        availableWidth >= VaultUXTokens.savedSuffixMinWidth
            && maskedSuffix?.isEmpty == false
    }

    var body: some View {
        let tokens = VaultUXTokens.savedBadge(for: theme.mode)
        HStack(spacing: 6) {
            Text(VaultUXTokens.savedLabel)
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(tokens.foreground.color)
                .lineLimit(1)
            if Self.showsMaskedSuffix(availableWidth: availableWidth, maskedSuffix: maskedSuffix),
               let suffix = maskedSuffix
            {
                Text(suffix)
                    .font(.system(size: 11, weight: .medium).monospaced())
                    .foregroundStyle(tokens.foreground.color)
                    .lineLimit(1)
                    .truncationMode(.middle)
            }
        }
        .padding(.horizontal, 8)
        .frame(height: VaultUXTokens.savedBadgeHeight)
        .background(
            RoundedRectangle(cornerRadius: 6, style: .continuous)
                .fill(tokens.effectiveBackground.color)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 6, style: .continuous)
                .strokeBorder(
                    tokens.hasBorder ? tokens.foreground.color : Color.clear,
                    lineWidth: 1
                )
        )
    }
}

/// Inline `key_pool_hint` banner placed directly below API Key inputs (`M1` / `AC-H1-01`).
struct KeyPoolHintBar: View {
    let text: String
    let theme: ResolvedTheme

    var body: some View {
        let style = HookupBannerTokens.keyPoolHint(for: theme.mode)
        Text(text)
            .font(.system(size: 11, weight: .medium))
            .foregroundStyle(style.foreground.color)
            .fixedSize(horizontal: false, vertical: true)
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
            .accessibilityIdentifier("key_pool_hint_bar")
    }
}

/// Two-step inline clear confirmation bar rendered directly below the input row.
struct ClearConfirmBar: View {
    let theme: ResolvedTheme
    let onCancel: () -> Void
    let onConfirm: () -> Void

    var body: some View {
        let tokens = VaultUXTokens.clearConfirm(for: theme.mode)
        HStack(alignment: .center, spacing: 8) {
            Text(VaultUXTokens.clearConfirmQuestion)
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(tokens.text.color)
                .lineLimit(2)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 6)
            Button(role: .cancel, action: onCancel) {
                Text(VaultUXTokens.clearCancelLabel)
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(tokens.text.color)
                    .padding(.horizontal, 8)
                    .frame(minHeight: 26)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .contentShape(Rectangle())
            .background(
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .fill(Color.clear)
            )
            .overlay(
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .strokeBorder(
                        tokens.hasBorder ? tokens.text.color : Color.clear,
                        lineWidth: 1
                    )
            )
            .accessibilityLabel(VaultUXTokens.clearCancelLabel)
            Button(role: .destructive, action: onConfirm) {
                Text(VaultUXTokens.clearConfirmLabel)
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(tokens.primaryButtonText.color)
                    .padding(.horizontal, 10)
                    .frame(minHeight: 26)
                    .background(
                        RoundedRectangle(cornerRadius: 6, style: .continuous)
                            .fill(tokens.primaryButtonBackground.color)
                    )
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .contentShape(Rectangle())
            .accessibilityLabel(VaultUXTokens.clearConfirmLabel)
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 6)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .fill(tokens.effectiveBackground.color)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .strokeBorder(
                    tokens.hasBorder ? tokens.text.color : Color.clear,
                    lineWidth: 1
                )
        )
        .accessibilityElement(children: .contain)
        .accessibilityLabel(VaultUXTokens.clearConfirmQuestion)
    }
}

/// 30pt trailing `显示`/`隐藏` draft toggle; keeps AA/AAA border legibility when empty.
struct DraftRevealToggle: View {
    @ObservedObject var model: VaultKeyFieldModel
    let theme: ResolvedTheme

    var body: some View {
        let tokens = VaultUXTokens.revealToggle(for: theme.mode)
        Button {
            guard model.canReveal else { return }
            model.toggleReveal()
        } label: {
            Text(model.revealed ? VaultUXTokens.hideLabel : VaultUXTokens.revealLabel)
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle((model.canReveal ? tokens.text : tokens.disabledText).color)
                .lineLimit(1)
                .padding(.horizontal, 6)
                .frame(minWidth: VaultUXTokens.revealSlotWidth, minHeight: 28, maxHeight: 28)
                .background(
                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                        .fill(tokens.background.color)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                        .strokeBorder(
                            model.canReveal ? theme.tokens.wellBorder.color : theme.tokens.progressTrack.color,
                            lineWidth: 1
                        )
                )
        }
        .buttonStyle(.plain)
        .disabled(!model.canReveal)
        .accessibilityLabel(model.revealed ? VaultUXTokens.hideLabel : VaultUXTokens.revealLabel)
    }
}

/// Zero-backfill secure credential field (`SecureField` / draft-only `TextField`).
struct VaultKeyFieldView: View {
    @ObservedObject var model: VaultKeyFieldModel
    let theme: ResolvedTheme
    var label: String = "API Key"
    var unsavedPlaceholder: String = "请输入 API Key"
    var keyPoolHint: String? = nil
    var onConfirmClear: (() -> Void)? = nil
    @FocusState private var focused: Bool
    @Environment(\.tpmPreviewRendering) private var previewRendering

    private var draftBinding: Binding<String> {
        Binding(
            get: { model.draft },
            set: { model.setDraft($0) }
        )
    }

    var body: some View {
        let unsavedStyle = VaultUXTokens.unsavedPlaceholderStyle(for: theme.mode)
        let placeholderColor = model.saved ? theme.tokens.sub.color : unsavedStyle.foreground.color
        let wellColor = model.saved ? theme.tokens.well.color : unsavedStyle.background.color
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Text(label)
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(theme.tokens.text.color)
                Spacer(minLength: 4)
                if model.saved && !model.confirmClearVisible {
                    Button("清除密钥") {
                        model.beginClearConfirm()
                    }
                    .font(.system(size: 10, weight: .semibold))
                    .buttonStyle(.plain)
                    .foregroundStyle(VaultUXTokens.clearConfirm(for: theme.mode).text.color)
                    .frame(minWidth: 24, minHeight: 24)
                    .contentShape(Rectangle())
                    .accessibilityLabel("清除 \(label)")
                }
            }
            if model.saved {
                GeometryReader { geo in
                    SavedBadgeView(
                        theme: theme,
                        maskedSuffix: model.maskedSuffix,
                        availableWidth: geo.size.width
                    )
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .frame(height: VaultUXTokens.savedBadgeHeight)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            HStack(spacing: VaultFieldLayout.fieldToToggleSpacing) {
                GeometryReader { geo in
                    ZStack(alignment: .leading) {
                        if model.draft.isEmpty {
                            Text(
                                VaultUXTokens.displayPlaceholder(
                                    saved: model.saved,
                                    unsavedPlaceholder: unsavedPlaceholder,
                                    width: geo.size.width
                                )
                            )
                            .font(.system(size: 12))
                            .foregroundStyle(placeholderColor)
                            .lineLimit(1)
                            .truncationMode(.tail)
                            .padding(.horizontal, 10)
                            .allowsHitTesting(false)
                        }
                        if previewRendering {
                            if !model.draft.isEmpty {
                                Text(String(repeating: "•", count: min(12, model.draft.count)))
                                    .font(.system(size: 12))
                                    .foregroundStyle(theme.tokens.text.color)
                                    .padding(.horizontal, 10)
                            }
                        } else {
                            Group {
                                if model.revealed {
                                    TextField("", text: draftBinding)
                                } else {
                                    SecureField("", text: draftBinding)
                                }
                            }
                            .textFieldStyle(.plain)
                            .font(.system(size: 12))
                            .foregroundStyle(theme.tokens.text.color)
                            .padding(.horizontal, 10)
                            .accessibilityLabel(label)
                            .accessibilityValue(
                                model.draft.isEmpty
                                    ? (model.saved ? "已安全保存" : "未填写")
                                    : (model.revealed ? "正在显示草稿" : "已输入草稿")
                            )
                            .focused($focused)
                            .onChange(of: focused) { _, isFocused in
                                if !isFocused {
                                    model.handleBlur()
                                }
                            }
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .frame(height: VaultFieldLayout.inputHeight)
                    .background(
                        RoundedRectangle(cornerRadius: 8, style: .continuous)
                            .fill(wellColor)
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: 8, style: .continuous)
                            .strokeBorder(theme.tokens.wellBorder.color, lineWidth: 1)
                    )
                }
                .frame(maxWidth: .infinity)
                .frame(height: VaultFieldLayout.inputHeight)
                DraftRevealToggle(model: model, theme: theme)
            }
            if let hint = keyPoolHint, !hint.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                KeyPoolHintBar(text: hint, theme: theme)
            }
            if model.confirmClearVisible {
                ClearConfirmBar(
                    theme: theme,
                    onCancel: { model.cancelClearConfirm() },
                    onConfirm: {
                        model.confirmClear()
                        onConfirmClear?()
                    }
                )
            }
            if let error = model.errorZh, !error.isEmpty {
                Text(error)
                    .font(.system(size: 11))
                    .foregroundStyle(SchemeAPalette.resolve(selected: .blue, theme: theme).error.color)
            }
        }
    }
}

/// Coordinates `D-51` relock + draft wipe when any settings window hides.
@MainActor
final class VaultDraftCenter {
    static let shared = VaultDraftCenter()
    private var handlers: [UUID: () -> Void] = [:]

    func register(_ handler: @escaping () -> Void) -> UUID {
        let id = UUID()
        handlers[id] = handler
        return id
    }

    func unregister(_ id: UUID) {
        handlers.removeValue(forKey: id)
    }

    func lockAndClearAll() {
        for handler in handlers.values {
            handler()
        }
    }
}
