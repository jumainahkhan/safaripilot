// A headless stand-in for Safari's tabs, for tests: real WebKit (WKWebView), driven by JSON lines on stdin.
//   {"op":"new","url":"..."} -> {"index":n}     {"op":"go","tab":n,"url":"..."} -> {}
//   {"op":"js","tab":n,"code":"..."} -> {"result":"..."}   {"op":"url","tab":n} -> {"url","title"}
//   {"op":"close","tab":n} -> {}    {"op":"list"} -> {"tabs":[{"url","title"}]}
//   {"op":"frame_js","tab":n,"code":"...","url":"part"} -> {"results":["..."]}: runs code in every
//      subframe whose URL contains "part" (Safari can't do this; tests use it to stand in for
//      something that puts page.js inside another site's frame)
//   {"op":"snapshot","tab":n,"path":"/x.png"} -> {"width","height"}: a PNG of the page, for evidence
// Each reply is one JSON line on stdout. Errors come back as {"error":"..."}.
import AppKit
import WebKit

final class Tabs: NSObject, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    var views: [WKWebView] = []
    var frames: [ObjectIdentifier: [String: WKFrameInfo]] = [:]  // subframes by URL, per web view
    let window = NSWindow(contentRect: NSRect(x: -3000, y: -3000, width: 1200, height: 800),
                          styleMask: [.borderless], backing: .buffered, defer: false)

    // Subframes report themselves (from an isolated world the page can't see) so frame_js can reach them.
    func configuration() -> WKWebViewConfiguration {
        let c = WKWebViewConfiguration()
        let src = "if (window !== window.top) webkit.messageHandlers.spframe.postMessage(location.href)"
        c.userContentController.addUserScript(WKUserScript(source: src, injectionTime: .atDocumentEnd,
                                                           forMainFrameOnly: false, in: .defaultClient))
        c.userContentController.add(self, contentWorld: .defaultClient, name: "spframe")
        return c
    }

    func userContentController(_ ucc: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let v = message.webView, let url = message.body as? String else { return }
        frames[ObjectIdentifier(v), default: [:]][url] = message.frameInfo
    }

    func make() -> WKWebView {
        let v = WKWebView(frame: NSRect(x: 0, y: 0, width: 1200, height: 800), configuration: configuration())
        v.navigationDelegate = self
        v.uiDelegate = self
        window.contentView?.addSubview(v)
        views.append(v)
        return v
    }

    // target=_blank and window.open open a new "tab".
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        let v = WKWebView(frame: NSRect(x: 0, y: 0, width: 1200, height: 800), configuration: configuration)
        v.navigationDelegate = self
        v.uiDelegate = self
        window.contentView?.addSubview(v)
        views.append(v)
        return v
    }
}

let tabs = Tabs()
tabs.window.orderBack(nil)

func reply(_ obj: [String: Any]) {
    let data = try! JSONSerialization.data(withJSONObject: obj)
    FileHandle.standardOutput.write(data)
    FileHandle.standardOutput.write("\n".data(using: .utf8)!)
}

func view(_ cmd: [String: Any]) -> WKWebView? {
    let i = (cmd["tab"] as? Int ?? 1) - 1
    return i >= 0 && i < tabs.views.count ? tabs.views[i] : nil
}

func handle(_ line: String) {
    guard let data = line.data(using: .utf8),
          let cmd = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
          let op = cmd["op"] as? String else { reply(["error": "bad command"]); return }
    switch op {
    case "new":
        let v = tabs.make()
        if let u = cmd["url"] as? String, let url = URL(string: u) { v.load(URLRequest(url: url)) }
        reply(["index": tabs.views.count])
    case "list":
        reply(["tabs": tabs.views.map { ["url": $0.url?.absoluteString ?? "about:blank", "title": $0.title ?? ""] }])
    case "go":
        guard let v = view(cmd), let u = cmd["url"] as? String, let url = URL(string: u) else { reply(["error": "no tab"]); return }
        v.load(URLRequest(url: url))
        reply([:])
    case "url":
        guard let v = view(cmd) else { reply(["error": "no tab"]); return }
        reply(["url": v.url?.absoluteString ?? "about:blank", "title": v.title ?? ""])
    case "close":
        guard let v = view(cmd) else { reply(["error": "no tab"]); return }
        v.removeFromSuperview()
        tabs.views.removeAll { $0 === v }
        reply([:])
    case "frame_js":
        guard let v = view(cmd), let code = cmd["code"] as? String else { reply(["error": "no tab"]); return }
        let part = cmd["url"] as? String ?? ""
        let targets = (tabs.frames[ObjectIdentifier(v)] ?? [:]).filter { part.isEmpty || $0.key.contains(part) }
        var results: [String] = []
        let group = DispatchGroup()
        for (_, info) in targets {
            group.enter()
            v.evaluateJavaScript(code, in: info, in: .page) { r in
                switch r {
                case .success(let x): results.append(x as? String ?? "\(x)")
                case .failure(let e): results.append("error: \(e)")
                }
                group.leave()
            }
        }
        group.notify(queue: .main) { reply(["results": results]) }
    case "snapshot":
        guard let v = view(cmd), let path = cmd["path"] as? String else { reply(["error": "no tab"]); return }
        v.takeSnapshot(with: nil) { image, error in
            guard let image = image, let tiff = image.tiffRepresentation, let rep = NSBitmapImageRep(data: tiff),
                  let png = rep.representation(using: .png, properties: [:]) else {
                reply(["error": "snapshot failed: \(String(describing: error))"]); return
            }
            do {
                try png.write(to: URL(fileURLWithPath: path))
                reply(["width": rep.pixelsWide, "height": rep.pixelsHigh])
            } catch { reply(["error": "\(error)"]) }
        }
    case "js":
        guard let v = view(cmd), let code = cmd["code"] as? String else { reply(["error": "no tab"]); return }
        v.evaluateJavaScript(code) { result, error in
            if let error = error { reply(["error": "\(error)"]) }
            else if let s = result as? String { reply(["result": s]) }
            else if let r = result { reply(["result": "\(r)"]) }
            else { reply(["result": "missing value"]) }
        }
    default:
        reply(["error": "unknown op \(op)"])
    }
}

// Read stdin on a background thread; handle each line on the main thread, where WebKit lives.
Thread.detachNewThread {
    while let line = readLine() {
        DispatchQueue.main.async { handle(line) }
    }
    DispatchQueue.main.async { exit(0) }
}

let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
app.run()
