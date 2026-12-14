# Studio Video AI: panduan untuk tim konten

Aplikasi ini membuat video dari sebuah topik atau naskah: naskahnya ditulis Claude, suaranya dari ElevenLabs,
gambarnya dirender di komputer kamu sendiri. Semua yang dibutuhkan sudah ada di dalam folder aplikasi, jadi kamu
tidak perlu memasang Python, Blender, atau FFmpeg.

## Yang dibutuhkan

- Windows 10 atau 11 (64-bit), dengan Microsoft Edge (sudah ada di Windows).
- Ruang kosong sekitar 6 GB, RAM 16 GB disarankan. Film 3D dirender oleh komputer ini: makin kencang
  prosesor/kartu grafisnya, makin cepat selesai.
- Internet (untuk Claude, ElevenLabs, dan upload YouTube).

## Memasang (sekali saja)

1. Ekstrak berkas zip ke lokasi yang pendek, misalnya `D:\Studio Video AI`. Jangan di dalam folder yang namanya
   panjang atau bertingkat-tingkat, dan jangan dijalankan langsung dari dalam zip.
2. Buka folder itu, klik dua kali **Studio Video AI.exe**. Supaya gampang, klik kanan berkas itu → *Kirim ke* →
   *Desktop (buat pintasan)*.
3. Kalau Windows menampilkan "Windows protected your PC", klik **More info** → **Run anyway**. Itu muncul karena
   aplikasi ini buatan internal dan belum punya tanda tangan penerbit. Kalau tetap tidak bisa, pakai berkas
   **Studio Video AI (cadangan).bat**.

Aplikasi terbuka di jendelanya sendiri dengan tulisan "Menyiapkan aplikasi". Pembukaan pertama bisa sampai
setengah menit; berikutnya hanya beberapa detik.

## Mengisi kunci (sekali saja)

Buka menu **⚙️ Pengaturan API**. Di halaman itu ada tiga layanan; tanda hijau berarti siap.

**ElevenLabs dan OpenAI.** Kamu akan menerima satu berkas kunci dari admin. Di bagian *Pindahkan kunci ke PC lain*,
klik **⬆ Impor berkas kunci** lalu pilih berkas itu. Setelah berhasil, hapus berkasnya dari komputermu dan dari
chat tempat berkas itu dikirim.

**Claude.** Ada dua cara, tanyakan ke admin mana yang dipakai tim:

- *Login akun Claude.* Kalau tertulis Claude Code belum terpasang, klik **⬇ Pasang Claude Code** dan tunggu jendela
  hitamnya selesai. Lalu klik **Login** pada baris "Claude Code di PC ini": browser terbuka, masuk dengan akun Claude
  **milikmu sendiri** yang diberikan kantor, lalu kembali ke aplikasi dan klik **↻ Muat ulang**. Akunnya harus
  berlangganan (Pro, Max, atau kursi Team); akun Claude gratis tidak bisa dipakai di sini.
- *API key.* Kalau admin memakai API key, kuncinya sudah ikut di berkas kunci tadi dan tidak ada yang perlu kamu
  lakukan.

Klik **Tes** pada tiap baris untuk memastikan kuncinya berlaku.

Boleh ada lebih dari satu kunci per layanan. Yang paling atas dipakai dulu. Kalau kuotanya habis, aplikasi otomatis
pindah ke kunci di bawahnya dan mencatatnya di *Perpindahan kunci terakhir*. Urutan bisa diubah dengan tombol ▲▼.

## Membuat video

| Menu | Untuk apa | Cara singkat |
|---|---|---|
| **Video satuan** | Video vertikal dari naskah atau materi produk | Isi topik/materi → **⚡ Langsung jadi video**, atau **✍️ Susun naskah dulu** kalau naskahnya mau diedit |
| **🧊 Film 3D** | Film animasi 3D dari sebuah topik, sampai 10 menit | Isi topik dan pilihan film → **🎬 Buat film 3D** |
| **📅 Channel Harian** | Satu film per hari untuk sebuah channel YouTube, bisa dijadwalkan dan diupload otomatis | Atur channel sekali, lalu **Buat video** |

Yang perlu diketahui:

- Film 3D butuh waktu lama (puluhan menit sampai beberapa jam, tergantung panjang film dan komputernya). Garis
  kemajuan kadang diam lama saat benda-benda sedang dirancang; itu normal.
- Hasil tersimpan di komputer ini. Tombol **⬇️ Download MP4** ada di halaman tiap video/film.
- Kalau hasilnya kurang pas, pakai **🔁 Tata ulang** (Film 3D) atau **🔁 Revisi naskah** (Video satuan) dan tulis
  apa yang mau diubah.
- Kalau proses terputus (listrik mati, komputer tidur), buka lagi aplikasinya dan klik **▶ Lanjutkan**.

## Menutup aplikasi

Tutup jendelanya seperti biasa. Kalau masih ada video yang diproses, muncul pertanyaan:

- **Ya**: proses dilanjutkan di latar belakang sampai selesai. Buka lagi aplikasinya kapan saja untuk melihat hasilnya.
- **Tidak**: proses dihentikan sekarang, bisa dilanjutkan nanti dengan **▶ Lanjutkan**.

Jangan mematikan komputer atau membiarkannya tidur selama film sedang dirender.

## Memperbarui aplikasi

Admin akan mengirim berkas `Pembaruan-….zip`. Tutup aplikasinya, ekstrak zip itu **ke dalam folder aplikasi** dan
pilih *Ganti/Replace* untuk semua berkas, lalu buka lagi. Kunci dan video kamu tidak ikut tertimpa.

## Kalau ada masalah

| Gejala | Yang dicoba |
|---|---|
| Jendela tidak muncul | Tunggu 30 detik lalu buka lagi. Masih tidak muncul: pakai berkas `(cadangan).bat` |
| "Semua kunci … gagal dipakai" | Buka **⚙️ Pengaturan API**, klik **Tes** di tiap kunci, baca keterangannya (kuota habis, kunci ditolak), lalu lapor admin |
| Claude tertulis "belum login" | Klik **Login** di baris Claude, selesaikan di browser, lalu **↻ Muat ulang** |
| Suara pilihan tidak ada | Suara buatan sendiri hanya ada di akun ElevenLabs pembuatnya. Pilih suara lain atau minta kunci akun itu |
| Mau lapor masalah ke admin | Kirim berkas `pengaturan\desktop.log` dari folder aplikasi (berkas itu tidak berisi kunci) |

## Aturan penting

- **Jangan bagikan berkas kunci, folder `pengaturan`, atau folder `channel`** ke siapa pun di luar tim. Isinya kunci
  asli: siapa pun yang memegangnya bisa memakai saldo akun kantor.
- Kalau mau menyalin aplikasi ke komputer lain, minta zip aslinya ke admin. Jangan menyalin folder yang sudah kamu
  pakai, karena kunci dan login ikut di dalamnya.
- Akun Claude dipakai oleh pemiliknya saja. Jangan login dengan akun Claude orang lain dan jangan meminjamkan akunmu.
