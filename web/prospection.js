/* Prospection — outil autonome hébergé dans LeadRadar.
   Il partage la coque (barre latérale, thème) mais rien d'autre : ses routes sont sous /api/prospection/
   et app.js le prévient seulement des changements de page par l'évènement « leadradar:view ». */
(() => {
  "use strict";

  const root = document.getElementById("view-prospection");
  if (!root) return;

  const SEVERITY_LABEL = { 3: "Visible par les visiteurs", 2: "Sérieux", 1: "À améliorer" };
  const EMAIL_STATUS = {
    ok: { label: "MX OK", cls: "px-em-ok", title: "Serveur mail (MX) présent pour ce domaine" },
    no_mx: { label: "MX invalide", cls: "px-em-bad", title: "Domaine inexistant ou sans serveur mail (risque élevé de rebond)" },
    invalid: { label: "Invalide", cls: "px-em-bad", title: "Adresse e-mail mal formée" },
    disposable: { label: "Jetable", cls: "px-em-bad", title: "Domaine d'adresse jetable" },
    suppressed: { label: "Exclu", cls: "px-em-bad", title: "Présent dans la liste d'exclusion" },
    error: { label: "MX ?", cls: "px-em-wait", title: "Vérification DNS temporairement en échec" },
  };
  const REASON_LABEL = { opt_out: "Refus (opt-out)", bounce: "Rebond (bounce)", client: "Déjà client", manual: "Manuel" };
  const OM_STATUS = {
    draft: { label: "Brouillon", cls: "px-jst" },
    approved: { label: "Approuvé", cls: "px-jst px-jst-pending" },
    pending_prev: { label: "Après préc.", cls: "px-jst" },
    sent: { label: "Envoyé", cls: "px-jst px-jst-done" },
    imap_draft: { label: "Brouillon IMAP", cls: "px-jst px-jst-running" },
    failed: { label: "Échec", cls: "px-jst px-jst-failed" },
    cancelled: { label: "Annulé", cls: "px-jst" },
  };
  const EV_LABEL = {
    approved: "Approuvé", sent: "Envoyé", imap_draft: "Brouillon IMAP", failed: "Échec",
    replied: "Réponse", bounced: "Rebond", opt_out: "Opt-out", cancelled: "Annulé",
  };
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

  const makeFilters = () => ({ status: "active", campaign: "", min: 0, email: "", ai: "", q: "" });
  const filtersByScope = { sites: makeFilters(), agencies: makeFilters() };

  const st = {
    active: false,
    navView: "px-sites", // px-sites | px-agencies | px-validation | px-settings
    scope: "sites", // sites | agencies
    lastScopeView: "px-sites",
    includeNotAgency: false,
    valScope: "", // "" | sites | agencies
    section: "prospects", // prospects | search | validation | settings
    detailTab: "overview", // overview | message | followup
    meta: null,
    metaFetchedAt: 0,
    counts: null,
    job: null,
    rows: [],
    rowsByScope: { sites: null, agencies: null },
    activateSeq: 0,
    listSeq: 0,
    searchesSeq: 0,
    statusSeq: 0,
    valSeq: 0,
    selectedId: null,
    detail: null,
    mode: "search",
    searches: [],
    suppressions: [],
    playbooks: [],
    editPbId: null,
    jobs: [],
    queue: { pending: 0, paused: 0, running: 0 },
    outreach: null,
    valOpen: false,
    valItems: [],
    valIdx: 0,
    seqStep: 1,
    filters: filtersByScope.sites,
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

  function isAgencyItem(item) {
    return item && (item.kind === "agency" || item.kind === "not_agency" || item.playbook_id === "agences-web" || item.origin === "registre-agences");
  }

  function navigateSidebar(view) {
    const btn = document.querySelector(`.nav-item[data-view="${view}"]`);
    if (btn) btn.click();
  }

  function syncSidebarBadges(counts, outreach) {
    const scopes = (counts && counts.scopes) || {};
    const bSites = document.getElementById("nav-badge-px-sites");
    if (bSites && scopes.sites) {
      bSites.textContent = String(scopes.sites.serious_new || 0);
      bSites.title = `${scopes.sites.active || 0} fiches actives · ${scopes.sites.serious_new || 0} à trier avec défaut sérieux`;
    }
    const bAg = document.getElementById("nav-badge-px-agencies");
    if (bAg && scopes.agencies) {
      bAg.textContent = String(scopes.agencies.serious_new || 0);
      bAg.title = `${scopes.agencies.active || 0} agences actives · ${scopes.agencies.serious_new || 0} à trier`;
    }
    const bVal = document.getElementById("nav-badge-px-validation");
    if (bVal && outreach) {
      const qn = outreach.queue_count || 0;
      bVal.textContent = String(qn);
      bVal.hidden = !qn;
      bVal.title = `${qn} séquence(s) prête(s) à valider`;
    }
  }

  function setSearchMode(mode) {
    st.mode = mode;
    root.querySelectorAll(".px-mode").forEach((b) => b.classList.toggle("active", b.dataset.mode === mode));
    $("#px-form-search")?.classList.toggle("hidden", mode !== "search");
    $("#px-form-urls")?.classList.toggle("hidden", mode !== "urls");
    $("#px-form-csv")?.classList.toggle("hidden", mode !== "csv");
    $("#px-form-agencies")?.classList.toggle("hidden", mode !== "agencies");
    $("#px-form-places")?.classList.toggle("hidden", mode !== "places");
  }

  function isAgencyPreset(p) {
    return p && (p.is_agency !== undefined ? Boolean(p.is_agency) : p.id === "agences");
  }

  function syncPlacesPlaybooks() {
    const gpSel = $("#px-gp-pb");
    const gpWrap = $("#px-gp-pb-wrap");
    if (!gpSel) return;
    const isAg = st.scope === "agencies";
    const enabled = st.playbooks.filter((p) => p.enabled);
    if (isAg) {
      const agPb = enabled.find((p) => p.id === "agences-web") || st.playbooks.find((p) => p.id === "agences-web");
      gpSel.innerHTML = `<option value="agences-web">${esc(agPb ? agPb.name : "Agences web & digitales")}</option>`;
      gpSel.value = "agences-web";
      if (gpWrap) gpWrap.classList.add("hidden");
    } else {
      const cur = gpSel.value;
      gpSel.innerHTML = `<option value="">Auto</option>` +
        enabled.filter((p) => p.id !== "agences-web").map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join("");
      gpSel.value = cur && cur !== "agences-web" && gpSel.querySelector(`option[value="${CSS.escape(cur)}"]`) ? cur : "";
      if (gpWrap) gpWrap.classList.remove("hidden");
    }
  }

  function applyScopeUI() {
    const isAg = st.scope === "agencies";
    const lbl = $("#px-sec-prospects-label");
    if (lbl) lbl.textContent = isAg ? "Agences" : "Prospects";
    const fTitle = $("#px-finder-title");
    if (fTitle) fTitle.textContent = isAg ? "Trouver des agences web" : "Trouver des sites à diagnostiquer";
    const fDesc = $("#px-finder-desc");
    if (fDesc) {
      fDesc.textContent = isAg
        ? "Cherche des agences via le registre français (NAF), Google Places ou un import. Les hors-agences sont masquées par défaut."
        : "Cherche des commerces, hôtels ou PME, analyse leur site et relève les défauts visibles. Rien n'est envoyé sans ta validation.";
    }
    const searchModeBtn = root.querySelector('.px-mode[data-mode="search"]');
    if (searchModeBtn) searchModeBtn.classList.toggle("hidden", isAg);
    const agModeBtn = root.querySelector('.px-mode[data-mode="agencies"]');
    if (agModeBtn) agModeBtn.textContent = isAg ? "Registre FR (NAF)" : "Entreprises (FR · NAF)";
    setSearchMode(isAg ? "agencies" : "search");

    syncPlacesPlaybooks();
    const gpQ = $("#px-gp-query");
    if (gpQ) {
      gpQ.placeholder = isAg
        ? "agence web Genève, digital agency Lisbon, agência digital São Paulo…"
        : "boutique hotel Porto, domaine viticole Valais, restaurant Lyon…";
    }

    const allPresets = st.meta?.naf_presets || [{ id: "agences", label: "Agences web & digitales", is_agency: true }];
    const scopedPresets = allPresets.filter((p) => (isAg ? isAgencyPreset(p) : !isAgencyPreset(p)));
    const nafSel = $("#px-naf-preset");
    const nafWrap = $("#px-naf-preset-wrap");
    if (nafSel) {
      const prevVal = nafSel.value;
      nafSel.innerHTML =
        scopedPresets.map((p) => `<option value="${esc(p.id)}">${esc(p.label)}</option>`).join("") +
        (isAg ? "" : `<option value="custom">Codes NAF libres…</option>`);
      if (prevVal && nafSel.querySelector(`option[value="${CSS.escape(prevVal)}"]`)) {
        nafSel.value = prevVal;
      } else if (scopedPresets[0]) {
        nafSel.value = scopedPresets[0].id;
      }
      if (nafWrap) nafWrap.classList.toggle("hidden", isAg && scopedPresets.length === 1);
      $("#px-naf-custom-wrap")?.classList.toggle("hidden", isAg || nafSel.value !== "custom");
    }
    const nafNote = $("#px-naf-note");
    if (nafNote) {
      const agCodes = isAg && scopedPresets.length === 1 && Array.isArray(scopedPresets[0].codes) && scopedPresets[0].codes.length
        ? `Codes NAF ciblés : ${scopedPresets[0].codes.join(", ")}. `
        : "";
      nafNote.textContent = `${agCodes}API officielle « Recherche d'entreprises » (Sirene/RNE, gratuite, sans clé). Les entreprises opposées à la prospection sont écartées. Chaque passage examine 250 entreprises par département et reprend où le précédent s'est arrêté.`;
    }

    const naWrap = $("#px-na-toggle-wrap");
    if (naWrap) naWrap.classList.toggle("hidden", !isAg);
    const naChk = $("#px-show-not-agency");
    if (naChk) naChk.checked = Boolean(st.includeNotAgency);

    const minSel = $("#px-min");
    if (minSel) {
      const o4 = minSel.querySelector('option[value="4"]');
      const o7 = minSel.querySelector('option[value="7"]');
      if (o4) o4.textContent = isAg ? "Note ≥ 4 (à vérifier)" : "Note ≥ 4 (sérieux)";
      if (o7) o7.textContent = isAg ? "Note ≥ 7 (prioritaire)" : "Note ≥ 7 (prometteur)";
    }

    // Synchronise les contrôles de filtres avec l'espace actif
    const f = st.filters;
    if ($("#px-q")) $("#px-q").value = f.q;
    if ($("#px-min")) $("#px-min").value = String(f.min);
    if ($("#px-email-filter")) $("#px-email-filter").value = f.email;
    if ($("#px-ai-filter")) $("#px-ai-filter").value = f.ai;
  }

  function setSection(sec, opts = {}) {
    st.section = sec;
    const showScopeTabs = sec === "prospects" || sec === "search";
    $("#px-scope-subtabs")?.classList.toggle("hidden", !showScopeTabs);
    root.querySelectorAll(".subtab[data-pxsec]").forEach((b) => {
      const on = b.dataset.pxsec === sec;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    root.querySelectorAll("[data-pxpanel]").forEach((p) => {
      p.classList.toggle("hidden", p.dataset.pxpanel !== sec);
    });
    $("#px-go-new-search")?.classList.toggle("hidden", sec !== "prospects");
    const activePanel = root.querySelector(`[data-pxpanel="${sec}"]`);
    if (activePanel) {
      activePanel.scrollTop = 0;
      activePanel.querySelectorAll(".px-list, .px-val-left, .px-val-right").forEach((el) => { el.scrollTop = 0; });
    }

    if (sec === "validation") {
      if (!opts.skipLoad) openValidationQueue(true);
    } else {
      if (st.valOpen) {
        st.valOpen = false;
      }
      if (!opts.skipLoad && sec === "settings") loadSuppressions();
      if (!opts.skipLoad && sec === "search") loadSearches();
    }
  }

  // ------------------------------------------------------------------ Squelette de la page

  function renderShell() {
    const trades = (st.meta?.trades || []).map((t) => `<option value="${esc(t.id)}">${esc(t.label)}</option>`).join("");
    const localeOpts = (st.meta?.locales || [{ id: "fr-FR", lang: "fr", label: "FR · France", short: "FR" }])
      .map((l) => `<option value="${esc(l.id)}">${esc(l.label)}</option>`).join("");
    const gpKeySet = !!st.meta?.settings?.google_places_key_set;
    root.innerHTML = `
      <div class="px">
        <div class="subtabs-bar" id="px-scope-subtabs" style="margin-bottom:0">
          <div class="subtabs" role="tablist">
            <button class="subtab active" role="tab" type="button" data-pxsec="prospects">
              <span id="px-sec-prospects-label">Prospects</span> <span class="subtab-badge" id="px-sec-prospects-badge">0</span>
            </button>
            <button class="subtab" role="tab" type="button" data-pxsec="search">
              Recherches <span class="subtab-badge" id="px-history-count">0</span>
            </button>
          </div>
          <div class="subtabs-tools">
            <button class="btn px-btn-accent btn-sm" id="px-go-new-search" type="button">+ Nouvelle recherche</button>
          </div>
        </div>

        <div class="px-job hidden" id="px-job">
          <div class="px-job-bar"><div class="px-job-fill" id="px-job-fill"></div></div>
          <div class="px-job-line">
            <span id="px-job-text"></span>
            <button class="btn btn-ghost btn-xs" id="px-job-stop" type="button">Arrêter</button>
          </div>
        </div>
        <div class="px-result hidden" id="px-result"></div>

        <!-- SOUS-VUE 1 : PROSPECTS -->
        <div data-pxpanel="prospects" class="px-panel px-panel-prospects">
          <div class="px-toolbar">
            <div class="px-tabs" id="px-tabs"></div>
            <div class="px-filters">
              <input type="search" id="px-q" placeholder="Chercher un nom, domaine ou e-mail…" />
              <select id="px-campaign" title="Recherche"></select>
              <select id="px-min" title="Note minimale">
                <option value="0">Toutes notes</option>
                <option value="4">Note ≥ 4 (sérieux)</option>
                <option value="7">Note ≥ 7 (prometteur)</option>
              </select>
              <select id="px-email-filter" title="État de l'e-mail">
                <option value="">Tous e-mails</option>
                <option value="ok">MX valide</option>
                <option value="bad">MX invalide / exclu</option>
                <option value="unchecked">Non vérifiés</option>
                <option value="dup">Doublons e-mail</option>
              </select>
              <select id="px-ai-filter" title="Qualification IA">
                <option value="">Toutes qualifs IA</option>
                <option value="fit">Cibles IA (oui / à voir)</option>
                <option value="yes">Cibles IA (oui)</option>
                <option value="no">Hors cible IA</option>
                <option value="pending">Non qualifiés IA</option>
              </select>
              <label class="px-na-toggle hidden" id="px-na-toggle-wrap" title="Afficher aussi les fiches classées hors-agence (not_agency)">
                <input type="checkbox" id="px-show-not-agency" />
                <span>Hors-agences (<span id="px-na-count">0</span>)</span>
              </label>
              <button class="btn btn-secondary btn-sm hidden" id="px-open-val" type="button" title="Passer en revue les séquences prêtes (V / D / X / S)">File de validation (0)</button>
            </div>
          </div>

          <div class="px-split" id="px-split">
            <div class="px-list" id="px-list"></div>
            <aside class="px-detail" id="px-detail"></aside>
          </div>
        </div>

        <!-- SOUS-VUE 2 : RECHERCHES & HISTORIQUE -->
        <div data-pxpanel="search" class="px-panel px-panel-scroll hidden">
          <section class="px-finder">
            <div class="px-finder-head">
              <div>
                <h2 id="px-finder-title">Trouver des sites à diagnostiquer</h2>
                <p class="muted small" id="px-finder-desc">Cherche des commerces, hôtels ou PME, analyse leur site et relève les défauts visibles. Rien n'est envoyé sans ta validation.</p>
              </div>
              <div class="px-modes" role="tablist">
                <button class="px-mode active" data-mode="search" type="button">Métier &amp; ville</button>
                <button class="px-mode" data-mode="agencies" type="button">Entreprises (FR · NAF)</button>
                <button class="px-mode" data-mode="places" type="button">Google Places</button>
                <button class="px-mode" data-mode="csv" type="button">Importer CSV</button>
                <button class="px-mode" data-mode="urls" type="button">Coller des URLs</button>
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
                <span>Inclure sans site connu</span>
              </label>
              <button class="btn btn-primary" type="submit" id="px-go-search">Chercher et diagnostiquer</button>
              <p class="muted small px-form-note">Registres officiels gratuits interrogés selon le pays : <strong>Atout France</strong> (FR), <strong>Turismo de Portugal</strong> (PT, avec e-mails), <strong>SIT Québec</strong> (QC, avec e-mails), <strong>Cadastur</strong> (BR) + <strong>OpenStreetMap</strong>.</p>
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
                  <span>Langue et variante</span>
                  <select id="px-urls-locale">${localeOpts}</select>
                </label>
                <button class="btn btn-primary" type="submit">Diagnostiquer</button>
              </div>
            </form>

            <form class="px-form px-form-urls hidden" id="px-form-csv">
              <div class="px-field px-grow">
                <span class="px-sig-head">Fichier ou texte CSV
                  <input type="file" id="px-csv-file" accept=".csv,.tsv,.txt,text/csv,text/plain" />
                </span>
                <textarea id="px-csv-text" rows="4" placeholder="nom;site;email;ville;pays;metier&#10;Hôtel du Lac;hotel-du-lac.ch;info@hotel-du-lac.ch;Genève;Suisse;Hôtel"></textarea>
                <span class="muted small">Séparateur auto-détecté (<code>,</code> <code>;</code> tab). Colonnes reconnues (FR/EN/ES/PT) : nom, site, email, téléphone, métier, ville, pays, canton/région, adresse, source, notes.</span>
              </div>
              <div class="px-urls-side">
                <label class="px-field">
                  <span>Nom de la liste</span>
                  <input type="text" id="px-csv-label" placeholder="Hôtels Suisse romande" />
                </label>
                <label class="px-field">
                  <span>Variante par défaut</span>
                  <select id="px-csv-locale">${localeOpts}</select>
                </label>
                <label class="px-check" style="height:auto">
                  <input type="checkbox" id="px-csv-audit" checked />
                  <span>Diagnostiquer les sites</span>
                </label>
                <button class="btn btn-primary" type="submit">Importer</button>
              </div>
            </form>

            <form class="px-form hidden" id="px-form-agencies">
              <label class="px-field px-grow" id="px-naf-preset-wrap">
                <span>Secteur (codes NAF)</span>
                <select id="px-naf-preset"></select>
              </label>
              <label class="px-field hidden" id="px-naf-custom-wrap" title="Codes NAF séparés par des virgules">
                <span>Codes NAF</span>
                <input type="text" id="px-naf-custom" placeholder="47.91A, 11.02B" autocomplete="off" />
              </label>
              <label class="px-field px-grow" title="Un ou plusieurs numéros de département, séparés par des virgules">
                <span>Départements</span>
                <input type="text" id="px-depts" placeholder="69, 13, 33" autocomplete="off" />
              </label>
              <label class="px-check" title="Inclut les sociétés sans salarié déclaré (les entreprises individuelles et opt-out restent écartées).">
                <input type="checkbox" id="px-solo" />
                <span>Inclure sans salarié</span>
              </label>
              <button class="btn btn-primary" type="submit">Chercher au registre</button>
              <p class="muted small px-form-note" id="px-naf-note">API officielle « Recherche d'entreprises » (Sirene/RNE, gratuite, sans clé). Les entreprises opposées à la prospection sont écartées. Chaque passage examine 250 entreprises par département et reprend où le précédent s'est arrêté.</p>
            </form>

            <form class="px-form hidden" id="px-form-places">
              <label class="px-field px-grow">
                <span>Recherche (métier + ville / pays)</span>
                <input type="text" id="px-gp-query" placeholder="boutique hotel Porto, agence web Genève, domaine viticole Valais…" autocomplete="off" />
              </label>
              <label class="px-field">
                <span>Max</span>
                <select id="px-gp-max"><option value="20">20</option><option value="40">40</option><option value="60" selected>60</option></select>
              </label>
              <label class="px-field" id="px-gp-pb-wrap">
                <span>Playbook</span>
                <select id="px-gp-pb"></select>
              </label>
              <label class="px-check">
                <input type="checkbox" id="px-gp-nosite" />
                <span>Inclure sans site</span>
              </label>
              <button class="btn btn-primary" type="submit">Chercher (Google Places)</button>
              <div class="px-form-note px-gp-keybar">
                <input type="password" id="px-gp-key" autocomplete="new-password" placeholder="${gpKeySet ? "Clé Google Places enregistrée (••••••••)" : "Clé Google Places API (New) — requise pour ce mode"}" />
                <button class="btn btn-secondary btn-sm" id="px-gp-key-save" type="button">Enregistrer la clé</button>
                <span class="muted small">Établissements <code>OPERATIONAL</code> uniquement, site officiel, téléphone, note et lien Google Maps.</span>
              </div>
            </form>
          </section>

          <section class="card" id="px-history">
            <div class="card-header-row">
              <h3>Recherches enregistrées</h3>
              <span class="badge num" id="px-history-count-card">0</span>
            </div>
            <div class="px-history-list" id="px-history-list"></div>
          </section>
        </div>

        <!-- SOUS-VUE 3 : FILE DE VALIDATION -->
        <div data-pxpanel="validation" class="px-panel px-panel-validation hidden">
          <section class="px-val" id="px-val"></section>
        </div>

        <!-- SOUS-VUE 4 : RÉGLAGES & IA PROSPECTION -->
        <div data-pxpanel="settings" class="px-panel px-panel-scroll hidden">
          <div class="info-hint">
            <span><strong>Partagé entre Diagnostic de sites et Agences web :</strong> ces réglages (playbooks, compte SMTP/IMAP d'envoi, quotas, signatures, exclusions) s'appliquent à toute la prospection directe et restent indépendants du Radar d'annonces.</span>
          </div>
          <div class="px-settings-grid">
            <section class="card" id="px-ai-panel">
              <div class="card-header-row" style="flex-wrap:wrap">
                <h3>Playbooks, IA &amp; file de tâches</h3>
                <div class="btn-row">
                  <span class="px-pill" id="px-ai-done-pill">0 qualifiés</span>
                  <span class="px-pill px-pill-warn hidden" id="px-ai-queue-pill"></span>
                </div>
              </div>
              <div class="px-ai-body">
                <div class="px-ai-bar">
                  <select id="px-q-playbook" title="Playbook à appliquer"></select>
                  <select id="px-q-campaign" title="Campagne à qualifier"></select>
                  <label class="px-inline-field" title="Nombre maximal de prospects traités sur ce lot">
                    <span>Lot</span>
                    <input type="number" id="px-q-limit" min="1" max="200" value="20" />
                  </label>
                  <label class="px-check" title="Démarre automatiquement llama-server (port 8083) si Ajean est éteint">
                    <input type="checkbox" id="px-q-autostart" checked />
                    <span>Auto-start IA</span>
                  </label>
                  <button class="btn btn-primary btn-sm" id="px-q-run" type="button">Qualifier avec l'IA</button>
                  <button class="btn btn-secondary btn-sm" id="px-q-crawl" type="button" title="Crawl 3–5 pages et signaux métier sans utiliser le GPU">Crawl seul (0 GPU)</button>
                </div>
                <div class="px-ai-bar px-nightly-bar">
                  <label class="px-check" title="Enfile automatiquement la qualification IA juste après chaque recherche ou import CSV diagnostiqué">
                    <input type="checkbox" id="px-auto-qualify" />
                    <span>Qualifier auto après recherche</span>
                  </label>
                  <label class="px-check">
                    <input type="checkbox" id="px-n-enabled" />
                    <span>Routine nocturne (<code>--nightly</code>)</span>
                  </label>
                  <label class="px-inline-field">
                    <span>Max/nuit</span>
                    <input type="number" id="px-n-limit" min="1" max="200" value="25" />
                  </label>
                  <label class="px-inline-field">
                    <span>Note min</span>
                    <input type="number" id="px-n-min" min="0" max="10" value="3" />
                  </label>
                  <button class="btn btn-secondary btn-sm" id="px-n-save" type="button">Enregistrer</button>
                </div>
                <div class="px-pb-wrap">
                  <div class="px-pb-chips" id="px-pb-chips"></div>
                  <div class="px-pb-editor hidden" id="px-pb-editor"></div>
                </div>
                <div class="px-jobs-list hidden" id="px-jobs-list"></div>
              </div>
            </section>

            <section class="card" id="px-mail-panel">
              <div class="card-header-row" style="flex-wrap:wrap">
                <h3>Envoi, SMTP/IMAP &amp; séquences</h3>
                <div class="btn-row">
                  <span class="px-pill" id="px-mail-pill">0/15 · Pause</span>
                  <span class="px-pill px-pill-warn hidden" id="px-val-pill"></span>
                </div>
              </div>
              <div class="px-ai-body">
                <div class="px-mail-grid">
                  <label class="px-field"><span>Nom affiché</span><input type="text" id="px-m-name" placeholder="Prénom Nom" /></label>
                  <label class="px-field"><span>E-mail expéditeur</span><input type="text" id="px-m-from" placeholder="vous@exemple.com" /></label>
                  <label class="px-field"><span>Serveur SMTP</span><input type="text" id="px-m-smtp-h" placeholder="smtp.exemple.com" /></label>
                  <label class="px-field"><span>Port SMTP</span><input type="number" id="px-m-smtp-p" min="1" max="65535" /></label>
                  <label class="px-field"><span>Serveur IMAP</span><input type="text" id="px-m-imap-h" placeholder="imap.exemple.com" /></label>
                  <label class="px-field"><span>Port IMAP</span><input type="number" id="px-m-imap-p" min="1" max="65535" /></label>
                  <label class="px-field"><span>Identifiant</span><input type="text" id="px-m-user" placeholder="vous@exemple.com" /></label>
                  <label class="px-field"><span>Mot de passe</span><input type="password" id="px-m-pass" autocomplete="new-password" placeholder="Saisir le mot de passe" /></label>
                  <label class="px-field"><span>Dossier Brouillons</span><input type="text" id="px-m-drafts" /></label>
                  <label class="px-field"><span>Dossier Envoyés</span><input type="text" id="px-m-sent" /></label>
                </div>
                <div class="px-ai-bar px-nightly-bar">
                  <label class="px-check" title="Active l'envoi automatique des séquences EXPLICITEMENT approuvées, dans le respect des quotas et fuseaux">
                    <input type="checkbox" id="px-m-enabled" />
                    <span>Activer l'envoi SMTP étalé</span>
                  </label>
                  <label class="px-inline-field"><span>Max/jour</span><input type="number" id="px-m-limit" min="1" max="100" /></label>
                  <label class="px-inline-field"><span>Écart min</span><input type="number" id="px-m-gmin" min="1" max="180" /></label>
                  <label class="px-inline-field"><span>max (min)</span><input type="number" id="px-m-gmax" min="1" max="240" /></label>
                  <label class="px-inline-field"><span>Heures</span><input type="number" id="px-m-hstart" min="0" max="23" /><span>–</span><input type="number" id="px-m-hend" min="1" max="24" /></label>
                  <label class="px-check"><input type="checkbox" id="px-m-wk" /><span>Lun–Ven</span></label>
                </div>
                <div class="px-d-actions" style="margin-top:0">
                  <button class="btn btn-secondary btn-sm" id="px-m-save" type="button">Enregistrer</button>
                  <button class="btn btn-secondary btn-sm" id="px-m-test" type="button">Tester SMTP &amp; IMAP</button>
                  <button class="btn btn-secondary btn-sm" id="px-m-imap" type="button">Vérifier réponses IMAP</button>
                  <button class="btn btn-primary btn-sm" id="px-open-val-panel" type="button">File de validation (0)</button>
                  <span class="muted small" id="px-m-status"></span>
                </div>
              </div>
            </section>

            <div class="px-settings-pair">
              <section class="card">
                <h3>Signature &amp; prix cités dans les messages</h3>
                <div class="form-grid" style="margin-top:10px">
                  <div class="px-field">
                    <span class="px-sig-head">Signature
                      <select id="px-sig-lang" title="Une signature par langue ; vide = signature par défaut">
                        <option value="">Par défaut (toutes langues)</option>
                        <option value="fr">Français</option>
                        <option value="pt">Portugais</option>
                        <option value="es">Espagnol</option>
                        <option value="en">Anglais</option>
                      </select>
                    </span>
                    <textarea id="px-signature" rows="4" placeholder="Prénom Nom&#10;Développeur web&#10;Téléphone ou site"></textarea>
                  </div>
                  <div class="field-row">
                    <label class="px-field" title="Cité aux commerces sans site. Vide = pas de prix.">
                      <span>Création d'un site (facultatif)</span>
                      <input type="text" id="px-site-price" maxlength="40" placeholder="R$ 600" />
                    </label>
                    <label class="px-field" title="Mensualité de maintenance. Vide = pas de prix.">
                      <span>Maintenance / mois (facultatif)</span>
                      <input type="text" id="px-monthly-price" maxlength="40" placeholder="R$ 80" />
                    </label>
                  </div>
                  <div>
                    <button class="btn btn-secondary btn-sm" id="px-signature-save" type="button">Enregistrer</button>
                  </div>
                </div>
              </section>

              <section class="card" id="px-hygiene">
                <div class="card-header-row" style="flex-wrap:wrap">
                  <h3>Hygiène &amp; liste d'exclusion</h3>
                  <div class="btn-row">
                    <span class="px-pill" id="px-sup-count">0</span>
                    <span class="px-pill px-pill-warn hidden" id="px-mx-pill"></span>
                  </div>
                </div>
                <div class="px-hygiene-bar">
                  <input type="text" id="px-sup-val" placeholder="email@domaine.com ou domaine.com" />
                  <select id="px-sup-reason">
                    <option value="opt_out">Refus (opt-out)</option>
                    <option value="bounce">Rebond (bounce)</option>
                    <option value="client">Déjà client</option>
                    <option value="manual">Manuel</option>
                  </select>
                  <button class="btn btn-secondary btn-sm" id="px-sup-add" type="button">Exclure</button>
                  <button class="btn btn-secondary btn-sm" id="px-mx-batch" type="button" title="Vérifie l'enregistrement DNS MX des prospects actifs non encore contrôlés">Vérifier les MX (0)</button>
                </div>
                <div class="px-sup-list" id="px-sup-list"></div>
              </section>
            </div>
          </div>
        </div>
      </div>`;

    st.sigs = {};
    for (const key of ["", "fr", "pt", "es", "en"]) st.sigs[key] = st.meta?.settings?.[key ? `signature_${key}` : "signature"] || "";
    $("#px-signature").value = st.sigs[""];
    $("#px-site-price").value = st.meta?.settings?.site_price || "";
    $("#px-monthly-price").value = st.meta?.settings?.monthly_price || "";
    st.playbooks = st.meta?.playbooks || [];
    $("#px-auto-qualify").checked = (st.meta?.settings?.auto_qualify_after_search ?? "1") === "1";
    $("#px-n-enabled").checked = (st.meta?.settings?.nightly_enabled ?? "1") === "1";
    $("#px-n-limit").value = st.meta?.settings?.nightly_limit || "25";
    $("#px-n-min").value = st.meta?.settings?.nightly_min_score || "3";
    $("#px-q-autostart").checked = (st.meta?.settings?.nightly_autostart_ai ?? "1") === "1";
    st.outreach = st.meta?.outreach || null;
    fillMailSettings(st.meta?.settings || {});
    renderPlaybooks();
    bindShell();
    renderDetail();
  }

  function bindShell() {
    root.querySelectorAll(".subtab[data-pxsec]").forEach((btn) =>
      btn.addEventListener("click", () => setSection(btn.dataset.pxsec))
    );
    $("#px-go-new-search")?.addEventListener("click", () => {
      setSection("search");
      setTimeout(() => (st.scope === "agencies" ? $("#px-depts") : $("#px-place"))?.focus(), 40);
    });

    $("#px-show-not-agency")?.addEventListener("change", async (e) => {
      st.includeNotAgency = Boolean(e.target.checked);
      await refreshStatus();
      await loadList({ reset: true });
    });

    root.querySelectorAll(".px-mode").forEach((btn) =>
      btn.addEventListener("click", () => setSearchMode(btn.dataset.mode))
    );

    $("#px-naf-preset").addEventListener("change", (e) => {
      $("#px-naf-custom-wrap").classList.toggle("hidden", e.target.value !== "custom");
    });

    $("#px-form-agencies").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api("naf", {
          method: "POST",
          body: {
            preset_id: st.scope === "agencies" ? ($("#px-naf-preset").value || "agences") : $("#px-naf-preset").value,
            naf_text: $("#px-naf-custom").value,
            departments: $("#px-depts").value,
            include_solo: $("#px-solo").checked,
          },
        });
        $("#px-result").classList.add("hidden");
        await refreshStatus();
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("#px-gp-key-save").addEventListener("click", async () => {
      const val = $("#px-gp-key").value.trim();
      if (!val) return toast("Saisis une clé Google Places API (New).", "err");
      try {
        const res = await api("settings", { method: "POST", body: { google_places_api_key: val } });
        st.meta.settings = res.settings;
        $("#px-gp-key").value = "";
        $("#px-gp-key").placeholder = "Clé Google Places enregistrée (••••••••)";
        toast("Clé Google Places enregistrée.", "ok");
      } catch (err) { toast(err.message, "err"); }
    });

    $("#px-form-places").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api("places", {
          method: "POST",
          body: {
            query: $("#px-gp-query").value,
            max_results: Number($("#px-gp-max").value || 60),
            playbook_id: st.scope === "agencies" ? "agences-web" : $("#px-gp-pb").value,
            include_no_site: $("#px-gp-nosite").checked,
          },
        });
        $("#px-result").classList.add("hidden");
        await refreshStatus();
      } catch (err) { toast(err.message, "err"); }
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
        const locale = $("#px-urls-locale").value;
        await api("urls", {
          method: "POST",
          body: {
            text: $("#px-urls").value,
            locale,
            lang: locale.split("-")[0],
            label: $("#px-label").value,
            playbook_id: st.scope === "agencies" ? "agences-web" : "",
          },
        });
        $("#px-result").classList.add("hidden");
        await refreshStatus();
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("#px-csv-file").addEventListener("change", (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = () => {
        $("#px-csv-text").value = String(reader.result || "");
        if (!$("#px-csv-label").value.trim()) {
          $("#px-csv-label").value = file.name.replace(/\.(csv|tsv|txt)$/i, "");
        }
      };
      reader.readAsText(file, "utf-8");
    });

    $("#px-form-csv").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const locale = $("#px-csv-locale").value;
        await api("csv", {
          method: "POST",
          body: {
            text: $("#px-csv-text").value,
            locale,
            lang: locale.split("-")[0],
            label: $("#px-csv-label").value,
            audit: $("#px-csv-audit").checked,
            playbook_id: st.scope === "agencies" ? "agences-web" : "",
          },
        });
        $("#px-result").classList.add("hidden");
        await refreshStatus();
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("#px-sup-add").addEventListener("click", async () => {
      const val = $("#px-sup-val").value.trim();
      if (!val) return;
      try {
        const res = await api("suppressions", { method: "POST", body: { value: val, reason: $("#px-sup-reason").value } });
        st.suppressions = res.suppressions;
        $("#px-sup-val").value = "";
        renderSuppressions();
        toast(`Ajouté à la liste d'exclusion (${res.item.affected} fiche(s) mise(s) à jour).`, "ok");
        await refreshStatus();
        await loadList();
        if (st.selectedId) selectProspect(st.selectedId);
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("#px-sup-list").addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-unsup]");
      if (!btn) return;
      try {
        const res = await api("suppressions/delete", { method: "POST", body: { value: btn.dataset.unsup } });
        st.suppressions = res.suppressions;
        renderSuppressions();
        toast("Retiré de la liste d'exclusion.", "ok");
        await refreshStatus();
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("#px-mx-batch").addEventListener("click", async () => {
      try {
        await api("verify-emails", { method: "POST", body: {} });
        $("#px-result").classList.add("hidden");
        toast("Vérification DNS MX lancée en arrière-plan.");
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
          setSection("prospects");
          await loadList({ reset: true });
          window.scrollTo({ top: 0, behavior: "smooth" });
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

    $("#px-campaign").addEventListener("change", (e) => { st.filters.campaign = e.target.value; renderHistory(); loadList({ reset: true }); });
    $("#px-min").addEventListener("change", (e) => { st.filters.min = Number(e.target.value); loadList({ reset: true }); });
    $("#px-email-filter").addEventListener("change", (e) => { st.filters.email = e.target.value; loadList({ reset: true }); });
    $("#px-ai-filter").addEventListener("change", (e) => { st.filters.ai = e.target.value; loadList({ reset: true }); });

    const runQualify = async (crawlOnly) => {
      try {
        await api("qualify", {
          method: "POST",
          body: {
            playbook_id: $("#px-q-playbook").value,
            campaign: $("#px-q-campaign").value,
            limit: Number($("#px-q-limit").value || 20),
            min_score: Number($("#px-n-min").value || 3),
            allow_autostart: $("#px-q-autostart").checked,
            crawl_only: crawlOnly,
          },
        });
        $("#px-result").classList.add("hidden");
        toast(crawlOnly ? "Crawl métier ajouté à la file." : "Qualification IA ajoutée à la file.");
        await refreshStatus();
      } catch (err) {
        toast(err.message, "err");
      }
    };
    $("#px-q-run").addEventListener("click", () => runQualify(false));
    $("#px-q-crawl").addEventListener("click", () => runQualify(true));

    $("#px-n-save").addEventListener("click", async () => {
      try {
        const res = await api("settings", {
          method: "POST",
          body: {
            auto_qualify_after_search: $("#px-auto-qualify").checked ? "1" : "0",
            nightly_enabled: $("#px-n-enabled").checked ? "1" : "0",
            nightly_limit: $("#px-n-limit").value,
            nightly_min_score: $("#px-n-min").value,
            nightly_autostart_ai: $("#px-q-autostart").checked ? "1" : "0",
          },
        });
        st.meta.settings = res.settings;
        toast("Réglages nocturnes enregistrés.", "ok");
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("#px-pb-chips").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-pb]");
      if (!btn) return;
      const id = btn.dataset.pb;
      st.editPbId = st.editPbId === id ? null : id;
      renderPlaybooks();
    });

    $("#px-jobs-list").addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-jact]");
      if (!btn) return;
      try {
        await api(`jobs/${btn.dataset.jid}/${btn.dataset.jact}`, { method: "POST", body: {} });
        await refreshStatus();
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("#px-m-save").addEventListener("click", async () => {
      try {
        const res = await api("settings", {
          method: "POST",
          body: {
            mail_enabled: $("#px-m-enabled").checked ? "1" : "0",
            mail_from_name: $("#px-m-name").value,
            mail_from_email: $("#px-m-from").value,
            mail_smtp_host: $("#px-m-smtp-h").value,
            mail_smtp_port: $("#px-m-smtp-p").value,
            mail_imap_host: $("#px-m-imap-h").value,
            mail_imap_port: $("#px-m-imap-p").value,
            mail_username: $("#px-m-user").value,
            mail_password: $("#px-m-pass").value,
            mail_drafts_folder: $("#px-m-drafts").value,
            mail_sent_folder: $("#px-m-sent").value,
            mail_daily_limit: $("#px-m-limit").value,
            mail_min_gap_min: $("#px-m-gmin").value,
            mail_max_gap_min: $("#px-m-gmax").value,
            mail_hour_start: $("#px-m-hstart").value,
            mail_hour_end: $("#px-m-hend").value,
            mail_weekdays_only: $("#px-m-wk").checked ? "1" : "0",
          },
        });
        st.meta.settings = res.settings;
        fillMailSettings(res.settings);
        toast("Réglages SMTP/IMAP enregistrés.", "ok");
        await refreshStatus();
      } catch (err) { toast(err.message, "err"); }
    });

    $("#px-m-test").addEventListener("click", async (e) => {
      e.target.disabled = true;
      $("#px-m-status").textContent = "Test en cours…";
      try {
        const res = await api("outreach/test-mail", { method: "POST", body: {} });
        const ok = res.smtp_ok && res.imap_ok;
        $("#px-m-status").textContent = `${res.smtp_ok ? "SMTP OK" : "SMTP KO"} · ${res.imap_ok ? "IMAP OK" : "IMAP KO"}`;
        toast(`${res.smtp_detail} | ${res.imap_detail}`, ok ? "ok" : "err");
      } catch (err) {
        $("#px-m-status").textContent = err.message;
        toast(err.message, "err");
      } finally { e.target.disabled = false; }
    });

    $("#px-m-imap").addEventListener("click", async (e) => {
      e.target.disabled = true;
      try {
        const res = await api("outreach/check-imap", { method: "POST", body: {} });
        const r = res.result || {};
        if (r.skipped) toast("Configure d'abord IMAP avant de scanner.", "err");
        else toast(`IMAP : ${r.replied || 0} réponse(s), ${r.bounced || 0} rebond(s), ${r.opt_out || 0} opt-out.`, "ok");
        await refreshStatus();
        await loadList();
        if (st.selectedId) selectProspect(st.selectedId);
      } catch (err) { toast(err.message, "err"); }
      finally { e.target.disabled = false; }
    });

    $("#px-open-val").addEventListener("click", () => navigateSidebar("px-validation"));
    $("#px-open-val-panel").addEventListener("click", () => navigateSidebar("px-validation"));
    let typing = null;
    $("#px-q").addEventListener("input", (e) => {
      clearTimeout(typing);
      typing = setTimeout(() => { st.filters.q = e.target.value.trim(); loadList({ reset: true }); }, 220);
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
      b.addEventListener("click", () => { st.filters.status = b.dataset.tab; renderTabs(); loadList({ reset: true }); })
    );

    const sel = $("#px-campaign");
    const current = st.filters.campaign;
    sel.innerHTML = `<option value="">Toutes les recherches</option>` +
      (c.campaigns || []).map((x) => `<option value="${esc(x.campaign)}">${esc(x.campaign)} (${x.total})</option>`).join("");
    sel.value = current;
    if (sel.value !== current) st.filters.campaign = "";

    const supCount = $("#px-sup-count");
    if (supCount) supCount.textContent = String(c.suppressed || 0);
    const unchecked = c.email_unchecked || 0;
    const mxBtn = $("#px-mx-batch");
    if (mxBtn) mxBtn.textContent = `Vérifier les MX (${unchecked})`;
    const mxPill = $("#px-mx-pill");
    if (mxPill) {
      mxPill.textContent = `${unchecked} MX à vérifier`;
      mxPill.classList.toggle("hidden", !unchecked);
    }

    const qCamp = $("#px-q-campaign");
    if (qCamp) {
      const qCur = qCamp.value;
      qCamp.innerHTML = `<option value="">Toutes les campagnes</option>` +
        (c.campaigns || []).map((x) => `<option value="${esc(x.campaign)}">${esc(x.campaign)} (${x.total})</option>`).join("");
      qCamp.value = qCur;
    }
    const aiDonePill = $("#px-ai-done-pill");
    if (aiDonePill) aiDonePill.textContent = `${c.ai_done || 0} qualifiés · ${c.ai_yes || 0} cibles`;
    const aiQueuePill = $("#px-ai-queue-pill");
    if (aiQueuePill) {
      const qn = (st.queue?.pending || 0) + (st.queue?.paused || 0);
      if (qn > 0) {
        aiQueuePill.textContent = `${qn} tâche(s) en file`;
        aiQueuePill.classList.remove("hidden");
      } else {
        aiQueuePill.classList.add("hidden");
      }
    }

    const o = st.outreach || {};
    const mPill = $("#px-mail-pill");
    if (mPill) {
      const mode = o.mail_enabled ? "Actif" : "Pause";
      const due = (o.approved_due || 0) + (o.approved_later || 0);
      mPill.textContent = `${o.sent_today || 0}/${o.daily_limit || 15} envoyés · ${mode}${due ? ` · ${due} en attente` : ""}`;
    }
    const qnVal = o.queue_count || 0;
    const vPill = $("#px-val-pill");
    if (vPill) {
      vPill.textContent = `${qnVal} à valider`;
      vPill.classList.toggle("hidden", !qnVal);
    }
    const vBtn1 = $("#px-open-val");
    if (vBtn1) {
      vBtn1.textContent = `File de validation (${qnVal})`;
      vBtn1.classList.toggle("px-btn-accent", qnVal > 0);
    }
    const vBtn2 = $("#px-open-val-panel");
    if (vBtn2) vBtn2.textContent = `File de validation (${qnVal})`;
    const secP = $("#px-sec-prospects-badge");
    if (secP) secP.textContent = String(count("active"));
    const naCount = $("#px-na-count");
    if (naCount) naCount.textContent = String(c.scopes?.agencies?.not_agency ?? c.not_agency ?? 0);
    const mStat = $("#px-m-status");
    if (mStat && o.mail_enabled && o.next_send_at && new Date(o.next_send_at).getTime() > Date.now()) {
      mStat.textContent = `Prochain envoi après ${new Date(o.next_send_at).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" })}`;
    }
    syncSidebarBadges(c, st.outreach);
  }

  function fillMailSettings(s) {
    const set = (id, v) => { const el = $(id); if (el) el.value = v ?? ""; };
    set("#px-m-name", s.mail_from_name || "");
    set("#px-m-from", s.mail_from_email || "");
    set("#px-m-smtp-h", s.mail_smtp_host || "");
    set("#px-m-smtp-p", s.mail_smtp_port || "465");
    set("#px-m-imap-h", s.mail_imap_host || "");
    set("#px-m-imap-p", s.mail_imap_port || "993");
    set("#px-m-user", s.mail_username || "");
    set("#px-m-pass", "");
    const passEl = $("#px-m-pass");
    if (passEl) passEl.placeholder = s.mail_password_set ? "•••••••• (enregistré)" : "Saisir le mot de passe";
    set("#px-m-drafts", s.mail_drafts_folder || "INBOX/Drafts");
    set("#px-m-sent", s.mail_sent_folder || "INBOX/Sent");
    set("#px-m-limit", s.mail_daily_limit || "15");
    set("#px-m-gmin", s.mail_min_gap_min || "8");
    set("#px-m-gmax", s.mail_max_gap_min || "20");
    set("#px-m-hstart", s.mail_hour_start || "9");
    set("#px-m-hend", s.mail_hour_end || "17");
    const en = $("#px-m-enabled");
    if (en) en.checked = s.mail_enabled === "1";
    const wk = $("#px-m-wk");
    if (wk) wk.checked = (s.mail_weekdays_only ?? "1") === "1";
  }

  async function openValidationQueue(alreadyInSection = false) {
    const reqSeq = ++st.valSeq;
    try {
      const qs = st.valScope ? `?limit=60&scope=${encodeURIComponent(st.valScope)}` : "?limit=60";
      const res = await api(`validation-queue${qs}`);
      if (reqSeq !== st.valSeq) return;
      st.valItems = res.items || [];
      st.outreach = res.outreach || st.outreach;
      st.valIdx = 0;
      st.valOpen = true;
      if (!alreadyInSection) setSection("validation", { skipLoad: true });
      if (st.section === "validation") renderValidation();
    } catch (err) { toast(err.message, "err"); }
  }

  function closeValidationQueue() {
    st.valOpen = false;
    navigateSidebar(st.lastScopeView || "px-sites");
  }

  function _collectValSteps() {
    const out = [];
    root.querySelectorAll("[data-vstep]").forEach((card) => {
      const step = Number(card.dataset.vstep);
      const day = Number(card.dataset.vday || 0);
      const chk = card.querySelector("[data-venabled]");
      const enabled = step === 1 ? true : !!chk?.checked;
      const subject = card.querySelector("[data-vsubj]")?.value || "";
      const body = card.querySelector("[data-vbody]")?.value || "";
      out.push({ step, delay_days: day, enabled, subject, body });
    });
    return out;
  }

  async function valAction(act) {
    const item = st.valItems[st.valIdx];
    if (!item) return;
    try {
      if (act === "approve" || act === "send") {
        const steps = _collectValSteps();
        const toEmail = $("#px-v-to")?.value || item.email;
        const res = await api(`prospects/${item.id}/sequence/approve`, { method: "POST", body: { steps, to_email: toEmail } });
        if (act === "send" && res.messages?.[0]) {
          await api(`outreach/${res.messages[0].id}/send-now`, { method: "POST", body: {} });
          toast(`J+0 envoyé à ${toEmail} (relances programmées).`, "ok");
        } else {
          toast(`Séquence approuvée pour ${item.name}.`, "ok");
        }
        st.valItems.splice(st.valIdx, 1);
      } else if (act === "draft") {
        const steps = _collectValSteps();
        const s0 = steps[0] || {};
        await api(`prospects/${item.id}/draft-imap`, { method: "POST", body: { subject: s0.subject, body: s0.body, to_email: $("#px-v-to")?.value || item.email } });
        toast(`Brouillon déposé dans Thunderbird pour ${item.name}.`, "ok");
        st.valItems.splice(st.valIdx, 1);
      } else if (act === "drop") {
        await api(`prospects/${item.id}`, { method: "POST", body: { status: "dropped" } });
        await api(`prospects/${item.id}/sequence/cancel`, { method: "POST", body: {} });
        toast(`${item.name} écarté.`);
        st.valItems.splice(st.valIdx, 1);
      } else if (act === "skip") {
        st.valIdx = (st.valIdx + 1) % Math.max(1, st.valItems.length);
      }
      if (st.valIdx >= st.valItems.length) st.valIdx = Math.max(0, st.valItems.length - 1);
      renderValidation();
      refreshStatus();
    } catch (err) { toast(err.message, "err"); }
  }

  function renderValidation() {
    const box = $("#px-val");
    if (!box) return;
    if (!st.valOpen) { box.innerHTML = ""; return; }
    const scopePills = `
      <div class="pills px-val-scope-pills" role="group" aria-label="Filtrer la validation par type">
        <button class="pill${st.valScope === "" ? " active" : ""}" type="button" data-vscope="">Tous</button>
        <button class="pill${st.valScope === "sites" ? " active" : ""}" type="button" data-vscope="sites">Sites</button>
        <button class="pill${st.valScope === "agencies" ? " active" : ""}" type="button" data-vscope="agencies">Agences</button>
      </div>`;
    const bindScopePills = () => {
      box.querySelectorAll("[data-vscope]").forEach((b) =>
        b.addEventListener("click", () => {
          st.valScope = b.dataset.vscope;
          openValidationQueue(true);
        })
      );
    };
    const item = st.valItems[st.valIdx];
    if (!item) {
      box.innerHTML = `
        <div class="px-val-head">
          <div class="px-d-actions" style="margin-top:0">
            <button class="btn btn-ghost btn-sm" id="px-v-back" type="button">← Retour</button>
            <strong>File de validation</strong>
          </div>
          ${scopePills}
        </div>
        <div class="px-empty"><strong>File de validation vide${st.valScope === "sites" ? " (sites)" : st.valScope === "agencies" ? " (agences)" : ""}.</strong><br>Toutes les fiches qualifiées correspondantes ont été traitées. Lance une qualification IA depuis <strong>Réglages &amp; envoi</strong> pour en ajouter d'autres.</div>`;
      $("#px-v-back").addEventListener("click", closeValidationQueue);
      bindScopePills();
      return;
    }
    const itemIsAg = isAgencyItem(item);
    const ai = item.ai || {};
    const rows = (item.sequence_rows && item.sequence_rows.length)
      ? item.sequence_rows
      : (ai.sequence && ai.sequence.length ? ai.sequence.map((s) => ({ step: s.step, delay_days: s.day, subject: s.subject, body: s.body })) : [{ step: 1, delay_days: 0, subject: item.subject || "", body: item.message || "" }]);
    const link = item.audit?.final_url || item.website || "";
    const needs = (ai.needs || []).map((n) => `<li><strong>${esc(n.title)}</strong><span>${esc(n.detail || "")}</span><em>Preuve : ${esc(n.evidence)}${n.url ? ` · <a href="${esc(n.url)}" target="_blank" rel="noopener">voir</a>` : ""}</em></li>`).join("");
    const warns = [];
    if ((item.duplicate_emails || []).length) warns.push(`<div class="px-alert"><strong>Doublon e-mail</strong> avec ${item.duplicate_emails.map((d) => esc(d.name)).join(", ")}.</div>`);
    if (item.domain_warning) warns.push(`<div class="px-alert"><strong>Domaine à vérifier</strong> : ${esc(item.domain_warning.reason)}</div>`);
    const mailOn = !!st.outreach?.mail_enabled;

    box.innerHTML = `
      <div class="px-val-head">
        <div class="px-d-actions" style="margin-top:0">
          <button class="btn btn-ghost btn-sm" id="px-v-back" type="button">← Retour</button>
          <strong>File de validation · ${st.valIdx + 1} / ${st.valItems.length}</strong>
          <span class="muted small">${mailOn ? "Envoi SMTP étalé actif" : "Envoi SMTP en pause (les séquences approuvées attendront que tu l'actives)"}</span>
        </div>
        <div class="px-d-actions" style="margin-top:0">
          ${scopePills}
          <span class="muted small">Raccourcis : <code>V</code> approuver · <code>D</code> brouillon · <code>X</code> écarter · <code>S</code> passer</span>
        </div>
      </div>
      <div class="px-val-grid">
        <div class="px-val-left">
          <div class="px-d-head" style="padding-bottom:10px">
            <span class="px-score px-score-lg ${scoreClass(item.ai_score ?? item.opportunity)}">${item.ai_score ?? item.opportunity}</span>
            <div class="px-d-title">
              <div style="margin-bottom:4px"><span class="px-scope-badge${itemIsAg ? "" : " is-site"}">${itemIsAg ? "Agence web" : "Diagnostic site"}</span></div>
              <h3>${esc(item.name)}</h3>
              ${link ? `<a href="${esc(link)}" target="_blank" rel="noopener">${esc(item.host_key || link)}</a>` : ""}
              <div class="muted small">${esc([item.trade, item.place, (item.country || "").toUpperCase()].filter(Boolean).join(" · "))}</div>
            </div>
          </div>
          ${warns.join("")}
          <label class="px-field" style="margin-top:10px"><span>Destinataire</span><input type="text" id="px-v-to" value="${esc(item.email)}" /></label>
          ${ai.summary_fr ? `<p class="px-ai-txt" style="margin-top:10px">${esc(ai.summary_fr)}</p>` : ""}
          ${ai.decision_maker ? `<p class="px-note"><strong>Décideur :</strong> ${esc(ai.decision_maker)}</p>` : ""}
          ${ai.reason ? `<p class="px-note"><strong>Verdict :</strong> ${esc(ai.reason)}</p>` : ""}
          ${needs ? `<h4 style="margin:12px 0 4px;font-size:11.5px;text-transform:uppercase;color:var(--text-soft)">Besoins &amp; preuves</h4><ul class="px-needs">${needs}</ul>` : ""}
        </div>
        <div class="px-val-right">
          ${rows.map((r) => `
            <div class="px-val-step" data-vstep="${r.step}" data-vday="${r.delay_days ?? r.day ?? 0}">
              <div class="px-d-row" style="margin-bottom:6px">
                <strong>${r.step === 1 ? "Étape 1 · J+0 (initial)" : `Étape ${r.step} · Relance J+${r.delay_days ?? r.day ?? 0}`}</strong>
                ${r.step > 1 ? `<label class="px-check" style="padding-bottom:0"><input type="checkbox" data-venabled checked /><span>Inclure</span></label>` : ""}
              </div>
              <input type="text" data-vsubj value="${esc(r.subject || "")}" placeholder="Objet" class="px-v-input" />
              <textarea data-vbody rows="${r.step === 1 ? 8 : 5}">${esc(r.body || "")}</textarea>
            </div>`).join("")}
          <div class="px-val-actions">
            <button class="btn btn-primary btn-sm" id="px-v-approve" type="button">Approuver la séquence (V)</button>
            <button class="btn btn-secondary btn-sm" id="px-v-draft" type="button">Brouillon Thunderbird (D)</button>
            <button class="btn btn-secondary btn-sm" id="px-v-send" type="button">Envoyer J+0 maintenant</button>
            <button class="btn btn-danger-ghost btn-sm" id="px-v-drop" type="button">Écarter (X)</button>
            <button class="btn btn-ghost btn-sm" id="px-v-skip" type="button">Passer (S)</button>
          </div>
        </div>
      </div>`;
    $("#px-v-back").addEventListener("click", closeValidationQueue);
    bindScopePills();
    $("#px-v-approve").addEventListener("click", () => valAction("approve"));
    $("#px-v-draft").addEventListener("click", () => valAction("draft"));
    $("#px-v-send").addEventListener("click", () => { if (window.confirm(`Envoyer immédiatement J+0 à ${$("#px-v-to").value} ?`)) valAction("send"); });
    $("#px-v-drop").addEventListener("click", () => valAction("drop"));
    $("#px-v-skip").addEventListener("click", () => valAction("skip"));
  }

  function renderPlaybooks() {
    const sel = $("#px-q-playbook");
    if (sel) {
      const cur = sel.value;
      sel.innerHTML = `<option value="">Playbook : auto (selon secteur)</option>` +
        st.playbooks.filter((p) => p.enabled).map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join("");
      sel.value = cur;
    }
    syncPlacesPlaybooks();
    const chips = $("#px-pb-chips");
    if (chips) {
      chips.innerHTML = `<span class="muted small">Playbooks :</span>` +
        st.playbooks.map((p) => `<button class="px-pb-chip${st.editPbId === p.id ? " active" : ""}${p.enabled ? "" : " off"}" data-pb="${esc(p.id)}" type="button">${esc(p.name)}</button>`).join("") +
        `<button class="px-pb-chip px-pb-new${st.editPbId === "__new__" ? " active" : ""}" data-pb="__new__" type="button">+ Nouveau</button>`;
    }
    const ed = $("#px-pb-editor");
    if (!ed) return;
    if (!st.editPbId) {
      ed.classList.add("hidden");
      ed.innerHTML = "";
      return;
    }
    const pb = st.editPbId === "__new__"
      ? { id: "", name: "", sector: "", offer_pitch: "", target_criteria: "", exclude_criteria: "", tone: "", sequence_days: [0, 5, 12], enabled: true, builtin: false }
      : st.playbooks.find((x) => x.id === st.editPbId);
    if (!pb) { ed.classList.add("hidden"); return; }
    ed.classList.remove("hidden");
    ed.innerHTML = `
      <div class="px-pb-grid">
        <label class="px-field"><span>Nom</span><input type="text" id="pb-name" value="${esc(pb.name)}" /></label>
        <label class="px-field"><span>Secteur</span><input type="text" id="pb-sector" value="${esc(pb.sector)}" /></label>
        <label class="px-field"><span>Jours séquence (ex. 0, 5, 12)</span><input type="text" id="pb-days" value="${esc((pb.sequence_days || [0, 5, 12]).join(", "))}" /></label>
        <label class="px-field"><span>Ton</span><input type="text" id="pb-tone" value="${esc(pb.tone)}" /></label>
        <label class="px-field px-pb-full"><span>Mon offre / pitch</span><textarea id="pb-offer" rows="2">${esc(pb.offer_pitch)}</textarea></label>
        <label class="px-field px-pb-full"><span>Critères CIBLE</span><textarea id="pb-target" rows="2">${esc(pb.target_criteria)}</textarea></label>
        <label class="px-field px-pb-full"><span>Critères À EXCLURE</span><textarea id="pb-exclude" rows="2">${esc(pb.exclude_criteria)}</textarea></label>
      </div>
      <div class="px-d-actions">
        <label class="px-check" style="padding-bottom:0"><input type="checkbox" id="pb-enabled" ${pb.enabled ? "checked" : ""} /><span>Activé</span></label>
        <button class="btn btn-secondary btn-sm" id="pb-save" type="button">Enregistrer le playbook</button>
        ${pb.builtin ? `<button class="btn btn-ghost btn-sm" id="pb-reset" type="button">Réinitialiser</button>` : ""}
        ${pb.id && !pb.builtin ? `<button class="btn btn-danger-ghost btn-sm" id="pb-del" type="button">Supprimer</button>` : ""}
        <button class="btn btn-ghost btn-sm" id="pb-close" type="button">Fermer</button>
      </div>`;
    $("#pb-save").addEventListener("click", async () => {
      try {
        const res = await api("playbooks", {
          method: "POST",
          body: {
            id: pb.id, name: $("#pb-name").value, sector: $("#pb-sector").value,
            offer_pitch: $("#pb-offer").value, target_criteria: $("#pb-target").value,
            exclude_criteria: $("#pb-exclude").value, tone: $("#pb-tone").value,
            sequence_days: $("#pb-days").value, enabled: $("#pb-enabled").checked,
          },
        });
        st.playbooks = res.playbooks;
        st.meta.playbooks = res.playbooks;
        st.editPbId = res.playbook.id;
        renderPlaybooks();
        if (st.detail) renderDetail();
        toast("Playbook enregistré.", "ok");
      } catch (err) { toast(err.message, "err"); }
    });
    $("#pb-reset")?.addEventListener("click", async () => {
      try {
        const res = await api(`playbooks/${pb.id}/reset`, { method: "POST", body: {} });
        st.playbooks = res.playbooks;
        st.meta.playbooks = res.playbooks;
        renderPlaybooks();
        toast("Playbook réinitialisé.", "ok");
      } catch (err) { toast(err.message, "err"); }
    });
    $("#pb-del")?.addEventListener("click", async () => {
      if (!window.confirm(`Supprimer le playbook « ${pb.name} » ?`)) return;
      try {
        const res = await api(`playbooks/${pb.id}`, { method: "DELETE" });
        st.playbooks = res.playbooks;
        st.meta.playbooks = res.playbooks;
        st.editPbId = null;
        renderPlaybooks();
        toast("Playbook supprimé.", "ok");
      } catch (err) { toast(err.message, "err"); }
    });
    $("#pb-close").addEventListener("click", () => { st.editPbId = null; renderPlaybooks(); });
  }

  function renderJobsList() {
    const box = $("#px-jobs-list");
    if (!box) return;
    if (!st.jobs.length) { box.classList.add("hidden"); return; }
    box.classList.remove("hidden");
    const stLabel = { pending: "En attente", running: "En cours", paused: "En pause", done: "Terminé", failed: "Échec", cancelled: "Annulé" };
    box.innerHTML = st.jobs.slice(0, 8).map((j) => `
      <div class="px-job-row">
        <span class="px-jst px-jst-${j.status}">${esc(stLabel[j.status] || j.status)}</span>
        <span class="px-job-label">${esc(j.label)}</span>
        <span class="px-job-meta muted small">${esc(j.error || j.summary || j.current || ago(j.created_at))}</span>
        ${["paused", "failed", "cancelled"].includes(j.status) ? `<button class="px-mini" data-jid="${esc(j.id)}" data-jact="resume">reprendre</button>` : ""}
        ${["pending", "paused", "running"].includes(j.status) ? `<button class="px-mini" data-jid="${esc(j.id)}" data-jact="cancel">annuler</button>` : ""}
      </div>`).join("");
  }

  async function loadSuppressions() {
    try {
      st.suppressions = (await api("suppressions")).suppressions;
      renderSuppressions();
    } catch { /* ignore */ }
  }

  function renderSuppressions() {
    const box = $("#px-sup-list");
    if (!box) return;
    if (!st.suppressions.length) {
      box.innerHTML = `<span class="muted small">Aucune adresse ou domaine exclu pour l'instant.</span>`;
      return;
    }
    box.innerHTML = st.suppressions.map((s) => `
      <span class="px-sup-tag">
        <strong>${esc(s.value)}</strong>
        <span class="muted">${esc(REASON_LABEL[s.reason] || s.reason)}</span>
        <button class="px-mini" data-unsup="${esc(s.value)}" title="Retirer de la liste">×</button>
      </span>`).join("");
  }

  async function loadSearches() {
    const reqSeq = ++st.searchesSeq;
    const reqScope = st.scope;
    const scoped = st.active && (st.section === "prospects" || st.section === "search");
    try {
      const qs = scoped ? `?scope=${encodeURIComponent(reqScope)}` : "";
      const data = await api(`searches${qs}`);
      if (reqSeq !== st.searchesSeq || (scoped && reqScope !== st.scope)) return;
      st.searches = data.searches;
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
    const n = String(st.searches.length);
    const c1 = $("#px-history-count");
    if (c1) c1.textContent = n;
    const c2 = $("#px-history-count-card");
    if (c2) c2.textContent = n;
    if (!st.searches.length) {
      list.innerHTML = `<div class="muted small" style="padding:18px 4px;text-align:center">Aucune recherche enregistrée pour l'instant. Lance ta première recherche ci-dessus.</div>`;
      return;
    }
    const running = !!st.job?.running;
    list.innerHTML = st.searches.map((s) => {
      const when = s.last_run_at || s.created_at;
      const runs = s.runs > 1 ? ` · lancée ${s.runs} fois` : "";
      const isAgRow = s.scope === "agencies" || s.kind === "agencies";
      const stats = isAgRow
        ? [
            `<strong>${s.confirmed_agencies ?? s.total}</strong> agence${(s.confirmed_agencies ?? s.total) > 1 ? "s" : ""} confirmée${(s.confirmed_agencies ?? s.total) > 1 ? "s" : ""}`,
            s.not_agency ? `<strong>${s.not_agency}</strong> hors-agence${s.not_agency > 1 ? "s" : ""}` : "",
            s.contacted ? `<strong>${s.contacted}</strong> contactée${s.contacted > 1 ? "s" : ""}` : "",
          ].filter(Boolean).join(" · ")
        : [
            `<strong>${s.total}</strong> commerce${s.total > 1 ? "s" : ""}`,
            `<strong>${s.serious}</strong> cible${s.serious > 1 ? "s" : ""} possible${s.serious > 1 ? "s" : ""} (note 4 et plus)`,
            s.contacted ? `<strong>${s.contacted}</strong> contacté${s.contacted > 1 ? "s" : ""}` : "",
          ].filter(Boolean).join(" · ");
      const runTitle = s.kind === "place"
        ? "Cherche à nouveau : ajoute les nouveaux commerces et refait le diagnostic des autres, sans toucher à ton suivi"
        : s.kind === "agencies"
          ? "Examine les 250 entreprises suivantes du registre dans chaque département, sans toucher à ton suivi"
          : "Refait le diagnostic de tous les sites de cette liste, sans toucher à ton suivi";
      const kindLabel = { place: "Par métier et ville", agencies: "Agences web, par département", naf: "Registre FR (NAF)", places: "Google Places", csv: "Import CSV" }[s.kind] || "Liste d'adresses";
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
    if (job.running) {
      const pct = job.total ? Math.round((job.done / job.total) * 100) : 6;
      $("#px-job-fill").style.width = `${pct}%`;
      $("#px-job-fill").classList.toggle("px-job-indeterminate", !job.total);
      const qNote = (st.queue?.pending || 0) > 0 ? ` (+${st.queue.pending} en file)` : "";
      const phaseLabel = {
        audit: `Diagnostic ${job.done} / ${job.total}`,
        mx: `Vérification MX ${job.done} / ${job.total}`,
        crawl: `Crawl multi-pages ${job.done} / ${job.total}`,
        ai: `Qualification IA ${job.done} / ${job.total}`,
      }[job.phase] || job.label || "Tâche en cours…";
      $("#px-job-text").textContent = `${phaseLabel}${job.current ? " · " + job.current : ""}${qNote}`;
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
    const reqSeq = ++st.statusSeq;
    const scoped = st.active && (st.section === "prospects" || st.section === "search");
    const reqScope = st.scope;
    try {
      const qs = scoped
        ? `?scope=${encodeURIComponent(reqScope)}&include_not_agency=${reqScope === "agencies" && !st.includeNotAgency ? "0" : "1"}`
        : "";
      const data = await api(`status${qs}`);
      if (reqSeq !== st.statusSeq) return;
      st.job = data.job;
      st.counts = data.counts;
      st.outreach = data.outreach || st.outreach;
      st.queue = data.queue || { pending: 0, paused: 0, running: 0 };
      st.jobs = data.jobs || [];
      syncSidebarBadges(data.counts, st.outreach);
      if (!st.active) return;
      renderTabs();
      renderJob();
      renderJobsList();
      if ((data.job.running || st.wasRunning) && st.section === "prospects") await loadList();
      if (st.wasRunning && !data.job.running && st.selectedId && st.section === "prospects") selectProspect(st.selectedId);
      if (st.wasRunning !== !!data.job.running) await loadSearches(); // début ou fin de tâche : compteurs et boutons à jour
      st.wasRunning = !!data.job.running;
    } catch {
      /* serveur momentanément indisponible : on réessaiera au prochain tour */
    } finally {
      if (reqSeq === st.statusSeq) schedule();
    }
  }

  function schedule() {
    clearTimeout(st.timer);
    if (!st.active) return;
    st.timer = setTimeout(refreshStatus, st.job?.running ? 1800 : 12000);
  }

  // ------------------------------------------------------------------ Liste

  async function loadList({ reset = false } = {}) {
    const reqSeq = ++st.listSeq;
    const reqScope = st.scope;
    const f = st.filters;
    const params = new URLSearchParams({
      status: f.status,
      campaign: f.campaign,
      min: String(f.min),
      email: f.email || "",
      ai: f.ai || "",
      q: f.q,
      scope: reqScope,
      include_not_agency: reqScope === "agencies" && !st.includeNotAgency ? "0" : "1",
    });
    try {
      const data = await api(`prospects?${params}`);
      if (reqSeq !== st.listSeq || reqScope !== st.scope) return;
      st.rows = data.prospects;
      st.rowsByScope[reqScope] = st.rows;
      renderList();
      if (reset) {
        const list = $("#px-list");
        if (list) list.scrollTop = 0;
      }
    } catch (err) {
      if (reqSeq === st.listSeq) toast(err.message, "err");
    }
  }

  function renderList() {
    const list = $("#px-list");
    if (!st.rows.length) {
      const empty = (st.counts?.total || 0) === 0;
      list.innerHTML = `<div class="px-empty">${empty
        ? `<strong>Aucun prospect pour l'instant.</strong><br>Lance une recherche par métier et ville, par code NAF, Google Places ou import CSV.<div style="margin-top:12px"><button class="btn px-btn-accent btn-sm" id="px-empty-search" type="button">+ Lancer une recherche</button></div>`
        : "Aucun prospect ne correspond à ces filtres."}</div>`;
      $("#px-empty-search")?.addEventListener("click", () => setSection("search"));
      return;
    }
    list.innerHTML = st.rows.map((p) => {
      const chips = p.defects.slice(0, 3).map((d) => `<span class="px-chip px-sev-${d.severity}">${esc(d.label)}</span>`).join("");
      const more = p.defects.length > 3 ? `<span class="px-chip px-chip-more">+${p.defects.length - 3}</span>` : "";
      const agencyChips = p.kind === "agency"
        ? (p.agency?.specialties || []).slice(0, 4).map((x) => `<span class="px-chip px-chip-skill">${esc(x)}</span>`).join("")
        : "";
      const aiChip = p.ai_fit === "yes"
        ? `<span class="px-chip px-chip-ai-yes">IA ${p.ai_score ?? "?"} · Cible</span>`
        : p.ai_fit === "maybe"
          ? `<span class="px-chip px-sev-2">IA ${p.ai_score ?? "?"} · À voir</span>`
          : p.ai_fit === "no"
            ? `<span class="px-chip px-chip-none">Hors cible IA</span>`
            : "";
      const hygieneChips = [
        aiChip,
        ["no_mx", "invalid", "disposable", "suppressed"].includes(p.email_status) ? `<span class="px-chip px-sev-3">${esc(EMAIL_STATUS[p.email_status].label)}</span>` : "",
        p.has_email_dup ? `<span class="px-chip px-sev-2">Doublon e-mail</span>` : "",
        p.domain_warning ? `<span class="px-chip px-sev-2">Domaine à vérifier</span>` : "",
      ].filter(Boolean).join("");
      const none = !p.defects.length && !agencyChips && !hygieneChips ? `<span class="px-chip px-chip-none">${esc(st.meta?.kinds?.[p.kind] || p.kind)}</span>` : "";
      const statusLabel = (st.meta?.statuses || []).find((s) => s.id === p.status)?.label || p.status;
      const locOpt = (st.meta?.locales || []).find((l) => l.id === p.locale);
      const locTag = locOpt && !["fr-FR", "en"].includes(locOpt.id) ? ` · ${locOpt.short}` : "";
      const where = [p.trade, p.place].filter(Boolean).join(" · ") || p.campaign;
      return `
        <button class="px-row${p.id === st.selectedId ? " selected" : ""}" data-id="${p.id}">
          <span class="px-score ${p.kind === "pending" ? "px-s-wait" : scoreClass(p.opportunity)}">${p.kind === "pending" ? "…" : p.opportunity}</span>
          <span class="px-row-main">
            <span class="px-row-name">${esc(p.name)}</span>
            <span class="px-row-sub">${esc(p.host_key || "pas de site connu")}${where ? " · " + esc(where) : ""}${esc(locTag)}</span>
            <span class="px-chips">${chips}${more}${agencyChips}${hygieneChips}${none}</span>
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
    if (st.selectedId !== id) {
      st.seqStep = 1;
      st.detailTab = "overview";
    }
    st.selectedId = id;
    const listEl = $("#px-list");
    if (listEl) {
      listEl.querySelector(".px-row.selected")?.classList.remove("selected");
      listEl.querySelector(`.px-row[data-id="${CSS.escape(id)}"]`)?.classList.add("selected");
    }
    try {
      const data = await api(`prospects/${id}`);
      if (st.selectedId !== id) return;
      st.detail = data.prospect;
      renderDetail();
    } catch (err) {
      if (st.selectedId === id) toast(err.message, "err");
    }
  }

  function contactLine(label, html) {
    return html ? `<div class="px-kv"><span>${label}</span><div>${html}</div></div>` : "";
  }

  function renderDetail() {
    const box = $("#px-detail");
    const p = st.detail;
    if (!p) {
      const isAg = st.scope === "agencies";
      box.innerHTML = `<div class="px-detail-empty">
        <div class="px-scale">${isAg ? `
          <div><span class="px-score px-s-high">8</span> Agence confirmée : spécialités alignées, e-mail et/ou recrutement.</div>
          <div><span class="px-score px-s-mid">5</span> Agence possible : à vérifier avant de proposer un renfort.</div>
          <div><span class="px-score px-s-low">1</span> Peu prioritaire ou sans e-mail exploitable.</div>` : `
          <div><span class="px-score px-s-high">8</span> Très prometteur : un défaut que les visiteurs voient.</div>
          <div><span class="px-score px-s-mid">5</span> Défaut sérieux, à expliquer.</div>
          <div><span class="px-score px-s-low">1</span> Site en bon état : pas une cible.</div>`}
        </div>
        <p class="muted small">${isAg
          ? "Clique une agence pour voir sa fiche registre, ses spécialités, son contact et le message de partenariat."
          : "Clique un prospect pour voir le diagnostic, le contact trouvé et le message prêt à envoyer."}</p>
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
    const regBits = ag ? [
      ag.siren ? `<a href="https://annuaire-entreprises.data.gouv.fr/entreprise/${esc(ag.siren)}" target="_blank" rel="noopener">SIREN ${esc(ag.siren)}</a>` : "",
      ag.naf_label ? esc(ag.naf_label) : "",
      ag.effectif_label ? esc(ag.effectif_label) : "",
      ag.created ? `créée en ${esc(String(ag.created).slice(0, 4))}` : "",
    ].filter(Boolean) : [];
    const agencySection = isAgency && ag ? `
      <section class="px-d-sec">
        <h4>Ce qu'on sait de l'agence</h4>
        ${regBits.length ? `<div class="px-kv"><span>Registre</span><div>${regBits.join(" · ")}</div></div>` : ""}
        ${ag.matched_by ? `<div class="px-kv"><span>Site</span><div>${ag.matched_by === "siren" ? "Vérifié : son numéro SIREN figure sur le site." : "Reconnu à son nom (pas de SIREN affiché) : vérifie avant d'écrire."}</div></div>` : ""}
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
    const emInfo = EMAIL_STATUS[p.email_status];
    const emBadge = emInfo ? ` <span class="px-em ${emInfo.cls}" title="${esc(emInfo.title)}">${esc(emInfo.label)}</span>` : "";
    const checkBtn = p.email && !["ok", "suppressed"].includes(p.email_status) ? ` <button class="px-mini" id="px-verify-one" title="Vérifier le serveur mail (MX)">vérifier MX</button>` : "";
    const excludeBtn = p.email && !p.suppressed ? ` <button class="px-mini" data-exclude="${esc(p.email)}" title="Ajouter à la liste d'exclusion (opt-out / rebond)">exclure</button>` : "";
    const srcText = p.source_url
      ? (/^https?:\/\//i.test(p.source_url) ? `<a href="${esc(p.source_url)}" target="_blank" rel="noopener">${esc(p.source_url.replace(/^https?:\/\//i, "").slice(0, 56))}</a>` : esc(p.source_url))
      : esc(p.origin || "");
    const collected = p.collected_at ? ` · relevé le ${dayLabel(p.collected_at)}` : "";
    const countryTag = p.country ? ` · ${p.country.toUpperCase()}` : "";
    const contactHtml = [
      contactLine("E-mail", emails.map((e, i) => `<a href="mailto:${esc(e)}" data-mail="${esc(e)}" title="Ouvrir dans la messagerie avec l'objet et le message">${esc(e)}</a>${i === 0 ? emBadge : ""} <button class="px-mini" data-copy="${esc(e)}">copier</button>${i === 0 ? checkBtn + excludeBtn : ""}`).join("<br>")),
      contactLine("Téléphone", phones.map((t) => `${esc(t)} <button class="px-mini" data-copy="${esc(t)}">copier</button>`).join("<br>")),
      contactLine("WhatsApp", (c.whatsapp || []).map((w) => `<a href="https://wa.me/${esc(w.replace(/\D/g, ""))}?text=${mailBody}" target="_blank" rel="noopener">${esc(w)}</a>`).join("<br>")),
      contactLine("Pages utiles", [
        c.contact_page ? `<a href="${esc(c.contact_page)}" target="_blank" rel="noopener">Page contact</a>` : "",
        c.legal_page ? `<a href="${esc(c.legal_page)}" target="_blank" rel="noopener">Mentions légales / à propos</a>` : "",
        c.social?.facebook ? `<a href="${esc(c.social.facebook)}" target="_blank" rel="noopener">Facebook</a>` : "",
        c.social?.instagram ? `<a href="${esc(c.social.instagram)}" target="_blank" rel="noopener">Instagram</a>` : "",
      ].filter(Boolean).join(" · ")),
      contactLine("Adresse", esc(p.address)),
      contactLine("Source", srcText ? `${srcText}<span class="muted small">${esc(collected + countryTag)}</span>` : ""),
    ].join("") || `<p class="muted small">Aucun contact trouvé automatiquement. Regarde la page contact ou les mentions légales du site.</p>`;

    const alerts = [];
    if (p.suppressed) {
      alerts.push(`<div class="px-alert px-alert-err"><strong>Ne pas contacter</strong> : <code>${esc(p.suppressed.value)}</code> est dans la liste d'exclusion (${esc(REASON_LABEL[p.suppressed.reason] || p.suppressed.reason)}).</div>`);
    }
    if ((p.duplicate_emails || []).length) {
      const links = p.duplicate_emails.map((d) => `<button class="px-mini" data-jump="${esc(d.id)}">${esc(d.name)}</button>`).join(", ");
      alerts.push(`<div class="px-alert"><strong>Doublon e-mail</strong> : même adresse que ${links}. Évite d'écrire deux fois.</div>`);
    }
    if (p.domain_warning) {
      const w = p.domain_warning;
      const gq = encodeURIComponent([p.name, p.place].filter(Boolean).join(" "));
      const swap = w.candidate_url ? ` <button class="btn btn-secondary btn-sm" id="px-swap-site" data-url="${esc(w.candidate_url)}">Utiliser ${esc(w.candidate_domain)}</button>` : "";
      alerts.push(`<div class="px-alert"><strong>Domaine à vérifier</strong> : ${esc(w.reason)}<div class="px-alert-actions"><a class="btn btn-ghost btn-sm" href="https://www.google.com/search?q=${gq}" target="_blank" rel="noopener">Chercher sur Google</a>${swap}</div></div>`);
    }

    const curLocale = p.locale || (p.lang === "pt" ? "pt-BR" : p.lang === "es" ? "es-ES" : p.lang === "en" ? "en" : "fr-FR");
    const localeSelect = `<select id="px-locale" class="px-locale-sel" title="Langue et variante régionale du message">${(st.meta?.locales || [{ id: "fr-FR", label: "FR · France" }]).map((l) => `<option value="${esc(l.id)}"${l.id === curLocale ? " selected" : ""}>${esc(l.label)}</option>`).join("")}</select>`;
    const statuses = (st.meta?.statuses || []).map((s) => `<button class="px-st${s.id === p.status ? " active" : ""}" data-status="${s.id}">${esc(s.label)}</button>`).join("");
    const aiOn = !!st.meta?.ai_available || !!st.meta?.ai_autostart;
    const engine = { ai: "rédigé par ton agent local", template: "modèle", edited: "retouché par toi" }[p.message_engine] || "";

    const sigData = p.signals || {};
    const sigChips = (sigData.signals || []).map((s) => `<span class="px-chip px-sig-${esc(s.polarity || "info")}" title="${esc(s.evidence || "")}">${esc(s.label)}</span>`).join("");
    const aiData = p.ai || {};
    const fitMeta = { yes: { label: "Cible confirmée", cls: "px-em-ok" }, maybe: { label: "À voir", cls: "px-em-wait" }, no: { label: "Hors cible", cls: "px-em-bad" } }[p.ai_fit];
    const pbSelect = `<select id="px-d-playbook" class="px-locale-sel" title="Playbook utilisé pour l'analyse IA"><option value="">Auto</option>${st.playbooks.map((pb) => `<option value="${esc(pb.id)}"${pb.id === p.playbook_id ? " selected" : ""}>${esc(pb.name)}</option>`).join("")}</select>`;
    const needsHtml = (aiData.needs || []).length
      ? `<ul class="px-needs">${aiData.needs.map((n) => `<li><strong>${esc(n.title)}</strong><span>${esc(n.detail || "")}</span><em>Preuve : ${esc(n.evidence)}${n.url ? ` · <a href="${esc(n.url)}" target="_blank" rel="noopener">voir</a>` : ""}</em></li>`).join("")}</ul>`
      : "";
    const aiBlock = p.ai_status === "done"
      ? `<div class="px-ai-card">
          <div class="px-d-row" style="margin-bottom:6px">
            <span>${fitMeta ? `<span class="px-em ${fitMeta.cls}">${esc(fitMeta.label)} · ${p.ai_score ?? "?"}/10</span>` : ""}${aiData.decision_maker ? ` <span class="muted small">· Décideur : <strong>${esc(aiData.decision_maker)}</strong></span>` : ""}</span>
            <span class="muted small">${p.ai_analyzed_at ? ago(p.ai_analyzed_at) : ""}</span>
          </div>
          ${aiData.summary_fr ? `<p class="px-ai-txt">${esc(aiData.summary_fr)}</p>` : ""}
          ${aiData.reason ? `<p class="px-note" style="margin-top:4px"><strong>Verdict :</strong> ${esc(aiData.reason)}</p>` : ""}
          ${aiData.offer_angle ? `<p class="px-note" style="margin-top:4px"><strong>Angle :</strong> ${esc(aiData.offer_angle)}</p>` : ""}
          ${needsHtml}
        </div>`
      : p.ai_status === "error"
        ? `<p class="px-note" style="color:var(--rose)">Dernière analyse IA en échec : ${esc(aiData.error || "erreur")}</p>`
        : `<p class="muted small">Pas encore qualifié par l'agent local. Lance « Analyser (IA) » pour crawler 3–5 pages et rédiger J0 / J+5 / J+12.</p>`;

    const seqRows = Array.isArray(p.sequence_rows) && p.sequence_rows.length
      ? p.sequence_rows
      : (Array.isArray(aiData.sequence) ? aiData.sequence.map((s) => ({ step: s.step, delay_days: s.day, subject: s.subject, body: s.body, status: "draft" })) : []);
    const seqTabs = seqRows.length
      ? `<div class="px-seq-tabs">${seqRows.map((s) => {
          const om = OM_STATUS[s.status];
          const dot = om && s.status !== "draft" ? ` · ${om.label}` : "";
          return `<button class="px-lang${st.seqStep === s.step ? " active" : ""}" data-seq="${s.step}" type="button">J+${s.delay_days ?? 0}${esc(dot)}</button>`;
        }).join("")}</div>`
      : "";
    const activeSeq = seqRows.find((s) => s.step === st.seqStep) || seqRows[0];
    const seqFollowBox = activeSeq && activeSeq.step > 1
      ? `<div class="px-seq-preview">
          <div class="px-d-row" style="margin-bottom:4px"><strong>Relance J+${activeSeq.delay_days ?? 0} — ${esc(activeSeq.subject)}</strong><button class="btn btn-secondary btn-sm" id="px-copy-seq" type="button">Copier</button></div>
          <pre class="px-seq-body">${esc(activeSeq.body)}</pre>
        </div>`
      : "";
    const step1 = seqRows.find((s) => s.step === 1);
    const hasActiveSeq = seqRows.some((s) => ["approved", "pending_prev"].includes(s.status));
    const eventsHtml = (p.events || []).length
      ? `<div class="px-events">${p.events.slice(0, 6).map((ev) => `<div class="px-ev"><span class="muted small">${esc(dayLabel(ev.created_at))}</span> <strong>${esc(EV_LABEL[ev.kind] || ev.kind)}</strong> <span class="muted small">${esc(ev.detail)}</span></div>`).join("")}</div>`
      : "";

    const dtab = st.detailTab || "overview";
    const msgTabLabel = seqRows.length > 1 ? `Message (${seqRows.length})` : "Message";
    box.innerHTML = `
      <div class="px-d-top">
        <header class="px-d-head">
          <span class="px-score px-score-lg ${p.kind === "pending" ? "px-s-wait" : scoreClass(p.opportunity)}">${p.kind === "pending" ? "…" : p.opportunity}</span>
          <div class="px-d-title">
            <h3>${esc(p.name)}</h3>
            ${link ? `<a href="${esc(link)}" target="_blank" rel="noopener">${esc(p.host_key || link)}</a>` : `<span class="muted small">Pas de site connu</span>`}
            <div class="muted xs">${esc([p.trade, p.place].filter(Boolean).join(" · "))}${p.audited_at ? " · diagnostiqué " + ago(p.audited_at) : ""}</div>
          </div>
        </header>
        ${alerts.join("")}
        <div class="px-d-tabs" role="tablist">
          <button class="px-d-tab${dtab === "overview" ? " active" : ""}" type="button" data-pxdtab="overview">Synthèse</button>
          <button class="px-d-tab${dtab === "message" ? " active" : ""}" type="button" data-pxdtab="message">${esc(msgTabLabel)}</button>
          <button class="px-d-tab${dtab === "followup" ? " active" : ""}" type="button" data-pxdtab="followup">Suivi</button>
        </div>
      </div>

      <div class="px-d-scroll">
        <div data-pxdpanel="overview"${dtab !== "overview" ? ' class="hidden"' : ""}>
          <section class="px-d-sec">
            <div class="px-d-row">
              <h4>Analyse IA &amp; signaux métier</h4>
              <div class="px-d-actions" style="margin-top:0">
                ${pbSelect}
                <button class="btn btn-secondary btn-xs" id="px-deep-ai" ${aiOn ? "" : "disabled"} title="Crawle 3 à 5 pages, extrait les signaux métier et lance l'agent local">Analyser (IA)</button>
              </div>
            </div>
            ${sigChips ? `<div class="px-chips" style="margin-bottom:8px">${sigChips}</div>` : ""}
            ${sigData.stats?.pages_fetched ? `<div class="muted xs" style="margin-bottom:6px">${sigData.stats.pages_fetched} page(s) crawlée(s)${sigData.crawled_at ? " · " + ago(sigData.crawled_at) : ""}</div>` : ""}
            ${aiBlock}
          </section>

          ${agencySection || `<section class="px-d-sec">
            <h4>Diagnostic technique</h4>
            <ul class="px-defects">${defects}</ul>
            ${facts ? `<div class="px-facts">${facts}</div>` : ""}
            ${notes}
          </section>`}

          <section class="px-d-sec">
            <h4>Contact</h4>
            ${contactHtml}
          </section>
        </div>

        <div data-pxdpanel="message"${dtab !== "message" ? ' class="hidden"' : ""}>
          <section class="px-d-sec">
            <div class="px-d-row">
              <h4>Message d'approche</h4>
              <div class="px-d-actions" style="margin-top:0">${seqTabs}${localeSelect}</div>
            </div>
            ${seqFollowBox}
            <label class="px-field px-subject">
              <span>Objet de l'e-mail</span>
              <input type="text" id="px-subject" value="${esc(p.subject || "")}" placeholder="Objet" />
            </label>
            <textarea id="px-message" rows="12" placeholder="${isAgency ? "Pas de message : ce n'est pas une agence web." : "Pas de message : rien de sérieux à signaler sur ce site."}">${esc(msg)}</textarea>
            ${p.message_note ? `<p class="px-note">${esc(p.message_note)}</p>` : ""}
            <div class="px-d-actions">
              <button class="btn btn-primary btn-sm" id="px-copy">Copier le message</button>
              <button class="btn btn-secondary btn-sm" id="px-seq-approve" ${p.email && !p.suppressed ? "" : "disabled"} title="Approuve J+0 et programme les relances">Approuver séquence</button>
              <button class="btn btn-secondary btn-sm" id="px-seq-draft" ${p.email && !p.suppressed ? "" : "disabled"} title="Dépose J+0 dans le dossier Brouillons IMAP (Thunderbird)">Brouillon IMAP</button>
              ${step1?.status === "imap_draft" ? `<button class="btn btn-secondary btn-sm" id="px-seq-mark-sent" data-mid="${esc(step1.id)}">Marquer envoyé</button>` : ""}
              ${hasActiveSeq ? `<button class="btn btn-danger-ghost btn-sm" id="px-seq-cancel">Arrêter séquence</button>` : ""}
              <button class="btn btn-ghost btn-sm" id="px-ai" ${aiOn ? "" : "disabled"} title="Réécrit le message avec ton agent local">Réécrire IA</button>
              <button class="btn btn-ghost btn-sm" id="px-template" title="Revenir au modèle fixe">Modèle</button>
              <span class="muted xs" id="px-engine">${engine}</span>
            </div>
          </section>
        </div>

        <div data-pxdpanel="followup"${dtab !== "followup" ? ' class="hidden"' : ""}>
          <section class="px-d-sec">
            <h4>Statut &amp; relance</h4>
            <div class="px-sts">${statuses}</div>
            <div class="px-follow">
              <label class="px-field"><span>Relancer le</span><input type="date" id="px-follow" value="${esc(p.follow_up_date)}" /></label>
              <button class="btn btn-secondary btn-sm" id="px-contacted" title="Passe en « Contacté » et programme une relance dans 7 jours">Contacté aujourd'hui</button>
            </div>
            <textarea id="px-notes" rows="4" placeholder="Notes : à qui j'ai écrit, par quel canal, ce qu'il a répondu…">${esc(p.notes)}</textarea>
            ${eventsHtml}
            <footer class="px-d-foot">
              <button class="btn btn-ghost btn-sm" id="px-reaudit" ${p.website ? "" : "disabled"}>${isAgency ? "Revisiter le site" : "Refaire le diagnostic"}</button>
              <button class="btn btn-danger-ghost btn-sm" id="px-delete">Supprimer</button>
            </footer>
          </section>
        </div>
      </div>`;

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

  async function rewrite(engine, locale) {
    const p = st.detail;
    const aiBtn = $("#px-ai");
    if (engine === "ai" && aiBtn) {
      aiBtn.disabled = true;
      aiBtn.textContent = "Rédaction en cours…";
    }
    try {
      const targetLocale = locale || p.locale || "";
      const res = await api(`prospects/${p.id}/message`, { method: "POST", body: { engine, locale: targetLocale, lang: targetLocale ? targetLocale.split("-")[0] : p.lang } });
      p.message = res.message;
      p.message_engine = res.engine;
      p.subject = res.subject;
      p.lang = res.lang;
      p.locale = res.locale;
      p.message_note = res.note;
      renderDetail();
      loadList();
    } catch (err) {
      toast(err.message, "err");
      renderDetail();
    }
  }

  function bindDetail(p) {
    const box = $("#px-detail");
    box.querySelectorAll(".px-d-tab[data-pxdtab]").forEach((b) =>
      b.addEventListener("click", () => {
        st.detailTab = b.dataset.pxdtab;
        box.querySelectorAll(".px-d-tab[data-pxdtab]").forEach((x) => x.classList.toggle("active", x === b));
        box.querySelectorAll("[data-pxdpanel]").forEach((pan) => pan.classList.toggle("hidden", pan.dataset.pxdpanel !== st.detailTab));
      })
    );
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
    $("#px-locale")?.addEventListener("change", (e) => rewrite("template", e.target.value));
    $("#px-d-playbook")?.addEventListener("change", (e) => save({ playbook_id: e.target.value }));
    $("#px-subject")?.addEventListener("change", (e) => save({ subject: e.target.value }));
    $("#px-deep-ai")?.addEventListener("click", async () => {
      try {
        await api(`prospects/${p.id}/qualify`, {
          method: "POST",
          body: { playbook_id: $("#px-d-playbook")?.value || p.playbook_id || "", allow_autostart: true },
        });
        toast("Analyse approfondie (crawl + IA) lancée en arrière-plan.");
        await refreshStatus();
      } catch (err) {
        toast(err.message, "err");
      }
    });
    box.querySelectorAll("[data-seq]").forEach((b) =>
      b.addEventListener("click", () => { st.seqStep = Number(b.dataset.seq); renderDetail(); })
    );
    $("#px-copy-seq")?.addEventListener("click", () => {
      const list = (p.sequence_rows && p.sequence_rows.length) ? p.sequence_rows : (p.ai?.sequence || []);
      const s = list.find((x) => x.step === st.seqStep);
      if (s) copy(s.body, `Relance J+${s.delay_days ?? s.day ?? 0} copiée.`);
    });
    $("#px-seq-approve")?.addEventListener("click", async () => {
      try {
        const base = (p.sequence_rows && p.sequence_rows.length)
          ? p.sequence_rows.map((r) => ({ step: r.step, delay_days: r.delay_days, subject: r.subject, body: r.body, enabled: r.status !== "cancelled" }))
          : [{ step: 1, delay_days: 0, subject: $("#px-subject").value, body: $("#px-message").value, enabled: true }];
        if (base[0]) { base[0].subject = $("#px-subject").value; base[0].body = $("#px-message").value; }
        await api(`prospects/${p.id}/sequence/approve`, { method: "POST", body: { steps: base } });
        toast("Séquence approuvée.", "ok");
        await selectProspect(p.id);
        refreshStatus();
      } catch (err) { toast(err.message, "err"); }
    });
    $("#px-seq-draft")?.addEventListener("click", async () => {
      try {
        await api(`prospects/${p.id}/draft-imap`, { method: "POST", body: { subject: $("#px-subject").value, body: $("#px-message").value } });
        toast("Brouillon déposé dans Thunderbird (IMAP).", "ok");
        await selectProspect(p.id);
        refreshStatus();
      } catch (err) { toast(err.message, "err"); }
    });
    $("#px-seq-mark-sent")?.addEventListener("click", async (e) => {
      try {
        await api(`outreach/${e.currentTarget.dataset.mid}/mark-sent`, { method: "POST", body: {} });
        toast("Marqué comme envoyé, relance suivante programmée.", "ok");
        await selectProspect(p.id);
        await loadList();
        refreshStatus();
      } catch (err) { toast(err.message, "err"); }
    });
    $("#px-seq-cancel")?.addEventListener("click", async () => {
      try {
        await api(`prospects/${p.id}/sequence/cancel`, { method: "POST", body: {} });
        toast("Séquence arrêtée.");
        await selectProspect(p.id);
        refreshStatus();
      } catch (err) { toast(err.message, "err"); }
    });
    box.querySelectorAll("[data-jump]").forEach((b) => b.addEventListener("click", () => selectProspect(b.dataset.jump)));
    $("#px-verify-one")?.addEventListener("click", async (e) => {
      e.target.disabled = true;
      e.target.textContent = "…";
      try {
        const res = await api(`prospects/${p.id}/verify-email`, { method: "POST", body: {} });
        toast(res.check.detail || res.check.status, res.check.status === "ok" ? "ok" : "err");
        await selectProspect(p.id);
        await loadList();
        refreshStatus();
      } catch (err) {
        toast(err.message, "err");
      }
    });
    box.querySelectorAll("[data-exclude]").forEach((b) =>
      b.addEventListener("click", async () => {
        if (!window.confirm(`Ajouter « ${b.dataset.exclude} » à la liste d'exclusion ?`)) return;
        try {
          const res = await api("suppressions", { method: "POST", body: { value: b.dataset.exclude, reason: "opt_out" } });
          st.suppressions = res.suppressions;
          renderSuppressions();
          toast("Ajouté à la liste d'exclusion.", "ok");
          await selectProspect(p.id);
          await loadList();
          refreshStatus();
        } catch (err) {
          toast(err.message, "err");
        }
      })
    );
    $("#px-swap-site")?.addEventListener("click", async (e) => {
      const url = e.currentTarget.dataset.url;
      if (!window.confirm(`Remplacer le site de « ${p.name} » par ${url} et relancer le diagnostic ?`)) return;
      try {
        await api(`prospects/${p.id}/swap-website`, { method: "POST", body: { website: url } });
        toast("Site mis à jour, diagnostic relancé.", "ok");
        await selectProspect(p.id);
        await refreshStatus();
      } catch (err) {
        toast(err.message, "err");
      }
    });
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

  function refreshMetaInBackground() {
    const now = Date.now();
    if (now - st.metaFetchedAt < 60000) return;
    st.metaFetchedAt = now;
    api("meta").then((meta) => {
      st.meta = meta;
      st.metaFetchedAt = Date.now();
      st.playbooks = meta?.playbooks || [];
      if (st.active && !st.editPbId) renderPlaybooks();
    }).catch(() => { st.metaFetchedAt = 0; });
  }

  async function activate(view = "px-sites") {
    const seq = ++st.activateSeq;
    const normalized = view === "prospection" ? "px-sites" : view;
    const prevScope = st.scope;
    const isScopeView = normalized === "px-sites" || normalized === "px-agencies";
    st.navView = normalized;
    if (isScopeView) {
      st.scope = normalized === "px-agencies" ? "agencies" : "sites";
      st.lastScopeView = normalized;
      st.filters = filtersByScope[st.scope];
      if (prevScope !== st.scope) {
        st.selectedId = null;
        st.detail = null;
      }
    }
    st.active = true;

    const needsInit = !st.meta || !root.querySelector(".px");
    if (needsInit) {
      try {
        st.meta = await api("meta");
        st.metaFetchedAt = Date.now();
      } catch (err) {
        if (seq === st.activateSeq) {
          root.innerHTML = `<div class="px-empty">L'outil Prospection n'a pas pu démarrer : ${esc(err.message)}</div>`;
        }
        return;
      }
      if (seq !== st.activateSeq || !st.active) return;
      renderShell();
    } else {
      refreshMetaInBackground();
    }

    if (needsInit || isScopeView) applyScopeUI();

    const targetSec = normalized === "px-validation" ? "validation"
      : normalized === "px-settings" ? "settings"
      : "prospects";
    setSection(targetSec, { skipLoad: true });
    if (targetSec === "prospects") {
      if (prevScope !== st.scope || needsInit) {
        const cached = st.rowsByScope[st.scope];
        const listEl = $("#px-list");
        if (cached) {
          st.rows = cached;
          renderList();
          if (listEl) listEl.scrollTop = 0;
        } else if (listEl) {
          st.rows = [];
          listEl.innerHTML = `<div class="px-empty">Chargement…</div>`;
        }
      }
      renderDetail();
    }

    const tasks = [refreshStatus()];
    if (targetSec === "validation") {
      tasks.push(openValidationQueue(true));
    } else if (targetSec === "settings") {
      tasks.push(loadSuppressions());
    } else if (targetSec === "prospects") {
      tasks.push(loadList(), loadSearches());
    } else if (targetSec === "search") {
      tasks.push(loadSearches());
    }
    await Promise.all(tasks);
  }

  function deactivate() {
    st.active = false;
    clearTimeout(st.timer);
  }

  document.addEventListener("keydown", (e) => {
    if (!st.active || !st.valOpen || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === "Escape") { closeValidationQueue(); return; }
    const tag = (e.target?.tagName || "").toUpperCase();
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || e.target?.isContentEditable) return;
    const k = e.key.toLowerCase();
    if (k === "v") { e.preventDefault(); valAction("approve"); }
    else if (k === "d") { e.preventDefault(); valAction("draft"); }
    else if (k === "x") { e.preventDefault(); valAction("drop"); }
    else if (k === "s") { e.preventDefault(); valAction("skip"); }
  });

  document.addEventListener("leadradar:view", (e) => {
    const v = e.detail?.view || "";
    if (v === "prospection" || v.startsWith("px-")) activate(v);
    else if (st.active) deactivate();
  });

  // Pastille de la barre latérale dès l'ouverture de l'appli, même sans ouvrir la page.
  refreshStatus();
})();
