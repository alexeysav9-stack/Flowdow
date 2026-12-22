// Adapter for the pinned, same-origin offline build of ONLYOFFICE Docs.
// All format conversion runs inside its iframe. No public document or callback URLs.
(() => {
  "use strict";
  const mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";

  const ZIP_MAGIC = [0x50, 0x4b, 0x03, 0x04];
  let exporting = null;
  let activeErrorHandler = null;

  function isZipBlob(blob) {
    if (!blob || blob.size < 4) return Promise.resolve(false);
    return blob.slice(0, 4).arrayBuffer().then(buffer => {
      const bytes = new Uint8Array(buffer);
      return ZIP_MAGIC.every((byte, idx) => bytes[idx] === byte);
    });
  }

  function createError(code, message) {
    const error = new Error(message);
    error.code = code;
    return error;
  }

  function exportDocx(instance, frame) {
    if (exporting) return exporting;
    const common = frame.AscCommon;
    const original = common?.DownloadFileFromBytes;
    if (typeof original !== "function") {
      return Promise.reject(createError("export", "DOCX export unavailable"));
    }
    // In this build downloadAs delivers bytes through this sink instead of onDownloadAs.
    // Capture a single export directly, without accepting postMessage file uploads.
    exporting = new Promise((resolve, reject) => {
      let settled = false;
      let captured = false;
      const timer = setTimeout(() => finish(null, "export_timeout"), 60000);
      const cleanup = () => {
        clearTimeout(timer);
        common.DownloadFileFromBytes = original;
        if (activeErrorHandler === onExportError) activeErrorHandler = null;
        exporting = null;
      };
      function finish(file, errorCode = "export") {
        if (settled) return;
        settled = true;
        cleanup();
        if (file?.size) resolve(file);
        else reject(createError(errorCode, "DOCX export failed"));
      }
      function onExportError() {
        if (!captured) finish(null, "export");
      }
      activeErrorHandler = onExportError;
      common.DownloadFileFromBytes = (bytes, name) => {
        if (captured) return;
        captured = true;
        common.DownloadFileFromBytes = original;
        if (!name?.toLowerCase().endsWith(".docx")) return finish();
        const blob = new Blob([bytes], {type: mime});
        // Reject raw editor binary blobs returned when x2t is not yet loaded.
        isZipBlob(blob).then(valid => finish(valid ? blob : null, "export"), () => finish());
      };
      try {
        instance.downloadAs("docx");
      } catch {
        finish();
      }
    });
    return exporting;
  }

  function isEditable(api, frame) {
    const inputCtx = frame.AscCommon?.g_inputContext;
    if (!inputCtx) return false;
    if (typeof api.canEdit === "function" && !api.canEdit()) return false;
    if (api.isViewMode || api.isPdfEditor?.()) return false;
    return true;
  }

  function bindEditorFocus(api, frame) {
    const input = api.getFocusElement();
    // The bundled UI refocuses the textarea synchronously from its delegated
    // blur handler. In Firefox this can leave key events on the parent body
    // while the iframe still reports the textarea as focused.
    if (frame.AscCommon.AscBrowser.isMozilla) {
      frame.addEventListener("blur", event => {
        if (event.target === input && !event.relatedTarget) event.stopPropagation();
      }, true);
      // On startup and canvas clicks the SDK focuses its container, then
      // waits for a timer in Firefox. Route keys before the next input event.
      api.HtmlElement.addEventListener("focus", () => {
        if (api.asc_IsFocus()) input.focus({preventScroll: true});
      });
    }

    function focus() {
      // Chromium can keep the textarea active inside an unfocused iframe.
      if (document.activeElement !== frame.frameElement) frame.focus();
      api.asc_enableKeyEvents(true);
      input.focus({preventScroll: true});
    }

    // Let the native drop handler position the caret and paste the token first.
    api.HtmlElement.addEventListener("drop", event => {
      if (event.defaultPrevented && event.dataTransfer.types.includes("text/plain")) focus();
    });
    return focus;
  }

  function connect(instance, options) {
    const frameEl = document.querySelector("#canvas iframe");
    if (!frameEl?.contentWindow) throw createError("engine", "Missing editor frame");
    const frame = frameEl.contentWindow;
    const api = frame.Asc?.editor || frame.editor;
    if (!api) throw createError("engine", "Missing editor API");
    const doc = frame.document;
    doc.addEventListener("keydown", options.shortcut, true);
    // Track document dirtiness from both SDK callback and DocEditor event.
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
    const restoreFocus = bindEditorFocus(api, frame);
    return {
      focus: restoreFocus,
      insert(text) {
        if (!isEditable(api, frame)) return false;
        restoreFocus();
        if (!isEditable(api, frame)) return false;
        api.pluginMethod_InputText(text);
        return true;
      },
      resize: () => frame.dispatchEvent(new frame.Event("resize")),
      exportDocx: () => exportDocx(instance, frame),
      destroy: () => instance.destroyEditor(),
    };
  }

  window.openTemplateEditor = async options => {
    if (!window.DocsAPI) throw createError("assets", "Missing ONLYOFFICE assets");
    let response;
    try {
      response = await fetch(options.url, {redirect: "error", cache: "no-store"});
    } catch {
      throw createError("load", "Cannot load template");
    }
    if (response.status === 401 || response.status === 403 || response.type === "opaqueredirect") {
      throw createError("auth", "Authentication required");
    }
    if (response.status === 404) {
      throw createError("missing", "Template file not found");
    }
    if (!response.ok) throw createError("load", "Cannot load template");
    return openDocument(await response.blob(), options);
  };

  window.openTrialViewer = file => openDocument(file, {readOnly: true});

  async function openDocument(file, options) {
    if (!window.DocsAPI) throw createError("assets", "Missing ONLYOFFICE assets");
    const url = URL.createObjectURL(file);
    let instance;
    try {
      return await new Promise((resolve, reject) => {
        let settled = false;
        const fail = (code, message) => {
          if (settled) return;
          settled = true;
          clearTimeout(timer);
          try {
            instance?.destroyEditor?.();
          } catch {
            // Ignore teardown errors on failed startup.
          }
          reject(createError(code, message));
        };
        const timer = setTimeout(() => fail("timeout", "ONLYOFFICE timeout"), 90000);
        instance = new DocsAPI.DocEditor("office", {
          width: "100%", height: "100%", documentType: "word", type: "desktop",
          document: {
            title: "Flowdow.docx", url, fileType: "docx", key: "flowdow-" + Date.now(),
            permissions: {edit: !options.readOnly, download: true, print: false, chat: false, protect: false},
          },
          editorConfig: {
            mode: options.readOnly ? "view" : "edit", lang: document.documentElement.lang,
            user: {id: "flowdow", name: "Flowdow"},
            customization: {
              autosave: false, macros: false, plugins: false, help: false,
              about: false, comments: false,
              feedback: {visible: false},
              logo: {visible: false},
              hideRightMenu: true, compactHeader: true, compactToolbar: false,
              layout: {
                header: {save: false, users: false},
                toolbar: {save: false, file: {save: false}},
              },
              features: {featuresTips: false, spellcheck: {mode: false, change: false}},
            },
          },
          events: {
            onDocumentStateChange: event => { if (event.data && !options.readOnly) options.onEdit(); },
            onError: () => {
              if (!settled) fail("engine", "ONLYOFFICE error");
              else if (activeErrorHandler) activeErrorHandler();
            },
            onDocumentReady: () => {
              if (settled) return;
              settled = true;
              clearTimeout(timer);
              try {
                resolve(options.readOnly
                  ? {destroy: () => instance.destroyEditor()}
                  : connect(instance, options));
              } catch (error) {
                try {
                  instance?.destroyEditor?.();
                } catch {
                  // Ignore teardown errors.
                }
                reject(error);
              }
            },
          },
        });
      });
    } finally {
      URL.revokeObjectURL(url);
    }
  }
})();
