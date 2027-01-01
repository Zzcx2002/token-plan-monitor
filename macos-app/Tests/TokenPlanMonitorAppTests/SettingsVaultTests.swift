import Foundation
import Security
import Testing
@testable import TokenPlanMonitorApp

@MainActor
@Suite struct SettingsVaultTests {
    @Test func d51PlaceholderSwitchesAt320AndBadgeSuffixAt180() {
        #expect(VaultUXTokens.placeholder(forWidth: 320) == "已安全保存（留空保持不变，输入新密钥将覆盖）")
        #expect(VaultUXTokens.placeholder(forWidth: 480) == "已安全保存（留空保持不变，输入新密钥将覆盖）")
        #expect(VaultUXTokens.placeholder(forWidth: 319.9) == "已安全保存 · 留空保持不变")
        #expect(VaultUXTokens.placeholder(forWidth: 180) == "已安全保存 · 留空保持不变")
        #expect(VaultUXTokens.placeholderWideThreshold == 320)

        #expect(SavedBadgeView.showsMaskedSuffix(availableWidth: 180, maskedSuffix: "••••8f3c"))
        #expect(SavedBadgeView.showsMaskedSuffix(availableWidth: 240, maskedSuffix: "••••8f3c"))
        #expect(!SavedBadgeView.showsMaskedSuffix(availableWidth: 179.9, maskedSuffix: "••••8f3c"))
        #expect(!SavedBadgeView.showsMaskedSuffix(availableWidth: 240, maskedSuffix: nil))
        #expect(!SavedBadgeView.showsMaskedSuffix(availableWidth: 240, maskedSuffix: ""))
        #expect(VaultUXTokens.clearConfirmQuestion == "确认清除凭据库中已保存的密钥？（仅删密钥，保留账号与配置）")
        #expect(VaultUXTokens.clearCancelLabel == "取消")
        #expect(VaultUXTokens.clearConfirmLabel == "确认清除")
        #expect(VaultUXTokens.revealLabel == "显示")
        #expect(VaultUXTokens.hideLabel == "隐藏")
    }

    @Test func d51ZeroBackfillAndRevealToggleRules() {
        let model = VaultKeyFieldModel()
        #expect(model.draft.isEmpty)
        #expect(!model.revealed)
        #expect(!model.canReveal)
        model.toggleReveal()
        #expect(!model.revealed, "empty draft cannot reveal")

        model.setDraft("sk-draft-only-1234")
        #expect(model.canReveal)
        model.toggleReveal()
        #expect(model.revealed)
        model.toggleReveal()
        #expect(!model.revealed)

        model.submitDraft()
        #expect(!model.revealed)
        #expect(model.draft.isEmpty, "submit wipes draft and never backfills")

        model.markSaved(maskedSuffix: "••••••••8f3c")
        #expect(model.saved)
        #expect(model.draft.isEmpty, "saved credentials never backfill plaintext")
        #expect(model.maskedSuffix == "••••••••8f3c")
        #expect(!model.revealed)
    }

    @Test func d51RelocksOnBlurContextSwitchSubmitAndWindowHide() {
        let model = VaultKeyFieldModel()
        model.setDraft("sk-first-draft")
        model.toggleReveal()
        #expect(model.revealed)
        model.handleBlur()
        #expect(!model.revealed)
        #expect(model.draft == "sk-first-draft", "blur only relocks, keeps draft")

        model.toggleReveal()
        model.switchContext(to: "account:other")
        #expect(!model.revealed)
        #expect(model.draft.isEmpty)
        #expect(model.contextKey == "account:other")

        model.setDraft("sk-second-draft")
        model.toggleReveal()
        model.switchContext(to: "tab:metered")
        #expect(!model.revealed)
        #expect(model.draft.isEmpty)

        model.setDraft("sk-third-draft")
        model.toggleReveal()
        model.windowHidden()
        #expect(!model.revealed)
        #expect(model.draft.isEmpty, "hiding window wipes in-memory draft")
    }

    @Test func d51TimeoutAutoRelocks() async throws {
        let model = VaultKeyFieldModel()
        var resumeSleep: CheckedContinuation<Void, Never>?
        var startedSleep: CheckedContinuation<Void, Never>?
        model.relockSleeper = { _ in
            startedSleep?.resume()
            startedSleep = nil
            await withCheckedContinuation { cont in
                resumeSleep = cont
            }
        }
        model.autoLockInterval = 30
        model.setDraft("sk-timeout-draft")
        let waitStart = Task { @MainActor in
            await withCheckedContinuation { cont in
                startedSleep = cont
                model.toggleReveal()
            }
        }
        await waitStart.value
        #expect(model.revealed)
        resumeSleep?.resume()
        resumeSleep = nil
        await Task.yield()
        await Task.yield()
        #expect(!model.revealed)
        #expect(model.draft == "sk-timeout-draft")
    }

    @Test func d51TwoStepInlineClearKeepsStateUntilConfirmed() {
        let model = VaultKeyFieldModel()
        model.markSaved(maskedSuffix: "••••••••8f3c")
        #expect(model.saved)
        #expect(!model.confirmClearVisible)
        model.beginClearConfirm()
        #expect(model.confirmClearVisible)
        #expect(!model.revealed)
        model.cancelClearConfirm()
        #expect(!model.confirmClearVisible)
        #expect(model.saved)
        #expect(model.maskedSuffix == "••••••••8f3c")
        #expect(model.clearCancelCount == 1)
        #expect(model.clearConfirmCount == 0)

        model.beginClearConfirm()
        model.confirmClear()
        #expect(!model.confirmClearVisible)
        #expect(!model.saved)
        #expect(model.maskedSuffix == nil)
        #expect(model.clearConfirmCount == 1)
        #expect(model.draft.isEmpty)
    }

    @Test func d51KeychainPolicyUsesAfterFirstUnlockThisDeviceOnly() {
        #expect(KeychainPolicy.accessibilityName == "kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly")
        #expect(KeychainPolicy.accessibility == kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly)
    }
}
