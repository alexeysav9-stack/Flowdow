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
      editor.insert(button.dataset.token);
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
        button.draggable = ready;
        button.disabled = !ready;
        button.dataset.token = "{{ " + name + " }}";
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
        button.ondragstart = event => {
          event.dataTransfer.setData("text/plain", button.dataset.token);
          event.dataTransfer.effectAllowed = "copy";
          button.classList.add("is-dragging");
        };
        button.ondragend = () => {
          button.classList.remove("is-dragging");
        };
        section.append(button);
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
    if (event.key === "Enter") byId("field-list").querySelector(".field-row")?.click();
  };

  let importing = false;
  let pending;
  async function selectTable() {
    pending?.abort();
    pending = new AbortController();
    feedback();
    groups.columns.clear();
    renderFields();
    if (!source.value) return;
    try {
      const response = await fetch(source.selectedOptions[0].dataset.url, {signal: pending.signal});
      if (!response.ok) throw new Error();
      groups.columns = new Map(Object.entries(await response.json()));
      renderFields();
    } catch (error) {
      if (error.name !== "AbortError") feedback(labels.unavailable);
    }
  }
  source.onchange = () => { importing = false; search.value = ""; selectTable(); };
  selectTable();

  // Keep the open document intact when a table is uploaded in a separate tab.
  const upload = byId("import");
  upload.onclick = () => { importing = true; };
  if ("BroadcastChannel" in window) {
    const uploads = new BroadcastChannel("flowdow-table-import");
    uploads.onmessage = refreshTables;
  }
  window.addEventListener("focus", refreshTables);
  async function refreshTables() {
    if (!importing) return;
    try {
      const response = await fetch(upload.dataset.url, {redirect: "error"});
      if (!response.ok) throw new Error();
      const {tables} = await response.json();
      const current = new Set([...source.options].map(option => option.value));
      const fresh = tables.filter(table => !current.has(String(table.pk)));
      if (!fresh.length || !importing) return;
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
    const response = await fetch(target.action, {method: "POST", body: data, redirect: "error"});
    const payload = await response.json();
    if (!response.ok) {
      showError(target, payload.error || labels.failed);
      return null;
    }
    return payload;
  }

  document.querySelectorAll("[data-cancel]").forEach(button => {
    button.onclick = () => button.closest("dialog").close();
  });
  byId("add-field").onclick = () => {
    showError(byId("field-form"));
    byId("field-label").value = search.value;
    byId("new-field").showModal();
  };
  byId("field-form").onsubmit = async event => {
    event.preventDefault();
    const target = event.currentTarget;
    const data = new FormData(target);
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
    }
  };

  function openSave() {
    if (!ready || document.querySelector("dialog[open]")) return;
    showError(form);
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
      data.set("file", await editor.exportDocx(), "template.docx");
      const result = await post(form, data);
      if (result) {
        saving = false;
        dirty = false;
        editor.destroy();
        location.assign(result.next);
        return;
      }
    } catch {
      showError(form, labels.failed);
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
    if ((event.ctrlKey || event.metaKey) && event.code === "KeyS") {
      event.preventDefault();
      event.stopImmediatePropagation();
      openSave();
    }
  }
  document.addEventListener("keydown", shortcut, true);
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
    } catch {
      byId("unavailable").hidden = false;
    } finally {
      byId("loading").hidden = true;
    }
  }
  start();
})();
