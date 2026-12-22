# Studio Video AI: panduan untuk tim konten

Aplikasi ini membuat video dari sebuah topik atau naskah: naskahnya ditulis Claude, suaranya dari ElevenLabs,
gambarnya dirender di komputer kamu sendiri. Semua yang dibutuhkan sudah ada di dalam folder aplikasi, jadi kamu
tidak perlu memasang Python, Blender, atau FFmpeg.

## Yang dibutuhkan

- Windows 10 atau 11 (64-bit). Tampilan aplikasinya memakai WebView2 / Microsoft Edge yang sudah ada di Windows.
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

Aplikasi terbuka di jendela Windows-nya sendiri dengan tulisan "Menyiapkan aplikasi". Pembukaan pertama bisa sampai
setengah menit; berikutnya hanya beberapa detik.

## Tata letak (versi 2.33)

Aplikasinya disusun seperti aplikasi penyunting video:

- **Lajur ikon paling kiri**: pindah ruang kerja: **Film 3D**, **Produk** (Video Produk), **Aset**. Di bawahnya
  **Panduan** dan **Atur** (Pengaturan API).
- **Panel kiri**: daftar film/video/aset yang sudah ada, dan tombol **baru** di atasnya.
- **Tengah**: saat membuat yang baru, di sini **kotak prompt** (tulis cerita, arahan, atau deskripsi aset) dan
  lampirannya; tombol buatnya di kanan bawah kotak itu. Saat membuka yang sudah ada, di sini pratinjau videonya,
  kemajuan, dan daftar adegan.
- **Panel kanan**: pengaturan (durasi, bentuk, gaya, suara) saat membuat yang baru; **Perubahan** (kotak permintaan
  perubahan, render ulang, suara, riwayat, info) saat membuka yang sudah ada.
- Tanda **?** membuka penjelasan di panel samping; tombol **F1** membuka/menutup Panduan. **Ctrl+Enter** di kotak
  prompt sama dengan mengeklik tombol utamanya.

## Warna aset realistis (versi 2.34)

Aset realistis yang dibuat dengan gambar acuan kini **mengukur warnanya dari gambar** dan membuat warna berangsur
seperti aslinya (pangkal ke ujung, tengah ke tepi, gelap di kerutan). Aset lama tidak berubah sampai diubah dengan
**Ubah dengan Claude**, misalnya "samakan warnanya dengan gambar acuan". Penjelasan lengkap: Panduan → Aset realistis.

## Gerak detail dan interaksi (versi 2.35)

Tokoh kini bisa **menendang bola, bersalaman, berpelukan, tos, memberi barang, menepuk bahu**, dan meraih benda; cukup
tuliskan kegiatannya di cerita. Kegiatan lain yang tidak ada di daftar (mengikat tali sepatu, menyapu, mendayung, ...)
dirancang Claude sebagai **gerak bebas** (2 panggilan Claude, sekali saja) lalu disimpan untuk film berikutnya.
Penjelasan lengkap: Panduan → Gerak detail & interaksi.

## Gaya bercerita (versi 2.36)

Cerita tidak harus tokoh yang bercakap-cakap. Minta saja di ceritanya, misalnya "dari POV tokoh utamanya" atau "pakai
sudut pandang aku", maka narasinya memakai "aku" dan kamera mengikuti tokoh utama dari kejadian ke kejadian. Cerita
"bagaimana jika…" kini berisi kejadian nyata di tempat yang berganti-ganti. Penjelasan lengkap: Panduan → Cerita /
topik / bahan.

## Latar yang penuh (versi 2.38)

Lokasi film baru diisi rapat dengan benda yang memang ada di tempat seperti itu: kebun penuh tanaman, daun gugur, dan
rumah di kejauhan, sedangkan kantor penuh meja, rak, dan komputer, tanpa rumput atau daun. Penjelasan lengkap: Panduan
→ Latar yang penuh.

## Membawa benda dan kamera (versi 2.37)

Tokoh kini membawa benda dengan cara yang sesuai: tabung gas dipanggul, kardus diangkat dua tangan, tas dijinjing,
bayi digendong, bakul dijunjung, dan benda berat terlihat berat. Tokoh juga bisa mengangkat benda dari tanah dan
menaruhnya lagi. Kamera film baru lebih rapat dan lebih sering berganti (mengitari, sudut pandang tokoh, dari balik
bahu, mengejar, zoom, dari atas). Cukup tulis di cerita, misalnya "ia memanggul tabung gas". Penjelasan lengkap:
Panduan → Membawa benda, dan Kamera & bingkai.

## Mengisi kunci (sekali saja)

Klik ikon **Atur** (kiri bawah) untuk membuka Pengaturan API. Di halaman itu ada tiga layanan; tanda hijau berarti siap.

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
| **Film 3D** | Film animasi 3D dari sebuah topik, sampai 10 menit; bisa disisipi video asli (rekaman produk, testimoni) dan aset Blender buatan sendiri (produk 3D, maskot) | Isi topik dan pilihan film, unggah foto/video/aset 3D (`.blend` atau `.glb`) kalau ada → **🎬 Buat film 3D** |
| **Aset** | Membuat tokoh dan benda sendiri dari prompt (tokoh dengan bentuk kepala dan badan yang berbeda-beda, benda bergerak atau diam), mengubahnya, lalu memakainya lagi di film berikutnya. Benda juga bisa dibuat **realistis** dari foto/poster produk dan difoto di studio (lihat Panduan → Aset realistis); produk bisa difoto dari beberapa sisi supaya benar dari segala arah (Foto sisi lain produk) | Tulis prompt → **Buat aset**; setelah jadi, centang di isian **Aset dari pustaka** pada formulir Film 3D |
| **Produk** (Video Produk) | Membuat video promosi pendek tanpa narasi dari aset realistis: hanya produk, gerak kamera, dan efek visual; panggungnya mengikuti arahanmu (lihat Panduan → Video Produk) | Pilih asetnya, tulis arahan → **Buat video**; setelah jadi bisa **Render ulang** dengan mutu lain, atau ubah arahannya di panel kanan → **Buat versi baru** |
| **Panduan** | Penjelasan tiap bagian aplikasi: isian Film 3D, Tata ulang, Aset, Video Produk, Pengaturan API, Lanjut otomatis | Dibaca saja; tanda **?** dan tombol **F1** membukanya di panel samping |

Yang perlu diketahui:

- **Efek promosi**: kalau jenis videonya *Promosi produk / jasa*, isian **Efek promosi** muncul dan bawaannya *Ya*:
  produk diberi kilau, sinar, lampu sorot, konfeti, dan beberapa peralihan antaradegan. Produknya sendiri tidak
  diubah. Pilih *Tidak* kalau ingin video promosi polos. Penjelasannya ada di Panduan, bagian Efek promosi.

- Film 3D butuh waktu lama (puluhan menit sampai beberapa jam, tergantung panjang film dan komputernya). Garis
  kemajuan kadang diam lama saat benda-benda sedang dirancang; itu normal.
- Hasil tersimpan di komputer ini. Tombol **⬇️ Download MP4** ada di halaman tiap video/film.
- Kalau hasilnya kurang pas, tulis apa yang mau diubah di kotak tiap adegan atau di panel **Perubahan** (kanan), lalu
  klik **Tata ulang**.
- **Efek suara** (suasana tempat dan bunyi kejadian di bawah narasi) dibuat ElevenLabs. Bunyi yang pernah dibuat
  disimpan di pustaka dan dipakai lagi tanpa biaya; bunyi baru memakai ±10 kredit per detik. Tingkatnya (*Pelan /
  Sedang / Keras / Tanpa*) bisa diganti di halaman film, panel Perubahan, bagian **Efek suara**, tanpa merender ulang. Untuk bunyi
  tertentu, tulis di Tata ulang, misalnya “adegan 3: suara hujannya lebih pelan”.
- **Backsound** = musik milikmu sendiri di belakang narasi (pilih yang tersimpan atau unggah MP3/WAV/M4A/AAC di
  formulir Film 3D; tanpa kredit). Volumenya menyesuaikan sendiri: mengecil selama narator bicara, naik saat jeda.
  Angka 50 di penggeser volume = takaran yang disarankan. Musik dan volumenya bisa diganti di halaman film, panel
  Perubahan, bagian **Efek suara & backsound**, tanpa merender ulang. Pakai musik yang boleh kamu pakai (bebas royalti/berlisensi).
- Kalau proses terputus (listrik mati, komputer tidur), buka lagi aplikasinya dan klik **▶ Lanjutkan**.
- **Lanjut otomatis** (saklar di panel kiri ruang Film 3D): begitu satu film selesai, film berikutnya yang belum selesai
  dan dicentang *otomatis* langsung diteruskan, jadi beberapa film bisa dibuat berurutan tanpa ditunggui. Film yang
  gagal dilewati; setelah aplikasi dibuka lagi klik **Mulai antrean sekarang**.
- **⏸ Jeda**: selama film diproses ada tombol **Jeda** di halaman filmnya dan di daftar film. Yang sudah jadi
  tersimpan; klik **▶ Lanjutkan** untuk meneruskan (adegan yang sedang dirender saat dijeda diulang dari awal
  adegannya). Film yang dijeda tidak diteruskan sendiri oleh Lanjut otomatis.
- **Prompt awal** tiap film tersimpan dan bisa dilihat/disalin di halaman filmnya (panel Perubahan, bagian **Prompt awal**).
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

Kalau saat dibuka muncul pesan "versi lama masih berjalan di latar belakang", pilih **Ya**: versi lama ditutup dan
versi baru dibuka. Tanpa itu, halaman baru (misalnya Aset atau Produk) bisa tampil "404 Not Found".

## Kalau ada masalah

| Gejala | Yang dicoba |
|---|---|
| Jendela tidak muncul | Tunggu 30 detik lalu buka lagi. Masih tidak muncul: pakai berkas `(cadangan).bat` |
| Sesudah pembaruan, halaman Aset/Produk "404 Not Found" | Versi lama masih berjalan. Tutup aplikasinya, buka lagi, lalu pilih **Ya** di pesan "versi lama". Tidak ada pesan itu: mulai ulang komputer |
| Unduh MP4 | Muncul kotak *Simpan sebagai* (mulai di folder Downloads): pilih tempat dan klik Simpan |
| "Semua kunci … gagal dipakai" | Buka **Atur** (Pengaturan API), klik **Tes** di tiap kunci, baca keterangannya (kuota habis, kunci ditolak), lalu lapor admin |
| Claude tertulis "belum login" | Klik **Login** di baris Claude, selesaikan di browser, lalu **↻ Muat ulang** |
| Suara pilihan tidak ada | Suara buatan sendiri hanya ada di akun ElevenLabs pembuatnya. Pilih suara lain atau minta kunci akun itu |
| Mau lapor masalah ke admin | Kirim berkas `pengaturan\desktop.log` dari folder aplikasi (berkas itu tidak berisi kunci) |

## Aturan penting

- **Jangan bagikan berkas kunci, folder `pengaturan`, atau folder `channel`** ke siapa pun di luar tim. Isinya kunci
  asli: siapa pun yang memegangnya bisa memakai saldo akun kantor.
- Kalau mau menyalin aplikasi ke komputer lain, minta zip aslinya ke admin. Jangan menyalin folder yang sudah kamu
  pakai, karena kunci dan login ikut di dalamnya.
- Akun Claude dipakai oleh pemiliknya saja. Jangan login dengan akun Claude orang lain dan jangan meminjamkan akunmu.
