import Foundation
import SwiftParser
import SwiftSyntax

/// 在 Mac 端读取 Swift 源码的不可变快照，仅返回语法位置，不编译或执行传入内容。
/// 字节偏移与 SourceLocationConverter 的列均使用 UTF-8，避免中文或 emoji 引起错行。
private struct Site: Encodable {
    let start: Int
    let end: Int
    let argument: Int
    let line: Int
    let column: Int
    /// 一段是完整标识，两段是单次插值的前后缀。只保存静态部分，绝不执行插值。
    let parts: [String]
    /// 无业务标识时，start/end 指向构造词，argument 是完整修饰链的结束位置。
    /// 所属声明和容器路径不含标题、行号、颜色或输入内容，仅在 Mac 端计算结构键。
    var constructor: String?
    var owner: [String]?
    /// 仅用于标注有稳定身份的循环行。记录外层显式标识的源码偏移，绝不发送 Swift 表达式给设备。
    var row: Int?
    var creationType: String?
    var creationEnd: Int?
}

/// 只承诺可以用原始字节直接核对的字面量和单个属性插值。转义、多行、无稳定前缀、
/// 函数调用和多次插值保留原代码，交由现有无障碍元素与候选检索，避免制造不可验证的 site。
private func identifierParts(_ literal: StringLiteralExprSyntax) -> [String]? {
    guard literal.openingPounds == nil, literal.openingQuote.text == "\"" else { return nil }
    let segments = Array(literal.segments)
    guard let first = segments.first?.as(StringSegmentSyntax.self)?.content.text,
          !first.isEmpty, !first.contains("\\"), first.unicodeScalars.count <= 160 else { return nil }
    if segments.count == 1 { return [first] }
    guard segments.count == 3, first.unicodeScalars.count >= 3,
          let expression = segments[1].as(ExpressionSegmentSyntax.self),
          expression.expressions.trimmedDescription.range(
            of: #"\A[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\z"#, options: .regularExpression) != nil,
          let last = segments[2].as(StringSegmentSyntax.self)?.content.text,
          !last.contains("\\"), first.unicodeScalars.count + last.unicodeScalars.count < 160 else { return nil }
    return [first, last]
}

private final class Sites: SyntaxVisitor {
    let lines: SourceLocationConverter
    var found: [Site] = []

    init(_ file: SourceFileSyntax) {
        lines = SourceLocationConverter(fileName: "", tree: file)
        super.init(viewMode: .sourceAccurate)
    }

    /// 只在返回 some View 的成员和可确定的布局闭包中追加修饰符。
    /// 避免将 Text 赋值、拼接、插值等有具体类型要求的表达式改为不透明视图。
    private static let containers: Set<String> = [
        "VStack", "HStack", "ZStack", "LazyVStack", "LazyHStack", "ScrollView", "Group",
        "NavigationStack", "GeometryReader", "Section", "Form", "Grid", "GridRow"
    ]
    private static let controls: Set<String> = ["Text", "Image", "Label", "Button"]

    /// 例如 ForEach(places) { place in ... .accessibilityIdentifier("guide.place.\(place.id)") }。
    /// 仅接受该闭包参数自身的 id 或 ForEach 明确指定的单层身份属性。下标、self、
    /// 复合路径与嵌套循环均不推断。只比对语法，运行时复用已有标识，不额外读取属性。
    private func rowReference(_ closure: ClosureExprSyntax, call: FunctionCallExprSyntax,
                              identity: FunctionCallExprSyntax?) -> Int? {
        guard let params = closure.signature?.parameterClause?.as(ClosureShorthandParameterListSyntax.self),
              params.count == 1, let parameter = params.first?.name.text, parameter != "_",
              let identity, let member = identity.calledExpression.as(MemberAccessExprSyntax.self),
              identity.arguments.count == 1, let arg = identity.arguments.first, arg.label == nil,
              let literal = arg.expression.as(StringLiteralExprSyntax.self),
              identifierParts(literal)?.count == 2,
              let expr = Array(literal.segments)[1].as(ExpressionSegmentSyntax.self) else { return nil }
        var key = "id"
        if call.arguments.count == 2, let arg = call.arguments.last, arg.label?.text == "id" {
            let path = arg.expression.trimmedDescription
            guard path.hasPrefix("\\."), path != "\\.self" else { return nil }
            key = String(path.dropFirst(2))
            guard key.range(of: #"\A[A-Za-z_]\w*\z"#, options: .regularExpression) != nil else { return nil }
        } else if call.arguments.count != 1 { return nil }
        guard expr.expressions.trimmedDescription == parameter + "." + key else { return nil }
        return member.declName.baseName.positionAfterSkippingLeadingTrivia.utf8Offset
    }

    private func owner(of item: CodeBlockItemSyntax) -> (path: [String], row: Int?)? {
        var path: [String] = []
        var identity: FunctionCallExprSyntax?
        var row: Int?
        var insideLabel = false
        var parent = item.parent
        while let current = parent {
            if let closure = current.as(ClosureExprSyntax.self) {
                if let extra = closure.parent?.as(MultipleTrailingClosureElementSyntax.self) {
                    // 只接受 Button 的 label，绝不进入 action。普通按钮继续只标记外层按钮。
                    guard extra.label.text == "label",
                          let call = extra.parent?.parent?.as(FunctionCallExprSyntax.self),
                          call.calledExpression.as(DeclReferenceExprSyntax.self)?.baseName.text == "Button"
                    else { return nil }
                    insideLabel = true
                    path.append("Button.label")
                } else {
                    guard let call = closure.parent?.as(FunctionCallExprSyntax.self),
                          let name = call.calledExpression.as(DeclReferenceExprSyntax.self)?.baseName.text
                    else { return nil }
                    if name == "ForEach" {
                        guard row == nil, let ref = rowReference(closure, call: call, identity: identity)
                        else { return nil }
                        row = ref
                    } else if !Self.containers.contains(name) { return nil }
                    path.append(name)
                }
            } else if row == nil, let call = current.as(FunctionCallExprSyntax.self),
                      call.calledExpression.as(MemberAccessExprSyntax.self)?.declName.baseName.text == "accessibilityIdentifier" {
                guard identity == nil else { return nil }
                identity = call
            } else if let binding = current.as(PatternBindingSyntax.self) {
                guard let type = binding.typeAnnotation?.type.trimmedDescription,
                      type == "some View" || type == "some SwiftUI.View" else { return nil }
                path.append(binding.pattern.trimmedDescription)
            } else if let method = current.as(FunctionDeclSyntax.self) {
                guard let type = method.signature.returnClause?.type.trimmedDescription,
                      type == "some View" || type == "some SwiftUI.View" else { return nil }
                path.append(method.name.text)
            } else if let declaration = current.as(StructDeclSyntax.self) {
                path.append(declaration.name.text)
            } else if let ext = current.as(ExtensionDeclSyntax.self) {
                path.append(ext.extendedType.trimmedDescription)
            }
            parent = current.parent
        }
        guard path.count >= 2, !insideLabel || row != nil else { return nil }
        return (path, row)
    }

    override func visit(_ item: CodeBlockItemSyntax) -> SyntaxVisitorContinueKind {
        guard let expression = item.item.as(FunctionCallExprSyntax.self) else { return .visitChildren }
        // 沿修饰链向左找到真正的构造调用。即使显式 ID 使用变量、无法生成可验证
        // 的模板，也不能用合成标记冒充它。普通 visitor 仍会访问原有显式 ID。
        var root = expression
        while let member = root.calledExpression.as(MemberAccessExprSyntax.self) {
            guard member.declName.baseName.text != "accessibilityIdentifier",
                  let base = member.base?.as(FunctionCallExprSyntax.self) else { return .visitChildren }
            root = base
        }
        guard let token = root.calledExpression.as(DeclReferenceExprSyntax.self)?.baseName,
              Self.controls.contains(token.text), let owner = owner(of: item) else { return .visitChildren }
        let position = token.positionAfterSkippingLeadingTrivia
        let location = lines.location(for: position)
        found.append(Site(start: position.utf8Offset, end: token.endPositionBeforeTrailingTrivia.utf8Offset,
                          argument: expression.endPositionBeforeTrailingTrivia.utf8Offset,
                          line: location.line, column: location.column, parts: [],
                          constructor: token.text, owner: owner.path, row: owner.row))
        return .visitChildren
    }

    override func visit(_ node: FunctionCallExprSyntax) -> SyntaxVisitorContinueKind {
        // 只处理原生 .accessibilityIdentifier("字面量或插值")。变量、宏、显式类型
        // 以及多参数重载保留原貌，由 Mac 在已授权源码中查找候选。
        guard let member = node.calledExpression.as(MemberAccessExprSyntax.self),
              member.base != nil, member.declName.baseName.text == "accessibilityIdentifier",
              node.arguments.count == 1, let arg = node.arguments.first, arg.label == nil,
              let literal = arg.expression.as(StringLiteralExprSyntax.self),
              let parts = identifierParts(literal), node.trailingClosure == nil,
              node.rightParen != nil else { return .visitChildren }
        let token = member.declName.baseName
        let position = token.positionAfterSkippingLeadingTrivia
        let location = lines.location(for: position)
        found.append(Site(start: position.utf8Offset, end: token.endPositionBeforeTrailingTrivia.utf8Offset,
                          argument: arg.expression.positionAfterSkippingLeadingTrivia.utf8Offset,
                          line: location.line, column: location.column, parts: parts))
        return .visitChildren
    }
}

/// 只处理独立的 UIKit 构造声明。SwiftSyntax 不解析类型，实际类型由运行时再检查。
private final class UIKitSites: SyntaxVisitor {
    private let lines: SourceLocationConverter
    private var counts: [[String]: Int] = [:]
    private var candidates: [Site] = []
    private static let views: Set<String> = [
        "UIView", "UILabel", "UIButton", "UIImageView", "UIStackView", "UIScrollView",
        "UITableView", "UICollectionView", "UISwitch", "UISlider", "UIStepper",
        "UIProgressView", "UIActivityIndicatorView", "UISegmentedControl", "UIPageControl"
    ]

    init(_ file: SourceFileSyntax) {
        lines = SourceLocationConverter(fileName: "", tree: file)
        super.init(viewMode: .sourceAccurate)
    }

    var found: [Site] {
        candidates.filter { site in
            guard let owner = site.owner else { return false }
            return counts[owner] == 1
        }
    }

    override func visit(_ node: VariableDeclSyntax) -> SyntaxVisitorContinueKind {
        // 不跨越闭包、宏、条件编译和计算属性推断身份。重载或多分支同名时放弃定位。
        var path: [String] = []
        var parent = node.parent
        while let current = parent {
            if current.is(ClosureExprSyntax.self) || current.is(AccessorBlockSyntax.self)
                || current.is(IfConfigDeclSyntax.self) || current.is(MacroExpansionExprSyntax.self) {
                return .skipChildren
            }
            if let type = current.as(ClassDeclSyntax.self) { path.append("class:" + type.name.text) }
            if let type = current.as(StructDeclSyntax.self) { path.append("struct:" + type.name.text) }
            if let type = current.as(EnumDeclSyntax.self) { path.append("enum:" + type.name.text) }
            if let ext = current.as(ExtensionDeclSyntax.self) { path.append("ext:" + ext.extendedType.trimmedDescription) }
            if let method = current.as(FunctionDeclSyntax.self) { path.append("func:" + method.name.text) }
            if current.is(InitializerDeclSyntax.self) { path.append("init") }
            parent = current.parent
        }
        guard !path.isEmpty else { return .visitChildren }
        for binding in node.bindings {
            if let name = binding.pattern.as(IdentifierPatternSyntax.self)?.identifier.text {
                counts[path + [name], default: 0] += 1
            }
        }
        guard node.attributes.isEmpty, node.bindings.count == 1, let binding = node.bindings.first,
              binding.accessorBlock == nil,
              let name = binding.pattern.as(IdentifierPatternSyntax.self)?.identifier,
              name.text.range(of: #"\A[A-Za-z_][A-Za-z0-9_]*\z"#, options: .regularExpression) != nil,
              let call = binding.initializer?.value.as(FunctionCallExprSyntax.self),
              call.trailingClosure == nil, call.rightParen != nil else { return .visitChildren }
        let callee = call.calledExpression.trimmedDescription
        let type = callee.hasPrefix("UIKit.") ? String(callee.dropFirst(6)) : callee
        guard Self.views.contains(type) else { return .visitChildren }
        let position = name.positionAfterSkippingLeadingTrivia
        let location = lines.location(for: position)
        candidates.append(Site(start: position.utf8Offset, end: name.endPositionBeforeTrailingTrivia.utf8Offset,
                               argument: call.positionAfterSkippingLeadingTrivia.utf8Offset,
                               line: location.line, column: location.column, parts: [],
                               owner: path + [name.text], creationType: type,
                               creationEnd: call.endPositionBeforeTrailingTrivia.utf8Offset))
        return .visitChildren
    }
}

/// 同一批次只启动一个解析进程。单文件完成后释放树，不在轨迹中保存完整业务文本。
private func collect(_ text: String) -> [Site] {
    let file = Parser.parse(source: text)
    guard !file.hasError else { return [] }
    let imports = file.statements.compactMap { $0.item.as(ImportDeclSyntax.self)?.path.first?.name.text }
    var result: [Site] = []
    if imports.contains("SwiftUI") {
        let index = Sites(file)
        index.walk(file)
        result += index.found
    }
    if CommandLine.arguments.contains("--uikit"), imports.contains("UIKit") {
        let index = UIKitSites(file)
        index.walk(file)
        result += index.found
    }
    return result
}

do {
    let input = FileHandle.standardInput.readDataToEndOfFile()
    let files = try JSONDecoder().decode([String].self, from: input)
    let entries = files.map(collect)
    FileHandle.standardOutput.write(try JSONEncoder().encode(entries))
} catch {
    // 调用端会停止生成调试替身。不可输出源码内容或把解析失败当成成功映射。
    FileHandle.standardError.write(Data("无法生成调试源码位置。\n".utf8))
    exit(1)
}
