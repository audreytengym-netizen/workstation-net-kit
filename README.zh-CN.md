<div align="center">

<img src="assets/banner.jpg" alt="workstation-net-kit 跨平台多机工作站实景" width="100%" />

# ✨ workstation-net-kit

**单机独立网络结界术式 · 跨平台防泄漏与多机互联工具箱**

*一台一台独立展开结界 · 零全局 TUN 打架 · 全链路 Fail-Closed · 60 秒时间回溯防失联保险丝*

[![CI](https://github.com/wchange77/workstation-net-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/wchange77/workstation-net-kit/actions/workflows/ci.yml)
![支持系统](https://img.shields.io/badge/系统-macOS%20%7C%20Linux%20%7C%20Windows-38bdf8?style=flat-square)
![零依赖](https://img.shields.io/badge/依赖-Python%203.9%2B%20纯标准库-a78bfa?style=flat-square)
![无全局TUN](https://img.shields.io/badge/全局%20TUN-默认封印不开启-f472b6?style=flat-square)
![时间回溯](https://img.shields.io/badge/防失联保险丝-60s%20自动回溯-fbbf24?style=flat-square)
![协议](https://img.shields.io/badge/License-MIT-34d399?style=flat-square)

[**🌐 English README**](README.md) · [**📖 19 大 Boss 坑魔导书 (必看)**](docs/PITFALLS.md) · [**🗺️ 架构结界**](docs/ARCHITECTURE.md) · [**🛡️ ProxyBridge & Antify**](docs/PROXYBRIDGE_ANTIFY.md) · [**🚀 VPS 车道术式**](docs/VPS_SPLIT_GUIDE.md) · [**🔒 隐私防泄露自检**](docs/PRIVACY_CHECKLIST.md)

</div>

---

> [!TIP]
> **写给同样在跨平台折腾网络的小伙伴：**
> 折腾 **Tailscale + 自建 VPS（`mihomo`）+ 按应用透明代理（`ProxyBridge` / `Antify`）+ 远程桌面 + AI 编程助手**，简直像在异世界打高难副本——开全局 TUN 会和 Tailscale / 局域网 / 远控疯狂打架；Windows 的 `ProxyBridgeSvc` 看着在跑其实在摸鱼空转；macOS 定时查 `Tailscale.app` 会让客户端每 15 秒原地重启；Shell 写一句 `if nc -z` 就能在代理重启的 1 秒内把真实 IP 漏个精光……
>
> `workstation-net-kit` 把这一路在 macOS / Linux / Windows 四台实机上踩出来的 **19 个真坑** 全部炼成了**单机独立可用的自动化脚本、确定性门禁、轻量小组件与 AI 技能包**——**零个人隐私、零第三方依赖、拿来就能一台台照着展开！**

---

## 💠 大白话看懂「四重网络结界」

把你手里的每一台电脑想象成一座独立的浮空魔导塔，整套流量只走 **4 重干净利落的结界**：

1. **第一重 · 内网直连回廊（局域网 + Tailscale 传送阵）**
   在家/办公室走满速局域网直连，出门在外 SSH 自动无缝切到 Tailscale；**绝不进代理、也绝不叠加 Tailscale Exit Node 套娃**。
2. **第二重 · 贴身护卫结界（按应用透明代理，不开全局 TUN）**
   浏览器、终端、CLI 乖乖走系统代理 `127.0.0.1:7897` + 无条件 Fail-Closed 环境变量；遇到硬编码无视一切代理的「傲娇顽固 App」（比如内置 `CURLOPT_NOPROXY="*"` 的桌面客户端），由 **macOS 的 Antify**（附带系统级 Kill Switch，退出软件也照样锁死防偷跑）或 **Windows / Linux 的 ProxyBridge** 单独押送进 `7897`——**一根手指都不碰系统默认路由表**。
3. **第三重 · 一楼分流魔导总台（本机 `mihomo` · `mode: rule` + `redir-host`）**
   按域名把出口精准拆成清晰车道：
   - **AI 固定专列（`AI-EGRESS`）**：同一台 VPS 部署多协议热备（Hysteria2 + VLESS-443），抖动时秒切协议但**出口 IP 纹丝不动**，组内严禁 `DIRECT`；
   - **大带宽副车道（`MEDIA`）**：常规网页、下载、视频全走副节点，不抢主车道带宽；
   - **可选纯净专列（`CLEAN-AI`）**：高风控业务可单独走 `dialer-proxy` 链式中转住宅节点；
   - **顶层防漏封印（`REJECT`）**：`UDP 443 (QUIC)` 与 `STUN` 强制置顶在 `google.com` 之前直接拦截，双关 IPv6。
4. **第四重 · 60 秒时间回溯保险丝 + 自动巡检门禁**
   远程改系统代理前，脚本先查本地代理真在监听、先写远控白名单并**回读确认**，再起一个脱离终端的 60 秒倒计时守护进程——**60 秒内没从新窗口确认，时间自动倒流一键还原**，远程施工再也不怕把自己锁在门外！

---

## 🧩 两层乐高拼装（一台也能用，多台再接招）

| 层级 | 定位 | 核心命令 / 模板 | 是否必装 |
|---|---|---|---|
| **第一层 · 单机独立结界** | 只管当前这一台电脑：VPS 四段规则分流、ProxyBridge / Antify、无条件防漏环境、浏览器真 WebRTC 策略、60 秒回溯保险丝、一键体检、单实例二次元轻量小组件（含 macOS 原生菜单栏版）、顽固 App 启动防呆 | `bootstrap/setup-*`、`wnk init`、`wnk render`、`wnk apply --fuse 60`、`wnk verify --gate`、`wnk widget --app`、`wnk app-guard` | **核心必选** |
| **第二层 · 可选多机互联** | 有第 2 / 3 / N 台电脑时按需开启：SSH 局域网优先 / Tailscale 自动回落（防 OpenSSH 10 误封 + 防 TUN 假连通）、跨机公钥同步（含 Windows 管理员密钥 ACL 修复）、可选 `ntfy` 手机推送模板 | `wnk mesh init-key / apply / test`、`wnk-ssh-reach.py`、`templates/peers.example.conf`、`templates/ntfy-server.example.yml` | **按需开启** |

---

## ⚡ 三步上手（一台一台独立施法）

> [!IMPORTANT]
> 三套系统引导脚本**默认只做安全预览**：链接命令、装隐私防泄露钩子、初始化本机 `machine.json`、把配置渲染到 `rendered/` 并检查环境，**绝不会擅自改动你正在用的网络**。

### 第 1 步：克隆仓库，选你的系统展开单机初始化

<details open>
<summary><b>🍎 macOS（14+ Sonoma / Sequoia · 推荐配 Antify Kill Switch）</b></summary>

```bash
git clone https://github.com/wchange77/workstation-net-kit.git
cd workstation-net-kit
./bootstrap/setup-macos.sh --name macbook --remote-desktop sunlogin
```

</details>

<details>
<summary><b>🐧 Linux（Ubuntu / Debian · 推荐配 ProxyBridge eBPF）</b></summary>

```bash
git clone https://github.com/wchange77/workstation-net-kit.git
cd workstation-net-kit
./bootstrap/setup-linux.sh --name workstation-linux --remote-desktop sunlogin
```

</details>

<details>
<summary><b>🪟 Windows（10 / 11 PowerShell · 推荐配 ProxyBridge_CLI 开机守护）</b></summary>

```powershell
git clone https://github.com/wchange77/workstation-net-kit.git
cd workstation-net-kit
.\bootstrap\setup-windows.ps1 -Name win-desktop -RemoteDesktop sunlogin
# 后续所有命令在 CMD / PowerShell 中直接用 .\bin\wnk.cmd 即可
```

</details>

### 第 2 步：在本地填你自己的 VPS 节点（绝不进 Git）

```bash
cp templates/vps-nodes.example.yaml ~/.config/workstation-net-kit/vps-nodes.yaml
# 把占位 IP 和密码换成你自己的 VPS 信息（若本机已有现成 mihomo 配置，可直接一键拆分导入本机：
#   wnk import-mihomo --from ~/.config/mihomo/config.yaml ）
wnk render \
  --config ~/.config/workstation-net-kit/machine.json \
  --nodes-file ~/.config/workstation-net-kit/vps-nodes.yaml \
  --out ~/.config/workstation-net-kit/rendered
```

### 第 3 步：校验上锁 → 武装 60 秒保险丝生效 → 一键体检

```bash
# 1. 校验 mihomo 配置、部署到本机路径并上防漂移锁
mihomo -t -f ~/.config/workstation-net-kit/rendered/mihomo-config.yaml
wnk lock-config ~/.config/mihomo-split/config.yaml

# 2. macOS / Windows：预览并用 60 秒防失联保险丝应用系统代理与浏览器卫生
#    （Linux 请把 `wnk chrome-policy` 装到 Chrome 与 Chromium 两个托管策略目录，并导入 proxy-env.sh）
wnk plan
wnk apply --fuse 60
# -> 立刻新开一个终端或新 SSH 连接，执行屏幕打印的 confirm 命令锁定生效！

# 3. 跑确定性防漏门禁体检，或弹出单实例轻量二次元结界小组件（127.0.0.1:8788）
wnk verify --gate --pretty
wnk verify --live --gate --pretty
wnk widget --app
```

> **配好了想加第 2 / 3 台电脑？** 复制 [templates/peers.example.conf](templates/peers.example.conf) 到本地 `~/.config/workstation-net-kit/peers.conf`，在每台跑 `wnk mesh init-key` → `wnk mesh apply` → `wnk mesh test` 即可完成局域网/Tailscale 自动容灾互联！

---

## 🖥️ 单实例二次元结界小组件（`wnk widget`）与 macOS 原生菜单栏版

不想占满整个浏览器页面，也不想一不小心开出一堆重复的状态面板？直接拉起轻量浮窗版**二次元战术小组件**——纯 Python 标准库、零外部 CDN、只监听 `127.0.0.1:8788`，内置**跨平台单实例锁**（重复执行只复用已有实例，绝不多开）、**30s 可见 / 120s 后台自适应轮询**、默认折叠的核验/预览抽屉，所有 `secret` 与保险丝令牌在服务端脱敏：

```bash
wnk widget --app    # 以 420×660 紧凑独立浮窗打开（推荐）；Windows: .\bin\wnk.cmd widget --app
wnk widget --open   # 或在默认浏览器中打开
```

**原生桌面萌宠 + 托盘小组件（macOS & Windows 双平台）**：内置会呼吸漂浮、定时眨眼、点它摸头会脸红冒爱心的**二次元结界守护喵**，支持一键在「透明悬浮萌宠」与「详细状态卡片」间切换；单实例防多开 + 30s/120s 自适应轮询，单机开箱即用，本地配 `fleet.json` 自动切多机同屏：

```bash
# macOS（纯 SwiftUI/AppKit 菜单栏 + 悬浮萌宠，支持受控 App 一键安全启动）
./widgets/macos/build-macos-widget.sh --out ~/Applications

# Windows 10/11（用系统自带 .NET WPF 零依赖编译系统托盘 + 悬浮萌宠，支持用户级开机自启）
.\widgets\windows\build-windows-widget.ps1 -RegisterStartup -Launch
```

<p align="center">
  <img src="assets/ui-preview.png" alt="workstation-net-kit 轻量二次元结界小组件实机预览" width="460" />
</p>

---

## ⚔️ 帮你提前排雷的 19 个 Boss 级实操大坑

完整魔导书见 [**docs/PITFALLS.md**](docs/PITFALLS.md)，以下高能坑点均已直接写进本仓库的自动化检查：

| 编号 | 真实翻车现场 | 本仓库的破局术式 |
|---|---|---|
| **Boss 01** | Windows `ProxyBridgeSvc.exe` 显示运行中，却**一条规则都没生效** | 无 GUI 时服务会卸载核心 DLL 空转；引导脚本支持一键注册 `SYSTEM` 权限的 `ProxyBridge_CLI.exe` 开机任务，`wnk verify` 精准区分 `active` vs `standby-svc-only` |
| **Boss 02** | macOS Tailscale 每 15 秒规律性重启，差点背锅给 Antify | 元凶是高频调用 `Tailscale.app` GUI 二进制；`wnk verify` 优先查内核双栈路由（`ifconfig` + `route -n get`）再读被动 `WidgetStatusData.json`，永不触碰 `Tailscale.app` |
| **Boss 03** | macOS Antify 选 SOCKS5，结果 TCP 走主车、**DNS 串线去副车** | 上游改 `HTTP :7897`（传域名 + 天然拦 UDP/QUIC），并在四段规则序第三段放置 `IP-CIDR,8.8.8.8/32,<AI-EGRESS>,no-resolve` 双保险 |
| **Boss 04** | Shell 写 `if nc -z 127.0.0.1 7897`，代理重启 1 秒就裸奔漏 IP | 全平台无条件固化 `HTTP_PROXY`/`HTTPS_PROXY` + `unset ALL_PROXY`，`wnk verify` 全链扫描 `ZDOTDIR` 与 `.zshenv`/`.zprofile`/`.zshrc`/`.zlogin` |
| **Boss 05** | `IP-CIDR` / `DOMAIN-KEYWORD` 排在受保护 AI 域名前面导致误分流与 `no-resolve` 失效 | `wnk render` 严格执行四段规则序，`wnk verify` 静态抓 `cidr-or-keyword-before-protected` 与 `google-stun-shadowed` |
| **Boss 06** | 策略组多跳间接兜底 `DIRECT`/`COMPATIBLE`/`PASS` 或误切 `mode: direct` 悄悄裸奔 | `wnk verify` 与 `wnk app-guard` 启用三色 DFS 拓扑判环/查漏 + `/configs` 端口归属与 `mode: rule` 门禁 |
| **Boss 07** | 按旧教程写 `WebRtcIPHandlingPolicy`，Chrome 根本不认 | 统一使用真策略键 `WebRtcIPHandling` + `WebRtcIPHandlingUrl` + `DnsOverHttpsMode: off`，Linux 双目录全查 |
| **Boss 08** | 远程 SSH 改代理把机器改失联、救不回来 | 强制端口探活 + 远控白名单回读 + 脱离终端 60 秒自动回滚守护 + 必须从新连接 `confirm` |
| **Boss 09** | 状态小组件反复多开 + 后台高频轮询空耗资源 | 跨平台单实例锁（`flock`/`msvcrt` + macOS `NSRunningApplication`）+ 30s 前台 / 120s 后台自适应轮询 |

---

## 🤖 召唤你的 AI 搭档帮你装（`skills/`）

直接把 `skills/` 里的 3 本技能书放进 Claude Code / Codex / Antigravity / Gemini CLI / Cursor 的技能目录，动动嘴就能让 Agent 按每台机器独立部署和排障：

| 技能书 | 召唤口令 / 适用场景 |
|---|---|
| [`skills/machine-net-setup`](skills/machine-net-setup/SKILL.md) | 「用 workstation-net-kit 帮我把这台电脑的网络与防漏配好」 |
| [`skills/machine-net-troubleshoot`](skills/machine-net-troubleshoot/SKILL.md) | 「排查 ProxyBridge / Antify / Tailscale / DNS / WebRTC / SSH 问题」 |
| [`skills/mesh-add-machine`](skills/mesh-add-machine/SKILL.md) | 「把这台新机器接进我的多机 SSH 局域网 + Tailscale 互联」 |

---

## 🔒 隐私结界与开源声明

> [!CAUTION]
> **零私人信息承诺**：仓库内置 [`bin/wnk-privacy-lint.py`](bin/wnk-privacy-lint.py) 与 [`githooks/pre-commit`](githooks/pre-commit)，每次提交自动扫真实公网 IP、Tailscale 域名、SSH 密钥、个人路径与硬编码凭据。

- 本仓库代码与文档采用 [MIT 协议](LICENSE) 开源。
- **ProxyBridge** 与 **mihomo** 为独立开源项目，由用户从各自官方发布页安装。
- **Antify** 为免费闭源 macOS 软件，本仓库只提供配置蓝图、避坑指南与状态检测，**不打包、不分发**其二进制程序。
