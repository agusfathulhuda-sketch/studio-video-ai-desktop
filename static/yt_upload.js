// Panel "Upload ke YouTube" di halaman proyek (video satuan).
(() => {
  const box = document.getElementById('yt-box');
  const form = document.getElementById('yt-form');
  if (!box || !form) return;
  const pid = document.querySelector('.project').dataset.pid;
  const stateEl = document.getElementById('yt-state');
  const submit = document.getElementById('yt-submit');
  const count = document.getElementById('yt-count');
  const F = (name) => form.elements.namedItem(name);  // (form.title = atribut form, bukan input)
  let filled = false;
  let timer = null;

  const updateCount = () => { count.textContent = `${F("title").value.length}/100`; };
  F("title").addEventListener('input', updateCount);

  function showState(st) {
    stateEl.textContent = '';
    submit.disabled = st.state === 'uploading';
    if (st.state === 'uploading') {
      stateEl.textContent = `⏳ ${st.message || 'Mengunggah...'} (${st.progress || 0}%)`;
    } else if (st.state === 'done') {
      stateEl.append('✓ Terupload: ');
      const a = document.createElement('a');
      a.href = st.url;
      a.target = '_blank';
      a.textContent = st.url;
      stateEl.append(a);
      if (st.warning) stateEl.append(` · ⚠️ ${st.warning}`);
    } else if (st.state === 'error') {
      stateEl.textContent = `⚠️ ${st.message}`;
    }
  }

  async function poll() {
    clearTimeout(timer);
    try {
      const st = await (await fetch(`/api/p/${pid}/youtube`)).json();
      showState(st);
      if (st.state === 'uploading') timer = setTimeout(poll, 2000);
    } catch (e) { /* server sedang restart */ }
  }

  async function fill() {
    if (filled) return;
    filled = true;
    try {
      const data = await (await fetch(`/api/p/${pid}`)).json();
      const sc = data.script || {};
      if (!F("title").value) F("title").value = (sc.title || data.settings?.topic || '').slice(0, 100);
      if (!F("description").value) F("description").value = sc.social_caption || '';
      updateCount();
    } catch (e) { /* biarkan kosong */ }
    poll();
  }

  box.addEventListener('toggle', () => { if (box.open) fill(); });

  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    if (!confirm('Upload video ini ke YouTube?')) return;
    const body = {
      title: F("title").value, description: F("description").value, tags: F("tags").value,
      privacy: F("privacy").value, category_id: F("category_id").value, synthetic: F("synthetic").checked,
    };
    submit.disabled = true;
    try {
      const r = await fetch(`/api/p/${pid}/youtube`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      });
      const data = await r.json();
      if (!r.ok || data.ok === false) throw new Error(data.error || `Error ${r.status}`);
      stateEl.textContent = '⏳ Mulai mengunggah...';
      setTimeout(poll, 800);
    } catch (e) {
      stateEl.textContent = `⚠️ ${e.message}`;
      submit.disabled = false;
    }
  });
})();
