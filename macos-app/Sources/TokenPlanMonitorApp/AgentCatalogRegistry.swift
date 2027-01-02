import Foundation

struct AgentCatalogItem: Equatable, Identifiable {
    let agentId: String
    let label: String
    let shortLabel: String
    let brandIcon: String
    let sfSymbol: String
    let hookupCliId: String?
    let isLocalOnly: Bool
    let isDeferred: Bool
    let hookSupported: Bool
    let isClosedSourceIde: Bool
    let defaultUpdateCommand: String?
    let defaultReleaseURL: String?

    var id: String { agentId }
}

struct AgentCatalogDefaults: Equatable {
    let enabled: Bool
    let showFloatingIsland: Bool
    let showOnCard: Bool
    let islandShowIdle: Bool
    let monitorOrcaSessions: Bool
    let catalogVersion: Int
    let catalogVersionV3: Int
    let enabledAgents: [String]
}

struct TokenSourceOption: Equatable, Identifiable {
    let id: String
    let label: String
}

struct AgentCatalogPayload: Equatable {
    let agents: [AgentCatalogItem]
    let defaults: AgentCatalogDefaults
    let closedSourceIdeAgents: Set<String>
    let hookInstallTargetIds: Set<String>
    let batchCliOrder: [String]
    let tokenSources: [TokenSourceOption]
}

extension FFIBridge.Runtime {
    /// Fetches canonical 21-agent catalog, defaults, and 16-source metadata from `tpm-core` (`DC-8`).
    func fetchAgentCatalog() -> AgentCatalogPayload? {
        let resp = dispatchJSON(["cmd": "get_agent_catalog"])
        guard (resp["ok"] as? Bool) == true else { return nil }
        return AgentCatalogRegistry.parse(response: resp)
    }
}

/// Single-source-of-truth cache hydrated from `tpm-ffi` `"get_agent_catalog"` (`DC-8`).
/// Contains zero duplicated hardcoded agent, URL, or token-source tables.
enum AgentCatalogRegistry {
    private final class Cache: @unchecked Sendable {
        let lock = NSLock()
        var payload: AgentCatalogPayload?
    }

    private static let cache = Cache()

    static func parse(response dict: [String: Any]) -> AgentCatalogPayload? {
        guard (dict["ok"] as? Bool) == true,
              let rawAgents = dict["agents"] as? [[String: Any]]
        else { return nil }

        let agents: [AgentCatalogItem] = rawAgents.compactMap { item in
            guard let agentId = item["agent_id"] as? String else { return nil }
            return AgentCatalogItem(
                agentId: agentId,
                label: (item["label"] as? String) ?? agentId,
                shortLabel: (item["short_label"] as? String) ?? agentId,
                brandIcon: (item["brand_icon"] as? String) ?? agentId,
                sfSymbol: (item["sf_symbol"] as? String) ?? "terminal",
                hookupCliId: item["hookup_cli_id"] as? String,
                isLocalOnly: (item["is_local_only"] as? Bool) ?? false,
                isDeferred: (item["is_deferred"] as? Bool) ?? false,
                hookSupported: (item["hook_supported"] as? Bool) ?? false,
                isClosedSourceIde: (item["is_closed_source_ide"] as? Bool) ?? false,
                defaultUpdateCommand: item["default_update_command"] as? String,
                defaultReleaseURL: item["default_release_url"] as? String
            )
        }

        let d = dict["defaults"] as? [String: Any] ?? [:]
        let defaults = AgentCatalogDefaults(
            enabled: (d["enabled"] as? Bool) ?? true,
            showFloatingIsland: (d["show_floating_island"] as? Bool) ?? true,
            showOnCard: (d["show_on_card"] as? Bool) ?? true,
            islandShowIdle: (d["island_show_idle"] as? Bool) ?? true,
            monitorOrcaSessions: (d["monitor_orca_sessions"] as? Bool) ?? true,
            catalogVersion: (d["catalog_version"] as? Int) ?? 0,
            catalogVersionV3: (d["catalog_version_v3"] as? Int) ?? 0,
            enabledAgents: (d["enabled_agents"] as? [String]) ?? []
        )

        let closed = Set((dict["closed_source_ide_agents"] as? [String]) ?? [])
        let hookTargets = Set((dict["hook_install_target_ids"] as? [String]) ?? [])
        let batchOrder = (dict["batch_cli_order"] as? [String]) ?? []
        let sources: [TokenSourceOption] = ((dict["token_sources"] as? [[String: Any]]) ?? []).compactMap { s in
            guard let id = s["id"] as? String, let label = s["label"] as? String else { return nil }
            return TokenSourceOption(id: id, label: label)
        }

        return AgentCatalogPayload(
            agents: agents,
            defaults: defaults,
            closedSourceIdeAgents: closed,
            hookInstallTargetIds: hookTargets,
            batchCliOrder: batchOrder,
            tokenSources: sources
        )
    }

    @discardableResult
    static func hydrate(runtime: FFIBridge.Runtime) -> Bool {
        guard let fetched = runtime.fetchAgentCatalog() else { return false }
        cache.lock.lock()
        cache.payload = fetched
        cache.lock.unlock()
        return true
    }

    static func loadIfNeeded() -> AgentCatalogPayload {
        cache.lock.lock()
        if let existing = cache.payload {
            cache.lock.unlock()
            return existing
        }
        cache.lock.unlock()

        let ephemeral = FileManager.default.temporaryDirectory
            .appendingPathComponent("tpm-catalog-\(UUID().uuidString)", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: ephemeral) }

        var fetched: AgentCatalogPayload?
        if let rt = FFIBridge.Runtime(dataDir: ephemeral.path) {
            fetched = rt.fetchAgentCatalog()
            _ = rt.freeHandle()
        }

        if let fetched {
            cache.lock.lock()
            if cache.payload == nil {
                cache.payload = fetched
            }
            let resolved = cache.payload ?? fetched
            cache.lock.unlock()
            return resolved
        }

        return AgentCatalogPayload(
            agents: [],
            defaults: AgentCatalogDefaults(
                enabled: true,
                showFloatingIsland: true,
                showOnCard: true,
                islandShowIdle: true,
                monitorOrcaSessions: true,
                catalogVersion: 0,
                catalogVersionV3: 0,
                enabledAgents: []
            ),
            closedSourceIdeAgents: [],
            hookInstallTargetIds: [],
            batchCliOrder: [],
            tokenSources: [TokenSourceOption(id: "all", label: "全部来源")]
        )
    }

    static func resetCacheForTesting() {
        cache.lock.lock()
        cache.payload = nil
        cache.lock.unlock()
    }

    static var isHydrated: Bool {
        cache.lock.lock()
        defer { cache.lock.unlock() }
        return cache.payload != nil
    }

    static var allEntries: [AgentCatalogItem] { loadIfNeeded().agents }
    static var defaults: AgentCatalogDefaults { loadIfNeeded().defaults }
    static var closedSourceIdeAgents: Set<String> { loadIfNeeded().closedSourceIdeAgents }
    static var hookInstallTargetIds: Set<String> { loadIfNeeded().hookInstallTargetIds }
    static var batchCliOrder: [String] { loadIfNeeded().batchCliOrder }
    static var tokenSources: [TokenSourceOption] { loadIfNeeded().tokenSources }

    static var localOnlyAgentIds: Set<String> {
        Set(allEntries.filter(\.isLocalOnly).map(\.agentId))
    }

    static var deferredAgentIds: Set<String> {
        Set(allEntries.filter(\.isDeferred).map(\.agentId))
    }

    static func entry(for agentId: String) -> AgentCatalogItem? {
        allEntries.first { $0.agentId == agentId }
    }

    static func displayLabel(for agentId: String) -> String {
        entry(for: agentId)?.label ?? agentId.replacingOccurrences(of: "_", with: " ")
    }

    static func isLocalOnly(_ agentId: String) -> Bool {
        entry(for: agentId)?.isLocalOnly ?? false
    }
}
