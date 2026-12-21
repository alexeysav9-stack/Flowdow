// Adapter for the pinned, same-origin offline build of ONLYOFFICE Docs.
// All format conversion runs inside its iframe. No public document or callback URLs.
(() => {
  "use strict";
  const mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";

  function exportDocx(instance, frame) {
    const common = frame.AscCommon;
    const original = common.DownloadFileFromBytes;
    // In this build downloadAs delivers bytes through this sink instead of onDownloadAs.
    // Capture a single export directly, without accepting postMessage file uploads.
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => finish(), 60000);
      function finish(file) {
        clearTimeout(timer);
        common.DownloadFileFromBytes = original;
        if (file?.size) resolve(file);
        else reject(new Error("DOCX export failed"));
      }
      common.DownloadFileFromBytes = (bytes, name) => {
        if (!name?.toLowerCase().endsWith(".docx")) return finish();
        finish(new Blob([bytes], {type: mime}));
      };
      try {
        instance.downloadAs("docx");
      } catch {
        finish();
      }
    });
  }

  function connect(instance, options) {
    const frame = document.querySelector("#canvas iframe").contentWindow;
    const api = frame.Asc.editor || frame.editor;
    const doc = frame.document;
    doc.addEventListener("keydown", options.shortcut, true);
    // The native drop handler tracks the caret and inserts our text/plain token.
    api.asc_registerCallback("asc_onDocumentCanSaveChanged", changed => {
      if (changed) options.onEdit();
    });
    api.asc_setSpellCheck(false);
    const save = api.asc_Save.bind(api);
    api.asc_Save = (auto, ...args) => {
      if (auto) return save(auto, ...args);
      options.onSave();
      return true;
    };
    return {
      insert(text) {
        frame.focus();
        api.asc_enableKeyEvents(true);
        api.pluginMethod_InputText(text);
      },
      resize: () => frame.dispatchEvent(new frame.Event("resize")),
      exportDocx: () => exportDocx(instance, frame),
      destroy: () => instance.destroyEditor(),
    };
  }

  window.openTemplateEditor = async options => {
    if (!window.DocsAPI) throw new Error("Missing ONLYOFFICE assets");
    const response = await fetch(options.url, {redirect: "error", cache: "no-store"});
    if (!response.ok) throw new Error("Cannot load template");
    const url = URL.createObjectURL(await response.blob());
    try {
      return await new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error("ONLYOFFICE timeout")), 90000);
        const instance = new DocsAPI.DocEditor("office", {
          width: "100%", height: "100%", documentType: "word", type: "desktop",
          document: {
            title: "Flowdow.docx", url, fileType: "docx", key: "flowdow-" + Date.now(),
            permissions: {edit: true, download: true, print: false, chat: false, protect: false},
          },
          editorConfig: {
            mode: "edit", lang: document.documentElement.lang,
            user: {id: "flowdow", name: "Flowdow"},
            customization: {
              autosave: false, macros: false, plugins: false, help: false,
              hideRightMenu: true, compactHeader: true, compactToolbar: false,
              features: {featuresTips: false, spellcheck: {mode: false, change: false}},
            },
          },
          events: {
            onDocumentStateChange: event => { if (event.data) options.onEdit(); },
            onError: () => { clearTimeout(timer); reject(new Error("ONLYOFFICE error")); },
            onDocumentReady: () => {
              clearTimeout(timer);
              try { resolve(connect(instance, options)); } catch (error) { reject(error); }
            },
          },
        });
      });
    } finally {
      URL.revokeObjectURL(url);
    }
  };
})();
