import Cocoa
import CoreGraphics
import WebKit

final class TitlebarDragStrip: NSView {
    override var mouseDownCanMoveWindow: Bool { true }
    override func mouseDown(with event: NSEvent) {
        if event.clickCount == 2 {
            window?.zoom(nil)
        } else {
            window?.performDrag(with: event)
        }
    }
}

final class ConsoleSSEClient: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    private let streamURL: URL
    private let onEvent: @Sendable (String, String) -> Void
    private let onConnectionChanged: @Sendable (Bool) -> Void
    private let workQueue = DispatchQueue(label: "io.github.geminimate.sse")
    private lazy var queue: OperationQueue = {
        let q = OperationQueue()
        q.maxConcurrentOperationCount = 1
        q.underlyingQueue = workQueue
        return q
    }()
    private lazy var session: URLSession = {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.connectionProxyDictionary = [:]
        cfg.timeoutIntervalForRequest = 30.0
        cfg.timeoutIntervalForResource = 86400.0 * 365.0
        return URLSession(configuration: cfg, delegate: self, delegateQueue: queue)
    }()

    private var task: URLSessionDataTask?
    private var buffer = Data()
    private var currentEvent = ""
    private var currentDataLines: [String] = []
    private var stopped = false
    private var isConnected = false
    private var retryIndex = 0
    private let retryDelays: [TimeInterval] = [1.0, 2.0, 4.0]

    init(
        streamURL: URL,
        onEvent: @escaping @Sendable (String, String) -> Void,
        onConnectionChanged: @escaping @Sendable (Bool) -> Void
    ) {
        self.streamURL = streamURL
        self.onEvent = onEvent
        self.onConnectionChanged = onConnectionChanged
        super.init()
    }

    func start() {
        workQueue.async { [weak self] in
            self?.stopped = false
            self?.connectLocked()
        }
    }

    func stop() {
        workQueue.async { [weak self] in
            guard let self else { return }
            self.stopped = true
            self.task?.cancel()
            self.task = nil
            self.session.invalidateAndCancel()
        }
    }

    private func connectLocked() {
        task?.cancel()
        buffer.removeAll(keepingCapacity: false)
        currentEvent = ""
        currentDataLines.removeAll(keepingCapacity: false)
        var req = URLRequest(url: streamURL)
        req.setValue("text/event-stream", forHTTPHeaderField: "Accept")
        req.cachePolicy = .reloadIgnoringLocalCacheData
        let t = session.dataTask(with: req)
        task = t
        t.resume()
    }

    private func scheduleReconnectLocked() {
        guard !stopped else { return }
        let delay = retryDelays[min(retryIndex, retryDelays.count - 1)]
        retryIndex = min(retryIndex + 1, retryDelays.count - 1)
        workQueue.asyncAfter(deadline: .now() + delay) { [weak self] in
            guard let self, !self.stopped else { return }
            self.connectLocked()
        }
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse, completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) {
        guard dataTask === self.task else { completionHandler(.cancel); return }
        if let http = response as? HTTPURLResponse, http.statusCode == 200 {
            retryIndex = 0
            if !isConnected { isConnected = true; onConnectionChanged(true) }
            completionHandler(.allow)
        } else {
            if isConnected { isConnected = false; onConnectionChanged(false) }
            completionHandler(.cancel)
            scheduleReconnectLocked()
        }
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        guard dataTask === self.task else { return }
        buffer.append(data)
        while let nl = buffer.firstIndex(of: 0x0A) {
            var lineData = buffer[..<nl]
            buffer.removeSubrange(...nl)
            if lineData.last == 0x0D { lineData = lineData.dropLast() }
            let line = String(decoding: lineData, as: UTF8.self)
            if line.isEmpty {
                if !currentDataLines.isEmpty {
                    onEvent(currentEvent.isEmpty ? "message" : currentEvent, currentDataLines.joined(separator: "\n"))
                }
                currentEvent = ""
                currentDataLines.removeAll(keepingCapacity: true)
            } else if line.hasPrefix(":") {
                continue
            } else if line.hasPrefix("event:") {
                currentEvent = String(line.dropFirst(6)).trimmingCharacters(in: .whitespaces)
            } else if line.hasPrefix("data:") {
                var val = String(line.dropFirst(5))
                if val.hasPrefix(" ") { val.removeFirst() }
                currentDataLines.append(val)
            }
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard task === self.task else { return }
        self.task = nil
        if isConnected { isConnected = false; onConnectionChanged(false) }
        if stopped { return }
        scheduleReconnectLocked()
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKScriptMessageHandler {
    private let consolePort = Int(ProcessInfo.processInfo.environment["GEMINIMATE_CONSOLE_PORT"] ?? "8890") ?? 8890
    private let mcpPort = Int(ProcessInfo.processInfo.environment["GEMINIMATE_MCP_PORT"] ?? "28890") ?? 28890
    private lazy var supervisor = ProcessSupervisor(mcpPort: mcpPort, consolePort: consolePort)
    private lazy var dashboardURL = URL(string: "http://127.0.0.1:\(consolePort)/")!
    private lazy var streamURL = URL(string: "http://127.0.0.1:\(consolePort)/api/events/stream")!

    private var window: NSWindow!
    private var backdropView: NSVisualEffectView!
    private var webView: WKWebView!
    private var statusItem: NSStatusItem!
    private var menuMagneticItem: NSMenuItem!
    private var mainMagneticItem: NSMenuItem!
    private var sseClient: ConsoleSSEClient?

    private var isMagnetic = false
    private var closeToTray = true
    private var followGeminiDock = true
    private var autoHiddenByMagnetic = false
    private var savedDesktopFrame: NSRect?
    private var lastMagneticFrame: NSRect?
    private var magneticTimer: Timer?
    private var workspaceObservers: [NSObjectProtocol] = []
    private var showingWaitPage = true
    private var connected = false
    private let companionWidth: CGFloat = 460
    private let companionGap: CGFloat = 8

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        buildMainMenu()
        buildStatusMenu()
        buildMainWindow()
        registerWorkspaceObservers()
        showBootstrapPage(title: "正在准备运行环境", detail: "检测隔离 Python 运行时…")
        supervisor.start(
            onProgress: { [weak self] title, detail in
                Task { @MainActor in self?.showBootstrapPage(title: title, detail: detail) }
            },
            onReady: { [weak self] in
                Task { @MainActor in
                    self?.startSSE()
                    self?.loadDashboard()
                }
            },
            onFailure: { [weak self] message in
                Task { @MainActor in
                    self?.statusItem.button?.title = "🔴 GeminiMate"
                    self?.showBootstrapPage(title: "内核启动异常", detail: message)
                }
            }
        )
    }

    func applicationWillTerminate(_ notification: Notification) {
        sseClient?.stop()
        magneticTimer?.invalidate()
        supervisor.stop()
        let nc = NSWorkspace.shared.notificationCenter
        workspaceObservers.forEach { nc.removeObserver($0) }
        workspaceObservers.removeAll()
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag { showWindow() }
        return true
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        autoHiddenByMagnetic = false
        if closeToTray {
            sender.orderOut(nil)
            return false
        }
        NSApp.terminate(nil)
        return true
    }

    private func buildMainMenu() {
        let mainMenu = NSMenu()
        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "显示 GeminiMate", action: #selector(showWindowAction), keyEquivalent: "0")
        mainMagneticItem = NSMenuItem(title: "磁吸伴侣态 / 正常宽屏态", action: #selector(toggleMagneticAction), keyEquivalent: "g")
        appMenu.addItem(mainMagneticItem)
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "隐藏窗口", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: "彻底退出 GeminiMate", action: #selector(quitApp), keyEquivalent: "q")
        appItem.submenu = appMenu
        mainMenu.addItem(appItem)

        let editItem = NSMenuItem()
        let editMenu = NSMenu(title: "编辑")
        editMenu.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "重做", action: Selector(("redo:")), keyEquivalent: "Z")
        editMenu.addItem(NSMenuItem.separator())
        editMenu.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "复制", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = editMenu
        mainMenu.addItem(editItem)
        NSApp.mainMenu = mainMenu
    }

    private func buildStatusMenu() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem.button?.title = "⚪️ GeminiMate"
        let menu = NSMenu()
        menu.addItem(withTitle: "显示 / 隐藏 GeminiMate", action: #selector(toggleWindowAction), keyEquivalent: "0")
        menuMagneticItem = NSMenuItem(title: "切换磁吸伴侣态", action: #selector(toggleMagneticAction), keyEquivalent: "g")
        menu.addItem(menuMagneticItem)
        menu.addItem(NSMenuItem.separator())
        menu.addItem(withTitle: "在浏览器中打开", action: #selector(openInBrowser), keyEquivalent: "")
        menu.addItem(withTitle: "重新加载界面", action: #selector(reloadDashboard), keyEquivalent: "r")
        menu.addItem(NSMenuItem.separator())
        menu.addItem(withTitle: "彻底退出 GeminiMate", action: #selector(quitApp), keyEquivalent: "q")
        statusItem.menu = menu
    }

    private func buildMainWindow() {
        let cfg = WKWebViewConfiguration()
        cfg.userContentController.add(self, name: "gmNative")
        webView = WKWebView(frame: .zero, configuration: cfg)
        webView.navigationDelegate = self
        webView.allowsBackForwardNavigationGestures = false
        webView.setValue(false, forKey: "drawsBackground")

        let rect = NSRect(x: 0, y: 0, width: 1120, height: 740)
        window = NSWindow(
            contentRect: rect,
            styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        window.title = "GeminiMate"
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.isOpaque = false
        window.backgroundColor = .clear
        window.hasShadow = true
        window.appearance = NSAppearance(named: .aqua)
        window.minSize = NSSize(width: 900, height: 620)
        window.center()
        window.setFrameAutosaveName("GeminiMateDesktopWindow")
        window.delegate = self

        backdropView = NSVisualEffectView(frame: rect)
        backdropView.autoresizingMask = [.width, .height]
        backdropView.blendingMode = .behindWindow
        backdropView.material = .underWindowBackground
        backdropView.state = .active

        webView.frame = rect
        webView.autoresizingMask = [.width, .height]
        let dragStrip = TitlebarDragStrip(frame: NSRect(x: 78, y: rect.height - 28, width: rect.width - 78, height: 28))
        dragStrip.autoresizingMask = [.width, .minYMargin]
        backdropView.addSubview(webView)
        backdropView.addSubview(dragStrip)
        window.contentView = backdropView
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func showBootstrapPage(title: String, detail: String) {
        showingWaitPage = true
        let escTitle = title.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;")
        let escDetail = detail.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;")
        let html = """
        <!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
        <style>
        html,body{margin:0;background:transparent;color:#1D1D1F;font:14px/1.6 -apple-system,BlinkMacSystemFont,"SF Pro Text","PingFang SC",sans-serif;display:flex;align-items:center;justify-content:center;height:100vh}
        .card{background:rgba(255,255,255,.72);-webkit-backdrop-filter:blur(28px) saturate(180%);backdrop-filter:blur(28px) saturate(180%);border:1px solid rgba(15,23,42,.08);box-shadow:inset 0 1px 0 rgba(255,255,255,.8),0 18px 44px rgba(15,23,42,.10);border-radius:16px;padding:28px 32px;max-width:420px;text-align:center}
        h2{margin:0 0 8px;font-size:18px;font-weight:700;letter-spacing:-.02em}p{margin:0;color:#5C5C62;font-size:13.5px}
        </style></head><body><div class="card"><h2>\(escTitle)</h2><p>\(escDetail)</p></div></body></html>
        """
        webView.loadHTMLString(html, baseURL: nil)
    }

    private func loadDashboard() {
        showingWaitPage = false
        webView.load(URLRequest(url: dashboardURL, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 10))
    }

    // MARK: - 免权限磁吸贴靠（基于 CGWindowListCopyWindowInfo）

    private func findGeminiWindowBounds() -> NSRect? {
        let opts: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
        guard let list = CGWindowListCopyWindowInfo(opts, kCGNullWindowID) as? [[String: Any]] else { return nil }
        let pids = Set(NSRunningApplication.runningApplications(withBundleIdentifier: "com.google.GeminiMacOS").map { $0.processIdentifier })
        let customOwner = ProcessInfo.processInfo.environment["GEMINIMATE_MAGNETIC_OWNER"]?.trimmingCharacters(in: .whitespacesAndNewlines)
        let primaryH = NSScreen.screens.first?.frame.height ?? NSScreen.main?.frame.height ?? 900
        var bestRect: NSRect?
        var bestArea: CGFloat = 0
        for item in list {
            if ((item[kCGWindowLayer as String] as? NSNumber)?.intValue ?? -1) != 0 { continue }
            let pid = (item[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value ?? -1
            let owner = (item[kCGWindowOwnerName as String] as? String) ?? ""
            let matched = pids.contains(pid) || owner == "Gemini" || (customOwner != nil && !customOwner!.isEmpty && owner == customOwner)
            if !matched { continue }
            guard let b = item[kCGWindowBounds as String] as? [String: Any],
                  let qx = (b["X"] as? NSNumber)?.doubleValue,
                  let qy = (b["Y"] as? NSNumber)?.doubleValue,
                  let qw = (b["Width"] as? NSNumber)?.doubleValue,
                  let qh = (b["Height"] as? NSNumber)?.doubleValue,
                  qw >= 300, qh >= 240 else { continue }
            let rect = NSRect(x: CGFloat(qx), y: primaryH - CGFloat(qy) - CGFloat(qh), width: CGFloat(qw), height: CGFloat(qh))
            if rect.width * rect.height > bestArea {
                bestArea = rect.width * rect.height
                bestRect = rect
            }
        }
        return bestRect
    }

    private func isGeminiApp(_ app: NSRunningApplication?) -> Bool {
        guard let app else { return false }
        if app.bundleIdentifier == "com.google.GeminiMacOS" || app.localizedName == "Gemini" { return true }
        if let custom = ProcessInfo.processInfo.environment["GEMINIMATE_MAGNETIC_OWNER"], !custom.isEmpty, app.localizedName == custom { return true }
        return false
    }

    private func registerWorkspaceObservers() {
        let nc = NSWorkspace.shared.notificationCenter
        let names: [NSNotification.Name] = [
            NSWorkspace.didActivateApplicationNotification,
            NSWorkspace.didHideApplicationNotification,
            NSWorkspace.didUnhideApplicationNotification,
            NSWorkspace.didTerminateApplicationNotification,
        ]
        for name in names {
            workspaceObservers.append(nc.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
                Task { @MainActor in self?.updateMagneticTracking() }
            })
        }
    }

    private func hasRunningGeminiApp() -> Bool {
        if !NSRunningApplication.runningApplications(withBundleIdentifier: "com.google.GeminiMacOS").isEmpty { return true }
        return NSWorkspace.shared.runningApplications.contains { isGeminiApp($0) }
    }

    private func updateMagneticTracking() {
        guard isMagnetic else {
            magneticTimer?.invalidate()
            magneticTimer = nil
            return
        }
        guard followGeminiDock && hasRunningGeminiApp() else {
            magneticTimer?.invalidate()
            magneticTimer = nil
            if autoHiddenByMagnetic || !window.isVisible {
                autoHiddenByMagnetic = false
                window.orderFront(nil)
            }
            syncMagneticPosition(force: false)
            return
        }
        let front = NSWorkspace.shared.frontmostApplication
        if isGeminiApp(front) {
            if autoHiddenByMagnetic || !window.isVisible {
                autoHiddenByMagnetic = false
                window.orderFront(nil)
            }
            syncMagneticPosition(force: true)
            if magneticTimer == nil {
                magneticTimer = Timer.scheduledTimer(withTimeInterval: 0.25, repeats: true) { [weak self] _ in
                    Task { @MainActor in self?.syncMagneticPosition(force: false) }
                }
            }
        } else if front?.processIdentifier == ProcessInfo.processInfo.processIdentifier {
            syncMagneticPosition(force: false)
        } else {
            magneticTimer?.invalidate()
            magneticTimer = nil
            if window.isVisible {
                window.orderOut(nil)
                autoHiddenByMagnetic = true
            }
        }
    }

    private func setMagneticEnabled(_ enabled: Bool) {
        guard isMagnetic != enabled else { return }
        isMagnetic = enabled
        menuMagneticItem.state = enabled ? .on : .off
        mainMagneticItem.state = enabled ? .on : .off
        if enabled {
            savedDesktopFrame = window.frame
            window.minSize = NSSize(width: 420, height: 520)
            lastMagneticFrame = nil
            autoHiddenByMagnetic = false
            showWindow()
            syncMagneticPosition(force: true)
            updateMagneticTracking()
        } else {
            magneticTimer?.invalidate()
            magneticTimer = nil
            autoHiddenByMagnetic = false
            window.level = .normal
            window.minSize = NSSize(width: 900, height: 620)
            if let old = savedDesktopFrame {
                window.setFrame(old, display: true, animate: true)
            }
            savedDesktopFrame = nil
        }
        webView.evaluateJavaScript("window.__gmSetMagnetic && window.__gmSetMagnetic(\(enabled ? "true" : "false"));", completionHandler: nil)
    }

    private func syncMagneticPosition(force: Bool) {
        guard isMagnetic else { return }
        guard let gRect = followGeminiDock ? findGeminiWindowBounds() : nil else {
            let screen = window.screen ?? NSScreen.main ?? NSScreen.screens.first
            guard let vis = screen?.visibleFrame else { return }
            let targetH = min(max(580, vis.height - 48), 760)
            let targetX = vis.maxX - companionWidth - 16
            let targetY = vis.minY + round((vis.height - targetH) / 2)
            let target = NSRect(x: round(targetX), y: round(targetY), width: companionWidth, height: round(targetH))
            window.level = .normal
            if let prev = lastMagneticFrame, !force {
                let delta = abs(prev.origin.x - target.origin.x) + abs(prev.origin.y - target.origin.y) + abs(prev.width - target.width) + abs(prev.height - target.height)
                if delta <= 1.5 { return }
            }
            lastMagneticFrame = target
            window.setFrame(target, display: true, animate: force)
            return
        }
        let center = NSPoint(x: gRect.midX, y: gRect.midY)
        let screen = NSScreen.screens.first(where: { $0.frame.contains(center) }) ?? NSScreen.main ?? NSScreen.screens.first
        guard let vis = screen?.visibleFrame else { return }

        let rightAvail = vis.maxX - (gRect.maxX + companionGap)
        let leftAvail = (gRect.minX - companionGap) - vis.minX
        let targetX: CGFloat
        var needFloat = false
        if rightAvail >= companionWidth {
            targetX = gRect.maxX + companionGap
        } else if leftAvail >= companionWidth {
            targetX = gRect.minX - companionGap - companionWidth
        } else {
            targetX = vis.maxX - companionWidth - 8
            needFloat = true
        }
        let targetY = max(vis.minY, gRect.minY)
        let maxTop = min(vis.maxY, gRect.maxY)
        let targetH = max(520, maxTop - targetY)
        let target = NSRect(x: round(targetX), y: round(min(targetY, vis.maxY - targetH)), width: companionWidth, height: round(min(targetH, vis.height)))
        window.level = needFloat ? .floating : .normal
        if let prev = lastMagneticFrame, !force {
            let delta = abs(prev.origin.x - target.origin.x) + abs(prev.origin.y - target.origin.y) + abs(prev.width - target.width) + abs(prev.height - target.height)
            if delta <= 1.5 { return }
        }
        lastMagneticFrame = target
        window.setFrame(target, display: true, animate: force)
    }

    // MARK: - SSE 五色状态灯

    private func startSSE() {
        sseClient?.stop()
        let client = ConsoleSSEClient(
            streamURL: streamURL,
            onEvent: { [weak self] _, payload in
                Task { @MainActor in self?.updateStatusFromPayload(payload) }
            },
            onConnectionChanged: { [weak self] ok in
                Task { @MainActor in
                    self?.connected = ok
                    if !ok { self?.statusItem.button?.title = "⚪️ GeminiMate" }
                }
            }
        )
        sseClient = client
        client.start()
    }

    private func updateStatusFromPayload(_ payload: String) {
        guard let data = payload.data(using: .utf8),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return }
        let stateObj = (obj["state"] as? [String: Any]) ?? obj
        if let prefsObj = stateObj["preferences"] as? [String: Any] {
            if let tray = prefsObj["close_to_tray"] as? Bool { closeToTray = tray }
            if let dock = prefsObj["magnetic_dock"] as? Bool { followGeminiDock = dock }
            if let theme = prefsObj["theme"] as? String {
                let dark = (theme == "native-dark")
                window.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
            }
        }
        let guardObj = (stateObj["guard"] as? [String: Any]) ?? stateObj
        let halted = (guardObj["halted"] as? Bool) ?? false
        let readOnly = (guardObj["read_only"] as? Bool) ?? false
        let running = (guardObj["running"] as? Bool) ?? false
        let pending = (guardObj["pending"] as? [[String: Any]]) ?? []

        if halted { statusItem.button?.title = "🔴 GeminiMate" }
        else if readOnly || !pending.isEmpty { statusItem.button?.title = "🟠 GeminiMate" }
        else if running { statusItem.button?.title = "🔵 GeminiMate" }
        else { statusItem.button?.title = "🟢 GeminiMate" }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        webView.evaluateJavaScript("window.__gmSetMagnetic && window.__gmSetMagnetic(\(isMagnetic ? "true" : "false"));", completionHandler: nil)
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any], let action = body["action"] as? String else { return }
        if action == "toggleMagnetic" { setMagneticEnabled(!isMagnetic); return }
        if action == "setMagnetic", let on = body["enabled"] as? Bool { setMagneticEnabled(on); return }
        if action == "setAppearance", let dark = body["dark"] as? Bool {
            window.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
            return
        }
        if action == "copy", let text = body["text"] as? String {
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(text, forType: .string)
            return
        }
        if action == "openExternal",
           let urlStr = body["url"] as? String,
           let url = URL(string: urlStr),
           let scheme = url.scheme?.lowercased(),
           (scheme == "http" || scheme == "https") {
            NSWorkspace.shared.open(url)
            return
        }
        if action == "pickFolder" || action == "pickFile" {
            let target = (body["target"] as? String) ?? "workspace"
            let pickFiles = (action == "pickFile")
            let panel = NSOpenPanel()
            panel.canChooseFiles = pickFiles
            panel.canChooseDirectories = !pickFiles
            panel.allowsMultipleSelection = false
            panel.showsHiddenFiles = pickFiles
            panel.prompt = "选择"
            NSApp.activate(ignoringOtherApps: true)
            panel.beginSheetModal(for: window) { [weak self] resp in
                guard resp == .OK, let path = panel.url?.path, let self else { return }
                if let jsonData = try? JSONSerialization.data(withJSONObject: [target, path]),
                   let args = String(data: jsonData, encoding: .utf8) {
                    Task { @MainActor in
                        self.webView.evaluateJavaScript("window.__gmPickedPath && window.__gmPickedPath(...\(args));", completionHandler: nil)
                    }
                }
            }
        }
    }

    private func showWindow() {
        autoHiddenByMagnetic = false
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    @objc private func showWindowAction() { showWindow() }
    @objc private func toggleWindowAction() {
        if window.isVisible && NSApp.isActive { window.orderOut(nil) } else { showWindow() }
    }
    @objc private func toggleMagneticAction() { setMagneticEnabled(!isMagnetic) }
    @objc private func openInBrowser() { NSWorkspace.shared.open(dashboardURL) }
    @objc private func reloadDashboard() { loadDashboard() }
    @objc private func quitApp() { NSApp.terminate(nil) }
}

@main
struct GeminiMateMain {
    @MainActor
    static func main() {
        let app = NSApplication.shared
        let delegate = AppDelegate()
        app.delegate = delegate
        app.run()
    }
}
