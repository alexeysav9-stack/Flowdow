/**
 * Batch generation wizard controller for /generation/wizard/
 */
document.addEventListener("DOMContentLoaded", function () {
  const mappingSelect = document.getElementById("mappingSelect");
  if (mappingSelect && mappingSelect.form) {
    mappingSelect.addEventListener("change", function () {
      if (mappingSelect.value) {
        mappingSelect.form.submit();
      }
    });
  }

  const master = document.getElementById("masterCheckbox");
  const selectAllEntireDs = document.getElementById("selectAllEntireDs");
  const checkboxes = Array.from(document.querySelectorAll(".record-checkbox"));

  function syncMasterState() {
    if (!master || !checkboxes.length) return;
    const checkedCount = checkboxes.filter(function (cb) {
      return cb.checked;
    }).length;
    master.checked = checkedCount === checkboxes.length;
    master.indeterminate = checkedCount > 0 && checkedCount < checkboxes.length;
  }

  function syncSelectAllEntireState() {
    const entireSelected = Boolean(selectAllEntireDs && selectAllEntireDs.checked);
    if (master) {
      master.disabled = entireSelected;
    }
    checkboxes.forEach(function (cb) {
      cb.disabled = entireSelected;
    });
  }

  if (master && checkboxes.length) {
    master.addEventListener("change", function () {
      checkboxes.forEach(function (cb) {
        cb.checked = master.checked;
      });
      syncMasterState();
    });

    checkboxes.forEach(function (cb) {
      cb.addEventListener("change", syncMasterState);
    });

    syncMasterState();
  }

  if (selectAllEntireDs) {
    selectAllEntireDs.addEventListener("change", syncSelectAllEntireState);
    syncSelectAllEntireState();
  }
});

