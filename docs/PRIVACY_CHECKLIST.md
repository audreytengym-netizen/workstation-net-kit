# Privacy & Open-Source Publishing Checklist

Before publishing or pushing any commit to GitHub, **zero personal infrastructure details** should exist in tracked files or Git history.

## 1. Automated Gate (`wnk lint`)

The repository ships with [wnk-privacy-lint.py](../bin/wnk-privacy-lint.py) and [githooks/pre-commit](../githooks/pre-commit).

Enable the hook (done automatically by all `bootstrap/setup-*` scripts):
```bash
git config core.hooksPath githooks
```

Run a full repository scan anytime:
```bash
wnk lint --all
```

### What `wnk lint` blocks automatically
- Private key blocks (`-----BEGIN ... PRIVATE KEY-----`) and real SSH public key payloads (`ssh-ed25519 AAAA...`)
- Public IPv4 addresses outside RFC 5737 documentation ranges (`192.0.2.0/24`, `198.51.100.0/24`, `203.0.113.0/24`) and well-known public DNS resolvers
- Non-example Tailscale CGNAT IPs (`100.64.0.0/10` outside `100.64.0.0/24`) and real `*.ts.net` tailnet domains
- Hardware MAC addresses outside locally administered example prefixes (`02:00:00:*`)
- Personal OS home paths (`/Users/<name>`, `/home/<name>`, `C:\Users\<name>`) outside generic placeholders (`alice`, `bob`, `dev`, `user`)
- Hardcoded non-placeholder credentials assigned to `secret`, `password`, `token`, `api_key`, `auth_key`, or `uuid`

## 2. Extra Personal Deny-List (Keep Strictly Outside the Repo!)

Never add your real IPs, usernames, VPS hostnames, or private project names into the repo's lint script. Instead, keep a private text file **outside** the repository (one term per line) and scan against it locally before pushing:

```bash
wnk lint --all --extra-deny-file ~/.config/workstation-net-kit/my-private-terms.txt
```

## 3. Clean Git History Rule

- **Never** `git push` an existing private ops repository after deleting sensitive files — deleted secrets remain in Git history.
- Always publish from a fresh repository initialized cleanly from sanitized templates and verified with:
  ```bash
  wnk lint --all
  git log --stat
  ```
