// swift-tools-version: 5.9
import PackageDescription

// 本地静态库负责行程日期，不依赖外部源或在线服务。
let package = Package(
    name: "TripCalendar",
    platforms: [.iOS(.v17)],
    products: [.library(name: "TripCalendar", targets: ["TripCalendar"])],
    targets: [.target(name: "TripCalendar", linkerSettings: [.linkedFramework("AppIntents")])]
)
