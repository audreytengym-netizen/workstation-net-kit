---
name: machine-net-setup
description: Set up a single standalone macOS, Linux, or Windows workstation with fail-closed split proxy (mihomo, no global TUN), per-app transparent proxy (Antify on macOS / ProxyBridge on Win & Linux), Tailscale coexistence, 60s rollback-fuse safe-apply, and deterministic verification gate.
---

# machine-net-setup · Single-Machine Network & Proxy Setup

Use this skill when setting up **one independent workstation** (macOS, Linux, or Windows) with `workstation-net-kit`. Works standalone without requiring any other machine.

## Hard Rules
- **NEVER** read, print, copy, or commit user proxy passwords, VPS IPs, controller secrets, SSH private keys, or OAuth tokens.
- **NEVER** enable global TUN in `mihomo` (`tun.enable: false`) or stack a Tailscale Exit Node on top of a local split proxy (`tailscale.forbid_exit_node: true`).
- **NEVER** modify OS system proxy directly without going through `wnk apply --fuse 60` (which enforces port liveness, remote-desktop bypass read-back, atomic snapshot, and 60s auto-rollback).
- **NEVER** wrap shell `HTTP_PROXY`/`HTTPS_PROXY` exports in `if nc -z ...` (that causes Fail-Open leaks).

## Steps
1. **Detect OS and run the safe preview bootstrap** (writes only local config + rendered previews; touches zero live network settings):
   - macOS: `./bootstrap/setup-macos.sh --name <machine-name> --remote-desktop <sunlogin|todesk|rustdesk|none>`
   - Linux: `./bootstrap/setup-linux.sh --name <machine-name> --remote-desktop <sunlogin|todesk|rustdesk|none>`
   - Windows (PowerShell): `.\bootstrap\setup-windows.ps1 -Name <machine-name> -RemoteDesktop <sunlogin|todesk|rustdesk|none>`
2. **Have the user place their own VPS nodes** in `~/.config/workstation-net-kit/vps-nodes.yaml` (copied from `templates/vps-nodes.example.yaml`, outside git). Never ask them to paste secrets into git-tracked files.
3. **Render configs**:
   ```bash
   wnk render \
     --config ~/.config/workstation-net-kit/machine.json \
     --nodes-file ~/.config/workstation-net-kit/vps-nodes.yaml \
     --out ~/.config/workstation-net-kit/rendered
   ```
4. **Validate, deploy, and lock `mihomo`**:
   - Run `mihomo -t -f ~/.config/workstation-net-kit/rendered/mihomo-config.yaml`.
   - Copy to the machine's `config_path`, start the `mihomo` service, then run `wnk lock-config <config_path>`.
5. **Configure unconditional fail-closed shell env**:
   - Apply the rendered `proxy-env.sh` / `proxy-env.ps1` (unconditional `HTTP_PROXY`/`HTTPS_PROXY`, `unset ALL_PROXY`, complete `NO_PROXY`).
6. **Apply OS system proxy & browser hygiene**:
   - **macOS & Windows** (with 60s rollback fuse; on Windows use `.\bin\wnk.cmd` in CMD/PowerShell):
     - Run `wnk plan` and review actions.
     - Run `wnk apply --fuse 60`.
     - Open a **fresh terminal or fresh SSH connection** and execute the printed `confirm` command within 60 seconds.
   - **Linux**: install `wnk chrome-policy` JSON into **both** `/etc/opt/chrome/policies/managed/` and `/etc/chromium/policies/managed/` and apply `proxy-env.sh` to shell rc / `/etc/environment`.
7. **Configure per-app transparent proxy (stubborn apps only)**:
   - **macOS (14+)**: Install Antify (`brew tap cyberlesterr/antify && brew trust --cask cyberlesterr/antify/antify && brew install --cask antify`), approve Network Extension in System Settings, set `defaultMode: direct`, upstream `HTTP 127.0.0.1:<port>`, `killSwitch: true` for stubborn apps. Launch stubborn apps via `wnk app-guard -- open -a <App>`.
   - **Windows**: Run Administrator PowerShell `.\bootstrap\setup-windows.ps1 -RegisterProxyBridgeTask` so `ProxyBridge_CLI.exe` runs headless under `SYSTEM` (do not rely on idle `ProxyBridgeSvc`).
   - **Linux**: Verify Kernel ≥ 5.11 + `/sys/kernel/btf/vmlinux` + `cgroup2fs` (not WSL), then launch `sudo ProxyBridge --profile ~/.config/workstation-net-kit/rendered/safe-failclosed.pbprofile`.
8. **Run the deterministic verification gate (and optional compact single-instance widget)**:
   ```bash
   wnk verify --gate --pretty
   wnk verify --live --gate --pretty
   wnk widget --app   # optional compact floating status widget (single-instance, 30s/120s adaptive polling)
   ```
   Report the exact pass/fail JSON summary and any remaining manual steps (e.g. macOS System Settings approval). Never launch duplicate status widget instances if the host already runs a dedicated network HUD.
