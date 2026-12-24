import Foundation
import Network

/// Runs server/server.py and starts it again when it stops by itself.
@MainActor
final class Server: ObservableObject {
    enum State: Equatable {
        case starting, running, portInUse, needsTools, failed
    }

    static let portKey = "port"
    static let demoKey = "demo"
    static let dataDirKey = "dataDir"
    /// Only needed when server.py cannot find Claude Code by itself.
    static let claudePathKey = "claudePath"
    static let hideIdleDaysKey = "hideIdleDays"
    /// For hideIdleDays: idle conversations always stay in the list.
    static let neverHide = 0

    /// How much dimmer or brighter the phone is than the light in its room asks for.
    static let brightnessRange = -1.0...1.0
    private static let roomBrightness = 0.0
    /// The slider sticks to the middle this close to it.
    private static let brightnessSnap = 0.06
    /// Read by server.py for each request, so a change needs no restart.
    private static let brightnessFileName = "brightness"

    private static let defaultPort = 4870
    private static let defaultHideIdleDays = 2
    private static let retrySeconds = 5.0
    private static let maxLogBytes: UInt64 = 1_000_000
    private static let python = "/usr/bin/python3"
    private static let xcodeSelect = "/usr/bin/xcode-select"
    private static let dataFolderName = "ClaudeCritters"
    /// What Python prints, see serve() in server.py.
    private static let readyText = "Serving "
    private static let portInUseText = "Address already in use"

    @Published private(set) var state = State.starting
    @Published private(set) var address: String?
    @Published private(set) var pin: String?
    @Published private(set) var isDemo = UserDefaults.standard.bool(forKey: demoKey)
    /// Idle conversations are hidden after this many days without a message.
    @Published private(set) var hideIdleDays: Int
    @Published private(set) var brightness: Double

    let port: Int
    let logFile: URL
    private let dataDir: URL
    private let brightnessFile: URL
    private let script: URL
    private var process: Process?
    private var retry: Task<Void, Never>?
    private var isRestarting = false
    private let network = NWPathMonitor()

    init() {
        let defaults = UserDefaults.standard
        let savedPort = defaults.integer(forKey: Self.portKey)
        port = savedPort == 0 ? Self.defaultPort : savedPort
        // integer(forKey:) is also 0 when nothing was saved, and that means never.
        hideIdleDays = defaults.object(forKey: Self.hideIdleDaysKey) == nil
            ? Self.defaultHideIdleDays : defaults.integer(forKey: Self.hideIdleDaysKey)
        // Copied there by build.sh.
        script = Bundle.main.bundleURL.appending(path: "Contents/Resources/server/server.py")
        dataDir = defaults.string(forKey: Self.dataDirKey).map { URL(fileURLWithPath: $0) }
            ?? .applicationSupportDirectory.appending(path: Self.dataFolderName)
        logFile = dataDir.appending(path: "server.log")
        brightnessFile = dataDir.appending(path: Self.brightnessFileName)
        let savedBrightness = (try? String(contentsOf: brightnessFile, encoding: .utf8)).flatMap(Double.init)
        brightness = savedBrightness ?? Self.roomBrightness
        network.pathUpdateHandler = { [weak self] _ in
            let address = localAddress()
            Task { @MainActor in self?.address = address }
        }
        network.start(queue: .main)
        do {
            try FileManager.default.createDirectory(at: dataDir, withIntermediateDirectories: true)
        } catch {
            NSLog("Cannot create \(dataDir.path): \(error)")
        }
        start()
    }

    func setDemo(_ demo: Bool) {
        isDemo = demo
        UserDefaults.standard.set(demo, forKey: Self.demoKey)
        restart()
    }

    func setHideIdleDays(_ days: Int) {
        hideIdleDays = days
        UserDefaults.standard.set(days, forKey: Self.hideIdleDaysKey)
        restart()
    }

    func setBrightness(_ value: Double) {
        brightness = abs(value - Self.roomBrightness) < Self.brightnessSnap ? Self.roomBrightness : value
        do {
            try String(brightness).write(to: brightnessFile, atomically: true, encoding: .utf8)
        } catch {
            log(Data("Cannot save the brightness: \(error.localizedDescription)\n".utf8))
        }
    }

    func restart() {
        retry?.cancel()
        guard let process else { return start() }
        // stopped() starts the next one, when this one has let go of the port.
        isRestarting = true
        state = .starting
        process.terminate()
    }

    private func start() {
        guard process == nil else { return }
        guard Self.hasDeveloperTools() else {
            state = .needsTools
            return startLater()
        }
        state = .starting
        let process = Process()
        let output = Pipe()
        process.executableURL = URL(fileURLWithPath: Self.python)
        // Without -B, Python would write into the app, which breaks its signature.
        process.arguments = ["-u", "-B", script.path, "--port", "\(port)", "--data-dir", dataDir.path, "--stop-with-parent",
                             "--hide-idle-days", "\(hideIdleDays)"]
            + (isDemo ? ["--demo"] : [])
            + (UserDefaults.standard.string(forKey: Self.claudePathKey).map { ["--claude", $0] } ?? [])
        // The server stops when this pipe closes, so it never outlives the app, even after a crash.
        process.standardInput = Pipe()
        process.standardOutput = output
        process.standardError = output
        process.terminationHandler = { ended in
            Task { @MainActor in self.stopped(ended) }
        }
        output.fileHandleForReading.readabilityHandler = { handle in
            let data = handle.availableData
            if data.isEmpty {
                handle.readabilityHandler = nil
                return
            }
            Task { @MainActor in self.received(data, from: process) }
        }
        do {
            try process.run()
            self.process = process
        } catch {
            output.fileHandleForReading.readabilityHandler = nil
            log(Data("Cannot start \(Self.python): \(error.localizedDescription)\n".utf8))
            state = .failed
            startLater()
        }
    }

    /// Without Apple's command line tools, starting Python only makes macOS offer to install them, at every try.
    private static func hasDeveloperTools() -> Bool {
        let check = Process()
        check.executableURL = URL(fileURLWithPath: xcodeSelect)
        check.arguments = ["-p"]
        check.standardOutput = FileHandle.nullDevice
        check.standardError = FileHandle.nullDevice
        do {
            try check.run()
        } catch {
            return false
        }
        check.waitUntilExit()
        return check.terminationStatus == 0
    }

    private func received(_ data: Data, from sender: Process) {
        log(data)
        // The last output can arrive just after the server has stopped.
        guard sender === process || process == nil, !isRestarting else { return }
        let text = String(decoding: data, as: UTF8.self)
        if text.contains(Self.portInUseText) {
            state = .portInUse
        } else if text.contains(Self.readyText) {
            state = .running
            // The server creates the PIN when there is none.
            pin = try? String(contentsOf: dataDir.appending(path: "pin"), encoding: .utf8)
                .trimmingCharacters(in: .whitespacesAndNewlines)
        }
    }

    private func stopped(_ ended: Process) {
        guard ended === process else { return }
        process = nil
        if isRestarting {
            isRestarting = false
            return start()
        }
        if state != .portInUse { state = .failed }
        startLater()
    }

    private func startLater() {
        retry?.cancel()
        retry = Task {
            try? await Task.sleep(for: .seconds(Self.retrySeconds))
            if !Task.isCancelled { start() }
        }
    }

    private func log(_ data: Data) {
        if !FileManager.default.fileExists(atPath: logFile.path) {
            try? FileManager.default.createDirectory(at: dataDir, withIntermediateDirectories: true)
            FileManager.default.createFile(atPath: logFile.path, contents: nil)
        }
        guard let file = try? FileHandle(forWritingTo: logFile) else { return }
        defer { try? file.close() }
        if let size = try? file.seekToEnd(), size > Self.maxLogBytes {
            try? file.truncate(atOffset: 0)
        }
        try? file.write(contentsOf: data)
    }
}

/// The Mac's address on the local network, preferring the first built-in interface.
private func localAddress() -> String? {
    var list: UnsafeMutablePointer<ifaddrs>?
    guard getifaddrs(&list) == 0 else { return nil }
    defer { freeifaddrs(list) }
    var found: [String: String] = [:]
    for entry in sequence(first: list, next: { $0?.pointee.ifa_next }) {
        guard let interface = entry?.pointee, let address = interface.ifa_addr,
              address.pointee.sa_family == UInt8(AF_INET) else { continue }
        let name = String(cString: interface.ifa_name)
        guard name.hasPrefix("en") else { continue }
        var host = [CChar](repeating: 0, count: Int(NI_MAXHOST))
        let length = socklen_t(address.pointee.sa_len)
        if getnameinfo(address, length, &host, socklen_t(host.count), nil, 0, NI_NUMERICHOST) == 0 {
            found[name] = String(cString: host)
        }
    }
    return found.min { $0.key.localizedStandardCompare($1.key) == .orderedAscending }?.value
}
