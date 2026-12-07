import AppKit
import Foundation
import SwiftUI

// WardWidget.swift — Sanitized native macOS menu-bar & floating mini-widget for workstation-net-kit.
// Supports both Standalone (1 machine) and optional Fleet (N machines via local ~/.config/workstation-net-kit/fleet.json).
// Key safeguards encoded from production lessons:
//   1. Strict single-instance guard via NSRunningApplication (never spawns duplicate HUDs).
//   2. Adaptive polling: 30s when floating HUD is visible, 120s when hidden, immediate refresh on reopen (>10s stale).
//   3. Zero side-effect verification via `/usr/bin/python3 bin/wnk-fleet-probe.py` (never invokes Tailscale.app).
//   4. Optional generic Guarded App launch via `bin/wnk-app-guard.py` (driven by local machine.json `guarded_app`).

struct FleetSummary: Decodable {
    let total: Int
    let ok: Int
    let warnings: Int
    let errors: Int
}

struct FleetHost: Decodable, Identifiable {
    let id: String
    let name: String
    let platform: String
    let reachable: Bool
    let ok: Bool
    let status: String
    let blocking_count: Int
    let warning_count: Int
    let port: Int
    let listening: Bool
    let controller_ok: Bool
    let runtime_mode: String
    let pinned_group: String
    let pinned_now: String?
    let pinned_target: String
    let pinned_ok: Bool
    let alive_nodes: Int
    let fail_closed_groups: Bool
    let router_kind: String
    let router_state: String
    let tailscale_installed: Bool
    let tailscale_source: String
    let tailscale_exit: Bool
    let remote_bypass_ok: Bool
    let ipv6_off: Bool
    let expected_country: String
    let issues: [String]
    let elapsed_ms: Int
}

struct FleetReport: Decodable {
    let mode: String
    let collected_at: Double
    let elapsed_ms: Int
    let summary: FleetSummary
    let hosts: [FleetHost]
}

struct GuardedAppConfig: Decodable {
    let label: String?
    let cmd: [String]?
}

struct LocalMachinePartial: Decodable {
    let guarded_app: GuardedAppConfig?
}

@MainActor
final class WardStore: ObservableObject {
    @Published var report: FleetReport?
    @Published var isRefreshing = false
    @Published var lastUpdatedText = "Checking ward…"
    @Published var actionNotice: String?
    @Published var actionIsError = false
    @Published var isPinned = true {
        didSet { onPinChanged?(isPinned) }
    }
    @Published var expandedHostID: String?
    @Published var guardedAppLabel: String?
    @Published var guardedAppCmd: [String] = []
    @Published var antifyInstalled = false

    var onPinChanged: ((Bool) -> Void)?
    var onSummaryChanged: ((FleetSummary?, String) -> Void)?

    private let visibleInterval: TimeInterval = 30.0
    private let hiddenInterval: TimeInterval = 120.0
    private let staleThreshold: TimeInterval = 10.0
    private var timer: Timer?
    private var lastSuccessTime: Date?
    private var isWindowVisible = true

    func start() {
        reloadLocalOptions()
        refresh()
        rescheduleTimer()
    }

    func stop() {
        timer?.invalidate()
        timer = nil
    }

    func setWindowVisible(_ visible: Bool) {
        isWindowVisible = visible
        rescheduleTimer()
        if visible {
            let stale = lastSuccessTime.map { Date().timeIntervalSince($0) > staleThreshold } ?? true
            if stale {
                refresh()
            }
        }
    }

    private func rescheduleTimer() {
        timer?.invalidate()
        let interval = isWindowVisible ? visibleInterval : hiddenInterval
        timer = Timer.scheduledTimer(withTimeInterval: interval, repeats: true) { [weak self] _ in
            Task { @MainActor in
                self?.refresh()
            }
        }
    }

    private static func resolveRepoDir() -> String? {
        let fm = FileManager.default
        var candidates: [String] = []
        if let envRepo = ProcessInfo.processInfo.environment["WNK_REPO_DIR"], !envRepo.isEmpty {
            candidates.append(envRepo)
        }
        if let plistRepo = Bundle.main.object(forInfoDictionaryKey: "WNKRepoDir") as? String, !plistRepo.isEmpty {
            candidates.append(plistRepo)
        }
        let home = NSHomeDirectory()
        candidates.append("\(home)/.local/share/workstation-net-kit")
        candidates.append("\(home)/workstation-net-kit")
        candidates.append("\(home)/projects/workstation-net-kit")
        return candidates.first(where: { fm.isReadableFile(atPath: ($0 as NSString).appendingPathComponent("bin/wnk-fleet-probe.py")) })
    }

    private static func resolveConfigPath() -> String {
        if let envCfg = ProcessInfo.processInfo.environment["WNK_CONFIG"], !envCfg.isEmpty {
            return (envCfg as NSString).expandingTildeInPath
        }
        return "\(NSHomeDirectory())/.config/workstation-net-kit/machine.json"
    }

    func reloadLocalOptions() {
        antifyInstalled = FileManager.default.fileExists(atPath: "/Applications/Antify.app")
        let cfgPath = Self.resolveConfigPath()
        if let data = FileManager.default.contents(atPath: cfgPath),
           let parsed = try? JSONDecoder().decode(LocalMachinePartial.self, from: data),
           let ga = parsed.guarded_app,
           let cmd = ga.cmd, !cmd.isEmpty {
            guardedAppLabel = ga.label ?? "Safe Launch App"
            guardedAppCmd = cmd
        } else {
            guardedAppLabel = nil
            guardedAppCmd = []
        }
    }

    func refresh() {
        guard !isRefreshing else { return }
        reloadLocalOptions()
        guard let repoDir = Self.resolveRepoDir() else {
            lastUpdatedText = "Set WNK_REPO_DIR"
            actionIsError = true
            actionNotice = "Cannot locate bin/wnk-fleet-probe.py"
            return
        }
        let scriptPath = (repoDir as NSString).appendingPathComponent("bin/wnk-fleet-probe.py")
        let cfgPath = Self.resolveConfigPath()
        isRefreshing = true

        DispatchQueue.global(qos: .utility).async { [weak self] in
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
            proc.arguments = [scriptPath, "--config", cfgPath]
            let outPipe = Pipe()
            let errPipe = Pipe()
            proc.standardOutput = outPipe
            proc.standardError = errPipe
            proc.standardInput = FileHandle.nullDevice

            var outData = Data()
            var errMsg: String?
            do {
                try proc.run()
                let group = DispatchGroup()
                group.enter()
                DispatchQueue.global(qos: .utility).async {
                    outData = outPipe.fileHandleForReading.readDataToEndOfFile()
                    let errData = errPipe.fileHandleForReading.readDataToEndOfFile()
                    proc.waitUntilExit()
                    if proc.terminationStatus != 0 {
                        errMsg = String(data: errData, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines)
                    }
                    group.leave()
                }
                if group.wait(timeout: .now() + .seconds(15)) == .timedOut {
                    proc.terminate()
                    errMsg = "probe timed out (15s)"
                }
            } catch {
                errMsg = error.localizedDescription
            }

            let decoded = try? JSONDecoder().decode(FleetReport.self, from: outData)
            DispatchQueue.main.async { [weak self] in
                guard let self else { return }
                self.isRefreshing = false
                if let decoded {
                    self.report = decoded
                    let now = Date()
                    self.lastSuccessTime = now
                    let fmt = DateFormatter()
                    fmt.dateFormat = "HH:mm:ss"
                    let cadence = self.isWindowVisible ? "30s" : "120s"
                    self.lastUpdatedText = "\(fmt.string(from: now)) · \(cadence) · \(decoded.elapsed_ms)ms"
                    let country = decoded.hosts.first?.expected_country ?? ""
                    self.onSummaryChanged?(decoded.summary, country)
                } else {
                    self.lastUpdatedText = "Probe error: \(errMsg ?? "unreadable output")"
                }
            }
        }
    }

    func launchGuardedApp() {
        guard !guardedAppCmd.isEmpty, let repoDir = Self.resolveRepoDir() else { return }
        let guardScript = (repoDir as NSString).appendingPathComponent("bin/wnk-app-guard.py")
        let cfgPath = Self.resolveConfigPath()
        let cmd = guardedAppCmd
        let label = guardedAppLabel ?? "App"

        actionIsError = false
        actionNotice = "Checking anti-leak gate before launching \(label)…"

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
            proc.arguments = [guardScript, "--config", cfgPath, "--"] + cmd
            let outPipe = Pipe()
            let errPipe = Pipe()
            proc.standardOutput = outPipe
            proc.standardError = errPipe
            proc.standardInput = FileHandle.nullDevice

            var failed = false
            var msg = ""
            do {
                try proc.run()
                let outData = outPipe.fileHandleForReading.readDataToEndOfFile()
                let errData = errPipe.fileHandleForReading.readDataToEndOfFile()
                proc.waitUntilExit()
                failed = proc.terminationStatus != 0
                let outStr = String(data: outData, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                let errStr = String(data: errData, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                msg = failed ? (errStr.isEmpty ? "Blocked by fail-closed gate" : errStr) : (outStr.isEmpty ? "Launched \(label) safely" : outStr)
            } catch {
                failed = true
                msg = error.localizedDescription
            }

            DispatchQueue.main.async { [weak self] in
                guard let self else { return }
                self.actionIsError = failed
                self.actionNotice = msg
                self.refresh()
            }
        }
    }

    func openAntify() {
        let url = URL(fileURLWithPath: "/Applications/Antify.app")
        if FileManager.default.fileExists(atPath: url.path) {
            NSWorkspace.shared.openApplication(at: url, configuration: NSWorkspace.OpenConfiguration())
            actionIsError = false
            actionNotice = "Opened Antify (ensure HTTP upstream + Kill Switch enabled for stubborn apps)"
        } else {
            actionIsError = true
            actionNotice = "/Applications/Antify.app not found"
        }
    }
}

struct VisualEffectBackground: NSViewRepresentable {
    func makeNSView(context: Context) -> NSVisualEffectView {
        let v = NSVisualEffectView()
        v.material = .hudWindow
        v.blendingMode = .behindWindow
        v.state = .active
        return v
    }
    func updateNSView(_ nsView: NSVisualEffectView, context: Context) {}
}

struct WardHUDView: View {
    @ObservedObject var store: WardStore

    private func statusColor(_ status: String) -> Color {
        switch status {
        case "ok": return .green
        case "warn": return .orange
        default: return .red
        }
    }

    private func routerColor(_ state: String) -> Color {
        switch state {
        case "active": return .green
        case "not-configured": return .secondary
        case "standby-or-stopped", "standby-svc-only": return .orange
        default: return .red
        }
    }

    var body: some View {
        ZStack {
            VisualEffectBackground().ignoresSafeArea()

            VStack(spacing: 10) {
                headerView

                if let notice = store.actionNotice {
                    HStack(alignment: .top, spacing: 6) {
                        Image(systemName: store.actionIsError ? "hand.raised.fill" : "checkmark.shield.fill")
                            .foregroundStyle(store.actionIsError ? Color.orange : Color.green)
                            .font(.system(size: 11))
                            .padding(.top, 1)
                        Text(notice)
                            .font(.system(size: 11))
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 4)
                        Button {
                            store.actionNotice = nil
                        } label: {
                            Image(systemName: "xmark")
                                .font(.system(size: 9, weight: .semibold))
                                .foregroundStyle(.secondary)
                        }
                        .buttonStyle(.plain)
                    }
                    .padding(.horizontal, 10)
                    .padding(.vertical, 7)
                    .background(RoundedRectangle(cornerRadius: 8).fill((store.actionIsError ? Color.orange : Color.green).opacity(0.12)))
                    .overlay(RoundedRectangle(cornerRadius: 8).stroke((store.actionIsError ? Color.orange : Color.green).opacity(0.28), lineWidth: 0.75))
                }

                ScrollView(.vertical, showsIndicators: false) {
                    VStack(spacing: 8) {
                        if let hosts = store.report?.hosts {
                            ForEach(hosts) { host in
                                hostCard(host)
                            }
                        } else {
                            VStack(spacing: 8) {
                                ProgressView().controlSize(.small)
                                Text("Checking network ward status…")
                                    .font(.system(size: 12))
                                    .foregroundStyle(.secondary)
                            }
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 36)
                        }
                    }
                }

                footerView
            }
            .padding(.horizontal, 12)
            .padding(.top, 8)
            .padding(.bottom, 10)
        }
        .frame(minWidth: 356, minHeight: 240)
    }

    private var headerView: some View {
        HStack(spacing: 8) {
            let s = store.report?.summary
            let allOk = (s != nil) && (s!.errors == 0) && (s!.ok == s!.total)
            let hasWarn = (s?.warnings ?? 0) > 0
            let shieldColor: Color = s == nil ? .secondary : (allOk && !hasWarn ? .green : (allOk ? .orange : .red))

            Image(systemName: allOk ? "checkmark.shield.fill" : "exclamationmark.shield.fill")
                .font(.system(size: 18, weight: .semibold))
                .foregroundStyle(shieldColor)

            VStack(alignment: .leading, spacing: 1) {
                Text(headerTitle(s))
                    .font(.system(size: 13, weight: .semibold))
                HStack(spacing: 5) {
                    Text(store.lastUpdatedText)
                        .font(.system(size: 10.5))
                        .foregroundStyle(.secondary)
                        .monospacedDigit()
                    if store.isRefreshing {
                        ProgressView().controlSize(.mini)
                    }
                }
            }

            Spacer()

            Button {
                store.isPinned.toggle()
            } label: {
                Image(systemName: store.isPinned ? "pin.fill" : "pin.slash")
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundStyle(store.isPinned ? Color.accentColor : Color.secondary)
                    .frame(width: 24, height: 24)
                    .background(Circle().fill(Color.primary.opacity(store.isPinned ? 0.10 : 0.05)))
            }
            .buttonStyle(.plain)
            .help(store.isPinned ? "Pinned on top (click to unpin)" : "Pin widget on top")

            Button {
                store.refresh()
            } label: {
                Image(systemName: "arrow.clockwise")
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundStyle(.primary)
                    .frame(width: 24, height: 24)
                    .background(Circle().fill(Color.primary.opacity(0.06)))
            }
            .buttonStyle(.plain)
            .disabled(store.isRefreshing)
            .help("Refresh status now")
        }
    }

    private func headerTitle(_ s: FleetSummary?) -> String {
        guard let s else { return "workstation-net-kit" }
        if s.errors > 0 {
            return "Ward Alert · \(s.ok)/\(s.total) OK"
        }
        if s.warnings > 0 {
            return "\(s.ok)/\(s.total) OK · \(s.warnings) warn"
        }
        let cc = store.report?.hosts.first?.expected_country ?? ""
        return cc.isEmpty ? "All Clear · \(s.ok)/\(s.total)" : "All Clear · \(s.ok)/\(s.total) \(cc)"
    }

    private func hostCard(_ h: FleetHost) -> some View {
        let isExpanded = store.expandedHostID == h.id
        return VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 7) {
                Circle()
                    .fill(statusColor(h.status))
                    .frame(width: 8, height: 8)
                Text(h.name)
                    .font(.system(size: 12.5, weight: .semibold))
                Text(h.platform)
                    .font(.system(size: 10, design: .monospaced))
                    .foregroundStyle(.secondary)
                Spacer(minLength: 4)
                if h.reachable && h.controller_ok {
                    Text("\(h.pinned_now ?? "?") (\(h.alive_nodes))")
                        .font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                        .foregroundStyle(h.pinned_ok ? Color.green : Color.red)
                } else {
                    Text(h.reachable ? "proxy err" : "offline")
                        .font(.system(size: 10.5, weight: .semibold))
                        .foregroundStyle(.red)
                }
            }

            HStack(spacing: 5) {
                chip(text: ":\(h.port) \(h.listening ? "UP" : "DOWN")", color: h.listening ? .green : .red)
                chip(text: h.fail_closed_groups ? "Fail-Closed" : "Leak Risk", color: h.fail_closed_groups ? .green : .red)
                chip(text: "\(h.router_kind): \(h.router_state)", color: routerColor(h.router_state))
                Spacer(minLength: 0)
                Image(systemName: isExpanded ? "chevron.up" : "chevron.down")
                    .font(.system(size: 9))
                    .foregroundStyle(.secondary)
            }

            if !h.issues.isEmpty {
                VStack(alignment: .leading, spacing: 2) {
                    ForEach(h.issues.prefix(3), id: \.self) { iss in
                        Text("• \(iss)")
                            .font(.system(size: 10.5))
                            .foregroundStyle(.orange)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(.top, 2)
            }

            if isExpanded {
                Divider().opacity(0.4)
                HStack(spacing: 10) {
                    Text("TS \(h.tailscale_exit ? "EXIT!" : h.tailscale_source)")
                        .foregroundStyle(h.tailscale_exit ? Color.red : Color.secondary)
                    Text("Bypass \(h.remote_bypass_ok ? "✓" : "✗")")
                    Text("IPv6 \(h.ipv6_off ? "Off" : "On")")
                    Spacer()
                    Text("\(h.elapsed_ms)ms")
                }
                .font(.system(size: 10, design: .monospaced))
                .foregroundStyle(.secondary)
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .background(RoundedRectangle(cornerRadius: 10).fill(Color.primary.opacity(0.055)))
        .overlay(
            RoundedRectangle(cornerRadius: 10)
                .stroke(
                    h.status == "error" ? Color.red.opacity(0.45) :
                    h.status == "warn" ? Color.orange.opacity(0.35) :
                    Color.primary.opacity(0.08),
                    lineWidth: 0.75
                )
        )
        .contentShape(Rectangle())
        .onTapGesture {
            withAnimation(.easeInOut(duration: 0.15)) {
                store.expandedHostID = isExpanded ? nil : h.id
            }
        }
    }

    private func chip(text: String, color: Color) -> some View {
        Text(text)
            .font(.system(size: 10, weight: .medium))
            .foregroundStyle(color)
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .background(Capsule().fill(color.opacity(0.13)))
            .lineLimit(1)
    }

    private var footerView: some View {
        HStack(spacing: 8) {
            if let label = store.guardedAppLabel, !store.guardedAppCmd.isEmpty {
                Button {
                    store.launchGuardedApp()
                } label: {
                    Label(label, systemImage: "sparkles")
                        .font(.system(size: 11.5, weight: .medium))
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.small)
            }

            if store.antifyInstalled {
                Button("Antify") {
                    store.openAntify()
                }
                .buttonStyle(.bordered)
                .controlSize(.small)
            }

            Spacer()

            Button("Quit") {
                NSApp.terminate(nil)
            }
            .buttonStyle(.plain)
            .font(.system(size: 11))
            .foregroundStyle(.secondary)
        }
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    private var statusItem: NSStatusItem!
    private var panel: NSPanel!
    private let store = WardStore()

    func applicationDidFinishLaunching(_ notification: Notification) {
        // Strict single-instance guard: activate existing instance and terminate duplicate immediately.
        let bundleId = Bundle.main.bundleIdentifier ?? "dev.workstation-net-kit.ward-widget"
        let myPid = ProcessInfo.processInfo.processIdentifier
        let existing = NSRunningApplication.runningApplications(withBundleIdentifier: bundleId)
            .filter { $0.processIdentifier != myPid }
        if let first = existing.first {
            first.activate(options: [])
            NSApp.terminate(nil)
            return
        }

        NSApp.setActivationPolicy(.accessory)

        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let btn = statusItem.button {
            btn.image = NSImage(systemSymbolName: "shield.lefthalf.filled", accessibilityDescription: "WardWidget")
            btn.title = " …"
            btn.imagePosition = .imageLeading
            btn.action = #selector(togglePanel)
            btn.target = self
        }

        let host = NSHostingView(rootView: WardHUDView(store: store))
        panel = NSPanel(
            contentRect: NSRect(x: 0, y: 0, width: 376, height: 472),
            styleMask: [.titled, .closable, .miniaturizable, .resizable, .nonactivatingPanel, .utilityWindow],
            backing: .buffered,
            defer: false
        )
        panel.title = "workstation-net-kit"
        panel.isFloatingPanel = true
        panel.level = .floating
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        panel.isReleasedWhenClosed = false
        panel.titlebarAppearsTransparent = true
        panel.delegate = self
        panel.contentView = host

        if let screen = NSScreen.main?.visibleFrame {
            panel.setFrameOrigin(NSPoint(x: screen.maxX - 392, y: screen.maxY - 492))
        }

        store.onPinChanged = { [weak self] pinned in
            self?.panel.level = pinned ? .floating : .normal
            self?.panel.isFloatingPanel = pinned
        }
        store.onSummaryChanged = { [weak self] summary, country in
            guard let btn = self?.statusItem.button else { return }
            guard let s = summary else {
                btn.title = " …"
                return
            }
            let icon = (s.errors == 0 && s.ok == s.total) ? "checkmark.shield.fill" : "exclamationmark.shield.fill"
            btn.image = NSImage(systemSymbolName: icon, accessibilityDescription: "WardWidget")
            if s.errors > 0 {
                btn.title = " \(s.ok)/\(s.total)!"
            } else if s.warnings > 0 {
                btn.title = " \(s.ok)/\(s.total)·\(s.warnings)"
            } else {
                let tag = country.isEmpty ? "OK" : country
                btn.title = " \(s.ok)/\(s.total) \(tag)"
            }
        }

        panel.orderFrontRegardless()
        store.start()
    }

    func applicationWillTerminate(_ notification: Notification) {
        store.stop()
    }

    @objc private func togglePanel() {
        if panel.isVisible {
            panel.orderOut(nil)
            store.setWindowVisible(false)
        } else {
            panel.orderFrontRegardless()
            NSApp.activate(ignoringOtherApps: true)
            store.setWindowVisible(true)
        }
    }

    func windowWillClose(_ notification: Notification) {
        store.setWindowVisible(false)
    }
}

@main
enum WardWidgetApp {
    @MainActor
    static func main() {
        let app = NSApplication.shared
        let delegate = AppDelegate()
        app.delegate = delegate
        app.run()
    }
}
