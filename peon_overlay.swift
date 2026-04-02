// peon_overlay.swift — floating animated GIF window for peon-ping notifications
// Usage: peon_overlay <gif_path> [duration_seconds] [bg_hex] [peon_line]
// Shows action GIF for first 3s (while TTS plays), then swaps to idle loop.

import AppKit
import Foundation
import WebKit

let args = CommandLine.arguments
guard args.count >= 2 else {
    fputs("Usage: peon_overlay <gif_path> [duration] [bg_hex] [peon_line]\n", stderr)
    exit(1)
}

let gifPath    = args[1]
let duration   = args.count >= 3 ? (Double(args[2]) ?? 8.0) : 8.0
let bgHex      = args.count >= 4 ? args[3] : "1e0f05"
let peonLine   = args.count >= 5 ? args[4] : ""
let agentLabel = args.count >= 6 ? args[5] : ""

func hexToRGB(_ hex: String) -> (CGFloat, CGFloat, CGFloat) {
    let h = hex.count == 6 ? hex : "1e0f05"
    let r = CGFloat(Int(h.prefix(2), radix: 16) ?? 30) / 255.0
    let g = CGFloat(Int(h.dropFirst(2).prefix(2), radix: 16) ?? 15) / 255.0
    let b = CGFloat(Int(h.suffix(2), radix: 16) ?? 5) / 255.0
    return (r, g, b)
}
let (bgR, bgG, bgB) = hexToRGB(bgHex)
let hexBg = String(format: "#%02x%02x%02x", Int(bgR*255), Int(bgG*255), Int(bgB*255))

guard FileManager.default.fileExists(atPath: gifPath) else {
    fputs("Cannot load GIF: \(gifPath)\n", stderr)
    exit(1)
}

// ── Load action GIF + idle GIF + orc border ──────────────────────────────────
let animDir    = URL(fileURLWithPath: gifPath).deletingLastPathComponent()
let idlePath   = animDir.appendingPathComponent("PeonIdle.gif").path
let borderPath = animDir.appendingPathComponent("orc-border.png").path
let actionData = (try? Data(contentsOf: URL(fileURLWithPath: gifPath))) ?? Data()
let idleData   = FileManager.default.fileExists(atPath: idlePath)
    ? ((try? Data(contentsOf: URL(fileURLWithPath: idlePath))) ?? Data())
    : actionData
let borderData = FileManager.default.fileExists(atPath: borderPath)
    ? ((try? Data(contentsOf: URL(fileURLWithPath: borderPath))) ?? Data())
    : Data()
let b64Action = actionData.base64EncodedString()
let b64Idle   = idleData.base64EncodedString()
let b64Border = borderData.base64EncodedString()

// ── Window setup ──────────────────────────────────────────────────────────────
let app = NSApplication.shared
app.setActivationPolicy(.accessory)

let gifSize     = NSSize(width: 240, height: 240)
let screen      = NSScreen.screens.first ?? NSScreen.main!
let screenFrame = screen.visibleFrame
let originX     = screenFrame.minX + 20
let originY     = screenFrame.maxY - gifSize.height - 20

let window = NSWindow(
    contentRect: NSRect(x: originX, y: originY, width: gifSize.width, height: gifSize.height),
    styleMask:   [.borderless],
    backing:     .buffered,
    defer:       false
)
window.level              = NSWindow.Level(rawValue: Int(CGWindowLevelForKey(.maximumWindow)) - 1)
window.backgroundColor    = .clear
window.isOpaque           = false
window.hasShadow          = true
window.ignoresMouseEvents  = true
window.collectionBehavior  = [.canJoinAllSpaces, .stationary]
window.alphaValue          = 0.0   // invisible until GIF is rendered

// ── Build HTML ────────────────────────────────────────────────────────────────
let safeLine = peonLine
    .replacingOccurrences(of: "&", with: "&amp;")
    .replacingOccurrences(of: "<", with: "&lt;")
    .replacingOccurrences(of: "\"", with: "&quot;")
// Agent label bar at the top (e.g. "Desktop: peon #a3f")
let safeLabel = agentLabel
    .replacingOccurrences(of: "&", with: "&amp;")
    .replacingOccurrences(of: "<", with: "&lt;")
    .replacingOccurrences(of: "\"", with: "&quot;")
let labelHTML = safeLabel.isEmpty ? "" : """
<div style="position:absolute;top:4px;left:14px;right:14px;z-index:3;\
background:rgba(0,0,0,0.75);padding:2px 6px;border-radius:3px;\
text-align:center;font-family:-apple-system,Helvetica,sans-serif;font-size:9px;\
font-weight:600;color:rgba(255,255,255,0.85);letter-spacing:0.5px;\
text-transform:uppercase;text-shadow:1px 1px 2px #000">\
\(safeLabel)</div>
"""

// Caption subtitle at the bottom (spoken line text)
let subtitleHTML = safeLine.isEmpty ? "" : """
<div style="position:absolute;bottom:12px;left:14px;right:14px;z-index:3;\
background:rgba(0,0,0,0.82);padding:4px 8px;border-radius:3px;\
text-align:center;font-family:Georgia,serif;font-size:11px;\
font-weight:bold;color:#fff;letter-spacing:0.3px;line-height:1.3;\
text-shadow:1px 1px 2px #000">\
\(safeLine)</div>
"""

// Talk window = duration minus 1.5s buffer (fade + brief idle).
let talkMs = Int(max(duration - 1.5, 1.5) * 1000)

// Border overlay: WC3 orc-border.png layered on top of the GIF via position:absolute.
// Border image has a transparent center, so the peon portrait shows through.
// Border at full window size; portrait is inset to fit inside the frame
let borderHTML = b64Border.isEmpty ? "" : """
<img src="data:image/png;base64,\(b64Border)" \
style="position:absolute;top:0;left:0;width:100%;height:100%;\
pointer-events:none;z-index:2">
"""

let html = """
<!DOCTYPE html><html>
<body style="margin:0;padding:0;background:transparent;overflow:hidden;\
width:240px;height:240px;position:relative;background:#1a1a1a">
<img id="orc" src="data:image/gif;base64,\(b64Action)"
     style="position:absolute;top:16px;left:19px;width:203px;height:208px;\
display:block;object-fit:fill;z-index:1">
\(borderHTML)
\(labelHTML)
\(subtitleHTML)
<script>
var idle = new Image();
idle.src = "data:image/gif;base64,\(b64Idle)";
setTimeout(function() {
    document.getElementById('orc').src = idle.src;
}, \(talkMs));
</script>
</body></html>
"""

// ── Nav delegate: reveal window only once GIF is painted ─────────────────────
class NavReady: NSObject, WKNavigationDelegate {
    let win: NSWindow
    let dur: Double
    init(_ win: NSWindow, _ dur: Double) { self.win = win; self.dur = dur }

    func webView(_ wv: WKWebView, didFinish _: WKNavigation!) {
        NSAnimationContext.runAnimationGroup { ctx in
            ctx.duration = 0.15
            self.win.animator().alphaValue = 1.0
        }
        let fadeStart = max(self.dur - 0.4, 0.1)
        DispatchQueue.main.asyncAfter(deadline: .now() + fadeStart) {
            NSAnimationContext.runAnimationGroup({ ctx in
                ctx.duration = 0.4
                self.win.animator().alphaValue = 0.0
            }, completionHandler: {
                NSApplication.shared.terminate(nil)
            })
        }
    }
}

let webView = WKWebView(frame: NSRect(origin: .zero, size: gifSize))
webView.wantsLayer         = true
webView.layer?.cornerRadius = 10
webView.layer?.masksToBounds = true

let delegate = NavReady(window, duration)
webView.navigationDelegate  = delegate
webView.loadHTMLString(html, baseURL: nil)
window.contentView = webView

app.activate(ignoringOtherApps: true)
window.makeKeyAndOrderFront(nil)
window.orderFrontRegardless()

app.run()
