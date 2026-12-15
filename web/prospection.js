/* Prospection — outil autonome hébergé dans LeadRadar.
   Il partage la coque (barre latérale, thème) mais rien d'autre : ses routes sont sous /api/prospection/
   et app.js le prévient seulement des changements de page par l'évènement « leadradar:view ». */
(() => {
  "use strict";

  const root = document.getElementById("view-prospection");
  if (!root) return;

  const SEVERITY_LABEL = { 3: "Visible par les visiteurs", 2: "Sérieux", 1: "À améliorer" };
  const LANG_LABEL = { fr: "FR", pt: "PT", es: "ES", en: "EN" };
  const TABS = [
    { id: "active", label: "Tous" },
    { id: "new", label: "À trier" },
    { id: "shortlist", label: "À contacter" },
    { id: "contacted", label: "Contactés" },
    { id: "replied", label: "Réponses" },
    { id: "client", label: "Clients" },
    { id: "due", label: "Relances dues" },
    { id: "dropped", label: "Écartés" },
  ];

  const st = {
    active: false,
    meta: null,
    counts: null,
    job: null,
    rows: [],
    selectedId: null,
    detail: null,
    mode: "search",
    searches: [],
    filters: { status: "active", campaign: "", min: 0, q: "" },
    timer: null,
    wasRunning: false,
    saveTimer: null,
  };

  const $ = (sel) => root.querySelector(sel);

  function esc(str) {
    return String(str ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function toast(msg, kind = "") {
    const box = document.getElementById("toast-container");
    if (!box) return;
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = msg;
    box.appendChild(el);
    setTimeout(() => el.remove(), 4200);
  }

  async function api(path, opts = {}) {
    const res = await fetch(`/api/prospection/${path}`, {
      method: opts.method || "GET",
      headers: { "Content-Type": "application/json" },
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `Erreur HTTP ${res.status}`);
    return data;
  }

  async function copy(text, okMsg) {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
    }
    toast(okMsg, "ok");
  }

  function scoreClass(score) {
    if (score >= 7) return "px-s-high";
    if (score >= 4) return "px-s-mid";
    return "px-s-low";
  }

  function ago(iso) {
    if (!iso) return "";
    const sec = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
    if (sec < 3600) return `il y a ${Math.max(1, Math.floor(sec / 60))} min`;
    if (sec < 86400) return `il y a ${Math.floor(sec / 3600)} h`;
    return `il y a ${Math.floor(sec / 86400)} j`;
  }

  // ------------------------------------------------------------------ Squelette de la page

  function renderShell() {
    const trades = (st.meta?.trades || []).map((t) => `<option value="${esc(t.id)}">${esc(t.label)}</option>`).join("");
    root.innerHTML = `
      <div class="px">
        <section class="px-finder">
          <div class="px-finder-head">
            <div>
              <h2>Trouver des sites à réparer</h2>
              <p class="muted small">Cherche des commerces, visite la page d'accueil de chacun et relève ce qui cloche. Rien n'est envoyé : tu décides qui contacter.</p>
            </div>
            <div class="px-modes" role="tablist">
              <button class="px-mode active" data-mode="search">Par métier et ville</button>
              <button class="px-mode" data-mode="urls">Coller des adresses</button>
              <button class="px-mode" data-mode="agencies">Agences web (France)</button>
            </div>
          </div>

          <form class="px-form" id="px-form-search">
            <label class="px-field px-grow">
              <span>Métier</span>
              <select id="px-trade">${trades}</select>
            </label>
            <label class="px-field px-grow">
              <span>Ville</span>
              <input type="text" id="px-place" placeholder="Angers, Búzios, Valparaíso…" autocomplete="off" />
            </label>
            <label class="px-check" title="Les fiches sans site dans OpenStreetMap : parfois le commerce n'en a pas, parfois la fiche est incomplète.">
              <input type="checkbox" id="px-nosite" />
              <span>Inclure ceux sans site connu</span>
            </label>
            <button class="btn btn-primary" type="submit" id="px-go-search">Chercher et diagnostiquer</button>
          </form>

          <form class="px-form px-form-urls hidden" id="px-form-urls">
            <label class="px-field px-grow">
              <span>Adresses de sites, une par ligne (« Nom ; adresse » accepté)</span>
              <textarea id="px-urls" rows="4" placeholder="pousada-exemple.com.br&#10;Restaurant du Port ; www.restaurant-du-port.fr"></textarea>
            </label>
            <div class="px-urls-side">
              <label class="px-field">
                <span>Nom de la liste</span>
                <input type="text" id="px-label" placeholder="Pousadas Búzios" />
              </label>
              <label class="px-field">
                <span>Langue des messages</span>
                <select id="px-urls-lang">
                  <option value="fr">Français</option><option value="pt">Portugais</option>
                  <option value="es">Espagnol</option><option value="en">Anglais</option>
                </select>
              </label>
              <button class="btn btn-primary" type="submit">Diagnostiquer</button>
            </div>
          </form>

          <form class="px-form hidden" id="px-form-agencies">
            <label class="px-field px-grow" title="Un ou plusieurs numéros de département, séparés par des virgules">
              <span>Départements</span>
              <input type="text" id="px-depts" placeholder="69, 13, 33" autocomplete="off" />
            </label>
            <label class="px-check" title="Les entreprises sans salarié sont souvent des freelances qui se présentent comme une agence.">
              <input type="checkbox" id="px-solo" />
              <span>Inclure les agences sans salarié</span>
            </label>
            <button class="btn btn-primary" type="submit">Chercher les agences</button>
            <p class="muted small px-form-note">Registre officiel des entreprises, puis le site de chacune (vérifié par son numéro SIREN) et son e-mail. Les entreprises qui ont refusé la prospection au registre ne sont jamais retenues. Chaque passage examine 250 entreprises par département et reprend là où le précédent s'est arrêté.</p>
          </form>

          <div class="px-job hidden" id="px-job">
            <div class="px-job-bar"><div class="px-job-fill" id="px-job-fill"></div></div>
            <div class="px-job-line">
              <span id="px-job-text"></span>
              <button class="btn btn-ghost btn-sm" id="px-job-stop" type="button">Arrêter</button>
            </div>
          </div>
          <div class="px-result hidden" id="px-result"></div>

          <details class="px-settings">
            <summary>Signature et prix cités dans les messages</summary>
            <div class="px-settings-body">
              <div class="px-field px-grow">
                <span class="px-sig-head">Signature
                  <select id="px-sig-lang" title="Une signature par langue de message ; vide, c'est la signature par défaut qui est utilisée">
                    <option value="">Par défaut (toutes langues)</option>
                    <option value="fr">Messages en français</option><option value="pt">Messages en portugais</option>
                    <option value="es">Messages en espagnol</option><option value="en">Messages en anglais</option>
                  </select>
                </span>
                <textarea id="px-signature" rows="4" placeholder="Prénom Nom&#10;Développeur web&#10;Téléphone ou site"></textarea>
              </div>
              <div class="px-prices">
                <label class="px-field" title="Cité dans les messages aux commerces sans site. Laisse vide pour ne pas annoncer de prix.">
                  <span>Création d'un site (facultatif)</span>
                  <input type="text" id="px-site-price" maxlength="40" placeholder="R$ 600" />
                </label>
                <label class="px-field" title="Mensualité de maintenance, citée avec « par mois ». Laisse vide pour ne pas annoncer de prix.">
                  <span>Maintenance par mois (facultatif)</span>
                  <input type="text" id="px-monthly-price" maxlength="40" placeholder="R$ 80" />
                </label>
              </div>
              <button class="btn btn-secondary btn-sm" id="px-signature-save" type="button">Enregistrer</button>
            </div>
          </details>
        </section>

        <details class="px-history" id="px-history" open>
          <summary>Recherches enregistrées <span id="px-history-count">0</span></summary>
          <div class="px-history-list" id="px-history-list"></div>
        </details>

        <div class="px-toolbar">
          <div class="px-tabs" id="px-tabs"></div>
          <div class="px-filters">
            <select id="px-campaign" title="Recherche"></select>
            <select id="px-min" title="Note minimale">
              <option value="0">Toutes les notes</option>
              <option value="4">Défaut sérieux (4 et plus)</option>
              <option value="7">Très prometteur (7 et plus)</option>
            </select>
            <input type="text" id="px-q" placeholder="Chercher un nom…" />
          </div>
        </div>

        <div class="px-split">
          <div class="px-list" id="px-list"></div>
          <aside class="px-detail" id="px-detail"></aside>
        </div>
      </div>`;

    st.sigs = {};
    for (const key of ["", "fr", "pt", "es", "en"]) st.sigs[key] = st.meta?.settings?.[key ? `signature_${key}` : "signature"] || "";
    $("#px-signature").value = st.sigs[""];
    $("#px-site-price").value = st.meta?.settings?.site_price || "";
    $("#px-monthly-price").value = st.meta?.settings?.monthly_price || "";
    bindShell();
    renderDetail();
  }

  function bindShell() {
    root.querySelectorAll(".px-mode").forEach((btn) =>
      btn.addEventListener("click", () => {
        st.mode = btn.dataset.mode;
        root.querySelectorAll(".px-mode").forEach((b) => b.classList.toggle("active", b === btn));
        $("#px-form-search").classList.toggle("hidden", st.mode !== "search");
        $("#px-form-urls").classList.toggle("hidden", st.mode !== "urls");
        $("#px-form-agencies").classList.toggle("hidden", st.mode !== "agencies");
      })
    );

    $("#px-form-agencies").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api("agencies", { method: "POST", body: { departments: $("#px-depts").value, include_solo: $("#px-solo").checked } });
        $("#px-result").classList.add("hidden");
        await refreshStatus();
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("#px-form-search").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api("search", { method: "POST", body: { trade: $("#px-trade").value, place: $("#px-place").value, include_no_site: $("#px-nosite").checked } });
        $("#px-result").classList.add("hidden");
        await refreshStatus();
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("#px-form-urls").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api("urls", { method: "POST", body: { text: $("#px-urls").value, lang: $("#px-urls-lang").value, label: $("#px-label").value } });
        $("#px-result").classList.add("hidden");
        await refreshStatus();
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("#px-job-stop").addEventListener("click", () => api("cancel", { method: "POST", body: {} }).then(() => toast("Arrêt demandé, les diagnostics en cours se terminent.")));

    $("#px-sig-lang").addEventListener("change", (e) => {
      $("#px-signature").value = st.sigs[e.target.value] || "";
      $("#px-signature").placeholder = e.target.value ? "Vide : la signature par défaut est utilisée" : "Prénom Nom\nDéveloppeur web\nTéléphone ou site";
    });
    $("#px-signature").addEventListener("input", (e) => { st.sigs[$("#px-sig-lang").value] = e.target.value; });

    $("#px-signature-save").addEventListener("click", async () => {
      try {
        const res = await api("settings", { method: "POST", body: {
          site_price: $("#px-site-price").value, monthly_price: $("#px-monthly-price").value,
          ...Object.fromEntries(Object.entries(st.sigs).map(([k, v]) => [k ? `signature_${k}` : "signature", v])),
        } });
        st.meta.settings = res.settings;
        toast("Enregistré. Les messages pas encore retouchés seront réécrits avec ces réglages.", "ok");
        if (st.selectedId) selectProspect(st.selectedId);
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("#px-history-list").addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-act]");
      if (!btn) return;
      const search = st.searches.find((x) => x.id === btn.closest("[data-search]").dataset.search);
      if (!search) return;
      try {
        if (btn.dataset.act === "show") {
          st.filters.campaign = search.label;
          st.filters.status = "active";
          renderTabs();
          renderHistory();
          await loadList();
          $("#px-list").scrollIntoView({ behavior: "smooth", block: "start" });
        } else if (btn.dataset.act === "run") {
          await api(`searches/${search.id}/run`, { method: "POST", body: {} });
          $("#px-result").classList.add("hidden");
          toast(`Recherche relancée : ${search.label}`);
          await refreshStatus();
        } else if (btn.dataset.act === "delete") {
          const worked = search.total - search.untouched;
          const msg = worked
            ? `Supprimer « ${search.label} » ?\n\n${search.untouched} prospect(s) jamais travaillé(s) seront supprimés. Les ${worked} que tu as déjà triés ou contactés sont gardés.`
            : `Supprimer « ${search.label} » et ses ${search.total} prospect(s) ?`;
          if (!window.confirm(msg)) return;
          const res = await api(`searches/${search.id}/delete`, { method: "POST", body: {} });
          toast(res.kept ? `${res.removed} supprimé(s), ${res.kept} gardé(s) car déjà travaillé(s).` : `Recherche supprimée (${res.removed} prospect(s)).`, "ok");
          if (st.filters.campaign === search.label) st.filters.campaign = "";
          await loadSearches();
          await refreshStatus();
          await loadList();
        }
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("#px-campaign").addEventListener("change", (e) => { st.filters.campaign = e.target.value; renderHistory(); loadList(); });
    $("#px-min").addEventListener("change", (e) => { st.filters.min = Number(e.target.value); loadList(); });
    let typing = null;
    $("#px-q").addEventListener("input", (e) => {
      clearTimeout(typing);
      typing = setTimeout(() => { st.filters.q = e.target.value.trim(); loadList(); }, 220);
    });

    $("#px-list").addEventListener("click", (e) => {
      const row = e.target.closest("[data-id]");
      if (row) selectProspect(row.dataset.id);
    });
  }

  // ------------------------------------------------------------------ État de la tâche et compteurs

  function renderTabs() {
    const c = st.counts || { total: 0, by_status: {}, follow_up_due: 0 };
    const count = (id) => {
      if (id === "active") return c.total - (c.by_status.dropped || 0);
      if (id === "due") return c.follow_up_due;
      return c.by_status[id] || 0;
    };
    $("#px-tabs").innerHTML = TABS.map((t) => {
      const n = count(t.id);
      const warn = t.id === "due" && n > 0 ? " px-tab-warn" : "";
      return `<button class="px-tab${st.filters.status === t.id ? " active" : ""}${warn}" data-tab="${t.id}">${esc(t.label)}<span>${n}</span></button>`;
    }).join("");
    $("#px-tabs").querySelectorAll(".px-tab").forEach((b) =>
      b.addEventListener("click", () => { st.filters.status = b.dataset.tab; renderTabs(); loadList(); })
    );

    const sel = $("#px-campaign");
    const current = st.filters.campaign;
    sel.innerHTML = `<option value="">Toutes les recherches</option>` +
      (c.campaigns || []).map((x) => `<option value="${esc(x.campaign)}">${esc(x.campaign)} (${x.total})</option>`).join("");
    sel.value = current;
    if (sel.value !== current) st.filters.campaign = "";

    const badge = document.getElementById("nav-badge-prospection");
    if (badge) {
      badge.textContent = String(c.serious_new || 0);
      badge.title = "Prospects à trier avec un défaut sérieux";
    }
  }

  async function loadSearches() {
    try {
      st.searches = (await api("searches")).searches;
      renderHistory();
    } catch {
      /* l'historique est secondaire : on réessaiera au prochain passage */
    }
  }

  function dayLabel(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    return d.toLocaleDateString("fr-FR", { day: "numeric", month: "short", year: "numeric" });
  }

  function renderHistory() {
    const list = $("#px-history-list");
    if (!list) return;
    $("#px-history-count").textContent = String(st.searches.length);
    $("#px-history").classList.toggle("hidden", !st.searches.length);
    const running = !!st.job?.running;
    list.innerHTML = st.searches.map((s) => {
      const when = s.last_run_at || s.created_at;
      const runs = s.runs > 1 ? ` · lancée ${s.runs} fois` : "";
      const what = s.kind === "agencies" ? "agence" : "commerce";
      const stats = [
        `<strong>${s.total}</strong> ${what}${s.total > 1 ? "s" : ""}`,
        `<strong>${s.serious}</strong> cible${s.serious > 1 ? "s" : ""} possible${s.serious > 1 ? "s" : ""} (note 4 et plus)`,
        s.contacted ? `<strong>${s.contacted}</strong> contacté${s.contacted > 1 ? "s" : ""}` : "",
      ].filter(Boolean).join(" · ");
      const runTitle = s.kind === "place"
        ? "Cherche à nouveau : ajoute les nouveaux commerces et refait le diagnostic des autres, sans toucher à ton suivi"
        : s.kind === "agencies"
          ? "Examine les 250 entreprises suivantes du registre dans chaque département, sans toucher à ton suivi"
          : "Refait le diagnostic de tous les sites de cette liste, sans toucher à ton suivi";
      const kindLabel = { place: "Par métier et ville", agencies: "Agences web, par département" }[s.kind] || "Liste d'adresses";
      return `
        <div class="px-h-row${st.filters.campaign === s.label ? " active" : ""}" data-search="${esc(s.id)}">
          <div class="px-h-when" title="Dernier passage de cette recherche">
            <strong>${esc(dayLabel(when))}</strong>
            <span>${esc(ago(when))}</span>
          </div>
          <div class="px-h-main">
            <div class="px-h-name">${esc(s.label)}</div>
            <div class="px-h-meta">${stats}</div>
            <div class="px-h-date">${kindLabel}${runs}</div>
          </div>
          <div class="px-h-actions">
            <button class="btn btn-secondary btn-sm" data-act="show" title="N'affiche que les prospects de cette recherche">Voir</button>
            <button class="btn btn-secondary btn-sm" data-act="run" ${running ? "disabled" : ""} title="${runTitle}">Relancer</button>
            <button class="btn btn-danger-ghost btn-sm" data-act="delete" ${running ? "disabled" : ""}>Supprimer</button>
          </div>
        </div>`;
    }).join("");
  }

  function renderJob() {
    const job = st.job || {};
    const box = $("#px-job");
    const result = $("#px-result");
    box.classList.toggle("hidden", !job.running);
    root.querySelectorAll(".px-form button[type=submit]").forEach((b) => (b.disabled = !!job.running));
    if (job.running) {
      const pct = job.total ? Math.round((job.done / job.total) * 100) : 6;
      $("#px-job-fill").style.width = `${pct}%`;
      $("#px-job-fill").classList.toggle("px-job-indeterminate", !job.total);
      $("#px-job-text").textContent = job.phase === "audit"
        ? `Diagnostic ${job.done} / ${job.total}${job.current ? " · " + job.current : ""}`
        : job.current || "Recherche en cours…";
      return;
    }
    if (job.error) {
      result.className = "px-result px-result-err";
      result.textContent = job.error;
    } else if (job.summary) {
      result.className = "px-result";
      result.textContent = job.summary;
    }
  }

  async function refreshStatus() {
    try {
      const data = await api("status");
      st.job = data.job;
      st.counts = data.counts;
      if (!st.active) {
        const badge = document.getElementById("nav-badge-prospection");
        if (badge) badge.textContent = String(data.counts.serious_new || 0);
        return;
      }
      renderTabs();
      renderJob();
      if (data.job.running || st.wasRunning) await loadList();
      if (st.wasRunning !== !!data.job.running) await loadSearches(); // début ou fin de tâche : compteurs et boutons à jour
      st.wasRunning = !!data.job.running;
    } catch {
      /* serveur momentanément indisponible : on réessaiera au prochain tour */
    } finally {
      schedule();
    }
  }

  function schedule() {
    clearTimeout(st.timer);
    if (!st.active) return;
    st.timer = setTimeout(refreshStatus, st.job?.running ? 1800 : 12000);
  }

  // ------------------------------------------------------------------ Liste

  async function loadList() {
    const f = st.filters;
    const params = new URLSearchParams({ status: f.status, campaign: f.campaign, min: String(f.min), q: f.q });
    try {
      const data = await api(`prospects?${params}`);
      st.rows = data.prospects;
      renderList();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function renderList() {
    const list = $("#px-list");
    if (!st.rows.length) {
      const empty = (st.counts?.total || 0) === 0;
      list.innerHTML = `<div class="px-empty">${empty
        ? "<strong>Aucun prospect pour l'instant.</strong><br>Choisis un métier et une ville ci-dessus, ou colle une liste d'adresses."
        : "Aucun prospect ne correspond à ces filtres."}</div>`;
      return;
    }
    list.innerHTML = st.rows.map((p) => {
      const chips = p.defects.slice(0, 3).map((d) => `<span class="px-chip px-sev-${d.severity}">${esc(d.label)}</span>`).join("");
      const more = p.defects.length > 3 ? `<span class="px-chip px-chip-more">+${p.defects.length - 3}</span>` : "";
      const agencyChips = p.kind === "agency"
        ? (p.agency?.specialties || []).slice(0, 4).map((x) => `<span class="px-chip px-chip-skill">${esc(x)}</span>`).join("")
        : "";
      const none = !p.defects.length && !agencyChips ? `<span class="px-chip px-chip-none">${esc(st.meta?.kinds?.[p.kind] || p.kind)}</span>` : "";
      const statusLabel = (st.meta?.statuses || []).find((s) => s.id === p.status)?.label || p.status;
      const where = [p.trade, p.place].filter(Boolean).join(" · ") || p.campaign;
      return `
        <button class="px-row${p.id === st.selectedId ? " selected" : ""}" data-id="${p.id}">
          <span class="px-score ${p.kind === "pending" ? "px-s-wait" : scoreClass(p.opportunity)}">${p.kind === "pending" ? "…" : p.opportunity}</span>
          <span class="px-row-main">
            <span class="px-row-name">${esc(p.name)}</span>
            <span class="px-row-sub">${esc(p.host_key || "pas de site connu")}${where ? " · " + esc(where) : ""}</span>
            <span class="px-chips">${chips}${more}${agencyChips}${none}</span>
          </span>
          <span class="px-row-side">
            <span class="px-status px-status-${p.status}">${esc(statusLabel)}</span>
            ${p.follow_up_due ? '<span class="px-due">Relance due</span>' : ""}
          </span>
        </button>`;
    }).join("");
  }

  // ------------------------------------------------------------------ Détail

  async function selectProspect(id) {
    st.selectedId = id;
    renderList();
    try {
      const data = await api(`prospects/${id}`);
      st.detail = data.prospect;
      renderDetail();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function contactLine(label, html) {
    return html ? `<div class="px-kv"><span>${label}</span><div>${html}</div></div>` : "";
  }

  function renderDetail() {
    const box = $("#px-detail");
    const p = st.detail;
    if (!p) {
      box.innerHTML = `<div class="px-detail-empty">
        <div class="px-scale">
          <div><span class="px-score px-s-high">8</span> Très prometteur : un défaut que les visiteurs voient.</div>
          <div><span class="px-score px-s-mid">5</span> Défaut sérieux, à expliquer.</div>
          <div><span class="px-score px-s-low">1</span> Site en bon état : pas une cible.</div>
        </div>
        <p class="muted small">Clique un prospect pour voir le diagnostic, le contact trouvé et le message prêt à envoyer.</p>
      </div>`;
      return;
    }

    const a = p.audit || {};
    const tech = a.tech || {};
    const c = a.contacts || {};
    const https = a.https || {};
    const link = a.final_url || p.website;

    const defects = p.defects.length
      ? p.defects.map((d) => `
          <li class="px-defect px-sev-${d.severity}">
            <span class="px-dot" title="${esc(SEVERITY_LABEL[d.severity] || "")}"></span>
            <div><strong>${esc(d.label)}</strong><span>${esc(d.detail || "")}</span></div>
          </li>`).join("")
      : `<li class="px-defect px-none"><div><strong>Rien de notable</strong><span>${esc(st.meta?.kinds?.[p.kind] || "")}</span></div></li>`;
    const allNotes = [...(a.notes || [])];
    if (p.kind === "presence_only" || p.kind === "no_site") {
      // Ce constat vient d'une fiche déclarative, pas d'une visite : elle peut être incomplète ou ancienne.
      const source = { cadastur: "du registre Cadastur", "atout-france": "de la liste Atout France" }[p.origin] || "de la fiche OpenStreetMap";
      allNotes.push(`Constat tiré ${source} : cherche le commerce sur Google avant d'écrire, il a peut-être un site que la fiche ne mentionne pas.`);
    }
    const notes = allNotes.map((n) => `<p class="px-note">${esc(n)}</p>`).join("");

    const ag = a.agency || null;
    const isAgency = p.kind === "agency" || p.kind === "not_agency";
    const agencySection = isAgency && ag ? `
      <section class="px-d-sec">
        <h4>Ce qu'on sait de l'agence</h4>
        <div class="px-kv"><span>Registre</span><div>${ag.siren ? `<a href="https://annuaire-entreprises.data.gouv.fr/entreprise/${esc(ag.siren)}" target="_blank" rel="noopener">SIREN ${esc(ag.siren)}</a>` : ""}${ag.naf_label ? " · " + esc(ag.naf_label) : ""}${ag.effectif_label ? " · " + esc(ag.effectif_label) : ""}${ag.created ? " · créée en " + esc(String(ag.created).slice(0, 4)) : ""}</div></div>
        <div class="px-kv"><span>Site</span><div>${ag.matched_by === "siren" ? "Vérifié : son numéro SIREN figure sur le site." : "Reconnu à son nom (pas de SIREN affiché) : vérifie avant d'écrire."}</div></div>
        <div class="px-kv"><span>Ce qu'elle fait</span><div>${(ag.specialties || []).length ? ag.specialties.map((x) => `<span class="px-chip px-chip-skill">${esc(x)}</span>`).join(" ") : `<span class="muted">${esc((ag.families || []).join(", ") || "rien de précis sur la page d'accueil")}</span>`}${ag.own_cms ? ` <span class="muted small">· son site : ${esc(ag.own_cms)}</span>` : ""}</div></div>
        ${ag.recruit_page ? `<div class="px-kv"><span>Recrutement</span><div><a href="${esc(ag.recruit_page)}" target="_blank" rel="noopener">${esc(ag.recruit_label || "Page recrutement")}</a></div></div>` : ""}
        ${notes}
      </section>` : "";

    const certText = { ok: "valide", unverified: "valide (non vérifiable d'ici)", expired: "expiré", mismatch: "mauvais nom", untrusted: "auto-signé", none: "absent" }[https.state] || "";
    const facts = [
      tech.cms ? `${esc(tech.cms)}${tech.cms_version ? " " + esc(tech.cms_version) : ""}` : "",
      tech.php ? `PHP ${esc(tech.php)}` : "",
      a.response_ms != null ? `réponse en ${(a.response_ms / 1000).toFixed(1).replace(".", ",")} s` : "",
      certText ? `certificat ${certText}${https.days_left > 0 ? `, encore ${https.days_left} j` : ""}` : "",
    ].filter(Boolean).map((x) => `<span class="px-fact">${x}</span>`).join("");

    const emails = [...new Set([p.email, ...(c.emails || [])].filter(Boolean))];
    const phones = [...new Set([p.phone, ...(c.phones || [])].filter(Boolean))];
    const msg = p.message || "";
    const mailBody = encodeURIComponent(msg);
    const contactHtml = [
      contactLine("E-mail", emails.map((e) => `<a href="mailto:${esc(e)}" data-mail="${esc(e)}" title="Ouvrir dans la messagerie avec l'objet et le message">${esc(e)}</a> <button class="px-mini" data-copy="${esc(e)}">copier</button>`).join("<br>")),
      contactLine("Téléphone", phones.map((t) => `${esc(t)} <button class="px-mini" data-copy="${esc(t)}">copier</button>`).join("<br>")),
      contactLine("WhatsApp", (c.whatsapp || []).map((w) => `<a href="https://wa.me/${esc(w.replace(/\D/g, ""))}?text=${mailBody}" target="_blank" rel="noopener">${esc(w)}</a>`).join("<br>")),
      contactLine("Pages utiles", [
        c.contact_page ? `<a href="${esc(c.contact_page)}" target="_blank" rel="noopener">Page contact</a>` : "",
        c.legal_page ? `<a href="${esc(c.legal_page)}" target="_blank" rel="noopener">Mentions légales / à propos</a>` : "",
        c.social?.facebook ? `<a href="${esc(c.social.facebook)}" target="_blank" rel="noopener">Facebook</a>` : "",
        c.social?.instagram ? `<a href="${esc(c.social.instagram)}" target="_blank" rel="noopener">Instagram</a>` : "",
      ].filter(Boolean).join(" · ")),
      contactLine("Adresse", esc(p.address)),
    ].join("") || `<p class="muted small">Aucun contact trouvé automatiquement. Regarde la page contact ou les mentions légales du site.</p>`;

    const langs = (st.meta?.langs || ["fr"]).map((l) => `<button class="px-lang${l === p.lang ? " active" : ""}" data-lang="${l}">${LANG_LABEL[l] || l}</button>`).join("");
    const statuses = (st.meta?.statuses || []).map((s) => `<button class="px-st${s.id === p.status ? " active" : ""}" data-status="${s.id}">${esc(s.label)}</button>`).join("");
    const aiOn = !!st.meta?.ai_available;
    const engine = { ai: "rédigé par ton agent local", template: "modèle", edited: "retouché par toi" }[p.message_engine] || "";

    box.innerHTML = `
      <header class="px-d-head">
        <span class="px-score px-score-lg ${p.kind === "pending" ? "px-s-wait" : scoreClass(p.opportunity)}">${p.kind === "pending" ? "…" : p.opportunity}</span>
        <div class="px-d-title">
          <h3>${esc(p.name)}</h3>
          ${link ? `<a href="${esc(link)}" target="_blank" rel="noopener">${esc(p.host_key || link)}</a>` : `<span class="muted">Pas de site connu</span>`}
          <div class="muted small">${esc([p.trade, p.place].filter(Boolean).join(" · "))}${p.audited_at ? " · diagnostiqué " + ago(p.audited_at) : ""}</div>
        </div>
      </header>

      ${agencySection || `<section class="px-d-sec">
        <h4>Ce que le diagnostic a trouvé</h4>
        <ul class="px-defects">${defects}</ul>
        ${facts ? `<div class="px-facts">${facts}</div>` : ""}
        ${notes}
      </section>`}

      <section class="px-d-sec">
        <h4>Contact</h4>
        ${contactHtml}
      </section>

      <section class="px-d-sec">
        <div class="px-d-row">
          <h4>Message</h4>
          <div class="px-langs">${langs}</div>
        </div>
        <label class="px-field px-subject">
          <span>Objet de l'e-mail</span>
          <input type="text" id="px-subject" value="${esc(p.subject || "")}" placeholder="Objet" />
        </label>
        <textarea id="px-message" rows="11" placeholder="${isAgency ? "Pas de message : ce n'est pas une agence web." : "Pas de message : rien de sérieux à signaler sur ce site."}">${esc(msg)}</textarea>
        ${p.message_note ? `<p class="px-note">${esc(p.message_note)}</p>` : ""}
        <div class="px-d-actions">
          <button class="btn btn-primary btn-sm" id="px-copy">Copier le message</button>
          <button class="btn btn-secondary btn-sm" id="px-ai" ${aiOn ? "" : "disabled"} title="${aiOn ? "Réécrit le message avec ton agent local, à partir des défauts trouvés" : "Ton agent local est éteint : démarre-le pour l'utiliser"}">Rédiger avec l'agent local</button>
          <button class="btn btn-ghost btn-sm" id="px-template" title="Revenir au modèle fixe">Modèle</button>
          <span class="muted small" id="px-engine">${engine}</span>
        </div>
      </section>

      <section class="px-d-sec">
        <h4>Suivi</h4>
        <div class="px-sts">${statuses}</div>
        <div class="px-follow">
          <label class="px-field"><span>Relancer le</span><input type="date" id="px-follow" value="${esc(p.follow_up_date)}" /></label>
          <button class="btn btn-secondary btn-sm" id="px-contacted" title="Passe en « Contacté » et programme une relance dans 7 jours">Contacté aujourd'hui</button>
        </div>
        <textarea id="px-notes" rows="3" placeholder="Notes : à qui j'ai écrit, par quel canal, ce qu'il a répondu…">${esc(p.notes)}</textarea>
      </section>

      <footer class="px-d-foot">
        <button class="btn btn-ghost btn-sm" id="px-reaudit" ${p.website ? "" : "disabled"}>${isAgency ? "Revisiter le site" : "Refaire le diagnostic"}</button>
        <button class="btn btn-danger-ghost btn-sm" id="px-delete">Supprimer</button>
      </footer>`;

    bindDetail(p);
  }

  async function save(fields, quiet = true) {
    if (!st.detail) return;
    try {
      const res = await api(`prospects/${st.detail.id}`, { method: "POST", body: fields });
      const keepNote = st.detail.message_note;
      const keepSubject = $("#px-subject")?.value;
      st.detail = res.prospect;
      st.detail.message_note = keepNote;
      if (keepSubject) st.detail.subject = keepSubject; // l'objet retouché à la main survit à un enregistrement
      if (!quiet) toast("Enregistré", "ok");
      await loadList();
      refreshStatus();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function rewrite(engine, lang) {
    const p = st.detail;
    const aiBtn = $("#px-ai");
    if (engine === "ai" && aiBtn) {
      aiBtn.disabled = true;
      aiBtn.textContent = "Rédaction en cours…";
    }
    try {
      const res = await api(`prospects/${p.id}/message`, { method: "POST", body: { engine, lang: lang || p.lang } });
      p.message = res.message;
      p.message_engine = res.engine;
      p.subject = res.subject;
      p.lang = res.lang;
      p.message_note = res.note;
      renderDetail();
    } catch (err) {
      toast(err.message, "err");
      renderDetail();
    }
  }

  function bindDetail(p) {
    const box = $("#px-detail");
    box.querySelectorAll("[data-copy]").forEach((b) => b.addEventListener("click", () => copy(b.dataset.copy, "Copié")));
    // Le lien e-mail est construit au clic, avec l'objet et le message tels qu'ils sont à l'écran.
    // encodeURIComponent et non URLSearchParams : une messagerie afficherait les « + » à la place des espaces.
    box.querySelectorAll("[data-mail]").forEach((a) =>
      a.addEventListener("click", () => {
        const subject = encodeURIComponent($("#px-subject").value.trim());
        const body = encodeURIComponent($("#px-message").value);
        a.href = `mailto:${a.dataset.mail}?subject=${subject}&body=${body}`;
      })
    );
    box.querySelectorAll(".px-lang").forEach((b) => b.addEventListener("click", () => rewrite("template", b.dataset.lang)));
    box.querySelectorAll(".px-st").forEach((b) =>
      b.addEventListener("click", async () => { await save({ status: b.dataset.status }); renderDetail(); })
    );

    $("#px-copy").addEventListener("click", () => {
      const text = $("#px-message").value;
      if (!text.trim()) return toast("Il n'y a pas de message à copier.");
      copy(text, "Message copié. Colle-le dans ton e-mail ou WhatsApp.");
    });
    $("#px-ai").addEventListener("click", () => rewrite("ai"));
    $("#px-template").addEventListener("click", () => rewrite("template"));
    $("#px-message").addEventListener("change", async (e) => {
      await save({ message: e.target.value });
      const tag = $("#px-engine");
      if (tag) tag.textContent = "retouché par toi";
    });
    $("#px-notes").addEventListener("change", (e) => save({ notes: e.target.value }));
    $("#px-follow").addEventListener("change", (e) => save({ follow_up_date: e.target.value }));

    $("#px-contacted").addEventListener("click", async () => {
      const d = new Date(Date.now() + 7 * 86400000);
      const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
      await save({ status: "contacted", follow_up_date: iso });
      renderDetail();
      toast("Marqué comme contacté, relance prévue dans 7 jours.", "ok");
    });

    $("#px-reaudit").addEventListener("click", async () => {
      try {
        await api("audit", { method: "POST", body: { ids: [p.id] } });
        toast("Nouveau diagnostic lancé.");
        await refreshStatus();
        setTimeout(() => st.selectedId === p.id && selectProspect(p.id), 9000);
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("#px-delete").addEventListener("click", async () => {
      if (!window.confirm(`Supprimer « ${p.name} » de la prospection ?`)) return;
      try {
        await fetch(`/api/prospection/prospects/${p.id}`, { method: "DELETE" });
        st.detail = null;
        st.selectedId = null;
        renderDetail();
        await loadList();
        refreshStatus();
      } catch (err) {
        toast(err.message, "err");
      }
    });
  }

  // ------------------------------------------------------------------ Activation

  async function activate() {
    st.active = true;
    try {
      st.meta = await api("meta");
    } catch (err) {
      root.innerHTML = `<div class="px-empty">L'outil Prospection n'a pas pu démarrer : ${esc(err.message)}</div>`;
      return;
    }
    if (!root.querySelector(".px")) renderShell();
    else if (st.detail) renderDetail();
    await refreshStatus();
    await loadSearches();
    await loadList();
  }

  function deactivate() {
    st.active = false;
    clearTimeout(st.timer);
  }

  document.addEventListener("leadradar:view", (e) => {
    if (e.detail?.view === "prospection") activate();
    else if (st.active) deactivate();
  });

  // Pastille de la barre latérale dès l'ouverture de l'appli, même sans ouvrir la page.
  refreshStatus();
})();
