// A headless stand-in for Safari's tabs, for tests: real WebKit (WKWebView), driven by JSON lines on stdin.
//   {"op":"new","url":"..."} -> {"index":n}     {"op":"go","tab":n,"url":"..."} -> {}
//   {"op":"js","tab":n,"code":"..."} -> {"result":"..."}   {"op":"url","tab":n} -> {"url","title"}
//   {"op":"close","tab":n} -> {}    {"op":"list"} -> {"tabs":[{"url","title"}]}
// Each reply is one JSON line on stdout. Errors come back as {"error":"..."}.
import AppKit
import WebKit

final class Tabs: NSObject, WKNavigationDelegate, WKUIDelegate {
    var views: [WKWebView] = []
    let window = NSWindow(contentRect: NSRect(x: -3000, y: -3000, width: 1200, height: 800),
                          styleMask: [.borderless], backing: .buffered, defer: false)

    func make() -> WKWebView {
        let v = WKWebView(frame: NSRect(x: 0, y: 0, width: 1200, height: 800), configuration: WKWebViewConfiguration())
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
