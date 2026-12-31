// Linux 没有系统 plutil，用 Foundation 解析同一个 OpenStep 格式工程文件。
// 只替换测试中的格式转换步骤，Target 成员资格仍由真实工程图和 Python 生产代码决定。
import Foundation

let input = try Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1]))
var format = PropertyListSerialization.PropertyListFormat.openStep
let project = try PropertyListSerialization.propertyList(from: input, options: [], format: &format)
let json = try JSONSerialization.data(withJSONObject: project)
FileHandle.standardOutput.write(json)
