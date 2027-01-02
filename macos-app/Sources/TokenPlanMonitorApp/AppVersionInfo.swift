import Foundation

enum AppVersionInfo {
    static let fallbackVersion = "0.5.0"

    static func displayVersion(bundle: Bundle = .main) -> String {
        let raw = (bundle.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String)?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if let raw, !raw.isEmpty {
            return raw
        }
        return fallbackVersion
    }

    static var versionLabel: String {
        "版本 \(displayVersion())"
    }
}
