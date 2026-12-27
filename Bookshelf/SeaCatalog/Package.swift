// swift-tools-version: 5.9
import PackageDescription

// 独立的本地 Swift 包，列表与阅读页按同一稳定编号取书。
let package = Package(name: "SeaCatalog", platforms: [.iOS(.v17)],
    products: [.library(name: "SeaCatalog", targets: ["SeaCatalog"])],
    targets: [.target(name: "SeaCatalog")])
