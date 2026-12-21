/**
 * Flowdow Frontend JavaScript
 */
document.addEventListener("DOMContentLoaded", function () {
  // 1. Auto-dismiss informational/success alerts (keep errors/warnings visible, pause on hover/focus)
  const alerts = document.querySelectorAll(".alert-dismissible:not(.alert-danger):not(.alert-warning)");
  alerts.forEach(function (alert) {
    let timerId = null;
    const scheduleClose = function (delay) {
      if (timerId !== null) clearTimeout(timerId);
      timerId = setTimeout(function () {
        const bsAlert = bootstrap.Alert.getOrCreateInstance(alert);
        if (bsAlert) bsAlert.close();
      }, delay);
    };

    scheduleClose(6000);
    alert.addEventListener("mouseenter", function () {
      if (timerId !== null) clearTimeout(timerId);
    });
    alert.addEventListener("focusin", function () {
      if (timerId !== null) clearTimeout(timerId);
    });
    alert.addEventListener("mouseleave", function () {
      scheduleClose(3000);
    });
    alert.addEventListener("focusout", function () {
      scheduleClose(3000);
    });
  });

  // 2. Responsive sidebar offcanvas state synchronization and resize cleanup
  const sidebar = document.getElementById("sidebar");
  const sidebarToggle = document.getElementById("sidebarToggle");
  if (sidebar && sidebarToggle) {
    sidebar.addEventListener("shown.bs.offcanvas", function () {
      sidebarToggle.setAttribute("aria-expanded", "true");
    });
    sidebar.addEventListener("hidden.bs.offcanvas", function () {
      sidebarToggle.setAttribute("aria-expanded", "false");
    });

    const desktopMq = window.matchMedia("(min-width: 768px)");
    const handleViewportChange = function (event) {
      if (event.matches) {
        const instance = bootstrap.Offcanvas.getInstance(sidebar);
        if (instance) instance.hide();
        sidebarToggle.setAttribute("aria-expanded", "false");
      }
    };
    desktopMq.addEventListener("change", handleViewportChange);
  }

  // 3. Unified accessible modal focus management & trigger restoration (UX-10)
  const modalReturnMap = new WeakMap();
  const POST_CONFIRM_FOCUS_KEY = "flowdow_confirm_return_v1";
  let lastModalityWasKeyboard = false;

  document.addEventListener(
    "keydown",
    function () {
      lastModalityWasKeyboard = true;
    },
    true
  );
  document.addEventListener(
    "pointerdown",
    function () {
      lastModalityWasKeyboard = false;
    },
    true
  );

  function focusElementSafely(el, preferFocusVisible) {
    if (!el || typeof el.focus !== "function") return;
    if (preferFocusVisible) {
      try {
        el.focus({ preventScroll: true, focusVisible: true });
        return;
      } catch (_err) {
        // Fallback when focusVisible option is unsupported
      }
    }
    el.focus({ preventScroll: true });
  }

  function findNearestSurvivingTarget(meta) {
    if (!meta) return null;
    if (meta.confirmUrl) {
      const exact = document.querySelector(`[data-confirm-url="${CSS.escape(meta.confirmUrl)}"]`);
      if (exact && exact.offsetParent !== null && !exact.disabled) return exact;
    }
    if (meta.tableSelector) {
      const container = document.querySelector(meta.tableSelector);
      if (container) {
        const rows = Array.from(container.querySelectorAll("tbody tr"));
        if (rows.length > 0) {
          const clampedIdx = Math.min(Math.max(meta.rowIndex || 0, 0), rows.length - 1);
          for (let offset = 0; offset < rows.length; offset += 1) {
            const candidateIndices = offset === 0 ? [clampedIdx] : [clampedIdx + offset, clampedIdx - offset];
            for (const idx of candidateIndices) {
              if (idx >= 0 && idx < rows.length) {
                const actionEl = rows[idx].querySelector("button:not(:disabled), a[href]");
                if (actionEl && actionEl.offsetParent !== null) return actionEl;
              }
            }
          }
        }
        if (container.tabIndex >= 0) return container;
      }
    }
    return document.getElementById("main-content");
  }

  document.addEventListener("show.bs.modal", function (event) {
    const modalEl = event.target;
    if (!modalEl) return;
    const trigger =
      event.relatedTarget ||
      (document.activeElement && !modalEl.contains(document.activeElement)
        ? document.activeElement
        : null);
    if (trigger && trigger !== document.body && trigger !== document.documentElement) {
      const row = trigger.closest ? trigger.closest("tr") : null;
      const tbody = row ? row.closest("tbody") : null;
      const scrollRegion = trigger.closest ? trigger.closest(".fd-table-scroll") : null;
      const ariaLabel = scrollRegion ? scrollRegion.getAttribute("aria-label") : "";
      modalReturnMap.set(modalEl, {
        element: trigger,
        confirmUrl: trigger.dataset ? trigger.dataset.confirmUrl || "" : "",
        rowIndex: tbody ? Array.from(tbody.children).indexOf(row) : -1,
        tableSelector: ariaLabel
          ? `.fd-table-scroll[aria-label="${CSS.escape(ariaLabel)}"]`
          : scrollRegion
            ? ".fd-table-scroll"
            : "",
        dismissWasKeyboard: lastModalityWasKeyboard,
      });
    }
  });

  document.addEventListener("shown.bs.modal", function (event) {
    const modalEl = event.target;
    if (!modalEl) return;
    const preferred = modalEl.querySelector("[data-modal-initial-focus]");
    if (preferred && !preferred.disabled) {
      focusElementSafely(preferred, lastModalityWasKeyboard);
      return;
    }
    if (!modalEl.contains(document.activeElement) || document.activeElement === modalEl) {
      const firstFocusable = modalEl.querySelector(
        "input:not([type='hidden']):not(:disabled), select:not(:disabled), textarea:not(:disabled), button:not([data-bs-dismiss='modal']):not(:disabled), [data-bs-dismiss='modal']"
      );
      if (firstFocusable) focusElementSafely(firstFocusable, lastModalityWasKeyboard);
    }
  });

  document.addEventListener("hide.bs.modal", function (event) {
    const modalEl = event.target;
    const meta = modalEl ? modalReturnMap.get(modalEl) : null;
    if (meta) {
      meta.dismissWasKeyboard = lastModalityWasKeyboard;
    }
    if (modalEl && document.activeElement && modalEl.contains(document.activeElement)) {
      document.activeElement.blur();
    }
  });

  document.addEventListener("hidden.bs.modal", function (event) {
    const modalEl = event.target;
    if (!modalEl) return;
    const meta = modalReturnMap.get(modalEl);
    modalReturnMap.delete(modalEl);
    if (!meta) return;
    let target = meta.element;
    if (!target || !target.isConnected || target.disabled || target.offsetParent === null) {
      target = findNearestSurvivingTarget(meta);
    }
    focusElementSafely(target, Boolean(meta.dismissWasKeyboard));
  });

  // Keep Tab / Shift+Tab cleanly trapped inside open modals even when at end of <body>
  document.addEventListener("keydown", function (event) {
    if (event.key !== "Tab") return;
    const openModal = document.querySelector(".modal.show");
    if (!openModal) return;
    const candidates = Array.from(
      openModal.querySelectorAll(
        "a[href], button:not(:disabled), input:not([type='hidden']):not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex='-1'])"
      )
    ).filter(function (el) {
      return el.offsetParent !== null && getComputedStyle(el).visibility !== "hidden";
    });
    if (!candidates.length) return;
    const first = candidates[0];
    const last = candidates[candidates.length - 1];
    const active = document.activeElement;
    if (event.shiftKey) {
      if (active === first || active === openModal || !openModal.contains(active)) {
        event.preventDefault();
        focusElementSafely(last, true);
      }
    } else if (active === last || !openModal.contains(active)) {
      event.preventDefault();
      focusElementSafely(first, true);
    }
  });

  // Restore focus after reload if a modal confirmation action caused page reload
  try {
    const rawConfirmReturn = sessionStorage.getItem(POST_CONFIRM_FOCUS_KEY);
    if (rawConfirmReturn) {
      sessionStorage.removeItem(POST_CONFIRM_FOCUS_KEY);
      const savedReturn = JSON.parse(rawConfirmReturn);
      if (
        savedReturn &&
        savedReturn.path === window.location.pathname &&
        Date.now() - Number(savedReturn.ts || 0) < 15000
      ) {
        const surviving = findNearestSurvivingTarget(savedReturn);
        focusElementSafely(surviving, Boolean(savedReturn.wasKeyboard));
      }
    }
  } catch (_err) {
    // Ignore storage unavailability
  }

  // 4. Shared dynamic confirmation modal outside tables (replaces per-row duplicated modals)
  const confirmModalEl = document.getElementById("sharedConfirmModal");
  if (confirmModalEl) {
    const confirmForm = document.getElementById("sharedConfirmModalForm");
    const confirmNext = document.getElementById("sharedConfirmModalNext");
    const confirmTitle = document.getElementById("sharedConfirmModalTitleText");
    const confirmMsg = document.getElementById("sharedConfirmModalMessage");
    const confirmDetail = document.getElementById("sharedConfirmModalDetail");
    const confirmSubmitBtn = document.getElementById("sharedConfirmModalSubmitBtn");
    const confirmIcon = document.getElementById("sharedConfirmModalIcon");

    document.addEventListener("click", function (event) {
      const trigger = event.target.closest("[data-confirm-url]");
      if (!trigger) return;

      const url = trigger.dataset.confirmUrl || "";
      const title = trigger.dataset.confirmTitle || confirmModalEl.dataset.defaultTitle || "";
      const message = trigger.dataset.confirmMessage || "";
      const detail = trigger.dataset.confirmDetail || "";
      const btnLabel = trigger.dataset.confirmBtnLabel || confirmModalEl.dataset.defaultBtn || "";
      const variant = trigger.dataset.confirmVariant || "danger";
      const nextUrl = trigger.dataset.confirmNext || "";

      if (confirmForm) confirmForm.action = url;
      if (confirmNext) confirmNext.value = nextUrl;
      if (confirmTitle) confirmTitle.textContent = title;
      if (confirmMsg) confirmMsg.textContent = message;

      if (confirmDetail) {
        if (detail) {
          confirmDetail.textContent = detail;
          confirmDetail.classList.remove("d-none");
        } else {
          confirmDetail.textContent = "";
          confirmDetail.classList.add("d-none");
        }
      }

      if (confirmSubmitBtn) {
        confirmSubmitBtn.textContent = btnLabel;
        confirmSubmitBtn.className = "btn btn-sm btn-" + variant;
      }

      if (confirmIcon) {
        confirmIcon.className =
          variant === "success"
            ? "bi bi-check-circle-fill text-success"
            : variant === "primary"
              ? "bi bi-question-circle-fill text-primary"
              : "bi bi-exclamation-triangle-fill text-danger";
      }

      const bsModal = bootstrap.Modal.getOrCreateInstance(confirmModalEl);
      bsModal.show(trigger);
    });

    if (confirmForm) {
      confirmForm.addEventListener("submit", function () {
        const meta = modalReturnMap.get(confirmModalEl);
        if (!meta) return;
        try {
          sessionStorage.setItem(
            POST_CONFIRM_FOCUS_KEY,
            JSON.stringify({
              path: window.location.pathname,
              confirmUrl: meta.confirmUrl || confirmForm.getAttribute("action") || "",
              rowIndex: meta.rowIndex,
              tableSelector: meta.tableSelector,
              wasKeyboard: lastModalityWasKeyboard,
              ts: Date.now(),
            })
          );
        } catch (_err) {
          // Ignore storage unavailability
        }
      });
    }
  }

  // 5. Shared audit JSON details modal outside tables
  const auditModalEl = document.getElementById("auditDetailsModal");
  if (auditModalEl) {
    const auditTitle = document.getElementById("auditDetailsModalLabel");
    const auditMeta = document.getElementById("auditDetailsModalMeta");
    const auditPre = document.getElementById("auditDetailsModalPre");

    document.addEventListener("click", function (event) {
      const trigger = event.target.closest("[data-audit-json]");
      if (!trigger) return;

      if (auditTitle) auditTitle.textContent = trigger.dataset.auditTitle || "";
      if (auditMeta) auditMeta.textContent = trigger.dataset.auditMeta || "";
      if (auditPre) auditPre.textContent = trigger.dataset.auditJson || "";

      bootstrap.Modal.getOrCreateInstance(auditModalEl).show(trigger);
    });
  }

  // 6. Drag & drop + file metadata preview for .fd-dropzone controls
  function formatFileSize(bytes) {
    if (!Number.isFinite(bytes) || bytes <= 0) return "";
    if (bytes < 1024) return bytes + " B";
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
    return (bytes / (1024 * 1024)).toFixed(2) + " MB";
  }

  document.querySelectorAll(".fd-dropzone").forEach(function (zone) {
    const input = zone.querySelector('input[type="file"]');
    const metaEl = zone.querySelector(".fd-dropzone-meta");
    if (!input || !metaEl) return;
    zone.classList.add("is-interactive");

    const updateMeta = function () {
      if (!metaEl) return;
      const file = input.files && input.files[0];
      if (!file) {
        metaEl.textContent = "";
        metaEl.classList.add("d-none");
        return;
      }
      const sizeText = formatFileSize(file.size);
      metaEl.textContent = sizeText ? file.name + " (" + sizeText + ")" : file.name;
      metaEl.classList.remove("d-none");
    };

    input.addEventListener("change", updateMeta);

    ["dragenter", "dragover"].forEach(function (evtName) {
      zone.addEventListener(evtName, function (event) {
        event.preventDefault();
        zone.classList.add("is-dragover");
      });
    });

    ["dragleave", "drop"].forEach(function (evtName) {
      zone.addEventListener(evtName, function (event) {
        event.preventDefault();
        zone.classList.remove("is-dragover");
      });
    });

    zone.addEventListener("drop", function (event) {
      const files = event.dataTransfer && event.dataTransfer.files;
      if (!files || !files.length) return;
      try {
        const dt = new DataTransfer();
        dt.items.add(files[0]);
        input.files = dt.files;
        input.dispatchEvent(new Event("change", { bubbles: true }));
      } catch (_err) {
        // Fallback silently if browser blocks programmatic FileList assignment
      }
    });
  });

  // 7. Copy-to-clipboard triggers for tokens & snippets
  document.addEventListener("click", function (event) {
    const copyBtn = event.target.closest("[data-copy-text]");
    if (!copyBtn || !navigator.clipboard) return;
    const text = copyBtn.dataset.copyText || "";
    if (!text) return;
    navigator.clipboard.writeText(text).then(function () {
      const doneLabel = copyBtn.dataset.copyDoneLabel || "OK";
      const origTitle = copyBtn.getAttribute("title") || "";
      copyBtn.classList.add("btn-success", "text-white");
      copyBtn.setAttribute("title", doneLabel);
      setTimeout(function () {
        copyBtn.classList.remove("btn-success", "text-white");
        if (origTitle) copyBtn.setAttribute("title", origTitle);
      }, 1500);
    });
  });

  // 8. Auto-open modals that need immediate user attention (e.g. validation failure after PRG)
  document.querySelectorAll('.modal[data-auto-open="true"]').forEach(function (modalEl) {
    bootstrap.Modal.getOrCreateInstance(modalEl).show();
  });

  // 9. Live date format preview on organization settings
  const datePreviewHelp = document.querySelector("[data-date-preview-for]");
  if (datePreviewHelp) {
    const formatInput = document.getElementById(datePreviewHelp.dataset.datePreviewFor || "");
    const previewVal = document.getElementById("dateFormatPreviewValue");
    const year = datePreviewHelp.dataset.year || "2026";
    const month = datePreviewHelp.dataset.month || "12";
    const day = datePreviewHelp.dataset.day || "11";
    const formatExamples = {
      "DD.MM.YYYY": day + "." + month + "." + year,
      "d.m.Y": day + "." + month + "." + year,
      "YYYY-MM-DD": year + "-" + month + "-" + day,
      "Y-m-d": year + "-" + month + "-" + day,
      "DD/MM/YYYY": day + "/" + month + "/" + year,
      "d/m/Y": day + "/" + month + "/" + year,
      "MM/DD/YYYY": month + "/" + day + "/" + year,
      "m/d/Y": month + "/" + day + "/" + year,
    };
    if (formatInput && previewVal) {
      const updateDatePreview = function () {
        const cleaned = formatInput.value.trim();
        previewVal.textContent = formatExamples[cleaned] || formatExamples["DD.MM.YYYY"];
      };
      formatInput.addEventListener("input", updateDatePreview);
      updateDatePreview();
    }
  }

  // 10. Live role capability hint on user creation / edit forms
  const roleHelp = document.getElementById("roleCapabilitiesSummary");
  const roleSelect = document.getElementById("id_role");
  if (roleHelp && roleSelect) {
    const syncRoleHint = function () {
      const val = String(roleSelect.value || "").toLowerCase();
      const key = "cap" + val.charAt(0).toUpperCase() + val.slice(1);
      roleHelp.textContent = roleHelp.dataset[key] || "";
    };
    roleSelect.addEventListener("change", syncRoleHint);
    syncRoleHint();
  }

  // 11. Accessible form error summary autofocus and smooth jump to field (UX-17)
  const autoFocusSummary = document.querySelector('.fd-error-summary[data-autofocus-error="true"]');
  if (autoFocusSummary && !document.querySelector('.modal[data-auto-open="true"]')) {
    focusElementSafely(autoFocusSummary, true);
  }
  document.addEventListener("click", function (event) {
    const errLink = event.target.closest(".fd-error-summary [data-focus-target]");
    if (!errLink) return;
    const targetId = errLink.getAttribute("data-focus-target");
    const targetEl = targetId ? document.getElementById(targetId) : null;
    if (!targetEl) return;
    event.preventDefault();
    if (typeof targetEl.scrollIntoView === "function") {
      targetEl.scrollIntoView({ block: "center", behavior: "auto" });
    }
    focusElementSafely(targetEl, true);
  });
});
