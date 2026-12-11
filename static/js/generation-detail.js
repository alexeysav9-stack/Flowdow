/**
 * Polls live generation batch status while PENDING/PROCESSING and refreshes on completion.
 */
document.addEventListener("DOMContentLoaded", function () {
  const panel = document.getElementById("batchProgressPanel");
  if (!panel || panel.dataset.isTerminal === "true") return;

  const statusUrl = panel.dataset.statusUrl || "";
  if (!statusUrl) return;

  const progressBar = document.getElementById("batchProgressBar");
  const progressText = document.getElementById("batchProgressText");
  const progressHint = document.getElementById("batchProgressHint");
  const labelProcessed = panel.dataset.labelProcessed || "";
  const labelOf = panel.dataset.labelOf || "/";
  const labelNetworkRetry = panel.dataset.labelNetworkRetry || "";
  const defaultHintText = progressHint ? progressHint.textContent : "";

  let timerId = null;
  let polling = false;

  async function pollStatus() {
    if (polling) return;
    polling = true;
    try {
      const response = await fetch(statusUrl, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        throw new Error("Status HTTP " + response.status);
      }
      const data = await response.json();
      if (progressBar && typeof data.processed_records === "number") {
        progressBar.max = Math.max(1, Number(data.total_records) || 1);
        progressBar.value = data.processed_records;
      }
      if (progressText) {
        progressText.textContent =
          labelProcessed +
          " " +
          data.processed_records +
          " " +
          labelOf +
          " " +
          data.total_records +
          " (" +
          data.progress_percent +
          "%)";
      }
      if (progressHint && defaultHintText) {
        progressHint.textContent = defaultHintText;
      }
      if (data.is_terminal) {
        panel.dataset.isTerminal = "true";
        window.location.replace(window.location.href);
        return;
      }
    } catch (_err) {
      if (progressHint && labelNetworkRetry) {
        progressHint.textContent = labelNetworkRetry;
      }
    } finally {
      polling = false;
    }
    timerId = window.setTimeout(pollStatus, 700);
  }

  timerId = window.setTimeout(pollStatus, 400);
  window.addEventListener("beforeunload", function () {
    if (timerId !== null) {
      window.clearTimeout(timerId);
    }
  });
});
