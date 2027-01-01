// swift-tools-version: 6.0
// Cross-SDK compatible: compiles on GHA macos-15 (Swift 6.0) and local Swift 6.3.3.

import Foundation
import PackageDescription

let packageRoot = URL(fileURLWithPath: #filePath).deletingLastPathComponent().path
let envCargoTarget = ProcessInfo.processInfo.environment["CARGO_TARGET_DIR"].flatMap {
    $0.isEmpty ? nil : $0
}
let rustTargetRoots = [
    envCargoTarget,
    "\(packageRoot)/../rust/target"
].compactMap { $0 }
let rustReleaseDirs = rustTargetRoots.flatMap { root in
    [
        "\(root)/aarch64-apple-darwin/release",
        "\(root)/release"
    ]
}
let existingFFILibs: [(String, Date)] = rustReleaseDirs.compactMap { dir in
    let lib = "\(dir)/libtpm_ffi.a"
    guard let attrs = try? FileManager.default.attributesOfItem(atPath: lib),
          let date = attrs[.modificationDate] as? Date
    else { return nil }
    return (lib, date)
}.sorted { $0.1 > $1.1 }
let rustLinkerFlags: [String] = existingFFILibs.first.map {
    ["-Xlinker", "-force_load", "-Xlinker", $0.0]
} ?? []
let cltTestingFrameworks = "/Library/Developer/CommandLineTools/Library/Developer/Frameworks"
let cltTestingRuntimeLibs = "/Library/Developer/CommandLineTools/Library/Developer/usr/lib"
let hasCLTTesting = FileManager.default.fileExists(
    atPath: "\(cltTestingFrameworks)/Testing.framework"
)
let cltTestingSupportFrameworks = [
    "Testing", "_Testing_Foundation", "_Testing_AppKit", "_Testing_CoreGraphics"
].filter {
    FileManager.default.fileExists(atPath: "\(cltTestingFrameworks)/\($0).framework")
}
// CommandLineTools keeps Swift Testing outside the default framework path. Use combined
// `-I<path>` flags in swiftSettings so SwiftPM's generated runner target also imports
// Testing, and link the support frameworks explicitly with runtime rpaths.
let testSwiftSettings: [SwiftSetting] = hasCLTTesting ? [
    .unsafeFlags(cltTestingSupportFrameworks.map {
        "-I\(cltTestingFrameworks)/\($0).framework/Modules"
    })
] : []
var testLinkerFlags: [String] = []
if hasCLTTesting {
    testLinkerFlags.append(contentsOf: ["-F", cltTestingFrameworks])
    for framework in cltTestingSupportFrameworks {
        testLinkerFlags.append(contentsOf: ["-framework", framework])
    }
    testLinkerFlags.append(contentsOf: [
        "-Xlinker", "-rpath", "-Xlinker", cltTestingFrameworks,
        "-Xlinker", "-rpath", "-Xlinker", cltTestingRuntimeLibs
    ])
}
let testLinkerSettings: [LinkerSetting] = testLinkerFlags.isEmpty
    ? []
    : [.unsafeFlags(testLinkerFlags)]

let package = Package(
    name: "TokenPlanMonitor",
    platforms: [.macOS(.v14)],
    products: [
        .executable(name: "TokenPlanMonitor", targets: ["TokenPlanMonitorApp"])
    ],
    targets: [
        .target(
            name: "CTpmFfi",
            path: "Sources/CTpmFfi",
            publicHeadersPath: ".",
            linkerSettings: [
                .linkedFramework("Security"),
                .linkedFramework("CoreFoundation")
            ]
        ),
        .executableTarget(
            name: "TokenPlanMonitorApp",
            dependencies: ["CTpmFfi"],
            path: "Sources/TokenPlanMonitorApp",
            resources: [
                .copy("Resources/brand_icons"),
                .copy("Resources/app_icons")
            ],
            linkerSettings: [
                .unsafeFlags(rustLinkerFlags)
            ]
        ),
        .testTarget(
            name: "TokenPlanMonitorAppTests",
            dependencies: ["TokenPlanMonitorApp"],
            path: "Tests/TokenPlanMonitorAppTests",
            exclude: ["Fixtures"],
            swiftSettings: testSwiftSettings,
            linkerSettings: testLinkerSettings
        )
    ],
    swiftLanguageModes: [.v5]
)
