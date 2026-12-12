"use strict";

const english = document.documentElement.lang === "en";

const nav = document.querySelector("#site-nav");
const menuButton = document.querySelector("#menu-toggle");
const navLinks = [...nav.querySelectorAll('a[href^="#"]')];
const sections = navLinks.map((link) => document.querySelector(link.hash));
const mobileMenu = window.matchMedia("(max-width: 52rem)");

function setMenu(open) {
  nav.hidden = mobileMenu.matches && !open;
  menuButton.setAttribute("aria-expanded", String(mobileMenu.matches && open));
}

document.documentElement.classList.add("has-menu");
menuButton.hidden = false;
setMenu(false);
mobileMenu.addEventListener("change", () => setMenu(false));
menuButton.addEventListener("click", () => setMenu(nav.hidden));

nav.addEventListener("click", (event) => {
  const link = event.target.closest('a[href^="#"]');
  if (link && mobileMenu.matches) {
    setMenu(false);
    const target = document.querySelector(link.hash);
    target.tabIndex = -1;
    target.focus({ preventScroll: true });
  }
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && mobileMenu.matches && !nav.hidden) {
    setMenu(false);
    menuButton.focus();
  }
});

function updateCurrentSection() {
  const readingLine = Math.min(180, window.innerHeight * 0.28);
  let current = 0;
  for (const [index, section] of sections.entries()) {
    if (section.getBoundingClientRect().top <= readingLine) current = index;
  }
  if (window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 4) {
    current = sections.length - 1;
  }
  navLinks.forEach((link, index) => {
    if (index === current) link.setAttribute("aria-current", "location");
    else link.removeAttribute("aria-current");
  });
}

let scrollFrame = 0;
function requestSectionUpdate() {
  if (scrollFrame) return;
  scrollFrame = window.requestAnimationFrame(() => {
    scrollFrame = 0;
    updateCurrentSection();
  });
}

window.addEventListener("scroll", requestSectionUpdate, { passive: true });
window.addEventListener("resize", requestSectionUpdate);
window.addEventListener("hashchange", requestSectionUpdate);
requestSectionUpdate();

const copyButton = document.querySelector("#copy-command");
const command = document.querySelector("#install-command");
const copyStatus = document.querySelector("#copy-status");
copyButton.hidden = false;
copyButton.addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(command.textContent.trim());
    copyStatus.textContent = english ? "Commands copied." : "コマンドをコピーしました。";
  } catch {
    const selection = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(command);
    selection.removeAllRanges();
    selection.addRange(range);
    copyStatus.textContent = english
      ? "Commands selected. Use your keyboard shortcut to copy them."
      : "コマンドを選択しました。キーボードのコピー操作を使ってください。";
  }
  copyStatus.hidden = false;
});

const demoControls = document.querySelector("#demo-controls");
const demoButtons = [...demoControls.querySelectorAll("button")];
const demoPanels = demoButtons.map((button) => document.getElementById(button.getAttribute("aria-controls")));

demoControls.hidden = false;
demoControls.addEventListener("click", (event) => {
  const selected = event.target.closest("button");
  if (!selected) return;
  demoButtons.forEach((button, index) => {
    const active = button === selected;
    button.setAttribute("aria-pressed", String(active));
    demoPanels[index].hidden = !active;
  });
});
