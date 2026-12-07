# workstation-net-kit · 单机独立网络与多机互联工具箱

[English README](README.md) · [实战踩坑手册（必看）](docs/PITFALLS.md) · [架构说明](docs/ARCHITECTURE.md) · [ProxyBridge / Antify 指南](docs/PROXYBRIDGE_ANTIFY.md) · [VPS 分流与防漏指南](docs/VPS_SPLIT_GUIDE.md) · [开源隐私自检](docs/PRIVACY_CHECKLIST.md)

这是一套从四台跨平台机器（macOS / Ubuntu Linux / Windows 台式机与笔记本）实战打磨出来的**「单机可独立运行、多机可按需拼装」**网络与代理自动化工具箱：

- **一台机器一台机器独立**：只有一台电脑也能 100% 独立使用，不绑死任何固定台数或中枢机器；以后有了第二台、第三台，再打开第二层可选多机互联即可。
- **不开全局 TUN，不和 Tailscale / 远控 / 局域网打架**：用「本机规则分流核心（`mihomo`）+ 系统代理/无条件环境变量 + 按应用透明代理（macOS 用 **Antify**，Windows / Linux 用 **ProxyBridge**）」精准接管顽固软件，不碰系统默认路由表。
- **防失联 + 防泄漏（Fail-Closed）写进代码**：改系统代理自带 **60 秒失联自动回滚保险丝**；踩过的 14 个大坑全部编成自动化门禁 `wnk verify --gate`。
- **零第三方依赖**：纯 Python 3 标准库 + 轻量 Bash / PowerShell 脚本。
- **AI Agent 直接可用**：内置标准 `skills/` 技能包，丢给 Claude Code / Codex / Antigravity / Gemini CLI / Cursor 就能帮你在每台机器上一步步装好和排错。
- **零个人隐私**：不含任何真实 IP、VPS 地址、订阅链接、密钥或个人路径，自带提交前隐私扫描门禁 `wnk lint`。

---

## 一、大白话看懂整套设计

把你手里的每一台电脑想象成一栋独立办公楼，流量只走 **4 层清晰分工**：

1. **楼内走廊（局域网 + Tailscale 容灾）**：电脑之间传文件、SSH、挂共享盘，在家走高速局域网，出门在外自动切 Tailscale；**绝不进代理、也绝不叠加 Tailscale Exit Node**。
2. **楼门口的“押送员”（按应用透明代理）**：Chrome、终端、CLI 会乖乖走系统代理 `127.0.0.1:7897`；但有些顽固桌面 App 会写死无视代理（`CURLOPT_NOPROXY="*"`），就用 **macOS 的 Antify**（带系统级 Kill Switch）或 **Windows / Linux 的 ProxyBridge** 只把这几个顽固进程押进 `127.0.0.1:7897`——**不用开全局 TUN**。
3. **一楼分流总台（本机 `mihomo`，`mode: rule` + `redir-host`）**：按域名把海外流量分进清晰车道——**固定 IP 的 AI 主车道**（同 IP 多协议热备，绝不乱跳国家、绝不回落直连）、**大带宽通用海外辅车道**、**可选独立洁净/住宅车道**、**局域网/远控/国内直连道**，并在最顶层直接丢弃 `UDP 443 (QUIC)` 和 `STUN` 防止泄露真实 IP。
4. **防失联保险丝 + 门禁体检**：改系统代理前必须先回读确认远控软件（向日葵 / ToDesk / RustDesk 等）直连白名单已写入，并启动独立后台 60 秒倒计时——**60 秒内没从新窗口确认，自动还原全部网络设置**，远程施工也不怕把机器改失联。

---

## 二、两层乐高结构（按需开启）

| 层级 | 解决什么问题 | 核心命令 / 文件 | 是否必装 |
|---|---|---|---|
| **第一层：单机独立网络套件** | 一台机器的 VPS 分流、固定出口、防泄漏、按应用透明代理、浏览器 WebRTC/DoH 卫生、60 秒防失联保险丝、一键体检 | `bootstrap/setup-*.sh/.ps1`、`wnk init`、`wnk render`、`wnk apply`、`wnk verify --gate`、`wnk app-guard` | **核心必选** |
| **第二层：可选多机互联** | 多台电脑之间 SSH 自动「局域网优先、外出自动切 Tailscale」，跨机公钥同步（含 Windows 管理员密钥 ACL 修复）、可选自建 `ntfy` 手机推送模板 | `wnk mesh init-key / apply / test`、`wnk-ssh-reach.py`、`templates/peers.example.conf`、`templates/ntfy-server.example.yml` | **有 2 台及以上时按需开启** |

---

## 三、单机快速上手（以任意一台机器为例）

### 第 1 步：克隆仓库并跑对应系统的引导脚本（纯预览，不改现有网络）

- **macOS（14+ Sonoma 及以上）**：
  ```bash
  git clone https://github.com/wchange77/workstation-net-kit.git
  cd workstation-net-kit
  ./bootstrap/setup-macos.sh --name macbook --remote-desktop sunlogin
  ```
- **Linux（Ubuntu / Debian 等）**：
  ```bash
  git clone https://github.com/wchange77/workstation-net-kit.git
  cd workstation-net-kit
  ./bootstrap/setup-linux.sh --name workstation-linux --remote-desktop sunlogin
  ```
- **Windows（10 / 11 PowerShell）**：
  ```powershell
  git clone https://github.com/wchange77/workstation-net-kit.git
  cd workstation-net-kit
  .\bootstrap\setup-windows.ps1 -Name win-desktop -RemoteDesktop sunlogin
  ```

> 引导脚本只做 4 件事：装 `wnk` 命令、装防泄露 `pre-commit` 钩子、生成你的本机 `~/.config/workstation-net-kit/machine.json`、把配置渲染到 `rendered/` 目录并检查环境前提，**绝不会擅自改动你正在用的网络**。

### 第 2 步：在本地填入你自己的 VPS 节点（不进 Git）

```bash
cp templates/vps-nodes.example.yaml ~/.config/workstation-net-kit/vps-nodes.yaml
# 用你自己的编辑器把里面的占位 IP 和密码换成你自己的 VPS 信息
wnk render \
  --config ~/.config/workstation-net-kit/machine.json \
  --nodes-file ~/.config/workstation-net-kit/vps-nodes.yaml \
  --out ~/.config/workstation-net-kit/rendered
```

### 第 3 步：校验并锁定 `mihomo` 配置

```bash
mihomo -t -f ~/.config/workstation-net-kit/rendered/mihomo-config.yaml
# 复制到本机 mihomo 配置目录、启动服务，然后加防漂移锁：
wnk lock-config ~/.config/mihomo-split/config.yaml
```

### 第 4 步：应用系统代理与浏览器防漏策略

> Windows CMD / PowerShell 请用 `.\bin\wnk.cmd` 替代 `wnk`。

- **macOS / Windows**（带 60 秒自动回滚保险丝）：
  ```bash
  wnk plan              # 先预览要改哪些项
  wnk apply --fuse 60   # 武装 60 秒回滚保险丝并生效
  # 立刻新开一个终端窗口（或新建一条 SSH 连接），执行屏幕打印的 confirm 命令锁定生效！
  ```
- **Linux**：把 `wnk chrome-policy` 输出安装到 `/etc/opt/chrome/policies/managed/` 与 `/etc/chromium/policies/managed/` 两处目录，并将渲染好的 `proxy-env.sh` 写入 `~/.bashrc` / `/etc/environment`。

### 第 5 步：配置按应用透明代理 + 跑门禁体检

- **macOS**：按 [docs/PROXYBRIDGE_ANTIFY.md](docs/PROXYBRIDGE_ANTIFY.md) 配好 Antify（上游首选 **HTTP** `:7897` + Kill Switch），顽固软件用 `wnk app-guard -- open -a Gemini` 启动。
- **Windows**：以管理员身份运行 `.\bootstrap\setup-windows.ps1 -RegisterProxyBridgeTask`，注册 `SYSTEM` 权限的 `ProxyBridge_CLI.exe` 开机任务（避开 `ProxyBridgeSvc` 无界面空转坑）。
- **Linux**：确认内核 ≥ 5.11 + BTF + cgroup v2 后，用 `sudo ProxyBridge --profile ~/.config/workstation-net-kit/rendered/safe-failclosed.pbprofile` 加载规则。
- **最后跑一键体检**：
  ```bash
  wnk verify --gate --pretty
  # 需要连网测出口归属国 + 死端口 Fail-Closed 验证时加 --live：
  wnk verify --live --gate --pretty
  ```

### 第 6 步（可选）：接入第 2、3、N 台机器

```bash
cp templates/peers.example.conf ~/.config/workstation-net-kit/peers.conf
# 填入各机局域网静态 IP 和 Tailscale IP（建议在路由器给有线口做静态 DHCP 绑定）
wnk mesh init-key --name macbook
wnk mesh apply --peers ~/.config/workstation-net-kit/peers.conf --self macbook
wnk mesh test  --peers ~/.config/workstation-net-kit/peers.conf --self macbook
```

---

## 四、直接交给 AI Agent 帮你配

本仓库自带 3 个标准技能（位于 `skills/`），复制到你的 Agent 技能目录后即可直接对话触发：

| 技能 | 触发场景 |
|---|---|
| `skills/machine-net-setup/SKILL.md` | 新机器独立部署整套网络与防漏基线 |
| `skills/machine-net-troubleshoot/SKILL.md` | 排查 ProxyBridge 空转、Antify DNS 串线、macOS Tailscale 重启、WebRTC/DNS 泄漏、SSH 回落失灵 |
| `skills/mesh-add-machine/SKILL.md` | 给已配好的网络接入新机器（SSH 互通 + Windows 管理员密钥权限 + 容灾校验） |

---

## 五、开源与合规声明

- 本仓库所有代码与文档以 [MIT 协议](LICENSE) 开源。
- **ProxyBridge** 与 **mihomo** 为独立开源项目，由用户自行从官方发布页安装。
- **Antify** 为闭源免费 macOS 软件，本仓库只提供配置蓝图、共存避坑说明与状态检测脚本，**不打包、不分发**其程序本体。
- 推送到公开仓库前请务必执行 `wnk lint --all` 确认零真实 IP、零密钥、零个人路径（详见 [docs/PRIVACY_CHECKLIST.md](docs/PRIVACY_CHECKLIST.md)）。
