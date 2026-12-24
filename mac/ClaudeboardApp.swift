import AppKit
import ServiceManagement
import SwiftUI

@main
struct ClaudeboardApp: App {
    @StateObject private var server = Server()

    var body: some Scene {
        MenuBarExtra {
            ServerMenu(server: server)
        } label: {
            CritterIcon(isAwake: server.state == .running)
        }
        // A menu cannot hold a slider.
        .menuBarExtraStyle(.window)
    }
}

private struct ServerMenu: View {
    private static let width = 320.0
    private static let hideIdleChoices = [1, 2, 3, 7]

    @ObservedObject var server: Server
    @State private var startsAtLogin = SMAppService.mainApp.status == .enabled

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                Text("ClaudeCritters").font(.headline)
                Text(statusText).foregroundStyle(.secondary).textSelection(.enabled)
            }
            if server.state == .running {
                connection
            }
            Divider()
            brightness
            Divider()
            settings
            Divider()
            HStack {
                Button("Restart Server", action: server.restart)
                Button("Show Log") { NSWorkspace.shared.open(server.logFile) }
                Spacer()
                Button("Quit") { NSApp.terminate(nil) }
                    .keyboardShortcut("q")
            }
        }
        .padding()
        .frame(width: Self.width)
    }

    @ViewBuilder
    private var connection: some View {
        if let address = server.address {
            let fullAddress = "\(address):\(server.port)"
            LabeledContent("Address") {
                Text(fullAddress).textSelection(.enabled)
                Button("Copy Address", systemImage: "doc.on.doc") { copy(fullAddress) }
                    .labelStyle(.iconOnly)
                    .buttonStyle(.borderless)
                    .help("Copy Address")
            }
        }
        if let pin = server.pin {
            LabeledContent("PIN") { Text(pin).textSelection(.enabled) }
        }
    }

    private var brightness: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("Phone Brightness")
            Slider(value: Binding(get: { server.brightness }, set: server.setBrightness), in: Server.brightnessRange) {
                Text("Phone Brightness")
            } minimumValueLabel: {
                Image(systemName: "sun.min").accessibilityLabel("Dimmer")
            } maximumValueLabel: {
                Image(systemName: "sun.max").accessibilityLabel("Brighter")
            }
            .labelsHidden()
            Text("In the middle, only the light in the room counts.")
                .font(.caption)
                .foregroundStyle(.secondary)
        }
    }

    @ViewBuilder
    private var settings: some View {
        Toggle("Demo Mode", isOn: Binding(get: { server.isDemo }, set: server.setDemo))
        Toggle("Start at Login", isOn: Binding(get: { startsAtLogin }, set: setStartsAtLogin))
        Picker("Hide Idle Conversations", selection: Binding(get: { server.hideIdleDays }, set: server.setHideIdleDays)) {
            ForEach(Self.hideIdleChoices, id: \.self) { days in
                Text(days == 1 ? "After 1 Day" : "After \(days) Days").tag(days)
            }
            Text("Never").tag(Server.neverHide)
        }
    }

    private var statusText: String {
        switch server.state {
        case .starting: "Starting"
        case .running: server.isDemo ? "Running with demo data" : "Running"
        case .portInUse: "Port \(String(server.port)) is used by another program"
        case .needsTools: "Needs Apple’s command line tools. Run “xcode-select --install” in Terminal"
        case .failed: "Server stopped, trying again"
        }
    }

    private func setStartsAtLogin(_ enabled: Bool) {
        do {
            if enabled {
                try SMAppService.mainApp.register()
            } else {
                try SMAppService.mainApp.unregister()
            }
        } catch {
            NSLog("Cannot change start at login: \(error)")
        }
        // macOS can want the user to approve it first.
        if enabled, SMAppService.mainApp.status == .requiresApproval {
            SMAppService.openSystemSettingsLoginItems()
        }
        startsAtLogin = SMAppService.mainApp.status == .enabled
    }

    private func copy(_ text: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
    }
}
