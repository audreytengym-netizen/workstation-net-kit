# ProxyBridge & Antify · 按应用透明代理实战指南

> 目标：在**不开全局 TUN**的前提下，只把无视系统代理的顽固桌面 App（例如内置 `libcurl` 且硬编码 `CURLOPT_NOPROXY="*"` 的客户端）精准押送到本机 `mihomo`（`127.0.0.1:7897`），彻底不碰 Tailscale、局域网 SMB/SSH 和远控软件。

---

## 一、怎么选型（按操作系统）

| 操作系统 | 推荐工具 | 底层机制 | 开源属性 | 核心优缺点 |
|---|---|---|---|---|
| **macOS 14+** | **Antify**（首选） | `NETransparentProxyProvider` + 系统内容过滤器 Kill Switch | 免费闭源（本仓只供配置蓝图，不打包程序） | **即使退出 Antify 或重启电脑，Kill Switch 仍锁死目标 App 断网**；支持子进程与 `.appex` 继承 |
| **macOS 13+** | **ProxyBridge**（开源替代） | `NETransparentProxyProvider` + 内置 DNS 代理 | MIT 开源（`InterceptSuite/ProxyBridge`） | 需装在 `/Applications`；无系统内容过滤器 Kill Switch，须配合 `wnk app-guard` 启动前硬检 |
| **Windows 10/11** | **ProxyBridge** | `WinDivert64.sys` 驱动 + `ProxyBridgeCore.dll` | MIT 开源 | 无头开机必须用 `SYSTEM` 计划任务起 `ProxyBridge_CLI.exe`（见下文 `ProxyBridgeSvc` 坑） |
| **Linux (原生)** | **ProxyBridge** | eBPF + cgroup v2 | MIT 开源 | 要求 **Kernel ≥ 5.11 + BTF (`/sys/kernel/btf/vmlinux`) + `cgroup2fs`**；**不支持 WSL1/WSL2** |

---

## 二、macOS：Antify 实战配置与避坑

### 1. 安装与激活
新版 Homebrew 默认拦截未信任第三方 tap，先审查 cask 再显式信任：
```bash
brew tap cyberlesterr/antify
brew trust --cask cyberlesterr/antify/antify
brew install --cask antify
```
打开 `/Applications/Antify.app` 后，到「**系统设置 → 登录项与扩展 → 网络扩展**」批准 Antify 扩展，再用下面命令验证：
```bash
systemextensionsctl list | grep -i Antify
# 必须看到 activated enabled
```

### 2. 核心防漏配置要点（可用 `wnk render --target antify` 生成蓝图）
- **`defaultMode: "direct"`（关键！）**：不要全局接管。Chrome / 终端 / CLI / Agent 继续走系统代理与无条件 `HTTP_PROXY`，Tailscale / 局域网 / 远控完全不受影响。
- **`bypassPrivateNetworks: true`、`canReachPrivateNetwork: false`**
- **`dnsRedirectMode: "proxyAppsOnly"`、`dnsResolutionMode: "remote"`**
- **`proxyFailureBehavior: "block"`** + 上游节点 **`failureBehavior: "block"`**
- **上游类型首选 `HTTP`（`127.0.0.1:7897`），慎用 `SOCKS5`**：
  - **为什么？** `SOCKS5` 模式下 Antify 发出的 `remoteDNSServer: 8.8.8.8:53` 以纯 IP UDP 到达 `mihomo`，命中不了域名规则，会落入 `MATCH` 走副 VPS，造成 DNS 与主出口分裂。
  - `HTTP` 模式直接传域名给 `mihomo` 走主车道 DoH，且天然不转发 UDP/QUIC。
  - 如确需 `SOCKS5`，务必保留 `mihomo` 顶部的 `IP-CIDR,8.8.8.8/32,<AI-EGRESS>,no-resolve`。
- **目标 App 规则**：开启 `proxyMode: "proxy"`、`killSwitch: true`、`childrenInherit: true`、`spawnedProcessesInherit: true`（连带子 `.appex` 插件一并开 Kill Switch）。
- **启动防呆**：用 `wnk app-guard -- open -a Gemini` 启动顽固 App，代理或扩展异常时直接拒绝拉起。

---

## 三、Windows：ProxyBridge 无头开机防漏配置

### 1. 避开 `ProxyBridgeSvc` 空转陷阱
安装 NSIS 包后会注册系统服务 `ProxyBridgeSvc`（`LocalSystem`），但该服务只通过本地命名管道（`PIPE_REJECT_REMOTE_CLIENTS`）服务于未提权的 GUI 窗口——**无 GUI 运行时核心 DLL 会卸载，零规则生效**。

**正确无头开机做法**（以管理员 PowerShell 运行，或直接跑 `.\bootstrap\setup-windows.ps1 -RegisterProxyBridgeTask`）：
```powershell
# 先把渲染好的规则放到固定目录
Copy-Item "$env:USERPROFILE\.config\workstation-net-kit\rendered\safe-failclosed.pbprofile" `
          "C:\ProgramData\ProxyBridge\safe-failclosed.pbprofile"

# 注册 SYSTEM 权限开机任务直接跑 ProxyBridge_CLI.exe
schtasks /create /f /tn "ProxyBridge-FailClosed" /sc ONSTART /ru SYSTEM /rl HIGHEST `
  /tr "\"C:\Program Files\ProxyBridge\ProxyBridge_CLI.exe\" --profile \"C:\ProgramData\ProxyBridge\safe-failclosed.pbprofile\""
```

### 2. 下载与脚本注意事项
- 若 Windows 自带 `curl.exe` 经本地代理下载安装包报 `CRYPT_E_REVOCATION_OFFLINE (0x80092013)`，加上 `--ssl-no-revoke`。
- `wnk verify` 会自动区分 `active`（`ProxyBridge_CLI.exe` 或 `ProxyBridge.exe` 在跑）和 `standby-svc-only`（仅 `ProxyBridgeSvc.exe` 空转）。

---

## 四、Linux：ProxyBridge eBPF 配置

1. 先核对硬门槛（`bootstrap/setup-linux.sh` 会自动检查）：
   ```bash
   uname -r                                # 需要 >= 5.11
   test -f /sys/kernel/btf/vmlinux && echo "BTF ok"
   stat -fc %T /sys/fs/cgroup              # 必须是 cgroup2fs（WSL 不支持）
   ```
2. 默认 `proxybridge.service` 日志若显示 `Start at Boot is off: waiting for a window`，说明正在空转待命；无头服务器直接用 profile 运行（或写入自定义 systemd 单元）：
   ```bash
   sudo ProxyBridge --profile ~/.config/workstation-net-kit/rendered/safe-failclosed.pbprofile
   ```

---

## 五、`.pbprofile` 规则黄金顺序（`wnk render --target proxybridge` 自动生成）

自上而下，顺序**绝不可颠倒**（默认生成 7 条核心规则；如有独立 VPN/专线则在第 2 条插入放行，共 8 条）：
1. **代理内核进程**（`mihomo.exe` / `mihomo` / `verge-mihomo`）→ `DIRECT`（防无限回环）
2. **独立 VPN / 专线绑定进程**（若存在）→ `DIRECT`
3. **SSH 与 Tailscale**（`sshd`、`tailscaled`、`tailscale-ipn`）→ `DIRECT`
4. **远控软件进程**（向日葵 / ToDesk / RustDesk 等）→ `DIRECT`
5. **私网 / 回环 / Tailscale CGNAT / Link-Local CIDR** → `DIRECT`
6. **远控域与国内直连域** → `DIRECT`（注意：需关闭浏览器 DoH，否则 `TargetDomains` 嗅探失效）
7. **顽固 App 的 UDP `443; 3478; 5349; 19302`** → `BLOCK`（必须在 TCP `PROXY` 之前，封堵 QUIC/STUN）
8. **顽固 App 的 TCP** → `PROXY`（`Type: "HTTP"`、`Port: "7897"` 字符串、`SendDomainToProxy: true`、`LocalhostViaProxy: false`）
