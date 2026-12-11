/**
 * Keeps the current page controls and batch summary in sync.
 * The server changes pages, applies filters, and saves the selection.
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
  const selectedSummary = document.getElementById("wizardSelectedSummary");
  const submitCount = document.getElementById("wizardSubmitCount");
  const emptySelection = document.getElementById("wizardEmptySelection");
  const launch = document.getElementById("wizardLaunch");
  const clearSelection = document.getElementById("wizardClearSelection");

  function syncSelection() {
    const checkedCount = checkboxes.filter((checkbox) => checkbox.checked).length;
    const total = offPageCount + checkedCount;
    master.checked = checkedCount > 0 && checkedCount === checkboxes.length;
    master.indeterminate = checkedCount > 0 && checkedCount < checkboxes.length;
    selectedSummary.textContent = String(total);
    submitCount.textContent = String(total);
    emptySelection.hidden = total > 0;
    launch.disabled = !mappingValid || total === 0;
    clearSelection.disabled = total === 0;
  }

  master.addEventListener("change", function () {
    checkboxes.forEach((checkbox) => { checkbox.checked = master.checked; });
    syncSelection();
  });
  checkboxes.forEach((checkbox) => checkbox.addEventListener("change", syncSelection));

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
    if (submitting || (event.submitter === launch && launch.disabled)) {
      event.preventDefault();
      return;
    }
    submitting = true;
  });
  window.addEventListener("pageshow", function () {
    submitting = false;
    syncSelection();
  });
  syncSelection();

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
