/* Onglets « Discord / Slack » et « Accès rapides » : tout ce qui se modifie dans ces deux pages.
   - les mots-clés Slack et les modèles de messages (affichage, enregistrement, retour à l'origine) ;
   - une fenêtre « Modifier » pour chaque liste de liens et pour les recherches Discord.
   app.js continue d'afficher les listes et leurs cases à cocher ; il est prévenu par l'événement
   « leadradar:channels-changed » quand quelque chose a changé. */
(() => {
  "use strict";

  const modal = document.getElementById("chan-modal");
  const slackBox = document.getElementById("slack-keywords-box");
  if (!modal || !slackBox) return;

  const LISTS = {
    daily_chat: { title: "Discord & Slack", kind: "link" },
    daily_reddit: { title: "Reddit", kind: "link" },
    daily_communities: { title: "Fondateurs & E-commerce", kind: "link" },
    weekly_agencies: { title: "Agences web, Marque blanche & Reprises", kind: "link" },
    setup_imap: { title: "Plateformes Freelances, Sélectives & Nearshore", kind: "link" },
    discord: { title: "Recherches rapides Discord", kind: "query" },
  };
  const WORDS = {
    link: { one: "lien", many: "liens", add: "Ajouter un lien", edit: "Modifier le lien", added: "Lien ajouté.", saved: "Lien enregistré.", gone: "Lien supprimé." },
    query: { one: "recherche", many: "recherches", add: "Ajouter une recherche", edit: "Modifier la recherche", added: "Recherche ajoutée.", saved: "Recherche enregistrée.", gone: "Recherche supprimée." },
  };
  const LANGS = [["FR", "Français (FR)"], ["EN", "Anglais (EN)"], ["ES", "Espagnol (ES)"], ["PT", "Portugais (PT)"], ["ALL", "Toutes les langues (ALL)"], ["DE", "Allemand (DE)"], ["IT", "Italien (IT)"]];
  const TPL_KINDS = ["agency", "funding"];

  const st = {
    snap: null,
    tplLang: "fr",
    listKey: null, // liste ouverte dans la fenêtre, null si fermée
    formId: null, // id de l'élément dans le formulaire, "" pour un ajout, null si on voit la liste
  };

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

  async function api(path, method = "GET", body) {
    const res = await fetch(`/api/channels${path}`, {
      method,
      headers: { "Content-Type": "application/json" },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `Erreur HTTP ${res.status}`);
    return data;
  }

  async function load() {
    st.snap = await api("");
  }

  /** Prévient app.js que ses listes ont changé : il relit et redessine la page ouverte. */
  function notify() {
    document.dispatchEvent(new CustomEvent("leadradar:channels-changed"));
  }

  function itemsOf(key) {
    if (!st.snap) return [];
    return key === "discord" ? st.snap.discord_searches || [] : (st.snap.manual_hub || {})[key] || [];
  }

  // ------------------------------------------------------------------ Champs avec enregistrement

  /** Une saisie est « en cours » quand le champ ne contient plus ce qui est enregistré. */
  function dirty(el) {
    return el.dataset.saved !== undefined && el.value.trim() !== el.dataset.saved.trim();
  }

  function fill(el, value, force) {
    if (!force && dirty(el)) return; // on ne remplace jamais une saisie non enregistrée
    el.value = value;
    el.dataset.saved = value;
  }

  // ------------------------------------------------------------------ Mots-clés Slack

  function renderSlack(force = false) {
    if (!st.snap) return;
    fill(slackBox, st.snap.slack_keywords || "", force);
    document.getElementById("chan-slack-save").classList.toggle("hidden", !dirty(slackBox));
    document.getElementById("chan-slack-reset").classList.toggle("hidden", !st.snap.channels.slack_customized);
  }

  async function saveSlack() {
    try {
      await api("/slack", "POST", { keywords: slackBox.value });
      await load();
      renderSlack(true);
      notify();
      toast("Mots-clés Slack enregistrés.", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function resetSlack() {
    if (!confirm("Revenir à la liste de mots-clés d'origine ? Tes changements seront effacés.")) return;
    try {
      await api("/slack/reset", "POST", {});
      await load();
      renderSlack(true);
      notify();
      toast("Liste de mots-clés d'origine rétablie.", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  }

  // ------------------------------------------------------------------ Modèles de messages

  function tplFields(kind) {
    return [document.getElementById(`tpl-${kind}-title`), document.getElementById(`tpl-${kind}-body`)];
  }

  function tplDirty(kind) {
    return tplFields(kind).some((el) => dirty(el));
  }

  function renderTemplates(force = false) {
    if (!st.snap) return;
    const t = (st.snap.outreach_templates || {})[st.tplLang] || {};
    const custom = ((st.snap.channels.templates_customized || {})[st.tplLang]) || {};
    for (const kind of TPL_KINDS) {
      const [title, body] = tplFields(kind);
      fill(title, t[`${kind}_title`] || "", force);
      fill(body, t[`${kind}_body`] || "", force);
      document.querySelector(`[data-chan-tpl-save="${kind}"]`).classList.toggle("hidden", !tplDirty(kind));
      document.querySelector(`[data-chan-tpl-reset="${kind}"]`).classList.toggle("hidden", !custom[kind]);
    }
    document.querySelectorAll("#outreach-lang-pills .pill").forEach((p) => p.classList.toggle("active", p.dataset.olang === st.tplLang));
  }

  async function saveTemplate(kind) {
    const [title, body] = tplFields(kind);
    try {
      await api(`/templates/${st.tplLang}/${kind}`, "POST", { title: title.value, body: body.value });
      await load();
      delete title.dataset.saved;
      delete body.dataset.saved;
      renderTemplates();
      notify();
      toast(`Modèle enregistré (${st.tplLang.toUpperCase()}).`, "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function resetTemplate(kind) {
    if (!confirm(`Revenir au modèle d'origine (${st.tplLang.toUpperCase()}) ? Ta version sera effacée.`)) return;
    const [title, body] = tplFields(kind);
    try {
      await api(`/templates/${st.tplLang}/${kind}/reset`, "POST", {});
      await load();
      delete title.dataset.saved;
      delete body.dataset.saved;
      renderTemplates();
      notify();
      toast("Modèle d'origine rétabli.", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function switchTemplateLang(lang) {
    if (lang === st.tplLang) return;
    if (TPL_KINDS.some(tplDirty) && !confirm("Un modèle a des changements non enregistrés. Changer de langue les abandonne. Continuer ?")) return;
    st.tplLang = lang;
    renderTemplates(true);
  }

  // ------------------------------------------------------------------ Fenêtre « Modifier une liste »

  function renderList() {
    const spec = LISTS[st.listKey];
    const w = WORDS[spec.kind];
    const items = itemsOf(st.listKey);
    const meta = ((st.snap.channels.lists || {})[st.listKey]) || {};
    const rows = items.map((it, i) => {
      const mark = it.origin === "custom" ? `<span class="badge chan-mark" title="Ajouté par toi">ajouté</span>`
        : it.edited ? `<span class="badge chan-mark" title="Élément d'origine que tu as retouché">retouché</span>` : "";
      const main = spec.kind === "query"
        ? `<div class="chan-row-name"><strong>${esc(it.label)}</strong>${mark}</div><code class="chan-row-sub">${esc(it.query)}</code>`
        : `<div class="chan-row-name"><strong>${esc(it.name)}</strong><span class="badge badge-lang">${esc(it.lang)}</span>${mark}</div>
           <div class="chan-row-sub muted small">${esc(it.url)}</div>
           ${it.note ? `<div class="muted small">${esc(it.note)}</div>` : ""}`;
      return `
        <div class="chan-row" data-id="${esc(it.id)}">
          <div class="chan-row-main">${main}</div>
          <div class="chan-row-tools">
            <button class="btn btn-ghost btn-sm" type="button" data-act="up" ${i === 0 ? "disabled" : ""} title="Monter">↑</button>
            <button class="btn btn-ghost btn-sm" type="button" data-act="down" ${i === items.length - 1 ? "disabled" : ""} title="Descendre">↓</button>
            <button class="btn btn-secondary btn-sm" type="button" data-act="edit">Modifier</button>
            <button class="btn btn-danger-ghost btn-sm" type="button" data-act="delete">Supprimer</button>
          </div>
        </div>`;
    }).join("");
    modal.innerHTML = `
      <div class="modal chan-modal" role="dialog" aria-modal="true" aria-label="Modifier la liste ${esc(spec.title)}">
        <div class="card-header-row">
          <h3>${esc(spec.title)}</h3>
          <button class="btn btn-ghost btn-sm" type="button" data-act="close" aria-label="Fermer">✕</button>
        </div>
        <p class="muted small chan-count">${items.length} ${items.length > 1 ? w.many : w.one}. Les changements sont enregistrés tout de suite.</p>
        <div class="chan-list">${rows || `<div class="muted small">Cette liste est vide.</div>`}</div>
        <div class="form-actions">
          <span>${meta.customized ? `<button class="btn btn-danger-ghost btn-sm" type="button" data-act="reset">Revenir à la liste d'origine</button>` : ""}</span>
          <div class="btn-row">
            <button class="btn btn-secondary btn-sm" type="button" data-act="add">+ ${w.add}</button>
            <button class="btn btn-primary btn-sm" type="button" data-act="close">Terminer</button>
          </div>
        </div>
      </div>`;
  }

  function renderForm() {
    const spec = LISTS[st.listKey];
    const w = WORDS[spec.kind];
    const current = itemsOf(st.listKey).find((it) => it.id === st.formId);
    let fields;
    if (spec.kind === "query") {
      const e = current || { label: "", query: "" };
      fields = `
        <label class="field"><span>Nom de la recherche</span>
          <input type="text" name="label" maxlength="120" value="${esc(e.label)}" placeholder="Site WordPress en panne" required /></label>
        <label class="field"><span>Texte à coller dans la recherche Discord</span>
          <textarea name="query" class="code-textarea" rows="3" maxlength="400" placeholder="in:help wordpress OR woocommerce" required>${esc(e.query)}</textarea></label>`;
    } else {
      const e = current || { name: "", url: "", lang: "FR", note: "" };
      const langs = LANGS.some(([code]) => code === e.lang) ? LANGS : [...LANGS, [e.lang, e.lang]];
      fields = `
        <label class="field"><span>Nom</span>
          <input type="text" name="name" maxlength="120" value="${esc(e.name)}" placeholder="Nom du site ou du canal" required /></label>
        <label class="field"><span>Adresse</span>
          <input type="url" name="url" maxlength="600" value="${esc(e.url)}" placeholder="https://…" required /></label>
        <label class="field"><span>Langue</span>
          <select name="lang">${langs.map(([code, label]) => `<option value="${esc(code)}"${code === e.lang ? " selected" : ""}>${esc(label)}</option>`).join("")}</select></label>
        <label class="field"><span>Note (ce qu'il faut y regarder)</span>
          <input type="text" name="note" maxlength="300" value="${esc(e.note)}" placeholder="Salon #help, trier par New…" /></label>`;
    }
    modal.innerHTML = `
      <form class="modal chan-modal" id="chan-form" novalidate>
        <div class="card-header-row">
          <h3>${current ? w.edit : w.add}</h3>
          <button class="btn btn-ghost btn-sm" type="button" data-act="form-close" aria-label="Revenir à la liste">✕</button>
        </div>
        <p class="muted small chan-count">Liste : ${esc(spec.title)}</p>
        <div class="form-grid">${fields}</div>
        <div class="form-actions">
          <span class="muted small" id="chan-form-error" role="alert"></span>
          <div class="btn-row">
            <button class="btn btn-ghost btn-sm" type="button" data-act="form-close">Annuler</button>
            <button class="btn btn-primary btn-sm" type="submit">${current ? "Enregistrer" : "Ajouter"}</button>
          </div>
        </div>
      </form>`;
    modal.querySelector("input").focus();
  }

  function renderModal() {
    if (!st.listKey) {
      modal.classList.add("hidden");
      modal.innerHTML = "";
      return;
    }
    if (st.formId === null) renderList();
    else renderForm();
    modal.classList.remove("hidden");
  }

  async function openList(key) {
    if (!LISTS[key]) return;
    try {
      await load();
    } catch (err) {
      toast(err.message, "err");
      return;
    }
    st.listKey = key;
    st.formId = null;
    renderModal();
  }

  function closeModal() {
    st.listKey = null;
    st.formId = null;
    renderModal();
  }

  /** Lance une modification de liste, puis relit et redessine ; affiche l'erreur du serveur telle quelle. */
  async function change(action, okMsg) {
    try {
      await action();
      await load();
      renderModal();
      notify();
      if (okMsg) toast(okMsg, "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function submitForm(form) {
    const body = Object.fromEntries(new FormData(form).entries());
    const errBox = form.querySelector("#chan-form-error");
    const w = WORDS[LISTS[st.listKey].kind];
    const base = `/lists/${st.listKey}/items`;
    errBox.textContent = "";
    try {
      await api(st.formId ? `${base}/${st.formId}` : base, "POST", body);
      const added = !st.formId;
      st.formId = null;
      await load();
      renderModal();
      notify();
      toast(added ? w.added : w.saved, "ok");
    } catch (err) {
      errBox.textContent = err.message; // le formulaire reste ouvert, la saisie est gardée
      errBox.classList.add("chan-error");
    }
  }

  // ------------------------------------------------------------------ Événements

  function bind() {
    document.addEventListener("click", (e) => {
      const open = e.target.closest("[data-chan-edit]");
      if (open) return openList(open.dataset.chanEdit);
      const save = e.target.closest("[data-chan-tpl-save]");
      if (save) return saveTemplate(save.dataset.chanTplSave);
      const reset = e.target.closest("[data-chan-tpl-reset]");
      if (reset) return resetTemplate(reset.dataset.chanTplReset);
      const pill = e.target.closest("#outreach-lang-pills .pill");
      if (pill) return switchTemplateLang(pill.dataset.olang);
    });

    slackBox.addEventListener("input", () => renderSlack());
    document.getElementById("chan-slack-save").addEventListener("click", saveSlack);
    document.getElementById("chan-slack-reset").addEventListener("click", resetSlack);
    for (const kind of TPL_KINDS) tplFields(kind).forEach((el) => el.addEventListener("input", () => renderTemplates()));

    modal.addEventListener("click", (e) => {
      if (e.target === modal && st.formId === null) return closeModal(); // clic à côté : ferme, sauf pendant une saisie
      const btn = e.target.closest("[data-act]");
      if (!btn || !st.listKey) return;
      const act = btn.dataset.act;
      const key = st.listKey;
      const w = WORDS[LISTS[key].kind];
      if (act === "close") return closeModal();
      if (act === "form-close") { st.formId = null; return renderModal(); }
      if (act === "add") { st.formId = ""; return renderModal(); }
      if (act === "reset") {
        if (confirm("Revenir à la liste d'origine ? Tes ajouts, retouches et suppressions sur cette liste seront effacés.")) {
          change(() => api(`/lists/${key}/reset`, "POST", {}), "Liste d'origine rétablie.");
        }
        return;
      }
      const row = btn.closest(".chan-row");
      if (!row) return;
      const id = row.dataset.id;
      const item = itemsOf(key).find((it) => it.id === id) || {};
      if (act === "edit") { st.formId = id; return renderModal(); }
      if (act === "up" || act === "down") return change(() => api(`/lists/${key}/items/${id}/move`, "POST", { direction: act }));
      if (act === "delete" && confirm(`Supprimer « ${item.name || item.label || ""} » de cette liste ?`)) {
        change(() => api(`/lists/${key}/items/${id}`, "DELETE"), w.gone);
      }
    });
    modal.addEventListener("submit", (e) => { e.preventDefault(); submitForm(e.target); });
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape" || !st.listKey) return;
      if (st.formId !== null) { st.formId = null; renderModal(); } else closeModal();
    });
  }

  async function refresh() {
    try {
      await load();
      renderSlack();
      renderTemplates();
    } catch (err) {
      toast(`Listes non chargées : ${err.message}`, "err");
    }
  }

  document.addEventListener("leadradar:view", (e) => {
    const view = e.detail && e.detail.view;
    if (view === "capture" || view === "manual") refresh();
  });

  bind();
  refresh();
})();
