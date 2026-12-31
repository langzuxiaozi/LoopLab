import Foundation
import SwiftParser
import SwiftSyntax

/// 在 Mac 端读取 Swift 源码的不可变快照，仅返回语法位置，不编译或执行传入内容。
/// 字节偏移与 SourceLocationConverter 的列均使用 UTF-8，避免中文或 emoji 引起错行。
private struct Site: Encodable {
    // [start, end) 圈定跳转时要核对的词，argument 标出改写点。偏移从 0 开始，
    // line 和 column 则从 1 开始，供 Mac 在原文件中复核和跳转。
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
    // UIKit 创建记录把定位点放在变量名上，另用 [argument, creationEnd) 包住初始化调用。
    // 例如 let price = UIKit.UILabel()，生成结构键用 UILabel，callee 则保留模块限定。
    var creationType: String?
    var callee: String?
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
        // ForEach 若按 place.code 区分行，插值用 place.id 或 other.code 都可能拼出合法字符串，
        // 却与循环的身份规则不同。返回修饰符名的偏移，让子控件能引用同一份父行记录。
        guard expr.expressions.trimmedDescription == parameter + "." + key else { return nil }
        return member.declName.baseName.positionAfterSkippingLeadingTrivia.utf8Offset
    }

    private func owner(of item: CodeBlockItemSyntax) -> (path: [String], row: Int?)? {
        var path: [String] = []
        var identity: FunctionCallExprSyntax?
        var row: Int?
        var insideLabel = false
        // 从内向外走时，先遇到包住当前控件的修饰符，再遇到 ForEach 闭包。只有这段路径
        // 上的标识能提供行身份。循环外的列表标识由所有行共享，不能用来区分行。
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
        // 普通按钮只保留外层命中，避免标题与按钮重复占据同一选区。带行身份的卡片
        // 可以把名称和说明分别关联到同一条数据，因此允许标记其 label 内的控件。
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
        // Text(...).padding() 的定位点在 Text，透明背景却应放在 padding 之后，
        // 才能测到带留白的范围。插在末尾的行注释之前，避免新修饰符被注释吞掉。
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

    private var shadowed = Set<String>()
    private(set) var skipped: [String: Int] = [:]

    init(_ file: SourceFileSyntax) {
        lines = SourceLocationConverter(fileName: "", tree: file)
        super.init(viewMode: .sourceAccurate)
        // 同名函数、局部值、类型别名都可能使 UILabel() 不再指向 UIKit 构造器。
        var previous = ""
        for token in file.tokens(viewMode: .sourceAccurate) {
            let name = token.text.trimmingCharacters(in: CharacterSet(charactersIn: "`"))
            if ["func", "var", "let", "class", "struct", "enum", "typealias"].contains(previous) {
                shadowed.insert(name)
            }
            previous = name
        }
    }

    // 先走完整棵树再筛选，后面出现的同名变量也会使先前候选失去唯一性。
    // 例如同一个方法的两个分支都声明 label，所属路径不含分支名，无法区分。
    func results() -> [Site] {
        candidates.filter { site in
            guard let owner = site.owner, counts[owner] == 1 else {
                skipped["duplicateName", default: 0] += 1
                return false
            }
            return true
        }
    }

    // 两个 lazy 属性内部都可能叫 label。把外层属性名也纳入路径，既能区分二者，
    // 又能把绑定留在原闭包里，等属性首次被读取时再执行。
    // 仅允许立即调用的 lazy 闭包直接返回刚创建的常量。绑定位置仍在内部构造调用处。
    private func lazyOwner(_ closure: ClosureExprSyntax, node: VariableDeclSyntax, name: String) -> String? {
        guard node.bindingSpecifier.text == "let", closure.signature == nil,
              node.parent?.parent?.id == closure.statements.id,
              let last = closure.statements.last?.item.as(ReturnStmtSyntax.self),
              last.expression?.as(DeclReferenceExprSyntax.self)?.baseName.text == name,
              let invocation = closure.parent?.as(FunctionCallExprSyntax.self),
              invocation.arguments.isEmpty, invocation.trailingClosure == nil,
              let binding = invocation.parent?.parent?.as(PatternBindingSyntax.self),
              let property = binding.parent?.parent?.as(VariableDeclSyntax.self),
              property.attributes.isEmpty, property.bindings.count == 1, binding.accessorBlock == nil,
              property.modifiers.contains(where: { $0.name.text == "lazy" })
        else { return nil }
        return binding.pattern.as(IdentifierPatternSyntax.self)?.identifier.text
    }

    // 这些函数的实现可能交给调用方编译。注入的辅助函数只在当前文件可见，
    // 在这些函数体里引用它可能使原来能编译的代码失效。
    private func disallowsPrivateHelper(_ attributes: AttributeListSyntax) -> Bool {
        attributes.contains { item in
            guard let name = item.as(AttributeSyntax.self)?.attributeName.trimmedDescription else { return true }
            return ["inlinable", "_transparent", "_alwaysEmitIntoClient"].contains(name)
        }
    }

    override func visit(_ node: VariableDeclSyntax) -> SyntaxVisitorContinueKind {
        guard let binding = node.bindings.first,
              let name = binding.pattern.as(IdentifierPatternSyntax.self)?.identifier else { return .visitChildren }
        var path: [String] = []
        var unsafeContext = false
        var frozenStorage = false
        var parameters = Set<String>()
        // 形参只遮蔽当前词法作用域。func make(_ UILabel: () -> UIKit.UILabel)
        // 中的 UILabel() 调用的是闭包。对它追加 UILabel.self 会把非逃逸闭包传给 Any。
        // 比较内部名而非调用者使用的外部标签，也覆盖带反引号的参数。
        func remember(_ name: TokenSyntax) {
            parameters.insert(name.text.trimmingCharacters(in: CharacterSet(charactersIn: "`")))
        }
        var parent = node.parent
        while let current = parent {
            if let closure = current.as(ClosureExprSyntax.self) {
                let clause = closure.signature?.parameterClause
                clause?.as(ClosureShorthandParameterListSyntax.self)?.forEach { remember($0.name) }
                clause?.as(ClosureParameterClauseSyntax.self)?.parameters.forEach {
                    remember($0.secondName ?? $0.firstName)
                }
                if let property = lazyOwner(closure, node: node, name: name.text) {
                    path.append("lazy:" + property)
                } else {
                    unsafeContext = true
                }
            }
            if current.is(AccessorBlockSyntax.self) || current.is(IfConfigDeclSyntax.self)
                || current.is(MacroExpansionExprSyntax.self) { unsafeContext = true }
            if let type = current.as(ClassDeclSyntax.self) { path.append("class:" + type.name.text) }
            if let type = current.as(StructDeclSyntax.self) {
                path.append("struct:" + type.name.text)
                // @frozen 的存储属性初始值可能在模块外展开，不能引用文件私有函数。
                // 只筛掉直接成员，普通方法里的局部变量仍可使用辅助函数。
                if node.parent?.parent?.id == type.memberBlock.members.id {
                    frozenStorage = type.attributes.contains {
                        guard let attribute = $0.as(AttributeSyntax.self) else { return true }
                        return attribute.attributeName.trimmedDescription == "frozen"
                    }
                }
            }
            if let type = current.as(EnumDeclSyntax.self) { path.append("enum:" + type.name.text) }
            if let ext = current.as(ExtensionDeclSyntax.self) { path.append("ext:" + ext.extendedType.trimmedDescription) }
            if let method = current.as(FunctionDeclSyntax.self) {
                method.signature.parameterClause.parameters.forEach { remember($0.secondName ?? $0.firstName) }
                path.append("func:" + method.name.text)
                if disallowsPrivateHelper(method.attributes) { unsafeContext = true }
            }
            if let initializer = current.as(InitializerDeclSyntax.self) {
                initializer.signature.parameterClause.parameters.forEach { remember($0.secondName ?? $0.firstName) }
                path.append("init")
                if disallowsPrivateHelper(initializer.attributes) { unsafeContext = true }
            }
            parent = current.parent
        }
        // 在判断构造类型之前计数。另一个变量即使来自工厂、不会插桩，也可能与候选同名。
        for item in node.bindings {
            if let id = item.pattern.as(IdentifierPatternSyntax.self)?.identifier.text {
                counts[path + [id], default: 0] += 1
            }
        }
        guard let call = binding.initializer?.value.as(FunctionCallExprSyntax.self) else { return .visitChildren }
        let callee = call.calledExpression.trimmedDescription
        let qualified = callee.hasPrefix("UIKit.")
        let type = qualified ? String(callee.dropFirst(6)) : callee
        guard Self.views.contains(type) else { return .visitChildren }
        if shadowed.contains("UIKit") || parameters.contains("UIKit")
            || (!qualified && (shadowed.contains(type) || parameters.contains(type))) {
            skipped["shadowedType", default: 0] += 1
            return .visitChildren
        }
        if frozenStorage {
            skipped["frozenStorage", default: 0] += 1
            return .visitChildren
        }
        guard !unsafeContext, !path.isEmpty, node.attributes.isEmpty, node.bindings.count == 1,
              binding.accessorBlock == nil,
              name.text.range(of: #"\A[A-Za-z_][A-Za-z0-9_]*\z"#, options: .regularExpression) != nil,
              call.trailingClosure == nil, call.rightParen != nil else {
            skipped["unsupportedContext", default: 0] += 1
            return .visitChildren
        }
        let position = name.positionAfterSkippingLeadingTrivia
        let location = lines.location(for: position)
        candidates.append(Site(start: position.utf8Offset, end: name.endPositionBeforeTrailingTrivia.utf8Offset,
                               argument: call.positionAfterSkippingLeadingTrivia.utf8Offset,
                               line: location.line, column: location.column, parts: [],
                               owner: path + [name.text], creationType: type, callee: callee,
                               creationEnd: call.endPositionBeforeTrailingTrivia.utf8Offset))
        return .visitChildren
    }
}

private struct Analysis: Encodable {
    var sites: [Site] = []
    var skipped: [String: Int] = [:]
}

private func collect(_ text: String) -> Analysis {
    let file = Parser.parse(source: text)
    guard !file.hasError else { return Analysis(skipped: ["syntaxError": 1]) }
    let imports = file.statements.compactMap { $0.item.as(ImportDeclSyntax.self) }
    var result = Analysis()
    if imports.contains(where: { $0.path.first?.name.text == "SwiftUI" }) {
        let index = Sites(file)
        index.walk(file)
        result.sites += index.found
    }
    guard CommandLine.arguments.contains("--uikit") else { return result }
    // 文件即使只导入 UIKit.UILabel 也可能创建标签，但注入的辅助函数还要引用 UIKit.UIView。
    // 只在完整导入时追加辅助函数，跳过 UIKit 分析仍保留前面收集的 SwiftUI 位置。
    guard imports.contains(where: { $0.importKindSpecifier == nil && $0.path.trimmedDescription == "UIKit" }) else {
        result.skipped["noFullUIKitImport"] = 1
        return result
    }
    if ["__llUIKitCreation", "__llBindSwiftCreation"].contains(where: { text.contains($0) }) {
        result.skipped["helperConflict"] = 1
        return result
    }
    let index = UIKitSites(file)
    index.walk(file)
    result.sites += index.results()
    result.skipped = index.skipped
    return result
}

do {
    let input = FileHandle.standardInput.readDataToEndOfFile()
    let files = try JSONDecoder().decode([String].self, from: input)
    let entries = files.map(collect)
    let output = try CommandLine.arguments.contains("--report")
        ? JSONEncoder().encode(entries) : JSONEncoder().encode(entries.map { $0.sites })
    FileHandle.standardOutput.write(output)
} catch {
    // 调用端会停止生成调试替身。不可输出源码内容或把解析失败当成成功映射。
    FileHandle.standardError.write(Data("无法生成调试源码位置。\n".utf8))
    exit(1)
}
