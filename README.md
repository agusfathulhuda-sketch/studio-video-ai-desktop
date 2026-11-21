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

File `.env` (berisi API key), folder `projects/` (hasil video & asetmu), dan `ffmpeg/` sengaja tidak di-commit
(lihat `.gitignore`).

## Persiapan (sekali saja)

1. **Claude (naskah):** memakai langganan **Claude Max** kamu lewat Claude Code (`SCRIPT_PROVIDER=claude_max`).
   Tidak perlu API key, cukup pastikan Claude Code di VS Code sudah login dengan akun Max.
   Badge di pojok kanan atas UI menunjukkan statusnya ("Claude Max ✓").
2. **ElevenLabs (suara):** isi `ELEVENLABS_API_KEY=` di **`.env`** (dari https://elevenlabs.io/app/settings/api-keys).
   Setelah server dijalankan ulang, daftar suaramu muncul di *Pengaturan → Suara ElevenLabs* (suara bahasa Indonesia 🇮🇩 di atas).
   Paket gratis hanya bisa memakai suara bertanda **gratis** (bawaan atau buatan *Voice Design*). Suara Indonesia gratis bisa
   dibuat lewat elevenlabs.io → *Voices → Create a voice → Voice Design*. Suara dari *Voice Library* butuh paket berbayar (error 402).
   **Paket gratis**: 10.000 kredit/bulan (±10 video 60 detik dengan Eleven v4, ±20 dengan Flash), **tidak boleh untuk komersial**
   dan wajib atribusi. Untuk video jualan/promosi pakai paket **Starter** ($6/bulan, 30.000 kredit, lisensi komersial).
3. **OpenAI (ilustrasi):** isi `OPENAI_API_KEY=` di **`.env`** (dari https://platform.openai.com/api-keys).
   Model gambar OpenAI mewajibkan organisasi terverifikasi. Kalau muncul error soal verifikasi, buka
   platform.openai.com → Settings → Organization → General → *Verify Organization*.
4. Dobel-klik **`start.bat`**. Browser akan terbuka ke http://127.0.0.1:5000
   (Kalau `.env` atau kode diubah saat server sedang jalan, tutup jendela server lama lalu buka `start.bat` lagi.
   Cukup jalankan satu server.)

Mau pindah ke Claude API? Ubah `SCRIPT_PROVIDER=api` lalu isi `ANTHROPIC_API_KEY`.

## Alur pemakaian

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
