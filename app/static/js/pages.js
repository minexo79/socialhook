const form = document.getElementById('page-form');
const F = form.elements;  // use elements to avoid clashes between field names (id/name) and form properties

function openPageDialog(p) {
  form.reset();
  document.getElementById('preview').innerHTML = '';
  document.getElementById('page-dialog-title').textContent = p ? `Edit "${p.name}"` : 'Add page';
  F.id.value = p ? p.id : '';
  form.querySelector('details.adv').open = false;
  if (p) {
    F.url.value = p.url;
    F.name.value = p.name;
    F.webhooks.value = p.webhooks.join('\n');
    F.interval_minutes.value = p.interval_minutes;
    F.max_posts.value = p.max_posts;
    F.include_keywords.value = p.include_keywords.join('\n');
    F.exclude_keywords.value = p.exclude_keywords.join('\n');
    F.mention.value = p.mention || '';
    F.enabled.checked = p.enabled;
    F.notify_existing.checked = p.notify_existing;
  }
  bootstrap.Modal.getOrCreateInstance(document.getElementById('page-dialog')).show();
}

async function testWebhooks() {
  const urls = F.webhooks.value.split('\n').map(s => s.trim()).filter(Boolean);
  if (!urls.length) return toast('Enter a webhook URL first', true);
  for (const url of urls) {
    const r = await api('/api/webhook-test', { url });
    if (!r.ok) return toast(`Test failed: ${r.error}`, true);
  }
  toast(`Sent ${urls.length} test message(s). Check Discord`);
}

function esc(s) {
  const d = document.createElement('div');
  d.textContent = s ?? '';
  return d.innerHTML;
}

async function previewPage() {
  const box = document.getElementById('preview');
  const url = F.url.value.trim();
  if (!url) return toast('Enter a page URL first', true);
  box.innerHTML = '<p class="text-body-secondary"><span class="spinner-border spinner-border-sm me-1"></span> Scraping with a browser, this takes about 10–60 s…</p>';
  const r = await api('/api/preview', { url, max_posts: 5, id: F.id.value || 'preview' });
  if (!r.ok) {
    box.innerHTML = `<div class="alert alert-danger"><i class="bi bi-exclamation-circle me-1"></i>${esc(r.error)}</div>`;
    return;
  }
  if (!r.posts.length) {
    box.innerHTML = '<div class="alert alert-warning"><i class="bi bi-exclamation-triangle me-1"></i>The page opened but no posts were parsed. A login wall may be blocking it; try pasting a cookie in Settings.</div>';
    return;
  }
  box.innerHTML = r.posts.map(p => `
    <div class="preview-item">
      ${p.image ? `<img src="${esc(p.image)}" referrerpolicy="no-referrer" alt="">` : ''}
      <div>
        <div class="text-body-secondary small">${esc(p.author)} · <code>${esc(p.id)}</code></div>
        <div class="preview-text">${esc(p.text) || '(no text)'}</div>
        ${p.url ? `<a class="small" href="${esc(p.url)}" target="_blank" rel="noopener">${esc(p.url)}</a>` : ''}
      </div>
    </div>`).join('');
}

function showShot(url) {
  const img = document.getElementById('shot-img');
  const empty = document.getElementById('shot-empty');
  img.hidden = false; empty.hidden = true;
  img.onerror = () => { img.hidden = true; empty.hidden = false; };
  img.src = url + '?t=' + Date.now();
  bootstrap.Modal.getOrCreateInstance(document.getElementById('shot-dialog')).show();
}
