# Architecture

`workstation-net-kit` is intentionally split into **two independent layers** so a single workstation works cleanly out of the box with zero cluster assumptions, while adding a 2nd, 3rd, or Nth machine requires only dropping in a peer list.

---

## 1. Layer 1 — Single-Machine Standalone Core

Every machine owns one local config file: `~/.config/workstation-net-kit/machine.json` (gitignored, mode `0600`).

### Traffic Flow (No Global TUN)

```mermaid
flowchart LR
    subgraph APPS["Applications on One Machine"]
        A1["Standard Apps<br/>Chrome / Edge / Terminal / CLIs / Agents"]
        A2["Stubborn Apps<br/>Hardcoded CURLOPT_NOPROXY='*'"]
        A3["Always-Direct Services<br/>SSH / Tailscale / LAN SMB / Remote Desktop"]
    end

    subgraph ENTRY["Entry Layer (No Global TUN)"]
        SYS["System Proxy 127.0.0.1:7897<br/>+ Unconditional HTTP_PROXY/HTTPS_PROXY<br/>(unset ALL_PROXY)"]
        PERAPP["Per-App Transparent Proxy<br/>macOS: Antify (Kill Switch)<br/>Win/Linux: ProxyBridge"]
        BYP["Bypass / Direct<br/>NO_PROXY + OS Proxy Bypass + Top DIRECT Rules"]
    end

    subgraph CORE["Local mihomo Core (mode: rule, redir-host, ipv6: false)"]
        RULES["Rule Engine"]
        DOH["Remote DoH over #AI-EGRESS"]
        CNDNS["Domestic DNS 223.5.5.5 / 119.29.29.29"]
    end

    subgraph LANES["Outbound Lanes"]
        L_AI["AI-EGRESS (Pinned Fixed IP)<br/>Same-IP multi-protocol Fallback · Zero DIRECT"]
        L_MEDIA["MEDIA (Secondary High-Bandwidth VPS)"]
        L_CLEAN["Optional Clean / Residential Lane<br/>(dialer-proxy transit chain)"]
        L_DIR["DIRECT (Physical NIC)"]
        L_REJ["REJECT (UDP 443 QUIC + STUN)"]
    end

    A1 -->|"Overseas"| SYS --> RULES
    A1 -->|"LAN / Tailscale / Remote Desktop"| BYP --> L_DIR
    A2 -->|"127.0.0.1 OAuth Callback"| BYP
    A2 -->|"External TCP + Remote DNS"| PERAPP --> RULES
    A3 --> BYP

    RULES -->|"UDP 443 / STUN"| L_REJ
    RULES -->|"LAN / Tailscale / Remote Desktop / CN"| CNDNS --> L_DIR
    RULES -->|"OpenAI / Gemini / Google 4 roots"| DOH --> L_AI
    RULES -->|"Claude / Isolated AI"| DOH --> L_CLEAN
    RULES -->|"MATCH"| DOH --> L_MEDIA
```

---

## 2. Fail-Closed Guarantees (4 Failure Scenarios)

```mermaid
flowchart TD
    S1["1. Primary VPS protocol jitters (e.g. UDP Hysteria2 throttled)"] --> A1["Fallback switches to TCP VLESS-443 on the SAME server IP"]
    A1 --> R1["Result: Zero IP/country jump, zero drop"]

    S2["2. Entire Primary VPS goes down"] --> A2["AI-EGRESS has NO DIRECT fallback and DoH is pinned via #AI-EGRESS"]
    A2 --> R2["Result: Hard connection failure, zero domestic IP or DNS leak"]

    S3["3. Local mihomo restarts or stops"] --> A3["System proxy stays ON + unconditional HTTP_PROXY + Per-app router blocks"]
    A3 --> R3["Result: Overseas apps fail closed; LAN, Tailscale, and Remote Desktop stay alive"]

    S4["4. macOS Antify quits or machine reboots"] --> A4["macOS Content Filter Kill Switch + wnk app-guard preflight"]
    A4 --> R4["Result: Stubborn app remains network-blocked and refuses launch"]
```

---

## 3. Layer 2 — Optional Multi-Machine Mesh

Enabled per machine only when you set `mesh.enabled = true` and maintain a local `~/.config/workstation-net-kit/peers.conf`:

1. **Managed `~/.ssh/config` block**: `wnk mesh apply` edits only between `# workstation-net-kit begin` and `# workstation-net-kit end`, leaving user hosts untouched.
2. **LAN-first, Tailscale-automatic-fallback**:
   ```sshconfig
   Match originalhost workstation-linux exec "/usr/bin/python3 -I -S .../wnk-ssh-reach.py 192.168.50.10 22"
     HostName 192.168.50.10
   Host workstation-linux
     HostName 100.64.0.10
   ```
   - On LAN: `wnk-ssh-reach.py` completes an SSH-banner handshake (`SSH-`) in ~15 ms and caches success for 60 s → full 2.5 Gbps LAN throughput.
   - Away from home: probe fails (cached 20 s) → OpenSSH falls through seamlessly to the Tailscale IP (`100.64.x.x`).
3. **Self-loopback safeguard**: Writes `Host <self> → 127.0.0.1` so stale `/etc/hosts` entries after a LAN subnet migration never break local `ssh <self>`.

---

## 4. Safety & Trust Boundaries

| Boundary | Mechanism | Module |
|---|---|---|
| Mutating OS proxy settings | Port liveness check + bypass read-back + `tx.lock` + atomic `snapshot.json` + detached 60s rollback watcher + fresh-session `confirm` | [wnk-safe-apply.py](../bin/wnk-safe-apply.py) |
| Detecting silent config drift | Pure config parser + loopback-only `/proxies` check (no proxy, no redirects) + passive macOS Tailscale widget read | [wnk-verify.py](../bin/wnk-verify.py) |
| Launching stubborn apps | Refuses launch if proxy port, pinned egress, or per-app router is not active | [wnk-app-guard.py](../bin/wnk-app-guard.py) |
| Publishing to GitHub | Pre-commit hook + repo-wide scanner for public IPs, real `*.ts.net`, SSH keys, personal `/Users/` paths, secrets, and optional local deny-list | [wnk-privacy-lint.py](../bin/wnk-privacy-lint.py) |
