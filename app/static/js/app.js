// ---- Theme (dark/light + accent color) ----
function store(key, value) {
  try {
    if (value === undefined) return localStorage.getItem(key);
    localStorage.setItem(key, value);
  } catch (e) { return null; }
}

function toggleTheme() {
  const root = document.documentElement;
  const next = root.getAttribute('data-bs-theme') === 'dark' ? 'light' : 'dark';
  root.setAttribute('data-bs-theme', next);
  store('socialhook-theme', next);
}

// Accent color: override Bootstrap's primary variables from the "theme color" setting.
function applyTheme(hex) {
  if (!/^#[0-9a-f]{6}$/i.test(hex || '')) return;
  const n = parseInt(hex.slice(1), 16);
  const root = document.documentElement.style;
  root.setProperty('--bs-primary', hex);
  root.setProperty('--bs-primary-rgb', `${n >> 16}, ${(n >> 8) & 255}, ${n & 255}`);
  root.setProperty('--bs-link-color', hex);
  root.setProperty('--bs-link-hover-color', hex);
}
applyTheme(window.THEME_COLOR);

// ---- Toast ----
function toast(msg, isError = false) {
  const el = document.getElementById('toast');
  document.getElementById('toast-text').textContent = msg;
  const icon = document.getElementById('toast-icon');
  icon.className = 'bi me-2 ' + (isError ? 'bi-exclamation-triangle-fill' : 'bi-check-circle-fill');
  el.classList.toggle('text-bg-danger', isError);
  el.classList.toggle('text-bg-success', !isError);
  bootstrap.Toast.getOrCreateInstance(el, { delay: 4500 }).show();
}
if (window.__flash) {
  const hasError = window.__flash.some(m => m[0] === 'error');
  toast(window.__flash.map(m => m[1]).join(' · '), hasError);
}

// ---- fetch wrapper (with CSRF) ----
async function api(url, body) {
  const r = await fetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-CSRF-Token': document.querySelector('meta[name="csrf-token"]').content,
    },
    body: JSON.stringify(body || {}),
  });
  let data = {};
  try { data = await r.json(); } catch (e) { data = { ok: false, error: `HTTP ${r.status}` }; }
  return data;
}

// ---- Page transitions ----
// Flow: the new page fades/slides in via the CSS .page-enter animation (see app.css).
// On leaving, a click on an internal link first plays the .page-leave animation, then navigates.
(function pageTransitions() {
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const main = document.querySelector('main');
  document.addEventListener('click', (e) => {
    const a = e.target.closest('a[href]');
    if (!a || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    if (a.target || a.hasAttribute('download') || a.origin !== location.origin) return;
    if (a.pathname === location.pathname && a.search === location.search) return;
    if (a.getAttribute("href").startsWith("#") || a.closest("[data-no-transition]") || a.hasAttribute("data-no-transition")) return;
    e.preventDefault();
    main.classList.add('page-leave');
    setTimeout(() => { location.href = a.href; }, 160);
  });
  // Back/forward restores the page from cache: clear the leaving state
  window.addEventListener('pageshow', (e) => { if (e.persisted) main.classList.remove('page-leave'); });
})();

// ---- Run status indicator ----
(function pollStatus() {
  const el = document.getElementById('run-indicator');
  if (!el) return;
  let wasRunning = !el.hidden;
  async function tick() {
    try {
      const r = await fetch('/api/status');
      if (r.ok) {
        const s = await r.json();
        el.hidden = !s.running;
        document.getElementById('run-text').textContent = s.current ? `Scraping: ${s.current}` : 'Scraping';
        if (wasRunning && !s.running) toast('Scrape finished. Reload the page to see the latest status');
        wasRunning = s.running;
      }
    } catch (e) {}
    setTimeout(tick, wasRunning ? 2000 : 8000);
  }
  tick();
})();
