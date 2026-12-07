(() => {
  "use strict";

  const I18N = {
    zh: {
      subtitle: "单机结界终端 · 127.0.0.1 本地离线运行",
      themeNight: "夜间终端",
      themeAtelier: "日间学园",
      btnOffline: "离线巡检",
      btnLive: "在线出口实测",
      teleMachine: "主机 / 系统",
      teleProxy: "本机分流口",
      teleEgress: "固定主出口",
      teleRouter: "按应用透明代理",
      teleTailscale: "Tailscale 状态",
      teleFuse: "60s 保险丝",
      issuesTitle: "检测到阻断项与修复提示",
      emptyTitle: "本机尚未初始化 machine.json",
      emptyDesc: "未找到单机配置文件。先运行下面任一条独立引导命令（只生成配置与预览，不会改你正在用的网络）：",
      hygieneTitle: "防漏结界核验矩阵",
      colCheck: "核验项",
      colState: "状态",
      colDetail: "实测明细",
      opsTitle: "回溯保险丝与可选多机互联",
      fuseSubTitle: "60 秒防失联保险丝",
      liveSubTitle: "在线出口与 Fail-Closed 实测",
      liveHint: "点击右上角「在线出口实测」验证出口归属国家与死端口断流。",
      meshSubTitle: "第二层 · 可选多机 SSH 互联",
      previewTitle: "脱敏配置模板实时预览",
      btnCopy: "复制配置",
      copied: "已复制",
      footerNote: "只读回环控制台 · 绝不外发凭据或回传确认令牌 · 断网可用",
      wardOkTitle: "结界安定 · 单机防漏门禁全通",
      wardOkDialogue: "本地分流口、规则顺序、无全局 TUN 与按应用透明代理均处于安全状态，可以安心开工。",
      wardAlertTitle: "结界警戒 · 发现需处理的阻断项",
      wardAlertDialogue: "以下阻断项可能引发出口漂移或 IP 泄漏，请按下方清单逐条修复后再重新巡检。",
      wardUnconfTitle: "等待展开结界 · 尚未初始化本机配置",
      wardUnconfDialogue: "先在本机执行 bootstrap 引导脚本生成 ~/.config/workstation-net-kit/machine.json，再回来刷新即可。",
      loadingLive: "正在通过本机代理探测 Cloudflare 出口归属国与死端口断流…",
      meshOff: "当前为单机独立模式（Layer 2 未启用）。当你有第 2 台电脑时，在 machine.json 开启 mesh.enabled 并配置本地 peers.conf 即可。",
    },
    en: {
      subtitle: "Standalone Network Ward · 127.0.0.1 Offline-Ready",
      themeNight: "Night Terminal",
      themeAtelier: "Atelier Light",
      btnOffline: "Offline Check",
      btnLive: "Live Egress Probe",
      teleMachine: "Host / OS",
      teleProxy: "Local Proxy",
      teleEgress: "Pinned Egress",
      teleRouter: "Per-App Router",
      teleTailscale: "Tailscale",
      teleFuse: "60s Fuse",
      issuesTitle: "Blocking Issues & Recovery",
      emptyTitle: "machine.json Not Initialized Yet",
      emptyDesc: "No standalone config found on this host. Run one of the safe-preview bootstrap scripts below first:",
      hygieneTitle: "Anti-Leak Hygiene Matrix",
      colCheck: "Check",
      colState: "State",
      colDetail: "Observed Detail",
      opsTitle: "Rollback Fuse & Optional Mesh",
      fuseSubTitle: "60-Second Rollback Safety Fuse",
      liveSubTitle: "Live Egress & Fail-Closed Probe",
      liveHint: "Click Live Egress Probe to check outbound country code and dead-port fail-closed behavior.",
      meshSubTitle: "Layer 2 · Optional Multi-Machine SSH",
      previewTitle: "Sanitized Config Preview",
      btnCopy: "Copy Config",
      copied: "Copied",
      footerNote: "Read-only loopback console · Never exposes secrets or fuse tokens · Works offline",
      wardOkTitle: "Ward Stable · All Gates Passed",
      wardOkDialogue: "Local split proxy, anti-leak rule ordering, zero global TUN, and per-app routing are all healthy.",
      wardAlertTitle: "Ward Alert · Blocking Issues Detected",
      wardAlertDialogue: "Resolve the blocking items below before trusting this host for pinned AI traffic.",
      wardUnconfTitle: "Awaiting Initialization · No Local Config",
      wardUnconfDialogue: "Run the OS bootstrap script once to create ~/.config/workstation-net-kit/machine.json, then refresh.",
      loadingLive: "Probing Cloudflare trace country and dead-port fail-closed guard…",
      meshOff: "Standalone mode active (Layer 2 disabled). Enable mesh.enabled in machine.json when adding a 2nd machine.",
    },
  };

  let lang = localStorage.getItem("wnk-lang") || "zh";
  let theme = localStorage.getItem("wnk-theme") || "atelier";
  let lastStatus = null;
  let activePreviewTarget = "mihomo";

  const $ = (id) => document.getElementById(id);

  function t(key) {
    return (I18N[lang] && I18N[lang][key]) || I18N.zh[key] || key;
  }

  function applyTheme(next) {
    theme = next;
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("wnk-theme", theme);
    $("theme-label").textContent = theme === "atelier" ? t("themeNight") : t("themeAtelier");
  }

  function applyLang(next) {
    lang = next;
    document.documentElement.lang = lang === "zh" ? "zh-CN" : "en";
    localStorage.setItem("wnk-lang", lang);
    $("btn-lang").textContent = lang === "zh" ? "EN" : "中文";
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      const k = el.getAttribute("data-i18n");
      if (k) el.textContent = t(k);
    });
    $("theme-label").textContent = theme === "atelier" ? t("themeNight") : t("themeAtelier");
    if (lastStatus) renderStatus(lastStatus);
  }

  function setBusy(busy, liveMode) {
    $("btn-offline").disabled = busy;
    $("btn-live").disabled = busy;
    if (busy && liveMode) {
      $("ward-dialogue").textContent = t("loadingLive");
    }
  }

  function badgeEl(kind, text) {
    const span = document.createElement("span");
    span.className = `badge badge-${kind}`;
    span.textContent = text;
    return span;
  }

  function renderHygieneRows(rep) {
    const tbody = $("hygiene-tbody");
    tbody.textContent = "";
    const mc = rep.mihomo_config;
    const ml = rep.mihomo || {};
    const rows = [
      [
        lang === "zh" ? "本地分流端口 & 回环控制口" : "Local Proxy & Loopback Controller",
        ml.listening && ml.controller_loopback !== false && ml.controller_ok ? "ok" : "danger",
        `127.0.0.1:${ml.port || "?"} (${ml.listening ? "LISTENING" : "DOWN"}) · ctrl=${ml.controller_ok ? "OK" : (ml.controller_loopback === false ? "EXPOSED" : "OFF")}`,
      ],
      [
        lang === "zh" ? "全局 TUN 禁用 & 双关 IPv6" : "Global TUN Off & IPv6 Disabled",
        mc && mc.tun_enabled !== true && mc.ipv6_disabled !== false ? "ok" : (mc ? "danger" : "warn"),
        mc ? `tun=${String(mc.tun_enabled)} · ipv6_disabled=${String(mc.ipv6_disabled)}` : "mihomo config not found",
      ],
      [
        lang === "zh" ? "固定出口组 & 零 DIRECT 兜底" : "Pinned Egress & Zero DIRECT Fallback",
        ml.controller_ok && ml.pinned_ok && (ml.alive_nodes || 0) >= 1 && !(ml.direct_fallback_groups || []).length ? "ok" : (ml.controller_ok ? "danger" : "muted"),
        ml.controller_ok
          ? `${ml.pinned_group} -> ${ml.pinned_now || "?"} (alive=${ml.alive_nodes || 0}, direct_leaks=${(ml.direct_fallback_groups || []).length})`
          : (lang === "zh" ? "控制口未响应" : "Controller unreachable"),
      ],
      [
        lang === "zh" ? "QUIC / STUN 置顶拦截 & Google 4 根域" : "QUIC/STUN Top Block & 4 Google Roots",
        mc && mc.quic_udp443_reject && mc.stun_udp_reject && !mc.google_stun_shadowed && !(mc.missing_google_pinned || []).length ? "ok" : (mc ? "danger" : "warn"),
        mc
          ? `quic=${mc.quic_udp443_reject} · stun=${mc.stun_udp_reject} · shadowed=${mc.google_stun_shadowed} · missing_google=${(mc.missing_google_pinned || []).length}`
          : "—",
      ],
      [
        lang === "zh" ? "海外 DNS 防漏 & GEOIP no-resolve" : "DNS Leak Guard & GEOIP no-resolve",
        mc && !mc.dns_local_plain && mc.geoip_cn_no_resolve !== false ? "ok" : (mc ? "danger" : "warn"),
        mc ? `local_plain_dns=${mc.dns_local_plain} · geoip_cn_no_resolve=${mc.geoip_cn_no_resolve}` : "—",
      ],
      [
        lang === "zh" ? "远控白名单直连" : "Remote-Desktop Direct Bypass",
        mc && !(mc.missing_remote_bypass || []).length ? "ok" : (mc ? "danger" : "warn"),
        mc ? ((mc.missing_remote_bypass || []).length ? `missing: ${mc.missing_remote_bypass.join(", ")}` : "All required domains DIRECT") : "—",
      ],
      [
        lang === "zh" ? "Shell 无条件 Fail-Closed" : "Unconditional Fail-Closed Shell Env",
        !(rep.shell_fail_open || []).length ? "ok" : "danger",
        (rep.shell_fail_open || []).length ? `nc -z guard found (${rep.shell_fail_open.length})` : "No nc -z fail-open guards",
      ],
      [
        lang === "zh" ? "按应用透明代理（Antify / ProxyBridge）" : "Per-App Router (Antify / ProxyBridge)",
        rep.per_app_router && (rep.per_app_router.state === "active" || rep.per_app_router.state === "not-configured") ? "ok" : "warn",
        rep.per_app_router ? `${rep.per_app_router.kind} · state=${rep.per_app_router.state}` : "—",
      ],
    ];

    rows.forEach(([label, state, detail]) => {
      const tr = document.createElement("tr");
      const td1 = document.createElement("td");
      td1.textContent = label;
      const td2 = document.createElement("td");
      td2.appendChild(badgeEl(state, state === "ok" ? "PASS" : (state === "danger" ? "BLOCK" : state.toUpperCase())));
      const td3 = document.createElement("td");
      td3.className = "mono";
      td3.textContent = detail;
      tr.append(td1, td2, td3);
      tbody.appendChild(tr);
    });
  }

  function renderStatus(data) {
    lastStatus = data;
    const banner = $("ward-banner");
    const fuse = data.fuse || { status: "idle" };
    $("val-fuse").textContent = fuse.status === "armed" ? `armed (${fuse.remaining_sec}s)` : fuse.status;
    $("fuse-detail").textContent =
      fuse.status === "armed"
        ? (lang === "zh" ? `保险丝武装中，剩余约 ${fuse.remaining_sec} 秒未确认将自动回滚。` : `Fuse armed: auto-rollback in ~${fuse.remaining_sec}s unless confirmed in a fresh session.`)
        : fuse.status === "rollback_failed"
          ? (lang === "zh" ? `上次还原有报错：${(fuse.errors || []).join("; ")}，请运行 wnk recover-if-expired。` : `Rollback had errors: ${(fuse.errors || []).join("; ")}`)
          : (lang === "zh" ? `当前状态：${fuse.status}（每次改系统代理均经 60 秒独立守护保护）。` : `Status: ${fuse.status} (all OS proxy mutations run under a detached 60s fuse).`);

    renderMesh(data.mesh || { enabled: false, peers: [] });

    if (!data.configured || !data.report) {
      banner.setAttribute("data-state", "unconfigured");
      $("ward-title").textContent = t("wardUnconfTitle");
      $("ward-dialogue").textContent = t("wardUnconfDialogue");
      $("ward-stamp").className = "stamp stamp-warn";
      $("ward-stamp").textContent = "INIT NEEDED";
      $("val-machine").textContent = `${data.host} (${data.platform})`;
      $("val-proxy").textContent = "—";
      $("val-egress").textContent = "—";
      $("val-router").textContent = "—";
      $("val-tailscale").textContent = "—";
      $("issues-panel").hidden = true;
      $("empty-onboarding").hidden = false;
      $("hygiene-tbody").innerHTML = "";
      return;
    }

    $("empty-onboarding").hidden = true;
    const rep = data.report;
    const ml = rep.mihomo || {};
    const ts = rep.tailscale || {};
    const rt = rep.per_app_router || {};

    $("val-machine").textContent = `${rep.machine} (${rep.platform})`;
    $("val-proxy").textContent = ml.listening ? `:${ml.port} LISTENING` : `:${ml.port} DOWN`;
    $("val-egress").textContent = ml.pinned_now ? `${ml.pinned_group} → ${ml.pinned_now}` : (ml.pinned_group || "—");
    $("val-router").textContent = `${rt.kind || "none"} (${rt.state || "—"})`;
    const tsSrc = ts.source === "widget-json-passive" ? "passive" : (ts.source || "cli");
    $("val-tailscale").textContent = !ts.installed
      ? "not installed"
      : `${tsSrc} / exit ${ts.exit_active ? "ON" : "off"}`;

    $("checked-at").textContent = new Date((rep.timestamp || Date.now() / 1000) * 1000).toLocaleTimeString();

    if (rep.ok) {
      banner.setAttribute("data-state", "ok");
      $("ward-title").textContent = t("wardOkTitle");
      $("ward-dialogue").textContent = t("wardOkDialogue");
      $("ward-stamp").className = "stamp stamp-ok";
      $("ward-stamp").textContent = "ALL CLEAR";
      $("issues-panel").hidden = true;
    } else {
      banner.setAttribute("data-state", "alert");
      $("ward-title").textContent = t("wardAlertTitle");
      $("ward-dialogue").textContent = (rep.issues && rep.issues[0] && rep.issues[0].message) || t("wardAlertDialogue");
      $("ward-stamp").className = "stamp stamp-danger";
      $("ward-stamp").textContent = `${rep.blocking_count} BLOCKING`;
      $("issues-panel").hidden = false;
      $("issues-count").textContent = String(rep.issues.length);
      const list = $("issues-list");
      list.textContent = "";
      rep.issues.forEach((iss) => {
        const li = document.createElement("li");
        li.className = "issue-row";
        const code = document.createElement("span");
        code.className = "issue-code";
        code.textContent = iss.code;
        const msg = document.createElement("span");
        msg.textContent = iss.message;
        li.append(code, msg);
        list.appendChild(li);
      });
    }

    if (rep.live_egress) {
      const lv = rep.live_egress;
      $("live-detail").textContent = lv.ok
        ? `Cloudflare loc=${lv.country} (expected=${lv.expected_country || "any"}) · fail_closed_dead_port=${lv.fail_closed_ok ? "PASS" : "LEAK!"}`
        : `Live probe failed (${lv.error || "network error"}) · fail_closed_dead_port=${lv.fail_closed_ok ? "PASS" : "LEAK!"}`;
    }

    renderHygieneRows(rep);
  }

  function renderMesh(mesh) {
    const box = $("mesh-content");
    box.textContent = "";
    if (!mesh.enabled) {
      $("mesh-badge").className = "badge badge-muted";
      $("mesh-badge").textContent = "Standalone";
      box.textContent = t("meshOff");
      return;
    }
    $("mesh-badge").className = "badge badge-ok";
    $("mesh-badge").textContent = `${mesh.count} peers`;
    if (!mesh.peers || !mesh.peers.length) {
      box.textContent = mesh.error || `peers.conf empty or missing (${mesh.missing_file || ""})`;
      return;
    }
    const ul = document.createElement("ul");
    ul.className = "peer-list";
    mesh.peers.forEach((p) => {
      const li = document.createElement("li");
      li.className = "peer-row mono";
      const left = document.createElement("span");
      left.textContent = p.name;
      const right = document.createElement("span");
      right.textContent = p.ts_ip ? `${p.lan_ip} / TS ${p.ts_ip}` : p.lan_ip;
      li.append(left, right);
      ul.appendChild(li);
    });
    box.appendChild(ul);
  }

  async function fetchStatus(live) {
    setBusy(true, live);
    try {
      const resp = await fetch(`/api/status?live=${live ? "1" : "0"}`, { cache: "no-store" });
      const data = await resp.json();
      renderStatus(data);
    } catch (err) {
      $("ward-banner").setAttribute("data-state", "alert");
      $("ward-title").textContent = "Console API Error";
      $("ward-dialogue").textContent = String(err);
    } finally {
      setBusy(false, false);
    }
  }

  async function loadPreview(target) {
    activePreviewTarget = target;
    document.querySelectorAll(".tab").forEach((btn) => {
      const active = btn.getAttribute("data-target") === target;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    $("preview-code").textContent = "Loading…";
    try {
      const resp = await fetch(`/api/preview?target=${encodeURIComponent(target)}`, { cache: "no-store" });
      const data = await resp.json();
      if (!data.ok) throw new Error(data.error || "preview failed");
      $("preview-meta").textContent = `${data.filename}  ·  source: ${data.source}  (secrets redacted)`;
      $("preview-code").textContent = data.content;
    } catch (err) {
      $("preview-code").textContent = `Error: ${err}`;
    }
  }

  $("btn-theme").addEventListener("click", () => applyTheme(theme === "atelier" ? "night" : "atelier"));
  $("btn-lang").addEventListener("click", () => applyLang(lang === "zh" ? "en" : "zh"));
  $("btn-offline").addEventListener("click", () => fetchStatus(false));
  $("btn-live").addEventListener("click", () => fetchStatus(true));

  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => loadPreview(btn.getAttribute("data-target")));
  });

  $("btn-copy-preview").addEventListener("click", async () => {
    const text = $("preview-code").textContent || "";
    try {
      await navigator.clipboard.writeText(text);
      $("btn-copy-preview").textContent = t("copied");
      setTimeout(() => { $("btn-copy-preview").textContent = t("btnCopy"); }, 1400);
    } catch (_) {
      $("btn-copy-preview").textContent = "Select & Ctrl+C";
    }
  });

  applyTheme(theme);
  applyLang(lang);
  fetchStatus(false);
  loadPreview(activePreviewTarget);
})();
