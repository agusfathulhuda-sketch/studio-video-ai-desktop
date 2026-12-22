// Halaman satu video produk (🎬 Video Produk): status pekerjaan, videonya, render ulang, hapus.
// Harus sama dengan APP_VERSION di app.py.
const APP_VERSION = '2.38';
const root = document.querySelector('.promosi-hal');
const vid = root.dataset.id;
const $ = (sel, el = document) => el.querySelector(sel);
const BASE = `/api/promosi/${vid}`;
const MUTU = {};
for (const o of $('#mutu').options) MUTU[o.value] = o.textContent;

let data = null;        // jawaban terakhir /api/promosi/<id>
let timer = null;
let videoV = 0;
let galatTetap = false; // pesan kesalahan yang tidak boleh ditimpa pembaruan status

async function api(path = '', body) {
  const opts = body === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json', 'X-Studio': '1'}, body: JSON.stringify(body || {}),
  };
  const r = await fetch(BASE + path, opts);
  const d = await r.json().catch(() => ({}));
  if (!r.ok || d.ok === false) {
    if (d.video) data = d.video;
    throw new Error(d.error || `HTTP ${r.status}`);
  }
  return d;
}

function showError(msg) {
  const el = $('#promosi-error');
  el.textContent = msg || '';
  el.hidden = !msg;
}

function render() {
  const st = data.status;
  const state = st.running ? 'running' : st.state || 'idle';
  const chip = $('#state');
  chip.textContent = {idle: 'siap', running: 'dikerjakan…', done: 'selesai', error: 'error'}[state] || state;
  chip.className = 'chip ' + ({running: 'run', done: 'ok', error: 'bad'}[state] || '');
  $('#message').textContent = st.message || '';
  $('#elapsed').textContent = st.running && st.started
    ? `· sudah ${Math.max(0, Math.round((Date.now() / 1000 - st.started) / 60))} menit` : '';
  $('#bar').style.width = `${st.running || state === 'done' ? st.progress || 0 : 0}%`;
  $('#bar').classList.toggle('err', state === 'error');
  const log = $('#log');
  const atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 20;
  log.textContent = (st.log || []).join('\n');
  if (atEnd) log.scrollTop = log.scrollHeight;

  const lain = !!data.sibuk && data.sibuk !== vid;
  const blocked = !!st.running || lain || !data.blender || !data.aset_ada;
  $('#coba-lagi').hidden = !!st.running || !!data.video;
  $('#coba-lagi').disabled = blocked;
  $('#batal').hidden = !st.running || !!st.external;
  $('#render').disabled = blocked || !data.koreo;
  $('#mutu').disabled = !!st.running;
  $('#fps').disabled = !!st.running;
  $('#hapus').disabled = !!st.running;
  if (!galatTetap) {
    if (!data.blender) showError('Blender belum ada di folder "blender" proyek ini, jadi video belum bisa dibuat.');
    else if (!data.aset_ada) showError('Aset video ini sudah tidak ada di pustaka, jadi videonya tidak bisa dibuat ulang.');
    else if (lain && !st.running) showError('Video produk lain masih dikerjakan. Tombol di halaman ini aktif lagi setelah video itu selesai.');
    else showError('');
  }

  const video = $('#video');
  if (data.video) {
    if (videoV !== data.video.v) {
      videoV = data.video.v;
      video.src = `${data.video.url}?v=${data.video.v}`;
      $('#unduh').href = `${data.video.url}?v=${data.video.v}`;
    }
    video.hidden = false;
    $('#unduh').hidden = false;
    $('#no-video').hidden = true;
  } else {
    video.hidden = true;
    $('#unduh').hidden = true;
    $('#no-video').hidden = false;
    $('#no-video').textContent = st.running ? 'Videonya sedang dibuat…' : 'Videonya belum ada.';
  }
  $('#info-mutu').textContent = MUTU[data.mutu] || data.mutu;
  $('#info-fps').textContent = data.fps || '';
  $('#info-panggung').textContent = data.panggung_label || '';

  const isi = $('#isi-panel');
  isi.hidden = !(data.ringkasan && data.ringkasan.length);
  const ol = $('#ringkasan');
  ol.textContent = '';
  for (const baris of data.ringkasan || []) {
    const li = document.createElement('li');
    li.textContent = baris;
    ol.appendChild(li);
  }
  const n = data.isi || {};
  $('#isi-angka').textContent = [
    n.bidikan ? `${n.bidikan} bidikan kamera` : '',
    n.gerak && n.gerak.length ? `gerak: ${n.gerak.join(', ')}` : '',
    n.efek && n.efek.length ? `efek: ${n.efek.join(', ')}` : '',
  ].filter(Boolean).join(' · ');
}

async function load() {
  data = await api();
  render();
  if (data.status.running) startPolling();
}

function startPolling() {
  if (timer) return;
  timer = setInterval(async () => {
    try {
      data = await api();
      render();
      if (!data.status.running) { clearInterval(timer); timer = null; }
    } catch (e) { /* server sedang sibuk: coba lagi di putaran berikutnya */ }
  }, 2000);
}

async function aksi(nama, body = {}) {
  galatTetap = false;
  showError('');
  try {
    const d = await api('/' + nama, body);
    if (d.hapus) { location.href = '/promosi'; return; }
    data = d.video;
    render();
    if (data.status.running) startPolling();
  } catch (e) {
    galatTetap = true;
    showError(e.message);
    if (data) render();
  }
}

$('#coba-lagi').addEventListener('click', () => aksi('buat'));
$('#render').addEventListener('click', () => aksi('render', {mutu: $('#mutu').value, fps: Number($('#fps').value)}));
$('#batal').addEventListener('click', () => { if (confirm('Hentikan pembuatan video ini?')) aksi('batal'); });
$('#hapus').addEventListener('click', () => {
  if (confirm('Hapus video ini? Asetnya di pustaka tidak ikut terhapus.')) aksi('hapus');
});

if (document.querySelector('meta[name="app-version"]')?.content !== APP_VERSION) {
  galatTetap = true;
  showError('Halaman ini dari server versi lama. Tutup aplikasinya lalu buka lagi (atau tutup jendela start.bat lalu jalankan ulang), kemudian tekan Ctrl+F5.');
}
load().catch((e) => { galatTetap = true; showError(e.message); });
// kalau video lain sedang dikerjakan, cek sesekali apakah sudah selesai supaya tombol aktif lagi
setInterval(async () => {
  if (timer || !data || !(data.sibuk && data.sibuk !== vid)) return;
  try { data = await api(); render(); if (data.status.running) startPolling(); } catch (e) { /* abaikan */ }
}, 15000);
