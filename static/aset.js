// Halaman satu aset (🧱 Aset): status pekerjaan, klip pratinjau, ubah dengan Claude, pengaturan langsung, versi.
// Harus sama dengan APP_VERSION di app.py.
const APP_VERSION = '2.37';
const root = document.querySelector('.aset-hal');
const jenis = root.dataset.jenis;
const aid = root.dataset.id;
const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
const BASE = `/api/aset/${jenis}/${aid}`;

let aset = null;        // jawaban terakhir /api/aset/<jenis>/<id>
let timer = null;
let kotor = false;      // pengaturan langsung sedang diubah pengguna: jangan ditimpa oleh data dari server
let videoV = 0;

async function api(path = '', body) {
  const opts = body === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json', 'X-Studio': '1'}, body: JSON.stringify(body || {}),
  };
  const r = await fetch(BASE + path, opts);
  const data = await r.json().catch(() => ({}));
  if (!r.ok || data.ok === false) {
    if (data.aset) aset = data.aset;
    throw new Error(data.error || `HTTP ${r.status}`);
  }
  return data;
}

function showError(msg) {
  const el = $('#aset-error');
  el.textContent = msg || '';
  el.hidden = !msg;
}

const tanggal = (t) => (t ? new Date(t * 1000).toLocaleString('id-ID', {dateStyle: 'medium', timeStyle: 'short'}) : '');
const angka = (v) => Number(v).toLocaleString('id-ID', {maximumFractionDigits: 2});

// ------------------------------------------------------------------ status
function renderStatus() {
  const st = aset.status;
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

  const other = aset.sibuk && aset.sibuk !== `${jenis}:${aid}` ? aset.sibuk.split(':')[1] : '';
  const blocked = !!st.running || !!other || !aset.blender;
  $('#coba-lagi').hidden = aset.ada || !!st.running;
  $('#coba-lagi').disabled = blocked;
  for (const id of ['#ubah', '#pratinjau', '#atur-simpan', '#hapus']) {
    if ($(id)) $(id).disabled = (id === '#hapus' ? !!st.running : blocked) || (!aset.ada && id !== '#hapus');
  }
  $('#ubah-panel').hidden = !aset.ada;
  if ($('#tokoh-panel')) $('#tokoh-panel').hidden = !aset.ada;
  if (!aset.blender) showError('Blender belum ada di folder "blender" proyek ini, jadi aset belum bisa dibuat.');
  else if (other && !st.running) showError(`Aset lain (${other}) masih dikerjakan. Tombol di halaman ini aktif lagi setelah aset itu selesai.`);
  else if ($('#aset-error').dataset.auto !== '0') showError('');
}

// ------------------------------------------------------------------ pratinjau & info
function renderMedia() {
  const video = $('#video');
  if (aset.video) {
    if (videoV !== aset.video.v) {
      videoV = aset.video.v;
      video.src = `${aset.video.url}?v=${aset.video.v}`;
      video.play().catch(() => {});
    }
    video.hidden = false;
    $('#no-video').hidden = true;
  } else {
    video.hidden = true;
    $('#no-video').hidden = false;
    $('#no-video').textContent = aset.status.running ? 'Pratinjau sedang dibuat…' : 'Pratinjau belum ada.';
  }
  $('#usang').hidden = !aset.usang || !!aset.status.running;
  const fp = $('#foto-panel');
  if (fp) {      // aset realistis: foto studio + bagian-bagian susunannya
    fp.hidden = !aset.realis;
    const ada = !!aset.foto;
    $('#foto-link').hidden = !ada;
    $('#no-foto').hidden = ada;
    if (ada) {
      const src = `${aset.foto.url}?v=${aset.foto.v}`;
      if ($('#foto').getAttribute('src') !== src) {
        $('#foto').src = src;
        $('#foto-link').href = src;
      }
    } else {
      $('#no-foto').textContent = aset.status.running ? 'Foto studio dibuat setelah rancangannya selesai…' : 'Foto studio belum ada. Klik "Buat pratinjau lagi".';
    }
    const si = $('#sisi-info');
    si.hidden = !(aset.sisi || []).length;
    if (!si.hidden) si.textContent = `Dibuat dari foto depan dan foto sisi: ${aset.sisi.join(', ').toLowerCase()}.`;
    const dv = aset.dari_video;
    if (dv && dv.sisi && dv.sisi.length) {      // aset dari video produk: sebutkan sisi mana dari video, mana dari foto
      const foto = [...(aset.acuan ? ['Depan'] : []), ...(aset.sisi || [])].filter(x => !dv.sisi.includes(x));
      si.hidden = false;
      si.textContent = `Sisi dari video: ${dv.sisi.join(', ').toLowerCase()}.` +
        (foto.length ? ` Dari foto unggahan: ${foto.join(', ').toLowerCase()}.` : '');
    }
    $('#video-sisi-box').hidden = !(dv && dv.url);
    if (dv && dv.url) {
      const src = `${dv.url}?v=${dv.v}`;
      if ($('#video-sisi').getAttribute('src') !== src) {
        $('#video-sisi').src = src;
        $('#video-sisi-link').href = src;
      }
    }
    const kotak = $('#bagian');
    kotak.replaceChildren();
    for (const b of aset.bagian || []) {
      const a = document.createElement('a');
      a.className = 'chip';
      a.href = `/aset/benda/${b.id}`;
      a.textContent = b.nama;
      kotak.append(a, ' ');
    }
    $('#bagian-box').hidden = !(aset.bagian || []).length;
  }
  $('#title').textContent = aset.nama;
  $('#info-deskripsi').textContent = aset.deskripsi || '';
  if (jenis === 'benda') {
    const b = aset.benda;
    $('#info-jenis').textContent = !b ? 'Benda' : (b.diam ? 'Benda diam' : 'Benda bergerak');
    $('#info-ukuran').textContent = b && b.lebar ? `lebar ±${angka(b.lebar)} m, tinggi ±${angka(b.tinggi)} m` : '';
  }
}

// ------------------------------------------------------------------ gerakan benda (pengaturan langsung)
function geserLabel(input) {
  const out = input.closest('label')?.querySelector('output');
  if (out) out.textContent = angka(input.value);
}

function renderGerak() {
  const panel = $('#gerak-panel');
  if (!panel) return;
  const b = aset.benda;
  panel.hidden = !b;
  if (!b || kotor) return;
  $$('input[name="atur_diam"]').forEach((r) => { r.checked = (r.value === '1') === !!b.diam; });
  $('#atur-cepat').value = b.cepat;
  geserLabel($('#atur-cepat'));
  const box = $('#sendi-daftar');
  box.textContent = '';
  for (const s of b.sendi) {
    const row = document.createElement('div');
    row.className = 'sendi-baris';
    row.dataset.id = s.id;
    const on = document.createElement('label');
    on.className = 'radio';
    const cek = document.createElement('input');
    cek.type = 'checkbox';
    cek.checked = !s.mati;
    cek.dataset.s = 'aktif';
    const nama = document.createElement('span');
    nama.innerHTML = '<b></b> <span class="muted small"></span>';
    nama.querySelector('b').textContent = s.id.replace(/_/g, ' ');
    nama.querySelector('span').textContent = s.label;
    on.append(cek, nama);
    row.append(on);
    for (const [key, label, lo, hi] of [['kuat', 'Besar gerak', 0, 3], ['cepat', 'Kecepatan', 0.2, 3]]) {
      const l = document.createElement('label');
      l.className = 'aset-geser';
      l.append(`${label} `, document.createElement('output'));
      const r = document.createElement('input');
      r.type = 'range';
      r.min = lo;
      r.max = hi;
      r.step = 0.05;
      r.value = s[key];
      r.dataset.s = key;
      l.append(r);
      row.append(l);
      geserLabel(r);
    }
    box.append(row);
  }
  aturGerakTampil();
}

function aturGerakTampil() {
  const b = aset.benda;
  if (!b) return;
  const diam = $('input[name="atur_diam"]:checked')?.value === '1';
  $('#gerak-isi').hidden = diam || !b.bisa_gerak;
  $('#gerak-kosong').hidden = b.bisa_gerak || diam;
}

function kumpulBenda() {
  const sendi = {};
  $$('#sendi-daftar .sendi-baris').forEach((row) => {
    sendi[row.dataset.id] = {
      mati: !$('[data-s="aktif"]', row).checked,
      kuat: Number($('[data-s="kuat"]', row).value),
      cepat: Number($('[data-s="cepat"]', row).value),
    };
  });
  return {diam: $('input[name="atur_diam"]:checked')?.value === '1', cepat: Number($('#atur-cepat').value), sendi};
}

// ------------------------------------------------------------------ bentuk & gerak tokoh (pengaturan langsung)
function ambilNilai(obj, kunci) {
  return kunci.split('.').reduce((o, k) => (o == null ? undefined : o[k]), obj);
}

function renderTokoh() {
  if (!$('#tokoh-isian') || !aset.tokoh || kotor) return;
  $$('#tokoh-isian [data-k]').forEach((el) => {
    const v = el.dataset.k === 'nama' ? aset.nama : ambilNilai(aset.tokoh, el.dataset.k);
    if (v !== undefined && v !== null) el.value = v;
    if (el.type === 'range') geserLabel(el);
  });
}

function kumpulTokoh() {
  const out = {};
  $$('#tokoh-isian [data-k]').forEach((el) => {
    const parts = el.dataset.k.split('.');
    const v = el.type === 'range' ? Number(el.value) : el.value;
    if (parts.length === 1) out[parts[0]] = v;
    else (out[parts[0]] = out[parts[0]] || {})[parts[1]] = v;
  });
  return out;
}

// ------------------------------------------------------------------ riwayat & versi
function renderRiwayat() {
  const panel = $('#riwayat-panel');
  const rows = aset.riwayat || [];
  const versi = aset.versi || [];
  panel.hidden = !rows.length && !versi.length;
  const box = $('#riwayat');
  box.textContent = '';
  for (const h of rows) {
    const item = document.createElement('div');
    item.className = 'f-hist';
    const head = document.createElement('div');
    head.className = 'muted small';
    head.textContent = `${tanggal(h.waktu)} · ${{claude: 'diubah Claude', langsung: 'diubah langsung', kembali: 'dikembalikan'}[h.cara] || ''}`;
    item.append(head);
    if (h.catatan) {
      const c = document.createElement('p');
      c.textContent = `“${h.catatan}”`;
      item.append(c);
    }
    if ((h.ringkasan || []).length) {
      const ul = document.createElement('ul');
      for (const r of h.ringkasan) {
        const li = document.createElement('li');
        li.textContent = r;
        ul.append(li);
      }
      item.append(ul);
    }
    box.append(item);
  }
  const vbox = $('#versi');
  vbox.textContent = '';
  if (versi.length) {
    const t = document.createElement('span');
    t.className = 'group-label';
    t.textContent = 'Versi tersimpan (rancangan sebelum tiap perubahan):';
    vbox.append(t);
  }
  for (const v of versi) {
    const row = document.createElement('div');
    row.className = 'aset-versi-baris';
    const teks = document.createElement('span');
    teks.textContent = `Versi ${v.n} · ${tanggal(v.waktu)} · ${v.ket}`;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn small';
    btn.textContent = '↩ Kembalikan';
    btn.disabled = !!aset.status.running || !aset.dikelola;
    btn.addEventListener('click', () => {
      if (confirm(`Kembalikan aset ini ke versi ${v.n}? Rancangan sekarang disimpan dulu sebagai versi baru.`)) kerjakan('/kembali', {versi: v.n});
    });
    row.append(teks, btn);
    vbox.append(row);
  }
}

// ------------------------------------------------------------------ muat & polling
function render() {
  renderStatus();
  renderMedia();
  renderGerak();
  renderTokoh();
  renderRiwayat();
}

async function load() {
  aset = await api();
  render();
  if (aset.status.running) startPolling();
}

function startPolling() {
  if (timer) return;
  timer = setInterval(async () => {
    try {
      aset = await api();
    } catch (e) {
      return;   // server sedang sibuk / dimatikan: coba lagi di putaran berikutnya
    }
    render();
    if (!aset.status.running) {
      clearInterval(timer);
      timer = null;
      document.title = `${aset.status.state === 'done' ? '✅' : '⚠️'} ${aset.nama} · Aset`;
    }
  }, 2000);
}

async function kerjakan(path, body) {
  $('#aset-error').dataset.auto = '1';
  showError('');
  try {
    const r = await api(path, body || {});
    if (r.aset) aset = r.aset;
    kotor = false;
    render();
    if (aset.status.running) startPolling();
    window.scrollTo({top: 0, behavior: 'smooth'});
    return true;
  } catch (e) {
    $('#aset-error').dataset.auto = '0';
    showError(e.message);
    if (aset) render();
    $('#aset-error').scrollIntoView({behavior: 'smooth', block: 'center'});
    return false;
  }
}

// ------------------------------------------------------------------ tombol
$('#coba-lagi').addEventListener('click', () => kerjakan('/buat'));

$('#ubah').addEventListener('click', async () => {
  const body = {catatan: $('#catatan').value.trim()};
  if (jenis === 'benda') {
    body.gerak = $('input[name="ubah_gerak"]:checked')?.value || 'bergerak';
    body.gerakan = $('#ubah-gerakan').value.trim();
  }
  if (!body.catatan) {
    $('#aset-error').dataset.auto = '0';
    showError('Tulis dulu apa yang ingin diubah.');
    $('#aset-error').scrollIntoView({behavior: 'smooth', block: 'center'});
    return;
  }
  if (await kerjakan('/ubah', body)) $('#catatan').value = '';
});

$('#pratinjau').addEventListener('click', () => kerjakan('/pratinjau', {coba: $('#coba')?.value || ''}));

$('#atur-simpan')?.addEventListener('click', () => {
  const body = jenis === 'benda' ? kumpulBenda() : kumpulTokoh();
  kerjakan('/atur', {...body, pratinjau: true, coba: $('#coba')?.value || ''});
});

$('#hapus').addEventListener('click', async () => {
  if (!confirm(`Hapus aset "${aset.nama}" dari pustaka? Film yang sudah jadi tidak berubah, tetapi aset ini tidak bisa dipilih lagi untuk film baru.`)) return;
  try {
    await api('/hapus', {});
    location.href = '/aset';
  } catch (e) {
    $('#aset-error').dataset.auto = '0';
    showError(e.message);
  }
});

$('#prompt-salin').addEventListener('click', async (ev) => {
  try {
    await navigator.clipboard.writeText($('#prompt-awal').textContent);
    ev.target.textContent = '✓ Tersalin';
  } catch (e) {
    const sel = getSelection();
    sel.removeAllRanges();
    const range = document.createRange();
    range.selectNodeContents($('#prompt-awal'));
    sel.addRange(range);
  }
});

// pengaturan langsung: tandai sedang diubah, perbarui angka di samping penggeser
root.addEventListener('input', (ev) => {
  const el = ev.target;
  if (el.closest('#gerak-panel') || el.closest('#tokoh-isian')) kotor = true;
  if (el.type === 'range') geserLabel(el);
  if (el.name === 'atur_diam') aturGerakTampil();
});
root.addEventListener('change', (ev) => {
  if (ev.target.name === 'atur_diam') { kotor = true; aturGerakTampil(); }
  if (ev.target.name === 'ubah_gerak' && $('#ubah-gerakan-box')) $('#ubah-gerakan-box').hidden = ev.target.value !== 'bergerak';
});
if ($('#ubah-gerakan-box')) $('#ubah-gerakan-box').hidden = $('input[name="ubah_gerak"]:checked')?.value !== 'bergerak';
$$('input[type=range]').forEach(geserLabel);

if (document.querySelector('meta[name="app-version"]')?.content !== APP_VERSION) {
  $('#aset-error').dataset.auto = '0';
  showError('Halaman ini dari server versi lama. Tutup aplikasinya lalu buka lagi (atau tutup jendela start.bat lalu jalankan ulang), kemudian tekan Ctrl+F5.');
}
load().catch((e) => {
  $('#aset-error').dataset.auto = '0';
  showError(e.message);
});
// kalau aset lain sedang dikerjakan, cek sesekali apakah sudah selesai supaya tombol aktif lagi
setInterval(async () => {
  if (timer || !aset || !(aset.sibuk && aset.sibuk !== `${jenis}:${aid}`)) return;
  try { aset = await api(); render(); if (aset.status.running) startPolling(); } catch (e) { /* abaikan */ }
}, 15000);
