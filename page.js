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

const rows = [...document.querySelectorAll('button.row')];
const rowNumber = document.querySelector('.row-number b');
const previewMode = document.querySelector('.swap');
const paper = document.querySelector('.paper');
const fields = paper.querySelectorAll('dd');
const downloadDoc = document.querySelector('.one-doc');
let selected = 0;

function renderDocument(index, template = false) {
  selected = index;
  rows.forEach((row, i) => row.setAttribute('aria-pressed', String(i === index)));
  const row = rows[index];
  const [name, position, salary] = [...row.children].map(cell => cell.textContent);
  const values = { full_name: name, position, department: row.dataset.dept, salary };
  rowNumber.textContent = index + 1;
  paper.classList.toggle('template', template);
  previewMode.textContent = template
    ? (english ? 'Show result' : 'Показать справку')
    : (english ? 'Show template' : 'Показать шаблон');
  fields.forEach(field => {
    const key = field.dataset.field;
    field.textContent = template ? '{{ ' + key + ' }}' : values[key];
  });
  if (!reducedMotion.matches) {
    paper.classList.remove('filling');
    void paper.offsetWidth;
    paper.classList.add('filling');
    document.querySelector('.transfer svg').animate(
      [{ transform: 'translateX(-6px)', opacity: .3 }, { transform: 'translateX(0)', opacity: 1 }],
      { duration: 380, easing: 'ease-out' });
  }
}
rows.forEach((row, index) => row.addEventListener('click', () => renderDocument(index)));
previewMode.addEventListener('click', () => renderDocument(selected, !paper.classList.contains('template')));
document.querySelector('#watch').addEventListener('click', () => {
  if (paper.classList.contains('template')) renderDocument(selected);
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

// The backdrop blends two neighboring gradients as the viewport moves between sections.
const layers = [...document.querySelectorAll('.atmosphere i')];
const sections = [...document.querySelectorAll('#how, #features, #faq, #download, #contacts')];
const scene = document.querySelector('.scene');
const progress = document.querySelector('.progress');
const palettes = [0, 1, 2, 3, 0, 2];
let stops, maxScroll, heroHeight, scrolling;

function measure() {
  maxScroll = Math.max(1, document.documentElement.scrollHeight - innerHeight);
  heroHeight = document.querySelector('.hero').offsetHeight;
  stops = [0, ...sections.map(section => {
    const rect = section.getBoundingClientRect();
    return Math.max(1, scrollY + rect.top - innerHeight * .4 + Math.min(rect.height, innerHeight * .8) / 2);
  })];
  stops[stops.length - 1] = maxScroll;
  refresh();
}
function refresh() {
  scrolling = false;
  const y = Math.max(0, Math.min(scrollY, maxScroll));
  progress.style.transform = 'scaleX(' + y / maxScroll + ')';
  let i = 0;
  while (i < stops.length - 2 && stops[i + 1] <= y) ++i;
  const fraction = Math.min(1, (y - stops[i]) / Math.max(1, stops[i+1] - stops[i]));
  const mix = fraction * fraction * (3 - 2 * fraction);
  layers.forEach((layer, idx) => {
    const opacity = idx === palettes[i] ? 1 - mix : idx === palettes[i+1] ? mix : 0;
    layer.style.opacity = opacity.toFixed(3);
  });
  const amount = reducedMotion.matches ? 0 : Math.min(y / heroHeight, 1);
  scene.style.transform = 'translateY(' + amount * 16 + '%) scale(' + (1 - .12 * amount) + ')';
  scene.style.setProperty('--spread', (amount * 62) + 'px');
}
window.addEventListener('scroll', () => {
  if (!scrolling) {
    scrolling = true;
    requestAnimationFrame(refresh);
  }
}, {passive:true});
window.addEventListener('resize', measure);
if ('ResizeObserver' in window) new ResizeObserver(measure).observe(document.body);
document.fonts.ready.then(measure);
measure();

// Animate in-view elements once. The content stays readable if JS or motion is off.
if ('IntersectionObserver' in window) {
  const enter = new IntersectionObserver(entries => {
    for (const {target, isIntersecting} of entries) {
      if (!isIntersecting) continue;
      enter.unobserve(target);
      if (reducedMotion.matches || target.getBoundingClientRect().top < 0) continue;
      const isPreview = target.matches('#preview, .sheet');
      target.animate([
        { opacity: 0, transform: 'translateY(32px) scale(' + (isPreview ? .96 : 1) + ')' },
        { opacity: 1, transform: 'none' }
      ], { duration: 680, delay: Number(target.dataset.wait), fill:'backwards', easing: 'cubic-bezier(.16,.78,.26,1)' });
    }
  }, {rootMargin:'0px 0px -3% 0px'});
  for (const group of ['.facts li', '.section h2', '.section .lead', '.sheet', '.transfer svg',
    '.demo-links', '.choices button', '#preview', '.questions details', '.download .actions', '.channels a']) {
    document.querySelectorAll(group).forEach((element, index) => {
      element.dataset.wait = element.matches('h2, .lead') ? 0 : Math.min(3, index) * 70;
      enter.observe(element);
    });
  }
  const pause = new IntersectionObserver(([entry]) => {
    scene.classList.toggle('offscreen', !entry.isIntersecting);
  });
  pause.observe(scene);
}

// Never replace the native cursor. No pointer tracking runs on phones.
const mouse = matchMedia('(hover: hover) and (pointer: fine) and (min-width: 801px)');
const pointer = document.querySelector('.pointer');
const radius = 160;
const size = 2 * radius;
const stars = Array.from({ length: 130 }, (_, i) => ({
  x: Math.random() * size, y: Math.random() * size,
  r: i % 23 === 0 ? 1.45 : .48 + Math.random() * .61,
  phase: Math.random() * 6.28, rate: 1.1 + Math.random() * 2.4,
  drift: 1.5 + Math.random() * 3.5
}));
const protectedElements = document.querySelectorAll(
  'header, a, .facts li > *, .demo, .choices, #preview, .questions, .labels text, footer, .note'
);
const textRanges = [...document.querySelectorAll('h1, h2, .lead, .pitch > p')].map(el => {
  const range = document.createRange();
  range.selectNodeContents(el);
  return range;
});
let ctx, x, y, frame, lastPaint = -Infinity;
function wrap(value) {
  return ((value % size) + size) % size;
}
function drawSpace(now) {
  frame = requestAnimationFrame(drawSpace);
  if (now - lastPaint < 30) return;
  lastPaint = now;
  const t = now / 1000;
  const left = x - radius, top = y - radius;
  ctx.clearRect(0, 0, size, size);
  ctx.fillStyle = 'white';
  for (const star of stars) {
    const sx = wrap(star.x - left + t * star.drift);
    const sy = wrap(star.y - top - t * star.drift * .65);
    const light = .5 + .5 * Math.sin(t * star.rate + star.phase);
    ctx.globalAlpha = .37 + .63 * light;
    ctx.beginPath();
    ctx.arc(sx, sy, star.r * (.78 + light * .35), 0, Math.PI * 2);
    ctx.fill();
  }
  // Clear stars around individual text lines and controls, keeping the dark backdrop.
  function clear(rect) {
    if (rect.bottom < top || rect.top > top + size || rect.right < left || rect.left > left + size) return;
    ctx.clearRect(rect.left - left - 4, rect.top - top - 2, rect.width + 8, rect.height + 4);
  }
  protectedElements.forEach(el => clear(el.getBoundingClientRect()));
  textRanges.forEach(range => Array.from(range.getClientRects()).forEach(clear));
}
function hidePointer() {
  cancelAnimationFrame(frame);
  frame = 0;
  pointer.classList.remove('visible');
}
function track(event) {
  if (event.pointerType !== 'mouse' || viewer.open) return hidePointer();
  if (!ctx) {
    const scale = Math.min(2, devicePixelRatio || 1);
    pointer.width = pointer.height = size * scale;
    ctx = pointer.getContext('2d');
    if (!ctx) return;
    ctx.scale(scale, scale);
  }
  x = event.clientX;
  y = event.clientY;
  pointer.style.transform = 'translate3d(' + (x-radius) + 'px,' + (y-radius) + 'px,0)';
  pointer.classList.add('visible');
  lastPaint = -Infinity;
  if (!frame) frame = requestAnimationFrame(drawSpace);
}
function setMotion() {
  hidePointer();
  document.removeEventListener('pointermove', track);
  if (mouse.matches && !reducedMotion.matches) document.addEventListener('pointermove', track, {passive:true});
  if (reducedMotion.matches) document.getAnimations().forEach(animation => animation.cancel());
  refresh();
}
document.documentElement.addEventListener('pointerleave', hidePointer);
window.addEventListener('blur', hidePointer);
document.addEventListener('visibilitychange', hidePointer);
mouse.addEventListener('change', setMotion);
reducedMotion.addEventListener('change', setMotion);
setMotion();

// Reuse the public sample archive. No per-person files are hosted separately.
downloadDoc.addEventListener('click', async event => {
  if (!window.DecompressionStream) return;
  event.preventDefault();
  const index = selected;
  const archive = document.querySelector('.demo-links [download]');
  try {
    const response = await fetch(archive.href);
    if (!response.ok) throw new Error('Sample archive unavailable');
    const zip = new DataView(await response.arrayBuffer());
    let offset = 0;
    for (let i = 0; i <= index; ++i) {
      if (zip.getUint32(offset, true) !== 0x04034b50 || zip.getUint16(offset+8, true) !== 8)
        throw new Error('Unexpected sample format');
      const length = zip.getUint32(offset+18, true);
      const start = offset + 30 + zip.getUint16(offset+26, true) + zip.getUint16(offset+28, true);
      offset = start + length;
      if (i !== index) continue;
      const compressed = new Blob([new Uint8Array(zip.buffer, start, length)]);
      const stream = compressed.stream().pipeThrough(new DecompressionStream('deflate-raw'));
      const doc = await new Response(stream).blob();
      const link = document.createElement('a');
      link.download = (english ? 'Certificate-' : 'Справка-') + (index + 1) + '.docx';
      link.href = URL.createObjectURL(doc);
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 30000);
    }
  } catch {
    archive.click();
  }
});
