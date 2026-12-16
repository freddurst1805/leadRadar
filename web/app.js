/* LeadRadar — Application SPA (zéro dépendance externe) */
(() => {
  "use strict";

  const CATEGORY_LABELS = {
    web_project: "Projet web / WordPress",
    ai_rescue: "Sauvetage IA / No-Code",
    freelance: "Mission / Freelance",
    audit_legacy: "Audit / Legacy / Perf",
    automation_api: "API / Automatisation",
    agency_partner: "Agences / Tech Lead",
    funding: "Levée de fonds",
    bounty_tender: "Bounty / Appel d'offres",
    discussion: "Discussion",
  };

  const STATUS_LABELS = {
    new: "Nouveau",
    todo: "À répondre",
    replied: "Répondu",
    talking: "En discussion",
    proposal: "Proposition",
    won: "Gagné",
    ignored: "Ignoré",
  };

  const KANBAN_COLS = ["todo", "replied", "talking", "proposal", "won"];

  const VIEW_TITLES = {
    feed: "Fil prioritaire",
    crm: "Pipeline CRM",
    capture: "Capturer un lead",
    manual: "Routine & modèles",
    directory: "Annuaire & stats",
    sources: "Sources & IMAP",
    settings: "Profil, Offres & IA",
    prospection: "Diagnostic de sites",
    "px-sites": "Diagnostic de sites",
    "px-agencies": "Agences web",
    "px-validation": "File de validation",
    "px-settings": "Réglages & envoi",
  };

  const VIEW_SUBTITLES = {
    feed: "Opportunités collectées automatiquement et classées par pertinence.",
    crm: "Suis tes prises de contact, relances et propositions en cours.",
    capture: "Ajoute manuellement un message repéré sur Discord, Slack ou LinkedIn.",
    manual: "Sources manuelles, checklist du jour, modèles d'approche et setup IMAP.",
    directory: "Tes communautés et canaux personnalisables, et leur performance sur 7 jours.",
    sources: "Gère les flux automatiques, la réception d'alertes IMAP et Reddit OAuth2.",
    settings: "Profil lu par l'IA, offres phares, automatisation nocturne et moteur local.",
    prospection: "Commerces, hôtels et PME : défauts visibles, création ou refonte.",
    "px-sites": "Commerces, hôtels et PME : repère les défauts visibles et propose création ou refonte.",
    "px-agencies": "Prospection B2B en marque blanche : agences qualifiées, technos et renfort senior.",
    "px-validation": "Relis et approuve les séquences avant envoi (raccourcis V / D / X / S).",
    "px-settings": "Playbooks, SMTP/IMAP, quotas, signatures et exclusions partagés entre sites et agences.",
  };

  const state = {
    view: "feed",
    leads: [],
    totalLeads: 0,
    currentLead: null,
    sources: [],
    srcFilter: "all",
    srcSearch: "",
    directory: null,
    statusData: null,
    activeKpi: null,
    moreFiltersOpen: false,
    filters: {
      search: "",
      lang: "",
      min_score: 6,
      category: "",
      source_id: "",
      days: 7,
      status: "",
      sort: "score",
      starred: false,
    },
    setupLang: "",
    pollTimer: null,
    wasBusy: false,
  };

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function relTime(isoStr) {
    if (!isoStr) return "";
    const d = new Date(isoStr);
    if (isNaN(d.getTime())) return isoStr;
    const diffSec = Math.max(0, Math.floor((Date.now() - d.getTime()) / 1000));
    if (diffSec < 60) return "à l'instant";
    if (diffSec < 3600) return `il y a ${Math.floor(diffSec / 60)} min`;
    if (diffSec < 86400) return `il y a ${Math.floor(diffSec / 3600)} h`;
    const days = Math.floor(diffSec / 86400);
    if (days < 30) return `il y a ${days} j`;
    return d.toLocaleDateString("fr-FR");
  }

  function toast(msg, kind = "") {
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = msg;
    $("#toast-container").appendChild(el);
    setTimeout(() => el.remove(), 4200);
  }

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
      body: opts.body !== undefined && typeof opts.body !== "string" ? JSON.stringify(opts.body) : opts.body,
    });
    const ct = res.headers.get("content-type") || "";
    const data = ct.includes("application/json") ? await res.json() : await res.text();
    if (!res.ok) {
      throw new Error((data && data.error) || `Erreur HTTP ${res.status}`);
    }
    return data;
  }

  async function copyText(text, successMsg = "Copié dans le presse-papiers") {
    try {
      await navigator.clipboard.writeText(text);
      toast(successMsg, "ok");
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
      toast(successMsg, "ok");
    }
  }

  // --------------------------------------------------------------------------- Thème & Navigation

  function initTheme() {
    const btn = $("#btn-theme-toggle");
    const apply = (theme) => {
      document.documentElement.setAttribute("data-theme", theme);
      if (btn) btn.textContent = theme === "dark" ? "☀ Clair" : "☾ Sombre";
    };
    apply(localStorage.getItem("leadradar_theme") || "dark");
    btn.addEventListener("click", () => {
      const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      apply(next);
      localStorage.setItem("leadradar_theme", next);
    });
  }

  const SCROLLABLE_SEL = ".feed-scroll, .subpanel:not(.hidden), .table-wrap, .kanban-col-body, .manual-daily-grid, .setup-imap-grid, #directory-groups, .px-list, .px-panel-scroll, .px-val-left, .px-val-right";

  function resetScroll(el) {
    if (el) el.scrollTop = 0;
  }

  function resetContainerScrolls(container) {
    if (!container) return;
    resetScroll(container);
    container.querySelectorAll(SCROLLABLE_SEL).forEach(resetScroll);
  }

  function switchSubtab(group, tab) {
    const bar = document.querySelector(`[data-tabgroup="${group}"]`);
    if (bar) {
      bar.querySelectorAll(".subtab[data-tab]").forEach((b) => {
        const on = b.dataset.tab === tab;
        b.classList.toggle("active", on);
        b.setAttribute("aria-selected", on ? "true" : "false");
      });
    }
    document.querySelectorAll(`[data-panel^="${group}:"]`).forEach((p) => {
      p.classList.toggle("hidden", p.dataset.panel !== `${group}:${tab}`);
    });
    resetContainerScrolls(document.querySelector(`[data-panel="${group}:${tab}"]`));
    if (group === "manual") {
      $("#btn-reset-daily")?.classList.toggle("hidden", tab !== "daily");
    }
    if (group === "sources") {
      $("#btn-open-add-source")?.classList.toggle("hidden", tab !== "auto");
    }
  }

  function isProspectionView(view) {
    return view === "prospection" || view.startsWith("px-");
  }

  function switchView(view) {
    state.view = view;
    const isPx = isProspectionView(view);
    const domView = isPx ? "prospection" : view;
    $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
    $$(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${domView}`));
    $("#page-title").textContent = VIEW_TITLES[view] || "LeadRadar";
    const sub = $("#page-subtitle");
    if (sub) sub.textContent = VIEW_SUBTITLES[view] || "";
    $("#kpi-strip").classList.toggle("hidden", view !== "feed");
    for (const cls of Array.from(document.body.classList)) {
      if (cls.startsWith("view-is-")) document.body.classList.remove(cls);
    }
    document.body.classList.add(`view-is-${domView}`);
    // Les outils hébergés (prospection.js) ont leur propre page : on les prévient, sans rien savoir d'eux.
    document.body.classList.toggle("tool-prospection", isPx);
    document.dispatchEvent(new CustomEvent("leadradar:view", { detail: { view } }));
    resetContainerScrolls(document.getElementById(`view-${domView}`));
    window.scrollTo(0, 0);

    if (view === "feed") loadLeads();
    if (view === "crm") loadKanban();
    if (view === "capture") loadDirectoryHelpers();
    if (view === "manual") loadManualHubView();
    if (view === "directory") loadDirectoryView();
    if (view === "sources") loadSourcesView();
    if (view === "settings") loadSettingsView();
  }

  // --------------------------------------------------------------------------- Statut global & Polling

  async function refreshStatus() {
    try {
      const data = await api("/api/status");
      state.statusData = data;
      const st = data.stats || {};
      const ai = data.ai || {};

      const fmt = (n) => Number(n ?? 0).toLocaleString("fr-FR");
      $("#kpi-threshold").textContent = st.threshold ?? 7;
      $("#kpi-hot").textContent = fmt(st.hot);
      $("#kpi-new-high").textContent = fmt(st.new_high);
      $("#kpi-today").textContent = fmt(st.hot_today);
      $("#kpi-total").textContent = fmt(st.total);
      $("#kpi-pipeline").textContent = fmt(st.pipeline_active);
      $("#kpi-won").textContent = fmt(st.won);
      $("#kpi-ai").textContent = fmt(st.ai_scored);

      $("#nav-badge-hot").textContent = st.new_high ?? 0;
      $("#nav-badge-crm").textContent = st.pipeline_active ?? 0;

      // Sources en panne ou muettes : badge rouge sur « Sources & IMAP », la liste au survol
      const health = data.sources_health || { count: 0, down: [] };
      const srcBadge = $("#nav-badge-sources");
      srcBadge.hidden = !health.count;
      srcBadge.textContent = health.count || 0;
      srcBadge.title = (health.down || [])
        .map((d) => `${d.state === "silent" ? "Muette" : "En panne"} : ${d.name}`)
        .join("\n");

      const langs = st.by_lang || {};
      const langStr = ["fr", "en", "es", "pt"]
        .map((l) => `${l.toUpperCase()} ${langs[l] || 0}`)
        .join(" · ");
      $("#kpi-langs").textContent = langStr;
      $("#kpi-langs").title = langStr;

      const auto = data.automation || {};
      const pill = $("#collect-status-pill");
      if (auto.nightly_running) {
        pill.textContent = "Routine complète…";
        pill.className = "status-pill busy";
      } else if (data.collecting) {
        pill.textContent = "Collecte en cours…";
        pill.className = "status-pill busy";
      } else if (data.last_collect) {
        const lc = data.last_collect;
        pill.textContent = lc.error
          ? "Erreur collecte"
          : `Collecte : +${lc.total_new || 0} (${lc.sources_ok || 0} OK)`;
        pill.className = `status-pill ${lc.error ? "" : "ok"}`;
      } else if (auto.last_nightly_summary) {
        const ns = auto.last_nightly_summary;
        pill.textContent = `Briefing prêt · ${ns.ai_analyzed || 0} IA · ${ns.drafts_generated || 0} brouillons`;
        pill.className = "status-pill ok";
      } else {
        pill.textContent = "Prêt";
        pill.className = "status-pill";
      }

      // Statut IA sidebar
      const dot = $("#ai-dot");
      const title = $("#ai-status-title");
      const detail = $("#ai-status-detail");
      const progWrap = $("#ai-progress-wrap");
      const progFill = $("#ai-progress-fill");

      const stopAiBtn = $("#btn-stop-ai");
      if (ai.running) {
        dot.className = "dot busy";
        if (stopAiBtn) stopAiBtn.classList.remove("hidden");
        const phase = ai.progress?.phase === "brouillons" ? "Brouillons matin" : "Analyse IA";
        title.textContent = `${phase} en cours`;
        if (ai.progress && ai.progress.total) {
          const pct = Math.round((ai.progress.done / ai.progress.total) * 100);
          detail.textContent = `${ai.progress.done} / ${ai.progress.total} (${pct}%)`;
          progWrap.classList.remove("hidden");
          progFill.style.width = `${pct}%`;
        } else {
          detail.textContent = "Démarrage du modèle…";
          progWrap.classList.add("hidden");
        }
      } else {
        progWrap.classList.add("hidden");
        if (stopAiBtn) stopAiBtn.classList.add("hidden");
        if (ai.error) {
          dot.className = "dot err";
          title.textContent = "IA en pause";
          detail.textContent = ai.error;
        } else if (ai.live_endpoint_ready) {
          dot.className = "dot ok";
          title.textContent = "IA locale prête";
          detail.textContent = ai.engine || "Connectée";
        } else {
          dot.className = "dot";
          title.textContent = "IA en veille";
          detail.textContent = ai.engine || "Démarrage auto au clic";
        }
      }

      const hw = ai.hardware || {};
      const hwParts = [];
      if (hw.vram_free_mb != null) hwParts.push(`VRAM ${(hw.vram_free_mb / 1024).toFixed(1)} Go`);
      if (hw.ram_avail_mb != null) hwParts.push(`RAM ${(hw.ram_avail_mb / 1024).toFixed(1)} Go`);
      const hwEl = $("#hw-line");
      hwEl.textContent = hwParts.join(" · ");
      hwEl.title = hwParts.length ? `Mémoire libre — ${hwParts.join(" / ")}` : "";

      const nightLine = $("#night-line");
      if (nightLine) {
        if (auto.night_mode_enabled) {
          const d = auto.last_nightly_date || "";
          const shortD = /^\d{4}-\d{2}-\d{2}$/.test(d) ? ` (${d.slice(8)}/${d.slice(5, 7)})` : d ? ` (${d})` : "";
          nightLine.textContent = `Mode Nuit · ${auto.night_time || "03:30"}${shortD}`;
          nightLine.title = d ? `Dernière routine nocturne : ${d}` : "Routine nocturne activée";
        } else {
          nightLine.textContent = "Mode Nuit : désactivé";
          nightLine.title = "";
        }
      }

      const isBusy = Boolean(data.collecting || ai.running || auto.nightly_running);
      $("#btn-collect-top").disabled = Boolean(data.collecting);
      $("#btn-analyze-top").disabled = Boolean(ai.running);

      // La collecte est souvent suivie de l'analyse IA (plusieurs minutes) : l'état des sources se met
      // à jour dès la fin de la collecte, sans attendre l'IA
      if (state.wasCollecting && !data.collecting && isBusy && state.view === "sources") loadSourcesView();
      state.wasCollecting = Boolean(data.collecting);

      // Si une collecte ou analyse vient de se terminer, on rafraîchit la vue active
      if (state.wasBusy && !isBusy) {
        if (state.view === "feed") loadLeads();
        if (state.view === "crm") loadKanban();
        if (state.view === "sources") loadSourcesView();
        if (state.currentLead) openLeadDrawer(state.currentLead.id, true);
      }
      state.wasBusy = isBusy;
    } catch (e) {
      console.error("Erreur statut:", e);
    }
  }

  // --------------------------------------------------------------------------- Vue Fil Prioritaire

  async function populateSourceFilter() {
    try {
      const data = await api("/api/sources");
      state.sources = data.sources || [];
      const sel = $("#f-source");
      const current = sel.value;
      sel.innerHTML = `<option value="">Toutes sources</option>` +
        state.sources.map((s) => `<option value="${esc(s.id)}">${esc(s.name)}</option>`).join("") +
        `<option value="manual-capture">Captures Discord / Slack</option>` +
        `<option value="imap-alerts">Alertes E-mail (IMAP)</option>`;
      sel.value = current;
    } catch (e) {
      console.error(e);
    }
  }

  async function loadLeads({ reset = false } = {}) {
    const f = state.filters;
    const qs = new URLSearchParams();
    if (f.min_score > 0) qs.set("min_score", String(f.min_score));
    if (f.lang) qs.set("lang", f.lang);
    if (f.category) qs.set("category", f.category);
    if (f.source_id) qs.set("source_id", f.source_id);
    if (f.days > 0) qs.set("days", String(f.days));
    if (f.status) {
      qs.set("status", f.status);
      if (f.status === "ignored") qs.set("include_ignored", "1");
    }
    if (f.search.trim()) qs.set("search", f.search.trim());
    if (f.starred) qs.set("starred", "1");
    qs.set("sort", f.sort);
    qs.set("limit", "120");

    try {
      const data = await api(`/api/leads?${qs.toString()}`);
      state.leads = data.leads || [];
      state.totalLeads = data.total || 0;
      renderLeads();
      if (reset) resetScroll($("#feed-scroll"));
    } catch (e) {
      toast(`Erreur chargement leads : ${e.message}`, "err");
    }
  }

  function scoreClass(s) {
    if (s >= 7) return "s-high";
    if (s >= 5) return "s-med";
    return "s-low";
  }

  function renderLeads() {
    const list = $("#leads-list");
    $("#feed-count").textContent = `${state.leads.length} affiché(s) sur ${state.totalLeads} opportunité(s) correspondante(s)`;

    if (!state.leads.length) {
      list.innerHTML = `
        <div class="empty-state">
          <p><strong>Aucun lead ne correspond à ces filtres.</strong></p>
          <p class="small">Essaie de baisser le score minimum (ex. « Tous scores »), d'élargir la période, ou clique sur <strong>Actualiser</strong> pour collecter les sources.</p>
        </div>`;
      return;
    }

    list.innerHTML = state.leads.map((ld) => {
      const sc = ld.effective_score ?? 0;
      const isAi = ld.ai_score !== null && ld.ai_score !== undefined;
      const cat = ld.effective_category || "discussion";
      const catLabel = CATEGORY_LABELS[cat] || cat;
      const stBadge = ld.status && ld.status !== "new"
        ? `<span class="badge badge-status-${esc(ld.status)}">${esc(STATUS_LABELS[ld.status] || ld.status)}</span>`
        : "";
      const signals = (ld.heuristic_signals || []).slice(0, 3).map((sig) => {
        const cls = sig.startsWith("⚠") ? "signal-tag is-warn" : "signal-tag";
        return `<span class="${cls}">${esc(sig)}</span>`;
      }).join("");

      const hasAiSummary = Boolean(ld.ai_summary_fr);
      const aiBlock = hasAiSummary
        ? `<p class="lead-ai-note"><strong>IA ·</strong> ${esc(ld.ai_summary_fr)}</p>`
          + (ld.ai_proposed_offer ? `<div class="lead-ai-offer" title="${esc(ld.ai_proposed_offer)}">Offre : ${esc(ld.ai_proposed_offer)}</div>` : "")
        : "";
      const excerptBlock = !hasAiSummary && ld.body
        ? `<p class="lead-excerpt">${esc(ld.body.slice(0, 260))}</p>`
        : "";
      const showAuthor = ld.author && !/^no[-_]?reply@/i.test(ld.author.trim());

      return `
        <article class="lead-card ${sc >= 7 ? "is-hot" : ""} ${ld.status === "replied" ? "is-replied" : ""}" data-id="${esc(ld.id)}">
          <div class="score-col">
            <div class="score-badge ${scoreClass(sc)}">
              <span>${sc}</span>
              <span class="score-tag">${isAi ? "IA" : "auto"}</span>
            </div>
          </div>
          <div class="lead-main">
            <div class="lead-top">
              <span class="badge badge-lang">${esc(ld.lang || "en")}</span>
              <span class="badge badge-cat-${esc(cat)}">${esc(catLabel)}</span>
              ${stBadge}
              <span class="lead-meta-text" title="${esc(ld.source_name)}">${esc(ld.source_name)}</span>
              <span class="lead-meta-text">· ${esc(relTime(ld.published_at))}</span>
              ${showAuthor ? `<span class="lead-meta-text">· ${esc(ld.author)}</span>` : ""}
            </div>
            <h3 class="lead-title">${esc(ld.title)}</h3>
            ${aiBlock}
            ${excerptBlock}
            <div class="lead-footer">
              <div class="signals-row">${signals}</div>
              <div class="lead-quick-actions" data-stop-open="1">
                <button class="icon-btn ${ld.starred ? "starred" : ""}" data-act="star" data-id="${esc(ld.id)}" title="Favori">★</button>
                <button class="icon-btn" data-act="todo" data-id="${esc(ld.id)}" title="Mettre dans À répondre">À répondre</button>
                <button class="icon-btn" data-act="ignore" data-id="${esc(ld.id)}" title="Ignorer">Ignorer</button>
                <a class="icon-btn" href="${esc(ld.external_url)}" target="_blank" rel="noopener" title="Ouvrir l'original">↗</a>
              </div>
            </div>
          </div>
        </article>`;
    }).join("");
  }

  // --------------------------------------------------------------------------- Vue Kanban CRM

  async function loadKanban() {
    try {
      const data = await api("/api/leads?status=pipeline&limit=250&sort=updated");
      const byStatus = Object.fromEntries(KANBAN_COLS.map((c) => [c, []]));
      for (const ld of data.leads || []) {
        if (byStatus[ld.status]) byStatus[ld.status].push(ld);
      }

      $("#kanban-board").innerHTML = KANBAN_COLS.map((col, colIdx) => {
        const items = byStatus[col] || [];
        const prevCol = colIdx > 0 ? KANBAN_COLS[colIdx - 1] : null;
        const nextCol = colIdx < KANBAN_COLS.length - 1 ? KANBAN_COLS[colIdx + 1] : null;
        return `
          <div class="kanban-col">
            <div class="kanban-col-head">
              <span class="kanban-col-title"><span class="kanban-dot kanban-dot-${esc(col)}"></span>${esc(STATUS_LABELS[col])}</span>
              <span class="badge num">${items.length}</span>
            </div>
            <div class="kanban-col-body">
              ${items.length ? items.map((ld) => `
                <div class="kanban-card" data-id="${esc(ld.id)}">
                  <div class="lead-top" style="margin-bottom:0">
                    <span class="badge badge-lang">${esc(ld.lang)}</span>
                    <span class="badge num">${ld.effective_score}/10</span>
                    ${ld.estimated_value ? `<span class="badge badge-cat-freelance">${esc(ld.estimated_value)}</span>` : ""}
                  </div>
                  <div class="kanban-card-title" title="${esc(ld.title)}">${esc(ld.title)}</div>
                  <div class="kanban-card-src" title="${esc(ld.source_name)}">${esc(ld.source_name)}${ld.follow_up_date ? ` · ${esc(ld.follow_up_date)}` : ""}</div>
                  ${ld.notes ? `<div class="kanban-card-note">${esc(ld.notes)}</div>` : ""}
                  <div class="kanban-card-actions" data-stop-open="1">
                    ${prevCol ? `<button class="icon-btn" data-move="${esc(prevCol)}" data-id="${esc(ld.id)}" title="Étape précédente">←</button>` : `<span></span>`}
                    <a class="icon-btn" href="${esc(ld.external_url)}" target="_blank" rel="noopener" title="Ouvrir">↗</a>
                    ${nextCol ? `<button class="icon-btn" data-move="${esc(nextCol)}" data-id="${esc(ld.id)}" title="Étape suivante">→</button>` : `<span></span>`}
                  </div>
                </div>
              `).join("") : `<div class="kanban-empty">Aucun lead</div>`}
            </div>
          </div>`;
      }).join("");
    } catch (e) {
      toast(`Erreur CRM : ${e.message}`, "err");
    }
  }

  // --------------------------------------------------------------------------- Inspecteur de Lead (Drawer)

  async function openLeadDrawer(leadId, silent = false) {
    try {
      const ld = await api(`/api/leads/${leadId}`);
      state.currentLead = ld;

      const sc = ld.effective_score ?? 0;
      const isAi = ld.ai_score !== null && ld.ai_score !== undefined;
      const cat = ld.effective_category || "discussion";

      $("#d-badges").innerHTML = `
        <span class="badge ${scoreClass(sc)}">Score ${sc}/10 (${isAi ? "IA" : "Heuristique"})</span>
        <span class="badge badge-lang">${esc(ld.lang || "en")}</span>
        <span class="badge badge-cat-${esc(cat)}">${esc(CATEGORY_LABELS[cat] || cat)}</span>
        <span class="badge badge-status-${esc(ld.status)}">${esc(STATUS_LABELS[ld.status] || ld.status)}</span>
      `;
      $("#d-title").textContent = ld.title;
      $("#d-meta").textContent = `${ld.source_name} · ${relTime(ld.published_at)}${ld.author ? " · " + ld.author : ""}`;
      $("#d-ext-link").href = ld.external_url || "#";
      $("#d-star-btn").classList.toggle("starred", Boolean(ld.starred));
      $("#d-body").textContent = ld.body || "(Pas de corps de texte — ouvre le lien original pour voir le fil complet.)";

      $("#d-signals").innerHTML = (ld.heuristic_signals || [])
        .map((s) => `<span class="badge ${s.startsWith("⚠") ? "badge-warn" : ""}">${esc(s)}</span>`)
        .join("");

      if (isAi) {
        $("#d-ai-content").innerHTML = `
          <div class="ai-grid">
            <div class="ai-kv"><div class="ai-kv-label">Urgence</div><div class="ai-kv-val">${esc(ld.ai_urgency || "moyenne")}</div></div>
            <div class="ai-kv"><div class="ai-kv-label">Signal budget</div><div class="ai-kv-val">${esc(ld.ai_budget_signal || "Non précisé")}</div></div>
          </div>
          ${ld.ai_summary_fr ? `<p style="margin:0 0 8px"><strong>Résumé :</strong> ${esc(ld.ai_summary_fr)}</p>` : ""}
          ${ld.ai_why_match ? `<p style="margin:0 0 8px"><strong>Pourquoi toi :</strong> ${esc(ld.ai_why_match)}</p>` : ""}
          ${ld.ai_proposed_offer ? `<p style="margin:0 0 8px"><strong>Offre conseillée :</strong> ${esc(ld.ai_proposed_offer)}</p>` : ""}
          ${ld.ai_reply_angle ? `<p style="margin:0"><strong>Angle technique :</strong> ${esc(ld.ai_reply_angle)}</p>` : ""}
        `;
      } else {
        $("#d-ai-content").innerHTML = `
          <p class="muted small" style="margin:0">
            Pas encore qualifié par l'IA locale (score heuristique actuel : <strong>${ld.heuristic_score}/10</strong>).
            Clique sur <strong>Analyser avec l'IA</strong> ci-dessus pour obtenir le diagnostic complet et l'offre recommandée.
          </p>`;
      }

      // CRM fields
      $("#d-crm-status").value = ld.status || "new";
      $("#d-crm-value").value = ld.estimated_value || "";
      $("#d-crm-followup").value = ld.follow_up_date || "";
      $("#d-crm-notes").value = ld.notes || "";

      // Drafts history
      const drafts = ld.drafts || [];
      if (drafts.length && !silent) {
        $("#d-reply-text").value = drafts[0].content;
        $("#d-reply-engine").textContent = `Dernier brouillon (${drafts[0].engine === "llm" ? "IA" : "modèle"}, ${drafts[0].lang.toUpperCase()})`;
      } else if (!silent) {
        $("#d-reply-text").value = "";
        $("#d-reply-engine").textContent = "";
      }
      $("#d-drafts-history").innerHTML = drafts.length
        ? `<div class="muted small" style="margin-top:4px">Historique des brouillons :</div>` +
          drafts.map((dr, i) => `
            <div class="draft-chip" data-draft-idx="${i}">
              <span>${esc(dr.tone)} · ${esc(dr.lang.toUpperCase())} · ${esc(dr.engine === "llm" ? "IA" : "modèle")}</span>
              <span class="muted">${esc(relTime(dr.created_at))}</span>
            </div>`).join("")
        : "";

      $("#drawer-backdrop").classList.remove("hidden");
      $("#lead-drawer").classList.remove("hidden");
    } catch (e) {
      toast(`Erreur ouverture lead : ${e.message}`, "err");
    }
  }

  function closeLeadDrawer() {
    $("#drawer-backdrop").classList.add("hidden");
    $("#lead-drawer").classList.add("hidden");
    state.currentLead = null;
  }

  // --------------------------------------------------------------------------- Annuaire & Capture helpers

  async function ensureDirectoryLoaded() {
    if (state.directory) return state.directory;
    state.directory = await api("/api/directory");
    return state.directory;
  }

  async function loadDirectoryHelpers() {
    const dir = await ensureDirectoryLoaded();
    // Les mots-clés Slack sont affichés et enregistrés par channels.js.
    $("#discord-queries-list").innerHTML = (dir.discord_searches || []).map((q, idx) => `
      <div class="query-item">
        <div>
          <div class="small"><strong>${esc(q.label)}</strong></div>
          <code>${esc(q.query)}</code>
        </div>
        <button class="btn btn-secondary btn-sm" data-copy-dq="${idx}">Copier</button>
      </div>`).join("");
  }

  function todayKey() {
    return new Date().toISOString().slice(0, 10);
  }

  function loadDailyChecks() {
    try {
      const saved = JSON.parse(localStorage.getItem("leadradar_daily_checks") || "{}");
      if (saved.date === todayKey() && saved.ids) return new Set(saved.ids);
    } catch {}
    return new Set();
  }

  function saveDailyChecks(set) {
    localStorage.setItem("leadradar_daily_checks", JSON.stringify({ date: todayKey(), ids: Array.from(set) }));
  }

  function loadSetupChecks() {
    try {
      return new Set(JSON.parse(localStorage.getItem("leadradar_imap_setup") || "[]"));
    } catch {
      return new Set();
    }
  }

  function saveSetupChecks(set) {
    localStorage.setItem("leadradar_imap_setup", JSON.stringify(Array.from(set)));
  }

  function renderQuickList(containerSel, items, checkedSet, kind) {
    const el = $(containerSel);
    if (!el) return;
    el.innerHTML = (items || []).map((it) => {
      const done = checkedSet.has(it.id);
      return `
        <div class="quick-link-row ${done ? "is-done" : ""}">
          <input type="checkbox" data-check-kind="${kind}" data-item-id="${esc(it.id)}" ${done ? "checked" : ""} title="${kind === "setup" ? "Profil créé & alerte IMAP activée" : "Consulté aujourd'hui"}" />
          <div class="quick-link-info">
            <a class="quick-link-title" href="${esc(it.url)}" target="_blank" rel="noopener">${esc(it.name)} ↗</a>
            <div class="quick-link-note" title="${esc(it.note || "")}">${esc(it.note || "")}</div>
          </div>
          <span class="badge badge-lang">${esc(it.lang)}</span>
        </div>`;
    }).join("");
  }

  async function loadManualHubView() {
    const dir = await ensureDirectoryLoaded();
    const hub = dir.manual_hub || {};
    const dailySet = loadDailyChecks();
    const setupSet = loadSetupChecks();

    renderQuickList("#manual-daily-chat", hub.daily_chat || [], dailySet, "daily");
    renderQuickList("#manual-daily-reddit", hub.daily_reddit || [], dailySet, "daily");
    renderQuickList("#manual-daily-communities", hub.daily_communities || [], dailySet, "daily");
    renderQuickList("#manual-weekly-agencies", hub.weekly_agencies || [], dailySet, "daily");
    // Les modèles de messages sont affichés et enregistrés par channels.js.

    const allDaily = [...(hub.daily_chat || []), ...(hub.daily_reddit || []), ...(hub.daily_communities || [])];
    const dailyDone = allDaily.filter((x) => dailySet.has(x.id)).length;
    const dailyPct = allDaily.length ? Math.round((dailyDone / allDaily.length) * 100) : 0;
    const dBadge = $("#manual-daily-badge");
    if (dBadge) {
      dBadge.textContent = `${dailyDone}/${allDaily.length}`;
      dBadge.classList.toggle("subtab-badge-ok", allDaily.length > 0 && dailyDone === allDaily.length);
    }
    const dText = $("#daily-progress-text");
    if (dText) dText.textContent = `${dailyDone} / ${allDaily.length} canaux consultés aujourd'hui (${dailyPct}%)`;
    const dBar = $("#daily-progress-bar");
    if (dBar) dBar.style.width = `${dailyPct}%`;

    const allSetup = hub.setup_imap || [];
    const doneCount = allSetup.filter((x) => setupSet.has(x.id)).length;
    const pct = allSetup.length ? Math.round((doneCount / allSetup.length) * 100) : 0;
    $("#imap-setup-progress").textContent = `${doneCount} / ${allSetup.length} configurées (${pct}%)`;
    $("#imap-setup-bar").style.width = `${pct}%`;
    const sBadge = $("#manual-setup-badge");
    if (sBadge) sBadge.textContent = `${doneCount}/${allSetup.length}`;

    const filteredSetup = allSetup.filter((x) => !state.setupLang || x.lang === state.setupLang);
    renderQuickList("#manual-setup-imap", filteredSetup, setupSet, "setup");
  }

  async function loadDirectoryView() {
    await ensureDirectoryLoaded();
    const renderPerf = () => {
      const perf = (state.statusData && state.statusData.stats && state.statusData.stats.source_perf) || [];
      const maxHot = Math.max(1, ...perf.map((r) => r.hot || 0));
      $("#source-perf-body").innerHTML = perf.length
        ? perf.map((r) => {
            const w = Math.round(((r.hot || 0) / maxHot) * 100);
            return `
            <tr>
              <td><strong>${esc(r.source_name)}</strong></td>
              <td class="col-num">${r.total}</td>
              <td>
                <span class="perf-bar-wrap">
                  <span class="perf-bar"><span class="perf-bar-fill" style="width:${w}%"></span></span>
                  <span class="badge ${r.hot ? "s-high" : ""} num">${r.hot}</span>
                </span>
              </td>
              <td class="col-num">${r.engaged}</td>
              <td class="col-num">${r.won ? `<span class="badge s-high">${r.won}</span>` : r.won}</td>
            </tr>`;
          }).join("")
        : `<tr><td colspan="5" class="muted" style="text-align:center;padding:28px">Lance une collecte pour voir la performance par source.</td></tr>`;
    };
    if (state.statusData) {
      renderPerf();
      refreshStatus().then(() => { if (state.view === "directory") renderPerf(); });
    } else {
      await refreshStatus();
      renderPerf();
    }

    // La liste des communautés (affichage et édition) est gérée par directory.js.
  }

  // --------------------------------------------------------------------------- Vue Sources & IMAP

  function renderSourcesTable() {
    const tbody = $("#sources-table-body");
    if (!tbody) return;
    const all = state.sources || [];
    const alertCount = all.filter((s) => s.enabled && ["broken", "silent", "error"].includes((s.health || {}).state)).length;
    const tabBadge = $("#src-tab-count");
    if (tabBadge) {
      tabBadge.textContent = String(all.length);
      tabBadge.classList.toggle("subtab-badge-warn", alertCount > 0);
      tabBadge.title = alertCount ? `${alertCount} source(s) en alerte` : `${all.length} sources`;
    }
    const q = (state.srcSearch || "").trim().toLowerCase();
    const flt = state.srcFilter || "all";
    const rank = { broken: 0, silent: 1, error: 2 };
    const rows = all
      .filter((s) => {
        if (flt === "enabled" && !s.enabled) return false;
        if (flt === "disabled" && s.enabled) return false;
        if (flt === "alert" && !(s.enabled && ["broken", "silent", "error"].includes((s.health || {}).state))) return false;
        if (q && !`${s.name} ${s.id} ${s.type} ${s.lang}`.toLowerCase().includes(q)) return false;
        return true;
      })
      .sort((a, b) => {
        const ra = a.enabled ? rank[(a.health || {}).state] ?? 3 : 4;
        const rb = b.enabled ? rank[(b.health || {}).state] ?? 3 : 4;
        return ra - rb;
      });

    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="muted" style="text-align:center;padding:28px">Aucune source ne correspond à ce filtre.</td></tr>`;
      return;
    }

    tbody.innerHTML = rows.map((s) => {
      const run = s.run;
      const h = s.health || {};
      const since = h.since ? `dernier succès ${relTime(h.since)}` : "aucun succès";
      let stHtml = `<span class="badge">Jamais lancé</span>`;
      if (run) {
        if (run.status !== "ok") {
          stHtml = `<span class="badge badge-warn">${h.state === "broken" ? "En panne" : "Erreur"}${h.detail ? ` · ${esc(h.detail)}` : ""}</span>`
            + `<div class="muted xs" title="${esc(run.error)}">${esc((run.error || "").slice(0, 80))}</div>`
            + `<div class="muted xs">${esc(since)}</div>`;
        } else if (h.state === "silent") {
          stHtml = `<span class="badge badge-silent">Muette${h.detail ? ` · ${esc(h.detail)}` : ""}</span>`
            + `<div class="muted xs">${esc(h.since ? `dernière annonce ${relTime(h.since)}` : "aucune annonce lue")}</div>`;
        } else {
          stHtml = `<span class="badge s-high">OK · ${run.fetched_count} lus (+${run.new_count})</span><div class="muted xs" style="margin-top:2px">${esc(relTime(run.last_run_at))}</div>`;
        }
      }
      const canDelete = s.id.startsWith("custom-");
      const rowCls = !s.enabled ? "src-disabled" : h.state === "broken" ? "src-down" : h.state === "silent" ? "src-silent" : "";
      return `
        <tr class="${rowCls}">
          <td><input type="checkbox" class="src-toggle" data-sid="${esc(s.id)}" ${s.enabled ? "checked" : ""} style="width:15px;height:15px;cursor:pointer;accent-color:var(--accent-strong)" /></td>
          <td class="src-name-cell"><strong>${esc(s.name)}</strong><div class="src-id-sub">${esc(s.id)}</div></td>
          <td><code>${esc(s.type)}</code></td>
          <td><span class="badge badge-lang">${esc(s.lang || "en")}</span></td>
          <td class="src-state-cell">${stHtml}</td>
          <td class="col-actions">
            <div class="btn-row">
              ${(s.key_fields || []).length ? `<button class="btn ${s.keys_set ? "btn-secondary" : "btn-primary"} btn-xs src-key-one" data-sid="${esc(s.id)}" title="${s.keys_set ? "Clé enregistrée — cliquer pour la remplacer" : "Clé d'API requise"}">${s.keys_set ? "Clé ✓" : "Clé…"}</button>` : ""}
              <button class="btn btn-secondary btn-xs src-refresh-one" data-sid="${esc(s.id)}">Collecter</button>
              ${canDelete ? `<button class="btn btn-danger-ghost btn-xs src-del-one" data-sid="${esc(s.id)}" title="Supprimer">✕</button>` : ""}
            </div>
          </td>
        </tr>`;
    }).join("");
  }

  async function loadSourcesView() {
    if ((state.sources || []).length) renderSourcesTable();
    try {
      const data = await api("/api/sources");
      state.sources = data.sources || [];
      renderSourcesTable();

      const imap = data.imap || {};
      $("#imap-enabled").checked = Boolean(imap.enabled);
      $("#imap-host").value = imap.host || "imap.gmail.com";
      $("#imap-port").value = imap.port || 993;
      $("#imap-user").value = imap.username || "";
      $("#imap-pass").value = "";
      $("#imap-pwd-hint").textContent = imap.password_set ? "(déjà enregistré)" : "";
      $("#imap-folder").value = imap.folder || "INBOX";
      $("#imap-days").value = imap.days_back || 14;
      $("#imap-senders").value = (imap.allowed_senders || []).join("\n");

      const imapBadge = $("#imap-last-run-badge");
      if (data.imap_run) {
        imapBadge.textContent = data.imap_run.status === "ok"
          ? `OK · ${data.imap_run.fetched_count} lus (+${data.imap_run.new_count})`
          : `${(data.imap_health || {}).state === "broken" ? "IMAP en panne" : "Erreur IMAP"}`;
        imapBadge.className = `badge ${data.imap_run.status === "ok" ? "s-high" : "badge-warn"}`;
        if ((data.imap_health || {}).state === "silent") {
          imapBadge.textContent = "IMAP muet · aucune alerte lue depuis des jours";
          imapBadge.className = "badge badge-silent";
        }
      } else {
        imapBadge.textContent = imap.enabled ? "Activé" : "Non connecté";
        imapBadge.className = "badge";
      }

      const red = data.reddit || {};
      $("#red-enabled").checked = Boolean(red.enabled);
      $("#red-client-id").value = red.client_id || "";
      $("#red-username").value = red.username || "";
      $("#red-client-secret").value = "";
      $("#red-secret-hint").textContent = red.client_secret_set ? "(déjà enregistré)" : "";
      const redBadge = $("#reddit-oauth-badge");
      if (red.enabled && red.client_id && red.client_secret_set) {
        redBadge.textContent = "Actif (OAuth2)";
        redBadge.className = "badge s-high";
      } else if (red.client_id && red.client_secret_set) {
        redBadge.textContent = "Configuré (en pause)";
        redBadge.className = "badge";
      } else {
        redBadge.textContent = "Non connecté";
        redBadge.className = "badge";
      }
    } catch (e) {
      toast(`Erreur sources : ${e.message}`, "err");
    }
  }

  // --------------------------------------------------------------------------- Vue Profil, Offres & IA

  function renderOffersEditor(offers) {
    const wrap = $("#offers-editor");
    if (!(offers || []).length) {
      wrap.innerHTML = `<div class="empty-state" style="grid-column:1/-1;padding:24px">Aucune offre configurée. Clique sur « + Ajouter une offre ».</div>`;
      return;
    }
    wrap.innerHTML = (offers || []).map((o, i) => `
      <div class="offer-row" data-offer-idx="${i}">
        <div class="offer-head">
          <input type="text" class="offer-name" value="${esc(o.name || "")}" placeholder="Nom de l'offre" aria-label="Nom de l'offre" />
          <select class="offer-cat" aria-label="Catégorie">
            ${Object.entries(CATEGORY_LABELS).map(([k, lbl]) => `<option value="${k}" ${o.category === k ? "selected" : ""}>${esc(lbl)}</option>`).join("")}
          </select>
          <button type="button" class="btn btn-danger-ghost btn-sm btn-icon-only offer-del" title="Supprimer cette offre" aria-label="Supprimer">✕</button>
        </div>
        <textarea class="offer-pitch" rows="3" placeholder="Pitch court de l'offre…">${esc(o.pitch || "")}</textarea>
      </div>`).join("");
  }

  async function loadSettingsView() {
    try {
      const cfg = await api("/api/config");
      $("#cfg-profile").value = cfg.profile || "";
      renderOffersEditor(cfg.offers || []);

      const ai = cfg.ai || {};
      const auto = cfg.automation || {};
      $("#cfg-auto-collect").checked = auto.auto_collect_enabled !== false;
      $("#cfg-auto-analyze").checked = auto.auto_analyze_after_collect !== false;
      $("#cfg-quit-when-closed").checked = cfg.quit_when_closed !== false;
      $("#cfg-night-enabled").checked = auto.night_mode_enabled !== false;
      $("#cfg-night-time").value = auto.night_time || "03:30";
      $("#cfg-night-drafts").value = auto.night_pregenerate_drafts ?? 10;
      $("#cfg-open-mode").value = cfg.open_mode || "app";
      $("#cfg-ai-enabled").checked = ai.enabled !== false;
      $("#cfg-ai-url").value = ai.url || "";
      $("#cfg-ai-model").value = ai.model || "local";
      $("#cfg-ai-key").value = ai.api_key || "";
      $("#cfg-ai-autostart").checked = Boolean(ai.auto_start_engine);
      $("#cfg-ai-preset").value = ai.engine_preset || "";
      $("#cfg-ai-threshold").value = ai.threshold ?? 7;
      $("#cfg-min-heur").value = cfg.min_heuristic_for_llm ?? 3;
      $("#cfg-min-vram").value = ai.min_free_vram_mb ?? 19000;
      $("#cfg-min-ram").value = ai.min_free_ram_mb ?? 6000;
      $("#cfg-refresh-min").value = cfg.auto_refresh_minutes ?? 90;
      $("#cfg-max-age").value = cfg.max_age_days ?? 21;
    } catch (e) {
      toast(`Erreur config : ${e.message}`, "err");
    }
  }

  // --------------------------------------------------------------------------- Export Briefing

  async function openExportModal() {
    $("#export-modal").classList.remove("hidden");
    await reloadExportPreview();
  }

  async function reloadExportPreview() {
    const days = $("#exp-days").value;
    const min = $("#exp-min").value;
    $("#exp-download-btn").href = `/api/export?days=${days}&min=${min}&download=1`;
    $("#exp-preview").value = "Génération…";
    try {
      const md = await api(`/api/export?days=${days}&min=${min}&format=md`);
      $("#exp-preview").value = md;
    } catch (e) {
      $("#exp-preview").value = `Erreur : ${e.message}`;
    }
  }

  // --------------------------------------------------------------------------- Actions & Événements

  async function triggerCollect(sourceIds = null) {
    try {
      const res = await api("/api/collect", { method: "POST", body: sourceIds ? { source_ids: sourceIds } : {} });
      toast(res.started ? "Collecte lancée en arrière-plan…" : "Une collecte est déjà en cours.", "ok");
      state.wasBusy = true;
      await refreshStatus();
    } catch (e) {
      toast(`Erreur collecte : ${e.message}`, "err");
    }
  }

  async function triggerAnalyze(leadIds = null) {
    try {
      const res = await api("/api/analyze", { method: "POST", body: leadIds ? { lead_ids: leadIds } : {} });
      toast(res.started ? "Analyse IA démarrée…" : "Analyse IA déjà en cours ou désactivée.", res.started ? "ok" : "");
      state.wasBusy = true;
      await refreshStatus();
    } catch (e) {
      toast(`Erreur analyse IA : ${e.message}`, "err");
    }
  }

  function bindEvents() {
    // Nav & sous-onglets génériques
    $$(".nav-item").forEach((btn) => btn.addEventListener("click", () => switchView(btn.dataset.view)));
    document.addEventListener("click", (e) => {
      const tabBtn = e.target.closest("[data-tabgroup] .subtab[data-tab]");
      if (!tabBtn) return;
      const group = tabBtn.closest("[data-tabgroup]").dataset.tabgroup;
      switchSubtab(group, tabBtn.dataset.tab);
    });

    // Topbar
    $("#btn-collect-top").addEventListener("click", () => triggerCollect());
    $("#btn-analyze-top").addEventListener("click", () => triggerAnalyze());
    $("#btn-capture-top").addEventListener("click", () => {
      switchView("capture");
      setTimeout(() => $("#cap-body").focus(), 60);
    });
    $("#btn-export-top").addEventListener("click", openExportModal);

    // KPI shortcuts
    $$(".kpi-card").forEach((card) => {
      card.addEventListener("click", () => {
        const k = card.dataset.kpi;
        if (k === "pipeline") {
          switchView("crm");
          return;
        }
        if (k === "hot") {
          state.filters.min_score = (state.statusData?.stats?.threshold) || 7;
          state.filters.status = "new";
          state.filters.days = 7;
        } else if (k === "today") {
          state.filters.min_score = (state.statusData?.stats?.threshold) || 7;
          state.filters.status = "";
          state.filters.days = 1;
        } else if (k === "ai") {
          state.filters.min_score = 0;
          state.filters.status = "";
          state.filters.days = 30;
        }
        state.activeKpi = k;
        syncFilterControls();
        switchView("feed");
      });
    });

    // Filtres feed
    const clearKpi = () => { state.activeKpi = null; syncKpiActive(); };
    const reloadFilteredLeads = () => loadLeads({ reset: true });
    let searchDebounce = null;
    $("#f-search").addEventListener("input", (e) => {
      state.filters.search = e.target.value;
      clearKpi();
      clearTimeout(searchDebounce);
      searchDebounce = setTimeout(reloadFilteredLeads, 220);
    });
    $$("#f-lang-pills .pill").forEach((p) => {
      p.addEventListener("click", () => {
        $$("#f-lang-pills .pill").forEach((x) => x.classList.remove("active"));
        p.classList.add("active");
        state.filters.lang = p.dataset.lang;
        clearKpi();
        reloadFilteredLeads();
      });
    });
    $("#f-min-score").addEventListener("change", (e) => { state.filters.min_score = Number(e.target.value); clearKpi(); reloadFilteredLeads(); });
    $("#f-category").addEventListener("change", (e) => { state.filters.category = e.target.value; clearKpi(); updateMoreFiltersBadge(); reloadFilteredLeads(); });
    $("#f-source").addEventListener("change", (e) => { state.filters.source_id = e.target.value; clearKpi(); updateMoreFiltersBadge(); reloadFilteredLeads(); });
    $("#f-days").addEventListener("change", (e) => { state.filters.days = Number(e.target.value); clearKpi(); updateMoreFiltersBadge(); reloadFilteredLeads(); });
    $("#f-status").addEventListener("change", (e) => { state.filters.status = e.target.value; clearKpi(); reloadFilteredLeads(); });
    $("#f-sort").addEventListener("change", (e) => { state.filters.sort = e.target.value; updateMoreFiltersBadge(); reloadFilteredLeads(); });
    $("#f-starred-btn").addEventListener("click", () => {
      state.filters.starred = !state.filters.starred;
      $("#f-starred-btn").classList.toggle("starred", state.filters.starred);
      clearKpi();
      reloadFilteredLeads();
    });
    $("#btn-more-filters")?.addEventListener("click", () => {
      state.moreFiltersOpen = !state.moreFiltersOpen;
      $("#feed-more-filters")?.classList.toggle("hidden", !state.moreFiltersOpen);
      $("#btn-more-filters").setAttribute("aria-expanded", state.moreFiltersOpen ? "true" : "false");
      updateMoreFiltersBadge();
    });
    $("#btn-reset-filters").addEventListener("click", () => {
      state.filters = { search: "", lang: "", min_score: 0, category: "", source_id: "", days: 7, status: "", sort: "score", starred: false };
      state.activeKpi = null;
      syncFilterControls();
      reloadFilteredLeads();
    });

    // Click sur les cartes leads (délégation)
    $("#leads-list").addEventListener("click", async (e) => {
      const actBtn = e.target.closest("[data-act]");
      if (actBtn) {
        e.stopPropagation();
        const id = actBtn.dataset.id;
        const act = actBtn.dataset.act;
        const lead = state.leads.find((x) => x.id === id);
        if (!lead) return;
        const patch = act === "star" ? { starred: !lead.starred }
          : act === "todo" ? { status: "todo" }
          : act === "ignore" ? { status: "ignored" } : null;
        if (patch) {
          await api(`/api/leads/${id}`, { method: "PATCH", body: patch });
          toast(act === "ignore" ? "Lead ignoré" : act === "todo" ? "Ajouté à « À répondre »" : "Mis à jour", "ok");
          loadLeads();
          refreshStatus();
        }
        return;
      }
      if (e.target.closest("[data-stop-open]")) return;
      const card = e.target.closest(".lead-card");
      if (card) openLeadDrawer(card.dataset.id);
    });

    // Click sur les cartes Kanban
    $("#kanban-board").addEventListener("click", async (e) => {
      const mv = e.target.closest("[data-move]");
      if (mv) {
        e.stopPropagation();
        await api(`/api/leads/${mv.dataset.id}`, { method: "PATCH", body: { status: mv.dataset.move } });
        loadKanban();
        refreshStatus();
        return;
      }
      if (e.target.closest("[data-stop-open]")) return;
      const card = e.target.closest(".kanban-card");
      if (card) openLeadDrawer(card.dataset.id);
    });

    // Drawer events
    $("#d-close-btn").addEventListener("click", closeLeadDrawer);
    $("#drawer-backdrop").addEventListener("click", closeLeadDrawer);
    $("#d-star-btn").addEventListener("click", async () => {
      if (!state.currentLead) return;
      const next = !state.currentLead.starred;
      await api(`/api/leads/${state.currentLead.id}`, { method: "PATCH", body: { starred: next } });
      await openLeadDrawer(state.currentLead.id, true);
      if (state.view === "feed") loadLeads();
    });
    $("#d-analyze-one-btn").addEventListener("click", () => {
      if (state.currentLead) triggerAnalyze([state.currentLead.id]);
    });
    $("#d-gen-reply-btn").addEventListener("click", async () => {
      if (!state.currentLead) return;
      const btn = $("#d-gen-reply-btn");
      btn.disabled = true;
      btn.textContent = "Génération…";
      try {
        const res = await api(`/api/leads/${state.currentLead.id}/draft-reply`, {
          method: "POST",
          body: { tone: $("#d-reply-tone").value, lang: $("#d-reply-lang").value },
        });
        $("#d-reply-text").value = res.draft.content;
        $("#d-reply-engine").textContent = `Généré via ${res.draft.engine === "llm" ? "IA locale" : "modèle intelligent"} (${res.draft.lang.toUpperCase()})`;
        await openLeadDrawer(state.currentLead.id, true);
      } catch (e) {
        toast(`Erreur génération : ${e.message}`, "err");
      } finally {
        btn.disabled = false;
        btn.textContent = "Générer";
      }
    });
    $("#d-copy-reply-btn").addEventListener("click", () => {
      const txt = $("#d-reply-text").value.trim();
      if (!txt) return toast("Génère ou écris d'abord une réponse.");
      copyText(txt, "Réponse copiée !");
    });
    $("#d-copy-mark-btn").addEventListener("click", async () => {
      if (!state.currentLead) return;
      const txt = $("#d-reply-text").value.trim();
      if (txt) await copyText(txt, "Réponse copiée et lead marqué « Répondu » !");
      await api(`/api/leads/${state.currentLead.id}`, { method: "PATCH", body: { status: "replied" } });
      $("#d-crm-status").value = "replied";
      await openLeadDrawer(state.currentLead.id, true);
      if (state.view === "feed") loadLeads();
      if (state.view === "crm") loadKanban();
      refreshStatus();
    });
    $("#d-drafts-history").addEventListener("click", (e) => {
      const chip = e.target.closest("[data-draft-idx]");
      if (!chip || !state.currentLead) return;
      const dr = (state.currentLead.drafts || [])[Number(chip.dataset.draftIdx)];
      if (dr) {
        $("#d-reply-text").value = dr.content;
        $("#d-reply-engine").textContent = `Brouillon du ${relTime(dr.created_at)} (${dr.lang.toUpperCase()})`;
      }
    });
    $("#d-save-crm-btn").addEventListener("click", async () => {
      if (!state.currentLead) return;
      await api(`/api/leads/${state.currentLead.id}`, {
        method: "PATCH",
        body: {
          status: $("#d-crm-status").value,
          estimated_value: $("#d-crm-value").value,
          follow_up_date: $("#d-crm-followup").value,
          notes: $("#d-crm-notes").value,
        },
      });
      toast("Suivi CRM enregistré", "ok");
      await openLeadDrawer(state.currentLead.id, true);
      if (state.view === "feed") loadLeads();
      if (state.view === "crm") loadKanban();
      refreshStatus();
    });
    $("#d-delete-btn").addEventListener("click", async () => {
      if (!state.currentLead) return;
      if (!confirm("Supprimer définitivement ce lead de la base locale ?")) return;
      await api(`/api/leads/${state.currentLead.id}`, { method: "DELETE" });
      closeLeadDrawer();
      toast("Lead supprimé", "ok");
      if (state.view === "feed") loadLeads();
      if (state.view === "crm") loadKanban();
      refreshStatus();
    });

    // Capture Discord/Slack form
    $("#capture-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await api("/api/leads/capture", {
          method: "POST",
          body: {
            source_name: $("#cap-source").value,
            lang: $("#cap-lang").value,
            author: $("#cap-author").value,
            external_url: $("#cap-url").value,
            title: $("#cap-title").value,
            body: $("#cap-body").value,
            auto_analyze: $("#cap-auto-ai").checked,
          },
        });
        $("#cap-title").value = "";
        $("#cap-body").value = "";
        $("#cap-author").value = "";
        $("#cap-url").value = "";
        toast("Message capturé et qualifié !", "ok");
        refreshStatus();
        if (res.lead) openLeadDrawer(res.lead.id);
      } catch (err) {
        toast(`Erreur capture : ${err.message}`, "err");
      }
    });
    $("#btn-copy-slack").addEventListener("click", () => copyText($("#slack-keywords-box").value, "Mots-clés Slack copiés !"));
    $("#discord-queries-list").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-copy-dq]");
      if (!btn || !state.directory) return;
      const q = state.directory.discord_searches[Number(btn.dataset.copyDq)];
      if (q) copyText(q.query, `Requête « ${q.label} » copiée !`);
    });

    // Page Accès rapides (sources manuelles)
    $("#btn-manual-capture").addEventListener("click", () => {
      switchView("capture");
      setTimeout(() => $("#cap-body").focus(), 60);
    });
    $("#btn-reset-daily").addEventListener("click", () => {
      saveDailyChecks(new Set());
      loadManualHubView();
      toast("Checklist du jour réinitialisée", "ok");
    });
    $("#view-manual").addEventListener("change", (e) => {
      const cb = e.target.closest("input[data-check-kind]");
      if (!cb) return;
      const kind = cb.dataset.checkKind;
      const id = cb.dataset.itemId;
      if (kind === "daily") {
        const s = loadDailyChecks();
        if (cb.checked) s.add(id); else s.delete(id);
        saveDailyChecks(s);
      } else if (kind === "setup") {
        const s = loadSetupChecks();
        if (cb.checked) s.add(id); else s.delete(id);
        saveSetupChecks(s);
      }
      loadManualHubView();
    });
    // Une liste a été modifiée dans channels.js : on relit et on redessine la page ouverte.
    document.addEventListener("leadradar:channels-changed", () => {
      state.directory = null;
      if (state.view === "capture") loadDirectoryHelpers();
      if (state.view === "manual") loadManualHubView();
    });
    $("#btn-copy-tpl-agency").addEventListener("click", () => copyText($("#tpl-agency-body").value, "Modèle Agence copié !"));
    $("#btn-copy-tpl-funding").addEventListener("click", () => copyText($("#tpl-funding-body").value, "Modèle CTO Startup copié !"));
    $$("#setup-lang-pills .pill").forEach((p) => {
      p.addEventListener("click", () => {
        $$("#setup-lang-pills .pill").forEach((x) => x.classList.remove("active"));
        p.classList.add("active");
        state.setupLang = p.dataset.slang;
        resetScroll($("#manual-setup-imap"));
        loadManualHubView();
      });
    });

    // Sources & IMAP
    $("#btn-collect-sources").addEventListener("click", () => triggerCollect());
    $("#src-search")?.addEventListener("input", (e) => {
      state.srcSearch = e.target.value;
      renderSourcesTable();
      resetScroll($('[data-panel="sources:auto"] .table-wrap'));
    });
    $$("#src-filter-pills .pill").forEach((p) => {
      p.addEventListener("click", () => {
        $$("#src-filter-pills .pill").forEach((x) => x.classList.remove("active"));
        p.classList.add("active");
        state.srcFilter = p.dataset.sfilter || "all";
        renderSourcesTable();
        resetScroll($('[data-panel="sources:auto"] .table-wrap'));
      });
    });
    const openAddSourceModal = () => {
      $("#add-source-modal")?.classList.remove("hidden");
      setTimeout(() => $("#ns-name")?.focus(), 40);
    };
    const closeAddSourceModal = () => {
      $("#add-source-modal")?.classList.add("hidden");
    };
    $("#btn-open-add-source")?.addEventListener("click", openAddSourceModal);
    $("#add-source-close-btn")?.addEventListener("click", closeAddSourceModal);
    $("#add-source-cancel-btn")?.addEventListener("click", closeAddSourceModal);
    $("#add-source-modal")?.addEventListener("click", (e) => {
      if (e.target.id === "add-source-modal") closeAddSourceModal();
    });
    $("#sources-table-body").addEventListener("change", async (e) => {
      const cb = e.target.closest(".src-toggle");
      if (!cb) return;
      await api(`/api/sources/${cb.dataset.sid}`, { method: "PATCH", body: { enabled: cb.checked } });
      const item = (state.sources || []).find((x) => x.id === cb.dataset.sid);
      if (item) item.enabled = cb.checked;
      renderSourcesTable();
      toast(cb.checked ? "Source activée" : "Source désactivée", "ok");
    });
    $("#sources-table-body").addEventListener("click", async (e) => {
      const refBtn = e.target.closest(".src-refresh-one");
      if (refBtn) {
        triggerCollect([refBtn.dataset.sid]);
        return;
      }
      const keyBtn = e.target.closest(".src-key-one");
      if (keyBtn) {
        const src = (state.sources || []).find((x) => x.id === keyBtn.dataset.sid);
        if (!src) return;
        const keys = {};
        for (const field of src.key_fields || []) {
          const v = prompt(`${src.name}\n\nValeur pour « ${field} » :`);
          if (v === null) return;
          if (v.trim()) keys[field] = v.trim();
        }
        if (!Object.keys(keys).length) return;
        await api(`/api/sources/${src.id}`, { method: "PATCH", body: { keys, enabled: true } });
        toast("Clé enregistrée, source activée", "ok");
        loadSourcesView();
        return;
      }
      const delBtn = e.target.closest(".src-del-one");
      if (delBtn && confirm("Supprimer cette source personnalisée ?")) {
        await api(`/api/sources/${delBtn.dataset.sid}`, { method: "DELETE" });
        toast("Source supprimée", "ok");
        loadSourcesView();
        populateSourceFilter();
      }
    });
    $("#ns-type").addEventListener("change", (e) => {
      const t = e.target.value;
      $("#ns-field-base").classList.toggle("hidden", t !== "discourse");
      $("#ns-field-path").classList.toggle("hidden", t !== "discourse");
      $("#ns-field-sub").classList.toggle("hidden", t !== "reddit");
      $("#ns-field-url").classList.toggle("hidden", t !== "rss");
    });
    $("#add-source-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api("/api/sources", {
          method: "POST",
          body: {
            type: $("#ns-type").value,
            name: $("#ns-name").value,
            lang: $("#ns-lang").value,
            default_category: $("#ns-cat").value,
            base_url: $("#ns-base-url").value,
            path: $("#ns-path").value,
            subreddit: $("#ns-subreddit").value,
            url: $("#ns-rss-url").value,
          },
        });
        $("#ns-name").value = "";
        $("#add-source-modal")?.classList.add("hidden");
        toast("Nouvelle source ajoutée !", "ok");
        loadSourcesView();
        populateSourceFilter();
      } catch (err) {
        toast(`Erreur : ${err.message}`, "err");
      }
    });
    // Reddit OAuth2
    $("#btn-test-reddit").addEventListener("click", async () => {
      $("#red-test-result").textContent = "Test de connexion OAuth2 Reddit…";
      try {
        const res = await api("/api/reddit/test", {
          method: "POST",
          body: {
            client_id: $("#red-client-id").value.trim(),
            client_secret: $("#red-client-secret").value.trim(),
            username: $("#red-username").value.trim(),
          },
        });
        $("#red-test-result").textContent = res.ok ? `✓ ${res.message}` : `✕ ${res.error}`;
      } catch (err) {
        $("#red-test-result").textContent = `✕ ${err.message}`;
      }
    });
    $("#btn-collect-reddit").addEventListener("click", () => {
      const redditIds = (state.sources || []).filter((s) => s.type === "reddit").map((s) => s.id);
      if (!redditIds.length) return toast("Aucune source Reddit configurée.");
      triggerCollect(redditIds);
    });
    $("#reddit-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api("/api/config", {
          method: "PUT",
          body: {
            reddit: {
              enabled: $("#red-enabled").checked,
              client_id: $("#red-client-id").value.trim(),
              client_secret: $("#red-client-secret").value.trim(),
              username: $("#red-username").value.trim(),
              sync_sources: true,
            },
          },
        });
        toast("Reddit OAuth enregistré et 8 subreddits synchronisés !", "ok");
        loadSourcesView();
        populateSourceFilter();
      } catch (err) {
        toast(`Erreur Reddit OAuth : ${err.message}`, "err");
      }
    });

    const IMAP_PRESETS = {
      gmail: {
        host: "imap.gmail.com",
        port: 993,
        html: 'Active la validation en 2 étapes puis génère un mot de passe d\'application sur <a href="https://myaccount.google.com/apppasswords" target="_blank" rel="noopener">myaccount.google.com/apppasswords ↗</a>.',
      },
      outlook: {
        host: "outlook.office365.com",
        port: 993,
        html: 'Génère un mot de passe d\'application depuis <a href="https://account.microsoft.com/security" target="_blank" rel="noopener">account.microsoft.com/security ↗</a>.',
      },
      infomaniak: {
        host: "mail.infomaniak.com",
        port: 993,
        html: 'Crée un mot de passe d\'application IMAP dans Manager Infomaniak → Sécurité.',
      },
      ovh: {
        host: "ssl0.ovh.net",
        port: 993,
        html: 'Utilise ton adresse e-mail OVH complète et son mot de passe IMAP (port SSL 993).',
      },
      yahoo: {
        host: "imap.mail.yahoo.com",
        port: 993,
        html: 'Crée un mot de passe d\'application depuis Sécurité du compte Yahoo.',
      },
    };
    $("#imap-preset").addEventListener("change", (e) => {
      const p = IMAP_PRESETS[e.target.value];
      if (!p) {
        $("#imap-preset-help").innerHTML = "";
        return;
      }
      $("#imap-host").value = p.host;
      $("#imap-port").value = p.port;
      $("#imap-preset-help").innerHTML = p.html;
    });
    $("#btn-copy-email-filter").addEventListener("click", () => {
      const domains = $("#imap-senders").value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
      const query = domains.length ? `from:(${domains.join(" OR ")})` : "from:(malt.fr OR free-work.com OR comet.co OR getonbrd.com OR arc.dev OR lemon.io)";
      copyText(query, "Filtre de recherche Gmail/Outlook copié !");
    });
    $("#btn-collect-imap").addEventListener("click", () => triggerCollect(["imap-alerts"]));
    $("#btn-test-imap").addEventListener("click", async () => {
      $("#imap-test-result").textContent = "Test de connexion IMAP SSL…";
      try {
        const res = await api("/api/imap/test", {
          method: "POST",
          body: {
            host: $("#imap-host").value,
            port: Number($("#imap-port").value || 993),
            username: $("#imap-user").value,
            password: $("#imap-pass").value,
            folder: $("#imap-folder").value,
          },
        });
        $("#imap-test-result").textContent = res.ok ? `✓ ${res.message}` : `✕ ${res.error}`;
      } catch (err) {
        $("#imap-test-result").textContent = `✕ ${err.message}`;
      }
    });
    $("#imap-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const senders = $("#imap-senders").value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
      try {
        await api("/api/config", {
          method: "PUT",
          body: {
            imap: {
              enabled: $("#imap-enabled").checked,
              host: $("#imap-host").value.trim(),
              port: Number($("#imap-port").value || 993),
              username: $("#imap-user").value.trim(),
              password: $("#imap-pass").value,
              folder: $("#imap-folder").value.trim() || "INBOX",
              days_back: Number($("#imap-days").value || 14),
              allowed_senders: senders,
            },
          },
        });
        toast("Configuration IMAP enregistrée", "ok");
        loadSourcesView();
      } catch (err) {
        toast(`Erreur IMAP : ${err.message}`, "err");
      }
    });

    // Settings
    $("#btn-run-nightly-now").addEventListener("click", async () => {
      try {
        const res = await api("/api/run-nightly", { method: "POST", body: {} });
        toast(res.started ? "Routine complète lancée (collecte + IA + brouillons Top 10)…" : "La routine complète est déjà en cours.", "ok");
        state.wasBusy = true;
        refreshStatus();
      } catch (err) {
        toast(`Erreur routine : ${err.message}`, "err");
      }
    });
    $("#btn-install-shortcuts").addEventListener("click", async () => {
      try {
        const res = await api("/api/desktop/install", { method: "POST", body: {} });
        toast(`Raccourci Bureau créé ! ${res.night_task_msg || ""}`, "ok");
      } catch (err) {
        toast(`Erreur raccourci : ${err.message}`, "err");
      }
    });
    $("#btn-stop-ai").addEventListener("click", async () => {
      try {
        await api("/api/analyze/stop", { method: "POST", body: {} });
        toast("Analyse IA interrompue et VRAM libérée.", "ok");
        refreshStatus();
      } catch (err) {
        toast(`Erreur arrêt IA : ${err.message}`, "err");
      }
    });
    $("#btn-shutdown-srv").addEventListener("click", async () => {
      if (!confirm("Arrêter complètement le service LeadRadar en arrière-plan ? (Tu pourras le relancer depuis le raccourci Bureau.)")) return;
      try {
        await api("/api/shutdown", { method: "POST", body: {} });
        toast("Service arrêté proprement.", "ok");
        setTimeout(() => window.close(), 500);
      } catch (err) {
        toast(`Erreur arrêt : ${err.message}`, "err");
      }
    });

    // Dans la fenêtre d'application dédiée (--app=), ouvrir les liens externes dans le Chrome principal (sessions connectées)
    document.addEventListener("click", (e) => {
      const link = e.target.closest('a[target="_blank"]');
      if (!link) return;
      const href = link.getAttribute("href") || "";
      if (!href.startsWith("http://") && !href.startsWith("https://")) return;
      const isAppWindow = window.matchMedia("(display-mode: standalone)").matches ||
        window.matchMedia("(display-mode: minimal-ui)").matches ||
        (window.outerHeight - window.innerHeight < 90);
      if (isAppWindow) {
        e.preventDefault();
        api("/api/open-external", { method: "POST", body: { url: href } }).catch(() => window.open(href, "_blank", "noopener"));
      }
    });

    $("#btn-add-offer").addEventListener("click", () => {
      const current = readOffersFromDom();
      current.push({ id: `offer-${Date.now()}`, name: "", category: "freelance", pitch: "" });
      renderOffersEditor(current);
    });
    $("#offers-editor").addEventListener("click", (e) => {
      const del = e.target.closest(".offer-del");
      if (!del) return;
      const idx = Number(del.closest(".offer-row").dataset.offerIdx);
      const current = readOffersFromDom();
      current.splice(idx, 1);
      renderOffersEditor(current);
    });
    $("#settings-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await api("/api/config", {
          method: "PUT",
          body: {
            profile: $("#cfg-profile").value,
            offers: readOffersFromDom(),
            open_mode: $("#cfg-open-mode").value,
            quit_when_closed: $("#cfg-quit-when-closed").checked,
            min_heuristic_for_llm: Number($("#cfg-min-heur").value || 3),
            auto_refresh_minutes: Number($("#cfg-refresh-min").value || 120),
            max_age_days: Number($("#cfg-max-age").value || 21),
            automation: {
              auto_collect_enabled: $("#cfg-auto-collect").checked,
              auto_analyze_after_collect: $("#cfg-auto-analyze").checked,
              night_mode_enabled: $("#cfg-night-enabled").checked,
              night_time: $("#cfg-night-time").value || "03:30",
              night_pregenerate_drafts: Number($("#cfg-night-drafts").value || 10),
            },
            ai: {
              enabled: $("#cfg-ai-enabled").checked,
              url: $("#cfg-ai-url").value.trim(),
              model: $("#cfg-ai-model").value.trim() || "local",
              api_key: $("#cfg-ai-key").value,
              auto_start_engine: $("#cfg-ai-autostart").checked,
              engine_preset: $("#cfg-ai-preset").value.trim(),
              threshold: Number($("#cfg-ai-threshold").value || 7),
              min_free_vram_mb: Number($("#cfg-min-vram").value || 19000),
              min_free_ram_mb: Number($("#cfg-min-ram").value || 6000),
            },
          },
        });
        toast(res.task_sync_msg ? `Configuration enregistrée (${res.task_sync_msg})` : "Configuration enregistrée !", "ok");
        refreshStatus();
      } catch (err) {
        toast(`Erreur enregistrement : ${err.message}`, "err");
      }
    });

    // Export modal
    $("#export-close-btn").addEventListener("click", () => $("#export-modal").classList.add("hidden"));
    $("#export-modal").addEventListener("click", (e) => { if (e.target.id === "export-modal") $("#export-modal").classList.add("hidden"); });
    $("#exp-reload-btn").addEventListener("click", reloadExportPreview);
    $("#exp-days").addEventListener("change", reloadExportPreview);
    $("#exp-min").addEventListener("change", reloadExportPreview);
    $("#exp-copy-btn").addEventListener("click", () => copyText($("#exp-preview").value, "Briefing Markdown copié !"));

    // Raccourcis clavier globaux
    document.addEventListener("keydown", (e) => {
      const tag = (e.target.tagName || "").toLowerCase();
      const inInput = tag === "input" || tag === "textarea" || tag === "select";
      if (e.key === "Escape") {
        closeLeadDrawer();
        $("#export-modal").classList.add("hidden");
        $("#add-source-modal")?.classList.add("hidden");
        return;
      }
      if (inInput) return;
      if (isProspectionView(state.view)) return; // R, A, N et / appartiennent au radar d'annonces
      if (e.key === "/") {
        e.preventDefault();
        if (state.view !== "feed") switchView("feed");
        setTimeout(() => {
          const input = $("#f-search");
          if (!input) return;
          input.focus({ preventScroll: true });
          input.select();
        }, 0);
      } else if (e.key.toLowerCase() === "r") {
        e.preventDefault();
        triggerCollect();
      } else if (e.key.toLowerCase() === "a") {
        e.preventDefault();
        triggerAnalyze();
      } else if (e.key.toLowerCase() === "n") {
        e.preventDefault();
        switchView("capture");
        setTimeout(() => $("#cap-body").focus(), 60);
      }
    });
  }

  function readOffersFromDom() {
    return $$("#offers-editor .offer-row").map((row, idx) => ({
      id: `offer_${idx + 1}`,
      name: row.querySelector(".offer-name").value.trim(),
      category: row.querySelector(".offer-cat").value,
      pitch: row.querySelector(".offer-pitch").value.trim(),
    })).filter((o) => o.name || o.pitch);
  }

  function syncKpiActive() {
    $$(".kpi-card").forEach((c) => c.classList.toggle("is-active", Boolean(state.activeKpi && c.dataset.kpi === state.activeKpi)));
  }

  function updateMoreFiltersBadge() {
    const f = state.filters;
    let count = 0;
    if (f.category) count++;
    if (f.source_id) count++;
    if (f.days !== 7) count++;
    if (f.sort !== "score") count++;
    const dot = $("#f-more-count");
    if (dot) {
      dot.textContent = String(count);
      dot.classList.toggle("hidden", count === 0);
    }
    $("#btn-more-filters")?.classList.toggle("is-active", state.moreFiltersOpen || count > 0);
  }

  function syncFilterControls() {
    const f = state.filters;
    $("#f-search").value = f.search;
    $("#f-min-score").value = String(f.min_score);
    $("#f-category").value = f.category;
    $("#f-source").value = f.source_id;
    $("#f-days").value = String(f.days);
    $("#f-status").value = f.status;
    $("#f-sort").value = f.sort;
    $("#f-starred-btn").classList.toggle("starred", f.starred);
    $$("#f-lang-pills .pill").forEach((p) => p.classList.toggle("active", p.dataset.lang === f.lang));
    updateMoreFiltersBadge();
    syncKpiActive();
  }

  // --------------------------------------------------------------------------- Boot

  function buildClipperHref() {
    const origin = window.location.origin;
    const js = `(function(){var s=(window.getSelection?String(window.getSelection()):'').trim();if(!s){var m=document.querySelector('meta[name="description"]');if(m)s=m.content||'';}var u='${origin}/?capture=1&title='+encodeURIComponent((document.title||'').slice(0,220))+'&url='+encodeURIComponent(location.href)+'&body='+encodeURIComponent(s.slice(0,1800));window.open(u,'leadradar_clipper','width=1100,height=820');})();`;
    return "javascript:" + js;
  }

  function guessCaptureSource(urlStr) {
    const u = (urlStr || "").toLowerCase();
    if (u.includes("reddit.com")) return "Reddit · Capture";
    if (u.includes("linkedin.com")) return "LinkedIn · Post / DM";
    if (u.includes("supabase")) return "Discord · Supabase";
    if (u.includes("lovable")) return "Discord · Lovable";
    if (u.includes("bolt") || u.includes("stackblitz")) return "Discord · Bolt / StackBlitz";
    if (u.includes("cursor") || u.includes("replit")) return "Discord · Cursor / Replit";
    if (u.includes("slack.com")) return "Slack · No-Code France";
    if (u.includes("sortlist") || u.includes("clutch.co") || u.includes("webflow") || u.includes("framer") || u.includes("awwwards")) {
      return "Agence Web · Prospection";
    }
    return "Indie Hackers / Shopify / Autre";
  }

  function initWebClipper() {
    const href = buildClipperHref();
    for (const sel of ["#clipper-bookmarklet", "#clipper-bookmarklet-manual"]) {
      const el = $(sel);
      if (el) {
        el.setAttribute("href", href);
        el.addEventListener("click", (e) => {
          e.preventDefault();
          toast("Glisse ce bouton vers ta barre de favoris Chrome (Ctrl+Maj+B) !");
        });
      }
    }
    const copyBtn = $("#btn-copy-clipper");
    if (copyBtn) {
      copyBtn.addEventListener("click", () => copyText(href, "Code du favori Web Clipper copié !"));
    }

    // Pré-remplissage automatique si ouvert via le Web Clipper (?capture=1&...)
    const qs = new URLSearchParams(window.location.search);
    if (qs.get("capture") === "1") {
      const title = qs.get("title") || "";
      const url = qs.get("url") || "";
      const body = qs.get("body") || "";
      $("#cap-source").value = guessCaptureSource(url);
      $("#cap-title").value = title;
      $("#cap-url").value = url;
      $("#cap-body").value = body;
      switchView("capture");
      history.replaceState(null, "", "/");
      toast("Message pré-rempli depuis le Web Clipper ! Vérifie et clique sur Analyser.", "ok");
      setTimeout(() => ($("#cap-body").value ? $("#cap-title") : $("#cap-body")).focus(), 80);
    }
  }

  async function boot() {
    initTheme();
    bindEvents();
    initWebClipper();
    window.addEventListener("pagehide", () => {
      try { navigator.sendBeacon("/api/bye"); } catch {}
    });
    const bootTasks = [populateSourceFilter(), refreshStatus()];
    if (state.view === "feed") bootTasks.push(loadLeads());
    await Promise.all(bootTasks);
    state.pollTimer = setInterval(refreshStatus, 4000);
  }

  boot();
})();
