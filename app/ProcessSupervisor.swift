import Foundation

final class ProcessSupervisor: @unchecked Sendable {
    private let mcpPort: Int
    private let consolePort: Int
    private let queue = DispatchQueue(label: "io.github.geminimate.supervisor")
    private var coreProcess: Process?
    private var stopped = false

    private let noProxySession: URLSession = {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.connectionProxyDictionary = [:]
        cfg.timeoutIntervalForRequest = 1.5
        cfg.timeoutIntervalForResource = 2.0
        return URLSession(configuration: cfg)
    }()

    init(mcpPort: Int = 28890, consolePort: Int = 8890) {
        self.mcpPort = mcpPort
        self.consolePort = consolePort
    }

    var homeDirectory: URL {
        if let custom = ProcessInfo.processInfo.environment["GEMINIMATE_HOME"], !custom.isEmpty {
            return URL(fileURLWithPath: (custom as NSString).expandingTildeInPath)
        }
        return FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".gemini-mate")
    }

    var runtimeDirectory: URL {
        homeDirectory.appendingPathComponent("runtime")
    }

    func start(onProgress: @escaping @Sendable (String, String) -> Void, onReady: @escaping @Sendable () -> Void, onFailure: @escaping @Sendable (String) -> Void) {
        queue.async { [weak self] in
            guard let self else { return }
            self.stopped = false
            do {
                onProgress("正在检查运行环境…", "准备 ~/.gemini-mate/runtime 隔离目录")
                let pythonURL = try self.prepareRuntime(onProgress: onProgress)
                guard !self.stopped else { return }
                let bundleRuntime = self.locateBundleRuntime()
                onProgress("正在启动本地内核…", "监听 127.0.0.1:\(self.consolePort) 与 MCP :\(self.mcpPort)")
                try self.launchCore(pythonURL: pythonURL, bundleRuntime: bundleRuntime)
                self.waitForHealth(onReady: onReady, onFailure: onFailure)
            } catch {
                onFailure(error.localizedDescription)
            }
        }
    }

    func stop() {
        queue.sync {
            stopped = true
            guard let proc = coreProcess else { return }
            coreProcess = nil
            if proc.isRunning {
                proc.terminate()
                let deadline = Date().addingTimeInterval(2.0)
                while proc.isRunning && Date() < deadline {
                    Thread.sleep(forTimeInterval: 0.05)
                }
                if proc.isRunning {
                    kill(proc.processIdentifier, SIGKILL)
                }
            }
        }
    }

    private func locateBundleRuntime() -> URL {
        if let res = Bundle.main.resourceURL?.appendingPathComponent("runtime"),
           FileManager.default.fileExists(atPath: res.appendingPathComponent("core/__main__.py").path) {
            return res
        }
        let cwd = URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
        if FileManager.default.fileExists(atPath: cwd.appendingPathComponent("core/__main__.py").path) {
            return cwd
        }
        return URL(fileURLWithPath: Bundle.main.bundlePath).deletingLastPathComponent()
    }

    private func prepareRuntime(onProgress: @escaping @Sendable (String, String) -> Void) throws -> URL {
        let fm = FileManager.default
        try fm.createDirectory(at: homeDirectory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        try fm.createDirectory(at: runtimeDirectory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])

        let venvPython = runtimeDirectory.appendingPathComponent("venv/bin/python3")
        if isUsablePython(venvPython) {
            return venvPython
        }

        let candidates = [
            "/opt/homebrew/bin/python3",
            "/usr/local/bin/python3",
            "/usr/bin/python3",
        ]
        guard let hostPython = candidates.map({ URL(fileURLWithPath: $0) }).first(where: { isUsablePython($0) }) else {
            throw NSError(domain: "GeminiMate", code: 1, userInfo: [NSLocalizedDescriptionKey: "未找到 Python 3.10 或更高版本"])
        }

        onProgress("正在初始化隔离运行环境…", "首次启动创建 ~/.gemini-mate/runtime/venv")
        let venvDir = runtimeDirectory.appendingPathComponent("venv")
        let proc = Process()
        proc.executableURL = hostPython
        proc.arguments = ["-m", "venv", "--without-pip", venvDir.path]
        try? proc.run()
        proc.waitUntilExit()
        if proc.terminationStatus == 0 && isUsablePython(venvPython) {
            return venvPython
        }
        return hostPython
    }

    private func isLocalPortReachable(host: String, port: Int) -> Bool {
        var hints = addrinfo(
            ai_flags: 0,
            ai_family: AF_UNSPEC,
            ai_socktype: SOCK_STREAM,
            ai_protocol: 0,
            ai_addrlen: 0,
            ai_canonname: nil,
            ai_addr: nil,
            ai_next: nil
        )
        var res: UnsafeMutablePointer<addrinfo>?
        guard getaddrinfo(host, String(port), &hints, &res) == 0, let first = res else { return false }
        defer { freeaddrinfo(res) }
        var cur: UnsafeMutablePointer<addrinfo>? = first
        while let info = cur {
            let fd = socket(info.pointee.ai_family, info.pointee.ai_socktype, info.pointee.ai_protocol)
            if fd >= 0 {
                var tv = timeval(tv_sec: 0, tv_usec: 200_000)
                setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))
                let ok = connect(fd, info.pointee.ai_addr, info.pointee.ai_addrlen) == 0
                close(fd)
                if ok { return true }
            }
            cur = info.pointee.ai_next
        }
        return false
    }

    private func isUsablePython(_ url: URL) -> Bool {
        guard FileManager.default.isExecutableFile(atPath: url.path) else { return false }
        let proc = Process()
        proc.executableURL = url
        proc.arguments = ["-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"]
        proc.standardOutput = Pipe()
        proc.standardError = Pipe()
        do {
            try proc.run()
            proc.waitUntilExit()
            return proc.terminationStatus == 0
        } catch {
            return false
        }
    }

    private func launchCore(pythonURL: URL, bundleRuntime: URL) throws {
        if let existing = coreProcess, existing.isRunning {
            return
        }
        let logDir = homeDirectory.appendingPathComponent("logs")
        try FileManager.default.createDirectory(at: logDir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let logURL = logDir.appendingPathComponent("core.log")
        let fd = open(logURL.path, O_WRONLY | O_CREAT | O_APPEND | O_TRUNC, mode_t(0o600))
        guard fd >= 0 else {
            let errCode = errno
            throw NSError(
                domain: NSPOSIXErrorDomain,
                code: Int(errCode),
                userInfo: [NSLocalizedDescriptionKey: "无法打开运行日志 core.log: \(String(cString: strerror(errCode)))"]
            )
        }
        _ = fchmod(fd, mode_t(0o600))
        let logHandle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)

        let proc = Process()
        proc.executableURL = pythonURL
        proc.arguments = [
            "-m", "core",
            "--http",
            "--port", String(mcpPort),
            "--console-port", String(consolePort),
        ]
        proc.currentDirectoryURL = bundleRuntime
        var env = ProcessInfo.processInfo.environment
        for certKey in ["SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS", "GIT_SSL_CAINFO", "GRPC_DEFAULT_SSL_ROOTS_FILE_PATH"] {
            if let certPath = env[certKey], !certPath.isEmpty,
               (certPath.contains("/proxy_cert_") || !FileManager.default.fileExists(atPath: certPath)) {
                env.removeValue(forKey: certKey)
            }
        }
        let defaultBins = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
        var pathParts = (env["PATH"] ?? "").split(separator: ":").map(String.init).filter { !$0.isEmpty }
        for binDir in defaultBins where !pathParts.contains(binDir) {
            pathParts.append(binDir)
        }
        env["PATH"] = pathParts.joined(separator: ":")
        for proxyKey in ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"] {
            if let rawProxy = env[proxyKey], let u = URL(string: rawProxy), let host = u.host?.lowercased(),
               (host == "127.0.0.1" || host == "localhost" || host == "::1"), let port = u.port {
                if !isLocalPortReachable(host: host, port: port) {
                    env.removeValue(forKey: proxyKey)
                }
            }
        }
        env["PYTHONPATH"] = bundleRuntime.path
        env["GEMINIMATE_HOME"] = homeDirectory.path
        env["PYTHONUNBUFFERED"] = "1"
        proc.environment = env
        proc.standardOutput = logHandle
        proc.standardError = logHandle
        try proc.run()
        coreProcess = proc
    }

    private func waitForHealth(onReady: @escaping @Sendable () -> Void, onFailure: @escaping @Sendable (String) -> Void) {
        guard let healthURL = URL(string: "http://127.0.0.1:\(consolePort)/api/state") else {
            onFailure("无效的本地控制台地址")
            return
        }
        let deadline = Date().addingTimeInterval(15.0)
        func pollOnce() {
            guard !self.stopped else { return }
            if let proc = self.coreProcess, !proc.isRunning {
                onFailure("本地内核提前退出（退出码 \(proc.terminationStatus)）")
                return
            }
            var req = URLRequest(url: healthURL)
            req.cachePolicy = .reloadIgnoringLocalCacheData
            self.noProxySession.dataTask(with: req) { [weak self] _, response, _ in
                guard let self, !self.stopped else { return }
                if let http = response as? HTTPURLResponse, http.statusCode == 200 {
                    onReady()
                    return
                }
                if Date() >= deadline {
                    onFailure("等待本地内核响应超时（127.0.0.1:\(self.consolePort)）")
                    return
                }
                self.queue.asyncAfter(deadline: .now() + 0.25) {
                    pollOnce()
                }
            }.resume()
        }
        pollOnce()
    }
}
