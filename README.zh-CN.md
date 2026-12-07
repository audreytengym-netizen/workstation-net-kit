<div align="center">

<img src="assets/banner.jpg" alt="workstation-net-kit 跨平台工作站桌面" width="100%" />

# workstation-net-kit

**macOS / Linux / Windows 单机分流、防漏校验与桌面萌宠状态小组件工具箱**

[![CI](https://github.com/wchange77/workstation-net-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/wchange77/workstation-net-kit/actions/workflows/ci.yml)
![系统](https://img.shields.io/badge/系统-macOS%20%7C%20Linux%20%7C%20Windows-38bdf8?style=flat-square)
![依赖](https://img.shields.io/badge/依赖-Python%203.9%2B%20纯标准库-a78bfa?style=flat-square)
![全局TUN](https://img.shields.io/badge/全局%20TUN-关闭-f472b6?style=flat-square)
![协议](https://img.shields.io/badge/License-MIT-34d399?style=flat-square)

[English README](README.md) · [19 个实操避坑记录](docs/PITFALLS.md) · [架构说明](docs/ARCHITECTURE.md) · [ProxyBridge 与 Antify](docs/PROXYBRIDGE_ANTIFY.md) · [VPS 分流指南](docs/VPS_SPLIT_GUIDE.md) · [隐私自检](docs/PRIVACY_CHECKLIST.md)

</div>

---

## 这个仓库解决什么问题

在同一台电脑上同时使用 **Tailscale + 自建 VPS（`mihomo`）+ 按应用代理（`Antify` / `ProxyBridge`）+ 远程桌面 + AI 编程工具** 时，常见问题是全局 TUN 与 Tailscale / 局域网冲突、代理重启瞬间泄漏真实 IP、远控被代理拖断。

本工具箱按**单机独立**方式部署，每台电脑互不依赖，个人节点和密码只保存在本机 `~/.config/workstation-net-kit/`，不进 Git：

- **不开全局 TUN**：局域网、Tailscale、SSH、远程桌面全部走物理网卡直连。
- **Fail-Closed 分流**：本机 `mihomo`（`127.0.0.1:7897`，`mode: rule`，`ipv6: false`）把 AI / Google 流量固定到指定 VPS 组且严禁 `DIRECT` 兜底；UDP 443（QUIC）和 STUN 置顶拦截；所有 `IP-CIDR` 排在受保护域名之后。
- **顽固应用单独代理**：macOS 14+ 用 Antify（`HTTP` 上游 + Kill Switch），Windows 用 `ProxyBridge_CLI` 开机任务，Linux 用 ProxyBridge eBPF。
- **60 秒自动回滚**：`wnk apply --fuse 60` 修改系统代理前先检查端口监听与远控白名单回读，60 秒内未从新终端或新 SSH 确认就自动还原。
- **三平台原生桌面萌宠与首次向导**：提供 macOS（SwiftUI）、Linux（GTK3 + Cairo）和 Windows（WPF）单实例悬浮萌宠小组件，以及离线网页浮窗（`wnk widget --app`）。点开面板内自带「环境与安装」页，新电脑可直接查看 Tailscale / mihomo / Antify / ProxyBridge / VPS 节点是否就绪并走官方源一键安装。

---

## 怎么开始（按顺序做完 4 步）

### 第 1 步：克隆仓库、检查环境并初始化

新电脑如果还没装 `Tailscale`、`mihomo`、`Antify` 或 `ProxyBridge`，可以先跑 `wnk doctor`（或直接在桌面宠物面板切到「环境与安装」页），按提示用 `wnk install <组件>` 从官方源安装。引导脚本只生成本机 `machine.json` 和预览文件，**不会修改当前正在使用的网络设置**。

**macOS（14+）**
```bash
git clone https://github.com/wchange77/workstation-net-kit.git
cd workstation-net-kit
./bootstrap/setup-macos.sh --name macbook --remote-desktop sunlogin
wnk doctor --pretty
# 全新电脑可一键走官方源安装缺失组件：
wnk install tailscale && wnk install mihomo && wnk install antify
```

**Linux（Ubuntu / Debian）**
```bash
git clone https://github.com/wchange77/workstation-net-kit.git
cd workstation-net-kit
./bootstrap/setup-linux.sh --name linux-box --remote-desktop sunlogin
wnk doctor --pretty
```

**Windows（10 / 11 PowerShell）**
```powershell
git clone https://github.com/wchange77/workstation-net-kit.git
cd workstation-net-kit
.\bootstrap\setup-windows.ps1 -Name win-pc -RemoteDesktop sunlogin
# 后续命令统一使用 .\bin\wnk.cmd
.\bin\wnk.cmd doctor --pretty
.\bin\wnk.cmd install tailscale
```

### 第 2 步：配置你自己的 VPS 节点（仅存本机）

- **最省事（图形向导）**：运行 `wnk widget --app --open-setup`（或在桌面宠物「环境与安装」页点「填写 VPS」），填完后自动以 `0600` 权限写进本机 `~/.config/workstation-net-kit/vps-nodes.yaml` 并生成预览配置，绝不进 Git。
- **全新命令行配置**：复制节点模板，填入你自己的 VPS 地址和密码后渲染：
  ```bash
  cp templates/vps-nodes.example.yaml ~/.config/workstation-net-kit/vps-nodes.yaml
  wnk render \
    --config ~/.config/workstation-net-kit/machine.json \
    --nodes-file ~/.config/workstation-net-kit/vps-nodes.yaml \
    --out ~/.config/workstation-net-kit/rendered
  ```
- **已有现成 `mihomo` 配置**：直接本地拆分导入，原样保留自定义策略组、DNS、sniffer 和 listeners：
  ```bash
  wnk import-mihomo --from ~/.config/mihomo/config.yaml --name macbook --router antify
  wnk render --config ~/.config/workstation-net-kit/machine.json --out ~/.config/workstation-net-kit/rendered
  ```

### 第 3 步：校验配置、上锁并应用系统代理

```bash
# 1. 校验渲染后的配置，复制到本机 mihomo 路径并启动后上只读锁
mihomo -t -f ~/.config/workstation-net-kit/rendered/mihomo-config.yaml
wnk lock-config ~/.config/mihomo-split/config.yaml

# 2. macOS / Windows：预览并用 60 秒自动回滚应用系统代理与浏览器 WebRTC/DoH 策略
#    Linux：把 `wnk chrome-policy` 写入 Chrome 与 Chromium 托管策略目录，并导入 proxy-env.sh
wnk plan
wnk apply --fuse 60
# 在 60 秒内新开一个终端或 SSH 连接，执行屏幕打印的 confirm 命令确认生效。

# 3. 跑离线与实网门禁校验
wnk verify --gate --pretty
wnk verify --live --gate --pretty
```

遇到忽略 `HTTP_PROXY` 的桌面软件，可用启动器先校验再放行：

```bash
wnk app-guard -- open -a Gemini
```

### 第 4 步：安装桌面萌宠 / 托盘小组件（可选）

所有小组件都带**单实例锁**（重复运行不会多开）和 **30 秒前台 / 120 秒后台自适应轮询**。单击小猫摸头、拖拽挪位置，点击下方状态胶囊展开双标签面板（**状态监控** + **环境与安装**）。

```bash
# macOS 原生菜单栏 + 悬浮萌宠（SwiftUI + AppKit）
./widgets/macos/build-macos-widget.sh --out ~/Applications
open ~/Applications/WardWidget.app

# Linux 原生悬浮萌宠（GTK3 + Cairo，Ubuntu 桌面零 pip 依赖）
./widgets/linux/install-linux-widget.sh --autostart --launch

# Windows 10/11 原生系统托盘 + 悬浮萌宠（调用系统自带 .NET WPF，无需装 SDK）
.\widgets\windows\build-windows-widget.ps1 -RegisterStartup -Launch

# 跨平台离线紧凑网页小窗（仅监听 127.0.0.1:8788，无外部请求）
wnk widget --app
```

<p align="center">
  <img src="assets/ui-preview.png" alt="workstation-net-kit 紧凑状态小组件预览" width="420" />
</p>

### 第 5 步：多机同屏监控与 SSH 互联（可选）

- **在一个小组件里同时看多台机器（`wnk fleet`）**：在任意需要同屏监控多机的电脑上，复制 `templates/fleet.example.json` 到本机 `~/.config/workstation-net-kit/fleet.json`，填入各机器的 SSH 别名。`wnk fleet --gate` 和 macOS / Linux / Windows 原生小组件会自动并发拉取所有机器的状态。
- **局域网优先 / Tailscale 回落 SSH（`wnk mesh`）**：如果还没有其他工具管理 `~/.ssh/config`，复制 `templates/peers.example.conf` 到 `~/.config/workstation-net-kit/peers.conf` 后执行：
  ```bash
  wnk mesh init-key --name macbook
  wnk mesh apply --peers ~/.config/workstation-net-kit/peers.conf --self macbook
  wnk mesh test  --peers ~/.config/workstation-net-kit/peers.conf --self macbook
  ```

---

## 代码里已内置的避坑检查

全部 19 个实操问题与排查方法见 [docs/PITFALLS.md](docs/PITFALLS.md)，核心项已直接写进自动化门禁：

| 常见问题 | 仓库里的处理方式 |
|---|---|
| Windows `ProxyBridgeSvc.exe` 显示运行中但无 GUI 时不加载规则 | `-RegisterProxyBridgeTask` 用 `SYSTEM` 任务跑 `ProxyBridge_CLI.exe`；`wnk verify` 识别 `standby-svc-only` |
| macOS 高频调用 `Tailscale.app` 触发每 15 秒重启循环 | `wnk verify` 查双栈内核路由（`ifconfig` + `route -n get`）与被动 `WidgetStatusData.json`，不调用 `Tailscale.app` |
| Antify 选 `SOCKS5` 导致 `8.8.8.8:53` DNS 走错副节点 | 默认推荐 `HTTP` 上游，并在规则第三段显式固定 `IP-CIDR,8.8.8.8/32` |
| Shell 写 `if nc -z 127.0.0.1 7897` 在代理重启瞬间直连泄漏 | 无条件设置 `HTTP_PROXY`/`HTTPS_PROXY` 并 `unset ALL_PROXY`；`wnk verify` 扫描 `ZDOTDIR` 与完整 zsh 启动链 |
| `IP-CIDR` / `DOMAIN-KEYWORD` 排在受保护域名前面或遮蔽 STUN 拦截 | `wnk render` 严格按四段顺序生成规则；`wnk verify` 拦截 `cidr-or-keyword-before-protected` 与 `google-stun-shadowed` |
| 策略组多跳间接兜底 `DIRECT`/`COMPATIBLE`/`PASS` 或误切 `mode: direct` | 三色 DFS 拓扑检查 + `/configs` 运行模式与端口归属核对 |
| Chrome 忽略废弃键 `WebRtcIPHandlingPolicy` | 统一使用 `WebRtcIPHandling` + `WebRtcIPHandlingUrl` + `DnsOverHttpsMode: off`，覆盖 Chrome 与 Chromium |
| 远程 SSH 改代理把自己锁在门外 | 端口探活 + 远控白名单回读 + 脱离终端 60 秒自动回滚守护 |
| 状态小组件重复多开和后台高频轮询耗资源 | 跨平台单实例锁（`flock`/`msvcrt`/`NSRunningApplication`/`Mutex`）+ 30s/120s 自适应轮询 |

---

## 给 AI 编程助手用的技能包（`skills/`）

把 `skills/` 目录复制到 `~/.claude/skills`、`~/.codex/skills`、`~/.gemini/config/skills` 或 `.agents/skills/`，即可让 Agent 按流程帮你配置或排障：

- [`skills/machine-net-setup`](skills/machine-net-setup/SKILL.md)：单机初始化、渲染、60 秒回滚应用与验收
- [`skills/machine-net-troubleshoot`](skills/machine-net-troubleshoot/SKILL.md)：ProxyBridge、Antify、Tailscale、DNS、WebRTC 与 SSH 排障
- [`skills/mesh-add-machine`](skills/mesh-add-machine/SKILL.md)：把新电脑接入可选的多机 SSH 互联

---

## 隐私检查与许可说明

- 仓库自带提交前隐私检查（[`bin/wnk-privacy-lint.py`](bin/wnk-privacy-lint.py) + [`githooks/pre-commit`](githooks/pre-commit)），自动拦截真实公网 IP、Tailscale 域名、SSH 私钥、本机用户名路径和硬编码密钥。
- 本仓库代码与文档使用 [MIT 协议](LICENSE)。
- `mihomo` 与 `ProxyBridge` 为第三方开源工具，需自行安装；`Antify` 为免费闭源 macOS 软件，本仓库只提供配置说明，不打包其二进制文件。
