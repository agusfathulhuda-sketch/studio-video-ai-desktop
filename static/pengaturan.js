// Halaman Pengaturan API: daftar kunci tiap layanan (tanpa nilai aslinya), tambah/hapus/urutkan/uji, ekspor & impor.
const $ = (s, root = document) => root.querySelector(s);
const HEAD = { 'Content-Type': 'application/json', 'X-Studio': '1' };   // X-Studio: permintaan dari halaman ini sendiri
let state = null;

async function api(url, method = 'GET', body) {
  const r = await fetch(url, { method, headers: HEAD, body: body === undefined ? undefined : JSON.stringify(body) });
  let data = {};
  try { data = await r.json(); } catch (e) { /* bukan JSON */ }
  if (!r.ok || data.ok === false) throw new Error(data.error || `Error ${r.status}`);
  return data;
}

function note(msg, ok = false) {
  $('#pg-error').hidden = ok || !msg;
  $('#pg-info').hidden = !ok || !msg;
  (ok ? $('#pg-info') : $('#pg-error')).textContent = msg || '';
  if (msg) window.scrollTo({ top: 0, behavior: 'smooth' });
}

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function button(label, title, fn, cls = '') {
  const b = el('button', `btn small ${cls}`.trim(), label);
  b.type = 'button';
  if (title) b.title = title;
  b.addEventListener('click', async () => {
    b.disabled = true;
    try { await fn(b); } catch (e) { note(e.message); } finally { b.disabled = false; }
  });
  return b;
}

function describe(layanan, k) {
  if (k.jenis !== 'login') return `API key ${k.samaran}`;
  const lg = k.login || {};
  const mana = k.bawaan ? 'login Claude Code PC ini' : 'login tersendiri';
  if (!lg.found) return `${mana} · Claude Code belum terpasang`;
  if (!lg.logged_in) return `${mana} · belum login`;
  return `${mana} · ${lg.plan || 'sudah login'}${lg.akun ? ' · ' + lg.akun : ''}`;
}

function row(layanan, k, i, n) {
  const r = el('div', `pg-row${k.aktif ? '' : ' off'}`);
  const order = el('div', 'pg-order');
  const up = button('▲', 'Naikkan prioritas', () => change(layanan, k.id, { arah: 'naik' }));
  const down = button('▼', 'Turunkan prioritas', () => change(layanan, k.id, { arah: 'turun' }));
  up.disabled = i === 0;
  down.disabled = i === n - 1;
  order.append(el('span', 'pg-num', String(i + 1)), up, down);

  const info = el('div', 'pg-info');
  const name = el('div', 'pg-name', k.nama);
  name.title = 'Klik untuk mengganti nama';
  name.addEventListener('click', async () => {
    const baru = prompt('Nama kunci ini:', k.nama);
    if (baru && baru.trim() && baru.trim() !== k.nama) {
      try { await change(layanan, k.id, { nama: baru.trim() }); } catch (e) { note(e.message); }
    }
  });
  info.append(name, el('div', 'hint small', describe(layanan, k)));
  if (k.keadaan) {
    const s = k.keadaan;
    const cls = s.sebab === 'ok' ? 'ok' : (s.tertunda ? 'bad' : 'run');
    const chip = el('span', `chip ${cls}`, `${s.label} · ${s.waktu}${s.tertunda ? ' · sementara dilewati' : ''}`);
    if (s.pesan) chip.title = s.pesan;
    info.append(chip);
  }
  const result = el('div', 'hint small pg-result');
  info.append(result);

  const act = el('div', 'pg-act');
  act.append(button('Tes', 'Uji kunci ini tanpa memakai kredit', async () => {
    result.textContent = 'Menguji…';
    try {
      const d = await api(`/api/pengaturan/kunci/${layanan}/${k.id}/tes`, 'POST', {});
      result.textContent = `✓ ${d.pesan}`;
    } catch (e) { result.textContent = `✗ ${e.message}`; }
  }));
  if (k.jenis === 'login') {
    act.append(button('Login', 'Buka jendela login Claude untuk akun ini', async () => {
      const d = await api(`/api/pengaturan/kunci/claude/${k.id}/login`, 'POST', {});
      note(d.pesan, true);
    }));
  }
  act.append(button(k.aktif ? 'Nonaktifkan' : 'Aktifkan', '', () => change(layanan, k.id, { aktif: !k.aktif })));
  act.append(button('Hapus', '', async () => {
    const apa = k.jenis === 'login' ? (k.bawaan ? 'Lepas dari daftar (login Claude Code PC ini tidak dihapus)?'
      : 'Hapus akun ini beserta login tersendirinya?') : `Hapus kunci "${k.nama}"?`;
    if (!confirm(apa)) return;
    render(await api(`/api/pengaturan/kunci/${layanan}/${k.id}`, 'DELETE'));
  }));
  r.append(order, info, act);
  return r;
}

async function change(layanan, id, body) {
  render(await api(`/api/pengaturan/kunci/${layanan}/${id}`, 'POST', body));
}

function render(d) {
  state = d;
  document.querySelectorAll('.pg-list').forEach((box) => {
    const layanan = box.dataset.layanan;
    const rows = (d.layanan[layanan] || {}).kunci || [];
    box.replaceChildren();
    if (!rows.length) box.append(el('div', 'hint small pg-empty', 'Belum ada kunci. Tambahkan di bawah.'));
    rows.forEach((k, i) => box.append(row(layanan, k, i, rows.length)));
  });

  const cli = d.claude_cli;
  const chip = $('#pg-claude-cli');
  chip.className = `chip ${cli.terpasang ? 'ok' : 'bad'}`;
  chip.textContent = cli.terpasang ? `Claude Code terpasang${cli.versi ? ' · ' + cli.versi : ''}` : 'Claude Code belum terpasang';
  $('#pg-install-claude').hidden = cli.terpasang;

  const fill = (sel, items, cur) => {
    sel.replaceChildren();
    const seen = new Set();
    items.forEach(([v, label]) => { seen.add(v); sel.append(new Option(label, v, false, v === cur)); });
    if (!seen.has(cur)) sel.append(new Option(cur, cur, false, true));
  };
  fill($('#pg-opsi [name=claude_model]'), Object.entries(d.models), d.opsi.claude_model);
  fill($('#pg-opsi [name=claude_effort]'), d.efforts.map((e) => [e, e]), d.opsi.claude_effort);

  const yt = d.youtube || {};
  const ytBox = $('#pg-youtube');   // bagian YouTube disembunyikan di aplikasi desktop
  if (ytBox) {
    ytBox.textContent = yt.connected
      ? `✓ Terhubung${yt.channel ? ' ke channel: ' + yt.channel : ''}.` : 'Belum terhubung.';
  }

  const kb = $('#pg-komponen');
  kb.replaceChildren();
  (d.komponen || []).forEach((c) => {
    const line = el('div', 'pg-komp');
    line.append(el('span', `chip ${c.ok ? 'ok' : 'bad'}`, `${c.ok ? '✓' : '✗'} ${c.nama}`), el('span', 'hint small', c.ket || ''));
    kb.append(line);
  });

  const pv = $('#pg-peristiwa');
  pv.replaceChildren();
  if (!(d.peristiwa || []).length) pv.textContent = 'Belum ada perpindahan kunci.';
  (d.peristiwa || []).forEach((p) => pv.append(el('div', '', `${p.waktu}  ${p.teks}`)));
}

async function load() {
  try { render(await api('/api/pengaturan')); } catch (e) { note(e.message); }
}

document.querySelectorAll('.pg-form').forEach((form) => {
  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const btn = $('button[type=submit]', form);
    btn.disabled = true;
    try {
      render(await api('/api/pengaturan/kunci', 'POST', {
        layanan: form.dataset.layanan, jenis: form.dataset.jenis, nama: form.nama.value, nilai: form.nilai.value,
      }));
      form.reset();
      note('Kunci tersimpan. Klik Tes pada kunci itu untuk memastikannya berlaku.', true);
    } catch (e) { note(e.message); } finally { btn.disabled = false; }
  });
});

$('#pg-add-login').addEventListener('click', async () => {
  const nama = prompt('Nama untuk akun Claude tambahan ini (mis. nama pemilik akunnya):', '');
  if (nama === null) return;
  try {
    render(await api('/api/pengaturan/kunci', 'POST', { layanan: 'claude', jenis: 'login', nama }));
    note('Akun ditambahkan. Klik Login pada akun itu, lalu selesaikan login di jendela yang terbuka.', true);
  } catch (e) { note(e.message); }
});

$('#pg-install-claude').addEventListener('click', async () => {
  if (!confirm('Pasang Claude Code dari claude.ai (pemasang resmi Anthropic)? Sebuah jendela PowerShell akan terbuka.')) return;
  try { note((await api('/api/pengaturan/pasang-claude', 'POST', {})).pesan, true); } catch (e) { note(e.message); }
});

$('#pg-reload').addEventListener('click', async () => {
  try { render(await api('/api/pengaturan?segar=1')); note('Status dimuat ulang.', true); } catch (e) { note(e.message); }
});

$('#pg-opsi').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  const f = ev.target;
  try {
    render(await api('/api/pengaturan/opsi', 'POST', { claude_model: f.claude_model.value, claude_effort: f.claude_effort.value }));
    note('Pilihan model tersimpan. Berlaku untuk permintaan berikutnya.', true);
  } catch (e) { note(e.message); }
});

$('#pg-export').addEventListener('click', async () => {
  if (!confirm('Berkas ekspor berisi API key ASLI tanpa sandi. Lanjutkan?')) return;
  try {
    const d = await api('/api/pengaturan/ekspor', 'POST', {});
    const blob = new Blob([JSON.stringify(d.berkas, null, 2)], { type: 'application/json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'kunci_impor.json';
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    note(`Berkas kunci_impor.json berisi ${d.jumlah} API key diunduh. Hapus setelah dipindahkan.`, true);
  } catch (e) { note(e.message); }
});

$('#pg-import').addEventListener('change', async (ev) => {
  const file = ev.target.files[0];
  ev.target.value = '';
  if (!file) return;
  try {
    if (file.size > 500000) throw new Error('Berkas terlalu besar untuk berkas kunci.');
    let berkas;
    try { berkas = JSON.parse(await file.text()); } catch (e) { throw new Error('Berkas itu bukan JSON yang bisa dibaca.'); }
    const d = await api('/api/pengaturan/impor', 'POST', { berkas });
    render(d);
    note(d.pesan, true);
  } catch (e) { note(e.message); }
});

load();
