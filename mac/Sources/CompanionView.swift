import SwiftUI

/// The mark, the pill under it, small labels, and a card when there is something to say or to ask.
struct CompanionView: View {
    @ObservedObject var model: Companion
    @ObservedObject var service: Service
    var solid = false        // for pictures of it: the Mac's glass shows only on a real screen
    @FocusState private var inField: Bool
    @Environment(\.accessibilityReduceMotion) private var still

    private var side: HorizontalAlignment { model.at == .left ? .leading : model.at == .right ? .trailing : .center }

    var body: some View {
        VStack(alignment: side, spacing: 7) {
            VStack(alignment: side, spacing: -5) {
                mark.zIndex(1)
                if model.pillShown { pill }
            }
            if model.pillShown, !model.chips.isEmpty || model.selected > 0 {
                HStack(spacing: 6) {
                    ForEach(model.chips, id: \.self, content: chip)
                    if model.selected > 0 { selection }
                }
            }
            if model.cardOpen {
                cardView.padding(.top, 3).transition(.opacity.combined(with: .scale(scale: 0.97, anchor: .top)))
            }
            Spacer(minLength: 0)
        }
        .padding(EdgeInsets(top: 16, leading: 24, bottom: 0, trailing: 24))
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: Alignment(horizontal: side, vertical: .top))
        .opacity(model.shown ? 1 : 0)
        .animation(still ? nil : .easeOut(duration: model.shown ? Look.arrive : Look.leave), value: model.cardOpen)
        .animation(still ? nil : .easeOut(duration: Look.leave), value: model.shown)
        .onChange(of: model.focused && model.typing, initial: true) { _, now in inField = now }
        .onChange(of: model.field) { model.edited() }
        .onChange(of: model.running) { model.changed() }
    }

    private var mark: some View {
        Mark(mood: model.mood, perks: model.perks, voice: service.loudness)
            .opacity(service.dogAway ? 0 : 1)   // there is one dog, and it is next to what it points at (Overlay.swift)
            .transaction { if service.dogAway { $0.animation = nil } }
            .contentShape(Circle())
            .onHover { model.hovered = $0 }
            .onTapGesture { model.summon() }
            .gesture(DragGesture(minimumDistance: 4, coordinateSpace: .global)
                .onChanged { _ in model.window?.drag() }
                .onEnded { _ in model.window?.drop() })
            .accessibilityElement().accessibilityLabel(model.words.t("mark.name")).accessibilityAddTraits(.isButton)
    }

    // MARK: the pill

    private var pill: some View {
        HStack(spacing: 10) {
            if model.typing {
                TextField(model.context?.text("defaultQuestion") ?? model.words.t(service.canTalk ? "field.talkOrType" : "field.placeholder"), text: $model.field)
                    .textFieldStyle(.plain).focused($inField)
                    .frame(width: min(400, max(210, width(model.field, Look.title) + 12)))
                    .accessibilityLabel(model.words.t("field.name"))
            } else {
                Text(model.pill).lineLimit(1).truncationMode(.tail).frame(maxWidth: 320).fixedSize()
                if !model.talking, model.paused || model.showing {
                    Push(label: model.words.t(model.paused ? "button.resume" : service.gameTurn ? "button.done" : "button.next"), main: true, chosen: model.focused, round: true) { model.goOn() }
                }
            }
            if model.typing, service.canTalk {
                Button { model.talkFreely() } label: { Image(systemName: "mic").font(.system(size: 12)).frame(width: 24, height: 24).contentShape(Rectangle()) }
                    .buttonStyle(.plain).accessibilityLabel(model.words.t("field.talk")).help(model.words.t("field.talk"))
            }
            if model.running || model.talking {
                Button { model.stop() } label: {
                    Image(systemName: "stop.fill").font(.system(size: 9)).frame(width: 24, height: 24).background(Circle().fill(.primary.opacity(0.12)))
                }
                .buttonStyle(.plain).accessibilityLabel(model.words.t("button.stop")).help(model.words.t("button.stop"))
            } else if !service.canTalk {
                Color.clear.frame(width: 4, height: 1)
            }
        }
        .font(.system(size: Look.title))
        .padding(EdgeInsets(top: 0, leading: 15, bottom: 0, trailing: 5))
        .frame(height: 34)
        .background(Glass(radius: 17, solid: solid, edge: inField ? 0.45 : 0.18))
        .onHover { model.hovered = $0 }
    }

    private func chip(_ text: String) -> some View {
        Text(text).font(.system(size: Look.small)).lineLimit(1).frame(maxWidth: model.paused ? 480 : 300).fixedSize()
            .padding(.horizontal, 11).frame(height: 26).background(Glass(radius: 13, solid: solid))
    }

    private var selection: some View {
        HStack(spacing: 6) {
            Text(model.words.tn("chip.selected", model.selected))
            Button { model.leaveOutSelection() } label: { Image(systemName: "xmark").font(.system(size: 8, weight: .bold)).frame(width: 18, height: 18).contentShape(Rectangle()) }
                .buttonStyle(.plain).accessibilityLabel(model.words.t("chip.dropSelection")).help(model.words.t("chip.dropSelection"))
        }
        .font(.system(size: Look.small)).fixedSize()
        .padding(EdgeInsets(top: 0, leading: 11, bottom: 0, trailing: 5)).frame(height: 26).background(Glass(radius: 13, solid: solid))
    }

    // MARK: the card

    private var inner: Double {
        let least = model.card.waits ? 300.0 : model.card.aside.isEmpty ? 160 : 280
        let row = model.buttons.reduce(0) { $0 + width($1.label, Look.body) + 34 }
        return min(400, max(least, width(model.card.text, Look.title, bold: model.card.waits) + 1, row))
    }

    private var cardView: some View {
        VStack(alignment: .leading, spacing: 14) {
            UpTo(height: 320) {
                ViewThatFits(in: .vertical) {
                    words
                    ScrollView { words }
                }
            }
            if !model.buttons.isEmpty {
                HStack(spacing: 8) {
                    ForEach(Array(model.buttons.enumerated()), id: \.offset) { index, button in
                        Push(label: label(button), main: button.main, chosen: model.focused && !model.fieldOpen && model.asking && index == model.chosen) { model.press(button) }
                    }
                }
            }
        }
        .frame(width: inner, alignment: .leading)
        .padding(16)
        .background(Glass(radius: Look.radius, solid: solid, dense: true, failed: model.card.kind == .failure))
        .overlay(alignment: .topTrailing) {
            if model.hovered, !model.card.waits {
                Button { model.leave(done: true) } label: { Image(systemName: "xmark").font(.system(size: 9, weight: .semibold)).frame(width: 22, height: 22).contentShape(Rectangle()) }
                    .buttonStyle(.plain).padding(4).accessibilityLabel(model.words.t("button.close"))
            }
        }
        .onHover { model.hovered = $0 }
    }

    private var words: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(model.card.text).font(.system(size: Look.title, weight: model.card.waits ? .bold : .regular)).lineSpacing(3).textSelection(.enabled)
            if !model.card.aside.isEmpty { Text(model.card.aside).font(.system(size: Look.small)).foregroundStyle(.secondary) }
            if model.card.kind == .question, !model.card.detail.isEmpty {
                // The exact message or command the question is about.
                Text(model.card.detail).font(.system(size: Look.body)).padding(10).frame(maxWidth: .infinity, alignment: .leading)
                    .background(RoundedRectangle(cornerRadius: 8).fill(.primary.opacity(0.07)))
            }
            ForEach(Array(model.card.steps.enumerated()), id: \.offset) { index, step in
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text("\(index + 1).").foregroundStyle(.secondary)
                    Text(Rules.sentence(step.text) + (step.oneWay ? "  (\(model.words.t("plan.cantUndo")))" : ""))
                }
                .font(.system(size: Look.body))
            }
        }
        .fixedSize(horizontal: false, vertical: true)
        .frame(width: inner, alignment: .leading)
    }

    private func label(_ button: Card.Button) -> String {
        if button.act == .undo, model.undoing { return model.words.t("answer.undoing") }
        if button.act == .copy, model.copied { return model.words.t("button.copied") }
        return button.label
    }

    private func width(_ text: String, _ size: Double, bold: Bool = false) -> Double {
        ceil((text as NSString).size(withAttributes: [.font: NSFont.systemFont(ofSize: size, weight: bold ? .bold : .regular)]).width)
    }
}

/// As high as what is in it, but no higher than this.
struct UpTo: Layout {
    var height: Double
    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let full = subviews[0].sizeThatFits(ProposedViewSize(width: proposal.width, height: nil))
        return CGSize(width: full.width, height: min(height, full.height))
    }
    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        subviews[0].place(at: bounds.origin, proposal: ProposedViewSize(bounds.size))
    }
}

/// A button on the glass. The main one is filled in the text's color: blue is only Doji itself.
struct Push: View {
    var label: String
    var main = false
    var chosen = false       // the keyboard is on it
    var round = false
    var act: () -> Void
    @State private var over = false
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: round ? 12 : 7)
        Button(action: act) {
            Text(label).font(.system(size: Look.body, weight: main ? .semibold : .regular)).lineLimit(1)
                .foregroundStyle(main ? (scheme == .dark ? Color.black : .white) : .primary)
                .padding(.horizontal, 13).frame(height: round ? 24 : 28)
                .background(shape.fill(.primary.opacity(main ? (over ? 0.8 : 0.9) : over ? 0.16 : 0.09)))
                .overlay { if chosen { shape.inset(by: -3).stroke(.primary.opacity(0.7), lineWidth: 2) } }
                .contentShape(shape)
        }
        .buttonStyle(.plain).onHover { over = $0 }
    }
}

/// What floats under the dog: the Mac's own blur, which is light or dark with the system and keeps words readable.
struct Glass: View {
    var radius: Double
    var solid = false
    var dense = false
    var failed = false
    var edge = 0.18
    @Environment(\.accessibilityReduceTransparency) private var plain

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: radius, style: .circular)   // continuous corners leave marks at a round end
        Group {
            if solid || plain { shape.fill(Color(nsColor: .windowBackgroundColor)) } else { Blur(dense: dense).clipShape(shape) }
        }
        .overlay(shape.strokeBorder(failed ? Color(nsColor: .systemRed) : .primary.opacity(edge), lineWidth: 1))
    }

    struct Blur: NSViewRepresentable {
        var dense: Bool
        func makeNSView(context: Context) -> NSVisualEffectView {
            let view = NSVisualEffectView()
            view.material = dense ? .popover : .menu
            view.blendingMode = .behindWindow
            view.state = .active
            return view
        }
        func updateNSView(_ view: NSVisualEffectView, context: Context) {}
    }
}
