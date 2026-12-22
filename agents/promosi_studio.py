"""Video produk studio (halaman 🎬 Video Produk, 2.28; efek halus 2.29; panggung bebas 2.32): aset REALISTIS dari
pustaka dijadikan video promosi pendek tanpa narasi. Claude menjadi sutradaranya: sejak 2.32 ia juga merancang
PANGGUNGNYA sebagai kode (kotak alat `P` di studio3d/build.py: latar, lantai, air, podium, benda pahatan, hiasan,
lampu, kabut, warna kamera) menurut permintaan pengguna, lalu bidikan kamera (orbit atau jalur bebas), gerak benda
(siap pakai atau jalur bebas) dan efek cahayanya. Blender merendernya (EEVEE). Produknya sendiri tidak pernah diubah:
hanya digerakkan, disinari dan dibidik."""
import copy
import re
import shutil
import subprocess
from pathlib import Path

from agents import blender_agent as B
from config import FFMPEG

BENTUK = {"tegak": ("Tegak 9:16 (Shorts, Reels, TikTok)", [1080, 1920]),
          "kotak": ("Kotak 1:1 (feed)", [1080, 1080]),
          "datar": ("Mendatar 16:9 (YouTube)", [1920, 1080])}
MUTU = {"halus": "Halus (1080p penuh, 30 gambar per detik) - dianjurkan",
        "cepat": "Cepat (untuk mencoba: 720p diperbesar, 24 gambar per detik)",
        "tinggi": "Tertinggi (seperti Halus, cahaya dan bayangan paling bersih; paling lama)"}
MUTU_BAWAAN = "halus"
# isian adegan per mutu (dibaca mesin render): "cepat" sama persis dengan 2.28
MUTU_ATUR = {"cepat": {"kualitas": "standar", "fps": 24},
             "halus": {"kualitas": "standar", "fps": 30, "_skala": 1.0, "sampel": 12, "_blur_langkah": 2},
             "tinggi": {"kualitas": "tinggi", "fps": 30, "sampel": 24, "_blur_langkah": 2}}
# gambar per detik yang bisa dipilih (2.38); tanpa pilihan = ikut mutu (Cepat 24, Halus & Tertinggi 30)
FPS_PILIH = {24: "24 per detik (seperti film bioskop)", 30: "30 per detik (gerak lebih licin)"}


def fps_mutu(mutu: str, fps=None) -> int:
    """Gambar per detik video produk: pilihan pengguna kalau ada, selain itu bawaan mutunya."""
    try:
        fps = int(fps or 0)
    except (TypeError, ValueError):
        fps = 0
    return fps if fps in FPS_PILIH else (MUTU_ATUR.get(mutu) or MUTU_ATUR["cepat"])["fps"]


# panggung siap pakai 2.31 (video lama tetap memakainya); sejak 2.32 panggung video baru dirancang dari permintaan
PANGGUNG = {"air": "Air & gelembung (realistis)", "polos": "Studio polos"}
TANPA_DI_AIR = ("cincin", "konfeti")     # efek berlantai: di panggung air diganti riak airnya sendiri
# isian tambahan panggung air per mutu (warna seperti kamera; ditimpakan di atas MUTU_ATUR)
AIR_ATUR = {"cepat": {"tampilan": "agx_kuat"}, "halus": {"tampilan": "agx_kuat"},
            "tinggi": {"tampilan": "agx_kuat"}}
DURASI = (8, 10, 12, 15, 20)
FPS = 24
HEX_RE = re.compile(r"#[0-9a-fA-F]{6}")


def adegan_promosi(spec: dict, koreo: dict, bentuk: str = "tegak", mutu: str = "cepat", durasi: float = 12.0,
                   panggung: str = "polos", fps=None) -> dict:
    """Adegan STUDIO untuk video produk: benda `spec` (aset realistis pustaka) + koreografinya, di `panggung`
    ("polos" = studio polos seperti 2.28-2.30, "air" = podium di air beriak dengan bola-bola air, 2.31)."""
    lebar, tinggi = B.prop_size(spec)
    res = list(BENTUK.get(bentuk, BENTUK["tegak"])[1])
    latar = koreo.get("latar") if HEX_RE.fullmatch(str(koreo.get("latar") or "")) else (spec.get("latar") or "#e6e1f0")
    lok = {"tanah": "studio", "latar": latar, "ukuran": max(lebar, tinggi), "hiasan": False}
    if koreo.get("lantai_kilap") is not None:
        lok["lantai_kilap"] = koreo["lantai_kilap"]
    atur = dict(MUTU_ATUR.get(mutu) or MUTU_ATUR["cepat"])
    atur.pop("fps")
    scene = {
        "id": f"promosi_{spec['id']}", "fps": fps_mutu(mutu, fps), "durasi": float(durasi), "resolusi": res, "benih": 5,
        "kualitas": atur.pop("kualitas"), "lokasi": lok,
        "properti": [{"jenis": spec["id"], "id": spec["id"], "di": [[0, 0]], "putar": 0}], "tokoh": [], "kamera": [],
        "koreo": {k: copy.deepcopy(koreo.get(k)) for k in ("produk", "benih", "kamera", "gerak", "efek")},
    }
    scene.update(atur)
    if koreo.get("panggung_kode"):           # 2.32: panggung rancangan sutradara (kode)
        scene["koreo"]["panggung_kode"] = str(koreo["panggung_kode"])
    elif panggung == "air":                 # video 2.31: panggung air siap pakai
        scene["koreo"]["panggung"] = "air"
        scene["koreo"]["efek"] = [e for e in scene["koreo"].get("efek") or []
                                  if not (isinstance(e, dict) and e.get("jenis") in TANPA_DI_AIR)]
        scene.update(AIR_ATUR.get(mutu) or {})
    return scene


def _landai(u: float) -> float:
    u = max(0.0, min(1.0, u))
    return u * u * (3 - 2 * u)


def _potongan(koreo: dict, fps: int):
    """[(frame pertama bidikan itu, cara peralihannya)] untuk tiap bidikan sesudah yang pertama."""
    for sh in koreo.get("kamera") or []:
        try:
            f0 = int(round(float(sh.get("mulai") or 0) * fps)) + 1
        except (TypeError, ValueError):
            continue
        if f0 > 1:
            yield f0, str(sh.get("peralihan") or "")


def _larut(koreo: dict, durasi: float, fps: int = FPS) -> list[tuple[int, int, float]]:
    """Peralihan "larut": [(frame, frame sumber, kadar 0..1)]: gambar terakhir bidikan lama memudar pelan di atas
    setengah detik pertama bidikan baru."""
    n, m, out = int(round(durasi * fps)), max(3, int(round(0.5 * fps))), []
    for f0, cara in _potongan(koreo, fps):
        if cara != "larut":
            continue
        for k in range(m):
            if f0 + k <= n:
                out.append((f0 + k, f0 - 1, 1.0 - _landai((k + 0.5) / m)))
    return out


def _kedip(koreo: dict, durasi: float, fps: int = FPS) -> list[tuple[int, float, tuple]]:
    """Frame yang dicampur warna polos di pascaolah: [(frame 1.., kadar 0..1, warna RGB)]: kilat putih / celup gelap
    di potongan bidikan (`peralihan`), pembuka dan penutup video. Semua naik-turunnya landai (tidak menyentak)."""
    out: dict[int, tuple[float, tuple]] = {}
    n = int(round(durasi * fps))

    def lama(dtk: float) -> int:
        return max(2, int(round(dtk * fps)))

    def tambah(f: int, a: float, rgb: tuple) -> None:
        if 1 <= f <= n and a > out.get(f, (0.0, rgb))[0]:
            out[f] = (min(1.0, a), rgb)

    putih, hitam = (255, 255, 255), (0, 0, 0)
    for f0, cara in _potongan(koreo, fps):
        if cara == "kilat":      # cahaya putih mengembang 0,2 dtk sebelum potongan, surut 0,55 dtk sesudahnya
            naik, turun = lama(0.2), lama(0.55)
            for k in range(naik):
                tambah(f0 - naik + k, 0.82 * _landai((k + 1) / naik), putih)
            for k in range(turun):
                tambah(f0 + k, 0.82 * (1 - _landai(k / turun)), putih)
        elif cara == "gelap":    # celup ke hitam 0,35 dtk, bangkit 0,45 dtk
            turun, naik = lama(0.35), lama(0.45)
            for k in range(turun):
                tambah(f0 - turun + k, _landai((k + 1) / turun), hitam)
            for k in range(naik):
                tambah(f0 + k, 1 - _landai(k / naik), hitam)
    for cara, awal in ((str(koreo.get("buka") or ""), True), (str(koreo.get("tutup") or ""), False)):
        rgb = {"gelap": hitam, "putih": putih}.get(cara)
        if rgb is None:
            continue
        m = lama(0.75 if awal else 0.85)
        for k in range(m):
            tambah(1 + k if awal else n - k, 1 - _landai(k / m), rgb)
    return sorted((f, a, rgb) for f, (a, rgb) in out.items())


def _vinyet(ukuran, kuat):
    """Topeng vinyet (RGB): 1 di tengah, menggelap lembut ke sudut-sudut gambar sebanyak `kuat` (0..1)."""
    from PIL import Image
    g = Image.radial_gradient("L").resize(ukuran, Image.BICUBIC)     # 0 di tengah .. 255 di tepi lingkaran

    def nilai(v):
        d = v / 255.0
        u = min(1.0, max(0.0, (d - 0.55) / 0.75))
        return int(round(255 * (1.0 - 0.72 * kuat * u * u * (3 - 2 * u))))
    return g.point(nilai).convert("RGB")


def render_promosi(scene: dict, koreo: dict, out_dir: Path, log=print, progress=None, pratinjau: bool = False) -> dict:
    """Render video produk -> out_dir/video.mp4 (+ sampul.jpg). Larut / kilat / celup gelap di potongan bidikan
    dipasang di frame hasil render (tanpa merender ulang)."""
    import json
    from PIL import Image, ImageChops
    (out_dir / "tampilan.json").unlink(missing_ok=True)
    res = B.render(scene, out_dir, preview=pratinjau, progress=progress, log=log)
    frames = out_dir / "frames"
    fps = int(scene.get("fps") or FPS)
    asal: dict[int, Image.Image] = {}
    for f, sumber, a in _larut(koreo, float(scene["durasi"]), fps):     # lebih dulu: sumbernya frame yang masih asli
        p, q = frames / f"f_{f:04d}.png", frames / f"f_{sumber:04d}.png"
        if not (p.is_file() and q.is_file()):
            continue
        if sumber not in asal:
            with Image.open(q) as im:
                asal[sumber] = im.convert("RGB")
        with Image.open(p) as im:
            Image.blend(im.convert("RGB"), asal[sumber], a).save(p)
    asal.clear()
    try:
        vin = float((json.loads((out_dir / "tampilan.json").read_text(encoding="utf-8")) or {}).get("vinyet") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        vin = 0.0
    if vin > 0:      # panggung bebas: sudut gambar digelapkan lembut (P.tampilan vinyet)
        topeng = None
        for p in sorted(frames.glob("f_*.png")):
            with Image.open(p) as im:
                im = im.convert("RGB")
                if topeng is None or topeng.size != im.size:
                    topeng = _vinyet(im.size, vin)
                ImageChops.multiply(im, topeng).save(p)
    for f, a, rgb in _kedip(koreo, float(scene["durasi"]), fps):
        p = frames / f"f_{f:04d}.png"
        if not p.is_file():
            continue
        with Image.open(p) as im:
            im = im.convert("RGB")
            Image.blend(im, Image.new("RGB", im.size, rgb), a).save(p)
    w, h = scene["resolusi"]
    if pratinjau:
        w, h = w // 2, h // 2
    video = out_dir / "video.mp4"
    tmp = out_dir / "video.tmp.mp4"
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-framerate", str(fps), "-i", str(frames / "f_%04d.png"),
                    "-vf", f"scale={w}:{h}:flags=lanczos", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "17",
                    "-movflags", "+faststart", str(tmp)], check=True, creationflags=B.NO_WINDOW, timeout=1800)
    tmp.replace(video)
    Path(res["video"]).unlink(missing_ok=True)
    sampul = out_dir / "sampul.jpg"
    try:
        tengah = sorted(frames.glob("f_*.png"))
        subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-i", str(tengah[int(len(tengah) * 0.82)]), "-vf",
                        "scale=540:-2", "-q:v", "3", str(sampul)], check=True, creationflags=B.NO_WINDOW, timeout=60)
    except (OSError, subprocess.SubprocessError, IndexError):
        pass
    shutil.rmtree(frames, ignore_errors=True)
    return {"video": video, "sampul": sampul if sampul.exists() else None, "frames": res["frames"],
            "seconds": res["seconds"], "per_frame": res["per_frame"]}


# ====================================================================== sutradara (Claude)
NUM = {"type": "number"}
STR = {"type": "string"}
SASARAN_UMUM = ("produk", "bahan", "semua")
HALUS = ("dua", "keluar", "masuk", "lurus")
PERALIHAN = ("potong", "larut", "sapu", "kilat", "gelap")
EFEK_MINIMAL = {"kilau": 2.0, "sinar": 2.0, "kerlip": 2.0, "sorot": 2.0, "redup": 2.5, "gelembung": 2.0}   # detik: menyala dan padam pelan
GERAK = ("jatuh", "terbang", "muncul", "putar", "ayun", "melayang", "pecah", "denyut", "hilang", "jalur")
DARI = ("otomatis", "kiri", "kanan", "depan", "belakang", "atas")
EFEK = ("kilau", "sinar", "sorot", "redup", "konfeti", "kerlip", "cincin", "gelembung")
BUKA = ("langsung", "gelap", "putih")
CATATAN_MAKS = 3000
PERCOBAAN_PERBAIKI = 2     # kode panggung yang gagal dijalankan dikirim balik ke Claude paling banyak sekian kali


def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def _enum(options) -> dict:
    return {"type": "string", "enum": list(options)}


TIGA = {"type": "array", "items": NUM}
KOREO_SCHEMA = _obj({
    "panggung": STR, "latar": STR, "buka": _enum(BUKA), "tutup": _enum(BUKA),
    "kamera": {"type": "array", "items": _obj({
        "mulai": NUM, "target": STR, "sudut": NUM, "sudut_akhir": NUM, "naik": NUM, "naik_akhir": NUM, "jarak": NUM,
        "jarak_akhir": NUM, "lensa": NUM, "angkat": NUM, "halus": _enum(HALUS), "fokus": NUM,
        "peralihan": _enum(PERALIHAN),
        "jalur": {"type": "array", "items": _obj({"t": NUM, "posisi": TIGA, "lihat": TIGA, "lensa": NUM, "fokus": NUM})}})},
    "gerak": {"type": "array", "items": _obj({
        "bagian": STR, "jenis": _enum(GERAK), "mulai": NUM, "selesai": NUM, "dari": _enum(DARI), "derajat": NUM,
        "tinggi": NUM, "kunci": {"type": "array", "items": _obj({"t": NUM, "geser": TIGA, "putar": TIGA, "skala": NUM})}})},
    "efek": {"type": "array", "items": _obj({
        "jenis": _enum(EFEK), "bagian": STR, "mulai": NUM, "selesai": NUM, "warna": STR, "kuat": NUM})},
    "ringkasan": {"type": "array", "items": STR},
})


def _bahan_teks() -> str:
    from agents import aset_studio
    return (B.BAHAN2 + "; realistic: " + aset_studio.BAHAN_REALIS + "; for sets: marmer (polished marble with veins: "
            "give its stone colour), marmer_kusam (honed marble), cermin (mirror), krom (chrome), satin (silky cloth), "
            "beludru (velvet), beton (concrete), pasir (sand), akrilik (clear acrylic block, refracts), kaca_buram "
            "(frosted glass)")


def _k_teks() -> str:
    """Bagian petunjuk pemahat K dari perancang benda (sama persis, jadi selalu sejalan dengan kotak alatnya)."""
    s = B.PROP2_SYSTEM
    a, b = s.index("SHAPES (sizes"), s.index("REGISTER every shape")
    return s[a:b].rstrip()


SET_TEKS = """THE SET PROGRAM (`panggung`): plain Python statements. Available names: `P` (the set toolkit), `K` (the
sculpting toolkit), pi sin cos tan asin acos atan atan2 sqrt radians degrees floor ceil exp log hypot, `acak` (seeded
random: acak.uniform(a, b), acak.random(), acak.choice(list)), abs min max round len range enumerate zip sum sorted
reversed list tuple dict set float int bool str any all isinstance. `def`, `for`, `if` and comprehensions are fine.
NOT allowed: import, while, try, class, with, names or attributes that start with "_", files, bpy, bmesh.
Units are meters, Z is up, the viewer's side is -Y. The product arrangement already stands in the world (its base at
z = P.alas, usually 0, centred at P.tengah). Apart from it the world is EMPTY: no floor, a plain soft gradient
backdrop in `latar`, and no lights. Everything else is yours to build.

INFO   P.U = the arrangement's longest side; P.lebar, P.dalam, P.tinggi = its size along X, Y, Z; P.alas, P.puncak =
       z of its base and top; P.tengah = (x, y, z) middle of its base; P.produk = {"id", "tengah", "ukuran", "alas"};
       P.pemain = [{"id", "tengah", "ukuran", "alas"}, ...]; P.durasi (s); P.mendarat = seconds at which a `jatuh`
       lands; P.campur(a, b, k) -> the colour between a and b (k 0..1).
WORLD
  P.latar(bawah, atas=None, tengah=None, kuat=1.0, pudar=45)
      the backdrop everyone sees, every floor reflects and every glass refracts: a soft vertical gradient (bawah = at
      the horizon, tengah, atas = overhead). It also lights the scene (kuat; a dark, moody set: dark colours and
      kuat 0.2-0.6). Floors melt into `bawah` about `pudar` arrangement sizes away: a seamless studio sweep.
  P.kabut(kepadatan=0.3, warna="#ffffff")   haze in the air: spotlight beams become visible (0.1 subtle .. 1 thick)
  P.matahari(kuat=0.1, azimut=218, tinggi=56, warna="#ffffff", lembut=14)
      a parallel light over the whole scene (on by default as a weak fill; kuat 0 = off, 1 = a key light, outdoor
      sun 1-3; lembut 1-5 = crisp shadows, 20-40 = overcast)
  P.tampilan(warna="agx_kuat", terang=0, pendar=1, vinyet=0, saturasi=1)
      the camera's colour response: agx_kuat (punchy commercial), agx (neutral), agx_lembut and agx_datar (soft,
      airy), agx_tajam (dramatic), filmic, standar, hitam_putih; terang = exposure in stops (-3..3); pendar = glow
      around very bright light (0-3); vinyet 0..1 = darker corners; saturasi 0..2. Default: agx_kuat.
SURFACES
  P.lantai(warna, bahan="cat", z=P.alas, kilap=None, bintik=None, skala_bintik=40)
      an endless flat floor or table top (marble, wood, sand, satin, a mirror, concrete...)
  P.air(z=None, warna=None, riak=1, pusat=None, mulai=None)
      an endless water surface at height z (default: halfway up the podium's lowest tier) that mirrors the world. It
      ripples gently outward from `pusat` = (x, y) (default: the product) starting at radius `mulai` (default: the
      podium's edge), and big rings spread every time something lands (`jatuh`). riak 0 = mirror calm, 2 = lively.
  P.podium(tingkat=None, warna="#eeeeee", bahan="cat", kilap=None, bentuk="bulat", x=None, y=None, z=None, tepi=0.032)
      a stacked plinth whose TOP is right under the arrangement (z default P.alas): tingkat = [(radius or half
      width, thickness), ...] from the top tier down (default: two round tiers sized to the arrangement); warna =
      one colour or a list, one per tier; bentuk = bulat | kotak | segi6 | segi8; tepi = edge rounding. -> name
OBJECTS (each returns its name)
  P.benda(shape, bahan="cat", warna="#888888", kilap=None, bintik=None, skala_bintik=40, pijar=0, bayangan=True,
          nama=None)
      anything you sculpt with K (below), already placed in WORLD coordinates (arches, walls, steps, stones, petals,
      leaves, fabric drapes, frames, rings, splashes, ice cubes, fruit slices, sparkles...). pijar > 0 = it glows in
      its own colour (light panels, neon, screens: 2-20). bayangan=False = casts no shadow.
  P.pakai(id, x=0, y=0, z=0, putar=0, skala=1, nama=None)
      a ready library object as decoration, exactly as it is (the library is listed in the request); putar = degrees
      around Z or (rx, ry, rz).
  P.gelembung(jumlah=21, besar=1, warna=None)
      clear water bubbles drifting slowly where the camera looks; the engine places them so that they NEVER cover
      the product. (The `gelembung` EFFECT below is a different thing: a cluster that bursts around a target.)
LIGHTS (if your program places no light at all, a soft commercial rig is used)
  P.lampu(jenis="area", dari=(-0.5, -0.6, 0.6), jarak=5, kuat=1, warna="#ffffff", ukuran=0.5, sasaran=None,
          sudut=35, bayangan=True, nama=None)
      jenis = area (softbox) | bulat (round softbox) | garis (strip light: draws a crisp bright line along edges and
      round bottles) | sorot (spotlight, `sudut` = cone angle) | titik (bare bulb) | matahari (parallel sun).
      dari = direction FROM the target TO the light: (-1, -1, 1) = front-left-above, (1, 1, 0.3) = behind-right.
      jarak = distance in P.U. kuat 1 = a normal key light, equally bright at any distance (fill 0.3-0.5, rim 1-2,
      spot 2-4). ukuran = the light's size relative to its distance (0.05 = hard, 1 = very soft). sasaran = the
      point it aims at (default: the product).
  P.lampu_studio(gaya="lembut", kuat=1, warna="#ffffff")   ready rigs -> list of names: lembut (catalogue),
      iklan (big softbox + two strip rims + top light: cosmetics ad), dramatis (one hard side light and a bright
      rim, the rest dark), atas (from the ceiling), jendela (broad window light from one side)
ANIMATING set objects and lights (by name; everything is relative to where it was built)
  P.gerak(nama, [{"t": 0.0, "geser": (dx, dy, dz), "putar": (deg_x, deg_y, deg_z), "skala": 1, "kuat": 1}, ...])
      glides smoothly through the keyframes (kuat = brightness multiplier of a light: a light can switch on, pulse
      or sweep)
  P.goyang(nama, geser=(0, 0, 0), putar=(0, 0, 0), hz=0.3, fase=0)   endless gentle sway / bob / float
  P.putar_terus(nama, derajat_per_detik=20, sumbu="z")
SCULPTING WITH K (build shapes, paint them, then hand them to P.benda; K.bagian also works)
__K__
  Surfaces (bahan) for P.benda, P.lantai, P.podium: __BAHAN__.
Keep it light enough to render: at most a few hundred P.benda (merge many small pieces with K.gabung into one) and
about 1.5 million points in total.

TWO SHORT EXAMPLES OF THE SYNTAX (styles only; never copy them unless the client asks for that look):
# a cosmetics-ad water set in the product's own blue
biru = "#6f8fd6"
P.latar(P.campur(biru, "#000000", 0.45), atas=P.campur(biru, "#ffffff", 0.55), tengah=biru)
P.podium(warna=[P.campur(biru, "#ffffff", 0.3), P.campur(biru, "#ffffff", 0.85)], bahan="keramik")
P.air(warna=P.campur(biru, "#000000", 0.6))
P.gelembung(24)
P.lampu_studio("iklan")
# a dark luxury set: marble plinth, a gold ring behind, gold beads floating, a hazy spotlight
cx, cy, z0 = P.tengah
r = 0.6 * hypot(P.lebar, P.dalam) + 0.2 * P.U
P.latar("#0b0b0e", atas="#24222a", tengah="#141318", kuat=0.5, pudar=30)
P.podium([(r, 0.25 * r), (1.3 * r, 0.35 * r)], warna=["#202024", "#e4dfd6"], bahan="marmer", bentuk="segi8")
P.lantai("#0e0e11", bahan="marmer", z=z0 - 0.6 * r, kilap=0.8)
P.benda(K.cincin(1.9 * r, 0.035 * r, segi=128).putar(x=90).geser(cx, cy + 1.2 * r, z0 + 0.75 * P.tinggi),
        bahan="emas_kilap", warna="#d9b45a")
for i in range(6):
    a = radians(40 + 52 * i)
    n = P.benda(K.bola(r * acak.uniform(0.05, 0.11), segi=40).geser(cx + 1.5 * r * cos(a), cy + 0.3 * r + 1.1 * r * sin(a),
                z0 + P.tinggi * acak.uniform(0.3, 1.2)), bahan="emas_kilap", warna="#e0bf6a")
    P.goyang(n, geser=(0, 0, 0.04 * r), hz=0.22, fase=i)
P.lampu("sorot", dari=(0.1, -0.25, 1), jarak=9, kuat=3, sudut=26, warna="#fff0d2", ukuran=0.2)
P.lampu("garis", dari=(0.9, 0.5, 0.3), jarak=4, kuat=1.6)
P.lampu("garis", dari=(-0.9, 0.5, 0.3), jarak=4, kuat=1.0, warna="#cfdcff")
P.lampu("area", dari=(-0.4, -1, 0.3), jarak=6, kuat=0.35, ukuran=0.8)
P.matahari(kuat=0)
P.kabut(0.5, "#d8d4e0")
P.tampilan("agx_tajam", vinyet=0.5, pendar=1.4)"""

KOREO_SYSTEM = """You are the director, set designer, lighting designer and colourist of a short PRODUCT FILM. A
photorealistic 3D model of a real product (its printed faces are the client's own photos) stands at real size in an
empty 3D world. You design EVERYTHING around it: the set, the lights, the colour look, the camera work, how things move
and the light accents. A render engine (Blender) executes your plan exactly. No narration and no on-screen text.

THE CLIENT DECIDES. The client's wishes, when given, define the set, the mood, the camera style and the look: follow
them literally and completely, also when they are unusual, and invent the details they leave open. Without wishes,
design what flatters THIS product most, the way the best product commercials and studio photographers would (water
and bubbles, dark marble and gold, fresh daylight on a kitchen table, pastel sweets, leaves and stones in nature,
satin drapes, floating in space, a minimal podium, ...). Do not fall back on the same set every time.

REALISM IS THE BAR: the frames must read as a real commercial photograph, never as a 3D toy.
- Real materials with believable gloss and texture (water, glass, marble, satin, metal, wood, ceramic, plants).
- Light like a product photographer: a large soft key, rim lights that draw the product's edges, a fill, shadows
  and contrast that suit the mood; colour in the light only with intent.
- Composition and depth: foreground, product, background; depth of field; reflections. The set frames the product
  and never hides its printed front when it matters.
- True scale: the product is small (its size is in the request) and the set is built at that scale (a plinth a bit
  wider than the arrangement, petals of a few centimetres).
- Colours in harmony with the product's own palette, unless the client asks otherwise.
- What would move in reality moves: water ripples, floating things drift, leaves and fabric sway gently.
THE PRODUCT IS NEVER ALTERED: you move it, light it and film it; you never change its shape, colours or print, and
nothing you build passes through it or stands where it moves.

""" + "__SET__" + """

CAMERA: `kamera` = the shots, back to back (a shot ends where the next one starts; the last one ends with the
video). Usually 3 to 8 shots; every shot moves; no two shots in a row look alike.
  mulai        second the shot starts (the first one: 0)
  target       what the camera frames and orbits: a player id, "produk" or "semua"
  sudut -> sudut_akhir     degrees around the target at the start and the end of the shot: 0 = in front,
                           positive = toward the viewer's right, 180 = behind
  naik -> naik_akhir       height as an angle: 0 = level with the target, 20 = the usual product angle, 60 = looking
                           down, 85 = top shot, negative = looking up from below
  jarak -> jarak_akhir     1.0 = the target exactly fills the frame, 0.5 = a close-up that crops it, 2.5 = small in
                           a wide view of the set (a set you built deserves wide shots)
  lensa        24 = very wide, 35 = wide, 60 = normal, 100 = flat elegant tele, 150 = macro-like
  angkat       -0.5 .. 0.5: aims higher or lower on the target (0 = its centre)
  halus        "dua" = eases in and out; "keluar" = starts fast and settles; "masuk" = accelerates into the cut;
               "lurus" = constant speed
  fokus        0 = everything sharp; 0.5 = soft background; 1 = only the target is sharp
  peralihan    how the picture changes INTO this shot: "potong" cut, "larut" soft dissolve, "sapu" whip pan,
               "kilat" white flash, "gelap" dip to black. The first shot: "potong".
  jalur        [] = the orbit above. Or a FREE CAMERA PATH: 2-8 keyframes {"t": second (inside this shot), "posisi":
               [x, y, z] the camera in meters, "lihat": [x, y, z] the point it looks at, "lensa", "fokus"}; the
               camera glides through them on a smooth curve: crane moves, fly-throughs between set pieces, top-down
               drops, low slides over water, reveals from behind an object. (The orbit fields still need numbers;
               they are ignored.) Keep the camera out of solid set pieces.
  Advice: the film should feel fluid and expensive (slow continuous moves, shots of 1.8 s or more, "larut"
  between calm shots, fast accents rare). The product's name is easiest to read within 40 degrees of its front and
  not closer than jarak 0.75. The final shot usually shows the whole product upright, sharp and readable.

MOVES: `gerak` = what the players do (the product and, in an arrangement, its ingredients).
  jatuh     drops in from above and lands with a small bounce (touches down at 70 % of its window; 1.0-1.6 s);
            `tinggi` = drop height in arrangement sizes (0 = default)
  terbang   flies in spinning and settles (0.8-1.4 s); `dari` = kiri, kanan, depan, belakang, atas or otomatis
  muncul    pops up out of nothing with a little overshoot (0.4-0.7 s)
     -> these three are ENTRANCES: a player is invisible until its first entrance starts.
  putar     turns `derajat` degrees around its vertical axis
  ayun      turns `derajat` to one side, then the other, and back to the front (20-35 degrees, 1.5-3 s)
  melayang  rises, floats and sways gently, then settles back at `selesai` (2-5 s); `tinggi` in arrangement sizes
  pecah     exploded view: the players drift apart from the product and come back together (2.2-4 s)
  denyut    one quick beat: swells and returns (0.3-0.5 s)
  hilang    shrinks away and stays gone (never the product)
  jalur     a FREE PATH: `kunci` = 2-30 keyframes {"t": second, "geser": [dx, dy, dz] meters from its resting place,
            "putar": [deg x, deg y, deg z], "skala": one number (1 = real size)}; it glides through them smoothly
            (slide in along a curve, rise out of the water, tumble and land, roll, follow a set piece, hover and
            turn). Its shape never changes: skala is one positive number.
  `bagian` = a player id, "produk", "bahan" (every player except the product) or "semua"; several players start a
  tenth of a second apart. Fields a move does not use: 0, "otomatis" and [] (`kunci` is only for jalur).

EFFECTS: `efek` = light accents with a reason (0 to 8). `bagian` = the player (or "produk", "semua").
  kilau     a narrow light sweeps across the target again and again: its real surface glints, small stars twinkle
  sinar     a slowly turning burst of rays behind the target
  sorot     a stage spotlight from above: a pool of light around the target (use it with redup)
  redup     the whole set dims to `kuat` (0.06 almost dark .. 0.4 dusk) from mulai to selesai, then comes back up;
            starting at second 0 it is a reveal
  konfeti   a burst of confetti above the target at `mulai`
  kerlip    glittering dust floating up around the target
  cincin    at `mulai` a ring of light spreads over the ground at the target's base
  gelembung a cluster of clear water bubbles gathers around the target, wobbles, drifts apart and pops (2.5-4 s)
  `warna` = hex colour, "" = default; `kuat` = strength, 0 = default (redup: how dark). Light effects fade in and out
  over almost a second: give them 2.5 s or more. Anything else you imagine (sparks, petals falling, a light sweep, a
  glowing ring) you can build and animate in the set program.

LOOK AND FRAME
  latar          hex colour of the default backdrop (the colour family of the set; P.latar overrides it)
  buka / tutup   how the video opens and closes: "langsung", "gelap" (from / to black) or "putih"
  ringkasan      3 to 6 short sentences in INDONESIAN telling the client what the set looks like and what happens.

Times are seconds from the start; nothing may start after the end of the video."""

TINJAU_SYSTEM = """You are the director of a product film, checking quick test frames of your own set before the
long final render. The test frames are rendered fast at half resolution and lower quality (a little soft and grainy):
judge the DESIGN, not the noise: is it as realistic as a real commercial photograph, does it do what the client
asked, is the product clearly visible and well lit, is the composition clean (nothing awkwardly cut, floating or
intersecting), are the colours harmonious, is anything missing, broken, too dark, too bright or ugly?
If it is good, answer baik = true and panggung = "". Otherwise answer baik = false, list the problems in INDONESIAN
(masalah) and return the COMPLETE improved set program in `panggung` (same toolkit and rules as before). The camera,
the moves and the effects stay as they are; change only the set program."""

PERBAIKI_SYSTEM = """You wrote a set program for a product film (toolkit `P` and `K`, rules as before). Running it
failed with the errors below. Return the COMPLETE corrected program in `panggung`, keeping the design."""


def _teks_pemain(pemain: dict, produk: str) -> str:
    baris = []
    for p in pemain.get("pemain") or []:
        c, u = p["tengah"], p["ukuran"]
        sisi = "left" if c[0] < -0.02 * pemain["U"] else "right" if c[0] > 0.02 * pemain["U"] else "centre"
        dalam = "in front of" if c[1] < -0.03 * pemain["U"] else "behind" if c[1] > 0.03 * pemain["U"] else "level with"
        baris.append(f"- \"{p['id']}\"{' (THE PRODUCT)' if p['id'] == produk else ''}: {p.get('nama') or p['id']}; rests at "
                     f"x {c[0]:+.3f}, y {c[1]:+.3f} ({sisi}, {dalam} the middle), base at z {p['alas']:.3f}; "
                     f"{u[0]:.3f} wide, {u[1]:.3f} deep, {u[2]:.3f} tall" + (f"; {p['salinan']} copies" if p.get("salinan", 1) > 1 else ""))
    return "\n".join(baris)


def ringkas_pemain(pemain: dict, nama: dict | None = None) -> dict:
    """pemain.json mesin -> satu baris per ID aset (salinan digabung): {"U", "ukuran", "pemain": [...]}."""
    per: dict[str, dict] = {}
    for p in pemain.get("pemain") or []:
        r = per.setdefault(p["id"], {"id": p["id"], "lo": list(p["lo"]), "hi": list(p["hi"]), "salinan": 0})
        r["salinan"] += 1
        r["lo"] = [min(a, b) for a, b in zip(r["lo"], p["lo"])]
        r["hi"] = [max(a, b) for a, b in zip(r["hi"], p["hi"])]
    out = []
    for r in per.values():
        out.append({"id": r["id"], "nama": (nama or {}).get(r["id"]) or r["id"].replace("_", " "), "salinan": r["salinan"],
                    "tengah": [(a + b) / 2 for a, b in zip(r["lo"], r["hi"])], "alas": r["lo"][2],
                    "ukuran": [b - a for a, b in zip(r["lo"], r["hi"])]})
    lo, hi = pemain.get("lo") or [0, 0, 0], pemain.get("hi") or [0.2, 0.2, 0.2]
    return {"U": max(0.02, max(b - a for a, b in zip(lo, hi))), "ukuran": [b - a for a, b in zip(lo, hi)], "pemain": out}


def ukur_pemain(spec: dict, out_dir: Path, log=print) -> dict:
    """Mesin menyusun adegannya (tanpa merender) dan mencatat benda apa saja yang bisa digerakkan sendiri-sendiri."""
    import json
    scene = adegan_promosi(spec, {}, "tegak", "cepat", 2.0)
    (out_dir / "pemain.json").unlink(missing_ok=True)
    B.render(scene, out_dir, audit=True, log=log)
    try:
        return json.loads((out_dir / "pemain.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise RuntimeError("Mesin tidak bisa membaca susunan aset ini.") from e


def _f(v, lo, hi, bawaan):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return bawaan
    if v != v:
        return bawaan
    return round(min(hi, max(lo, v)), 3)


def _tiga(v, lo, hi):
    v = list(v) if isinstance(v, (list, tuple)) else []
    return [_f(x, lo, hi, 0.0) for x in (v + [0.0, 0.0, 0.0])[:3]]


def rapikan_koreo(ans: dict, ids: list[str], produk: str, durasi: float, latar: str, keliling: bool = True,
                  panggung: str = "polos") -> dict:
    """Jawaban Claude -> koreografi yang pasti bisa dijalankan mesin. Hanya angka yang mustahil yang dibatasi
    (di luar video, bukan angka); rancangan kamera, gerak dan panggungnya dibiarkan seperti yang ditulis Claude.
    Produknya tidak pernah dihilangkan, dicerminkan atau diubah bentuknya. `keliling` dan `panggung` hanya dipakai
    koreografi lama (sebelum 2.32: tanpa kode panggung)."""
    dur = float(durasi)
    kenal = set(ids) | set(SASARAN_UMUM)
    kode = str(ans.get("panggung") or "").strip()
    lama = not kode         # koreografi tanpa kode panggung: aturan 2.28-2.31 tetap berlaku persis

    def sasaran(v, bawaan):
        v = str(v or "")
        return v if v in kenal else bawaan

    kamera = []
    for sh in ans.get("kamera") or []:
        if not isinstance(sh, dict):
            continue
        if lama:
            batas = 720 if keliling else 80       # produk bermuka satu: kamera tidak pernah ke belakangnya
            a, e, j = _f(sh.get("sudut"), -batas, batas, 0.0), _f(sh.get("naik"), -4, 85, 14.0), _f(sh.get("jarak"), 0.3, 3.5, 1.0)
            target = sasaran(sh.get("target"), "semua")
            dekat = 0.75 if target in ("produk", produk) else 0.3      # nama produk tidak pernah terpotong
            j = max(j, dekat)
            jauh, lensa = 3.5, (28, 120)
        else:
            batas = 720
            a, e, j = _f(sh.get("sudut"), -720, 720, 0.0), _f(sh.get("naik"), -89, 89, 14.0), _f(sh.get("jarak"), 0.05, 30, 1.0)
            target = sasaran(sh.get("target"), "semua")
            dekat, jauh, lensa = 0.05, 30.0, (8, 400)
        rec = {
            "mulai": _f(sh.get("mulai"), 0, max(0.0, dur - (0.4 if lama else 0.25)), 0.0),
            "target": "semua" if target == "bahan" else target,
            "sudut": a, "sudut_akhir": _f(sh.get("sudut_akhir"), -batas, batas, a),
            "naik": e, "naik_akhir": _f(sh.get("naik_akhir"), -4 if lama else -89, 85 if lama else 89, e),
            "jarak": j, "jarak_akhir": _f(sh.get("jarak_akhir"), dekat, jauh, j),
            "lensa": _f(sh.get("lensa"), lensa[0], lensa[1], 60.0), "angkat": _f(sh.get("angkat"), -0.5 if lama else -2, 0.5 if lama else 2, 0.0),
            "halus": sh.get("halus") if sh.get("halus") in HALUS else "dua", "fokus": _f(sh.get("fokus"), 0, 1, 0.0),
            "peralihan": sh.get("peralihan") if sh.get("peralihan") in PERALIHAN else "potong"}
        if not lama:
            jalur = []
            for k in sh.get("jalur") or []:
                if isinstance(k, dict) and isinstance(k.get("posisi"), list) and isinstance(k.get("lihat"), list):
                    jalur.append({"t": _f(k.get("t"), 0, dur, 0.0), "posisi": _tiga(k["posisi"], -500, 500),
                                  "lihat": _tiga(k["lihat"], -500, 500), "lensa": _f(k.get("lensa"), 8, 400, rec["lensa"]),
                                  "fokus": _f(k.get("fokus"), 0, 1, rec["fokus"])})
            if jalur:
                rec["jalur"] = sorted(jalur, key=lambda q: q["t"])[:60]
        kamera.append(rec)
    kamera.sort(key=lambda q: q["mulai"])
    rapat = []
    for sh in kamera:                      # bidikan yang terlalu singkat dilebur ke bidikan sebelumnya
        if rapat and sh["mulai"] - rapat[-1]["mulai"] < (0.4 if lama else 0.25):
            continue
        rapat.append(sh)
    kamera = rapat[:10 if lama else 40]
    if not kamera:
        kamera = [{"mulai": 0.0, "target": "semua", "sudut": -28.0, "sudut_akhir": 22.0, "naik": 14.0, "naik_akhir": 14.0,
                   "jarak": 0.9, "jarak_akhir": 0.8, "lensa": 60.0, "angkat": 0.0, "halus": "lurus", "fokus": 0.0,
                   "peralihan": "potong"}]
    kamera[0]["mulai"], kamera[0]["peralihan"] = 0.0, "potong"
    sekali = set()
    for i, sh in enumerate(kamera[1:], 1):
        if lama and sh["peralihan"] in ("sapu", "kilat"):   # 2.29-2.31: sapuan dan kilat masing-masing sekali saja
            if sh["peralihan"] in sekali:
                sh["peralihan"] = "larut"
            sekali.add(sh["peralihan"])
        lama_ = (kamera[i + 1]["mulai"] if i + 1 < len(kamera) else dur) - sh["mulai"]
        if sh["peralihan"] == "larut" and lama_ < 1.0:
            sh["peralihan"] = "potong"         # bidikan sesingkat itu habis oleh larutannya
    if lama and kamera[-1]["target"] in ("produk", produk):      # bidikan penutup: produknya utuh di dalam gambar
        kamera[-1]["jarak_akhir"] = max(kamera[-1]["jarak_akhir"], 1.1)
    gerak = []
    for g in ans.get("gerak") or []:
        if not isinstance(g, dict) or g.get("jenis") not in GERAK:
            continue
        jenis, bagian = g["jenis"], sasaran(g.get("bagian"), "semua")
        if jenis == "hilang" and bagian in ("produk", "semua", produk):
            continue                       # produknya tidak pernah dihilangkan
        if jenis == "jalur" and lama:
            continue
        s = _f(g.get("mulai"), 0, max(0.0, dur - 0.3), 0.0)
        e = _f(g.get("selesai"), s + 0.2, dur, min(dur, s + 1.2))
        if jenis == "pecah" and e - s < 1.2:
            e = min(dur, s + 2.4)
        if e - s < 0.2 and jenis != "jalur":
            continue
        if lama and jenis == "putar" and not keliling and bagian in ("produk", "semua", produk):
            jenis = "ayun"                 # belakang produknya polos: tidak diputar penuh, hanya menoleh kiri-kanan
            g = dict(g, derajat=28)
        rec = {"bagian": bagian, "jenis": jenis, "mulai": s, "selesai": e}
        if jenis == "jalur":
            kunci = []
            for k in g.get("kunci") or []:
                if isinstance(k, dict):
                    kunci.append({"t": _f(k.get("t"), 0, dur, 0.0), "geser": _tiga(k.get("geser"), -50, 50),
                                  "putar": _tiga(k.get("putar"), -7200, 7200),
                                  "skala": _f(k.get("skala"), 0.001, 20, 1.0) or 1.0})   # satu angka, selalu positif
            if not kunci:
                continue
            rec["kunci"] = sorted(kunci, key=lambda q: q["t"])[:120]
            rec["mulai"], rec["selesai"] = rec["kunci"][0]["t"], rec["kunci"][-1]["t"]
        if jenis == "ayun":
            rec["derajat"] = _f(g.get("derajat"), -60 if lama else -180, 60 if lama else 180, 26.0) or 26.0
        if jenis == "terbang":
            rec["dari"] = g.get("dari") if g.get("dari") in DARI else "otomatis"
        if jenis in ("putar", "terbang") and _f(g.get("derajat"), -1440, 1440, 0.0):
            rec["derajat"] = _f(g.get("derajat"), -1440, 1440, 360.0)
            if lama and jenis == "putar" and bagian in ("produk", "semua", produk):   # produk: putaran penuh
                rec["derajat"] = 360.0 * max(1, round(abs(rec["derajat"]) / 360.0)) * (1 if rec["derajat"] > 0 else -1)
        if jenis in ("jatuh", "melayang") and _f(g.get("tinggi"), 0, 4, 0.0) > 0:
            rec["tinggi"] = _f(g.get("tinggi"), 0.05, 4.0 if jenis == "jatuh" else (0.6 if lama else 1.5), 0.2)
        gerak.append(rec)
    gerak = sorted(gerak, key=lambda q: q["mulai"])[:24 if lama else 80]
    efek = []
    for e_ in ans.get("efek") or []:
        if not isinstance(e_, dict) or e_.get("jenis") not in EFEK:
            continue
        if lama and panggung == "air" and e_["jenis"] in TANPA_DI_AIR:
            continue
        s = _f(e_.get("mulai"), 0, max(0.0, dur - 0.2), 0.0)
        rec = {"jenis": e_["jenis"], "bagian": sasaran(e_.get("bagian"), "produk"), "mulai": s,
               "selesai": _f(e_.get("selesai"), s + 0.2, dur, min(dur, s + 2.5))}
        kurang = EFEK_MINIMAL.get(rec["jenis"], 0.0) - (rec["selesai"] - rec["mulai"])
        if kurang > 0:                         # cukup lama untuk menyala dan padam dengan pelan
            rec["selesai"] = min(dur, rec["selesai"] + kurang)
            rec["mulai"] = max(0.0, min(rec["mulai"], rec["selesai"] - EFEK_MINIMAL[rec["jenis"]]))
        if HEX_RE.fullmatch(str(e_.get("warna") or "")):
            rec["warna"] = e_["warna"]
        k = _f(e_.get("kuat"), 0, 4, 0.0)
        if k > 0:
            rec["kuat"] = min(0.9, max(0.03, k)) if rec["jenis"] == "redup" else min(3.0, max(0.2, k))
        efek.append(rec)
    efek = sorted(efek, key=lambda q: q["mulai"])[:8 if lama else 20]
    ringkasan = [str(x).strip()[:240] for x in (ans.get("ringkasan") or []) if str(x).strip()][:6]
    out = {"produk": produk, "latar": ans.get("latar") if HEX_RE.fullmatch(str(ans.get("latar") or "")) else latar,
           "lantai_kilap": _f(ans.get("lantai_kilap"), 0, 0.8, 0.3),
           "buka": ans.get("buka") if ans.get("buka") in BUKA else "langsung",
           "tutup": ans.get("tutup") if ans.get("tutup") in BUKA else "langsung",
           "kamera": kamera, "gerak": gerak, "efek": efek, "ringkasan": ringkasan}
    if kode:
        out["panggung_kode"] = kode
    elif panggung == "air":
        out["panggung"] = "air"
    return out


def _daftar_hiasan(hiasan) -> str:
    baris = [f"- {i}: {n} (about {w:.2f} m wide, {h:.2f} m tall)" for i, n, w, h in (hiasan or [])][:220]
    return "\n".join(baris) if baris else "(none)"


def rancang_koreo(spec: dict, pemain: dict, produk: str, durasi: float, bentuk: str, catatan: str = "",
                  gambar: list | None = None, keliling: bool = False, panggung: str = "bebas", hiasan=None,
                  log=print) -> dict:
    """Claude menulis koreografi + KODE PANGGUNG video produk untuk aset `spec` (panggung, lampu, warna, kamera, gerak,
    efek semuanya dari permintaan pengguna). pemain = hasil ringkas_pemain(); keliling = produknya punya gambar di
    semua sisi; hiasan = [(id, nama, lebar, tinggi)] aset pustaka yang boleh dipakai sebagai hiasan panggung.
    panggung = "bebas" (2.32) atau "polos"/"air" (cara lama, tanpa kode panggung; hanya untuk uji perbandingan)."""
    from agents import script_agent
    w, h = BENTUK.get(bentuk, BENTUK["tegak"])[1]
    u = pemain["ukuran"]
    ask = (f"THE ASSET: {spec.get('nama') or spec['id']}. {str(spec.get('deskripsi') or '')[:900]}\n"
           f"The whole arrangement is {u[0]:.3f} m wide, {u[1]:.3f} m deep and {u[2]:.3f} m tall. Its own photo "
           f"backdrop colour is {spec.get('latar') or '#e6e1f0'}.\n\nPLAYERS (the objects you can move):\n"
           f"{_teks_pemain(pemain, produk)}\n\n"
           f"THE VIDEO: {durasi:g} seconds, {w} x {h} px "
           f"({'tall 9:16' if h > w else 'wide 16:9' if w > h else 'square 1:1'}), no narration, no text.\n")
    if len(pemain["pemain"]) <= 1:
        ask += ("This asset is ONE object: there is nothing to explode or fly in separately (moves act on the whole "
                "object; the set program can add anything else).\n")
    if not keliling:
        ask += ("Only the product's FRONT is printed; its back and sides are plain card. Keep its front toward the "
                "camera (orbit mostly on the front half, |sudut| under 60) and do not spin it all the way round: its "
                "plain back would show. To show it off, use `ayun` or a small `jalur` turn.\n")
    else:
        ask += "The product is printed on all sides the client photographed: orbiting all the way around it is welcome.\n"
    if panggung == "bebas":
        ask += f"\nLIBRARY OBJECTS for P.pakai (id: name, real size):\n{_daftar_hiasan(hiasan)}\n"
    if (catatan or "").strip():
        ask += (f"\nTHE CLIENT'S WISHES (the set, mood, camera and look they want; follow them, they outrank your own "
                f"ideas):\n{catatan.strip()[:CATATAN_MAKS]}\n")
    else:
        ask += "\nThe client gave no wishes: design the set, the light and the look yourself.\n"
    if gambar:
        ask += "\nThe attached image is a studio photo of the asset as it rests (seen from the front).\n"
    if panggung == "bebas":
        ask += "\nWrite the set program (`panggung`) and the choreography."
        sistem = KOREO_SYSTEM.replace("__SET__", SET_TEKS.replace("__K__", _k_teks()).replace("__BAHAN__", _bahan_teks()))
    else:                                  # cara lama (dipakai uji perbandingan): tanpa kode panggung
        ask += "\nWrite the choreography (leave `panggung` empty)."
        sistem = KOREO_SYSTEM.replace("__SET__", "THE SET is the engine's own studio: leave `panggung` empty.")
    ans = script_agent.ask(ask, KOREO_SCHEMA, sistem, images=list(gambar or []) or None, timeout=1500)
    koreo = rapikan_koreo(ans, [p["id"] for p in pemain["pemain"]], produk, durasi, spec.get("latar") or "#e6e1f0",
                          keliling=keliling, panggung="polos" if panggung == "bebas" else panggung)
    if koreo.get("panggung_kode"):
        koreo["panggung_kode"] = perbaiki_aturan(koreo["panggung_kode"], sistem, log=log)
    return koreo


def _jawab_kode(teks: str, sistem: str, gambar=None) -> dict:
    from agents import script_agent
    return script_agent.ask(teks, _obj({"panggung": STR}) if gambar is None else
                            _obj({"baik": {"type": "boolean"}, "masalah": {"type": "array", "items": STR}, "panggung": STR}),
                            sistem, images=list(gambar or []) or None, timeout=1500)


def perbaiki_aturan(kode: str, sistem: str, log=print) -> str:
    """Kode panggung yang melanggar aturan kotak pasir (import, nama berawalan _, ...) dikirim balik ke Claude."""
    import sys as _sys
    if str(B.STUDIO3D) not in _sys.path:
        _sys.path.insert(0, str(B.STUDIO3D))
    import kode_aman
    for _ in range(PERCOBAAN_PERBAIKI):
        bad = kode_aman.periksa(kode)
        if not bad:
            return kode
        log(f"Kode panggung melanggar aturan ({'; '.join(bad[:3])}); Claude memperbaikinya ...")
        baru = str(_jawab_kode(f"THE PROGRAM:\n{kode}\n\nTHE ERRORS:\n" + "\n".join(bad),
                               sistem + "\n\n" + PERBAIKI_SYSTEM).get("panggung") or "").strip()
        if baru:
            kode = baru
    return kode


def galat_panggung(spec: dict, koreo: dict, out_dir: Path, bentuk: str = "tegak", durasi: float = 12.0) -> list[str]:
    """Mesin menyusun adegan (tanpa merender) dan melaporkan kesalahan kode panggungnya ([] = berjalan bersih)."""
    lines: list[str] = []
    scene = adegan_promosi(spec, koreo, bentuk, "cepat", durasi)
    try:
        B.render(scene, out_dir, audit=True, log=lines.append)
    except RuntimeError as e:
        return [f"the engine stopped: {str(e)[-800:]}"]
    return [ln.split("PANGGUNG_GALAT", 1)[1].strip() for ln in lines if "PANGGUNG_GALAT" in ln][:12]


def perbaiki_panggung(kode: str, galat: list[str], spec: dict, koreo: dict, catatan: str = "") -> str:
    """Kode panggung yang gagal dijalankan mesin -> versi yang diperbaiki Claude (rancangannya tetap)."""
    sistem = KOREO_SYSTEM.replace("__SET__", SET_TEKS.replace("__K__", _k_teks()).replace("__BAHAN__", _bahan_teks()))
    teks = (f"THE PROGRAM:\n{kode}\n\nTHE ERRORS (line numbers refer to the program):\n" + "\n".join(galat) +
            (f"\n\nTHE CLIENT'S WISHES:\n{catatan.strip()[:CATATAN_MAKS]}" if (catatan or "").strip() else ""))
    baru = str(_jawab_kode(teks, sistem + "\n\n" + PERBAIKI_SYSTEM).get("panggung") or "").strip()
    return perbaiki_aturan(baru, sistem) if baru else kode


def tinjau_panggung(kode: str, gambar: list, koreo: dict, catatan: str = "") -> dict:
    """Claude melihat beberapa gambar uji panggungnya sendiri dan memperbaiki kode panggungnya kalau perlu.
    -> {"baik": bool, "masalah": [...], "panggung": kode baru atau ""}"""
    sistem = KOREO_SYSTEM.replace("__SET__", SET_TEKS.replace("__K__", _k_teks()).replace("__BAHAN__", _bahan_teks()))
    teks = (f"YOUR SET PROGRAM:\n{kode}\n\nWHAT HAPPENS IN THE FILM:\n" + "\n".join(koreo.get("ringkasan") or []) +
            (f"\n\nTHE CLIENT'S WISHES:\n{catatan.strip()[:CATATAN_MAKS]}" if (catatan or "").strip() else
             "\n\nThe client gave no wishes.") +
            f"\n\nThe {len(gambar)} attached images are test frames from different moments of the film, in order.")
    ans = _jawab_kode(teks, sistem + "\n\n" + TINJAU_SYSTEM, gambar=gambar)
    baru = str(ans.get("panggung") or "").strip()
    if baru and not ans.get("baik"):
        baru = perbaiki_aturan(baru, sistem)
    return {"baik": bool(ans.get("baik")) or not baru, "masalah": [str(m)[:300] for m in ans.get("masalah") or []][:8],
            "panggung": baru if not ans.get("baik") else ""}
