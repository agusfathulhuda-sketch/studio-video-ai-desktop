# Studio Video AI

Bikin video vertikal (Reels/TikTok/Shorts) dari naskah cerita atau product knowledge.
Kamu cukup memberi **materi** dan **aset** (foto produk, screenshot, logo, klip video). Sisanya diurus para agent:
penyusunan scene, narasi, ilustrasi AI untuk tiap scene, penempatan aset, voiceover, caption, dan render.

## Cara kerja (pembagian agent)

```
 [Flask UI]  materi + aset ─▶  Agent Naskah   (Claude Max)    → script.json: scene, narasi, gaya visual, prompt ilustrasi, posisi aset
                               Agent Ilustrasi (OpenAI Image) → media/images/*.jpg  (ilustrasi/latar per scene)
                                                              + media/sprites/*.png (pemeran animasi, latar transparan)
                               Animasi 2D     (FFmpeg)        → media/anim/*.mp4    (karakter & benda bergerak di atas latar)
                               Agent Suara    (ElevenLabs)    → audio/scene_XX.wav + voice.wav + waktu tiap kata
                                              (atau OpenAI TTS / suara Windows sebagai cadangan)
                               Sinkron        (faster-whisper)→ waktu tiap kata, hanya kalau suara bukan dari ElevenLabs
                               Render         (Remotion)      → video tanpa suara
                               Final          (FFmpeg)        → final.mp4 (suara + musik opsional)
```

Claude melihat langsung gambar asetmu (bukan cuma nama file), jadi bisa memutuskan misalnya
"botol ini ditampilkan melayang saat produk pertama disebut, screenshot ini di layar HP, logo di penutup".

| File | Isi |
|---|---|
| `app.py` | Server Flask (UI + API) |
| `jobs.py` | Koordinator: menjalankan agent di background + progres |
| `agents/script_agent.py` | Claude: menyusun & merevisi rencana video (JSON terstruktur), lewat Claude Max atau Claude API |
| `agents/image_agent.py` | OpenAI Image: menggambar ilustrasi per scene (gambar yang sudah ada tidak dibuat ulang) |
| `agents/animator.py` | Animasi 2D cut-out dengan FFmpeg (berjalan, melompat, melayang, terbang, dll.) |
| `agents/assets.py` | Upload aset: putar otomatis foto HP, deteksi latar transparan, thumbnail video |
| `agents/voice_agent.py` | Suara per scene: ElevenLabs (utama), OpenAI TTS, atau suara Windows (tes gratis) |
| `agents/elevenlabs.py` | ElevenLabs API: TTS dengan waktu per huruf (caption pas tanpa Whisper), daftar suara |
| `agents/timeline.py` | faster-whisper + penyelarasan kata, menyusun data untuk Remotion |
| `agents/renderer.py` | Menjalankan Remotion dan FFmpeg |
| `agents/history_agent.py` | Channel Harian: peristiwa pada tanggal ini dari Wikipedia, Claude memilih yang paling menarik |
| `agents/youtube_agent.py` | YouTube Data API: login OAuth, upload (bisa dijadwalkan), playlist, label konten AI |
| `channel.py` | Koordinator Channel Harian: alur harian, format judul/deskripsi, riwayat, jadwal Windows |
| `daily.py` | Dijalankan Windows Task Scheduler setiap hari (log: `channel/daily.log`) |
| `studio3d/` | Mesin 3D Blender: `build.py` (pembangun adegan), `catalog.py` (pilihan), `characters/` (tokoh), `props/` (benda), `orang.py` + `human.py` (pilihan: tokoh manusia realistis) |
| `siapkan_manusia.py` | Hanya untuk pilihan tokoh manusia realistis: mengunduh datanya (±330 MB) ke `studio3d/manusia/` |
| `agents/blender_agent.py` | Menjalankan Blender, merangkai MP4, Claude mendesain tokoh baru |
| `uji3d.py` | Perintah uji coba mesin 3D |
| `agents/director3d.py`, `film3d.py` | Sutradara 3D: cerita → naskah → storyboard → suara → render → video jadi |
| `films.py` | Halaman **🧊 Film 3D** di aplikasi: daftar film, proses di latar belakang, tata ulang dari catatanmu, riwayat |
| `channel/` | Pengaturan channel, riwayat, dan login YouTube (tidak di-commit) |
| `remotion/src/` | Desain video (React): `Main.tsx` (transisi, caption, brand), `visuals/Layouts.tsx` (6 layout), `visuals/Backdrop.tsx` |
| `projects/<id>/` | Semua hasil per proyek (`media/assets` = asetmu, `media/images` = ilustrasi AI) |

## Instalasi (setelah clone dari GitHub)

Butuh: **Windows**, **Python 3.12+**, **Node.js 20+**, dan **Claude Code** yang sudah login.

```bat
git clone <url-repo-ini>
cd <nama-folder>
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
cd remotion && npm ci && cd ..
copy .env.example .env
```

**FFmpeg** tidak ikut di repo (ukurannya 250+ MB). Pilih salah satu:
- `winget install Gyan.FFmpeg` (otomatis masuk PATH), atau
- unduh build Windows "shared" (mis. dari https://www.gyan.dev/ffmpeg/builds/) lalu ekstrak ke folder `ffmpeg/`
  sehingga ada `ffmpeg\bin\ffmpeg.exe`.

File `.env` (berisi API key), folder `projects/` (hasil video & asetmu), `channel/` (login YouTube & riwayat), dan
`ffmpeg/` sengaja tidak di-commit (lihat `.gitignore`).

## Persiapan (sekali saja)

Semua kunci diisi di halaman **⚙️ Pengaturan API** (lihat bagian di bawah). Kunci yang sudah ada di `.env` disalin
ke sana satu kali saat halaman itu pertama dipakai; setelah itu `.env` tidak dibaca lagi untuk kunci.

1. **Claude (naskah):** memakai langganan **Claude Max** kamu lewat Claude Code.
   Tidak perlu API key, cukup pastikan Claude Code sudah login dengan akun Max.
   Badge di pojok kanan atas UI menunjukkan statusnya ("Claude Max ✓").
2. **ElevenLabs (suara):** tambahkan API key-nya di ⚙️ Pengaturan API (dari https://elevenlabs.io/app/settings/api-keys).
   Daftar suaramu muncul di *Pengaturan → Suara ElevenLabs* (suara bahasa Indonesia 🇮🇩 di atas).
   Paket gratis hanya bisa memakai suara bertanda **gratis** (bawaan atau buatan *Voice Design*). Suara Indonesia gratis bisa
   dibuat lewat elevenlabs.io → *Voices → Create a voice → Voice Design*. Suara dari *Voice Library* butuh paket berbayar (error 402).
   **Paket gratis**: 10.000 kredit/bulan (±10 video 60 detik dengan Eleven v4, ±20 dengan Flash), **tidak boleh untuk komersial**
   dan wajib atribusi. Untuk video jualan/promosi pakai paket **Starter** ($6/bulan, 30.000 kredit, lisensi komersial).
3. **OpenAI (ilustrasi):** tambahkan API key-nya di ⚙️ Pengaturan API (dari https://platform.openai.com/api-keys).
   Model gambar OpenAI mewajibkan organisasi terverifikasi. Kalau muncul error soal verifikasi, buka
   platform.openai.com → Settings → Organization → General → *Verify Organization*.
4. Dobel-klik **`start.bat`**. Browser akan terbuka ke http://127.0.0.1:5000
   (Kalau `.env` atau kode diubah saat server sedang jalan, tutup jendela server lama lalu buka `start.bat` lagi.
   Cukup jalankan satu server.)

Mau memakai Claude API? Tambahkan API key Anthropic di ⚙️ Pengaturan API dan geser ke urutan paling atas.

## ⚙️ Pengaturan API (banyak kunci per layanan)

Satu halaman untuk semua kunci: Claude, ElevenLabs, OpenAI, plus status YouTube dan komponen (Blender, FFmpeg, Node).

- **Lebih dari satu kunci per layanan.** Urutan diatur dengan ▲▼. Kunci paling atas dipakai dulu; kalau kuotanya
  habis atau kuncinya ditolak, pekerjaan otomatis diulang dengan kunci berikutnya. Kunci yang gagal diistirahatkan
  (1 jam untuk kuota, 6 jam untuk kunci ditolak) lalu dicoba lagi. Riwayatnya ada di *Perpindahan kunci terakhir*.
- **Claude** punya dua jenis akun: *login* (Claude Code yang login dengan langganan di PC itu) dan *API key*
  (bayar per pemakaian). Keduanya bisa dicampur dalam satu urutan, misalnya login dulu lalu API key sebagai cadangan.
  Model dan ketelitian Claude juga dipilih di sini.
- **Tes** memeriksa satu kunci tanpa memakai kredit.
- **Ekspor / Impor** memindahkan semua API key ke PC lain lewat satu berkas (`kunci_impor.json`). Berkas itu berisi
  kunci asli: kirim lewat jalur tertutup dan hapus setelah dipakai. Login Claude dan login YouTube tidak ikut.
- Penyimpanan: `pengaturan/kunci.json` (tidak di-commit). Kunci tidak pernah ditampilkan utuh lagi di layar.

**Langganan Claude untuk tim.** Ketentuan Anthropic: satu langganan Pro/Max untuk pemakaian satu orang, dan
kredensial langganan tidak boleh dibagikan atau diteruskan lewat aplikasi lain. Karena itu aplikasi ini tidak
menyimpan, mengekspor, atau meneruskan login Claude; token langganan (`sk-ant-oat…`) ditolak. Untuk tim: tiap orang
login dengan akun Claude-nya sendiri di PC masing-masing (paket Team memberi kursi per orang dengan tagihan
terpusat), atau pakai API key dari platform.claude.com.

## 🖥️ Aplikasi desktop dan paket untuk tim

- **Di PC ini:** klik dua kali `Studio Video AI.exe` (dibuat oleh `buat_paket.py`) atau jalankan
  `.venv\Scripts\pythonw desktop.py`. Aplikasi tampil di jendela Windows asli (pywebview + WebView2, proses anak
  `desktop.py --jendela <url>`; kalau gagal, kode keluar 3 dan dipakai jendela Microsoft Edge mode aplikasi;
  `STUDIO_JENDELA=edge` memaksa Edge) dengan server tersembunyi di port 5610 ke atas. Membuka aplikasi lagi menulis
  tanda `pengaturan/jendela_baru` dan proses utama membuka jendela tambahan; aplikasi berhenti setelah semua jendela
  asli tertutup. Menutup jendela menghentikan aplikasi; kalau masih ada yang diproses,
  muncul pilihan untuk menyelesaikannya di latar belakang. `start.bat` (mode pengembangan, port 5000) tetap ada.
- **Membuat paket untuk tim:**

  ```bat
  .venv\Scripts\python buat_paket.py --zip
  ```

  Hasilnya `dist\Studio Video AI\` dan `dist\Studio-Video-AI-<versi>.zip` (±3 GB): kode, Python dan semua
  pustakanya, Blender, FFmpeg, Node, Remotion. PC tim tidak perlu memasang apa pun selain Claude Code (ada tombolnya
  di ⚙️ Pengaturan API). `.env`, `pengaturan/`, `channel/`, `projects/`, dan hasil film **tidak ikut**; sebelum
  selesai, paket diperiksa dan dibatalkan kalau ada kunci atau token PC ini yang terbawa.
- **Menyerahkan ke tim:** kirim zip-nya, lalu kirim berkas hasil **Ekspor API key** secara terpisah. Petunjuk untuk
  anggota tim ada di `PANDUAN_TIM.md` (ikut di dalam paket).
- **Memperbarui paket tim:** `.venv\Scripts\python buat_paket.py --kode` membuat `dist\Pembaruan-<versi>.zip`
  (kecil, hanya kode). Tim mengekstraknya ke atas folder aplikasi mereka.
- Catatan proses aplikasi desktop: `pengaturan\desktop.log`.

## Alur pemakaian

> Sejak versi 2.22 halaman utama aplikasi adalah **🧊 Film 3D**, dan halaman **Video satuan** (video 2D di bawah ini)
> tidak ditampilkan lagi. Proyek lama tidak dihapus (folder `projects/`), dan mesinnya masih dipakai Channel Harian
> jenis 2D. Untuk menampilkan lagi halamannya, tulis `VIDEO_SATUAN=1` di `.env` lalu jalankan ulang aplikasinya.
> Penjelasan tiap isian formulir Film 3D ada di menu **📖 Panduan**.

1. Tempel **naskah cerita / product knowledge**, lalu pilih mode narasi:
   - *Claude menulis narasi*: Claude meringkas materimu sesuai durasi target.
   - *Pakai naskahku apa adanya*: kata-katamu tidak diubah, Claude hanya membagi scene dan menentukan visualnya.
2. Upload **aset** (opsional) dan beri catatan singkat per file. PNG berlatar transparan paling bagus untuk foto produk.
3. Pilih **gaya ilustrasi** (atau biarkan Claude yang memilih), lalu klik **Susun naskah dulu** atau **Langsung jadi video**.
4. Di halaman proyek kamu bisa:
   - mengedit tiap scene: narasi, layout, prompt ilustrasi, gerak kamera, aset yang dipakai, teks di layar,
   - klik **🎨 Gambar ulang** di scene tertentu untuk variasi ilustrasi baru,
   - mengubah gaya ilustrasi dan warna video,
   - meminta Claude merevisi ("tampilkan produk lebih awal", "gaya lebih ceria"...),
   - menjalankan **1 · Naskah → 2 · Ilustrasi → 3 · Suara → 4 · Render**, atau **⚡ Semua**.
5. Download MP4 dan salin caption Instagram yang ikut dibuat Claude.

Kalau hanya visual yang diubah (bukan narasi), cukup **Render** lagi. Ilustrasi yang prompt-nya berubah akan dibuat otomatis,
sedangkan suara tidak perlu dibuat ulang.

## Animasi 2D (FFmpeg)

Pilih **Jenis visual → Animasi 2D** (default) atau **Campuran**. Cara kerjanya seperti boneka kertas:
1. Claude menentukan **pemeran** (orang, hewan, benda) dan, per scene, siapa yang muncul, gerakannya, posisinya, dan kapan muncul
   (saat kata tertentu diucapkan).
2. AI menggambar tiap pemeran **sekali** sebagai potongan berlatar transparan, plus latar tempat kejadian tanpa orang.
3. **FFmpeg** menganimasikan pemeran di atas latar. Gerakan yang tersedia: berjalan masuk, berjalan melintas, muncul,
   melompat-lompat, bergoyang (bicara/melambai), gemetar, jatuh lalu memantul, melayang, naik ke atas, terbang melintas, berputar.

Gerakannya sebatas seluruh badan (tangan dan mulut tidak bergerak terpisah). **Produk dan logo milikmu tidak pernah
dicerminkan, diputar, atau diubah**. Produk hanya digeser (muncul, jatuh memantul, melompat, melayang, naik). Pemeran yang sama dipakai ulang di banyak scene,
jadi tampilannya konsisten dan hemat biaya. Foto produkmu (PNG transparan) juga bisa ikut jadi "aktor". Di editor kamu bisa
mengubah deskripsi pemeran, klik 🎨 untuk menggambar ulang, dan mengatur aktor per scene.

## 🧊 Film 3D (Blender)

Tokoh kartun 3D dan dunianya dibangun **dengan kode di Blender**, tanpa gambar AI (biaya visual Rp0).
**Tokoh** bergaya kartun (warna rata bergaris tepi), sedangkan **benda dan latar realistis**: bahan kayu, logam,
batu, kain, kaca, dan air, tepi benda yang tumpul, cahaya matahari dengan bayangan lembut, langit berawan.
Claude cukup jadi "sutradara": menulis data adegan, Blender yang membangun, menggerakkan, dan merekam.

### Lewat aplikasi: menu 🧊 Film 3D

1. Buka menu **🧊 Film 3D**, tempel cerita atau bahannya, pilih durasi, kualitas render, dan suara, lalu klik
   **🎬 Buat film 3D**. Prosesnya berjalan di latar belakang (film 40 detik ±45–70 menit); progres dan log tampil di
   halaman filmnya. Halaman boleh ditutup, tetapi jendela `start.bat` jangan. Kalau terhenti, klik **▶ Lanjutkan**:
   naskah, suara, dan adegan yang sudah jadi tidak dibuat ulang.
2. Setelah selesai, videonya tampil di panel **Hasil**. Klik gambar kecil sebuah adegan untuk memutar adegan itu saja.
3. **🔁 Tata ulang**: tulis yang perlu dibenahi di kotak adegannya (atau di *Catatan umum*), lalu klik **Tata ulang**.
   Claude membaca catatanmu dan mengubah hanya yang kamu minta: posisi, gerakan, jumlah orang, kamera, tampilan
   tokoh, lokasi, juga bentuk benda (benda itu dirancang ulang). Mesin memeriksa hasilnya, lalu **hanya adegan yang
   berubah** yang dirender ulang. Narasi dan suara tetap, jadi tidak ada biaya ElevenLabs. Kalau kamu memang ingin
   narasinya diganti, centang *Izinkan narasi diubah* (suara adegan itu dibuat ulang dan memakai kredit).
4. Panel **Riwayat tata ulang** menyimpan catatanmu, ringkasan perubahan dari Claude, dan video sebelum tiap tata
   ulang (`versi_01.mp4`, ...) supaya bisa dibandingkan lewat pilihan *Versi yang ditonton*.
5. **Render ulang semua adegan** (di *Info & render ulang*) memakai naskah dan suara yang sama, misalnya untuk
   menaikkan kualitas dari *cepat* ke *tinggi*.

Hanya satu film yang diproses dalam satu waktu. Film yang dibuat lewat terminal (`film3d.py`) ikut tampil di halaman
ini karena foldernya sama: `studio3d/out/film_NAMA/`.

### Video asli di dalam film (animasi ↔ rekaman sendiri)

Di formulir Film 3D, isian **Video asli / rekaman sendiri** menerima sampai 6 klip (MP4, MOV, M4V, WEBM, MKV, AVI;
tegak atau mendatar): rekaman produk, cara pakai, testimoni, suasana toko. Film yang dihasilkan **berpindah antara
adegan animasi 3D dan potongan video itu**.

- Tiap klip diberi **keterangan** (apa yang tampak; kalau ada orang bicara, apa yang ia katakan), pilihan **suara**
  (*Narator bicara di atasnya* = suara klip dimatikan; *Pakai suara asli video* = narator diam selama potongan itu,
  cocok untuk testimoni), dan pilihan **tampilan** (*Utuh* = seluruh gambar tampil, sisa layar diisi bayangan kabur
  video itu sendiri; *Penuhi layar* = tepinya terpotong).
- Claude melihat lembar cuplikan tiap klip (6–10 gambar bertanda detik) sebelum menulis naskah, lalu memutuskan adegan
  mana yang memutar klip dan mulai dari detik berapa. Aturannya: tiap klip dipakai sedikitnya sekali, tidak ada
  potongan yang diputar dua kali, paling banyak dua adegan video berturut-turut, dan sedikitnya sepertiga adegan tetap
  animasi.
- Adegan video tidak melewati Blender: klipnya dipotong langsung dari berkas aslimu (`agents/klip_asli.py`), jadi
  hampir tidak menambah waktu render. Isi gambarnya tidak diubah (tidak dicerminkan, tidak diwarnai ulang, tidak
  ditarik); yang dilakukan hanya menegakkan menurut tanda rotasi kamera, menyesuaikan ukuran, menyamakan ke 24 fps,
  dan mengubah rekaman HDR ke warna layar biasa. Gaya gambar film tidak mengenai video asli.
- Klip yang lebih pendek daripada narasi adegannya diputar dari lebih awal, atau diperlambat (paling jauh setengah
  kecepatan) dan gambar terakhirnya ditahan; halaman film menampilkan catatannya di adegan itu.
- Lewat **Tata ulang** klip bisa dipindah atau dilepas, misalnya: "adegan 3 pakai video_2 mulai detik 4" atau
  "adegan 5 jadikan animasi". Menambah klip baru ke film yang sudah ada belum bisa: buat film baru.
- Berkas asli klip tersimpan di `studio3d/out/film_NAMA/aset/video_N.*` (daftarnya di `video.json`).

### Aset Blender buatan sendiri (produk 3D, tokoh/maskot)

Di formulir Film 3D, isian **Aset 3D buatan sendiri** menerima sampai 6 berkas `.blend` atau model `.glb` (buatanmu
atau tim animasimu). Aset itu dipakai di adegan sebagai salah satu bahan film: **produk** dalam bentuk 3D,
**tokoh/maskot**, atau benda lain.

- **Model `.glb` (glTF biner)** dari Blender atau aplikasi 3D lain bisa langsung diunggah, tanpa membuka Blender:
  program mengubahnya menjadi `.blend` dengan pengimpor glTF bawaan Blender (`studio3d/ubah_glb.py`), apa adanya.
  Teksturnya harus tertanam di dalam `.glb` (PNG/JPEG); depan model glTF otomatis menjadi depan aset; ukurannya dalam
  meter. Berkas `.gltf` (beberapa berkas terpisah) tidak diterima: ekspor sebagai `.glb`. Berkas `.glb` aslinya ikut
  disimpan di folder film (`aset/blend_N.glb`).

- **Menyiapkan berkasnya di Blender:** satu berkas = satu aset. Yang ikut adalah semua benda yang dirender di adegan
  aktif berkas itu (kamera, lampu, dan benda yang disembunyikan dari render tidak ikut). Depan aset menghadap sumbu
  **−Y** (arah depan bawaan Blender), sumbu tegak **Z**, ukuran dalam meter. Sebelum menyimpan, klik **File → External
  Data → Pack Resources** supaya gambar teksturnya ikut di dalam berkas. Berkas disimpan dari Blender 4.5 atau lebih
  lama (Blender di program ini 4.5); isi yang diambil dari berkas `.blend` lain (linked) harus dijadikan lokal dulu.
- **Pratinjau 3D sebelum dipakai:** begitu berkasnya dipilih di formulir, di bawah tiap berkas muncul gambar
  modelnya (±10 detik per berkas, dibuat Blender di komputer ini). Geser gambarnya atau penggesernya untuk memutar
  model itu satu putaran penuh (12 arah); gambar pertama = seperti dilihat kamera film. Di sebelahnya tertulis ukuran
  di berkas, jumlah segitiga, dan gerakan yang tersimpan. Berkas yang tidak bisa dipakai langsung diberi alasannya
  (tekstur belum dikemas, tidak ada benda, terlalu berat, bukan berkas Blender), jadi bisa diganti sebelum filmnya
  dibuat. Pratinjau tidak menyimpan apa pun (`POST /api/aset3d/pratinjau`, hanya dari halaman program ini).
- **Saat mengunggah**, tiap aset diberi **keterangan** (ini apa) dan **peran** (*Produk / benda* atau *Tokoh /
  maskot*). Berkasnya diperiksa sekali lagi saat film dibuat.
- **Ukuran di adegan ditentukan sutradara (Claude):** ia yang mengatur seberapa besar aset tampil di tiap latar supaya
  serasi dengan benda dan tokoh lain di sana (ukuran aslinya saat dipakai sebagai bendanya, diperbesar saat dijadikan
  pajangan; aset yang dipakai bersama diberi skala yang sama). Isian **Tinggi asli (cm)** boleh dikosongkan; isi
  hanya kalau ukuran di berkasnya bukan ukuran sebenarnya (misalnya model dibuat dalam satuan lain). Ukuran di
  adegan tertentu bisa diubah lewat catatan **Tata ulang** (contoh: "blend_1 lebih besar di adegan 3").
- **Tampil apa adanya:** bentuk, bahan, dan warnanya tidak diubah, tidak dicerminkan, dan tidak ikut gaya gambar film;
  yang diatur hanya ukuran (seragam), letak, dan arah hadapnya. Cahaya dan bayangannya mengikuti adegan, seperti benda
  lain.
- **Claude melihat gambar cuplikan** tiap aset sebelum menulis naskah dan memakainya sebagai benda siap pakai
  (`blend_1`, `blend_2`, ...): produk diberi bidikan sendiri dari dekat, diletakkan di atas meja/alas, atau diperbesar
  sebagai pajangan; di video promosi model produknya tampil di sedikitnya separuh adegan termasuk penutup.
- **Gerakan yang tersimpan di berkas ikut dipakai.** Aset bertulang (armature) memutar gerakan bernama
  `diam`/`idle` sepanjang adegan, `jalan`/`walk` selama ia berpindah tempat (badannya berbelok ke arah jalannya), dan
  gerakan lain (misalnya `lambai`) pada saat Claude memintanya sesuai narasi. Gerakan benda biasa (kipas berputar)
  diulang terus sepanjang adegan.
- **Batasnya:** tokoh buatan sendiri hanya bisa bergerak dengan gerakan yang ada di berkasnya. Ia tidak bisa memegang
  benda, menggerakkan mulut, atau melakukan aksi tokoh kartun bawaan; tanpa gerakan jalan ia tetap di tempatnya
  (boleh diputar pelan, muncul, hilang). Langkah kakinya mengikuti laju perpindahan secara perkiraan, jadi kaki masih
  bisa sedikit meluncur. Menambah aset ke film yang sudah ada belum bisa: buat film baru. Di Channel Harian belum ada
  isian aset.
- Kode Python di dalam berkas `.blend` tidak pernah dijalankan (`--disable-autoexec`). Berkas aslinya tersimpan di
  `studio3d/out/film_NAMA/aset/blend_N.blend` (daftarnya di `blend.json`); pemeriksanya `studio3d/periksa_aset.py`,
  pemasangnya `studio3d/aset.py`.

### Bentuk layar dan video panjang (YouTube)

- **Bentuk video**: *Tegak 9:16* (Shorts/Reels/TikTok) atau *Mendatar 16:9* (video YouTube biasa). Pada layar
  mendatar Claude menata tokoh berdampingan dan mengisi latar selebar layar, teksnya lebih kecil di tepi bawah.
- **Durasi target** 20 detik sampai 10 menit. Mulai **2 menit** film dianggap *video panjang* dan naskahnya dikerjakan
  per bab: (1) Claude menulis kerangka (semua tokoh, benda, lokasi, dan narasi seluruh adegan), (2) tiap bab ditata
  sendiri, beberapa bab sekaligus, (3) tiap bab dirender cuplikannya lalu dikoreksi, (4) mesin memeriksa semua adegan.
  Kalau terhenti di tengah (kuota Claude habis, listrik mati), **▶ Lanjutkan** meneruskan dari bab terakhir.
- **Bahan cerita** untuk video panjang perlu lebih lengkap (±1 halaman untuk 5 menit): Claude hanya memakai fakta
  yang kamu tulis, jadi bahan yang tipis menghasilkan video yang lebih pendek daripada targetnya.
- **Perkiraan** dengan kualitas standar di komputer tanpa kartu grafis terpisah: 3 menit ±3 jam, 5 menit ±4,5 jam,
  10 menit ±8 jam (hampir semuanya waktu render). Suara ElevenLabs ±700 karakter per menit video.
- **Tata ulang video panjang**: Claude memilah catatanmu dulu (perubahan tampilan tokoh, benda, dan lokasi dikerjakan
  di langkah ini), lalu hanya bab yang adegannya kamu sebut yang ditata ulang dan dirender ulang. Sebutkan nomor
  adegan atau menitnya supaya tepat sasaran.
- Terminal: `film3d.py NAMA "bahan" --detik 300 --mendatar`.

### Halaman 🧱 Aset (tokoh & benda dari prompt, dipakai lagi di film berikutnya)

Menu **🧱 Aset** membuat aset **sebelum** film dibuat: tulis prompt → Claude merancang → Blender merender → Claude
melihat hasilnya dan memperbaikinya → aset tersimpan di pustaka dan bisa dicentang di formulir Film 3D (isian **Aset
dari pustaka**) serta di pengaturan video Channel Harian.

- **Tokoh** tetap tokoh kartun bersendi (berjalan, bicara, ±40 aksi) tetapi bentuknya luwes. Isian tambahan di
  berkas tokohnya (`studio3d/characters/<id>.json`; tanpa isian ini tokoh dibangun persis seperti sebelumnya):
  `bentuk` (bentuk kepala `lonjong|bulat|kotak|segitiga|panjang|lebar|pir|telur` + pengali ukuran kepala, leher, bahu,
  pinggul, kaki, lengan, tebal, tangan, telapak), `mata` (gaya, warna, ukuran), `hidung`, `telinga`, `sembunyi`
  (bagian bawaan yang diganti pahatan), `pahatan` (kode pemahat untuk kepala hewan/robot, helm, tanduk, sayap, ekor,
  jubah; tiap bagian ditempel ke sendi badan sehingga ikut bergerak), dan `gerak` (kehalusan, tempo, ayunan lengan,
  panjang langkah). Kode pahatan hanya dijalankan lewat `studio3d/kode_aman.py`, sama seperti kode benda.
- **Benda**: *bergerak* (bagian yang bergerak dinyatakan sebagai sendi: roda, kaki, ekor, baling-baling, daun, ...)
  atau *diam*. Pengaturan gerak dari halaman disimpan di kunci `atur` berkas bendanya
  (`{"diam", "cepat", "sendi": {id: {"mati", "kuat", "cepat"}}}`) dan dibaca mesin saat merender; kode rancangannya
  tidak ikut berubah.
- **Mengubah**: *Ubah dengan Claude* (catatan bebas; rancangan lama disimpan sebagai versi) atau pengaturan langsung
  tanpa Claude. Riwayat, versi (`studio3d/out/aset_<jenis>_<id>/versi/`), dan prompt awal tersimpan.
- Aset milik halaman ini bercatatan `studio` di berkasnya. Benda bercatatan itu tidak pernah dirancang ulang oleh
  film atau Tata ulang (`blender_agent.prop_locked`). Film menyimpan salinan rancangan tokoh pustaka di naskahnya
  (`pustaka` di `naskah.json`), jadi film lama tidak berubah kalau asetnya diubah.
- Kode: `pustaka.py` (penyimpanan, versi, pekerjaan latar), `agents/aset_studio.py` (perancang + pemeriksaan
  visual), `templates/aset*.html`, `static/aset.js`.

#### Aset realistis + foto studio (versi 2.27)

Untuk **Benda**, isian **Tampilan → Realistis (foto studio)** membuat aset sedetail foto produk dan memotretnya di
studio. Bisa disertai **gambar acuan** (foto/poster produk); dengan gambar acuan bisa memilih **Seluruh isi gambar**.

- **Perancang** (`aset_studio.REALIS_SYSTEM` = aturan benda biasa + aturan realisme): ukuran asli, bentuk tak
  sempurna, warna berlapis, dan bahan baru di `BAHAN` (`build.py`): `karton`, `plastik_kilap`, `emas_kilap`,
  `logam_sikat`, `kristal`, `air_jernih`, `gel`, `daun_segar`, `buah_segar`, `buah_basah`, `kulit_kering`, `kelopak`
  (lapisan bening, tembus cahaya, hamburan bawah permukaan). Batas 250.000 titik per aset. Claude melihat render
  studionya dua kali dan memperbaikinya.
- **Gambar pengguna ditempel apa adanya**: `K.gambar(lebar, tinggi, potong)` di `pahat.py` membuat lembar bergambar
  dari potongan gambar acuan (empat pojok muka kemasan diluruskan); lembar itu tidak bisa dicerminkan atau dilebur.
  Berkas gambarnya disalin tanpa diubah ke `studio3d/props/gambar/<id>.<ext>` dan dicatat di berkas benda
  (`"gambar": {"acuan": "<berkas>"}`). Claude menerima gambar itu + salinan berkisi koordinat
  (`studio3d/out/acuan/`) supaya bisa menyebut pojok-pojoknya.
- **Aset di dalam aset**: `K.pakai(id, x, y, z, putar, skala)` menempatkan benda pustaka lain di dalam sebuah benda
  (satu tingkat; tampil persis seperti aslinya). Dipakai **Seluruh isi gambar**: `rencana_susunan` (Claude mendaftar
  benda di gambar) → tiap benda dibuat sebagai aset sendiri → perancang susunan menata semuanya dengan `K.pakai` dan
  membuat alasnya. Kemajuannya di `studio3d/out/aset_benda_<id>/susunan.json` (yang sudah jadi tidak diulang).
- **Studio** (`"lokasi": {"tanah": "studio", "latar": "#hex"}` di adegan): latar polos menyatu dengan lantai, lampu
  studio mengikuti ukuran benda (lampu aksen hanya menyinari bendanya), tanpa cuaca/hiasan. `"mesin": "cycles"` =
  pelacak cahaya di CPU (`sampel_cycles`). Klip pratinjau memakai EEVEE; `foto.jpg` memakai Cycles.
- Berkas benda realistis membawa `"realis": true`, `"latar"`, dan untuk susunan `"rasio"` (bentuk gambar acuan).
  Benda tanpa kunci-kunci ini dan adegan tanpa lokasi studio dibangun persis seperti sebelumnya.

#### Foto sisi lain produk + halaman 🎬 Video Produk (versi 2.28)

- **Foto sisi lain** (formulir Aset, tampilan Realistis): selain gambar acuan (= depan), pengguna bisa mengunggah foto
  `belakang`, `kiri`, `kanan`, `atas`, `bawah` (`aset_studio.SISI`; isian `sisi_<nama>`). Berkasnya disalin tanpa
  diubah ke `studio3d/props/gambar/<id>__<sisi>.<ext>` dan dicatat di berkas benda (`"gambar": {"acuan": ...,
  "belakang": ...}`). `K.gambar(..., nama="belakang", hadap="belakang")` di `pahat.py` membuat lembar bergambar yang
  sudah **diputar** menghadap sisi itu (tidak pernah dicerminkan). Claude menerima tiap foto polos + berkisi, dan
  pemeriksaannya melihat render dari depan, kanan, belakang, kiri (+ atas kalau ada foto atasnya).
- **🎬 Video Produk** (`/promosi`; `promosi.py`, `agents/promosi_studio.py`, `templates/promosi*.html`,
  `static/promosi.js`): video promosi tanpa narasi dari aset realistis. Alurnya: mesin mengukur "pemain" asetnya
  (tiap benda `K.pakai` = satu pemain; `pemain.json`) → **satu panggilan Claude** menulis koreografi
  (`KOREO_SCHEMA`: bidikan `kamera`, `gerak` benda, `efek` cahaya, `latar`, `buka`/`tutup`) → `rapikan_koreo`
  membatasi semua angka → Blender merender (EEVEE, studio yang sama dengan foto studio) → kilat/gelap/buka/tutup
  dicampurkan pada gambar hasil render → `video.mp4` + `sampul.jpg` di `studio3d/out/promosi_<id>/`.
- **Mesin** (`build.py`): mode koreografi hanya aktif kalau adegannya studio DAN membawa kunci `koreo`
  (`KOREO`); tanpa itu tidak ada kode baru yang berjalan. Gerak: `jatuh`, `terbang`, `muncul`, `putar`, `ayun`,
  `melayang`, `pecah`, `denyut`, `hilang`. Efek: `kilau`, `sinar`, `sorot`, `redup`, `konfeti`, `kerlip`, `cincin`.
  Peralihan bidikan: `potong`, `sapu`, `kilat`, `gelap`. Produk tidak pernah diubah atau dihilangkan; produk tanpa
  foto belakang tidak diputar penuh (`putar` → `ayun`) dan kamera dibatasi ke sisi depannya.
- "Render ulang" memakai `koreo.json` yang tersimpan (tanpa Claude). Satu video dalam satu waktu; ikut dihitung di
  `busy_jobs()`.

#### Aset realistis dari video produk (versi 2.30)

- Formulir Aset (Benda, Realistis): isian `video` = video produk berkeliling. Disalin ke folder kerja aset
  (`video_produk.<ext>`, `minta["video"]`). Saat asetnya dibuat, `pustaka._dari_video` menjalankan
  `agents/video_sisi.dari_video`: 36 gambar calon dari seluruh video (ffmpeg; tiap calon = yang paling tajam dari 3
  gambar berurutan) -> lembar kontak bernomor -> Claude 1 (`PILIH_SYSTEM`) memilih gambar untuk depan, belakang,
  kiri, kanan, atas, bawah -> Claude 2 (`SUDUT_SYSTEM`) menandai keempat sudut tiap sisi (atau kotak + putaran untuk
  sisi lengkung) -> `luruskan` (transformasi perspektif PIL; tidak pernah dicerminkan, warna tidak diubah) -> gambar
  acuan + foto sisi (`S.siapkan_acuan`), lalu jalur foto multi-sisi 2.28 seperti biasa. Foto unggahan pengguna
  diutamakan; video hanya mengisi sisi yang kosong. Hasil langkah ini dicatat di `minta["video_sisi"]` (tidak diulang
  kalau pekerjaan diulang) dan `dari_video.jpg` (ditampilkan di halaman aset).
- Arah sisi atas/bawah yang diluruskan cocok dengan `K.gambar(hadap=...)`: atas = tepi yang menyentuh sisi belakang
  di atas gambar; bawah = tepi yang menyentuh sisi depan di atas gambar.

#### Warna aset realistis (versi 2.34)

- `studio3d/pahat.py`: `.gradasi([c1, c2, ...])` banyak warna (boleh `(posisi, warna)`), `.melingkar(tengah, tepi,
  sumbu=...)` gradasi dari tengah ke tepi melintang sumbu (dinormalkan elips), `.lekuk(warna)` / `.tonjol(warna)` warna
  di cekungan / tonjolan (kelengkungan setempat per titik dikurangi lengkung bentuk keseluruhan, dihitung sebelum
  pemadatan, disimpan di lapisan titik sementara `lk`), `K.campur`, `K.atur_warna`, dan pipet `K.warna_acuan(x, y,
  r, nama, ambil)` yang membaca gambar acuan (`build.pipet_gambar`: `gambar` benda, `lihat_acuan`, atau gambar
  acuan susunan induknya; diperkecil ke 360 piksel, sRGB -> linear, latar tembus = putih). Bacaan pipet dilaporkan
  ("INFO PIPET ...") dan diteruskan ke Claude saat memeriksa.
- Rancangan baru ber-`warna_v: 2` (`blender_agent._clean_kode`): campuran warna gradasi/noda/sisi di OKLab, dan bidang
  lebar dipadatkan (`_padatkan`: poke n-gon > 5 sisi, bagi sisi > 3,5 % diagonal, maks. +6000 titik; sebelum `.halus()` 7 % dan +1500) supaya gradasi
  tampak. Rancangan lama (tanpa `warna_v`) dibakar persis seperti dulu; benda di dalam benda (`K.pakai`) memakai
  versinya sendiri.
- `build.rinci`: Subsurface Radius bahan ber-SSS mengikuti warna bendanya (dicampur 30 % putih), bukan merah kulit
  untuk semua benda.
- Bagian susunan menyimpan `lihat_acuan`; "Ubah dengan Claude" memakai gambar acuan yang hanya dilihat itu (atau
  gambar induk susunan untuk aset lama). `REALIS_ATURAN`, `ACUAN_LIHAT`, `REALIS_LIHAT`, dan `PROP2_SYSTEM`
  menjelaskan alat warna baru dan pemeriksaan warna terhadap gambar.

#### Tampilan editor (versi 2.33)

- Semua halaman memakai kerangka `templates/base.html`: lajur ikon kiri (`nav.rail`), bilah atas (jejak halaman +
  status layanan), bilah status bawah (`/api/_aktivitas` tiap 6 detik), laci Panduan (`/panduan?embed=1` di iframe;
  `X-Frame-Options: SAMEORIGIN`), dan penampil gambar. Perilaku bersama ada di `static/kerangka.js` (tanda `?`, F1,
  Esc, `data-kirim` = Ctrl+Enter, `details.sec[data-ingat]` diingat di localStorage, tautan `target=_blank` ke halaman
  sendiri dibuka di jendela yang sama).
- Ruang kerja Film 3D / Video Produk / Aset: `.ws` tiga kolom = daftar (`_daftar_film.html`, `_daftar_promosi.html`,
  `_daftar_aset.html`), tengah (kotak prompt `textarea.prompt` saat membuat; pratinjau + kemajuan saat membuka), kanan
  (pengaturan saat membuat; panel **Perubahan** saat membuka). Nama isian formulir dan id yang dipakai skrip tidak
  berubah. Keterangan panjang dipindah ke halaman Panduan (bagian baru: tata-letak, tata-ulang, render-ulang,
  pengaturan-api, pengaturan-langganan, pengaturan-pindah, channel-harian, youtube-hubungkan).
- Video Produk: "Buat versi lain" diganti formulir **Buat versi baru** di panel Perubahan (arahan, lama, mutu; aset dan
  bentuk ikut video yang dibuka), POST ke `/promosi` seperti formulir baru.
- `buat_paket.py`: `PUSTAKA_BARU` (pywebview, pythonnet, clr_loader, proxy_tools, bottle) disalin ke runtime paket dan
  ikut di zip pembaruan `--kode`.

#### Panggung bebas Video Produk (versi 2.32)

- **Tidak ada pilihan panggung lagi.** Panggung, gerak kamera dan gaya gambar video baru berasal dari arahan
  pengguna (`minta["catatan"]`, sampai 3000 huruf; `minta["panggung"] = "bebas"`). Program hanya menyediakan
  kemampuannya; Claude yang merancang.
- **Kode panggung** (`koreo["panggung_kode"]`, penanda mesin `BEBAS`): program pendek tulisan Claude yang memanggil
  kotak alat `P` (`build.py`, kelas `Panggung`) dan pemahat `K` (`pahat.py`), dijalankan lewat
  `kode_aman.jalankan(..., tambahan={"P": P}, nama="<panggung>")` dengan pembatasan yang sama seperti kode benda.
  `P`: `latar` (gradasi dunia + warna pudar lantai), `kabut` (volume di dunia), `matahari`, `tampilan` (AgX
  kuat/netral/lembut/datar/tajam, Filmic, Standard, hitam putih; eksposur, pendar, vinyet, saturasi), `lantai`,
  `air` (bidang air 2.31 yang kini bisa diatur: `_air_bidang`), `podium` (bertingkat, bulat/kotak/segi6/segi8),
  `benda` (bentuk K apa pun, boleh bercahaya), `pakai` (aset pustaka berkode sebagai hiasan), `gelembung`
  (`air_gelembung` dengan jumlah/besar/warna), `lampu` (area, bulat, garis, sorot, titik, matahari; kuat 1 = lampu
  utama di jarak berapa pun), `lampu_studio` (lembut, iklan, dramatis, atas, jendela), `gerak` / `goyang` /
  `putar_terus` (benda panggung dan lampu). Perintah dicatat lalu dijalankan berurutan (latar & warna dulu). Kesalahan
  ditulis sebagai `PANGGUNG_GALAT baris N: ...`; perintah lain tetap dibangun. Tanpa lampu dari kode: susunan lampu
  iklan 2.31. Bahan baru: marmer, marmer_kusam, cermin, krom, satin, beludru, beton, pasir, akrilik, kaca_buram.
  Produknya tidak terjangkau kode panggung.
- **Kamera & gerak bebas**: bidikan boleh punya `jalur` (titik kunci posisi/arah pandang/lensa/fokus, lengkung
  Catmull-Rom); gerak benda boleh `jalur` (titik kunci geseran/putaran/skala satu angka positif). `rapikan_koreo`
  dengan kode panggung hanya membatasi angka yang mustahil; tanpa kode panggung (video lama) aturannya persis 2.31.
- **Sebelum render panjang** (`promosi._siapkan_panggung`): mesin menyusun adegan tanpa render
  (`galat_panggung`); kode yang melanggar pembatas atau gagal dijalankan dikirim balik ke Claude
  (`perbaiki_aturan`, `perbaiki_panggung`, masing-masing paling banyak 2 kali); lalu 2-3 gambar uji cepat dilihat
  Claude (`tinjau_panggung`), yang boleh mengganti kode panggungnya. Biasanya 2 panggilan Claude per video.
- **Vinyet** dipasang aplikasi pada frame hasil render (`tampilan.json` dari mesin, `_vinyet`), sama di semua versi
  Blender.
- Video 2.31 ke bawah: `adegan_promosi` dan `rapikan_koreo` menghasilkan adegan yang sama persis (diuji, juga gambar
  hasil render identik per piksel untuk panggung air dan studio polos). Render ulang tidak lagi bisa mengganti
  panggung.

#### Panggung "air & gelembung" Video Produk (versi 2.31)

- **Pilihan panggung** (`promosi_studio.PANGGUNG`, disimpan di `minta["panggung"]`): `air` (bawaan video baru) atau
  `polos` (studio 2.28-2.30). Video tanpa kunci itu = `polos`, jadi video lama tidak berubah. Render ulang boleh
  mengganti panggung tanpa Claude (`cincin`/`konfeti` dibuang di panggung air oleh `adegan_promosi`).
- **Mesin** (`build.py`, hanya bila `koreo["panggung"] == "air"`, penanda `AIR`): `air_palet` (semua warna set dari
  satu `latar`, dibuat sedikit lebih berwarna bila pucat/kusam), `build_air_world` (gradasi yang dilihat kamera DAN
  dipantulkan/dibiaskan), `air_panggung` (podium dua tingkat di bawah susunan, air = bidang luas "Tanah" dengan
  riak di shader: riak tetap + paket gelombang tiap pendaratan dari `KOREO_S["guncang"]`, waktu = simpul Value yang
  dianimasikan), `air_lampu` (kotak cahaya utama, dua lampu tepi, satu lampu atas; nama berawalan Depan/Tepi/Atas
  supaya ikut `redup`), `air_gelembung` (±20 bola air bening yang diletakkan di tempat yang terlihat kamera; bola
  yang menutupi produk dibuang: di bidikan penutup tidak boleh menyentuh persegi produk di layar, di bidikan lain
  tidak boleh menutupi tengahnya; kamera tidak pernah menembus bola), efek baru `gelembung` (`kx_gelembung`).
  Kamera tidak turun di bawah air. Warna: AgX "Punchy" (`tampilan: agx_kuat`); "Standard" membuat putih kemasan
  terbakar.
- **Sutradara**: `rancang_koreo(..., panggung="air")` menambahkan `AIR_TEKS` (warna latar nada sedang dari palet
  produk, bidikan lebar 1,6-2,4 pada produk, bidikan penutup rendah dan lebar, tanpa cincin/konfeti).
- **Perbaikan kamera** (semua video produk, juga studio polos): kamera dan datanya kini ber-Action sendiri
  (`build_camera`, hanya bila `KOREO`). Sejak Blender 4.4 keduanya berbagi satu Action dan `_fcurves(cd)` hanya
  melihat kurva objek, jadi lensa/fokus tidak ditahan di potongan bidikan: gambar terakhir sebelum potongan buram
  oleh zoom ke lensa bidikan baru, dan peralihan `larut` memakai gambar buram itu setengah detik. Film biasa tidak
  diubah.
- Cycles diukur ±4x lebih lama daripada EEVEE di komputer tanpa kartu grafis dengan rupa hampir sama, jadi tidak
  dipakai.

#### Efek Video Produk yang lebih halus (versi 2.29)

- **Bentuk efek** (`build.py`, hanya kode koreografi): `kx_mat` = bahan efek yang bentuk cahayanya dihitung per piksel
  pada cakram datar (`_kx_cakram`), jadi tidak ada tepi tajam: `cincin` (pita melingkar yang memudar), `sinar`
  (berkas yang memudar ke ujung dan ke samping), `titik` dan `bintang` (butir cahaya, selalu menghadap kamera lewat
  `_kx_hadap`). `kilau` = pita cahaya miring yang menyapu produk (bukan bulatan). Sorot bertepi lembut; semua efek
  menyala dan padam lebih landai. Guncangan kamera saat benda mendarat lebih pelan, sapuan kamera lebih lembut.
- **Pendar** (`pasca_koreo`): cahaya yang lebih terang daripada putih kertas berpendar (compositor Glare/Bloom);
  cetakan produk tidak diolah.
- **Mutu** (`promosi_studio.MUTU_ATUR`): `halus` (bawaan: 1080p penuh, 30 gambar/detik, 12 sampel, buram gerak 2
  langkah), `cepat` (720p diperbesar, 24 gambar/detik, seperti 2.28), `tinggi` (label "Tertinggi": mutu mesin
  `tinggi`, 30 gambar/detik, 24 sampel). Mesin membaca kunci adegan `_skala` (ukuran render) selain `sampel` dan
  `_blur_langkah`.
- **Peralihan**: `larut` (gambar terakhir bidikan lama memudar setengah detik di atas bidikan baru; `_larut`), dan
  kilat / gelap / buka / tutup dihitung dalam detik dengan naik-turun landai (`_kedip(koreo, durasi, fps)`).
  `rapikan_koreo`: `sapu` dan `kilat` masing-masing paling banyak sekali (sisanya `larut`), efek cahaya paling
  singkat 2 detik (`EFEK_MINIMAL`). Arahan sutradaranya (`KOREO_SYSTEM`) meminta tempo yang tenang.

### Gerak tokoh lebih halus

Isian **Gerak tokoh** (Biasa / Halus / Sangat halus) di formulir Film 3D dan Channel Harian. *Biasa* = persis seperti
sebelumnya. Dua pilihan lain memberi tiap tokoh utama pengaturan `gerak`: isyarat masuk dan keluar lebih landai, pegas
sendi lebih lunak, leher dan kepala bergerak terpisah, dan gerak dihitung 6 kali per gambar. Tokoh dari halaman Aset
memakai pengaturan geraknya sendiri.

### Gerak detail: interaksi dan gerak bebas (versi 2.35)

- **Interaksi** (`catalog.AKSI_SASARAN`): aksi tokoh `menendang`, `bersalaman`, `berpelukan`, `tos`, `memberi`,
  `menepuk_bahu`, `meraih`, dan `tunjuk` dengan kolom naskah `sasaran` (id tokoh lain / benda; `ke` [x, y] untuk arah
  bola). `build.siapkan_interaksi` menyisipkan jalan mendekat bila jaraknya belum pas (`JARAK_MITRA`), menambahkan aksi
  balasan ke pasangannya (`PASANGAN`, mis. memberi -> menerima), dan untuk `menendang` memberi bendanya gerak
  `melambung` (melambung, memantul, menggelinding, `Thing.state`). Posenya (`IA`) memakai waktu adegan sungguhan
  sehingga kedua tangan bertemu; `memberi` memindahkan benda genggam ke tangan penerima (`serah_terima`).
  Waktunya dijaga `_atur_waktu`: tiap interaksi sedikitnya `IA_MIN` detik (salaman 1,6), aksi sesudahnya digeser
  (jeda `JEDA_IA`) supaya tidak bertumpuk, dan kalau jalan mendekatnya makan waktu, langkahnya dipercepat sampai jalan
  cepat lalu tangan sudah terulur pada langkah terakhir (sisa yang melewati akhir adegan dipadatkan).
- **Gerak bebas** (`gerak_bebas`, kolom `gerak`): urutan pose-kunci di `studio3d/gerak/<id>.json` (sendi dalam derajat,
  `tangan_kanan_ke` / `tangan_kiri_ke` = titik [x kanan, y depan, z atas] meter yang dicapai lewat IK; sendi yang tidak
  ditulis di sebuah kunci = 0). Dihaluskan Catmull-Rom (`_gerak_bebas`), diulang bila `ulang`, sekali jalan memakai
  kecepatan aslinya. `agents/gerak_agent.ensure_moves` (dipanggil `blender_agent.render`) merancang gerak yang belum
  ada: Claude menulis kuncinya, render uji dari depan dan samping, Claude memeriksa lembarnya lalu membetulkan (2
  panggilan), disimpan ke pustaka. Sutradara melihat isi pustaka (`director3d._gerak_rule`). Paket: `studio3d/gerak`
  hanya ditambah, tidak pernah dihapus (seperti `studio3d/bunyi`).
- Tokoh rangka `manusia` dan film lama (`"gerak": "lama"`) tidak memperagakan interaksi/gerak bebas (hanya mendekat dan
  menghadap). Naskah lama tanpa kolom baru menghasilkan adegan yang sama persis.

### Gaya bercerita (versi 2.36)

Aturan STORY di `director3d.system_prompt` kini memberi sutradara pilihan **suara narasi**: pencerita (orang ketiga),
**aku** (orang pertama; "POV"/"sudut pandang" di permintaan berarti ini) atau **kamu** (orang kedua). Dengan aku/kamu,
tokoh utama tampil di hampir setiap adegan dan kamera mengikutinya; tetap satu narator, ucapan orang lain dilaporkan
narasi, bukan dialog. Aturan **SHOW LIFE, NOT TALK**: `bicara` hanya selama narasi melaporkan seseorang berbicara, dan
tidak pernah menjadi aksi utama dua adegan berturut-turut. Cerita rekaan / "bagaimana jika" boleh mengarang situasi
sehari-hari, tempat, dan orang, tapi tidak boleh mengarang statistik, tanggal, atau nama sungguhan; tiap adegan = kejadian
baru di tempat baru dan masalahnya makin besar. Tidak ada isian formulir baru. Uji dengan "Apa yang terjadi ketika online
payment tiba-tiba hilang… dari POV tokoh utamanya": 9 adegan, narasi "aku", 0 adegan `bicara` (film lama: sekitar 1 dari
3 adegan).

### Membawa benda dan kamera bebas (versi 2.37)

**Membawa benda** (`studio3d/build.py`, blok `Bawaan`): benda di `pegang` tokoh kartun tidak lagi ditempel di tangan
kanan. Kolom baru tokoh: `cara_pegang` (genggam, jinjing, kepit, dua_tangan, peluk, gendong, panggul, junjung,
angkat_tinggi, punggung, seret; daftar `catalog.CARA_PEGANG`), `berat_pegang` (ringan/sedang/berat: badan condong,
lutut menekuk, langkah pendek, wajah menahan), `pegang_kedua` + `cara_pegang_kedua`. Aksi baru `angkat_benda`
(`sasaran` = benda di lokasi: berjalan, jongkok, genggam, angkat), `bawa` (ganti cara di tengah adegan) dan `taruh`
(di tanah atau di atas `sasaran`). Letak benda dihitung di ruang dada dari ukuran bendanya, lengan memakai IK ke titik
genggam setelah pegas gerak, dan bendanya di-keyframe sebagai matriks dunia. Tiap tangan memegang satu benda
(`_bagi_tangan`); benda yang terlalu tinggi untuk dijinjing pindah ke cara lain. Tidak berlaku untuk figuran, rangka
manusia realistis, atau `gerak_v` lama.

**Kamera** (`_shot_cam`, `camera_track`): jenis baru orbit, lintas, zoom, vertigo, pov, bahu, atas, kejar, jalur;
bidikan `detail`; ketinggian `tanah`; kolom opsional `elevasi`, `lensa`, `miring` (+ `_akhir`) dan `jalur` (titik
{u, sudut, elevasi, jarak, lensa, miring}). Naskah baru menulis `kamera_v: 2` → adegan mendapat `kamera_v: 2`: bingkai
`full`/`lebar` lebih rapat dan maket isometrik boleh berputar/berganti elevasi. Prompt sutradara kini meminta 3-6
bidikan per adegan, latar padat (tidak ada tanah/langit kosong) dan benda kecil di tempat aslinya dengan bidikan
`detail`, bukan melayang besar. Adegan lama tanpa kolom baru dirender sama persis.

### Penata latar (versi 2.38)

Naskah baru menulis `latar_v: 2`. Tiap lokasi punya `ruang` (luar / dalam / kecil, `catalog.RUANG`), `tabur` (taburan
lantai buatan mesin, `catalog.TABUR`; di dalam ruangan hanya `TABUR_DALAM`), `latar_belakang` (benda pengisi kejauhan)
dan `latar_depan` (benda kecil di tepi bawah bidikan dekat); `properti` boleh `pola: "baris"`. Di `build.py`:
`tabur()` menebar taburan di sekitar jalur tokoh dan ke arah pandang kamera, `latar_belakang()` mengisi kejauhan per
arah pandang tiap shot (lebih jauh dari lingkaran kamera; benda yang menghalangi shot lain hanya tampil di shot yang
tidak terhalang), `latar_depan()` memasang satu benda dekat lensa yang hanya tampil selama shot itu, dan pemeriksaan
mengukur `isi` tiap shot (bagian gambar yang bukan tanah/langit polos; < 30% = peringatan untuk Claude). Adegan tanpa
`latar_v` tetap memakai `dress()` lama dan dirender sama persis. Perbaikan: `kamera_v` dan `latar_v` kini ikut
naskah hasil koreksi Claude (`_carry`); di 2.37 penanda `kamera_v` hilang setelah koreksi.

**Duduk (naskah `latar_v` 2).** `tata_kursi()` memberi tokoh yang duduk kursi tepat di bawahnya (tingginya
disesuaikan, badan diangkat sedikit kalau kursinya lebih tinggi dari kakinya), menaruh meja yang dihadapinya di
depannya setinggi tangan dengan sisi depannya menghadap tokoh, dan menahan tokoh tetap duduk sampai aksi yang perlu
berdiri. `Actor.z` turun selama duduk (untuk kamera). Tokoh "mata kamera" tidak dirender selama shot `pov`. Benda
yang menimpa jalur tokoh digeser menjauhi tokoh (dulu selalu ke +y, sehingga meja bisa terlempar ke belakang tokoh).

**Video Produk: gambar per detik.** `minta.json` boleh berisi `fps` 24 atau 30 (`promosi_studio.FPS_PILIH`); tanpa
kunci itu `fps_mutu()` memakai bawaan mutunya (Cepat 24, Halus/Tertinggi 30), jadi video lama tetap sama. Formulir,
"Buat versi baru", dan "Render ulang" (tanpa Claude) punya pilihan ini.

**Peluncur desktop** (`desktop.py`): kalau server versi lain folder yang sama masih berjalan (mis. ditimpa paket
pembaruan saat masih terbuka), pengguna ditanya untuk menutupnya dulu; sebelumnya jendela baru tersambung ke server
lama sehingga halaman baru 404.

### Lanjut otomatis (antrean film) dan prompt awal

Saklar **🔁 Lanjut otomatis** di atas daftar film: begitu satu film selesai atau gagal, server mencari film lain yang
belum selesai dan diizinkan (`otomatis` di `film.json`; kotak centang di formulir, daftar film, dan halaman film), lalu
meneruskannya dengan mode *Lanjutkan*, urut dari yang paling lama dibuat. Film yang gagal dilewati sampai dijalankan
lagi oleh pengguna. Keadaannya di `studio3d/out/antrean.json`; setelah aplikasi dibuka lagi antrean dimulai dengan
tombol **Mulai antrean sekarang**. Prompt awal tiap film disimpan sekali di `prompt_awal.txt` di folder filmnya (dan
tetap ada di `film.json` → `cerita`) dan tampil di panel **📝 Prompt awal** halaman film.

**⏸ Jeda** (v2.25): film yang sedang diproses bisa dijeda dari halaman filmnya atau dari daftar film
(`POST /api/film3d/<id>/jeda`, `films.pause`). Pekerjaannya berhenti di titik aman berikutnya (tiap baris log/kemajuan
memeriksa permintaan jeda dan melempar `films.Jeda`): render Blender dihentikan segera, langkah Claude/ElevenLabs yang
sedang berjalan diselesaikan dan disimpan dulu. Status `paused` tersimpan di `status.json`; **Lanjutkan** meneruskan
dari yang sudah jadi (untuk film pendek, naskah yang sudah ditulis disimpan di `naskah_jeda.json` sampai `naskah.json`
jadi). Film yang dijeda dilewati antrean sampai dilanjutkan pengguna, dan menjeda tidak memicu film berikutnya.

### Backsound (musik milik sendiri, volume otomatis)

Isian **Backsound** di formulir Film 3D memasang **berkas musik milik pengguna** (MP3/WAV/M4A/AAC; dipilih dari folder
`assets/` atau diunggah di formulir, lalu tersimpan di folder itu) di belakang narasi dan efek suara. Tidak ada AI
dan tidak ada kredit yang dipakai.

- **Volume otomatis** (`agents/bunyi.py`, `lajur_musik`): kerasnya musik diukur, lalu ditaruh terhadap kerasnya
  narasi film itu: ±20 dB di bawah narasi selama narator bicara, ±12 dB di bawah saat ia diam (pembuka, jeda panjang,
  adegan tanpa kata, penutup). Musik sudah turun sebelum kata pertama dan tidak naik-turun di jeda napas. Narasi
  sendiri tidak dipelankan.
- **Penggeser volume** 0–100: 50 = takaran otomatis; 100 = +12 dB, 25 = −12 dB, 0 = tanpa musik.
- Musik mulai dari awal berkas, masuk halus (0,8 dtk), keluar halus (2 dtk); yang lebih pendek dari film diulang
  dengan sambungan dilebur.
- **Mengubah**: panel **🔊 Efek suara & backsound** di halaman film (pilih/unggah/dengarkan musik, geser volume,
  *Terapkan*) hanya menggabung ulang video, tanpa merender. Channel Harian: `film_musik` + `film_musik_volume`.
- Naskah dan permintaan ke sutradara tidak berubah; kalau berkas musiknya hilang atau rusak, film tetap jadi tanpa
  backsound (ada `WARNING` di log).

### Efek suara (ElevenLabs Sound Effects)

Isian **Efek suara** di formulir (bawaan: *Sedang*) memberi film **suasana tempat** (hujan, pasar, jangkrik malam,
angin) dan **bunyi kejadian** yang tampak di gambar (mesin, ledakan, langkah pasukan, sorak), diputar **di bawah
narasi**. Narasi tidak dipelankan; tidak ada musik.

- **Cara kerja**: setelah naskah jadi, Claude menentukan bunyi tiap adegan dan waktunya (±1 menit; naskah dan aturan
  sutradara tidak berubah, rencananya disimpan terpisah di `bunyi.json`). Bunyi yang belum ada dibuat ElevenLabs
  (`POST /v1/sound-generation`, model `eleven_text_to_sound_v3`) lalu disimpan di **pustaka bunyi**
  `studio3d/bunyi/NAMA.mp3` + `.json`; film berikutnya memakai bunyi yang sama tanpa biaya. Pencampuran dilakukan
  `agents/bunyi.py` (numpy + FFmpeg): suasana ±18 dB, bunyi yang berlangsung ±12 dB, dan bunyi sekali ±6 dB di bawah
  kerasnya narasi; hasilnya stereo 44,1 kHz.
- **Biaya**: ±10 kredit ElevenLabs per detik bunyi **baru** (suasana 10 detik, bunyi berlangsung 6 detik, bunyi sekali
  0,5–5 detik). Film contoh 59 detik dengan pustaka kosong: 13 bunyi = 769 kredit; film berikutnya makin murah karena
  bunyinya dipakai ulang. API key ElevenLabs harus punya izin **Sound Effects**.
- **Mengubah**: panel **🔊 Efek suara** di halaman film mengganti tingkatnya (*Pelan / Sedang / Keras / Tanpa*) atau
  memberi efek suara ke film lama, tanpa merender ulang (videonya hanya digabung lagi). Permintaan khusus ditulis di
  **Tata ulang** (“adegan 3: suara hujannya lebih pelan”, “tambahkan suara ombak di adegan 5”); catatan yang hanya
  tentang efek suara tidak merender ulang gambarnya.
- Potongan **video asli** tidak diberi efek suara. Kalau efek suara gagal dibuat (kredit habis, tanpa internet),
  filmnya tetap jadi dengan narasi saja.
- Channel Harian: isian yang sama ada di *Pengaturan channel → Video & suara* (bawaan *Sedang*).

### Mesin dan perintah terminal

- **Pasang Blender** (sekali): unduh *Blender 4.5 LTS* versi **zip portable** dari blender.org, ekstrak, lalu ganti nama
  foldernya menjadi `blender` di folder proyek (harus ada `blender\blender.exe`). Tidak perlu diinstal ke Windows.
- **Tokoh** = file JSON di `studio3d/characters/` (bentuk & warna: usia, badan, kulit, rambut, penutup kepala, baju,
  bawahan, sepatu, kumis/kacamata). Tambah tokoh dengan menyalin file yang ada, atau minta Claude:
  `.venv\Scripts\python uji3d.py --karakter "nenek penjual jamu berkebaya ungu"`.
- **Benda tanpa batas**: benda bawaan ada di `studio3d/catalog.py`. Benda lain yang disebut adegan (mis. `"jenis": "sumur_batu"`)
  otomatis **dirancang Claude dari bentuk dasar** (14–90 bagian, tiap bagian punya `bahan`: kayu, papan, logam, besi,
  batu, bata, tembok, genteng, kain, kaca, air, ...) saat render, diperiksa dari hasil rendernya, lalu disimpan di
  `studio3d/props/` untuk dipakai ulang. Manual: `.venv\Scripts\python uji3d.py --benda "kapal layar kayu"`.
  Hasil yang kurang bagus bisa dihapus filenya lalu dirancang ulang.
- **Adegan** = naskah sutradara JSON di `studio3d/scenes/` (lokasi & waktu, benda, tokoh + aksinya, shot kamera).
  Pilihan yang tersedia ada di `studio3d/catalog.py`.
- **Uji coba**: `.venv\Scripts\python uji3d.py` (atau `--preview` untuk versi cepat). Hasil: `studio3d/out/`.

- **Film lengkap dari satu cerita** (naskah + suara ElevenLabs + render + teks):
  `.venv\Scripts\python film3d.py NAMA "bahan cerita" --detik 40`. Hasil di `studio3d/out/film_NAMA/`.
  Menjalankan ulang perintah yang sama melanjutkan dari tahap terakhir (suara tidak dibuat ulang).
  - `film3d.py NAMA --render-ulang`: render ulang semua adegan (naskah dan suara tetap).
  - `film3d.py NAMA --tata-ulang`: Claude memeriksa dan menata ulang adegan film yang sudah ada dengan mesin terbaru
    (posisi, figuran, kamera). Narasi dan suara tidak berubah, jadi tidak ada biaya suara baru.

Cara sutradara (`agents/director3d.py`) menjaga kualitas untuk naskah apa pun:
1. **Lima aturan** untuk Claude: tampilkan apa yang diucapkan (termasuk jumlah orang → kerumunan/figuran),
   bingkai yang pas (tidak terlalu jauh, tidak terlalu dekat, tokoh berdiri rapat), terus bergerak, jelas
   (tidak ada yang bertumpuk, wajah tidak tertutup, benda bergerak tidak menabrak orang), dan **gambar terus berubah**:
   lokasi berganti-ganti (paling banyak 2 adegan berturut-turut di tempat, waktu, dan cuaca yang sama), selalu ada
   yang bergerak di latar, dan jenis bidikan kamera bervariasi. Mesin ikut menghitungnya ("pemeriksaan variasi":
   deretan adegan berlatar sama, kamera yang itu-itu saja, adegan tanpa kehidupan) dan mengirim temuannya ke Claude.
2. **Pemeriksaan storyboard**: tiap adegan dirender 2 gambar cepat, lalu Claude melihatnya dan mengoreksi arahannya sendiri.
3. **Pemeriksaan otomatis oleh mesin** (bukan oleh Claude, jadi tidak bisa "lupa"): setiap adegan disusun lalu diukur.
   Apakah semua figuran yang diminta naskah benar-benar ditempatkan? Apakah tiap tokoh dan kerumunan terlihat di layar?
   Apakah wajahnya terlihat? Seberapa besar tokoh di layar? Apakah benda bergerak menabrak orang? Hasilnya ada di
   `laporan.json` tiap adegan dan `pemeriksaan.json` film. Masalah serius diperbaiki otomatis atau dikirim balik ke Claude,
   dan yang tersisa ditulis di log.
4. Mesin mengurus sisanya secara otomatis: jarak kamera dari jenis bidikan (closeup/medium/full/lebar), pindah sudut
   kalau pandangan terhalang, benda tidak saling menimpa, rumput/bunga/kerikil/awan pengisi latar, kecepatan jalan minimum.
   - **Figuran tidak pernah hilang**: kalau areanya penuh atau tertutup benda, area diperluas sampai semua orang muat.
   - **Benda panjang** (rel, kereta, pagar) dihitung sesuai bentuknya, sehingga orang bisa berdiri tepat di sampingnya.
     Alas datar (rel, jalan, lantai; tanda `"alas": true` di file bendanya) boleh diinjak dan ditumpangi benda lain.
   - Kalau naskah punya kerumunan tetapi tidak ada shot yang membidiknya, mesin menjadikan satu shot sebagai shot lebar.
   - **Shot kerumunan** diambil dari atas dan kamera memilih sudut yang memandang sepanjang kerumunan, sehingga orang
     mengisi layar tegak dari bawah ke atas (bukan barisan kecil di tengah tanah kosong).
   - **Wajah tetap terlihat**: benda genggam yang lebar (peta, buku besar, papan) dipegang setinggi perut dan dimiringkan;
     tokoh bercaping tidak direkam dari atas pada bidikan dekat.

**Dunia yang hidup** (semuanya dibuat mesin, tanpa biaya tambahan):
- **Cuaca per adegan**: cerah, berangin (daun/debu beterbangan), hujan, badai (hujan deras + kilat), salju. Langit dan
  cahaya ikut berubah; awan selalu berarak dan pepohonan bergoyang.
- **Waktu per adegan**: lokasi yang sama bisa tampil pagi, siang, senja, malam, atau mendung.
- **Efek bergerak**: asap, uap, api (dengan cahaya berkedip), ledakan (kilat, bola api, serpihan, asap hitam, kamera
  terguncang), debu, cipratan air, kawanan burung. Efek bisa menempel pada benda bergerak (asap cerobong kereta).
- **Latar bawaan**: gunung, bukit, pinus, kelapa, ilalang, gedung kota (jendelanya menyala saat malam), sungai,
  jalan tanah, jalan aspal, selain pohon, semak, rumah, pagar, batu, dan tiang.
- **Gerak kamera**: ikuti, dorong, putar, naik (derek), turun, genggam (kamera dipanggul yang bergoyang).
- **Jumlah latar minimal**: isi di formulir film baru (atau di pengaturan Channel Harian, atau `--latar 6` di
  terminal) kalau kamu ingin sedikitnya sekian tempat berbeda. Claude wajib memenuhinya, mesin menghitungnya lagi, dan
  kalau masih kurang Claude diminta menambah. Kosong = Claude yang menentukan (3–5 latar untuk video pendek, ±1 latar
  tiap 3–4 adegan untuk video panjang). Untuk film yang sudah jadi, tulis di catatan **Tata ulang**, misalnya
  "pakai minimal 6 latar yang berbeda".
- **Adegan tidak wajib berisi orang**: sutradara memutuskan dulu narasi adegan itu tentang apa. Tentang orang
  (siapa menemukan, mengumumkan, bersorak) -> tokoh memerankannya. Tentang benda, tempat atau peristiwa alam
  (planet, gunung api, mesin, hewan) -> bendanya sendiri yang ditampilkan, besar dan bergerak, tanpa orang.
- **Latar luar angkasa** (`tanah: "angkasa"`): tanpa tanah, langit hitam berbintang, semua benda melayang.
  Benda langit bawaan: `bintang`, `planet_gas`, `planet_cincin`, `planet_batu`, `planet_bumi` (warnanya bisa
  diatur lewat `warna`), dan gerak `keliling` untuk mengorbit. Satelit, roket atau komet dirancang Claude seperti
  benda lain. Contoh gambar: `studio3d/out/contoh_luar_angkasa/`.
- Di catatan **Tata ulang** kamu bisa memintanya langsung, misalnya "adegan 4 jadikan malam hujan" atau "tambahkan
  ledakan dan asap di bukit belakang".
- **Gerak tokoh yang halus** (`studio3d/gerak.py`, berlaku untuk semua film yang dirender mulai versi 2.12):
  telapak kaki yang menapak dikunci di tanah (tidak meluncur), lutut dan pinggul mengikuti pijakannya; tokoh yang
  berbalik di tempat ikut melangkah; berdiri santai dengan berat badan di satu kaki dan lengan menggantung lemas;
  setiap sendi badan atas mengejar sasarannya lewat peredam pegas (tidak berangkat/berhenti mendadak); bahu dan dada
  ikut bergerak saat lengan terangkat; tangan orang yang bicara menekan pada tiap kata; pendengar menoleh ke yang
  bicara. Geraknya dihitung 4 kali per frame. Pembanding cara lama: tambahkan `"gerak": "lama"` di `scene.json`.
  Contoh 5 detik (kiri cara lama, kanan cara baru): `studio3d/out/contoh_gerak_halus/`.
- **Benda rinci (generasi 2, versi 2.13)**: benda yang disebut narasi (buah mangga, kuda, kunyit, toples madu, ...)
  tidak lagi disusun dari kotak-bola-silinder. Claude menulis **kode pemahat** pendek (`studio3d/pahat.py`): bentuk
  organik yang halus (benda putar, tabung melengkung, daun, beberapa bentuk dilebur jadi satu badan), warna per titik
  (gradasi matang-mentah, noda, semburat merah di satu sisi, bintik pori), bahan baru (kulit buah, bulu, cairan, kaca
  bening, keramik, busa), dan **bagian yang hidup**: daun bergoyang (`goyang`), permukaan cairan beriak (`riak`), kaki
  melangkah, ekor mengibas, telinga berkedut, roda berputar. Hasilnya dirender dari dekat lalu diperlihatkan ke Claude
  dua kali untuk diperbaiki; kode yang gagal dijalankan dikembalikan bersama pesan kesalahannya. Kodenya dibatasi
  `studio3d/kode_aman.py` (tanpa import, tanpa akses berkas/sistem, tanpa putaran tak berujung). Film BARU merancang
  ulang benda lama yang masih generasi 1 (rancangan lama dicadangkan di `studio3d/props/lama/`); untuk film yang
  sudah jadi, minta lewat **Tata ulang** ("rancang ulang kuda dan kunyit supaya lebih rinci").
- **Benda yang disebut tampil besar**: tiap benda yang disebut narasi mendapat bidikan sendiri yang memenuhi layar;
  kalau narasi menyebut beberapa benda, ditampilkan satu per satu. Benda kecil (buah, botol, bahan) dipamerkan
  melayang dan berputar pelan, tidak lagi jadi titik kecil di tanah.
- **Aksi tokoh yang spesifik** (tangan dihitung supaya benar-benar sampai ke sasaran): `cuci_muka`, `gosok_tangan`,
  `minum`, `makan`, `mencium`, `mengoles`, `menuang`, `mengaduk`, `memetik`, `mengelus`. Daftar lengkap di
  `studio3d/catalog.py` (`AKSI`).
- **Gaya gambar** (pilihan di formulir film baru dan di Channel Harian; daftarnya sama dengan gaya ilustrasi video
  2D): *Realistis* (bawaan), *Biar Claude yang pilih* (Claude memilih satu gaya dari isi bahannya sebelum menulis
  naskah), *Ilustrasi flat modern* (warna rata tanpa tekstur), *3D lembut (clay)*, *Foto sinematik* (warna film,
  latar kabur, tepi meredup), *Anime* (warna bertingkat + garis tepi), *Cat air* (lukisan di atas kertas),
  *Isometrik* (kamera sejajar dari atas-samping: langit dan latar jauh tidak tampak), *Komik / pop art* (garis
  tebal, bayangan titik-titik), dan *Kertas potong*. Gaya hanya mengubah cara dunia dan benda digambar: tokohnya
  tetap kartun yang sama, foto produk tetap tampil apa adanya, dan adegan luar angkasa tetap realistis. Semuanya
  dikerjakan mesin render sendiri (`GAYA_ATUR` di `studio3d/build.py`), tanpa gambar AI dan tanpa biaya tambahan;
  waktu rendernya setara gaya bawaan.
- **Teks di layar** (centang di formulir): sutradara menulis balon kata di atas kepala tokoh, label yang menunjuk
  benda, kartu angka besar, dan pita judul/ajakan. Teks digambar FFmpeg di atas video pada ukuran akhir (tajam) dan
  menempel pada tokoh/benda yang bergerak (`jangkar.json` tiap adegan). Mengubah teks lewat **Tata ulang** tidak
  merender ulang adegannya, hanya menggabung ulang videonya.
- **Efek promosi** (versi 2.26): di video berjenis *Promosi produk / jasa* isian **Efek promosi** bawaannya *Ya*.
  Sutradara lalu memakai efek visual di sekitar produk (kilau, sinar di belakang produk, lampu sorot, konfeti) di
  adegan tentang produk, penawaran, dan ajakan beli, serta peralihan antaradegan (kilat, geser, sapuan, lingkaran
  membuka, zoom) di sebagian pergantian adegan. Produknya sendiri tidak diubah, panjang video tetap sama, dan film
  promosi yang sudah ada tidak berubah. Daftarnya di `studio3d/catalog.py` (`EFEK_PROMO`, `PERALIHAN`), bentuknya di
  `studio3d/build.py` (`fx_kilau`, `fx_sorot`, `fx_sinar`, `fx_konfeti`), penggabungannya di
  `agents/director3d.py` (`transitions`, `transition_graph`).
- **Video promosi + gambar produk**: pilih jenis *Promosi produk / jasa* dan unggah foto produk, logo, atau
  tangkapan layar (paling banyak 8, beri keterangan singkat tiap gambar). Claude melihat gambarnya sebelum menulis,
  hanya memakai nama, klaim, harga, dan ajakan yang kamu tulis, dan menampilkan gambar itu di sedikitnya separuh
  adegan termasuk adegan penutup. **Gambarmu tampil apa adanya**: di papan yang selalu menghadap kamera, tidak
  dicerminkan, tidak diwarnai ulang, tidak dipotong atau ditarik, dan tidak pernah dibuat ulang jadi benda 3D tiruan
  (PNG berlatar tembus pandang tampil sebagai guntingan bendanya). Berkasnya disimpan di `aset/` folder film.

**Tokoh** berbentuk orang kartun sekitar 3 kepala tingginya (±1,45 m): kepala lonjong, leher, bahu, pinggang, lengan
dan kaki panjang dengan siku dan lutut, telapak tangan, sepatu, berwarna rata dengan garis tepi. Badan melengkung saat
membungkuk, pinggul dan dada berputar berlawanan saat berjalan, dan telapak kaki selalu menapak tanah (jalan, jongkok,
duduk, menggali). **Benda dan latar** di sekelilingnya realistis: tiap bagian benda punya bahan (kayu, papan, logam,
besi, batu, bata, tembok, genteng, kain, kaca, air, ...), pohon berdaun helai demi helai, rumah berkusen dan beratap
genteng, tanah bertekstur.

*Pilihan (belum ada tombolnya di aplikasi):* tokoh **manusia realistis** dari data MakeHuman (lisensi CC0). Pasang
datanya dengan `.venv\Scripts\python siapkan_manusia.py` (±330 MB, tanpa pengaya Blender), lalu isi
`"gaya_tokoh": "realistis"` di file adegan (untuk `uji3d.py`) atau jalankan aplikasi dengan variabel lingkungan
`STUDIO3D_TOKOH=realistis`. Tanpa itu semua film memakai tokoh kartun.
Tokoh buatan sebuah film disimpan di naskah film itu; tokoh di `studio3d/characters/` tidak pernah ditimpa.

Yang tersedia: 31 aksi tokoh (berlari, menebang, menggali, bersorak, kaget, ...), 7 ekspresi, benda genggam, benda
bergerak (terbang, roboh, berputar), kerumunan sampai 40 figuran, 7 jenis tanah (termasuk `laut`). Daftarnya di
`studio3d/catalog.py`.

Film lama bisa diberi tampilan baru lewat **Render ulang semua adegan**: tokohnya tetap sama, sedangkan bahan,
cahaya, tanah, pohon, dan rumah langsung realistis (bentuk benda rancangan lama tetap). Supaya benda lama ikut
dirancang ulang lebih detail, pakai **Tata ulang** dan sebut bendanya di catatan (mis. "rancang ulang kapalnya
supaya lebih detail").

> **Aplikasi desktop:** bagian upload YouTube (menu 📅 Channel Harian, panel 📺 Upload ke YouTube, status YouTube di
> ⚙️ Pengaturan API) **disembunyikan** di jendela aplikasi desktop. Kalau aplikasinya dibuka lewat `start.bat` di
> browser, bagian itu tetap ada. `YOUTUBE_UPLOAD=1` di `.env` menampilkannya juga di desktop, `YOUTUBE_UPLOAD=0`
> menyembunyikannya di mana pun. Tidak ada data yang dihapus: pengaturan channel, riwayat, dan login YouTube tetap di
> folder `channel/`.

**Upload film ke YouTube:** di halaman film, panel **📺 Upload ke YouTube** mengisi judul, deskripsi (dari narasi), dan
tag; isi *Jadwal tayang* kalau videonya ingin tayang pada jam tertentu (disimpan privat di YouTube lalu tayang sendiri;
komputer boleh mati). Film mendatar atau lebih dari 3 menit diunggah sebagai video biasa, bukan Shorts.

Channel Harian memakai mesin Film 3D ini sebagai bawaan (lihat di bawah).

## 📅 Channel Harian (YouTube otomatis)

Konsep: **"Peristiwa masa lampau yang terjadi pada tanggal ini"**. Buka menu **📅 Channel Harian** di bagian atas.

**Jenis video** (di *Pengaturan channel → Video & suara*):
- **🧊 Animasi 3D** (bawaan): videonya dibuat mesin Film 3D. Isiannya sama dengan formulir di halaman 🧊 Film 3D
  (gaya gambar, teks di layar, bentuk, durasi, jumlah latar minimal, kualitas render, bahasa, suara dan model
  ElevenLabs). Sumber suara lain, kecepatan bicara, dan musik latar hanya dipakai jenis 2D, jadi baru muncul kalau
  jenis videonya 2D. Filmnya ikut tampil di menu 🧊 Film 3D, jadi pada mode *Tunggu persetujuan* kamu bisa menontonnya,
  menata ulang dari catatanmu, baru klik **Upload** di halaman Channel Harian (yang diunggah selalu video terbaru).
  Animasi 3D satu menit dibuat ±1 jam: atur *jam proses* cukup jauh sebelum *jam tayang*.
- **🖼️ Ilustrasi / animasi 2D**: proyek video biasa (bertanda 📅 harian), perlu kunci OpenAI untuk gambarnya.

```
Jam proses (mis. 06:00, Windows Task Scheduler — aplikasi tidak perlu dibuka)
 → daftar peristiwa tanggal ini dari Wikipedia → Claude memilih 1 yang paling menarik & belum pernah dipakai
 → naskah dari artikel Wikipedia-nya (fakta tidak dikarang) → animasi 3D (atau ilustrasi 2D) → suara → render
 → judul/deskripsi/tag dari formatmu → upload ke YouTube (dijadwalkan tayang di jam tayang)
```

- **Mode:** *Tunggu persetujuan* (default: video jadi, kamu cek lalu klik Upload), *Otomatis penuh*, atau
  *Hanya siapkan* (kamu upload sendiri lewat YouTube Studio).
- **Format judul/deskripsi/tag** memakai kode seperti `{tanggal} {bulan} {tahun}: {judul} #shorts`. Daftar lengkapnya
  ada di halaman pengaturan channel.
- **🗂️ Pilih peristiwa sendiri**: lihat semua kandidat tanggal itu, lalu klik *Pakai ini*.
- Kalau proses gagal di tengah jalan (mis. kredit suara habis), klik **▶ Lanjutkan**. Proyek yang sama diteruskan, peristiwanya tidak diganti.
- Komputer harus menyala dan kamu login di Windows pada jam proses. Kalau komputer mati saat itu, proses dijalankan begitu
  komputer menyala (atau dibangunkan dari sleep).
- Manual lewat terminal: `.venv\Scripts\python daily.py` (opsi `--date 2026-11-22`, `--force`). Log proses terjadwal ada di `channel/daily.log`.

**Menghubungkan YouTube (sekali saja):**
1. Di https://console.cloud.google.com buat proyek, lalu aktifkan **YouTube Data API v3** (APIs & Services → Library).
2. **OAuth consent screen / Google Auth Platform**: tipe *External*, lalu klik **Publish app** (*In production*). Tanpa ini
   login kedaluwarsa setiap 7 hari.
3. **Clients → Create client → Desktop app**. Di halaman Channel Harian, kartu YouTube → **🔑 Client ID & Client
   secret**: ketik keduanya lalu klik **Simpan & hubungkan**. Halaman login Google terbuka; setelah kamu klik Izinkan,
   aplikasi mengambil dan menyimpan refresh token-nya sendiri (tidak ada yang perlu disalin). Tiap channel yang pernah
   login tersimpan di daftar channel, jadi bisa berganti channel tanpa login ulang (**＋ Channel lain** untuk menambah).
   Cara lama masih jalan: `YOUTUBE_CLIENT_ID` dan `YOUTUBE_CLIENT_SECRET` di `.env`.
4. Klik **Hubungkan YouTube** dan login dengan akun channel. Peringatan "Google hasn't verified this app" normal untuk
   aplikasi pribadi: klik *Advanced → Go to … → Allow*.
   - **Sudah punya berkasnya?** Di kartu YouTube buka **📂 Sudah punya client secret / token?**: unggah berkas JSON
     client secret (tanpa perlu mengedit `.env`), atau unggah **berkas token** berbentuk
     `{client_id, client_secret, accounts: [{channel_id, channel_title, refresh_token}]}`. Berkas token boleh berisi
     banyak channel: pilih channel-nya lalu klik **Pakai channel ini** (tanpa login ulang, dan bisa diganti kapan saja).
     Berkas disimpan di folder `channel/` (tidak ikut di-commit) dan isinya tidak pernah ditampilkan.
5. **Audit API:** YouTube mengunci sebagai **privat** semua video yang diupload lewat API dari proyek yang belum diaudit.
   Ajukan audit di https://support.google.com/youtube/contact/yt_api_form. Sambil menunggu, pakai mode *Hanya siapkan*.
6. Kuota default 10.000 unit/hari, dan 1 upload memakai 1.600 unit, jadi maksimal sekitar 6 upload per hari.

**Biaya kira-kira** (30 video × 60 detik per bulan): ilustrasi mode hemat sekitar $6–10, ElevenLabs Starter $6 (paket gratis
tidak cukup dan tidak boleh untuk channel yang dimonetisasi). Claude memakai langganan Max.

Video 2D juga bisa diupload dari halaman proyeknya (panel **📺 Upload ke YouTube**).

## Layout scene

| layout | Isi layar |
|---|---|
| `animation` | Animasi 2D: 1–3 aktor bergerak di atas latar (dirender FFmpeg) |
| `illustration` | Ilustrasi AI layar penuh dengan gerak kamera + label kecil opsional |
| `asset` | Aset kamu: `hero` (produk melayang), `phone` (di layar HP, screenshot panjang ikut di-scroll), `full` (layar penuh), `card` (kartu foto), `logo` (logo reveal). Bisa dengan ilustrasi AI di belakangnya |
| `statement` | Kalimat besar beranimasi kata per kata |
| `list` | Daftar poin, tiap item muncul tepat saat diucapkan |
| `stat` | Angka yang menghitung naik + cincin progres |
| `cta` | Penutup: judul, tombol ajakan, logo/produk opsional |

Semua scene bisa diberi ilustrasi AI sebagai latar. Antar scene ada transisi (lingkaran, wipe, zoom, slide, fade).
Musik latar: taruh file `.mp3` di folder `assets/` (folder di root proyek, berbeda dengan aset per video).
Mau mengubah desain? Jalankan `cd remotion && npm run studio` untuk preview langsung di browser.

## Catatan penting

- **Biaya gambar AI (OpenAI)**: atur di *Kualitas & biaya gambar AI*.
  - **💰 Hemat (default):** latar kualitas *low*, pemeran *medium*, scene teks memakai latar gradasi, dan latar di lokasi yang sama
    dipakai ulang. Kira-kira $0,20–0,35 untuk video 60 detik.
  - **Termurah:** semua *low*, sekitar $0,10–0,15. **Medium:** sekitar $0,60–1. **High:** sekitar $2–4.
  - Gambar disimpan dan tidak dibuat ulang selama prompt-nya sama, jadi render ulang, ganti suara, atau edit teks tidak menambah biaya.
    Yang memicu gambar baru: **1 · Naskah** dari awal (prompt baru semua), mengubah prompt/gaya, atau tombol 🎨.
    Untuk revisi kecil, pakai **Revisi naskah**, karena prompt yang tidak diminta berubah tetap dipakai.
  - Suara OpenAI TTS sangat murah (sekitar $0,01–0,02 per menit). Animasi FFmpeg, Whisper, dan Remotion gratis karena jalan di komputermu.
- **Model suara OpenAI akan mati 6 Januari 2027.** Semua model di `/v1/audio/speech` (`gpt-4o-mini-tts`, `tts-1`, `tts-1-hd`) dijadwalkan dimatikan.
  Pengganti resminya (`gpt-realtime-2.1-mini`) hanya tersedia lewat Realtime API, jadi `voice_agent.py` perlu disesuaikan sebelum tanggal itu.
- **Claude Max:** naskah tidak ditagih terpisah; pemakaiannya mengurangi kuota Max. Kalau kuota habis, tunggu reset.
  Login Claude Code sesekali kedaluwarsa. Kalau badge menunjukkan "belum login", buka Claude Code di VS Code dan login lagi.
  Mode Max ini untuk dipakai sendiri di komputermu, bukan untuk dijadikan layanan bagi orang lain.
- **Lisensi Remotion:** gratis untuk individu dan perusahaan kecil (maksimal 3 orang). Perusahaan yang lebih besar perlu lisensi berbayar.
- Render pertama lebih lama karena Remotion men-download Chrome Headless dan whisper men-download modelnya (~460 MB).
- Server ini hanya untuk dipakai di komputer sendiri (127.0.0.1). Jangan dibuka ke internet.
