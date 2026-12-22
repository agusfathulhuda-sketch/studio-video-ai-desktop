"""Katalog pilihan mesin 3D: dipakai Blender (build.py) DAN Claude (saat mendesain tokoh/adegan).

Menambah pilihan baru = tambahkan di sini + buat bentuknya di build.py.
File ini sengaja tanpa `bpy` supaya bisa di-import dari aplikasi biasa.
"""

# ------------------------------------------------------------------ tokoh
# (KELAMIN, RAS, BAJU_MODEL, PANJANG_BAJU, ALAS_KAKI hanya dipakai gaya tokoh "realistis"; tokoh kartun mengabaikannya)
KELAMIN = {"pria": "laki-laki", "wanita": "perempuan"}
RAS = {
    "asia": "wajah Asia/Melayu (Indonesia, Jawa, Tionghoa, Jepang, Asia Tenggara)",
    "eropa": "wajah Eropa/Arab/India (Belanda, Inggris, Amerika, Timur Tengah, Asia Selatan)",
    "afrika": "wajah Afrika/Papua/Melanesia",
}
USIA = {
    "anak": "anak-anak (sekitar 8-11 tahun)",
    "remaja": "remaja",
    "dewasa": "dewasa",
    "lansia": "lansia (badan sedikit membungkuk)",
}
BADAN = {"kurus": "ramping", "sedang": "sedang", "gemuk": "gemuk/berisi"}
# ---- tokoh luwes (halaman Aset): bentuk kepala, mata, hidung, telinga, bagian bawaan yang bisa disembunyikan.
# Kuncinya harus sama dengan tabel KEPALA / MATA / HIDUNG / TELINGA / SEMBUNYI / SENDI_BADAN di build.py.
KEPALA_BENTUK = {
    "lonjong": "lonjong biasa, rahang sedikit menyempit (bentuk bawaan)",
    "bulat": "bulat penuh, pipi tembam",
    "kotak": "mengotak, rahang lebar dan tegas",
    "segitiga": "dahi lebar, dagu lancip (hati)",
    "panjang": "sempit dan memanjang ke atas",
    "lebar": "melebar ke samping, pendek",
    "pir": "pipi dan rahang lebar, ubun-ubun menyempit",
    "telur": "lonjong tinggi, dagu mengecil",
}
MATA_GAYA = {
    "titik": "lonjong hitam sederhana (bawaan)",
    "besar": "mata besar: putih mata, selaput berwarna, pupil",
    "sipit": "garis lonjong tipis",
    "bulat": "kancing hitam bulat",
}
HIDUNG_BENTUK = {"kecil": "kecil (bawaan)", "besar": "besar membulat", "mancung": "mancung menjorok ke depan",
                 "bulat": "bola bulat", "tanpa": "tanpa hidung"}
TELINGA_BENTUK = {"biasa": "biasa (bawaan)", "besar": "besar melebar", "lancip": "lancip ke atas (peri)",
                  "tanpa": "tanpa telinga"}
SEMBUNYI = {
    "kepala": "seluruh kepala bawaan (tengkorak, wajah, rambut, telinga, penutup kepala)",
    "wajah": "mata, alis, mulut, hidung, pipi",
    "rambut": "rambut", "telinga": "telinga", "hidung": "hidung", "leher": "leher",
    "tangan": "telapak tangan", "sepatu": "sepatu",
}
SENDI_BADAN = {
    "kepala": "kepala", "leher": "leher", "dada": "dada dan bahu", "pinggul": "pinggul",
    "lengan_L": "lengan atas kiri", "lengan_R": "lengan atas kanan", "siku_L": "lengan bawah kiri",
    "siku_R": "lengan bawah kanan", "tangan_L": "telapak tangan kiri", "tangan_R": "telapak tangan kanan",
    "kaki_L": "paha kiri", "kaki_R": "paha kanan", "lutut_L": "betis kiri", "lutut_R": "betis kanan",
    "tumit_L": "telapak kaki kiri", "tumit_R": "telapak kaki kanan",
}
# angka bentuk badan (pengali; 1 = sosok bawaan): (paling kecil, paling besar, keterangan)
BENTUK_ANGKA = {
    "kepala_ukuran": (0.7, 1.7, "ukuran kepala"), "leher": (0.4, 2.2, "panjang leher"), "bahu": (0.75, 1.45, "lebar bahu"),
    "pinggul": (0.8, 1.45, "lebar pinggul"), "kaki": (0.65, 1.35, "panjang kaki"), "lengan": (0.7, 1.35, "panjang lengan"),
    "tebal": (0.65, 1.7, "tebal lengan dan kaki"), "tangan": (0.75, 1.8, "ukuran telapak tangan"),
    "telapak": (0.75, 1.8, "ukuran telapak kaki"),
}
# pengaturan gerak tokoh: (paling kecil, paling besar, bawaan, keterangan)
GERAK_TOKOH = {
    "halus": (0.0, 1.0, 0.6, "kehalusan gerak (0 = sigap dan tegas, 1 = sangat lembut dan mengalir)"),
    "tempo": (0.6, 1.5, 1.0, "tempo isyarat (kecil = lambat, besar = cepat)"),
    "ayun": (0.0, 2.0, 1.0, "ayunan lengan saat berjalan"),
    "langkah": (0.5, 1.4, 1.0, "panjang langkah"),
}
RAMBUT = {
    "pendek": "rambut pendek biasa",
    "cepak": "cepak, sangat pendek",
    "panjang": "panjang terurai sampai bahu",
    "kuncir": "dikuncir kuda di belakang",
    "sanggul": "disanggul (konde) di belakang kepala",
    "keriting": "keriting mengembang",
    "botak_tepi": "botak di atas, sisa rambut di samping & belakang",
    "botak": "botak licin",
    "bob": "bob sebahu (wanita)",
    "kepang": "dikepang panjang di belakang",
}
PENUTUP_KEPALA = {
    "tidak_ada": "tanpa penutup kepala",
    "peci": "peci/kopiah",
    "caping": "caping petani (topi kerucut lebar)",
    "topi": "topi pet/baseball",
    "hijab": "hijab/kerudung (menutup rambut)",
    "blangkon": "blangkon Jawa",
}
LENGAN = {"pendek": "lengan pendek", "panjang": "lengan panjang", "tanpa": "tanpa lengan"}
BAJU_MODEL = {"baju": "memakai baju", "tanpa": "bertelanjang dada (HANYA pria: kuli, petani, nelayan zaman dulu)"}
PANJANG_BAJU = {
    "pinggul": "baju biasa sampai pinggul (kaus, kemeja, blus)",
    "paha": "jas / beskap / kebaya / seragam sampai paha, bersabuk di pinggang",
    "lutut": "jubah / mantel / gamis pria sampai lutut",
}
ALAS_KAKI = {
    "sepatu": "sepatu kulit tertutup",
    "bot": "sepatu bot tinggi (tentara, penunggang kuda, pekerja tambang)",
    "sandal": "sandal sederhana",
    "tanpa": "tanpa alas kaki (petani, nelayan, orang desa zaman dulu)",
}
BAWAHAN = {
    "celana": "celana panjang",
    "celana_pendek": "celana pendek",
    "rok": "rok selutut",
    "rok_panjang": "rok panjang / gamis",
    "sarung": "sarung",
}

# ------------------------------------------------------------------ lokasi
WAKTU = {
    "pagi": "pagi cerah, cahaya hangat lembut",
    "siang": "siang terik, langit biru",
    "senja": "senja keemasan, bayangan panjang",
    "malam": "malam, cahaya bulan kebiruan",
    "mendung": "mendung, cahaya rata keabu-abuan",
}
TANAH = {
    "retak": "tanah kering retak-retak (kemarau, dasar waduk/danau surut)",
    "tanah": "tanah biasa",
    "rumput": "padang rumput",
    "pasir": "pasir/pantai/gurun",
    "batu": "lantai batu/jalan berbatu",
    "salju": "salju",
    "laut": "seluruh permukaan adalah air (laut lepas, danau): HANYA untuk adegan tanpa tokoh yang berdiri, mis. kapal "
            "di tengah laut. Untuk pantai/dermaga pakai tanah lain lalu taruh benda air di kejauhan",
    "angkasa": "luar angkasa: TANPA tanah, langit hitam penuh bintang, tanpa cuaca, tanpa orang. Semua benda melayang "
               "(tiap benda diberi titik [x, y, z]). Untuk planet, bintang, bulan, asteroid, komet, satelit, wahana",
}

# ------------------------------------------------------------------ jenis tempat & isi latar (versi 2.38)
RUANG = {
    "luar": "di luar ruangan (kebun, jalan, pasar, pantai, hutan, halaman, lapangan, kota)",
    "dalam": "di dalam ruangan (rumah, dapur, kantor, kelas, toko, gudang, kendaraan): TIDAK ada rumput, daun gugur, "
             "kerikil, atau tanah",
    "kecil": "dunia kecil dilihat dari dekat: permukaan daun, atas meja, isi laci/tas, dalam buah, sarang semut; "
             "benda kecil tampak besar",
}
# taburan kecil di lantai yang dibuat mesin. Hanya yang DISEBUT sutradara yang dipasang, dan hanya di tempat yang cocok
TABUR = {
    "rumput_tebal": "rumpun rumput rapat (kebun, lapangan, taman, tepi jalan desa)",
    "bunga_liar": "bunga liar kecil di antara rumput (padang, taman, tepi jalan desa)",
    "daun_gugur": "daun kering berguguran (di bawah pohon: kebun, hutan, halaman, taman)",
    "ranting": "ranting kering kecil (hutan, kebun, halaman berpohon)",
    "kerikil": "kerikil dan batu kecil (jalan tanah, halaman, tepi sungai, proyek)",
    "gumpalan_tanah": "gumpalan tanah (ladang dan kebun yang dicangkul, galian)",
    "lumut": "bercak lumut (hutan lembap, tepi sungai, tembok tua di luar)",
    "jerami": "helai jerami (sawah, kandang, lumbung)",
    "sampah_kertas": "kertas & plastik remuk (pasar, gang kota, terminal, gudang berantakan)",
}
TABUR_DALAM = ("sampah_kertas",)   # satu-satunya taburan yang masuk akal di dalam ruangan (gudang/kamar berantakan)

# ------------------------------------------------------------------ benda (properti)
PROPERTI = {
    "batu": "bebatuan kecil-sedang",
    "tiang": "tiang listrik/telegraf kayu",
    "pohon": "pohon rindang",
    "pohon_mati": "pohon mati/kering tanpa daun",
    "semak": "semak hijau",
    "fondasi": "sisa fondasi/tembok rumah yang runtuh",
    "rumah": "rumah sederhana beratap pelana",
    "pagar": "pagar kayu",
    "bukit": "bukit besar di kejauhan",
    "gunung": "gunung tinggi di kejauhan (taruh di y 180-260; puncaknya bersalju bila skala >= 1.35 atau lokasinya salju)",
    "pinus": "pohon pinus/cemara (pegunungan, daerah dingin, Eropa, Amerika, Asia Timur)",
    "kelapa": "pohon kelapa/palem (pantai, desa tropis)",
    "ilalang": "rumpun ilalang/rumput tinggi 1 m (tepi sungai, padang, ladang)",
    "gedung": "gedung kota bertingkat 3-7 lantai, jendelanya menyala saat malam (kota modern; depannya menghadap kamera)",
    "sungai": "sungai/kanal lurus sepanjang sumbu X, lebar 6 m x skala, panjang 90 m (putar 90 = menjauhi kamera)",
    "jalan": "jalan tanah lurus sepanjang sumbu X, lebar 5 m x skala, panjang 90 m (putar 90 = menjauhi kamera)",
    "jalan_aspal": "jalan aspal bermarka sepanjang sumbu X, lebar 5 m x skala, panjang 90 m (kota modern)",
    "bintang": "bintang/matahari yang berpijar dengan pendar di sekelilingnya, garis tengah 6 m x skala. Planet bawaan "
               "di set yang sama diterangi dari bintang ini. `warna` = warna cahayanya (bawaan kuning; merah, biru-putih)",
    "planet_gas": "planet raksasa gas bergaris-garis awan (Jupiter, planet luar tata surya yang panas), garis tengah "
                  "8 m x skala, berputar sendiri. `warna` = warna utamanya",
    "planet_cincin": "planet gas bercincin (Saturnus): bola 7 m dengan cincin selebar 16 m, x skala. `warna` = warna utamanya",
    "planet_batu": "planet/bulan berbatu penuh kawah (Bulan, Merkurius, Mars, asteroid besar), garis tengah 5 m x skala. "
                   "`warna` = warna utamanya (bawaan abu-abu; \"#b5553a\" = Mars)",
    "planet_bumi": "planet mirip Bumi: laut biru, daratan, awan putih, kutub es, garis tengah 6 m x skala",
}

# ------------------------------------------------------------------ cuaca & efek bergerak (dibuat mesin, bukan benda)
CUACA = {
    "cerah": "cuaca biasa (awan berarak pelan, pohon bergoyang pelan)",
    "berangin": "angin kencang: daun/debu beterbangan, pohon bergoyang kuat, awan berarak cepat",
    "hujan": "hujan: langit tertutup awan, cahaya redup, garis-garis hujan",
    "badai": "badai: hujan deras miring, gelap, kilat menyambar",
    "salju": "salju turun (pakai bersama tanah \"salju\")",
}
EFEK = {
    "asap": "kolom asap gelap yang terus membubung (kebakaran, cerobong, reruntuhan, kendaraan rusak). skala 1 = api "
            "unggun, 3 = rumah terbakar, 6+ = gedung/kapal/medan perang di kejauhan",
    "uap": "uap/asap putih (lokomotif uap, air panas, dapur, mesin). skala seperti asap",
    "api": "api menyala dengan cahaya berkedip, bunga api dan asap tipis. skala 1 = api unggun/obor besar, 3 = rumah "
           "terbakar, 6+ = kebakaran besar",
    "ledakan": "ledakan pada saat `mulai`: kilat, bola api, serpihan, debu, asap hitam, kamera terguncang. skala 1 = "
               "granat, 2-3 = peluru meriam/bom, 5+ = ledakan besar",
    "debu": "kepulan debu rendah di tanah (pasukan berbaris, kendaraan/hewan lewat, bangunan runtuh, penggalian). "
            "skala = jari-jari kepulan dalam meter",
    "percikan": "cipratan air pada saat `mulai` (benda jatuh ke air, ombak menghantam, kapal tenggelam). skala 1 = "
                "batu, 3 = perahu, 6+ = kapal",
    "burung": "kawanan burung terbang melintasi langit mulai dari `di` [x, y, z] (z = ketinggian 8-20) ke sisi "
              "seberang layar. skala 1 = 5 ekor",
}
# efek promosi: HANYA untuk film berjenis promosi dengan pilihan "Efek promosi" (sutradara film lain tidak pernah
# melihat daftar ini). Semuanya cahaya dan butiran DI SEKITAR produk: bentuk, warna, dan gambar produknya tidak diubah.
EFEK_PROMO = {
    "kilau": "kilau produk: seberkas cahaya menyapu permukaan benda `ikut` berulang-ulang dan bintang-bintang kecil "
             "berkelip di tepinya (produk tampak baru dan berharga). `ikut` WAJIB = id benda; `di` []. skala 1 = "
             "biasa, 2 = lebih ramai",
    "sorot": "lampu sorot panggung: berkas-berkas cahaya di BELAKANG benda `ikut` menyapu langit pelan-pelan, dan satu "
             "lampu dari atas menerangi benda itu serta tanah di bawahnya (lingkaran terang). `ikut` WAJIB = id benda; "
             "`di` []. skala 1 = 2 berkas, 2 = 4 berkas. Paling tampak di latar sore/malam",
    "sinar": "sinar di belakang produk: semburat sinar keemasan yang berputar pelan tepat di BELAKANG benda `ikut` "
             "(latar pahlawan untuk adegan produk atau ajakan beli). `ikut` WAJIB = id benda; `di` []. skala 1 = "
             "sedikit lebih besar dari bendanya",
    "konfeti": "konfeti: pada saat `mulai` kertas warna-warni menyembur ke atas dari `di` [x, y, z] lalu melayang "
               "turun selama ±4 detik (penawaran, harga, diskon, ajakan beli, perayaan). Dengan `ikut` semburannya "
               "dari atas benda itu. skala 1 = sebaran ±2 m, 2-3 = meriah",
}
# peralihan MASUK ke sebuah adegan (film berefek promosi): dipasang saat klip digabung, adegannya tidak dirender ulang
PERALIHAN = {
    "": "potong langsung (bawaan)",
    "kilat": "kilat putih singkat (produk muncul, harga, kejutan)",
    "geser": "gambar baru menggeser gambar lama ke kiri (pindah ke manfaat berikutnya)",
    "sapu": "sapuan lembut dari kanan ke kiri (pindah tempat atau waktu)",
    "buka": "lingkaran membuka dari tengah (membuka adegan produk atau ajakan beli)",
    "zoom": "gambar lama membesar lalu berganti (masuk ke hal yang lebih dekat/penting)",
}
PERALIHAN_FF = {"kilat": ("fadewhite", 0.32), "geser": ("slideleft", 0.3), "sapu": ("smoothleft", 0.36),
                "buka": ("circleopen", 0.4), "zoom": ("zoomin", 0.32)}   # nama & lama (detik) di FFmpeg xfade

# bahan permukaan benda (menentukan kilap, tekstur, dan tonjolan halusnya)
BAHAN = {
    "cat": "permukaan dicat / polos (tembok bercat, badan kendaraan, perabot bercat)",
    "kayu": "kayu utuh (balok, tiang, gagang, perabot)", "papan": "papan kayu kasar (lantai, dinding, peti, perahu)",
    "bambu": "bambu", "jerami": "jerami / ilalang / anyaman (atap rumbia, topi, keranjang)",
    "logam": "logam mengilap (baja, rel, mesin, senjata)", "besi": "besi tua kusam / berkarat",
    "emas": "emas / kuningan / perunggu", "batu": "batu alam (candi, arca, karang, fondasi)",
    "bata": "pasangan bata", "tembok": "tembok plester", "genteng": "atap genteng",
    "kain": "kain (layar, bendera, tenda, karung)", "tali": "tali / tambang / jaring", "kulit": "kulit (pelana, tas)",
    "kertas": "kertas / peta / buku", "karet": "karet (ban)", "plastik": "plastik / porselen mengilap",
    "kaca": "kaca (jendela, lensa)", "air": "air", "daun": "dedaunan / tanaman", "tanah": "tanah / lumpur",
    "salju": "salju / es",
}

MOTIF = {"polos": "polos", "garis": "garis-garis", "kotak": "kotak-kotak", "bintik": "bintik/polkadot",
         "batik": "motif batik"}
AKSESORI = {"dasi": "dasi", "syal": "syal di leher", "tas": "tas selempang", "ransel": "ransel di punggung",
            "epolet": "tanda pangkat emas di bahu (seragam)", "celemek": "celemek", "selempang": "selempang emas"}

# ------------------------------------------------------------------ aksi tokoh & kamera
AKSI = {
    "jalan": "berjalan ke titik `ke` [x, y]",
    "lari": "berlari ke titik `ke` [x, y] (cepat, untuk hal mendesak/bersemangat)",
    "hadap": "berbalik menghadap `ke_hadap` (id tokoh/benda, \"kamera\", atau derajat)",
    "bicara": "berbicara: mulut bergerak mengikuti suara, tangan ikut bergerak",
    "lambai": "melambaikan tangan", "tunjuk": "menunjuk ke depan, atau tepat ke `sasaran` (tokoh/benda)",
    "angguk": "mengangguk", "geleng": "menggeleng",
    "hormat": "memberi hormat", "membungkuk": "membungkuk hormat", "tepuk_tangan": "bertepuk tangan",
    "sorak": "bersorak, dua tangan ke atas sambil melompat kecil", "kaget": "terkejut", "tertawa": "tertawa",
    "sedih": "menunduk sedih", "marah": "marah, tangan mengepal", "berpikir": "berpikir, tangan di dagu",
    "melihat_jauh": "memandang jauh, tangan di atas mata",
    "menebang": "mengayun kapak/parang berulang (menebang, memukul, memalu)",
    "menggali": "menggali/mencangkul berulang", "membawa": "membawa barang dengan dua tangan",
    "mendorong": "mendorong sesuatu", "memegang": "mengacungkan benda yang dipegang ke depan",
    "mengangkat_tinggi": "mengangkat benda yang dipegang tinggi-tinggi", "melempar": "melempar",
    "menulis": "menulis/membaca sesuatu di tangan", "lompat": "melompat-lompat", "menari": "menari",
    "duduk": "duduk", "jongkok": "berjongkok", "jatuh": "jatuh terjengkang (tetap tergeletak)",
    "menembak": "membidik lalu menembak berulang dengan senjata yang dipegang (senapan, pistol, busur): senjata "
                "mengarah ke depan, ada hentakan tiap letusan",
    "berlindung": "meringkuk rendah sambil menutupi kepala dengan kedua tangan (ledakan, tembakan, gempa, benda jatuh)",
    "memukul": "memukul/berkelahi: tinju kanan dan kiri bergantian",
    # --- aksi merawat diri, makan-minum, mengolah (tangan benar-benar sampai ke wajah / mulut / benda)
    "cuci_muka": "membasuh/mengusap wajah dengan kedua telapak tangan (mencuci muka, memakai sabun/masker/bedak)",
    "gosok_tangan": "menggosok kedua tangan di depan perut (membusakan sabun, mencuci tangan, mengusap krim)",
    "minum": "mengangkat tangan kanan (gelas/botol yang dipegang) ke mulut lalu mendongak sedikit",
    "makan": "menyuap ke mulut berulang dengan tangan kanan, tangan kiri memegang piring/mangkuk",
    "mencium": "mendekatkan tangan kanan (benda yang dipegang) ke hidung dan menghirup aromanya, mata terpejam",
    "mengoles": "mengoleskan/mengusapkan sesuatu ke pipi dengan tangan kanan (krim, sabun, bedak, obat)",
    "menuang": "menuangkan isi benda di tangan kanan ke depan (teko, botol, ember kecil), tangan kiri menadah",
    "mengaduk": "mengaduk berputar dengan tangan kanan di depan perut (adonan, minuman, masakan)",
    "memetik": "meraih ke atas-depan lalu menarik turun berulang (memetik buah, daun, bunga)",
    "mengelus": "mengusap benda/hewan di depan setinggi pinggang maju-mundur (mengelus hewan, mengelap meja, meraba kain)",
    # --- interaksi: `sasaran` = id tokoh lain / benda. Mesin mendekatkan dan menghadapkan keduanya sendiri.
    "menendang": "menendang `sasaran` (bola/benda di tanah): tokoh mendekat, kaki mengayun, bendanya melambung, "
                 "memantul dan menggelinding ke `ke` [x, y] (kosong = lurus ke depan ±7 m)",
    "bersalaman": "berjabat tangan dengan `sasaran` (tokoh); mitranya ikut bersalaman otomatis",
    "berpelukan": "berpelukan dengan `sasaran` (tokoh); mitranya ikut memeluk otomatis",
    "tos": "tos / high five dengan `sasaran` (tokoh): telapak kanan bertemu di atas kepala",
    "memberi": "menyerahkan benda yang dipegang (`pegang`) ke tangan `sasaran` (tokoh): bendanya berpindah tangan, "
               "mitranya menerima otomatis",
    "menepuk_bahu": "menepuk bahu `sasaran` (tokoh) yang ada di dekatnya",
    "meraih": "meraih / menyentuh `sasaran` (benda): tangan kanan sampai ke bendanya",
    "gerak_bebas": "gerakan lain yang TIDAK ada di daftar ini (mengikat tali sepatu, menyapu, mendayung, menjemur "
                   "baju, ...): tulis gerakannya di `gerak`: id dari MOTION LIBRARY, atau 'id_baru: uraian singkat gerakan baru'",
    # --- membawa benda: tangan benar-benar memegang bendanya, beban berat terlihat berat
    "angkat_benda": "mengangkat benda `sasaran` (id benda di lokasi) dari tanah/meja: tokoh mendekat, membungkuk atau "
                    "jongkok, menggenggam, lalu membawanya dengan cara `cara`",
    "bawa": "mengganti cara membawa benda yang sedang dibawa menjadi `cara` (mis. dari dijinjing ke dipanggul); "
            "`sasaran` = id benda itu kalau tokoh membawa dua benda",
    "taruh": "menaruh benda yang sedang dibawa: di atas `sasaran` (meja, rak, gerobak) atau di tanah depannya "
             "(`sasaran` kosong); tokoh membungkuk/jongkok lalu melepasnya, bendanya tetap di situ",
}
# cara membawa benda (`cara_pegang` tokoh, `cara` aksi bawa/angkat_benda)
CARA_PEGANG = {
    "genggam": "digenggam satu tangan (benda kecil: ponsel, gelas, alat, buku)",
    "jinjing": "dijinjing di samping badan, lengan menggantung (tas, ember, keranjang, kantong belanja)",
    "kepit": "dikepit di bawah ketiak (map, papan, gulungan, kompor kecil, payung)",
    "dua_tangan": "diangkat dua tangan di depan perut (kardus, tabung, panci besar, keranjang berat)",
    "peluk": "dipeluk erat ke dada (karung, bantal, boneka, setumpuk barang)",
    "gendong": "digendong melintang di lengan seperti menimang (bayi, kucing, karung beras)",
    "panggul": "dipanggul di bahu, satu tangan menahan (tabung gas, karung, kayu, galon, cangkul)",
    "junjung": "dijunjung di atas kepala tanpa tangan (bakul, tampah, keranjang buah)",
    "angkat_tinggi": "diangkat tinggi di atas kepala dengan dua tangan (piala, barbel, hasil panen yang dibanggakan)",
    "punggung": "dibawa di punggung (ransel, karung, kayu bakar), tangan memegang talinya",
    "seret": "diseret di tanah dengan satu tangan (karung berat, koper, kayu panjang)",
}
BERAT_BENDA = {"ringan": "ringan, dibawa santai", "sedang": "agak berat", "berat": "berat: badan condong menahan, lutut "
               "menekuk, langkah pendek, wajah menahan beban"}
# aksi yang menunjuk sasaran (tokoh lain / benda); figuran tidak memakainya (juga tidak hadap, bicara, gerak bebas)
AKSI_SASARAN = ("menendang", "bersalaman", "berpelukan", "tos", "memberi", "menepuk_bahu", "meraih", "tunjuk")
AKSI_TOKOH_SAJA = ("hadap", "bicara", "gerak_bebas", "angkat_benda", "bawa", "taruh") + tuple(
    k for k in AKSI_SASARAN if k != "tunjuk")
EKSPRESI = {"netral": "biasa", "senang": "senang", "sedih": "sedih", "marah": "marah", "kaget": "kaget",
            "takut": "takut", "serius": "serius"}
AKSI_BENDA = {
    "gerak": "berpindah ke `ke` [x, y, z] (z = ketinggian; untuk kendaraan, kapal, pesawat, benda jatuh/terbang)",
    "putar": "berputar `derajat` mengelilingi sumbu tegak",
    "keliling": "mengorbit: mengitari titik `ke` [x, y] sejauh `derajat` (360 = satu putaran penuh) pada ketinggiannya "
                "sendiri (planet mengitari bintang, bulan mengitari planet, satelit)",
    "tumbang": "roboh ke tanah (pohon ditebang, tiang jatuh)",
    "goyang": "bergoyang-goyang di tempat",
    "muncul": "muncul membesar dari nol",
    "hilang": "mengecil sampai hilang",
}
KAMERA = {
    "ikuti": "kamera mengikuti target yang bergerak",
    "dorong": "kamera maju perlahan ke target (target dikunci di posisi awal shot)",
    "putar": "kamera mengitari target (sudut -> sudut_akhir)",
    "naik": "kamera derek: naik dari dekat tanah sampai `ketinggian` sambil sedikit mundur (membuka tempat baru, "
            "memperlihatkan luasnya; pakai dengan ketinggian \"tinggi\" atau \"burung\")",
    "turun": "kebalikan naik: dari `ketinggian` turun mendekat ke tokoh/benda",
    "genggam": "kamera dipanggul mengikuti target dengan goyangan yang terasa (kejar-kejaran, pertempuran, kepanikan)",
    "orbit": "kamera mengitari target dengan laju tetap sejauh `sudut` -> `sudut_akhir` (boleh lebih dari 180 derajat)",
    "lintas": "kamera bergeser menyamping melewati target (latar depan & belakang bergerak berbeda)",
    "zoom": "kamera diam, lensanya mendekat (`bidikan` -> `bidikan_akhir`, atau `lensa` -> `lensa_akhir`); singkat = "
            "zoom kaget yang lucu",
    "vertigo": "dolly zoom: kamera maju sambil lensa melebar, target tetap sebesar itu tetapi latarnya melar (kaget, "
               "sadar akan sesuatu)",
    "pov": "sudut pandang tokoh: kamera di mata target pertama, memandang target kedua (tangannya sendiri ikut "
           "terlihat saat meraih); cocok untuk cerita orang pertama",
    "bahu": "dari balik bahu target pertama ke target kedua (berhadapan, menawar, berdebat, menyerahkan)",
    "atas": "tegak lurus dari atas sambil berputar pelan (meja kerja, peta, orang tergeletak, kerumunan)",
    "kejar": "kamera rendah di depan target yang berjalan/berlari dan ikut mundur bersamanya (`sudut` 180 = "
             "mengejar dari belakang)",
    "jalur": "jalur bebas yang kamu rancang: `jalur` = 2-5 titik {u 0..1, sudut, elevasi, jarak (1 = jarak bidikan), "
             "lensa, miring}; kamera melayang halus melewati titik-titik itu",
}
BIDIKAN = {"detail": "sangat dekat: wajah tokoh, atau benda kecil memenuhi layar (kamera makro: buah di meja, "
                     "serangga di daun, tangan yang memegang)",
           "closeup": "dekat: kepala sampai lutut (tokoh kartun berkepala besar), reaksi & ucapan",
           "medium": "seluruh badan, rapat (percakapan, aksi tangan) — bidikan utama",
           "full": "seluruh badan + sedikit lingkungan (berjalan, berlari, aksi badan) — bidikan utama",
           "lebar": "target + lingkungan luas (pembuka, kerumunan, benda besar)"}
KETINGGIAN = {"tanah": "setinggi tanah, mendongak (dunia semut, langkah kaki, benda di tanah tampak besar)",
              "rendah": "dari bawah (megah, mengancam)", "normal": "setinggi mata",
              "tinggi": "dari atas (kerumunan, situasi)", "burung": "dari langit, hampir tegak lurus"}
