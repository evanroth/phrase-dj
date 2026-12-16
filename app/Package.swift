// swift-tools-version:6.0
// Phrase DJ test build: a native audio engine (sample-locked stems, beat lock jumps on the exact sample)
// with today's track page in a web view. Build with ./build.sh (the shell runs under Rosetta; this builds arm64).
import PackageDescription

// Keep top-level actor isolation the same in debug, release and the command-line checks.
let concurrency: [SwiftSetting] = [.enableExperimentalFeature("StrictConcurrency")]

let package = Package(
    name: "PhraseDJ",
    platforms: [.macOS(.v14)],  // macOS 14 Sonoma (DeckEngine/AtomicCompat.swift stands in for macOS 15's Atomic)
    // Sparkle (MIT): updates from the feed (Updates.swift). Pinned; app/build.sh copies its framework into the app
    // swift-atomics (Apache 2.0): lock-free atomics on macOS 14 (DeckEngine/AtomicCompat.swift). Pinned
    dependencies: [.package(url: "https://github.com/sparkle-project/Sparkle", exact: "2.11.0"),
                   .package(url: "https://github.com/apple/swift-atomics", exact: "1.3.1")],
    targets: [
        // Signalsmith Stretch (MIT): time-stretch with keylock, behind a small C interface
        .target(name: "CStretch", path: "Sources/CStretch", sources: ["cstretch.cpp"],
                cxxSettings: [.headerSearchPath("vendor"), .unsafeFlags(["-O3", "-std=c++17"])],
                linkerSettings: [.linkedFramework("Accelerate")]),
        // POSIX shared memory (shm_open is variadic: Swift can't call it): the live stems' audio, shared with stems/live.py
        .target(name: "CShm", path: "Sources/CShm"),
        .target(name: "DeckEngine", dependencies: ["CStretch", "CShm", .product(name: "Atomics", package: "swift-atomics")],
                swiftSettings: concurrency),
        // djay Pro's waveform read off a capture of its window (Learn grids from djay: DjayLearn.swift)
        .target(name: "DjayReader", swiftSettings: concurrency),
        .executableTarget(name: "PhraseDJ", dependencies: ["DeckEngine", "DjayReader", .product(name: "Sparkle", package: "Sparkle")],
                          swiftSettings: concurrency,
                          linkerSettings: [.unsafeFlags(["-Xlinker", "-rpath", "-Xlinker", "@executable_path/../Frameworks"])]),
        .executableTarget(name: "deckcheck", dependencies: ["DeckEngine"], swiftSettings: concurrency),
        .executableTarget(name: "mixcheck", dependencies: ["DeckEngine"], swiftSettings: concurrency),
        .executableTarget(name: "mapcheck", dependencies: ["DeckEngine"], swiftSettings: concurrency),
        .executableTarget(name: "reccheck", dependencies: ["DeckEngine"], swiftSettings: concurrency),
        .executableTarget(name: "livecheck", dependencies: ["DeckEngine"], swiftSettings: concurrency),
        .executableTarget(name: "seencheck", dependencies: ["DjayReader"], swiftSettings: concurrency),
    ],
    swiftLanguageModes: [.v5]
)
