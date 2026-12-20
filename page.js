"use strict";

const english = document.documentElement.lang === "en";
const languageLinks = document.querySelectorAll(".languages a");

function updateLanguages() {
  for (const link of languageLinks) link.hash = location.hash;
}

updateLanguages();
window.addEventListener("hashchange", updateLanguages);
for (const link of languageLinks) {
  link.addEventListener("click", event => {
    if (link.lang === document.documentElement.lang) event.preventDefault();
    try { localStorage.setItem("flowdow.language", link.lang); } catch { /* Optional preference */ }
  });
}
try {
  if (location.pathname.endsWith("/") && localStorage.getItem("flowdow.language") === "en") {
    location.replace("en.html" + location.search + location.hash);
  }
} catch { /* Direct links still work without storage */ }

const header = document.querySelector(".header");
const menuButton = document.querySelector(".menu-toggle");
const menu = document.querySelector("#menu");
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

function showMenu(open) {
  header.classList.toggle("open", open);
  menuButton.setAttribute("aria-expanded", String(open));
}

function syncHeader() {
  header.classList.toggle("scrolled", window.scrollY > 8);
}

syncHeader();
window.addEventListener("scroll", syncHeader, { passive: true });
menuButton.addEventListener("click", () => {
  const opening = !header.classList.contains("open");
  showMenu(opening);
  if (opening) menu.querySelector("a").focus({ preventScroll: true });
});
document.addEventListener("click", event => {
  if (!menuButton.contains(event.target)) showMenu(false);
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && header.classList.contains("open")) {
    showMenu(false);
    menuButton.focus();
  }
});
header.addEventListener("focusout", event => {
  if (event.relatedTarget && !header.contains(event.relatedTarget)) showMenu(false);
});
window.matchMedia("(max-width: 860px)").addEventListener("change", () => showMenu(false));

const scene = document.querySelector(".scene");
const hero = document.querySelector(".hero");
function moveScene(x, y) {
  scene.style.setProperty("--x", x + "px");
  scene.style.setProperty("--y", y + "px");
}
hero.addEventListener("pointermove", event => {
  if (reducedMotion.matches || event.pointerType !== "mouse") return;
  const bounds = hero.getBoundingClientRect();
  moveScene(12 * (event.clientX / bounds.width - .5), 10 * ((event.clientY - bounds.top) / bounds.height - .5));
});
hero.addEventListener("pointerleave", () => moveScene(0, 0));

// The demo uses the five rows from the matching CSV in examples/.
const rows = [...document.querySelectorAll("button.row")];
const playback = document.querySelector(".playback");
const previewMode = document.querySelector(".swap");
const paper = document.querySelector(".paper");
const fields = paper.querySelectorAll("dd");
let selected = 0;
let timer;

function renderDocument(index, template = false) {
  selected = index;
  rows.forEach((row, i) => row.setAttribute("aria-pressed", String(i === index)));
  const row = rows[index];
  const [name, position, salary] = [...row.children].map(cell => cell.textContent);
  const values = { full_name: name, position, department: row.dataset.dept, salary };
  paper.classList.toggle("template", template);
  previewMode.textContent = template
    ? (english ? "Show result" : "Показать справку")
    : (english ? "Show template" : "Показать шаблон");
  fields.forEach(field => {
    const key = field.dataset.field;
    field.textContent = template ? "{{ " + key + " }}" : values[key];
  });
  paper.classList.remove("filling");
  requestAnimationFrame(() => requestAnimationFrame(() => paper.classList.add("filling")));
}

function stopDemo() {
  clearInterval(timer);
  timer = undefined;
  playback.setAttribute("aria-label", english ? "Play demo" : "Запустить демо");
  playback.querySelector("span").textContent = english ? "Play" : "Запустить";
  playback.querySelector("svg").innerHTML = '<use href="#play"/>';
}

function playDemo(restart) {
  stopDemo();
  if (restart || selected === rows.length - 1) renderDocument(0);
  else if (paper.classList.contains("template")) renderDocument(selected);
  playback.setAttribute("aria-label", english ? "Pause demo" : "Пауза в демо");
  playback.querySelector("span").textContent = english ? "Pause" : "Пауза";
  playback.querySelector("svg").innerHTML = '<path stroke-width="4" d="M8 5v14m8-14v14"/>';
  timer = setInterval(() => {
    renderDocument(selected + 1);
    if (selected === rows.length - 1) stopDemo();
  }, 2400);
}

rows.forEach((row, index) => {
  row.addEventListener("click", () => {
    stopDemo();
    renderDocument(index);
  });
});
previewMode.addEventListener("click", () => {
  stopDemo();
  renderDocument(selected, !paper.classList.contains("template"));
});
playback.addEventListener("click", () => timer ? stopDemo() : playDemo(false));
document.querySelector("#watch").addEventListener("click", () => playDemo(true));
document.addEventListener("visibilitychange", () => {
  if (document.hidden) stopDemo();
});

const choices = document.querySelectorAll(".choices button");
const preview = document.querySelector("#preview");
const screenshots = preview.querySelectorAll("img");
const viewer = document.querySelector("dialog");
choices.forEach((button, index) => {
  button.addEventListener("click", () => {
    choices.forEach((other, i) => other.setAttribute("aria-pressed", String(i === index)));
    screenshots.forEach((image, i) => image.hidden = i !== index);
  });
});
preview.addEventListener("click", () => {
  const image = preview.querySelector("img:not([hidden])").cloneNode();
  image.loading = "eager";
  const enlarged = viewer.querySelector(".enlarged");
  enlarged.replaceChildren(image);
  viewer.showModal();
  enlarged.scrollTo(0, 0);
});
viewer.addEventListener("click", event => {
  if (event.target === viewer) viewer.close();
});

if ("IntersectionObserver" in window) {
  const demo = new IntersectionObserver(([entry]) => {
    if (!entry.isIntersecting && timer) stopDemo();
  });
  demo.observe(document.querySelector(".demo"));

  const observer = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      if (!reducedMotion.matches && entry.target.getBoundingClientRect().top > 0) {
        entry.target.animate(
          [{ opacity: .25, transform: "translateY(22px)" }, { opacity: 1, transform: "translateY(0)" }],
          { duration: 580, easing: "cubic-bezier(.15,.55,.3,1)" }
        );
      }
      observer.unobserve(entry.target);
    }
  }, { rootMargin: "0px 0px -24px 0px" });
  document.querySelectorAll(".section").forEach(section => observer.observe(section));
}
