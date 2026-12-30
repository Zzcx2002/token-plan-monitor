import Foundation

struct MockTokenTotals: Codable, Equatable {
    let input: Int
    let output: Int
    let cacheRead: Int

    enum CodingKeys: String, CodingKey {
        case input
        case output
        case cacheRead = "cache_read"
    }

    var total: Int { input + output + cacheRead }
}

struct MockHistoryPoint: Codable, Equatable, Identifiable {
    let label: String
    let input: Int
    let output: Int
    let cacheRead: Int

    var id: String { label }

    enum CodingKeys: String, CodingKey {
        case label
        case input
        case output
        case cacheRead = "cache_read"
    }

    var total: Int { input + output + cacheRead }
}

struct MockAgent: Codable, Equatable, Identifiable {
    let id: String
    let name: String
    let role: String
    let status: String
    let elapsed: String
    let tokens: MockTokenTotals
    let isBot: Bool

    enum CodingKeys: String, CodingKey {
        case id
        case name
        case role
        case status
        case elapsed
        case tokens
        case isBot = "is_bot"
    }

    var statusLabel: String {
        switch status {
        case "running": return "运行中"
        case "waiting": return "等待中"
        case "idle": return "空闲"
        default: return status
        }
    }

    var elapsedDisplay: String {
        elapsed.isEmpty ? "\u{2014}" : elapsed
    }
}

struct MockModelShare: Codable, Equatable, Identifiable {
    let name: String
    let share: Double
    let tokens: Int

    var id: String { name }
}

struct MockSnapshot: Codable, Equatable {
    let planName: String
    let provider: String
    let offline: Bool
    let updatedAt: String
    let quotaUsed: Double
    let quotaTotal: Double
    let tokens: MockTokenTotals
    let history: [MockHistoryPoint]
    let agents: [MockAgent]
    let models: [MockModelShare]

    enum CodingKeys: String, CodingKey {
        case planName = "plan_name"
        case provider
        case offline
        case updatedAt = "updated_at"
        case quotaUsed = "quota_used"
        case quotaTotal = "quota_total"
        case tokens
        case history
        case agents
        case models
    }

    var quotaFraction: Double {
        guard quotaTotal > 0 else { return 0 }
        return min(1.0, max(0.0, quotaUsed / quotaTotal))
    }
}

enum MockDataStore {
    static let resourceName = "mock_snapshot"

    static var mockJSONURL: URL? {
        let fm = FileManager.default
        if let res = Bundle.main.resourceURL {
            let direct = res.appendingPathComponent("mock_snapshot.json")
            if fm.fileExists(atPath: direct.path) { return direct }
            let bundled = res.appendingPathComponent(
                "TokenPlanMonitor_TokenPlanMonitorApp.bundle/Contents/Resources/mock_snapshot.json"
            )
            if fm.fileExists(atPath: bundled.path) { return bundled }
        }
        let sourceDir = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .appendingPathComponent("Resources/mock_snapshot.json")
        if fm.fileExists(atPath: sourceDir.path) { return sourceDir }
        return nil
    }

    static func load() throws -> MockSnapshot {
        guard let url = mockJSONURL else {
            return sample
        }
        let data = try Data(contentsOf: url)
        return try JSONDecoder().decode(MockSnapshot.self, from: data)
    }

    static func loadOrSample(abiVersion: UInt32) -> MockSnapshot {
        let snapshot = (try? load()) ?? sample
        _ = abiVersion
        return snapshot
    }

    static let sample = MockSnapshot(
        planName: "Agent Plan",
        provider: "volcengine",
        offline: true,
        updatedAt: "2026-12-30 09:30",
        quotaUsed: 3.42,
        quotaTotal: 5.0,
        tokens: MockTokenTotals(input: 182400, output: 64200, cacheRead: 918500),
        history: [
            MockHistoryPoint(label: "12-24", input: 12400, output: 4200, cacheRead: 56000),
            MockHistoryPoint(label: "12-25", input: 18600, output: 5100, cacheRead: 71000),
            MockHistoryPoint(label: "12-26", input: 15200, output: 4800, cacheRead: 64000),
            MockHistoryPoint(label: "12-27", input: 22400, output: 7200, cacheRead: 96500),
            MockHistoryPoint(label: "12-28", input: 19800, output: 6100, cacheRead: 84000),
            MockHistoryPoint(label: "12-29", input: 26500, output: 8300, cacheRead: 118000),
            MockHistoryPoint(label: "12-30", input: 18200, output: 5900, cacheRead: 79000)
        ],
        agents: [
            MockAgent(
                id: "hermes",
                name: "Hermes",
                role: "主代理",
                status: "running",
                elapsed: "03:42",
                tokens: MockTokenTotals(input: 48200, output: 12600, cacheRead: 215000),
                isBot: true
            ),
            MockAgent(
                id: "openclaw",
                name: "OpenClaw",
                role: "子代理",
                status: "waiting",
                elapsed: "",
                tokens: MockTokenTotals(input: 22100, output: 5400, cacheRead: 148000),
                isBot: false
            )
        ],
        models: [
            MockModelShare(name: "doubao-seed-1.6", share: 0.46, tokens: 498000),
            MockModelShare(name: "deepseek-v3.2", share: 0.31, tokens: 336000),
            MockModelShare(name: "glm-4.7", share: 0.23, tokens: 249000)
        ]
    )
}
