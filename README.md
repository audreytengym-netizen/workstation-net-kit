# workstation-net-kit

[中文说明 (README.zh-CN.md)](README.zh-CN.md) · [Pitfalls Handbook (中文实战避坑手册)](docs/PITFALLS.md) · [Architecture](docs/ARCHITECTURE.md) · [ProxyBridge & Antify](docs/PROXYBRIDGE_ANTIFY.md) · [VPS Split Guide](docs/VPS_SPLIT_GUIDE.md) · [Privacy Checklist](docs/PRIVACY_CHECKLIST.md)

**Independent, per-machine workstation networking & fail-closed split-proxy toolkit** for **macOS, Linux, and Windows** — built from real production pain points across Tailscale, VPS split routing (`mihomo`), per-app transparent proxying (**ProxyBridge** / **Antify**), remote-lockout prevention, and optional multi-machine SSH mesh.

- **Zero third-party dependencies** — pure Python 3 standard library + thin POSIX Bash / PowerShell entrypoints.
- **One machine at a time** — works completely standalone on a single laptop or workstation; opt into Layer 2 multi-machine SSH mesh only when you add a 2nd/3rd machine.
- **No global TUN** — avoids fighting Tailscale `utun`, LAN SMB/SSH, remote desktop tools, and third-party VPN interfaces.
- **Fail-closed by structure** — every major pitfall is encoded as an automated guard (`wnk verify --gate`) or a 60-second auto-rollback safety fuse (`wnk apply --fuse 60`).
- **AI Agent ready** — includes standard `SKILL.md` playbooks in `skills/` for Claude Code, Codex, Antigravity, Gemini CLI, and Cursor.
- **Privacy-first** — zero hardcoded IPs, keys, or accounts; ships with `wnk lint` (`githooks/pre-commit`) to block accidental secret/IP commits.

---

## Architecture at a Glance

```mermaid
flowchart LR
    subgraph APP["Single Machine (macOS / Linux / Windows)"]
        A1["Browsers / Terminals / CLIs<br/>System Proxy + Unconditional HTTP_PROXY"]
        A2["Stubborn Apps (ignore proxy)<br/>macOS: Antify Kill Switch<br/>Win/Linux: ProxyBridge eBPF/WinDivert"]
        A3["Direct Corridor<br/>LAN + Tailscale + SSH + Remote Desktop"]
        M["Local mihomo Core (NO Global TUN)<br/>127.0.0.1:7897 · mode: rule · redir-host"]
    end

    subgraph OUT["Clean Split Lanes + Anti-Leak"]
        L1["AI-EGRESS (Pinned Fixed IP)<br/>Same-IP multi-protocol failover · Zero DIRECT"]
        L2["MEDIA (High-Bandwidth VPS)<br/>General overseas traffic"]
        L3["Optional Clean / Residential Lane<br/>Chained via dialer-proxy"]
        DIR["DIRECT<br/>LAN / Tailscale / Remote Desktop / Domestic"]
        REJ["REJECT (Top Priority)<br/>UDP 443 (QUIC) + STUN 3478/5349/19302"]
    end

    A1 --> M
    A2 -->|"Force remote DNS, zero local leak"| M
    A3 --> DIR
    M --> L1
    M --> L2
    M --> L3
    M --> DIR
    M -.-> REJ
```

---

## Two Independent Layers

| Layer | Scope | Key Components | Required? |
|---|---|---|---|
| **Layer 1: Single-Machine Core** | One machine, fully self-contained | `wnk init`, `wnk render` (`mihomo` + `ProxyBridge` + `Antify` + fail-closed shell env), `wnk apply` (60s auto-rollback fuse + remote-desktop bypass read-back), `wnk verify --gate`, `wnk app-guard` | **Yes** |
| **Layer 2: Optional Multi-Machine Mesh** | Connect 2..N machines seamlessly | `wnk mesh init-key / apply / test` (LAN-first SSH with automatic Tailscale fallback, SSH-banner probe, 60s/20s anti-penalty cache, Windows `administrators_authorized_keys` SID ACL), optional `ntfy` template | **Optional** |

---

## Quick Start (One Machine at a Time)

### 1. Clone and bootstrap your OS (safe preview — does not touch live system proxy)

- **macOS (14+ Sonoma/Sequoia)**:
  ```bash
  git clone https://github.com/<your-account>/workstation-net-kit.git
  cd workstation-net-kit
  ./bootstrap/setup-macos.sh --name macbook --remote-desktop sunlogin
  ```
- **Linux (Ubuntu / Debian)**:
  ```bash
  git clone https://github.com/<your-account>/workstation-net-kit.git
  cd workstation-net-kit
  ./bootstrap/setup-linux.sh --name workstation-linux --remote-desktop sunlogin
  ```
- **Windows (10 / 11 PowerShell)**:
  ```powershell
  git clone https://github.com/<your-account>/workstation-net-kit.git
  cd workstation-net-kit
  .\bootstrap\setup-windows.ps1 -Name win-desktop -RemoteDesktop sunlogin
  ```

### 2. Fill your own VPS nodes locally (never committed)

```bash
cp templates/vps-nodes.example.yaml ~/.config/workstation-net-kit/vps-nodes.yaml
# Edit ~/.config/workstation-net-kit/vps-nodes.yaml with YOUR VPS IPs & credentials
wnk render \
  --config ~/.config/workstation-net-kit/machine.json \
  --nodes-file ~/.config/workstation-net-kit/vps-nodes.yaml \
  --out ~/.config/workstation-net-kit/rendered
```

### 3. Validate, lock config, and apply safely

> On Windows CMD/PowerShell, invoke `.\bin\wnk.cmd` instead of `wnk`.

```bash
# Test and lock mihomo config
mihomo -t -f ~/.config/workstation-net-kit/rendered/mihomo-config.yaml
# Deploy to your local mihomo path (~/.config/mihomo-split/config.yaml on macOS/Linux,
# C:\ProgramData\mihomo-split\config.yaml on Windows), start mihomo, then protect it against drift:
wnk lock-config ~/.config/mihomo-split/config.yaml

# macOS & Windows: preview and apply system-proxy & browser hygiene with automatic 60s rollback
# (On Linux, install `wnk chrome-policy` to both Chrome & Chromium managed policy dirs + source proxy-env.sh)
wnk plan
wnk apply --fuse 60
# -> Open a NEW terminal or SSH session and run the printed `confirm` command!
```

### 4. Verify with the deterministic gate

```bash
wnk verify --gate --pretty
# Include live Cloudflare egress country check + dead-port fail-closed test:
wnk verify --live --gate --pretty
```

### 5. (Optional) Add a 2nd / 3rd machine to your SSH mesh

```bash
cp templates/peers.example.conf ~/.config/workstation-net-kit/peers.conf
# Fill your static LAN IPs and Tailscale IPs, then run on each machine:
wnk mesh init-key --name macbook
wnk mesh apply --peers ~/.config/workstation-net-kit/peers.conf --self macbook
wnk mesh test  --peers ~/.config/workstation-net-kit/peers.conf --self macbook
```

---

## Hard-Won Pitfalls Encoded in This Repo

See [docs/PITFALLS.md](docs/PITFALLS.md) for the full 14-item handbook. Highlights encoded directly into scripts:

1. **Windows `ProxyBridgeSvc.exe` standby trap**: The Windows service is idle without a GUI attached (`PIPE_REJECT_REMOTE_CLIENTS`); headless boot protection requires a `SYSTEM` Scheduled Task running `ProxyBridge_CLI.exe --profile ...`.
2. **macOS `Tailscale.app` polling restart loop**: Repeatedly calling `/Applications/Tailscale.app/Contents/MacOS/Tailscale status` reloads the GUI app every cycle. `wnk verify` passively reads `WidgetStatusData.json` instead.
3. **Antify SOCKS5 `8.8.8.8:53` DNS split-brain**: SOCKS5 remote DNS arrives at `mihomo` as a raw IP and falls through to `MATCH`. Use `HTTP` upstream (preferred) and pin `IP-CIDR,8.8.8.8/32,<AI-EGRESS>,no-resolve`.
4. **Shell `nc -z` fail-open leak**: Wrapping `export HTTP_PROXY=...` in `if nc -z 127.0.0.1 7897` leaks your real IP during a 1-second proxy restart. Use unconditional exports + `unset ALL_PROXY`.
5. **`google.com` shadowing `stun.l.google.com,REJECT`**: Placing `google.com` above STUN blocks disables STUN filtering silently. `wnk verify` catches `google-stun-shadowed`.
6. **Chrome deprecated `WebRtcIPHandlingPolicy` key**: Modern Chrome ignores `WebRtcIPHandlingPolicy`; the real managed policy is `WebRtcIPHandling` + `WebRtcIPHandlingUrl` (deployed to BOTH `/etc/opt/chrome/policies/managed` and `/etc/chromium/policies/managed` on Linux).
7. **Remote lockout when editing proxy over SSH/remote desktop**: `wnk apply` verifies local port listening + reads back remote-desktop bypass domains + starts a detached rollback watcher before changing a single OS setting.
8. **OpenSSH 10 `PerSourcePenalties` & TUN fake TCP accept**: `wnk-ssh-reach.py` validates the `SSH-` server banner and caches results atomically (60s/20s).

---

## Using with AI Coding Agents (`skills/`)

Copy or symlink `skills/*` into your agent's skills directory (`~/.claude/skills`, `~/.codex/skills`, `~/.gemini/config/skills`, or `.agents/skills/`):

- `machine-net-setup` — Guided standalone setup for macOS / Linux / Windows.
- `machine-net-troubleshoot` — Step-by-step diagnosis for ProxyBridge, Antify, Tailscale, DNS, WebRTC, and SSH issues.
- `mesh-add-machine` — Optional Layer 2 onboarding for additional machines.

---

## License & Third-Party Notice

- This repository is licensed under the [MIT License](LICENSE).
- **ProxyBridge** (`InterceptSuite/ProxyBridge`) and **mihomo** (`MetaCubeX/mihomo`) are independent open-source projects installed separately by the user.
- **Antify** (`antifyapp.com`) is free closed-source macOS software; this repo ships configuration blueprints and checklists only and never bundles its binaries.
