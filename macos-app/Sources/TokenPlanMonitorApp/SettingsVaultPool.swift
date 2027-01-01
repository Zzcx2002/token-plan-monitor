import Foundation
import SwiftUI

/// Per-account isolated vault field models so Plan control, Plan inference,
/// and Metered tabs NEVER share a single `VaultKeyFieldModel` instance.
@MainActor
final class SettingsVaultPool: ObservableObject {
    private var planControlVaults: [String: VaultKeyFieldModel] = [:]
    private var planInferenceVaults: [String: VaultKeyFieldModel] = [:]
    private var meteredVaults: [String: VaultKeyFieldModel] = [:]

    func planControlVault(for accountId: String) -> VaultKeyFieldModel {
        let key = accountId.isEmpty ? "_default_plan" : accountId
        if let existing = planControlVaults[key] { return existing }
        let model = VaultKeyFieldModel()
        planControlVaults[key] = model
        return model
    }

    func planInferenceVault(for accountId: String, scopeSlug: String) -> VaultKeyFieldModel {
        let acct = accountId.isEmpty ? "_default_plan" : accountId
        let scope = scopeSlug.isEmpty ? "all" : scopeSlug
        let key = "\(acct)::\(scope)"
        if let existing = planInferenceVaults[key] { return existing }
        let model = VaultKeyFieldModel()
        planInferenceVaults[key] = model
        return model
    }

    func meteredVault(for accountId: String) -> VaultKeyFieldModel {
        let key = accountId.isEmpty ? "_default_metered" : accountId
        if let existing = meteredVaults[key] { return existing }
        let model = VaultKeyFieldModel()
        meteredVaults[key] = model
        return model
    }

    var distinctPlanControlCount: Int { planControlVaults.count }
    var distinctPlanInferenceCount: Int { planInferenceVaults.count }
    var distinctMeteredCount: Int { meteredVaults.count }

    func lockAndClearAll() {
        for m in planControlVaults.values { m.windowHidden() }
        for m in planInferenceVaults.values { m.windowHidden() }
        for m in meteredVaults.values { m.windowHidden() }
    }
}
