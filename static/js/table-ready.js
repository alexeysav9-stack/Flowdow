// Notify open editors after an import. The editor fetches its own authorized list.
(() => {
  const upload = new URL(document.currentScript.dataset.upload, location.href);
  if (!("BroadcastChannel" in window) || !document.referrer) return;
  let referrer;
  try {
    referrer = new URL(document.referrer);
  } catch {
    return;
  }
  if (referrer.origin !== upload.origin || referrer.pathname !== upload.pathname) return;
  const channel = new BroadcastChannel("flowdow-table-import");
  channel.postMessage("ready");
  channel.close();
})();
