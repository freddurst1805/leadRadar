/* Annuaire & Canaux : affichage et édition de la liste (ajout, modification, ordre, groupes).
   La page d'origine garde son tableau « Performance des sources » ; ce fichier gère tout le reste. */
(() => {
  "use strict";

  const view = document.getElementById("view-directory");
  if (!view) return;

  const LANG_ORDER = ["FR", "EN", "ES", "PT", "DE", "IT"];
  const LANG_NAMES = { FR: "Français", EN: "Anglais", ES: "Espagnol", PT: "Portugais", DE: "Allemand", IT: "Italien" };

  const st = {
    entries: [],
    removedDefaults: 0,
    customized: false,
    lang: "",
    q: "",
    editing: false,
    renaming: null, // nom du groupe en cours de renommage
    formId: null, // id du lien dans le formulaire, "" pour un ajout, null si fermé
  };

  const $ = (sel) => view.querySelector(sel);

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
    const res = await fetch(`/api/directory${path}`, {
      method,
      headers: { "Content-Type": "application/json" },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `Erreur HTTP ${res.status}`);
    return data;
  }

  async function load() {
    const data = await api("");
    st.entries = data.communities || [];
    st.removedDefaults = data.removed_defaults || 0;
    st.customized = !!data.customized;
    render();
  }

  /** Lance une modification puis recharge la liste ; affiche l'erreur du serveur telle quelle. */
  async function change(action, okMsg) {
    try {
      await action();
      await load();
      if (okMsg) toast(okMsg, "ok");
      return true;
    } catch (err) {
      toast(err.message, "err");
      return false;
    }
  }

  // ------------------------------------------------------------------ Affichage

  function visibleEntries() {
    const q = st.q.toLowerCase();
    return st.entries.filter((e) =>
      (!st.lang || e.lang === st.lang) &&
      (!q || `${e.name} ${e.url} ${e.group} ${e.mode} ${e.tip}`.toLowerCase().includes(q))
    );
  }

  function renderPills() {
    const present = [...new Set(st.entries.map((e) => e.lang))];
    const langs = [...LANG_ORDER.filter((l) => present.includes(l)), ...present.filter((l) => !LANG_ORDER.includes(l)).sort()];
    if (st.lang && !langs.includes(st.lang)) st.lang = "";
    const pills = document.getElementById("dir-lang-pills");
    pills.innerHTML = [`<button class="pill${st.lang ? "" : " active"}" data-dlang="">Toutes</button>`]
      .concat(langs.map((l) => `<button class="pill${st.lang === l ? " active" : ""}" data-dlang="${esc(l)}">${esc(l)}</button>`))
      .join("");
  }

  function renderToolbar() {
    const extras = st.editing
      ? `${st.removedDefaults ? `<button class="btn btn-ghost btn-sm" data-act="restore" title="Fait revenir les liens d'origine que tu as supprimés">Rétablir ${st.removedDefaults} lien${st.removedDefaults > 1 ? "s" : ""} supprimé${st.removedDefaults > 1 ? "s" : ""}</button>` : ""}
         ${st.customized ? `<button class="btn btn-danger-ghost btn-sm" data-act="reset" title="Efface tes ajouts, tes retouches, tes suppressions et ton ordre">Revenir à l'annuaire d'origine</button>` : ""}`
      : "";
    $("#dir-toolbar").innerHTML = `
      <input type="search" id="dir-q" placeholder="Chercher un nom, un groupe, un conseil…" value="${esc(st.q)}" />
      <div class="dirx-actions">
        ${extras}
        <button class="btn btn-secondary btn-sm${st.editing ? " dirx-on" : ""}" data-act="toggle-edit" title="Affiche les boutons pour modifier, déplacer et supprimer">${st.editing ? "Terminer" : "Modifier l'annuaire"}</button>
        <button class="btn btn-primary btn-sm" data-act="add">+ Ajouter un lien</button>
      </div>`;
  }

  function renderGroups() {
    const shown = visibleEntries();
    const filtered = !!(st.lang || st.q);
    const box = $("#directory-groups");
    if (!shown.length) {
      box.innerHTML = `<div class="empty-state">${st.entries.length ? "Aucun lien ne correspond à ce filtre." : "L'annuaire est vide. Ajoute ton premier lien."}</div>`;
      return;
    }
    const groups = new Map();
    for (const e of shown) {
      if (!groups.has(e.group)) groups.set(e.group, []);
      groups.get(e.group).push(e);
    }
    const allGroups = [...new Set(st.entries.map((e) => e.group))];
    const moveOff = filtered ? `disabled title="Retire le filtre pour changer l'ordre"` : "";

    box.innerHTML = [...groups.entries()].map(([name, items]) => {
      const gi = allGroups.indexOf(name);
      const head = st.renaming === name
        ? `<form class="dirx-rename" data-group="${esc(name)}">
             <input type="text" value="${esc(name)}" maxlength="80" aria-label="Nom du groupe" />
             <button class="btn btn-primary btn-sm" type="submit">Renommer</button>
             <button class="btn btn-ghost btn-sm" type="button" data-act="rename-cancel">Annuler</button>
           </form>`
        : `<h3>${esc(name)} <span class="dirx-count">${items.length}</span></h3>
           ${st.editing ? `<div class="dirx-tools" data-group="${esc(name)}">
             <button class="btn btn-ghost btn-sm" data-act="group-up" ${filtered || gi === 0 ? "disabled" : ""} title="Monter ce groupe">↑</button>
             <button class="btn btn-ghost btn-sm" data-act="group-down" ${filtered || gi === allGroups.length - 1 ? "disabled" : ""} title="Descendre ce groupe">↓</button>
             <button class="btn btn-ghost btn-sm" data-act="rename">Renommer</button>
             <button class="btn btn-ghost btn-sm" data-act="add-in">+ Lien ici</button>
           </div>` : ""}`;
      const cards = items.map((c, i) => {
        // Repères visibles seulement pendant la modification, pour ne pas charger la lecture de tous les jours.
        const mark = !st.editing ? ""
          : c.origin === "custom" ? `<span class="badge dirx-mark" title="Lien que tu as ajouté">ajouté</span>`
          : c.edited ? `<span class="badge dirx-mark" title="Lien d'origine que tu as retouché">retouché</span>` : "";
        const tools = st.editing ? `
          <div class="dirx-card-tools" data-id="${esc(c.id)}">
            <button class="btn btn-ghost btn-sm" data-act="up" ${i === 0 ? "disabled" : moveOff} title="Placer avant le lien précédent">←</button>
            <button class="btn btn-ghost btn-sm" data-act="down" ${i === items.length - 1 ? "disabled" : moveOff} title="Placer après le lien suivant">→</button>
            <button class="btn btn-secondary btn-sm" data-act="edit">Modifier</button>
            <button class="btn btn-danger-ghost btn-sm" data-act="delete">Supprimer</button>
          </div>` : "";
        return `
          <div class="dir-card">
            <div class="dir-card-head">
              <a class="dir-card-title" href="${esc(c.url)}" target="_blank" rel="noopener">${esc(c.name)} ↗</a>
              <span class="badge badge-lang">${esc(c.lang)}</span>
            </div>
            <div class="dirx-badges"><span class="badge">${esc(c.mode)}</span>${mark}</div>
            <div class="muted small">${esc(c.tip)}</div>
            ${tools}
          </div>`;
      }).join("");
      return `<div class="dir-group"><div class="dirx-group-head">${head}</div><div class="dir-grid">${cards}</div></div>`;
    }).join("");

    const input = box.querySelector(".dirx-rename input");
    if (input) { input.focus(); input.select(); }
  }

  function render() {
    renderPills();
    renderToolbar();
    renderGroups();
  }

  // ------------------------------------------------------------------ Formulaire d'ajout et de modification

  function openForm(entry, presetGroup = "") {
    st.formId = entry ? entry.id : "";
    const e = entry || { name: "", url: "", lang: st.lang || "FR", group: presetGroup, mode: "", tip: "" };
    const groups = [...new Set(st.entries.map((x) => x.group))];
    const modes = [...new Set(st.entries.map((x) => x.mode))].sort((a, b) => a.localeCompare(b, "fr"));
    const langs = [...new Set([...LANG_ORDER, ...st.entries.map((x) => x.lang), e.lang])];
    const modal = document.getElementById("dir-modal");
    modal.innerHTML = `
      <form class="modal dirx-modal" id="dir-form" novalidate>
        <div class="card-header-row">
          <h3>${entry ? "Modifier le lien" : "Ajouter un lien"}</h3>
          <button class="btn btn-ghost btn-sm" type="button" data-act="form-close" aria-label="Fermer">✕</button>
        </div>
        <div class="form-grid">
          <label class="field"><span>Nom</span>
            <input type="text" name="name" maxlength="120" value="${esc(e.name)}" placeholder="Start-Up Chile · Portfolio" required /></label>
          <label class="field"><span>Adresse</span>
            <input type="url" name="url" maxlength="500" value="${esc(e.url)}" placeholder="https://…" required /></label>
          <div class="field-row">
            <label class="field"><span>Langue</span>
              <select name="lang">${langs.map((l) => `<option value="${esc(l)}"${l === e.lang ? " selected" : ""}>${esc(LANG_NAMES[l] ? `${LANG_NAMES[l]} (${l})` : l)}</option>`).join("")}</select></label>
            <label class="field"><span>Groupe (existant ou nouveau)</span>
              <input type="text" name="group" maxlength="80" list="dir-groups-list" value="${esc(e.group)}" placeholder="Mes liens" autocomplete="off" />
              <datalist id="dir-groups-list">${groups.map((g) => `<option value="${esc(g)}"></option>`).join("")}</datalist></label>
          </div>
          <label class="field"><span>Façon de l'utiliser (étiquette libre)</span>
            <input type="text" name="mode" maxlength="60" list="dir-modes-list" value="${esc(e.mode)}" placeholder="Manuel, Alertes e-mail, Prospection B2B…" autocomplete="off" />
            <datalist id="dir-modes-list">${modes.map((m) => `<option value="${esc(m)}"></option>`).join("")}</datalist></label>
          <label class="field"><span>Conseil ou note</span>
            <textarea name="tip" rows="3" maxlength="400" placeholder="Ce qu'il faut y chercher, à quelle fréquence y passer…">${esc(e.tip)}</textarea></label>
        </div>
        <div class="form-actions">
          <span class="muted small" id="dir-form-error" role="alert"></span>
          <div class="btn-row">
            <button class="btn btn-ghost btn-sm" type="button" data-act="form-close">Annuler</button>
            <button class="btn btn-primary btn-sm" type="submit">${entry ? "Enregistrer" : "Ajouter"}</button>
          </div>
        </div>
      </form>`;
    modal.classList.remove("hidden");
    modal.querySelector("input[name=name]").focus();
  }

  function closeForm() {
    st.formId = null;
    const modal = document.getElementById("dir-modal");
    modal.classList.add("hidden");
    modal.innerHTML = "";
  }

  async function submitForm(form) {
    const body = Object.fromEntries(new FormData(form).entries());
    const errBox = form.querySelector("#dir-form-error");
    errBox.textContent = "";
    try {
      await api(st.formId ? `/entries/${st.formId}` : "/entries", "POST", body);
      const added = !st.formId;
      closeForm();
      await load();
      toast(added ? "Lien ajouté à l'annuaire." : "Lien enregistré.", "ok");
    } catch (err) {
      errBox.textContent = err.message; // le formulaire reste ouvert, la saisie est gardée
      errBox.classList.add("dirx-error");
    }
  }

  // ------------------------------------------------------------------ Événements

  function bind() {
    document.getElementById("dir-lang-pills").addEventListener("click", (e) => {
      const pill = e.target.closest("[data-dlang]");
      if (!pill) return;
      st.lang = pill.dataset.dlang;
      renderPills();
      renderGroups();
      const groups = $("#directory-groups");
      if (groups) groups.scrollTop = 0;
    });

    $("#dir-toolbar").addEventListener("input", (e) => {
      if (e.target.id !== "dir-q") return;
      st.q = e.target.value.trim();
      renderGroups();
      const groups = $("#directory-groups");
      if (groups) groups.scrollTop = 0;
    });

    $("#dir-toolbar").addEventListener("click", (e) => {
      const act = e.target.closest("[data-act]")?.dataset.act;
      if (act === "add") openForm(null);
      if (act === "toggle-edit") {
        st.editing = !st.editing;
        st.renaming = null;
        render();
      }
      if (act === "restore") change(() => api("/restore", "POST", {}), "Liens d'origine rétablis.");
      if (act === "reset" && window.confirm("Revenir à l'annuaire d'origine ?\n\nTes liens ajoutés, tes retouches, tes suppressions et ton ordre seront effacés.")) {
        change(() => api("/reset", "POST", {}), "Annuaire d'origine rétabli.");
      }
    });

    $("#directory-groups").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-act]");
      if (!btn) return;
      const act = btn.dataset.act;
      const group = btn.closest("[data-group]")?.dataset.group;
      const id = btn.closest("[data-id]")?.dataset.id;
      const entry = st.entries.find((x) => x.id === id);

      if (act === "rename") { st.renaming = group; renderGroups(); }
      if (act === "rename-cancel") { st.renaming = null; renderGroups(); }
      if (act === "add-in") openForm(null, group);
      if (act === "group-up" || act === "group-down") {
        change(() => api("/groups/move", "POST", { group, direction: act === "group-up" ? "up" : "down" }));
      }
      if (act === "up" || act === "down") change(() => api(`/entries/${id}/move`, "POST", { direction: act }));
      if (act === "edit" && entry) openForm(entry);
      if (act === "delete" && entry && window.confirm(`Supprimer « ${entry.name} » de l'annuaire ?`)) {
        const back = entry.origin === "default" ? " Tu peux le rétablir depuis « Modifier l'annuaire »." : "";
        change(() => api(`/entries/${id}`, "DELETE"), `Lien supprimé.${back}`);
      }
    });

    $("#directory-groups").addEventListener("submit", async (e) => {
      const form = e.target.closest(".dirx-rename");
      if (!form) return;
      e.preventDefault();
      const to = form.querySelector("input").value;
      const ok = await change(() => api("/groups/rename", "POST", { from: form.dataset.group, to }), "Groupe renommé.");
      if (ok) { st.renaming = null; renderGroups(); }
    });

    const modal = document.getElementById("dir-modal");
    modal.addEventListener("click", (e) => {
      if (e.target === modal || e.target.closest("[data-act=form-close]")) closeForm();
    });
    modal.addEventListener("submit", (e) => { e.preventDefault(); submitForm(e.target); });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && st.formId !== null) closeForm();
    });
  }

  bind();
  document.addEventListener("leadradar:view", (e) => {
    if (e.detail?.view === "directory") load().catch((err) => toast(`Annuaire indisponible : ${err.message}`, "err"));
    else if (st.formId !== null) closeForm();
  });
})();
