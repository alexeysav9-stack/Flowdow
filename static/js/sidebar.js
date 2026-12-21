// Restore the desktop layout before first paint. The mobile drawer belongs to Bootstrap.
(() => {
  const key = "flowdow.sidebarCollapsed";
  const root = document.documentElement;
  try {
    root.classList.toggle("fd-collapsed", localStorage.getItem(key) === "1");
  } catch {
    // The control still works for the current page with storage disabled.
  }

  document.addEventListener("DOMContentLoaded", () => {
    const button = document.getElementById("panelToggle");
    const sync = () => button.setAttribute("aria-expanded", !root.classList.contains("fd-collapsed"));
    sync();
    button.addEventListener("click", () => {
      const collapsed = root.classList.toggle("fd-collapsed");
      sync();
      try {
        localStorage.setItem(key, collapsed ? "1" : "0");
      } catch {
        // Storage is optional.
      }
    });
  });
})();
