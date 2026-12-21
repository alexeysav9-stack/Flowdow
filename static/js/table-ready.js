// Notify open editors after an import. The editor fetches its own authorized list.
(() => {
  const upload = new URL(document.currentScript.dataset.upload, location.href);
  if (!("BroadcastChannel" in window) || document.referrer !== upload.href) return;
  const channel = new BroadcastChannel("flowdow-table-import");
  channel.postMessage("ready");
  channel.close();
})();
