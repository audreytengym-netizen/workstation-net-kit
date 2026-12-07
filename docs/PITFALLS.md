# 📖 实战踩坑魔导书（Pitfalls Handbook）

> [!NOTE]
> 这不是纸面教程，而是我们在 **macOS / Ubuntu Linux / Windows** 跨平台实操 **Tailscale × VPS/mihomo × ProxyBridge × Antify × 远控 × SSH 互联** 时，真刀真枪踩爆过的 **19 个 Boss 级大坑**。
>
> 每条记录都按 **「翻车现象 → 真正元凶 → 本仓库已编码的破局术式 → 怎么验收」** 整理，绝不让你再踩第二遍。

---

## 一、架构与按应用透明代理（ProxyBridge / Antify）

### 坑 1：顽固桌面 App 无视系统代理和 `HTTP_PROXY`（10 秒超时丢登录态）
- **现象**：部分桌面 AI 客户端（例如 macOS `Gemini.app`）浏览器 OAuth 回调成功，但 App 换取 token 或每小时续签在恰好 10 秒后报 `curl code 28` 超时并静默退出登录；即使终端带 `HTTP_PROXY` 启动也无效。
- **根因**：
  1. App 内置 `libcurl` 硬编码 `CURLOPT_NOPROXY="*"`，强制绕过系统代理和环境变量；
  2. macOS 启用 Hardened Runtime（`flags=0x10000`），`proxychains` / 动态库注入完全失效；
  3. 桌面 `open -a` 不会继承终端环境变量。
- **结构化解法**：保持无全局 TUN，按系统叠加「按应用透明代理」——macOS 用 **Antify**（带系统内容过滤器 Kill Switch），Windows / Linux 用 **ProxyBridge**——并配合 [wnk-app-guard.py](../bin/wnk-app-guard.py) 在启动前硬检代理与扩展状态。
- **验证**：`wnk app-guard --dry-run` 返回 `[PASS]`。

### 坑 2：Windows `ProxyBridgeSvc.exe` 正在运行，但规则完全没生效
- **现象**：在 Windows 装完 ProxyBridge 后看到系统服务 `ProxyBridgeSvc` 处于 `RUNNING`，以为开机无头拦截已经生效，结果顽固进程照样直连泄漏。
- **根因**：`ProxyBridgeSvc.exe` 只是给非提权 GUI 用的本地命名管道后端（带 `PIPE_REJECT_REMOTE_CLIENTS`）；**没有 GUI 客户端连入时，核心 DLL 会卸载，服务仅空转待命、不加载任何规则**。
- **结构化解法**：无头开机防漏必须注册 `SYSTEM` 权限的计划任务，直接开机拉起 `ProxyBridge_CLI.exe --profile C:\ProgramData\ProxyBridge\safe-failclosed.pbprofile`（已固化在 [bootstrap/setup-windows.ps1](../bootstrap/setup-windows.ps1) 的 `-RegisterProxyBridgeTask`）。同时 [wnk-verify.py](../bin/wnk-verify.py) 把仅 `ProxyBridgeSvc.exe` 明确标为 `standby-svc-only`，不误报为 `active`。
- **验证**：`wnk verify --pretty` 中 `per_app_router.state` 必须为 `"active"`。

### 坑 3：Linux ProxyBridge eBPF 装完不工作，或在 WSL 里直接失败
- **现象**：Linux 跑完 ProxyBridge 安装脚本后服务日志一直打印 `Start at Boot is off: waiting for a window`，或在 WSL1/WSL2 里加载 eBPF 直接报错。
- **根因**：
  1. ProxyBridge Linux 版依赖 eBPF + cgroup v2，硬门槛为 **Kernel ≥ 5.11 + `/sys/kernel/btf/vmlinux` + `cgroup2fs`**，**不兼容 WSL1/WSL2**；
  2. 默认 systemd 服务未绑定 profile 时只等 GUI 窗口连接，处于待命空转。
- **结构化解法**：[bootstrap/setup-linux.sh](../bootstrap/setup-linux.sh) 与 [wnk-verify.py](../bin/wnk-verify.py) 启动即检测 WSL、BTF 与 `cgroup2fs`；无头服务器显式用 `sudo ProxyBridge --profile <safe-failclosed.pbprofile>` 启动。
- **验证**：`wnk verify --pretty` 核对 `btf_available: true`、`cgroup2: true`、`state: "active"`。

### 坑 4：ProxyBridge `.pbprofile` 规则顺序写反导致死循环 / 远控断联 / 回调失败
- **现象**：启用 ProxyBridge 后整机断网、代理 CPU 飙满、远控卡死，或 OAuth 登录回跳 `127.0.0.1` 失败；或者配置解析直接报错。
- **根因**：
  1. `ProxyConfigs[].Port` 必须是**字符串**（`"7897"`），写成整数会解析异常；
  2. 未把 `mihomo` / `sshd` / `tailscaled` / 远控进程 / 私有网段置顶 `DIRECT`，造成代理回环或失联；
  3. 开了 `LocalhostViaProxy: true` 把 `127.0.0.1` OAuth 回调送进了代理；
  4. 浏览器开启 DoH 后，ProxyBridge 嗅探不到明文 DNS，`TargetDomains` 规则会悄悄失效。
- **结构化解法**：[wnk-render.py](../bin/wnk-render.py) 自动按严格 7 层顺序生成 `.pbprofile`（代理内核 → SSH/Tailscale → 远控进程 → 私网/Tailscale CIDR → 远控/国内域 → 顽固 App UDP 443/STUN BLOCK → 顽固 App TCP PROXY），强制 `Port` 为字符串、`SendDomainToProxy: true`、`LocalhostViaProxy: false`。
- **验证**：运行 `wnk render --target proxybridge` 并核对首条规则为代理内核 `DIRECT`、UDP `BLOCK` 在 TCP `PROXY` 之前。

### 坑 5：macOS Antify 配成 SOCKS5 引发 `8.8.8.8:53` DNS 出口串线
- **现象**：macOS 上 Antify 上游选 `SOCKS5 127.0.0.1:7897` 时，目标 App 的 TCP 流量走了主 VPS，但远端 DNS 请求却跑到副 VPS，导致业务 IP 与 DNS 出口分裂。
- **根因**：Antify 在 SOCKS5 模式下会把 `remoteDNSServer: 8.8.8.8:53` 作为纯 IP UDP 包送进 `mihomo`；因为目标是纯 IP 而非域名，命中不了业务域名规则，直接落入兜底 `MATCH`（副 VPS）。
- **结构化解法**：
  1. **首选**：Antify 上游直接选 **`HTTP` `127.0.0.1:7897`**（纯 TCP 传域名给 `mihomo` 走主车道 DoH，还顺带天然阻断 UDP/QUIC）；
  2. **双保险**：[wnk-render.py](../bin/wnk-render.py) 在 `mihomo` 规则里默认置顶 `IP-CIDR,8.8.8.8/32,<AI-EGRESS>,no-resolve` 与 `1.1.1.1/32`，即便改回 SOCKS5 也不会串线。
  3. **安装坑**：新版 Homebrew 装第三方 tap 会报 `Refusing to load cask ... from untrusted tap`，需先审查再执行 `brew trust --cask cyberlesterr/antify/antify`。
- **验证**：检查 Antify 上游为 `HTTP` 且 `systemextensionsctl list | grep -i Antify` 为 `activated enabled`。

---

## 二、Tailscale 与局域网共存

### 坑 6：macOS 定时轮询 `Tailscale.app` 导致客户端每 15 秒重启闪断
- **现象**：macOS 上 Tailscale 规律性闪断重连，最初极易怀疑是和 Antify 网络扩展冲突。
- **根因**：在只装了 GUI 客户端的 macOS 上，`/Applications/Tailscale.app/Contents/MacOS/Tailscale` 是 **GUI 主程序二进制**；监控或状态脚本高频调用它查 `status --json`，会反复触发 macOS Tailscale App 重载。
- **结构化解法**：[wnk-verify.py](../bin/wnk-verify.py) 在 macOS 上**绝不调用 `/Tailscale.app/` 路径下的二进制**，改为只读解析 Tailscale 共享容器文件 `~/Library/Group Containers/group.*.io.tailscale.shared/WidgetStatusData.json`，零进程扰动。
- **验证**：`wnk verify --pretty` 中 `tailscale.source` 显示 `"widget-json-passive"`。

### 坑 7：全局 TUN + Tailscale Exit Node 互相套娃或直接把 Windows 搞断网
- **现象**：
  - 开了全局 TUN 后，Tailscale 流量被带到海外（局域网延迟飙到几百毫秒），或 Linux 上所有经 Tailscale 进来的 SSH/HTTP 来源 IP 都变成中枢自己；
  - Windows 版部分 `mihomo` 在 TUN 下加 `route-exclude-address` 会直接整机断网；
  - 本机已经跑 `mihomo` 分流，又顺手开了 Tailscale Exit Node，导致远控延迟暴涨或出口环路。
- **结构化解法**：全机统一 **`tun.enable: false`** + **`tailscale.forbid_exit_node: true`**；[wnk-verify.py](../bin/wnk-verify.py) 一旦检出 Exit Node 开启立即报 `tailscale-exit-loop` 阻断。
- **验证**：`wnk verify --gate` 零 `tailscale-exit-loop` 告警；`tailscale ping <peer>` 在局域网内显示直连（`via <LAN_IP>`）而非 `DERP`。

---

## 三、VPS 分流、`mihomo` 与 Fail-Closed 防泄漏

### 坑 8：Shell 配置文件里写 `if nc -z 127.0.0.1 7897` 导致 Fail-Open 裸奔泄漏
- **现象**：很多人习惯在 `.zshrc` / `.bashrc` 里写「先探测 7897 端口通不通，通才 `export HTTP_PROXY`」。一旦 `mihomo` 重启或抖动 1 秒，新开的终端或后台 Agent 就会悄悄不带代理、直接走本地宽带泄露真实 IP！
- **根因**：端口探测把「暂时不可用」降级成了「无代理直连」（Fail-Open）。此外同时导出 `ALL_PROXY=socks5://...` 还会让部分 CLI（如部分 Codex/HTTP 客户端）报错。
- **结构化解法**：[wnk-render.py](../bin/wnk-render.py) 生成**无条件固化**的 `HTTP_PROXY`/`HTTPS_PROXY` 且显式 `unset ALL_PROXY all_proxy`；[wnk-verify.py](../bin/wnk-verify.py) 主动扫描 `.zshenv`/`.zshrc`/`.bashrc`/`.profile`，抓到 `nc -z` 门控代理即报 `shell-proxy-fail-open` 阻断。
- **验证**：`wnk verify --live --gate` 会专门探测一个未监听死端口，确认返回连接失败而非直连偷跑。

### 坑 9：代理组混入 `DIRECT` 兜底，或 `google.com` 遮蔽了 `stun.l.google.com,REJECT`
- **现象**：
  - 主 VPS 短暂断连时，流量自动掉到 `DIRECT` 泄漏国内 IP；
  - 明明写了 `DOMAIN-SUFFIX,stun.l.google.com,REJECT`，WebRTC/STUN 探测却还是通的；
  - 登录 Google/Gemini 时 OAuth（`googleapis.com`/`gstatic.com`）走了副 VPS，对话走了主 VPS，触发异常风控。
- **根因**：规则自上而下首条命中，`google.com` 放在 `stun.l.google.com` 前面会直接吞掉 STUN 拦截；只配子域漏配 4 个 Google 根域会导致登录与 API 分裂。
- **结构化解法**：
  1. [wnk-render.py](../bin/wnk-render.py) 强制 `UDP 443` / `STUN` REJECT 置顶、Google 4 根域统一钉在主车道且位于 `MATCH` 之前、所有业务组零 `DIRECT`；
  2. [wnk-verify.py](../bin/wnk-verify.py) 静态检查 `google-stun-shadowed` 与 `google-rules-unpinned`，并调用回环控制器 `/proxies` 遍历核查 `group-direct-fallback`。
- **验证**：`wnk verify --gate` 全部通过。

### 坑 10：新版 `mihomo` 废弃顶层 `global-client-fingerprint`，与热重载/防篡改锁冲突
- **现象**：升级新版 `mihomo` 后 `mihomo -t` 报错 `global-client-fingerprint configuration is removed`；或者代理软件重启后配置被悄悄覆盖漂移。
- **根因**：新版要求把 `client-fingerprint: chrome` 写到每个节点对象下；没有文件不可变锁时 GUI 客户端或守护进程容易改写配置。
- **结构化解法**：[wnk-render.py](../bin/wnk-render.py) 默认按节点写 `client-fingerprint: chrome`；修改完后跑 `mihomo -t` → `wnk lock-config`（macOS `chflags uchg` / Linux `chattr +i` / Windows `attrib +R`）→ 调回环 `PUT /configs?force=true` 验证返回 `204` 零停机热重载（注意保持原文件 LF/CRLF）。

---

## 四、防失联、浏览器卫生与跨平台系统坑

### 坑 11：远程改系统代理一不小心把机器改失联（含 Windows CIDR 通配符坑）
- **现象**：经 SSH 或向日葵改远端机器的系统代理，结果代理端口没起、或者向日葵域名没写进旁路、或者把 `192.168.1.0/24` 直接塞进 Windows `ProxyOverride`（WinINet 不认 CIDR），导致远控瞬间断开救不回来。
- **结构化解法**：所有系统代理写入走 [wnk-safe-apply.py](../bin/wnk-safe-apply.py)：
  1. 先查 `127.0.0.1:<port>` 真在监听；
  2. 先写旁路白名单并**回读校验**远控域名齐全，Windows 自动把 IPv4 CIDR 精确展开为 WinINet `*` 通配符（绝不把 `/24` 放大成 `/8`）；
  3. 先落盘原子快照、等脱离终端的 60 秒守护进程写好 `ready` 信号才动手改；
  4. `confirm` 强制要求从**新终端或新 SSH 连接**执行，60 秒未确认自动全量还原。

### 坑 12：Chrome 托管策略写错键名 `WebRtcIPHandlingPolicy`，以及 Linux 漏锁 Chromium 目录
- **现象**：按网上旧教程配了 `WebRtcIPHandlingPolicy`，打开 `chrome://policy` 却显示未知策略（完全没生效）；或者 Linux 只改了 `/etc/opt/chrome/policies/managed` 漏了 `/etc/chromium/policies/managed`。
- **根因**：现代 Chrome 真实策略键是 **`WebRtcIPHandling`**，配合 **`WebRtcIPHandlingUrl`** 仅对本机/局域网放行，同时关闭 `DnsOverHttpsMode = off`。
- **结构化解法**：[wnk-safe-apply.py](../bin/wnk-safe-apply.py) 的 `chrome-policy` 直接生成正确策略 JSON；[wnk-verify.py](../bin/wnk-verify.py) 检查全部策略目录，命中旧键即报 `browser-webrtc-invalid-key`。

### 坑 13：Windows 特色四连坑（Fake Python、OpenSSH 管理员密钥、Schannel 吊销校验、`cmd` timeout）
- **现象与解法**：
  1. **Fake `python3`**：Windows PATH 里的 `WindowsApps\python3.exe` 会弹出微软商店。所有脚本（[wnk](../bin/wnk)、[wnk-mesh.py](../bin/wnk-mesh.py)、[setup-windows.ps1](../bootstrap/setup-windows.ps1)）显式跳过 `WindowsApps`。
  2. **OpenSSH 管理员公钥不生效**：管理员账号登录时 `sshd` 忽略 `~/.ssh/authorized_keys`，只读 `C:\ProgramData\ssh\administrators_authorized_keys`，且权限必须只留 `Administrators` 和 `SYSTEM`。[wnk-mesh.py](../bin/wnk-mesh.py) 使用不受系统语言影响的 SID（`*S-1-5-32-544:F`、`*S-1-5-18:F`）自动修 ACL。
  3. **`curl.exe` 报 `CRYPT_E_REVOCATION_OFFLINE` (0x80092013)**：Windows Schannel 经本地 HTTP 代理查证书吊销列表失败，下载时加 `--ssl-no-revoke`。
  4. **非交互 SSH `cmd` 跑 `timeout /t` 报错**：改用 Python `time.sleep` 或 `ping -n`。

### 坑 14：多机 SSH 局域网/Tailscale 自动切换的 3 个隐形坑
- **现象与解法**：
  1. **只用 TCP `connect()` 探测端口 22 会误判**：TUN/沙箱网络层会对任意地址先回 TCP SYN-ACK。[wnk-ssh-reach.py](../bin/wnk-ssh-reach.py) 在 22 端口主动发 `SSH-2.0-wnk-reach` 并验证收到 `SSH-` 服务端横幅。
  2. **OpenSSH 10 `PerSourcePenalties` 误封**：每次 SSH 都探测端口 22 且不登录就断开，会触发 macOS/Linux OpenSSH 10 临时拉黑源 IP。[wnk-ssh-reach.py](../bin/wnk-ssh-reach.py) 做原子缓存（通 60 秒 / 不通 20 秒），大幅降低探测频率。
  3. **换局域网段后 `/etc/hosts` 残留旧 IP**：导致机器本地 `ssh <本机名>` 解析到旧网段报 `No route to host`。[wnk-mesh.py](../bin/wnk-mesh.py) 默认写入 `Host <本机名> → 127.0.0.1` 兜底；另外 macOS 探测脚本优先用 `/usr/bin/python3` 避免 Homebrew Python 走代理时证书链校验报错。

---

## 五、深度工程化加固阶段踩过的 5 个进阶大坑

### 坑 15：受保护域名之前放了 `IP-CIDR` / `DOMAIN-KEYWORD`，隐式触发 DNS 或抢先遮蔽
- **现象**：明明把 `openai.com`/`google.com`/`claude.ai` 写进了主车道，却在运行态发现前置某条 `IP-CIDR` 或 `DOMAIN-KEYWORD` 抢先命中或触发了非预期 DNS 解析（而且 `mihomo` 的 `/rules` API 还不回显 `no-resolve` 标记）。
- **根因**：规则自上而下匹配，任何位于受保护 AI/Google 核心域之前的 `IP-CIDR`、`IP-CIDR6` 或宽泛 `DOMAIN-KEYWORD` 都会破坏域名锁定隔离。
- **结构化解法**：[wnk-render.py](../bin/wnk-render.py) 强制执行**四段强顺序铁律**：① 顶层 QUIC/STUN REJECT 与本地/远控域名白名单 → ② 受保护 AI 与 Google 四根域 → ③ **全部 `IP-CIDR`/`IP-CIDR6` 统一下移到此层** → ④ 国内直连与 `MATCH`。同时 [wnk-verify.py](../bin/wnk-verify.py) 主动拦截 `cidr-or-keyword-before-protected`。

### 坑 16：多跳间接 `DIRECT`/`COMPATIBLE`/`PASS` 回落与双实例控制口错配
- **现象**：
  1. 只查顶层代理组里有没有 `DIRECT`，会漏掉 `A → B → DIRECT`（或 `COMPATIBLE` / `PASS` / `PassRule`）这类多跳隐性直连，以及代理组自环；
  2. 同机同时运行主分流代理与辅助代理时，控制口可能连到了另一个实例，误把别家进程的 `ipv6: false` 当成当前端口的状态。
- **结构化解法**：[wnk-verify.py](../bin/wnk-verify.py) 升级为**三色 DFS 全拓扑校验**（抓直接/间接直连回落与环路 `proxy-topology-cycle`），并先核对 `/configs` 的 `mode == "rule"`（`mihomo-mode-not-rule`）和入站端口归属（`controller-port-mismatch`）后才采信运行态。

### 坑 17：macOS Tailscale 仅读 `WidgetStatusData.json` 可能滞后，纯内核双栈路由才是零副作用权威
- **现象**：不用 `Tailscale.app` 二进制后避免了 15 秒重启，但如果只读 `WidgetStatusData.json`，偶尔会遇缓存滞后；而只查 IPv4 `route -n get 1.1.1.1` 又会漏掉 IPv6 单栈走 Exit Node 的逃逸（且无 IPv6 默认路由时 `route -n get -inet6` 返回 `rc=0` + 空输出 + stderr `not in table`）。
- **结构化解法**：[wnk-verify.py](../bin/wnk-verify.py) 在 macOS 上优先通过 `ifconfig`（前后双读防新建 `utun` 竞态）+ `route -n get 1.1.1.1` + `route -n get -inet6 2606:4700:4700::1111` 做**纯内核双栈只读核验**，零进程唤起且权威实时。

### 坑 18：Linux `sudo bash ~/...` 路径展开、`verge-mihomo` 命名差与 PowerShell `-eq` 大小写陷阱
- **现象**：
  1. Linux 上执行 `sudo bash ~/.local/share/fix.sh` 时 `~` 可能在 root 环境展开为 `/root/...` 报找不到文件；
  2. 很多 Ubuntu 机器装的是 `/usr/bin/verge-mihomo` 而非 `mihomo`，脚本硬编码 `mihomo -t` 会报 127 并触发自动回滚复锁 `chattr +i`，看似跑完实则配置纹丝未动；
  3. Windows PowerShell 默认 `-eq` 大小写不敏感，比对 `mihomo` 规则目标（运行态严格区分大小写）时须用 **`-ceq`**。
- **结构化解法**：`sudo` 跨权限命令统一写绝对路径；Linux 引导脚本自动探测 `verge-mihomo || mihomo`，且修改不可变文件务必配 `trap cleanup EXIT` 保证退出必复锁 `chattr +i`。

### 坑 19：桌面悬浮小组件多开重复副本 & 15 秒高频轮询风暴
- **现象**：
  1. macOS 菜单栏/悬浮小组件既配了 `LaunchAgent` 开机自启，又手动 `open -a` 过一次，如果程序没有单实例检查，就会同时跑 2 个重复副本占满菜单栏；
  2. 小组件缩回后台后还按 15 秒固定频率探测，若连了多机每天会制造数千次 SSH 审计日志噪音与频繁唤醒。
- **结构化解法**：
  1. [wnk-ui.py](../bin/wnk-ui.py) 内置跨平台单实例文件锁（重复运行直接复用已有回环端口不双开），原生 macOS 小组件模板 [WardWidget.swift](../widgets/macos/WardWidget.swift) 内置 `NSRunningApplication` 单实例保护；
  2. 采用**窗口可见性自适应轮询**：可见时 **30 秒**刷新、隐藏/后台时降频至 **120 秒**、重新展开且距上次成功超过 10 秒时立刻补刷一次。
