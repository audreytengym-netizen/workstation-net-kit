# VPS 分流、`mihomo` 固定出口与防泄漏指南

> 目标：让 AI 工具（OpenAI / Codex / Gemini / Google OAuth / Claude）始终拥有**单一、稳定、低延迟、零泄漏**的出口 IP，同时把大带宽下载与常规浏览分流到副节点，且全链路 Fail-Closed。

---

## 一、三车道 + 直连 + 拦截设计

| 车道 | 代理组类型 | 建议拓扑 | 负责业务 | 核心铁律 |
|---|---|---|---|---|
| **`AI-EGRESS`**（主固定车） | `Selector → Fallback` | **同一台 VPS** 部署多协议（如 `Hysteria2` 首选 + `VLESS-Reality/443` 备选） | `openai.com`、`chatgpt.com`、`oaistatic.com`、`oaiusercontent.com`、`gemini.google.com`、`aistudio.google.com`、`generativelanguage.googleapis.com` 及 4 个 Google 根域（`google.com`/`googleapis.com`/`gstatic.com`/`googleusercontent.com`） | 组内只有**同一出口 IP**；**绝不加 `DIRECT`**；海外 DoH 钉在 `#AI-EGRESS` |
| **`MEDIA`**（辅带宽车） | `Fallback` | 第二台大带宽 VPS 首选，主 VPS 热备 | 常规海外网页、文档、软件包、视频（`MATCH,MEDIA`） | 同样**不含 `DIRECT`**，把大流量与主 AI 通道物理隔离 |
| **`CLEAN-AI`**（可选洁净车） | `Selector` / `dialer-proxy` | 住宅/洁净出口，晚高峰直连丢包时通过 `dialer-proxy: AI-EGRESS` 经主 VPS 中转 | `anthropic.com`、`claude.ai`、`claude.com` 等高风控域 | 严格仅限指定域，不放通用 DNS 和遥测流量污染 IP |
| **`DIRECT`**（直连道） | 内置 `DIRECT` | 物理网卡直出路由器 | 局域网、`100.64.0.0/10`、`*.ts.net`、远控白名单、国内模型与 `GEOIP,CN,DIRECT,no-resolve` | 绝不走代理，保证内网 2.5G 带宽与远控零卡顿 |
| **`REJECT`**（防漏拦截） | 内置 `REJECT` | **置顶于所有域名规则之前** | `UDP 443` (QUIC)、`UDP 3478/5349/19302`、`stun.l.google.com`、`stun.cloudflare.com` | 必须排在 `google.com` 上方，防规则遮蔽 |

---

## 二、为什么主车道要「同 IP 多协议热备」？

单条 UDP 协议（如 Hysteria2）在晚高峰容易被运营商限速或 QOS 丢包；但如果把两台不同 IP 的 VPS 塞进 `url-test` 自动切换，AI 账号就会在几分钟内频繁切换出口 IP / ASN 触发风控。

**最优解法**：在主 VPS 上同时跑 **Hysteria2（首选，低延迟）+ VLESS/TCP 443（备用，抗 UDP 限速）**，放进同一个 `Fallback` 组。协议抖动时秒切 TCP，但对外呈现的**出口 IP 纹丝不动**。

---

## 三、住宅节点晚高峰丢包怎么办？—— `dialer-proxy` 链式中转

很多高纯净度住宅节点直连回国链路很差（晚高峰丢包、高延迟、`IncompleteRead`）。在 `mihomo` 里只需给住宅节点加一行 `dialer-proxy`（见 [templates/vps-nodes.example.yaml](../templates/vps-nodes.example.yaml)）：

```yaml
- name: "vps-clean-residential"
  type: socks5
  server: 192.0.2.30      # 你的住宅节点地址
  port: 1080
  username: "REPLACE_WITH_USER"
  password: "REPLACE_WITH_PASSWORD"
  dialer-proxy: "AI-EGRESS"
```
效果：去程走优质线路 VPS 隧道，落地出口保持住宅 IP 纯净度。

---

## 四、配置防漂移锁与零停机热重载

代理 GUI 或后台脚本重启时常会悄悄改写 `config.yaml`。推荐使用「校验 → 上锁 → 热重载」标准流程：

```bash
# 1. 解锁（若已锁定）
wnk unlock-config ~/.config/mihomo-split/config.yaml

# 2. 用 mihomo -t 校验语法（Linux 若装的是 verge-mihomo 请改用 verge-mihomo -t；新版按节点写 client-fingerprint: chrome）
MIHOMO_BIN="$(command -v verge-mihomo || command -v mihomo)"
"$MIHOMO_BIN" -t -f ~/.config/mihomo-split/config.yaml

# 3. 上不可变/只读锁（macOS: chflags uchg | Linux: chattr +i | Windows: attrib +R）
wnk lock-config ~/.config/mihomo-split/config.yaml

# 4. 经回环控制口零停机热重载（注意 --noproxy '*' 避免绕自己，用双引号展开 $HOME，成功返回 HTTP 204）
curl --noproxy '*' -i -X PUT "http://127.0.0.1:9090/configs?force=true" \
  -H "Authorization: Bearer <你的本地secret>" \
  -H "Content-Type: application/json" \
  -d "{\"path\":\"$HOME/.config/mihomo-split/config.yaml\"}"
```

> **Windows 提醒**：编辑 `config.yaml` 时保留原始换行符（LF/CRLF 一致），改完恢复 `attrib +R`。

---

## 五、防漏卫生 6 条硬标准（`wnk verify --gate` 自动核查）

1. **双关 IPv6**：`mihomo` 写 `ipv6: false`，宿主机关闭公网 IPv6。
2. **控制口仅回环**：`external-controller` 只能绑 `127.0.0.1:<port>`，禁止 `0.0.0.0`。
3. **无条件 Shell 环境变量**：`.zshenv`/`.zshrc`/`.bashrc` 无条件导出 `HTTP_PROXY` / `HTTPS_PROXY` 并 `unset ALL_PROXY all_proxy`，**严禁**写 `if nc -z 127.0.0.1 7897`。
4. **海外 DNS 不落本地**：`dns.nameserver` 全部走隧道 DoH（`#AI-EGRESS`），`GEOIP,CN,DIRECT,no-resolve` 必须带 `no-resolve`。
5. **浏览器真策略键**：使用 `WebRtcIPHandling = disable_non_proxied_udp` + `WebRtcIPHandlingUrl` 放行本机/局域网 + `DnsOverHttpsMode = off`（不要写已被 Chrome 废弃的 `WebRtcIPHandlingPolicy`；Linux 须同时部署 `/etc/opt/chrome/policies/managed` 与 `/etc/chromium/policies/managed`）。
6. **时区统一**：UTC+8 环境建议统一为 `Asia/Singapore`（Windows：`Singapore Standard Time`）。
