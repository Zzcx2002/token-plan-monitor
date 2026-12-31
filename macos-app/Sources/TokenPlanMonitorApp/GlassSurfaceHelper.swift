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

    /// Exact solid fills used on floating chrome when Reduce Transparency is active.
    static func reduceTransparencyFill(for mode: TPMThemeMode) -> RGBA {
        switch mode {
        case .standardLight: return RGBA(hex: "#ECEEF2")
        case .standardDark: return RGBA(hex: "#18191D")
        case .hcLight: return RGBA(hex: "#EAEAF0")
        case .hcDark: return RGBA(hex: "#121316")
        }
    }

    /// Optional 1pt border for high-contrast Reduce Transparency chrome.
    static func reduceTransparencyBorder(for mode: TPMThemeMode) -> RGBA? {
        switch mode {
        case .standardLight, .standardDark: return nil
        case .hcLight: return RGBA(hex: "#5E626E")
        case .hcDark: return RGBA(hex: "#8E94A4")
        }
    }
}

#if compiler(>=6.2)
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

extension View {
    /// SwiftUI `.glassEffect` entry point for floating chrome only.
    @ViewBuilder
    func tpmGlassEffect(cornerRadius: CGFloat) -> some View {
        if #available(macOS 26.0, *) {
            modifier(LiquidGlassEffectModifier(cornerRadius: cornerRadius))
        } else {
            self
        }
    }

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
#else
extension View {
    /// Swift 6.0 SDK compatibility shim: no-op when macOS 26 Liquid Glass APIs are absent.
    @ViewBuilder
    func tpmGlassEffect(cornerRadius: CGFloat) -> some View {
        self
    }

    /// Swift 6.0 SDK compatibility shim: no-op when macOS 26 scroll-edge APIs are absent.
    @ViewBuilder
    func tpmScrollEdgeSoft() -> some View {
        self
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
    var drawBorder: Bool = true
    @Environment(\.accessibilityReduceTransparency) private var systemReduceTransparency
    @Environment(\.tpmPreviewRendering) private var previewRendering

    private var useSolidRT: Bool {
        theme.reduceTransparency || systemReduceTransparency
    }

    @ViewBuilder
    var body: some View {
        if useSolidRT {
            ZStack {
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .fill(GlassSurfaceHelper.reduceTransparencyFill(for: theme.mode).color)
                if drawBorder, let hcBorder = GlassSurfaceHelper.reduceTransparencyBorder(for: theme.mode) {
                    RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                        .strokeBorder(hcBorder.color, lineWidth: 1)
                }
            }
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
                if drawBorder {
                    RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                        .strokeBorder(theme.tokens.cardBorder.color, lineWidth: 1)
                }
            }
        } else {
            #if compiler(>=6.2)
            if #available(macOS 26.0, *) {
                // Native NavigationSplitView sidebar/toolbar already provide single-layer
                // Liquid Glass; avoid double-nested empty glass wrappers.
                if kind == .sidebar || kind == .toolbar {
                    Color.clear
                } else {
                    ZStack {
                        RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                            .fill(theme.tokens.card.color.opacity(0.42))
                            .tpmGlassEffect(cornerRadius: cornerRadius)
                        if drawBorder {
                            RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                                .strokeBorder(theme.tokens.cardBorder.color, lineWidth: 1)
                        }
                    }
                }
            } else {
                ZStack {
                    VisualEffectBackdropView(
                        material: kind.visualEffectMaterial,
                        cornerRadius: cornerRadius
                    )
                    RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                        .fill(theme.tokens.card.color.opacity(0.42))
                    if drawBorder {
                        RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                            .strokeBorder(theme.tokens.cardBorder.color, lineWidth: 1)
                    }
                }
            }
            #else
            ZStack {
                VisualEffectBackdropView(
                    material: kind.visualEffectMaterial,
                    cornerRadius: cornerRadius
                )
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .fill(theme.tokens.card.color.opacity(0.42))
                if drawBorder {
                    RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                        .strokeBorder(theme.tokens.cardBorder.color, lineWidth: 1)
                }
            }
            #endif
        }
    }
}

/// Outer chrome for `DesktopCard` / hover preview panels (single 1pt border only).
struct FloatingPanelChrome<Content: View>: View {
    let kind: GlassSurfaceKind
    let cornerRadius: CGFloat
    let theme: ResolvedTheme
    @Environment(\.accessibilityReduceTransparency) private var systemReduceTransparency
    @ViewBuilder let content: () -> Content

    private var borderColor: Color {
        if theme.reduceTransparency || systemReduceTransparency,
           let hcBorder = GlassSurfaceHelper.reduceTransparencyBorder(for: theme.mode)
        {
            return hcBorder.color
        }
        return theme.tokens.cardBorder.color
    }

    var body: some View {
        content()
            .background(
                GlassSurfaceBackdrop(
                    kind: kind,
                    cornerRadius: cornerRadius,
                    theme: theme,
                    drawBorder: false
                )
            )
            .clipShape(RoundedRectangle(cornerRadius: cornerRadius, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .strokeBorder(borderColor, lineWidth: 1)
            )
    }
}

/// Liquid Glass chrome wrapper strictly for floating segmented capsules.
struct GlassCapsuleChrome<Content: View>: View {
    let theme: ResolvedTheme
    @Environment(\.accessibilityReduceTransparency) private var systemReduceTransparency
    @Environment(\.tpmPreviewRendering) private var previewRendering
    @ViewBuilder let content: () -> Content

    private var useSolidRT: Bool {
        theme.reduceTransparency || systemReduceTransparency
    }

    var body: some View {
        let borderColor: Color = useSolidRT
            ? (GlassSurfaceHelper.reduceTransparencyBorder(for: theme.mode)?.color ?? theme.tokens.cardBorder.color)
            : theme.tokens.cardBorder.color
        if useSolidRT || previewRendering {
            content()
                .background(
                    Capsule(style: .continuous)
                        .fill(GlassSurfaceHelper.reduceTransparencyFill(for: theme.mode).color)
                )
                .overlay(
                    Capsule(style: .continuous)
                        .strokeBorder(borderColor, lineWidth: 1)
                )
        } else {
            content()
                .background(
                    Capsule(style: .continuous)
                        .fill(GlassSurfaceHelper.reduceTransparencyFill(for: theme.mode).color.opacity(0.65))
                )
                .tpmGlassEffect(cornerRadius: 16)
                .overlay(
                    Capsule(style: .continuous)
                        .strokeBorder(borderColor, lineWidth: 1)
                )
        }
    }
}

/// Liquid Glass chrome wrapper strictly for floating bottom action bars.
struct FloatingActionBarChrome<Content: View>: View {
    let theme: ResolvedTheme
    var cornerRadius: CGFloat = 12
    @ViewBuilder let content: () -> Content

    var body: some View {
        content()
            .background(
                GlassSurfaceBackdrop(kind: .hud, cornerRadius: cornerRadius, theme: theme)
            )
            .clipShape(RoundedRectangle(cornerRadius: cornerRadius, style: .continuous))
    }
}

/// Liquid Glass chrome wrapper strictly for popover shells.
struct PopoverShellChrome<Content: View>: View {
    let theme: ResolvedTheme
    var cornerRadius: CGFloat = 12
    @ViewBuilder let content: () -> Content

    var body: some View {
        FloatingPanelChrome(kind: .hud, cornerRadius: cornerRadius, theme: theme) {
            content()
        }
    }
}
