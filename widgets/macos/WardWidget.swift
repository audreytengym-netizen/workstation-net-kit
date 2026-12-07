import AppKit
import Combine
import Foundation
import SwiftUI

// WardWidget.swift — Sanitized native macOS menu-bar & interactive desktop pet widget for workstation-net-kit.
// Supports both Standalone (1 machine) and optional Fleet (N machines via local ~/.config/workstation-net-kit/fleet.json).
// Key features & safeguards:
//   1. Strict single-instance guard via NSRunningApplication (never spawns duplicate HUDs/pets).
//   2. Two seamless modes in one window: Interactive Floating Desktop Pet <-> Frosted Status HUD Card.
//   3. Live animated chibi cyber-cat guardian mascot (floating bob, blinking, tail wag, pet-to-blush hearts, alert mood).
//   4. Adaptive polling: 30s when visible, 120s when hidden to menu bar (+ pauses animation when hidden), immediate refresh on reopen (>10s stale).
//   5. Zero side-effect verification via `/usr/bin/python3 bin/wnk-fleet-probe.py` (never invokes Tailscale.app).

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

struct InstallPlan: Decodable {
    let component: String
    let method: String
    let auto_supported: Bool
    let cmd_display: String
    let url: String
    let note: String
}

struct DoctorItem: Decodable, Identifiable {
    let id: String
    let component: String
    let name: String
    let installed: Bool
    let ready: Bool
    let status: String
    let detail: String
    let install_plan: InstallPlan?
}

struct DoctorSummary: Decodable {
    let total: Int
    let ready: Int
    let all_ready: Bool
    let missing_installs: [String]
    let needs_vps: Bool
}

struct DoctorReport: Decodable {
    let platform: String
    let host: String
    let summary: DoctorSummary
    let items: [DoctorItem]
}

struct InstallResult: Decodable {
    let ok: Bool
    let manual_required: Bool?
    let component: String?
    let url: String?
    let cmd: String?
    let message: String?
}

enum PetMood {
    case loading
    case happy
    case warn
    case alert
}

@MainActor
final class WardStore: ObservableObject {
    @Published var report: FleetReport?
    @Published var isRefreshing = false
    @Published var lastUpdatedText = "巡检结界中…"
    @Published var actionNotice: String?
    @Published var actionIsError = false
    @Published var isPinned = true {
        didSet { onPinChanged?(isPinned) }
    }
    @Published var isPetMode: Bool = (UserDefaults.standard.object(forKey: "wnk.ward.petMode") as? Bool) ?? true {
        didSet {
            UserDefaults.standard.set(isPetMode, forKey: "wnk.ward.petMode")
            onModeChanged?(isPetMode)
        }
    }
    @Published var isWindowVisible = true
    @Published var expandedHostID: String?
    @Published var selectedTab: Int = 0
    @Published var doctor: DoctorReport?
    @Published var isDoctorRefreshing = false
    @Published var installingComponent: String?
    @Published var guardedAppLabel: String?
    @Published var guardedAppCmd: [String] = []
    @Published var antifyInstalled = false

    // Interactive pet state
    @Published var isPetted = false
    @Published var petBubbleText: String?
    @Published var heartBurstCount = 0

    var onPinChanged: ((Bool) -> Void)?
    var onModeChanged: ((Bool) -> Void)?
    var onSummaryChanged: ((FleetSummary?, String) -> Void)?

    private let visibleInterval: TimeInterval = 30.0
    private let hiddenInterval: TimeInterval = 120.0
    private let staleThreshold: TimeInterval = 10.0
    private var timer: Timer?
    private var petResetWork: DispatchWorkItem?
    private var lastSuccessTime: Date?
    private var happyLineIndex = 0

    private let happyLines = [
        "结界稳稳哒～放心开工！",
        "摸摸头♡ 出口锁死零泄漏～",
        "本喵巡逻完毕，全线绿灯✨",
        "节点健康在线，继续加油喵～",
    ]

    var mood: PetMood {
        guard let s = report?.summary else { return .loading }
        if s.errors > 0 || s.ok < s.total { return .alert }
        if s.warnings > 0 { return .warn }
        return .happy
    }

    var compactBadgeText: String {
        guard let s = report?.summary else { return "巡检中…" }
        if s.errors > 0 { return "\(s.ok)/\(s.total) 告警!" }
        if s.warnings > 0 { return "\(s.ok)/\(s.total) 提醒" }
        let cc = report?.hosts.first?.expected_country ?? ""
        return cc.isEmpty ? "\(s.ok)/\(s.total) 全绿" : "\(s.ok)/\(s.total) \(cc)"
    }

    func petMascot() {
        petResetWork?.cancel()
        isPetted = true
        heartBurstCount += 1
        switch mood {
        case .happy:
            if let doc = doctor, !doc.summary.all_ready {
                petBubbleText = "还有 \(doc.summary.total - doc.summary.ready) 项环境未就绪，点下方胶囊切到「环境与安装」一键搞定喵～"
            } else {
                let line = happyLines[happyLineIndex % happyLines.count]
                happyLineIndex += 1
                petBubbleText = line
            }
        case .warn:
            petBubbleText = "有一点小提醒喵，点下面看看～"
        case .alert:
            petBubbleText = "喵呜！有阻断告警，快点展开修好！"
        case .loading:
            petBubbleText = "正在竖起耳朵听结界信号…"
        }
        let work = DispatchWorkItem { [weak self] in
            Task { @MainActor in
                self?.isPetted = false
                self?.petBubbleText = nil
            }
        }
        petResetWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 3.2, execute: work)
    }

    func start() {
        reloadLocalOptions()
        refresh()
        refreshDoctor()
        rescheduleTimer()
    }

    func stop() {
        timer?.invalidate()
        timer = nil
        petResetWork?.cancel()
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
                    self.lastUpdatedText = "巡检异常: \(errMsg ?? "输出不可读")"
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
        actionNotice = "正在校验防漏门禁后再启动 \(label)…"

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
                msg = failed ? (errStr.isEmpty ? "已由防漏门禁拦截" : errStr) : (outStr.isEmpty ? "已安全启动 \(label)" : outStr)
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
            actionNotice = "已打开 Antify（请确认顽固 App 走 HTTP 上游并开启 Kill Switch）"
        } else {
            actionIsError = true
            actionNotice = "未找到 /Applications/Antify.app"
        }
    }

    func refreshDoctor() {
        guard !isDoctorRefreshing else { return }
        guard let repoDir = Self.resolveRepoDir() else { return }
        let scriptPath = (repoDir as NSString).appendingPathComponent("bin/wnk-env.py")
        guard FileManager.default.isReadableFile(atPath: scriptPath) else { return }
        let cfgPath = Self.resolveConfigPath()
        isDoctorRefreshing = true

        DispatchQueue.global(qos: .utility).async { [weak self] in
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
            proc.arguments = ["-B", scriptPath, "doctor", "--config", cfgPath]
            let outPipe = Pipe()
            let errPipe = Pipe()
            proc.standardOutput = outPipe
            proc.standardError = errPipe
            proc.standardInput = FileHandle.nullDevice

            var outData = Data()
            do {
                try proc.run()
                outData = outPipe.fileHandleForReading.readDataToEndOfFile()
                _ = errPipe.fileHandleForReading.readDataToEndOfFile()
                proc.waitUntilExit()
            } catch {
                // ignore and keep previous doctor state
            }

            let decoded = try? JSONDecoder().decode(DoctorReport.self, from: outData)
            DispatchQueue.main.async { [weak self] in
                guard let self else { return }
                self.isDoctorRefreshing = false
                if let decoded {
                    self.doctor = decoded
                }
            }
        }
    }

    func installComponent(_ item: DoctorItem) {
        guard installingComponent == nil else { return }
        guard let plan = item.install_plan else { return }
        if !plan.auto_supported {
            if !plan.cmd_display.isEmpty {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(plan.cmd_display, forType: .string)
            }
            if !plan.url.isEmpty, let url = URL(string: plan.url) {
                NSWorkspace.shared.open(url)
                actionIsError = false
                actionNotice = "已打开 \(item.name) 官方下载页，并复制命令到剪贴板"
            } else {
                actionIsError = false
                actionNotice = "已复制安装命令：\(plan.cmd_display)"
            }
            return
        }

        guard let repoDir = Self.resolveRepoDir() else { return }
        let scriptPath = (repoDir as NSString).appendingPathComponent("bin/wnk-env.py")
        let cfgPath = Self.resolveConfigPath()
        let comp = item.component
        let label = item.name
        installingComponent = comp
        actionIsError = false
        actionNotice = "正在通过官方源执行 \(label) 安装，请稍候…"

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
            proc.arguments = ["-B", scriptPath, "install", comp, "--config", cfgPath]
            let outPipe = Pipe()
            let errPipe = Pipe()
            proc.standardOutput = outPipe
            proc.standardError = errPipe
            proc.standardInput = FileHandle.nullDevice

            var outData = Data()
            var errMsg = ""
            do {
                try proc.run()
                outData = outPipe.fileHandleForReading.readDataToEndOfFile()
                let errData = errPipe.fileHandleForReading.readDataToEndOfFile()
                proc.waitUntilExit()
                errMsg = String(data: errData, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            } catch {
                errMsg = error.localizedDescription
            }

            let parsed = try? JSONDecoder().decode(InstallResult.self, from: outData)
            DispatchQueue.main.async { [weak self] in
                guard let self else { return }
                self.installingComponent = nil
                if let parsed {
                    self.actionIsError = !parsed.ok
                    self.actionNotice = parsed.message ?? (parsed.ok ? "\(label) 安装完成" : "\(label) 安装未完成")
                } else {
                    self.actionIsError = true
                    self.actionNotice = errMsg.isEmpty ? "\(label) 安装失败，请查看终端输出" : errMsg
                }
                self.refreshDoctor()
                self.refresh()
            }
        }
    }

    func openWebSetupWizard() {
        guard let repoDir = Self.resolveRepoDir() else { return }
        let uiScript = (repoDir as NSString).appendingPathComponent("bin/wnk-ui.py")
        guard FileManager.default.isReadableFile(atPath: uiScript) else {
            actionIsError = true
            actionNotice = "未找到 bin/wnk-ui.py"
            return
        }
        let cfgPath = Self.resolveConfigPath()
        DispatchQueue.global(qos: .userInitiated).async {
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
            proc.arguments = ["-B", uiScript, "--app", "--open-setup", "--config", cfgPath]
            proc.standardOutput = FileHandle.nullDevice
            proc.standardError = FileHandle.nullDevice
            proc.standardInput = FileHandle.nullDevice
            try? proc.run()
        }
        actionIsError = false
        actionNotice = "已打开本地配置向导（VPS 节点仅存本机 0600，不进 Git）"
    }
}

// MARK: - Cute Animated Chibi Cyber-Cat Spirit Mascot ("Kekkai-Neko")

struct WardMascotView: View {
    let mood: PetMood
    let isPetted: Bool
    let isRefreshing: Bool
    let isActive: Bool
    let size: CGFloat
    let onTap: () -> Void

    @State private var bobUp = false
    @State private var isBlinking = false
    @State private var tailRight = false
    @State private var heartFloat = false

    private let blinkTimer = Timer.publish(every: 4.1, on: .main, in: .common).autoconnect()

    private var haloColor: Color {
        switch mood {
        case .happy: return Color(red: 0.16, green: 0.80, blue: 0.56)
        case .warn: return Color(red: 0.96, green: 0.62, blue: 0.12)
        case .alert: return Color(red: 0.95, green: 0.28, blue: 0.42)
        case .loading: return Color(red: 0.22, green: 0.74, blue: 0.97)
        }
    }

    private var sakuraColor: Color { Color(red: 0.96, green: 0.46, blue: 0.69) }
    private var cyanAccent: Color { Color(red: 0.22, green: 0.74, blue: 0.97) }
    private var furColor: Color { Color(red: 0.99, green: 0.97, blue: 0.95) }
    private var inkColor: Color { Color(red: 0.13, green: 0.18, blue: 0.29) }

    var body: some View {
        ZStack {
            // Soft outer guardian aura
            Circle()
                .fill(haloColor.opacity(mood == .alert ? 0.24 : 0.15))
                .frame(width: size * 0.96, height: size * 0.96)
                .scaleEffect(bobUp ? 1.04 : 0.96)

            // Dashed hex/ring guardian halo
            Circle()
                .stroke(
                    haloColor.opacity(0.75),
                    style: StrokeStyle(lineWidth: max(1.3, size * 0.022), dash: [size * 0.08, size * 0.05])
                )
                .frame(width: size * 0.90, height: size * 0.90)
                .rotationEffect(.degrees(isRefreshing ? 360 : (tailRight ? 12 : -12)))
                .animation(
                    isRefreshing
                        ? .linear(duration: 2.2).repeatForever(autoreverses: false)
                        : .easeInOut(duration: 2.8).repeatForever(autoreverses: true),
                    value: isRefreshing ? 1 : (tailRight ? 1 : 0)
                )

            // Vector chibi cyber-cat spirit
            Canvas { ctx, canvasSize in
                let w = canvasSize.width
                let h = canvasSize.height
                let s = min(w, h) / 100.0
                let ox = (w - 100 * s) / 2
                let oy = (h - 100 * s) / 2
                func pt(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: ox + x * s, y: oy + y * s) }
                func rect(_ x: CGFloat, _ y: CGFloat, _ rw: CGFloat, _ rh: CGFloat) -> CGRect {
                    CGRect(x: ox + x * s, y: oy + y * s, width: rw * s, height: rh * s)
                }

                // 1. Swaying cat tail
                var tail = Path()
                let tailTipX: CGFloat = tailRight ? 88 : 80
                let tailTipY: CGFloat = tailRight ? 54 : 60
                tail.move(to: pt(66, 77))
                tail.addQuadCurve(to: pt(tailTipX, tailTipY), control: pt(85, 76))
                ctx.stroke(tail, with: .color(furColor), style: StrokeStyle(lineWidth: 7 * s, lineCap: .round))
                ctx.stroke(tail, with: .color(inkColor.opacity(0.65)), style: StrokeStyle(lineWidth: 1.5 * s, lineCap: .round))

                // 2. Plump sitting body
                let bodyPath = Path(roundedRect: rect(31, 61, 38, 28), cornerRadius: 14 * s)
                ctx.fill(bodyPath, with: .color(furColor))
                ctx.stroke(bodyPath, with: .color(inkColor.opacity(0.75)), lineWidth: 1.8 * s)

                // 3. Cat ears (left & right)
                var leftEar = Path()
                leftEar.move(to: pt(26, 40))
                leftEar.addLine(to: pt(22, 16))
                leftEar.addLine(to: pt(43, 27))
                leftEar.closeSubpath()
                ctx.fill(leftEar, with: .color(furColor))
                ctx.stroke(leftEar, with: .color(inkColor.opacity(0.8)), style: StrokeStyle(lineWidth: 1.8 * s, lineJoin: .round))

                var leftInner = Path()
                leftInner.move(to: pt(27.5, 36))
                leftInner.addLine(to: pt(25.5, 22))
                leftInner.addLine(to: pt(38, 29))
                leftInner.closeSubpath()
                ctx.fill(leftInner, with: .color(sakuraColor.opacity(0.65)))

                var rightEar = Path()
                rightEar.move(to: pt(74, 40))
                rightEar.addLine(to: pt(78, 16))
                rightEar.addLine(to: pt(57, 27))
                rightEar.closeSubpath()
                ctx.fill(rightEar, with: .color(furColor))
                ctx.stroke(rightEar, with: .color(inkColor.opacity(0.8)), style: StrokeStyle(lineWidth: 1.8 * s, lineJoin: .round))

                var rightInner = Path()
                rightInner.move(to: pt(72.5, 36))
                rightInner.addLine(to: pt(74.5, 22))
                rightInner.addLine(to: pt(62, 29))
                rightInner.closeSubpath()
                ctx.fill(rightInner, with: .color(sakuraColor.opacity(0.65)))

                // 4. Chibi rounded head
                let headPath = Path(ellipseIn: rect(21, 24, 58, 46))
                ctx.fill(headPath, with: .color(furColor))
                ctx.stroke(headPath, with: .color(inkColor.opacity(0.82)), lineWidth: 1.9 * s)

                // Cyber hair-clip charm on left temple
                var clip1 = Path()
                clip1.move(to: pt(63, 28))
                clip1.addLine(to: pt(72, 26))
                clip1.addLine(to: pt(68, 33))
                clip1.closeSubpath()
                ctx.fill(clip1, with: .color(cyanAccent))

                // 5. Tactical cyan ribbon & sakura bell charm at neck
                let scarf = Path(roundedRect: rect(34, 64, 32, 7), cornerRadius: 3.5 * s)
                ctx.fill(scarf, with: .color(cyanAccent))
                let bell = Path(ellipseIn: rect(46, 67, 8, 8))
                ctx.fill(bell, with: .color(sakuraColor))
                ctx.stroke(bell, with: .color(.white.opacity(0.85)), lineWidth: 1 * s)

                // 6. Rosy cheek blush
                let blushAlpha: Double = isPetted ? 0.65 : 0.36
                ctx.fill(Path(ellipseIn: rect(27, 51, 9, 4.8)), with: .color(sakuraColor.opacity(blushAlpha)))
                ctx.fill(Path(ellipseIn: rect(64, 51, 9, 4.8)), with: .color(sakuraColor.opacity(blushAlpha)))

                // 7. Expressive anime eyes
                if isPetted || isBlinking {
                    // Happy smiling ^ ^ eyes
                    var le = Path()
                    le.move(to: pt(33, 47))
                    le.addQuadCurve(to: pt(43, 47), control: pt(38, 40.5))
                    ctx.stroke(le, with: .color(inkColor), style: StrokeStyle(lineWidth: 2.3 * s, lineCap: .round))

                    var re = Path()
                    re.move(to: pt(57, 47))
                    re.addQuadCurve(to: pt(67, 47), control: pt(62, 40.5))
                    ctx.stroke(re, with: .color(inkColor), style: StrokeStyle(lineWidth: 2.3 * s, lineCap: .round))
                } else if mood == .alert {
                    // Determined / worried > < alert eyes
                    var le = Path()
                    le.move(to: pt(33, 42))
                    le.addLine(to: pt(42, 46))
                    le.addLine(to: pt(33, 50))
                    ctx.stroke(le, with: .color(inkColor), style: StrokeStyle(lineWidth: 2.3 * s, lineCap: .round, lineJoin: .round))

                    var re = Path()
                    re.move(to: pt(67, 42))
                    re.addLine(to: pt(58, 46))
                    re.addLine(to: pt(67, 50))
                    ctx.stroke(re, with: .color(inkColor), style: StrokeStyle(lineWidth: 2.3 * s, lineCap: .round, lineJoin: .round))
                } else {
                    // Big glossy anime eyes with iris tint + double catchlight
                    for cx in [38.0, 62.0] {
                        ctx.fill(Path(ellipseIn: rect(cx - 4.4, 41.2, 8.8, 10.2)), with: .color(inkColor))
                        ctx.fill(Path(ellipseIn: rect(cx - 2.9, 46.2, 5.8, 4.2)), with: .color(haloColor.opacity(0.85)))
                        ctx.fill(Path(ellipseIn: rect(cx - 2.3, 42.3, 2.8, 2.8)), with: .color(.white))
                        ctx.fill(Path(ellipseIn: rect(cx + 0.9, 47.2, 1.5, 1.5)), with: .color(.white.opacity(0.9)))
                    }
                }

                // 8. Cute cat mouth (ω when happy/normal, small o when alert)
                if mood == .alert && !isPetted {
                    ctx.stroke(Path(ellipseIn: rect(47.2, 54, 5.6, 4.6)), with: .color(inkColor), lineWidth: 1.7 * s)
                } else {
                    var mouth = Path()
                    mouth.move(to: pt(44.5, 54.5))
                    mouth.addQuadCurve(to: pt(50, 54.5), control: pt(47.2, 58.2))
                    mouth.addQuadCurve(to: pt(55.5, 54.5), control: pt(52.8, 58.2))
                    ctx.stroke(mouth, with: .color(inkColor), style: StrokeStyle(lineWidth: 1.7 * s, lineCap: .round, lineJoin: .round))
                }

                // 9. Tiny paws tucked in front
                ctx.fill(Path(ellipseIn: rect(36, 78, 9, 6.5)), with: .color(furColor))
                ctx.stroke(Path(ellipseIn: rect(36, 78, 9, 6.5)), with: .color(inkColor.opacity(0.7)), lineWidth: 1.4 * s)
                ctx.fill(Path(ellipseIn: rect(55, 78, 9, 6.5)), with: .color(furColor))
                ctx.stroke(Path(ellipseIn: rect(55, 78, 9, 6.5)), with: .color(inkColor.opacity(0.7)), lineWidth: 1.4 * s)
            }
            .frame(width: size, height: size)
            .offset(y: bobUp ? -size * 0.04 : size * 0.03)

            // Floating hearts when petted
            if isPetted {
                Text("♡")
                    .font(.system(size: max(12, size * 0.2), weight: .bold))
                    .foregroundStyle(sakuraColor)
                    .offset(x: size * 0.28, y: heartFloat ? -size * 0.44 : -size * 0.18)
                    .opacity(heartFloat ? 0.0 : 1.0)
                    .animation(.easeOut(duration: 0.9), value: heartFloat)
                Text("✦")
                    .font(.system(size: max(10, size * 0.15), weight: .bold))
                    .foregroundStyle(haloColor)
                    .offset(x: -size * 0.3, y: heartFloat ? -size * 0.40 : -size * 0.14)
                    .opacity(heartFloat ? 0.0 : 0.95)
                    .animation(.easeOut(duration: 0.85), value: heartFloat)
            }

            // Alert exclamation badge
            if mood == .alert {
                ZStack {
                    Circle().fill(Color(red: 0.90, green: 0.16, blue: 0.30))
                    Text("!")
                        .font(.system(size: max(10, size * 0.17), weight: .heavy))
                        .foregroundStyle(.white)
                }
                .frame(width: max(16, size * 0.25), height: max(16, size * 0.25))
                .overlay(Circle().stroke(.white, lineWidth: 1.5))
                .offset(x: size * 0.33, y: -size * 0.33)
            }
        }
        .frame(width: size, height: size)
        .contentShape(Circle())
        .onTapGesture {
            onTap()
        }
        .onAppear {
            guard isActive else { return }
            withAnimation(.easeInOut(duration: 2.4).repeatForever(autoreverses: true)) {
                bobUp = true
            }
            withAnimation(.easeInOut(duration: 1.8).repeatForever(autoreverses: true)) {
                tailRight = true
            }
        }
        .onBoolChange(isPetted) { petted in
            if petted {
                heartFloat = false
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.03) {
                    heartFloat = true
                }
            }
        }
        .onReceive(blinkTimer) { _ in
            guard isActive && !isPetted && mood != .alert else { return }
            isBlinking = true
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.15) {
                isBlinking = false
            }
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

struct WardRootView: View {
    @ObservedObject var store: WardStore
    let onHide: () -> Void

    var body: some View {
        Group {
            if store.isPetMode {
                floatingPetView
            } else {
                expandedHUDView
            }
        }
    }

    // MARK: - Mode A: Compact Floating Desktop Pet

    private var floatingPetView: some View {
        VStack(spacing: 5) {
            if let bubble = store.petBubbleText {
                Text(bubble)
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(.primary)
                    .multilineTextAlignment(.center)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 5)
                    .background(
                        RoundedRectangle(cornerRadius: 10)
                            .fill(.ultraThinMaterial)
                            .shadow(color: .black.opacity(0.18), radius: 6, y: 2)
                    )
                    .overlay(RoundedRectangle(cornerRadius: 10).stroke(Color.primary.opacity(0.14), lineWidth: 0.75))
                    .transition(.opacity.combined(with: .scale(scale: 0.92)))
            } else {
                Spacer().frame(height: 24)
            }

            WardMascotView(
                mood: store.mood,
                isPetted: store.isPetted,
                isRefreshing: store.isRefreshing,
                isActive: store.isWindowVisible,
                size: 112,
                onTap: { store.petMascot() }
            )
            .help("点我摸头互动♡ · 点下方状态胶囊展开卡片")

            HStack(spacing: 6) {
                Button {
                    withAnimation(.spring(response: 0.28, dampingFraction: 0.85)) {
                        store.isPetMode = false
                    }
                } label: {
                    HStack(spacing: 5) {
                        Circle()
                            .fill(moodDotColor)
                            .frame(width: 7, height: 7)
                        Text(store.compactBadgeText)
                            .font(.system(size: 11, weight: .semibold, design: .monospaced))
                        Image(systemName: "chevron.up.chevron.down")
                            .font(.system(size: 8.5, weight: .semibold))
                            .foregroundStyle(.secondary)
                    }
                    .padding(.horizontal, 10)
                    .padding(.vertical, 4.5)
                    .background(
                        Capsule()
                            .fill(.ultraThinMaterial)
                            .shadow(color: .black.opacity(0.22), radius: 5, y: 2)
                    )
                    .overlay(Capsule().stroke(moodDotColor.opacity(0.45), lineWidth: 1))
                }
                .buttonStyle(.plain)
                .help("展开四机状态卡片")

                Button {
                    store.refresh()
                } label: {
                    Image(systemName: "arrow.clockwise")
                        .font(.system(size: 10, weight: .semibold))
                        .frame(width: 23, height: 23)
                        .background(Circle().fill(.ultraThinMaterial))
                        .overlay(Circle().stroke(Color.primary.opacity(0.15), lineWidth: 0.75))
                }
                .buttonStyle(.plain)
                .disabled(store.isRefreshing)
                .help("立即刷新状态")
            }
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 6)
        .frame(width: 196, height: 214)
        .background(Color.clear)
    }

    private var moodDotColor: Color {
        switch store.mood {
        case .happy: return .green
        case .warn: return .orange
        case .alert: return .red
        case .loading: return .cyan
        }
    }

    // MARK: - Mode B: Expanded Frosted Tactical Card with Live Pet Header

    private var expandedHUDView: some View {
        ZStack {
            VisualEffectBackground()
                .clipShape(RoundedRectangle(cornerRadius: 15, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 15, style: .continuous)
                        .stroke(Color.primary.opacity(0.14), lineWidth: 0.9)
                )

            VStack(spacing: 9) {
                headerView

                tabSwitcherView

                if let bubble = store.petBubbleText {
                    HStack(spacing: 6) {
                        Text("🐾")
                            .font(.system(size: 11))
                        Text(bubble)
                            .font(.system(size: 11, weight: .medium))
                        Spacer()
                    }
                    .padding(.horizontal, 10)
                    .padding(.vertical, 5)
                    .background(RoundedRectangle(cornerRadius: 8).fill(Color.pink.opacity(0.12)))
                    .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.pink.opacity(0.28), lineWidth: 0.75))
                }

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
                        if store.selectedTab == 0 {
                            if let hosts = store.report?.hosts {
                                ForEach(hosts) { host in
                                    hostCard(host)
                                }
                            } else {
                                VStack(spacing: 8) {
                                    ProgressView().controlSize(.small)
                                    Text("正在并发巡检网络结界…")
                                        .font(.system(size: 12))
                                        .foregroundStyle(.secondary)
                                }
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 36)
                            }
                        } else {
                            setupTabView
                        }
                    }
                }

                footerView
            }
            .padding(.horizontal, 12)
            .padding(.top, 10)
            .padding(.bottom, 10)
        }
        .frame(width: 378, height: 500)
        .shadow(color: .black.opacity(0.28), radius: 14, y: 6)
    }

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

    private var headerView: some View {
        HStack(spacing: 9) {
            WardMascotView(
                mood: store.mood,
                isPetted: store.isPetted,
                isRefreshing: store.isRefreshing,
                isActive: store.isWindowVisible,
                size: 46,
                onTap: { store.petMascot() }
            )
            .help("摸摸结界喵♡")

            VStack(alignment: .leading, spacing: 2) {
                Text(headerTitle(store.report?.summary))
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

            Spacer(minLength: 4)

            Button {
                withAnimation(.spring(response: 0.28, dampingFraction: 0.85)) {
                    store.isPetMode = true
                }
            } label: {
                Image(systemName: "pawprint.fill")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(Color(red: 0.96, green: 0.46, blue: 0.69))
                    .frame(width: 24, height: 24)
                    .background(Circle().fill(Color.pink.opacity(0.14)))
            }
            .buttonStyle(.plain)
            .help("切回迷你桌面萌宠形态")

            Button {
                store.isPinned.toggle()
            } label: {
                Image(systemName: store.isPinned ? "pin.fill" : "pin.slash")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(store.isPinned ? Color.accentColor : Color.secondary)
                    .frame(width: 24, height: 24)
                    .background(Circle().fill(Color.primary.opacity(store.isPinned ? 0.10 : 0.05)))
            }
            .buttonStyle(.plain)
            .help(store.isPinned ? "已置顶（点击取消置顶）" : "置顶小窗")

            Button {
                store.refresh()
                store.refreshDoctor()
            } label: {
                Image(systemName: "arrow.clockwise")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(.primary)
                    .frame(width: 24, height: 24)
                    .background(Circle().fill(Color.primary.opacity(0.06)))
            }
            .buttonStyle(.plain)
            .disabled(store.isRefreshing)
            .help("立即刷新")

            Button(action: onHide) {
                Image(systemName: "minus")
                    .font(.system(size: 10.5, weight: .bold))
                    .foregroundStyle(.secondary)
                    .frame(width: 24, height: 24)
                    .background(Circle().fill(Color.primary.opacity(0.05)))
            }
            .buttonStyle(.plain)
            .help("收起到菜单栏（切 120s 省电后台轮询）")
        }
    }

    private var tabSwitcherView: some View {
        let ready = store.doctor?.summary.ready ?? 0
        let total = store.doctor?.summary.total ?? 6
        let allReady = store.doctor?.summary.all_ready ?? true
        return HStack(spacing: 6) {
            tabPill(title: "状态监控", badge: store.compactBadgeText, active: store.selectedTab == 0, dotColor: moodDotColor) {
                store.selectedTab = 0
            }
            tabPill(
                title: "环境与安装",
                badge: store.doctor == nil ? "检测中" : "\(ready)/\(total)",
                active: store.selectedTab == 1,
                dotColor: allReady ? .green : .orange
            ) {
                store.selectedTab = 1
                if store.doctor == nil { store.refreshDoctor() }
            }
        }
    }

    private func tabPill(title: String, badge: String, active: Bool, dotColor: Color, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 5) {
                Circle().fill(dotColor).frame(width: 6, height: 6)
                Text(title).font(.system(size: 11.5, weight: active ? .semibold : .medium))
                Text(badge)
                    .font(.system(size: 10, design: .monospaced))
                    .foregroundStyle(.secondary)
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 5.5)
            .padding(.horizontal, 8)
            .background(
                RoundedRectangle(cornerRadius: 8)
                    .fill(active ? Color.accentColor.opacity(0.18) : Color.primary.opacity(0.05))
            )
            .overlay(
                RoundedRectangle(cornerRadius: 8)
                    .stroke(active ? Color.accentColor.opacity(0.45) : Color.primary.opacity(0.08), lineWidth: 0.75)
            )
        }
        .buttonStyle(.plain)
    }

    private var setupTabView: some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack(spacing: 6) {
                VStack(alignment: .leading, spacing: 2) {
                    if let sum = store.doctor?.summary {
                        Text(sum.all_ready ? "本机环境已全部就绪 (\(sum.ready)/\(sum.total))" : "本机环境就绪 \(sum.ready)/\(sum.total)")
                            .font(.system(size: 12, weight: .semibold))
                    } else {
                        Text("正在检查本机组件与配置…")
                            .font(.system(size: 12, weight: .semibold))
                    }
                    Text("新机器首次配置可按项一键安装，VPS 仅存本机 0600")
                        .font(.system(size: 10))
                        .foregroundStyle(.secondary)
                }
                Spacer(minLength: 4)
                Button("填写 VPS") {
                    store.openWebSetupWizard()
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.mini)
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 8)
            .background(RoundedRectangle(cornerRadius: 10).fill(Color.primary.opacity(0.06)))

            if let items = store.doctor?.items {
                ForEach(items) { item in
                    doctorCard(item)
                }
            } else {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("正在扫描 Tailscale / mihomo / 路由器 / VPS 节点…")
                        .font(.system(size: 11))
                        .foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 24)
            }
        }
    }

    private func doctorCard(_ item: DoctorItem) -> some View {
        let dotCol: Color = item.status == "ready" ? .green : (item.status == "warn" ? .orange : (item.status == "optional" ? .secondary : .red))
        let isBusy = store.installingComponent == item.component
        return HStack(alignment: .center, spacing: 8) {
            Circle().fill(dotCol).frame(width: 7.5, height: 7.5)
            VStack(alignment: .leading, spacing: 2) {
                Text(item.name)
                    .font(.system(size: 11.5, weight: .semibold))
                Text(item.detail)
                    .font(.system(size: 10))
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
            }
            Spacer(minLength: 4)
            if item.id == "vps_nodes" {
                Button(item.ready ? "修改 VPS" : "填写 VPS") {
                    store.openWebSetupWizard()
                }
                .buttonStyle(.bordered)
                .controlSize(.mini)
            } else if item.id == "verify_gate" {
                Button("重新检测") {
                    store.refresh()
                    store.refreshDoctor()
                }
                .buttonStyle(.bordered)
                .controlSize(.mini)
            } else if item.ready {
                chip(text: "已就绪", color: .green)
            } else if let plan = item.install_plan {
                Button(isBusy ? "安装中…" : (plan.auto_supported ? "一键安装" : (plan.url.isEmpty ? "复制命令" : "官方下载"))) {
                    store.installComponent(item)
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.mini)
                .disabled(store.installingComponent != nil)
            } else {
                chip(text: item.status == "optional" ? "可选" : "待配置", color: dotCol)
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 7)
        .background(RoundedRectangle(cornerRadius: 10).fill(Color.primary.opacity(0.05)))
        .overlay(
            RoundedRectangle(cornerRadius: 10)
                .stroke(item.ready ? Color.primary.opacity(0.08) : dotCol.opacity(0.35), lineWidth: 0.75)
        )
    }

    private func headerTitle(_ s: FleetSummary?) -> String {
        guard let s else { return "workstation-net-kit" }
        if s.errors > 0 { return "结界警戒 · \(s.ok)/\(s.total)" }
        if s.warnings > 0 { return "\(s.ok)/\(s.total) · \(s.warnings) 提醒" }
        let cc = store.report?.hosts.first?.expected_country ?? ""
        return cc.isEmpty ? "结界全绿 · \(s.ok)/\(s.total)" : "结界全绿 · \(s.ok)/\(s.total) \(cc)"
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
                    Text(h.reachable ? "代理异常" : "离线")
                        .font(.system(size: 10.5, weight: .semibold))
                        .foregroundStyle(.red)
                }
            }

            HStack(spacing: 5) {
                chip(text: ":\(h.port) \(h.listening ? "UP" : "DOWN")", color: h.listening ? .green : .red)
                chip(text: h.fail_closed_groups ? "防漏锁死" : "回退风险", color: h.fail_closed_groups ? .green : .red)
                chip(text: routerChipLabel(h), color: routerColor(h.router_state))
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
                    Text("远控直连 \(h.remote_bypass_ok ? "✓" : "✗")")
                    Text("IPv6 \(h.ipv6_off ? "关" : "开")")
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

    private func routerChipLabel(_ h: FleetHost) -> String {
        if h.router_kind == "none" && h.router_state == "not-configured" {
            return "系统代理"
        }
        return "\(h.router_kind): \(h.router_state)"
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

            Button("退出") {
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
            btn.image = NSImage(systemSymbolName: "pawprint.fill", accessibilityDescription: "WardWidget")
            btn.title = " …"
            btn.imagePosition = .imageLeading
            btn.action = #selector(togglePanel)
            btn.target = self
        }

        let host = NSHostingView(rootView: WardRootView(store: store, onHide: { [weak self] in self?.hidePanel() }))
        host.wantsLayer = true
        host.layer?.backgroundColor = NSColor.clear.cgColor

        let initialSize = store.isPetMode ? NSSize(width: 196, height: 214) : NSSize(width: 378, height: 500)
        panel = NSPanel(
            contentRect: NSRect(origin: .zero, size: initialSize),
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        panel.isFloatingPanel = true
        panel.level = .floating
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.isMovableByWindowBackground = true
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        panel.isReleasedWhenClosed = false
        panel.delegate = self
        panel.contentView = host

        if let screen = NSScreen.main?.visibleFrame {
            let x = screen.maxX - initialSize.width - 18
            let y = store.isPetMode ? (screen.minY + 28) : (screen.maxY - initialSize.height - 22)
            panel.setFrameOrigin(NSPoint(x: x, y: y))
        }

        store.onPinChanged = { [weak self] pinned in
            self?.panel.level = pinned ? .floating : .normal
            self?.panel.isFloatingPanel = pinned
        }
        store.onModeChanged = { [weak self] petMode in
            self?.resizePanel(petMode: petMode)
        }
        store.onSummaryChanged = { [weak self] summary, country in
            guard let btn = self?.statusItem.button else { return }
            guard let s = summary else {
                btn.title = " …"
                return
            }
            let icon = (s.errors == 0 && s.ok == s.total) ? "pawprint.fill" : "exclamationmark.shield.fill"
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

    private func resizePanel(petMode: Bool) {
        let newSize = petMode ? NSSize(width: 196, height: 214) : NSSize(width: 378, height: 500)
        var frame = panel.frame
        let oldRight = frame.maxX
        let oldTop = frame.maxY
        frame.size = newSize
        frame.origin.x = max(12, oldRight - newSize.width)
        frame.origin.y = max(24, oldTop - newSize.height)
        if let screen = panel.screen?.visibleFrame ?? NSScreen.main?.visibleFrame {
            frame.origin.x = min(max(screen.minX + 12, frame.origin.x), screen.maxX - newSize.width - 12)
            frame.origin.y = min(max(screen.minY + 12, frame.origin.y), screen.maxY - newSize.height - 12)
        }
        panel.setFrame(frame, display: true, animate: true)
    }

    func applicationWillTerminate(_ notification: Notification) {
        store.stop()
    }

    @objc private func togglePanel() {
        if panel.isVisible {
            hidePanel()
        } else {
            panel.orderFrontRegardless()
            NSApp.activate(ignoringOtherApps: true)
            store.setWindowVisible(true)
        }
    }

    private func hidePanel() {
        panel.orderOut(nil)
        store.setWindowVisible(false)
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

private extension View {
    @ViewBuilder
    func onBoolChange(_ value: Bool, perform action: @escaping (Bool) -> Void) -> some View {
        if #available(macOS 14.0, *) {
            self.onChange(of: value) { _, newValue in
                action(newValue)
            }
        } else {
            self.onChange(of: value, perform: action)
        }
    }
}
