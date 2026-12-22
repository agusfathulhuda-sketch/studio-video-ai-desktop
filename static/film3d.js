// Halaman film 3D: status pekerjaan, video hasil, daftar adegan + catatan, tombol Tata ulang, riwayat.
// Harus sama dengan APP_VERSION di app.py.
const APP_VERSION = '2.37';
const root = document.querySelector('.film');
const fid = root.dataset.fid;
const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
const DRAFT_KEY = `film3d-catatan-${fid}`;

let film = null;         // jawaban terakhir /api/film3d/<id>
let timer = null;
let version = '';        // '' = video terbaru, selain itu nama berkas versi lama
let stopAt = null;       // batas putar saat "putar adegan ini"
let selfSeek = 0;

async function api(path = '', opts = {}) {
  const r = await fetch(`/api/film3d/${fid}${path}`, opts);
  const body = await r.json().catch(() => ({}));
  if (!r.ok || body.ok === false) throw new Error(body.error || `HTTP ${r.status}`);
  return body;
}
const post = (path, body) => api(path, {
  method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body || {}),
});

function showError(msg) {
  const el = $('#film-error');
  el.textContent = msg || '';
  el.hidden = !msg;
}

const clock = (t) => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, '0')}`;

// ------------------------------------------------------------------ catatan yang sedang ditulis (disimpan di browser)
function readDraft() {
  try { return JSON.parse(localStorage.getItem(DRAFT_KEY) || '{}') || {}; } catch (e) { return {}; }
}
function collectNotes() {
  const adegan = {};
  $$('#scenes .f-scene').forEach((el) => {
    const v = $('.f-note', el).value.trim();
    if (v) adegan[el.dataset.n] = v;
  });
  return {umum: $('#notes').value.trim(), adegan, izinkan_narasi: $('#allow-narration').checked};
}
function saveDraft() {
  try { localStorage.setItem(DRAFT_KEY, JSON.stringify(collectNotes())); } catch (e) { /* penyimpanan browser mati */ }
}
function clearDraft() {
  try { localStorage.removeItem(DRAFT_KEY); } catch (e) { /* abaikan */ }
  $('#notes').value = '';
  $('#allow-narration').checked = false;
  $$('#scenes .f-note').forEach((t) => { t.value = ''; grow(t); });
}
function grow(t) {
  t.style.height = 'auto';
  t.style.height = `${Math.max(t.scrollHeight + 2, 38)}px`;
}

// ------------------------------------------------------------------ status
function renderStatus() {
  const st = film.status;
  const state = st.running ? 'running' : st.state || 'idle';
  const chip = $('#state');
  const menjeda = !!st.running && !!st.pausing;
  chip.textContent = menjeda ? 'menjeda…'
    : {idle: 'siap', running: 'berjalan…', done: 'selesai', error: 'error', paused: 'dijeda'}[state] || state;
  chip.className = 'chip ' + ({running: 'run', done: 'ok', error: 'bad'}[state] || '');
  $('#message').textContent = st.message || '';
  $('#elapsed').textContent = st.running && st.started
    ? `· sudah ${Math.max(0, Math.round((Date.now() / 1000 - st.started) / 60))} menit` : '';
  $('#bar').style.width = `${st.running || state === 'done' || state === 'paused' ? st.progress || 0 : 0}%`;
  $('#bar').classList.toggle('err', state === 'error');
  const log = $('#log');
  const atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 20;
  log.textContent = (st.log || []).join('\n');
  if (atEnd) log.scrollTop = log.scrollHeight;

  const other = film.sibuk && film.sibuk !== fid ? film.sibuk : '';
  const complete = !!(film.video && film.video.lengkap);
  const blocked = !!st.running || !!other || !film.blender;
  $('#resume').hidden = !!st.running || complete;   // film utuh: tidak ada yang perlu dilanjutkan
  $('#resume').disabled = blocked;
  const jeda = $('#jeda');
  if (jeda) {   // hanya selama film ini diproses server ini (server lama belum mengenal jeda: tombolnya tetap tersembunyi)
    jeda.hidden = !(st.running && film.bisa_jeda);
    jeda.textContent = menjeda ? '↩ Batalkan jeda' : '⏸ Jeda';
    jeda.dataset.batal = menjeda ? '1' : '';
  }
  $('#restage').disabled = blocked || !complete;
  $('#rerender').disabled = blocked || !film.scenes.length;
  if ($('#sound-apply')) {
    $('#sound-apply').disabled = blocked || !complete;
    $('#sound-apply').title = complete ? '' : 'Bisa dipakai setelah videonya jadi';
  }
  $('#restage').title = complete ? '' : 'Bisa dipakai setelah render pertama selesai';
  if (!film.blender) showError('Blender belum ada di folder "blender" proyek ini, jadi film belum bisa dirender.');
  else if (other && !st.running) showError(`Film lain (${other}) masih diproses. Tombol di halaman ini aktif lagi setelah film itu selesai.`);
  else if ($('#film-error').dataset.auto !== '0') showError('');
  renderAuto(complete);
}

// ------------------------------------------------------------------ lanjut otomatis (izin film ini)
function renderAuto(complete) {
  const box = $('#auto-izin');
  if (!box || !film.antrean) return;
  if (document.activeElement !== box) box.checked = !!film.otomatis;
  let note = '';
  if (complete) note = '(film ini sudah selesai)';
  else if (!film.antrean.aktif) note = '(mode Lanjut otomatis sedang mati: nyalakan di halaman Semua film)';
  else if (!film.otomatis) note = '';
  else if (film.status.state === 'paused' && !film.status.running) note = '(sedang dijeda: baru diteruskan setelah kamu klik Lanjutkan)';
  else if (film.antrean.gagal) note = '(dilewati antrean karena tadi gagal: klik Lanjutkan setelah masalahnya beres)';
  else if (!film.status.running) note = '(menunggu giliran)';
  $('#auto-note').textContent = note;
}
$('#auto-izin')?.addEventListener('change', async (ev) => {
  const box = ev.target;
  try {
    const r = await fetch(`/api/film3d/${fid}/otomatis`, {
      method: 'POST', headers: {'Content-Type': 'application/json', 'X-Studio': '1'},
      body: JSON.stringify({izin: box.checked}),
    });
    const body = await r.json().catch(() => ({}));
    if (!r.ok || body.ok === false) throw new Error(body.error || `HTTP ${r.status}`);
    box.blur();
    await load();
  } catch (e) {
    box.checked = !box.checked;
    $('#film-error').dataset.auto = '0';
    showError(e.message);
  }
});
$('#prompt-salin')?.addEventListener('click', async (ev) => {
  try {
    await navigator.clipboard.writeText($('#prompt-awal').textContent);
    ev.target.textContent = '✓ Tersalin';
  } catch (e) {
    const sel = getSelection();
    sel.removeAllRanges();
    const range = document.createRange();
    range.selectNodeContents($('#prompt-awal'));
    sel.addRange(range);   // tidak bisa menyalin sendiri: teksnya dipilihkan, tinggal Ctrl+C
  }
});

// ------------------------------------------------------------------ video
function renderMedia() {
  const video = $('#video');
  const box = $('#version-box');
  const sel = $('#version');
  const names = film.versi.map((v) => v.nama);
  if (version && !names.includes(version)) version = '';
  const wanted = ['', ...names].join('|');
  if (sel.dataset.list !== wanted) {
    sel.dataset.list = wanted;
    sel.innerHTML = '';
    sel.add(new Option('Terbaru', ''));
    film.versi.forEach((v) => sel.add(new Option(`Versi lama: ${v.nama}`, v.nama)));
  }
  sel.value = version;
  box.hidden = !names.length || !film.video;
  let src = '';
  if (version) src = film.versi.find((v) => v.nama === version).url;
  else if (film.video) src = `${film.video.url}?v=${film.video.v}`;
  if (!src) return;
  if (video.dataset.src !== src) {
    const first = film.scenes[0];
    if (first && first.poster) video.poster = first.poster;   // gambar awal, supaya pemutar tidak hitam
    video.src = src;
    video.dataset.src = src;
  }
  video.hidden = false;
  $('#no-video').hidden = true;
  const dl = $('#download');
  dl.href = src + (src.includes('?') ? '&' : '?') + 'download=1';
  dl.setAttribute('download', `${fid}${version ? '_' + version.replace(/\.mp4$/, '') : ''}.mp4`);
  dl.hidden = false;
}

function playScene(s) {
  if (s.mulai === null) return;
  const video = $('#video');
  if (video.hidden) return;
  if (version) {   // waktu adegan mengikuti video terbaru
    version = '';
    renderMedia();
  }
  const go = () => {
    selfSeek = Date.now();
    stopAt = s.selesai;
    video.currentTime = s.mulai + 0.02;
    video.play().catch(() => {});
    video.scrollIntoView({behavior: 'smooth', block: 'nearest'});
  };
  if (video.readyState >= 1) go();
  else video.addEventListener('loadedmetadata', go, {once: true});
}

// ------------------------------------------------------------------ daftar adegan
function renderScenes() {
  const box = $('#scenes');
  const list = film.scenes;
  $('#no-scenes').hidden = !!list.length;
  $('#restage-form').hidden = !list.length;
  if (box.children.length !== list.length) {
    const draft = readDraft();
    box.innerHTML = '';
    list.forEach((s) => {
      const el = $('#f-scene-tpl').content.firstElementChild.cloneNode(true);
      el.dataset.n = s.n;
      const note = $('.f-note', el);
      note.value = (draft.adegan || {})[s.n] || '';
      note.addEventListener('input', () => { grow(note); saveDraft(); });
      $('.f-poster', el).addEventListener('click', () => playScene(film.scenes[s.n - 1]));
      box.appendChild(el);
      grow(note);
    });
    if (draft.umum && !$('#notes').value) $('#notes').value = draft.umum;
    if (draft.izinkan_narasi) $('#allow-narration').checked = true;
  }
  list.forEach((s, i) => {
    const el = box.children[i];
    const chapter = $('.f-chapter', el);   // video panjang: adegan pertama tiap bab diberi judul babnya
    if (chapter) {                         // (halaman dari server versi lama belum punya bagian ini)
      chapter.hidden = !s.bab;
      chapter.textContent = s.bab ? `Bab ${s.bab}${s.bab_judul ? ' · ' + s.bab_judul : ''}` : '';
    }
    $('.num', el).textContent = `Adegan ${s.n}`;
    const klip = s.klip ? `🎥 video asli ${s.klip.id}${s.klip.asli ? ' (suara asli)' : ''}` : '';
    $('.f-time', el).textContent = [s.mulai === null ? '' : `${clock(s.mulai)} – ${clock(s.selesai)}`
      + (s.figuran ? ` · ${s.figuran} figuran` : ''), klip].filter(Boolean).join(' · ');
    $('.f-narration', el).textContent = s.narasi || (s.klip && s.klip.asli ? '(narator diam: suara asli video)' : '');
    $('.f-narration', el).title = s.bukti ? `Yang seharusnya terlihat: ${s.bukti}` : '';
    const bunyi = $('.f-bunyi', el);       // efek suara adegan ini (halaman dari server versi lama belum punya)
    if (bunyi) {
      const names = film.efek_suara ? (s.bunyi || []) : [];
      bunyi.hidden = !names.length;
      bunyi.textContent = names.length ? `🔊 ${names.map((n) => n.replace(/_/g, ' ')).join(' · ')}` : '';
    }
    const img = $('.f-poster img', el);
    if (s.poster && img.dataset.src !== s.poster) { img.src = s.poster; img.dataset.src = s.poster; }
    img.hidden = !s.poster;
    const chip = $('.f-chip', el);
    chip.hidden = s.jadi;
    chip.textContent = film.status.running ? 'menunggu render' : 'belum dirender';
    chip.className = 'chip f-chip ' + (film.status.running ? 'run' : '');
    const eng = $('.f-engine', el);
    const wanted = s.jadi ? s.catatan_mesin.join('\n') : '';
    if (eng.dataset.text !== wanted) {
      eng.dataset.text = wanted;
      eng.innerHTML = '';
      (s.jadi ? s.catatan_mesin : []).forEach((m) => {
        const li = document.createElement('li');
        li.textContent = m;
        eng.appendChild(li);
      });
    }
    eng.hidden = !wanted;
  });
}

// ------------------------------------------------------------------ upload ke YouTube
const ytForm = $('#yt-form');
const Y = (name) => (ytForm ? ytForm.elements.namedItem(name) : null);
let ytFilled = false;
let ytTimer = null;
let ytJumped = false;

function renderYoutube() {
  const panel = $('#yt-panel');
  if (!panel || !ytForm) return;   // halaman dari server versi lama
  const complete = !!(film.video && film.video.lengkap);
  panel.hidden = !complete;
  if (!complete) return;
  if (!ytJumped && window.location.hash === '#yt-panel') {   // datang dari jalan pintas di Channel Harian
    ytJumped = true;
    setTimeout(() => panel.scrollIntoView({ behavior: 'smooth', block: 'start' }), 150);
  }
  if (!ytFilled && film.youtube_awal) {   // isi awal judul/deskripsi/tag, sekali saja (boleh diedit)
    ytFilled = true;
    Y('title').value = film.youtube_awal.title || '';
    Y('description').value = film.youtube_awal.description || '';
    Y('tags').value = film.youtube_awal.tags || '';
    $('#yt-count').textContent = `${Y('title').value.length}/100`;
  }
  const connected = film.youtube_channel !== null && film.youtube_channel !== undefined;
  $('#yt-channel').textContent = connected ? (film.youtube_channel || 'terhubung') : 'belum terhubung';
  const st = film.youtube || {};
  const el = $('#yt-state');
  const badge = $('#yt-badge');
  el.textContent = '';
  badge.hidden = st.state !== 'done';
  $('#yt-submit').disabled = !connected || st.state === 'uploading' || !!film.status.running;
  if (st.state === 'uploading') {
    el.textContent = `⏳ ${st.message || 'Mengunggah...'} (${st.progress || 0}%)`;
    clearTimeout(ytTimer);
    ytTimer = setTimeout(async () => { try { film = await api(); render(); } catch (e) { /* coba lagi nanti */ } }, 2000);
  } else if (st.state === 'done') {
    const when = st.publish_at
      ? new Date(st.publish_at).toLocaleString('id-ID', {day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit'}) : '';
    badge.textContent = when ? 'terjadwal' : 'terupload';
    badge.className = 'chip ok';
    el.append(when ? `⏰ Terjadwal tayang ${when} · ` : '✓ Terupload · ');
    const a = document.createElement('a');
    a.href = st.url;
    a.target = '_blank';
    a.textContent = st.url;
    el.append(a);
    if (st.warning) el.append(` · ⚠️ ${st.warning}`);
  } else if (st.state === 'error') {
    el.textContent = `⚠️ ${st.message}`;
  } else if (!connected) {
    el.textContent = 'Hubungkan YouTube dulu di halaman Channel Harian.';
  }
}

if (ytForm) {
  Y('title').addEventListener('input', () => { $('#yt-count').textContent = `${Y('title').value.length}/100`; });
  ytForm.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const when = Y('publish_at').value;
    const st = film.youtube || {};
    if (st.state === 'done' && !confirm('Film ini sudah pernah diupload. Upload lagi sebagai video baru?')) return;
    const ask = when
      ? `Upload ke channel "${film.youtube_channel || 'YouTube'}" dan jadwalkan tayang ${new Date(when).toLocaleString('id-ID')}?`
      : `Upload ke channel "${film.youtube_channel || 'YouTube'}" sekarang?`;
    if (!confirm(ask)) return;
    $('#yt-submit').disabled = true;
    try {
      await post('/youtube', {
        title: Y('title').value, description: Y('description').value, tags: Y('tags').value,
        privacy: Y('privacy').value, category_id: Y('category_id').value, synthetic: Y('synthetic').checked,
        publish_at: when,
      });
      film = await api();
      render();
    } catch (e) {
      $('#yt-state').textContent = `⚠️ ${e.message}`;
      $('#yt-submit').disabled = false;
    }
  });
}

// ------------------------------------------------------------------ riwayat
const H_STATUS = {
  berjalan: ['berjalan…', 'run'], render: ['merender…', 'run'], selesai: ['selesai', 'ok'],
  gagal: ['gagal', 'bad'], tanpa_perubahan: ['tidak ada yang berubah', ''],
};

function renderHistory() {
  const list = film.riwayat;
  $('#history-panel').hidden = !list.length;
  const box = $('#history');
  const key = JSON.stringify(list);
  if (box.dataset.key === key) return;
  box.dataset.key = key;
  box.innerHTML = '';
  list.forEach((h) => {
    const el = document.createElement('div');
    el.className = 'f-hist';
    const when = new Date(h.waktu * 1000).toLocaleString('id-ID', {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'});
    const [label, cls] = H_STATUS[h.status] || [h.status || '', ''];
    el.innerHTML = `<div class="f-hist-head"><b></b><span class="chip ${cls}"></span><span class="spacer"></span></div>
      <span class="group-label">Catatanmu</span><p class="f-hist-notes"></p>`;
    $('b', el).textContent = `Tata ulang ke-${h.id} · ${when}`;
    $('.chip', el).textContent = label;
    $('.f-hist-notes', el).textContent = h.catatan || '';
    const head = $('.f-hist-head', el);
    const reuse = document.createElement('button');
    reuse.className = 'btn small';
    reuse.textContent = '↩︎ Pakai lagi catatan ini';
    reuse.addEventListener('click', () => {
      const t = $('#notes');
      t.value = (t.value.trim() ? t.value.trim() + '\n' : '') + (h.catatan || '');
      saveDraft();
      t.focus();
    });
    head.appendChild(reuse);
    if (h.galat) {
      const p = document.createElement('p');
      p.className = 'f-hist-err';
      p.textContent = h.galat;
      el.appendChild(p);
    }
    if ((h.ringkasan || []).length) {
      const lab = document.createElement('span');
      lab.className = 'group-label';
      lab.textContent = 'Yang diubah Claude';
      const ul = document.createElement('ul');
      ul.className = 'f-hist-sum';
      h.ringkasan.forEach((line) => {
        const li = document.createElement('li');
        li.textContent = line;
        ul.appendChild(li);
      });
      el.append(lab, ul);
    }
    const facts = [];
    if ((h.berubah || []).length) facts.push(`Adegan yang dirender ulang: ${h.berubah.join(', ')}`);
    if ((h.benda || []).length) facts.push(`Benda dirancang ulang: ${h.benda.join(', ')}`);
    if ((h.narasi || []).length) facts.push(`Suara dibuat ulang untuk adegan: ${h.narasi.join(', ')}`);
    if ((h.teks || []).length) facts.push(`Teks di layar diubah di adegan: ${h.teks.join(', ')} (tanpa render ulang)`);
    if ((h.bunyi || []).length) facts.push(`Efek suara diubah di adegan: ${h.bunyi.join(', ')} (tanpa render ulang)`);
    if (facts.length) {
      const p = document.createElement('p');
      p.className = 'hint small';
      p.textContent = facts.join(' · ');
      el.appendChild(p);
    }
    if (h.versi && film.versi.some((v) => v.nama === h.versi)) {
      const b = document.createElement('button');
      b.className = 'btn small';
      b.textContent = '▶ Tonton versi sebelum tata ulang ini';
      b.addEventListener('click', () => {
        version = h.versi;
        stopAt = null;
        renderMedia();
        $('#video').scrollIntoView({behavior: 'smooth', block: 'nearest'});
      });
      el.appendChild(b);
    }
    box.appendChild(el);
  });
}

// ------------------------------------------------------------------ muat & polling
function render() {
  $('#title').textContent = film.judul;
  root.classList.toggle('is-wide', film.format === 'mendatar');   // pemutar & gambar adegan mengikuti bentuk layar
  if ($('#restage-long')) $('#restage-long').hidden = !film.bab;
  renderScenes();
  renderMedia();
  renderHistory();
  renderStatus();
  renderYoutube();
}

async function load() {
  film = await api();
  render();
  if (film.status.running) startPolling();
}

function startPolling() {
  if (timer) return;
  timer = setInterval(async () => {
    try {
      film = await api();
    } catch (e) {
      return;   // server sedang sibuk / dimatikan: coba lagi di putaran berikutnya
    }
    render();
    if (!film.status.running) {
      clearInterval(timer);
      timer = null;
      // tanda di judul tab supaya kelihatan dari tab lain bahwa prosesnya sudah berhenti
      document.title = `${{done: '✅', paused: '⏸'}[film.status.state] || '⚠️'} ${film.judul} · Film 3D`;
    }
  }, 2000);
}

async function run(mode, body) {
  $('#film-error').dataset.auto = '1';
  showError('');
  try {
    await post(`/run/${mode}`, body);
    version = '';
    await load();
    return true;
  } catch (e) {
    $('#film-error').dataset.auto = '0';
    showError(e.message);
    return false;
  }
}

// ------------------------------------------------------------------ tombol
$('#resume').addEventListener('click', () => run('lanjut'));

$('#jeda')?.addEventListener('click', async (ev) => {
  const btn = ev.currentTarget;
  btn.disabled = true;
  $('#film-error').dataset.auto = '1';
  showError('');
  try {
    const r = await fetch(`/api/film3d/${fid}/jeda`, {
      method: 'POST', headers: {'Content-Type': 'application/json', 'X-Studio': '1'},
      body: JSON.stringify({batal: btn.dataset.batal === '1'}),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok || d.ok === false) throw new Error(d.error || `HTTP ${r.status}`);
  } catch (e) {
    $('#film-error').dataset.auto = '0';
    showError(e.message);
  }
  btn.disabled = false;
  try { film = await api(); render(); if (film.status.running) startPolling(); } catch (e) { /* putaran berikutnya */ }
});

$('#restage').addEventListener('click', async () => {
  const notes = collectNotes();
  if (!notes.umum && !Object.keys(notes.adegan).length) {
    $('#film-error').dataset.auto = '0';
    showError('Tulis dulu bagian mana yang perlu dibenahi (di kotak adegannya atau di catatan umum).');
    $('#film-error').scrollIntoView({behavior: 'smooth', block: 'center'});
    return;
  }
  if (notes.izinkan_narasi && !confirm('Narasi boleh diubah: suara adegan yang narasinya berubah akan dibuat ulang dan memakai kredit ElevenLabs. Lanjutkan?')) return;
  if (await run('tata_ulang', notes)) {
    clearDraft();
    window.scrollTo({top: 0, behavior: 'smooth'});
  }
});

$('#rerender').addEventListener('click', async () => {
  if (!confirm('Render ulang SEMUA adegan dengan naskah dan suara yang sama? Ini memakan waktu seperti render pertama.')) return;
  if (await run('render_ulang', {kualitas: $('#quality').value})) window.scrollTo({top: 0, behavior: 'smooth'});
});

// backsound: angka di samping penggeser volume, dengarkan dulu musik yang dipilih, unggah musik baru
const musicPick = $('#music-name');
function musicLabel() {
  const v = +$('#music-volume').value;
  $('#music-volume-num').textContent = v === 50 ? '50 (otomatis, disarankan)' : v === 0 ? '0 (tanpa musik)'
    : `${v} (${v < 50 ? 'lebih pelan' : 'lebih keras'})`;
}
function musicPreview() {
  const audio = $('#music-preview');
  audio.pause();
  audio.hidden = !musicPick.value;
  if (musicPick.value) audio.src = `/musik/${encodeURIComponent(musicPick.value)}`;
  else audio.removeAttribute('src');
}
if (musicPick) {
  $('#music-volume').addEventListener('input', musicLabel);
  musicPick.addEventListener('change', musicPreview);
  musicLabel();
  musicPreview();
  $('#music-upload').addEventListener('change', async (ev) => {
    const input = ev.target, file = input.files[0], note = $('#music-upload-note');
    if (!file) return;
    const before = note.dataset.asal || (note.dataset.asal = note.textContent);
    note.textContent = `⏳ Mengunggah dan memeriksa ${file.name} …`;
    input.disabled = true;
    try {
      const fd = new FormData();
      fd.append('musik', file);
      const r = await fetch('/api/musik', {method: 'POST', body: fd, headers: {'X-Studio': '1'}});
      const body = await r.json().catch(() => ({}));
      if (!r.ok || body.ok === false) throw new Error(body.error || `HTTP ${r.status}`);
      if (![...musicPick.options].some((o) => o.value === body.nama)) musicPick.add(new Option(body.nama, body.nama));
      musicPick.value = body.nama;
      musicPreview();
      $('#music-missing')?.remove();
      note.textContent = `✓ ${body.nama} tersimpan dan terpilih. Klik Terapkan untuk memasangnya di film ini.`;
    } catch (e) {
      note.textContent = `⚠️ ${e.message || 'Unggahan gagal.'} ${before}`;
    } finally {
      input.disabled = false;
      input.value = '';
    }
  });
}

$('#sound-apply')?.addEventListener('click', async () => {
  const level = $('#sound-level').value;
  const body = {tingkat: level};
  let ask = level
    ? 'Terapkan efek suara ini? Videonya digabung ulang (tanpa merender adegan). Bunyi yang belum ada di pustaka dibuat ElevenLabs dan memakai sedikit kredit.'
    : 'Hilangkan efek suara dari film ini? Videonya digabung ulang dengan narasi saja.';
  if (musicPick) {
    body.musik_volume = +$('#music-volume').value;
    body.musik = body.musik_volume > 0 ? musicPick.value : '';
    const sfx = level ? `efek suara "${level}"` : 'tanpa efek suara';
    const music = body.musik ? `backsound "${body.musik}" (volume ${body.musik_volume})` : 'tanpa backsound';
    ask = `Terapkan ${sfx} dan ${music}? Videonya digabung ulang (tanpa merender adegan).`
      + (level ? ' Bunyi efek yang belum ada di pustaka dibuat ElevenLabs dan memakai sedikit kredit.' : '')
      + (body.musik ? ' Backsound tidak memakai kredit.' : '');
  }
  if (!confirm(ask)) return;
  if (await run('bunyi', body)) window.scrollTo({top: 0, behavior: 'smooth'});
});

$('#notes').addEventListener('input', saveDraft);
$('#allow-narration').addEventListener('change', saveDraft);
$('#version').addEventListener('change', (e) => {
  version = e.target.value;
  stopAt = null;
  renderMedia();
});

const video = $('#video');
video.addEventListener('timeupdate', () => {
  if (stopAt !== null && video.currentTime >= stopAt - 0.03) {
    video.pause();
    stopAt = null;
  }
});
video.addEventListener('seeking', () => {
  if (Date.now() - selfSeek > 400) stopAt = null;   // kamu menggeser sendiri: putar terus sampai habis
});

if (document.querySelector('meta[name="app-version"]')?.content !== APP_VERSION) {
  $('#film-error').dataset.auto = '0';
  showError('Halaman ini dari server versi lama. Tutup aplikasinya lalu buka lagi (atau tutup jendela start.bat lalu jalankan ulang), kemudian tekan Ctrl+F5.');
}
load().catch((e) => {
  $('#film-error').dataset.auto = '0';
  showError(e.message);
});
// kalau film lain sedang diproses, cek sesekali apakah sudah selesai supaya tombol aktif lagi
setInterval(async () => {
  const tunggu = film && film.antrean && film.antrean.aktif && film.otomatis && !(film.video && film.video.lengkap);
  if (timer || !film || !((film.sibuk && film.sibuk !== fid) || tunggu)) return;
  try { film = await api(); render(); if (film.status.running) startPolling(); } catch (e) { /* abaikan */ }
}, 15000);
