// Kerangka aplikasi (semua halaman): laci Panduan, penampil gambar, tautan di dalam aplikasi, bilah status.
(function () {
  'use strict';
  var body = document.body;
  var embed = body.classList.contains('embed');

  // ---- halaman Panduan di dalam laci: tautan ke halaman aplikasi lain membuka halaman itu di jendela utama
  if (embed) {
    document.addEventListener('click', function (e) {
      var a = e.target.closest && e.target.closest('a[href]');
      if (!a || a.getAttribute('href').charAt(0) === '#') return;
      var url = new URL(a.href, location.href);
      if (url.origin === location.origin && window.top !== window) {
        e.preventDefault();
        window.top.location.href = url.pathname + url.search + url.hash;
      }
    });
    return;
  }

  // ---- laci Panduan (tanda ?, tombol ? di bilah judul, F1)
  var laci = document.getElementById('laci'), isi = document.getElementById('laci-isi');
  function bukaPanduan(bagian) {
    if (!laci) return;
    var src = '/panduan?embed=1' + (bagian ? '#' + bagian : '');
    if (isi.dataset.src !== src) { isi.dataset.src = src; isi.src = src; }
    laci.hidden = false;
    body.classList.add('laci-buka');
    var penuh = document.getElementById('laci-penuh');
    if (penuh) penuh.href = '/panduan' + (bagian ? '#' + bagian : '');
  }
  function tutupPanduan() {
    if (!laci) return;
    laci.hidden = true;
    body.classList.remove('laci-buka');
  }
  window.bukaPanduan = bukaPanduan;
  var tombol = document.getElementById('buka-panduan');
  if (tombol) tombol.addEventListener('click', function () { if (laci.hidden) bukaPanduan(''); else tutupPanduan(); });
  var tutup = document.getElementById('laci-tutup');
  if (tutup) tutup.addEventListener('click', tutupPanduan);

  // ---- penampil gambar (foto studio, contoh gaya): tampil di atas halaman, tidak membuka jendela lain
  var kotak = document.getElementById('kotak-gambar');
  function lihatGambar(src) {
    if (!kotak) return;
    kotak.querySelector('img').src = src;
    kotak.hidden = false;
  }
  if (kotak) kotak.addEventListener('click', function () { kotak.hidden = true; });

  function gambar(url) { return /\.(png|jpe?g|webp|gif)$/i.test(url.pathname); }

  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[href]');
    if (!a || e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.shiftKey || e.metaKey) return;
    var url = new URL(a.href, location.href);
    if (url.origin !== location.origin) return;            // situs luar: dibuka browser biasa
    if (a.classList.contains('tanya') || (a.target === '_blank' && url.pathname === '/panduan')) {
      e.preventDefault();
      bukaPanduan(url.hash.replace('#', ''));
      return;
    }
    if (a.hasAttribute('data-lihat') || (a.target === '_blank' && gambar(url))) {
      e.preventDefault();
      lihatGambar(a.getAttribute('data-lihat') || a.href);
      return;
    }
    if (a.target === '_blank' && !a.hasAttribute('download')) {   // halaman aplikasi sendiri: buka di jendela ini
      e.preventDefault();
      location.href = url.pathname + url.search + url.hash;
    }
  });

  document.addEventListener('keydown', function (e) {
    if (e.key === 'F1') { e.preventDefault(); if (laci && laci.hidden) bukaPanduan(''); else tutupPanduan(); }
    if (e.key === 'Escape') {
      if (kotak && !kotak.hidden) kotak.hidden = true;
      else if (laci && !laci.hidden) tutupPanduan();
    }
  });

  // ---- bagian yang bisa dilipat (panel pengaturan): keadaannya diingat per halaman
  Array.prototype.forEach.call(document.querySelectorAll('details.sec[data-ingat]'), function (d) {
    var k = 'lipat:' + location.pathname.split('/')[1] + ':' + d.dataset.ingat;
    try {
      var v = localStorage.getItem(k);
      if (v === '1') d.open = true;
      if (v === '0') d.open = false;
    } catch (err) { /* penyimpanan browser mati */ }
    d.addEventListener('toggle', function () {
      try { localStorage.setItem(k, d.open ? '1' : '0'); } catch (err) { /* abaikan */ }
    });
  });

  // ---- kotak prompt: Ctrl+Enter = kirim formulirnya
  Array.prototype.forEach.call(document.querySelectorAll('textarea[data-kirim]'), function (t) {
    t.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
        e.preventDefault();
        var b = document.getElementById(t.dataset.kirim);
        if (b && !b.disabled) b.click();
      }
    });
  });

  // ---- bilah status: pekerjaan yang sedang berjalan di aplikasi ini
  var sb = document.getElementById('sb-aktif');
  function status() {
    fetch('/api/_aktivitas', {cache: 'no-store'}).then(function (r) { return r.ok ? r.json() : null; }).then(function (d) {
      if (!d || !sb) return;
      var list = d.aktif || [];
      sb.classList.toggle('jalan', list.length > 0);
      sb.querySelector('span').textContent = list.length ? 'Sedang diproses: ' + list.join(', ') : 'Siap';
    }).catch(function () { /* server sibuk / ditutup */ });
  }
  if (sb) { status(); setInterval(status, 6000); }
})();
