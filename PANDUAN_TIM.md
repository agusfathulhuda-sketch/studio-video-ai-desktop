# Studio Video AI: panduan untuk tim konten

Aplikasi ini membuat video dari sebuah topik atau naskah: naskahnya ditulis Claude, suaranya dari ElevenLabs,
gambarnya dirender di komputer kamu sendiri. Semua yang dibutuhkan sudah ada di dalam folder aplikasi, jadi kamu
tidak perlu memasang Python, Blender, atau FFmpeg.

## Yang dibutuhkan

- Windows 10 atau 11 (64-bit), dengan Microsoft Edge (sudah ada di Windows).
- Ruang kosong sekitar 6 GB, RAM 16 GB disarankan. Film 3D dirender oleh komputer ini: makin kencang
  prosesor/kartu grafisnya, makin cepat selesai.
- Internet (untuk Claude dan ElevenLabs).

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
| **🧊 Film 3D** | Film animasi 3D dari sebuah topik, sampai 10 menit; bisa disisipi video asli (rekaman produk, testimoni) dan aset Blender buatan sendiri (produk 3D, maskot) | Isi topik dan pilihan film, unggah foto/video/aset 3D (`.blend` atau `.glb`) kalau ada → **🎬 Buat film 3D** |
| **🧱 Aset** | Membuat tokoh dan benda sendiri dari prompt (tokoh dengan bentuk kepala dan badan yang berbeda-beda, benda bergerak atau diam), mengubahnya, lalu memakainya lagi di film berikutnya | Tulis prompt → **🧱 Buat aset**; setelah jadi, centang di isian **Aset dari pustaka** pada formulir Film 3D |
| **📖 Panduan** | Penjelasan tiap isian formulir Film 3D (video promosi, video asli, aset 3D, gaya gambar, efek suara, backsound, video panjang), halaman Aset, dan Lanjut otomatis | Dibaca saja; terbuka di jendela baru dari formulir |

Yang perlu diketahui:

- **Efek promosi**: kalau jenis videonya *Promosi produk / jasa*, isian **Efek promosi** muncul dan bawaannya *Ya*:
  produk diberi kilau, sinar, lampu sorot, konfeti, dan beberapa peralihan antaradegan. Produknya sendiri tidak
  diubah. Pilih *Tidak* kalau ingin video promosi polos. Penjelasannya ada di 📖 Panduan, bagian ✨ Efek promosi.

- Film 3D butuh waktu lama (puluhan menit sampai beberapa jam, tergantung panjang film dan komputernya). Garis
  kemajuan kadang diam lama saat benda-benda sedang dirancang; itu normal.
- Hasil tersimpan di komputer ini. Tombol **⬇️ Download MP4** ada di halaman tiap video/film.
- Kalau hasilnya kurang pas, pakai **🔁 Tata ulang** dan tulis apa yang mau diubah.
- **Efek suara** (suasana tempat dan bunyi kejadian di bawah narasi) dibuat ElevenLabs. Bunyi yang pernah dibuat
  disimpan di pustaka dan dipakai lagi tanpa biaya; bunyi baru memakai ±10 kredit per detik. Tingkatnya (*Pelan /
  Sedang / Keras / Tanpa*) bisa diganti di halaman film, panel **🔊 Efek suara**, tanpa merender ulang. Untuk bunyi
  tertentu, tulis di Tata ulang, misalnya “adegan 3: suara hujannya lebih pelan”.
- **Backsound** = musik milikmu sendiri di belakang narasi (pilih yang tersimpan atau unggah MP3/WAV/M4A/AAC di
  formulir Film 3D; tanpa kredit). Volumenya menyesuaikan sendiri: mengecil selama narator bicara, naik saat jeda.
  Angka 50 di penggeser volume = takaran yang disarankan. Musik dan volumenya bisa diganti di halaman film, panel
  **🔊 Efek suara & backsound**, tanpa merender ulang. Pakai musik yang boleh kamu pakai (bebas royalti/berlisensi).
- Kalau proses terputus (listrik mati, komputer tidur), buka lagi aplikasinya dan klik **▶ Lanjutkan**.
- **🔁 Lanjut otomatis** (saklar di atas daftar film): begitu satu film selesai, film berikutnya yang belum selesai
  dan dicentang *otomatis* langsung diteruskan, jadi beberapa film bisa dibuat berurutan tanpa ditunggui. Film yang
  gagal dilewati; setelah aplikasi dibuka lagi klik **Mulai antrean sekarang**.
- **⏸ Jeda**: selama film diproses ada tombol **Jeda** di halaman filmnya dan di daftar film. Yang sudah jadi
  tersimpan; klik **▶ Lanjutkan** untuk meneruskan (adegan yang sedang dirender saat dijeda diulang dari awal
  adegannya). Film yang dijeda tidak diteruskan sendiri oleh Lanjut otomatis.
- **Prompt awal** tiap film tersimpan dan bisa dilihat/disalin di halaman filmnya (panel **📝 Prompt awal**).
- **Gerak tokoh** *Halus / Sangat halus* di formulir membuat gerakan orang lebih mengalir (render sedikit lebih lama).
- **Model `.glb`** (misalnya model produk dari tim desain) bisa langsung diunggah di isian aset 3D, tanpa membuka
  Blender; teksturnya harus tertanam di dalam berkasnya.
- **Aset Blender (`.blend`)**: satu berkas berisi satu aset, depannya menghadap sumbu −Y, ukurannya dalam meter.
  Sebelum menyimpan di Blender, klik **File → External Data → Pack Resources** supaya teksturnya ikut. Pilih perannya
  (produk/benda atau tokoh/maskot) saat mengunggah. Asetnya tampil apa adanya; tokoh buatan sendiri hanya bergerak
  dengan gerakan yang ada di berkasnya (`diam`, `jalan`, dan gerakan bernama lain).
- **Pratinjau aset 3D**: setelah berkasnya dipilih, tunggu ±10 detik sampai gambar modelnya muncul di bawah nama
  berkas, lalu geser gambarnya untuk memutar modelnya. Kalau yang muncul tulisan merah, berkas itu tidak bisa dipakai
  (alasannya tertulis): ganti berkasnya dulu. Ukuran aset di tiap adegan diatur otomatis supaya serasi dengan benda
  lain; isian **Tinggi asli** boleh dikosongkan.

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
