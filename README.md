<div align="center">

<img src="assets/banner.jpg" alt="workstation-net-kit workstation desk" width="100%" />

# workstation-net-kit

**Standalone per-machine split proxy, anti-leak gate, and desktop pet widget for macOS, Linux, and Windows.**

[![CI](https://github.com/wchange77/workstation-net-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/wchange77/workstation-net-kit/actions/workflows/ci.yml)
![OS](https://img.shields.io/badge/OS-macOS%20%7C%20Linux%20%7C%20Windows-38bdf8?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.9%2B%20stdlib%20only-a78bfa?style=flat-square)
![Global TUN](https://img.shields.io/badge/Global%20TUN-Off-f472b6?style=flat-square)
![License](https://img.shields.io/badge/License-MIT-34d399?style=flat-square)

[简体中文 (README.zh-CN.md)](README.zh-CN.md) · [19 Pitfalls](docs/PITFALLS.md) · [Architecture](docs/ARCHITECTURE.md) · [ProxyBridge & Antify](docs/PROXYBRIDGE_ANTIFY.md) · [VPS Split Guide](docs/VPS_SPLIT_GUIDE.md) · [Privacy Checklist](docs/PRIVACY_CHECKLIST.md)

</div>

---

## What It Does

Sets up one workstation at a time with **Tailscale + local `mihomo` + per-app proxy (`Antify` / `ProxyBridge`) + remote desktop** without enabling global TUN:

- **No global TUN**: LAN, Tailscale, SSH, and remote desktop stay on the physical NIC.
- **Fail-closed split egress**: `mihomo` runs on `127.0.0.1:7897` (`mode: rule`, `ipv6: false`), pins AI/OAuth traffic to a fixed VPS group with no `DIRECT` fallback, blocks UDP 443 (QUIC) and STUN at the top, and puts all `IP-CIDR` rules after protected domains.
- **Per-app proxy for stubborn apps**: Antify (macOS 14+, `HTTP` upstream + Kill Switch) or ProxyBridge (Windows `SYSTEM` task / Linux eBPF).
- **60-second rollback fuse**: `wnk apply --fuse 60` backs up OS proxy settings, verifies port liveness and remote-desktop bypass read-back, and auto-reverts in 60 seconds unless confirmed from a new terminal or SSH session.
- **Desktop pet & setup widgets**: Native macOS (`SwiftUI`), Windows (`WPF`), and Linux (`GTK3 + Cairo`) single-instance floating cat-spirit widgets plus an offline web widget (`wnk widget --app`). Every widget includes an **Environment & Setup** tab that checks `Tailscale` / `mihomo` / `Antify` / `ProxyBridge` / local VPS nodes and runs official one-click installs on brand-new machines.
- **Private data stays local**: Your VPS nodes, secrets, custom rules, and peer IPs live only under `~/.config/workstation-net-kit/` (`0600`) and are never committed.

```mermaid
flowchart LR
    subgraph HOST["Single Workstation (macOS / Linux / Windows)"]
        A1["Browsers, Terminal, CLIs"]
        A2["Stubborn Apps (Antify / ProxyBridge)"]
        A3["LAN, Tailscale, SSH, Remote Desktop"]
        M["Local mihomo (127.0.0.1:7897, tun: false)"]
    end

    subgraph EGRESS["Egress Lanes"]
        L1["AI-EGRESS (Pinned VPS, no DIRECT)"]
        L2["MEDIA (Secondary VPS)"]
        L3["CLEAN-AI (Optional residential exit)"]
        DIR["DIRECT (Physical NIC)"]
        REJ["REJECT (UDP 443 QUIC + STUN)"]
    end

    A1 -->|"System Proxy + HTTP_PROXY"| M
    A2 -->|"Per-App HTTP + Remote DNS"| M
    A3 --> DIR
    M --> L1
    M --> L2
    M --> L3
    M --> DIR
    M -.-> REJ
```

---

## How to Set Up (Step by Step)

### Step 1. Clone, check dependencies, and initialize one machine

On a fresh machine, run `wnk doctor` (or open the widget's **Environment & Setup** tab) to see which components are missing (`Tailscale`, `mihomo`, `Antify` / `ProxyBridge`) and install them from official sources with `wnk install <component>`. Bootstrap scripts only create `~/.config/workstation-net-kit/machine.json`, install the CLI/pre-commit hook, and render preview files — they do **not** change your live network settings.

**macOS (14+)**
```bash
git clone https://github.com/wchange77/workstation-net-kit.git
cd workstation-net-kit
./bootstrap/setup-macos.sh --name macbook --remote-desktop sunlogin
wnk doctor --pretty
# Optional one-click official installs on a clean Mac:
wnk install tailscale && wnk install mihomo && wnk install antify
```

**Linux (Ubuntu / Debian)**
```bash
git clone https://github.com/wchange77/workstation-net-kit.git
cd workstation-net-kit
./bootstrap/setup-linux.sh --name linux-box --remote-desktop sunlogin
wnk doctor --pretty
```

**Windows (10 / 11 PowerShell)**
```powershell
git clone https://github.com/wchange77/workstation-net-kit.git
cd workstation-net-kit
.\bootstrap\setup-windows.ps1 -Name win-pc -RemoteDesktop sunlogin
# Run subcommands with .\bin\wnk.cmd
.\bin\wnk.cmd doctor --pretty
.\bin\wnk.cmd install tailscale
```

### Step 2. Add your local VPS nodes (or import an existing `mihomo` config)

- **Easiest (GUI form)**: run `wnk widget --app --open-setup` (or click **Fill VPS** inside any desktop pet's **Environment & Setup** tab). Your VPS address and password/UUID are written only to local `~/.config/workstation-net-kit/vps-nodes.yaml` (`0600`) and never committed.
- **Fresh CLI setup**: copy the example nodes file and fill in your own VPS endpoints locally:
  ```bash
  cp templates/vps-nodes.example.yaml ~/.config/workstation-net-kit/vps-nodes.yaml
  wnk render \
    --config ~/.config/workstation-net-kit/machine.json \
    --nodes-file ~/.config/workstation-net-kit/vps-nodes.yaml \
    --out ~/.config/workstation-net-kit/rendered
  ```
- **Migrating an existing `mihomo` `config.yaml`**: split your current file into local `vps-nodes.yaml` + `local-overlay.json` + `machine.json` without losing custom groups, DNS policy, sniffers, or listeners:
  ```bash
  wnk import-mihomo --from ~/.config/mihomo/config.yaml --name macbook --router antify
  wnk render --config ~/.config/workstation-net-kit/machine.json --out ~/.config/workstation-net-kit/rendered
  ```

### Step 3. Validate, lock config, and apply system proxy safely

```bash
# 1. Test the rendered mihomo config, deploy it, start mihomo, then lock the file against drift
mihomo -t -f ~/.config/workstation-net-kit/rendered/mihomo-config.yaml
wnk lock-config ~/.config/mihomo-split/config.yaml

# 2. Preview and apply OS proxy + browser WebRTC/DoH hygiene with a 60s auto-rollback fuse
#    (On Linux: install `wnk chrome-policy` to Chrome & Chromium managed policy dirs and source proxy-env.sh)
wnk plan
wnk apply --fuse 60
# Open a NEW terminal or SSH session and run the printed `confirm` command within 60 seconds.

# 3. Run offline and live egress verification gates
wnk verify --gate --pretty
wnk verify --live --gate --pretty
```

For stubborn desktop apps (e.g., apps ignoring `HTTP_PROXY`), launch them through the fail-closed wrapper:

```bash
wnk app-guard -- open -a Gemini
```

### Step 4. Install the desktop pet / status widget (optional)

All widgets enforce a **single-instance lock** (never spawn duplicates) and use **30s visible / 120s hidden** adaptive polling. Click the cat mascot to pet it, drag to move it, and click the bottom status pill to open the 2-tab card (**Monitor** + **Environment & Setup** with one-click installs and local VPS setup).

```bash
# macOS native menu-bar & floating desktop pet (SwiftUI + AppKit)
./widgets/macos/build-macos-widget.sh --out ~/Applications
open ~/Applications/WardWidget.app

# Linux native floating desktop pet (GTK3 + Cairo, zero pip deps on Ubuntu GNOME)
./widgets/linux/install-linux-widget.sh --autostart --launch

# Windows 10/11 native system-tray & floating desktop pet (built-in .NET WPF, zero SDK install)
.\widgets\windows\build-windows-widget.ps1 -RegisterStartup -Launch

# Cross-platform compact offline web widget (127.0.0.1:8788, zero external requests)
wnk widget --app
```

<p align="center">
  <img src="assets/ui-preview.png" alt="workstation-net-kit compact widget preview" width="420" />
</p>

### Step 5. Multi-machine monitoring & SSH mesh (optional)

- **Multi-machine status in one widget (`wnk fleet`)**: copy `templates/fleet.example.json` to `~/.config/workstation-net-kit/fleet.json` on any machine where you want all hosts shown together, and list your SSH host aliases. `wnk fleet --gate` and all 3 native widgets (macOS / Linux / Windows) will automatically probe every listed machine in parallel.
- **LAN-first / Tailscale-fallback SSH (`wnk mesh`)**: if you do not already manage `~/.ssh/config` with another tool, copy `templates/peers.example.conf` to `~/.config/workstation-net-kit/peers.conf` and run:
  ```bash
  wnk mesh init-key --name macbook
  wnk mesh apply --peers ~/.config/workstation-net-kit/peers.conf --self macbook
  wnk mesh test  --peers ~/.config/workstation-net-kit/peers.conf --self macbook
  ```

---

## Pitfalls Prevented by Default

All 19 documented issues and fixes are in [docs/PITFALLS.md](docs/PITFALLS.md). Key checks enforced in code:

| Issue | Guard in `workstation-net-kit` |
|---|---|
| Windows `ProxyBridgeSvc.exe` stays running with 0 rules without GUI | `-RegisterProxyBridgeTask` runs `ProxyBridge_CLI.exe` under `SYSTEM`; `wnk verify` flags `standby-svc-only` |
| macOS polling `Tailscale.app` triggers 15s restart loops | `wnk verify` reads dual-stack kernel routes (`ifconfig` + `route -n get`) and passive `WidgetStatusData.json`; never invokes `Tailscale.app` |
| Antify `SOCKS5` leaks `8.8.8.8:53` DNS to secondary VPS | Recommends `HTTP` upstream and places `IP-CIDR,8.8.8.8/32` in Stage 3 |
| Shell `if nc -z 127.0.0.1 7897` leaks direct IP during restarts | Unconditional `HTTP_PROXY`/`HTTPS_PROXY` + `unset ALL_PROXY`; `wnk verify` scans `ZDOTDIR` and shell rc chain |
| `IP-CIDR` / `DOMAIN-KEYWORD` before protected domains or STUN shadowing | Strict 4-stage rule ordering in `wnk render`; `wnk verify` blocks `cidr-or-keyword-before-protected` and `google-stun-shadowed` |
| Multi-hop indirect `DIRECT`/`COMPATIBLE`/`PASS` fallback or `mode: direct` | 3-color DFS topology audit + runtime `/configs` mode and port-owner check |
| Deprecated Chrome `WebRtcIPHandlingPolicy` silently ignored | Uses `WebRtcIPHandling` + `WebRtcIPHandlingUrl` + `DnsOverHttpsMode: off` across Chrome & Chromium |
| Remote SSH lockout while editing proxy settings | Port check + remote-desktop bypass read-back + detached 60s rollback watcher |
| Duplicate status apps and excessive background polling | Cross-platform single-instance locks (`flock`/`msvcrt`/`NSRunningApplication`/`Mutex`) + 30s/120s adaptive polling |

---

## AI Agent Skills (`skills/`)

Copy `skills/*` to `~/.claude/skills`, `~/.codex/skills`, `~/.gemini/config/skills`, or `.agents/skills/` if you want an AI coding agent to run setup or diagnostics for you:

- [`skills/machine-net-setup`](skills/machine-net-setup/SKILL.md): standalone setup on macOS, Linux, or Windows
- [`skills/machine-net-troubleshoot`](skills/machine-net-troubleshoot/SKILL.md): diagnostic checklist for ProxyBridge, Antify, Tailscale, DNS, WebRTC, and SSH
- [`skills/mesh-add-machine`](skills/mesh-add-machine/SKILL.md): add a 2nd/Nth machine to the optional SSH mesh

---

## Privacy & License

- Pre-commit privacy check ([`bin/wnk-privacy-lint.py`](bin/wnk-privacy-lint.py) + [`githooks/pre-commit`](githooks/pre-commit)) blocks commits containing real public IPs, Tailscale domains, SSH keys, personal paths, or secrets.
- Code and documentation are MIT licensed ([LICENSE](LICENSE)).
- `mihomo` and `ProxyBridge` are third-party open-source tools installed separately; `Antify` is free closed-source macOS software (this repo only ships configuration templates and never bundles its binaries).
