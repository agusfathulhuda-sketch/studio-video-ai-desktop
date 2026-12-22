// Halaman proyek: aset, editor naskah/scene, tombol pipeline, polling status.

// Harus sama dengan APP_VERSION di app.py. Kalau beda, berarti yang menjawab masih server versi lama
// (halaman lama + JavaScript baru = tombol tidak berfungsi), jadi tampilkan peringatan yang jelas.
const APP_VERSION = '2.38';
(function checkVersion() {
  const pageVersion = document.querySelector('meta[name="app-version"]')?.content;
  if (pageVersion === APP_VERSION && document.getElementById('asset-upload')) return;
  const box = document.createElement('div');
  box.style.cssText = 'background:#5a1d22;color:#fff;padding:16px 20px;font:15px/1.5 system-ui,sans-serif;border-bottom:2px solid #ff5a5f';
  box.innerHTML = '<b>⚠️ Server yang sedang berjalan masih versi lama, jadi tombol di halaman ini tidak akan berfungsi.</b><br>' +
    'Tutup aplikasinya lalu buka lagi. Kalau memakai start.bat: tutup jendela hitamnya (atau tombol ■ Stop / ' +
    'Ctrl+C di terminal VS Code), lalu dobel-klik <b>start.bat</b>. Setelah itu muat ulang halaman ini (F5).';
  document.body.prepend(box);
  throw new Error('Server versi lama: halaman tidak cocok dengan JavaScript ini.');
})();

const root = document.querySelector('.project');
const pid = root.dataset.pid;
const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];

// Label field "Teks"/"Subteks" berbeda untuk tiap layout.
const TEXT_LABEL = {
  illustration: 'Label kecil di atas (opsional, maks 3 kata)',
  animation: 'Label kecil di atas (opsional, maks 3 kata)',
  asset: 'Label (mis. nama produk, opsional)',
  statement: 'Kalimat besar (maks 6 kata)',
  list: 'Judul daftar',
  stat: 'Angka (mis. 87%, 3x, 10.000+)',
  cta: 'Judul penutup',
};
const SUB_LABEL = {
  asset: 'Keterangan (mis. manfaat / harga, opsional)',
  statement: 'Baris kecil di bawahnya (opsional)',
  stat: 'Keterangan angka',
  cta: 'Teks tombol (mis. Link di bio 👇)',
};

let data = null;
let dirty = false;
let timer = null;

async function api(path, opts = {}) {
  const r = await fetch(`/api/p/${pid}${path}`, opts);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.error || `HTTP ${r.status}`);
  return body;
}

async function load({forceScript = false} = {}) {
  data = await api('');
  renderAssets(data.assets);
  if (forceScript || !dirty) renderScript(data.script);
  else updateThumbs();
  renderMedia(data.files);
  renderStatus(data.status); // terakhir, supaya tombol scene baru ikut dinonaktifkan saat proses jalan
  $('#stale').hidden = !(data.script && data.voice && data.voice_stale);
  if (data.status.running) startPolling();
}

// ------------------------------------------------------------------ status
function renderStatus(st) {
  const state = st.running ? 'running' : st.state || 'idle';
  const chip = $('#state');
  chip.textContent = {idle: 'siap', running: 'berjalan…', done: 'selesai', error: 'error'}[state] || state;
  chip.className = 'chip ' + ({running: 'run', done: 'ok', error: 'bad'}[state] || '');
  $('#message').textContent = st.message || '';
  $('#bar').style.width = `${st.running || state === 'done' ? st.progress || 0 : 0}%`;
  $('#bar').classList.toggle('err', state === 'error');
  $('#log').textContent = (st.log || []).join('\n');
  $$('[data-run], #revise, .regen').forEach((b) => (b.disabled = !!st.running));
}

function startPolling() {
  if (timer) return;
  timer = setInterval(async () => {
    const st = (await api('')).status;
    renderStatus(st);
    if (!st.running) {
      clearInterval(timer);
      timer = null;
      const changedScript = ['script', 'revise', 'all', 'images'].includes(st.step);
      if (changedScript && dirty && st.state === 'done' && ['script', 'revise'].includes(st.step)) {
        if (confirm('Claude sudah menulis naskah baru. Ganti isi editor (perubahanmu yang belum disimpan akan hilang)?')) dirty = false;
      }
      await load({forceScript: changedScript && !dirty});
    }
  }, 1500);
}

// ------------------------------------------------------------------ aset
function assetLabel(a) {
  return `${a.id} — ${a.note || a.name}`.slice(0, 60);
}

function renderAssets(list) {
  const box = $('#assets');
  box.innerHTML = '';
  if (!list.length) {
    box.innerHTML = '<p class="hint">Belum ada aset. Upload foto produk, screenshot, logo, atau klip video (opsional).</p>';
  }
  list.forEach((a) => {
    const el = document.createElement('div');
    el.className = 'asset';
    el.innerHTML = `<div class="a-thumb"><img alt=""><span class="a-id"></span>${a.kind === 'video' ? '<span class="a-kind">🎞️ video</span>' : ''}</div>
      <input class="a-note" placeholder="catatan untuk Claude">
      <button class="icon a-del" title="Hapus aset">✕</button>`;
    $('img', el).src = `${a.thumb_url}?v=${encodeURIComponent(a.file)}`;
    $('.a-id', el).textContent = a.id;
    $('.a-note', el).value = a.note || '';
    $('.a-note', el).title = a.name;
    $('.a-note', el).addEventListener('change', async (e) => {
      await api(`/assets/${a.id}`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({note: e.target.value})});
      a.note = e.target.value;
      refreshAssetSelects();
    });
    $('.a-del', el).addEventListener('click', async () => {
      if (!confirm(`Hapus aset ${a.id}? Scene yang memakainya akan memakai ilustrasi/teks.`)) return;
      try {
        await api(`/assets/${a.id}`, {method: 'DELETE'});
        await load();
      } catch (err) {
        alert(err.message);
      }
    });
    box.appendChild(el);
  });
  refreshAssetSelects();
}

function refreshAssetSelects() {
  $$('#scenes .scene').forEach((el) => fillAssetSelect($('.f-asset', el), $('.f-asset', el).value || el.dataset.asset || ''));
}

function fillAssetSelect(sel, value) {
  sel.innerHTML = '<option value="">— tidak ada —</option>';
  (data?.assets || []).forEach((a) => {
    const o = document.createElement('option');
    o.value = a.id;
    o.textContent = assetLabel(a);
    sel.appendChild(o);
  });
  sel.value = (data?.assets || []).some((a) => a.id === value) ? value : '';
}

$('#asset-upload').addEventListener('submit', async (e) => {
  e.preventDefault();
  const input = $('input[type=file]', e.target);
  if (!input.files.length) return;
  const btn = $('button', e.target);
  btn.disabled = true;
  btn.textContent = 'Mengupload…';
  try {
    const res = await api('/assets', {method: 'POST', body: new FormData(e.target)});
    if (res.errors && res.errors.length) alert('Sebagian file dilewati:\n' + res.errors.join('\n'));
    input.value = '';
    await load();
  } catch (err) {
    alert(err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = '⬆️ Upload';
  }
});

// ------------------------------------------------------------------ editor naskah
function renderScript(script) {
  const has = !!(script && script.scenes);
  $('#no-script').hidden = has;
  ['#script-meta', '#add-scene', '#revise-box', '#caption-box'].forEach((s) => ($(s).hidden = !has));
  const box = $('#scenes');
  box.innerHTML = '';
  if (!has) return;
  $('#title').textContent = script.title || data.settings.topic;
  $('#s-title').value = script.title || '';
  $('#s-voice').value = script.voice_instructions || '';
  $('#s-art').value = script.art_style || '';
  $('#s-caption').value = script.social_caption || '';
  const pal = script.palette || {};
  $('#p-bg').value = pal.bg || '#101326';
  $('#p-accent').value = pal.accent || '#ff6b4a';
  $('#p-highlight').value = pal.highlight || '#ffd166';
  $('#cast').innerHTML = '';
  (script.cast || []).forEach((m) => $('#cast').appendChild(castEl(m)));
  script.scenes.forEach((sc) => box.appendChild(sceneEl(sc)));
  renumber();
  updateThumbs();
  dirty = false;
}

function sceneEl(sc) {
  const el = $('#scene-tpl').content.firstElementChild.cloneNode(true);
  el.dataset.variant = sc.image_variant || 0;
  el.dataset.asset = sc.asset || '';
  el.dataset.prompt = sc.image_prompt || ''; // prompt saat terakhir disimpan (untuk thumbnail)
  $('.f-layout', el).value = sc.layout || 'statement';
  $('.f-narration', el).value = sc.narration || '';
  $('.f-highlight', el).value = (sc.highlight || []).join(', ');
  $('.f-prompt', el).value = sc.image_prompt || '';
  $('.f-motion', el).value = sc.motion || 'zoom_in';
  fillAssetSelect($('.f-asset', el), sc.asset || '');
  $('.f-astyle', el).value = sc.asset_style || 'hero';
  $('.f-text', el).value = sc.text || '';
  $('.f-subtext', el).value = sc.subtext || '';
  $('.f-items', el).value = (sc.items || []).map((it) => `${it.icon} ${it.label}`).join('\n');
  (sc.actors || []).forEach((a) => $('.actors', el).appendChild(actorEl(a)));
  $('.add-actor', el).onclick = () => {
    const first = actorNames()[0] || '';
    $('.actors', el).appendChild(actorEl({name: first, action: 'pop_in', position: 'center', size: 'medium', facing: 'right', cue: ''}));
    updateThumb(el);
    markDirty();
  };
  applyLayout(el);
  $('.f-layout', el).addEventListener('change', () => applyLayout(el));
  $('.f-asset', el).addEventListener('change', () => updateThumb(el));
  $('.up', el).onclick = () => { el.previousElementSibling && el.parentNode.insertBefore(el, el.previousElementSibling); renumber(); markDirty(); };
  $('.down', el).onclick = () => { el.nextElementSibling && el.parentNode.insertBefore(el.nextElementSibling, el); renumber(); markDirty(); };
  $('.del', el).onclick = () => { if (confirm('Hapus scene ini?')) { el.remove(); renumber(); markDirty(); } };
  $('.regen', el).onclick = async () => {
    if (!$('.f-prompt', el).value.trim()) return alert('Isi dulu prompt ilustrasinya.');
    const index = $$('#scenes .scene').indexOf(el);
    await run('images', {scene: index});
  };
  return el;
}

// ------------------------------------------------------------------ pemeran & aktor (animasi 2D)
function castNames() {
  return $$('#cast .c-name').map((i) => i.value.trim().toLowerCase()).filter(Boolean);
}

function actorNames() {
  const assets = (data?.assets || []).filter((a) => a.kind === 'image').map((a) => a.id);
  return [...castNames(), ...assets];
}

function fillActorSelect(sel, value) {
  sel.innerHTML = '';
  castNames().forEach((n) => sel.add(new Option(`🎭 ${n}`, n)));
  (data?.assets || []).filter((a) => a.kind === 'image').forEach((a) => sel.add(new Option(`📦 ${assetLabel(a)}`, a.id)));
  if (value && ![...sel.options].some((o) => o.value === value)) sel.add(new Option(`${value} (tidak ada)`, value));
  sel.value = value || sel.options[0]?.value || '';
}

function refreshActorSelects() {
  $$('.actor .ac-name').forEach((sel) => fillActorSelect(sel, sel.value));
}

function actorEl(a) {
  const el = $('#actor-tpl').content.firstElementChild.cloneNode(true);
  fillActorSelect($('.ac-name', el), a.name);
  $('.ac-action', el).value = a.action || 'pop_in';
  $('.ac-pos', el).value = a.position || 'center';
  $('.ac-size', el).value = a.size || 'medium';
  $('.ac-facing', el).value = a.facing || 'right';
  $('.ac-cue', el).value = a.cue || '';
  $('.ac-del', el).onclick = () => {
    const scene = el.closest('.scene');
    el.parentNode.removeChild(el);
    if (scene) updateThumb(scene);
    markDirty();
  };
  $('.ac-name', el).addEventListener('change', () => {
    const scene = el.closest('.scene');
    if (scene) updateThumb(scene);
  });
  return el;
}

function castEl(m) {
  const el = $('#cast-tpl').content.firstElementChild.cloneNode(true);
  el.dataset.variant = m.sprite_variant || 0;
  $('.c-name', el).value = m.name || '';
  $('.c-desc', el).value = m.description || '';
  const src = (data.sprites || {})[m.name];
  const img = $('img', el);
  img.hidden = !src;
  if (src) img.src = src;
  $('.c-ph', el).hidden = !!src;
  $('.c-name', el).addEventListener('change', refreshActorSelects);
  $('.c-regen', el).onclick = async () => {
    const name = $('.c-name', el).value.trim().toLowerCase();
    if (!name || !$('.c-desc', el).value.trim()) return alert('Isi dulu nama dan deskripsi pemerannya.');
    await run('images', {sprite: name});
  };
  $('.c-del', el).onclick = () => {
    if (!confirm('Hapus pemeran ini? Aktor yang memakainya akan dilewati saat render.')) return;
    el.parentNode.removeChild(el);
    refreshActorSelects();
    markDirty();
  };
  return el;
}

$('#add-cast').addEventListener('click', () => {
  $('#cast').appendChild(castEl({name: '', description: ''}));
  markDirty();
});

function applyLayout(el) {
  const layout = $('.f-layout', el).value;
  $$('[data-for]', el).forEach((f) => (f.hidden = !f.dataset.for.split(' ').includes(layout)));
  $('.l-text', el).textContent = TEXT_LABEL[layout] || 'Teks';
  $('.l-sub', el).textContent = SUB_LABEL[layout] || 'Subteks';
  el.dataset.layout = layout;
}

function updateThumbs() {
  $$('#scenes .scene').forEach((el) => updateThumb(el));
}

function updateThumb(el) {
  const i = $$('#scenes .scene').indexOf(el);
  const src = (data.images || [])[i];
  const prompt = $('.f-prompt', el).value.trim();
  const fresh = src && prompt === el.dataset.prompt;
  const img = $('.t-img', el);
  img.hidden = !fresh;
  if (fresh && img.dataset.src !== src) { img.src = src; img.dataset.src = src; }
  $('.t-ph', el).hidden = !!fresh;
  $('.t-ph', el).textContent = prompt ? 'Ilustrasi belum dibuat' : 'Tanpa ilustrasi (latar gradasi)';
  const layout = $('.f-layout', el).value;
  const ai = $('.t-asset', el);
  let overlay = null;
  if (layout === 'animation') {
    const first = $('.actor .ac-name', el)?.value;
    overlay = (data.sprites || {})[first] || (data.assets || []).find((a) => a.id === first)?.thumb_url || null;
  } else if (['asset', 'cta'].includes(layout)) {
    overlay = (data.assets || []).find((a) => a.id === $('.f-asset', el).value)?.thumb_url || null;
  }
  ai.hidden = !overlay;
  if (overlay) ai.src = overlay;
  $('.regen', el).hidden = !prompt;
}

function renumber() {
  $$('#scenes .scene').forEach((el, i) => ($('.num', el).textContent = `Scene ${i + 1}`));
}

function markDirty() { dirty = true; }

function parseItems(text) {
  return text.split('\n').map((line) => line.trim()).filter(Boolean).map((line) => {
    const [first, ...rest] = line.split(/\s+/);
    if (rest.length && !/[\p{L}\p{N}]/u.test(first)) return {icon: first, label: rest.join(' ')};
    return {icon: '•', label: line};
  });
}

function collectScript() {
  const scenes = $$('#scenes .scene').map((el) => {
    const sc = {
      narration: $('.f-narration', el).value.trim(),
      highlight: $('.f-highlight', el).value.split(',').map((s) => s.trim()).filter(Boolean),
      layout: $('.f-layout', el).value,
      image_prompt: $('.f-prompt', el).value.trim(),
      motion: $('.f-motion', el).value,
      asset: $('.f-asset', el).value,
      asset_style: $('.f-astyle', el).value,
      text: $('.f-text', el).value.trim(),
      subtext: $('.f-subtext', el).value.trim(),
      items: parseItems($('.f-items', el).value),
      actors: $$('.actor', el).map((a) => ({
        name: $('.ac-name', a).value,
        action: $('.ac-action', a).value,
        position: $('.ac-pos', a).value,
        size: $('.ac-size', a).value,
        facing: $('.ac-facing', a).value,
        cue: $('.ac-cue', a).value.trim(),
      })).filter((a) => a.name),
    };
    const variant = Number(el.dataset.variant || 0);
    if (variant > 0) sc.image_variant = variant;
    return sc;
  });
  return {
    title: $('#s-title').value.trim(),
    art_style: $('#s-art').value.trim(),
    palette: {bg: $('#p-bg').value, accent: $('#p-accent').value, highlight: $('#p-highlight').value},
    cast: $$('#cast .cast').map((c) => {
      const m = {name: $('.c-name', c).value.trim().toLowerCase(), description: $('.c-desc', c).value.trim()};
      const v = Number(c.dataset.variant || 0);
      if (v > 0) m.sprite_variant = v;
      return m;
    }).filter((m) => m.name && m.description),
    voice_instructions: $('#s-voice').value.trim(),
    social_caption: $('#s-caption').value,
    scenes,
  };
}

async function saveScript({quiet = false} = {}) {
  const script = collectScript();
  const res = await api('/script', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(script)});
  dirty = false;
  $('#stale').hidden = !res.voice_stale || !data.voice;
  if (!quiet) flash($('#save-script'), 'Tersimpan ✓');
  await load({forceScript: true}); // tampilkan versi yang sudah dirapikan server + thumbnail terbaru
  return res;
}

// ------------------------------------------------------------------ media
function renderMedia(files) {
  const video = $('#video');
  if (files['final.mp4']) {
    const src = `/files/${pid}/final.mp4?t=${files['final.mp4']}`;
    if (video.dataset.src !== src) { video.src = src; video.dataset.src = src; }
    video.hidden = false;
    $('#no-video').hidden = true;
    const dl = $('#download');
    dl.href = `/files/${pid}/final.mp4?download=1&t=${files['final.mp4']}`;
    dl.setAttribute('download', `${pid}.mp4`);
    dl.hidden = false;
  }
  const audio = $('#audio');
  if (files['voice.wav']) {
    const src = `/files/${pid}/voice.wav?t=${files['voice.wav']}`;
    if (audio.dataset.src !== src) { audio.src = src; audio.dataset.src = src; }
    audio.hidden = false;
    $('#no-audio').hidden = true;
  }
}

// ------------------------------------------------------------------ aksi
async function run(step, body) {
  try {
    if (step === 'script' && data.script && !confirm('Susun ulang naskah dari awal? Naskah sekarang akan diganti.')) return;
    if (dirty && step !== 'script') await saveScript({quiet: true});
    await api(`/run/${step}`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body || {})});
    startPolling();
  } catch (e) {
    alert(e.message);
  }
}

function flash(btn, text) {
  const old = btn.textContent;
  btn.textContent = text;
  setTimeout(() => (btn.textContent = old), 1500);
}

$$('[data-run]').forEach((b) => b.addEventListener('click', () => run(b.dataset.run)));
$('#save-script').addEventListener('click', () => saveScript().catch((e) => alert(e.message)));
$('#revise').addEventListener('click', () => run('revise', {feedback: $('#feedback').value}));
$('#add-scene').addEventListener('click', () => {
  $('#scenes').appendChild(sceneEl({narration: '', highlight: [], layout: 'illustration', image_prompt: '', motion: 'zoom_in'}));
  renumber();
  updateThumbs();
  markDirty();
});
$('#copy-caption').addEventListener('click', async () => {
  await navigator.clipboard.writeText($('#s-caption').value);
  flash($('#copy-caption'), 'Tersalin ✓');
});
document.addEventListener('input', (e) => {
  if (e.target.closest('#scenes, #script-meta, #caption-box')) markDirty();
  const scene = e.target.closest('.scene');
  if (scene && e.target.classList.contains('f-prompt')) updateThumb(scene);
});
document.addEventListener('change', (e) => {
  if (e.target.closest('#scenes, #script-meta')) markDirty();
});
window.addEventListener('beforeunload', (e) => { if (dirty) { e.preventDefault(); e.returnValue = ''; } });

$('#settings-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const btn = e.target.querySelector('button.primary');
  try {
    await api('/settings', {method: 'POST', body: new FormData(e.target)});
    flash(btn, 'Tersimpan ✓');
  } catch (err) {
    alert(err.message);
  }
});

load({forceScript: true}).catch((e) => alert(e.message));
