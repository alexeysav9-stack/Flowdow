/**
 * Keeps the current page controls, pre-flight validation, and batch summary in sync.
 * The server changes pages, applies filters, validates rows, and saves the selection.
 */
document.addEventListener("DOMContentLoaded", function () {
  const wizardForm = document.getElementById("generationWizardForm");
  if (!wizardForm) return;

  const draft = wizardForm.elements.namedItem("draft").value;
  const wizardUrl = new URL(window.location.href);
  if (wizardUrl.searchParams.get("draft") !== draft) {
    wizardUrl.searchParams.set("draft", draft);
    window.history.replaceState(window.history.state, "", wizardUrl);
  }

  const master = document.getElementById("masterCheckbox");
  const checkboxes = Array.from(wizardForm.querySelectorAll(".record-checkbox"));
  const offPageCount = Number(wizardForm.dataset.selectedOffPage);
  const mappingValid = wizardForm.dataset.mappingValid === "true";
  const preflightUrl = wizardForm.dataset.preflightUrl || "";
  const editMappingUrl = wizardForm.dataset.editMappingUrl || "";
  const selectedSummary = document.getElementById("wizardSelectedSummary");
  const emptySelection = document.getElementById("wizardEmptySelection");
  const preflightPanel = document.getElementById("wizardPreflightPanel");
  const samples = document.getElementById("wizardSamples");
  const cards = document.getElementById("wizardSampleCards");
  const launch = document.getElementById("wizardLaunch");
  const launchLabel = document.getElementById("wizardLaunchLabel");
  const launchStatus = document.getElementById("wizardLaunchStatus");
  const defaultLaunchLabel = launchLabel ? launchLabel.textContent : "";
  const submittingLaunchLabel = wizardForm.dataset.labelSubmitting || defaultLaunchLabel;
  const launchZeroLabel = wizardForm.dataset.labelLaunchZero || "Создать документы";
  const launchOneTpl = wizardForm.dataset.labelLaunchSingular || "Создать {n} документ";
  const launchFewTpl = wizardForm.dataset.labelLaunchFew || "Создать {n} документа";
  const launchManyTpl = wizardForm.dataset.labelLaunchMany || "Создать {n} документов";
  const clearSelection = document.getElementById("wizardClearSelection");

  function formatLaunchLabel(count) {
    if (count <= 0) return launchZeroLabel;
    const lang = (document.documentElement.lang || "ru").toLowerCase();
    if (!lang.startsWith("ru")) {
      const tpl = count === 1 ? launchOneTpl : launchManyTpl;
      return tpl.replace("{n}", String(count));
    }
    const mod100 = count % 100;
    const mod10 = count % 10;
    if (mod10 === 1 && mod100 !== 11) return launchOneTpl.replace("{n}", String(count));
    if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) {
      return launchFewTpl.replace("{n}", String(count));
    }
    return launchManyTpl.replace("{n}", String(count));
  }

  let preflightState = {
    validCount: preflightPanel ? Number(preflightPanel.dataset.validCount || 0) : 0,
    invalidCount: preflightPanel ? Number(preflightPanel.dataset.invalidCount || 0) : 0,
    checking: false,
  };
  let preflightTimer = null;
  let preflightController = null;

  function clearChildren(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function updateLaunchDisabledState(totalSelected) {
    const partialConfirm = document.getElementById("wizardConfirmPartial");
    const partialConfirmed = Boolean(partialConfirm && partialConfirm.checked);
    const blockedByErrors =
      preflightState.checking ||
      (preflightState.invalidCount > 0 && (preflightState.validCount === 0 || !partialConfirmed));
    launch.disabled = !mappingValid || totalSelected === 0 || blockedByErrors;
  }

  function bindPartialConfirmListener() {
    const partialConfirm = document.getElementById("wizardConfirmPartial");
    if (partialConfirm) {
      partialConfirm.addEventListener("change", function () {
        const checkedCount = checkboxes.filter((checkbox) => checkbox.checked).length;
        updateLaunchDisabledState(offPageCount + checkedCount);
      });
    }
  }

  function renderPreflightPayload(data) {
    if (!preflightPanel) return;
    clearChildren(preflightPanel);

    const total = Number(data.total_count || 0);
    const valid = Number(data.valid_count || 0);
    const invalid = Number(data.invalid_count || 0);
    preflightState.validCount = valid;
    preflightState.invalidCount = invalid;
    preflightPanel.dataset.validCount = String(valid);
    preflightPanel.dataset.invalidCount = String(invalid);

    if (total === 0 || !mappingValid) {
      return;
    }

    const box = document.createElement("div");
    box.setAttribute("role", "status");

    if (invalid === 0) {
      box.className = "alert alert-success small mb-0";
      const icon = document.createElement("i");
      icon.className = "bi bi-check-circle-fill me-1";
      icon.setAttribute("aria-hidden", "true");
      const strong = document.createElement("strong");
      strong.textContent = (wizardForm.dataset.labelPreflightOk || "") + " ";
      const text = document.createElement("span");
      text.textContent =
        valid +
        " " +
        (wizardForm.dataset.labelFrom || "из") +
        " " +
        total +
        " " +
        (wizardForm.dataset.labelPreflightOkSuffix || "");
      box.appendChild(icon);
      box.appendChild(strong);
      box.appendChild(text);
      preflightPanel.appendChild(box);
      return;
    }

    box.className = "alert alert-warning small mb-0";
    const heading = document.createElement("div");
    heading.className = "fw-bold mb-2";
    const icon = document.createElement("i");
    icon.className = "bi bi-exclamation-triangle-fill me-1";
    icon.setAttribute("aria-hidden", "true");
    heading.appendChild(icon);
    if (valid === 0) {
      heading.appendChild(
        document.createTextNode(" " + (wizardForm.dataset.labelPreflightZero || ""))
      );
    } else {
      heading.appendChild(
        document.createTextNode(
          " " +
            (wizardForm.dataset.labelPreflightWarn || "") +
            " " +
            (wizardForm.dataset.labelReadyOf || "готовы") +
            " " +
            valid +
            " " +
            (wizardForm.dataset.labelFrom || "из") +
            " " +
            total +
            ", " +
            invalid +
            " " +
            (wizardForm.dataset.labelWithErrors || "с ошибкой") +
            "."
        )
      );
    }
    box.appendChild(heading);

    const issues = Array.isArray(data.issues) ? data.issues : [];
    if (issues.length > 0) {
      const list = document.createElement("ul");
      list.className = "mb-2 ps-3";
      issues.forEach(function (issue) {
        const li = document.createElement("li");
        const strong = document.createElement("strong");
        strong.textContent = String(issue.record_identifier || "");
        li.appendChild(strong);
        li.appendChild(
          document.createTextNode(" · " + (wizardForm.dataset.labelVariable || "переменная") + " ")
        );
        const code = document.createElement("code");
        code.textContent = String(issue.variable || "");
        li.appendChild(code);
        li.appendChild(
          document.createTextNode(
            " (" +
              (wizardForm.dataset.labelColumn || "колонка") +
              " «" +
              String(issue.source_column || "") +
              "») — " +
              String(issue.message || "")
          )
        );
        list.appendChild(li);
      });
      box.appendChild(list);
    }

    if (data.truncated) {
      const note = document.createElement("div");
      note.className = "text-muted mb-2";
      note.textContent = (wizardForm.dataset.labelTruncated || "") + " " + invalid + ".";
      box.appendChild(note);
    }

    const actions = document.createElement("div");
    actions.className = "d-flex flex-wrap gap-2 mb-2";
    const backLink = document.createElement("a");
    backLink.href = "#wizard-records";
    backLink.className = "btn btn-sm btn-outline-secondary";
    backLink.textContent = wizardForm.dataset.labelBackToSelection || "";
    actions.appendChild(backLink);

    if (editMappingUrl) {
      const editLink = document.createElement("a");
      editLink.href = editMappingUrl;
      editLink.className = "btn btn-sm btn-outline-secondary";
      editLink.textContent = wizardForm.dataset.labelEditRules || "";
      actions.appendChild(editLink);
    }

    if (valid > 0) {
      const excludeBtn = document.createElement("button");
      excludeBtn.type = "submit";
      excludeBtn.name = "action";
      excludeBtn.value = "exclude_invalid";
      excludeBtn.className = "btn btn-sm btn-outline-primary";
      excludeBtn.textContent =
        (wizardForm.dataset.labelExcludeInvalid || "") +
        " (" +
        (wizardForm.dataset.labelLeave || "") +
        " " +
        valid +
        ")";
      actions.appendChild(excludeBtn);
    }
    box.appendChild(actions);

    if (valid > 0) {
      const confirmWrap = document.createElement("div");
      confirmWrap.className = "form-check mt-2 pt-2 border-top border-warning-subtle";
      const confirmCb = document.createElement("input");
      confirmCb.type = "checkbox";
      confirmCb.className = "form-check-input";
      confirmCb.id = "wizardConfirmPartial";
      confirmCb.name = "confirm_partial";
      confirmCb.value = "1";
      const confirmLabel = document.createElement("label");
      confirmLabel.className = "form-check-label fw-semibold";
      confirmLabel.setAttribute("for", "wizardConfirmPartial");
      confirmLabel.textContent =
        (wizardForm.dataset.labelConfirmPartial || "") + " (" + valid + " / " + total + ")";
      confirmWrap.appendChild(confirmCb);
      confirmWrap.appendChild(confirmLabel);
      box.appendChild(confirmWrap);
    }

    preflightPanel.appendChild(box);
    bindPartialConfirmListener();
  }

  function renderPreflightLoading() {
    if (!preflightPanel) return;
    clearChildren(preflightPanel);
    const box = document.createElement("div");
    box.className = "alert alert-light border small text-muted mb-0";
    box.setAttribute("role", "status");
    box.textContent = wizardForm.dataset.labelChecking || "";
    preflightPanel.appendChild(box);
  }

  async function runPreflightCheck() {
    const checkedCount = checkboxes.filter((checkbox) => checkbox.checked).length;
    const total = offPageCount + checkedCount;
    if (!mappingValid || !preflightUrl || !preflightPanel) return;

    if (total === 0) {
      preflightState = { validCount: 0, invalidCount: 0, checking: false };
      clearChildren(preflightPanel);
      updateLaunchDisabledState(0);
      return;
    }

    const controller = new AbortController();
    preflightController = controller;
    preflightState.checking = true;
    updateLaunchDisabledState(total);
    renderPreflightLoading();

    const body = new FormData();
    const csrfInput = wizardForm.querySelector('input[name="csrfmiddlewaretoken"]');
    const mappingInput = wizardForm.elements.namedItem("mapping_id");
    const tokenInput = wizardForm.elements.namedItem("page_token");
    if (mappingInput) body.append("mapping_id", mappingInput.value);
    body.append("draft", draft);
    body.append("include_samples", "1");
    if (tokenInput) body.append("page_token", tokenInput.value);
    checkboxes.forEach(function (checkbox) {
      if (checkbox.checked) {
        body.append("record_ids", checkbox.value);
      }
    });

    try {
      const response = await fetch(preflightUrl, {
        method: "POST",
        headers: {
          "X-CSRFToken": csrfInput ? csrfInput.value : "",
          Accept: "application/json",
        },
        body: body,
        signal: controller.signal,
      });
      const payload = await response.json();
      if (controller.signal.aborted) return;
      if (!response.ok) {
        throw new Error(payload.error || "Preflight error");
      }
      preflightState.checking = false;
      if (cards && payload.samples_html) {
        const fragment = new DOMParser().parseFromString(payload.samples_html, "text/html");
        cards.replaceChildren(...fragment.body.childNodes);
        samples.hidden = false;
      }
      renderPreflightPayload(payload);
    } catch (err) {
      if (controller.signal.aborted || (err && err.name === "AbortError")) return;
      preflightState = { validCount: total, invalidCount: 0, checking: false };
      clearChildren(preflightPanel);
      const errBox = document.createElement("div");
      errBox.className = "alert alert-secondary small mb-0";
      errBox.textContent = wizardForm.dataset.labelPreflightError || "";
      preflightPanel.appendChild(errBox);
    }
    const nowChecked = checkboxes.filter((checkbox) => checkbox.checked).length;
    updateLaunchDisabledState(offPageCount + nowChecked);
  }

  function schedulePreflightCheck() {
    // A previous response must not re-enable launch while the new selection is pending.
    if (samples) {
      samples.hidden = true;
      cards.replaceChildren();
    }
    if (preflightController) preflightController.abort();
    if (preflightTimer !== null) {
      clearTimeout(preflightTimer);
    }
    const checkedCount = checkboxes.filter((checkbox) => checkbox.checked).length;
    const total = offPageCount + checkedCount;
    if (mappingValid && preflightUrl && preflightPanel && total > 0) {
      preflightState.checking = true;
      updateLaunchDisabledState(total);
    }
    preflightTimer = setTimeout(runPreflightCheck, 120);
  }

  function syncSelection(triggerPreflight) {
    const checkedCount = checkboxes.filter((checkbox) => checkbox.checked).length;
    const total = offPageCount + checkedCount;
    master.checked = checkedCount > 0 && checkedCount === checkboxes.length;
    master.indeterminate = checkedCount > 0 && checkedCount < checkboxes.length;
    selectedSummary.textContent = String(total);
    if (launchLabel) {
      launchLabel.textContent = formatLaunchLabel(total);
    }
    emptySelection.hidden = total > 0;
    clearSelection.disabled = total === 0;
    updateLaunchDisabledState(total);
    if (triggerPreflight) {
      schedulePreflightCheck();
    }
  }

  bindPartialConfirmListener();

  master.addEventListener("change", function () {
    checkboxes.forEach((checkbox) => {
      checkbox.checked = master.checked;
    });
    syncSelection(true);
  });
  checkboxes.forEach((checkbox) =>
    checkbox.addEventListener("change", function () {
      syncSelection(true);
    })
  );

  const searchInput = document.getElementById("wizardRowSearch");
  const searchButton = document.getElementById("wizardSearchButton");
  searchInput.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !event.isComposing) {
      event.preventDefault();
      wizardForm.requestSubmit(searchButton);
    }
  });

  let submitting = false;
  wizardForm.addEventListener("submit", function (event) {
    if (event.submitter?.name === "trial_id") return;
    if (submitting || (event.submitter === launch && launch.disabled)) {
      event.preventDefault();
      return;
    }
    if (event.submitter === launch) {
      let actionHidden = wizardForm.querySelector('input[data-launch-action-hidden="true"]');
      if (!actionHidden) {
        actionHidden = document.createElement("input");
        actionHidden.type = "hidden";
        actionHidden.name = "action";
        actionHidden.value = "launch";
        actionHidden.dataset.launchActionHidden = "true";
        wizardForm.appendChild(actionHidden);
      }
      if (launchLabel && submittingLaunchLabel) {
        launchLabel.textContent = submittingLaunchLabel;
      }
      if (launchStatus && submittingLaunchLabel) {
        launchStatus.textContent = submittingLaunchLabel;
      }
      window.setTimeout(function () {
        launch.disabled = true;
      }, 0);
    }
    submitting = true;
  });
  window.addEventListener("pageshow", function () {
    submitting = false;
    wizardForm.querySelectorAll('input[data-launch-action-hidden="true"]').forEach((el) => el.remove());
    if (launchLabel) {
      const checkedCount = checkboxes.filter((checkbox) => checkbox.checked).length;
      launchLabel.textContent = formatLaunchLabel(offPageCount + checkedCount);
    }
    if (launchStatus) {
      launchStatus.textContent = "";
    }
    syncSelection(false);
  });
  syncSelection(false);

  const toggleColsBtn = document.getElementById("toggleAllColumnsBtn");
  if (toggleColsBtn) {
    toggleColsBtn.addEventListener("click", function () {
      const expanded = toggleColsBtn.getAttribute("aria-expanded") !== "true";
      wizardForm.querySelectorAll('[data-extra-col="true"]').forEach((cell) => {
        cell.classList.toggle("d-none", !expanded);
      });
      toggleColsBtn.setAttribute("aria-expanded", String(expanded));
      toggleColsBtn.querySelector("span").textContent = expanded
        ? toggleColsBtn.dataset.labelCollapse
        : toggleColsBtn.dataset.labelExpand;
    });
  }
});
