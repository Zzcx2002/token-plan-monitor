import AppKit
import SwiftUI

/// All Liquid Glass code is isolated in this file. It is used strictly for floating
/// chrome: the main window sidebar/toolbar, `DesktopCard` / `CardHoverPreview` outer
/// `NSPanel` chrome. Content cards, wells, inputs, charts, and tables stay solid.
enum GlassSurfaceKind: Equatable {
    case sidebar
    case toolbar
    case hud

    var visualEffectMaterial: NSVisualEffectView.Material {
        switch self {
        case .sidebar:
            return .sidebar
        case .toolbar, .hud:
            return .hudWindow
        }
    }
}

enum GlassSurfaceHelper {
    /// Compile-time + runtime capability probe for Liquid Glass.
    static var liquidGlassRuntimeAvailable: Bool {
        #if compiler(>=6.2)
        if #available(macOS 26.0, *) {
            return true
        }
        return false
        #else
        return false
        #endif
    }
}

#if compiler(>=6.2)
@available(macOS 26.0, *)
private struct LiquidGlassBackdropView: NSViewRepresentable {
    let kind: GlassSurfaceKind
    let cornerRadius: CGFloat

    func makeNSView(context: Context) -> NSGlassEffectView {
        let view = NSGlassEffectView()
        view.style = .regular
        view.cornerRadius = cornerRadius
        view.tintColor = nil
        return view
    }

    func updateNSView(_ nsView: NSGlassEffectView, context: Context) {
        nsView.style = .regular
        nsView.cornerRadius = cornerRadius
    }
}

@available(macOS 26.0, *)
private struct LiquidGlassEffectModifier: ViewModifier {
    let cornerRadius: CGFloat

    func body(content: Content) -> some View {
        content.glassEffect(
            .regular,
            in: RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
        )
    }
}

@available(macOS 26.0, *)
private struct LiquidGlassScrollEdgeModifier: ViewModifier {
    func body(content: Content) -> some View {
        content.scrollEdgeEffectStyle(.soft, for: .all)
    }
}

@available(macOS 26.0, *)
extension View {
    /// SwiftUI `.glassEffect` entry point for floating chrome only.
    @ViewBuilder
    func tpmGlassEffect(cornerRadius: CGFloat) -> some View {
        modifier(LiquidGlassEffectModifier(cornerRadius: cornerRadius))
    }
}

extension View {
    /// Guarded `.scrollEdgeEffectStyle(.soft, for: .all)` for macOS 26+ SDKs only.
    @ViewBuilder
    func tpmScrollEdgeSoft() -> some View {
        if #available(macOS 26.0, *) {
            modifier(LiquidGlassScrollEdgeModifier())
        } else {
            self
        }
    }
}
#endif

private struct VisualEffectBackdropView: NSViewRepresentable {
    let material: NSVisualEffectView.Material
    let cornerRadius: CGFloat

    func makeNSView(context: Context) -> NSVisualEffectView {
        let view = NSVisualEffectView()
        view.material = material
        view.blendingMode = .behindWindow
        view.state = .active
        view.isEmphasized = true
        view.wantsLayer = true
        view.layer?.cornerRadius = cornerRadius
        view.layer?.cornerCurve = .continuous
        view.layer?.masksToBounds = true
        return view
    }

    func updateNSView(_ nsView: NSVisualEffectView, context: Context) {
        nsView.material = material
        nsView.layer?.cornerRadius = cornerRadius
    }
}

/// Floating chrome backdrop: Liquid Glass on macOS 26+, NSVisualEffectView on
/// macOS 14–15, and a solid RT fill when Reduce Transparency is enabled.
struct GlassSurfaceBackdrop: View {
    let kind: GlassSurfaceKind
    let cornerRadius: CGFloat
    let theme: ResolvedTheme
    @Environment(\.accessibilityReduceTransparency) private var systemReduceTransparency
    @Environment(\.tpmPreviewRendering) private var previewRendering

    private var useSolidRT: Bool {
        theme.reduceTransparency || systemReduceTransparency
    }

    @ViewBuilder
    var body: some View {
        if useSolidRT {
            RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                .fill(theme.tokens.rtFill.color)
        } else if previewRendering {
            ZStack {
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .fill(
                        LinearGradient(
                            colors: [
                                theme.tokens.card.color.opacity(0.72),
                                theme.tokens.rtFill.color.opacity(0.86)
                            ],
                            startPoint: .top,
                            endPoint: .bottom
                        )
                    )
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .strokeBorder(theme.tokens.cardBorder.color, lineWidth: 1)
            }
        } else {
            ZStack {
                #if compiler(>=6.2)
                if #available(macOS 26.0, *) {
                    LiquidGlassBackdropView(kind: kind, cornerRadius: cornerRadius)
                } else {
                    VisualEffectBackdropView(
                        material: kind.visualEffectMaterial,
                        cornerRadius: cornerRadius
                    )
                }
                #else
                VisualEffectBackdropView(
                    material: kind.visualEffectMaterial,
                    cornerRadius: cornerRadius
                )
                #endif
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .fill(theme.tokens.card.color.opacity(0.42))
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .strokeBorder(theme.tokens.cardBorder.color, lineWidth: 1)
            }
        }
    }
}

/// Outer chrome for `DesktopCard` / hover preview panels.
struct FloatingPanelChrome<Content: View>: View {
    let kind: GlassSurfaceKind
    let cornerRadius: CGFloat
    let theme: ResolvedTheme
    @ViewBuilder let content: () -> Content

    var body: some View {
        content()
            .background(
                GlassSurfaceBackdrop(kind: kind, cornerRadius: cornerRadius, theme: theme)
            )
            .clipShape(RoundedRectangle(cornerRadius: cornerRadius, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .strokeBorder(theme.tokens.cardBorder.color, lineWidth: 1)
            )
    }
}
