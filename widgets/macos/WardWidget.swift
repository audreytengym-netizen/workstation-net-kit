import AppKit
import Foundation
import SwiftUI

// WardWidget.swift — Sanitized native macOS menu-bar & floating mini-widget for workstation-net-kit.
// Key safeguards encoded from real production issues:
//   1. Single-instance lock via NSRunningApplication (never spawns duplicate menu-bar HUDs).
//   2. Adaptive polling: 30s when floating card is visible, 120s when hidden, immediate refresh on re-open (>10s stale).
//   3. Zero side-effect verification: calls `/usr/bin/python3 bin/wnk-verify.py --offline` (never invokes Tailscale.app).

struct VerifyMihomo: Decodable {
    let port: Int?
    let listening: Bool?
    let controller_ok: Bool?
    let runtime_mode: String?
    let pinned_group: String?
    let pinned_now: String?
    let pinned_ok: Bool?
    let alive_nodes: Int?
    let direct_fallback_groups: [String]?
    let topology_cycles: [String]?
}

struct VerifyTailscale: Decodable {
    let installed: Bool?
    let source: String?
    let status_ok: Bool?
    let exit_active: Bool?
}

struct VerifyRouter: Decodable {
    let kind: String?
    let state: String?
}

struct VerifyIssue: Decodable, Identifiable {
    let code: String
    let blocking: Bool
    let message: String
    var id: String { code + ":" + message }
}

struct VerifyReport: Decodable {
    let machine: String?
    let platform: String?
    let timestamp: Int?
    let ok: Bool
    let blocking_count: Int
    let mihomo: VerifyMihomo?
    let tailscale: VerifyTailscale?
    let per_app_router: VerifyRouter?
    let issues: [VerifyIssue]?
}

enum WardState {
    case loading
    case ok
    case alert
    case unconfigured
}

@MainActor
final class WardStore: ObservableObject {
    @Published var state: WardState = .loading
    @Published var hostLabel: String = Host.current().localizedName ?? "workstation"
    @Published var stamp: String = "CHECK"
    @Published var headline: String = "Checking local ward…"
    @Published var proxyLine: String = "—"
    @Published var egressLine: String = "—"
    @Published var routerLine: String = "—"
    @Published var tailscaleLine: String = "—"
    @Published var issues: [VerifyIssue] = []
    @Published var lastUpdated: Date?
    @Published var isBusy: Bool = false
    @Published var pollLabel: String = "120s bg"

    var onStatusChange: ((WardState, Int) -> Void)?

    private let visibleInterval: TimeInterval = 30
    private let hiddenInterval: TimeInterval = 120
    private let staleRefocusThreshold: TimeInterval = 10
    private var timer: Timer?
    private var isPanelVisible: Bool = false

    func setPanelVisible(_ visible: Bool) {
        isPanelVisible = visible
        pollLabel = visible ? "30s" : "120s bg"
        rescheduleTimer()
        if visible {
            let stale = lastUpdated.map { Date().timeIntervalSince($0) > staleRefocusThreshold } ?? true
            if stale {
                refresh()
            }
        }
    }

    func start() {
        refresh()
        rescheduleTimer()
    }

    func stop() {
        timer?.invalidate()
        timer = nil
    }

    private func rescheduleTimer() {
        timer?.invalidate()
        let interval = isPanelVisible ? visibleInterval : hiddenInterval
        timer = Timer.scheduledTimer(withTimeInterval: interval, repeats: true) { [weak self] _ in
            Task { @MainActor in
                self?.refresh()
            }
        }
    }

    private static func resolveVerifyScript() -> String? {
        let fm = FileManager.default
        var candidates: [String] = []
        if let envRepo = ProcessInfo.processInfo.environment["WNK_REPO_DIR"], !envRepo.isEmpty {
            candidates.append((envRepo as NSString).appendingPathComponent("bin/wnk-verify.py"))
        }
        if let plistRepo = Bundle.main.object(forInfoDictionaryKey: "WNKRepoDir") as? String, !plistRepo.isEmpty {
            candidates.append((plistRepo as NSString).appendingPathComponent("bin/wnk-verify.py"))
        }
        let home = NSHomeDirectory()
        candidates.append("\(home)/.local/share/workstation-net-kit/bin/wnk-verify.py")
        candidates.append("\(home)/workstation-net-kit/bin/wnk-verify.py")
        candidates.append("\(home)/projects/workstation-net-kit/bin/wnk-verify.py")
        return candidates.first(where: { fm.isReadableFile(atPath: $0) })
    }

    private static func resolveConfigPath() -> String {
        if let envCfg = ProcessInfo.processInfo.environment["WNK_CONFIG"], !envCfg.isEmpty {
            return (envCfg as NSString).expandingTildeInPath
        }
        return "\(NSHomeDirectory())/.config/workstation-net-kit/machine.json"
    }

    func refresh() {
        guard !isBusy else { return }
        let configPath = Self.resolveConfigPath()
        guard FileManager.default.isReadableFile(atPath: configPath) else {
            state = .unconfigured
            stamp = "INIT"
            headline = "Run bootstrap to create machine.json"
            issues = []
            lastUpdated = Date()
            onStatusChange?(state, 0)
            return
        }
        guard let scriptPath = Self.resolveVerifyScript() else {
            state = .alert
            stamp = "SETUP"
            headline = "Set WNK_REPO_DIR to locate bin/wnk-verify.py"
            issues = []
            lastUpdated = Date()
            onStatusChange?(state, 1)
            return
        }

        isBusy = true
        DispatchQueue.global(qos: .utility).async { [weak self] in
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
            proc.arguments = [scriptPath, "--config", configPath, "--offline"]
            let outPipe = Pipe()
            let errPipe = Pipe()
            proc.standardOutput = outPipe
            proc.standardError = errPipe
            proc.standardInput = FileHandle.nullDevice

            var outData = Data()
            var errText = ""
            do {
                try proc.run()
                let deadline = DispatchTime.now() + .seconds(8)
                let group = DispatchGroup()
                group.enter()
                DispatchQueue.global(qos: .utility).async {
                    outData = outPipe.fileHandleForReading.readDataToEndOfFile()
                    errText = String(data: errPipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
                    proc.waitUntilExit()
                    group.leave()
                }
                if group.wait(timeout: deadline) == .timedOut {
                    proc.terminate()
                    errText = "wnk-verify timed out (8s)"
                }
            } catch {
                errText = error.localizedDescription
            }

            let decoded = try? JSONDecoder().decode(VerifyReport.self, from: outData)
            DispatchQueue.main.async { [weak self] in
                guard let self else { return }
                self.isBusy = false
                self.lastUpdated = Date()
                if let rep = decoded {
                    self.applyReport(rep)
                } else {
                    self.state = .alert
                    self.stamp = "ERR"
                    self.headline = errText.isEmpty ? "Verify output unreadable" : errText.trimmingCharacters(in: .whitespacesAndNewlines)
                    self.issues = []
                    self.onStatusChange?(self.state, 1)
                }
            }
        }
    }

    private func applyReport(_ rep: VerifyReport) {
        if let m = rep.machine {
            hostLabel = "\(m) · \(rep.platform ?? "darwin")"
        }
        let ml = rep.mihomo
        let port = ml?.port ?? 7897
        let up = (ml?.listening == true) ? "UP" : "DOWN"
        let modeNote = (ml?.runtime_mode != nil && ml?.runtime_mode != "rule") ? " (\(ml?.runtime_mode ?? "?")!)" : ""
        proxyLine = ":\(port) \(up)\(modeNote)"

        let group = ml?.pinned_group ?? "AI-EGRESS"
        let now = ml?.pinned_now ?? "?"
        egressLine = "\(group) → \(now) (\(ml?.alive_nodes ?? 0))"

        let rt = rep.per_app_router
        routerLine = "\(rt?.kind ?? "none") · \(rt?.state ?? "—")"

        let ts = rep.tailscale
        if ts?.installed != true {
            tailscaleLine = "not installed"
        } else if ts?.exit_active == true {
            tailscaleLine = "\(ts?.source ?? "ts") · EXIT ON!"
        } else if ts?.status_ok == false {
            tailscaleLine = "\(ts?.source ?? "ts") · unknown"
        } else {
            tailscaleLine = "\(ts?.source ?? "ts") · exit off"
        }

        issues = (rep.issues ?? []).filter { $0.blocking }
        if rep.ok {
            state = .ok
            stamp = "ALL CLEAR"
            headline = "Ward stable · all gates passed"
        } else {
            state = .alert
            stamp = "\(rep.blocking_count) BLOCK"
            headline = issues.first?.message ?? "Blocking network issue detected"
        }
        onStatusChange?(state, rep.blocking_count)
    }
}

private struct WardCardView: View {
    @ObservedObject var store: WardStore
    let onClose: () -> Void
    let onQuit: () -> Void

    private var accentColor: Color {
        switch store.state {
        case .ok: return Color(red: 0.02, green: 0.59, blue: 0.41)
        case .alert: return Color(red: 0.75, green: 0.07, blue: 0.24)
        case .unconfigured: return Color(red: 0.71, green: 0.33, blue: 0.04)
        case .loading: return Color(red: 0.01, green: 0.52, blue: 0.78)
        }
    }

    private var formattedTime: String {
        guard let d = store.lastUpdated else { return "—" }
        let f = DateFormatter()
        f.dateFormat = "HH:mm:ss"
        return f.string(from: d)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Rectangle()
                .fill(accentColor)
                .frame(height: 3)

            HStack(spacing: 8) {
                VStack(alignment: .leading, spacing: 1) {
                    Text("workstation-net-kit")
                        .font(.system(size: 13, weight: .bold))
                    Text(store.hostLabel)
                        .font(.system(size: 10.5, design: .monospaced))
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                }
                Spacer()
                Text(store.stamp)
                    .font(.system(size: 10, weight: .bold, design: .monospaced))
                    .foregroundStyle(accentColor)
                    .padding(.horizontal, 7)
                    .padding(.vertical, 2.5)
                    .background(accentColor.opacity(0.14))
                    .overlay(RoundedRectangle(cornerRadius: 4).stroke(accentColor.opacity(0.6), lineWidth: 1))
                    .clipShape(RoundedRectangle(cornerRadius: 4))
            }
            .padding(.horizontal, 13)
            .padding(.vertical, 10)

            Divider()

            Text(store.headline)
                .font(.system(size: 11.5))
                .foregroundStyle(.secondary)
                .lineLimit(2)
                .padding(.horizontal, 13)
                .padding(.vertical, 8)

            if !store.issues.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(store.issues.prefix(3)) { issue in
                        VStack(alignment: .leading, spacing: 1) {
                            Text(issue.code)
                                .font(.system(size: 10, weight: .bold, design: .monospaced))
                                .foregroundStyle(accentColor)
                            Text(issue.message)
                                .font(.system(size: 10.5))
                                .lineLimit(2)
                        }
                        .padding(6)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(accentColor.opacity(0.08))
                        .clipShape(RoundedRectangle(cornerRadius: 4))
                    }
                }
                .padding(.horizontal, 13)
                .padding(.bottom, 8)
            }

            Divider()

            VStack(spacing: 6) {
                hudRow("Local Proxy", store.proxyLine)
                hudRow("Pinned Egress", store.egressLine)
                hudRow("Per-App Router", store.routerLine)
                hudRow("Tailscale", store.tailscaleLine)
            }
            .padding(.horizontal, 13)
            .padding(.vertical, 9)

            Divider()

            HStack(spacing: 8) {
                Text("\(formattedTime) · \(store.pollLabel)")
                    .font(.system(size: 10, design: .monospaced))
                    .foregroundStyle(.secondary)
                Spacer()
                Button(store.isBusy ? "…" : "Refresh") {
                    store.refresh()
                }
                .buttonStyle(.bordered)
                .controlSize(.small)
                .disabled(store.isBusy)

                Button("Hide", action: onClose)
                    .buttonStyle(.bordered)
                    .controlSize(.small)

                Button("Quit", action: onQuit)
                    .buttonStyle(.borderless)
                    .controlSize(.small)
                    .foregroundStyle(.secondary)
            }
            .padding(.horizontal, 13)
            .padding(.vertical, 8)
        }
        .frame(width: 344)
        .background(.regularMaterial)
    }

    private func hudRow(_ label: String, _ value: String) -> some View {
        HStack {
            Text(label)
                .font(.system(size: 11.5))
                .foregroundStyle(.secondary)
            Spacer()
            Text(value)
                .font(.system(size: 11, weight: .semibold, design: .monospaced))
                .lineLimit(1)
                .truncationMode(.middle)
        }
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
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
            btn.title = "WNK"
            btn.action = #selector(togglePanel)
            btn.target = self
        }

        let card = WardCardView(
            store: store,
            onClose: { [weak self] in self?.hidePanel() },
            onQuit: { NSApp.terminate(nil) }
        )
        let host = NSHostingController(rootView: card)
        panel = NSPanel(contentViewController: host)
        panel.styleMask = [.titled, .closable, .nonactivatingPanel, .fullSizeContentView]
        panel.titleVisibility = .hidden
        panel.titlebarAppearsTransparent = true
        panel.isFloatingPanel = true
        panel.level = .floating
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        panel.isMovableByWindowBackground = true

        store.onStatusChange = { [weak self] st, blocking in
            guard let btn = self?.statusItem.button else { return }
            switch st {
            case .ok: btn.title = "● WNK"
            case .alert: btn.title = "▲ WNK(\(blocking))"
            case .unconfigured: btn.title = "○ WNK"
            case .loading: btn.title = "… WNK"
            }
        }
        store.start()
    }

    func applicationWillTerminate(_ notification: Notification) {
        store.stop()
    }

    @objc private func togglePanel() {
        if panel.isVisible {
            hidePanel()
        } else {
            showPanel()
        }
    }

    private func showPanel() {
        if let btn = statusItem.button, let win = btn.window {
            let rect = win.convertToScreen(btn.frame)
            let x = rect.midX - panel.frame.width / 2
            let y = rect.minY - panel.frame.height - 6
            panel.setFrameOrigin(NSPoint(x: max(12, x), y: max(12, y)))
        }
        panel.orderFrontRegardless()
        store.setPanelVisible(true)
    }

    private func hidePanel() {
        panel.orderOut(nil)
        store.setPanelVisible(false)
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
