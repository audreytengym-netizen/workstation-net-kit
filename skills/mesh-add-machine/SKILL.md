---
name: mesh-add-machine
description: Optional Layer 2 onboarding to connect a 2nd, 3rd, or Nth machine into a LAN-first, Tailscale-auto-fallback SSH mesh without clobbering existing ~/.ssh/config entries.
---

# mesh-add-machine · Optional Layer 2 Multi-Machine Onboarding

Use this skill ONLY when the user wants 2 or more independently configured machines to SSH seamlessly to each other (fast LAN at home/office, automatic Tailscale fallback away from home).

## Hard Rules
- **NEVER** commit private keys (`id_ed25519`), `peers.conf`, or real LAN/Tailscale IPs into any public repository.
- **NEVER** hand-edit outside `# workstation-net-kit begin ... end` in `~/.ssh/config`, and never disable host firewall or enable SSH password auth.
- Complete single-machine `machine-net-setup` and pass `wnk verify --gate` on the new machine before joining the mesh.

## Steps
1. **Prepare SSH on the new machine**:
   - Linux: `sudo apt install -y openssh-server`
   - macOS: System Settings → General → Sharing → Remote Login ON
   - Windows: Install OpenSSH Server Optional Feature, set `sshd` to Automatic startup.
   - Recommended: bind a static DHCP lease on your router for the wired interface so LAN IPs stay stable.
2. **Generate an ed25519 keypair (idempotent)**:
   ```bash
   wnk mesh init-key --name <machine-name>
   ```
3. **Update each machine's local `~/.config/workstation-net-kit/peers.conf`** (outside git; see `templates/peers.example.conf`):
   ```
   <machine-name>  <lan_ip>  <ssh_user>  ts=<tailscale_ip>
   ```
   Add `shell=cmd` for Windows machines whose `sshd` default shell is `cmd.exe`.
4. **Apply the managed SSH block and sync public keys** on each machine:
   ```bash
   wnk mesh apply \
     --peers ~/.config/workstation-net-kit/peers.conf \
     --self <this-machine-name> \
     --keys-dir ~/.config/workstation-net-kit/keys
   ```
   - `wnk mesh apply` automatically inserts `Match originalhost <peer> exec "... wnk-ssh-reach.py <lan_ip> 22"` with Tailscale fallback, PLUS `Host <self> → 127.0.0.1` so stale `/etc/hosts` entries after subnet migrations never break local SSH.
   - **Windows Administrator note**: OpenSSH ignores `~/.ssh/authorized_keys` for Administrators and reads `C:\ProgramData\ssh\administrators_authorized_keys` instead. Run `wnk mesh apply` once from an Administrator shell so it syncs `administrators_authorized_keys` and applies language-independent SID ACLs (`*S-1-5-32-544:F`, `*S-1-5-18:F`).
5. **Verify reachability**:
   ```bash
   wnk mesh test --peers ~/.config/workstation-net-kit/peers.conf --self <this-machine-name>
   ```
   Verify each peer prints `[PASS] <name> via LAN` on home/office LAN and automatically falls back to `via Tailscale` when off-LAN. After switching networks, run `wnk mesh clear-cache` if you want immediate re-probing instead of waiting up to 60s.
