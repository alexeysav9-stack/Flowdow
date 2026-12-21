document.querySelectorAll("[data-password-toggle]").forEach((toggle) => {
  const input = document.getElementById(toggle.getAttribute("aria-controls"));
  if (!input) return;
  toggle.hidden = false;
  toggle.addEventListener("click", () => {
    const reveal = input.type === "password";
    input.type = reveal ? "text" : "password";
    toggle.setAttribute("aria-pressed", reveal);
    toggle.querySelector("i").className = reveal ? "bi bi-eye-slash" : "bi bi-eye";
  });
});
