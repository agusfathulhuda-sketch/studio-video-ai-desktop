// Halaman Channel Harian. Harus sama dengan APP_VERSION di app.py.
const APP_VERSION = '2.37';
const $ = (s) => document.querySelector(s);

let state = null;     // jawaban terakhir /api/channel/state
let cur = null;       // tanggal yang sedang dilihat (YYYY-MM-DD)
let dirty = false;    // judul/deskripsi sedang diedit (jangan ditimpa saat refresh)
let shownMetaFor = '';
let timer = null;

const CHIP = { running: 'run', uploading: 'run', ready: 'ok', uploaded: 'ok', scheduled: 'ok', error: 'bad' };
const MODE_HINT = {
  approval: 'Mode: tunggu persetujuan. Video dibuat otomatis, kamu klik Upload.',
  auto: 'Mode: otomatis penuh. Video langsung diupload/dijadwalkan.',
  manual: 'Mode: hanya siapkan. Kamu upload sendiri lewat YouTube Studio.',
};

async function api(url, opts = {}) {
  const r = await fetch(url, opts);
  let data = {};
  try { data = await r.json(); } catch (e) { /* bukan JSON */ }
  if (!r.ok || data.ok === false) throw new Error(data.error || `Error ${r.status}`);
  return data;
}
const post = (url, body) => api(url, {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}),
});

function showError(msg) {
  const el = $('#ch-error');
  el.textContent = msg || '';
  el.hidden = !msg;
}

function fmtDate(ds) {
  const d = new Date(`${ds}T00:00:00`);
  return d.toLocaleDateString('id-ID', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
}

function fmtUtc(iso) {
  if (!iso) return '';
  return new Date(iso).toLocaleString('id-ID', { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' });
}

function schedule(ms) {
  clearTimeout(timer);
  timer = setTimeout(refresh, ms);
}

async function refresh() {
  try {
    state = await api('/api/channel/state');
  } catch (e) {
    showError(`Server tidak menjawab (${e.message}). Pastikan start.bat masih berjalan.`);
    schedule(10000);
    return;
  }
  if (!cur) {
    cur = state.today;
    $('#run-date').value = cur;
  }
  render();
  const busy = state.running || state.youtube.connect.state === 'waiting'
    || state.history.some((e) => e.status === 'running' || e.status === 'uploading');
  schedule(busy ? 2500 : 15000);
}

function entryFor(ds) {
  return (state?.history || []).find((e) => e.date === ds);
}

function render() {
  renderTop();
  renderDay();
  renderHistory();
  $('#ch-log').textContent = state.log || '(belum ada proses terjadwal)';
  if (state.bg_error) showError(state.bg_error);
}

function renderTop() {
  const sc = state.schedule || {};
  const s = state.settings;
  const tog = $('#sched-toggle');
  if (!sc.supported) {
    $('#sched-text').textContent = 'Hanya tersedia di Windows.';
    tog.hidden = true;
  } else if (sc.registered) {
    $('#sched-text').textContent = `Aktif · tiap hari ${s.run_time}` + (sc.next ? ` · berikutnya ${sc.next}` : '')
      + (sc.last ? ` · terakhir ${sc.last}` : '');
    tog.textContent = '⏸ Matikan jadwal';
  } else {
    $('#sched-text').textContent = s.enabled ? '⚠️ Jadwal hilang dari Windows. Klik Aktifkan lagi.' : 'Nonaktif';
    tog.textContent = `▶ Aktifkan (tiap hari ${s.run_time})`;
  }

  const yt = state.youtube;
  const hint = $('#yt-hint');
  const waiting = yt.connect.state === 'waiting';
  $('#yt-disconnect').hidden = !yt.connected || waiting;
  // selama menunggu login, tombolnya menjadi "Ulangi login" (mis. setelah Google menampilkan galat)
  $('#yt-connect').hidden = !waiting && (yt.connected || !yt.configured);
  $('#yt-connect').disabled = false;
  $('#yt-connect').textContent = waiting ? '↻ Ulangi login' : 'Hubungkan YouTube';
  if ($('#yt-add')) $('#yt-add').hidden = waiting || !yt.connected || !yt.configured;
  if ($('#yt-check')) $('#yt-check').hidden = waiting || !yt.connected || !!yt.channel;
  if ($('#yt-client-box')) {
    if (!yt.configured) $('#yt-client-box').open = true;   // belum ada client: isiannya langsung terlihat
    $('#yt-client-hint').textContent = yt.client_hint ? `· tersimpan (${yt.client_hint})` : '· belum diisi';
  }
  hint.textContent = '';
  // channel dari berkas token yang diunggah: bisa dipakai / diganti tanpa login ulang
  const accounts = yt.accounts || [];
  $('#yt-accounts').hidden = !accounts.length;
  const sel = $('#yt-account');
  const key = accounts.map((a) => a.id).join('|');
  if (sel.dataset.key !== key) {
    sel.dataset.key = key;
    sel.innerHTML = '';
    accounts.forEach((a) => sel.add(new Option(a.title, a.id)));
    if (yt.channel?.id && accounts.some((a) => a.id === yt.channel.id)) sel.value = yt.channel.id;
  }
  if (waiting) {
    $('#yt-text').textContent = 'Menunggu login di browser…';
    if (yt.connect.url) {
      const a = document.createElement('a');
      a.href = yt.connect.url;
      a.target = '_blank';
      a.textContent = 'Browser tidak terbuka? Klik di sini.';
      hint.appendChild(a);
    }
  } else if (yt.connected) {
    $('#yt-text').textContent = `✓ ${yt.channel?.title || 'Terhubung'}`;
    if (accounts.length > 1) hint.textContent = 'Mau upload ke channel lain? Pilih di atas lalu klik "Pakai channel ini".';
  } else if (!yt.configured && accounts.length) {
    $('#yt-text').textContent = 'Belum terhubung';
    hint.textContent = `Daftar channel berisi ${accounts.length} channel. Pilih channel-nya lalu klik "Pakai channel ini".`;
  } else if (!yt.configured) {
    $('#yt-text').textContent = 'Belum diatur';
    hint.textContent = 'Isi Client ID dan Client secret di bawah, lalu klik "Simpan & hubungkan".';
  } else {
    $('#yt-text').textContent = 'Belum terhubung';
  }
  if (!waiting && yt.connect.state === 'error') hint.textContent = `⚠️ ${yt.connect.error}`;
  else if (!waiting && yt.warning) hint.textContent = `⚠️ ${yt.warning}`;
  $('#run-hint').textContent = MODE_HINT[s.mode] || '';
  $('#run-now').disabled = !!state.running;
}

function renderDay() {
  const e = entryFor(cur);
  $('#day-title').textContent = fmtDate(cur) + (cur === state.today ? ' · hari ini' : '');
  const chip = $('#day-status');
  $('#day-empty').hidden = !!e;
  $('#day-body').hidden = !e;
  if (!e) {
    chip.textContent = '—';
    chip.className = 'chip';
    return;
  }
  chip.textContent = e.status_label || e.status;
  chip.className = `chip ${CHIP[e.status] || ''}`;

  const running = e.status === 'running' || e.status === 'uploading';
  $('#day-progress').hidden = e.status !== 'running';
  $('#bar').style.width = `${e.progress || 0}%`;
  $('#day-step').textContent = [e.step, e.status === 'running' ? e.job_message : ''].filter(Boolean).join(' · ');
  const msg = $('#day-message');
  msg.textContent = e.message || '';
  msg.hidden = !e.message;

  const ev = e.event;
  $('#day-event').hidden = !ev;
  if (ev) {
    $('#ev-year').textContent = ev.year <= 0 ? `${-ev.year} SM` : ev.year;
    $('#ev-headline').textContent = ev.headline || '';
    $('#ev-summary').textContent = ev.summary || ev.text || '';
    const src = $('#ev-source');
    src.href = ev.source_url || ev.page?.url || '#';
    src.textContent = `Wikipedia: ${ev.page?.title || ''}`;
    $('#ev-reason').textContent = ev.reason ? `· Alasan Claude: ${ev.reason}` : '';
  }

  $('#day-phone').classList.toggle('wide', !!e.wide);
  const video = $('#day-video');
  if (e.video_url) {
    if (video.getAttribute('src') !== e.video_url) video.src = e.video_url;
    video.hidden = false;
    $('#day-novideo').hidden = true;
  } else {
    video.removeAttribute('src');
    video.hidden = true;
    $('#day-novideo').hidden = false;
  }

  const meta = e.meta || {};
  if (!dirty || shownMetaFor !== cur) {
    $('#m-title').value = meta.title || '';
    $('#m-desc').value = meta.description || '';
    $('#m-tags').value = meta.tags || '';
    shownMetaFor = cur;
    dirty = false;
  }
  updateCount();
  const hasMeta = !!e.meta;
  ['#m-title', '#m-desc', '#m-tags', '#m-save', '#m-copy'].forEach((s) => { $(s).disabled = !hasMeta; });
  $('#m-remeta').disabled = !(e.pid || e.fid) || running;

  const res = $('#yt-result');
  res.hidden = !e.youtube;
  res.textContent = '';
  if (e.youtube) {
    const label = e.status === 'scheduled' ? `⏰ Terjadwal tayang ${fmtUtc(e.youtube.publish_at)} · ` : '✓ Terupload · ';
    res.append(label);
    if (e.youtube.url) {
      const a = document.createElement('a');
      a.href = e.youtube.url;
      a.target = '_blank';
      a.textContent = e.youtube.url;
      res.append(a);
    } else {
      res.append('(diupload manual)');
    }
  }

  const connected = state.youtube.connected;
  const show = (id, on) => { $(id).hidden = !on; };
  show('#a-upload', e.status === 'ready');
  $('#a-upload').disabled = !connected || !!state.running;
  $('#a-upload').title = connected ? '' : 'Hubungkan YouTube dulu';
  show('#a-manual', e.status === 'ready');
  show('#a-skip', e.status === 'ready' || e.status === 'error');
  show('#a-resume', e.status === 'error' && !!(e.pid || e.fid));
  show('#a-redo', !running);
  $('#a-redo').disabled = !!state.running;
  $('#a-resume').disabled = !!state.running;
  const proj = $('#a-project');
  proj.hidden = !e.project_url;
  if (e.project_url) proj.href = e.project_url;
  proj.textContent = e.is_film ? '🧊 Buka film (tata ulang)' : '✏️ Buka proyek';

  const s = state.settings;
  let uh = '';
  if (e.status === 'ready') {
    uh = s.mode === 'manual' || !connected
      ? 'Salin judul & deskripsi, download video dari halaman film/proyeknya, lalu upload lewat YouTube Studio. Setelah itu klik "Sudah kuupload manual".'
      : `Kalau diupload sebelum jam ${s.publish_time}, video dijadwalkan tayang jam ${s.publish_time}. Lewat dari jam itu, langsung tayang.`;
  }
  $('#upload-hint').textContent = uh;
}

function renderHistory() {
  const box = $('#hist');
  box.innerHTML = '';
  if (!state.history.length) {
    box.innerHTML = '<p class="hint">Belum ada.</p>';
    return;
  }
  state.history.forEach((e) => {
    const row = document.createElement('div');
    row.className = `hist-row${e.date === cur ? ' active' : ''}`;
    const d = document.createElement('span');
    d.className = 'h-date';
    d.textContent = new Date(`${e.date}T00:00:00`).toLocaleDateString('id-ID', { day: 'numeric', month: 'short', year: 'numeric' });
    const t = document.createElement('span');
    t.className = 'h-title';
    t.textContent = e.event ? `${e.event.year <= 0 ? `${-e.event.year} SM` : e.event.year} · ${e.event.headline}` : '(memilih peristiwa…)';
    const c = document.createElement('span');
    c.className = `chip ${CHIP[e.status] || ''}`;
    c.textContent = e.status_label || e.status;
    row.append(d, t, c);
    if (e.youtube?.url) {
      const a = document.createElement('a');
      a.href = e.youtube.url;
      a.target = '_blank';
      a.className = 'btn small';
      a.textContent = '▶ YouTube';
      a.addEventListener('click', (ev) => ev.stopPropagation());
      row.append(a);
    }
    row.addEventListener('click', () => selectDate(e.date));
    box.append(row);
  });
}

function selectDate(ds) {
  if (!ds) return;
  cur = ds;
  $('#run-date').value = ds;
  dirty = false;
  render();
  if ($('#cand-box').open) loadCandidates();
}

function updateCount() {
  $('#title-count').textContent = `${$('#m-title').value.length}/100`;
}

// ----------------------------------------------------------------------------- kandidat peristiwa
async function loadCandidates() {
  const box = $('#cand-list');
  box.innerHTML = '<p class="hint">Memuat dari Wikipedia…</p>';
  try {
    const data = await api(`/api/channel/candidates?date=${cur}`);
    box.innerHTML = '';
    data.items.forEach((c) => {
      const row = document.createElement('div');
      row.className = `cand${c.used ? ' used' : ''}`;
      const y = document.createElement('b');
      y.textContent = c.year;
      const t = document.createElement('span');
      t.textContent = `${c.selected ? '⭐ ' : ''}${c.text}`;
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'btn small';
      b.textContent = c.used ? 'Sudah dipakai' : 'Pakai ini';
      b.disabled = c.used;
      b.addEventListener('click', () => useCandidate(c));
      row.append(y, t, b);
      box.append(row);
    });
    if (!data.items.length) box.innerHTML = '<p class="hint">Tidak ada peristiwa.</p>';
  } catch (e) {
    box.innerHTML = '';
    const p = document.createElement('p');
    p.className = 'hint';
    p.textContent = `Gagal memuat: ${e.message}`;
    box.append(p);
  }
}

async function useCandidate(c) {
  const e = entryFor(cur);
  if (e && !confirm('Tanggal ini sudah punya video. Buat video baru dengan peristiwa ini?')) return;
  try {
    await post('/api/channel/run', { date: cur, key: c.key, force: true });
    showError('');
    $('#cand-box').open = false;
    setTimeout(refresh, 500);
  } catch (err) { showError(err.message); }
}

// ----------------------------------------------------------------------------- tombol
async function act(fn) {
  try {
    showError('');
    await fn();
  } catch (e) {
    showError(e.message);
  }
  setTimeout(refresh, 400);
}

$('#run-date').addEventListener('change', (ev) => selectDate(ev.target.value));

$('#run-now').addEventListener('click', () => act(async () => {
  const ds = $('#run-date').value || state.today;
  selectDate(ds);
  const e = entryFor(ds);
  let force = false;
  if (e && ['ready', 'uploaded', 'scheduled', 'skipped'].includes(e.status)) {
    if (!confirm('Tanggal ini sudah punya video. Buat ulang dengan peristiwa lain?')) return;
    force = true;
  }
  await post('/api/channel/run', { date: ds, force });
}));

$('#a-redo').addEventListener('click', () => act(async () => {
  if (!confirm('Buat video baru dengan peristiwa lain untuk tanggal ini? (Proyek lama tetap disimpan.)')) return;
  await post('/api/channel/run', { date: cur, force: true });
}));

$('#a-resume').addEventListener('click', () => act(() => post('/api/channel/run', { date: cur })));

async function saveMeta() {
  await post(`/api/channel/entry/${cur}`, {
    title: $('#m-title').value, description: $('#m-desc').value, tags: $('#m-tags').value,
  });
  dirty = false;
}

$('#m-save').addEventListener('click', () => act(saveMeta));
$('#m-remeta').addEventListener('click', () => act(async () => {
  if (dirty && !confirm('Editanmu akan diganti dengan isi dari format. Lanjut?')) return;
  dirty = false;
  await post(`/api/channel/entry/${cur}/remeta`);
}));
$('#m-copy').addEventListener('click', async () => {
  const text = `${$('#m-title').value}\n\n${$('#m-desc').value}\n\nTag: ${$('#m-tags').value}`;
  try {
    await navigator.clipboard.writeText(text);
    $('#m-copy').textContent = '✓ Tersalin';
    setTimeout(() => { $('#m-copy').textContent = '📋 Salin'; }, 1500);
  } catch (e) { showError('Tidak bisa menyalin otomatis. Blok teksnya lalu Ctrl+C.'); }
});
['#m-title', '#m-desc', '#m-tags'].forEach((s) => $(s).addEventListener('input', () => { dirty = true; updateCount(); }));

$('#a-upload').addEventListener('click', () => act(async () => {
  if (dirty) await saveMeta();
  if (!confirm(`Upload video ini ke channel "${state.youtube.channel?.title || 'YouTube'}"?`)) return;
  await post(`/api/channel/entry/${cur}/upload`);
}));
$('#a-manual').addEventListener('click', () => act(async () => {
  const url = prompt('Tempel link video YouTube-nya (boleh dikosongkan):', '');
  if (url === null) return;
  await post(`/api/channel/entry/${cur}/manual`, { url });
}));
$('#a-skip').addEventListener('click', () => act(async () => {
  if (!confirm('Lewati tanggal ini (tidak diupload)?')) return;
  await post(`/api/channel/entry/${cur}/skip`);
}));

$('#sched-toggle').addEventListener('click', () => act(async () => {
  const on = !state.schedule.registered;
  $('#sched-toggle').disabled = true;
  try {
    await post('/api/channel/schedule', { enabled: on });
  } finally {
    $('#sched-toggle').disabled = false;
  }
}));

$('#yt-connect').addEventListener('click', () => act(() => post('/api/youtube/connect', {
  restart: state.youtube.connect.state === 'waiting',
})));
$('#yt-add')?.addEventListener('click', () => act(() => post('/api/youtube/connect')));
$('#yt-check')?.addEventListener('click', () => act(async () => {
  $('#yt-check').disabled = true;
  try {
    await post('/api/youtube/check');
  } finally {
    $('#yt-check').disabled = false;
  }
}));

// Pengaturan video: tampilkan hanya isian yang dipakai jenis video terpilih. Untuk animasi 3D isiannya sama dengan
// formulir halaman Film 3D; sumber suara, kecepatan bicara, dan musik latar hanya dipakai jenis 2D.
const ONLY_2D = ['duration', 'style', 'visual_mode', 'art_style', 'image_quality', 'art_notes',
  'voice_provider', 'speed', 'bgm', 'bgm_volume'];
const ONLY_3D = ['film_gaya', 'film_teks_layar', 'film_format', 'film_detik', 'film_latar_min', 'film_kualitas',
  'film_efek_suara', 'film_musik', 'film_musik_volume', 'film_gerak_tokoh'];
function applyEngine() {
  const form = $('#ch-form');
  const engine = form?.elements.namedItem('engine');
  if (!engine) return;
  const is3d = engine.value !== '2d';
  const show = (names, on) => names.forEach((n) => {
    const box = form.querySelector(`[name="${n}"]`)?.closest('label');
    if (box) box.hidden = !on;
  });
  show(ONLY_2D, !is3d);
  show(ONLY_3D, is3d);
  // isian suara per sumber: film 3D selalu memakai ElevenLabs, jenis 2D mengikuti pilihan "Sumber suara"
  const provider = is3d ? 'elevenlabs' : form.elements.namedItem('voice_provider')?.value;
  form.querySelectorAll('[data-provider]').forEach((el) => { el.hidden = el.dataset.provider !== provider; });
  const hint = $('#ch-hint-3d');
  if (hint) hint.hidden = !is3d;
  const contoh = $('#ch-contoh-gaya');   // contoh gaya gambar: hanya untuk animasi 3D
  if (contoh) contoh.hidden = !is3d;
  const pustaka = $('#ch-pustaka');      // aset pustaka: hanya untuk animasi 3D
  if (pustaka) pustaka.hidden = !is3d;
}
$('#ch-form')?.elements.namedItem('engine')?.addEventListener('change', applyEngine);
$('#ch-form')?.elements.namedItem('voice_provider')?.addEventListener('change', applyEngine);
applyEngine();
// Client ID + Client secret diketik langsung: disimpan, lalu login Google dimulai (refresh token diambil aplikasi)
$('#yt-client-form')?.addEventListener('submit', async (ev) => {
  ev.preventDefault();
  const msg = $('#yt-client-msg');
  const btn = ev.target.querySelector('button[type="submit"]');
  btn.disabled = true;
  msg.textContent = 'Menyimpan…';
  try {
    const res = await post('/api/youtube/client', {
      client_id: $('#yt-client-id').value, client_secret: $('#yt-client-secret').value,
    });
    $('#yt-client-secret').value = '';
    msg.textContent = `✓ ${res.message}`;
  } catch (e) {
    msg.textContent = `⚠️ ${e.message}`;
  }
  btn.disabled = false;
  refresh();
});
$('#yt-use').addEventListener('click', () => act(async () => {
  const sel = $('#yt-account');
  if (!sel.value) return;
  const name = sel.options[sel.selectedIndex].text;
  if (!confirm(`Pakai channel "${name}" untuk semua upload dari aplikasi ini?`)) return;
  $('#yt-use').disabled = true;
  try {
    await post('/api/youtube/use', { id: sel.value });
  } finally {
    $('#yt-use').disabled = false;
  }
}));
// unggah berkas kredensial yang sudah dimiliki (isi berkas tidak pernah ditampilkan)
[['#yt-file-tokens', 'tokens'], ['#yt-file-client', 'client']].forEach(([id, kind]) => {
  $(id).addEventListener('change', async (ev) => {
    const file = ev.target.files[0];
    const msg = $('#yt-file-msg');
    if (!file) return;
    const fd = new FormData();
    fd.append('kind', kind);
    fd.append('file', file);
    msg.textContent = 'Menyimpan…';
    try {
      const res = await api('/api/youtube/file', { method: 'POST', body: fd });
      msg.textContent = `✓ ${res.message}`;
    } catch (e) {
      msg.textContent = `⚠️ ${e.message}`;
    }
    ev.target.value = '';
    refresh();
  });
});
$('#yt-disconnect').addEventListener('click', () => act(async () => {
  if (!confirm('Putuskan sambungan YouTube di komputer ini?')) return;
  await post('/api/youtube/disconnect');
}));

$('#cand-box').addEventListener('toggle', () => { if ($('#cand-box').open) loadCandidates(); });

$('#ch-form').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  const saved = $('#ch-saved');
  saved.textContent = 'Menyimpan…';
  try {
    await api('/api/channel/settings', { method: 'POST', body: new FormData(ev.target) });
    saved.textContent = 'Tersimpan ✓ (berlaku untuk video berikutnya)';
    showError('');
    refresh();
  } catch (e) {
    saved.textContent = '';
    showError(e.message);
  }
});

if (document.querySelector('meta[name="app-version"]')?.content !== APP_VERSION) {
  showError('Halaman ini dari server versi lama. Tutup aplikasinya lalu buka lagi (atau tutup jendela start.bat lalu jalankan ulang), kemudian tekan Ctrl+F5.');
}
refresh();
