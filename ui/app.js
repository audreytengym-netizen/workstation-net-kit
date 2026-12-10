(() => {
  "use strict";

  const VISIBLE_POLL_MS = 30000;
  const HIDDEN_POLL_MS = 120000;
  const STALE_REFOCUS_MS = 10000;

  const MASCOT_SRC = {
    ok: "/assets/cat-ok.jpg",
    setup: "/assets/cat-setup.jpg",
    alert: "/assets/cat-alert.jpg",
  };

  const SETUP_ONLY_CODES = new Set([
    "mihomo-config-missing",
    "proxy-down",
    "per-app-router-inactive",
  ]);

  const I18N = {
    zh: {
      bridgeTag: "舰桥组件",
      ctaGoSetup: "去完成傻瓜配置",
      btnLiveProbe: "实网测速",
      btnLiveProbing: "测速中…",
      navOverview: "守护总览",
      navSetup: "傻瓜配置",
      navInspect: "核验与配置",
      pipelineTitle: "网络分流链路",
      pipeLocal: "本机",
      pipeProxy: "分流口",
      pipeEgress: "固定出口",
      telemetryTitle: "核心运行指标",
      teleProxy: "本机分流口",
      teleEgress: "固定主出口",
      teleRouter: "按应用透明代理",
      teleTailscale: "Tailscale 直连",
      teleFuse: "60 秒防锁死保险丝",
      teleLive: "在线实测结果",
      emptyTitle: "尚未初始化本机配置",
      emptyDesc: "本机还没有 machine.json，可以直接点「傻瓜配置」一键初始化，或运行引导脚本：",
      issuesTitle: "检测到异常项",
      todoTitle: "待完成配置项",
      stepEnvTitle: "检查并安装必需组件",
      stepVpsTitle: "填写你的 VPS 节点",
      vpsFormSub: "节点与密码仅保存在本机 0600 权限文件，绝不进 Git、不发往外部。",
      lblProto: "协议",
      lblPort: "端口",
      lblCountry: "出口地区",
      lblServer: "主 VPS 域名或 IP（必填）",
      lblCred: "密码 / UUID（仅存本机）",
      lblSni: "SNI 域名（可选，默认同服务器）",
      btnSaveVps: "保存本机节点并生成配置",
      hygieneTitle: "8 项防漏核验明细",
      previewTitle: "脱敏配置预览 & 多机互联",
      btnCopy: "复制",
      copied: "已复制",
      footLocal: "仅监听 127.0.0.1 · 离线本地",
      meshSinglePill: "单机模式",
      meshOff: "当前为单机独立模式。以后有多台电脑需要同屏监控或 SSH 互联时，再开启 mesh.enabled 即可。",
      wardOkStamp: "巡航中 · 全绿",
      wardOkTitle: "舰桥巡航中",
      wardOkDialogue: "本地分流、零全局 TUN、防漏规则序与按应用代理全部在线。",
      wardSetupStamp: "待完成配置",
      wardSetupTitle: "初次登舰 · 2 步搞定",
      wardSetupDialogue: "还没装完配套组件或填写 VPS 节点，别紧张，跟我去「傻瓜配置」一步步点完就行。",
      wardUnconfTitle: "欢迎登舰 · 等待初始化",
      wardUnconfDialogue: "尚未生成本机 machine.json，去「傻瓜配置」一键初始化即可开始。",
      wardAlertStamp: "舰桥警戒",
      wardAlertTitle: "检测到连接或防漏异常",
      wardAlertDialogue: "存在可能引发出口漂移或断流的问题，建议先按下方提示排查。",
      loadingLive: "正在通过本机代理实测出口归属地并验证死端口断流…",
      petOk: ["喵～出口稳稳锁死，放心开工！", "摸摸头♡ 全线绿灯零泄漏～", "本喵在舰桥盯着呢，安心写代码！"],
      petSetup: ["歪头～点「去完成傻瓜配置」就能起飞喵！", "小扳手准备好了，填完 VPS 就能巡航～", "别怕红字，只是还没装完组件喵～"],
      petAlert: ["喵呜！先看一眼下面的异常项～", "举爪拦住！防漏结界需要修一下喵！", "本喵守着呢，修完咱们继续巡航！"],
      issueMap: {
        "mihomo-config-missing": "尚未生成 mihomo 配置文件（需先填写 VPS 节点并渲染）",
        "proxy-down": "本机分流端口未启动（安装并启动 mihomo 后自动恢复）",
        "per-app-router-inactive": "按应用透明代理尚未启用（可在「傻瓜配置」中安装或设为不使用）",
      },
    },
    en: {
      bridgeTag: "Bridge Kit",
      ctaGoSetup: "Open Guided Setup",
      btnLiveProbe: "Live Probe",
      btnLiveProbing: "Probing…",
      navOverview: "Overview",
      navSetup: "Setup",
      navInspect: "Inspect",
      pipelineTitle: "Split Routing Pipeline",
      pipeLocal: "Local",
      pipeProxy: "Split Port",
      pipeEgress: "Pinned VPS",
      telemetryTitle: "Core Telemetry",
      teleProxy: "Local Split Proxy",
      teleEgress: "Pinned Egress",
      teleRouter: "Per-App Router",
      teleTailscale: "Tailscale Direct",
      teleFuse: "60s Safety Fuse",
      teleLive: "Live Probe Result",
      emptyTitle: "Not Initialized Yet",
      emptyDesc: "No local machine.json yet. Use the Setup tab to initialize, or run one bootstrap script:",
      issuesTitle: "Blocking Issues",
      todoTitle: "Setup Remaining",
      stepEnvTitle: "Check & Install Components",
      stepVpsTitle: "Configure Local VPS Node",
      vpsFormSub: "Saved locally with 0600 permissions only. Never committed to Git or uploaded.",
      lblProto: "Protocol",
      lblPort: "Port",
      lblCountry: "Region",
      lblServer: "Primary VPS Host or IP (required)",
      lblCred: "Password / UUID (local only)",
      lblSni: "SNI Domain (optional, defaults to host)",
      btnSaveVps: "Save Local Node & Render Config",
      hygieneTitle: "8-Point Anti-Leak Check",
      previewTitle: "Redacted Config & Mesh",
      btnCopy: "Copy",
      copied: "Copied",
      footLocal: "127.0.0.1 only · Offline",
      meshSinglePill: "Standalone",
      meshOff: "Standalone mode. Enable mesh.enabled later if you want multi-machine SSH & monitoring.",
      wardOkStamp: "ALL CLEAR",
      wardOkTitle: "Bridge Cruising",
      wardOkDialogue: "Split proxy, zero global TUN, 4-stage rules, and per-app routing are healthy.",
      wardSetupStamp: "SETUP NEEDED",
      wardSetupTitle: "Ready for 2-Step Setup",
      wardSetupDialogue: "Components or VPS node are not configured yet. Open Setup to finish in 2 steps.",
      wardUnconfTitle: "Welcome Aboard",
      wardUnconfDialogue: "No local machine.json yet. Open Setup to initialize this workstation.",
      wardAlertStamp: "ALERT",
      wardAlertTitle: "Bridge Alert",
      wardAlertDialogue: "Resolve the blocking items below before trusting pinned egress traffic.",
      loadingLive: "Probing live egress country and dead-port fail-closed guard…",
      petOk: ["Purr~ Egress locked, zero leaks!", "Head pats♡ All systems green!", "Bridge watch on duty, happy coding!"],
      petSetup: ["Head tilt~ Open Setup to finish in 2 steps!", "Wrench ready! Add your VPS node anytime~", "No panic—just finishing initial setup!"],
      petAlert: ["Meow! Check the alert items below first~", "Paws up! Guard barrier needs attention!", "Standing guard until the leak check passes!"],
      issueMap: {},
    },
  };

  function normalizeTheme(raw) {
    if (raw === "daylight" || raw === "bridge") return raw;
    return "bridge";
  }

  let lang = localStorage.getItem("wnk-lang") || "zh";
  let theme = normalizeTheme(localStorage.getItem("wnk-theme"));
  let activePanel = "overview";
  let lastStatus = null;
  let lastDoctor = null;
  let lastFetchAt = 0;
  let inFlight = false;
  let pollTimer = null;
  let previewLoaded = false;
  let activePreviewTarget = "mihomo";
  let csrfToken = "";
  let currentVisualState = "setup";
  let petIdx = 0;
  let petTimer = null;
  let autoFocusedSetupOnce = false;

  const demoParam = new URLSearchParams(window.location.search).get("demo");
  const $ = (id) => document.getElementById(id);

  function t(key) {
    return (I18N[lang] && I18N[lang][key]) || I18N.zh[key] || key;
  }

  function setDot(id, state) {
    const el = $(id);
    if (el) el.className = `dot dot-${state}`;
  }

  function setNodeState(id, state) {
    const el = $(id);
    if (el) el.setAttribute("data-node-state", state);
  }

  function setLinkState(id, state) {
    const el = $(id);
    if (el) el.className = `pipe-link is-${state}`;
  }

  function applyTheme(next) {
    theme = normalizeTheme(next);
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("wnk-theme", theme);
  }

  function switchPanel(name) {
    activePanel = name;
    ["overview", "setup", "inspect"].forEach((p) => {
      const btn = $(`nav-${p}`);
      const sec = $(`panel-${p}`);
      const on = p === name;
      if (btn) {
        btn.classList.toggle("is-active", on);
        btn.setAttribute("aria-selected", on ? "true" : "false");
      }
      if (sec) sec.hidden = !on;
    });
    if (name === "setup" && !demoParam) fetchDoctor();
    if (name === "inspect" && !previewLoaded && !demoParam) loadPreview(activePreviewTarget);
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
    if (lastStatus) renderStatus(lastStatus);
    if (lastDoctor) renderDoctor(lastDoctor);
  }

  function setBusy(busy, liveMode) {
    $("btn-offline").disabled = busy;
    $("btn-live").disabled = busy;
    $("btn-live-label").textContent = busy && liveMode ? t("btnLiveProbing") : t("btnLiveProbe");
    if (busy && liveMode) {
      $("ward-dialogue").textContent = t("loadingLive");
    }
  }

  function currentPollMs() {
    return document.visibilityState === "hidden" ? HIDDEN_POLL_MS : VISIBLE_POLL_MS;
  }

  function updatePollFooter(tsSec) {
    const dt = new Date((tsSec || Date.now() / 1000) * 1000).toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
    const mode = document.visibilityState === "hidden" ? "120s" : "30s";
    $("poll-meta").textContent = `${dt} · ${mode}`;
  }

  function scheduleNextPoll() {
    if (demoParam) return;
    if (pollTimer !== null) clearTimeout(pollTimer);
    pollTimer = setTimeout(() => {
      fetchStatus(false);
    }, currentPollMs());
  }

  function setMascot(state) {
    currentVisualState = state;
    const img = $("mascot-img");
    if (img) img.src = MASCOT_SRC[state] || MASCOT_SRC.setup;
  }

  function isSetupIncomplete(data) {
    if (!data || !data.configured || !data.report) return true;
    const rep = data.report;
    if (rep.ok) return false;
    const issues = rep.issues || [];
    const onlySetupIssues = issues.length > 0 && issues.every((it) => SETUP_ONLY_CODES.has(it.code));
    if (onlySetupIssues && !rep.mihomo_config) return true;
    if (lastDoctor && lastDoctor.summary && !lastDoctor.summary.all_ready && onlySetupIssues) return true;
    return false;
  }

  function renderHygieneList(rep) {
    const list = $("hygiene-list");
    list.textContent = "";
    const mc = rep.mihomo_config;
    const ml = rep.mihomo || {};
    const modeOk = !ml.runtime_mode || ml.runtime_mode === "rule";
    const ownerOk = ml.port_owner_ok !== false;
    const rows = [
      [
        lang === "zh" ? "分流端口 · 回环控制 · mode=rule" : "Proxy Port · Loopback Ctrl · mode=rule",
        ml.listening && ml.controller_loopback !== false && ml.controller_ok && modeOk && ownerOk ? "ok" : "warn",
        `:${ml.port || "?"} ${ml.listening ? "UP" : "DOWN"} · ctrl=${ml.controller_ok ? "OK" : "OFF"} · mode=${ml.runtime_mode || "rule"}`,
      ],
      [
        lang === "zh" ? "禁用全局 TUN · 关闭 IPv6" : "Global TUN Off · IPv6 Disabled",
        mc && mc.tun_enabled !== true && mc.ipv6_disabled !== false ? "ok" : (mc ? "danger" : "warn"),
        mc ? `tun=${String(mc.tun_enabled)} · ipv6_off=${String(mc.ipv6_disabled)}` : (lang === "zh" ? "待生成配置" : "config missing"),
      ],
      [
        lang === "zh" ? "固定出口 · 零间接 DIRECT · 无环" : "Pinned Egress · Zero Indirect DIRECT · Acyclic",
        ml.controller_ok && ml.pinned_ok && (ml.alive_nodes || 0) >= 1 && !(ml.direct_fallback_groups || []).length && !(ml.topology_cycles || []).length
          ? "ok"
          : (ml.controller_ok ? "danger" : "muted"),
        ml.controller_ok
          ? `${ml.pinned_group}→${ml.pinned_now || "?"} · alive=${ml.alive_nodes || 0} · leaks=${(ml.direct_fallback_groups || []).length}`
          : (lang === "zh" ? "分流引擎未启动" : "controller unreachable"),
      ],
      [
        lang === "zh" ? "四段规则序（QUIC/STUN · 无前置 CIDR）" : "4-Stage Rule Order (QUIC/STUN · No Early CIDR)",
        mc && mc.quic_udp443_reject && mc.stun_udp_reject && !mc.google_stun_shadowed && !(mc.missing_google_pinned || []).length && !(mc.cidr_before_protected || []).length
          ? "ok"
          : (mc ? "danger" : "warn"),
        mc
          ? `quic=${mc.quic_udp443_reject} · stun=${mc.stun_udp_reject} · early_cidr=${(mc.cidr_before_protected || []).length}`
          : "—",
      ],
      [
        lang === "zh" ? "海外 DNS 防漏 · GEOIP no-resolve" : "DNS Leak Guard · GEOIP no-resolve",
        mc && !mc.dns_local_plain && mc.geoip_cn_no_resolve !== false ? "ok" : (mc ? "danger" : "warn"),
        mc ? `plain_dns=${mc.dns_local_plain} · no_resolve=${mc.geoip_cn_no_resolve}` : "—",
      ],
      [
        lang === "zh" ? "远控白名单直连" : "Remote-Desktop Direct Bypass",
        mc && !(mc.missing_remote_bypass || []).length ? "ok" : (mc ? "danger" : "warn"),
        mc ? ((mc.missing_remote_bypass || []).length ? `missing: ${mc.missing_remote_bypass.join(", ")}` : "DIRECT OK") : "—",
      ],
      [
        lang === "zh" ? "Shell 无条件防漏" : "Unconditional Fail-Closed Shell",
        !(rep.shell_fail_open || []).length ? "ok" : "danger",
        (rep.shell_fail_open || []).length ? `nc -z guard (${rep.shell_fail_open.length})` : (lang === "zh" ? "干净无隐患" : "No nc -z fail-open"),
      ],
      [
        lang === "zh" ? "按应用透明代理" : "Per-App Router",
        rep.per_app_router && (rep.per_app_router.state === "active" || rep.per_app_router.state === "not-configured") ? "ok" : "warn",
        rep.per_app_router ? `${rep.per_app_router.kind} · ${rep.per_app_router.state}` : "—",
      ],
    ];

    let passed = 0;
    rows.forEach(([label, state, detail]) => {
      if (state === "ok") passed += 1;
      const li = document.createElement("li");
      li.className = "check-item";
      const top = document.createElement("div");
      top.className = "check-top";
      const name = document.createElement("span");
      name.className = "check-name";
      name.textContent = label;
      const badge = document.createElement("span");
      badge.className = `pill pill-${state}`;
      badge.textContent = state === "ok"
        ? (lang === "zh" ? "通过" : "PASS")
        : (state === "danger" ? (lang === "zh" ? "异常" : "BLOCK") : (lang === "zh" ? "待配" : "WAIT"));
      top.append(name, badge);
      const det = document.createElement("p");
      det.className = "check-detail mono";
      det.textContent = detail;
      li.append(top, det);
      list.appendChild(li);
    });

    const sumText = `${passed}/${rows.length}`;
    const sumTone = passed === rows.length ? "ok" : (currentVisualState === "setup" ? "warn" : "danger");
    $("matrix-summary").textContent = sumText;
    $("matrix-summary").className = `pill mono pill-${sumTone}`;
    $("nav-matrix-badge").textContent = sumText;
    $("nav-matrix-badge").className = `nav-badge mono nav-badge-${sumTone}`;
  }

  function renderMesh(mesh) {
    const box = $("mesh-content");
    box.textContent = "";
    if (!mesh.enabled) {
      $("mesh-badge").className = "pill pill-muted mono";
      $("mesh-badge").textContent = "Standalone";
      $("mesh-mini-pill").textContent = t("meshSinglePill");
      $("mesh-mini-pill").className = "pill pill-muted mono";
      box.textContent = t("meshOff");
      return;
    }
    $("mesh-badge").className = "pill pill-ok mono";
    $("mesh-badge").textContent = `${mesh.count} peers`;
    $("mesh-mini-pill").textContent = `Mesh · ${mesh.count}`;
    $("mesh-mini-pill").className = "pill pill-ok mono";
    if (!mesh.peers || !mesh.peers.length) {
      box.textContent = mesh.error || `peers.conf missing (${mesh.missing_file || ""})`;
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
      right.textContent = p.ts_ip ? `${p.lan_ip} / ${p.ts_ip}` : p.lan_ip;
      li.append(left, right);
      ul.appendChild(li);
    });
    box.appendChild(ul);
  }

  function formatIssueText(iss) {
    const mapped = I18N[lang] && I18N[lang].issueMap && I18N[lang].issueMap[iss.code];
    return mapped || iss.message;
  }

  function renderStatus(data) {
    lastStatus = data;
    const widget = $("ward-widget");
    const fuse = data.fuse || { status: "idle" };
    $("val-fuse").textContent = fuse.status === "armed"
      ? (lang === "zh" ? `倒计时 ${fuse.remaining_sec}s` : `armed (${fuse.remaining_sec}s)`)
      : (fuse.status === "idle" ? (lang === "zh" ? "待命 · 安全" : "idle") : fuse.status);
    setDot("dot-fuse", fuse.status === "rollback_failed" ? "danger" : (fuse.status === "armed" ? "warn" : "ok"));
    renderMesh(data.mesh || { enabled: false, peers: [] });
    updatePollFooter(data.timestamp);

    if (!data.configured || !data.report) {
      widget.setAttribute("data-state", "setup");
      setMascot("setup");
      $("ward-title").textContent = t("wardUnconfTitle");
      $("ward-dialogue").textContent = t("wardUnconfDialogue");
      $("ward-stamp").className = "state-pill state-pill-setup";
      $("ward-stamp-text").textContent = t("wardSetupStamp");
      $("btn-go-setup").hidden = false;
      $("val-machine").textContent = `${data.host} · ${data.platform}`;
      $("val-proxy").textContent = "—";
      $("val-egress").textContent = "—";
      $("val-router").textContent = "—";
      $("val-tailscale").textContent = "—";
      ["dot-proxy", "dot-egress", "dot-router", "dot-ts"].forEach((id) => setDot(id, "muted"));
      setNodeState("pipe-local", "warn");
      setNodeState("pipe-proxy", "muted");
      setNodeState("pipe-egress", "muted");
      setLinkState("pipe-link-1", "warn");
      setLinkState("pipe-link-2", "warn");
      $("pipeline-badge").textContent = lang === "zh" ? "未初始化" : "INIT";
      $("pipeline-badge").className = "pill pill-warn mono";
      $("pipe-proxy-val").textContent = ":7897";
      $("pipe-egress-val").textContent = lang === "zh" ? "待填写" : "Pending";
      $("issues-strip").hidden = true;
      $("empty-onboarding").hidden = false;
      $("hygiene-list").textContent = "";
      $("matrix-summary").textContent = "—";
      $("nav-matrix-badge").textContent = "—";
      if (!autoFocusedSetupOnce && !demoParam) {
        autoFocusedSetupOnce = true;
        switchPanel("setup");
      }
      return;
    }

    $("empty-onboarding").hidden = true;
    const rep = data.report;
    const ml = rep.mihomo || {};
    const ts = rep.tailscale || {};
    const rt = rep.per_app_router || {};
    const setupMode = isSetupIncomplete(data);

    $("val-machine").textContent = `${rep.machine} · ${rep.platform}`;

    const modeTag = ml.runtime_mode && ml.runtime_mode !== "rule" ? ` (${ml.runtime_mode}!)` : "";
    const proxyOk = Boolean(ml.listening && ml.controller_ok && (!ml.runtime_mode || ml.runtime_mode === "rule") && ml.port_owner_ok !== false);
    $("val-proxy").textContent = ml.listening
      ? `:${ml.port} ${lang === "zh" ? "运行中" : "UP"}${modeTag}`
      : `:${ml.port} ${lang === "zh" ? "未启动" : "DOWN"}`;
    setDot("dot-proxy", proxyOk ? "ok" : (setupMode ? "warn" : "danger"));

    const egOk = Boolean(ml.controller_ok && ml.pinned_ok && (ml.alive_nodes || 0) >= 1 && !(ml.direct_fallback_groups || []).length && !(ml.topology_cycles || []).length);
    const egTarget = ml.pinned_now ? `${ml.pinned_group} → ${ml.pinned_now}` : (ml.pinned_group || "—");
    $("val-egress").textContent = ml.controller_ok ? `${egTarget} (${ml.alive_nodes || 0})` : (setupMode ? (lang === "zh" ? "待填写 VPS 节点" : "VPS pending") : egTarget);
    setDot("dot-egress", egOk ? "ok" : (setupMode ? "warn" : "danger"));

    $("val-router").textContent = rt.state === "active"
      ? `${rt.kind} · ${lang === "zh" ? "已启用" : "active"}`
      : (rt.state === "not-configured" ? (lang === "zh" ? "未配置" : "none") : `${rt.kind || "none"} · ${lang === "zh" ? "未启用" : (rt.state || "off")}`);
    setDot("dot-router", rt.state === "active" || rt.state === "not-configured" ? "ok" : "warn");

    const tsSrc = ts.source === "widget-json-passive" ? "passive" : (ts.source || "cli");
    if (!ts.installed) {
      $("val-tailscale").textContent = lang === "zh" ? "未安装（可选）" : "not installed";
      setDot("dot-ts", "ok");
    } else if (ts.exit_active) {
      $("val-tailscale").textContent = `${tsSrc} · EXIT ON!`;
      setDot("dot-ts", "danger");
    } else if (ts.status_ok === false) {
      $("val-tailscale").textContent = `${tsSrc} · unknown`;
      setDot("dot-ts", "warn");
    } else {
      $("val-tailscale").textContent = lang === "zh" ? `直连正常 · exit 关` : `${tsSrc} · exit off`;
      setDot("dot-ts", "ok");
    }

    // Pipeline visualization
    setNodeState("pipe-local", "ok");
    $("pipe-local-val").textContent = "0 TUN";
    setNodeState("pipe-proxy", proxyOk ? "ok" : (setupMode ? "warn" : "danger"));
    $("pipe-proxy-val").textContent = ml.listening ? `:${ml.port} UP` : (lang === "zh" ? "待启动" : "DOWN");
    setNodeState("pipe-egress", egOk ? "ok" : (setupMode ? "warn" : "danger"));
    $("pipe-egress-val").textContent = egOk ? (ml.pinned_now || "VPS") : (setupMode ? (lang === "zh" ? "待配置" : "Setup") : (lang === "zh" ? "未锁定" : "Alert"));
    setLinkState("pipe-link-1", proxyOk ? "ok" : (setupMode ? "warn" : "danger"));
    setLinkState("pipe-link-2", egOk ? "ok" : (setupMode ? "warn" : "danger"));

    if (rep.ok) {
      widget.setAttribute("data-state", "ok");
      setMascot("ok");
      $("ward-title").textContent = t("wardOkTitle");
      $("ward-dialogue").textContent = t("wardOkDialogue");
      $("ward-stamp").className = "state-pill state-pill-ok";
      $("ward-stamp-text").textContent = t("wardOkStamp");
      $("btn-go-setup").hidden = true;
      $("pipeline-badge").textContent = lang === "zh" ? "全线畅通" : "ONLINE";
      $("pipeline-badge").className = "pill pill-ok mono";
      $("issues-strip").hidden = true;
    } else if (setupMode) {
      widget.setAttribute("data-state", "setup");
      setMascot("setup");
      const cnt = (rep.issues || []).length;
      $("ward-title").textContent = t("wardSetupTitle");
      $("ward-dialogue").textContent = t("wardSetupDialogue");
      $("ward-stamp").className = "state-pill state-pill-setup";
      $("ward-stamp-text").textContent = lang === "zh" ? `待配置 · ${cnt} 项` : `SETUP · ${cnt}`;
      $("btn-go-setup").hidden = false;
      $("pipeline-badge").textContent = lang === "zh" ? "等待配置" : "PENDING";
      $("pipeline-badge").className = "pill pill-warn mono";
      $("issues-strip").hidden = false;
      $("issues-strip").classList.add("is-setup-tone");
      $("issues-label").textContent = t("todoTitle");
      $("issues-count").className = "pill pill-warn mono";
      $("issues-count").textContent = String(cnt);
      renderIssues(rep.issues || []);
    } else {
      widget.setAttribute("data-state", "alert");
      setMascot("alert");
      $("ward-title").textContent = t("wardAlertTitle");
      $("ward-dialogue").textContent = (rep.issues && rep.issues[0] && formatIssueText(rep.issues[0])) || t("wardAlertDialogue");
      $("ward-stamp").className = "state-pill state-pill-alert";
      $("ward-stamp-text").textContent = lang === "zh" ? `警戒 · ${rep.blocking_count} 项` : `${rep.blocking_count} BLOCK`;
      $("btn-go-setup").hidden = true;
      $("pipeline-badge").textContent = lang === "zh" ? "链路异常" : "ALERT";
      $("pipeline-badge").className = "pill pill-danger mono";
      $("issues-strip").hidden = false;
      $("issues-strip").classList.remove("is-setup-tone");
      $("issues-label").textContent = t("issuesTitle");
      $("issues-count").className = "pill pill-danger mono";
      $("issues-count").textContent = String((rep.issues || []).length);
      renderIssues(rep.issues || []);
    }

    if (rep.live_egress) {
      const lv = rep.live_egress;
      $("row-live").hidden = false;
      const ok = Boolean(lv.ok && lv.fail_closed_ok !== false && (!lv.expected_country || lv.country === lv.expected_country));
      $("val-live").textContent = lv.ok
        ? `${lv.country} · ${lang === "zh" ? "断流防漏" : "dead-port"} ${lv.fail_closed_ok ? "PASS" : "LEAK"}`
        : `${lv.error || "failed"} · dead-port ${lv.fail_closed_ok ? "PASS" : "LEAK"}`;
      setDot("dot-live", ok ? "ok" : "danger");
    }

    renderHygieneList(rep);
  }

  function renderIssues(issues) {
    const list = $("issues-list");
    list.textContent = "";
    issues.forEach((iss) => {
      const li = document.createElement("li");
      li.className = "issue-row";
      const code = document.createElement("span");
      code.className = "issue-code";
      code.textContent = iss.code;
      const msg = document.createElement("span");
      msg.textContent = formatIssueText(iss);
      li.append(code, msg);
      list.appendChild(li);
    });
  }

  function renderDoctor(data) {
    lastDoctor = data;
    const list = $("doctor-list");
    if (!list) return;
    list.textContent = "";
    const sum = data.summary || { ready: 0, total: 0, all_ready: false };
    const ratio = sum.total ? Math.round((sum.ready / sum.total) * 100) : 0;
    const fill = $("setup-progress-fill");
    if (fill) fill.style.width = `${ratio}%`;

    const sumText = `${sum.ready}/${sum.total}`;
    const sumTone = sum.all_ready ? "ok" : "warn";
    $("setup-summary").textContent = sumText;
    $("setup-summary").className = `pill mono pill-${sumTone}`;
    $("nav-setup-badge").textContent = sum.all_ready ? "OK" : `${sum.total - sum.ready}`;
    $("nav-setup-badge").className = `nav-badge mono nav-badge-${sumTone}`;

    (data.items || []).forEach((item) => {
      const li = document.createElement("li");
      li.className = "check-item";
      const top = document.createElement("div");
      top.className = "check-top";
      const name = document.createElement("span");
      name.className = "check-name";
      name.textContent = item.name;

      const right = document.createElement("div");
      right.className = "check-actions";

      const badge = document.createElement("span");
      const bCls = item.ready ? "ok" : (item.status === "missing" ? "warn" : "muted");
      badge.className = `pill pill-${bCls}`;
      badge.textContent = item.ready
        ? (lang === "zh" ? "已就绪" : "READY")
        : (item.status === "missing" ? (lang === "zh" ? "未装" : "MISS") : (lang === "zh" ? "待查" : "CHECK"));
      right.appendChild(badge);

      if (!item.ready && item.install_plan) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "mini-action";
        btn.textContent = item.install_plan.auto_supported
          ? (lang === "zh" ? "一键安装" : "Install")
          : (lang === "zh" ? "查看命令" : "How");
        btn.addEventListener("click", async () => {
          if (demoParam) {
            showSetupMsg(`${item.name}: ${item.install_plan.cmd_display || "Demo preview"}`);
            return;
          }
          btn.disabled = true;
          showSetupMsg(`${item.name}: ${lang === "zh" ? "正在执行…" : "Working…"}`);
          try {
            const tok = await ensureCsrf();
            const r = await fetch("/api/setup/install", {
              method: "POST",
              headers: { "Content-Type": "application/json", "X-WNK-Token": tok },
              body: JSON.stringify({ component: item.component, dry_run: !item.install_plan.auto_supported }),
            });
            const out = await r.json();
            showSetupMsg(out.message || out.error || "Done");
            await fetchDoctor();
            await fetchStatus(false);
          } catch (err) {
            showSetupMsg(String(err));
          } finally {
            btn.disabled = false;
          }
        });
        right.appendChild(btn);
      }

      top.append(name, right);
      const det = document.createElement("p");
      det.className = "check-detail mono";
      det.textContent = item.detail || "";
      li.append(top, det);
      list.appendChild(li);
    });
  }

  async function fetchStatus(live) {
    if (demoParam) return;
    if (inFlight && !live) return;
    inFlight = true;
    setBusy(true, live);
    try {
      const resp = await fetch(`/api/status?live=${live ? "1" : "0"}`, { cache: "no-store" });
      const data = await resp.json();
      lastFetchAt = Date.now();
      renderStatus(data);
    } catch (err) {
      $("ward-widget").setAttribute("data-state", "alert");
      setMascot("alert");
      $("ward-title").textContent = "Widget API Error";
      $("ward-dialogue").textContent = String(err);
    } finally {
      inFlight = false;
      setBusy(false, false);
      scheduleNextPoll();
    }
  }

  async function fetchDoctor() {
    if (demoParam) return;
    try {
      const resp = await fetch("/api/doctor", { cache: "no-store" });
      const data = await resp.json();
      renderDoctor(data);
      if (lastStatus) renderStatus(lastStatus);
    } catch (err) {
      showSetupMsg(String(err));
    }
  }

  async function loadPreview(target) {
    activePreviewTarget = target;
    document.querySelectorAll(".tab").forEach((btn) => {
      const active = btn.getAttribute("data-target") === target;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    if (demoParam) {
      previewLoaded = true;
      $("preview-meta").textContent = `${target}.example · demo preview (redacted)`;
      $("preview-code").textContent = `# workstation-net-kit (${target})\n# Demo preview — all credentials redacted.`;
      return;
    }
    $("preview-code").textContent = lang === "zh" ? "加载配置预览中…" : "Loading…";
    try {
      const resp = await fetch(`/api/preview?target=${encodeURIComponent(target)}`, { cache: "no-store" });
      const data = await resp.json();
      if (!data.ok) throw new Error(data.error || "preview failed");
      previewLoaded = true;
      $("preview-meta").textContent = `${data.filename} · ${data.source} (redacted)`;
      $("preview-code").textContent = data.content;
    } catch (err) {
      $("preview-code").textContent = `Error: ${err}`;
    }
  }

  async function ensureCsrf() {
    if (csrfToken) return csrfToken;
    const resp = await fetch("/api/session", { cache: "no-store" });
    const data = await resp.json();
    csrfToken = data.csrf_token || "";
    return csrfToken;
  }

  function showSetupMsg(text) {
    const el = $("setup-msg");
    if (!el) return;
    el.textContent = text;
    el.hidden = !text;
  }

  // Interactive mascot petting
  $("btn-pet-cat").addEventListener("click", () => {
    const frame = $("btn-pet-cat");
    const bubble = $("pet-bubble");
    frame.classList.remove("is-petted");
    void frame.offsetWidth;
    frame.classList.add("is-petted");

    const key = currentVisualState === "ok" ? "petOk" : (currentVisualState === "alert" ? "petAlert" : "petSetup");
    const pool = (I18N[lang] && I18N[lang][key]) || I18N.zh[key];
    bubble.textContent = pool[petIdx % pool.length];
    petIdx += 1;
    bubble.hidden = false;

    if (petTimer !== null) clearTimeout(petTimer);
    petTimer = setTimeout(() => {
      bubble.hidden = true;
      frame.classList.remove("is-petted");
    }, 3200);
  });

  // Navigation & Actions
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchPanel(btn.getAttribute("data-panel")));
  });

  $("btn-go-setup").addEventListener("click", () => switchPanel("setup"));
  $("btn-theme").addEventListener("click", () => applyTheme(theme === "bridge" ? "daylight" : "bridge"));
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
      $("btn-copy-preview").textContent = "Ctrl+C";
    }
  });

  document.querySelectorAll(".cmd-chip").forEach((chip) => {
    chip.addEventListener("click", async () => {
      const cmd = chip.getAttribute("data-copy") || chip.textContent;
      try {
        await navigator.clipboard.writeText(cmd);
        const orig = chip.textContent;
        chip.textContent = `${t("copied")} ✓`;
        setTimeout(() => { chip.textContent = orig; }, 1200);
      } catch (_) {}
    });
  });

  $("btn-toggle-cred")?.addEventListener("click", () => {
    const inp = $("vps-cred");
    if (!inp) return;
    inp.type = inp.type === "password" ? "text" : "password";
  });

  $("vps-form")?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    if (demoParam) {
      showSetupMsg(lang === "zh" ? "当前为演示预览模式，不会写入本地文件。" : "Demo mode — no local files written.");
      return;
    }
    const btn = $("btn-save-vps");
    btn.disabled = true;
    showSetupMsg(lang === "zh" ? "正在以 0600 权限保存至本机并渲染配置…" : "Saving locally (0600)…");
    try {
      const tok = await ensureCsrf();
      const resp = await fetch("/api/setup/vps", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-WNK-Token": tok },
        body: JSON.stringify({
          protocol: $("vps-proto").value,
          server: $("vps-server").value,
          port: Number($("vps-port").value || 443),
          credential: $("vps-cred").value,
          sni: $("vps-sni").value,
          expected_country: $("vps-cc").value,
        }),
      });
      const out = await resp.json();
      if (!out.ok) throw new Error(out.error || "save failed");
      $("vps-cred").value = "";
      showSetupMsg(out.message);
      await fetchDoctor();
      await fetchStatus(false);
    } catch (err) {
      showSetupMsg(String(err));
    } finally {
      btn.disabled = false;
    }
  });

  document.addEventListener("visibilitychange", () => {
    updatePollFooter(lastStatus && lastStatus.timestamp);
    if (document.visibilityState === "visible" && Date.now() - lastFetchAt > STALE_REFOCUS_MS) {
      fetchStatus(false);
    } else {
      scheduleNextPoll();
    }
  });

  // Optional ?demo=ok|setup|alert preview mode (for visual review & README screenshots)
  function loadDemoMode(mode) {
    const now = Math.floor(Date.now() / 1000);
    const demoReady = mode !== "setup";
    const demoDoctor = {
      summary: demoReady ? { ready: 5, total: 5, all_ready: true } : { ready: 2, total: 5, all_ready: false },
      items: [
        { name: "machine.json", component: "init", ready: true, status: "ready", detail: "macbook · darwin" },
        { name: "Tailscale", component: "tailscale", ready: true, status: "ready", detail: "kernel-route · exit off" },
        { name: "mihomo", component: "mihomo", ready: demoReady, status: demoReady ? "ready" : "missing", detail: demoReady ? "127.0.0.1:7897 UP" : "brew install mihomo", install_plan: { auto_supported: true, cmd_display: "brew install mihomo" } },
        { name: "Antify", component: "antify", ready: demoReady, status: demoReady ? "ready" : "missing", detail: demoReady ? "active" : "macOS 14+ per-app router", install_plan: { auto_supported: false, cmd_display: "brew install --cask antify" } },
        { name: "VPS 节点", component: "vps", ready: demoReady, status: demoReady ? "ready" : "missing", detail: demoReady ? "VPS-PRIMARY (US)" : "填写下方表单即可生成" },
      ],
    };
    const baseCfg = {
      tun_enabled: false,
      ipv6_disabled: true,
      quic_udp443_reject: true,
      stun_udp_reject: true,
      google_stun_shadowed: false,
      missing_google_pinned: [],
      cidr_before_protected: [],
      dns_local_plain: false,
      geoip_cn_no_resolve: true,
      missing_remote_bypass: [],
    };
    const demoStatus = {
      configured: true,
      host: "macbook-studio",
      platform: "darwin",
      timestamp: now,
      fuse: { status: "idle", remaining_sec: 0 },
      mesh: { enabled: false, count: 0, peers: [] },
      report: mode === "ok"
        ? {
            machine: "macbook-studio",
            platform: "darwin",
            ok: true,
            blocking_count: 0,
            issues: [],
            shell_fail_open: [],
            mihomo_config: baseCfg,
            mihomo: { port: 7897, listening: true, controller_loopback: true, controller_ok: true, runtime_mode: "rule", port_owner_ok: true, pinned_group: "AI-EGRESS", pinned_now: "VPS-PRIMARY", pinned_ok: true, alive_nodes: 2, direct_fallback_groups: [], topology_cycles: [] },
            tailscale: { installed: true, source: "kernel-route", status_ok: true, exit_active: false },
            per_app_router: { kind: "antify", state: "active" },
            live_egress: { ok: true, country: "US", expected_country: "US", fail_closed_ok: true },
          }
        : mode === "setup"
        ? {
            machine: "macbook-air",
            platform: "darwin",
            ok: false,
            blocking_count: 3,
            issues: [
              { code: "mihomo-config-missing", message: "mihomo config file not found" },
              { code: "proxy-down", message: "Local proxy 127.0.0.1:7897 is not listening" },
              { code: "per-app-router-inactive", message: "Per-app router 'antify' is not active" },
            ],
            shell_fail_open: [],
            mihomo_config: null,
            mihomo: { port: 7897, listening: false, controller_loopback: true, controller_ok: false, pinned_group: "AI-EGRESS", pinned_now: null, pinned_ok: false, alive_nodes: 0 },
            tailscale: { installed: true, source: "kernel-route", status_ok: true, exit_active: false },
            per_app_router: { kind: "antify", state: "inactive" },
          }
        : {
            machine: "macbook-studio",
            platform: "darwin",
            ok: false,
            blocking_count: 2,
            issues: [
              { code: "tailscale-exit-active", message: "Tailscale Exit Node 已开启，可能覆盖固定 AI 出口" },
              { code: "direct-fallback-leak", message: "策略组 AI-EGRESS 存在间接 DIRECT 兜底风险" },
            ],
            shell_fail_open: [],
            mihomo_config: baseCfg,
            mihomo: { port: 7897, listening: true, controller_loopback: true, controller_ok: true, runtime_mode: "rule", port_owner_ok: true, pinned_group: "AI-EGRESS", pinned_now: "DIRECT", pinned_ok: false, alive_nodes: 1, direct_fallback_groups: ["AI-EGRESS"], topology_cycles: [] },
            tailscale: { installed: true, source: "kernel-route", status_ok: true, exit_active: true },
            per_app_router: { kind: "antify", state: "active" },
          },
    };
    renderDoctor(demoDoctor);
    renderStatus(demoStatus);
    loadPreview("mihomo");
  }

  applyTheme(theme);
  applyLang(lang);

  if (demoParam && ["ok", "setup", "alert"].includes(demoParam)) {
    loadDemoMode(demoParam);
  } else {
    if (window.location.hash === "#setup") {
      switchPanel("setup");
    }
    fetchStatus(false);
    fetchDoctor();
  }
})();
