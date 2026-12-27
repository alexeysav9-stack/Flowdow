(() => {
  "use strict";
  const byId = id => document.getElementById(id);
  const labels = byId("labels").dataset;
  const panel = byId("fields");
  const source = byId("source");
  const search = byId("search");
  const small = matchMedia("(max-width: 980px)");
  const saveDialog = byId("save-dialog");
  const saveButton = byId("save");
  const form = byId("save-form");
  const groups = {
    custom: new Map(),
    columns: new Map(),
    existing: new Map(JSON.parse(byId("template-fields").textContent).map(key => [key, key])),
    system: new Map(Object.entries(JSON.parse(byId("system-fields").textContent))),
  };
  for (const name of groups.existing.keys()) {
    if (groups.system.has(name)) groups.existing.set(name, groups.system.get(name));
  }
  let ready = false;
  let dirty = false;
  let saving = false;
  let editor;

  function toggle(open) {
    panel.hidden = !open;
    byId("toggle-fields").setAttribute("aria-expanded", String(open));
    editor?.resize();
  }
  byId("toggle-fields").onclick = () => toggle(panel.hidden);
  small.addEventListener("change", () => toggle(!small.matches));
  toggle(!small.matches);

  function feedback(text = "") {
    byId("feedback").textContent = text;
    byId("feedback").hidden = !text;
  }

  function insert(button) {
    if (!ready) return;
    try {
      if (!editor.insert(button.dataset.token)) {
        feedback(labels.insertError);
        return;
      }
      dirty = true;
      byId("announcer").textContent = labels.inserted + " " + button.dataset.token;
      feedback();
      if (small.matches) toggle(false);
    } catch {
      feedback(labels.insertError);
    }
  }

  function renderFields() {
    const query = search.value.trim().toLocaleLowerCase();
    const seen = new Set();
    let total = 0;
    for (const [group, entries] of Object.entries(groups)) {
      const section = byId(group);
      const heading = section.querySelector("h3");
      section.replaceChildren(heading);
      let count = 0;
      for (const [name, label] of entries) {
        if (seen.has(name)) continue;
        seen.add(name);
        if (!(label + " " + name).toLocaleLowerCase().includes(query)) continue;
        const button = document.createElement("button");
        button.className = "field-row";
        button.type = "button";
        button.disabled = !ready;
        button.dataset.token = "{{ " + name + " }}";
        const row = document.createElement("div");
        row.className = "field-drag";
        row.draggable = ready;
        row.ondragstart = event => {
          event.dataTransfer.setData("text/plain", button.dataset.token);
          event.dataTransfer.effectAllowed = "copy";
          button.classList.add("is-dragging");
        };
        row.ondragend = () => {
          button.classList.remove("is-dragging");
        };
        const title = document.createElement("span");
        title.textContent = label;
        if (label !== name) {
          const code = document.createElement("code");
          code.textContent = button.dataset.token;
          title.append(code);
        }
        const grip = document.createElement("i");
        grip.className = "bi bi-grip-vertical";
        const plus = document.createElement("i");
        plus.className = "bi bi-plus";
        button.append(grip, title, plus);
        button.onclick = () => insert(button);
        row.append(button);
        section.append(row);
        ++count;
      }
      section.hidden = count === 0;
      heading.dataset.count = count;
      total += count;
    }
    byId("empty").hidden = total > 0;
  }
  search.oninput = renderFields;
  search.onkeydown = event => {
    if (event.key === "Enter") {
      event.preventDefault();
      byId("field-list").querySelector(".field-row:not(:disabled)")?.click();
    }
  };

  let importing = false;
  let pending;
  async function parseJsonResponse(response) {
    if (response.type === "opaqueredirect" || response.status === 401) {
      return {ok: false, error: labels.sessionExpired};
    }
    if (response.status === 403) {
      return {ok: false, error: labels.csrfError};
    }
    if (response.status === 413) {
      return {ok: false, error: labels.tooLarge};
    }
    const contentType = response.headers.get("content-type") || "";
    if (!contentType.includes("application/json")) {
      return {ok: false, error: labels.failed};
    }
    const payload = await response.json();
    if (!response.ok) {
      return {ok: false, error: payload.error || labels.failed};
    }
    return {ok: true, payload};
  }

  async function selectTable() {
    pending?.abort();
    pending = new AbortController();
    feedback();
    groups.columns.clear();
    renderFields();
    if (!source.value) return;
    try {
      const response = await fetch(source.selectedOptions[0].dataset.url, {
        signal: pending.signal,
        redirect: "error",
        cache: "no-store",
      });
      const result = await parseJsonResponse(response);
      if (!result.ok) {
        feedback(result.error === labels.failed ? labels.unavailable : result.error);
        return;
      }
      groups.columns = new Map(Object.entries(result.payload));
      renderFields();
    } catch (error) {
      if (error.name !== "AbortError") feedback(labels.unavailable);
    }
  }
  source.onchange = () => { importing = false; search.value = ""; selectTable(); };
  selectTable();

  // Keep the open document intact when a table is uploaded in a separate tab.
  const upload = byId("import");
  let importStartedAt = 0;
  upload.onclick = () => { importing = true; importStartedAt = Date.now(); };
  if ("BroadcastChannel" in window) {
    const uploads = new BroadcastChannel("flowdow-table-import");
    uploads.onmessage = () => refreshTables(true);
  }
  window.addEventListener("focus", () => refreshTables(false));
  async function refreshTables(fromBroadcast) {
    if (!importing) return;
    if (!fromBroadcast && Date.now() - importStartedAt > 10 * 60 * 1000) {
      importing = false;
      return;
    }
    try {
      const response = await fetch(upload.dataset.url, {redirect: "error", cache: "no-store"});
      const parsed = await parseJsonResponse(response);
      if (!parsed.ok) {
        feedback(parsed.error === labels.failed ? labels.unavailable : parsed.error);
        return;
      }
      const {tables} = parsed.payload;
      const current = new Set([...source.options].map(option => option.value));
      const fresh = tables.filter(table => !current.has(String(table.pk)));
      if (!fresh.length || !importing) return;
      if (!fromBroadcast && fresh.length > 1) return;
      importing = false;
      for (const table of fresh) {
        const option = new Option(table.name, table.pk);
        option.dataset.url = table.url;
        source.add(option, source.options.length - 1);
      }
      source.value = fresh[0].pk;
      source.onchange();
    } catch {
      feedback(labels.unavailable);
    }
  }

  function showError(target, message = "") {
    const error = target.querySelector('[role="alert"]');
    error.textContent = message;
    error.hidden = !message;
  }

  async function post(target, data) {
    let response;
    try {
      response = await fetch(target.action, {method: "POST", body: data, redirect: "error"});
    } catch {
      showError(target, labels.failedOrSession);
      return null;
    }
    const parsed = await parseJsonResponse(response);
    if (!parsed.ok) {
      showError(target, parsed.error);
      return null;
    }
    return parsed.payload;
  }

  document.querySelectorAll("[data-cancel]").forEach(button => {
    button.onclick = () => button.closest("dialog").close();
  });
  let addingField = false;
  byId("add-field").onclick = () => {
    showError(byId("field-form"));
    byId("field-label").value = search.value.slice(0, 150);
    byId("new-field").showModal();
  };
  byId("field-form").onsubmit = async event => {
    event.preventDefault();
    if (addingField) return;
    const target = event.currentTarget;
    const data = new FormData(target);
    addingField = true;
    for (const control of target.elements) control.disabled = true;
    try {
      const payload = await post(target, data);
      if (!payload) return;
      const {name} = payload;
      const duplicate = Object.values(groups).some(group => group.has(name));
      if (!duplicate) groups.custom.set(name, data.get("label").trim());
      byId("new-field").close();
      search.value = duplicate ? name : "";
      feedback(duplicate ? labels.duplicate : "");
      renderFields();
      const button = [...panel.querySelectorAll(".field-row")].find(b => b.dataset.token === "{{ " + name + " }}");
      button?.focus();
    } catch {
      showError(target, labels.failed);
    } finally {
      addingField = false;
      for (const control of target.elements) control.disabled = false;
    }
  };

  function syncNameLimit() {
    const nameInput = byId("name");
    const docTypeSelect = byId("doc-type");
    const createsType = !docTypeSelect || !docTypeSelect.value;
    nameInput.maxLength = createsType ? 120 : 200;
    const hint = byId("name-limit-hint");
    if (hint) hint.hidden = !(createsType && nameInput.value.length > 120);
  }
  byId("doc-type")?.addEventListener("change", syncNameLimit);
  byId("name").addEventListener("input", syncNameLimit);
  syncNameLimit();

  function openSave() {
    if (!ready || document.querySelector("dialog[open]")) return;
    showError(form);
    syncNameLimit();
    saveDialog.showModal();
    byId("name").select();
  }

  saveButton.onclick = openSave;
  saveDialog.oncancel = event => { if (saving) event.preventDefault(); };
  form.onsubmit = async event => {
    event.preventDefault();
    if (saving || !ready) return;
    saving = true;
    showError(form);
    const data = new FormData(form);
    data.set("status", byId("draft").checked ? "draft" : "active");
    for (const control of form.elements) control.disabled = true;
    byId("confirm-save").textContent = labels.saving;
    try {
      const file = await editor.exportDocx();
      data.set("file", file, "template.docx");
      const result = await post(form, data);
      if (result) {
        saving = false;
        dirty = false;
        location.assign(result.next);
        return;
      }
    } catch (error) {
      const msg = error?.code === "export" || error?.code === "export_timeout"
        ? labels.exportFailed
        : labels.failed;
      showError(form, msg);
    }
    saving = false;
    for (const control of form.elements) control.disabled = false;
    byId("confirm-save").textContent = labels.save;
  };
  window.addEventListener("beforeunload", event => {
    if (dirty || saving) {
      event.preventDefault();
      event.returnValue = true;
    }
  });
  function shortcut(event) {
    if ((event.ctrlKey || event.metaKey) && !event.shiftKey && !event.altKey && event.code === "KeyS") {
      event.preventDefault();
      event.stopImmediatePropagation();
      openSave();
    }
  }
  document.addEventListener("keydown", shortcut, true);
  function showUnavailable(error) {
    const title = byId("unavailable-title");
    const detail = byId("unavailable-detail");
    const code = error?.code;
    if (code === "missing") {
      title.textContent = labels.missingTitle;
      detail.textContent = labels.missingDetail;
    } else if (code === "load" || code === "auth") {
      title.textContent = labels.loadTitle;
      detail.textContent = labels.loadDetail;
    }
    byId("unavailable").hidden = false;
  }
  async function start() {
    const canvas = byId("canvas");
    try {
      editor = await window.openTemplateEditor({
        url: canvas.dataset.document,
        onEdit: () => { dirty = true; },
        onSave: openSave,
        shortcut,
      });
      ready = true;
      saveButton.disabled = false;
      renderFields();
      byId("loading").hidden = true;
      editor.focus();
    } catch (error) {
      byId("loading").hidden = true;
      showUnavailable(error);
    }
  }
  start();
})();
