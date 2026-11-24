// swift-tools-version:6.0
// DJ Deck test build: a native audio engine (sample-locked stems, beat lock jumps on the exact sample)
// with today's track page in a web view. Build with ./build.sh (the shell runs under Rosetta; this builds arm64).
import PackageDescription

let package = Package(
    name: "DJDeck",
    platforms: [.macOS(.v15)],  // Synchronization.Atomic
    targets: [
        // Signalsmith Stretch (MIT): time-stretch with keylock, behind a small C interface
        .target(name: "CStretch", path: "Sources/CStretch", sources: ["cstretch.cpp"],
                cxxSettings: [.headerSearchPath("vendor"), .unsafeFlags(["-O3", "-std=c++17"])],
                linkerSettings: [.linkedFramework("Accelerate")]),
        .target(name: "DeckEngine", dependencies: ["CStretch"]),
        .executableTarget(name: "DJDeck", dependencies: ["DeckEngine"]),
        .executableTarget(name: "deckcheck", dependencies: ["DeckEngine"]),
        .executableTarget(name: "mixcheck", dependencies: ["DeckEngine"]),
        .executableTarget(name: "mapcheck", dependencies: ["DeckEngine"]),
        .executableTarget(name: "reccheck", dependencies: ["DeckEngine"]),
    ],
    swiftLanguageModes: [.v5]
)
