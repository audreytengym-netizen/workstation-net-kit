<div align="center">

<img src="assets/banner.jpg" alt="workstation-net-kit multi-machine workstation desk" width="100%" />

# ✨ workstation-net-kit

**Tactical Per-Machine Network Ward · 异世界跨平台单机网络结界术式**

*One standalone machine at a time. Zero global TUN conflicts. Fail-closed by design. 60-second time-rewind rollback fuse.*

[![CI](https://github.com/wchange77/workstation-net-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/wchange77/workstation-net-kit/actions/workflows/ci.yml)
![Platforms](https://img.shields.io/badge/OS-macOS%20%7C%20Linux%20%7C%20Windows-38bdf8?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.9%2B%20Stdlib%20Only-a78bfa?style=flat-square)
![Zero Global TUN](https://img.shields.io/badge/Global%20TUN-Disabled%20by%20Design-f472b6?style=flat-square)
![Safety Fuse](https://img.shields.io/badge/Rollback%20Fuse-60s%20Auto%20Rewind-fbbf24?style=flat-square)
![License](https://img.shields.io/badge/License-MIT-34d399?style=flat-square)

[**🌸 简体中文指南 (README.zh-CN.md)**](README.zh-CN.md) · [**📖 19 Boss Pitfalls (中文避坑魔导书)**](docs/PITFALLS.md) · [**🗺️ Architecture**](docs/ARCHITECTURE.md) · [**🛡️ ProxyBridge & Antify**](docs/PROXYBRIDGE_ANTIFY.md) · [**🚀 VPS Split Guide**](docs/VPS_SPLIT_GUIDE.md) · [**🔒 Privacy Gate**](docs/PRIVACY_CHECKLIST.md)

</div>

---

> [!TIP]
> **Why does this spellbook exist?**
> Running **Tailscale + VPS (`mihomo`) + per-app proxies (`ProxyBridge` / `Antify`) + remote desktop + AI coding agents** across macOS, Linux, and Windows is full of silent traps: global TUN hijacking Tailscale, Windows `ProxyBridgeSvc` idling with zero active rules, macOS polling `Tailscale.app` triggering 15-second restart loops, `nc -z` shell guards leaking your real IP during a 1-second restart, and remote-lockout nightmares.
>
> `workstation-net-kit` turns every single one of those scars into **reusable per-machine automation, deterministic verification gates, and zero-dependency scripts** — with **zero personal data** baked in.

---

## 💠 The Four-Layer Network Ward (Architecture)

Each machine stands completely on its own — like an independent floating atelier with four defensive layers:

```mermaid
flowchart LR
    subgraph HOST["Standalone Workstation (macOS / Linux / Windows)"]
        A1["Standard Apps: Browsers, Terminal, CLIs"]
        A2["Stubborn Apps: ignore proxy (Antify / ProxyBridge)"]
        A3["Direct Corridor: LAN, Tailscale, SSH, Remote Desktop"]
        M["Local mihomo Core (127.0.0.1:7897, No Global TUN)"]
    end

    subgraph LANES["Split Egress Lanes + Anti-Leak Barrier"]
        L1["AI-EGRESS: Pinned Fixed IP (Same-IP Multi-Protocol, Zero DIRECT)"]
        L2["MEDIA: Secondary High-Bandwidth VPS"]
        L3["CLEAN-AI: Optional Chained Residential Exit"]
        DIR["DIRECT: Physical NIC (LAN / Tailscale / Remote Desktop / CN)"]
        REJ["REJECT (Top Priority): UDP 443 QUIC + STUN"]
    end

    A1 -->|"System Proxy + Unconditional HTTP_PROXY"| M
    A2 -->|"Per-App Escort + Remote DNS"| M
    A3 --> DIR
    M --> L1
    M --> L2
    M --> L3
    M --> DIR
    M -.-> REJ
```

---

## 🧩 Two Modular Layers (Plug In Only What You Need)

| Layer | Role in Your Party | Core Commands & Files | Required? |
|---|---|---|---|
| **Layer 1 · Single-Machine Ward** | Independent network & anti-leak stack for **1 machine** (VPS split routing, per-app ProxyBridge/Antify, 60s rollback fuse, deterministic gate, compact offline anime mini-widget, optional macOS menu-bar widget, stubborn-app launcher) | `wnk init`, `wnk render`, `wnk apply --fuse 60`, `wnk verify --gate`, `wnk widget --app`, `wnk app-guard` | **Core** |
| **Layer 2 · Optional Multi-Machine Mesh** | Connects **2..N machines** with LAN-first SSH + automatic Tailscale fallback, SSH-banner verification, 60s/20s anti-penalty cache, Windows admin-key ACL fix, optional `ntfy` template | `wnk mesh init-key / apply / test`, `wnk-ssh-reach.py`, `templates/peers.example.conf` | **Optional** |

---

## ⚡ Quick Start (One Machine at a Time)

> [!IMPORTANT]
> Every OS bootstrap script is **safe-preview by default** — it installs the CLI + privacy pre-commit hook, initializes your local `machine.json`, and renders preview configs without touching your live system proxy until you explicitly run `wnk apply`.

<details open>
<summary><b>🍎 macOS (14+ Sonoma / Sequoia · Antify Kill Switch + mihomo)</b></summary>

```bash
git clone https://github.com/wchange77/workstation-net-kit.git
cd workstation-net-kit
./bootstrap/setup-macos.sh --name macbook --remote-desktop sunlogin
```

</details>

<details>
<summary><b>🐧 Linux (Ubuntu / Debian · ProxyBridge eBPF + Chrome Managed Policy)</b></summary>

```bash
git clone https://github.com/wchange77/workstation-net-kit.git
cd workstation-net-kit
./bootstrap/setup-linux.sh --name workstation-linux --remote-desktop sunlogin
```

</details>

<details>
<summary><b>🪟 Windows (10 / 11 PowerShell · ProxyBridge_CLI SYSTEM Task + WinINet Guard)</b></summary>

```powershell
git clone https://github.com/wchange77/workstation-net-kit.git
cd workstation-net-kit
.\bootstrap\setup-windows.ps1 -Name win-desktop -RemoteDesktop sunlogin
# Use .\bin\wnk.cmd in CMD / PowerShell for all wnk subcommands
```

</details>

### Step 2 · Supply Your Own VPS Nodes Locally (Never Committed)

```bash
cp templates/vps-nodes.example.yaml ~/.config/workstation-net-kit/vps-nodes.yaml
# Edit ~/.config/workstation-net-kit/vps-nodes.yaml with YOUR VPS endpoints & credentials
# (Already have a hand-tuned mihomo config? Split it locally without touching git:)
#   wnk import-mihomo --from ~/.config/mihomo/config.yaml
wnk render \
  --config ~/.config/workstation-net-kit/machine.json \
  --nodes-file ~/.config/workstation-net-kit/vps-nodes.yaml \
  --out ~/.config/workstation-net-kit/rendered
```

### Step 3 · Validate, Lock Config, and Cast the 60s Rollback Fuse

```bash
# 1. Validate mihomo YAML, deploy to your config path, start mihomo, then lock against drift:
mihomo -t -f ~/.config/workstation-net-kit/rendered/mihomo-config.yaml
wnk lock-config ~/.config/mihomo-split/config.yaml

# 2. macOS & Windows: apply system proxy & browser hygiene with automatic 60-second rewind
#    (On Linux: install `wnk chrome-policy` into Chrome & Chromium policy dirs + source proxy-env.sh)
wnk plan
wnk apply --fuse 60
# -> Open a FRESH terminal or SSH session and run the printed `confirm` command!

# 3. Run the deterministic verification gate or pop open the compact offline mini-widget (single-instance):
wnk verify --gate --pretty
wnk verify --live --gate --pretty
wnk widget --app
```

### Step 4 · (Optional) Link a 2nd / 3rd Machine via Layer 2 Mesh

```bash
cp templates/peers.example.conf ~/.config/workstation-net-kit/peers.conf
wnk mesh init-key --name macbook
wnk mesh apply --peers ~/.config/workstation-net-kit/peers.conf --self macbook
wnk mesh test  --peers ~/.config/workstation-net-kit/peers.conf --self macbook
```

---

## 🖥️ Compact Anime Mini-Widget (`wnk widget`) & Native macOS Menu-Bar Widget

Need an at-a-glance status HUD without opening a sprawling webpage or spawning duplicate apps? Launch the compact floating **anime-tactical mini-widget** on `127.0.0.1:8788` (zero dependencies, 100% offline, **single-instance lock**, **30s visible / 120s hidden adaptive polling**, collapsible detail drawers, **Atelier Light / Night Terminal**, **ZH / EN**, and server-side secret redaction):

```bash
wnk widget --app     # opens a compact 420×660 frameless popup window (reuses existing instance!)
wnk widget --open    # or open in default browser; Windows: .\bin\wnk.cmd widget --app
```

**Optional native desktop pet & tray widgets** (single-instance guarded, animated chibi cyber-cat guardian mascot with pet-to-blush hearts, seamless **Floating Desktop Pet ↔ Status Card** toggle, 30s/120s adaptive polling, standalone 1-host or multi-machine `wnk fleet` view via `templates/fleet.example.json`):

```bash
# macOS (SwiftUI + AppKit menu-bar & floating desktop pet, optional wnk app-guard quick launch):
./widgets/macos/build-macos-widget.sh --out ~/Applications

# Windows 10/11 (built-in .NET WPF system-tray & floating desktop pet, zero SDK install):
.\widgets\windows\build-windows-widget.ps1 -RegisterStartup -Launch
```

<p align="center">
  <img src="assets/ui-preview.png" alt="workstation-net-kit compact anime mini-widget preview" width="460" />
</p>

---

## ⚔️ 19 Boss-Level Pitfalls Encoded as Structural Guards

Full breakdown of all **19 battle-tested pitfalls** lives in [**docs/PITFALLS.md**](docs/PITFALLS.md). Here are the biggest traps this toolkit eliminates automatically:

| # | Boss Pitfall | Structural Guard in `workstation-net-kit` |
|---|---|---|
| **01** | Windows `ProxyBridgeSvc.exe` shows `RUNNING` but loads **zero rules** without GUI | `-RegisterProxyBridgeTask` runs `ProxyBridge_CLI.exe` via `SYSTEM` task; `wnk verify` flags `standby-svc-only` |
| **02** | macOS polling `Tailscale.app/Contents/MacOS/Tailscale` causes a **15s restart loop** | `wnk verify` checks dual-stack kernel routes (`ifconfig` + `route -n get`) & passive `WidgetStatusData.json`, never calling `Tailscale.app` |
| **03** | Antify `SOCKS5` sends `8.8.8.8:53` as raw IP → **DNS leaks to secondary VPS** | Recommends `HTTP` upstream + places `IP-CIDR,8.8.8.8/32,<AI-EGRESS>,no-resolve` in Stage 3 (after protected AI domains) |
| **04** | Shell `if nc -z 127.0.0.1 7897` turns a 1s restart into a **Fail-Open IP leak** | Unconditional `HTTP_PROXY`/`HTTPS_PROXY` + `unset ALL_PROXY`; `wnk verify` scans `ZDOTDIR` + full zsh chain |
| **05** | `IP-CIDR` / `DOMAIN-KEYWORD` before protected AI domains breaks routing & triggers `no-resolve` bugs | Four-Stage Strict Rule Ordering in `wnk render`; `wnk verify` blocks `cidr-or-keyword-before-protected` & `google-stun-shadowed` |
| **06** | Multi-hop indirect `DIRECT`/`COMPATIBLE`/`PASS` fallback or `mode: direct` silently leaks traffic | Three-color DFS topology audit + `/configs` port-ownership & `mode: rule` gate in `wnk verify` & `wnk app-guard` |
| **07** | Chrome silently ignores deprecated `WebRtcIPHandlingPolicy` | Uses real `WebRtcIPHandling` + `WebRtcIPHandlingUrl` + `DnsOverHttpsMode: off` across Chrome & Chromium |
| **08** | Editing proxy over SSH / remote desktop locks you out permanently | `wnk apply` verifies port + reads back remote-desktop bypass + arms detached 60s rollback watcher |
| **09** | Duplicate HUD instances & aggressive background polling drain CPU / clutter the desktop | Cross-platform single-instance lock (`flock`/`msvcrt` + macOS `NSRunningApplication`) + 30s/120s adaptive polling |

---

## 🤖 Summon Your AI Familiar (`skills/`)

Drop `skills/*` into `~/.claude/skills`, `~/.codex/skills`, `~/.gemini/config/skills`, or `.agents/skills/` and let your AI coding agent handle each workstation safely:

| Skill | What It Automates |
|---|---|
| [`machine-net-setup`](skills/machine-net-setup/SKILL.md) | Step-by-step standalone setup on macOS / Linux / Windows with 60s fuse & verification gate |
| [`machine-net-troubleshoot`](skills/machine-net-troubleshoot/SKILL.md) | Fast diagnosis matrix for ProxyBridge, Antify, Tailscale, DNS, WebRTC, and SSH fallback |
| [`mesh-add-machine`](skills/mesh-add-machine/SKILL.md) | Optional Layer 2 onboarding for a 2nd / 3rd / Nth workstation |

---

## 🔒 Privacy & Third-Party Notice

> [!CAUTION]
> **Zero Personal Data Promise**: This repository ships with [`bin/wnk-privacy-lint.py`](bin/wnk-privacy-lint.py) and [`githooks/pre-commit`](githooks/pre-commit). Every commit is scanned automatically for real public IPs, Tailscale domains, SSH keys, personal home paths, and secrets.

- Licensed under the [MIT License](LICENSE).
- **ProxyBridge** (`InterceptSuite/ProxyBridge`) and **mihomo** (`MetaCubeX/mihomo`) are independent open-source tools installed separately by the user.
- **Antify** (`antifyapp.com`) is free closed-source macOS software; this repository ships configuration blueprints and checklists only and never bundles its binaries.
