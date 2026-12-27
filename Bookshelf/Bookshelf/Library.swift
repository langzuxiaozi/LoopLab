import SwiftUI
import SeaCatalog

struct Library: View {
    let read: (Book) -> Void
    private let ink = Color(red: 0.035, green: 0.24, blue: 0.29)
    private let covers: [Color] = [.teal, .orange, .indigo, .blue]

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                VStack(alignment: .leading, spacing: 12) {
                    Label("海岸书房", systemImage: "books.vertical.fill").font(.headline)
                    // 推荐栏主标题与书房名称、下方副标题分别展示，便于独立更新文案。
                    Text("本周推荐")
                        .font(.system(size: 34, weight: .bold, design: .rounded))
                    Text("沿着海岸线，读一程远方。").font(.subheadline).opacity(0.85)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(24).foregroundStyle(.white)
                .background(LinearGradient(colors: [ink, .teal], startPoint: .topLeading,
                                           endPoint: .bottomTrailing), in: RoundedRectangle(cornerRadius: 24))
                Text("选一本开始阅读").font(.headline).padding(.leading, 6)
                // 业务身份随模型变化，不用行号识别书籍，便于后续重排与恢复。
                ForEach(Array(Book.shelf.enumerated()), id: \.element.id) { index, book in
                    Button { read(book) } label: {
                        HStack(spacing: 16) {
                            Image(systemName: book.symbol).font(.title).foregroundStyle(.white)
                                .frame(width: 62, height: 80)
                                .background(covers[index % covers.count].gradient, in: RoundedRectangle(cornerRadius: 8))
                            VStack(alignment: .leading, spacing: 8) {
                                Text(book.title).font(.title3.bold())
                                Text("\(PrintFolio(index))   ·   \(book.section)").font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer()
                            Image(systemName: "chevron.right").foregroundStyle(.secondary)
                        }
                        .padding(14).background(.background, in: RoundedRectangle(cornerRadius: 16))
                    }.buttonStyle(.plain).accessibilityIdentifier("book.\(book.id)")
                }
            }.padding(.horizontal, 20).padding(.bottom, 36)
        }.background(Color(uiColor: .systemGroupedBackground))
    }
}
