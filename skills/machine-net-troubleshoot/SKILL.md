---
name: machine-net-troubleshoot
description: Diagnose and fix issues with mihomo split routing, ProxyBridge (Windows/Linux), Antify (macOS), Tailscale restarts or exit-node loops, DNS/WebRTC leaks, and SSH LAN/Tailscale fallback.
---

# machine-net-troubleshoot · Workstation Network Diagnostics

Use this skill when proxy traffic leaks, stubborn desktop apps time out, Tailscale keeps restarting on macOS, ProxyBridge rules seem ignored, or `wnk verify --gate` fails.

## Hard Rules
- Start **read-only**: run `wnk verify --pretty` first before touching any setting.
- **NEVER** poll `/Applications/Tailscale.app/Contents/MacOS/Tailscale` on macOS (it reloads the GUI app!). Use `wnk verify` which reads `WidgetStatusData.json` passively.
- **NEVER** add `DIRECT` to `AI-EGRESS` or `MEDIA` proxy groups to "make it work", and never disable firewall/TLS checks.
- Any OS proxy repair MUST use `wnk apply --fuse 60` + fresh-session `confirm`.

## Fast Symptom → Root Cause → Fix Matrix

1. **macOS Tailscale disconnects/restarts every ~15s**:
   - Check if any LaunchAgent, cron, or status widget calls `/Applications/Tailscale.app/Contents/MacOS/Tailscale status`.
   - Fix: Stop calling the GUI binary; read `~/Library/Group Containers/group.*.io.tailscale.shared/WidgetStatusData.json` passively.
2. **Windows ProxyBridge service is running, yet stubborn apps bypass proxy**:
   - Check `wnk verify --pretty` → `per_app_router.state == "standby-svc-only"`.
   - Root cause: `ProxyBridgeSvc.exe` stays idle without a GUI window (`PIPE_REJECT_REMOTE_CLIENTS`).
   - Fix: Run `ProxyBridge_CLI.exe --profile C:\ProgramData\ProxyBridge\safe-failclosed.pbprofile` via the `ONSTART` `SYSTEM` Scheduled Task (`ProxyBridge-FailClosed`).
3. **Linux ProxyBridge logs `Start at Boot is off: waiting for a window` or fails eBPF**:
   - Check `uname -r` (≥ 5.11), `/sys/kernel/btf/vmlinux`, and `stat -fc %T /sys/fs/cgroup` (`cgroup2fs`); note WSL1/WSL2 is unsupported.
   - Fix: Pass `--profile <path.pbprofile>` explicitly for headless operation.
4. **macOS Antify routes TCP via primary VPS, but DNS leaks to secondary VPS**:
   - Root cause: Antify upstream set to `SOCKS5` sends `8.8.8.8:53` as a raw IP packet into `mihomo`, missing domain rules and hitting `MATCH`.
   - Fix: Switch Antify upstream to `HTTP 127.0.0.1:7897` AND keep `IP-CIDR,8.8.8.8/32,<AI-EGRESS>,no-resolve` above `MATCH`.
5. **`wnk verify` flags `google-stun-shadowed` or `google-rules-unpinned`**:
   - Ensure `AND,((NETWORK,UDP),(DST-PORT,443)),REJECT` and `DOMAIN-SUFFIX,stun.l.google.com,REJECT` appear **above** `DOMAIN-SUFFIX,google.com`, and all 4 Google roots (`google.com`, `googleapis.com`, `gstatic.com`, `googleusercontent.com`) sit above `GEOSITE`/`GEOIP`/`MATCH`.
6. **`wnk verify` flags `shell-proxy-fail-open`**:
   - Remove `if nc -z 127.0.0.1 7897` guards in shell rc files; replace with unconditional `HTTP_PROXY`/`HTTPS_PROXY` + `unset ALL_PROXY all_proxy` (`wnk render --target shell-env`).
7. **`wnk verify` flags `browser-webrtc-invalid-key` or `browser-webrtc-unprotected`**:
   - Replace deprecated `WebRtcIPHandlingPolicy` with real `WebRtcIPHandling` + `WebRtcIPHandlingUrl` + `DnsOverHttpsMode: off` via `wnk chrome-policy` and deploy to **both** Chrome and Chromium managed policy directories on Linux.
8. **Windows `curl.exe` fails with `CRYPT_E_REVOCATION_OFFLINE (0x80092013)` through local proxy**:
   - Add `--ssl-no-revoke` to Windows `curl.exe`, or download on a POSIX host, verify SHA-256, and transfer over LAN.
9. **Previous `wnk apply` crashed or timed out**:
   - Run `wnk recover-if-expired` (or `wnk rollback`) to cleanly restore `snapshot.json` before attempting another `wnk apply`.
