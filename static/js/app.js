/**
 * Flowdow Frontend JavaScript
 */
document.addEventListener("DOMContentLoaded", function () {
  // Auto-dismiss informational/success alerts after 5 seconds (keep error/warning alerts visible)
  const alerts = document.querySelectorAll(".alert-dismissible:not(.alert-danger):not(.alert-warning)");
  alerts.forEach(function (alert) {
    setTimeout(function () {
      const bsAlert = bootstrap.Alert.getOrCreateInstance(alert);
      if (bsAlert) {
        bsAlert.close();
      }
    }, 5000);
  });

  // Responsive sidebar offcanvas state synchronization and resize cleanup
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
        if (instance) {
          instance.hide();
        }
        sidebarToggle.setAttribute("aria-expanded", "false");
      }
    };
    desktopMq.addEventListener("change", handleViewportChange);
  }

  // Auto-open modals that need immediate user attention (e.g. validation failure after PRG)
  document.querySelectorAll('.modal[data-auto-open="true"]').forEach(function (modalEl) {
    bootstrap.Modal.getOrCreateInstance(modalEl).show();
  });
});
