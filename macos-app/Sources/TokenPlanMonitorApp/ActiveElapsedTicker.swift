import Foundation
import SwiftUI

/// Zero-idle 1-second active elapsed clock shared by Overview, Island, and DesktopCard (`P1-4`).
/// Immediately invalidates its timer when `activeTickingCount == 0` or `forceStatic == true` (`0.00%` idle CPU).
@MainActor
final class ActiveElapsedTicker: ObservableObject {
    @Published private(set) var tickDeltaSeconds: Int = 0
    private var timer: Timer?
    private var lastSnapshotRevision: UInt64 = 0
    private(set) var activeCount: Int = 0

    var isRunning: Bool { timer != nil }

    static func activeTickingCount(in groups: [AgentGroupModel]) -> Int {
        groups.reduce(0) { partial, group in
            let parentTick = group.parent?.phase.isTicking == true ? 1 : 0
            let childTick = group.subagents.filter { $0.phase.isTicking }.count
            return partial + parentTick + childTick
        }
    }

    func sync(snapshot: DashboardSnapshot, forceStatic: Bool = false) {
        if snapshot.revision != lastSnapshotRevision {
            lastSnapshotRevision = snapshot.revision
            tickDeltaSeconds = 0
        }
        let count = Self.activeTickingCount(in: snapshot.effectiveAgentGroups)
        update(activeCount: count, forceStatic: forceStatic)
    }

    func update(activeCount: Int, forceStatic: Bool = false) {
        self.activeCount = max(0, activeCount)
        if self.activeCount > 0 && !forceStatic {
            start()
        } else {
            stop()
            tickDeltaSeconds = 0
        }
    }

    private func start() {
        guard timer == nil else { return }
        let scheduled = Timer(timeInterval: 1.0, repeats: true) { [weak self] _ in
            Task { @MainActor [weak self] in
                guard let self, self.activeCount > 0 else { return }
                self.tickDeltaSeconds += 1
            }
        }
        RunLoop.main.add(scheduled, forMode: .common)
        timer = scheduled
    }

    func stop() {
        timer?.invalidate()
        timer = nil
    }

    deinit {
        timer?.invalidate()
    }
}
