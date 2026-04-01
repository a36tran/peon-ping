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

let gifPath  = args[1]
let duration = args.count >= 3 ? (Double(args[2]) ?? 8.0) : 8.0
let bgHex    = args.count >= 4 ? args[3] : "1e0f05"
let peonLine = args.count >= 5 ? args[4] : ""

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

// ── Load action GIF + idle GIF ────────────────────────────────────────────────
// Idle GIF lives in the same animations/ folder as the action GIF
let animDir  = URL(fileURLWithPath: gifPath).deletingLastPathComponent()
let idlePath = animDir.appendingPathComponent("PeonIdle.gif").path
let actionData = (try? Data(contentsOf: URL(fileURLWithPath: gifPath))) ?? Data()
let idleData   = FileManager.default.fileExists(atPath: idlePath)
    ? ((try? Data(contentsOf: URL(fileURLWithPath: idlePath))) ?? Data())
    : actionData   // fallback: loop action if no idle found
let b64Action = actionData.base64EncodedString()
let b64Idle   = idleData.base64EncodedString()

// ── Window setup ──────────────────────────────────────────────────────────────
let app = NSApplication.shared
app.setActivationPolicy(.accessory)

let gifSize     = NSSize(width: 300, height: 300)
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
let subtitleHTML = safeLine.isEmpty ? "" : """
<div style="position:absolute;bottom:12px;left:12px;right:12px;\
background:rgba(0,0,0,0.78);padding:5px 8px;border-radius:5px;\
text-align:center;font-family:Georgia,serif;font-size:13px;\
font-weight:bold;color:#fff;letter-spacing:0.3px;line-height:1.3">\
\(safeLine)</div>
"""

// Talk window = duration minus 1.5s buffer (fade + brief idle).
// JS swaps to idle at exactly this point so the action GIF plays
// while the TTS audio is running, then the orc relaxes before fade-out.
let talkMs = Int(max(duration - 1.5, 1.5) * 1000)

let html = """
<!DOCTYPE html><html>
<body style="margin:0;padding:8px;background:\(hexBg);overflow:hidden;\
box-sizing:border-box;width:300px;height:300px;position:relative">
<img id="orc" src="data:image/gif;base64,\(b64Action)"
     style="width:100%;height:100%;display:block;object-fit:fill;border-radius:4px">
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
