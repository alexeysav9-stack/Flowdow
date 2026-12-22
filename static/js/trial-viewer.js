(() => {
  const dialog = document.getElementById("trialViewer");
  if (!dialog) return;
  const status = dialog.querySelector("[role=status]");
  const loading = status.textContent;
  const canvas = document.getElementById("trialCanvas");
  let viewer;
  let pending = false;

  dialog.querySelector(".btn-close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => {
    viewer?.destroy();
    viewer = null;
  });

  document.getElementById("wizardSampleCards").addEventListener("click", async event => {
    const button = event.target.closest("[data-trial-open]");
    if (!button || pending) return;
    const download = button.parentElement.querySelector("[name=trial_id]");
    const body = new FormData(download.form, download);
    pending = true;
    status.textContent = loading;
    status.hidden = false;
    const host = document.createElement("div");
    host.id = "office";
    canvas.replaceChildren(host);
    dialog.showModal();
    try {
      const response = await fetch(download.formAction, {
        method: "POST", body, redirect: "error", cache: "no-store",
      });
      if (!response.ok) throw new Error("Trial failed");
      const file = await response.blob();
      if (!dialog.open) return;
      viewer = await window.openTrialViewer(file);
      if (!dialog.open) {
        viewer.destroy();
        viewer = null;
      }
      status.hidden = true;
    } catch {
      status.textContent = status.dataset.error;
    } finally {
      pending = false;
    }
  });
})();
