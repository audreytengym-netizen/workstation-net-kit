(() => {
  "use strict";

  const VISIBLE_POLL_MS = 30000;
  const HIDDEN_POLL_MS = 120000;
  const STALE_REFOCUS_MS = 10000;

  const I18N = {
    zh: {
      teleProxy: "本机分流口",
      teleEgress: "固定主出口",
      teleRouter: "按应用透明代理",
      teleTailscale: "Tailscale",
      teleFuse: "60s 保险丝",
      teleLive: "在线实测",
      issuesTitle: "检测到阻断项",
      emptyDesc: "本机尚未生成 machine.json，先运行任一条只读预览引导：",
      hygieneTitle: "结界核验明细",
      setupTitle: "环境安装 & 本地 VPS 设置",
      vpsFormTitle: "填写本机 VPS 节点（只写本机 0600 文件，不进 Git）",
      btnSaveVps: "保存本机节点并渲染预览",
      previewTitle: "脱敏配置 & Layer 2",
      btnCopy: "复制",
      copied: "已复制",
      wardOkTitle: "结界安定",
      wardOkDialogue: "本地分流、四段规则序、零全局 TUN 与按应用代理已就绪。",
      wardAlertTitle: "结界警戒",
      wardAlertDialogue: "存在可能引发出口漂移或泄漏的阻断项，请先修复。",
      wardUnconfTitle: "等待初始化",
      wardUnconfDialogue: "尚未生成 ~/.config/workstation-net-kit/machine.json。",
      loadingLive: "正在通过本机代理探测出口归属国与死端口断流…",
      meshOff: "单机独立模式（Layer 2 未启用）。有多台电脑时再开启 mesh.enabled。",
    },
    en: {
      teleProxy: "Local Proxy",
      teleEgress: "Pinned Egress",
      teleRouter: "Per-App Router",
      teleTailscale: "Tailscale",
      teleFuse: "60s Fuse",
      teleLive: "Live Probe",
      issuesTitle: "Blocking Issues",
      emptyDesc: "No machine.json yet. Run one safe-preview bootstrap script first:",
      hygieneTitle: "Anti-Leak Matrix",
      setupTitle: "Environment & Local VPS Setup",
      vpsFormTitle: "Local VPS Node (saved 0600 locally, never in Git)",
      btnSaveVps: "Save Local Node & Render Preview",
      previewTitle: "Config Preview & Layer 2",
      btnCopy: "Copy",
      copied: "Copied",
      wardOkTitle: "Ward Stable",
      wardOkDialogue: "Split proxy, 4-stage rule order, zero TUN, and per-app router are healthy.",
      wardAlertTitle: "Ward Alert",
      wardAlertDialogue: "Resolve blocking items below before trusting pinned AI traffic.",
      wardUnconfTitle: "Init Needed",
      wardUnconfDialogue: "Run bootstrap once to create ~/.config/workstation-net-kit/machine.json.",
      loadingLive: "Probing Cloudflare country trace & dead-port fail-closed guard…",
      meshOff: "Standalone mode (Layer 2 off). Enable mesh.enabled when adding another machine.",
    },
  };

  let lang = localStorage.getItem("wnk-lang") || "zh";
  let theme = localStorage.getItem("wnk-theme") || "atelier";
  let lastStatus = null;
  let lastFetchAt = 0;
  let inFlight = false;
  let pollTimer = null;
  let previewLoaded = false;
  let activePreviewTarget = "mihomo";
  let csrfToken = "";

  const $ = (id) => document.getElementById(id);

  function t(key) {
    return (I18N[lang] && I18N[lang][key]) || I18N.zh[key] || key;
  }

  function setDot(id, state) {
    const el = $(id);
    if (el) el.className = `dot dot-${state}`;
  }

  function applyTheme(next) {
    theme = next;
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("wnk-theme", theme);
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
  }

  function setBusy(busy, liveMode) {
    $("btn-offline").disabled = busy;
    $("btn-live").disabled = busy;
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
    const mode = document.visibilityState === "hidden" ? "120s bg" : "30s";
    $("poll-meta").textContent = `${dt} · ${mode}`;
  }

  function scheduleNextPoll() {
    if (pollTimer !== null) clearTimeout(pollTimer);
    pollTimer = setTimeout(() => {
      fetchStatus(false);
    }, currentPollMs());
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
        ml.listening && ml.controller_loopback !== false && ml.controller_ok && modeOk && ownerOk ? "ok" : "danger",
        `:${ml.port || "?"} ${ml.listening ? "UP" : "DOWN"} · ctrl=${ml.controller_ok ? "OK" : "OFF"} · mode=${ml.runtime_mode || "rule"}`,
      ],
      [
        lang === "zh" ? "禁用全局 TUN · 关闭 IPv6" : "Global TUN Off · IPv6 Disabled",
        mc && mc.tun_enabled !== true && mc.ipv6_disabled !== false ? "ok" : (mc ? "danger" : "warn"),
        mc ? `tun=${String(mc.tun_enabled)} · ipv6_off=${String(mc.ipv6_disabled)}` : "config missing",
      ],
      [
        lang === "zh" ? "固定出口 · 零间接 DIRECT · 无环" : "Pinned Egress · Zero Indirect DIRECT · Acyclic",
        ml.controller_ok && ml.pinned_ok && (ml.alive_nodes || 0) >= 1 && !(ml.direct_fallback_groups || []).length && !(ml.topology_cycles || []).length
          ? "ok"
          : (ml.controller_ok ? "danger" : "muted"),
        ml.controller_ok
          ? `${ml.pinned_group}→${ml.pinned_now || "?"} · alive=${ml.alive_nodes || 0} · leaks=${(ml.direct_fallback_groups || []).length} · cycles=${(ml.topology_cycles || []).length}`
          : "controller unreachable",
      ],
      [
        lang === "zh" ? "四段规则序（QUIC/STUN · Google4 · 无前置 CIDR）" : "4-Stage Rule Order (QUIC/STUN · Google4 · No Early CIDR)",
        mc && mc.quic_udp443_reject && mc.stun_udp_reject && !mc.google_stun_shadowed && !(mc.missing_google_pinned || []).length && !(mc.cidr_before_protected || []).length
          ? "ok"
          : (mc ? "danger" : "warn"),
        mc
          ? `quic=${mc.quic_udp443_reject} · stun=${mc.stun_udp_reject} · early_cidr=${(mc.cidr_before_protected || []).length} · miss_g=${(mc.missing_google_pinned || []).length}`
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
        lang === "zh" ? "Shell 无条件 Fail-Closed" : "Unconditional Fail-Closed Shell",
        !(rep.shell_fail_open || []).length ? "ok" : "danger",
        (rep.shell_fail_open || []).length ? `nc -z guard (${rep.shell_fail_open.length})` : "No nc -z fail-open",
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
      badge.textContent = state === "ok" ? "PASS" : (state === "danger" ? "BLOCK" : state.toUpperCase());
      top.append(name, badge);
      const det = document.createElement("p");
      det.className = "check-detail mono";
      det.textContent = detail;
      li.append(top, det);
      list.appendChild(li);
    });

    const sum = $("matrix-summary");
    sum.textContent = `${passed}/${rows.length}`;
    sum.className = `pill mono ${passed === rows.length ? "pill-ok" : "pill-danger"}`;
  }

  function renderMesh(mesh) {
    const box = $("mesh-content");
    box.textContent = "";
    if (!mesh.enabled) {
      $("mesh-badge").className = "pill pill-muted mono";
      $("mesh-badge").textContent = "Standalone";
      box.textContent = t("meshOff");
      return;
    }
    $("mesh-badge").className = "pill pill-ok mono";
    $("mesh-badge").textContent = `${mesh.count} peers`;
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

  function renderStatus(data) {
    lastStatus = data;
    const widget = $("ward-widget");
    const fuse = data.fuse || { status: "idle" };
    $("val-fuse").textContent = fuse.status === "armed" ? `armed (${fuse.remaining_sec}s)` : fuse.status;
    setDot("dot-fuse", fuse.status === "rollback_failed" ? "danger" : (fuse.status === "armed" ? "warn" : "ok"));
    renderMesh(data.mesh || { enabled: false, peers: [] });
    updatePollFooter(data.timestamp);

    if (!data.configured || !data.report) {
      widget.setAttribute("data-state", "unconfigured");
      $("ward-title").textContent = t("wardUnconfTitle");
      $("ward-dialogue").textContent = t("wardUnconfDialogue");
      $("ward-stamp").className = "stamp stamp-warn";
      $("ward-stamp").textContent = "INIT";
      $("val-machine").textContent = `${data.host} · ${data.platform}`;
      $("val-proxy").textContent = "—";
      $("val-egress").textContent = "—";
      $("val-router").textContent = "—";
      $("val-tailscale").textContent = "—";
      ["dot-proxy", "dot-egress", "dot-router", "dot-ts"].forEach((id) => setDot(id, "muted"));
      $("issues-strip").hidden = true;
      $("empty-onboarding").hidden = false;
      $("hygiene-list").textContent = "";
      $("matrix-summary").textContent = "—";
      $("matrix-summary").className = "pill pill-muted mono";
      return;
    }

    $("empty-onboarding").hidden = true;
    const rep = data.report;
    const ml = rep.mihomo || {};
    const ts = rep.tailscale || {};
    const rt = rep.per_app_router || {};

    $("val-machine").textContent = `${rep.machine} · ${rep.platform}`;

    const modeTag = ml.runtime_mode && ml.runtime_mode !== "rule" ? ` (${ml.runtime_mode}!)` : "";
    $("val-proxy").textContent = ml.listening ? `:${ml.port} UP${modeTag}` : `:${ml.port} DOWN`;
    setDot("dot-proxy", ml.listening && ml.controller_ok && (!ml.runtime_mode || ml.runtime_mode === "rule") && ml.port_owner_ok !== false ? "ok" : "danger");

    const egTarget = ml.pinned_now ? `${ml.pinned_group} → ${ml.pinned_now}` : (ml.pinned_group || "—");
    $("val-egress").textContent = ml.controller_ok ? `${egTarget} (${ml.alive_nodes || 0})` : egTarget;
    setDot("dot-egress", ml.controller_ok && ml.pinned_ok && (ml.alive_nodes || 0) >= 1 && !(ml.direct_fallback_groups || []).length && !(ml.topology_cycles || []).length ? "ok" : "danger");

    $("val-router").textContent = `${rt.kind || "none"} · ${rt.state || "—"}`;
    setDot("dot-router", rt.state === "active" || rt.state === "not-configured" ? "ok" : "warn");

    const tsSrc = ts.source === "widget-json-passive" ? "passive" : (ts.source || "cli");
    if (!ts.installed) {
      $("val-tailscale").textContent = "not installed";
      setDot("dot-ts", "ok");
    } else if (ts.exit_active) {
      $("val-tailscale").textContent = `${tsSrc} · EXIT ON!`;
      setDot("dot-ts", "danger");
    } else if (ts.status_ok === false) {
      $("val-tailscale").textContent = `${tsSrc} · unknown`;
      setDot("dot-ts", "warn");
    } else {
      $("val-tailscale").textContent = `${tsSrc} · exit off`;
      setDot("dot-ts", "ok");
    }

    if (rep.ok) {
      widget.setAttribute("data-state", "ok");
      $("ward-title").textContent = t("wardOkTitle");
      $("ward-dialogue").textContent = t("wardOkDialogue");
      $("ward-stamp").className = "stamp stamp-ok";
      $("ward-stamp").textContent = "ALL CLEAR";
      $("issues-strip").hidden = true;
    } else {
      widget.setAttribute("data-state", "alert");
      $("ward-title").textContent = t("wardAlertTitle");
      $("ward-dialogue").textContent = (rep.issues && rep.issues[0] && rep.issues[0].message) || t("wardAlertDialogue");
      $("ward-stamp").className = "stamp stamp-danger";
      $("ward-stamp").textContent = `${rep.blocking_count} BLOCK`;
      $("issues-strip").hidden = false;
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
      $("row-live").hidden = false;
      const ok = Boolean(lv.ok && lv.fail_closed_ok !== false && (!lv.expected_country || lv.country === lv.expected_country));
      $("val-live").textContent = lv.ok
        ? `${lv.country} · dead-port ${lv.fail_closed_ok ? "PASS" : "LEAK"}`
        : `${lv.error || "failed"} · dead-port ${lv.fail_closed_ok ? "PASS" : "LEAK"}`;
      setDot("dot-live", ok ? "ok" : "danger");
    }

    renderHygieneList(rep);
  }

  async function fetchStatus(live) {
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
      $("ward-title").textContent = "Widget API Error";
      $("ward-dialogue").textContent = String(err);
    } finally {
      inFlight = false;
      setBusy(false, false);
      scheduleNextPoll();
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
      previewLoaded = true;
      $("preview-meta").textContent = `${data.filename} · ${data.source} (redacted)`;
      $("preview-code").textContent = data.content;
    } catch (err) {
      $("preview-code").textContent = `Error: ${err}`;
    }
  }

  $("btn-theme").addEventListener("click", () => applyTheme(theme === "atelier" ? "night" : "atelier"));
  $("btn-lang").addEventListener("click", () => applyLang(lang === "zh" ? "en" : "zh"));
  $("btn-offline").addEventListener("click", () => fetchStatus(false));
  $("btn-live").addEventListener("click", () => fetchStatus(true));

  $("drawer-preview").addEventListener("toggle", (ev) => {
    if (ev.target.open && !previewLoaded) {
      loadPreview(activePreviewTarget);
    }
  });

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

  document.addEventListener("visibilitychange", () => {
    updatePollFooter(lastStatus && lastStatus.timestamp);
    if (document.visibilityState === "visible" && Date.now() - lastFetchAt > STALE_REFOCUS_MS) {
      fetchStatus(false);
    } else {
      scheduleNextPoll();
    }
  });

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

  async function fetchDoctor() {
    const list = $("doctor-list");
    if (!list) return;
    try {
      const resp = await fetch("/api/doctor", { cache: "no-store" });
      const data = await resp.json();
      list.textContent = "";
      const sum = data.summary || { ready: 0, total: 0 };
      const sumEl = $("setup-summary");
      if (sumEl) {
        sumEl.textContent = `${sum.ready}/${sum.total}`;
        sumEl.className = `pill mono ${sum.all_ready ? "pill-ok" : "pill-warn"}`;
      }
      if (!sum.all_ready && $("drawer-setup") && !lastStatus?.configured) {
        $("drawer-setup").open = true;
      }
      (data.items || []).forEach((item) => {
        const li = document.createElement("li");
        li.className = "check-item";
        const top = document.createElement("div");
        top.className = "check-top";
        const name = document.createElement("span");
        name.className = "check-name";
        name.textContent = item.name;

        const right = document.createElement("div");
        right.style.display = "flex";
        right.style.gap = "5px";
        right.style.alignItems = "center";

        const badge = document.createElement("span");
        const bCls = item.ready ? "ok" : (item.status === "missing" ? "danger" : "warn");
        badge.className = `pill pill-${bCls}`;
        badge.textContent = item.ready ? "READY" : (item.status === "missing" ? "MISS" : "CHECK");
        right.appendChild(badge);

        if (!item.ready && item.install_plan) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "mini-action";
          btn.textContent = item.install_plan.auto_supported
            ? (lang === "zh" ? "一键安装" : "Install")
            : (lang === "zh" ? "查看命令" : "How");
          btn.addEventListener("click", async () => {
            btn.disabled = true;
            showSetupMsg(`${item.name}: ${lang === "zh" ? "执行中…" : "Working…"}`);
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
    } catch (err) {
      showSetupMsg(String(err));
    }
  }

  $("vps-form")?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const btn = $("btn-save-vps");
    btn.disabled = true;
    showSetupMsg(lang === "zh" ? "正在安全保存至本机并渲染…" : "Saving locally…");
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

  $("drawer-setup")?.addEventListener("toggle", (ev) => {
    if (ev.target.open) fetchDoctor();
  });

  if (window.location.hash === "#setup" && $("drawer-setup")) {
    $("drawer-setup").open = true;
  }

  applyTheme(theme);
  applyLang(lang);
  fetchStatus(false);
  fetchDoctor();
})();
