// swift-tools-version: 5.9
import PackageDescription
let package = Package(name: "IslandGoods", platforms: [.iOS(.v17)],
    products: [.library(name: "IslandGoods", targets: ["IslandGoods"])],
    targets: [.target(name: "IslandGoods")])
