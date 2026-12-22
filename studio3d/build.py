"""Pembangun adegan 3D Studio Video AI — dijalankan DI DALAM Blender, bukan di Python aplikasi.

    blender -b --factory-startup --python-exit-code 1 -P studio3d/build.py -- <scene.json> <folder_keluar>
            [--preview] [--stills 1,40,90]   (--stills = hanya render frame tertentu)

Semua isi adegan berasal dari DATA (tanpa gambar AI):
  - studio3d/characters/<id>.json : desain tokoh (bentuk & warna, lihat catalog.py)
  - scene.json                    : naskah sutradara (lokasi, properti, tokoh + aksi, kamera)

Menambah tokoh  = menambah file JSON di characters/ (atau minta Claude: agents/blender_agent.design_character).
Menambah benda  = tambah fungsi p_<jenis> + daftarkan di PROPS (dan catalog.PROPERTI).
Menambah aksi   = tambah di _gesture() (dan catalog.AKSI).
Hasil: <folder_keluar>/frames/f_0001.png ... (dirangkai jadi MP4 oleh agents/blender_agent.py).
"""
import json
import math
import os
import random
import re
import sys
import time
from pathlib import Path

import bmesh
import bpy
from mathutils import Euler, Matrix, Quaternion, Vector

KODE = Path(__file__).resolve().parent
# data (tokoh, benda, manusia) boleh berada di folder lain daripada kodenya (dipakai saat menguji salinan mesin)
HERE = Path(os.environ.get("STUDIO3D_DATA") or KODE)
CHAR_DIR = HERE / "characters"
sys.path.insert(0, str(HERE))
if KODE != HERE:
    sys.path.insert(0, str(KODE))
import gerak as G   # noqa: E402  gerak tokoh yang halus: pijakan kaki, peredam pegas (Python murni)
import kode_aman    # noqa: E402  pemeriksa & pembatas kode perancang benda generasi 2
import pahat        # noqa: E402  kotak alat pemahat benda generasi 2 (bentuk organik, gradasi warna)
try:    # pilihan: tokoh manusia realistis (butuh data di studio3d/manusia, lihat siapkan_manusia.py)
    import orang as O
    HUMAN_OK = O.H.available()
except Exception as _e:   # numpy/berkas rusak: tetap jalan dengan tokoh kartun
    print(f"WARNING modul tokoh manusia tidak bisa dimuat: {_e!r}", flush=True)
    O, HUMAN_OK = None, False

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
if len(argv) < 2:
    raise SystemExit("pakai: blender -b -P build.py -- <scene.json> <folder_keluar> [--preview]")
SCENE_PATH, OUT = Path(argv[0]), Path(argv[1])
PREVIEW = "--preview" in argv
STILLS = [int(x) for x in argv[argv.index("--stills") + 1].split(",")] if "--stills" in argv else []
AUDIT_ONLY = "--audit" in argv   # hanya susun adegan + tulis laporan.json, tanpa merender
SPEC = json.loads(SCENE_PATH.read_text(encoding="utf-8"))
# gaya tokoh: "kartun" (bawaan: orang kartun seperti sebelumnya) atau "realistis" (manusia MakeHuman); benda & latar
# selalu realistis
HUMAN = HUMAN_OK and (SPEC.get("gaya_tokoh") or os.environ.get("STUDIO3D_TOKOH") or "kartun") == "realistis"
# gaya gambar: "" (bawaan: benda & latar realistis) atau "datar" (warna rata seperti animasi vektor 2D: tanpa
# tekstur, tanpa garis tepi, bayangan tipis dua tingkat)
DATAR = (SPEC.get("gaya") or os.environ.get("STUDIO3D_GAYA") or "") == "datar"
# gambar milik pengguna (foto produk, logo, tangkapan layar): id -> {"berkas", "w", "h", "alpha"}; dipakai sebagai
# `jenis` benda dan tampil APA ADANYA di papan yang selalu menghadap kamera (lihat p_gambar)
GAMBAR = SPEC.get("gambar") or {}
# aset Blender milik pengguna (.blend buatan sendiri: produk, tokoh/maskot, benda): id -> {"berkas", "objek", "kotak",
# "tinggi", "fps", "animasi", "diam", "jalan", "peran"}; dipakai sebagai `jenis` benda dan tampil APA ADANYA (lihat p_aset)
ASET = SPEC.get("aset") or {}
# gerak tokoh: bawaan = gerak halus (pijakan kaki terkunci, peredam pegas); "lama" = cara sebelumnya (pembanding)
GERAK_LAMA = (SPEC.get("gerak") or os.environ.get("STUDIO3D_GERAK") or "") == "lama"
# gaya gambar tambahan: setelan tiap gaya. Gaya "" (realistis, bawaan) dan "datar" TIDAK ada di sini: jalurnya tidak
# berubah sedikit pun. Tokohnya tetap rancangan kartun yang sama di semua gaya; hanya cara mewarnainya yang berbeda.
#   bahan : "cel"  = warna rata bertingkat (memancar sendiri seperti gaya datar), ragamnya di `ragam`
#           "liat" = bahan nyata tanpa tekstur (tanah liat / plastik doff)
#           "pbr"  = bahan realistis apa adanya (yang berbeda hanya kamera & pascaolah)
#   sat, val, angkat : pengubah palet (kejenuhan x, kecerahan x, diangkat ke arah putih 0..1)
#   garis_tokoh : tebal garis tepi tokoh (inverted hull) terhadap tebal biasa; 0 = tanpa garis
#   garis : garis tepi SEMUA benda lewat kompositor: px = tebal pada gambar setinggi/selebar 720, kuat = kepekatan
#   tajuk : tajuk pohon & semak berupa gumpalan polos | awan : awan bertepi tegas
#   sun_k, amb_k, energi_k : kelembutan bayangan matahari, cahaya langit, kuat matahari (pengali)
#   lapis : bayangan tipis di tepi tiap bentuk, seperti tumpukan guntingan kertas (kompositor)
#   iso : kamera sejajar (tanpa perspektif) dari atas-samping; lebar = pengali lebar gambar | fokus : pengali bukaan lensa (< 1 = latar lebih kabur)
#   pasca : pascaolah kompositor ("garis", "kertas", "cat_air", "film")
GAYA = str(SPEC.get("gaya") or os.environ.get("STUDIO3D_GAYA") or "")
GAYA_ATUR = {
    "clay": dict(bahan="liat", sat=1.08, val=0.94, angkat=0.08, kasar=0.72, timbul=0.16, kilau=0.3,
                 garis_tokoh=0.0, tajuk=True, awan=True, sun_k=3.0, amb_k=1.0, energi_k=0.95),
    "isometrik": dict(bahan="liat", sat=1.08, val=1.0, angkat=0.06, kasar=0.5, timbul=0.0, kilau=0.0,
                      garis_tokoh=0.0, tajuk=True, awan=True, sun_k=2.0, amb_k=1.1, iso=True, lebar=1.1),
    "sinematik": dict(bahan="pbr", fokus=0.42, pasca="film"),
    "anime": dict(bahan="cel", ragam="anime", sat=1.2, val=1.04, angkat=0.0, garis_tokoh=1.0, tajuk=True, awan=True,
                  garis=dict(px=1.2, kuat=0.9), pasca="garis"),
    "komik": dict(bahan="cel", ragam="komik", sat=1.4, val=1.06, angkat=0.0, garis_tokoh=1.8, tajuk=True, awan=True,
                  warna_garis="#0b0b0e", garis=dict(px=2.2, kuat=1.0), pasca="garis"),
    "kertas": dict(bahan="cel", ragam="kertas", sat=1.0, val=1.0, angkat=0.04, garis_tokoh=0.0, tajuk=True, awan=True,
                   lapis=True, pasca="kertas"),
    "cat_air": dict(bahan="cel", ragam="cat_air", sat=0.96, val=1.0, angkat=0.1, garis_tokoh=0.7, tajuk=True,
                    warna_garis="#5a4638", garis=dict(px=1.0, kuat=0.55), pasca="cat_air"),
}
GY = GAYA_ATUR.get(GAYA)    # None = gaya lama (realistis / datar)
HALUS = [False]             # True selama benda berhelai tipis (ilalang, pelepah, jarum pinus) dibangun: tanpa garis tepi
_NO_BAHAN = [0]


def _aov(nt, tokoh=False):
    """Gaya bergaris tepi: tiap bahan menulis warna pengenal ke AOV "gid" (kompositor menarik garis di perbatasan
    warna itu) dan izin garis ke AOV "gok". Benda: pengenal acak per objek + per bahan. Tokoh: satu nilai tetap
    (garis tepi tokoh sudah dibuat dengan inverted hull). Gaya tanpa garis: tidak menambah apa pun."""
    if not (GY and (GY.get("garis") or GY.get("lapis"))):
        return
    N, Lk = nt.nodes, nt.links.new
    gid = N.new("ShaderNodeOutputAOV")
    gid.aov_name = "gid"
    gok = N.new("ShaderNodeOutputAOV")
    gok.aov_name = "gok"
    gok.inputs["Value"].default_value = 0.0 if HALUS[0] else 1.0
    if tokoh:
        gid.inputs["Color"].default_value = (0.5, 0.5, 0.5, 1.0)
        return
    _NO_BAHAN[0] += 1
    k = _NO_BAHAN[0]
    oi = N.new("ShaderNodeObjectInfo")
    cc = N.new("ShaderNodeCombineColor")
    Lk(oi.outputs["Random"], cc.inputs[0])
    cc.inputs[1].default_value = (k * 0.6180339) % 1.0
    cc.inputs[2].default_value = (k * 0.3819660 + 0.17) % 1.0
    Lk(cc.outputs[0], gid.inputs["Color"])


def info(msg):
    print(f"INFO {msg}", flush=True)


def warn(msg):
    print(f"WARNING {msg}", flush=True)


# ------------------------------------------------------------------ util
def lin(hex_):
    """'#rrggbb' (sRGB) -> RGBA linear (warna di node Blender selalu linear)."""
    h = str(hex_).lstrip("#")
    try:
        c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    except ValueError:
        c = [0.5, 0.5, 0.5]
    c = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return (c[0], c[1], c[2], 1.0)


def lum(rgba):
    return 0.2126 * rgba[0] + 0.7152 * rgba[1] + 0.0722 * rgba[2]


def smooth(u):
    u = max(0.0, min(1.0, u))
    return u * u * (3 - 2 * u)


def lerp(a, b, u):
    return a + (b - a) * u


def wrap(a):
    return (a + math.pi) % (2 * math.pi) - math.pi


def window(t, a, b, ramp=0.25):
    """Amplop 0..1 di dalam [a, b] dengan naik/turun halus."""
    if t <= a or t >= b:
        return 0.0
    r = max(1e-3, min(ramp, (b - a) / 2))
    return smooth((t - a) / r) * smooth((b - t) / r)


def v2(p):
    return Vector((float(p[0]), float(p[1])))


# ------------------------------------------------------------------ cahaya & suasana
WAKTU = {
    "senja": dict(elev=14, azim=235, sun="#ffb478", energy=3.9, top="#31457c", mid="#b07a86", horizon="#f6b784",
                  glow="#ffd2a0", glow_dir=(0.3, 1.0, 0.06), ambient="#8d86ad", amb=0.75, sky=1.0,
                  lit="#fff3e3", midt="#ead7cc", shadow="#8b7299", line="#2b1e27"),
    "pagi": dict(elev=26, azim=240, sun="#fff0da", energy=4.2, top="#4f86cf", mid="#9fc2ea", horizon="#f3e3cc",
                 glow="#fff4de", glow_dir=(0.3, 1.0, 0.12), ambient="#a9bfdf", amb=0.85, sky=1.15,
                 lit="#ffffff", midt="#e6e8ef", shadow="#8e97b9", line="#232838"),
    "siang": dict(elev=52, azim=230, sun="#fffaf0", energy=4.6, top="#2f6fd0", mid="#7fb1ea", horizon="#d3e8fb",
                  glow=None, glow_dir=(0, 1, 0.5), ambient="#b4c9ea", amb=0.9, sky=1.2,
                  lit="#ffffff", midt="#e8edf5", shadow="#93a0c2", line="#1f2433"),
    "malam": dict(elev=40, azim=220, sun="#a9bcff", energy=1.5, top="#050918", mid="#111938", horizon="#27325f",
                  glow="#c9d5ff", glow_dir=(-0.4, 1.0, 0.35), ambient="#34437c", amb=0.9, sky=1.0,
                  lit="#cdd7ff", midt="#8f9cd2", shadow="#4c5389", line="#0b0d18"),
    "mendung": dict(elev=42, azim=230, sun="#eceef2", energy=1.7, top="#77818e", mid="#a3abb6", horizon="#cdd1d6",
                    glow=None, glow_dir=(0, 1, 0.5), ambient="#b3bac4", amb=1.25, sky=1.1,
                    lit="#f3f4f6", midt="#dadde2", shadow="#a3a8b6", line="#2a2d33"),
}
TANAH = {
    "retak": dict(base="#c39a67", var="#a98152", crack="#4d3524", cracks=True, scale=1.35),
    "tanah": dict(base="#96724e", var="#7b5b3d", fine=12.0),
    "rumput": dict(base="#5f8f3f", var="#476f2f", fine=26.0),
    "pasir": dict(base="#dcc391", var="#c9ac76", fine=40.0),
    "batu": dict(base="#908a83", var="#746f69", crack="#514c47", cracks=True, scale=1.4),
    "salju": dict(base="#eef2f8", var="#d5deeb", rough=0.7),
    "laut": dict(base="#2a6f97", var="#1c5377", water=True),
    "angkasa": dict(base="#23252f", var="#17181f"),   # luar angkasa: tidak ada tanah (lihat SPACE)
    "studio": dict(base="#e8e4f1", var="#e8e4f1"),    # studio foto: lantai polos menyatu dengan latar (lihat STUDIO)
}
# luar angkasa: tanpa tanah, langit hitam berbintang, cahaya keras dari satu arah, bayangan hampir hitam
SPACE = (SPEC.get("lokasi") or {}).get("tanah") == "angkasa"
# studio foto (halaman Aset, aset realistis): latar polos tak berujung, lampu studio lembut, tanpa langit/cuaca/hiasan.
# lokasi: {"tanah": "studio", "latar": "#rrggbb", "ukuran": perkiraan ukuran benda (m), "terang": pengali lampu}
STUDIO = (SPEC.get("lokasi") or {}).get("tanah") == "studio"
# mesin render: bawaan EEVEE (cepat); "cycles" = pelacak cahaya (pantulan, kaca, cairan dan bayangan yang benar; jauh
# lebih lama) -> dipakai untuk FOTO studio aset realistis
CYCLES = str(SPEC.get("mesin") or "") == "cycles"
# koreografi video produk (halaman Video Produk): hanya di studio, lihat bagian "koreografi video produk studio"
KOREO = SPEC.get("koreo") if (STUDIO and isinstance(SPEC.get("koreo"), dict)) else None
# panggung video produk (2.31): "air" = podium bertingkat yang berdiri di air beriak, bola-bola air bening melayang,
# latar bergradasi sewarna; tanpa kunci ini studio polos seperti sebelumnya
# panggung bebas (2.32): panggungnya dirancang Claude sebagai KODE dari permintaan pengguna (kotak alat `P`)
BEBAS = bool(KOREO) and bool(str(KOREO.get("panggung_kode") or "").strip())
AIR = bool(KOREO) and not BEBAS and str(KOREO.get("panggung") or "") == "air"
PANG = {"lampu": 0, "lantai": [], "tunda": [], "tampilan": {}, "kabut": None, "podium": None}
AIR_S = {}   # ukuran panggung air: "c" pusat podium, "r" jari-jari podium atas, "atas"/"air" tinggi puncak podium/air
ANGKASA =dict(elev=24, azim=205, sun="#fff4e2", energy=5.2, top="#010208", mid="#02030c", horizon="#04061a",
               glow=None, glow_dir=(0, 1, 0.5), ambient="#1c2444", amb=0.5, sky=1.0,
               lit="#ffffff", midt="#c5cbe6", shadow="#2c3260", line="#07080f")
STAR = [None]   # pusat benda "bintang" di set (diisi find_star): planet bawaan diterangi dari sana

# Kualitas render (diukur di PC i5-14400 + Intel UHD 730, adegan uji coba, per frame):
#   cepat ±1,3 dtk | standar ±1,7 dtk | tinggi ±4,3 dtk.  skala = ukuran render terhadap video akhir.
KUALITAS = {
    "cepat": dict(skala=2 / 3, sampel=8, steps=2, shadow=0.5, sun_angle=0.6, ao=False),
    "standar": dict(skala=2 / 3, sampel=8, steps=3, shadow=1.0, sun_angle=1.0, ao=True),
    "tinggi": dict(skala=1.0, sampel=16, steps=6, shadow=1.0, sun_angle=1.2, ao=True),
}
Q = KUALITAS.get(SPEC.get("kualitas")) or KUALITAS["standar"]

L = {}          # preset cahaya aktif
TH = (0.1, 0.4)  # ambang kartun: bayangan -> tengah -> terang
FOG = (10.0, 90.0, 0.8)
COLL = None
MATS = {}


# ------------------------------------------------------------------ bentuk dasar (bmesh)
def bm_sphere(rx, ry=None, rz=None, seg=24, rings=12):
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=seg, v_segments=rings, radius=1.0)
    bmesh.ops.scale(bm, vec=(rx, rx if ry is None else ry, rx if rz is None else rz), verts=bm.verts)
    return bm


def bm_cone(r_bottom, r_top, depth, seg=16):
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=seg,
                          radius1=r_bottom, radius2=r_top, depth=depth)
    return bm


def bm_box(sx, sy, sz):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(sx, sy, sz), verts=bm.verts)
    return bm


def bm_ico(r, sub=1):
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=sub, radius=r)
    return bm


def bm_torus(R, r, a0=0.0, a1=2 * math.pi, seg=24, seg_r=8):
    """Cincin/busur di bidang XZ (menghadap -Y)."""
    bm = bmesh.new()
    closed = abs((a1 - a0) - 2 * math.pi) < 1e-6
    n = seg if closed else seg + 1
    rings = []
    for i in range(n):
        a = a0 + (a1 - a0) * i / seg
        radial = Vector((math.cos(a), 0, math.sin(a)))
        c = radial * R
        rings.append([bm.verts.new(c + radial * (r * math.cos(b)) + Vector((0, r * math.sin(b), 0)))
                      for b in (2 * math.pi * j / seg_r for j in range(seg_r))])
    for i in range(n if closed else n - 1):
        A, B = rings[i], rings[(i + 1) % n]
        for j in range(seg_r):
            bm.faces.new((A[j], A[(j + 1) % seg_r], B[(j + 1) % seg_r], B[j]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    return bm


def bm_extrude(profile, thickness):
    """Siluet 2D [[x, z], ...] (bidang XZ) diberi ketebalan sepanjang Y."""
    pts = [(float(a), float(b)) for a, b in profile]
    if len(pts) >= 2 and pts[0] == pts[-1]:
        pts.pop()
    if len(pts) < 3:
        return bm_box(0.2, thickness, 0.2)
    bm = bmesh.new()
    h = thickness / 2
    front = [bm.verts.new((x, -h, z)) for x, z in pts]
    back = [bm.verts.new((x, h, z)) for x, z in pts]
    n = len(pts)
    try:
        bm.faces.new(front)
        bm.faces.new(list(reversed(back)))
    except ValueError:
        pass
    for i in range(n):
        j = (i + 1) % n
        try:
            bm.faces.new((front[i], back[i], back[j], front[j]))
        except ValueError:
            pass
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    return bm


def bm_lathe(profile, seg=24):
    """Profil [[jari-jari, z], ...] diputar mengelilingi sumbu Z (guci, kubah, menara, lonceng)."""
    pts = [(max(0.0, float(r)), float(z)) for r, z in profile]
    if len(pts) < 2:
        return bm_sphere(0.2)
    bm = bmesh.new()
    rings = []
    for r, z in pts:
        if r < 1e-4:
            rings.append([bm.verts.new((0, 0, z))])
        else:
            rings.append([bm.verts.new((r * math.cos(2 * math.pi * k / seg), r * math.sin(2 * math.pi * k / seg), z))
                          for k in range(seg)])
    for A, B in zip(rings, rings[1:]):
        for k in range(seg):
            a0, a1 = A[k % len(A)], A[(k + 1) % len(A)]
            b0, b1 = B[k % len(B)], B[(k + 1) % len(B)]
            face = [v for i, v in enumerate((a0, a1, b1, b0)) if v not in (a0, a1, b1, b0)[:i]]
            if len(face) >= 3:
                try:
                    bm.faces.new(face)
                except ValueError:
                    pass
    for ring in (rings[0], rings[-1]):  # tutup ujung yang terbuka
        if len(ring) > 1:
            try:
                bm.faces.new(ring)
            except ValueError:
                pass
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    return bm


def bm_loft(sections, kind="bulat", n=16):
    """Badan memanjang sumbu X dari penampang [[x, lebar, tinggi, z_bawah], ...].

    kind: bulat (elips: badan pesawat/hewan), kotak (persegi membulat: mobil/gerbong),
          u (lambung terbuka di atas dengan dinding tebal: perahu/bak/gerobak).
    """
    secs = sorted(([float(v) for v in s[:4]] for s in sections if len(s) >= 4), key=lambda s: s[0])
    if len(secs) < 2:
        return bm_box(0.3, 0.3, 0.3)

    def ring(x, w, h, zb):
        w, h = max(w, 0.012), max(h, 0.012)
        pts = []
        if kind == "u":
            outer = [(-math.cos(math.pi * k / (n - 1)) * w / 2, zb + h - math.sin(math.pi * k / (n - 1)) * h)
                     for k in range(n)]
            wall = min(0.12 * w, 0.1 * h, 0.08)
            wi, hi = max(w - 2 * wall, 0.004), max(h - wall, 0.004)
            inner = [(-math.cos(math.pi * k / (n - 1)) * wi / 2, zb + h - math.sin(math.pi * k / (n - 1)) * hi)
                     for k in range(n)]
            pts = outer + inner[::-1]
        else:
            p = 2.0 if kind == "bulat" else 5.0  # superelips: 2 = elips, 5 = kotak membulat
            for k in range(2 * n):
                a = 2 * math.pi * k / (2 * n)
                c, s_ = math.cos(a), math.sin(a)
                pts.append((abs(c) ** (2 / p) * (1 if c >= 0 else -1) * w / 2,
                            zb + h / 2 + abs(s_) ** (2 / p) * (1 if s_ >= 0 else -1) * h / 2))
        return [bm.verts.new((x, y, z)) for y, z in pts]

    bm = bmesh.new()
    rings = [ring(*s) for s in secs]
    m = len(rings[0])
    for A, B in zip(rings, rings[1:]):
        for k in range(m):
            try:
                bm.faces.new((A[k], A[(k + 1) % m], B[(k + 1) % m], B[k]))
            except ValueError:
                pass
    for r in (rings[0], rings[-1]):
        try:
            bm.faces.new(r)
        except ValueError:
            pass
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    return bm


def move(bm, x=0.0, y=0.0, z=0.0):
    bmesh.ops.translate(bm, vec=(x, y, z), verts=bm.verts)
    return bm


def rot(bm, x=0.0, y=0.0, z=0.0):
    bmesh.ops.rotate(bm, cent=(0, 0, 0), matrix=Euler((x, y, z), "XYZ").to_matrix(), verts=bm.verts)
    return bm


def merge(*bms):
    out = bmesh.new()
    for b in bms:
        me = bpy.data.meshes.new("_tmp")
        b.to_mesh(me)
        out.from_mesh(me)
        bpy.data.meshes.remove(me)
        b.free()
    return out


# ------------------------------------------------------------------ objek
def empty(name, parent=None, loc=(0, 0, 0)):
    ob = bpy.data.objects.new(name, None)
    ob.empty_display_size = 0.1
    COLL.objects.link(ob)
    if parent:
        ob.parent = parent
    ob.location = loc
    return ob


def make(name, bm, mat, parent=None, loc=(0, 0, 0), rot_=(0, 0, 0), smooth_=True, line=0.0):
    """Buat objek dari bmesh. line > 0 = garis tepi kartun (inverted hull) setebal itu: dipakai tokoh kartun."""
    bm.normal_update()
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    me.materials.append(mat)
    if smooth_:
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.update()
    ob = bpy.data.objects.new(name, me)
    COLL.objects.link(ob)
    if parent:
        ob.parent = parent
    ob.location = loc
    ob.rotation_euler = rot_
    if GY:
        line *= GY.get("garis_tokoh", 1.0)
    if line > 0 and not DATAR:
        for v in bm.verts:
            v.co += v.normal * line
        bmesh.ops.reverse_faces(bm, faces=bm.faces[:])
        hm = bpy.data.meshes.new(name + ".garis")
        bm.to_mesh(hm)
        hm.materials.append(line_mat())
        ho = bpy.data.objects.new(name + ".garis", hm)
        COLL.objects.link(ho)
        ho.parent = ob
        try:
            ho.visible_shadow = False
        except AttributeError:
            pass
    bm.free()
    return ob


# ------------------------------------------------------------------ bahan realistis (PBR, semuanya prosedural)
def _fog_fac(nt):
    N, Lk = nt.nodes, nt.links.new
    cam = N.new("ShaderNodeCameraData")
    mr = N.new("ShaderNodeMapRange")
    mr.clamp = True
    mr.inputs["From Min"].default_value = FOG[0]
    mr.inputs["From Max"].default_value = FOG[1]
    mr.inputs["To Min"].default_value = 0.0
    mr.inputs["To Max"].default_value = FOG[2]
    Lk(cam.outputs["View Distance"], mr.inputs["Value"])
    return mr.outputs["Result"]


def _finish(m, nt, shader):
    """Pasang kabut jarak (benda jauh memudar ke warna cakrawala) lalu keluaran material."""
    N, Lk = nt.nodes, nt.links.new
    em = N.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = lin(L["horizon"])
    em.inputs["Strength"].default_value = L.get("sky", 1.0)
    mix = N.new("ShaderNodeMixShader")
    Lk(_fog_fac(nt), mix.inputs[0])
    Lk(shader, mix.inputs[1])
    Lk(em.outputs[0], mix.inputs[2])
    out = N.new("ShaderNodeOutputMaterial")
    Lk(mix.outputs[0], out.inputs["Surface"])
    _aov(nt)
    return m


def _new_mat(name):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    m.node_tree.nodes.clear()
    return m, m.node_tree


def alb(hex_, cap=0.8):
    """Warna linear dengan kecerahan dibatasi (cat paling putih pun memantulkan < 85% cahaya): putih tidak terbakar."""
    c = lin(hex_)
    m = max(c[:3])
    return (c[0] * cap / m, c[1] * cap / m, c[2] * cap / m, 1.0) if m > cap else c


def _rgb(nt, hex_):
    n = nt.nodes.new("ShaderNodeRGB")
    n.outputs[0].default_value = alb(hex_)
    return n.outputs[0]


def _mixc(a, b, k):
    return tuple(a[i] + (b[i] - a[i]) * k for i in range(3)) + (1.0,)


def _principled(nt, rough=0.6, metal=0.0, spec=0.5, sheen=0.0):
    b = nt.nodes.new("ShaderNodeBsdfPrincipled")
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    for key, val in (("Specular IOR Level", spec), ("Sheen Weight", sheen)):
        if key in b.inputs:
            b.inputs[key].default_value = val
    return b


def _motif(nt, hex_, hex2, motif, conv=None):
    """Motif kain sederhana di shader: garis, kotak, bintik, batik."""
    N, Lk = nt.nodes, nt.links.new
    tc = N.new("ShaderNodeTexCoord")
    sep = N.new("ShaderNodeSeparateXYZ")
    Lk(tc.outputs["Object"], sep.inputs[0])

    def band(sock, freq):
        m1 = N.new("ShaderNodeMath")
        m1.operation = "MULTIPLY"
        m1.inputs[1].default_value = freq
        Lk(sock, m1.inputs[0])
        m2 = N.new("ShaderNodeMath")
        m2.operation = "FRACT"
        Lk(m1.outputs[0], m2.inputs[0])
        m3 = N.new("ShaderNodeMath")
        m3.operation = "GREATER_THAN"
        m3.inputs[1].default_value = 0.5
        Lk(m2.outputs[0], m3.inputs[0])
        return m3.outputs[0]

    if motif == "garis":
        fac = band(sep.outputs["Z"], 11.0)
    elif motif == "kotak":
        a, b = band(sep.outputs["Z"], 9.0), band(sep.outputs["X"], 9.0)
        d = N.new("ShaderNodeMath")
        d.operation = "SUBTRACT"
        Lk(a, d.inputs[0])
        Lk(b, d.inputs[1])
        ab = N.new("ShaderNodeMath")
        ab.operation = "ABSOLUTE"
        Lk(d.outputs[0], ab.inputs[0])
        fac = ab.outputs[0]
    else:  # bintik / batik
        vor = N.new("ShaderNodeTexVoronoi")
        vor.inputs["Scale"].default_value = 26.0 if motif == "bintik" else 15.0
        Lk(tc.outputs["Object"], vor.inputs["Vector"])
        if motif == "bintik":
            lt = N.new("ShaderNodeMath")
            lt.operation = "LESS_THAN"
            lt.inputs[1].default_value = 0.3
            Lk(vor.outputs["Distance"], lt.inputs[0])
            fac = lt.outputs[0]
        else:
            fac = band(vor.outputs["Distance"], 3.2)
    mix = N.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    Lk(fac, mix.inputs[0])
    mix.inputs[6].default_value = (conv or alb)(hex_)
    mix.inputs[7].default_value = (conv or alb)(hex2 or hex_)
    return mix.outputs[2]


# bahan -> kekasaran, logam, pola permukaan, (skala pola, kuat variasi warna, kuat timbul, jarak timbul)
BAHAN = {
    "cat": dict(rough=0.55, pat="halus", p=(3.0, 0.12, 0.15, 0.004)),          # permukaan dicat / polos
    "kayu": dict(rough=0.74, pat="kayu", p=(2.2, 0.38, 0.55, 0.006)),
    "papan": dict(rough=0.78, pat="kayu", p=(1.4, 0.45, 0.7, 0.008)),
    "bambu": dict(rough=0.6, pat="kayu", p=(3.0, 0.3, 0.4, 0.004)),
    "jerami": dict(rough=0.95, pat="serat", p=(22.0, 0.45, 0.9, 0.012)),
    "logam": dict(rough=0.36, metal=1.0, pat="logam", p=(9.0, 0.16, 0.12, 0.002)),
    "besi": dict(rough=0.6, metal=0.85, pat="logam", p=(5.0, 0.35, 0.3, 0.004)),      # besi tua, sedikit berkarat
    "emas": dict(rough=0.28, metal=1.0, pat="logam", p=(9.0, 0.1, 0.08, 0.002)),
    "batu": dict(rough=0.93, pat="batu", p=(2.4, 0.4, 0.9, 0.02)),
    "bata": dict(rough=0.9, pat="bata", p=(1.0, 0.3, 0.8, 0.012)),
    "tembok": dict(rough=0.88, pat="batu", p=(0.9, 0.16, 0.25, 0.006)),
    "genteng": dict(rough=0.82, pat="genteng", p=(1.0, 0.3, 0.9, 0.02)),
    "kain": dict(rough=0.9, sheen=0.35, pat="kain", p=(260.0, 0.14, 0.3, 0.003)),
    "tali": dict(rough=0.92, pat="serat", p=(40.0, 0.3, 0.7, 0.006)),
    "kulit": dict(rough=0.46, pat="halus", p=(14.0, 0.2, 0.3, 0.003)),
    "kertas": dict(rough=0.85, pat="halus", p=(6.0, 0.1, 0.1, 0.002)),
    "karet": dict(rough=0.75, pat="halus", p=(8.0, 0.08, 0.15, 0.003)),
    "plastik": dict(rough=0.32, pat="halus", p=(3.0, 0.04, 0.05, 0.002)),
    "kaca": dict(rough=0.05, spec=1.0, pat=None, p=(1, 0, 0, 0)),
    "air": dict(rough=0.06, spec=0.9, pat="air", p=(0.9, 0.3, 0.5, 0.2)),
    "daun": dict(rough=0.55, pat="daun", p=(5.0, 0.45, 0.5, 0.02)),
    "tanah": dict(rough=1.0, pat="batu", p=(1.6, 0.3, 0.7, 0.02)),
    "salju": dict(rough=0.75, pat="halus", p=(2.0, 0.05, 0.3, 0.02)),
    "kulit_orang": dict(rough=0.55, spec=0.35, pat=None, p=(1, 0, 0, 0)),
    # --- bahan benda rinci (generasi 2)
    "kulit_buah": dict(rough=0.34, spec=0.55, pat="halus", p=(26.0, 0.07, 0.22, 0.0015)),   # kulit buah/sayur berlilin
    "daging_buah": dict(rough=0.5, spec=0.5, pat="halus", p=(40.0, 0.1, 0.3, 0.002)),       # daging buah, kue, adonan
    "bulu": dict(rough=0.92, sheen=0.6, pat="serat", p=(70.0, 0.22, 0.75, 0.006)),          # bulu hewan pendek
    "cairan": dict(rough=0.1, spec=0.45, pat=None, p=(1, 0, 0, 0), glow=0.16),              # susu, madu, sirup, cat basah
    "keramik": dict(rough=0.22, spec=0.6, pat="halus", p=(3.0, 0.04, 0.05, 0.001)),         # porselen, gerabah berglasir
    "tembikar": dict(rough=0.85, pat="batu", p=(6.0, 0.14, 0.35, 0.004)),                   # tanah liat bakar
    "lilin": dict(rough=0.42, spec=0.4, pat="halus", p=(5.0, 0.05, 0.08, 0.001)),           # sabun, lilin, cokelat
    "busa": dict(rough=0.85, pat="halus", p=(30.0, 0.05, 0.6, 0.006)),                      # busa sabun, krim, kapas
    "kaca_bening": dict(rough=0.05, spec=0.3, pat=None, p=(1, 0, 0, 0), alpha=0.1),         # kaca/plastik tembus pandang
    # --- bahan aset REALISTIS (2.27): lapisan bening, tembus cahaya, hamburan di bawah permukaan
    "karton": dict(rough=0.46, spec=0.45, pat=None, p=(1, 0, 0, 0), coat=0.22, coat_rough=0.12),   # kemasan cetak berlaminasi
    "plastik_kilap": dict(rough=0.14, spec=0.55, pat=None, p=(1, 0, 0, 0), coat=0.35, coat_rough=0.05),
    "emas_kilap": dict(rough=0.14, metal=1.0, pat=None, p=(1, 0, 0, 0)),                    # emas/logam poles
    "logam_sikat": dict(rough=0.3, metal=1.0, pat="logam", p=(40.0, 0.12, 0.1, 0.0008)),
    "kristal": dict(rough=0.02, spec=0.5, pat=None, p=(1, 0, 0, 0), trans=1.0, ior=1.5),    # kaca sungguhan (membias)
    "air_jernih": dict(rough=0.0, spec=0.5, pat=None, p=(1, 0, 0, 0), trans=1.0, ior=1.33), # air bening, tetes, cipratan
    "gel": dict(rough=0.1, spec=0.55, pat=None, p=(1, 0, 0, 0), trans=0.55, ior=1.36, sss=0.6, sss_r=0.012),  # daging lidah buaya, jeli
    "daun_segar": dict(rough=0.38, spec=0.5, pat="daun", p=(5.0, 0.3, 0.4, 0.008), sss=0.35, sss_r=0.004),
    "buah_basah": dict(rough=0.16, spec=0.6, pat="halus", p=(60.0, 0.06, 0.2, 0.0012), sss=0.3, sss_r=0.006, coat=0.3, coat_rough=0.1),
    "buah_segar": dict(rough=0.3, spec=0.55, pat="halus", p=(30.0, 0.06, 0.2, 0.001), sss=0.4, sss_r=0.008),
    "kulit_kering": dict(rough=0.82, spec=0.3, pat="batu", p=(180.0, 0.16, 0.5, 0.0009)),   # polong kering, kulit kacang, kayu manis
    "kelopak": dict(rough=0.5, spec=0.35, pat=None, p=(1, 0, 0, 0), sss=0.5, sss_r=0.004, sheen=0.3),  # kelopak bunga
    # --- bahan panggung (2.32)
    "marmer": dict(rough=0.16, spec=0.6, pat="marmer", p=(2.2, 0.75, 0.05, 0.0005), coat=0.3, coat_rough=0.06),
    "marmer_kusam": dict(rough=0.42, spec=0.5, pat="marmer", p=(2.2, 0.6, 0.08, 0.0006)),
    "cermin": dict(rough=0.02, metal=1.0, pat=None, p=(1, 0, 0, 0)),
    "krom": dict(rough=0.08, metal=1.0, pat=None, p=(1, 0, 0, 0)),
    "satin": dict(rough=0.32, spec=0.5, sheen=0.6, pat="kain", p=(160.0, 0.08, 0.15, 0.002)),
    "beludru": dict(rough=0.9, sheen=1.0, pat="kain", p=(220.0, 0.1, 0.2, 0.002)),
    "beton": dict(rough=0.88, pat="batu", p=(9.0, 0.16, 0.3, 0.0015)),
    "pasir": dict(rough=1.0, pat="batu", p=(40.0, 0.12, 0.6, 0.0012)),
    "akrilik": dict(rough=0.03, spec=0.5, pat=None, p=(1, 0, 0, 0), trans=1.0, ior=1.49),
    "kaca_buram": dict(rough=0.35, spec=0.5, pat=None, p=(1, 0, 0, 0), trans=1.0, ior=1.5),
}


ANIM = [0, 24]   # jumlah frame & fps adegan (diisi main): dipakai bahan yang bergerak (air mengalir)


def _flow(nt, mp, vx, vy):
    """Pola riak air bergeser pelan sepanjang adegan (air tidak tampak beku): lokasi node Mapping dianimasikan."""
    n, fps = ANIM
    if n <= 1:
        return
    try:
        sock = mp.inputs["Location"]
        sock.default_value = (0.0, 0.0, 0.0)
        sock.keyframe_insert("default_value", frame=1)
        sock.default_value = (-vx * n / fps, -vy * n / fps, 0.0)
        sock.keyframe_insert("default_value", frame=n + 1)
        for fc in _fcurves(nt):
            for kp in fc.keyframe_points:
                kp.interpolation = "LINEAR"
    except Exception as e:   # noqa: BLE001 - air diam lebih baik daripada render gagal
        warn(f"riak air tidak bisa digerakkan: {e!r}")


def _surface(nt, col, pat, p):
    """Variasi warna + tonjolan halus khas bahan. -> (soket warna, soket normal atau None)."""
    if not pat:
        return col, None
    N, Lk = nt.nodes, nt.links.new
    scale, cvar, bstr, bdist = p
    tc = N.new("ShaderNodeTexCoord")
    vec = tc.outputs["Object"]

    def noise(sc, detail=4.0, v=None, stretch=None, flow=None):
        n = N.new("ShaderNodeTexNoise")
        n.inputs["Scale"].default_value = sc
        n.inputs["Detail"].default_value = detail
        src = v or vec
        if stretch:
            mp = N.new("ShaderNodeMapping")
            mp.inputs["Scale"].default_value = stretch
            Lk(src, mp.inputs["Vector"])
            src = mp.outputs["Vector"]
            if flow:
                _flow(nt, mp, *flow)
        Lk(src, n.inputs["Vector"])
        return n.outputs["Fac"]

    def shade(fac, lo, hi):
        """warna dikali nilai antara lo..hi mengikuti fac."""
        mr = N.new("ShaderNodeMapRange")
        mr.inputs["To Min"].default_value = lo
        mr.inputs["To Max"].default_value = hi
        Lk(fac, mr.inputs["Value"])
        mx = N.new("ShaderNodeMix")
        mx.data_type, mx.blend_type = "RGBA", "MULTIPLY"
        mx.inputs[0].default_value = 1.0
        Lk(col, mx.inputs[6])
        Lk(mr.outputs["Result"], mx.inputs[7])
        return mx.outputs[2]

    if pat == "kayu":       # serat memanjang: derau yang ditarik pada satu sumbu + urat halus
        g1 = noise(scale * 3, 5.0, stretch=(1.0, 1.0, 0.12))
        g2 = noise(scale * 26, 2.0, stretch=(1.0, 1.0, 0.06))
        add = N.new("ShaderNodeMath")
        add.operation = "MULTIPLY_ADD"
        add.inputs[1].default_value = 0.65
        Lk(g1, add.inputs[0])
        Lk(g2, add.inputs[2])
        hgt = add.outputs[0]
        col = shade(hgt, 1 - cvar, 1 + cvar * 0.35)
    elif pat == "serat":
        hgt = noise(scale, 2.0, stretch=(1.0, 1.0, 0.08))
        col = shade(hgt, 1 - cvar, 1 + cvar * 0.4)
    elif pat == "batu":
        n1 = noise(scale, 6.0)
        vor = N.new("ShaderNodeTexVoronoi")
        vor.inputs["Scale"].default_value = scale * 5
        Lk(vec, vor.inputs["Vector"])
        add = N.new("ShaderNodeMath")
        add.operation = "MULTIPLY_ADD"
        add.inputs[1].default_value = 0.35
        Lk(vor.outputs["Distance"], add.inputs[0])
        Lk(n1, add.inputs[2])
        hgt = add.outputs[0]
        col = shade(n1, 1 - cvar, 1 + cvar * 0.5)
    elif pat == "bata":
        sep = N.new("ShaderNodeSeparateXYZ")
        Lk(vec, sep.inputs[0])
        s = N.new("ShaderNodeMath")
        s.operation = "ADD"
        Lk(sep.outputs["X"], s.inputs[0])
        Lk(sep.outputs["Y"], s.inputs[1])
        cb = N.new("ShaderNodeCombineXYZ")
        Lk(s.outputs[0], cb.inputs["X"])
        Lk(sep.outputs["Z"], cb.inputs["Y"])
        br = N.new("ShaderNodeTexBrick")
        br.inputs["Scale"].default_value = 4.2 * scale
        br.inputs["Mortar Size"].default_value = 0.018
        br.inputs["Color1"].default_value = (1, 1, 1, 1)
        br.inputs["Color2"].default_value = (1 - cvar, 1 - cvar, 1 - cvar, 1)
        br.inputs["Mortar"].default_value = (0.55, 0.55, 0.55, 1)
        Lk(cb.outputs[0], br.inputs["Vector"])
        mx = N.new("ShaderNodeMix")
        mx.data_type, mx.blend_type = "RGBA", "MULTIPLY"
        mx.inputs[0].default_value = 1.0
        Lk(col, mx.inputs[6])
        Lk(br.outputs["Color"], mx.inputs[7])
        col = mx.outputs[2]
        inv = N.new("ShaderNodeMath")
        inv.operation = "SUBTRACT"
        inv.inputs[0].default_value = 1.0
        Lk(br.outputs["Fac"], inv.inputs[1])
        hgt = inv.outputs[0]
    elif pat == "genteng":   # deret genteng: gelombang mendatar + beda warna tiap deret
        sep = N.new("ShaderNodeSeparateXYZ")
        Lk(vec, sep.inputs[0])
        w = N.new("ShaderNodeTexWave")
        w.wave_type, w.bands_direction = "BANDS", "Z"
        w.inputs["Scale"].default_value = 3.2 * scale
        w.inputs["Distortion"].default_value = 0.4
        Lk(vec, w.inputs["Vector"])
        w2 = N.new("ShaderNodeTexWave")
        w2.wave_type, w2.bands_direction = "BANDS", "X"
        w2.inputs["Scale"].default_value = 4.5 * scale
        Lk(vec, w2.inputs["Vector"])
        add = N.new("ShaderNodeMath")
        add.operation = "MULTIPLY_ADD"
        add.inputs[1].default_value = 0.5
        Lk(w2.outputs["Fac"], add.inputs[0])
        Lk(w.outputs["Fac"], add.inputs[2])
        hgt = add.outputs[0]
        col = shade(hgt, 1 - cvar, 1 + cvar * 0.3)
    elif pat == "kain":
        hgt = noise(scale, 2.0)
        col = shade(noise(7.0, 3.0), 1 - cvar, 1 + cvar * 0.5)
    elif pat == "marmer":   # urat marmer: punggung derau berliku yang dipertajam, lebih gelap dari batunya
        n = N.new("ShaderNodeTexNoise")
        n.inputs["Scale"].default_value = scale
        n.inputs["Detail"].default_value = 7.0
        if "Distortion" in n.inputs:
            n.inputs["Distortion"].default_value = 2.2
        Lk(vec, n.inputs["Vector"])

        def Mt(op, a, b=None):
            nd = N.new("ShaderNodeMath")
            nd.operation = op
            for i, v in enumerate((a, b)):
                if v is None:
                    continue
                if isinstance(v, (int, float)):
                    nd.inputs[i].default_value = float(v)
                else:
                    Lk(v, nd.inputs[i])
            return nd.outputs[0]
        punggung = Mt("SUBTRACT", 1.0, Mt("ABSOLUTE", Mt("SUBTRACT", Mt("MULTIPLY", n.outputs["Fac"], 2.0), 1.0)))
        urat = Mt("POWER", punggung, 16.0)
        halus = Mt("POWER", punggung, 3.0)
        gelap = Mt("SUBTRACT", 1.0, Mt("MULTIPLY", Mt("ADD", Mt("MULTIPLY", urat, 0.85), Mt("MULTIPLY", halus, 0.12)), cvar))
        mx = N.new("ShaderNodeMix")
        mx.data_type, mx.blend_type = "RGBA", "MULTIPLY"
        mx.inputs[0].default_value = 1.0
        Lk(col, mx.inputs[6])
        Lk(gelap, mx.inputs[7])
        col = mx.outputs[2]
        hgt = Mt("MULTIPLY", urat, -1.0)
    elif pat == "air":
        hgt = noise(scale, 3.0, stretch=(1.0, 0.45, 1.0), flow=(0.4, 0.1))
        col = shade(noise(0.12, 2.0), 1 - cvar, 1 + cvar)
    elif pat == "daun":
        hgt = noise(scale * 2.2, 3.0)
        col = shade(noise(scale, 2.0), 1 - cvar, 1 + cvar)
    elif pat == "logam":
        hgt = noise(scale * 8, 2.0)
        col = shade(noise(scale, 4.0), 1 - cvar, 1 + cvar * 0.4)
    else:   # halus
        hgt = noise(scale * 6, 3.0)
        col = shade(noise(scale, 3.0), 1 - cvar, 1 + cvar * 0.5)
    bump = N.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = bstr
    bump.inputs["Distance"].default_value = bdist
    Lk(hgt, bump.inputs["Height"])
    return col, bump.outputs["Normal"]


def pbr(hex_, bahan="cat", motif=None, hex2=None):
    """Material realistis: warna dasar + sifat bahan (kayu, logam, batu, kain, kaca, air, daun, ...)."""
    if motif in (None, "polos"):
        motif = hex2 = None
    if bahan not in BAHAN:
        bahan = "cat"
    if DATAR:
        return datar(hex_, bahan, motif, hex2)
    if GY and GY["bahan"] != "pbr":
        return bahan_gaya(hex_, bahan, motif, hex2)
    key = ("pbr", hex_, bahan, motif, hex2)
    if key in MATS:
        return MATS[key]
    b_ = BAHAN[bahan]
    m, nt = _new_mat(f"{bahan} {hex_}")
    base = _motif(nt, hex_, hex2, motif) if motif else _rgb(nt, hex_)
    col, normal = _surface(nt, base, b_.get("pat"), b_["p"])
    sh = _principled(nt, b_["rough"], b_.get("metal", 0.0), b_.get("spec", 0.5), b_.get("sheen", 0.0))
    nt.links.new(col, sh.inputs["Base Color"])
    if normal is not None:
        nt.links.new(normal, sh.inputs["Normal"])
    if bahan == "kaca":   # kaca jendela: gelap memantul (tanpa tembus pandang supaya ringan dirender)
        sh.inputs["Metallic"].default_value = 0.55
    MATS[key] = _finish(m, nt, sh.outputs[0])
    return MATS[key]


def _realis(m, sh, b_, kilap=None):
    """Sifat bahan realistis (hanya bahan 2.27 yang memilikinya): lapisan bening, tembus cahaya, hamburan bawah
    permukaan. Bahan lama tidak punya kunci-kunci ini, jadi tidak tersentuh."""
    for key, val in (("Coat Weight", b_.get("coat")), ("Coat Roughness", b_.get("coat_rough")),
                     ("Transmission Weight", b_.get("trans")), ("IOR", b_.get("ior")),
                     ("Subsurface Weight", b_.get("sss"))):
        if val is not None and key in sh.inputs:
            sh.inputs[key].default_value = val
    if b_.get("sss"):
        r = float(b_.get("sss_r") or 0.005)
        for key, val in (("Subsurface Radius", (1.0, 0.7, 0.45)), ("Subsurface Scale", r)):
            if key in sh.inputs:
                try:
                    sh.inputs[key].default_value = val
                except (TypeError, ValueError):
                    pass
    if b_.get("trans") and not CYCLES:
        # EEVEE tidak membiaskan cahaya seperti pelacak cahaya: benda bening dibuat tembus pandang lewat alfa (seperti
        # bahan kaca lama) dan bayangannya ikut tembus; kilau permukaannya tetap ada
        if "Transmission Weight" in sh.inputs:
            sh.inputs["Transmission Weight"].default_value = 0.0
        sh.inputs["Alpha"].default_value = 1.0 - 0.7 * min(1.0, float(b_["trans"]))
        for attr, val in (("surface_render_method", "BLENDED"), ("blend_method", "BLEND"),
                          ("use_transparency_overlap", False), ("show_transparent_back", False),
                          ("use_transparent_shadow", True), ("shadow_method", "HASHED")):
            if hasattr(m, attr):
                try:
                    setattr(m, attr, val)
                except (TypeError, AttributeError):
                    pass


def _bayang_tembus(nt, shader, kuat=1.0):
    """Pelacak cahaya (Cycles): benda bening (air, kaca, gel) tidak menjatuhkan bayangan pekat, cahaya menembusnya.
    Tanpa ini lantai di bawah tetes air tampak hitam, karena pembiasan cahaya (kaustik) tidak dihitung."""
    N, Lk = nt.nodes, nt.links.new
    lp = N.new("ShaderNodeLightPath")
    tr = N.new("ShaderNodeBsdfTransparent")
    tr.inputs["Color"].default_value = (0.9, 0.92, 0.94, 1.0)
    mx = N.new("ShaderNodeMixShader")
    kali = N.new("ShaderNodeMath")
    kali.operation = "MULTIPLY"
    kali.inputs[1].default_value = min(1.0, max(0.0, kuat))
    Lk(lp.outputs["Is Shadow Ray"], kali.inputs[0])
    Lk(kali.outputs[0], mx.inputs["Fac"])
    Lk(shader, mx.inputs[1])
    Lk(tr.outputs[0], mx.inputs[2])
    return mx.outputs[0]


def cetak_mat(berkas, kilap=None):
    """Bahan LEMBAR BERGAMBAR (K.gambar): gambar milik pengguna (desain kemasan, label, logo) ditempel apa adanya
    sebagai warna permukaan (tidak digambar ulang), lalu diterangi cahaya adegan seperti kertas cetak berlaminasi."""
    key = ("cetak", str(berkas), kilap)
    if key in MATS:
        return MATS[key]
    img = bpy.data.images.load(str(berkas), check_existing=True)
    m, nt = _new_mat("cetak " + Path(str(berkas)).stem[:40])
    N, Lk = nt.nodes, nt.links.new
    uv = N.new("ShaderNodeUVMap")
    uv.uv_map = "uv"
    tex = N.new("ShaderNodeTexImage")
    tex.image = img
    tex.extension = "EXTEND"
    tex.interpolation = "Cubic"
    Lk(uv.outputs["UV"], tex.inputs["Vector"])
    sh = _principled(nt, 0.4 if kilap is None else max(0.03, min(1.0, 1.0 - float(kilap))), 0.0, 0.45)
    Lk(tex.outputs["Color"], sh.inputs["Base Color"])
    _realis(m, sh, dict(coat=0.2, coat_rough=0.12))
    try:
        tembus = img.depth == 32 and img.channels == 4
    except Exception:   # noqa: BLE001
        tembus = False
    if tembus:      # gambar berlatar tembus pandang: hanya gambarnya yang tampak
        Lk(tex.outputs["Alpha"], sh.inputs["Alpha"])
        for attr, val in (("surface_render_method", "DITHERED"), ("blend_method", "HASHED")):
            if hasattr(m, attr):
                try:
                    setattr(m, attr, val)
                except (TypeError, AttributeError):
                    pass
    m.use_backface_culling = True
    MATS[key] = _finish(m, nt, sh.outputs[0])
    return MATS[key]


GAMBAR_BENDA_RE = re.compile(r"^[a-z0-9_]{1,40}\.(?:png|jpg|jpeg|webp)$")


def _warna2(spec):
    """Rancangan berwarna generasi 2 (2.34): campuran warna OKLab. Rancangan lama tetap seperti dulu."""
    try:
        return int((spec or {}).get("warna_v") or 1) >= 2
    except (TypeError, ValueError):
        return False


def benda_pustaka(pid):
    """Rancangan benda generasi 2 lain dari pustaka (untuk K.pakai: aset di dalam aset). None kalau tidak ada."""
    if not re.fullmatch(r"[a-z0-9_]{1,40}", str(pid or "")):
        return None
    try:
        d = json.loads((PROP_DIR / f"{pid}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and d.get("kode") else None


PIPET_SISI = 360        # gambar acuan diperkecil ke sisi terpanjang ini untuk dibaca warnanya (K.warna_acuan)
PIPET = {}


def pipet_gambar(spec, nama):
    """Piksel gambar acuan benda untuk K.warna_acuan: (lebar, tinggi, baris-baris [(r, g, b) linear], baris 0 = ATAS).
    Gambarnya: gambar milik benda (kunci `gambar`), atau gambar yang hanya dilihat (`lihat_acuan`, bagian susunan),
    atau gambar acuan susunan induknya (aset bagian lama). None kalau tidak ada."""
    if not isinstance(spec, dict):
        return None
    f = gambar_benda(spec, nama)
    if f is None and nama == "acuan":
        fn = str(spec.get("lihat_acuan") or "")
        if GAMBAR_BENDA_RE.match(fn) and (PROP_DIR / "gambar" / fn).is_file():
            f = PROP_DIR / "gambar" / fn
        else:
            induk = benda_pustaka(str((spec.get("studio") or {}).get("induk") or ""))
            f = gambar_benda(induk, "acuan") if induk else None
    if f is None:
        return None
    key = str(f)
    if key in PIPET:
        return PIPET[key]
    img = bpy.data.images.load(str(f), check_existing=False)
    try:
        img.colorspace_settings.name = "sRGB"
        W, H = img.size
        k = min(1.0, PIPET_SISI / max(W, H, 1))
        w2, h2 = max(1, round(W * k)), max(1, round(H * k))
        if (w2, h2) != (W, H):
            img.scale(w2, h2)
        import numpy as np
        arr = np.empty(w2 * h2 * 4, dtype=np.float32)
        img.pixels.foreach_get(arr)
        arr = arr.reshape(h2, w2, 4)[::-1]               # Blender: baris 0 = bawah gambar
        arr = arr[:, :, :3] * arr[:, :, 3:] + (1.0 - arr[:, :, 3:])     # bagian tembus pandang = putih (seperti Claude melihatnya)
        if not img.is_float:                            # piksel 8-bit dibaca apa adanya (sRGB): jadikan linear
            arr = np.where(arr <= 0.04045, arr / 12.92, ((arr + 0.055) / 1.055) ** 2.4)
        rows = [[tuple(float(c) for c in px) for px in row] for row in arr]
    finally:
        bpy.data.images.remove(img)
    PIPET[key] = (w2, h2, rows)
    return PIPET[key]


def gambar_benda(spec, nama):
    """Berkas gambar milik benda (kunci `gambar` di berkas bendanya: {nama: nama_berkas}); berkasnya ada di
    props/gambar/. None kalau tidak ada / namanya tidak wajar."""
    files = spec.get("gambar") if isinstance(spec.get("gambar"), dict) else {}
    fn = str(files.get(nama) or "")
    if not GAMBAR_BENDA_RE.match(fn):
        return None
    f = PROP_DIR / "gambar" / fn
    return f if f.is_file() else None


def rinci(bahan="cat", kilap=None, bintik=None, skala=40.0):
    """Bahan benda generasi 2 (p_kode): warna dasarnya dibaca dari warna PER TITIK (lapisan "c" hasil pahat.py:
    gradasi, noda, semburat), lalu diberi sifat permukaan bahannya. bintik = warna bintik halus yang ditaburkan
    (pori buah, karat, pasir); kilap 0..1 menimpa kekasaran bawaan bahan."""
    if bahan not in BAHAN:
        bahan = "cat"
    key = ("rinci", bahan, kilap, bintik, round(float(skala), 1))
    if key in MATS:
        return MATS[key]
    b_ = BAHAN[bahan]
    m, nt = _new_mat(f"rinci {bahan}")
    N, Lk = nt.nodes, nt.links.new
    vc = N.new("ShaderNodeVertexColor")
    vc.layer_name = "c"
    base = vc.outputs["Color"]
    if bintik:
        tc = N.new("ShaderNodeTexCoord")
        nz = N.new("ShaderNodeTexNoise")
        nz.inputs["Scale"].default_value = float(skala)
        nz.inputs["Detail"].default_value = 1.5
        Lk(tc.outputs["Object"], nz.inputs["Vector"])
        ramp = N.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position, ramp.color_ramp.elements[1].position = 0.69, 0.75
        Lk(nz.outputs["Fac"], ramp.inputs["Fac"])
        mx = N.new("ShaderNodeMix")
        mx.data_type = "RGBA"
        Lk(ramp.outputs["Color"], mx.inputs[0])
        Lk(base, mx.inputs[6])
        mx.inputs[7].default_value = alb(bintik)
        base = mx.outputs[2]
    if DATAR:
        MATS[key] = _finish_cel(m, nt, _toon_shade(nt, base, soft=float(SPEC.get("_lembut", 0.5))))
        return MATS[key]
    if GY and GY["bahan"] != "pbr" and not b_.get("alpha"):   # gaya tambahan (benda bening tetap bening)
        base = _palet(nt, base)
        if GY["bahan"] == "liat":
            MATS[key] = _finish(m, nt, _liat(nt, base, bahan, kilap))
        else:
            MATS[key] = _akhir_gaya(m, nt, _bayang_gaya(nt, base))
        return MATS[key]
    col, normal = _surface(nt, base, b_.get("pat"), b_["p"])
    rough = b_["rough"] if kilap is None else max(0.03, min(1.0, 1.0 - float(kilap)))
    sh = _principled(nt, rough, b_.get("metal", 0.0), b_.get("spec", 0.5), b_.get("sheen", 0.0))
    Lk(col, sh.inputs["Base Color"])
    if normal is not None:
        Lk(normal, sh.inputs["Normal"])
    _realis(m, sh, b_, kilap)
    if b_.get("sss") and "Subsurface Radius" in sh.inputs:
        # cahaya yang tembus menyebar dengan warna bendanya sendiri (daun hijau berpendar hijau, daging plum kemerahan),
        # bukan kemerahan seperti kulit manusia untuk semua benda
        tint = N.new("ShaderNodeMix")
        tint.data_type = "RGBA"
        tint.inputs[0].default_value = 0.3
        Lk(col, tint.inputs[6])
        tint.inputs[7].default_value = (1.0, 1.0, 1.0, 1.0)
        Lk(tint.outputs[2], sh.inputs["Subsurface Radius"])
    if b_.get("glow") and "Emission Color" in sh.inputs:   # cairan: sedikit bercahaya dari dalam (madu tampak bening keemasan)
        Lk(col, sh.inputs["Emission Color"])
        sh.inputs["Emission Strength"].default_value = b_["glow"]
    if b_.get("alpha"):   # kaca/plastik bening: isi di dalamnya (madu, air, selai) tetap terlihat
        sh.inputs["Alpha"].default_value = b_["alpha"]
        for attr, val in (("surface_render_method", "BLENDED"), ("blend_method", "BLEND"),
                          ("use_transparency_overlap", False), ("show_transparent_back", False)):
            if hasattr(m, attr):
                try:
                    setattr(m, attr, val)
                except (TypeError, AttributeError):
                    pass
    keluar = sh.outputs[0]
    if CYCLES and b_.get("trans"):
        keluar = _bayang_tembus(nt, keluar, float(b_["trans"]))
    MATS[key] = _finish(m, nt, keluar)
    return MATS[key]


def rinci_tokoh(bahan="cat", kilap=None, bintik=None, skala=40.0):
    """Bahan bagian PAHATAN tokoh (kepala hewan, helm, sayap, ekor): warna per titik seperti rinci(), tetapi berbayang
    kartun seperti badan tokohnya, supaya pahatan dan badan terlihat satu gaya."""
    if DATAR or (GY and GY["bahan"] != "pbr"):
        return rinci(bahan, kilap, bintik, skala)
    key = ("rinci_tokoh", bintik, round(float(skala), 1))
    if key in MATS:
        return MATS[key]
    m, nt = _new_mat("rinci tokoh")
    N, Lk = nt.nodes, nt.links.new
    vc = N.new("ShaderNodeVertexColor")
    vc.layer_name = "c"
    base = vc.outputs["Color"]
    if bintik:
        tc = N.new("ShaderNodeTexCoord")
        nz = N.new("ShaderNodeTexNoise")
        nz.inputs["Scale"].default_value = float(skala)
        nz.inputs["Detail"].default_value = 1.5
        Lk(tc.outputs["Object"], nz.inputs["Vector"])
        ramp = N.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position, ramp.color_ramp.elements[1].position = 0.69, 0.75
        Lk(nz.outputs["Fac"], ramp.inputs["Fac"])
        mx = N.new("ShaderNodeMix")
        mx.data_type = "RGBA"
        Lk(ramp.outputs["Color"], mx.inputs[0])
        Lk(base, mx.inputs[6])
        mx.inputs[7].default_value = lin(bintik)
        base = mx.outputs[2]
    MATS[key] = _finish_cel(m, nt, _toon_shade(nt, base, rim=True))
    return MATS[key]


def toon(hex_, skin=False, motif=None, hex2=None, bahan=None):
    """Nama lama (gaya kartun) -> sekarang bahan realistis; dipertahankan supaya pembangun benda lama tetap jalan."""
    return pbr(hex_, bahan or ("kulit_orang" if skin else ("kain" if motif else "cat")), motif, hex2)


def flat(hex_):
    """Warna menyala rata tanpa bayangan (kelopak bunga kecil, lampu, api)."""
    key = ("flat", hex_)
    if key not in MATS:
        m, nt = _new_mat(f"flat {hex_}")
        em = nt.nodes.new("ShaderNodeEmission")
        em.inputs["Color"].default_value = lin(hex_)
        MATS[key] = _finish(m, nt, em.outputs[0])
    return MATS[key]


KATA_BAHAN = (   # tebakan bahan dari nama/deskripsi benda lama yang belum punya `bahan`
    (("batu", "candi", "stupa", "arca", "sumur", "tembok", "fondasi", "karang", "tebing", "nisan"), "batu"),
    (("bata",), "bata"),
    (("rel", "kereta", "lokomotif", "mesin", "kapal", "ranjau", "jangkar", "pedang", "besi", "baja", "meriam",
      "sepeda", "rantai", "pipa", "tank", "pesawat", "senapan", "panci", "lonceng"), "logam"),
    (("air", "laut", "sungai", "danau", "kolam", "ombak"), "air"),
    (("daun", "pohon", "semak", "rumput", "tanaman", "padi"), "daun"),
    (("kain", "bendera", "layar", "tenda", "karung", "selimut", "tikar", "kantong", "peta", "buku", "kertas"), "kain"),
    (("jerami", "atap rumbia", "ilalang"), "jerami"),
)


def guess_bahan(color, words=""):
    """Bahan sebuah bagian benda dari warnanya + kata-kata benda itu (dipakai bila rancangan tidak menyebut bahan)."""
    c = lin(color)
    mx, mn = max(c[:3]), min(c[:3])
    sat = 0.0 if mx < 1e-4 else (mx - mn) / mx
    r, g, b = c[:3]
    w = str(words).lower()
    hint = next((bh for keys, bh in KATA_BAHAN if any(k in w for k in keys)), None)
    brown = r > g > b and sat > 0.25 and mx < 0.75
    grey = sat < 0.18
    if hint == "air" and b > r:
        return "air"
    if hint == "daun" and g > r and g > b:
        return "daun"
    if brown:
        return "kayu"
    if grey:
        if hint in ("batu", "logam", "bata"):
            return "batu" if hint != "logam" else ("logam" if mx > 0.12 else "besi")
        return "cat" if mx > 0.6 else "besi"
    if hint == "kain":
        return "kain"
    if r > 0.5 and g > 0.32 and b < 0.2 and hint == "logam":
        return "emas"
    return "cat"


def ground_mat(kind):
    g = TANAH.get(kind) or TANAH["tanah"]
    if DATAR:
        return ground_datar(kind, g)
    if GY and GY["bahan"] != "pbr":
        return tanah_gaya(kind, g)
    m, nt = _new_mat(f"tanah {kind}")
    N, Lk = nt.nodes, nt.links.new
    geo = N.new("ShaderNodeNewGeometry")
    pos = geo.outputs["Position"]

    def noise(sc, detail=3.0):
        n = N.new("ShaderNodeTexNoise")
        n.inputs["Scale"].default_value = sc
        n.inputs["Detail"].default_value = detail
        Lk(pos, n.inputs["Vector"])
        return n.outputs["Fac"]

    vmix = N.new("ShaderNodeMix")
    vmix.data_type = "RGBA"
    Lk(noise(0.07, 4.0), vmix.inputs[0])
    wet = bool(L.get("basah")) and not g.get("water") and kind != "salju"   # hujan: tanah lebih gelap & mengilap
    vmix.inputs[6].default_value = alb(shade_hex(g["var"], 0.74) if wet else g["var"])
    vmix.inputs[7].default_value = alb(shade_hex(g["base"], 0.78) if wet else g["base"])
    col = vmix.outputs[2]
    fine = noise(g.get("fine", 9.0), 5.0)      # butiran halus: tanah/pasir/rumput tidak pernah rata
    mr = N.new("ShaderNodeMapRange")
    mr.inputs["To Min"].default_value = 0.72
    mr.inputs["To Max"].default_value = 1.18
    Lk(fine, mr.inputs["Value"])
    fm = N.new("ShaderNodeMix")
    fm.data_type, fm.blend_type = "RGBA", "MULTIPLY"
    fm.inputs[0].default_value = 1.0
    Lk(col, fm.inputs[6])
    Lk(mr.outputs["Result"], fm.inputs[7])
    col = fm.outputs[2]
    hgt, bstr, bdist = fine, 0.6, 0.03
    rough = g.get("rough", 0.95)
    if g.get("cracks"):
        # retakan / nat batu = tepi sel Voronoi; tiap lempeng diberi sedikit beda warna
        vor = N.new("ShaderNodeTexVoronoi")
        vor.feature = "DISTANCE_TO_EDGE"
        vor.inputs["Scale"].default_value = g["scale"]
        Lk(pos, vor.inputs["Vector"])
        cramp = N.new("ShaderNodeMapRange")
        cramp.clamp = True
        cramp.inputs["From Min"].default_value = 0.0
        cramp.inputs["From Max"].default_value = 0.035
        Lk(vor.outputs["Distance"], cramp.inputs["Value"])
        vor2 = N.new("ShaderNodeTexVoronoi")   # tiap lempeng sedikit beda terang (bukan beda warna)
        vor2.inputs["Scale"].default_value = g["scale"]
        Lk(pos, vor2.inputs["Vector"])
        bw = N.new("ShaderNodeRGBToBW")
        Lk(vor2.outputs["Color"], bw.inputs[0])
        tv = N.new("ShaderNodeMapRange")
        tv.inputs["To Min"].default_value = 0.8
        tv.inputs["To Max"].default_value = 1.12
        Lk(bw.outputs[0], tv.inputs["Value"])
        tint = N.new("ShaderNodeMix")
        tint.data_type, tint.blend_type = "RGBA", "MULTIPLY"
        tint.inputs[0].default_value = 1.0
        Lk(col, tint.inputs[6])
        Lk(tv.outputs["Result"], tint.inputs[7])
        cmix = N.new("ShaderNodeMix")
        cmix.data_type = "RGBA"
        Lk(cramp.outputs["Result"], cmix.inputs[0])
        cmix.inputs[6].default_value = lin(g["crack"])
        Lk(tint.outputs[2], cmix.inputs[7])
        col = cmix.outputs[2]      # tonjolan hanya dari butiran halus (tonjolan retakan 3x lebih berat dirender)
    if g.get("water"):
        w = N.new("ShaderNodeTexNoise")
        w.inputs["Scale"].default_value = 0.9
        w.inputs["Detail"].default_value = 4.0
        mp = N.new("ShaderNodeMapping")
        mp.inputs["Scale"].default_value = (1.0, 0.4, 1.0)
        Lk(pos, mp.inputs["Vector"])
        Lk(mp.outputs["Vector"], w.inputs["Vector"])
        _flow(nt, mp, 0.3, 0.1)
        hgt, bstr, bdist, rough = w.outputs["Fac"], 0.55, 0.25, 0.07
    if wet:
        rough = min(rough, 0.56)
    sh = _principled(nt, rough, 0.0, 0.9 if g.get("water") else (0.5 if wet else 0.3))
    Lk(col, sh.inputs["Base Color"])
    bump = N.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = bstr
    bump.inputs["Distance"].default_value = bdist
    Lk(hgt, bump.inputs["Height"])
    Lk(bump.outputs["Normal"], sh.inputs["Normal"])
    return _finish(m, nt, sh.outputs[0])


# ------------------------------------------------------------------ bahan kartun (khusus TOKOH: warna rata
# bertingkat + garis tepi, sama seperti tampilan tokoh sebelumnya; benda & latar memakai bahan realistis di atas)
def _fog_cel(nt, shaded):
    N, Lk = nt.nodes, nt.links.new
    cam = N.new("ShaderNodeCameraData")
    mr = N.new("ShaderNodeMapRange")
    mr.clamp = True
    mr.inputs["From Min"].default_value = FOG[0]
    mr.inputs["From Max"].default_value = FOG[1]
    mr.inputs["To Min"].default_value = 0.0
    mr.inputs["To Max"].default_value = FOG[2]
    Lk(cam.outputs["View Distance"], mr.inputs["Value"])
    mix = N.new("ShaderNodeMix")
    mix.data_type, mix.blend_type = "RGBA", "MIX"
    Lk(mr.outputs["Result"], mix.inputs[0])
    Lk(shaded, mix.inputs[6])
    mix.inputs[7].default_value = lin(L["horizon"])
    return mix.outputs[2]


def _finish_cel(m, nt, color_socket):
    N, Lk = nt.nodes, nt.links.new
    emit = N.new("ShaderNodeEmission")
    out = N.new("ShaderNodeOutputMaterial")
    Lk(_fog_cel(nt, color_socket), emit.inputs["Color"])
    Lk(emit.outputs[0], out.inputs["Surface"])
    _aov(nt, tokoh=True)
    return m


def _toon_shade(nt, base_socket, normal_socket=None, skin=False, rim=False, soft=0.0):
    """Bayangan bertingkat (cel shading): cahaya Blender -> 3 tingkat warna -> dikali warna dasar."""
    N, Lk = nt.nodes, nt.links.new
    c_sh, c_mid = lin(L["shadow"]), lin(L["midt"])
    if skin:  # bayangan kulit dibuat hangat supaya kulit terang tidak tampak pucat/keabu-abuan
        c_sh, c_mid = _mixc(c_sh, lin("#d9a08f"), 0.7), _mixc(c_mid, lin("#f6ddd0"), 0.6)
    if soft:  # gaya datar: bayangan tipis saja, bentuk tetap terbaca tetapi warna terasa rata
        c_sh, c_mid = _mixc(c_sh, lin(L["lit"]), soft), _mixc(c_mid, lin(L["lit"]), min(1.0, soft + 0.25))
    diff = N.new("ShaderNodeBsdfDiffuse")
    diff.inputs["Color"].default_value = (1, 1, 1, 1)
    if normal_socket is not None:
        Lk(normal_socket, diff.inputs["Normal"])
    s2r = N.new("ShaderNodeShaderToRGB")
    Lk(diff.outputs[0], s2r.inputs[0])
    ramp = N.new("ShaderNodeValToRGB")
    cr = ramp.color_ramp
    cr.interpolation = "CONSTANT"
    cr.elements[0].position, cr.elements[0].color = 0.0, c_sh
    cr.elements[1].position, cr.elements[1].color = TH[1], lin(L["lit"])
    e = cr.elements.new(TH[0])
    e.color = c_mid
    Lk(s2r.outputs[0], ramp.inputs["Fac"])
    mul = N.new("ShaderNodeMix")
    mul.data_type, mul.blend_type = "RGBA", "MULTIPLY"
    mul.inputs[0].default_value = 1.0
    Lk(base_socket, mul.inputs[6])
    Lk(ramp.outputs["Color"], mul.inputs[7])
    if not rim:
        return mul.outputs[2]
    lw = N.new("ShaderNodeLayerWeight")   # kilau tipis di tepi bentuk: memberi kesan volume
    lw.inputs["Blend"].default_value = 0.22
    pw = N.new("ShaderNodeMath")
    pw.operation = "POWER"
    pw.inputs[1].default_value = 2.5
    Lk(lw.outputs["Facing"], pw.inputs[0])
    k = N.new("ShaderNodeMath")
    k.operation = "MULTIPLY"
    k.inputs[1].default_value = 0.16
    Lk(pw.outputs[0], k.inputs[0])
    add = N.new("ShaderNodeMix")
    add.data_type, add.blend_type = "RGBA", "SCREEN"
    Lk(k.outputs[0], add.inputs[0])
    Lk(mul.outputs[2], add.inputs[6])
    add.inputs[7].default_value = lin(L["lit"])
    return add.outputs[2]


def _rgb_cel(nt, hex_):
    n = nt.nodes.new("ShaderNodeRGB")
    n.outputs[0].default_value = lin(hex_)
    return n.outputs[0]


def toon_cel(hex_, skin=False, motif=None, hex2=None):
    if motif in (None, "polos"):
        motif = hex2 = None
    if GY and GY["bahan"] != "pbr":
        return tokoh_gaya(hex_, skin, motif, hex2)
    key = ("cel", hex_, skin, motif, hex2)
    if key not in MATS:
        m, nt = _new_mat(f"toon {hex_}")
        base = _motif(nt, hex_, hex2, motif, lin) if motif else _rgb_cel(nt, hex_)
        MATS[key] = _finish_cel(m, nt, _toon_shade(nt, base, skin=skin, rim=not DATAR, soft=0.45 if DATAR else 0.0))
    return MATS[key]


def flat_cel(hex_):
    """Warna rata tanpa bayangan (mata, mulut, kilau mata)."""
    key = ("flat_cel", hex_)
    if key not in MATS:
        m, nt = _new_mat(f"flat {hex_}")
        MATS[key] = _finish_cel(m, nt, _rgb_cel(nt, hex_))
    return MATS[key]


PASTEL = float(SPEC.get("_pastel", 0.14))   # gaya datar: seberapa jauh warna diangkat ke palet lembut


def pastel(hex_, bahan="cat"):
    """Gaya datar: warna sedikit lebih terang & lembut (palet animasi vektor); kaca jadi biru muda terang."""
    import colorsys
    try:
        h = str(hex_).lstrip("#")
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except (ValueError, TypeError):
        return "#888888"
    hh, ss, vv = colorsys.rgb_to_hsv(r, g, b)
    if bahan == "kaca":
        hh, ss, vv = (0.56, 0.3, 0.93) if ss < 0.15 else (hh, min(ss, 0.4), max(vv, 0.88))
    else:
        ss, vv = ss * (1 - 0.6 * PASTEL), vv + (1 - vv) * PASTEL
    r, g, b = colorsys.hsv_to_rgb(hh, ss, vv)
    return "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))


def datar(hex_, bahan="cat", motif=None, hex2=None):
    """Bahan gaya datar: satu warna rata (boleh bermotif) + bayangan tipis dua tingkat, tanpa tekstur."""
    key = ("datar", hex_, bahan, motif, hex2)
    if key not in MATS:
        m, nt = _new_mat(f"datar {bahan} {hex_}")
        c1 = pastel(hex_, bahan)
        base = _motif(nt, c1, pastel(hex2, bahan) if hex2 else hex2, motif, lin) if motif else _rgb_cel(nt, c1)
        MATS[key] = _finish_cel(m, nt, _toon_shade(nt, base, soft=float(SPEC.get("_lembut", 0.5))))
    return MATS[key]


def ground_datar(kind, g):
    """Tanah gaya datar: warna rata dengan bercak besar bertepi tegas (seperti potongan kertas)."""
    m, nt = _new_mat(f"tanah datar {kind}")
    N, Lk = nt.nodes, nt.links.new
    geo = N.new("ShaderNodeNewGeometry")
    n = N.new("ShaderNodeTexNoise")
    n.inputs["Scale"].default_value = 0.11
    n.inputs["Detail"].default_value = 0.0
    Lk(geo.outputs["Position"], n.inputs["Vector"])
    wet = bool(L.get("basah")) and not g.get("water") and kind != "salju"
    base = pastel(shade_hex(g["base"], 0.84) if wet else g["base"])
    ramp = N.new("ShaderNodeValToRGB")
    cr = ramp.color_ramp
    cr.interpolation = "CONSTANT"
    cr.elements[0].position, cr.elements[0].color = 0.0, lin(base)
    cr.elements[1].position, cr.elements[1].color = 0.57, lin(shade_hex(base, 0.93))
    Lk(n.outputs["Fac"], ramp.inputs["Fac"])
    return _finish_cel(m, nt, _toon_shade(nt, ramp.outputs["Color"], soft=float(SPEC.get("_lembut", 0.5))))


def line_mat():
    key = ("line",)
    if key not in MATS:
        m, nt = _new_mat("garis tepi")
        m.use_backface_culling = True
        if hasattr(m, "use_backface_culling_shadow"):  # garis tepi tidak membayangi badannya sendiri
            m.use_backface_culling_shadow = True
        MATS[key] = _finish_cel(m, nt, _rgb_cel(nt, L["line"]))
    return MATS[key]


if O is not None:
    O.FINISH = _finish


# ------------------------------------------------------------------ dunia: langit, matahari, tanah
AWAN = {   # waktu -> (batas bawah, batas atas derau awan, warna awan, kepekatan)
    "pagi": (0.5, 0.68, "#ffffff", 0.85), "siang": (0.52, 0.7, "#ffffff", 0.9), "senja": (0.5, 0.7, "#ffd9c4", 0.8),
    "malam": (0.58, 0.75, "#3a4470", 0.5), "mendung": (0.34, 0.56, "#c3c7cf", 0.95),
}


def _ke_hex(c):
    """Warna linear -> "#rrggbb"."""
    def s(x):
        x = min(1.0, max(0.0, float(x)))
        return 12.92 * x if x <= 0.0031308 else 1.055 * x ** (1 / 2.4) - 0.055
    return "#" + "".join(f"{int(round(s(v) * 255)):02x}" for v in c[:3])


def studio_preset(lok):
    """Preset cahaya studio foto: tanpa matahari (lampu studio dipasang studio_lights), latar polos `latar` yang
    sedikit lebih terang ke atas."""
    latar = str(lok.get("latar") or "")
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", latar):
        latar = "#e8e4f1"
    c = lin(latar)
    naik = lambda k: _ke_hex([v + (1.0 - v) * k for v in c[:3]])   # noqa: E731
    # Lantai polos harus menyatu dengan latar: lampu utamanya "matahari" berbayang lembut yang menerangi seluruh
    # lantai sama rata, dan kuatnya dipilih supaya lantai yang tidak terbayang persis sewarna latar
    # (albedo x (E sin(elev) / pi + ambien) = warna latar  ->  E = (1 - ambien) pi / sin(elev)).
    amb, elev = min(0.8, max(0.1, float(lok.get("ambien", 0.25)))), 56.0
    out = dict(elev=elev, azim=218, sun="#ffffff", energy=(1.0 - amb) * math.pi / math.sin(math.radians(elev)),
               top=naik(0.4), mid=naik(0.15), horizon=latar, glow=None, glow_dir=(0, 1, 0.5), ambient="#ffffff",
               amb=amb, sky=1.0, lit="#ffffff", midt="#e6e8ef", shadow="#8e97b9", line="#232838")
    if AIR:   # panggung air: cahaya utama dari lampu-lampu studio (air_lampu); matahari hanya pengisi lembut, dan air
        pal = air_palet(latar)    # yang jauh memudar ke warna latar di dekat cakrawala
        out.update(energy=0.9, horizon=pal["gelap"], top=pal["terang"], mid=latar)
    if BEBAS:  # panggung bebas: latar bawaan = gradasi lembut warna latar; kode panggung boleh menggantinya (P.latar)
        out.update(energy=0.9, horizon=mix_hex(latar, "#000000", 0.3), top=mix_hex(latar, "#ffffff", 0.4), mid=latar)
    return out


def air_palet(latar):
    """Warna panggung air dari satu warna latar: semuanya senada (seperti iklan kosmetik: serum biru di set biru).
    Latar yang terlalu pucat/kusam/gelap dibuat sedikit lebih berwarna dan bernada sedang: set air yang abu-abu tampak
    mati, dan air di set yang sangat gelap tidak terlihat."""
    import colorsys
    r_, g_, b_ = (int(latar.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4))
    h_, s_, v_ = colorsys.rgb_to_hsv(r_, g_, b_)
    if s_ > 0.03:     # abu-abu murni tetap abu-abu
        s_ = min(0.85, max(s_ * 1.3 + 0.08, 0.32))
    v_ = min(0.8, max(0.42, v_))
    latar = "#" + "".join(f"{int(round(x * 255)):02x}" for x in colorsys.hsv_to_rgb(h_, s_, v_))
    return {"latar": latar, "gelap": mix_hex(latar, "#000000", 0.42), "terang": mix_hex(latar, "#ffffff", 0.55),
            "air": mix_hex(latar, "#000000", 0.62), "podium_atas": mix_hex(latar, "#ffffff", 0.3),
            "podium_bawah": mix_hex(latar, "#ffffff", 0.88), "bola": mix_hex(latar, "#ffffff", 0.72)}


def build_air_world():
    """Dunia panggung air: gradasi lembut (gelap di cakrawala, terang ke atas) yang dilihat kamera DAN dipantulkan
    air serta dibiaskan bola-bola air, jadi seluruh adegan senada."""
    pal = air_palet(L["mid"])
    w = bpy.data.worlds.new("Panggung air")
    bpy.context.scene.world = w
    w.use_nodes = True
    N, Lk = w.node_tree.nodes, w.node_tree.links.new
    N.clear()
    tc = N.new("ShaderNodeTexCoord")
    nrm = N.new("ShaderNodeVectorMath")
    nrm.operation = "NORMALIZE"
    Lk(tc.outputs["Generated"], nrm.inputs[0])
    sep = N.new("ShaderNodeSeparateXYZ")
    Lk(nrm.outputs["Vector"], sep.inputs[0])
    mr = N.new("ShaderNodeMapRange")
    mr.inputs["From Min"].default_value = -0.05
    mr.inputs["From Max"].default_value = 0.7
    Lk(sep.outputs["Z"], mr.inputs["Value"])
    ramp = N.new("ShaderNodeValToRGB")
    cr = ramp.color_ramp
    cr.elements[0].position, cr.elements[0].color = 0.0, lin(pal["gelap"])
    cr.elements[1].position, cr.elements[1].color = 1.0, lin(pal["terang"])
    cr.elements.new(0.35).color = lin(pal["latar"])
    Lk(mr.outputs["Result"], ramp.inputs["Fac"])
    bg = N.new("ShaderNodeBackground")
    bg.inputs["Strength"].default_value = 1.0
    Lk(ramp.outputs["Color"], bg.inputs["Color"])
    out = N.new("ShaderNodeOutputWorld")
    Lk(bg.outputs[0], out.inputs["Surface"])


def build_studio_world():
    w = bpy.data.worlds.new("Studio")
    bpy.context.scene.world = w
    w.use_nodes = True
    nt = w.node_tree
    N, Lk = nt.nodes, nt.links.new
    N.clear()
    tc = N.new("ShaderNodeTexCoord")
    nrm = N.new("ShaderNodeVectorMath")
    nrm.operation = "NORMALIZE"
    Lk(tc.outputs["Generated"], nrm.inputs[0])
    sep = N.new("ShaderNodeSeparateXYZ")
    Lk(nrm.outputs["Vector"], sep.inputs[0])
    mr = N.new("ShaderNodeMapRange")
    mr.inputs["From Min"].default_value = 0.0
    mr.inputs["From Max"].default_value = 0.8
    Lk(sep.outputs["Z"], mr.inputs["Value"])
    ramp = N.new("ShaderNodeValToRGB")
    cr = ramp.color_ramp
    cr.elements[0].position, cr.elements[0].color = 0.0, lin(L["horizon"])
    cr.elements[1].position, cr.elements[1].color = 1.0, lin(L["top"])
    cr.elements.new(0.3).color = lin(L["mid"])
    Lk(mr.outputs["Result"], ramp.inputs["Fac"])
    bg_cam = N.new("ShaderNodeBackground")
    Lk(ramp.outputs["Color"], bg_cam.inputs["Color"])
    bg_cam.inputs["Strength"].default_value = L.get("sky", 1.0)
    bg_amb = N.new("ShaderNodeBackground")
    bg_amb.inputs["Color"].default_value = lin(L["ambient"])
    bg_amb.inputs["Strength"].default_value = L["amb"]
    lp = N.new("ShaderNodeLightPath")
    mix = N.new("ShaderNodeMixShader")
    Lk(lp.outputs["Is Camera Ray"], mix.inputs[0])
    Lk(bg_amb.outputs[0], mix.inputs[1])
    Lk(bg_cam.outputs[0], mix.inputs[2])
    out = N.new("ShaderNodeOutputWorld")
    Lk(mix.outputs[0], out.inputs["Surface"])


def studio_floor():
    """Lantai studio: polos sewarna latar, menangkap bayangan lembut, memudar ke latar di kejauhan (tanpa garis
    cakrawala). lokasi.lantai_kilap 0..1 = seberapa mengilap (pantulan benda di lantai)."""
    lok = SPEC.get("lokasi") or {}
    m, nt = _new_mat("lantai studio")
    kilap = min(1.0, max(0.0, float(lok.get("lantai_kilap", 0.25))))
    sh = _principled(nt, 1.0 - 0.8 * kilap, 0.0, 0.08 + 0.5 * kilap)
    sh.inputs["Base Color"].default_value = lin(L["horizon"])
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=300)
    make("Tanah", bm, _finish(m, nt, sh.outputs[0]), smooth_=False)


def studio_lights():
    """Lampu studio lembut di sekeliling benda: utama (kiri-depan-atas), pengisi (kanan-depan), tepi (belakang) dan
    atas. Ukuran dan jaraknya mengikuti ukuran susunan bendanya, jadi buah 5 cm dan lemari 2 m sama terangnya."""
    lok = SPEC.get("lokasi") or {}
    lo, hi = Vector((1e9, 1e9, 1e9)), Vector((-1e9, -1e9, -1e9))
    for th in {id(x): x for x in THINGS.values()}.values():
        b, r = th.base, max(float(th.r), 0.01)
        for k, (a, z) in enumerate(((b.x - r, b.x + r), (b.y - r, b.y + r), (b.z, b.z + max(float(th.h), 0.01)))):
            lo[k], hi[k] = min(lo[k], a), max(hi[k], z)
    if lo.x > hi.x:
        lo, hi = Vector((-0.5, -0.5, 0.0)), Vector((0.5, 0.5, 1.0))
    c = (lo + hi) / 2
    R = max(0.04, (hi - lo).length / 2)
    k = float(lok.get("terang", 1.0))
    # lampu aksen hanya menyinari BENDA-nya: lantai tetap persis sewarna latar (tanpa lingkaran terang di sekitar benda)
    kol = bpy.data.collections.new("penerima_lampu_studio")
    for th in {id(x): x for x in THINGS.values()}.values():
        for o in [th.ob, *th.ob.children_recursive]:
            if o.name not in kol.objects:
                kol.objects.link(o)
    for name, d, dist, size, pw, col in (
            ("Depan", (-0.5, -0.9, 0.42), 3.6, 3.0, 1.3, (1.0, 0.98, 0.95)),
            ("Pengisi", (0.95, -0.5, 0.3), 3.8, 3.2, 0.45, (0.95, 0.97, 1.0)),
            ("Tepi", (0.45, 0.9, 0.7), 3.4, 1.8, 2.0, (1.0, 1.0, 1.0))):
        ld = bpy.data.lights.new(name, type="AREA")
        ld.shape = "DISK"
        ld.size = size * R
        ld.energy = pw * (dist * R) ** 2 * k
        ld.color = col
        ob = bpy.data.objects.new(name, ld)
        COLL.objects.link(ob)
        dv = Vector(d).normalized()
        ob.location = c + dv * dist * R
        ob.rotation_mode = "QUATERNION"
        ob.rotation_quaternion = (-dv).to_track_quat("-Z", "Y")
        try:
            ob.light_linking.receiver_collection = kol
        except Exception as ex:   # noqa: BLE001
            info(f"studio: lampu aksen tidak bisa dibatasi ke bendanya ({ex!r})")


def build_world(nframes=0, fps=24):
    if SPACE:
        return build_space_world()
    if BEBAS:
        return panggung_dunia(L["horizon"], L["mid"], L["top"])
    if STUDIO:
        return build_air_world() if AIR else build_studio_world()
    w = bpy.data.worlds.new("Langit")
    bpy.context.scene.world = w
    w.use_nodes = True
    nt = w.node_tree
    N, Lk = nt.nodes, nt.links.new
    N.clear()
    tc = N.new("ShaderNodeTexCoord")
    nrm = N.new("ShaderNodeVectorMath")
    nrm.operation = "NORMALIZE"
    Lk(tc.outputs["Generated"], nrm.inputs[0])
    sep = N.new("ShaderNodeSeparateXYZ")
    Lk(nrm.outputs["Vector"], sep.inputs[0])
    mr = N.new("ShaderNodeMapRange")
    mr.inputs["From Min"].default_value = 0.0
    mr.inputs["From Max"].default_value = 0.65
    Lk(sep.outputs["Z"], mr.inputs["Value"])
    ramp = N.new("ShaderNodeValToRGB")
    cr = ramp.color_ramp
    cr.elements[0].position, cr.elements[0].color = 0.0, lin(L["horizon"])
    cr.elements[1].position, cr.elements[1].color = 1.0, lin(L["top"])
    cr.elements.new(0.28).color = lin(L["mid"])
    Lk(mr.outputs["Result"], ramp.inputs["Fac"])
    sky = ramp.outputs["Color"]
    if L.get("glow"):
        dot = N.new("ShaderNodeVectorMath")
        dot.operation = "DOT_PRODUCT"
        Lk(nrm.outputs["Vector"], dot.inputs[0])
        dot.inputs[1].default_value = Vector(L["glow_dir"]).normalized()
        g = N.new("ShaderNodeMapRange")
        g.inputs["From Min"].default_value = 0.6
        g.inputs["From Max"].default_value = 1.0
        Lk(dot.outputs["Value"], g.inputs["Value"])
        pw = N.new("ShaderNodeMath")
        pw.operation = "POWER"
        pw.inputs[1].default_value = 2.2
        Lk(g.outputs["Result"], pw.inputs[0])
        add = N.new("ShaderNodeMix")
        add.data_type, add.blend_type = "RGBA", "SCREEN"
        Lk(pw.outputs[0], add.inputs[0])
        Lk(sky, add.inputs[6])
        add.inputs[7].default_value = lin(L["glow"])
        sky = add.outputs[2]
    # awan: derau pada "bidang langit" (arah pandang diproyeksikan ke bidang datar di atas kepala)
    lo, hi, ccol, dens = L.get("awan") or AWAN.get((SPEC.get("lokasi") or {}).get("waktu"), AWAN["siang"])
    if DATAR or (GY and GY.get("awan")):   # awan seperti potongan kertas: tepi tegas
        lo, hi = (lo + hi) / 2 - 0.012, (lo + hi) / 2 + 0.012
    zc = N.new("ShaderNodeMath")
    zc.operation = "MAXIMUM"
    zc.inputs[1].default_value = 0.04
    Lk(sep.outputs["Z"], zc.inputs[0])
    dv = N.new("ShaderNodeVectorMath")
    dv.operation = "DIVIDE"
    cz = N.new("ShaderNodeCombineXYZ")
    for k in ("X", "Y", "Z"):
        Lk(zc.outputs[0], cz.inputs[k])
    Lk(nrm.outputs["Vector"], dv.inputs[0])
    Lk(cz.outputs[0], dv.inputs[1])
    cn = N.new("ShaderNodeTexNoise")
    cn.inputs["Scale"].default_value = 0.55
    cn.inputs["Detail"].default_value = 7.0
    cn.inputs["Roughness"].default_value = 0.58
    off = N.new("ShaderNodeVectorMath")
    off.operation = "ADD"
    off.inputs[1].default_value = (float(SPEC.get("benih", 7)) * 3.7, 11.0, 0.0)
    Lk(dv.outputs["Vector"], off.inputs[0])
    Lk(off.outputs["Vector"], cn.inputs["Vector"])
    cm = N.new("ShaderNodeMapRange")
    cm.clamp = True
    cm.interpolation_type = "SMOOTHSTEP"
    cm.inputs["From Min"].default_value = lo
    cm.inputs["From Max"].default_value = hi
    cm.inputs["To Max"].default_value = dens
    Lk(cn.outputs["Fac"], cm.inputs["Value"])
    hz = N.new("ShaderNodeMapRange")       # awan memudar di dekat cakrawala
    hz.clamp = True
    hz.inputs["From Min"].default_value = 0.03
    hz.inputs["From Max"].default_value = 0.22
    Lk(sep.outputs["Z"], hz.inputs["Value"])
    cf = N.new("ShaderNodeMath")
    cf.operation = "MULTIPLY"
    Lk(cm.outputs["Result"], cf.inputs[0])
    Lk(hz.outputs["Result"], cf.inputs[1])
    shade = N.new("ShaderNodeMapRange")    # bagian tebal awan sedikit lebih gelap (kesan volume)
    shade.clamp = True
    shade.inputs["From Min"].default_value = hi
    shade.inputs["From Max"].default_value = hi + 0.2
    shade.inputs["To Min"].default_value = 1.0
    shade.inputs["To Max"].default_value = 0.72
    Lk(cn.outputs["Fac"], shade.inputs["Value"])
    cc = N.new("ShaderNodeMix")
    cc.data_type, cc.blend_type = "RGBA", "MULTIPLY"
    cc.inputs[0].default_value = 1.0
    cc.inputs[6].default_value = lin(ccol)
    Lk(shade.outputs["Result"], cc.inputs[7])
    cmix = N.new("ShaderNodeMix")
    cmix.data_type = "RGBA"
    Lk(cf.outputs[0], cmix.inputs[0])
    Lk(sky, cmix.inputs[6])
    Lk(cc.outputs[2], cmix.inputs[7])
    sky = cmix.outputs[2]
    bg_cam = N.new("ShaderNodeBackground")
    Lk(sky, bg_cam.inputs["Color"])
    bg_cam.inputs["Strength"].default_value = L.get("sky", 1.0)
    bg_amb = N.new("ShaderNodeBackground")       # cahaya langit pada benda: warna langit rata (stabil, tanpa bising)
    bg_amb.inputs["Color"].default_value = lin(L["ambient"])
    bg_amb.inputs["Strength"].default_value = L["amb"]
    lp = N.new("ShaderNodeLightPath")
    mix = N.new("ShaderNodeMixShader")
    Lk(lp.outputs["Is Camera Ray"], mix.inputs[0])
    Lk(bg_amb.outputs[0], mix.inputs[1])
    Lk(bg_cam.outputs[0], mix.inputs[2])
    out = N.new("ShaderNodeOutputWorld")
    Lk(mix.outputs[0], out.inputs["Surface"])
    if nframes > 1:   # awan berarak pelan searah angin (kencang saat berangin/badai): langit tidak pernah diam
        try:
            sock = off.inputs[1]
            x, y, _z = sock.default_value
            step = 0.006 * float(L.get("angin", 1.0)) * nframes / fps
            sock.keyframe_insert("default_value", frame=1)
            sock.default_value = (x - step, y - 0.3 * step, 0.0)
            sock.keyframe_insert("default_value", frame=nframes + 1)
            for fc in _fcurves(nt):
                for kp in fc.keyframe_points:
                    kp.interpolation = "LINEAR"
        except Exception as e:   # noqa: BLE001 - langit diam lebih baik daripada render gagal
            warn(f"awan tidak bisa digerakkan: {e!r}")


def build_sun():
    ld = bpy.data.lights.new("Matahari", type="SUN")
    ld.energy = L["energy"]
    ld.color = lin(L["sun"])[:3]
    ld.angle = math.radians(float(SPEC.get("_sun_angle", Q["sun_angle"])))
    if STUDIO:   # lampu utama studio: bayangan lembut
        ld.angle = math.radians(min(60.0, max(2.0, float((SPEC.get("lokasi") or {}).get("lembut", 14.0)))))
    if GY:
        ld.angle = min(math.radians(40.0), ld.angle * GY.get("sun_k", 1.0))
    ob = bpy.data.objects.new("Matahari", ld)
    COLL.objects.link(ob)
    e, a = math.radians(L["elev"]), math.radians(L["azim"])
    d_from = Vector((math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), math.sin(e)))
    ob.rotation_mode = "QUATERNION"
    ob.rotation_quaternion = (-d_from).to_track_quat("-Z", "Y")


def build_ground(kind):
    if AIR or BEBAS:   # panggung air / bebas: lantainya dibangun setelah ukuran susunannya diketahui
        return None
    if STUDIO:
        return studio_floor()
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=300)
    make("Tanah", bm, ground_mat(kind), smooth_=False)


# ------------------------------------------------------------------ properti (benda)
def _rough(bm, amp, freq, seed=0.0, flatten=0.0):
    """Permukaan tak rata alami (batu, tajuk pohon, bukit): titik digeser derau sepanjang arah dari pusat."""
    from mathutils import noise
    off = Vector((seed * 13.1, seed * 7.7, seed * 3.3))
    for v in bm.verts:
        d = v.co.normalized() if v.co.length > 1e-6 else Vector((0, 0, 1))
        n = noise.noise(v.co * freq + off) + 0.5 * noise.noise(v.co * freq * 2.3 + off)
        v.co += d * (n * amp)
        if flatten and v.co.z < 0:
            v.co.z *= 1 - flatten
    return bm


def _tube(points, radii, seg=10):
    """Batang melengkung: rangkaian cincin di sepanjang titik-titik (batang & dahan pohon)."""
    bm = bmesh.new()
    rings = []
    for i, (p, r) in enumerate(zip(points, radii)):
        p = Vector(p)
        d = (Vector(points[min(i + 1, len(points) - 1)]) - Vector(points[max(i - 1, 0)])).normalized()
        q = d.to_track_quat("Z", "Y")
        rings.append([bm.verts.new(p + q @ Vector((math.cos(2 * math.pi * k / seg) * r, math.sin(2 * math.pi * k / seg) * r, 0)))
                      for k in range(seg)])
    for a, b in zip(rings, rings[1:]):
        for k in range(seg):
            j = (k + 1) % seg
            bm.faces.new((a[k], a[j], b[j], b[k]))
    bm.faces.new(list(reversed(rings[0])))
    bm.faces.new(rings[-1])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    return bm


def p_batu(nm, rng, sc, col, it):
    bm = _rough(bm_ico(1.0, 3), 0.3, 1.3, rng.uniform(0, 50))
    sx, sy, sz = (rng.uniform(0.7, 1.3) * 0.32 * sc, rng.uniform(0.7, 1.3) * 0.28 * sc,
                  rng.uniform(0.5, 0.9) * 0.22 * sc)
    bmesh.ops.scale(bm, vec=(sx, sy, sz), verts=bm.verts)
    return make(nm, bm, pbr(col or "#8d8279", "batu"), loc=(0, 0, sz * 0.4))


def p_tiang(nm, rng, sc, col, it):
    c = col or "#5d4838"
    wood, items = pbr(c, "kayu"), []
    items.append((move(bm_cone(0.095, 0.07, 5.6 * sc, 14), z=2.8 * sc), wood, True, 0))
    items.append((move(bm_box(1.5 * sc, 0.1, 0.1), z=5.05 * sc), wood, False, 0))
    items.append((move(rot(bm_box(0.9 * sc, 0.05, 0.05), y=0.6), x=0.3 * sc, z=4.75 * sc), wood, False, 0))
    for x in (-0.62, -0.3, 0.3, 0.62):
        items.append((move(bm_cone(0.035, 0.02, 0.1, 10), x=x * sc, z=5.15 * sc), pbr("#e6e0d2", "plastik"), True, 0))
        items.append((move(bm_cone(0.012, 0.012, 0.07, 6), x=x * sc, z=5.09 * sc), pbr("#3a3a3a", "besi"), True, 0))
    ob = make_merged(nm, items)
    ob.rotation_euler.y = rng.uniform(-0.04, 0.04)
    return ob


def _branches(rng, sc, h, n, items, wood, spread=(0.5, 1.0), ln=(0.8, 1.5), twigs=True):
    tips = []
    for i in range(n):
        a = rng.uniform(0, 2 * math.pi) if n > 3 else (i * 2 * math.pi / n + rng.uniform(-0.5, 0.5))
        tilt = rng.uniform(*spread)
        L_ = rng.uniform(*ln) * sc
        z0 = rng.uniform(0.5, 0.92) * h
        dx, dy, dz = math.cos(a) * math.sin(tilt), math.sin(a) * math.sin(tilt), math.cos(tilt)
        pts = [(0, 0, z0)]
        for k in range(1, 4):
            u = k / 3
            pts.append((dx * L_ * u, dy * L_ * u, z0 + dz * L_ * u + 0.12 * L_ * u * u))
        items.append((_tube(pts, [0.07 * sc, 0.055 * sc, 0.038 * sc, 0.018 * sc], 8), wood, True, 0))
        tips.append(Vector(pts[-1]))
        if twigs:
            for _ in range(2):
                b = Vector(pts[2])
                t = b + Vector((rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(0.3, 1))).normalized() * 0.45 * L_
                items.append((_tube([b, b.lerp(t, 0.5), t], [0.03 * sc, 0.02 * sc, 0.008 * sc], 6), wood, True, 0))
                tips.append(t)
    return tips


def p_pohon_mati(nm, rng, sc, col, it):
    c = col or "#4f4039"
    wood, items = pbr(c, "kayu"), []
    h = rng.uniform(2.6, 3.6) * sc
    bend = rng.uniform(-0.25, 0.25) * sc
    pts = [(0, 0, -0.1), (bend * 0.2, 0, h * 0.35), (bend * 0.7, bend * 0.2, h * 0.7), (bend, bend * 0.4, h)]
    items.append((_tube(pts, [0.2 * sc, 0.15 * sc, 0.1 * sc, 0.04 * sc], 12), wood, True, 0))
    _branches(rng, sc, h, rng.randint(4, 6), items, wood)
    return make_merged(nm, items)


def _leaves(items, clumps, rng, leaf, size=0.12, per=420):
    """Tajuk dari helai-helai daun: tiap gumpalan = inti gelap + ratusan helai di permukaannya (bukan bola polos)."""
    if DATAR or (GY and GY.get("tajuk")):   # tajuk pohon & semak: gumpalan polos (bukan ratusan helai daun)
        tones = [pbr(leaf, "daun"), pbr(shade_hex(leaf, 1.16), "daun"), pbr(shade_hex(leaf, 0.86), "daun")]
        for c, r in clumps:
            blob = _rough(bm_ico(1.0, 3 if GY else 2), 0.16, 1.5, rng.uniform(0, 90))
            bmesh.ops.scale(blob, vec=(r * 1.06, r * 1.06, r * 0.9), verts=blob.verts)
            items.append((move(blob, c.x, c.y, c.z), tones[rng.randrange(3)], True, 0))
        return
    tones = [pbr(leaf, "daun"), pbr(shade_hex(leaf, 1.3), "daun"), pbr(shade_hex(leaf, 0.72), "daun")]
    bms = [bmesh.new() for _ in tones]
    core = pbr(shade_hex(leaf, 0.62), "daun")
    for c, r in clumps:
        inner = _rough(bm_ico(1.0, 2), 0.25, 2.0, rng.uniform(0, 90))
        bmesh.ops.scale(inner, vec=(r * 0.86, r * 0.86, r * 0.7), verts=inner.verts)
        items.append((move(inner, c.x, c.y, c.z), core, True, 0))
        for _ in range(int(per * r * r / 0.5)):
            d = Vector((rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(-0.55, 1))).normalized()
            p = c + Vector((d.x * r, d.y * r, d.z * r * 0.8)) * rng.uniform(0.86, 1.12)
            nrm = (d + Vector((rng.uniform(-0.7, 0.7), rng.uniform(-0.7, 0.7), rng.uniform(-0.2, 0.9)))).normalized()
            u = nrm.orthogonal().normalized()
            u.rotate(Matrix.Rotation(rng.uniform(0, 6.283), 3, nrm))
            w = nrm.cross(u)
            sz = size * rng.uniform(0.7, 1.35)
            bm = bms[rng.randrange(len(bms))]
            try:
                bm.faces.new([bm.verts.new(p + u * sz * 0.55), bm.verts.new(p + w * sz * 0.3),
                              bm.verts.new(p - u * sz * 0.55), bm.verts.new(p - w * sz * 0.3)])
            except ValueError:
                pass
    for bm, mt in zip(bms, tones):
        items.append((bm, mt, False, 0))


def p_pohon(nm, rng, sc, col, it):
    wood, items = pbr("#5e4634", "kayu"), []
    h = rng.uniform(2.4, 3.2) * sc
    bend = rng.uniform(-0.2, 0.2) * sc
    pts = [(0, 0, -0.1), (bend * 0.3, 0, h * 0.4), (bend * 0.8, bend * 0.3, h * 0.8), (bend, bend * 0.5, h * 1.15)]
    items.append((_tube(pts, [0.24 * sc, 0.17 * sc, 0.13 * sc, 0.07 * sc], 12), wood, True, 0))
    tips = _branches(rng, sc, h, 5, items, wood, spread=(0.6, 1.15), ln=(1.0, 1.6), twigs=False)
    leaf = col or rng.choice(["#3f7a30", "#4a8636", "#3a6e2e"])
    centers = [t + Vector((0, 0, 0.2 * sc)) for t in tips] + [Vector((bend, bend * 0.5, h * 1.3))]
    for _ in range(6):
        b = rng.choice(centers)
        centers.append(b + Vector((rng.uniform(-0.75, 0.75), rng.uniform(-0.75, 0.75), rng.uniform(-0.15, 0.7))) * sc)
    _leaves(items, [(c, rng.uniform(0.6, 0.92) * sc) for c in centers], rng, leaf, size=0.13 * sc ** 0.5)
    return make_merged(nm, items)


def p_semak(nm, rng, sc, col, it):
    leaf, items = col or "#4d8a3a", []
    clumps = []
    for i in range(rng.randint(4, 6)):
        r = rng.uniform(0.26, 0.42) * sc
        clumps.append((Vector((rng.uniform(-0.4, 0.4) * sc, rng.uniform(-0.35, 0.35) * sc, r * 0.7)), r))
    _leaves(items, clumps, rng, leaf, size=0.07 * sc ** 0.5, per=700)
    return make_merged(nm, items)


def p_fondasi(nm, rng, sc, col, it):
    """Sisa tembok rumah: denah persegi dengan tembok rendah yang patah-patah."""
    c = col or "#a0978b"
    mat, items = pbr(c, "bata"), []
    w, d = rng.uniform(2.8, 4.6) * sc, rng.uniform(2.4, 3.9) * sc
    t = 0.2
    sides = [((0, -d / 2), (w, t)), ((0, d / 2), (w, t)), ((-w / 2, 0), (t, d)), ((w / 2, 0), (t, d))]
    for (cx, cy), (sx, sy) in sides:
        horizontal = sx > sy
        length = sx if horizontal else sy
        n = rng.randint(2, 4)
        seg = length / n
        for i in range(n):
            if rng.random() < 0.2:  # ada bagian yang hilang
                continue
            ln = seg * rng.uniform(0.75, 1.0)
            off = -length / 2 + seg * (i + 0.5)
            hgt = rng.uniform(0.15, 0.7) * sc
            bx, by = (ln, sy) if horizontal else (sx, ln)
            px, py = (cx + off, cy) if horizontal else (cx, cy + off)
            items.append((move(bm_box(bx, by, hgt), px, py, hgt / 2 - 0.02), mat, False, 0))
    for _ in range(6):      # puing di sekitar tembok
        s = rng.uniform(0.08, 0.2) * sc
        b = _rough(bm_ico(1.0, 2), 0.3, 1.5, rng.uniform(0, 50))
        bmesh.ops.scale(b, vec=(s, s, s * 0.6), verts=b.verts)
        items.append((move(b, rng.uniform(-w / 2, w / 2), rng.uniform(-d / 2, d / 2), s * 0.3), mat, True, 0))
    return make_merged(nm, items, bevel=0.012)


def p_rumah(nm, rng, sc, col, it):
    """Rumah sederhana: tembok berplester di atas umpak batu, atap genteng berlisplang, pintu & jendela berkusen."""
    items = []
    k_ = 1.0 if HUMAN else 0.88     # tokoh kartun lebih pendek daripada manusia realistis
    w, d, h = 4.4 * sc * k_, 3.6 * sc * k_, 2.7 * sc * k_
    sc = sc * k_
    wall = pbr(col or rng.choice(["#e9dcc3", "#d9c7a7", "#efe5d0", "#c9d6c1"]), "tembok")
    roof = pbr(it.get("atap") or rng.choice(["#a5452f", "#8c3b2a", "#7a4a35"]), "genteng")
    wood, frame, glass = pbr("#5b3a26", "kayu"), pbr("#6e4a30", "kayu"), pbr("#2c3d4a", "kaca")
    items.append((move(bm_box(w + 0.16, d + 0.16, 0.22 * sc), z=0.09 * sc), pbr("#8f8a82", "batu"), False, 0))
    items.append((move(bm_box(w, d, h), z=h / 2), wall, False, 0))
    rh = 1.25 * sc
    rb = bm_box(w * 1.16, d * 1.24, rh)
    for v in rb.verts:
        if v.co.z > 0:
            v.co.y = 0.0
    items.append((move(rb, z=h + rh / 2), roof, False, 0))
    items.append((move(bm_box(w * 1.18, 0.12, 0.1), z=h + rh + 0.02), pbr("#5a3528", "genteng"), False, 0))   # bubungan
    for sy_ in (-1, 1):                                                                                # lisplang
        items.append((move(bm_box(w * 1.17, 0.05, 0.14 * sc), y=sy_ * d * 0.62, z=h - 0.02), wood, False, 0))
    fy = -d / 2
    dw, dh = 0.92 * sc, 2.02 * sc
    items.append((move(bm_box(dw + 0.16, 0.1, dh + 0.1), y=fy - 0.01, z=dh / 2 + 0.03), frame, False, 0))
    items.append((move(bm_box(dw, 0.06, dh), y=fy - 0.05, z=dh / 2), wood, False, 0))
    for zz in (0.55, 1.3):
        items.append((move(bm_box(dw * 0.7, 0.02, 0.5 * sc), y=fy - 0.085, z=zz * sc), frame, False, 0))
    items.append((move(bm_sphere(0.035, seg=10, rings=6), x=dw * 0.36, y=fy - 0.1, z=1.0 * sc), pbr("#c9a23a", "emas"), True, 0))
    items.append((move(bm_box(dw + 0.5, 0.5, 0.12 * sc), y=fy - 0.3, z=0.06 * sc), pbr("#8f8a82", "batu"), False, 0))  # undakan
    for x in (-w * 0.3, w * 0.3):
        ww, wh, wz = 0.85 * sc, 0.95 * sc, 1.55 * sc
        items.append((move(bm_box(ww + 0.14, 0.09, wh + 0.14), x=x, y=fy - 0.01, z=wz), frame, False, 0))
        items.append((move(bm_box(ww, 0.04, wh), x=x, y=fy - 0.045, z=wz), glass, False, 0))
        items.append((move(bm_box(0.04, 0.05, wh), x=x, y=fy - 0.06, z=wz), frame, False, 0))
        items.append((move(bm_box(ww, 0.05, 0.04), x=x, y=fy - 0.06, z=wz), frame, False, 0))
        items.append((move(bm_box(ww + 0.24, 0.14, 0.05), x=x, y=fy - 0.05, z=wz - wh / 2 - 0.08), frame, False, 0))
    return make_merged(nm, items, bevel=0.015)


def p_pagar(nm, rng, sc, col, it):
    c = col or "#8a6a4a"
    wood, items = pbr(c, "papan"), []
    length = float(it.get("panjang", 4.0))
    n = max(2, int(length / 1.2) + 1)
    for i in range(n):
        x = -length / 2 + length * i / (n - 1)
        items.append((move(bm_box(0.1, 0.1, 1.1 * sc), x=x, z=0.55 * sc), wood, False, 0))
        cap = bm_box(0.1, 0.1, 0.06)
        for v in cap.verts:
            if v.co.z > 0:
                v.co.x *= 0.3
                v.co.y *= 0.3
        items.append((move(cap, x=x, z=1.13 * sc), wood, False, 0))
    for z in (0.4, 0.82):
        items.append((move(bm_box(length, 0.04, 0.1), y=-0.05, z=z * sc), wood, False, 0))
    np_ = max(2, int(length / 0.16))
    for i in range(np_):     # bilah tegak
        x = -length / 2 + length * (i + 0.5) / np_
        items.append((move(bm_box(0.09, 0.022, 0.92 * sc), x=x, y=-0.085, z=(0.5 + rng.uniform(-0.01, 0.01)) * sc), wood, False, 0))
    return make_merged(nm, items, bevel=0.006)


def p_bukit(nm, rng, sc, col, it):
    c = col or {"senja": "#7d6a5a", "malam": "#1d2547", "mendung": "#6f7b6a"}.get(SPEC.get("lokasi", {}).get("waktu"), "#6f8f5a")
    bm = _rough(bm_sphere(1.0, 1.0, 1.0, 48, 18), 0.16, 2.2, rng.uniform(0, 50))
    bmesh.ops.scale(bm, vec=(30 * sc, 14 * sc, 7 * sc), verts=bm.verts)
    return make(nm, bm, pbr(c, "tanah"))


def make_merged(name, items, parent=None, loc=(0, 0, 0), bevel=0.0):
    """Gabungkan banyak bagian menjadi SATU objek (jauh lebih ringan dirender).

    items: [(bmesh, material, halus, tebal_garis), ...] — posisi/rotasi sudah diterapkan ke bmesh.
    tebal_garis > 0 = garis tepi kartun (hanya dipakai tokoh); benda memakai 0.
    bevel > 0: tepi tajam ditumpulkan selebar itu (meter) supaya menangkap cahaya seperti benda nyata.
    """
    mats, out = [], bmesh.new()
    tmp = bpy.data.meshes.new("_tmp")
    for bm, mat, smooth_, line in items:
        bm.normal_update()
        if mat not in mats:
            mats.append(mat)
        idx = mats.index(mat)
        for f in bm.faces:
            f.material_index, f.smooth = idx, smooth_
        bm.to_mesh(tmp)
        out.from_mesh(tmp)
        if GY and line:
            line *= GY.get("garis_tokoh", 1.0)
        if line and line > 0:      # garis tepi kartun (hanya tokoh): cangkang terbalik sedikit lebih besar
            lm = line_mat()
            if lm not in mats:
                mats.append(lm)
            li = mats.index(lm)
            for v in bm.verts:
                v.co += v.normal * line
            bmesh.ops.reverse_faces(bm, faces=bm.faces[:])
            for f in bm.faces:
                f.material_index, f.smooth = li, True
            bm.to_mesh(tmp)
            out.from_mesh(tmp)
        bm.free()
    bpy.data.meshes.remove(tmp)
    me = bpy.data.meshes.new(name)
    out.to_mesh(me)
    out.free()
    for m in mats:
        me.materials.append(m)
    ob = bpy.data.objects.new(name, me)
    COLL.objects.link(ob)
    if parent:
        ob.parent = parent
    ob.location = loc
    if bevel > 0 and len(me.polygons) < 60000:
        md = ob.modifiers.new("Tepi", "BEVEL")
        md.width, md.segments = bevel, 2
        md.limit_method, md.angle_limit = "ANGLE", math.radians(38)
    return ob


def extent(ob):
    """Kotak pembatas (x0, x1, y0, y1, tinggi) sebuah objek beserta anaknya, di ruang objek itu sendiri (belum diputar)."""
    import numpy as np
    x0 = y0 = 1e9
    x1 = y1 = -1e9
    top = 0.05
    stack = [(ob, Matrix.LocRotScale(None, None, ob.scale))]
    kids = {}
    for o in bpy.data.objects:
        if o.parent is not None:
            kids.setdefault(o.parent.name, []).append(o)
    while stack:
        o, M = stack.pop()
        if o.type == "MESH" and len(o.data.vertices):
            co = np.empty(len(o.data.vertices) * 3, dtype=np.float32)
            o.data.vertices.foreach_get("co", co)
            co = co.reshape(-1, 3)
            mn, mx = co.min(0), co.max(0)
            for cx in (mn[0], mx[0]):
                for cy in (mn[1], mx[1]):
                    for cz in (mn[2], mx[2]):
                        p = M @ Vector((float(cx), float(cy), float(cz)))
                        x0, x1, y0, y1, top = min(x0, p.x), max(x1, p.x), min(y0, p.y), max(y1, p.y), max(top, p.z)
        for ch in kids.get(o.name, []):
            if "_isi_aset" in ch.keys():   # isi aset pengguna: ukurannya diwakili kotak ukurnya (lihat p_aset)
                continue
            stack.append((ch, M @ ch.matrix_basis))
    if x0 > x1:
        return -0.05, 0.05, -0.05, 0.05, top
    return x0, x1, y0, y1, top


def bounds(ob):
    """(jari-jari mendatar, tinggi) sebuah objek beserta anak-anaknya, relatif terhadap titik asalnya."""
    import numpy as np
    r, top = 0.05, 0.05
    stack = [(ob, Matrix.LocRotScale(None, ob.rotation_euler, ob.scale))]
    kids = {}
    for o in bpy.data.objects:
        if o.parent is not None:
            kids.setdefault(o.parent.name, []).append(o)
    while stack:
        o, M = stack.pop()
        if o.type == "MESH" and len(o.data.vertices):
            co = np.empty(len(o.data.vertices) * 3, dtype=np.float32)
            o.data.vertices.foreach_get("co", co)
            co = co.reshape(-1, 3)
            mn, mx = co.min(0), co.max(0)
            for cx in (mn[0], mx[0]):
                for cy in (mn[1], mx[1]):
                    for cz in (mn[2], mx[2]):
                        p = M @ Vector((float(cx), float(cy), float(cz)))
                        r, top = max(r, math.hypot(p.x, p.y)), max(top, p.z)
        for ch in kids.get(o.name, []):
            if "_isi_aset" in ch.keys():
                continue
            stack.append((ch, M @ ch.matrix_basis))
    return r, top


def p_rakitan(nm, rng, sc, col, it, spec):
    """Benda rakitan dari studio3d/props/<jenis>.json: susunan bentuk rancangan Claude, digabung jadi satu objek.

    Bentuk bebas: ekstrusi (profil [[x,z],..] + tebal ukuran y), putar (profil [[r,z],..] diputar di sumbu Z),
    lambung (penampang [[x,lebar,tinggi,z_bawah],..] + penampang_bentuk bulat|kotak|u); ukuran = pengali skala.
    Bentuk dasar: kotak|bola|silinder|kerucut|prisma|cincin dengan pos (titik tengah, meter, z=0 tanah,
    depan benda = -Y), ukuran [x,y,z], rotasi [x,y,z] derajat, warna.

    Bagian bergerak: spec["sendi"] = [{id, jenis (lihat SENDI), poros [x,y,z], sumbu x|y|z, ...}] dan tiap bagian
    boleh menyebut "sendi": "<id>". Bagian satu sendi digabung jadi satu objek berporos di `poros`, anak dari benda
    (atau dari sendi `induk`), lalu digerakkan otomatis oleh animate_joints (roda berputar sesuai jarak tempuh, kaki
    melangkah, kepala/ekor/telinga hidup). Benda tanpa `sendi` tetap satu objek seperti sebelumnya.
    """
    items = []
    words = f"{nm} {spec.get('id', '')} {spec.get('nama', '')} {spec.get('deskripsi', '')}"
    lo, hi = Vector((1e9, 1e9, 1e9)), Vector((-1e9, -1e9, -1e9))
    joints = {}   # sendi: bagian yang bergerak sendiri (roda, kaki, kepala, ekor, ...) -> objek terpisah berporos
    for j in spec.get("sendi") or []:
        try:
            jid, piv = str(j.get("id") or ""), Vector([float(v) for v in j["poros"]][:3])
        except (KeyError, TypeError, ValueError):
            continue
        if jid and j.get("jenis") in SENDI and len(piv) == 3:
            joints[jid] = dict(j, piv=piv, items=[])
    for i, part in enumerate(spec.get("bagian") or []):
        try:
            sx, sy, sz = (max(0.005, float(v)) for v in part.get("ukuran", [1, 1, 1]))
            px, py, pz = (float(v) for v in part.get("pos", [0, 0, 0]))
            rx, ry, rz = (math.radians(float(v)) for v in (part.get("rotasi") or [0, 0, 0]))
        except (TypeError, ValueError):
            continue
        shape = part.get("bentuk", "kotak")
        soft, free = True, shape in ("ekstrusi", "putar", "lambung")
        thin = 0.3 if free else min(sx, sy, sz)
        if shape == "ekstrusi":
            bm, soft = bm_extrude(part.get("profil") or [], sy), False
            sy = 1.0
        elif shape == "putar":
            bm = bm_lathe(part.get("profil") or [])
        elif shape == "lambung":
            bm = bm_loft(part.get("penampang") or [], part.get("penampang_bentuk") or "bulat")
        elif shape == "bola":
            bm = bm_sphere(0.5, seg=20, rings=10)
        elif shape == "silinder":
            bm = bm_cone(0.5, 0.5, 1.0, 20)
        elif shape == "kerucut":
            bm, soft = bm_cone(0.5, 0.5 * max(0.0, min(1.0, float(part.get("puncak") or 0))) + 0.001, 1.0, 20), False
        elif shape == "prisma":
            bm, soft = bm_box(1, 1, 1), False
            for v in bm.verts:
                if v.co.z > 0:
                    v.co.y = 0.0
        elif shape == "cincin":
            tube = max(0.02, min(0.45, sz / max(sx, sy)))
            bm = rot(bm_torus(0.5 - tube / 2, tube / 2, seg=24, seg_r=8), x=math.pi / 2)
            sz = max(sx, sy)
        else:
            bm, soft = bm_box(1, 1, 1), False
        bmesh.ops.scale(bm, vec=(sx, sy, sz), verts=bm.verts)
        rot(bm, rx, ry, rz)
        move(bm, px, py, pz)
        color = col if (col and i == 0) else part.get("warna", "#999999")
        bahan = part.get("bahan")
        if bahan not in BAHAN:
            bahan = guess_bahan(color, words)
        for v in bm.verts:
            for k in range(3):
                lo[k], hi[k] = min(lo[k], v.co[k]), max(hi[k], v.co[k])
        jt = joints.get(str(part.get("sendi") or ""))
        if jt is not None:      # bagian milik sendi: titik asalnya dipindah ke poros supaya berputar di situ
            move(bm, -jt["piv"].x, -jt["piv"].y, -jt["piv"].z)
            jt["items"].append((bm, pbr(color, bahan), soft, 0.0))
        else:
            items.append((bm, pbr(color, bahan), soft, 0.0))
    return _rakit(nm, items, joints, lo, hi, sc)


def p_kode(nm, rng, sc, col, it, spec):
    """Benda generasi 2 dari studio3d/props/<jenis>.json berkunci "kode": kode rancangan Claude yang memanggil kotak
    alat pemahat (pahat.py) -> bentuk organik halus dengan warna per titik (gradasi, noda), jauh lebih rinci daripada
    susunan bentuk dasar p_rakitan. Kodenya dibatasi kode_aman.py. Bagian bergerak memakai sendi yang sama
    (animate_joints). Kalau kodenya gagal dijalankan, kesalahannya dilaporkan ("KODE_GALAT") dan bagian yang sempat
    jadi tetap dipakai."""
    import zlib
    pid = str(spec.get("id") or it.get("jenis") or nm)
    pahat.pasang(alb=alb, bm_lathe=bm_lathe, bm_loft=bm_loft, bm_extrude=bm_extrude, coll=COLL, benda=benda_pustaka,
                 pipet=pipet_gambar, warna2=_warna2(spec))
    K = pahat.Alat(benih=zlib.crc32(pid.encode("utf-8")) % 100000)
    K._sumber = spec
    try:
        kode_aman.jalankan(spec.get("kode") or "", K, K._seed)
    except Exception as e:   # noqa: BLE001 - rancangan yang salah tidak boleh menggagalkan adegan
        import traceback
        line = next((f.lineno for f in reversed(traceback.extract_tb(e.__traceback__)) if f.filename == "<benda>"), 0)
        warn(f"KODE_GALAT {pid}: baris {line}: {type(e).__name__}: {str(e)[:400]}")
    for nama_g, px, py, ambil, hx in K._pipet[:40]:     # dilaporkan ke perancang (halaman Aset)
        info(f"PIPET {nama_g} ({px}, {py}) {ambil} = {hx}")
    joints = {}
    for j in K._joints:
        if j["id"] and j["jenis"] in SENDI and len(j["poros"]) == 3:
            joints[j["id"]] = dict(j, piv=Vector(j["poros"]), items=[])
    if SPEC.get("_catat_sendi"):   # halaman Aset: sendi yang dinyatakan rancangannya dicatat ke sendi.json
        try:
            OUT.mkdir(parents=True, exist_ok=True)
            (OUT / "sendi.json").write_text(json.dumps(
                [{"id": j["id"], "jenis": j["jenis"], "derajat": j.get("derajat"), "hz": j.get("hz"),
                  "induk": j.get("induk") or ""} for j in joints.values()], ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    _atur_sendi(joints, spec.get("atur"))
    items, tamu = [], {}
    lo, hi = Vector((1e9, 1e9, 1e9)), Vector((-1e9, -1e9, -1e9))
    for part in K._parts:
        bm = part["bm"]
        for v in bm.verts:
            for k in range(3):
                lo[k], hi[k] = min(lo[k], v.co[k]), max(hi[k], v.co[k])
        mat = None
        if part.get("gambar"):      # lembar bergambar: gambar pengguna ditempel apa adanya
            f = gambar_benda((benda_pustaka(part["dari"]) or {}) if part.get("dari") else spec, part["gambar"])
            if f is None:
                warn(f"gambar '{part['gambar']}' milik benda {pid} tidak ditemukan: lembarnya diberi warna polos")
            else:
                try:
                    mat = cetak_mat(f, part["kilap"])
                except Exception as e:   # noqa: BLE001
                    warn(f"gambar '{part['gambar']}' milik benda {pid} tidak bisa dimuat: {e!r}")
        if mat is None:
            mat = rinci(part["bahan"], part["kilap"], part["bintik"], part["skala"])
        jt = joints.get(part["sendi"])
        if KOREO and part.get("kel"):       # video produk: tiap aset yang ditempatkan jadi objek tersendiri
            tamu.setdefault(part["kel"], []).append((bm, mat, part["smooth"], 0.0))
        elif jt is not None:
            move(bm, -jt["piv"].x, -jt["piv"].y, -jt["piv"].z)
            jt["items"].append((bm, mat, part["smooth"], 0.0))
        else:
            items.append((bm, mat, part["smooth"], 0.0))
    if K._parts:
        info(f"UKURAN {pid}: lebar {hi.x - lo.x:.3f} dalam {hi.y - lo.y:.3f} tinggi {hi.z:.3f} alas_z {lo.z:.3f} m, "
             f"{len(K._parts)} bagian, {K._count + K._tamu} titik")
    if KOREO:
        ob = _rakit(nm, items, joints, lo, hi, sc, tepi=False, kosong=bool(tamu))
        koreo_pemain(ob, nm, pid, K, tamu)
        return ob
    return _rakit(nm, items, joints, lo, hi, sc, tepi=False)


def _atur_sendi(joints, atur):
    """Pengaturan gerak benda dari halaman Aset (kunci `atur` di berkas bendanya): {"diam": bool, "cepat": pengali
    kecepatan semua gerak, "sendi": {id: {"mati": bool, "kuat": pengali besar gerak, "cepat": pengali kecepatan}}}.
    Sendi yang dimatikan dilebur ke badan benda (tidak bergerak). Tanpa `atur` tidak ada yang berubah."""
    if not isinstance(atur, dict):
        return
    if atur.get("diam"):
        joints.clear()
        return
    semua = _num(atur.get("cepat"), 0.1, 5.0)
    per = atur.get("sendi") if isinstance(atur.get("sendi"), dict) else {}
    for jid in list(joints):
        a = per.get(jid) if isinstance(per.get(jid), dict) else {}
        if a.get("mati"):
            del joints[jid]
            continue
        joints[jid]["k_amp"] = _num(a.get("kuat"), 0.0, 4.0)
        joints[jid]["k_spd"] = semua * _num(a.get("cepat"), 0.1, 5.0)


def _num(v, lo, hi, default=1.0):
    """Angka pengaturan dari berkas (dibatasi lo..hi); isian kosong atau rusak = default."""
    if v is None or v == "" or isinstance(v, bool):
        return default
    try:
        return min(hi, max(lo, float(v)))
    except (TypeError, ValueError):
        return default


def _rakit(nm, items, joints, lo, hi, sc, tepi=True, kosong=False):
    """Satukan bagian-bagian benda rakitan menjadi objek (+ objek anak untuk tiap sendi yang bergerak)."""
    if not kosong and not items and not any(j["items"] for j in joints.values()):
        items.append((bm_box(0.3, 0.3, 0.3), pbr("#999999"), False, 0.0))
        lo, hi = Vector((-0.15,) * 3), Vector((0.15,) * 3)
    size = max(0.05, max(hi[k] - lo[k] for k in range(3)))
    bev = max(0.002, min(0.03, 0.006 * size ** 0.6)) if tepi else 0.0
    ob = make_merged(nm, items, bevel=bev)
    ob.scale = (sc, sc, sc)
    if joints:
        recs = {}

        def build(jid, depth=0):
            if jid in recs:
                return recs[jid]
            j = joints[jid]
            pid = str(j.get("induk") or "")
            par = build(pid, depth + 1) if (pid in joints and pid != jid and depth < 6) else None
            piv = j["piv"]
            ch = make_merged(f"{nm}.{jid}", j["items"], parent=par["ob"] if par else ob,
                             loc=piv - (par["piv"] if par else Vector((0, 0, 0))), bevel=bev)

            def num(key, default=0.0):
                try:
                    return float(j.get(key) or default)
                except (TypeError, ValueError):
                    return default

            try:
                tip = Vector([float(v) for v in (j.get("ujung") or [])][:3])
            except (TypeError, ValueError):
                tip = None
            recs[jid] = dict(id=jid, ob=ch, jenis=j["jenis"], piv=piv, ax="xyz".find(str(j.get("sumbu") or "y")[:1]),
                             radius=num("radius"), fase=num("fase"), deg=num("derajat"), hz=num("hz"),
                             ikut=str(j.get("ikut") or ""), par=par, loc0=ch.location.copy(),
                             tip=tip if tip is not None and len(tip) == 3 else None,
                             ka=float(j.get("k_amp", 1.0)), ks=float(j.get("k_spd", 1.0)))
            if recs[jid]["ax"] < 0:
                recs[jid]["ax"] = 1
            return recs[jid]

        for jid in joints:
            build(jid)
        JOINTED.append((ob, list(recs.values())))   # urutan: induk selalu lebih dulu daripada anaknya
    return ob


PROP_DIR = HERE / "props"
_PROP_CACHE = {}
# jenis sendi benda rakitan (lihat animate_joints). Semua digerakkan otomatis; naskah tidak perlu mengaturnya.
SENDI = ("roda", "engkol", "batang", "kaki", "betis", "kepala", "ekor", "telinga", "ayun", "putar", "naik_turun",
         "goyang", "riak")
JOINTED = []   # (objek benda, [catatan sendi]) semua benda rakitan yang punya bagian bergerak
PROPS = {"batu": p_batu, "tiang": p_tiang, "pohon_mati": p_pohon_mati, "pohon": p_pohon, "semak": p_semak,
         "fondasi": p_fondasi, "rumah": p_rumah, "pagar": p_pagar, "bukit": p_bukit}
NATURAL = ("batu", "pohon", "pohon_mati", "semak", "bukit")  # tanpa "depan": diputar acak


PAPAN = []   # papan gambar pengguna: dibuat selalu menghadap kamera setelah kamera ada (lihat face_camera)


def image_mat(kind):
    """Bahan gambar pengguna. Warnanya tampil APA ADANYA: memancar sendiri, jadi tidak ikut cahaya adegan, kabut
    jarak, maupun gaya gambar; sisi belakangnya tidak digambar (tidak pernah terlihat tercermin)."""
    key = ("gambar", kind)
    if key in MATS:
        return MATS[key]
    g = GAMBAR[kind]
    img = bpy.data.images.load(str(g["berkas"]), check_existing=True)
    m, nt = _new_mat(f"gambar {kind}")
    N, Lk = nt.nodes, nt.links.new
    tex = N.new("ShaderNodeTexImage")
    tex.image = img
    tex.extension = "EXTEND"
    tex.interpolation = "Cubic"
    em = N.new("ShaderNodeEmission")
    em.inputs["Strength"].default_value = 1.0
    Lk(tex.outputs["Color"], em.inputs["Color"])
    out = N.new("ShaderNodeOutputMaterial")
    pasca = bool(GY and GY.get("pasca"))
    if pasca:   # gaya berpascaolah: tandai gambar ini (AOV "asli") supaya kompositor mengembalikannya APA ADANYA
        av = N.new("ShaderNodeOutputAOV")
        av.aov_name = "asli"
        av.inputs["Value"].default_value = 1.0
    if g.get("alpha"):   # latar tembus pandang: hanya bendanya yang tampak (guntingan)
        tr = N.new("ShaderNodeBsdfTransparent")
        mix = N.new("ShaderNodeMixShader")
        Lk(tex.outputs["Alpha"], mix.inputs[0])
        Lk(tr.outputs[0], mix.inputs[1])
        Lk(em.outputs[0], mix.inputs[2])
        Lk(mix.outputs[0], out.inputs["Surface"])
        # bahan BLENDED tidak menulis AOV; di gaya berpascaolah dipakai DITHERED supaya tandanya ikut terekam
        for attr, val in (("surface_render_method", "DITHERED" if pasca else "BLENDED"),
                          ("blend_method", "HASHED" if pasca else "BLEND"),
                          ("use_transparency_overlap", False), ("show_transparent_back", False)):
            if hasattr(m, attr):
                try:
                    setattr(m, attr, val)
                except (TypeError, AttributeError):
                    pass
    else:
        Lk(em.outputs[0], out.inputs["Surface"])
    m.use_backface_culling = True
    MATS[key] = m
    return m


def p_gambar(nm, rng, sc, col, it):
    """Papan gambar milik pengguna (foto produk, logo, tangkapan layar). Gambarnya TIDAK PERNAH diubah: tidak
    dicerminkan, tidak diwarnai ulang (`warna` diabaikan), tidak ditarik atau dipotong (perbandingan sisinya tetap),
    dan papannya selalu menghadap kamera. skala 1 = tinggi ±1,6 m (gambar melebar: lebar ±2,2 m).
    Titik [x, y] = berdiri di tanah (gambar berlatar: di atas tiang; gambar berlatar tembus: berdiri sendiri seperti
    guntingan); titik [x, y, z] = melayang dengan tepi bawah di z."""
    kind = it.get("jenis")
    g = GAMBAR[kind]
    asp = float(g.get("w") or 1) / max(float(g.get("h") or 1), 1.0)
    if asp > 1.25:
        W = 2.2 * sc
        H = W / asp
    else:
        H = 1.6 * sc
        W = H * asp
    spots = it.get("di") or []
    spots = [spots] if spots and isinstance(spots[0], (int, float)) else list(spots)
    floating = bool(spots) and all(len(sp) > 2 and float(sp[2]) > 0.05 for sp in spots)
    alpha = bool(g.get("alpha"))
    z0 = 0.0 if (floating or alpha) else 0.42 * sc
    root = empty(nm)
    bm = bmesh.new()
    uv = bm.loops.layers.uv.new("UVMap")
    face = bm.faces.new([bm.verts.new(c) for c in ((-W / 2, 0.0, z0), (W / 2, 0.0, z0), (W / 2, 0.0, z0 + H),
                                                   (-W / 2, 0.0, z0 + H))])
    for loop, st_ in zip(face.loops, ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))):
        loop[uv].uv = st_       # kiri gambar = kiri layar: gambar tidak pernah tercermin
    pic = make(nm + ".gambar", bm, image_mat(kind), root, smooth_=False)
    try:
        pic.visible_shadow = False
    except AttributeError:
        pass
    if not alpha:               # papan putih di belakang gambar (+ tiang kalau berdiri di tanah)
        mg = 0.035 * max(W, H)
        parts = [(move(bm_box(W + 2 * mg, 0.03, H + 2 * mg), 0.0, 0.022, z0 + H / 2), pbr("#f6f5f1", "cat"), False, 0)]
        if not floating:
            parts.append((move(bm_box(0.07, 0.07, z0), 0.0, 0.05, z0 / 2), pbr("#3a3d45", "logam"), False, 0))
            parts.append((move(bm_cone(0.26 * sc, 0.3 * sc, 0.04, 24), 0.0, 0.05, 0.02), pbr("#3a3d45", "logam"), True, 0))
        make_merged(nm + ".papan", parts, root)
    root["_dim"] = (W / 2, z0 + H)
    root["_gbr"], root["_gbr_jenis"] = (W, H, z0), kind   # persegi gambarnya (untuk efek promosi)
    PAPAN.append(root)
    return root


def _berkas_aset(kind):
    """Berkas .blend sebuah aset; kalau berkasnya hilang, adegan dihentikan dengan pesan yang jelas."""
    p = Path(str(ASET[kind].get("berkas") or ""))
    if not p.is_file():
        raise RuntimeError(f"berkas aset '{kind}' tidak ditemukan ({p.name}). Aset itu tersimpan di folder film "
                           "(aset/); kalau terhapus, buat film baru dan unggah lagi asetnya.")
    return p


def p_aset(nm, rng, sc, col, it):
    """Aset Blender milik pengguna (berkas .blend buatan sendiri: produk, tokoh/maskot, benda). Asetnya TIDAK PERNAH
    diubah: bentuk, bahan, dan warnanya seperti di berkasnya (`warna` diabaikan, tidak ikut gaya gambar), tidak pernah
    dicerminkan; hanya diperbesar/diperkecil seragam, diletakkan, dan diputar di sumbu tegaknya. skala 1 = tinggi
    `tinggi` meter (dari berkasnya atau isian pengguna). Gerakan bawaan asetnya (kalau ada) terus diputar: "diam"
    sebagai dasar, "jalan" selama asetnya berpindah (`gerak`), dan gerakan bernama lewat aksi `animasi`."""
    import aset as AS
    kind = it.get("jenis")
    a = ASET[kind]
    _berkas_aset(kind)
    root, baru, actions = AS.muat(a, nm, COLL, float(a.get("tinggi") or 1.0) * sc, asli=bool(GY and GY.get("pasca")))
    nframes, fps = ANIM
    spots = it.get("di") or []
    awal = spots if spots and isinstance(spots[0], (int, float)) else (spots[0] if spots else None)
    for note in AS.gerakkan(baru, a, actions, it.get("aksi") or [], fps, max(int(nframes), 1), awal=awal,
                            tinggi=float(a.get("tinggi") or 1.0) * sc):
        warn(f"aset '{kind}': {note}")
    return root


def face_camera():
    """Papan gambar pengguna selalu menghadap kamera (berputar di sumbu tegaknya saja): gambarnya tidak pernah
    terlihat dari belakang (tercermin) atau dari sudut yang terlalu miring."""
    cam = bpy.context.scene.camera
    for ob in PAPAN:
        if cam.data.type == "ORTHO":   # kamera sejajar dari atas: papan menghadap kamera sepenuhnya (gambar tidak gepeng)
            c = ob.constraints.new("TRACK_TO")
            c.target = cam
            c.track_axis, c.up_axis = "TRACK_NEGATIVE_Y", "UP_Z"
            continue
        c = ob.constraints.new("LOCKED_TRACK")
        c.target = cam
        c.track_axis = "TRACK_NEGATIVE_Y"
        c.lock_axis = "LOCK_Z"


def prop_builder(kind):
    """Benda bawaan (fungsi p_*), gambar milik pengguna, atau benda rakitan dari koleksi props/."""
    if kind in GAMBAR:
        return p_gambar
    if kind in ASET:
        return p_aset
    if kind in PROPS:
        return _tipis(PROPS[kind]) if (GY and GY.get("garis") and kind in TIPIS) else PROPS[kind]
    if kind not in _PROP_CACHE:
        f = PROP_DIR / f"{kind}.json"
        _PROP_CACHE[kind] = json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
    spec = _PROP_CACHE[kind]
    if spec is None:
        return None
    if spec.get("kode"):   # generasi 2: kode pemahat
        return lambda nm, rng, sc, col, it: p_kode(nm, rng, sc, col, it, spec)
    return lambda nm, rng, sc, col, it: p_rakitan(nm, rng, sc, col, it, spec)


CLEAR = []   # (a, b, radius): jalur tokoh & garis pandang kamera yang harus bebas benda sebaran
FOOT = []    # (titik, radius): tapak benda & tokoh yang sudah ditempatkan (supaya tidak saling menimpa)
FLAT = []    # (titik, radius): alas datar (rel, jalan, lantai) — boleh diinjak tokoh & ditumpangi benda, tapi pohon tidak tumbuh di situ
MOVE = []    # (a, b, radius, id): lintasan benda bergerak (kereta lewat, perahu) — harus bebas figuran & benda sebaran
SOLID = []   # (id, [titik], radius): tapak benda padat per benda, untuk laporan pemeriksaan
THINGS = {}  # id -> Thing: benda yang bisa dibidik kamera / dihadap tokoh
REPORT = {"figuran": [], "peringatan": [], "serius": []}   # laporan pemeriksaan adegan -> laporan.json


def problem(msg, serious=False):
    """Catat masalah susunan adegan (masuk laporan.json; yang serius wajib diperbaiki sutradara)."""
    REPORT["serius" if serious else "peringatan"].append(msg)
    warn(("[SERIUS] " if serious else "") + msg)


def footprint(ob, p, facing):
    """Tapak benda sebagai deret lingkaran sepanjang sisi panjangnya -> ([titik], jari-jari, tinggi).

    Benda panjang (rel, kereta, pagar, perahu) TIDAK dianggap satu lingkaran raksasa, supaya tokoh dan benda lain
    tetap bisa ditempatkan tepat di sampingnya.
    """
    x0, x1, y0, y1, top = extent(ob)
    hx, hy = (x1 - x0) / 2, (y1 - y0) / 2
    c = Vector(((x0 + x1) / 2, (y0 + y1) / 2))
    r = max(0.05, min(hx, hy, 6.0))
    long_ = max(hx, hy) - r
    axis = Vector((1, 0)) if hx >= hy else Vector((0, 1))
    ca, sa = math.cos(facing), math.sin(facing)

    def world(v):
        return p + Vector((v.x * ca - v.y * sa, v.x * sa + v.y * ca))

    if long_ < 0.12:
        return [world(c)], r, top
    n = min(40, max(1, int(math.ceil(long_ / max(r * 0.9, 0.25)))))
    return [world(c + axis * (long_ * k / n)) for k in range(-n, n + 1)], r, top


def is_flat(kind, r, n_pts, top):
    """Alas datar yang boleh diinjak/ditumpangi (rel, jalan, lantai, karpet)? Tanda `alas` di rancangan benda menang."""
    spec = _PROP_CACHE.get(kind)
    if isinstance(spec, dict) and spec.get("alas") is not None:
        return bool(spec["alas"])
    return top < 0.5 and (r >= 0.75 or n_pts > 1)


def _hit(pts, r, k=0.9):
    """Tapak (deret lingkaran) menimpa benda padat lain? -> (titik sendiri, titik lain, jari-jari lain)."""
    for c in pts:
        for q, rq in FOOT:
            if (c - q).length < (r + rq) * k:
                return c, q, rq
    return None


def _dist_seg(p, a, b):
    ab = b - a
    if ab.length_squared < 1e-9:
        return (p - a).length
    u = max(0.0, min(1.0, (p - a).dot(ab) / ab.length_squared))
    return (p - (a + ab * u)).length


class Thing:
    """Benda di adegan. Bisa bergerak lewat `aksi`: gerak, putar, tumbang, goyang, muncul, hilang."""

    def __init__(self, ob, base, r, h, acts, facing):
        self.ob, self.base, self.r, self.h, self.w = ob, Vector(base), r, h, 2 * r
        self.name = ""
        self.acts = sorted(acts or [], key=lambda a: float(a.get("mulai", 0)))
        self.facing = facing
        self.s = h / 1.45  # supaya bisa diperlakukan seperti tokoh oleh kamera

    langkah = False   # True = aset tokoh milik pengguna: badannya menghadap arah jalannya selama `gerak`
    dibawa = None     # Bawaan: benda ini diangkat/dibawa seorang tokoh (letaknya dikunci oleh tokoh itu)

    def state(self, t):
        if self.dibawa is not None:
            ikut = _thing_dibawa(self, t)
            if ikut is not None:
                return ikut
        p, rz, tilt, sc, rock = self.base.copy(), 0.0, 0.0, 1.0, 0.0
        belok = None
        for a in self.acts:
            s, e = float(a.get("mulai", 0)), float(a.get("selesai", a.get("mulai", 0) + 1))
            u = 0.0 if t <= s else 1.0 if t >= e else (t - s) / max(e - s, 1e-3)
            kind = a.get("jenis")
            if kind == "gerak" and a.get("ke"):
                ke = list(a["ke"]) + [p.z] * (3 - len(a["ke"]))
                if self.langkah and (Vector(ke[:2]) - p.xy).length > 0.15:
                    # berbelok ke arah jalan di awal langkah, kembali ke arah semula setelah tiba (depan aset = -Y)
                    dasar = belok[0] if (belok and s - belok[1] < 0.5) else 0.0
                    th = math.atan2(ke[0] - p.x, -(ke[1] - p.y)) - self.facing
                    th = dasar + (th - dasar + math.pi) % (2 * math.pi) - math.pi
                    masuk = min(1.0, max(0.0, (t - s) / max(min(0.45, (e - s) * 0.3), 1e-3)))
                    rz += th * (smooth(masuk) - smooth(min(1.0, max(0.0, (t - e) / 0.45))))
                    belok = (th, e)
                p = p.lerp(Vector(ke[:3]), smooth(u) if a.get("halus", True) else u)
            elif kind == "putar":
                rz += math.radians(float(a.get("derajat", 360))) * u
            elif kind == "keliling" and len(a.get("ke") or []) >= 2:
                # mengorbit titik `ke` pada ketinggiannya sendiri, laju tetap (planet, bulan, satelit)
                ang = math.radians(float(a.get("derajat") or 360)) * u
                cx, cy = float(a["ke"][0]), float(a["ke"][1])
                dx, dy = p.x - cx, p.y - cy
                p = Vector((cx + dx * math.cos(ang) - dy * math.sin(ang), cy + dx * math.sin(ang) + dy * math.cos(ang), p.z))
            elif kind == "melambung" and a.get("ke") and u > 0:
                # ditendang: melayang, memantul makin rendah, lalu menggelinding melambat sampai berhenti di `ke`
                dst = Vector((float(a["ke"][0]), float(a["ke"][1]), p.z))
                x = 1 - (1 - u) ** 1.7
                H = float(a.get("tinggi") or 0.8)
                z = 0.0
                for x0, x1, hh in ((0.0, 0.55, H), (0.55, 0.8, 0.3 * H), (0.8, 0.9, 0.08 * H)):
                    if x0 <= x < x1:
                        f = (x - x0) / (x1 - x0)
                        z = 4 * hh * f * (1 - f)
                jarak = (dst.xy - p.xy).length * x
                d = dst.xy - p.xy
                p = p.lerp(dst, x) + Vector((0.0, 0.0, z))
                if d.length > 1e-4:   # berguling: berputar mengelilingi sumbu tegak lurus arah geraknya
                    rz = math.atan2(d.y, d.x) + math.pi / 2 - self.facing
                    tilt = jarak / max(0.03, float(a.get("jari") or 0.11))
            elif kind == "tumbang":   # roboh: pelan di awal, makin cepat (seperti pohon ditebang)
                tilt = math.radians(86) * min(1.0, u * u)
            elif kind == "goyang" and 0 < u < 1:
                rock = math.radians(float(a.get("derajat", 5))) * math.sin(2 * math.pi * 1.3 * t) * window(t, s, e, 0.3)
            elif kind == "muncul":    # membesar dari nol dengan sedikit pantulan
                sc *= 0.0 if u <= 0 else 1 + 2.70158 * (u - 1) ** 3 + 1.70158 * (u - 1) ** 2
            elif kind == "hilang":
                sc *= 1 - smooth(u)
        return p, rz, tilt, sc, rock

    dekat = None   # jarak kamera terdekat untuk benda ini (None = 1 m seperti biasa); diisi untuk aset kecil pengguna
    off = None   # tengah benda terhadap titik asalnya (diisi place_fixed): benda tak simetris tetap dibingkai di tengah
    wc = None    # garis tengah lingkaran yang memuat benda (lebar bingkai saat benda berputar)

    def pos(self, t):
        return self.state(t)[0].xy

    def mid(self, t):
        """Tengah benda di bidang tanah (bukan titik asalnya), mengikuti gerak dan putarannya."""
        p, rz, _tilt, _sc, _rock = self.state(t)
        if self.off is None:
            return p.xy
        a = self.facing + rz
        return p.xy + Vector((self.off.x * math.cos(a) - self.off.y * math.sin(a),
                              self.off.x * math.sin(a) + self.off.y * math.cos(a)))

    def z(self, t):
        return self.state(t)[0].z

    def animate(self, fps, nframes):
        if not self.acts or self.dibawa is not None:
            return
        k0 = self.ob.scale.x
        for f in range(1, nframes + 1):
            p, rz, tilt, sc, rock = self.state((f - 1) / fps)
            self.ob.location = p
            self.ob.rotation_euler = (tilt, rock, self.facing + rz)
            self.ob.scale = (k0 * max(sc, 1e-4),) * 3
            self.ob.keyframe_insert("location", frame=f)
            self.ob.keyframe_insert("rotation_euler", frame=f)
            self.ob.keyframe_insert("scale", frame=f)


def _noise(t, seed, hz=0.3):
    """Derau halus kira-kira -1..1 (tiga sinus tak sebanding): gerak kecil yang tidak terlihat berulang."""
    w = 2 * math.pi * hz * t
    return (math.sin(w + seed) + 0.6 * math.sin(2.17 * w + 1.7 * seed) + 0.35 * math.sin(4.31 * w + 2.9 * seed)) / 1.6


def _pulse(t, seed, gap=3.2, dur=0.32):
    """Kedutan sesekali (0..1): paling banyak satu lonjakan singkat per selang `gap` detik, pada saat acak."""
    k, out = math.floor(t / gap), 0.0
    for kk in (k - 1, k):
        r = random.Random(int(seed * 1000) + kk * 7919)
        if r.random() < 0.2:
            continue
        s = kk * gap + r.random() * (gap - dur)
        if s < t < s + dur:
            out = max(out, math.sin(math.pi * (t - s) / dur) ** 2)
    return out


STANCE = 0.62   # bagian satu siklus langkah saat kaki hewan menapak (jalan santai)
# nilai bawaan tiap jenis sendi (dipakai kalau rancangannya tidak mengisi): perlu diketahui supaya pengali dari
# halaman Aset (besar gerak / kecepatan) juga berlaku untuk sendi yang memakai nilai bawaan
_DEG0 = {"kaki": 20.0, "ayun": 15.0, "goyang": 6.0, "riak": 1.5, "betis": 32.0, "kepala": 4.0, "ekor": 14.0, "telinga": 24.0}
_HZ0 = {"putar": 0.5, "ayun": 0.8, "naik_turun": 0.8, "goyang": 0.5, "riak": 0.7}
_RAD0 = {"naik_turun": 0.05, "riak": 0.004}


def animate_joints(fps, nframes):
    """Gerakkan bagian bersendi semua benda rakitan, otomatis dari gerak bendanya sendiri (tanpa diatur naskah).

    roda: berputar tepat sesuai jarak tempuh (tidak tergelincir) | engkol: batang perangkai roda, ikut titik engkol
    roda `ikut` tanpa berputar | batang: batang piston, satu ujung di engkol roda `ikut`, ujung lain (`ujung`) meluncur
    mendatar | kaki: melangkah sesuai jarak tempuh, menapak tanpa meluncur, terangkat saat mengayun (`fase` 0..1 =
    urutan langkah) | betis: anak `kaki`, menekuk saat kaki mengayun | kepala: mengangguk mengikuti langkah + menoleh
    pelan saat diam | ekor: berayun + sesekali mengibas | telinga: sesekali berkedut | ayun/putar/naik_turun: gerak
    terus-menerus (bendera, lentera, kincir, baling-baling, piston). Benda yang diam tetap "hidup" (ekor, telinga).
    """
    import zlib
    dt = 1.0 / fps
    owner = {}
    for th in THINGS.values():
        owner[th.ob.name] = th
    for root, recs in JOINTED:
        try:
            name = root.name
        except ReferenceError:   # benda sebaran yang tidak mendapat tempat sudah dihapus
            continue
        th = owner.get(name)
        moving = th is not None and any(a.get("jenis") in ("gerak", "putar") for a in th.acts)
        k0 = max(abs(root.scale.x), 1e-3)
        seed = (zlib.crc32(name.encode("utf-8")) % 1000) * 0.0123
        by_id = {r["id"]: r for r in recs}
        legs = [r for r in recs if r["jenis"] == "kaki"]
        for r in recs:
            a = r["ax"]
            if r.get("ka", 1.0) != 1.0 or r.get("ks", 1.0) != 1.0:   # pengaturan halaman Aset: besar gerak, kecepatan
                r["deg"] = max(1e-6, (abs(r["deg"]) or _DEG0.get(r["jenis"], 0.0)) * r["ka"]) * (-1.0 if r["deg"] < 0 else 1.0)
                r["hz"] = (r["hz"] or _HZ0.get(r["jenis"], 0.0)) * r["ks"]
                if r["jenis"] in _RAD0:
                    r["radius"] = max(1e-6, (r["radius"] or _RAD0[r["jenis"]]) * r["ka"])
            r["dir"] = Vector((1.0, 0.0)) if a == 1 else Vector((0.0, -1.0)) if a == 0 else Vector((0.0, 0.0))
            r["seed"] = seed + r["piv"].x * 3.1 + r["piv"].y * 5.3 + r["piv"].z * 1.9
            if r["jenis"] == "kaki":
                r["L"] = r["radius"] if r["radius"] > 0.02 else max(0.1, r["piv"].z)
                r["A"] = math.radians(min(40.0, abs(r["deg"]) or 20.0))
                r["D"] = 2 * r["L"] * math.sin(r["A"]) / STANCE      # jarak tempuh satu siklus langkah
            elif r["jenis"] == "roda":
                r["R"] = r["radius"] if r["radius"] > 0.01 else max(0.05, r["piv"].z)
        ref = sum(r["D"] for r in legs) / len(legs) if legs else 1.2
        gdir = legs[0]["dir"] if legs else Vector((1.0, 0.0))
        order = sorted(recs, key=lambda r: r["jenis"] in ("engkol", "batang"))   # pengikut setelah rodanya
        dist, prev, amp = Vector((0.0, 0.0)), None, 0.0
        for f in range(1, nframes + 1):
            t = (f - 1) * dt
            speed = 0.0
            if moving:
                p, rz, _tilt, _sc, _rock = th.state(t)
                yaw = th.facing + rz
                if prev is not None:
                    d = p.xy - prev
                    c, s = math.cos(yaw), math.sin(yaw)
                    dl = Vector((d.x * c + d.y * s, -d.x * s + d.y * c)) / k0   # perpindahan di ruang benda
                    dist += dl
                    speed = dl.length / dt
                prev = p.xy.copy()
            amp += (min(1.0, speed / 0.15) - amp) * min(1.0, 7 * dt)
            gait = dist.dot(gdir) / ref
            for r in order:
                ob, kind, a, sd = r["ob"], r["jenis"], r["ax"], r["seed"]
                ks = r.get("ks", 1.0)
                rt, loc, moved = [0.0, 0.0, 0.0], r["loc0"].copy(), False
                if kind == "roda":
                    r["ang"] = dist.dot(r["dir"]) / r["R"]
                    rt[a] = r["ang"]
                elif kind == "putar":
                    rt[a] = 2 * math.pi * (r["hz"] or 0.5) * t
                elif kind == "ayun":
                    rt[a] = math.radians(r["deg"] or 15.0) * math.sin(2 * math.pi * ((r["hz"] or 0.8) * t + r["fase"]))
                elif kind == "naik_turun":
                    loc[a] += (r["radius"] or 0.05) * math.sin(2 * math.pi * ((r["hz"] or 0.8) * t + r["fase"]))
                    moved = True
                elif kind == "goyang":   # tertiup angin: daun, tangkai, kain, rambut (tak beraturan, tidak pernah diam)
                    A, hz = math.radians(r["deg"] or 6.0), (r["hz"] or 0.5)
                    rt[a] = A * (0.65 * _noise(t, sd, hz) + 0.35 * math.sin(2 * math.pi * (hz * 1.9 * t + r["fase"]) + sd))
                    b_ = (a + 1) % 3 if (a + 1) % 3 != 2 else (a + 2) % 3
                    rt[b_] = 0.45 * A * _noise(t, sd + 3.7, hz * 0.8)
                elif kind == "riak":     # permukaan cairan: naik-turun kecil dan sedikit miring bergantian
                    amp_, hz = (r["radius"] or 0.004), (r["hz"] or 0.7)
                    loc.z += amp_ * math.sin(2 * math.pi * (hz * t + r["fase"]))
                    rt[0] = math.radians(r["deg"] or 1.5) * _noise(t, sd, hz * 0.9)
                    rt[1] = math.radians(r["deg"] or 1.5) * _noise(t, sd + 5.1, hz * 0.7)
                    moved = True
                elif kind == "kaki":
                    u = (dist.dot(r["dir"]) / r["D"] + r["fase"]) % 1.0
                    sa = math.sin(r["A"])
                    if u < STANCE:      # menapak: telapak diam di tanah, badan maju melewatinya
                        ang, lift = math.asin(lerp(-sa, sa, u / STANCE)), 0.0
                    else:               # mengayun ke depan sambil terangkat
                        w = (u - STANCE) / (1 - STANCE)
                        ang, lift = math.asin(lerp(sa, -sa, smooth(w))), math.sin(math.pi * w)
                    ang *= amp
                    r["sw"] = lift * amp
                    rt[a] = ang
                    loc.z += -r["L"] * (1 - math.cos(ang)) + 0.075 * r["L"] * lift * amp
                    moved = True
                elif kind == "betis":
                    rt[a] = math.radians(r["deg"] or 32.0) * (r["par"].get("sw", 0.0) if r["par"] else 0.0)
                elif kind == "kepala":
                    A = math.radians(r["deg"] or 4.0)
                    tk = t * ks
                    rt[a] = A * (0.9 * amp * math.sin(4 * math.pi * gait) + (1 - 0.5 * amp) * _noise(tk, sd, 0.22))
                    if a != 2:
                        rt[2] = math.radians(5.0) * (1 - 0.7 * amp) * _noise(tk, sd + 4.0, 0.15)
                elif kind == "ekor":
                    A = math.radians(r["deg"] or 14.0)
                    tk = t * ks
                    side = 1.0 if math.sin(sd * 7.0 + math.floor(tk / 2.6)) > 0 else -1.0
                    rt[a] = A * (0.6 * math.sin(2 * math.pi * 0.55 * tk + sd) + 0.3 * math.sin(2 * math.pi * 1.37 * tk + 2 * sd)
                                 + 1.5 * side * _pulse(tk, sd, 2.6, 0.5))
                elif kind == "telinga":
                    rt[a] = math.radians(r["deg"] or 24.0) * _pulse(t * ks, sd, 2.9, 0.26)
                elif kind in ("engkol", "batang"):
                    w = by_id.get(r["ikut"])
                    if w is not None and w["jenis"] == "roda" and w["ax"] != 2:
                        wa = w["ax"]
                        e1 = Vector((1.0, 0.0, 0.0)) if wa == 1 else Vector((0.0, -1.0, 0.0))
                        e2 = Vector((0.0, 0.0, 1.0))
                        c0 = r["piv"] - w["piv"]
                        c1, c2 = c0.dot(e1), c0.dot(e2)
                        ca, sa = math.cos(w.get("ang", 0.0)), math.sin(w.get("ang", 0.0))
                        p1, p2 = c1 * ca + c2 * sa, -c1 * sa + c2 * ca      # titik engkol setelah roda berputar
                        loc += e1 * (p1 - c1) + e2 * (p2 - c2)
                        moved = True
                        if kind == "batang" and r["tip"] is not None:
                            u_ = r["tip"] - r["piv"]
                            u1, u2 = u_.dot(e1), u_.dot(e2)
                            h = c2 + u2                                     # ujung lain meluncur di ketinggian ini
                            dx = math.sqrt(max(u1 * u1 + u2 * u2 - (h - p2) ** 2, 1e-9)) * (1.0 if u1 >= 0 else -1.0)
                            rt[wa] = math.atan2(u2, u1) - math.atan2(h - p2, dx)
                ob.rotation_euler = rt
                ob.keyframe_insert("rotation_euler", frame=f)
                if moved:
                    ob.location = loc
                    ob.keyframe_insert("location", frame=f)


def _free_spot(p, r, avoid_paths=True, flat=True):
    """Titik kosong? flat=False: alas datar (rel, jalan) boleh ditempati (untuk tokoh/figuran)."""
    if any((p - q).length < (r + rq) * 0.85 for q, rq in FOOT):
        return False
    if any(_dist_seg(p, a, b) < rr + r for a, b, rr, _id in MOVE):
        return False
    if flat and any((p - q).length < (r + rq) * 0.85 for q, rq in FLAT):
        return False
    return not (avoid_paths and any(_dist_seg(p, a, b) < rr + r * 0.5 for a, b, rr in CLEAR))


def _remove(ob):
    for ch in list(ob.children):
        _remove(ch)
    bpy.data.objects.remove(ob, do_unlink=True)


def place_fixed(items, seed, actor_paths):
    """Benda dengan titik pasti (`di`). Yang saling menimpa atau menimpa jalur tokoh digeser menjauh."""
    for n, it in enumerate(items):
        if "di" not in it or not it["di"]:
            continue
        kind = it.get("jenis")
        fn = prop_builder(kind)
        if not fn:
            warn(f"benda '{kind}' belum ada di koleksi (studio3d/props) — dilewati")
            continue
        rng = random.Random(it.get("benih", seed * 100 + n))
        di = it["di"]
        spots = [di] if isinstance(di[0], (int, float)) else list(di)
        for i, sp in enumerate(spots):
            sc = it.get("skala", 1.0)
            sc = rng.uniform(*sc) if isinstance(sc, (list, tuple)) else float(sc)
            ob = fn(f"{kind}{n}_{i}", rng, sc, it.get("warna"), it)
            r, h = bounds(ob)
            if "_dim" in ob.keys():   # pembangun menetapkan ukuran intinya (bintang: tanpa pendarnya)
                r, h = float(ob["_dim"][0]), float(ob["_dim"][1])
            p = Vector((float(sp[0]), float(sp[1])))
            z = float(sp[2]) if len(sp) > 2 else 0.0
            facing = math.radians(it["putar"]) if "putar" in it else (rng.uniform(0, 6.283) if kind in NATURAL else 0.0)
            pts, rr, top = footprint(ob, p, facing)
            flat = is_flat(kind, rr, len(pts), top)
            acts = it.get("aksi") if i == 0 else None
            if kind in SWAYING and not acts:
                SWAY.append((ob, SWAYING[kind]))
            duduk_ = LATAR_V2 and bool(KATA_KURSI.search(f"{it.get('id') or ''} {kind}") or KATA_MEJA.search(
                f"{it.get('id') or ''} {kind}")) and any((p - q).length < 1.8 for q in DUDUK_TITIK)
            if kind not in FAR and z < 0.3 and not acts and not flat and (it.get("id") or kind) not in SASARAN \
                    and not duduk_:   # kursi & meja tokoh yang duduk ditata tata_kursi()
                for _ in range(40):  # geser menjauh sampai tidak menimpa benda padat lain / jalur tokoh
                    hit = _hit(pts, rr)
                    path = next(((a, b) for a, b in actor_paths if any(_dist_seg(c, a, b) < rr + 0.45 for c in pts)), None)
                    if hit:
                        c, q, rq = hit
                        d = (c - q) if (c - q).length > 1e-3 else Vector((1, 0))
                        step = d.normalized() * ((rr + rq) * 0.95 - (c - q).length + 0.03)
                    elif path and LATAR_V2:   # menjauh dari jalur tokoh (dulu selalu ke +y: bisa melompati tokohnya)
                        a_, b_ = path
                        c0 = min(pts, key=lambda c: _dist_seg(c, a_, b_))
                        ab = b_ - a_
                        u_ = 0.0 if ab.length_squared < 1e-9 else max(0.0, min(1.0, (c0 - a_).dot(ab) / ab.length_squared))
                        d = c0 - (a_ + ab * u_)
                        step = (d.normalized() if d.length > 1e-3 else Vector((0, 1))) * 0.35
                    elif path:
                        step = Vector((0, 0.35))
                    else:
                        break
                    p = p + step
                    pts = [c + step for c in pts]
            ob.location = (p.x, p.y, z)
            ob.rotation_euler.z = facing
            name = it.get("id") or kind
            if kind not in FAR:
                (FLAT if flat else FOOT).extend((c, rr) for c in pts)
                if not flat and z < 0.3 and not acts:
                    SOLID.append((name, pts, rr))
            cur = p
            for a in acts or []:   # lintasan benda bergerak harus tetap kosong
                if a.get("jenis") == "gerak" and a.get("ke"):
                    dst = v2(a["ke"])
                    if (dst - cur).length > 0.3 and (len(a["ke"]) < 3 or float(a["ke"][2]) < 1.5) and z < 1.5:
                        ext_ = (dst - cur).normalized() * max(0.0, max(r - rr, 0.0))
                        MOVE.append((cur - ext_, dst + ext_, rr, name))
                    cur = dst
            th = Thing(ob, (p.x, p.y, z), r, h, acts, facing)
            if kind in ASET and ASET[kind].get("peran") == "tokoh":
                th.langkah = True
            if kind in ASET and max(h, 2 * r) < 0.6:   # produk kecil: kamera boleh mendekat sampai bendanya terbaca
                th.dekat = max(0.25, 1.6 * max(h, 2 * r))
            th.name, th.fp, th.fr, th.flat = name, [c - p for c in pts], rr, flat
            th.kind = kind
            try:   # tengah & lebar sebenarnya (benda yang titik asalnya tidak di tengah: buah bertangkai, perahu berlayar)
                ex0, ex1, ey0, ey1, _top = extent(ob)
                th.off, th.wc = Vector(((ex0 + ex1) / 2, (ey0 + ey1) / 2)), math.hypot(ex1 - ex0, ey1 - ey0)
            except Exception:   # noqa: BLE001
                pass
            for key in ([it.get("id")] if i == 0 else []) + [f"{kind}" if i == 0 else None]:
                if key and key not in THINGS:
                    THINGS[key] = th
            THINGS[f"_p{n}_{i}"] = th


def place_scatter(items, seed):
    """Benda sebaran (`jumlah` + `area`): hanya di tempat kosong, tidak di jalur tokoh/pandangan kamera."""
    for n, it in enumerate(items):
        if not it.get("jumlah") or it.get("di"):
            continue
        kind = it.get("jenis")
        fn = prop_builder(kind)
        if not fn:
            warn(f"benda '{kind}' belum ada di koleksi (studio3d/props) — dilewati")
            continue
        rng = random.Random(it.get("benih", seed * 100 + n))
        x0, x1, y0, y1 = it.get("area", [-12, 12, 3, 30])
        grid = []
        if it.get("pola") == "baris":   # berbaris rapi (kebun, rak, deret kursi): petak teratur dengan sedikit geser
            jum = max(1, int(it["jumlah"]))
            w_, h_ = max(x1 - x0, 0.1), max(y1 - y0, 0.1)
            nx = max(1, round(math.sqrt(jum * w_ / h_)))
            ny = max(1, math.ceil(jum / nx))
            sx, sy = w_ / nx, h_ / ny
            grid = [Vector((x0 + (ix + 0.5) * sx + rng.uniform(-0.08, 0.08) * sx,
                            y0 + (iy + 0.5) * sy + rng.uniform(-0.08, 0.08) * sy))
                    for iy in range(ny) for ix in range(nx)][:jum]
        for i in range(int(it["jumlah"])):
            sc = it.get("skala", 1.0)
            sc = rng.uniform(*sc) if isinstance(sc, (list, tuple)) else float(sc)
            ob = fn(f"{kind}{n}_{i}", rng, sc, it.get("warna"), it)
            r, _h = bounds(ob)
            for _try in range(1 if grid else 40):
                p = grid[i] if grid else Vector((rng.uniform(x0, x1), rng.uniform(y0, y1)))
                if _free_spot(p, r * (0.6 if grid else 1.0)):
                    ob.location.x, ob.location.y = p.x, p.y
                    if SPACE:   # tidak ada tanah: benda sebaran melayang di ketinggian acak
                        ob.location.z = rng.uniform(2.0, 26.0)
                        ob.rotation_euler = (rng.uniform(0, 6.283), rng.uniform(0, 6.283), 0.0)
                    ob.rotation_euler.z = math.radians(it["putar"]) if "putar" in it else (
                        rng.uniform(0, 6.283) if kind in NATURAL else 0.0)
                    FOOT.append((p, min(r, 4.0)))
                    if kind in SWAYING:
                        SWAY.append((ob, SWAYING[kind]))
                    break
            else:
                _remove(ob)  # tidak ada tempat kosong: lebih baik tidak ada daripada bertumpuk


# ------------------------------------------------------------------ pengisi latar otomatis (detail)
DRESS = {
    "laut": dict(blades=(), n=0, pebble="#2a6f97", np=0),
    "rumput": dict(blades=("#5f9440", "#86b356", "#4c7f38"), n=420, pebble="#9a968c", np=25,
                   flowers=("#ffffff", "#ffd84d", "#ff8fb3", "#e8553d")),
    "tanah": dict(blades=("#8f9a52", "#b3a460", "#7c9448"), n=300, pebble="#7d6a58", np=110),
    "retak": dict(blades=("#b9a05c", "#9a8a4e"), n=120, pebble="#8d7257", np=110),
    "pasir": dict(blades=("#b9b06a", "#9aa05a"), n=150, pebble="#cdbb96", np=70),
    "batu": dict(blades=("#6f8f4a",), n=90, pebble="#77726c", np=80),
    "salju": dict(blades=(), n=0, pebble="#dfe6f2", np=40),
}


def dress(tanah, waktu, rng, cams=()):
    """Isi tanah dengan rumput/kerikil/bunga dan langit dengan awan supaya gambar tidak kosong."""
    d = DRESS.get(tanah) or DRESS["tanah"]
    wide = max(1.0, SENSOR_W / SENSOR_H)   # layar mendatar melihat ±1,8x lebih lebar: hiasan ikut melebar & bertambah

    def spot():
        for _try in range(6):   # rumput/kerikil tidak tumbuh menembus benda (rel, gerobak, rumah)
            y = -3.0 + 34.0 * rng.random() ** 1.7
            x = rng.uniform(-10, 10) * (0.45 + y / 40) * wide
            p = Vector((x, y))
            if (not any((p - q).length < rq for q, rq in FOOT) and not any((p - q).length < rq for q, rq in FLAT)
                    and not any((p - c).length < 1.5 for c in cams)):   # juga tidak tepat di depan lensa
                break
        return x, y

    items = []
    for ci, col in enumerate(d["blades"]):
        bm = bmesh.new()
        for _ in range(int(d["n"] * 2.2 * wide) // len(d["blades"])):
            x, y = spot()
            for _b in range(rng.randint(5, 8)):     # helai tipis yang melengkung (2 ruas), bukan segitiga lebar
                a, h, w = rng.uniform(0, 6.283), rng.uniform(0.07, 0.2), rng.uniform(0.004, 0.008)
                bx, by = x + rng.uniform(-0.06, 0.06), y + rng.uniform(-0.06, 0.06)
                dx, dy = math.cos(a) * w, math.sin(a) * w
                lean = (rng.uniform(-0.09, 0.09), rng.uniform(-0.09, 0.09))
                try:
                    v0, v1 = bm.verts.new((bx - dx, by - dy, 0)), bm.verts.new((bx + dx, by + dy, 0))
                    m0 = bm.verts.new((bx - dx * 0.6 + lean[0] * 0.35, by - dy * 0.6 + lean[1] * 0.35, h * 0.6))
                    m1 = bm.verts.new((bx + dx * 0.6 + lean[0] * 0.35, by + dy * 0.6 + lean[1] * 0.35, h * 0.6))
                    bm.faces.new((v0, v1, m1, m0))
                    bm.faces.new((m0, m1, bm.verts.new((bx + lean[0], by + lean[1], h))))
                except ValueError:
                    pass
        items.append((bm, pbr(col, "daun"), False, 0.0))
    bm = bmesh.new()
    tmp = bpy.data.meshes.new("_k")
    for _ in range(int(d["np"] * wide)):
        x, y = spot()
        s = rng.uniform(0.035, 0.1)
        b = bm_ico(1.0, 1)
        for v in b.verts:
            v.co *= 1 + rng.uniform(-0.2, 0.2)
        bmesh.ops.scale(b, vec=(s, s * rng.uniform(0.7, 1.2), s * 0.55), verts=b.verts)
        move(b, x, y, s * 0.2)
        b.to_mesh(tmp)
        bm.from_mesh(tmp)
        b.free()
    items.append((bm, pbr(d["pebble"], "batu"), True, 0.0))
    for col in d.get("flowers", ()):
        bm = bmesh.new()
        for _ in range(int(9 * wide)):
            x, y = spot()
            h = rng.uniform(0.08, 0.16)
            b = bm_ico(0.017, 1)
            move(b, x, y, h)
            b.to_mesh(tmp)
            bm.from_mesh(tmp)
            b.free()
            try:
                bm.faces.new((bm.verts.new((x - 0.003, y, 0)), bm.verts.new((x + 0.003, y, 0)), bm.verts.new((x, y, h))))
            except ValueError:
                pass
        items.append((bm, pbr(col, "kertas"), False, 0.0))
    make_merged("hiasan_tanah", items)

    bpy.data.meshes.remove(tmp)   # awan sekarang bagian dari langit (build_world)



# ------------------------------------------------------------------ penata latar (versi 2.38)
# Adegan dari naskah baru (latar_v 2): lokasi menyebut jenis tempatnya (`ruang` luar/dalam/kecil) dan isinya sendiri:
# `tabur` (taburan kecil di lantai yang dibuat di sini), `latar_belakang` (benda yang mengisi kejauhan ke arah mana pun
# kamera memandang) dan `latar_depan` (benda di dekat lensa pada bidikan dekat). Hanya yang disebut sutradara yang
# dipasang: kantor tidak pernah diberi rumput. Adegan lama (tanpa latar_v) tetap memakai dress() seperti dulu.
LATAR_V2 = int(SPEC.get("latar_v") or 1) >= 2
TABUR_N = {"rumput_tebal": 1100, "bunga_liar": 150, "daun_gugur": 650, "ranting": 80, "kerikil": 260,
           "gumpalan_tanah": 200, "lumut": 110, "jerami": 380, "sampah_kertas": 80}
TABUR_DALAM = ("sampah_kertas",)
TABUR_RUMPUT = {"rumput": ("#4f8a36", "#6ea447", "#3f7430", "#86b356"), "tanah": ("#6f8f3c", "#8f9a52", "#5f8636"),
                "pasir": ("#9aa05a", "#b9b06a"), "retak": ("#a49a55", "#8d8a4a"), "batu": ("#5f8a40", "#6f8f4a")}


def _ruang():
    r = (SPEC.get("lokasi") or {}).get("ruang")
    return r if r in ("luar", "dalam", "kecil") else "luar"


def _fokus_latar(actors, track):
    """Titik tempat cerita terjadi (jalur tokoh utama + titik pandang kamera) dan arah pandang kamera."""
    fokus = []
    for a in actors.values():
        if a.id.startswith("fig"):
            continue
        fokus += [Vector((p.x, p.y)) for p in a.path()]
    pandang = []
    for cam, look, _lens, _blur in track[::3]:
        fokus.append(look.xy.copy())
        if (look - cam).xy.length > 1e-3:
            pandang.append((cam.xy.copy(), look.xy.copy()))
    return fokus or [Vector((0.0, 1.5))], pandang


def _titik_tabur(rng, fokus, pandang, rad, jauh):
    """Satu titik taburan: di sekitar tempat cerita terjadi, atau di tanah yang terlihat ke arah pandang kamera."""
    p = fokus[0]
    for _try in range(8):
        if pandang and rng.random() < 0.45:
            c, l = rng.choice(pandang)
            d = l - c
            n = d.length or 1.0
            u = d / n
            t = rng.uniform(-0.88 * n, jauh)   # juga tanah di antara kamera dan sasaran (bawah gambar)
            p = l + u * t + Vector((-u.y, u.x)) * rng.gauss(0.0, 0.3 * (n + max(t, 0.0)) + 0.4)
        else:
            p = rng.choice(fokus) + Vector((rng.gauss(0.0, rad), rng.gauss(0.0, rad)))
        if (not any((p - q).length < rq * 0.9 for q, rq in FOOT) and not any((p - q).length < rq for q, rq in FLAT)
                # tidak tepat di depan lensa / di garis pandang (kamera rendah: rumput dekat lensa menutupi gambar)
                and not any((p - c).length < 0.6 or ((p - c).length < 1.3 and _dist_seg(p, c, l) < 0.2)
                            for c, l in pandang)):
            return p
    return None


def _prisma(bm, a, b, r):
    """Batang segitiga tipis dari titik a ke b (ranting, jerami)."""
    d = b - a
    if d.length < 1e-6:
        return
    u = d.normalized()
    s = u.cross(Vector((0.0, 0.0, 1.0)))
    s = s.normalized() if s.length > 1e-6 else Vector((1.0, 0.0, 0.0))
    t = u.cross(s).normalized()
    ring = [s * r * math.cos(k * 2.094) + t * r * math.sin(k * 2.094) for k in range(3)]
    va = [bm.verts.new(a + o) for o in ring]
    vb = [bm.verts.new(b + o) for o in ring]
    for k in range(3):
        try:
            bm.faces.new((va[k], va[(k + 1) % 3], vb[(k + 1) % 3], vb[k]))
        except ValueError:
            pass


def tabur(lok, rng, actors, track):
    """Taburan lantai yang DISEBUT lokasi (`tabur`), dipusatkan di tempat cerita terjadi dan ke arah pandang kamera.
    Di dalam ruangan hanya taburan yang masuk akal di dalam (TABUR_DALAM)."""
    ruang = _ruang()
    kinds = [k for k in (lok.get("tabur") or []) if k in TABUR_N]
    if ruang == "dalam":
        kinds = [k for k in kinds if k in TABUR_DALAM]
    if not kinds:
        return
    fokus, pandang = _fokus_latar(actors, track)
    rad, jauh = (3.2, 12.0) if ruang == "luar" else (1.6, 4.0)
    wide = max(1.0, SENSOR_W / SENSOR_H) ** 0.5
    k_n = 0.35 if ruang == "dalam" else (0.6 if ruang == "kecil" else 1.0)
    tmp = bpy.data.meshes.new("_tabur")
    items = []

    def titik():   # None = tidak ada tempat yang cocok (ruang sempit penuh benda): taburan itu dilewati
        for _k in range(6):
            p = _titik_tabur(rng, fokus, pandang, rad, jauh)
            if p is not None:
                return p
        return None

    def n_of(kind):
        return max(1, int(TABUR_N[kind] * wide * k_n))

    def ico_ke(bm, x, y, s, sz, sub=1, z=0.0):
        b = bm_ico(1.0, sub)
        for v in b.verts:
            v.co *= 1 + rng.uniform(-0.25, 0.25)
        bmesh.ops.scale(b, vec=(s, s * rng.uniform(0.7, 1.25), s * sz), verts=b.verts)
        move(b, x, y, s * sz * 0.35 + z)
        b.to_mesh(tmp)
        bm.from_mesh(tmp)
        b.free()

    for kind in kinds:
        if kind == "rumput_tebal":
            cols = TABUR_RUMPUT.get(lok.get("tanah")) or TABUR_RUMPUT["rumput"]
            per = n_of(kind) // len(cols)
            for col in cols:
                bm = bmesh.new()
                for _ in range(per):
                    p = titik()
                    if p is None:
                        continue
                    for _b in range(rng.randint(6, 10)):   # rumpun: helai melengkung 2 ruas
                        a, h, w = rng.uniform(0, 6.283), rng.uniform(0.09, 0.26), rng.uniform(0.004, 0.009)
                        bx, by = p.x + rng.uniform(-0.07, 0.07), p.y + rng.uniform(-0.07, 0.07)
                        dx, dy = math.cos(a) * w, math.sin(a) * w
                        lx, ly = rng.uniform(-0.11, 0.11), rng.uniform(-0.11, 0.11)
                        try:
                            v0, v1 = bm.verts.new((bx - dx, by - dy, 0)), bm.verts.new((bx + dx, by + dy, 0))
                            m0 = bm.verts.new((bx - dx * 0.6 + lx * 0.35, by - dy * 0.6 + ly * 0.35, h * 0.6))
                            m1 = bm.verts.new((bx + dx * 0.6 + lx * 0.35, by + dy * 0.6 + ly * 0.35, h * 0.6))
                            bm.faces.new((v0, v1, m1, m0))
                            bm.faces.new((m0, m1, bm.verts.new((bx + lx, by + ly, h))))
                        except ValueError:
                            pass
                items.append((bm, pbr(col, "daun"), False, 0.0))
        elif kind == "bunga_liar":
            for col in ("#ffffff", "#ffd84d", "#ff8fb3", "#e8553d", "#b98cf0"):
                bm = bmesh.new()
                for _ in range(n_of(kind) // 5):
                    p = titik()
                    if p is None:
                        continue
                    h = rng.uniform(0.08, 0.18)
                    ico_ke(bm, p.x, p.y, 0.02, 0.8, z=h)
                    try:
                        bm.faces.new((bm.verts.new((p.x - 0.003, p.y, 0)), bm.verts.new((p.x + 0.003, p.y, 0)),
                                      bm.verts.new((p.x, p.y, h))))
                    except ValueError:
                        pass
                items.append((bm, pbr(col, "kertas"), False, 0.0))
        elif kind == "daun_gugur":
            for col in ("#8a5a2b", "#b07a35", "#c9a245", "#6d4a2a", "#8f8a3c"):
                bm = bmesh.new()
                for _ in range(n_of(kind) // 5):
                    p = titik()
                    if p is None:
                        continue
                    ln, wd, a = rng.uniform(0.04, 0.1), 0.0, rng.uniform(0, 6.283)
                    wd = ln * rng.uniform(0.35, 0.55)
                    ca, sa = math.cos(a), math.sin(a)
                    pts = []
                    for k in range(8):   # daun lonjong yang sedikit melengkung (tepinya terangkat)
                        th = k * math.pi / 4
                        lx, ly = math.cos(th) * ln, math.sin(th) * wd
                        pts.append((p.x + lx * ca - ly * sa, p.y + lx * sa + ly * ca,
                                    0.004 + abs(math.sin(th)) * wd * 0.35 + rng.uniform(0, 0.004)))
                    try:
                        bm.faces.new([bm.verts.new(q) for q in pts])
                    except ValueError:
                        pass
                items.append((bm, pbr(col, "daun"), False, 0.0))
        elif kind in ("ranting", "jerami"):
            cols = ("#5e4630", "#7a5c3c", "#4a3826") if kind == "ranting" else ("#d8c070", "#c4a552", "#e6d48a")
            for col in cols:
                bm = bmesh.new()
                for _ in range(n_of(kind) // len(cols)):
                    p = titik()
                    if p is None:
                        continue
                    a = rng.uniform(0, 6.283)
                    ln = rng.uniform(0.15, 0.42) if kind == "ranting" else rng.uniform(0.08, 0.22)
                    r = rng.uniform(0.006, 0.013) if kind == "ranting" else rng.uniform(0.0015, 0.003)
                    a0 = Vector((p.x, p.y, r))
                    mid = a0 + Vector((math.cos(a), math.sin(a), 0.0)) * ln * 0.5
                    a2 = rng.uniform(-0.5, 0.5) + a
                    b0 = mid + Vector((math.cos(a2), math.sin(a2), 0.0)) * ln * 0.5
                    _prisma(bm, a0, mid, r)
                    _prisma(bm, mid, b0, r * 0.8)
                    if kind == "ranting" and rng.random() < 0.6:   # cabang kecil
                        a3 = a + rng.choice((-1, 1)) * rng.uniform(0.5, 1.0)
                        _prisma(bm, mid, mid + Vector((math.cos(a3), math.sin(a3), 0.01)) * ln * 0.3, r * 0.6)
                items.append((bm, pbr(col, "kayu" if kind == "ranting" else "jerami"), False, 0.0))
        elif kind in ("kerikil", "gumpalan_tanah", "lumut"):
            if kind == "kerikil":
                cols, bahan, sz, rr = ("#8b8378", "#a39a8c", "#6f675e"), "batu", 0.55, (0.02, 0.07)
            elif kind == "gumpalan_tanah":
                cols, bahan, sz, rr = ("#5a3f2a", "#6e4d33", "#4a3322"), "tanah", 0.45, (0.02, 0.06)
            else:
                cols, bahan, sz, rr = ("#4f6f2a", "#5f8a33", "#3e5a22"), "daun", 0.12, (0.06, 0.22)
            for col in cols:
                bm = bmesh.new()
                for _ in range(n_of(kind) // len(cols)):
                    p = titik()
                    if p is None:
                        continue
                    ico_ke(bm, p.x, p.y, rng.uniform(*rr), sz)
                items.append((bm, pbr(col, bahan), True, 0.0))
        elif kind == "sampah_kertas":
            for col, bahan in (("#f2efe6", "kertas"), ("#d9d2bf", "kertas"), ("#4f8fd6", "plastik"),
                               ("#e0533d", "plastik")):
                bm = bmesh.new()
                for _ in range(n_of(kind) // 4):
                    p = titik()
                    if p is None:
                        continue
                    ico_ke(bm, p.x, p.y, rng.uniform(0.025, 0.06), 0.7)
                items.append((bm, pbr(col, bahan), True, 0.0))
    HALUS[0] = True
    make_merged("tabur_lantai", items)
    HALUS[0] = False
    bpy.data.meshes.remove(tmp)


def _hadap_kamera(ob, p, cam, kind):
    if kind in NATURAL:
        ob.rotation_euler.z = random.Random(int(p.x * 131 + p.y * 977)).uniform(0, 6.283)
    else:   # sisi depan benda (-Y) menghadap kamera
        v = cam - p
        ob.rotation_euler.z = math.atan2(v.x, -v.y)


def _arah_shot(track):
    """[(kamera xy, titik pandang xy, arah satuan, jarak, lensa, f0, f1)] beberapa sampel per shot."""
    n = len(track)
    batas = sorted({1} | {c for c in CUTS if 1 < c <= n}) + [n + 1]
    out = []
    for f0, f1 in zip(batas, batas[1:]):
        for f in sorted({f0, max(f0, f1 - 1)} | set(range(f0, f1, 6))):   # tiap 6 frame: kamera yang berputar juga
            cam, look, lens, _b = track[f - 1]
            d = (look - cam).xy
            if d.length > 1e-3:
                out.append((cam.xy.copy(), look.xy.copy(), d.normalized(), (look - cam).length, lens, f0, f1))
    return out


GAGAL_LATAR = [0]


def latar_belakang(lok, track, seed, actors=None):
    """Isi kejauhan ke arah pandang setiap shot dengan benda `latar_belakang` (pohon, rumah, gedung, bukit ...),
    supaya tidak ada tanah atau langit kosong di belakang tokoh, juga saat kamera mengitari tokoh. Seperti set film:
    benda yang menghalangi pandangan shot LAIN hanya tampil di shot yang tidak terhalang olehnya. Di dalam ruangan
    tidak dipakai (dinding & perabot adalah benda lokasinya sendiri)."""
    ruang = _ruang()
    kinds = [k for k in (lok.get("latar_belakang") or []) if prop_builder(k)]
    if not kinds or ruang == "dalam" or SPACE or STUDIO:
        return
    rng = random.Random(seed * 7 + 3)
    dekat, jauh = (11.0, 42.0) if ruang == "luar" else (2.2, 9.0)
    n = len(track)
    batas = sorted({1} | {c for c in CUTS if 1 < c <= n}) + [n + 1]
    shots = list(zip(batas, batas[1:]))
    garis = [[(track[f - 1][0].xy.copy(), track[f - 1][1].xy.copy()) for f in sorted({f0, f1 - 1} | set(range(f0, f1, 6)))]
             for f0, f1 in shots]
    jalur = [(p, q) for a in (actors or {}).values() for p, q in zip(a.path(), a.path()[1:] or a.path())]
    # lebih jauh dari lingkaran kamera terjauh: tidak pernah berdiri di antara kamera mana pun dan sasarannya
    jangkau = min(max([(c - l).xy.length for c, l, _z, _b in track[::3]] or [4.0]), 20.0)
    placed, n_all, k_i = [], 0, 0
    for si, (cam, look, u, dist, lens, f0, f1) in enumerate(_arah_shot(track)):
        s_now = next(i for i, (g0, g1) in enumerate(shots) if g0 <= f0 < g1)
        half = math.atan(SENSOR_W / 2.0 / max(lens, 8.0)) * 1.15
        for _k in range(5):
            if n_all >= 130:
                return
            tengah = _k >= 3     # 2 dari 5: lapis tengah (di antara panggung dan kejauhan), hanya benda kecil
            kind = kinds[k_i % len(kinds)]
            k_i += 1
            ob = prop_builder(kind)(f"latar_{kind}_{n_all}", rng, rng.uniform(0.85, 1.2), None, {})
            r, _h = bounds(ob)
            if tengah and r > 2.5:
                _remove(ob)
                continue
            ok, sembunyi = False, []
            for _try in range(10):
                ang = rng.uniform(-half, half)
                dv = Vector((u.x * math.cos(ang) - u.y * math.sin(ang), u.x * math.sin(ang) + u.y * math.cos(ang)))
                if tengah:
                    lo, hi = dist + r + 2.0, dist + jangkau + r + 1.5
                else:
                    lo = max(dekat, dist + jangkau + r + (1.5 if ruang == "luar" else 0.5))
                    hi = max(jauh, lo + 12.0)
                p = cam + dv * rng.uniform(lo, hi)
                if (any((p - q).length < (r + rq) * 0.85 for q, rq in FOOT)
                        or any(_dist_seg(p, a_, b_) < rr + r for a_, b_, rr, _id in MOVE)
                        or any((p - q).length < (r + rq) * 0.85 for q, rq in FLAT)
                        or any(_dist_seg(p, a_, b_) < r + 1.0 for a_, b_ in jalur)
                        or any((p - q).length < (r + rq) * 0.9 for q, rq in placed)):
                    continue
                kena = [i for i, g in enumerate(garis) if any(_dist_seg(p, c_, l_) < r * 0.6 + 0.5 or
                                                              (p - c_).length < r + 1.5 for c_, l_ in g)]
                if s_now in kena or (tengah and kena):   # lapis tengah: tidak boleh menghalangi shot mana pun
                    continue
                ok, sembunyi = True, kena
                break
            if not ok:
                _remove(ob)
                GAGAL_LATAR[0] += 1
                continue
            ob.location.x, ob.location.y = p.x, p.y
            _hadap_kamera(ob, p, cam, kind)
            placed.append((p, r))
            if sembunyi:   # menghalangi shot lain: hanya tampil di shot yang tidak terhalang
                _tampak_di(ob, [shots[i] for i in range(len(shots)) if i not in sembunyi], n)
            else:
                FOOT.append((p, min(r, 4.0)))
            if kind in SWAYING:
                SWAY.append((ob, SWAYING[kind]))
            n_all += 1


def _tampak_di(ob, rentang, nframes):
    """Benda hanya tampil di rentang frame [(f0, f1), ...] (f1 tidak termasuk); di luar itu tersembunyi."""
    tampil = set()
    for f0, f1 in rentang:
        tampil.update(range(f0, f1))
    kunci, prev = [], None
    for f in range(1, nframes + 2):
        st = f in tampil
        if st != prev:
            kunci.append((f, not st))
            prev = st
    for o in [ob] + list(ob.children_recursive):
        for f, hide in kunci:
            o.hide_render = hide
            o.hide_viewport = hide
            o.keyframe_insert("hide_render", frame=f)
            o.keyframe_insert("hide_viewport", frame=f)
        if o.animation_data and o.animation_data.action:
            for fc in o.animation_data.action.fcurves:
                if fc.data_path in ("hide_render", "hide_viewport"):
                    for kp in fc.keyframe_points:
                        kp.interpolation = "CONSTANT"


def _tampak_hanya(ob, f0, f1):
    """Benda hanya tampil di frame f0..f1-1 (latar depan satu shot)."""
    for o in [ob] + list(ob.children_recursive):
        for f, hide in ((1, True), (f0, False), (f1, True)):
            if f < 1:
                continue
            o.hide_render = hide
            o.hide_viewport = hide
            o.keyframe_insert("hide_render", frame=f)
            o.keyframe_insert("hide_viewport", frame=f)
        if o.animation_data and o.animation_data.action:
            for fc in o.animation_data.action.fcurves:
                if fc.data_path in ("hide_render", "hide_viewport"):
                    for kp in fc.keyframe_points:
                        kp.interpolation = "CONSTANT"


def latar_depan(lok, track, actors, iso):
    """Bidikan dekat (detail/closeup/medium): satu benda `latar_depan` di tepi bawah gambar, dekat lensa, sebagai
    bingkai (seperti daun di depan kamera). Hanya tampil selama shot itu."""
    kinds = [k for k in (lok.get("latar_depan") or []) if prop_builder(k)]
    if not kinds or iso or SPACE or STUDIO:
        return
    n = len(track)
    batas = sorted({1} | {c for c in CUTS if 1 < c <= n}) + [n + 1]
    rng = random.Random(int(SPEC.get("benih", 7)) * 13 + 5)
    jalur = [p for a in actors.values() if not a.id.startswith("fig") for p in a.path()]
    for i, (f0, f1) in enumerate(zip(batas, batas[1:])):
        sh = SHOT_FRAME[f0 - 1] if len(SHOT_FRAME) >= f0 else {}
        if (sh or {}).get("bidikan") not in ("detail", "closeup", "medium") or (sh or {}).get("jenis") in ("atas",):
            continue
        fm = (f0 + f1) // 2
        cam, look, lens, _b = track[fm - 1]
        d = look - cam
        dist = d.length
        if dist < 0.6:
            continue
        uh = Vector((d.x, d.y))
        if uh.length < 1e-3:
            continue
        uh.normalize()
        kanan = Vector((uh.y, -uh.x))
        z_d = min(max(0.35 * dist, 0.55), 2.2)
        half_w, half_h = SENSOR_W / 2.0 / lens * z_d, SENSOR_H / 2.0 / lens * z_d
        side = rng.choice((-1.0, 1.0))
        p = cam.xy + uh * z_d + kanan * side * half_w * 0.8
        kind = kinds[i % len(kinds)]
        ob = prop_builder(kind)(f"depan_{kind}_{i}", rng, 1.0, None, {})
        r, h = bounds(ob)
        bawah = cam.z + d.z / dist * z_d - half_h          # tinggi tepi bawah gambar di kedalaman itu
        target = max(0.15, bawah + 0.5 * half_h)
        s = min(max(target / max(h, 0.05), 0.25), 3.0)
        ob.scale = (s, s, s)
        r *= s
        cams = [track[f - 1][0].xy for f in range(f0, f1, max(1, (f1 - f0) // 6))]
        if (any((p - c).length < r + 0.25 for c in cams) or any((p - q).length < r + 0.35 for q in jalur)):
            _remove(ob)
            continue
        ob.location.x, ob.location.y = p.x, p.y
        _hadap_kamera(ob, p, cam.xy, kind)
        _tampak_hanya(ob, f0, f1)
        if kind in SWAYING:
            SWAY.append((ob, SWAYING[kind]))


def _isi_layar(sc, cam, dg, nx=9, ny=14):
    """Bagian gambar yang berisi benda (bukan tanah polos / taburan lantai / langit), 0..1."""
    fr = [cam.matrix_world @ v for v in cam.data.view_frame(scene=sc)]   # kanan-atas, kanan-bawah, kiri-bawah, kiri-atas
    o = cam.matrix_world.translation
    zc = cam.matrix_world.to_quaternion() @ Vector((0.0, 0.0, -1.0))
    isi = n = 0
    for iy in range(ny):
        for ix in range(nx):
            fx, fy = (ix + 0.5) / nx, (iy + 0.5) / ny
            top = fr[3].lerp(fr[0], fx)
            bot = fr[2].lerp(fr[1], fx)
            q = top.lerp(bot, fy)
            if cam.data.type == "ORTHO":
                start, dirv = q - zc * 500.0, zc
            else:
                start, dirv = o, (q - o).normalized()
            hit, _loc, _n, _i, ob, _m = sc.ray_cast(dg, start, dirv, distance=1000.0)
            n += 1
            if hit and ob is not None and not ob.name.startswith(("Tanah", "tabur_lantai", "hiasan_tanah")):
                isi += 1
    return isi / max(n, 1)


# ------------------------------------------------------------------ tokoh
USIA = {"anak": (0.66, 1.16), "remaja": (0.85, 1.05), "dewasa": (1.0, 1.0), "lansia": (0.96, 1.0)}
BADAN = {"kurus": 0.84, "sedang": 1.0, "gemuk": 1.28}
_make = make


def shade_hex(hex_, k):
    """Warna lebih gelap (k < 1) atau lebih terang (k > 1)."""
    h = str(hex_).lstrip("#")
    try:
        c = [int(h[i:i + 2], 16) for i in (0, 2, 4)]
    except ValueError:
        return "#888888"
    c = [v * k if k <= 1 else v + (255 - v) * (k - 1) for v in c]
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(v))) for v in c)


def load_character(cid):
    p = CHAR_DIR / f"{cid}.json"
    if not p.exists():
        raise SystemExit(f"Tokoh '{cid}' tidak ada di {CHAR_DIR}")
    return json.loads(p.read_text(encoding="utf-8"))


def complete_spec(spec):
    """Desain tokoh di film lama belum punya `kelamin`/`ras`: ambil dari koleksi (id sama) bila ada."""
    if spec.get("kelamin") and spec.get("ras"):
        return spec
    p = CHAR_DIR / f"{spec.get('id')}.json"
    if p.exists():
        try:
            lib = json.loads(p.read_text(encoding="utf-8"))
            spec = dict(spec)
            for k in ("kelamin", "ras"):
                if not spec.get(k) and lib.get(k):
                    spec[k] = lib[k]
        except (OSError, ValueError):
            pass
    return spec


def bm_rings(rings, seg=24):
    """Badan dari tumpukan cincin superelips [(z, rx, ry, pangkat, geser_y), ...] dari bawah ke atas (ujung tertutup).

    pangkat 2 = elips; 2.5-3 = agak mengotak (dada/pinggul manusia, bukan bola).
    """
    bm = bmesh.new()
    loops = []
    for z, rx, ry, pw, oy in rings:
        e = 2.0 / pw
        loop = []
        for i in range(seg):
            a = 2 * math.pi * i / seg
            c, s_ = math.cos(a), math.sin(a)
            loop.append(bm.verts.new((rx * math.copysign(abs(c) ** e, c), ry * math.copysign(abs(s_) ** e, s_) + oy, z)))
        loops.append(loop)
    for a, b in zip(loops, loops[1:]):
        for i in range(seg):
            j = (i + 1) % seg
            bm.faces.new((a[i], a[j], b[j], b[i]))
    bot = bm.verts.new((0, rings[0][4], rings[0][0]))
    top = bm.verts.new((0, rings[-1][4], rings[-1][0]))
    for i in range(seg):
        j = (i + 1) % seg
        bm.faces.new((bot, loops[0][j], loops[0][i]))
        bm.faces.new((top, loops[-1][i], loops[-1][j]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    return bm


def _ring_at(rings, z):
    """(rx, ry, geser_y) badan pada ketinggian z (interpolasi antar-cincin)."""
    if z <= rings[0][0]:
        return rings[0][1], rings[0][2], rings[0][4]
    for a, b in zip(rings, rings[1:]):
        if z <= b[0]:
            u = (z - a[0]) / max(b[0] - a[0], 1e-6)
            return lerp(a[1], b[1], u), lerp(a[2], b[2], u), lerp(a[4], b[4], u)
    return rings[-1][1], rings[-1][2], rings[-1][4]


# proporsi tokoh (satuan meter untuk orang dewasa, sebelum dikali skala usia)
HIP = 0.62            # tinggi sendi pinggul dari tanah
L_THIGH, L_SHIN = 0.30, 0.27
L_UPPER, L_FORE = 0.235, 0.215
WAIST = 0.10          # pinggang (sendi dada) di atas pinggul
SHOULDER = 0.236      # bahu di atas pinggang
NECK = 0.34           # pangkal kepala di atas pinggang
CHAR_K = 0.94         # pengali ukuran seluruh tokoh: orang dewasa tetap sekitar 1,45 m
HEAD_K = 0.7167       # ukuran kepala & wajah dibanding rancangan lama (kepala lebih kecil: ±3,2 kepala per badan)
HEAD_D, HEAD_Z = 0.96, 1.07   # kepala lonjong: sedikit pipih depan-belakang, lebih tinggi daripada lebarnya


# ---- tokoh luwes (halaman Aset): bentuk kepala & proporsi badan bisa diatur, bagian pahatan bisa ditambahkan ----
# bentuk kepala: (lebar, tebal, tinggi dibanding kepala bawaan; pangkat 2 = bulat .. 4 = mengotak;
#                 penyempitan rahang (x, y); penyempitan ubun-ubun (x, y))
KEPALA = {
    "lonjong": (1.0, HEAD_D, HEAD_Z, 2.0, (0.18, 0.1), (0.0, 0.0)),
    "bulat": (1.08, 1.04, 1.0, 2.0, (0.05, 0.02), (0.0, 0.0)),
    "kotak": (1.0, 0.95, 1.0, 3.6, (0.04, 0.02), (0.02, 0.0)),
    "segitiga": (1.12, 0.96, 1.1, 2.2, (0.5, 0.24), (0.0, 0.0)),
    "panjang": (0.86, 0.92, 1.32, 2.2, (0.2, 0.1), (0.08, 0.02)),
    "lebar": (1.24, 0.98, 0.9, 2.4, (0.1, 0.05), (0.06, 0.0)),
    "pir": (1.1, 1.0, 1.06, 2.1, (-0.16, -0.06), (0.32, 0.16)),
    "telur": (0.98, 0.96, 1.16, 2.0, (0.32, 0.16), (0.06, 0.03)),
}
MATA = ("titik", "besar", "sipit", "bulat")
HIDUNG = ("kecil", "besar", "mancung", "bulat", "tanpa")
TELINGA = ("biasa", "besar", "lancip", "tanpa")
SEMBUNYI = ("kepala", "wajah", "rambut", "telinga", "hidung", "leher", "tangan", "sepatu")
LUWES = ("bentuk", "mata", "hidung", "telinga", "sembunyi", "pahatan", "gerak")
# sendi badan tempat bagian pahatan bisa ditempel (nama yang dipakai kode perancang)
SENDI_BADAN = ("pinggul", "dada", "leher", "kepala", "lengan_L", "lengan_R", "siku_L", "siku_R", "tangan_L", "tangan_R",
               "kaki_L", "kaki_R", "lutut_L", "lutut_R", "tumit_L", "tumit_R")
SENDI_TOKOH = ("ekor", "telinga", "ayun", "putar", "naik_turun", "goyang")   # sendi milik pahatan (bergerak sendiri)


def _bentuk(spec, lod=False):
    """Isian tokoh luwes yang sudah dirapikan, atau None untuk tokoh rancangan lama (dan figuran kerumunan)."""
    if lod or not any(spec.get(k) for k in LUWES):
        return None
    b = spec.get("bentuk") if isinstance(spec.get("bentuk"), dict) else {}
    m = spec.get("mata") if isinstance(spec.get("mata"), dict) else {}
    iris = str(m.get("warna") or "")
    if not (len(iris) == 7 and iris[0] == "#" and all(c in "0123456789abcdefABCDEF" for c in iris[1:])):
        iris = "#4a3526"
    return dict(
        kepala=KEPALA.get(b.get("kepala"), KEPALA["lonjong"]), kepala_k=_num(b.get("kepala_ukuran"), 0.7, 1.7),
        leher=_num(b.get("leher"), 0.4, 2.2), bahu=_num(b.get("bahu"), 0.75, 1.45),
        pinggul=_num(b.get("pinggul"), 0.8, 1.45), kaki=_num(b.get("kaki"), 0.65, 1.35),
        lengan=_num(b.get("lengan"), 0.7, 1.35), tebal=_num(b.get("tebal"), 0.65, 1.7),
        tangan=_num(b.get("tangan"), 0.75, 1.8), telapak=_num(b.get("telapak"), 0.75, 1.8),
        mata=m.get("gaya") if m.get("gaya") in MATA else "titik", mata_k=_num(m.get("ukuran"), 0.6, 1.7), iris=iris,
        hidung=spec.get("hidung") if spec.get("hidung") in HIDUNG else "kecil",
        telinga=spec.get("telinga") if spec.get("telinga") in TELINGA else "biasa",
        sembunyi={x for x in spec.get("sembunyi") or [] if x in SEMBUNYI})


def _gerak_tokoh(spec):
    """Pengaturan gerak tokoh luwes: halus 0..1 (makin tinggi makin mengalir), tempo, ayun (ayunan lengan), langkah."""
    g = spec.get("gerak") if isinstance(spec.get("gerak"), dict) else {}
    return dict(halus=_num(g.get("halus"), 0.0, 1.0, 0.5), tempo=_num(g.get("tempo"), 0.6, 1.5),
                ayun=_num(g.get("ayun"), 0.0, 2.0), langkah=_num(g.get("langkah"), 0.5, 1.4))


def _pahatan(aid, spec, rig, ukur):
    """Bagian PAHATAN tokoh luwes: kode perancang (kotak alat pahat.py, dibatasi kode_aman.py) membuat bentuk bebas
    (kepala hewan, helm, tanduk, sayap, ekor, jubah, baju zirah) dalam ruang tokoh berdiri (meter, pusat di tanah di
    antara kedua kaki, depan = -Y). Tiap bagian ditempel ke sendi badan (`sendi` = nama di SENDI_BADAN) sehingga ikut
    semua gerak tokoh; sendi milik pahatan sendiri (K.sendi ... induk=<sendi badan>) bergerak otomatis (ekor mengibas,
    telinga berkedut, kain bergoyang)."""
    ph = spec.get("pahatan")
    kode = ph.get("kode") if isinstance(ph, dict) else None
    if not kode:
        return
    import zlib
    pid = str(spec.get("id") or aid)
    pahat.pasang(alb=alb, bm_lathe=bm_lathe, bm_loft=bm_loft, bm_extrude=bm_extrude, coll=COLL, benda=benda_pustaka,
                 pipet=pipet_gambar, warna2=False)
    K = pahat.Alat(benih=zlib.crc32(pid.encode("utf-8")) % 100000)
    K.ukur = ukur
    try:
        kode_aman.jalankan(kode, K, K._seed)
    except Exception as e:   # noqa: BLE001 - rancangan yang salah tidak boleh menggagalkan adegan
        import traceback
        line = next((f.lineno for f in reversed(traceback.extract_tb(e.__traceback__)) if f.filename == "<benda>"), 0)
        warn(f"KODE_GALAT {pid}: baris {line}: {type(e).__name__}: {str(e)[:400]}")
    root = rig["root"]
    tempat = {"pinggul": rig["body"], "dada": rig["chest"], "leher": rig["neck_ob"], "kepala": rig["head"]}
    for side in ("L", "R"):
        tempat.update({f"lengan_{side}": rig["arm"][side], f"siku_{side}": rig["elbow"][side],
                       f"tangan_{side}": rig["wrist"][side], f"kaki_{side}": rig["leg"][side],
                       f"lutut_{side}": rig["knee"][side], f"tumit_{side}": rig["foot"][side]})

    def diam(ob):   # letak sendi badan saat tokoh berdiri (sebelum diskala): jumlah letak sepanjang rantai induknya
        p = Vector((0.0, 0.0, 0.0))
        while ob is not None and ob is not root:
            p += ob.location
            ob = ob.parent
        return p

    pos = {k: diam(ob) for k, ob in tempat.items()}
    joints = {}
    for j in K._joints:
        if j["id"] and j["id"] not in tempat and j["jenis"] in SENDI_TOKOH and len(j["poros"]) == 3:
            joints[j["id"]] = dict(j, piv=Vector(j["poros"]), items=[])

    def badan(jid, depth=0):   # sendi badan tempat sebuah sendi pahatan bergantung
        ind = str(joints[jid].get("induk") or "")
        if ind in tempat:
            return ind
        return badan(ind, depth + 1) if (ind in joints and ind != jid and depth < 6) else "dada"

    garis = 0.009
    statis = {}
    top = 0.0
    for part in K._parts:
        bm = part["bm"]
        for v in bm.verts:
            top = max(top, v.co.z)
        mat = rinci_tokoh(part["bahan"], part["kilap"], part["bintik"], part["skala"])
        jt = joints.get(part["sendi"])
        if jt is not None:
            move(bm, -jt["piv"].x, -jt["piv"].y, -jt["piv"].z)
            jt["items"].append((bm, mat, part["smooth"], garis))
        else:
            k = part["sendi"] if part["sendi"] in tempat else "dada"
            move(bm, -pos[k].x, -pos[k].y, -pos[k].z)
            statis.setdefault(k, []).append((bm, mat, part["smooth"], garis))
    for k, items in statis.items():
        make_merged(f"{aid}.pahat_{k}", items, tempat[k])
    recs = {}

    def build(jid, depth=0):
        if jid in recs:
            return recs[jid]
        j = joints[jid]
        ind = str(j.get("induk") or "")
        par = build(ind, depth + 1) if (ind in joints and ind != jid and depth < 6) else None
        if par:
            parent, base = par["ob"], par["piv"]
        else:
            k = badan(jid)
            parent, base = tempat[k], pos[k]
        ch = make_merged(f"{aid}.pahat_{jid}", j["items"], parent=parent, loc=j["piv"] - base)

        def num(key, default=0.0):
            try:
                return float(j.get(key) or default)
            except (TypeError, ValueError):
                return default

        ax = "xyz".find(str(j.get("sumbu") or "y")[:1])
        recs[jid] = dict(id=jid, ob=ch, jenis=j["jenis"], piv=j["piv"], ax=ax if ax >= 0 else 1, radius=num("radius"),
                         fase=num("fase"), deg=num("derajat"), hz=num("hz"), ikut="", par=par,
                         loc0=ch.location.copy(), tip=None, ka=1.0, ks=1.0)
        return recs[jid]

    for jid in joints:
        build(jid)
    if recs:
        JOINTED.append((root, list(recs.values())))
    if K._parts:
        info(f"UKURAN_TOKOH {pid}: puncak pahatan {top:.3f} m, {len(K._parts)} bagian, {K._count} titik")


def build_character_sederhana(aid, spec, lod=False):
    """Tokoh gaya kartun (gaya bawaan). Bangun satu tokoh. lod=True = versi ringan untuk kerumunan (tanpa detail kecil).

    Bentuk: kepala lonjong berahang (bukan bola), leher, dada berbahu yang menyempit ke pinggang, pinggul, lengan &
    kaki panjang meruncing dengan sendi siku/lutut, telapak tangan berjempol, sepatu. Sendi: akar > pinggul(badan) >
    dada > kepala/lengan > siku; akar > kaki > lutut.
    """
    s, hr = USIA.get(spec.get("usia"), USIA["dewasa"])
    s *= float(spec.get("tinggi") or 1.0) * CHAR_K
    w = BADAN.get(spec.get("badan"), 1.0)
    ws, wb = w ** 0.45, w ** 1.45          # bahu hanya sedikit melebar; perut yang paling berubah
    wm = (ws + wb) / 2
    belly = -0.035 * max(0.0, wb - 1.0)    # perut gemuk maju ke depan (-Y)
    skin = spec.get("kulit", "#e0ac83")
    hair = spec.get("rambut") or {}
    hmodel, hcol = hair.get("model", "pendek"), hair.get("warna", "#2b1d16")
    hat = spec.get("penutup_kepala") or {}
    hat_m, hat_c = hat.get("model", "tidak_ada"), hat.get("warna", "#1c1c1f")
    baju = spec.get("baju") or {}
    shirt, lengan = baju.get("warna", "#3f7fbf"), baju.get("lengan", "pendek")
    motif = baju.get("motif") or "polos"
    bawah = spec.get("bawahan") or {}
    bmodel, bcol = bawah.get("model", "celana"), bawah.get("warna", "#3b4252")
    shoe = spec.get("sepatu", "#2d2d2d")
    face = spec.get("wajah") or {}
    extras = [] if lod else list(spec.get("aksesori") or [])
    bt = _bentuk(spec, lod)   # tokoh luwes (halaman Aset); None = rancangan lama, dibangun persis seperti sebelumnya
    luwes = bt is not None
    kT = kH = kF = 1.0        # tebal lengan & kaki, ukuran telapak tangan, ukuran telapak kaki
    hip_, lt_, ls_, lu_, lf_, neck_ = HIP, L_THIGH, L_SHIN, L_UPPER, L_FORE, NECK
    sem = set()
    if luwes:
        ws *= bt["bahu"]
        wm = (ws + wb) / 2
        kT, kH, kF, sem = bt["tebal"], bt["tangan"], bt["telapak"], bt["sembunyi"]
        lt_, ls_ = L_THIGH * bt["kaki"], L_SHIN * bt["kaki"]
        hip_ = HIP + lt_ + ls_ - L_THIGH - L_SHIN
        lu_, lf_ = L_UPPER * bt["lengan"], L_FORE * bt["lengan"]
        neck_ = NECK + 0.05 * (bt["leher"] - 1.0)
        if "kepala" in sem:
            hat_m = "tidak_ada"
    gaib = bool(sem & {"kepala", "wajah"})   # wajah bawaan disembunyikan: mata & mulut tetap ada, tetapi tidak dirender
    LW = 0.009
    T = toon_cel
    SK = toon_cel(skin, skin=True)
    SG = 10 if lod else 14   # jumlah sisi lengan/kaki

    buckets = {}

    def make(name, bm, mat, parent=None, loc=(0, 0, 0), rot_=(0, 0, 0), smooth_=True, line=0.0, solo=False):
        """Bagian statis dikumpulkan per sendi lalu digabung (1 objek per sendi); solo = objek sendiri (dianimasikan)."""
        if solo or parent is None or parent.type != "EMPTY":
            return _make(name, bm, mat, parent, loc, rot_, smooth_, line)
        if any(rot_):
            rot(bm, *rot_)
        move(bm, *loc)
        buckets.setdefault(parent.name, (parent, []))[1].append((bm, mat, smooth_, line))
        return None

    def mat_of(col):
        return SK if col == skin else T(col)

    root = empty(aid)
    root.scale = (s, s, s)
    body = empty(aid + ".badan", root, (0, 0, hip_))           # pinggul
    chest = empty(aid + ".dada", body, (0, 0, WAIST))          # dada: menekuk & memutar di pinggang
    pants = bmodel in ("celana", "celana_pendek")
    long_skirt = bmodel in ("rok_panjang", "sarung")

    # --- kaki (kiri tokoh = +X, karena tokoh menghadap -Y)
    legs, knees, feet = {}, {}, {}
    hipw = w ** 0.6
    if luwes:
        hipw *= bt["pinggul"]
    for side, x in (("L", 0.078 * hipw), ("R", -0.078 * hipw)):
        piv = empty(f"{aid}.kaki_{side}", root, (x, 0, hip_))
        up = bcol if pants else skin
        lo = bcol if bmodel == "celana" else skin
        if long_skirt:
            up = lo = shade_hex(bcol, 0.8)
        make("paha", bm_cone(0.05 * kT, 0.068 * hipw * kT, lt_, SG), mat_of(up), piv, (0, 0, -lt_ / 2), line=LW)
        knee = empty(f"{aid}.lutut_{side}", piv, (0, 0, -lt_))
        make("lutut", bm_sphere(0.05 * kT, seg=SG, rings=6), mat_of(lo), knee)   # bola sendi: lutut mulus saat menekuk
        make("betis", bm_cone(0.038 * kT, 0.05 * kT, ls_, SG), mat_of(lo), knee, (0, 0, -ls_ / 2), line=LW)
        if bmodel == "celana_pendek":
            make("ujung_celana", bm_cone(0.057 * kT, 0.06 * kT, 0.03, SG), T(shade_hex(bcol, 0.8)), piv,
                 (0, 0, -lt_ + 0.03))
        sh_ = bm_sphere(0.052, 0.098, 0.05, 16, 8)
        for v in sh_.verts:   # sepatu: alas rata, ujung depan sedikit lebih rendah daripada punggung kaki
            v.co.z = max(v.co.z, -0.03)
            if v.co.y < 0 and v.co.z > 0:
                v.co.z *= 1 - 0.45 * min(1.0, -v.co.y / 0.098)
        if kF != 1.0:
            bmesh.ops.scale(sh_, vec=(kF, kF, kF), verts=sh_.verts)
        # pergelangan kaki = sendi sendiri: telapak tetap rata di tanah saat menapak dan menekuk saat melangkah
        foot = empty(f"{aid}.tumit_{side}", knee, (0, 0, -ls_))
        make("mata_kaki", bm_sphere(0.04 * kT, seg=SG, rings=6), mat_of(lo), knee, (0, 0, -ls_))
        if "sepatu" in sem:
            sh_.free()
        else:
            make("sepatu", sh_, T(shoe), foot, (0, -0.034 * kF, -0.02 if kF == 1.0 else 0.03 * kF - 0.05), line=LW)
        if not lod and "sepatu" not in sem:
            make("sol", bm_sphere(0.055 * kF, 0.102 * kF, 0.012, 16, 6), T(shade_hex(shoe, 0.45)), foot,
                 (0, -0.034 * kF, -0.045))
        legs[side], knees[side], feet[side] = piv, knee, foot

    # --- pinggul & bawahan
    hips = [(-0.085, 0.065 * hipw, 0.058 * hipw, 2.2, 0), (-0.05, 0.128 * hipw, 0.09 * hipw, 2.4, 0),
            (0.0, 0.144 * hipw, 0.1 * hipw, 2.5, belly * 0.4), (0.07, 0.132 * wb, 0.097 * wb, 2.5, belly * 0.8),
            (0.115, 0.118 * wb, 0.09 * wb, 2.4, belly), (0.13, 0.07 * wb, 0.06 * wb, 2.2, belly)]
    make("pinggul", bm_rings(hips, 20 if lod else 28), T(bcol), body, line=LW)
    if pants and not lod:
        rx, ry, oy = _ring_at(hips, 0.045)
        belt = bm_cone(0.5, 0.5, 0.03, 28)
        bmesh.ops.scale(belt, vec=(2 * rx + 0.012, 2 * ry + 0.012, 1), verts=belt.verts)
        make("sabuk", belt, T("#3a2a20"), body, (0, oy, 0.045))
        make("gesper", bm_box(0.045, 0.014, 0.036), T("#e0b84a"), body, (0, oy - ry - 0.008, 0.045), smooth_=False)
    elif bmodel == "rok":
        sk = bm_cone(0.215 * wm, 0.14 * wb, 0.36, 28)
        bmesh.ops.scale(sk, vec=(1, 0.86, 1), verts=sk.verts)
        make("rok", sk, T(bcol), body, (0, belly * 0.5, -0.105), line=LW)
    elif long_skirt:
        sk = bm_cone(0.225 * wm, 0.14 * wb, 0.63 * bt["kaki"] if luwes else 0.63, 28)
        bmesh.ops.scale(sk, vec=(1, 0.9, 1), verts=sk.verts)
        make("rok", sk, T(bcol, motif="kotak" if bmodel == "sarung" else None, hex2=shade_hex(bcol, 0.7)), body,
             (0, belly * 0.5, 0.075 - 0.315 * bt["kaki"] if luwes else -0.24), line=LW)

    # --- dada (baju): bahu lebar, menyempit ke pinggang; ujung bawah baju menutupi pinggang celana
    torso = [(-0.075, 0.1 * wb, 0.076 * wb, 2.3, belly), (-0.045, 0.14 * wb, 0.103 * wb, 2.5, belly),
             (0.03, 0.142 * wm, 0.102 * wm, 2.5, belly * 0.7), (0.13, 0.158 * ws, 0.104 * ws, 2.6, belly * 0.2),
             (0.225, 0.172 * ws, 0.1 * ws, 2.7, 0), (0.275, 0.166 * ws, 0.09 * ws, 2.6, 0),
             (0.305, 0.095, 0.072, 2.1, 0), (0.325, 0.05, 0.045, 2.0, 0)]
    shirt2 = baju.get("warna2") or shade_hex(shirt, 0.72)
    make("tubuh", bm_rings(torso, 20 if lod else 32), T(shirt, motif=motif, hex2=shirt2), chest, line=LW)

    def front(z):   # titik di permukaan depan dada pada ketinggian z
        _rx, ry, oy = _ring_at(torso, z)
        return oy - ry

    neck = None
    if luwes:   # sendi leher sendiri: anggukan & tolehan dibagi antara leher dan kepala (melengkung, tidak patah)
        neck = empty(aid + ".leher", chest, (0, 0, 0.3))
    if hat_m != "hijab":
        if neck is None:
            make("leher", bm_cone(0.047, 0.045, 0.08, 14), SK, chest, (0, 0, 0.335))
        elif "leher" not in sem:
            nl = 0.08 + max(0.0, neck_ - NECK)
            make("leher", bm_cone(0.047 * kT ** 0.5, 0.045 * kT ** 0.5, nl, 14), SK, neck, (0, 0, 0.035 + (nl - 0.08) / 2))
        if not lod:
            make("kerah", bm_cone(0.082, 0.056, 0.04, 20), T(shade_hex(shirt, 1.35)), chest, (0, 0, 0.312))
    if not lod and baju.get("kancing"):
        for z in (0.03, 0.105, 0.18):
            make("kancing", bm_sphere(0.011, seg=8, rings=6), T("#f2e9d0"), chest, (0, front(z) - 0.003, z))

    # --- lengan (siku & tangan terpisah supaya bisa menekuk)
    arms, elbows, hands, wrists = {}, {}, {}, {}
    sh_x = 0.17 * ws + 0.006
    for side, sx in (("L", 1), ("R", -1)):
        piv = empty(f"{aid}.lengan_{side}", chest, (sx * sh_x, 0, SHOULDER))
        up = skin if lengan == "tanpa" else shirt
        lo = shirt if lengan == "panjang" else skin
        make("bahu", bm_sphere(0.05 * kT, seg=SG, rings=8), mat_of(up), piv, line=LW)
        if lengan == "pendek":   # lengan baju berhenti di tengah lengan atas
            make("lenganatas", bm_cone(0.04 * kT, 0.05 * kT, lu_, SG), SK, piv, (0, 0, -lu_ / 2), line=LW)
            make("lenganbaju", bm_cone(0.053 * kT, 0.052 * kT, lu_ * 0.5, SG), T(shirt), piv, (0, 0, -lu_ * 0.26), line=LW)
        else:
            make("lenganatas", bm_cone(0.041 * kT, 0.052 * kT, lu_, SG), mat_of(up), piv, (0, 0, -lu_ / 2), line=LW)
        elbow = empty(f"{aid}.siku_{side}", piv, (0, 0, -lu_))
        make("siku", bm_sphere(0.041 * kT, seg=SG, rings=6), mat_of(skin if lengan == "pendek" else up), elbow)
        make("lenganbawah", bm_cone(0.032 * kT, 0.041 * kT, lf_, SG), mat_of(lo), elbow, (0, 0, -lf_ / 2), line=LW)
        # telapak tangan pipih + jempol (bukan bola), di pergelangan yang bisa menekuk sendiri
        wrist = empty(f"{aid}.pergelangan_{side}", elbow, (0, 0, -lf_))
        if "tangan" not in sem:
            make("tangan", bm_sphere(0.027 * kH, 0.04 * kH, 0.052 * kH, 14, 8), SK, wrist, (0, -0.004, -0.036 * kH), line=LW)
        if not lod:
            if "tangan" not in sem:
                make("jempol", bm_sphere(0.014 * kH, 0.016 * kH, 0.028 * kH, 8, 6), SK, wrist, (0, -0.04 * kH, -0.018 * kH),
                     (0.5, 0, 0))
            if lengan == "panjang":
                make("manset", bm_cone(0.038 * kT, 0.038 * kT, 0.028, SG), T(shade_hex(shirt, 1.35)), elbow,
                     (0, 0, -lf_ + 0.012))
        hand = empty(f"{aid}.genggam_{side}", wrist, (0, -0.02, -0.04 * kH))
        hand.rotation_euler = (math.radians(90), 0, 0)  # benda genggam: sumbu +Z benda mengarah ke depan
        arms[side], elbows[side], hands[side], wrists[side] = piv, elbow, hand, wrist

    # --- kepala: lonjong, rahang menyempit ke dagu
    hr *= HEAD_K
    if luwes:   # kepala luwes: Rb = setengah lebar kepala bawaan; lebar, tebal dan tingginya menurut bentuk yang dipilih
        hr *= bt["kepala_k"]
        hs = bt["kepala"]
        head = empty(aid + ".kepala", neck, (0, 0, neck_ - 0.3))
        Rb, HD = 0.30 * hr, hs[1]
        R, RZ = Rb * hs[0], Rb * hs[2]
        he = 2.0 / hs[3]          # 1 = bulat, lebih kecil = mengotak
    else:
        hs, he, HD = None, 1.0, HEAD_D
        head = empty(aid + ".kepala", chest, (0, 0, NECK))
        R = 0.30 * hr                 # setengah lebar kepala
        RZ = R * HEAD_Z               # setengah tinggi kepala
        Rb = R
    VZ = HEAD_Z / 0.96            # pengali ketinggian dibanding rancangan lama
    C = Vector((0, -0.006, RZ + 0.012))

    def taper(zn):
        k = max(0.0, -zn) ** 1.5
        if luwes:
            kt = max(0.0, zn) ** 1.5
            return 1 - hs[4][0] * k - hs[5][0] * kt, 1 - hs[4][1] * k - hs[5][1] * kt
        return 1 - 0.18 * k, 1 - 0.1 * k

    def sq(d):   # arah satuan -> titik pada bola yang (bila diminta) mengotak
        if he == 1.0:
            return d
        return Vector([math.copysign(abs(c) ** he, c) for c in d])

    def kep(a, b, c, seg, rings):
        """Bola kepala berjari-jari (a, b, c) yang sudah dibentuk: rahang/ubun-ubun menyempit, kepala kotak mengotak."""
        if not luwes:
            return head_shape(bm_sphere(a, b, c, seg, rings), c)
        bm = bm_sphere(1.0, 1.0, 1.0, seg, rings)
        for v in bm.verts:
            q = sq(v.co.normalized()) if v.co.length > 1e-9 else v.co.copy()
            kx, ky = taper(q.z)
            v.co = Vector((q.x * a * kx, q.y * b * ky, q.z * c))
        return bm

    def head_shape(bm, rz_):
        for v in bm.verts:
            kx, ky = taper(v.co.z / rz_)
            v.co.x *= kx
            v.co.y *= ky
        return bm

    if "kepala" not in sem:
        make("kepala", kep(R, Rb * HD, RZ, 32, 16), SK, head, C, line=LW)

    def surf(d, depth=1.0):
        d = sq(d)
        kx, ky = taper(d.z)
        return C + Vector((d.x * R * kx, d.y * Rb * HD * ky, d.z * RZ)) * depth

    def on_head(az, el, depth=1.0):
        a, e = math.radians(az), math.radians(el)
        return surf(Vector((math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e))), depth), (-e, 0.0, a)

    eyes, brows = [], []
    mk = bt["mata_k"] if luwes else 1.0
    gaya_mata = bt["mata"] if luwes else "titik"
    for sx in (1, -1):
        p, r = on_head(sx * 22, 3, 0.97)
        if gaya_mata == "besar":     # mata besar: putih mata, selaput berwarna, pupil, kilau
            e = make(f"{aid}.mata", bm_sphere(0.066 * hr * mk, 0.022 * hr, 0.082 * hr * mk, 20, 10), flat_cel("#fbfbf6"),
                     head, p, r, solo=True, line=LW * 0.5)
            _make(f"{aid}.selaput", bm_sphere(0.04 * hr * mk, 0.012 * hr, 0.05 * hr * mk, 16, 8), flat_cel(bt["iris"]), e,
                  (-sx * 0.006 * hr, -0.014 * hr, -0.008 * hr * mk))
            _make(f"{aid}.pupil", bm_sphere(0.021 * hr * mk, 0.009 * hr, 0.027 * hr * mk, 12, 6), flat_cel("#141218"), e,
                  (-sx * 0.006 * hr, -0.021 * hr, -0.008 * hr * mk))
            _make(f"{aid}.kilau", bm_sphere(0.013 * hr * mk, seg=8, rings=6), flat_cel("#ffffff"), e,
                  (0.012 * hr * mk - sx * 0.006 * hr, -0.028 * hr, 0.012 * hr * mk))
        elif gaya_mata == "sipit":   # mata sipit: garis lonjong tipis
            e = make(f"{aid}.mata", bm_sphere(0.052 * hr * mk, 0.02 * hr, 0.024 * hr * mk, 16, 8), flat_cel("#1d1a22"),
                     head, p, r, solo=True)
        elif gaya_mata == "bulat":   # mata kancing bulat
            e = make(f"{aid}.mata", bm_sphere(0.05 * hr * mk, 0.024 * hr, 0.052 * hr * mk, 16, 8), flat_cel("#1d1a22"),
                     head, p, r, solo=True)
            _make(f"{aid}.kilau", bm_sphere(0.015 * hr * mk, seg=8, rings=6), flat_cel("#ffffff"), e,
                  (0.014 * hr * mk, -0.02 * hr, 0.016 * hr * mk))
        else:
            e = make(f"{aid}.mata", bm_sphere(0.047 * hr * mk, 0.024 * hr, 0.067 * hr * mk, 16, 8), flat_cel("#1d1a22"),
                     head, p, r, solo=True)
            if not lod:
                _make(f"{aid}.kilau", bm_sphere(0.016 * hr, seg=8, rings=6), flat_cel("#ffffff"), e,
                      (0.015 * hr, -0.02 * hr, 0.024 * hr))
        eyes.append(e)
    brow_c = hcol if hmodel not in ("botak",) else "#3a2a22"
    for sx in (1, -1):
        p, r = on_head(sx * 22, 17, 0.995)
        b = make(f"{aid}.alis", bm_sphere(0.04 * hr, 0.012 * hr, 0.011 * hr, 12, 6), flat_cel(brow_c), head, p,
                 (r[0], sx * 0.06, r[2]), solo=not lod)
        if b is not None:
            brows.append((b, sx, Vector(p), (r[0], sx * 0.06, r[2])))
    hid = "tanpa" if (gaib or "hidung" in sem) else (bt["hidung"] if luwes else "kecil")
    tel = "tanpa" if sem & {"kepala", "telinga"} else (bt["telinga"] if luwes else "biasa")
    p, r = on_head(0, -5, 0.985)
    if hid == "kecil":
        make("hidung", bm_sphere(0.024 * hr, 0.03 * hr, 0.03 * hr, 12, 8), SK, head, p, r)
    elif hid == "besar":
        make("hidung", bm_sphere(0.037 * hr, 0.052 * hr, 0.046 * hr, 14, 8), SK, head, p, r, line=LW * 0.5)
    elif hid == "mancung":   # kerucut yang ujungnya menjorok ke depan
        make("hidung", rot(bm_cone(0.03 * hr, 0.009 * hr, 0.1 * hr, 12), x=math.pi / 2), SK, head, p, r, line=LW * 0.5)
    elif hid == "bulat":
        make("hidung", bm_sphere(0.042 * hr, seg=14, rings=8), T(shade_hex(skin, 0.84)), head, p, r, line=LW * 0.5)
    for sx in (1, -1):
        p, r = on_head(sx * 86, -2, 0.97)
        if tel == "biasa":
            make("telinga", bm_sphere(0.05 * hr, 0.03 * hr, 0.065 * hr, 12, 8), SK, head, p, r, line=LW)
        elif tel == "besar":
            make("telinga", bm_sphere(0.075 * hr, 0.032 * hr, 0.1 * hr, 14, 8), SK, head, p, r, line=LW)
        elif tel == "lancip":   # telinga peri: daun telinga + ujung meruncing ke atas-belakang
            make("telinga", bm_sphere(0.046 * hr, 0.028 * hr, 0.07 * hr, 12, 8), SK, head, p, r, line=LW)
            make("telinga_ujung", move(bm_cone(0.03 * hr, 0.003 * hr, 0.11 * hr, 10), z=0.085 * hr), SK, head, p,
                 (r[0], sx * 0.35, r[2]), line=LW)
    p, r = on_head(0, -19, 0.985)
    smile = make(aid + ".senyum", move(bm_torus(0.04 * hr, 0.0075 * hr, math.radians(205), math.radians(335), 10, 6),
                                       z=0.033 * hr), flat_cel("#5a2630"), head, p, r, solo=True)
    p, r = on_head(0, -20, 0.97)
    mouth = make(aid + ".mulut", bm_sphere(0.04 * hr, 0.02 * hr, 0.032 * hr, 16, 8), flat_cel("#5a2630"), head, p, r,
                 solo=True)
    mouth.scale = (1, 1, 0.001)
    if face.get("pipi_merah", True) and not gaib:
        for sx in (1, -1):
            p, r = on_head(sx * 40, -9, 0.985)
            make("pipi", bm_sphere(0.04 * hr, 0.012 * hr, 0.024 * hr, 12, 6), flat_cel("#f19191"), head, p, r)

    # --- rambut: cangkang sedikit lebih besar dari kepala yang dipotong bidang (garis rambut rapi)
    def shell(rf, rz=0.96):
        rz_ = RZ * rf * rz / 0.96
        return kep(R * rf, Rb * HD * rf, rz_, 40, 20)

    def cut(bm, co, no):
        bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], dist=1e-5,
                               plane_co=co, plane_no=Vector(no).normalized(), clear_inner=True)
        return bm

    def cap(rf, front_, back, rz=0.96):
        bm = shell(rf, rz)
        r_, rzz = Rb * HD * rf, RZ * rf * rz / 0.96
        return cut(bm, (0, -r_, front_ * rzz), (0, (front_ - back) * rzz / r_, 2))

    H = T(hcol)
    if hat_m != "hijab" and not (sem & {"kepala", "rambut"}):
        if hmodel in ("pendek", "kuncir", "sanggul"):
            make("rambut", cap(1.045, 0.42, -0.45), H, head, C, line=LW)
            if not lod and hat_m in ("tidak_ada",):  # poni kecil supaya rambut tidak polos
                for k, az in enumerate((-22, 0, 22)):
                    p, r = on_head(az, 31 - 3 * abs(k - 1), 1.03)
                    make("poni", bm_sphere(0.085 * hr, 0.03 * hr, 0.06 * hr, 12, 6), H, head, p, r)
        elif hmodel == "cepak":
            make("rambut", cap(1.025, 0.5, -0.35), H, head, C, line=LW)
        elif hmodel == "panjang":
            make("rambut", cap(1.05, 0.42, -0.6), H, head, C, line=LW)
            make("rambut_blk", bm_sphere(0.27 * hr, 0.12 * hr, 0.36 * hr, 24, 12), H, head,
                 C + Vector((0, 0.17 * hr, -0.22 * hr)), line=LW)
        elif hmodel == "keriting":
            make("rambut", cap(1.07, 0.38, -0.4), H, head, C, line=LW)
            for i in range(11):
                a = -math.pi * 0.62 + i * (math.pi * 1.24 / 10)
                d = Vector((math.sin(a), math.cos(a) * 0.7 + 0.25, 0.42 - 0.25 * abs(math.cos(a))))
                make("ikal", bm_sphere(0.085 * hr, seg=12, rings=8), H, head, surf(d.normalized(), 1.02), line=LW)
        elif hmodel == "botak_tepi":
            bm = shell(1.03)
            cut(bm, (0, 0, 0.2 * RZ), (0, 0, -1))
            cut(bm, (0, 0, -0.4 * RZ), (0, 0, 1))
            cut(bm, (0, -0.3 * R, 0), (0, 1, 0))
            make("rambut", bm, H, head, C, line=LW)
        if hmodel == "kuncir":
            make("kuncir_ikat", bm_sphere(0.06 * hr, seg=12, rings=8), H, head, C + Vector((0, R * 0.95, RZ * 0.22)),
                 line=LW)
            make("kuncir", bm_sphere(0.07 * hr, 0.07 * hr, 0.17 * hr, 16, 8), H, head,
                 C + Vector((0, R * 1.14, -RZ * 0.05)), (-0.35, 0, 0), line=LW)
        if hmodel == "sanggul":
            make("sanggul", bm_sphere(0.11 * hr, seg=16, rings=8), H, head, C + Vector((0, R * 0.78, RZ * 0.48)), line=LW)

    # --- penutup kepala
    top_z = RZ * 1.06
    if hat_m == "peci":
        make("peci", bm_cone(R * 0.86, R * 0.84, R * 0.46, 28), T(hat_c), head, C + Vector((0, 0.008, RZ * 0.74)),
             (-0.08, 0, 0), smooth_=False, line=LW)
        top_z = RZ * 0.74 + R * 0.25
    elif hat_m == "caping":
        make("caping", bm_cone(0.56 * hr, 0.02, 0.22 * hr, 32), T(hat_c), head, C + Vector((0, 0, RZ * 0.9)),
             smooth_=False, line=LW)
        top_z = RZ * 0.9 + 0.11 * hr
    elif hat_m == "topi":
        make("topi", cap(1.05, 0.32, 0.18), T(hat_c), head, C, line=LW)
        make("topi_lidah", bm_sphere(0.17 * hr, 0.15 * hr, 0.014, 20, 6), T(hat_c), head,
             C + Vector((0, -R * 0.9, RZ * 0.36)), (0.15, 0, 0), line=LW)
    elif hat_m == "hijab":
        make("hijab", cut(shell(1.08, 1.0), (0, -0.84 * Rb * HD, -0.05 * Rb), (0, 1, 0.08)), T(hat_c), head, C, line=LW)
        make("hijab_bawah", bm_cone(0.2 * max(ws, 1.0), 0.2 * hr, 0.2, 28), T(hat_c), head,
             Vector((0, 0.012, -0.03)), line=LW)
    elif hat_m == "blangkon":
        make("blangkon", cap(1.055, 0.4, -0.25), T(hat_c, motif="batik", hex2=shade_hex(hat_c, 1.5)), head, C, line=LW)
        make("mondolan", bm_sphere(0.085 * hr, seg=12, rings=8), T(hat_c), head, C + Vector((0, R * 0.93, -RZ * 0.05)),
             line=LW)

    # --- wajah tambahan
    fh = hcol if hmodel != "botak" else "#3a2a22"
    if face.get("kumis") and not gaib:
        for sx in (1, -1):
            p, r = on_head(sx * 9, -13, 1.0)
            make("kumis", bm_sphere(0.045 * hr, 0.016 * hr, 0.017 * hr, 12, 6), T(fh), head, p, (r[0], sx * 0.28, r[2]))
    if face.get("jenggot") and not gaib:  # di dagu, di bawah mulut (mulut tetap terlihat)
        p, r = on_head(0, -52, 0.96)
        make("jenggot", bm_sphere(0.09 * hr, 0.055 * hr, 0.065 * hr, 16, 8), T(fh), head, p, r, line=LW)
    if face.get("kacamata") and not gaib:
        for sx in (1, -1):
            p, r = on_head(sx * 22, 3, 1.08)
            make("kacamata", bm_torus(0.062 * hr, 0.008 * hr, seg=20, seg_r=6), flat_cel("#2b2b2b"), head, p, r)
        p, r = on_head(0, 5, 1.1)
        make("kacamata_j", rot(bm_cone(0.006, 0.006, 0.05 * hr, 6), y=math.pi / 2), flat_cel("#2b2b2b"), head, p, r)

    # --- aksesori (menempel di dada)
    deep = 0.215 * max(ws, wb)   # tebal badan depan-belakang (selempang/tali tas menembus badan)
    for acc in extras:
        if acc == "dasi":
            make("dasi", bm_box(0.04, 0.014, 0.17), T("#b3262b"), chest, (0, front(0.17) - 0.006, 0.185), smooth_=False)
            make("dasi_simpul", bm_box(0.045, 0.02, 0.035), T("#8f1d22"), chest, (0, front(0.275) - 0.008, 0.28),
                 smooth_=False)
        elif acc == "syal":
            make("syal", bm_cone(0.1, 0.078, 0.06, 20), T("#d9483b"), chest, (0, 0, 0.315), line=LW)
            make("syal_ujung", bm_box(0.06, 0.024, 0.19), T("#d9483b"), chest, (0.05, front(0.2) - 0.012, 0.2), smooth_=False)
        elif acc == "tas":
            make("tas", bm_box(0.14, 0.075, 0.13), T("#7a5230"), chest, (0.165 * wm + 0.03, 0.0, -0.03), smooth_=False,
                 line=LW)
            make("tas_tali", bm_box(0.03, deep + 0.012, 0.4), T("#5a3b22"), chest, (0.01, 0, 0.13), (0, 0.58, 0),
                 smooth_=False)
        elif acc == "ransel":
            make("ransel", bm_sphere(0.125, 0.075, 0.16, 16, 8), T("#3f6b4a"), chest, (0, 0.1 * ws + 0.05, 0.13), line=LW)
        elif acc == "epolet":
            for sx in (1, -1):
                make("epolet", bm_box(0.075, 0.085, 0.02), T("#e0b84a"), chest, (sx * 0.158 * ws, 0, 0.283),
                     smooth_=False)
        elif acc == "celemek":
            make("celemek", bm_sphere(0.115 * wm, 0.016, 0.17, 16, 8), T("#f2ede0"), chest, (0, front(0.03) - 0.006, 0.02))
        elif acc == "selempang":
            make("selempang", bm_box(0.05, deep + 0.012, 0.42), T("#c9a23a"), chest, (0, 0, 0.12), (0, -0.6, 0),
                 smooth_=False)

    for key, (parent, items) in buckets.items():
        make_merged(key + ".bentuk", items, parent)
    rig = dict(root=root, body=body, chest=chest, head=head, arm=arms, leg=legs, knee=knees, elbow=elbows, hand=hands,
               foot=feet, wrist=wrists, armx={"L": sh_x, "R": -sh_x},
               eyes=eyes, brows=brows, mouth=mouth, smile=smile, s=s, hr=hr, R=R,
               top=C + Vector((0, 0, top_z)), face=on_head(0, 2, 1.0)[0], brim=hat_m == "caping",
               legx={"L": 0.078 * hipw, "R": -0.078 * hipw},
               skirt=long_skirt, hunch=0.13 if spec.get("usia") == "lansia" else 0.0)
    if luwes:
        rig.update(neck_ob=neck, hip=hip_, thigh=lt_, shin=ls_, upper=lu_, fore=lf_, neck=neck_, gerak=_gerak_tokoh(spec))
        if gaib:   # wajah bawaan disembunyikan: objeknya tetap ada (dianimasikan seperti biasa) tetapi tidak dirender
            stack = list(eyes) + [smile, mouth] + [b[0] for b in brows]
            while stack:
                ob = stack.pop()
                ob.hide_render = ob.hide_viewport = True
                stack += [c for c in bpy.data.objects if c.parent is ob]
        hc = C + Vector((0.0, 0.0, 0.0))
        zk = hip_ + WAIST + 0.3 + (neck_ - 0.3)   # tinggi sendi kepala dari tanah
        _pahatan(aid, spec, rig, {
            "tinggi": round(zk + C.z + RZ, 4), "kepala": (0.0, round(hc.y, 4), round(zk + C.z, 4)),
            "kepala_r": (round(R, 4), round(Rb * HD, 4), round(RZ, 4)), "leher_z": round(hip_ + WAIST + 0.3, 4),
            "mata_z": round(zk + C.z + 0.05 * RZ, 4), "bahu_z": round(hip_ + WAIST + SHOULDER, 4),
            "bahu_x": round(sh_x, 4), "dada_r": (round(0.172 * ws, 4), round(0.1 * ws, 4)),
            "pinggul_z": round(hip_, 4), "pinggul_r": (round(0.144 * hipw, 4), round(0.1 * hipw, 4)),
            "siku_z": round(hip_ + WAIST + SHOULDER - lu_, 4), "tangan_z": round(hip_ + WAIST + SHOULDER - lu_ - lf_, 4),
            "kaki_x": round(0.078 * hipw, 4), "lutut_z": round(hip_ - lt_, 4), "tumit_z": round(hip_ - lt_ - ls_, 4)})
    return rig


def _head_gear(aid, spec, rig):
    """Penutup kepala, kumis/jenggot, kacamata tokoh manusia: bentuk kaku yang menempel di kepala (ikut menoleh)."""
    lm = rig["lm"]
    sk = lm["skull"]
    c, rx, ry, rz = sk["c"], sk["rx"], sk["ry"], sk["rz"]
    hat = spec.get("penutup_kepala") or {}
    hat_m, hat_c = hat.get("model", "tidak_ada"), hat.get("warna", "#1c1c1f")
    hair = spec.get("rambut") or {}
    fh = hair.get("warna", "#2b1d16") if hair.get("model") != "botak" else "#3a2a22"
    face = spec.get("wajah") or {}
    items = []
    top_z = sk["top"]

    def put(bm, mat, loc=(0, 0, 0), rot_=(0, 0, 0), smooth_=True):
        if any(rot_):
            rot(bm, *rot_)
        move(bm, *loc)
        items.append((bm, mat, smooth_, 0))

    def dome(kx, ky, kz, cut_z, cut_no=(0, 0, 1), zc=0.0):
        bm = bm_sphere(rx * kx, ry * ky, rz * kz, 32, 16)
        bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], dist=1e-5, plane_co=(0, 0, cut_z),
                               plane_no=Vector(cut_no).normalized(), clear_inner=True)
        return move(bm, c.x, c.y, c.z + zc)

    if hat_m == "peci":
        h = 0.092
        bm = bm_cone(1.0, 0.985, h, 36)
        bmesh.ops.scale(bm, vec=(rx * 1.1, ry * 1.07, 1), verts=bm.verts)
        put(bm, pbr(hat_c, "kain"), (c.x, c.y + 0.004, c.z + 0.34 * rz + h / 2), (-0.07, 0, 0), smooth_=False)
        top_z = c.z + 0.34 * rz + h
    elif hat_m == "caping":
        put(bm_cone(0.3, 0.012, 0.17, 40), pbr(hat_c, "jerami"), (c.x, c.y, sk["top"] + 0.045), smooth_=False)
        put(bm_cone(0.085, 0.085, 0.03, 20), pbr(shade_hex(hat_c, 0.7), "jerami"), (c.x, c.y, sk["top"] - 0.03))
        top_z = sk["top"] + 0.13
    elif hat_m == "topi":
        items.append((dome(1.11, 1.08, 1.16, 0.02 * rz), pbr(hat_c, "kain"), True, 0))
        vis = bm_sphere(rx * 0.98, 0.07, 0.006, 24, 6)
        put(vis, pbr(shade_hex(hat_c, 0.8), "kulit"), (c.x, c.y - ry * 1.02 - 0.035, c.z + 0.07 * rz), (0.16, 0, 0))
        band_ = bm_cone(1.0, 1.0, 0.028, 32)
        bmesh.ops.scale(band_, vec=(rx * 1.115, ry * 1.085, 1), verts=band_.verts)
        put(band_, pbr(shade_hex(hat_c, 0.75), "kain"), (c.x, c.y, c.z + 0.05 * rz))
        top_z = c.z + rz * 1.16
    elif hat_m == "blangkon":
        items.append((dome(1.1, 1.08, 1.13, 0.0, (0, 0.28, 1)), pbr(hat_c, "kain", "batik", shade_hex(hat_c, 1.5)), True, 0))
        put(bm_sphere(0.036, 0.03, 0.03, 14, 8), pbr(hat_c, "kain"), (c.x, c.y + ry * 1.05, c.z - 0.22 * rz))
        top_z = c.z + rz * 1.13
    elif hat_m == "hijab":
        cloth = pbr(hat_c, "kain")
        bm = bm_sphere(rx * 1.26, ry * 1.16, rz * 1.5, 36, 18)
        bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], dist=1e-5, plane_co=(0, -ry * 0.56, 0),
                               plane_no=Vector((0, 1, -0.1)).normalized(), clear_inner=True)
        put(bm, cloth, (c.x, c.y, c.z - 0.26 * rz))
        chin = lm["chin"]
        drape = bm_cone(0.21, rx * 1.3, 0.3, 32)
        bmesh.ops.scale(drape, vec=(1, 0.82, 1), verts=drape.verts)
        put(drape, cloth, (0, c.y + 0.01, chin.z - 0.115))
        top_z = c.z + rz * 1.26
    hairm = pbr(fh, "tali")
    if face.get("kumis"):
        for sx in (1, -1):
            put(bm_sphere(0.021, 0.0075, 0.0065, 12, 6), hairm,
                (sx * 0.0125, lm["lip_y"] - 0.002, lm["mouth_z"] + 0.0135), (0, sx * 0.22, 0))
    if face.get("jenggot"):
        ch = lm["chin"]
        put(bm_sphere(0.027, 0.017, 0.024, 16, 8), hairm, (0, ch.y + 0.012, ch.z + 0.008))
    if face.get("kacamata"):
        ex, ez = lm["eye_x"], lm["eye_z"]
        yl = min(lm["bridge_y"], lm["eye_y"]) - 0.011
        dark = pbr("#262626", "plastik")
        rr = 0.021
        for sx in (1, -1):
            put(bm_torus(rr, 0.0018, seg=24, seg_r=6), dark, (sx * ex, yl, ez))
            ln = max(0.04, c.y - yl)
            put(bm_box(0.0025, ln, 0.0035), dark, (sx * (ex + rr), yl + ln / 2, ez + 0.004), smooth_=False)
        put(rot(bm_cone(0.0016, 0.0016, max(0.004, 2 * (ex - rr)), 6), y=math.pi / 2), dark, (0, yl, ez + 0.004))
    if items:
        make_merged(aid + ".kepala_bentuk", items, rig["head"])
    rig["brim"] = hat_m == "caping"
    rig["top"] = Vector((0, c.y, top_z))


def build_character(aid, spec, lod=False):
    """Tokoh kartun (bawaan). Tokoh manusia realistis (orang.py) hanya bila adegan memintanya & datanya terpasang."""
    if not HUMAN:
        return build_character_sederhana(aid, spec, lod)
    rig = O.build(aid, spec, COLL, lod=lod)
    O.pose(rig, dict(O.NETRAL), 1)
    for side in ("L", "R"):
        O.fingers(rig, side, 0.16)     # jari santai sedikit menekuk
    O.attach_points(rig, COLL)
    _head_gear(aid, spec, rig)
    rig["h"] = (rig["head"].location.z + rig["top"].z) * rig["s"]
    return rig


# ------------------------------------------------------------------ gerak tokoh: sistem pose
D2R = math.radians
# bob = lonjakan tambahan (fase melayang saat lari); naik-turun badan saat jalan dihitung dari posisi kaki
WALK = dict(speed=1.5, stride=0.62, leg=30, knee=52, arm=0.72, elbow=(12, 22), bob=0.0, lean=0.055)
RUN = dict(speed=3.2, stride=1.1, leg=44, knee=94, arm=1.05, elbow=(80, 8), bob=0.05, lean=0.2)


def _cyc(t, hz):
    return (t * hz) % 1.0


def _osc(t, hz, ph=0.0):
    return math.sin(2 * math.pi * hz * t + ph)


def _talk(t, seed):
    v = 0.55 * _osc(t, 4.3, seed) + 0.35 * _osc(t, 2.1) + 0.2
    return max(0.0, min(1.0, v))


# Aksi = fungsi (t, u) -> nilai sendi. t = detik (tiap tokoh sedikit beda kecepatannya), u = 0..1 kemajuan aksi.
# Sendi: a = bahu, e = siku, w = pergelangan tangan (x = menekuk ke depan, y = ke samping), h/k = pinggul/lutut,
# f = telapak kaki, sh = bahu naik (meter), lean/tilt/twist = pinggul, ctw/ctilt = dada, nod/htilt/hturn = kepala.
# Aturan gerak halus: bagian ujung (siku, pergelangan, kepala) MENYUSUL bagian pangkal (beda fase), dan pose yang
# ditahan tetap bergerak sedikit, supaya tokoh tidak terlihat seperti patung.
def g_chop(t, u):
    c = _cyc(t, 1.25)
    a = lerp(-38, -158, smooth(c / 0.55)) if c < 0.55 else lerp(-158, -38, min(1.0, ((c - 0.55) / 0.13)) ** 2)
    down = 1 - (a + 38) / -120  # 1 = kapak di bawah
    return dict(aRx=D2R(a), aLx=D2R(a), eRx=D2R(22), eLx=D2R(22), aRy=D2R(-10), aLy=D2R(-10),
                wRx=D2R(-14 + 30 * down), wLx=D2R(-14 + 30 * down), ctw=D2R(7 - 12 * down),
                lean=D2R(4 + 20 * down), dz=-0.02 * down, kL=D2R(14 * down), kR=D2R(14 * down), nod=D2R(6 * down))


def g_dig(t, u):
    c = _cyc(t, 1.05)
    push = smooth(c / 0.4) if c < 0.4 else 1 - smooth((c - 0.4) / 0.6)
    late = smooth((c - 0.08) / 0.4) if c < 0.48 else 1 - smooth((c - 0.48) / 0.52)   # pergelangan & kepala menyusul
    return dict(aRx=D2R(lerp(-30, -72, push)), aLx=D2R(lerp(-30, -72, push)), eRx=D2R(lerp(55, 15, push)),
                eLx=D2R(lerp(55, 15, push)), aRy=D2R(-8), aLy=D2R(-8), lean=D2R(12 + 22 * push),
                wRx=D2R(lerp(18, -12, late)), wLx=D2R(lerp(18, -12, late)), ctw=D2R(5 * late), nod=D2R(4 + 7 * late),
                kL=D2R(18 + 8 * push), kR=D2R(18 + 8 * push), hLx=D2R(-10 - 4 * push), hRx=D2R(-10 - 4 * push), dz=-0.03)


def g_jump(t, u):
    c = _cyc(t, 1.15)
    crouch = smooth(c / 0.25) if c < 0.25 else max(0.0, 1 - (c - 0.25) / 0.12)
    air = math.sin(math.pi * min(1.0, max(0.0, (c - 0.3) / 0.6)))
    land = smooth((c - 0.9) / 0.1)   # mendarat: lutut meredam
    return dict(jump=0.36 * air, kL=D2R(45 * crouch + 22 * land), kR=D2R(45 * crouch + 22 * land),
                hLx=D2R(-22 * crouch - 11 * land), hRx=D2R(-22 * crouch - 11 * land), dz=-0.06 * crouch,
                aRy=D2R(120 * air), aLy=D2R(120 * air), eRy=D2R(24 * air), eLy=D2R(24 * air),
                aRx=D2R(26 * crouch), aLx=D2R(26 * crouch), lean=D2R(10 * crouch - 5 * air), mouth=0.5 * air)


def g_throw(t, u):
    a = lerp(-20, 95, smooth(u / 0.45)) if u < 0.45 else lerp(95, -120, min(1.0, (u - 0.45) / 0.15) ** 1.5)
    snap = smooth((u - 0.5) / 0.12)   # pergelangan melecut paling akhir
    return dict(aRx=D2R(-a) if u >= 0.45 else D2R(a * 0.6), aRy=D2R(25), eRx=D2R(60 if u < 0.45 else 10),
                wRx=D2R(-25 + 55 * snap), lean=D2R(-8 if u < 0.45 else 14), twist=D2R(-18 if u < 0.45 else 12),
                ctw=D2R(-14 if u < 0.45 else 16))


def g_startle(t, u):
    hop = math.sin(math.pi * min(1.0, u / 0.25))
    return dict(aRy=D2R(46), aLy=D2R(46), eRx=D2R(72), eLx=D2R(72), aRx=D2R(-28), aLx=D2R(-28), lean=D2R(-11),
                wRx=D2R(-30), wLx=D2R(-30), shL=0.012, shR=0.012, kL=D2R(10 * (1 - hop)), kR=D2R(10 * (1 - hop)),
                jump=0.1 * hop, eye=1.3, mouth=0.85, brow=1.0)


def g_fall(t, u):
    k = min(1.0, (u / 0.35) ** 2)
    return dict(fall=D2R(-86) * k, aRy=D2R(70 * k), aLy=D2R(70 * k), eye=0.4 + 0.6 * (1 - k), mouth=0.6)


def g_wave(t, u):
    return dict(aRy=D2R(118) + D2R(5) * _osc(t, 1.3, 0.4), eRy=D2R(42) + D2R(24) * _osc(t, 2.6),
                wRy=D2R(20) * _osc(t, 2.6, -1.0), htilt=D2R(4) + D2R(2.5) * _osc(t, 1.3, -0.6),
                ctilt=D2R(2.2) * _osc(t, 1.3, 0.3), ctw=D2R(-4))


def g_point(t, u):
    b = 0.5 + 0.5 * _osc(t, 1.15)     # tekanan kecil berulang, seperti orang menegaskan arah
    return dict(aRx=D2R(-84) + D2R(3) * b, aRy=D2R(3), eRx=D2R(5) + D2R(5) * (0.5 + 0.5 * _osc(t, 1.15, -0.8)),
                wRx=D2R(-4) + D2R(7) * (0.5 + 0.5 * _osc(t, 1.15, -1.5)), lean=D2R(4), ctw=D2R(8),
                nod=D2R(2.5) * _osc(t, 1.15, -1.1), aLx=D2R(7))


def g_clap(t, u):
    c = 0.5 + 0.5 * _osc(t, 3.6)            # 0 = telapak bertemu, 1 = terbuka
    late = 0.5 + 0.5 * _osc(t, 3.6, -0.8)   # pergelangan menyusul
    return dict(aRx=D2R(-57), aLx=D2R(-57), eRx=D2R(60 - 7 * c), eLx=D2R(60 - 7 * c),
                aRy=D2R(-7 + 13 * c), aLy=D2R(-7 + 13 * c), wRy=D2R(-9 + 18 * late), wLy=D2R(-9 + 18 * late),
                dz=0.004 * _osc(t, 3.6, 0.5), nod=D2R(2.5) * _osc(t, 1.8), ctilt=D2R(1.5) * _osc(t, 0.9), mouth=0.35)


def g_cheer(t, u):
    b = abs(_osc(t, 1.6))                   # lompat-lompat kecil; mendarat = lutut meredam
    return dict(aRy=D2R(150 + 12 * _osc(t, 3.0)), aLy=D2R(150 + 12 * _osc(t, 3.0, 1.5)),
                eRy=D2R(10 + 14 * _osc(t, 3.0, -0.8)), eLy=D2R(10 + 14 * _osc(t, 3.0, 0.7)),
                wRy=D2R(18 * _osc(t, 3.0, -1.6)), wLy=D2R(18 * _osc(t, 3.0, -0.1)),
                jump=0.12 * b, kL=D2R(18 * (1 - b)), kR=D2R(18 * (1 - b)), hLx=D2R(-9 * (1 - b)), hRx=D2R(-9 * (1 - b)),
                lean=D2R(-5 + 4 * (1 - b)), nod=D2R(-5), mouth=0.8, eye=1.1, brow=0.7)


def g_shoot(t, u):
    """Membidik lalu menembak berulang: kedua lengan lurus ke depan, badan menyamping, hentakan tiap letusan."""
    c = _cyc(t, 1.25)
    kick = math.exp(-c / 0.09)                       # hentakan sesaat setelah letusan, lalu kembali membidik
    return dict(aRx=D2R(-86 - 7 * kick), aRy=D2R(-4), eRx=D2R(6 + 8 * kick), aLx=D2R(-74 - 5 * kick), aLy=D2R(-26),
                eLx=D2R(34), wRx=D2R(-6 * kick), lean=D2R(7 - 5 * kick), twist=D2R(14), ctw=D2R(-10),
                htilt=D2R(7), nod=D2R(3 - 3 * kick), shR=0.01 * kick, kL=D2R(10), kR=D2R(6), brow=-0.6, eye=0.8,
                aim=1.0)


def g_cover(t, u):
    """Berlindung: meringkuk rendah dengan kedua tangan menutupi kepala, sedikit gemetar."""
    sh = _osc(t, 7.0)
    return dict(hLx=D2R(-72), hRx=D2R(-72), kL=D2R(112), kR=D2R(112), dz=-0.19, lean=D2R(34 + 1.5 * sh),
                aRx=D2R(-150), aLx=D2R(-150), aRy=D2R(-14), aLy=D2R(-14), eRx=D2R(118 + 3 * sh), eLx=D2R(118 - 3 * sh),
                nod=D2R(24), shL=0.012, shR=0.012, eye=0.5, sad=1.0, mouth=0.3)


def g_punch(t, u):
    """Memukul/berkelahi: tinju kanan dan kiri bergantian, badan ikut berputar."""
    o = _osc(t, 2.1)
    r, l = max(0.0, o) ** 0.7, max(0.0, -o) ** 0.7
    return dict(aRx=D2R(-34 - 52 * r), eRx=D2R(96 - 86 * r), aLx=D2R(-34 - 52 * l), eLx=D2R(96 - 86 * l),
                aRy=D2R(-6), aLy=D2R(-6), wRx=D2R(-10 * r), wLx=D2R(-10 * l), lean=D2R(9), twist=D2R(13 * (l - r)),
                ctw=D2R(11 * (l - r)), kL=D2R(12), kR=D2R(12), nod=D2R(4), brow=-0.9, smile=-0.6)


GEST = {
    # --- menyapa / berkomunikasi
    "lambai": g_wave,
    "tunjuk": g_point,
    "angguk": lambda t, u: dict(nod=D2R(14) * (0.5 - 0.5 * math.cos(2 * math.pi * 2.0 * t)),
                                lean=D2R(2.5) * (0.5 - 0.5 * math.cos(2 * math.pi * 2.0 * t - 0.9))),
    "geleng": lambda t, u: dict(hturn=D2R(24) * _osc(t, 2.0), ctw=D2R(4) * _osc(t, 2.0, -0.9),
                                htilt=D2R(2) * _osc(t, 1.0)),
    "hormat": lambda t, u: dict(aRy=D2R(78), eRy=D2R(118), wRy=D2R(-8), nod=D2R(-3), lean=D2R(-2), shR=0.006),
    "membungkuk": lambda t, u: dict(lean=D2R(38), nod=D2R(12), aRx=D2R(-8), aLx=D2R(-8), eRx=D2R(10), eLx=D2R(10),
                                    kL=D2R(6), kR=D2R(6)),
    "tepuk_tangan": g_clap,
    # --- emosi
    "sorak": g_cheer,
    "kaget": g_startle,
    "tertawa": lambda t, u: dict(mouth=0.65 + 0.3 * _osc(t, 6.0), lean=D2R(-7 + 3 * _osc(t, 6.0)),
                                 dz=0.008 * _osc(t, 6.0), shL=0.006 * _osc(t, 6.0, -0.5), shR=0.006 * _osc(t, 6.0, -0.5),
                                 nod=D2R(-6 + 3 * _osc(t, 6.0, -1.0)), ctilt=D2R(3) * _osc(t, 0.8), eye=0.45, brow=0.5),
    "sedih": lambda t, u: dict(nod=D2R(20) + D2R(2) * _osc(t, 0.3), lean=D2R(8) + D2R(1.5) * _osc(t, 0.3, -0.7),
                               aRx=D2R(-30), eRx=D2R(128) + D2R(3) * _osc(t, 0.6), aRy=D2R(-6), wRx=D2R(18),
                               hturn=D2R(6) * _osc(t, 0.45), shL=-0.009, shR=-0.009, sad=1.0, smile=-1.0),
    "marah": lambda t, u: dict(brow=-1.0, smile=-0.9, aRx=D2R(-12), aLx=D2R(-12), eRx=D2R(80) + D2R(5) * _osc(t, 2.5),
                               eLx=D2R(80) + D2R(5) * _osc(t, 2.5, 1.2), wRx=D2R(20), wLx=D2R(20), lean=D2R(7),
                               shL=0.008, shR=0.008, nod=D2R(3) * _osc(t, 2.5, -0.8), jump=0.03 * abs(_osc(t, 2.5))),
    "berpikir": lambda t, u: dict(aRx=D2R(-38), eRx=D2R(128) + D2R(3) * _osc(t, 1.4), aRy=D2R(-6), wRx=D2R(22),
                                  htilt=D2R(8) + D2R(3) * _osc(t, 0.35), nod=D2R(4) - D2R(2.5) * _osc(t, 0.35, 1.0),
                                  hturn=D2R(7) * _osc(t, 0.22), ctilt=D2R(2) * _osc(t, 0.35, -0.6), brow=-0.3),
    "melihat_jauh": lambda t, u: dict(aRy=D2R(72), eRy=D2R(128), wRy=D2R(-10), nod=D2R(-6), lean=D2R(6), eye=1.08,
                                      hturn=D2R(12) * _osc(t, 0.3), ctw=D2R(6) * _osc(t, 0.3, -0.6),
                                      ctilt=D2R(2) * _osc(t, 0.3, -1.0)),
    # --- bekerja / beraksi
    "menebang": g_chop,
    "menggali": g_dig,
    "membawa": lambda t, u: dict(aRx=D2R(-62), aLx=D2R(-62), eRx=D2R(28) + D2R(2.5) * _osc(t, 1.1),
                                 eLx=D2R(28) + D2R(2.5) * _osc(t, 1.1, 0.6), aRy=D2R(-6), aLy=D2R(-6),
                                 wRx=D2R(10), wLx=D2R(10), lean=D2R(-4)),
    "mendorong": lambda t, u: dict(lean=D2R(22), aRx=D2R(-78), aLx=D2R(-78), eRx=D2R(12) + D2R(6) * _osc(t, 1.5),
                                   eLx=D2R(12) + D2R(6) * _osc(t, 1.5), wRx=D2R(-30), wLx=D2R(-30), nod=D2R(-8)),
    # benda dipegang di depan perut/dada, agak ke samping: tidak boleh menutupi wajah
    "memegang": lambda t, u: dict(aRx=D2R(-40) + D2R(2) * _osc(t, 0.5), eRx=D2R(62) + D2R(3) * _osc(t, 0.5, -0.8),
                                  aRy=D2R(12), wRx=D2R(6) + D2R(4) * _osc(t, 0.5, -1.5), nod=D2R(5)),
    "mengangkat_tinggi": lambda t, u: dict(aRx=D2R(-165), aRy=D2R(8) + D2R(4) * _osc(t, 1.2), eRx=D2R(6),
                                           wRy=D2R(8) * _osc(t, 1.2, -1.0), ctilt=D2R(2) * _osc(t, 1.2, 0.4), nod=D2R(-8)),
    "melempar": g_throw,
    "menulis": lambda t, u: dict(aRx=D2R(-46), eRx=D2R(82) + D2R(3) * _osc(t, 3.0), wRx=D2R(10) + D2R(9) * _osc(t, 5.2),
                                 wRy=D2R(8) * _osc(t, 3.9), nod=D2R(14) + D2R(1.5) * _osc(t, 0.8), lean=D2R(6),
                                 hturn=D2R(3) * _osc(t, 0.6)),
    "lompat": g_jump,
    "menari": lambda t, u: dict(aRy=D2R(70 + 50 * _osc(t, 2.0)), aLy=D2R(70 - 50 * _osc(t, 2.0)),
                                eRy=D2R(20 + 18 * _osc(t, 2.0, -0.8)), eLy=D2R(20 - 18 * _osc(t, 2.0, -0.8)),
                                wRy=D2R(16 * _osc(t, 2.0, -1.6)), wLy=D2R(-16 * _osc(t, 2.0, -1.6)),
                                twist=D2R(14) * _osc(t, 2.0), ctw=D2R(-10) * _osc(t, 2.0, -0.6), tilt=D2R(7) * _osc(t, 2.0, 0.5),
                                htilt=D2R(5) * _osc(t, 2.0, -1.0), jump=0.05 * abs(_osc(t, 2.0)), kL=D2R(15), kR=D2R(15)),
    "duduk": lambda t, u: dict(hLx=D2R(-82), hRx=D2R(-82), kL=D2R(84), kR=D2R(84), dz=-0.17, lean=D2R(-4)),
    "jongkok": lambda t, u: dict(hLx=D2R(-75), hRx=D2R(-75), kL=D2R(115), kR=D2R(115), dz=-0.19, lean=D2R(18),
                                 aRx=D2R(-40), aLx=D2R(-40), eRx=D2R(40), eLx=D2R(40)),
    "jatuh": g_fall,
    # --- adegan genting
    "menembak": g_shoot,
    "berlindung": g_cover,
    "memukul": g_punch,
}
HOLD = {"duduk", "jongkok", "jatuh", "membawa", "memegang", "mendorong", "menembak", "berlindung"}  # pose yang ditahan (naik-turun cepat)
RIGID = {"duduk", "jongkok", "jatuh", "berlindung"}   # seluruh badan pindah bersamaan (tanpa gerak susulan per sendi)
EKSPRESI = {
    "netral": {}, "senang": dict(brow=0.5, grin=1.0), "sedih": dict(sad=1.0, smile=-1.0),
    "marah": dict(brow=-1.0, smile=-0.9), "kaget": dict(brow=1.0, eye=1.25, mouth=0.55),
    "takut": dict(sad=1.0, eye=1.2, mouth=0.35), "serius": dict(brow=-0.45, smile=0.0),
}
# gerak susulan: kelompok sendi -> (jeda mulai [detik], seberapa jauh melewati sasaran sebelum menetap).
# Badan bergerak dulu, lalu bahu, kepala, siku, dan terakhir pergelangan — bukan semuanya serempak seperti robot.
LAG = {}
for _keys, _lag, _over in ((("lean", "tilt", "twist", "ctw", "ctilt"), 0.0, 0.05),
                           (("aRx", "aRy", "aLx", "aLy", "shL", "shR"), 0.03, 0.06),
                           (("nod", "htilt", "hturn"), 0.06, 0.05),
                           (("eRx", "eRy", "eLx", "eLy"), 0.09, 0.06),
                           (("wRx", "wRy", "wLx", "wLy"), 0.14, 0.12)):
    for _k in _keys:
        LAG[_k] = (_lag, _over)


def _ease_over(u, over):
    """0 -> 1 halus; over > 0: sedikit melewati sasaran lalu kembali menetap (akhir gerak tidak 'mengerem mati')."""
    if u <= 0:
        return 0.0
    v = smooth(u)
    if over and 0.55 < u < 1.35:
        v += over * math.sin(math.pi * (u - 0.55) / 0.8) ** 2
    return v


def _blend(t, s, e, ramp, lag=0.0, over=0.0):
    """Bobot aksi 0..1 untuk satu kelompok sendi: masuk setelah jeda lalu sedikit lewat sasaran, keluar halus."""
    if t <= s + lag or t >= e + lag:
        return 0.0
    r = max(1e-3, min(ramp, (e - s) / 2))
    return _ease_over((t - s - lag) / r, over) * smooth((e + lag - t) / r)


def _foot(fwd, mengayun):
    """Kemiringan telapak (derajat; + = ujung kaki turun) selama satu langkah. fwd: -1 kaki di belakang .. 1 di depan."""
    if mengayun:    # mengayun ke depan: ujung kaki tertinggal turun, lalu terangkat menjelang tumit mendarat
        y = (fwd + 1) / 2
        return lerp(8.0, 26.0, y / 0.12) if y < 0.12 else lerp(26.0, -13.0, smooth((y - 0.12) / 0.88))
    x = (1 - fwd) / 2   # menapak: tumit mendarat -> telapak rata -> tumit mulai terangkat
    if x < 0.2:
        return lerp(-13.0, 0.0, smooth(x / 0.2))
    return lerp(0.0, 8.0, smooth((x - 0.82) / 0.18)) if x > 0.82 else 0.0


class Actor:
    def __init__(self, data, rig, idx):
        self.id = data["id"]
        self.rig = rig
        self.s = rig["s"]
        if rig.get("kind") == "manusia":
            self.h, self.w = rig["h"], rig["w"]
        else:
            r_, top_ = bounds(rig["root"])        # ukuran sebenarnya termasuk topi/rambut/lengan
            self.h, self.w = max(top_, 1.3 * rig["s"]), max(2 * r_, 0.6 * rig["s"])
        self.p0 = v2(data.get("posisi", [0, 0]))
        self.aksi = sorted(data.get("aksi") or [], key=lambda a: float(a.get("mulai", 0)))
        self.walks = [a for a in self.aksi if a.get("jenis") in ("jalan", "lari") and a.get("ke") is not None]
        self.hadap = data.get("hadap", 0)
        self.ekspresi = EKSPRESI.get(data.get("ekspresi") or "netral", {})
        self.toff = float(data.get("_toff", 0.0))
        self.held = None   # diisi attach_item kalau tokoh memegang benda
        self.st = None     # keadaan gerak (diisi animate); tokoh lain membacanya: siapa yang sedang bicara
        self.sub = 0       # berapa kali per frame geraknya dihitung (0 = cara lama)
        self.seed = idx * 1.7 + 0.3
        self.rate = 0.9 + 0.22 * ((idx * 0.6180339) % 1.0)   # tempo gerak tiap orang sedikit berbeda (tidak serempak)
        # pengaturan gerak tokoh luwes (halaman Aset); tanpa itu semua pengali 1.0 = gerak persis seperti sebelumnya
        self.k_pegas = self.k_ramp = self.k_ayun = self.k_lutut = self.k_tumpu = 1.0
        self.ramp = 0.25                # lama percepatan & perlambatan langkah (detik)
        g = rig.get("gerak")
        if g:
            h = g["halus"]
            self.rate *= g["tempo"]
            self.k_pegas = 1.0 - 0.42 * h      # pegas lebih lunak: sendi menyusul lebih lama, gerak mengalir
            self.k_ramp = 1.0 + 0.9 * h        # isyarat masuk dan keluar lebih landai
            self.k_ayun = g["ayun"]
            self.ramp = 0.25 + 0.4 * h
            # langkah: lutut tidak pernah hampir lurus (dekat lurus sudutnya berubah menyentak) dan pinggul berpindah
            # dari satu kaki penumpu ke kaki lain lebih landai
            self.k_lutut = 1.0 + 1.0 * h
            self.k_tumpu = 1.0 + 2.0 * h
        rng = random.Random(idx + 11)
        self.blinks, t = [], rng.uniform(0.6, 2.0)
        while t < 600:
            self.blinks.append(t)
            t += rng.uniform(2.2, 4.6)

    def path(self):
        pts, cur = [self.p0], self.p0
        for w in self.walks:
            cur = v2(w["ke"])
            pts.append(cur)
        return pts

    def pos(self, t):
        cur = self.p0
        for w in self.walks:
            a, b, dst = float(w["mulai"]), float(w["selesai"]), v2(w["ke"])
            if t <= a:
                return cur
            if t < b:
                return cur.lerp(dst, _trapezoid((t - a) / (b - a), b - a, self.ramp))
            cur = dst
        return cur

    def z(self, t):
        kursi = getattr(self, "kursi", None)   # 2.38: duduk di kursi = kepala & badan lebih rendah (untuk kamera)
        if not kursi:
            return 0.0
        turun = 0.0
        for s0, e1, lift in kursi:
            turun = max(turun, window(t, s0, e1, 0.22 * self.k_ramp) * max(0.0, 0.258 * self.s - lift))
        return -turun

    def walking(self, t):
        for w in self.walks:
            if float(w["mulai"]) <= t < float(w["selesai"]):
                return w
        return None

    def facing_target(self, t, actors, cam_xy):
        h = hadap_interaksi(self, t, actors)    # selama interaksi: menghadap mitranya / bendanya
        if h is not None:
            return h
        val = self.hadap
        for a in self.aksi:
            if a.get("jenis") == "hadap" and float(a.get("mulai", 0)) <= t:
                val = a.get("ke", val)
        h = _resolve_facing(val, self.pos(t), t, actors, cam_xy)
        if h is not None and val == "kamera" and any(
                a.get("jenis") == "gerak_bebas" and float(a.get("mulai", 0)) - 0.4 <= t <= float(a.get("selesai", 0))
                for a in self.aksi):
            # gerak bebas: tiga perempat ke kamera, bukan lurus (tangan tidak tertutup kepala saat membungkuk)
            h += math.radians(35)
        return h


def _trapezoid(u, dur, ramp=0.25):
    """Posisi 0..1 dengan percepatan di awal & perlambatan di akhir (langkah terasa alami)."""
    r = min(ramp / max(dur, 1e-3), 0.5)
    v = 1 / (1 - r)
    if u < r:
        return 0.5 * v * u * u / r
    if u > 1 - r:
        return 1 - 0.5 * v * (1 - u) ** 2 / r
    return 0.5 * v * r + v * (u - r)


def _resolve_facing(val, p, t, actors, cam_xy):
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return math.radians(val)
    if isinstance(val, (list, tuple)) and len(val) >= 2:
        target = v2(val)
    elif val == "kamera" and cam_xy is not None:
        target = cam_xy
    elif val in actors:
        target = actors[val].pos(t)
    elif val in THINGS:
        target = THINGS[val].pos(t)
    else:
        return None
    d = target - p
    return math.atan2(d.x, -d.y) if d.length > 1e-3 else None


def _blink(actor, t):
    c = 0.0
    for b in actor.blinks:
        if b - 0.1 <= t <= b + 0.16:
            c = max(c, window(t, b - 0.1, b + 0.16, 0.09))
        elif b > t + 1:
            break
    return 1.0 - 0.9 * c


def _pose_lama(a, t, st, dt, actors, cam_xy):
    """(Cara lama, dipakai tokoh manusia realistis dan pembanding.) Pose lengkap tokoh pada detik t: gerak dasar (diam/jalan/lari) lalu ditimpa aksi yang sedang berlangsung.

    Lapisan gerak halus: (1) badan "hidup" saat berdiri (napas, pindah tumpuan kaki, kepala melirik pelan),
    (2) tiap aksi masuk bertahap per sendi (badan -> bahu -> kepala -> siku -> pergelangan) dan sedikit melewati
    sasaran sebelum menetap, (3) siku & pergelangan menyusul ayunan lengan saat berjalan, telapak kaki rata saat
    menapak dan menekuk saat melangkah, (4) badan terbawa saat mulai/berhenti berjalan, kepala menoleh lebih dulu
    sebelum badan berputar.
    """
    p = a.pos(t)
    step = (p - st["prev"]).length
    st["prev"] = p
    speed = step / dt
    w = a.walking(t)
    run_t = 1.0 if (w is not None and w.get("jenis") == "lari") else 0.0
    st["run"] += (run_t - st["run"]) * min(1.0, 8 * dt)
    rw = st["run"]
    M = {k: lerp(WALK[k], RUN[k], rw) for k in ("stride", "leg", "knee", "arm", "bob", "lean")}
    if a.rig.get("kind") == "manusia":   # langkah mengikuti panjang kaki sebenarnya (telapak tidak meluncur)
        M["leg"] *= 0.8
        M["stride"] = 1.9 * (a.rig["thigh"] + a.rig["shin"]) * a.s * math.sin(D2R(M["leg"]))
    if a.rig.get("skirt"):   # rok panjang/sarung: langkah kecil supaya kaki tidak menembus kain
        M["stride"], M["leg"], M["knee"] = M["stride"] * 0.6, M["leg"] * 0.58, M["knee"] * 0.5
    st["amp"] += (min(1.0, speed / 0.6) - st["amp"]) * min(1.0, 9 * dt)
    amp = st["amp"]
    still = 1.0 - amp
    st["dist"] += step
    # badan terbawa: condong tertinggal saat mulai melangkah, terdorong ke depan lalu menetap saat berhenti
    acc = max(-12.0, min(12.0, (speed - st["spd"]) / dt))
    st["spd"] = speed
    st["rock_v"] += (-0.45 * acc - 70.0 * st["rock"] - 10.0 * st["rock_v"]) * dt
    st["rock"] += st["rock_v"] * dt
    if w is not None and speed > 0.03:
        d = v2(w["ke"]) - a.pos(float(w["mulai"]))
        target = math.atan2(d.x, -d.y)
    else:
        target = a.facing_target(t, actors, cam_xy)
    lead = 0.0
    if st["heading"] is None:
        st["heading"] = target if target is not None else 0.0
    elif target is not None:
        st["turn_v"] += (wrap(target - st["heading"]) * 110.0 - st["turn_v"] * 19.0) * dt
        st["heading"] += st["turn_v"] * dt
        lead = max(-0.5, min(0.5, 0.5 * wrap(target - st["heading"])))   # kepala menoleh lebih dulu daripada badan
    st["lead"] += (lead - st["lead"]) * min(1.0, 13 * dt)
    phase = st["dist"] / M["stride"] * math.pi
    sw, cw = math.sin(phase), math.cos(phase)
    swl = math.sin(phase - 0.55)            # siku menyusul ayunan bahu
    swing = D2R(M["leg"]) * amp * sw
    tt = t + a.toff
    sd = a.seed
    breath = math.sin(2 * math.pi * tt / 3.3 + sd)
    sway = math.sin(2 * math.pi * tt / 5.3 + sd * 2)
    e0 = lerp(WALK["elbow"][0], RUN["elbow"][0], rw)
    e1 = lerp(WALK["elbow"][1], RUN["elbow"][1], rw)
    wr = D2R(10) * amp * cw                 # pergelangan tertinggal dari lengan bawah
    P = dict(
        x=p.x, y=p.y, heading=st["heading"], jump=0.0, fall=0.0,
        dx=0.016 * amp * sw, dz=M["bob"] * amp * (0.5 - 0.5 * math.cos(2 * phase)) + 0.004 * breath,
        lean=a.rig["hunch"] + M["lean"] * amp + 0.012 * breath + st["rock"],
        tilt=0.03 * amp * sw + 0.012 * sway * still,
        twist=0.07 * amp * sw + 0.03 * still * _noise(tt, sd + 7.0, 0.09),
        ctw=-0.17 * amp * sw, ctilt=0.0, lroll=0.0,   # pinggul ikut kaki, dada berlawanan arah (alami)
        hLx=-swing, hRx=swing, kL=D2R(M["knee"]) * amp * smooth(cw), kR=D2R(M["knee"]) * amp * smooth(-cw),
        fL=D2R(_foot(sw, cw > 0)) * amp, fR=D2R(_foot(-sw, cw < 0)) * amp,
        aLx=M["arm"] * swing + 0.04 * still * _noise(tt, sd + 2.0, 0.21),
        aRx=-M["arm"] * swing + 0.04 * still * _noise(tt, sd + 3.3, 0.19),
        aLy=0.02 * breath, aRy=0.02 * breath, shL=0.004 * breath, shR=0.004 * breath,
        eLx=D2R(e0 + e1 * amp * (0.5 - 0.5 * swl) + 4 * still * _noise(tt, sd + 4.1, 0.23)),
        eRx=D2R(e0 + e1 * amp * (0.5 + 0.5 * swl) + 4 * still * _noise(tt, sd + 5.2, 0.2)), eLy=0.0, eRy=0.0,
        wLx=wr, wRx=-wr, wLy=0.0, wRy=0.0,
        nod=-a.rig["hunch"] * 0.6 - 0.02 * amp * math.cos(2 * phase) + D2R(2.5) * still * _noise(tt, sd + 9.0, 0.16),
        htilt=D2R(2.5) * math.sin(2 * math.pi * tt / 4.1 + sd),
        hturn=-0.04 * amp * sw + D2R(7) * still * _noise(tt, sd + 5.0, 0.12) + st["lead"],
        mouth=0.0, smile=1.0, brow=0.0, sad=0.0, eye=1.0, grin=0.0)
    P.update(a.ekspresi)
    dz0 = P["dz"]
    talk, calm = 0.0, 0.0
    for act in a.aksi:
        kind = act.get("jenis")
        s, e = float(act.get("mulai", 0)), float(act.get("selesai", act.get("mulai", 0) + 1))
        if kind == "bicara":
            if s <= t <= e:
                words = act.get("kata")
                if words:
                    for ws, we in words:
                        if ws <= t <= we:
                            u = (t - ws) / max(we - ws, 1e-3)
                            talk = max(talk, math.sin(math.pi * u) ** 0.6 * (0.65 + 0.35 * _osc(t, 9.0)))
                else:
                    talk = max(talk, _talk(tt, sd) * window(t, s, e, 0.1))
            if s < t < e + 0.2:   # tangan ikut "bicara": lengan, lalu siku, lalu pergelangan
                for key, val in dict(aRx=D2R(-26) + D2R(4) * _osc(tt, 0.85), eRx=D2R(60) + D2R(16) * _osc(tt, 1.7),
                                     wRx=D2R(10) + D2R(14) * _osc(tt, 1.7, -0.9), aLx=D2R(-16),
                                     eLx=D2R(46) + D2R(12) * _osc(tt, 1.3, 1.0),
                                     wLx=D2R(8) + D2R(10) * _osc(tt, 1.3, 0.1)).items():
                    lag, over = LAG.get(key, (0.0, 0.0))
                    P[key] = lerp(P[key], val, _blend(t, s, e, 0.25, lag, over))
            continue
        fn = GEST.get(kind)
        if fn is None:
            continue
        ramp = 0.22 if kind in HOLD else 0.34
        k0 = window(t, s, e, ramp)
        done = kind == "jatuh" and t >= e    # yang sudah jatuh tetap tergeletak
        if k0 <= 0 and not done and t >= e + 0.2:
            continue
        if t <= s:
            continue
        u = (t - s) / max(e - s, 1e-3)
        vals = fn(tt * a.rate, min(1.0, max(0.0, u)))
        if kind in ("memegang", "menulis") and a.held and a.held["wide"]:
            # benda lebar dipegang rendah (lengan bawah mendatar setinggi perut), wajah tetap terlihat
            vals = dict(aRx=D2R(-14), eRx=D2R(76), aRy=D2R(8), nod=D2R(8 if kind == "memegang" else 16))
        if kind in RIGID:
            calm = max(calm, 1.0 if done else k0)
        for key, val in vals.items():
            if done:
                k = 1.0
            elif kind in RIGID or key not in LAG:
                k = k0
            else:
                k = _blend(t, s, e, ramp, *LAG[key])
            if k:
                base = 1.0 if key in ("eye", "smile") else 0.0
                P[key] = lerp(P.get(key, base), val, k)
    st["mouth"] += (talk - st["mouth"]) * min(1.0, 24 * dt)
    P["mouth"] = max(P["mouth"], st["mouth"])
    # berdiri santai: berat badan pindah pelan dari satu kaki ke kaki lain (pinggul bergeser, bahu miring
    # berlawanan, lutut kaki yang bebas sedikit menekuk) — telapak kaki tetap di tempat
    lt, ls = a.rig.get("thigh", L_THIGH), a.rig.get("shin", L_SHIN)
    rest = still * (1.0 - calm)
    ws_ = _noise(tt, sd * 1.3, 0.085) * rest
    shift = 0.02 * ws_
    P["dx"] += shift
    P["lroll"] = shift / (lt + ls + 0.05)
    P["tilt"] += -0.08 * ws_
    P["ctilt"] += 0.07 * ws_
    P["htilt"] += -0.03 * ws_
    P["kR"] += D2R(9) * max(0.0, ws_)
    P["hRx"] -= D2R(5) * max(0.0, ws_)
    P["kL"] += D2R(9) * max(0.0, -ws_)
    P["hLx"] -= D2R(5) * max(0.0, -ws_)
    # gerak kecil yang selalu ada (juga saat pose ditahan), supaya tidak ada sendi yang benar-benar beku
    P["aRx"] += D2R(1.2) * _noise(tt, sd + 11.0, 0.43)
    P["aLx"] += D2R(1.2) * _noise(tt, sd + 12.7, 0.39)
    P["eRx"] += D2R(2.0) * _noise(tt, sd + 13.9, 0.47)
    P["eLx"] += D2R(2.0) * _noise(tt, sd + 15.2, 0.41)
    P["wRx"] += D2R(4.0) * _noise(tt, sd + 16.6, 0.53)
    P["wLx"] += D2R(4.0) * _noise(tt, sd + 18.1, 0.49)
    P["hturn"] += D2R(1.5) * _noise(tt, sd + 19.4, 0.37)
    P["nod"] += D2R(1.2) * _noise(tt, sd + 20.8, 0.33)
    if a.held:   # tangan yang menggenggam benda: pergelangan hampir diam, supaya benda panjang tidak berayun liar
        P["wRx"] *= 0.3
        P["wRy"] *= 0.3
    air = min(1.0, P["jump"] / 0.12)       # di udara: ujung kaki menjuntai
    P["fL"] += D2R(22) * air
    P["fR"] += D2R(22) * air
    # tinggi pinggul mengikuti kaki: telapak kaki penopang selalu menapak tanah (jalan, jongkok, duduk, menggali)
    reach = max(lt * math.cos(P[h]) + ls * math.cos(P[h] + P[k]) for h, k in (("hLx", "kL"), ("hRx", "kR")))
    P["bz"] = (reach - lt - ls) * (1 - 0.45 * rw * amp) + dz0 * a.rig.get("k", 1.0)
    P["nod"] += D2R(3) * st["mouth"]
    return P


# gerak susulan versi pegas: sendi -> (kecepatan mengejar [Hz], redaman; < 1 = sedikit melewati sasaran lalu menetap)
PEGAS = {}
for _keys, _hz, _z in ((("lean", "tilt", "twist", "ctw", "ctilt"), 3.4, 0.85),
                       (("aRx", "aRy", "aLx", "aLy"), 4.6, 0.62), (("shL", "shR"), 4.5, 0.75),
                       (("nod", "htilt", "hturn"), 3.6, 0.8),
                       (("eRx", "eRy", "eLx", "eLy"), 4.3, 0.56), (("wRx", "wRy", "wLx", "wLy"), 3.9, 0.5)):
    for _k in _keys:
        PEGAS[_k] = (_hz, _z)
# isyarat yang diperhalus untuk gerak baru (lengan tidak terkunci lurus, badan ikut bekerja)
GEST_BARU = {
    "tunjuk": lambda t, u: dict(
        aRx=D2R(-74) + D2R(4) * (0.5 + 0.5 * _osc(t, 1.05)), aRy=D2R(9),
        eRx=D2R(15) + D2R(7) * (0.5 + 0.5 * _osc(t, 1.05, -0.8)), wRx=D2R(-5) + D2R(8) * (0.5 + 0.5 * _osc(t, 1.05, -1.5)),
        lean=D2R(6), ctw=D2R(10), twist=D2R(4), nod=D2R(2.5) * _osc(t, 1.05, -1.1) - D2R(2),
        aLx=D2R(10), eLx=D2R(30), aLy=D2R(3)),
    "hormat": lambda t, u: dict(aRy=D2R(76), eRy=D2R(116), wRy=D2R(-8), nod=D2R(-3), lean=D2R(-3), shR=0.006,
                                aLx=D2R(4), eLx=D2R(8), ctilt=D2R(1.5)),
    "lambai": lambda t, u: dict(
        aRy=D2R(116) + D2R(6) * _osc(t, 1.3, 0.4), eRy=D2R(40) + D2R(24) * _osc(t, 2.6),
        wRy=D2R(22) * _osc(t, 2.6, -1.0), htilt=D2R(5) + D2R(2.5) * _osc(t, 1.3, -0.6),
        ctilt=D2R(2.5) * _osc(t, 1.3, 0.3), ctw=D2R(-5), tilt=D2R(2) * _osc(t, 1.3, 0.9), aLx=D2R(6), eLx=D2R(26)),
}


def _ik_arm(r, side, target, atas=None):
    """Sudut bahu & siku supaya telapak tangan sisi `side` berada di `target` (koordinat dada tokoh, satuan tokoh).
    atas = True: siku di depan/atas (tangan ke wajah, meraih ke atas); False: siku di bawah (tangan di depan perut);
    None = dipilih dari tinggi sasaran. Dua cara itu tidak boleh berganti di tengah satu gerakan (lengan melompat)."""
    sx = 1.0 if side == "L" else -1.0
    v = Vector(target) - Vector((sx * abs(r["armx"]["L"]), 0.0, SHOULDER))
    lu, lf = r.get("upper", L_UPPER), r.get("fore", L_FORE) + 0.036
    d = max(abs(lu - lf) + 0.01, min(lu + lf - 0.004, v.length))
    if v.length > 1e-6:
        v = v * (d / v.length)
    e = math.pi - math.acos(max(-1.0, min(1.0, (lu * lu + lf * lf - d * d) / (2 * lu * lf))))
    y0, z0 = -lf * math.sin(e), -lu - lf * math.cos(e)
    hyp = math.hypot(v.x, v.z)
    if (v.z > 0.0) if atas is None else atas:
        z1, phi = hyp, math.atan2(v.x, v.z)
    else:
        z1, phi = -hyp, math.atan2(-v.x, -v.z)
    ax = wrap(math.atan2(z1, v.y) - math.atan2(z0, y0))
    ay = (phi - D2R(7)) if side == "R" else (-phi - D2R(7))
    return {f"a{side}x": ax, f"a{side}y": ay, f"e{side}x": e, f"e{side}y": 0.0}


def _mixp(p0, p1, k):
    """Campur dua pose (kamus sudut) dengan bobot k: gerak dari pose p0 ke p1 lewat busur yang alami."""
    return {key: lerp(p0.get(key, 0.0), p1.get(key, 0.0), k) for key in set(p0) | set(p1)}


def _face(r, dz=0.0, out=0.035):
    """Titik di depan wajah (koordinat dada): dz = lebih tinggi/rendah dari tengah wajah, out = jarak dari kulit."""
    f = r["face"]
    return Vector((0.0, f.y - out, r.get("neck", NECK) + f.z + dz))


def _circ(t, hz, ph=0.0):
    return math.cos(2 * math.pi * hz * t + ph), math.sin(2 * math.pi * hz * t + ph)


# Aksi yang tangannya harus SAMPAI ke sasaran (wajah, mulut, benda di depan badan): fungsi (t, u, rangka) -> pose.
def gi_cuci_muka(t, u, r):
    c, s_ = _circ(t, 1.5)
    F, w = _face(r, -0.02), 0.42 * r["R"]
    P = dict(wRx=D2R(-22), wLx=D2R(-22), lean=D2R(14), nod=D2R(12), eye=0.1, smile=0.7, shL=0.01, shR=0.01)
    P.update(_ik_arm(r, "R", (-w + 0.02 * c, F.y, F.z + 0.035 * s_), True))
    P.update(_ik_arm(r, "L", (w - 0.02 * c, F.y, F.z + 0.035 * s_), True))
    return P


def gi_gosok_tangan(t, u, r):
    c, s_ = _circ(t, 2.2)
    P = dict(nod=D2R(14), lean=D2R(6), wRx=D2R(12), wLx=D2R(12))
    P.update(_ik_arm(r, "R", (-0.022, -0.21 + 0.024 * c, 0.1 + 0.02 * s_), False))
    P.update(_ik_arm(r, "L", (0.022, -0.21 - 0.024 * c, 0.1 - 0.02 * s_), False))
    return P


def _to_mouth(r, k, low, dz, out, extra):
    """Tangan kanan dari posisi rendah `low` ke depan mulut/hidung (k 0..1)."""
    M = _face(r, dz, out)
    P = _mixp(_ik_arm(r, "R", low, False), _ik_arm(r, "R", (-0.025, M.y, M.z), True), k)
    P.update(extra)
    return P


def gi_minum(t, u, r):
    k = smooth(u / 0.3) * (1 - smooth((u - 0.8) / 0.2))      # angkat - tahan sambil mendongak - turunkan
    return _to_mouth(r, k, (-0.2, -0.17, 0.02), -0.36 * r["R"], 0.06,
                     dict(nod=D2R(-14) * smooth((k - 0.7) / 0.3), wRx=D2R(-38) * k, eye=1 - 0.55 * k, lean=D2R(-3) * k))


def gi_makan(t, u, r):
    k = smooth(0.5 - 0.5 * math.cos(2 * math.pi * 0.85 * t))  # 0 = di piring, 1 = di mulut
    P = _to_mouth(r, k, (-0.1, -0.21, 0.07), -0.36 * r["R"], 0.045,
                  dict(mouth=0.8 * smooth((k - 0.55) / 0.4), nod=D2R(7) * (1 - k), wRx=D2R(-20) * k))
    P.update(_ik_arm(r, "L", (0.11, -0.21, 0.05), False))    # tangan kiri memegang piring/mangkuk
    return P


def gi_mencium(t, u, r):
    k = smooth(u / 0.3) * (1 - smooth((u - 0.82) / 0.18))
    br = 0.5 + 0.5 * math.sin(2 * math.pi * 0.5 * t)
    return _to_mouth(r, k, (-0.19, -0.17, 0.04), -0.1 * r["R"], 0.07,
                     dict(eye=1 - 0.88 * k, nod=D2R(8) * k, shL=0.012 * br * k, shR=0.012 * br * k, lean=D2R(4) * k,
                          grin=0.7 * k, wRx=D2R(-18) * k))


def gi_mengoles(t, u, r):
    c, s_ = _circ(t, 1.3)
    F = _face(r, -0.08 * r["R"], 0.03)
    P = dict(htilt=D2R(7), hturn=D2R(9), wRx=D2R(-16), eye=0.7, lean=D2R(3))
    P.update(_ik_arm(r, "R", (-0.5 * r["R"] + 0.02 * c, F.y + 0.012, F.z - 0.02 + 0.03 * s_), True))
    return P


def gi_menuang(t, u, r):
    k = smooth(u / 0.35) * (1 - smooth((u - 0.82) / 0.18))
    P = dict(wRx=D2R(-70) * k, lean=D2R(8), nod=D2R(12), ctw=D2R(8))
    P.update(_ik_arm(r, "R", (-0.12, -0.31, 0.19 + 0.04 * k), False))
    P.update(_ik_arm(r, "L", (0.1, -0.23, 0.03), False))
    return P


def gi_mengaduk(t, u, r):
    c, s_ = _circ(t, 1.3)
    P = dict(nod=D2R(14), lean=D2R(8), ctw=D2R(3) * c)
    P.update(_ik_arm(r, "R", (-0.07 + 0.05 * c, -0.27 + 0.05 * s_, 0.1), False))
    P.update(_ik_arm(r, "L", (0.11, -0.22, 0.04), False))
    return P


def gi_memetik(t, u, r):
    k = smooth(0.5 - 0.5 * math.cos(2 * math.pi * 0.75 * t))  # 0 = menarik ke dada, 1 = meraih ke atas
    P = _mixp(_ik_arm(r, "R", (-0.12, -0.2, 0.14), False), _ik_arm(r, "R", (-0.15, -0.2, 0.64), True), k)
    P.update(dict(nod=D2R(-15) * k + D2R(7) * (1 - k), lean=D2R(-3) * k, wRx=D2R(-25) * k, ctilt=D2R(-4) * k))
    P.update(_ik_arm(r, "L", (0.1, -0.22, 0.07), False))     # tangan kiri menadah hasil petikan
    return P


def gi_mengelus(t, u, r):
    s_ = math.sin(2 * math.pi * 0.9 * t)
    P = dict(lean=D2R(13), nod=D2R(10), wRx=D2R(16), ctw=D2R(6) * s_, grin=0.5)
    P.update(_ik_arm(r, "R", (-0.1 + 0.1 * s_, -0.34, 0.03), False))
    return P


GEST_IK = {"cuci_muka": gi_cuci_muka, "gosok_tangan": gi_gosok_tangan, "minum": gi_minum, "makan": gi_makan,
           "mencium": gi_mencium, "mengoles": gi_mengoles, "menuang": gi_menuang, "mengaduk": gi_mengaduk,
           "memetik": gi_memetik, "mengelus": gi_mengelus}


# ------------------------------------------------------------------ interaksi & gerak bebas (versi 2.35)
# Aksi yang mengenai SASARAN: tokoh lain (bersalaman, berpelukan, tos, memberi, menepuk bahu) atau benda (menendang,
# meraih, menunjuk). Mesin mengatur sendiri jarak dan arah hadap (tokoh berjalan mendekat dulu kalau terlalu jauh),
# tangan diarahkan ke titik di dunia (bukan sekadar sudut sendi), dan benda yang ditendang melambung tepat saat
# kakinya mengenainya.
GERAK_DIR = HERE / "gerak"
JARAK_MITRA = {"bersalaman": 0.8, "berpelukan": 0.55, "tos": 0.85, "memberi": 0.74, "menerima": 0.74,
               "menepuk_bahu": 0.66}
PASANGAN = {"bersalaman": "bersalaman", "berpelukan": "berpelukan", "tos": "tos", "memberi": "menerima"}
U_TENDANG = 0.46          # saat kaki mengenai benda (pecahan lama aksi menendang)
U_SERAH = 0.55            # saat benda berpindah tangan (memberi/menerima)
SASARAN = set()           # id benda yang menjadi sasaran aksi (tidak digeser menjauh saat ditempatkan)
SERAH = []                # (pemberi, penerima, detik): benda genggam berpindah tangan
# lama paling singkat tiap interaksi (detik) supaya gerakannya utuh: tangan bertemu, bertahan, lalu kembali
IA_MIN = {"bersalaman": 1.6, "berpelukan": 1.8, "memberi": 1.6, "menerima": 1.6, "tos": 1.0, "menepuk_bahu": 1.0,
          "meraih": 1.0, "menendang": 1.1, "tunjuk": 0.8}
JEDA_IA = 0.3             # jeda antara dua aksi berurutan: tangan sempat turun dulu (tidak meleset ke aksi berikutnya)
_DUR = [0.0]              # panjang adegan (detik), diisi siapkan_interaksi
_GERAK_CACHE = {}


def _maju(h):
    """Arah depan tokoh di dunia untuk arah hadap h (depan tokoh = -Y lokal)."""
    return Vector((math.sin(h), -math.cos(h)))


def _kanan(h):
    """Arah kanan tokoh di dunia (sisi lengan kanan = -X lokal)."""
    return Vector((-math.cos(h), -math.sin(h)))


def _arah_ke(p, q):
    d = q - p
    return math.atan2(d.x, -d.y) if d.length > 1e-4 else None


def _ke_dada(a, P, W):
    """Titik dunia W -> koordinat dada tokoh (satuan tokoh), dengan pose P saat ini (arah hadap, condong, miring)."""
    r = a.rig
    d = Vector((W.x - P["x"], W.y - P["y"], W.z - P.get("jump", 0.0)))
    q = Matrix.Rotation(-P["heading"], 3, "Z") @ d / max(a.s, 1e-3)
    q = q - Vector((P.get("dx", 0.0), 0.0, r.get("hip", HIP) + a.st.get("bz_akhir", 0.0)))
    q = Euler((P["lean"] * 0.38, P["tilt"] * 0.5, P["twist"])).to_matrix().inverted() @ q
    q = q - Vector((0.0, 0.0, WAIST))
    return Euler((P["lean"] * 0.62, P["tilt"] * 0.5 + P["ctilt"], P.get("ctw", 0.0))).to_matrix().inverted() @ q


def _tinggi(a, z):
    """Tinggi z (satuan tokoh dari tanah) -> meter, untuk tokoh a."""
    return z * a.s


def _z_pinggang(a, dz=0.0):
    return _tinggi(a, a.rig.get("hip", HIP) + WAIST + dz)


def _z_bahu(a, dz=0.0):
    return _tinggi(a, a.rig.get("hip", HIP) + WAIST + SHOULDER + dz)


def _raih(a, P, side, W, atas=None):
    return _ik_arm(a.rig, side, _ke_dada(a, P, W), atas)


def ia_salaman(t, u, r, a, P, actors, act):
    b = actors.get(act.get("_mitra"))
    if b is None:
        return {}
    m = (a.pos(t) + b.pos(t)) / 2
    goyang = 0.035 * math.sin(2 * math.pi * 2.3 * t) * smooth((u - 0.3) / 0.12) * (1 - smooth((u - 0.78) / 0.12))
    W = Vector((m.x, m.y, 0.5 * (_z_pinggang(a, 0.05) + _z_pinggang(b, 0.05)) + goyang))
    P_ = _raih(a, P, "R", W, False)
    P_.update(wRx=D2R(-8), wRy=D2R(10), lean=D2R(7), nod=D2R(5) + D2R(4) * math.sin(2 * math.pi * 0.9 * t),
              grin=0.6, smile=1.0, brow=0.3)
    return P_


def ia_tos(t, u, r, a, P, actors, act):
    b = actors.get(act.get("_mitra"))
    if b is None:
        return {}
    # tos menyamping: tangan KANAN yang memulai bertemu tangan KIRI pasangannya di samping kepala (kepala kartun
    # besar dan lengan pendek: tepat di atas kepala tidak terjangkau, dan tangan tidak menabrak kepala)
    m = (a.pos(t) + b.pos(t)) / 2
    h = _arah_ke(a.pos(t), b.pos(t))
    if h is None:
        return {}
    balas = bool(act.get("_balas"))
    side = "L" if balas else "R"
    m = m + _kanan(h) * ((-1.0 if balas else 1.0) * 0.18 * 0.5 * (a.s + b.s))
    naik = smooth(u / 0.4)                                  # tangan naik, bertemu, lalu terpental sedikit
    pantul = 0.06 * math.sin(math.pi * min(1.0, max(0.0, (u - 0.5) / 0.25)))
    z = 0.5 * (_z_bahu(a, 0.26) + _z_bahu(b, 0.26))
    W = Vector((m.x, m.y, lerp(_z_pinggang(a, 0.1), z, naik)))
    W = W - (m - a.pos(t)).normalized().to_3d() * pantul if (m - a.pos(t)).length > 1e-4 else W
    P_ = _raih(a, P, side, W, True)
    P_.update({f"w{side}x": D2R(-30)}, lean=D2R(4), grin=0.9, smile=1.0, brow=0.6,
              mouth=0.25 * smooth((u - 0.45) / 0.1))
    return P_


def ia_pelukan(t, u, r, a, P, actors, act):
    b = actors.get(act.get("_mitra"))
    if b is None:
        return {}
    pa, pb = a.pos(t), b.pos(t)
    hb = _arah_ke(pb, pa)                                    # b menghadap a
    if hb is None:
        return {}
    bel = -_maju(hb)                                         # ke punggung b
    kb = _kanan(hb)
    erat = 0.3 + 0.7 * smooth(u / 0.35)
    P_ = {}
    for side, zz, lat in (("R", _z_bahu(b, -0.02), 1.0), ("L", _z_pinggang(b, 0.1), -1.0)):
        # lengan kanan memeluk di atas, lengan kiri di bawah (kedua tokoh sama, jadi lengan tidak saling menembus)
        c = pb + bel * (0.06 * b.s) + kb * (lat * 0.15 * b.s * (1 if side == "R" else -1)) * (1.2 - 0.4 * erat)
        P_.update(_raih(a, P, side, Vector((c.x, c.y, zz)), False))
    P_.update(lean=D2R(9) * erat, htilt=D2R(-16) * erat, hturn=D2R(-22) * erat, nod=D2R(4), eye=0.25 + 0.75 * (1 - erat),
              grin=0.8, smile=1.0, wRx=D2R(-10), wLx=D2R(-10))
    return P_


def ia_memberi(t, u, r, a, P, actors, act):
    b = actors.get(act.get("_mitra"))
    if b is None:
        return {}
    m = (a.pos(t) + b.pos(t)) / 2
    W = Vector((m.x, m.y, 0.5 * (_z_pinggang(a, 0.1) + _z_pinggang(b, 0.1))))
    terima = act.get("jenis") == "menerima"
    k = smooth((u - 0.05) / 0.35)                            # menjulurkan tangan
    pulang = smooth((u - 0.68) / 0.25)                       # setelah serah: kembali ke badan
    dekat = _ke_dada(a, P, Vector((a.pos(t).x, a.pos(t).y, _z_pinggang(a, 0.08))) + _maju(P["heading"]).to_3d() * (0.2 * a.s))
    tgt = _ke_dada(a, P, W)
    tgt = dekat.lerp(tgt, k)
    if pulang > 0:
        tgt = tgt.lerp(dekat, pulang)
    P_ = _ik_arm(r, "R", tgt, False)
    P_.update(lean=D2R(8) * k * (1 - pulang), nod=D2R(10) * k, grin=0.5, smile=1.0, wRx=D2R(-10))
    if terima:
        P_.update(_ik_arm(r, "L", tgt + Vector((0.07, 0.0, -0.05)), False))   # tangan kiri ikut menadah
    return P_


def ia_tepuk_bahu(t, u, r, a, P, actors, act):
    b = actors.get(act.get("_mitra"))
    if b is None or b.st is None or b.st.get("heading") is None:
        return {}
    hb = b.st["heading"]
    pb = b.pos(t)
    tepuk = 0.03 * max(0.0, math.sin(2 * math.pi * 2.4 * t)) * smooth((u - 0.3) / 0.1) * (1 - smooth((u - 0.8) / 0.1))
    pilih = []
    for sg in (1.0, -1.0):
        c = pb + _kanan(hb) * (sg * abs(b.rig["armx"]["L"]) * b.s)
        pilih.append(((c - a.pos(t)).length, c))
    c = min(pilih, key=lambda x: x[0])[1]
    P_ = _raih(a, P, "R", Vector((c.x, c.y, _z_bahu(b, 0.05) + tepuk)), True)
    P_.update(lean=D2R(5), grin=0.5, smile=1.0, nod=D2R(5), wRx=D2R(-20))
    return P_


def _titik_benda(th, t, a=None):
    """Titik sasaran di benda: tengahnya pada ketinggian yang terjangkau tangan tokoh."""
    p = th.mid(t)
    z0 = th.z(t)
    zt = z0 + min(th.h, 2.2) * 0.75
    if a is not None:
        zt = max(_z_pinggang(a, -0.25), min(_z_bahu(a, 0.35), zt))
    return Vector((p.x, p.y, zt))


def ia_raih(t, u, r, a, P, actors, act):
    th = THINGS.get(act.get("_benda") or "")
    if th is None:
        return {}
    W = _titik_benda(th, t, a)
    k = smooth(u / 0.4)
    dekat = _ke_dada(a, P, Vector((a.pos(t).x, a.pos(t).y, _z_pinggang(a, 0.05))) + _maju(P["heading"]).to_3d() * (0.15 * a.s))
    tgt = dekat.lerp(_ke_dada(a, P, W), k)
    P_ = _ik_arm(r, "R", tgt, W.z > _z_bahu(a))
    P_.update(lean=D2R(10) * k, nod=D2R(8), wRx=D2R(-10))
    return P_


def ia_tunjuk(t, u, r, a, P, actors, act):
    if act.get("_mitra") in actors:
        b = actors[act["_mitra"]]
        W = Vector((b.pos(t).x, b.pos(t).y, _z_bahu(b, 0.2)))
    elif act.get("_benda") in THINGS:
        W = _titik_benda(THINGS[act["_benda"]], t)
    else:
        return {}
    bahu = Vector((-abs(r["armx"]["L"]), 0.0, SHOULDER))
    arah = _ke_dada(a, P, W) - bahu
    if arah.length < 1e-4:
        return {}
    jangkau = r.get("upper", L_UPPER) + r.get("fore", L_FORE)
    P_ = _ik_arm(r, "R", bahu + arah.normalized() * (0.9 * jangkau), arah.z > 0)
    P_.update(wRx=D2R(-5), lean=D2R(4), nod=D2R(-2))
    return P_


def g_tendang(t, u):
    """Menendang dengan kaki kanan: ancang-ancang ke belakang, mengayun cepat (mengenai benda di U_TENDANG), lanjut
    ke atas, lalu kembali. Kaki kiri menumpu dengan lutut sedikit menekuk; lengan mengimbangi."""
    if u < 0.36:
        k = smooth(u / 0.36)
        h, kn, f = lerp(0, 38, k), lerp(8, 92, k), lerp(0, 25, k)
    elif u < 0.52:
        k = (u - 0.36) / 0.16                       # ayunan cepat (tanpa perlambatan di tengah)
        h, kn, f = lerp(38, -62, k ** 1.2), lerp(92, 8, min(1.0, k * 1.25)), 30
    elif u < 0.68:
        k = smooth((u - 0.52) / 0.16)
        h, kn, f = lerp(-62, -72, k), lerp(8, 18, k), lerp(30, 15, k)
    else:
        k = smooth((u - 0.68) / 0.32)
        h, kn, f = lerp(-72, 0, k), lerp(18, 6, k), lerp(15, 0, k)
    ayun = smooth((u - 0.36) / 0.2)
    return dict(hRx=D2R(h), kR=D2R(kn), fR=D2R(f), hLx=D2R(-6), kL=D2R(16),
                lean=D2R(lerp(6, -12, ayun)), aLy=D2R(48), aLx=D2R(lerp(10, -30, ayun)), eLx=D2R(30),
                aRy=D2R(22), aRx=D2R(lerp(-25, 30, ayun)), eRx=D2R(35), twist=D2R(lerp(-10, 12, ayun)),
                ctw=D2R(lerp(8, -10, ayun)), nod=D2R(14), brow=-0.3)


IA = {"bersalaman": ia_salaman, "tos": ia_tos, "berpelukan": ia_pelukan, "memberi": ia_memberi,
      "menerima": ia_memberi, "menepuk_bahu": ia_tepuk_bahu, "meraih": ia_raih, "tunjuk": ia_tunjuk}


def _kosong_sejak(a, s):
    """Detik paling akhir sebelum s yang sudah tidak dipakai aksi lain tokoh a (selain bicara/hadap)."""
    t0 = 0.0
    for x in a.aksi:
        if x.get("jenis") in ("bicara", "hadap") or x.get("_sintetis"):
            continue
        xe = float(x.get("selesai", 0))
        if float(x.get("mulai", 0)) < s and xe <= s + 1e-6:
            t0 = max(t0, xe)
    return t0


def _atur_waktu(a, act, mulai):
    """Aksi interaksi dimulai pada `mulai` dengan lamanya yang utuh (paling singkat IA_MIN); aksi tokoh ini yang
    sesudahnya ikut bergeser supaya tidak bertumpuk (dipadatkan kalau melewati akhir adegan)."""
    s, e = float(act["mulai"]), float(act["selesai"])
    lama = max(e - s, IA_MIN.get(act.get("jenis"), 1.0))
    akhir = _DUR[0] or 1e9
    mulai = max(s, mulai)
    if mulai + lama > akhir:
        lama = max(IA_MIN.get(act.get("jenis"), 1.0), akhir - mulai)
    act["mulai"], act["selesai"] = round(mulai, 3), round(mulai + lama, 3)
    batas = act["selesai"] + JEDA_IA
    for x in sorted(a.aksi, key=lambda q: float(q.get("mulai", 0))):
        if x is act or x.get("jenis") in ("bicara", "hadap") or x.get("_sintetis") or float(x.get("mulai", 0)) < s:
            continue
        xs, xe = float(x.get("mulai", 0)), float(x.get("selesai", 0))
        if xs < batas:
            geser = batas - xs
            xs, xe = xs + geser, xe + geser
            if xe > akhir:   # dipadatkan sampai akhir adegan (tetap sedikitnya separuh lama paling singkatnya)
                xe = max(akhir, xs + 0.5 * IA_MIN.get(x.get("jenis"), 1.0))
            x["mulai"], x["selesai"] = round(xs, 3), round(xe, 3)
        batas = max(batas, float(x["selesai"]) + (JEDA_IA if x.get("jenis") in INTERAKSI_SEMUA else 0.0))


def _dekati(a, act, titik, cepat=1.1, siap=-0.2):
    """Sisipkan langkah menuju `titik` sebelum aksi interaksi (kalau tokohnya belum di sana). Mengembalikan detik
    tibanya. Kalau waktunya kurang, tokoh melangkah lebih cepat (tetap berjalan); kalau masih kurang, aksinya mulai
    `siap` detik sesudah tiba (negatif = tangan sudah terulur pada langkah terakhir) dengan lamanya yang utuh, dan
    aksi sesudahnya ikut bergeser."""
    s, e = float(act["mulai"]), float(act["selesai"])
    p = a.pos(s)
    jauh = (titik - p).length
    if jauh < 0.12 * a.s:
        return s
    kosong = _kosong_sejak(a, s)
    sk = max(a.s, 0.4)
    lama = jauh / (cepat * sk) + 0.35
    if kosong + lama > s - siap:      # waktunya kurang: langkah dipercepat sampai jalan cepat (bukan berlari)
        ada = max(0.65, s - siap - kosong)
        cepat = min(1.7, max(cepat, jauh / (max(ada - 0.35, 0.3) * sk)))
        lama = jauh / (cepat * sk) + 0.35
    t0 = max(kosong, s - lama)
    t1 = t0 + lama
    langkah = {"jenis": "jalan", "mulai": round(t0, 3), "selesai": round(t1, 3), "ke": [titik.x, titik.y],
               "_sintetis": True}
    a.aksi = sorted(a.aksi + [langkah], key=lambda x: float(x.get("mulai", 0)))
    a.walks = [x for x in a.aksi if x.get("jenis") in ("jalan", "lari") and x.get("ke") is not None]
    if t1 > s - siap:
        _atur_waktu(a, act, t1 + siap)
    CLEAR.append((p, titik, 0.9))
    return t1


def siapkan_interaksi(actors, dur=0.0):
    """Setelah tokoh dibuat: sasaran tiap aksi interaksi dicari, tokoh didekatkan ke sasarannya, mitra yang belum
    punya aksi pasangannya diberi, benda yang ditendang diberi lintasan melambung, serah-terima benda dicatat."""
    _DUR[0] = float(dur or 0.0)
    for a in list(actors.values()):
        for act in sorted(a.aksi, key=lambda q: float(q.get("mulai", 0))):
            kind, sas = act.get("jenis"), str(act.get("sasaran") or "")
            if not sas or kind not in INTERAKSI_SEMUA or act.get("_siap"):
                continue
            act["_siap"] = True
            _atur_waktu(a, act, float(act["mulai"]))   # lamanya utuh, tidak bertumpuk dengan aksi sesudahnya
            if sas in actors and sas != a.id:
                b = actors[sas]
                act["_mitra"] = b.id
                if kind in JARAK_MITRA:
                    s = float(act["mulai"])
                    pb = b.pos(s)
                    arah = (a.pos(s) - pb)
                    arah = arah.normalized() if arah.length > 1e-3 else _kanan(0.0) * -1
                    jarak = JARAK_MITRA[kind] * 0.5 * (a.s + b.s)
                    _dekati(a, act, pb + arah * jarak)
                pas = PASANGAN.get(kind)
                if pas and not any(x.get("jenis") == pas and x.get("sasaran") == a.id
                                   and abs(float(x.get("mulai", 0)) - float(act["mulai"])) < 1.0 for x in b.aksi):
                    b.aksi = sorted(b.aksi + [{"jenis": pas, "sasaran": a.id, "mulai": act["mulai"],
                                               "selesai": act["selesai"], "_siap": True, "_mitra": a.id,
                                               "_balas": True}],
                                    key=lambda x: float(x.get("mulai", 0)))
                else:
                    for x in b.aksi:   # pasangan yang sudah ditulis: waktunya disamakan
                        if x.get("jenis") == pas and x.get("sasaran") == a.id:
                            x["mulai"], x["selesai"], x["_siap"], x["_mitra"] = act["mulai"], act["selesai"], True, a.id
                            x["_balas"] = True
                if kind == "memberi" and a.held:
                    s, e = float(act["mulai"]), float(act["selesai"])
                    SERAH.append((a, b, s + U_SERAH * (e - s)))
            elif sas in THINGS:
                th = THINGS[sas]
                act["_benda"] = sas
                s = float(act["mulai"])
                pb = th.mid(s)
                if kind == "menendang":
                    tuju = v2(act["ke"]) if len(act.get("ke") or []) >= 2 else None
                    arah = (tuju - pb) if tuju is not None else (pb - a.pos(s))
                    arah = arah.normalized() if arah.length > 1e-3 else Vector((0.0, 1.0))
                    h = math.atan2(arah.x, -arah.y)
                    rb = max(0.04, min(th.h, 2 * th.r) / 2)
                    berdiri = pb - arah * (0.2 * a.s + 0.6 * rb) - _kanan(h) * (abs(a.rig["legx"]["L"]) * a.s)
                    _dekati(a, act, berdiri, cepat=1.6, siap=0.35)   # sempat berhenti & membidik dulu
                    s, e = float(act["mulai"]), float(act["selesai"])
                    tc = s + U_TENDANG * (e - s)
                    jarak = (tuju - pb).length if tuju is not None else 7.0
                    jarak = max(1.0, min(25.0, jarak))
                    akhir = pb + arah * jarak
                    th.acts = sorted(th.acts + [{"jenis": "melambung", "mulai": round(tc, 3),
                                                 "selesai": round(tc + 0.6 + jarak / 5.0, 3), "ke": [akhir.x, akhir.y],
                                                 "tinggi": float(act.get("tinggi") or min(2.5, 0.25 + 0.12 * jarak)),
                                                 "arah": [arah.x, arah.y], "jari": rb}],
                                     key=lambda x: float(x.get("mulai", 0)))
                    act["_arah"] = h
                elif kind == "meraih":
                    arah = a.pos(s) - pb
                    arah = arah.normalized() if arah.length > 1e-3 else Vector((0.0, -1.0))
                    _dekati(a, act, pb + arah * (th.r + 0.38 * a.s))
            else:
                warn(f"aksi '{kind}' tokoh '{a.id}': sasaran '{sas}' tidak ada di adegan — dikerjakan tanpa sasaran")


INTERAKSI_SEMUA = set(IA) | {"menendang"}


def hadap_interaksi(a, t, actors):
    """Arah hadap tokoh selama interaksi berlangsung (menghadap mitranya / bendanya), atau None."""
    for act in a.aksi:
        if not act.get("_siap"):
            continue
        s, e = float(act.get("mulai", 0)), float(act.get("selesai", 0))
        if not (s - 0.6 <= t <= e + 0.2):
            continue
        if act.get("_arah") is not None:
            return act["_arah"]
        if act.get("_mitra") in actors:
            return _arah_ke(a.pos(t), actors[act["_mitra"]].pos(t))
        if act.get("_benda") in THINGS:
            return _arah_ke(a.pos(t), THINGS[act["_benda"]].mid(t))
    return None


def _salin_pohon(ob, parent=None):
    """Salin benda beserta anak-anaknya (data bentuknya dipakai bersama)."""
    c = ob.copy()
    COLL.objects.link(c)
    c.parent = parent if parent is not None else ob.parent
    if parent is not None:
        c.matrix_parent_inverse = ob.matrix_parent_inverse.copy()
    for k in [x for x in bpy.data.objects if x.parent is ob]:
        _salin_pohon(k, c)
    return c


def _pohon(ob):
    out, st_ = [], [ob]
    while st_:
        x = st_.pop()
        out.append(x)
        st_ += [k for k in bpy.data.objects if k.parent is x]
    return out


def serah_terima(fps, nframes):
    """Benda genggam pindah dari tangan pemberi ke tangan penerima tepat saat kedua tangan bertemu."""
    for a, b, ts in SERAH:
        ob = (a.held or {}).get("ob")
        if ob is None:
            continue
        f = max(1, min(nframes, int(round(ts * fps)) + 1))
        c = _salin_pohon(ob, None)
        c.parent = b.rig["hand"]["R"]
        c.location = (0, 0, 0)
        k = 1.0 / max(b.s, 0.3)
        c.scale = (k, k, k)
        c.rotation_euler = ob.rotation_euler.copy()
        for x, tampak_awal in [(y, True) for y in _pohon(ob)] + [(y, False) for y in _pohon(c)]:
            for fr, vis in ((1, tampak_awal), (f - 1, tampak_awal), (f, not tampak_awal)):
                if fr < 1:
                    continue
                x.hide_render = x.hide_viewport = not vis
                x.keyframe_insert("hide_render", frame=fr)
                x.keyframe_insert("hide_viewport", frame=fr)
        if b.rig.get("kind") == "manusia":
            O.fingers(b.rig, "R", 0.85)


# --- gerak bebas: gerakan yang ditulis sebagai urutan pose (pustaka studio3d/gerak/<id>.json)
POSE_KANAL = {   # nama di berkas gerak -> (kunci pose, pengali); sudut dalam derajat
    "badan_condong": ("lean", 1), "badan_miring": ("tilt", -1), "badan_putar": ("twist", -1),
    "dada_putar": ("ctw", -1), "dada_miring": ("ctilt", -1),
    "kepala_angguk": ("nod", 1), "kepala_toleh": ("hturn", -1), "kepala_miring": ("htilt", -1),
    "lengan_kanan_depan": ("aRx", -1), "lengan_kanan_samping": ("aRy", 1), "siku_kanan": ("eRx", 1),
    "siku_kanan_putar": ("eRy", 1), "pergelangan_kanan": ("wRx", 1),
    "lengan_kiri_depan": ("aLx", -1), "lengan_kiri_samping": ("aLy", 1), "siku_kiri": ("eLx", 1),
    "siku_kiri_putar": ("eLy", 1), "pergelangan_kiri": ("wLx", 1),
    "paha_kanan": ("hRx", -1), "lutut_kanan": ("kR", 1), "telapak_kanan": ("fR", 1),
    "paha_kiri": ("hLx", -1), "lutut_kiri": ("kL", 1), "telapak_kiri": ("fL", 1),
}
POSE_NILAI = {"lompat": "jump", "senyum": "smile", "mulut": "mouth", "mata": "eye", "alis": "brow"}   # bukan sudut
POSE_TANGAN = {"tangan_kanan_ke": "R", "tangan_kiri_ke": "L"}


def gerak_pustaka(gid):
    gid = str(gid or "")
    if gid in _GERAK_CACHE:
        return _GERAK_CACHE[gid]
    data = None
    if re.match(r"^[a-z0-9_]{1,60}$", gid):
        f = GERAK_DIR / f"{gid}.json"
        if f.is_file():
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                warn(f"gerak '{gid}' tidak terbaca: {e}")
    _GERAK_CACHE[gid] = data
    return data


def _halus_kunci(pts, u):
    """Nilai halus pada u dari titik-titik (u, nilai) berurutan (Catmull-Rom; ujung-ujungnya ditahan)."""
    if not pts:
        return None
    if u <= pts[0][0]:
        return pts[0][1]
    if u >= pts[-1][0]:
        return pts[-1][1]
    for i in range(len(pts) - 1):
        u0, v0 = pts[i]
        u1, v1 = pts[i + 1]
        if u0 <= u <= u1:
            vm = pts[i - 1][1] if i > 0 else v0
            vp = pts[i + 2][1] if i + 2 < len(pts) else v1
            x = (u - u0) / max(u1 - u0, 1e-6)
            x2, x3 = x * x, x * x * x
            m0, m1 = (v1 - vm) * 0.5, (vp - v0) * 0.5
            return ((2 * x3 - 3 * x2 + 1) * v0 + (x3 - 2 * x2 + x) * m0 + (-2 * x3 + 3 * x2) * v1 + (x3 - x2) * m1)
    return pts[-1][1]


def _gerak_rapi(data):
    """Kunci-kunci gerak -> {kanal: [(u, nilai)]}, tangan -> {sisi: [(u, Vector)]} (sekali per gerak)."""
    if "_kanal" in data:
        return data["_kanal"], data["_tangan"]
    # tiap kunci = pose LENGKAP: sendi yang tidak ditulis di sebuah kunci = 0 (berdiri tegak) pada kunci itu.
    # Titik tangan hanya berlaku di antara kunci pertama & terakhir yang menuliskannya (di luar itu: sudut lengan).
    kanal, tangan, nilai = {}, {}, []
    keys = sorted([k for k in data.get("kunci") or [] if isinstance(k, dict)], key=lambda k: float(k.get("u", 0)))
    for k in keys:
        try:
            u = min(1.0, max(0.0, float(k.get("u", 0))))
        except (TypeError, ValueError):
            continue
        row = {}
        for nama, val in (k.get("pose") or {}).items():
            if nama in POSE_KANAL and isinstance(val, (int, float)):
                key, sg = POSE_KANAL[nama]
                row[key] = D2R(max(-180.0, min(180.0, float(val)))) * sg
            elif nama in POSE_NILAI and isinstance(val, (int, float)):
                row[POSE_NILAI[nama]] = max(-1.0, min(1.5, float(val)))
            elif nama in POSE_TANGAN and isinstance(val, (list, tuple)) and len(val) == 3 \
                    and all(isinstance(v, (int, float)) for v in val):
                tangan.setdefault(POSE_TANGAN[nama], []).append((u, Vector([float(v) for v in val])))
        nilai.append((u, row))
    for key in {kk for _, row in nilai for kk in row}:
        kanal[key] = [(u, row.get(key, 0.0)) for u, row in nilai]
    data["_kanal"], data["_tangan"] = kanal, tangan
    return kanal, tangan


def _gerak_bebas(data):
    """Fungsi pose (t, u, rangka) untuk satu gerak bebas: nilai tiap sendi dihaluskan di antara kunci-kuncinya;
    tangan yang diberi titik (meter tokoh dewasa standar, dari tanah di antara kedua kaki: x kanan, y depan, z atas;
    tokoh yang lebih kecil/besar ikut berskala) dicapai lewat IK."""
    def fn(t, u, r, ulang=1):
        kanal, tangan = _gerak_rapi(data)
        uu = (u * ulang) % 1.0 if ulang > 1 and u < 1.0 else u
        P_ = {}
        for key, pts in kanal.items():
            P_[key] = _halus_kunci(pts, uu)
        if tangan:
            s = r["s"]
            lean, tilt, twist = P_.get("lean", 0.0), P_.get("tilt", 0.0), P_.get("twist", 0.0)
            lt, ls = r.get("thigh", L_THIGH), r.get("shin", L_SHIN)
            turun = 0.0
            if any(k in P_ for k in ("hLx", "hRx", "kL", "kR")):
                drop = max(lt * math.cos(P_.get("hLx", 0.0)) + ls * math.cos(P_.get("hLx", 0.0) + P_.get("kL", 0.0)),
                           lt * math.cos(P_.get("hRx", 0.0)) + ls * math.cos(P_.get("hRx", 0.0) + P_.get("kR", 0.0)))
                turun = drop - lt - ls
            for side, pts in tangan.items():
                n = len(pts)
                if n > 1 and not (pts[0][0] - 1e-6 <= uu <= pts[-1][0] + 1e-6):
                    continue
                W = Vector((_halus_kunci([(u_, p.x) for u_, p in pts], uu), _halus_kunci([(u_, p.y) for u_, p in pts], uu),
                            _halus_kunci([(u_, p.z) for u_, p in pts], uu))) if n > 1 else pts[0][1]
                q = Vector((-W.x, -W.y, W.z))     # meter tokoh dewasa standar (kanan, depan, atas) = satuan rangka
                q = q - Vector((0.0, 0.0, r.get("hip", HIP) + turun))
                q = Euler((lean * 0.38, tilt * 0.5, twist)).to_matrix().inverted() @ q
                q = q - Vector((0.0, 0.0, WAIST))
                q = Euler((lean * 0.62, tilt * 0.5 + P_.get("ctilt", 0.0), P_.get("ctw", 0.0))).to_matrix().inverted() @ q
                P_.update(_ik_arm(r, side, q, q.z > SHOULDER - 0.05))
        return P_
    return fn


def gerak_bebas_fn(act):
    data = gerak_pustaka(act.get("gerak"))
    if not data:
        return None
    fn = _gerak_bebas(data)
    try:
        dur = max(0.3, float(data.get("durasi") or 2.0))
    except (TypeError, ValueError):
        dur = 2.0
    lama = max(0.1, float(act.get("selesai", 0)) - float(act.get("mulai", 0)))
    if data.get("ulang"):
        ulang = max(1, int(round(lama / dur)))
        return lambda t, u, r: fn(t, u, r, ulang)
    k = lama / dur      # sekali jalan: kecepatan aslinya (aksi yang jauh lebih lama menahan pose terakhir)
    return lambda t, u, r: fn(t, min(1.0, u * k) if k > 1.25 else u, r)


GEST_BARU_TAMBAH = {"menendang": g_tendang}

GEST_BARU.update(GEST_BARU_TAMBAH)


# ------------------------------------------------------------------ membawa benda: cara pegang, berat, angkat, taruh
# Benda yang dibawa tidak lagi selalu tergantung di tangan kanan: tiap cara membawa punya letak benda sendiri
# (di samping badan, di depan perut, di bahu, di atas kepala, di punggung, diseret) dan tangan yang memegangnya
# DIHITUNG (IK) supaya benar-benar memegang benda itu. Benda berat mengubah sikap badan (condong menjauhi beban,
# lutut menekuk, wajah menahan). Tokoh bisa mengangkat benda dari tanah (`angkat_benda`), mengganti cara membawa
# di tengah adegan (`bawa`), dan menaruhnya (`taruh`). Semua ini hanya aktif kalau naskah memakainya: film lama
# (hanya `pegang`) tetap memakai cara lama, sama persis.
CARA_TANGAN = {"genggam": 1, "jinjing": 1, "kepit": 1, "panggul": 1, "seret": 1, "dua_tangan": 2, "peluk": 2,
               "gendong": 2, "angkat_tinggi": 2, "junjung": 0, "punggung": 0}
BERAT_K = {"ringan": 0.0, "sedang": 0.5, "berat": 1.0}
AKSI_BAWA = ("bawa", "angkat_benda", "taruh")
IA_MIN.update({"angkat_benda": 1.7, "taruh": 1.5, "bawa": 0.6})
SIKU_ATAS = {"panggul", "angkat_tinggi", "junjung"}        # siku terangkat ke depan/atas saat memegang
TR_BAWA = 0.75                                              # lama peralihan cara membawa (detik), berat: lebih lama
U_GENGGAM = 0.42                                            # angkat_benda: saat benda mulai terangkat (pecahan aksi)
U_LEPAS = 0.58                                              # taruh: saat benda dilepas (pecahan aksi)


def _mw(ob):
    """Matriks dunia sebuah objek dari nilai lokasi/putaran/skala yang BARU diisi (tanpa menunggu depsgraph)."""
    M = ob.matrix_basis.copy()
    while ob.parent is not None:
        M = ob.parent.matrix_basis @ ob.matrix_parent_inverse @ M
        ob = ob.parent
    return M


def _mat_dada(a, P):
    """Dada tokoh -> dunia (kebalikan _ke_dada): satuan tokoh di dalam, meter di luar."""
    r = a.rig
    M = (Matrix.Translation((P["x"], P["y"], P.get("jump", 0.0))) @ Matrix.Rotation(P["heading"], 4, "Z")
         @ Matrix.Rotation(P.get("fall", 0.0), 4, "X") @ Matrix.Scale(a.s, 4)
         @ Matrix.Translation((P.get("dx", 0.0), 0.0, r.get("hip", HIP) + a.st.get("bz_akhir", 0.0)))
         @ Euler((P["lean"] * 0.38, P["tilt"] * 0.5, P["twist"])).to_matrix().to_4x4()
         @ Matrix.Translation((0.0, 0.0, WAIST)))
    return M @ Euler((P["lean"] * 0.62, P["tilt"] * 0.5 + P["ctilt"], P.get("ctw", 0.0))).to_matrix().to_4x4()


def _fk_tangan(r, P, side):
    """Letak & arah titik genggam tangan `side` di ruang dada (dari sudut lengan pada pose P)."""
    rest = D2R(7)
    if side == "L":
        ra, re, rw = (P["aLx"], -(rest + P["aLy"]), 0.0), (-P["eLx"], -P["eLy"], 0.0), (-P["wLx"], -P["wLy"], 0.0)
    else:
        ra, re, rw = (P["aRx"], rest + P["aRy"], 0.0), (-P["eRx"], P["eRy"], 0.0), (-P["wRx"], P["wRy"], 0.0)
    M = Matrix.Translation((r["armx"][side], 0.0, SHOULDER + P.get("sh" + side, 0.0))) @ Euler(ra).to_matrix().to_4x4()
    for ob, rot in ((r["elbow"][side], re), (r["wrist"][side], rw)):
        M = M @ ob.matrix_parent_inverse @ Matrix.Translation(ob.location) @ Euler(rot).to_matrix().to_4x4()
    h = r["hand"][side]
    return M @ h.matrix_parent_inverse @ Matrix.Translation(h.location) @ h.rotation_euler.to_matrix().to_4x4()


def _sumbu(ukuran, ke):
    """Putaran benda -> dada: sumbu benda terpendek/tengah/terpanjang diarahkan ke sumbu dada `ke` (3 huruf dari
    'xyz', urutan pendek, tengah, panjang). Hasilnya putaran sejati (tanpa cermin)."""
    urut = sorted(range(3), key=lambda i: ukuran[i])
    M = Matrix(((0.0, 0.0, 0.0), (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)))
    for i_benda, huruf in zip(urut, ke):
        M[" xyz".index(huruf) - 1][i_benda] = 1.0
    if M.determinant() < 0:
        j = urut[1]
        for baris in range(3):
            M[baris][j] *= -1.0
    return M.to_quaternion()


class Bawaan:
    """Satu benda yang dibawa seorang tokoh: objeknya, ukurannya, dan riwayat cara membawanya sepanjang adegan."""

    def __init__(self, a, ob, side, berat, thing=None):
        self.a, self.ob, self.side, self.thing = a, ob, side, thing
        self.sx = 1.0 if side == "L" else -1.0               # sumbu x dada: +x = kiri tokoh
        self.b = BERAT_K.get(berat or "", 0.35)
        x0, x1, y0, y1, top = extent(ob)                     # meter, sumbu benda (sudah termasuk skala benda)
        self.uk = Vector(((x1 - x0) / 2, (y1 - y0) / 2, max(top, 0.02) / 2))
        sk = Vector(ob.scale)
        self.s0 = sk
        # titik tengah benda di ruang benda sendiri (belum diskala), dan puncaknya
        self.c = Vector(((x0 + x1) / 2 / max(abs(sk.x), 1e-6), (y0 + y1) / 2 / max(abs(sk.y), 1e-6),
                         top / 2 / max(abs(sk.z), 1e-6)))
        self.tl = []           # [(mulai, lama, cara | ("dunia", M) | ("angkat", ...) | ("taruh", ...))]
        self.dunia0 = None     # letak benda di dunia sebelum diangkat (benda adegan) -> Matrix
        self.dunia1 = None     # letak benda setelah ditaruh -> Matrix
        self.cache = {}
        self.grab = None       # (t, Matrix letak benda di ruang dada saat digenggam, titik genggam di ruang benda)
        self.prev_eul = None
        self.gagal = set()

    # ---- letak benda untuk satu cara membawa: (posisi pusat di ruang dada, putaran, {sisi: titik genggam dada}, dict)
    def tata(self, cara):
        if cara in self.cache:
            return self.cache[cara]
        a, r, sx, s = self.a, self.a.rig, self.sx, self.a.s
        uk = self.uk
        ax_ = abs(r["armx"]["L"])
        lu, lf = r.get("upper", L_UPPER), r.get("fore", L_FORE)
        reach = lu + lf + 0.03
        tanah = -(r.get("hip", HIP) + WAIST)
        pinggul = abs(r["legx"]["L"]) / 0.078 * 0.144 + 0.02
        depan = r.get("_dada_y", -0.12)
        hb = r.get("neck", NECK)
        top = r.get("top")
        kepala_t = hb + (top.z if top is not None else 0.6)
        kepala_c = hb + 0.5 * (top.z if top is not None else 0.6)
        kepala_h = 0.5 * (top.z if top is not None else 0.6)
        kepala_r = r.get("R", 0.3)

        def lebar_kepala(z0, z1):
            w = 0.0
            for k in range(7):
                z = lerp(z0, z1, k / 6)
                q = (z - kepala_c) / max(kepala_h, 1e-3)
                w = max(w, kepala_r * math.sqrt(max(0.0, 1.0 - q * q)))
            return w

        tegak = Quaternion()
        rot, grip, info_ = tegak, {}, {}
        if cara == "jinjing":
            if uk.z >= 0.6 * max(uk.x, uk.y):
                rot = tegak
            else:   # benda pipih/lebar dijinjing di tepinya: sisi tipis ke samping, sisi panjang ke depan-belakang
                rot = _sumbu(uk, "xzy")
            E = Vector([abs(v) for v in (rot.to_matrix() @ uk)]) / s
            zg = max(SHOULDER - reach * 0.97, tanah + 0.05 + 2 * E.z)
            if zg > 0.02:   # tangan sudah setinggi pinggang pun benda masih menyentuh tanah
                return self._ganti(cara, self.cadangan(1), "terlalu tinggi untuk dijinjing (menyentuh tanah)")
            cx = sx * max(ax_ + 0.03, pinggul + E.x + 0.012)
            pos = Vector((cx, -0.02, zg - 0.015 - E.z))
            grip[self.side] = Vector((cx, -0.02, zg))
            info_["ayun"] = Vector((cx, -0.02, zg))
        elif cara == "kepit":
            rot = _sumbu(uk, "xzy")
            E = Vector([abs(v) for v in (rot.to_matrix() @ uk)]) / s
            cx = sx * (0.17 + E.x + 0.004)
            cz = min(0.05, SHOULDER - 0.075 - E.z)
            pos = Vector((cx, -0.015, cz))
            grip[self.side] = Vector((cx + sx * 0.01, -0.015 - E.y * 0.7, cz - E.z * 0.6))
        elif cara in ("dua_tangan", "peluk"):
            rot = tegak
            E = uk / s
            peluk = cara == "peluk"
            cy = depan - E.y - (0.008 if peluk else 0.03)
            atas = hb - 0.03 - E.z
            bawah = tanah + 0.06 + E.z
            cz = max(bawah, min(-0.03 if not peluk else 0.03, atas))
            pos = Vector((0.0, cy, cz))
            if peluk:
                gx, gy, gz = 0.6 * E.x, cy - 0.7 * E.y, cz + 0.15 * E.z
            elif E.x > 0.3:   # benda lebar: diangkat dari sudut bawahnya
                gx, gy, gz = 0.8 * E.x, cy - 0.2 * E.y, cz - E.z - 0.01
            else:
                gx, gy, gz = E.x + 0.012, cy, cz - 0.15 * E.z
            for sd, sg in (("R", -1.0), ("L", 1.0)):
                grip[sd] = Vector((sg * gx, gy, gz))
        elif cara == "gendong":
            rot = _sumbu(uk, "zyx")       # sisi terpanjang melintang di depan dada, sisi pendek tegak
            E = Vector([abs(v) for v in (rot.to_matrix() @ uk)]) / s
            cy = depan - E.y - 0.02
            cz = 0.0 + 0.2 * E.z
            pos = Vector((0.0, cy, cz))
            for sd, sg in (("R", -1.0), ("L", 1.0)):
                grip[sd] = Vector((sg * 0.42 * E.x, cy - 0.15 * E.y, cz - E.z - 0.012))
            info_["timang"] = True
        elif cara == "panggul":
            rot = _sumbu(uk, "xzy")       # sisi terpanjang searah depan-belakang, berbaring di atas bahu
            E = Vector([abs(v) for v in (rot.to_matrix() @ uk)]) / s
            cz = SHOULDER + 0.045 + E.z
            w = lebar_kepala(cz - E.z, cz + E.z)
            cx = sx * max(ax_ + 0.02, w + E.x - 0.035)
            pos = Vector((cx, 0.015, cz))
            grip[self.side] = Vector((cx - sx * 0.25 * E.x, 0.015 - 0.55 * E.y, cz - 0.8 * E.z))
            info_["toleh"] = True
        elif cara == "junjung":
            rot = tegak
            E = uk / s
            pos = Vector((0.0, -0.01, kepala_t + E.z - 0.012))
        elif cara == "angkat_tinggi":
            rot = tegak
            E = uk / s
            bahu = Vector((ax_, 0.0, SHOULDER))
            zt = SHOULDER + reach * 0.93
            gx = max(E.x + 0.012, ax_ - 0.02)
            cz = zt - 0.02 + 0.6 * E.z
            cy = -0.06
            if cz - E.z < kepala_t + 0.01 and lebar_kepala(cz - E.z, cz + E.z) > gx - E.x:
                # lengan pendek & kepala besar: benda tidak bisa lewat atas kepala -> diangkat di depan atas wajah
                cy = -(kepala_r * 0.9 + E.y + 0.03)
                zt = SHOULDER + math.sqrt(max(0.0, (reach * 0.95) ** 2 - cy * cy - (gx - ax_) ** 2))
                cz = max(zt - 0.02 + 0.6 * E.z, kepala_c + 0.2 * kepala_h + E.z)
            pos = Vector((0.0, cy, cz))
            for sd, sg in (("R", -1.0), ("L", 1.0)):
                grip[sd] = Vector((sg * gx, cy, cz - 0.6 * E.z))
            info_["gemetar"] = True
            del bahu
        elif cara == "punggung":
            rot = tegak
            E = uk / s
            pos = Vector((0.0, -depan * 0.92 + E.y + 0.012, SHOULDER - 0.05 - 0.3 * E.z))
            info_["tali"] = True
        elif cara == "seret":
            E0 = uk / s
            zg = SHOULDER - reach * 0.95
            gpt = Vector((sx * (ax_ + 0.05), 0.09, zg))
            L = 2 * E0.z
            jatuh = zg - tanah
            alpha = math.acos(max(-1.0, min(1.0, jatuh / max(L, 1e-3)))) if L > jatuh else 0.0
            rot = Quaternion((1.0, 0.0, 0.0), alpha)
            ujung = rot.to_matrix() @ Vector((0.0, 0.0, E0.z))     # pusat -> puncak benda
            pos = gpt - ujung
            grip[self.side] = gpt
        else:   # genggam: mengikuti tangan (lihat letak())
            pos, rot = Vector((0.0, 0.0, 0.0)), tegak
        hasil = (pos, rot, grip, info_)
        self.cache[cara] = hasil
        return hasil

    def pipih(self):
        u = sorted(self.uk)
        return u[0] < 0.4 * u[2]

    def cadangan(self, tangan):
        """Cara membawa pengganti yang memakai paling banyak `tangan` tangan (0, 1 atau 2)."""
        if tangan >= 2:
            return "dua_tangan"
        if tangan == 1:
            return "kepit" if (self.pipih() and min(self.uk) / self.a.s < 0.16) else "panggul"
        return "kepit" if (self.pipih() and min(self.uk) / self.a.s < 0.16) else "punggung"

    def nyata(self, cara):
        """Cara yang benar-benar dipakai (setelah pengganti untuk cara yang tidak mungkin, mis. menjinjing benda
        yang lebih tinggi dari tangan)."""
        if cara is None or cara == "genggam":
            return cara
        self.tata(cara)
        return self.cache.get("_nyata_" + cara, cara)

    def tangan(self, cara):
        """Tangan yang dipakai cara itu (kepit: lengan menjepit, tangan boleh dipakai benda lain)."""
        cara = self.nyata(cara)
        n = CARA_TANGAN.get(cara or "", 0)
        if n == 2:
            return {"R", "L"}
        if n == 1 and cara != "kepit":
            return {self.side}
        return set()

    def _ganti(self, cara, lain, alasan):
        if cara not in self.gagal:
            self.gagal.add(cara)
            warn(f"tokoh '{self.a.id}': '{self.ob.name}' {alasan} — dibawa dengan cara '{lain}'")
        hasil = self.tata(lain)
        self.cache[cara] = hasil
        self.cache["_nyata_" + cara] = self.nyata(lain)
        return hasil

    # ---- matriks benda di ruang dada untuk pusat `pos` dan putaran `rot`
    def mat(self, pos, rot):
        sk = self.s0 / self.a.s
        M = Matrix.Translation(pos) @ rot.to_matrix().to_4x4() @ Matrix.Diagonal((sk.x, sk.y, sk.z, 1.0))
        return M @ Matrix.Translation(-self.c)

    def pusat(self, M):
        """Matriks letak -> (pusat benda, putaran) di ruang yang sama."""
        loc, q, _sc = M.decompose()
        return M @ self.c, q

    def ke_benda(self, M, titik):
        """Titik di ruang dada -> ruang benda (supaya genggaman ikut bergeser bersama benda saat peralihan)."""
        return M.inverted_safe() @ titik

    def mode(self, cara, P, t):
        """(matriks benda di ruang dada, {sisi: titik genggam di ruang benda}) untuk cara membawa pada pose P."""
        if cara == "genggam":
            M = _fk_tangan(self.a.rig, P, self.side) @ Matrix.Diagonal(
                (self.s0.x / self.a.s, self.s0.y / self.a.s, self.s0.z / self.a.s, 1.0))
            return M, {}
        pos, rot, grip, info_ = self.tata(cara)
        if info_.get("ayun"):   # menjinjing: benda berayun kecil seperti bandul mengikuti langkah
            st = self.a.st
            ang = 0.22 * (st.get("thR", 0.0) - st.get("thL", 0.0)) * st.get("amp", 0.0) * (1.0 - 0.5 * self.b)
            ang += D2R(1.5) * math.sin(2 * math.pi * 0.7 * t + self.a.seed)
            piv = info_["ayun"]
            q = Quaternion((1.0, 0.0, 0.0), ang)
            pos = piv + q.to_matrix() @ (pos - piv)
            rot = q @ rot
        if info_.get("timang"):   # menggendong: diayun pelan
            q = Quaternion((0.0, 1.0, 0.0), D2R(3.0) * math.sin(2 * math.pi * 0.45 * t + self.a.seed))
            rot = q @ rot
        if info_.get("gemetar"):  # beban berat di atas kepala: bergetar menahan
            pos = pos + Vector((0.004 * _noise(t, 3.1, 4.0), 0.0, 0.006 * self.b * _noise(t, 5.7, 3.3)))
        M = self.mat(pos, rot)
        return M, {sd: self.ke_benda(M, g) for sd, g in grip.items()}


def _campur_mat(M0, M1, k, angkat=0.0):
    """Campur dua letak benda (posisi lurus + busur naik, putaran slerp)."""
    l0, q0, s0 = M0.decompose()
    l1, q1, s1 = M1.decompose()
    if q0.dot(q1) < 0:
        q1 = -q1
    loc = l0.lerp(l1, k) + Vector((0.0, 0.0, angkat * math.sin(math.pi * k)))
    return Matrix.LocRotScale(loc, q0.slerp(q1, k), s0.lerp(s1, k))


def bawaan_aktif(a):
    return [it for it in (getattr(a, "bawa", None) or [])]


def _state_bawa(it, P, t):
    """Letak benda pada detik t: ('dada', M) atau ('dunia', M) atau ('campur', Mdada, Mdunia, k), genggam
    {sisi: (titik ruang benda, bobot)}, dan bobot jongkok/membungkuk."""
    a = it.a
    cur = None          # cara saat ini (string) atau "dunia"
    out = None
    grips = {}
    tunduk = 0.0        # 0..1 membungkuk/jongkok untuk mengangkat/menaruh
    tinggi_raih = None  # tinggi titik raih (meter dari tanah) saat membungkuk
    for (s, lama, isi) in it.tl:
        if t < s:
            break
        cur = (s, lama, isi)
    if cur is None:
        if it.dunia0 is not None:
            return ("dunia", it.dunia0), {}, 0.0, None
        cur = (-1e9, 0.0, "genggam")
    s, lama, isi = cur
    if isinstance(isi, str):   # cara membawa biasa (dengan peralihan dari cara sebelumnya)
        M1, g1 = it.mode(isi, P, t)
        k = smooth((t - s) / max(lama, 1e-3)) if lama > 0 else 1.0
        if k >= 1.0 or it.prev_of(cur) is None:
            return ("dada", M1), {sd: (g, 1.0) for sd, g in g1.items()}, 0.0, None
        sebelum = it.prev_of(cur)
        M0, g0 = it.mode(sebelum, P, t) if isinstance(sebelum, str) else (it.dada_dari_dunia(sebelum, P), {})
        M = _campur_mat(M0, M1, k, angkat=0.06)
        g = {}
        for sd in set(g0) | set(g1):
            if sd in g0 and sd in g1:
                g[sd] = (g0[sd].lerp(g1[sd], k), 1.0)
            elif sd in g1:
                g[sd] = (g1[sd], k)
            else:
                g[sd] = (g0[sd], 1.0 - k)
        return ("dada", M), g, 0.0, None
    jenis = isi[0]
    if jenis == "angkat":
        _j, cara, tg, te, gw = isi             # gw: {sisi: titik genggam di ruang benda}
        Mw = it.dunia0
        if t < tg:   # meraih benda yang masih di tanah: badan membungkuk, tangan menuju titik genggam
            k = smooth((t - s) / max(tg - s, 1e-3))
            return ("dunia", Mw), {sd: (g, k) for sd, g in gw.items()}, k, (Mw @ it.c).z
        if it.grab is None or it.grab[0] != tg:
            it.grab = (tg, it.dada_dari_dunia(Mw, P))
        M1, g1 = it.mode(cara, P, t)
        k = smooth((t - tg) / max(te - tg, 1e-3))
        M = _campur_mat(it.grab[1], M1, k, angkat=0.04)
        g = {}
        for sd in set(gw) | set(g1):
            if sd in gw and sd in g1:
                g[sd] = (gw[sd].lerp(g1[sd], k), 1.0)
            elif sd in g1:
                g[sd] = (g1[sd], max(k, 0.0) if sd not in gw else 1.0)
            else:
                g[sd] = (gw[sd], 1.0 - k)
        return ("dada", M), g, 1.0 - k, (Mw @ it.c).z
    if jenis == "taruh":
        _j, sebelum, tr, te, Mw, gw = isi
        M0, g0 = it.mode(sebelum, P, t) if isinstance(sebelum, str) else (it.dada_dari_dunia(sebelum, P), {})
        if t < tr:
            k = smooth((t - s) / max(tr - s, 1e-3))
            gab = {}
            for sd in set(g0) | set(gw):
                if sd in g0 and sd in gw:
                    gab[sd] = (g0[sd].lerp(gw[sd], k), 1.0)
                elif sd in gw:
                    gab[sd] = (gw[sd], k)
                else:
                    gab[sd] = (g0[sd], 1.0 - k)
            return ("campur", M0, Mw, k), gab, k, (Mw @ it.c).z
        k = smooth((t - tr) / max(te - tr, 1e-3))
        return ("dunia", Mw), {sd: (g, 1.0 - k) for sd, g in gw.items()}, 1.0 - k, (Mw @ it.c).z
    return ("dada", it.mode("genggam", P, t)[0]), {}, 0.0, None


def _prev_of(self, cur):
    """Isi riwayat sebelum `cur` (cara string, atau matriks dunia kalau benda tadinya tergeletak)."""
    sebelum = None
    for x in self.tl:
        if x is cur:
            break
        isi = x[2]
        if isinstance(isi, str):
            sebelum = isi
        elif isi[0] == "angkat":
            sebelum = isi[1]
        elif isi[0] == "taruh":
            sebelum = isi[4]
    return sebelum


def _dada_dari_dunia(self, Mw, P):
    return _mat_dada(self.a, P).inverted_safe() @ Mw


Bawaan.prev_of = _prev_of
Bawaan.dada_dari_dunia = _dada_dari_dunia


def _sisi_sibuk(a, t):
    """Tangan yang sedang memegang benda bawaan (bobot > 0.5) pada detik t."""
    out = set()
    for it in getattr(a, "_bawa_now", {}).values():
        for sd, (_g, w) in it.items():
            if w > 0.5:
                out.add(sd)
    return out


def _tukar_sisi(vals):
    """Isyarat tangan kanan dikerjakan tangan kiri (tangan kanan sedang membawa benda)."""
    out = {}
    for k, v in vals.items():
        if len(k) == 3 and k[0] in "aew" and k[1] in "RL":
            k = k[0] + ("L" if k[1] == "R" else "R") + k[2]
        elif k in ("shR", "shL"):
            k = "shL" if k == "shR" else "shR"
        out[k] = v
    return out


def bawa_sebelum_pegas(a, P, t):
    """Bagian 1 (sebelum peredam pegas): sikap badan karena beban, membungkuk/jongkok saat mengangkat/menaruh,
    raut wajah menahan beban. Hasil letak & genggaman disimpan untuk bagian 2."""
    a._bawa_now = {}
    a._bawa_letak = []
    if not getattr(a, "bawa", None):
        return
    tunduk_max, raih_z = 0.0, None
    for it in a.bawa:
        letak, grips, tunduk, rz = _state_bawa(it, P, t)
        a._bawa_now[id(it)] = grips
        a._bawa_letak.append((it, letak))
        if tunduk > tunduk_max:
            tunduk_max, raih_z = tunduk, rz
        cara = it.cara_pada(t)
        b = it.b * (1.0 if letak[0] != "dunia" else 0.0)
        if b <= 0.0 or cara is None:
            continue
        sx = it.sx
        if cara in ("jinjing", "seret"):
            P["tilt"] += -sx * D2R(9) * b
            lain = "L" if it.side == "R" else "R"
            P["a" + lain + "y"] += D2R(22) * b
            P["sh" + it.side] -= 0.014 * b
        if cara == "seret":
            P["lean"] += D2R(16) * b
        if cara == "panggul":
            P["tilt"] += -sx * D2R(6) * b
            P["sh" + it.side] += 0.012
        if cara in ("dua_tangan", "peluk", "gendong"):
            P["lean"] -= D2R(6) * b
        if cara == "punggung":
            P["lean"] += D2R(11) * b
            P["nod"] -= D2R(6) * b
        if cara in ("dua_tangan", "peluk", "panggul", "angkat_tinggi", "punggung", "jinjing", "junjung"):
            for kk in ("kL", "kR"):
                P[kk] += D2R(8) * b
            for hk in ("hLx", "hRx"):
                P[hk] -= D2R(4) * b
        if b >= 0.45:
            P["brow"] = min(P.get("brow", 0.0), -0.5 * b)
            P["eye"] = min(P.get("eye", 1.0), 1.0 - 0.25 * b)
            P["grin"] = max(P.get("grin", 0.0), 0.35 * b)
    for it in a.bawa:   # kepala menjauhi benda di bahu (kepala kartun besar), dari mana pun bebannya
        cara = it.cara_pada(t)
        if cara == "panggul" and a._bawa_letak and dict(a._bawa_letak).get(it, ("dunia",))[0] != "dunia":
            P["htilt"] += -it.sx * D2R(13)
    if tunduk_max > 0.0:
        # mengambil / menaruh benda rendah: jongkok (lutut menekuk, badan condong); benda setinggi pinggang: membungkuk
        z = raih_z if raih_z is not None else 0.0
        hip_m = a.rig.get("hip", HIP) * a.s
        rendah = max(0.0, min(1.0, (hip_m * 1.05 - z) / max(hip_m * 0.8, 1e-3)))
        k = smooth(tunduk_max)
        jk = dict(hLx=D2R(-75), hRx=D2R(-75), kL=D2R(112), kR=D2R(112), lean=D2R(24))
        for key, val in jk.items():
            P[key] = lerp(P[key], val, k * rendah)
        P["lean"] += D2R(16) * k * (1.0 - rendah)
        P["nod"] += D2R(14) * k


def bawa_sesudah_pegas(a, P, t):
    """Bagian 2 (sesudah peredam pegas): lengan yang memegang dihitung tepat ke titik genggamnya (IK), sehingga
    tangan tidak pernah lepas dari benda; tangan bebas saat membawa di punggung memegang tali."""
    if not getattr(a, "bawa", None):
        return
    r = a.rig
    Mdada = None
    for it, letak in a._bawa_letak:
        grips = a._bawa_now.get(id(it), {})
        if letak[0] == "dada":
            M = letak[1]
        elif letak[0] == "dunia":
            Mdada = Mdada or _mat_dada(a, P).inverted_safe()
            M = Mdada @ letak[1]
        else:
            Mdada = Mdada or _mat_dada(a, P).inverted_safe()
            M = _campur_mat(letak[1], Mdada @ letak[2], letak[3])
        cara = it.cara_pada(t)
        atas = cara in SIKU_ATAS
        for sd, (g, w) in grips.items():
            if w <= 0.0 or (cara == "kepit" and any(
                    sd in a._bawa_now.get(id(x), {}) and a._bawa_now[id(x)][sd][1] > 0.0 for x in a.bawa if x is not it)):
                continue
            tgt = M @ g
            if cara == "angkat_tinggi":
                tgt = tgt + Vector((0.0, 0.0, 0.004 * it.b * _noise(t, 7.7 + (sd == "L"), 5.0)))
            ik = _ik_arm(r, sd, tgt, atas if tgt.z > SHOULDER - 0.05 else False)
            for key, val in ik.items():
                P[key] = lerp(P[key], val, min(1.0, w))
            P["w" + sd + "x"] = lerp(P["w" + sd + "x"], D2R(-10 if atas else 8), min(1.0, w))
            P["w" + sd + "y"] = lerp(P["w" + sd + "y"], 0.0, min(1.0, w))
        if cara == "punggung" and letak[0] == "dada":
            for sd, sg in (("R", -1.0), ("L", 1.0)):
                if any(sd in (a._bawa_now.get(id(x), {})) for x in a.bawa if x is not it):
                    continue
                ik = _ik_arm(r, sd, Vector((sg * 0.075, r.get("_dada_y", -0.12) - 0.035, SHOULDER - 0.06)), False)
                for key, val in ik.items():
                    P[key] = val
    P["_bawa"] = [(it, letak) for it, letak in a._bawa_letak]


def bawa_kunci(a, P, f):
    """Tulis letak benda bawaan di dunia untuk frame f (dari rangka yang baru diatur _apply)."""
    if not P.get("_bawa"):
        return
    Mc = _mw(a.rig["chest"])
    for it, letak in P["_bawa"]:
        if letak[0] == "dada":
            Mw = Mc @ letak[1]
        elif letak[0] == "dunia":
            Mw = letak[1]
        else:
            Mw = _campur_mat(Mc @ letak[1], letak[2], letak[3])
        loc, q, sc = Mw.decompose()
        ob = it.ob
        ob.location = loc
        e = q.to_euler("XYZ", it.prev_eul) if it.prev_eul is not None else q.to_euler("XYZ")
        it.prev_eul = e
        ob.rotation_euler = e
        ob.scale = sc
        ob.keyframe_insert("location", frame=f)
        ob.keyframe_insert("rotation_euler", frame=f)
        ob.keyframe_insert("scale", frame=f)


def _cara_pada(self, t):
    cara = None
    for (s, _lama, isi) in self.tl:
        if t < s:
            break
        if isinstance(isi, str):
            cara = isi
        elif isi[0] == "angkat":
            cara = isi[1]
        elif isi[0] == "taruh":
            cara = isi[1] if (isinstance(isi[1], str) and t < isi[2]) else None
    if cara is None and not self.tl and self.dunia0 is None:
        cara = "genggam"
    return cara


Bawaan.cara_pada = _cara_pada


def _ukur_dada(r):
    """Permukaan depan dada (y terkecil benda-benda yang menempel langsung di dada), satuan tokoh."""
    import numpy as np
    y = -0.11
    for o in bpy.data.objects:
        if o.parent is not r["chest"] or o.type != "MESH" or not len(o.data.vertices):
            continue
        co = np.empty(len(o.data.vertices) * 3, dtype=np.float32)
        o.data.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3)
        M = o.matrix_parent_inverse @ o.matrix_basis
        zs = co[:, 2] + M.translation.z
        sel = co[(zs > -0.06) & (zs < SHOULDER)]
        if len(sel):
            y = min(y, float(sel[:, 1].min() * M.to_scale().y + M.translation.y))
    return max(y, -0.3)


def _matriks_dunia_awal(ob):
    return _mw(ob)


def siapkan_bawa(actors, data_by_id, seed):
    """Setelah tokoh & benda adegan dibuat: siapkan benda bawaan tiap tokoh yang memakai cara membawa baru."""
    for a in actors.values():
        data = data_by_id.get(a.id) or {}
        acts = [x for x in a.aksi if x.get("jenis") in AKSI_BAWA]
        cara0 = data.get("cara_pegang") or ""
        kedua = data.get("pegang_kedua") or ""
        if not (acts or (cara0 and cara0 != "genggam") or kedua):
            continue
        if GERAK_LAMA or a.rig.get("kind") == "manusia" or a.id.startswith("fig"):
            if acts or cara0 or kedua:
                warn(f"tokoh '{a.id}': cara membawa hanya untuk tokoh kartun bergerak halus — dipakai cara lama")
            continue
        r = a.rig
        r["_dada_y"] = _ukur_dada(r)
        a.bawa = []
        if a.held and a.held.get("ob") is not None:
            ob = a.held["ob"]
            mw0 = ob.matrix_world.copy()
            ob.parent = None
            ob.matrix_parent_inverse = Matrix()
            ob.scale = (1.0, 1.0, 1.0)
            ob.rotation_euler = (0.0, 0.0, 0.0)
            del mw0
            it = Bawaan(a, ob, "R", data.get("berat_pegang"))
            it.id = data.get("pegang")
            it.tl.append((-1e9, 0.0, cara0 if cara0 in CARA_TANGAN else "genggam"))
            a.bawa.append(it)
            a.held = None
        if kedua:
            fn = prop_builder(kedua)
            if fn:
                ob = fn(f"{a.id}.{kedua}.2", random.Random(seed + 77), 1.0, None, {})
                c2 = data.get("cara_pegang_kedua") or "jinjing"
                it = Bawaan(a, ob, "L", data.get("berat_pegang_kedua") or data.get("berat_pegang"))
                it.id = kedua
                it.tl.append((-1e9, 0.0, c2 if c2 in CARA_TANGAN else "jinjing"))
                a.bawa.append(it)
            else:
                warn(f"benda bawaan kedua '{kedua}' belum ada di koleksi — dilewati")
        sibuk = {it.side for it in a.bawa}
        for act in sorted(acts, key=lambda q: float(q.get("mulai", 0))):
            kind = act["jenis"]
            cara = act.get("cara") if act.get("cara") in CARA_TANGAN else None
            if kind == "angkat_benda":
                sas = str(act.get("sasaran") or "")
                th = THINGS.get(sas)
                if th is None:
                    warn(f"tokoh '{a.id}': benda '{sas}' yang mau diangkat tidak ada di adegan — dilewati")
                    continue
                if getattr(th, "dibawa", None) is not None:
                    continue
                side = "R" if "R" not in sibuk else "L"
                sibuk.add(side)
                it = Bawaan(a, th.ob, side, act.get("berat") or data.get("berat_pegang") or "sedang", thing=th)
                it.id = sas
                it.dunia0 = _matriks_dunia_awal(th.ob)
                a.bawa.append(it)
                s = float(act["mulai"])
                pb = th.mid(s)
                arah = a.pos(s) - pb
                arah = arah.normalized() if arah.length > 1e-3 else Vector((0.0, -1.0))
                _dekati(a, act, pb + arah * (th.r + 0.3 * a.s + 0.06))
                act["_benda"] = sas
                act["_siap"] = True
                _atur_waktu(a, act, float(act["mulai"]))
                s, e = float(act["mulai"]), float(act["selesai"])
                tg = s + U_GENGGAM * (e - s)
                # titik genggam di benda (ruang benda): sisi kiri-kanan benda menurut arah tokoh saat meraih
                h = math.atan2(-arah.x, arah.y)
                cara = cara or ("dua_tangan" if (it.b >= 0.4 or max(it.uk) > 0.18) else "genggam")
                gw = it.genggam_dunia(h, cara)
                it.tl.append((s, e - s, ("angkat", cara, tg, e, gw)))
                th.dibawa = it
                it.t_angkat = tg
            elif kind == "bawa":
                it = it_for(a, act)
                if it is None or cara is None:
                    continue
                s, e = float(act["mulai"]), float(act["selesai"])
                it.tl.append((s, min(max(e - s, 0.3), TR_BAWA * (1.0 + 0.5 * it.b)), cara))
            elif kind == "taruh":
                it = it_for(a, act)
                if it is None:
                    continue
                s, e = float(act["mulai"]), float(act["selesai"])
                sas = str(act.get("sasaran") or "")
                th = THINGS.get(sas) if sas else None
                if th is not None and th is not it.thing:
                    pb = th.mid(s)
                    arah = a.pos(s) - pb
                    arah = arah.normalized() if arah.length > 1e-3 else Vector((0.0, -1.0))
                    _dekati(a, act, pb + arah * (th.r + 0.28 * a.s + it.uk.y))
                    act["_benda"] = sas
                    act["_siap"] = True
                    s, e = float(act["mulai"]), float(act["selesai"])
                _atur_waktu(a, act, float(act["mulai"]))
                s, e = float(act["mulai"]), float(act["selesai"])
                tr = s + U_LEPAS * (e - s)
                Mw, h = it.letak_taruh(a, s, th)
                gw = it.genggam_dunia(h, None, Mw)
                sebelum = it.cara_pada(s - 1e-3) or "genggam"
                it.tl.append((s, e - s, ("taruh", sebelum, tr, e, Mw, gw)))
                it.dunia1 = Mw
                if it.thing is not None:
                    it.t_taruh = tr
        for it in a.bawa:
            it.tl.sort(key=lambda x: x[0])
        # "mengangkat_tinggi" sambil membawa benda: bendanya diangkat tinggi dengan dua tangan, lalu kembali
        for act in a.aksi:
            if act.get("jenis") != "mengangkat_tinggi":
                continue
            s, e = float(act["mulai"]), float(act["selesai"])
            for it in a.bawa:
                cara = it.cara_pada(s)
                if cara is None:
                    continue
                tr = min(0.8, 0.4 * (e - s))
                it.tl += [(s, tr, "angkat_tinggi"), (e - tr, tr, cara)]
                it.tl.sort(key=lambda x: x[0])
                act["_abaikan"] = True
                break
        if len(a.bawa) > 1:
            _bagi_tangan(a)
        if a.bawa:
            a._langkah_berat = max([it.b for it in a.bawa if it.cara_pada(1e9) or it.dunia0 is None] + [0.0])


def _bagi_tangan(a):
    """Dua benda tidak boleh memakai tangan yang sama: benda pertama didahulukan, benda berikutnya pindah ke cara
    lain yang tangannya masih bebas (mis. kompor dikepit / dipanggul di bahu kiri), tepat saat cara berganti."""
    titik = sorted({s for it in a.bawa for (s, _l, _i) in it.tl if s > -1e8} | {-1.0})
    for t in titik:
        dipakai = set()
        for it in a.bawa:
            cara = it.cara_pada(t + 1e-3)
            if cara is None:
                continue
            perlu = it.tangan(cara)
            if perlu & dipakai:
                bebas = 2 - len(dipakai) if it.side not in dipakai else 0
                lain = it.cadangan(min(1, bebas))
                if it.tangan(lain) & dipakai:
                    lain = it.cadangan(0)
                masuk = next((x for x in it.tl if abs(x[0] - t) < 1e-6 and isinstance(x[2], str)), None)
                if masuk is not None:
                    it.tl[it.tl.index(masuk)] = (masuk[0], masuk[1], lain)
                else:
                    lama = next((x[1] for x2 in a.bawa for x in x2.tl if abs(x[0] - t) < 1e-6), TR_BAWA)
                    it.tl.append((t if t > -1.0 else -1e9, lama if t > -1.0 else 0.0, lain))
                    it.tl.sort(key=lambda x: x[0])
                info(f"tokoh '{a.id}': '{getattr(it, 'id', '')}' dibawa dengan cara '{lain}' mulai {max(t, 0.0):.1f} dtk "
                     "(tangannya sedang memegang benda lain)")
                perlu = it.tangan(lain)
            dipakai |= perlu


def it_for(a, act):
    """Benda bawaan yang dimaksud aksi (kolom `benda`; kosong = benda pertama yang sedang dibawa)."""
    ingin = str(act.get("benda") or "")
    for it in getattr(a, "bawa", []):
        if ingin and getattr(it, "id", "") == ingin:
            return it
    for it in getattr(a, "bawa", []):
        if it.cara_pada(float(act.get("mulai", 0))) is not None:
            return it
    return (getattr(a, "bawa", None) or [None])[0]


def _genggam_dunia(self, h, cara, Mw=None):
    """Titik genggam (ruang benda) untuk benda yang tergeletak: kiri & kanan benda dilihat dari tokoh yang menghadap
    arah h (benda kecil/ringan: satu tangan di puncaknya)."""
    Mw = Mw if Mw is not None else self.dunia0
    inv = Mw.inverted_safe()
    kanan = Vector((-math.cos(h), -math.sin(h), 0.0))
    maju = Vector((math.sin(h), -math.cos(h), 0.0))
    pusat = Mw @ self.c
    # setengah lebar benda searah kanan tokoh (dari kotak pembatasnya)
    R = Mw.to_3x3().normalized()
    ex = sum(abs((R @ Vector(ax)).dot(kanan)) * u for ax, u in zip(((1, 0, 0), (0, 1, 0), (0, 0, 1)), self.uk))
    ez = sum(abs((R @ Vector(ax)).z) * u for ax, u in zip(((1, 0, 0), (0, 1, 0), (0, 0, 1)), self.uk))
    dua = (cara is None and self.b >= 0.4) or CARA_TANGAN.get(cara or "", 1) == 2 or (cara is None and ex > 0.2)
    if not dua:
        return {self.side: inv @ (pusat + Vector((0.0, 0.0, ez + 0.012)))}
    z = pusat.z + 0.1 * ez
    return {"R": inv @ (pusat + kanan * (ex + 0.012) + Vector((0, 0, z - pusat.z)) - maju * 0.0),
            "L": inv @ (pusat - kanan * (ex + 0.012) + Vector((0, 0, z - pusat.z)))}


def _letak_taruh(self, a, s, th):
    """Letak benda setelah ditaruh: di atas benda sasaran (meja) atau di tanah di depan tokoh; tegak, menghadap
    arah tokoh."""
    p = a.pos(s)
    h = a.st["heading"] if (a.st and a.st.get("heading") is not None) else 0.0
    if th is not None:
        q = th.mid(s)
        d = q - p
        h = math.atan2(d.x, -d.y) if d.length > 1e-3 else h
        z = th.z(s) + th.h
        tempat = Vector((q.x, q.y)) - (q - p).normalized() * min(th.r * 0.4, 0.2) if d.length > 1e-3 else q
    else:
        maju = Vector((math.sin(h), -math.cos(h)))
        tempat = p + maju * (0.32 * a.s + self.uk.y + 0.04)
        z = 0.0
    R = Matrix.Rotation(h, 4, "Z")
    sk = self.s0
    M = Matrix.Translation((tempat.x, tempat.y, z)) @ R @ Matrix.Diagonal((sk.x, sk.y, sk.z, 1.0))
    # alas benda tepat di permukaan: titik asal benda di dasar (benda dibangun berdiri di z = 0)
    return M, h


Bawaan.genggam_dunia = _genggam_dunia
Bawaan.letak_taruh = _letak_taruh


def _thing_dibawa(th, t):
    """Benda adegan yang sedang dibawa tokoh: posisinya (untuk kamera & penghalang) mengikuti pembawanya."""
    it = th.dibawa
    if it is None:
        return None
    ta = getattr(it, "t_angkat", None)
    tt = getattr(it, "t_taruh", None)
    if ta is None or t < ta:
        return None
    if tt is not None and t >= tt and it.dunia1 is not None:
        loc = it.dunia1.translation
        return Vector((loc.x, loc.y, loc.z)), 0.0, 0.0, 1.0, 0.0
    p = it.a.pos(t)
    return Vector((p.x, p.y, 0.55 * it.a.h)), 0.0, 0.0, 1.0, 0.0


def _pose_baru(a, t, st, dt, actors, cam_xy):
    """Pose lengkap tokoh pada detik t — GERAK HALUS (bawaan). Bedanya dengan _pose_lama:

    (1) kaki digerakkan dari PIJAKAN (gerak.Langkah): telapak yang menapak terkunci di tanah, lutut dan pinggul
        mengikuti; tokoh yang berbalik di tempat melangkah, dan saat berhenti kakinya merapat sendiri,
    (2) berdiri santai: kaki sedikit terbuka, berat badan bertumpu di satu kaki lalu berpindah, lengan menggantung
        lemas dengan siku sedikit menekuk (bukan sikap tegak seperti patung),
    (3) setiap sendi badan atas mengejar sasarannya lewat peredam pegas: tidak ada yang berangkat/berhenti mendadak,
        ujung lengan menyusul dan sedikit berayun sebelum menetap,
    (4) badan ikut bekerja: bahu naik dan dada berputar/miring mengikuti lengan yang terangkat,
    (5) isyarat tangan saat bicara mengikuti waktu tiap kata; irama isyarat berulang dibuat tidak persis sama.
    """
    r = a.rig
    p = a.pos(t)
    step = (p - st["prev"]).length
    st["prev"] = p
    speed = step / dt
    w = a.walking(t)
    run_t = 1.0 if (w is not None and w.get("jenis") == "lari") else 0.0
    st["run"] += (run_t - st["run"]) * min(1.0, 8 * dt)
    rw = st["run"]
    st["amp"] += (min(1.0, speed / 0.6) - st["amp"]) * min(1.0, 9 * dt)
    amp = st["amp"]
    still = 1.0 - amp
    # badan terbawa: condong tertinggal saat mulai melangkah, terdorong ke depan lalu menetap saat berhenti
    acc = max(-12.0, min(12.0, (speed - st["spd"]) / dt))
    st["spd"] = speed
    st["rock_v"] += (-0.45 * acc - 70.0 * st["rock"] - 10.0 * st["rock_v"]) * dt
    st["rock"] += st["rock_v"] * dt
    if w is not None and speed > 0.03:
        d = v2(w["ke"]) - a.pos(float(w["mulai"]))
        target = math.atan2(d.x, -d.y)
        kq, cq = 110.0, 19.0
    else:
        target = a.facing_target(t, actors, cam_xy)
        kq, cq = 64.0, 15.0      # berbalik di tempat sedikit lebih tenang: kakinya sempat melangkah
    lead = 0.0
    if st["heading"] is None:
        st["heading"] = target if target is not None else 0.0
    elif target is not None:
        st["turn_v"] += (wrap(target - st["heading"]) * kq - st["turn_v"] * cq) * dt
        st["heading"] += st["turn_v"] * dt
        lead = max(-0.5, min(0.5, 0.5 * wrap(target - st["heading"])))   # kepala menoleh lebih dulu daripada badan
    st["lead"] += (lead - st["lead"]) * min(1.0, 13 * dt)
    h = st["heading"]
    tt = t + a.toff
    sd = a.seed
    lt, ls = r.get("thigh", L_THIGH), r.get("shin", L_SHIN)
    legx = abs(r["legx"]["L"])
    breath = math.sin(2 * math.pi * tt / 3.3 + sd)
    rest = still * (1.0 - st["calm"])
    # berat badan bertumpu di satu kaki cukup lama, lalu pindah ke kaki lain (bukan bergoyang terus-menerus)
    ws_ = math.tanh(2.6 * _noise(tt, sd * 1.3, 0.06)) * rest

    # --- kaki: pijakan -> sudut pinggul & lutut, tinggi dan geser pinggul
    feet = st["kaki"].update(t, dt, h, target if target is not None else h, rw)
    kb = G.kaki_badan(feet, (p.x, p.y), h, a.s, legx, lt, ls, r.get("hip", HIP) - lt - ls, st["dxp"].y, 0.5 * st["tilt_f"],
                      D2R(lerp(5.0, 12.0, amp) * a.k_lutut + 22.0 * rw * amp), (0.004 + 0.045 * amp) * a.k_tumpu,
                      st["pel"], dt)
    st["dxp"].step(0.30 * kb["cx"] * amp + 0.023 * ws_, dt, 2.4, 1.0)   # pinggul bergeser ke atas kaki penumpu
    k_ = min(1.0, dt / 0.06)                   # ayunan lengan & pinggul mengikuti kaki dengan lembut
    st["thL"] += (kb["thL"] - st["thL"]) * k_
    st["thR"] += (kb["thR"] - st["thR"]) * k_
    st["sw"] += (kb["swL"] - kb["swR"] - st["sw"]) * k_
    thL, thR = st["thL"], st["thR"]            # seberapa jauh tiap kaki di depan badan (radian)
    lift = st["sw"]                            # kaki mana yang sedang terangkat
    gait = thL - thR
    armk = lerp(WALK["arm"], RUN["arm"], rw) * amp * a.k_ayun
    e0 = lerp(20.0, RUN["elbow"][0], rw)
    e1 = lerp(WALK["elbow"][1], RUN["elbow"][1], rw)
    asym = st["asym"]
    twist = -0.09 * gait * amp + 0.03 * still * _noise(tt, sd + 7.0, 0.09)   # pinggul ikut kaki yang maju
    ctw = 0.2 * gait * amp                                                   # dada berlawanan arah (alami)
    P = dict(
        x=p.x, y=p.y, heading=h, jump=0.0, fall=0.0, dx=st["dxp"].y, dz=0.0, lroll=0.0,
        lean=r["hunch"] + lerp(WALK["lean"], RUN["lean"], rw) * amp + 0.012 * breath + st["rock"],
        tilt=0.17 * ws_ + 0.11 * lift * amp, twist=twist, ctw=ctw, ctilt=-0.15 * ws_ - 0.07 * lift * amp,
        hLx=kb["hLx"], hRx=kb["hRx"], kL=kb["kL"], kR=kb["kR"], fL=kb["fL"], fR=kb["fR"],
        rollL=kb["rollL"], rollR=kb["rollR"], yawL=kb["yawL"], yawR=kb["yawR"], hzL=kb["hzL"], hzR=kb["hzR"],
        # lengan mengayun berlawanan dengan kaki di sisinya; saat diam menggantung lemas sedikit di depan badan
        aLx=armk * thL - D2R(3.0 + 2.0 * asym) * still + 0.04 * still * _noise(tt, sd + 2.0, 0.21),
        aRx=armk * thR - D2R(3.0 - 2.0 * asym) * still + 0.04 * still * _noise(tt, sd + 3.3, 0.19),
        aLy=0.02 * breath + D2R(2.0) * still, aRy=0.02 * breath + D2R(2.0) * still,
        shL=0.004 * breath, shR=0.004 * breath,
        eLx=D2R(e0 + 6.0 * asym * still + e1 * amp * max(0.0, min(1.0, 0.5 - thL / 0.55))
                + 4 * still * _noise(tt, sd + 4.1, 0.23)),
        eRx=D2R(e0 - 6.0 * asym * still + e1 * amp * max(0.0, min(1.0, 0.5 - thR / 0.55))
                + 4 * still * _noise(tt, sd + 5.2, 0.2)),
        eLy=0.0, eRy=0.0, wLx=D2R(7.0) * still - 0.3 * armk * thL, wRx=D2R(7.0) * still - 0.3 * armk * thR,
        wLy=0.0, wRy=0.0,
        nod=-r["hunch"] * 0.6 + D2R(2.5) * still * _noise(tt, sd + 9.0, 0.16),
        htilt=D2R(2.5) * math.sin(2 * math.pi * tt / 4.1 + sd) - 0.03 * ws_,
        # kepala tetap menghadap arah jalan walau dada dan pinggul berputar
        hturn=-0.7 * (twist + ctw) + D2R(7) * still * _noise(tt, sd + 5.0, 0.12) + st["lead"],
        mouth=0.0, smile=1.0, brow=0.0, sad=0.0, eye=1.0, grin=0.0)
    P.update(a.ekspresi)
    # irama isyarat berulang tidak pernah persis sama (bukan metronom)
    st["gt"] += dt * a.rate * (1.0 + 0.2 * _noise(tt, sd + 31.0, 0.31))
    talk, calm, speaking = 0.0, 0.0, False
    for act in a.aksi:
        kind = act.get("jenis")
        s, e = float(act.get("mulai", 0)), float(act.get("selesai", act.get("mulai", 0) + 1))
        if kind == "bicara":
            words = act.get("kata")
            if s <= t <= e:
                speaking = True
                if words:
                    for ws, we in words:
                        if ws <= t <= we:
                            u = (t - ws) / max(we - ws, 1e-3)
                            talk = max(talk, math.sin(math.pi * u) ** 0.6 * (0.65 + 0.35 * _osc(t, 9.0)))
                else:
                    talk = max(talk, _talk(tt, sd) * window(t, s, e, 0.1))
            if s < t < e + 0.2:   # tangan ikut "bicara": menekan pada kata, bergantian tangan tiap beberapa kata
                b, phrase = G.ketukan(t if words else tt, words, sd)
                v = phrase % 3
                if v == 0:      # tangan kanan terbuka
                    tgt = dict(aRx=D2R(-34 - 20 * b), eRx=D2R(72 + 14 * b), wRx=D2R(4 - 22 * b), aRy=D2R(7 + 12 * b),
                               aLx=D2R(-8), eLx=D2R(34))
                elif v == 1:    # kedua tangan membuka
                    tgt = dict(aRx=D2R(-30 - 16 * b), eRx=D2R(68 + 12 * b), wRx=D2R(-16 * b), aRy=D2R(10 + 16 * b),
                               aLx=D2R(-30 - 16 * b), eLx=D2R(68 + 12 * b), wLx=D2R(-16 * b), aLy=D2R(10 + 16 * b))
                else:           # tangan kiri, kanan beristirahat
                    tgt = dict(aLx=D2R(-33 - 19 * b), eLx=D2R(72 + 14 * b), wLx=D2R(4 - 20 * b), aLy=D2R(7 + 11 * b),
                               aRx=D2R(-10), eRx=D2R(36))
                tgt["nod"] = P["nod"] + D2R(4.5) * b
                tgt["lean"] = P["lean"] + D2R(1.5) * b
                for key, val in tgt.items():
                    P[key] = lerp(P[key], val, _blend(t, s, e, 0.25, LAG.get(key, (0.0, 0.0))[0], 0.0))
            continue
        if act.get("_abaikan") or kind in AKSI_BAWA:   # dikerjakan bagian membawa benda (bawa_sebelum_pegas)
            continue
        ik = GEST_IK.get(kind)
        ia = IA.get(kind) if (act.get("_mitra") or act.get("_benda")) else None   # interaksi dengan sasarannya
        if kind == "gerak_bebas":
            ik = gerak_bebas_fn(act)
        fn = GEST_BARU.get(kind) or GEST.get(kind)
        if fn is None and ik is None and ia is None:
            continue
        ramp = (0.22 if kind in HOLD else 0.34) * a.k_ramp
        k0 = window(t, s, e, ramp)
        done = kind == "jatuh" and t >= e    # yang sudah jatuh tetap tergeletak
        if k0 <= 0 and not done and t >= e + 0.2:
            continue
        if t <= s:
            continue
        u = (t - s) / max(e - s, 1e-3)
        uu = min(1.0, max(0.0, u))
        if ia is not None:     # interaksi: titik sasaran di dunia, waktu adegan yang sama untuk kedua tokoh
            vals = ia(t, uu, r, a, P, actors, act)
        else:
            vals = ik(st["gt"], uu, r) if ik else fn(st["gt"], uu)   # ik: tangan dihitung supaya sampai ke sasarannya
        if kind in ("memegang", "menulis") and a.held and a.held["wide"]:
            # benda lebar dipegang rendah (lengan bawah mendatar setinggi perut), wajah tetap terlihat
            vals = dict(aRx=D2R(-14), eRx=D2R(76), aRy=D2R(8), nod=D2R(8 if kind == "memegang" else 16))
        if getattr(a, "bawa", None) and ia is None:
            sibuk = _sisi_sibuk(a, t)
            if "R" in sibuk and "L" not in sibuk:   # tangan kanan membawa benda: isyaratnya dikerjakan tangan kiri
                vals = _tukar_sisi(vals)
        if kind in RIGID:
            calm = max(calm, 1.0 if done else k0)
        for key, val in vals.items():
            if done:
                k = 1.0
            elif kind in RIGID or key not in LAG:
                k = k0
            elif ik or ia is not None:
                k = _blend(t, s, e, ramp, 0.0, 0.0)           # lengan satu kesatuan (bahu + siku) menuju sasaran
            else:
                k = _blend(t, s, e, ramp, LAG[key][0], 0.0)   # tanpa "lewat sasaran" buatan: pegas yang mengerjakannya
            if k:
                base = 1.0 if key in ("eye", "smile") else 0.0
                P[key] = lerp(P.get(key, base), val, k)
    bawa_sebelum_pegas(a, P, t)   # beban: sikap badan, membungkuk/jongkok mengangkat & menaruh, raut menahan
    st["calm"] = calm
    st["speaking"] = speaking
    st["mouth"] += (talk - st["mouth"]) * min(1.0, 24 * dt)
    P["mouth"] = max(P["mouth"], st["mouth"])
    # pendengar menoleh ke yang sedang bicara (kepala saja, tidak sampai membelakangi kamera)
    look = 0.0
    if not speaking and calm < 0.5:
        who = next((o for o in actors.values() if o is not a and o.st and o.st.get("speaking")), None)
        if who is not None:
            d = who.pos(t) - p
            if 0.3 < d.length < 9.0:
                look = max(-0.55, min(0.55, 0.6 * wrap(math.atan2(d.x, -d.y) - h)))
                if cam_xy is not None:
                    c = cam_xy - p
                    off = wrap(h + look - math.atan2(c.x, -c.y))
                    if abs(off) > 1.0:   # kepala jangan berpaling lebih dari ±57 derajat dari kamera
                        look -= math.copysign(abs(off) - 1.0, off)
    st["look"] += (look - st["look"]) * min(1.0, 5 * dt)
    P["hturn"] += st["look"]
    # badan ikut bekerja: bahu naik bersama lengan yang terangkat, dada berputar ke arah lengan yang menjangkau
    for side, sg in (("L", 1.0), ("R", -1.0)):
        ax, ay = P["a" + side + "x"], P["a" + side + "y"]
        up = smooth((max(-ax, ay) - D2R(35)) / D2R(95))
        fw = smooth((-ax - D2R(30)) / D2R(70)) * (1.0 - smooth((ay - D2R(40)) / D2R(50)))
        P["sh" + side] += 0.016 * up
        P["ctilt"] += -sg * 0.045 * up
        P["ctw"] += -sg * 0.09 * fw
    # gerak kecil yang selalu ada (juga saat pose ditahan), supaya tidak ada sendi yang benar-benar beku
    P["aRx"] += D2R(1.2) * _noise(tt, sd + 11.0, 0.43)
    P["aLx"] += D2R(1.2) * _noise(tt, sd + 12.7, 0.39)
    P["eRx"] += D2R(2.0) * _noise(tt, sd + 13.9, 0.47)
    P["eLx"] += D2R(2.0) * _noise(tt, sd + 15.2, 0.41)
    P["wRx"] += D2R(4.0) * _noise(tt, sd + 16.6, 0.53)
    P["wLx"] += D2R(4.0) * _noise(tt, sd + 18.1, 0.49)
    P["hturn"] += D2R(1.5) * _noise(tt, sd + 19.4, 0.37)
    P["nod"] += D2R(1.2) * _noise(tt, sd + 20.8, 0.33) + D2R(3) * st["mouth"]
    if a.held:   # tangan yang menggenggam benda: pergelangan hampir diam, supaya benda panjang tidak berayun liar
        P["wRx"] *= 0.3
        P["wRy"] *= 0.3
    # peredam pegas tiap sendi badan atas
    flt = st["f"]
    stiff = 1.0 + 0.8 * calm          # pose seluruh badan (duduk, jongkok, jatuh): ikut lebih rapat
    for key, (hz, z) in PEGAS.items():
        f = flt.get(key)
        if f is None:
            f = flt[key] = G.Pegas(P[key])
        P[key] = f.step(P[key], dt, hz * stiff * a.k_pegas, z)
    bawa_sesudah_pegas(a, P, t)   # lengan yang memegang benda bawaan: tepat sampai ke titik genggamnya
    st["tilt_f"] = P["tilt"]
    for s0_, e1_, lift_ in getattr(a, "kursi", ()):   # duduk di kursi yang lebih tinggi dari kakinya: badan ikut naik
        if lift_:
            P["jump"] += lift_ * window(t, s0_, e1_, 0.22 * a.k_ramp)
    air = min(1.0, P["jump"] / 0.12)       # di udara: ujung kaki menjuntai
    P["fL"] += D2R(22) * air
    P["fR"] += D2R(22) * air
    # tinggi pinggul mengikuti kaki: telapak penumpu selalu menapak tanah (jalan, jongkok, duduk, menggali)
    drop = [lt * math.cos(P[hk]) + ls * math.cos(P[hk] + P[kk]) for hk, kk in (("hLx", "kL"), ("hRx", "kR"))]
    P["bz"] = max(drop[0] * math.cos(P["rollL"]) + feet["L"].lift / a.s - P["hzL"],
                  drop[1] * math.cos(P["rollR"]) + feet["R"].lift / a.s - P["hzR"]) - lt - ls
    st["bz_akhir"] = P["bz"]
    return P


def _apply(a, P, f, light=False):
    r = a.rig
    held = a.held.get("ob") if a.held else None
    if held is not None and (P.get("aim") or a.held.get("aimed")):
        # membidik: benda genggam (senapan, pistol, busur) direbahkan sehingga ujungnya mengarah ke depan sepanjang lengan
        a.held["aimed"] = True
        held.rotation_euler.x = a.held["rx"] + AIM_TURN * min(1.0, max(0.0, P.get("aim", 0.0)))
        held.keyframe_insert("rotation_euler", frame=f)
    if r.get("kind") == "manusia":
        P["_blink"] = _blink(a, P["_t"])
        O.pose(r, P, f)
        return
    rest = D2R(7)
    r["root"].location = (P["x"], P["y"], P["jump"])
    r["root"].rotation_euler = (P["fall"], 0, P["heading"])
    hip = r.get("hip", HIP)
    r["body"].location = (P["dx"], 0, hip + P["bz"])
    for side in ("L", "R"):   # pangkal kaki ikut naik-turun bersama pinggul
        r["leg"][side].location = (r["legx"][side] + P["dx"], 0, hip + P["bz"] + P.get("hz" + side, 0.0))
        r["leg"][side].keyframe_insert("location", frame=f)
        r["arm"][side].location = (r["armx"][side], 0, SHOULDER + P["sh" + side])   # bahu naik-turun (napas, kaget)
        r["arm"][side].keyframe_insert("location", frame=f)
    # condong & miring dibagi antara pinggul dan dada, sehingga badan melengkung (tidak kaku seperti papan)
    r["body"].rotation_euler = (P["lean"] * 0.38, P["tilt"] * 0.5, P["twist"])
    r["chest"].rotation_euler = (P["lean"] * 0.62, P["tilt"] * 0.5 + P["ctilt"], P.get("ctw", 0.0))
    r["leg"]["L"].rotation_euler = (P["hLx"], P.get("rollL", P["lroll"]), 0)
    r["leg"]["R"].rotation_euler = (P["hRx"], P.get("rollR", P["lroll"]), 0)
    r["knee"]["L"].rotation_euler = (P["kL"], 0, 0)
    r["knee"]["R"].rotation_euler = (P["kR"], 0, 0)
    for side, h, k in (("L", "hLx", "kL"), ("R", "hRx", "kR")):
        # telapak: kemiringan yang diminta dikurangi kemiringan betis -> rata di tanah saat menapak/jongkok
        r["foot"][side].rotation_euler = (max(-0.96, min(0.96, P["f" + side] - P[h] - P[k])),
                                          -P.get("roll" + side, P["lroll"]), P.get("yaw" + side, 0.0))
    r["arm"]["L"].rotation_euler = (P["aLx"], -(rest + P["aLy"]), 0)
    r["arm"]["R"].rotation_euler = (P["aRx"], rest + P["aRy"], 0)
    r["elbow"]["L"].rotation_euler = (-P["eLx"], -P["eLy"], 0)
    r["elbow"]["R"].rotation_euler = (-P["eRx"], P["eRy"], 0)
    r["wrist"]["L"].rotation_euler = (-P["wLx"], -P["wLy"], 0)
    r["wrist"]["R"].rotation_euler = (-P["wRx"], P["wRy"], 0)
    if r.get("neck_ob") is not None:   # tokoh luwes: leher ikut menekuk dan menoleh, kepala melanjutkannya
        r["neck_ob"].rotation_euler = (P["nod"] * 0.4, P["htilt"] * 0.4, P["hturn"] * 0.35)
        r["neck_ob"].keyframe_insert("rotation_euler", frame=f)
        r["head"].rotation_euler = (P["nod"] * 0.6, P["htilt"] * 0.6, P["hturn"] * 0.65)
    else:
        r["head"].rotation_euler = (P["nod"], P["htilt"], P["hturn"])
    for ob in (r["root"], r["body"]):
        ob.keyframe_insert("location", frame=f)
    for ob in (r["root"], r["body"], r["chest"], r["head"], *r["leg"].values(), *r["knee"].values(),
               *r["foot"].values(), *r["arm"].values(), *r["elbow"].values(), *r["wrist"].values()):
        ob.keyframe_insert("rotation_euler", frame=f)
    blink = _blink(a, P["_t"])
    for e in r["eyes"]:
        e.scale = (P["eye"], 1, blink * P["eye"])
        e.keyframe_insert("scale", frame=f)
    m = P["mouth"]
    r["mouth"].scale = (1 - 0.15 * m, 1, max(0.001, m))
    g = 1 + 0.35 * P["grin"]
    r["smile"].scale = (g, 1, P["smile"] * g if abs(P["smile"]) > 0.05 else 0.05) if m < 0.12 else (0.001,) * 3
    r["mouth"].keyframe_insert("scale", frame=f)
    r["smile"].keyframe_insert("scale", frame=f)
    for b, sx, loc, rot0 in r["brows"]:
        up, angry = max(0.0, P["brow"]), max(0.0, -P["brow"])
        b.location = loc + Vector((0, 0, (0.016 * up - 0.008 * angry + 0.006 * P["sad"]) * r["hr"]))
        b.rotation_euler = (rot0[0], rot0[1] + sx * (-0.42 * angry + 0.38 * P["sad"]), rot0[2])
        b.keyframe_insert("location", frame=f)
        b.keyframe_insert("rotation_euler", frame=f)
    bawa_kunci(a, P, f)


def animate(actors, cam_track, fps, nframes):
    """Hitung pose tiap tokoh untuk tiap frame. Gerak halus dihitung beberapa kali per frame (pegas dan pijakan
    lebih teliti) dan dipanaskan 1 detik sebelum frame pertama supaya tokoh sudah berdiri tenang saat adegan mulai."""
    dt = 1.0 / fps
    for a in actors.values():
        a.st = dict(prev=a.pos(0.0), dist=0.0, amp=0.0, run=0.0, heading=None, turn_v=0.0, mouth=0.0,
                    spd=0.0, rock=0.0, rock_v=0.0, lead=0.0)
        if GERAK_LAMA or a.rig.get("kind") == "manusia":
            continue
        a.sub = 2 if a.id.startswith("fig") else 4
        plan = G.Langkah(lambda q, a=a: tuple(a.pos(q)), a.s, abs(a.rig["legx"]["L"]),
                         a.rig.get("thigh", L_THIGH) + a.rig.get("shin", L_SHIN), a.seed)
        if a.rig.get("skirt"):   # rok panjang/sarung: langkah kecil supaya kaki tidak menembus kain
            plan.pendek = 0.62
        if a.rig.get("gerak"):   # tokoh luwes: panjang langkah menurut pengaturannya, gerak dihitung lebih rapat
            plan.pendek *= a.rig["gerak"]["langkah"]
            a.sub = 6
        if getattr(a, "_langkah_berat", 0.0):   # membawa beban berat: langkah lebih pendek
            plan.pendek *= 1.0 - 0.25 * a._langkah_berat
        a.st.update(kaki=plan, pel=G.Pegas(a.rig.get("hip", HIP)), dxp=G.Pegas(0.0), f={}, tilt_f=0.0, calm=0.0, gt=a.toff * a.rate,
                    look=0.0, speaking=False, asym=math.sin(a.seed * 5.1), thL=0.0, thR=0.0, sw=0.0)
    live = [a for a in actors.values() if a.sub]
    if live:      # semua tokoh maju bersama langkah demi langkah (pendengar perlu tahu siapa yang sedang bicara)
        sub = max(a.sub for a in live)
        h = dt / sub
        cam0 = cam_track[0][0].xy
        for j in range(int(round(1.0 / h))):
            for a in live:
                k = sub // a.sub
                if j % k == 0:
                    _pose_baru(a, -1.0 + j * h, a.st, h * k, actors, cam0)
        for f in range(1, nframes + 1):
            cam_xy = cam_track[f - 1][0].xy
            for j in range(sub):
                t = (f - 1) * dt - (sub - 1 - j) * h
                for a in live:
                    k = sub // a.sub
                    if (j + 1) % k == 0:
                        a.P = _pose_baru(a, t, a.st, h * k, actors, cam_xy)
            for a in live:
                a.P["_t"] = (f - 1) * dt + a.toff
                _apply(a, a.P, f)
                if DUMP is not None and not a.id.startswith("fig"):
                    DUMP.setdefault(a.id, []).append({k: round(float(v), 5) for k, v in a.P.items()
                                                      if isinstance(v, (int, float))})
    for a in actors.values():
        if a.sub:
            continue
        for f in range(1, nframes + 1):
            t = (f - 1) * dt
            P = _pose_lama(a, t, a.st, dt, actors, cam_track[f - 1][0].xy)
            P["_t"] = t + a.toff
            _apply(a, P, f)
            if DUMP is not None and not a.id.startswith("fig"):
                DUMP.setdefault(a.id, []).append({k: round(float(v), 5) for k, v in P.items() if isinstance(v, (int, float))})
    if DUMP is not None:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "pose.json").write_text(json.dumps(DUMP), encoding="utf-8")


DUMP = {} if os.environ.get("STUDIO3D_DUMP") else None   # pose tiap frame -> pose.json (alat periksa kehalusan gerak)
AIM_TURN = math.radians(90)   # putaran benda genggam saat membidik (aksi "menembak")


def attach_item(actor, kind, seed):
    """Benda genggam (kapak, obor, bendera, ...): ditempel di tangan kanan dan ikut semua gerakan lengan."""
    fn = prop_builder(kind)
    if not fn:
        warn(f"benda genggam '{kind}' belum ada di koleksi — dilewati")
        return
    ob = fn(f"{actor.id}.{kind}", random.Random(seed), 1.0, None, {})
    x0, x1, _y0, _y1, top = extent(ob)
    ob.parent = actor.rig["hand"]["R"]
    ob.location = (0, 0, 0)
    k = 1.0 / max(actor.s, 0.3)
    ob.scale = (k, k, k)   # ukuran asli (tidak ikut mengecil bersama tokoh anak-anak)
    wide = (x1 - x0) >= 0.28 and top >= 0.3
    actor.held = {"jenis": kind, "tinggi": top, "lebar": x1 - x0, "wide": wide, "ob": ob, "rx": 0.0}
    if actor.rig.get("kind") == "manusia":
        O.fingers(actor.rig, "R", 0.85)   # jari menggenggam benda
    if wide:
        # lembaran lebar (peta, buku besar, papan nama) akan menutupi wajah kalau ditegakkan di depan dada:
        # dimiringkan ke depan sehingga ujung atasnya tidak melewati dagu saat dipegang setinggi perut
        room = (0.26 * actor.h) if actor.rig.get("kind") == "manusia" else 0.37 * actor.s   # tangan ke dagu
        ob.rotation_euler.x = math.acos(max(0.2, min(1.0, room / top)))
        actor.held["rx"] = ob.rotation_euler.x


# ------------------------------------------------------------------ kerumunan (figuran)
def crowd_data(groups, dur, seed, taken, paths=()):
    """Ubah `figuran` menjadi daftar tokoh sederhana: posisi tersebar, warna bervariasi, aksi tidak serempak.

    SETIAP figuran yang diminta naskah pasti ditempatkan: kalau areanya penuh/tertutup benda, area diperluas sedikit
    demi sedikit (tidak ada lagi figuran yang hilang diam-diam). Hasilnya dicatat di laporan pemeriksaan.
    """
    import colorsys
    out, n, used = [], 0, list(taken)
    for gi, g in enumerate(groups or []):
        rng = random.Random(seed * 31 + gi)
        try:
            base = complete_spec(g.get("_spec") or load_character(g.get("dasar") or g.get("karakter")))
        except SystemExit:
            problem(f"figuran: tokoh dasar '{g.get('dasar')}' tidak ada, {g.get('jumlah')} figuran tidak dibuat", True)
            continue
        x0, x1, y0, y1 = g.get("area", [-4, 4, 2, 8])
        x0, x1, y0, y1 = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
        want = int(max(1, min(60, g.get("jumlah", 6))))
        spots, moved = [], 0
        for _ in range(want):
            p = None
            # mula-mula di dalam area; kalau penuh/tertutup benda: rapatkan sedikit, lalu perluas area bertahap
            for grow, gap in ((0.0, 0.72), (0.0, 0.6), (0.8, 0.6), (1.8, 0.6), (3.0, 0.56), (4.5, 0.56), (7.0, 0.5), (11.0, 0.5)):
                for _try in range(45):
                    q = Vector((rng.uniform(x0 - grow, x1 + grow), rng.uniform(y0 - grow, y1 + grow)))
                    if (all((q - s).length > gap for s in used) and _free_spot(q, 0.3, avoid_paths=False, flat=False)
                            and all(_dist_seg(q, a, b) > 0.6 for a, b in paths)):
                        p = q
                        break
                if p is not None:
                    moved += grow > 0
                    break
            if p is None:   # jalan terakhir: tetap ditempatkan (hanya menjaga jarak antarorang)
                for _try in range(400):
                    q = Vector((rng.uniform(x0 - 12, x1 + 12), rng.uniform(y0 - 12, y1 + 12)))
                    if all((q - s).length > 0.5 for s in used):
                        p = q
                        break
                moved += 1
            if p is None:
                continue
            spots.append(p)
            used.append(p)
        REPORT["figuran"].append({"dasar": g.get("dasar"), "diminta": int(g.get("jumlah", 6)), "ditempatkan": len(spots),
                                  "di_luar_area": int(moved)})
        if len(spots) < int(g.get("jumlah", 6)):
            problem(f"figuran '{g.get('dasar')}': diminta {g.get('jumlah')}, hanya {len(spots)} yang bisa ditempatkan", True)
        elif moved:
            problem(f"figuran '{g.get('dasar')}': {moved} dari {len(spots)} orang ditempatkan di luar area "
                    f"{[round(v, 1) for v in (x0, x1, y0, y1)]} karena areanya penuh/tertutup benda — perluas areanya "
                    "atau pindahkan dari benda")
        act = g.get("aksi") or "diam"
        for p in spots:
            spec = json.loads(json.dumps(base))
            h, l, s_ = colorsys.rgb_to_hls(*[int(spec.get("baju", {}).get("warna", "#888888").lstrip("#")[i:i + 2], 16) / 255
                                             for i in (0, 2, 4)])
            r_, g_, b_ = colorsys.hls_to_rgb((h + rng.uniform(-0.09, 0.09)) % 1, min(0.8, max(0.25, l + rng.uniform(-0.12, 0.12))),
                                             s_ * rng.uniform(0.7, 1.0))
            spec.setdefault("baju", {})["warna"] = "#%02x%02x%02x" % (int(r_ * 255), int(g_ * 255), int(b_ * 255))
            spec["tinggi"] = float(spec.get("tinggi") or 1.0) * rng.uniform(0.92, 1.06)
            spec["badan"] = rng.choice(["kurus", "sedang", "sedang", "gemuk"])
            if (spec.get("penutup_kepala") or {}).get("model") not in ("hijab",) and rng.random() < 0.3:
                spec["penutup_kepala"] = {"model": "tidak_ada", "warna": "#000000"}
            if (spec.get("rambut") or {}).get("model") in ("pendek", "cepak"):
                spec["rambut"]["model"] = rng.choice(["pendek", "cepak"])
            d = {"id": f"fig{n}", "posisi": [p.x, p.y], "hadap": g.get("hadap", "kamera"), "pegang": g.get("pegang"),
                 "ekspresi": g.get("ekspresi"), "_spec": spec, "_lod": True, "_toff": rng.uniform(0, 3.0), "aksi": []}
            if act in ("jalan", "lari"):
                sp = (RUN if act == "lari" else WALK)["speed"] * rng.uniform(0.85, 1.1)
                for _try in range(20):
                    q = Vector((rng.uniform(x0, x1), rng.uniform(y0, y1)))
                    if (q - p).length > 1.5:
                        break
                st = rng.uniform(0, 0.6)
                d["aksi"].append({"jenis": act, "ke": [q.x, q.y], "mulai": st, "selesai": st + (q - p).length / sp})
            elif act != "diam":
                d["aksi"].append({"jenis": act, "mulai": float(g.get("mulai", 0.0)), "selesai": float(g.get("selesai", dur))})
            out.append(d)
            n += 1
    return out


# ------------------------------------------------------------------ kamera
SENSOR_W = 36.0 * 1080 / 1920  # lebar sensor efektif (mm); nilai awal = layar tegak, diperbarui di main() dari `resolusi`
SENSOR_H = 36.0
# bidikan -> jendela gambar di sekitar target:
#   atas   = ruang kosong di atas kepala (pecahan tinggi target)
#   bawah  = ruang di bawah kaki; None = bingkai dihitung dari kepala ke bawah sejauh `turun`
#   samping = lebar bingkai minimal sebagai kelipatan lebar target (kepala/topi/lengan tidak boleh terpotong)
BIDIKAN = {
    # closeup: manusia realistis = kepala sampai pinggul (wajah terbaca); tokoh sederhana berkepala besar = sampai lutut
    "closeup": dict(atas=0.12, bawah=None, turun=0.6 if HUMAN else 0.85, samping=1.35, tepi=0.3),
    "medium": dict(atas=0.16, bawah=0.10, samping=1.5, tepi=0.45),                 # seluruh badan, rapat
    "full": dict(atas=0.34, bawah=0.28, samping=1.95, tepi=0.9),                  # seluruh badan + sedikit lingkungan
    "lebar": dict(atas=0.8, bawah=0.6, samping=2.7, tepi=1.8),                    # target + lingkungan
    "detail": dict(atas=0.05, bawah=0.04, samping=1.12, tepi=0.12),               # wajah / benda memenuhi layar
}
PITCH = {"rendah": -9, "normal": 5, "tinggi": 22, "burung": 52, "tanah": -15}
# film baru (naskah kamera versi 2): bingkai lebih rapat, tanah & langit kosong di sekitar tokoh lebih sedikit;
# maket isometrik boleh berputar dan dilihat dari ketinggian lain. Film lama tetap seperti semula.
KAMERA_V2 = int(SPEC.get("kamera_v") or 1) >= 2
BIDIKAN2 = dict(BIDIKAN, full=dict(atas=0.24, bawah=0.18, samping=1.7, tepi=0.65),
                lebar=dict(atas=0.6, bawah=0.42, samping=2.3, tepi=1.4))
# gerak kamera yang posisinya ditentukan tokoh (bukan dicari dari sudut yang tidak terhalang)
KAMERA_TOKOH = ("pov", "bahu", "kejar")
_LENSA = [35.0]       # lensa hasil _shot_cam terakhir (zoom & vertigo mengubahnya tiap frame)
_MIRING = [0.0]       # kemiringan kamera (radian) hasil _shot_cam terakhir
ROLL = []             # kemiringan kamera tiap frame (diisi camera_track)
SHOT_FRAME = []       # shot yang dipakai tiap frame (dipakai iso_track)
ACTORS_CAM = {}       # tokoh adegan, untuk kamera sudut pandang tokoh


def _frame(targets, times, kind, ang, lens, pitch=0.0):
    """Jarak & titik pandang supaya SEMUA target utuh di layar sepanjang rentang waktu `times`.

    Layar tegak 9:16: lebar layar sempit, jadi lebar target (kepala, topi, lengan, sayap) yang menentukan jarak, bukan
    hanya tingginya. Layar mendatar 16:9: biasanya tinggi target yang menentukan; di bawah kaki disisakan sedikit
    tanah supaya teks di tepi bawah tidak menutupi kaki tokoh.
    """
    B = (BIDIKAN2 if KAMERA_V2 else BIDIKAN).get(kind, BIDIKAN["full"])
    with_actor = any(isinstance(x, Actor) for x in targets)
    dmin = 1.0   # jarak kamera terdekat; aset kecil milik pengguna (produk) boleh dibidik lebih dekat (lihat Thing.dekat)
    if targets and not with_actor and all(getattr(x, "dekat", None) for x in targets):
        dmin = min(x.dekat for x in targets)
    kepala = kind == "detail" and with_actor   # bidikan detail tokoh: wajah memenuhi layar
    if kind == "detail":
        dmin = min(dmin, 0.3)

    def ext(x):
        if kepala and isinstance(x, Actor):
            return 0.8 * x.w, 0.46 * x.h
        if isinstance(x, Thing):
            if with_actor:   # benda besar bersama tokoh: sebagian benda boleh di luar layar, tokoh tidak
                return min(x.w, 5.0), min(x.h, 3.4)
            w = min(x.w, x.wc) if x.wc else x.w
            return min(w, max(2.6 * x.h, 3.5)), x.h   # benda sangat lebar: ujungnya boleh sedikit terpotong
        return x.w, x.h

    pts = []   # (posisi, target) untuk tiap waktu contoh: tokoh yang berjalan tetap di dalam bingkai
    for t in times:
        for x in targets:
            if kepala and not isinstance(x, Actor):
                continue
            pts.append((x.mid(t) if (isinstance(x, Thing) and not with_actor) else x.pos(t), x,
                        x.z(t) + (0.54 * x.h if (kepala and isinstance(x, Actor)) else 0.0)))
    acts = [p for p, x, _z in pts if isinstance(x, Actor)]
    if acts and with_actor and len(acts) < len(pts):   # benda ditarik mendekat ke tokoh (untuk hitungan bingkai)
        ac = sum(acts, Vector((0, 0))) / len(acts)
        pts = [(p if isinstance(x, Actor) else ac + (p - ac) * min(1.0, 3.5 / max((p - ac).length, 1e-3)), x, z)
               for p, x, z in pts]
    ps = [p for p, _x, _z in pts]
    right = Vector((math.cos(ang), math.sin(ang)))
    fwd = Vector((-math.sin(ang), math.cos(ang)))
    c0 = sum(ps, Vector((0, 0))) / len(ps)
    lo = min((p - c0).dot(right) - ext(x)[0] / 2 for p, x, _z in pts)
    hi = max((p - c0).dot(right) + ext(x)[0] / 2 for p, x, _z in pts)
    tp = c0 + right * ((lo + hi) / 2)            # tengah bingkai = tengah rentang, bukan rata-rata posisi
    zmin = min(z for _p, _x, z in pts)
    ztop = max(z + ext(x)[1] for _p, x, z in pts)
    hg = max(ztop - zmin, 0.3)
    m = min(hg, 2.2)   # ruang kosong dihitung dari ukuran tokoh, bukan dari benda raksasa
    edge = B["tepi"]
    if SPACE and not with_actor:   # benda langit: ruang kosong mengikuti ukuran bendanya
        m = max(m, 0.4 * hg)
        edge *= m / 2.2
    z_hi = ztop + B["atas"] * m
    z_lo = zmin - B["bawah"] * m if B["bawah"] is not None else ztop - max(B["turun"] * m, hg * 0.6)
    if SENSOR_W > SENSOR_H and B["bawah"] is not None:
        z_lo -= 0.09 * m   # layar mendatar: jalur teks ada di tepi bawah
    wmax = max(ext(x)[0] for _p, x, _z in pts)
    width = (hi - lo) + min(wmax * (B["samping"] - 1.0), edge)
    deps = [p.dot(fwd) for p in ps]
    if pitch > math.radians(15) and max(deps) - min(deps) > 1.0:
        # kamera dari atas: kedalaman kerumunan ikut memanjang ke atas-bawah layar, jadi harus muat juga
        tp = right * tp.dot(right) + fwd * ((min(deps) + max(deps)) / 2)
        depth = max(0.0, max((tp - p).dot(fwd) for p in ps))
        need = (max(deps) - min(deps)) * math.sin(pitch) + (z_hi - z_lo) * math.cos(pitch)
        d = max(need * lens / SENSOR_H, width * lens / SENSOR_W + depth * math.cos(pitch), dmin)
        hv = d * SENSOR_H / lens
        slack = hv - need
        if slack / 2 > 0.3 * hv:
            # bingkai ditentukan lebar: kerumunan diturunkan ke sepertiga bawah layar (di atas teks), sisanya latar di
            # belakang mereka, bukan tanah kosong di depan kamera
            tp = tp + fwd * ((slack / 2 - 0.3 * hv) / math.sin(pitch))
        return tp, (zmin + ztop) / 2, d
    depth = max(0.0, max((tp - p).dot(fwd) for p in ps))   # target yang lebih dekat ke kamera tampak lebih lebar
    d = max((z_hi - z_lo) * lens / SENSOR_H, width * lens / SENSOR_W + depth, dmin)
    lz = (z_hi + z_lo) / 2
    hv = d * SENSOR_H / lens   # tinggi bidang gambar di jarak target
    if not with_actor and B["bawah"] is not None and hv > (z_hi - z_lo) * 1.03 and SENSOR_W < SENSOR_H:
        # bidikan benda saja di layar tegak: benda di tengah agak ke atas (di atas jalur teks), bukan di sepertiga bawah
        lz = (zmin + ztop) / 2 - 0.05 * hv
    elif B["bawah"] is not None and hv > (z_hi - z_lo) * 1.03:
        # bingkai ditentukan lebar (ada sisa ruang tegak): tokoh diturunkan sehingga kakinya di sepertiga bawah layar,
        # tepat di atas teks — sisa ruang berisi latar & langit, bukan tanah kosong di bawah kaki
        lz = min(max(zmin + 0.16 * hv, z_hi - hv / 2), z_lo + hv / 2)
    return tp, lz, d


def _num_sh(sh, key, default=None):
    """Nilai angka shot (None/""/bukan angka = default)."""
    v = sh.get(key)
    try:
        return float(v) if v not in (None, "") else default
    except (TypeError, ValueError):
        return default


def _kam_halus(vals, us, u):
    """Nilai jalur halus (Catmull-Rom) pada u dari titik (us[i], vals[i])."""
    if len(vals) == 1:
        return vals[0]
    if u <= us[0]:
        return vals[0]
    if u >= us[-1]:
        return vals[-1]
    i = max(0, min(len(us) - 2, next(k for k in range(len(us) - 1) if us[k] <= u <= us[k + 1])))
    k = (u - us[i]) / max(us[i + 1] - us[i], 1e-6)
    p0, p1, p2, p3 = vals[max(i - 1, 0)], vals[i], vals[i + 1], vals[min(i + 2, len(vals) - 1)]
    return 0.5 * ((2 * p1) + (-p0 + p2) * k + (2 * p0 - 5 * p1 + 4 * p2 - p3) * k * k + (-p0 + 3 * p1 - 3 * p2 + p3) * k ** 3)


def _jalur(sh):
    """Titik-titik jalur kamera bebas, urut menurut u: [(u, sudut, elevasi, jarak, lensa, miring)]."""
    pts = []
    for p in sh.get("jalur") or []:
        if not isinstance(p, dict):
            continue
        pts.append((min(1.0, max(0.0, _num_sh(p, "u", 0.0))), _num_sh(p, "sudut", 0.0),
                    _num_sh(p, "elevasi", 8.0), max(0.15, _num_sh(p, "jarak", 1.0)), _num_sh(p, "lensa", 0.0) or 0.0,
                    _num_sh(p, "miring", 0.0)))
    pts.sort(key=lambda q: q[0])
    return pts


def _arah_tokoh(a, t, lain=None):
    """Arah pandang tokoh (radian, rumus arah hadap) untuk kamera sudut pandangnya: ke `lain` kalau ada, arah
    jalannya kalau sedang berjalan, arah hadapnya, atau ke tengah adegan."""
    p = a.pos(t)
    if lain is not None:
        q = lain.mid(t) if isinstance(lain, Thing) else lain.pos(t)
        if (q - p).length > 0.05:
            return math.atan2((q - p).x, -(q - p).y)
    w = a.walking(t)
    if w is not None:
        d = v2(w["ke"]) - a.pos(float(w["mulai"]))
        if d.length > 0.05:
            return math.atan2(d.x, -d.y)
    h = _resolve_facing(a.hadap if a.hadap != "kamera" else None, p, t, ACTORS_CAM, None)
    if h is not None:
        return h
    d = Vector((0.0, 4.0)) - p
    return math.atan2(d.x, -d.y) if d.length > 0.05 else 0.0


def _shot_cam(sh, t, targets, off=0.0):
    """Posisi kamera & titik pandang sebuah shot pada detik t (tanpa penghalusan/goyangan). Lensa dan kemiringan
    kamera saat itu ditaruh di _LENSA[0] dan _MIRING[0]."""
    t0 = float(sh.get("mulai", 0))
    t1 = float(sh.get("selesai", t0 + 5))
    u = smooth((t - t0) / max(t1 - t0, 1e-3))
    ul = min(1.0, max(0.0, (t - t0) / max(t1 - t0, 1e-3)))   # tanpa perlambatan (orbit, lintas: laju tetap)
    kind = sh.get("jenis", "ikuti")
    tt = t0 if kind in ("dorong", "diam", "naik", "turun", "zoom", "vertigo") else t
    lens = float(sh.get("lensa", 35))
    lens1 = _num_sh(sh, "lensa_akhir")
    _LENSA[0] = lens if lens1 is None else lerp(lens, lens1, u)
    m0 = _num_sh(sh, "miring", 0.0)
    _MIRING[0] = math.radians(lerp(m0, _num_sh(sh, "miring_akhir", m0), u))
    s0 = float(sh.get("sudut", 0))
    s1 = float(sh.get("sudut_akhir", s0))
    ang = math.radians(lerp(s0, s1, ul if kind in ("orbit", "atas") else u) + off)
    pitch_deg = sh.get("_pitch", PITCH.get(sh.get("ketinggian"), 5))
    e0 = _num_sh(sh, "elevasi")
    if e0 is not None and e0 != 0.0:
        pitch_deg = lerp(e0, _num_sh(sh, "elevasi_akhir", e0) or e0, u)
    elif kind in ("naik", "turun") and "_pitch" not in sh:
        # derek: kamera naik dari dekat tanah sampai `ketinggian` (naik) atau turun dari sana (turun)
        low = max(pitch_deg - 24, -9)
        pitch_deg = lerp(low, pitch_deg, u) if kind == "naik" else lerp(pitch_deg, low, u)
    if kind == "atas":
        pitch_deg = 88.0
    pitch = math.radians(pitch_deg)
    if kind == "diam" and sh.get("posisi"):
        return Vector(sh["posisi"]), Vector(sh.get("lihat") or [0, 0, 0.8]), None
    if not targets:
        look = Vector((0, 0, 0.9))
        d = lerp(float(sh.get("jarak", 4)), float(sh.get("jarak_akhir", sh.get("jarak", 4))), u)
        return look + Vector((d * math.sin(ang), -d * math.cos(ang), 0.35)), look, None
    tokoh = [x for x in targets if isinstance(x, Actor)]
    if kind == "pov" and tokoh:
        # sudut pandang tokoh: kamera tepat di depan matanya, memandang ke yang dilihatnya (target kedua)
        a = tokoh[0]
        lain = next((x for x in targets if x is not a), None)
        h = _arah_tokoh(a, t, lain)
        fwd = Vector((math.sin(h), -math.cos(h), 0.0))
        p = a.pos(t)
        duduk_ = a.z(t) < -0.05
        eye = Vector((p.x, p.y, a.z(t) + 0.8 * a.h)) + fwd * (max(0.2 * a.s, 0.55 * a.w) + (0.1 * a.s if duduk_ else 0.0))
        if lain is not None:
            q = lain.mid(t) if isinstance(lain, Thing) else lain.pos(t)
            zq = lain.z(t) + 0.6 * lain.h
            look = Vector((q.x, q.y, zq))
            if LATAR_V2 and (look.xy - eye.xy).dot(fwd.xy) < 0.45:   # yang dilihat tepat di depan/di bawah matanya
                look = eye + fwd * 0.8 + Vector((0.0, 0.0, min(zq, eye.z) - eye.z - 0.3))
        else:
            look = eye + fwd * 3.0 + Vector((0.0, 0.0, -0.5))
        if _num_sh(sh, "lensa") is None and lens1 is None:
            _LENSA[0] = 24.0
        return eye, look, None
    if kind == "bahu" and tokoh and len(targets) >= 2:
        # dari balik bahu tokoh pertama ke target kedua: bahu & kepala tokoh pertama kabur di tepi layar
        a = tokoh[0]
        lain = next(x for x in targets if x is not a)
        p = a.pos(t)
        q = lain.mid(t) if isinstance(lain, Thing) else lain.pos(t)
        d = (q - p)
        d = d.normalized() if d.length > 1e-3 else Vector((0.0, 1.0))
        kanan = Vector((d.y, -d.x))
        sisi = 1.0 if s0 >= 0 else -1.0
        cam = p - d * (0.55 * a.s + 0.3 * a.w) + kanan * (sisi * 0.3 * max(a.w, 0.5 * a.s))
        cam = Vector((cam.x, cam.y, a.z(t) + 0.86 * a.h))
        look = Vector((q.x, q.y, lain.z(t) + 0.62 * lain.h))
        if _num_sh(sh, "lensa") is None and lens1 is None:
            _LENSA[0] = 40.0
        return cam, look, None
    if kind == "kejar" and tokoh:
        a = tokoh[0]
        ang = _arah_tokoh(a, t) + math.radians(s0)
        if e0 is None or e0 == 0.0:
            pitch = math.radians(-4.0)
        if _num_sh(sh, "lensa") is None and lens1 is None:
            _LENSA[0] = lens = 24.0
    if sh.get("bidikan") or "jarak" not in sh:
        b0 = sh.get("bidikan") or "full"
        # ikuti: bingkai mengikuti posisi saat ini; dorong/putar: bingkai memuat seluruh gerak selama shot
        times = [tt] if kind in ("ikuti", "genggam", "kejar") else [lerp(t0, t1, k) for k in (0.0, 0.25, 0.5, 0.75, 1.0)]
        jl = _jalur(sh) if kind == "jalur" else []
        if jl:
            us = [q[0] for q in jl]
            ang = math.radians(_kam_halus([q[1] for q in jl], us, ul) + off)
            pitch = math.radians(_kam_halus([q[2] for q in jl], us, ul))
            ln = [q[4] or lens for q in jl]
            _LENSA[0] = _kam_halus(ln, us, ul)
            _MIRING[0] = math.radians(_kam_halus([q[5] for q in jl], us, ul))
        tp, lz, d = _frame(targets, times, b0, ang, lens, pitch)
        if sh.get("bidikan_akhir") and sh["bidikan_akhir"] != b0:
            _tp, lz2, d2 = _frame(targets, times, sh["bidikan_akhir"], ang, lens, pitch)
            if kind == "zoom":   # zoom lensa: kamera diam, lensanya yang mendekat
                _LENSA[0] = lens * lerp(1.0, d / max(d2, 1e-3), u) if lens1 is None else _LENSA[0]
                lz = lerp(lz, lz2, u)
            else:
                lz, d = lerp(lz, lz2, u), lerp(d, d2, u)
        elif kind == "zoom" and lens1 is None:
            _LENSA[0] = lens * lerp(1.0, 1.8, u)
        elif kind in ("dorong", "ikuti", "genggam"):
            d *= lerp(1.07, 0.93, u)   # dorongan halus supaya gambar tidak pernah benar-benar diam
        elif kind in ("naik", "turun"):
            d *= lerp(0.95, 1.06, u) if kind == "naik" else lerp(1.06, 0.95, u)   # naik sambil sedikit mundur
        if kind == "vertigo":   # dolly zoom: kamera maju, lensa melebar, target tetap sebesar itu; latar "melar"
            k = lerp(1.7, 0.75, u)
            d *= k
            _LENSA[0] = max(12.0, lens * k)
        if jl:
            d *= _kam_halus([q[3] for q in jl], [q[0] for q in jl], ul)
        offset = Vector((d * math.sin(ang) * math.cos(pitch), -d * math.cos(ang) * math.cos(pitch), d * math.sin(pitch)))
        look = Vector((tp.x, tp.y, lz))
        cam = look + offset
        if kind == "lintas":   # kamera bergeser menyamping melewati target (paralaks latar depan & belakang)
            kanan = Vector((math.cos(ang), math.sin(ang), 0.0))
            geser = lerp(-0.55, 0.55, ul) * d
            cam = cam + kanan * geser
            look = look + kanan * (0.35 * geser)
        if kind == "atas":     # tegak lurus dari atas: arah "atas layar" berputar pelan mengikuti sudut
            cam = look + Vector((0.02 * math.sin(ang), -0.02 * math.cos(ang), d))
        return cam, look, offset
    # gaya lama: jarak/tinggi dalam meter
    tp = sum((x.pos(tt) for x in targets), Vector((0, 0))) / len(targets)
    th = sum(x.s for x in targets) / len(targets)
    look = Vector((tp.x, tp.y, float(sh.get("lihat_tinggi", 0.9 * th))))
    d = lerp(float(sh.get("jarak", 4)), float(sh.get("jarak_akhir", sh.get("jarak", 4))), u)
    hgt = lerp(float(sh.get("tinggi", 1.2)), float(sh.get("tinggi_akhir", sh.get("tinggi", 1.2))), u)
    if len(targets) > 1:
        right = Vector((math.cos(ang), math.sin(ang)))
        xs = [(x.pos(tt) - tp).dot(right) for x in targets]
        d = max(d, ((max(xs) - min(xs)) + 0.9 * th) / 2 / math.tan(math.atan(SENSOR_W / 2 / lens)) * 1.2)
    cam = Vector((look.x + d * math.sin(ang), look.y - d * math.cos(ang), hgt))
    return cam, look, cam - look


def _blocked(sh, targets, others, off):
    """Berapa kali pandangan kamera terhalang tokoh/benda lain (dicek di awal, tengah, akhir shot)."""
    t0 = float(sh.get("mulai", 0))
    t1 = float(sh.get("selesai", t0 + 5))
    n = 0
    for k in (0.04, 0.2, 0.36, 0.52, 0.68, 0.84, 0.97):
        t = lerp(t0, t1, k)
        cam, look, _o = _shot_cam(sh, t, targets, off)
        seg = look.xy - cam.xy
        for o in others:
            if o.z(t) > 2.5:
                continue
            p = o.pos(t)
            if isinstance(o, Thing) and getattr(o, "fp", None):
                if getattr(o, "flat", False):
                    continue   # alas datar (rel, jalan) tidak menghalangi pandangan
                pts_, rr = [p + q for q in o.fp], o.fr   # bentuk benda sebenarnya, bukan lingkaran raksasa
            else:
                pts_, rr = [p], o.w / 2
            top = o.z(t) + o.h
            for c in pts_:
                near = (c - cam.xy).length < rr + 0.85 and cam.z < top + 0.4
                u = max(0.0, min(1.0, (c - cam.xy).dot(seg) / max(seg.length_squared, 1e-6)))
                sight = cam.z + (look.z - cam.z) * u   # tinggi garis pandang di atas benda itu
                if near or (_dist_seg(c, cam.xy, look.xy) < rr + 0.22 and top > sight - 0.25):
                    n += 1
                    break
    return n


CUTS = set()   # frame pertama tiap shot baru (perpindahan kamera seketika)


def camera_track(shots, actors, fps, nframes):
    """Hitung posisi, arah pandang, lensa & fokus kamera untuk setiap frame."""
    dt = 1.0 / fps
    principals = [a for a in actors.values() if not a.id.startswith("fig")]
    things = [x for k, x in THINGS.items() if k.startswith("_p") and x.h < 12]
    shots = sorted(shots or [{"jenis": "dorong", "bidikan": "full", "target": []}], key=lambda s: float(s.get("mulai", 0)))
    shots = [dict(sh) for sh in shots]
    crowd = [a for a in actors.values() if a.id.startswith("fig")]
    ACTORS_CAM.clear()
    ACTORS_CAM.update(actors)
    for sh in shots:
        if sh.get("jenis") == "orbit" and float(sh.get("sudut_akhir", sh.get("sudut", 0))) == float(sh.get("sudut", 0)):
            sh["sudut_akhir"] = float(sh.get("sudut", 0)) + 150.0   # orbit tanpa sudut akhir: mengitari jauh

    def _names(sh):
        names = sh.get("target")
        return [names] if isinstance(names, str) else list(names or [])

    if crowd and not any("figuran" in _names(sh) for sh in shots):
        # naskah menyebut orang banyak -> minimal SATU shot wajib memperlihatkan seluruh kerumunan
        wide = next((sh for sh in shots if sh.get("bidikan") == "lebar"), shots[0])
        wide["target"] = _names(wide) + ["figuran"]
        wide["bidikan"] = wide["bidikan_akhir"] = "lebar"
        if wide.get("ketinggian") in (None, "normal", "rendah"):
            wide["ketinggian"] = "tinggi"
        info(f"kamera: tidak ada shot yang membidik kerumunan — shot mulai {float(wide.get('mulai', 0)):.1f} dtk "
             "dijadikan shot lebar yang memuat seluruh figuran")
    plan = []
    for sh in shots:
        names = _names(sh)
        targets = [x for x in (actors.get(n) or THINGS.get(n) for n in names) if x is not None]
        if "figuran" in names:   # "figuran" = seluruh kerumunan ikut dibingkai
            targets += crowd
        # topi bertepi lebar (caping) menutupi wajah kalau kamera dari atas: kamera diturunkan ke setinggi mata
        if (sh.get("bidikan") in ("closeup", "medium", "full") and sh.get("ketinggian") in ("tinggi", "burung")
                and any(isinstance(x, Actor) and x.rig.get("brim") for x in targets)):
            sh["ketinggian"] = "normal"
        if not targets:
            targets = principals or [x for k, x in THINGS.items() if not k.startswith("_p")][:1]
        others = [o for o in list(actors.values()) + things if all(o is not x for x in targets)]
        best, best_n = 0.0, None
        if sh.get("jenis") in KAMERA_TOKOH + ("jalur", "atas"):
            best_n = 0   # posisinya ditentukan tokoh / jalurnya sendiri: tidak digeser mencari sudut lain
        elif "figuran" in names and len(crowd) >= 6 and sh.get("bidikan") == "lebar":
            # layar tegak & sempit: kerumunan yang melebar membuat semua orang kecil. Coba beberapa sudut dan pakai yang
            # paling dekat (kamera memandang sepanjang kerumunan sehingga orang mengisi layar dari bawah ke atas).
            if sh.get("ketinggian") != "burung":
                sh["_pitch"] = 34   # cukup tinggi supaya kerumunan mengisi layar, cukup rendah supaya badan tetap terlihat
            tm = lerp(float(sh.get("mulai", 0)), float(sh.get("selesai", float(sh.get("mulai", 0)) + 5)), 0.5)
            for off in (0, 25, -25, 45, -45, 65, -65, 90, -90):
                cam, look, _o = _shot_cam(sh, tm, targets, off)
                score = _blocked(sh, targets, others, off) * 50 + (cam - look).length * (1.0 if off == 0 else 1.1)
                if best_n is None or score < best_n:
                    best, best_n = off, score
        else:
            for off in (0, 14, -14, 28, -28, 45, -45, 65, -65, 90, -90, 125, -125, 180):   # geser sudut kalau terhalang
                n = _blocked(sh, targets, others, off) if targets else 0
                if best_n is None or n < best_n:
                    best, best_n = off, n
                if n == 0:
                    break
        plan.append((sh, targets, best))
    # ledakan mengguncang kamera sesaat (makin besar ledakannya makin kuat), lalu reda
    blasts = [(float(e.get("mulai") or 0.0), min(0.05, 0.02 * float(e.get("skala") or 1.0)))
              for e in SPEC.get("efek") or [] if isinstance(e, dict) and e.get("jenis") == "ledakan"]
    track, smooth_off, cur = [], None, None
    ROLL.clear()
    SHOT_FRAME.clear()
    smooth_cam = None
    for f in range(1, nframes + 1):
        t = (f - 1) * dt
        item = plan[0]
        for it in plan:
            if float(it[0].get("mulai", 0)) <= t:
                item = it
        sh, targets, off = item
        if sh is not cur:
            if cur is not None:
                CUTS.add(f)     # frame pertama shot baru: kamera melompat ke sini (bukan bergerak)
            cur, smooth_look, smooth_cam = sh, None, None
        cam, look, offset = _shot_cam(sh, t, targets, off)
        lens_f, roll_f = _LENSA[0], _MIRING[0]
        if sh.get("jenis", "ikuti") in ("ikuti", "genggam") and offset is not None:   # ikuti: kamera menyusul dengan lembut
            smooth_look = look if smooth_look is None else smooth_look.lerp(look, min(1.0, 11 * dt))
            look, cam = smooth_look, smooth_look + offset
        elif sh.get("jenis") in KAMERA_TOKOH:   # kamera menempel tokoh: menyusul lembut (tidak ikut tersentak)
            smooth_look = look if smooth_look is None else smooth_look.lerp(look, min(1.0, 6 * dt))
            smooth_cam = cam if smooth_cam is None else smooth_cam.lerp(cam, min(1.0, 9 * dt))
            look, cam = smooth_look, smooth_cam.copy()
        cam.z = max(cam.z, 0.12)
        shake = float(sh.get("goyang", 1.0))
        cam = cam + Vector((0.008 * math.sin(0.9 * t + 0.4) + 0.003 * math.sin(2.3 * t), 0.0,
                            0.006 * math.sin(1.1 * t + 1.1) + 0.002 * math.sin(2.9 * t))) * shake
        dist = (cam - look).length
        if sh.get("jenis") in ("genggam", "kejar", "pov"):   # kamera dipanggul: goyangan tangan yang terasa
            gy = {"genggam": 1.0, "kejar": 0.7, "pov": 0.45}[sh["jenis"]]
            cam = cam + Vector((_noise(t, 1.3, 0.9), 0.4 * _noise(t, 4.1, 0.7), _noise(t, 2.6, 1.1))) * 0.035 * gy
            look = look + Vector((_noise(t, 5.2, 1.3), 0.0, _noise(t, 6.7, 1.5))) * (0.011 * dist * gy)
        for ts, amp in blasts:
            if 0.0 <= t - ts < 1.0:
                k = amp * math.exp(-(t - ts) / 0.2) * dist
                look = look + Vector((k * math.sin(61.0 * t), 0.0, k * math.sin(83.0 * t + 1.0)))
                cam = cam + Vector((0.5 * k * math.sin(47.0 * t + 2.0), 0.0, 0.5 * k * math.sin(71.0 * t)))
        cam.z = max(cam.z, 0.12)
        track.append((cam, look, lens_f, float(sh.get("blur", 0.5))))
        ROLL.append(roll_f)
        SHOT_FRAME.append(sh)
    return track, plan


# ------------------------------------------------------------------ pemeriksaan adegan (laporan.json)
def audit(actors, plan, fps, nframes):
    """Periksa susunan adegan SEBELUM dirender: apakah yang disebut naskah benar-benar tampak di layar.

    Tiap shot dicek di 3 waktu: tokoh di dalam layar? wajahnya terlihat (tidak membelakangi kamera, tidak tertutup
    topi/benda)? seberapa besar tokoh di layar? berapa figuran yang terlihat? Hasilnya ditulis ke laporan.json dan
    dipakai sutradara (agents/director3d.py) untuk memperbaiki rencana.
    """
    from bpy_extras.object_utils import world_to_camera_view
    sc = bpy.context.scene
    cam = sc.camera
    principals = [a for a in actors.values() if not a.id.startswith("fig")]
    crowd = [a for a in actors.values() if a.id.startswith("fig")]
    dur = nframes / fps
    seen = {a.id: 0.0 for a in principals}
    crowd_best, shots = 0, []

    def ndc(p):
        v = world_to_camera_view(sc, cam, p)
        return v.x, v.y, v.z

    def inside(p, m=0.015):
        x, y, z = ndc(p)
        return z > 0 and m < x < 1 - m and m < y < 1 - m

    for i, (sh, targets, _off) in enumerate(plan):
        t0 = float(sh.get("mulai", 0))
        t1 = min(float(sh.get("selesai", dur)), dur)
        if i + 1 < len(plan):
            t1 = min(t1, float(plan[i + 1][0].get("mulai", t1)))
        if t1 - t0 < 0.05:
            continue
        names = sh.get("target")
        names = [names] if isinstance(names, str) else list(names or [])
        rec = {"shot": i + 1, "mulai": round(t0, 2), "selesai": round(t1, 2), "bidikan": sh.get("bidikan"),
               "ketinggian": sh.get("ketinggian"), "target": names, "tokoh": {}, "figuran_di_layar": 0}
        acc = {a.id: [0, 0, 0.0] for a in principals}   # di layar, wajah terlihat, tinggi di layar
        samples = [lerp(t0, t1, k) for k in (0.12, 0.32, 0.52, 0.72, 0.92)]
        fig_n = 0
        for t in samples:
            sc.frame_set(min(nframes, max(1, int(round(t * fps)) + 1)))
            dg = bpy.context.evaluated_depsgraph_get()
            cpos = cam.matrix_world.translation.copy()
            for a in principals:
                r = a.rig
                top = r["head"].matrix_world @ r["top"]
                face = r["head"].matrix_world @ r["face"]
                feet = r["root"].matrix_world.translation
                if inside(top) and inside(face):
                    acc[a.id][0] += 1
                    # kamera sejajar melihat dari atas: tinggi tokoh di layar memendek; bidikannya dinilai seperti kamera biasa
                    acc[a.id][2] += abs(ndc(top)[1] - ndc(feet)[1]) / (math.cos(ISO_ELEV) if cam.data.type == "ORTHO" else 1.0)
                    if cam.data.type == "ORTHO":   # kamera sejajar (gaya isometrik): sinar pandang sejajar arah kamera
                        zc = cam.matrix_world.to_quaternion() @ Vector((0.0, 0.0, -1.0))
                        cpos = face - zc * max((face - cam.matrix_world.translation).dot(zc), 1.0)
                    d = face - cpos
                    ok, loc, _n, _i, _ob, _m = sc.ray_cast(dg, cpos, d.normalized(), distance=d.length + 0.02)
                    if cam.data.type == "ORTHO":   # dari atas, rambut/topi wajar menutupi sebagian wajah: tidak dinilai
                        ok = False
                    if not ok or (loc - face).length < max(0.3 * r["R"], 0.05) * a.s:
                        acc[a.id][1] += 1
            fig_n = max(fig_n, sum(1 for a in crowd if inside(a.rig["head"].matrix_world @ a.rig["top"], 0.0)))
        for a in principals:
            n_in, n_face, hsum = acc[a.id]
            if n_in:
                rec["tokoh"][a.id] = {"di_layar": round(n_in / len(samples), 2), "wajah": round(n_face / len(samples), 2),
                                      "tinggi_layar": round(hsum / n_in, 2)}
                seen[a.id] = max(seen[a.id], n_in / len(samples))
        rec["figuran_di_layar"] = fig_n
        if LATAR_V2 and not SPACE and not STUDIO:   # seberapa penuh gambarnya (bukan tanah/langit kosong)
            isi_ = []
            for t in samples[1::2]:
                sc.frame_set(min(nframes, max(1, int(round(t * fps)) + 1)))
                isi_.append(_isi_layar(sc, cam, bpy.context.evaluated_depsgraph_get()))
            rec["isi"] = round(sum(isi_) / max(len(isi_), 1), 2)
        crowd_best = max(crowd_best, fig_n)
        shots.append(rec)
        tgt_actors = [x for x in targets if isinstance(x, Actor) and not x.id.startswith("fig")]
        if sh.get("jenis") == "pov" and tgt_actors and targets and targets[0] is tgt_actors[0]:
            tgt_actors = tgt_actors[1:]   # sudut pandang tokoh: target pertama adalah mata kamera, memang tidak terlihat
        elif sh.get("jenis") == "bahu" and tgt_actors and len(targets) >= 2:
            tgt_actors = tgt_actors[1:]   # dari balik bahu: tokoh pertama memang hanya tampak bahu & kepalanya di tepi
        label = f"shot {i + 1} ({t0:.1f}-{t1:.1f} dtk, {sh.get('bidikan') or 'full'})"
        if rec.get("isi") is not None and rec["isi"] < 0.3 and sh.get("bidikan") != "detail":
            problem(f"{label}: hanya {int(rec['isi'] * 100)}% gambar berisi benda, sisanya tanah atau langit kosong — "
                    "tambahkan benda yang memang ada di tempat seperti ini di sekitar dan di belakang target "
                    "(`properti`, `latar_belakang`, `tabur`), atau bidik lebih dekat")
        for a in tgt_actors:
            st = rec["tokoh"].get(a.id)
            if not st or st["di_layar"] < 0.5:
                problem(f"{label}: tokoh target '{a.id}' tidak utuh di layar (terpotong / di luar bingkai)", True)
        main_ = tgt_actors[0] if tgt_actors else None
        st = rec["tokoh"].get(main_.id) if main_ else None
        if st and sh.get("bidikan") in ("closeup", "medium", "full") and sh.get("jenis") != "atas":
            for a2 in tgt_actors[:2]:
                s2 = rec["tokoh"].get(a2.id)
                if s2 and s2["wajah"] < 0.45:
                    problem(f"{label}: wajah '{a2.id}' hampir tidak terlihat ({int(s2['wajah'] * 100)}% waktu shot): "
                            "membelakangi kamera, atau tertutup topi/benda yang dipegang/tokoh lain — ubah `hadap`, "
                            "sudut kamera, atau posisi")
            if st["tinggi_layar"] < 0.2 and sh.get("bidikan") in ("medium", "full"):
                problem(f"{label}: tokoh hanya {int(st['tinggi_layar'] * 100)}% tinggi layar padahal bidikan "
                        f"{sh.get('bidikan')} — target terlalu berjauhan; rapatkan posisi tokoh (jarak 0.9-1.2 m, "
                        "berselang depan-belakang) atau bidik 1-2 tokoh saja")
    for a in principals:
        if seen[a.id] == 0:
            problem(f"tokoh '{a.id}' tidak pernah terlihat di layar sepanjang adegan — masukkan ke `target` salah satu shot", True)
    if crowd and crowd_best < 0.7 * len(crowd):
        problem(f"kerumunan {len(crowd)} figuran tidak pernah terlihat utuh (paling banyak {crowd_best} orang di layar) — "
                "beri satu shot `lebar` + `tinggi` dengan target \"figuran\"", True)
    # benda bergerak menabrak tokoh / tokoh berdiri menembus benda padat
    movers = [x for x in {id(x): x for x in THINGS.values()}.values()
              if any(k.get("jenis") == "gerak" for k in x.acts) and not getattr(x, "flat", False) and hasattr(x, "fp")]
    for a in principals:
        hit = None
        for k in range(13):
            t = dur * k / 12
            p = a.pos(t)
            hit = next((x for x in movers if x.z(t) < 1.2 and any((p - (x.pos(t) + o)).length < x.fr * 0.8 + 0.12
                                                                 for o in x.fp)), None)
            if hit:
                problem(f"benda bergerak '{hit.name}' menabrak/menembus tokoh '{a.id}' sekitar detik {t:.1f} — geser tokoh "
                        "atau lintasan benda", True)
                break
        p = a.pos(0.0)
        for name, pts, rr in SOLID:
            if any((p - c).length < rr * 0.7 for c in pts):
                problem(f"tokoh '{a.id}' berdiri menembus benda '{name}' — geser sedikit kecuali memang menaiki benda itu")
                break
    for i, a in enumerate(principals):
        for b in principals[i + 1:]:
            if any((a.pos(t) - b.pos(t)).length < 0.5 for t in (0.0, dur * 0.5, dur * 0.98)):
                problem(f"tokoh '{a.id}' dan '{b.id}' saling menimpa (jarak < 0.5 m)", True)
    # benda raksasa (bukit, tebing, gedung) yang ditaruh terlalu dekat "menelan" panggung: tokoh berdiri di dalamnya
    # dan kamera hanya melihat dindingnya
    try:
        owner = {}
        bigs = [x for x in {id(x): x for x in THINGS.values()}.values()
                if x.r >= 6.0 and not getattr(x, "flat", False) and not x.acts]
        for th in bigs:
            for o in [th.ob] + list(th.ob.children_recursive):
                owner[o.name] = th
        told = set()
        if bigs:
            sc.frame_set(1)
            dg = bpy.context.evaluated_depsgraph_get()
        for a in principals if bigs else ():
            if max((rec["tokoh"].get(a.id, {}).get("wajah", 0.0) for rec in shots), default=0.0) >= 0.2:
                continue   # wajahnya terlihat: bukan tertelan (mis. berdiri di bawah atap stasiun)
            p = a.pos(0.0)
            ok, loc, _n, _i, ob, _m = sc.ray_cast(dg, Vector((p.x, p.y, 300.0)), Vector((0.0, 0.0, -1.0)), distance=299.0)
            th = owner.get(ob.name) if ok and ob is not None else None
            if th is None or loc.z < a.h + 0.4 or th.name in told:
                continue
            ys = [(o.matrix_world @ Vector(c)).y for o in [th.ob] + list(th.ob.children_recursive) if o.type == "MESH"
                  for c in o.bound_box]
            shift = max(2.0, 6.0 - min(ys)) if ys else th.r
            told.add(th.name)
            problem(f"benda besar '{th.name}' menelan panggung: tokoh '{a.id}' berada di dalamnya sehingga tidak terlihat — "
                    f"pindahkan benda itu {shift:.0f} m ke belakang (y = {th.base.y + shift:.0f}) atau perkecil `skala`-nya", True)
    except Exception as e:   # noqa: BLE001 - pemeriksaan tambahan tidak boleh menggagalkan laporan
        warn(f"pemeriksaan benda besar dilewati: {e!r}")
    REPORT["shot"] = shots
    REPORT["jumlah_figuran"] = len(crowd)
    REPORT["figuran_terlihat_maks"] = crowd_best
    sc.frame_set(1)
    return REPORT


def build_camera(track):
    cd = bpy.data.cameras.new("Kamera")
    cd.sensor_fit = "AUTO"
    cd.clip_start, cd.clip_end = 0.05, 600
    cam = bpy.data.objects.new("Kamera", cd)
    COLL.objects.link(cam)
    bpy.context.scene.camera = cam
    cam.rotation_mode = "QUATERNION"
    cd.dof.use_dof = True
    if KOREO:   # video produk: kamera & datanya masing-masing ber-Action sendiri (sejak Blender 4.4 keduanya berbagi
        for idb, tag in ((cam, "ob"), (cd, "data")):   # satu Action dan _fcurves(cd) hanya melihat kurva objeknya, jadi
            try:                                        # lensa/fokus tidak ikut ditahan di potongan bidikan: gambar
                idb.animation_data_create()             # terakhir bidikan lama buram oleh zoom ke bidikan baru)
                idb.animation_data.action = bpy.data.actions.new(f"kamera_{tag}")
            except Exception as ex:   # noqa: BLE001
                warn(f"kamera: Action tersendiri gagal dibuat: {ex!r}")
    iso = bool(GY and GY.get("iso")) and len(ISO_SKALA) == len(track)
    if iso:   # gaya isometrik: kamera sejajar, semuanya tajam
        cd.type = "ORTHO"
        cd.clip_start, cd.clip_end = 0.5, 2000
        cd.dof.use_dof = False
    # gaya sinematik: latar lebih kabur (lensa terbuka lebar); tidak dipakai kalau ada gambar milik pengguna
    fokus = float(GY.get("fokus") or 0.0) if (GY and not PAPAN and not ASET) else 0.0
    prev_q = None
    for f, (pos, look, lens, blur) in enumerate(track, start=1):
        q = (look - pos).to_track_quat("-Z", "Y")
        if len(ROLL) == len(track) and ROLL[f - 1]:   # kamera dimiringkan (dutch angle)
            q = q @ Quaternion((0.0, 0.0, 1.0), ROLL[f - 1])
        if prev_q is not None and q.dot(prev_q) < 0:
            q.negate()
        prev_q = q
        cam.location = pos
        cam.rotation_quaternion = q
        cd.lens = lens
        cd.dof.focus_distance = (look - pos).length
        cd.dof.aperture_fstop = 64.0 if blur <= 0 else max(1.2, 8.0 - 6.6 * min(blur, 1.0))
        if fokus:
            cd.dof.aperture_fstop = 4.0 if blur <= 0 else max(1.0, cd.dof.aperture_fstop * fokus)
        if KOREO:   # video produk: fokus 0 = semuanya tajam, 1 = latar sangat kabur
            cd.dof.aperture_fstop = 64.0 if blur <= 0 else lerp(20.0, 2.8, min(blur, 1.0))
        if ASET and cd.dof.focus_distance < 0.9:   # bidikan sangat dekat ke aset kecil pengguna: seluruh bendanya tajam
            cd.dof.aperture_fstop = max(cd.dof.aperture_fstop, 16.0)
        if iso:
            cd.ortho_scale = ISO_SKALA[f - 1]
            cd.keyframe_insert("ortho_scale", frame=f)
        cam.keyframe_insert("location", frame=f)
        cam.keyframe_insert("rotation_quaternion", frame=f)
        cd.keyframe_insert("lens", frame=f)
        cd.keyframe_insert("dof.focus_distance", frame=f)
        cd.keyframe_insert("dof.aperture_fstop", frame=f)
    # perpindahan shot = lompatan seketika: frame terakhir shot lama menahan nilainya sampai frame potong, supaya
    # blur gerak (yang menghitung posisi di antara dua frame) tidak mengira kamera melesat ke posisi baru
    for idb in (cam, cd):
        for fc in _fcurves(idb):
            for kp in fc.keyframe_points:
                if int(round(kp.co.x)) + 1 in CUTS:
                    kp.interpolation = "CONSTANT"


def _fcurves(idblock):
    """Semua kurva animasi sebuah data (tahan terhadap perubahan susunan Action antarversi Blender)."""
    ad = getattr(idblock, "animation_data", None)
    act = ad.action if ad else None
    if act is None:
        return []
    try:
        fcs = list(act.fcurves)
        if fcs:
            return fcs
    except (AttributeError, RuntimeError):
        pass
    out = []
    for layer in getattr(act, "layers", []):
        for strip in layer.strips:
            for bag in getattr(strip, "channelbags", []):
                out += list(bag.fcurves)
    return out


# ------------------------------------------------------------------ dunia hidup: cuaca, efek udara, latar bawaan baru
# Semua di bagian ini MENAMBAH kehidupan ke adegan (tidak mengubah susunan tokoh/benda/kamera):
#   lokasi.cuaca   : cerah | berangin | hujan | badai | salju  -> cahaya, awan, hujan/salju/daun terbang, goyangan pohon
#   efek[]         : asap, uap, api, ledakan, debu, percikan, burung (lihat build_effects)
#   properti baru  : gunung, pinus, kelapa, ilalang, gedung, sungai, jalan, jalan_aspal
# cuaca -> seberapa mendung (0..1), kecepatan angin (m/dtk, bertiup ke arah +X), goyangan tumbuhan (derajat)
CUACA = {
    "cerah": dict(mendung=0.0, angin=1.0, goyang=0.7),
    "berangin": dict(mendung=0.15, angin=7.0, goyang=3.2),
    "hujan": dict(mendung=0.8, angin=2.0, goyang=1.4),
    "badai": dict(mendung=1.0, angin=10.0, goyang=4.5),
    "salju": dict(mendung=0.65, angin=1.2, goyang=0.8),
}
FAR = ("bukit", "gunung")   # latar sangat jauh: tidak ikut hitungan tapak/tabrakan
SWAYING = {"pohon": 1.0, "pinus": 0.8, "kelapa": 1.5, "semak": 0.6, "ilalang": 2.4, "pohon_mati": 0.25}
SWAY = []                   # (objek tumbuhan, kelenturan): digoyang angin oleh animate_sway


def mix_hex(a, b, k):
    """Campur dua warna heksa "#rrggbb" (k = 0 -> a, 1 -> b)."""
    pa = [int(a.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]
    pb = [int(b.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]
    return "#" + "".join(f"{int(round(x + (y - x) * max(0.0, min(1.0, k)))):02x}" for x, y in zip(pa, pb))


def weather_light(cuaca, waktu):
    """Sesuaikan cahaya & awan dengan cuaca: hujan/badai/salju = langit tertutup awan, matahari redup."""
    w = CUACA.get(cuaca) or CUACA["cerah"]
    k = w["mendung"]
    L["angin"], L["goyang"] = w["angin"], w["goyang"]
    L["basah"] = cuaca in ("hujan", "badai")
    a = AWAN.get(waktu, AWAN["siang"])
    L["awan"] = a
    if k <= 0:
        return 0.0
    if waktu == "malam":       # malam tetap malam: hanya lebih gelap dan lebih berawan
        L["energy"] *= 1 - 0.35 * k
        L["awan"] = (lerp(a[0], 0.4, k), lerp(a[1], 0.62, k), mix_hex(a[2], "#262c48", k), lerp(a[3], 0.85, k))
        return k
    M = WAKTU["mendung"]
    for key in ("sun", "top", "mid", "horizon", "ambient", "lit", "midt", "shadow", "line"):
        L[key] = mix_hex(L[key], M[key], k)
    dark = 0.78 if cuaca == "badai" else 1.0
    L["energy"] = lerp(L["energy"], M["energy"], k) * dark
    L["amb"] = lerp(L["amb"], M["amb"], k) * dark
    L["sky"] = lerp(L["sky"], M["sky"], k) * (0.8 if cuaca == "badai" else 1.0)
    if k > 0.5:
        L["glow"] = None
    m = AWAN["mendung"]
    L["awan"] = (lerp(a[0], m[0], k), lerp(a[1], m[1], k),
                 mix_hex(mix_hex(a[2], m[2], k), "#6b7078", 0.5 if cuaca == "badai" else 0.0), lerp(a[3], m[3], k))
    return k


def _bake(idb, path, rows, first=1):
    """Isi kurva animasi `path` untuk frame first, first+1, ... sekaligus (jauh lebih cepat daripada keyframe_insert
    per frame). rows = [nilai, ...] atau [(x, y, z), ...] satu baris per frame; antarframe lurus (LINEAR)."""
    n = len(rows)
    if not n:
        return
    idb.keyframe_insert(path, frame=first)
    for fc in _fcurves(idb):
        if fc.data_path != path:
            continue
        i = fc.array_index
        kp = fc.keyframe_points
        if len(kp) < n:
            kp.add(n - len(kp))
        co = [0.0] * (2 * n)
        for k, v in enumerate(rows):
            co[2 * k] = first + k
            co[2 * k + 1] = v[i] if isinstance(v, (tuple, list)) else v
        kp.foreach_set("co", co)
        try:
            kp.foreach_set("interpolation", [1] * n)   # 1 = LINEAR
        except (TypeError, RuntimeError):
            for p in kp:
                p.interpolation = "LINEAR"
        fc.update()


def animate_sway(fps, nframes):
    """Pohon, semak dan ilalang bawaan bergoyang ditiup angin (pelan saat cerah, kencang saat berangin/badai)."""
    amp0 = math.radians(L.get("goyang", 0.7))
    for ob, k in SWAY:
        try:
            rz, x, y = ob.rotation_euler.z, ob.location.x, ob.location.y
        except ReferenceError:   # benda sebaran yang tidak mendapat tempat sudah dihapus
            continue
        seed = (x * 1.7 + y * 0.9) % 6.283
        rows = []
        for f in range(nframes + 1):
            t = f / fps
            gust = 0.62 + 0.38 * math.sin(0.55 * t - 0.12 * x + 0.5)   # hembusan merambat searah angin
            a = amp0 * k * gust
            rows.append((a * 0.45 * _noise(t, seed + 2.0, 0.4), a * (0.4 + 0.8 * _noise(t, seed, 0.33)), rz))
        _bake(ob, "rotation_euler", rows)


# ---- latar bawaan baru
def p_gunung(nm, rng, sc, col, it):
    """Gunung tinggi di kejauhan: lereng hijau, bagian atas berbatu dengan punggungan; bersalju di lokasi salju atau
    kalau sangat tinggi (skala >= 1.35)."""
    from mathutils import noise
    lok = SPEC.get("lokasi") or {}
    waktu, tanah = lok.get("waktu"), lok.get("tanah")
    rock = col or {"senja": "#6f5d68", "malam": "#151b36", "mendung": "#5d656e"}.get(waktu, "#66706c")
    low = {"senja": "#77685a", "malam": "#1b2344", "mendung": "#66735f"}.get(waktu, "#64835a")
    snow = {"senja": "#f3d9cf", "malam": "#56618f", "mendung": "#d9dde2"}.get(waktu, "#f4f6fa")
    if tanah == "salju":
        low = mix_hex(snow, rock, 0.25)
    elif tanah in ("pasir", "retak"):
        low = mix_hex(low, "#b89a6a", 0.6)
    W, H = 62.0 * sc, rng.uniform(34.0, 46.0) * sc
    seed = Vector((rng.uniform(0, 90), rng.uniform(0, 90), 0))
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=46, y_segments=46, size=1.0)
    for v in bm.verts:
        r = math.hypot(v.co.x, v.co.y)
        q = Vector((v.co.x, v.co.y, 0.0))
        ridge = noise.noise(q * 2.6 + seed) + 0.5 * noise.noise(q * 6.5 + seed)
        v.co.z = max(0.0, 1.0 - r) ** 1.25 * (1.0 + 0.32 * ridge) if r < 1.0 else -0.03
    bmesh.ops.scale(bm, vec=(W, W, H), verts=bm.verts)
    ob = make(nm, bm, pbr(rock, "batu"))
    me = ob.data
    me.materials.append(pbr(low, "tanah"))
    snowy = tanah == "salju" or lok.get("cuaca") == "salju" or sc >= 1.35
    if snowy:
        me.materials.append(pbr(snow, "salju"))
    for p in me.polygons:
        z = p.center.z / H + 0.07 * noise.noise(Vector((p.center.x * 0.09, p.center.y * 0.09, 5.0)))
        p.material_index = 2 if (snowy and z > 0.6) else 0 if z > 0.38 else 1
    return ob


def p_pinus(nm, rng, sc, col, it):
    """Pohon pinus/cemara: batang lurus dengan tajuk kerucut bertingkat."""
    wood, items = pbr("#5a4333", "kayu"), []
    h = rng.uniform(4.2, 5.6) * sc
    items.append((_tube([(0, 0, -0.1), (0, 0, h * 0.5), (0, 0, h * 0.96)], [0.16 * sc, 0.1 * sc, 0.03 * sc], 10),
                  wood, True, 0))
    leaf = col or rng.choice(["#2f5d3a", "#2a5334", "#356640"])
    tones = [pbr(leaf, "daun"), pbr(shade_hex(leaf, 0.8), "daun")]
    n = rng.randint(5, 6)
    for i in range(n):
        u = i / (n - 1)
        z0 = h * (0.22 + 0.6 * u)
        r = (1.3 - 1.0 * u) * sc * rng.uniform(0.9, 1.1)
        d = (1.55 - 0.5 * u) * sc
        cone = bm_cone(r, 0.03 * sc, d, 14)
        for v in cone.verts:      # tepi bawah tiap tingkat bergerigi tak rata seperti ranting
            if v.co.z < 0:
                k = rng.uniform(0.8, 1.12)
                v.co.x, v.co.y, v.co.z = v.co.x * k, v.co.y * k, v.co.z + rng.uniform(-0.12, 0.1) * sc
        items.append((move(cone, z=z0 + d / 2), tones[i % 2], False, 0))
    return make_merged(nm, items)


def p_kelapa(nm, rng, sc, col, it):
    """Pohon kelapa/palem: batang ramping melengkung, mahkota pelepah yang menjuntai, beberapa buah."""
    wood, items = pbr("#7a6a58", "kayu"), []
    h = rng.uniform(5.5, 7.5) * sc
    bend = rng.uniform(0.5, 1.3) * sc * rng.choice((-1, 1))
    pts = [(0, 0, -0.1), (bend * 0.15, 0, h * 0.35), (bend * 0.55, 0, h * 0.7), (bend, 0, h)]
    items.append((_tube(pts, [0.2 * sc, 0.15 * sc, 0.13 * sc, 0.11 * sc], 10), wood, True, 0))
    top = Vector((bend, 0, h))
    leaf = col or rng.choice(["#4b8a3a", "#3f7d33", "#568f3e"])
    tones = [pbr(leaf, "daun"), pbr(shade_hex(leaf, 0.78), "daun")]
    bms = [bmesh.new(), bmesh.new()]
    nfr = rng.randint(10, 13)
    for i in range(nfr):
        a = 2 * math.pi * i / nfr + rng.uniform(-0.2, 0.2)
        ln = rng.uniform(2.3, 3.1) * sc
        up = rng.uniform(0.1, 0.95)            # sudut awal pelepah terhadap bidang datar
        bm = bms[i % 2]
        prev = None
        for k in range(9):                      # pelepah = pita berpenampang V yang melengkung ke bawah
            u = k / 8
            rad = math.cos(up) * ln * u
            z = math.sin(up) * ln * u - 0.5 * ln * u * u * (1.25 - 0.5 * up)
            c = top + Vector((math.cos(a) * rad, math.sin(a) * rad, z + 0.1 * sc))
            wdt = 0.4 * sc * math.sin(math.pi * min(1.0, u * 0.94 + 0.06)) ** 0.7 + 0.015
            side = Vector((-math.sin(a), math.cos(a), 0)) * wdt
            drop = Vector((0, 0, -0.5 * wdt))
            row = [bm.verts.new(c - side + drop), bm.verts.new(c), bm.verts.new(c + side + drop)]
            if prev:
                for j in range(2):
                    try:
                        bm.faces.new((prev[j], prev[j + 1], row[j + 1], row[j]))
                    except ValueError:
                        pass
            prev = row
    for bm, mt in zip(bms, tones):
        items.append((bm, mt, False, 0))
    for _ in range(rng.randint(3, 5)):
        a = rng.uniform(0, 6.283)
        items.append((move(bm_sphere(0.13 * sc, seg=10, rings=6), top.x + math.cos(a) * 0.2 * sc,
                           top.y + math.sin(a) * 0.2 * sc, top.z - 0.2 * sc), pbr("#6f5a2e", "kayu"), True, 0))
    return make_merged(nm, items)


def p_ilalang(nm, rng, sc, col, it):
    """Rumpun ilalang/rumput tinggi (0,6-1,2 m): mengisi tepi sungai, padang dan ladang."""
    cols = [col] if col else ["#8a9a4a", "#a8a455", "#6f8f42", "#b9a860"]
    bms = [bmesh.new() for _ in cols]
    for _ in range(int(80 * max(sc, 0.4))):
        bm = rng.choice(bms)
        a, r = rng.uniform(0, 6.283), 0.5 * sc * rng.random() ** 0.6
        h, w = rng.uniform(0.55, 1.15) * sc, rng.uniform(0.012, 0.022)
        la = rng.uniform(0, 6.283)
        lean = Vector((math.cos(la), math.sin(la), 0)) * rng.uniform(0.1, 0.45) * h
        wd = Vector((-math.sin(la), math.cos(la), 0)) * w
        base = Vector((math.cos(a) * r, math.sin(a) * r, 0))
        prev = None
        for k in range(4):
            u = k / 3
            c = base + lean * (u * u) + Vector((0, 0, h * u * (1 - 0.12 * u)))
            ww = wd * (1 - 0.85 * u)
            row = (bm.verts.new(c - ww), bm.verts.new(c + ww))
            if prev:
                try:
                    bm.faces.new((prev[0], prev[1], row[1], row[0]))
                except ValueError:
                    pass
            prev = row
    return make_merged(nm, [(bm, pbr(c, "daun"), False, 0) for bm, c in zip(bms, cols)])


def p_gedung(nm, rng, sc, col, it):
    """Gedung kota bertingkat (3-7 lantai): dinding bercat atau bata, deretan jendela berkusen di tiga sisi, pintu,
    lis antarlantai, atap datar bertepi dengan rumah tangga. Malam/senja: sebagian jendela menyala."""
    k_ = (1.0 if HUMAN else 0.88) * sc
    fl = int(it.get("lantai") or rng.randint(3, 7))
    fh = 3.0 * k_
    ncol = rng.randint(4, 7)
    w, d, h = ncol * 2.1 * k_, rng.uniform(7.0, 10.0) * k_, fl * fh
    wall_hex = col or rng.choice(["#cfc4b0", "#b9ada0", "#a8644e", "#d8d2c4", "#9aa3a8", "#c9b48f", "#8f5b48"])
    brick = wall_hex in ("#a8644e", "#8f5b48")
    wall = pbr(wall_hex, "bata" if brick else "tembok")
    trim = pbr(shade_hex(wall_hex, 0.72), "tembok")
    frame = pbr("#e8e2d4" if brick else shade_hex(wall_hex, 0.55), "cat")
    glass, lamp = pbr("#27343f", "kaca"), flat("#ffd98a")
    lit = {"malam": 0.45, "senja": 0.16}.get((SPEC.get("lokasi") or {}).get("waktu"), 0.0)
    items = [(move(bm_box(w, d, h), z=h / 2), wall, False, 0),
             (move(bm_box(w + 0.3 * k_, d + 0.3 * k_, 0.35 * k_), z=h + 0.1 * k_), trim, False, 0),     # tepi atap
             (move(bm_box(w + 0.12 * k_, d + 0.12 * k_, 0.5 * k_), z=0.25 * k_), trim, False, 0),       # kaki bangunan
             (move(bm_box(2.4 * k_, 2.2 * k_, 1.7 * k_), x=rng.uniform(-0.25, 0.25) * w, y=rng.uniform(-0.1, 0.2) * d,
                   z=h + 1.1 * k_), trim, False, 0)]                                                   # rumah tangga
    ww, wh, t = 1.05 * k_, 1.35 * k_, 0.07 * k_

    def win(cx, cy, cz, along_x):
        pane = lamp if rng.random() < lit else glass
        if along_x:
            s = -1 if cy < 0 else 1
            items.append((move(bm_box(ww + 0.16 * k_, t, wh + 0.16 * k_), cx, cy, cz), frame, False, 0))
            items.append((move(bm_box(ww, t, wh), cx, cy + s * t * 0.4, cz), pane, False, 0))
        else:
            s = -1 if cx < 0 else 1
            items.append((move(bm_box(t, ww + 0.16 * k_, wh + 0.16 * k_), cx, cy, cz), frame, False, 0))
            items.append((move(bm_box(t, ww, wh), cx + s * t * 0.4, cy, cz), pane, False, 0))

    door = ncol // 2
    nd = max(2, int(d / (2.3 * k_)))
    for f in range(fl):
        cz = f * fh + fh * 0.58
        for c in range(ncol):
            if f == 0 and c == door:
                continue
            win(-w / 2 + w * (c + 0.5) / ncol, -d / 2, cz, True)
        for c in range(nd):
            for sx in (-1, 1):
                win(sx * w / 2, -d / 2 + d * (c + 0.5) / nd, cz, False)
    cx = -w / 2 + w * (door + 0.5) / ncol
    dw, dh = 1.3 * k_, 2.25 * k_
    items.append((move(bm_box(dw + 0.2 * k_, 0.1 * k_, dh + 0.12 * k_), cx, -d / 2 - 0.02 * k_, dh / 2 + 0.03), frame, False, 0))
    items.append((move(bm_box(dw, 0.1 * k_, dh), cx, -d / 2 - 0.05 * k_, dh / 2), pbr("#4a3528", "kayu"), False, 0))
    for f in range(1, fl):       # lis antarlantai
        items.append((move(bm_box(w + 0.07 * k_, d + 0.07 * k_, 0.1 * k_), z=f * fh), trim, False, 0))
    return make_merged(nm, items, bevel=0.02)


def p_sungai(nm, rng, sc, col, it):
    """Sungai/kanal lurus sepanjang sumbu X (lebar ±6 m x skala, panjang 90 m): air dengan tepian tanah basah & batu."""
    ln, wd = 90.0, 6.0 * sc
    items = [(move(bm_box(ln, wd, 0.05), z=0.012), pbr(col or "#2f6f8f", "air"), False, 0)]
    bank = pbr("#6b5a45", "tanah")
    for s in (-1, 1):
        items.append((move(bm_box(ln, 0.8, 0.07), y=s * (wd / 2 + 0.3), z=0.015), bank, False, 0))
    stone = pbr("#8a857c", "batu")
    for _ in range(50):
        r = rng.uniform(0.1, 0.3)
        b = _rough(bm_ico(1.0, 2), 0.3, 1.4, rng.uniform(0, 60))
        bmesh.ops.scale(b, vec=(r, r * rng.uniform(0.7, 1.2), r * 0.55), verts=b.verts)
        items.append((move(b, rng.uniform(-ln / 2, ln / 2), rng.choice((-1, 1)) * (wd / 2 + rng.uniform(-0.1, 0.55)),
                           r * 0.2), stone, True, 0))
    return make_merged(nm, items)


def _jalan(nm, rng, sc, aspal):
    ln, wd = 90.0, 5.0 * sc
    items = []
    if aspal:
        items.append((move(bm_box(ln, wd, 0.04), z=0.012), pbr("#3b3d41", "tembok"), False, 0))
        mark = pbr("#e6e2d6", "cat")
        for i in range(int(ln / 4.5)):
            items.append((move(bm_box(2.0, 0.12, 0.01), x=-ln / 2 + 2.25 + i * 4.5, z=0.034), mark, False, 0))
        for s in (-1, 1):
            items.append((move(bm_box(ln, 0.1, 0.01), y=s * (wd / 2 - 0.22), z=0.034), mark, False, 0))
            items.append((move(bm_box(ln, 0.22, 0.12), y=s * (wd / 2 + 0.11), z=0.05), pbr("#9a968e", "batu"), False, 0))
    else:
        items.append((move(bm_box(ln, wd, 0.03), z=0.008), pbr("#8d7350", "tanah"), False, 0))
        rut = pbr("#6b563c", "tanah")
        for s in (-1, 1):
            items.append((move(bm_box(ln, 0.38, 0.01), y=s * wd * 0.2, z=0.022), rut, False, 0))
        stone = pbr("#8a8073", "batu")
        for _ in range(60):
            r = rng.uniform(0.04, 0.1)
            b = bm_ico(1.0, 1)
            bmesh.ops.scale(b, vec=(r, r * rng.uniform(0.7, 1.2), r * 0.5), verts=b.verts)
            items.append((move(b, rng.uniform(-ln / 2, ln / 2), rng.uniform(-wd / 2, wd / 2), r * 0.15 + 0.02), stone, True, 0))
    return make_merged(nm, items)


def p_jalan(nm, rng, sc, col, it):
    """Jalan tanah lurus sepanjang sumbu X (lebar ±5 m x skala, panjang 90 m) dengan dua alur roda dan kerikil."""
    return _jalan(nm, rng, sc, False)


def p_jalan_aspal(nm, rng, sc, col, it):
    """Jalan aspal lurus sepanjang sumbu X (lebar ±5 m x skala): garis putus-putus di tengah, garis tepi, kerb."""
    return _jalan(nm, rng, sc, True)


# ------------------------------------------------------------------ luar angkasa: langit berbintang & benda langit
STAR_R = 3.0    # jari-jari benda "bintang" pada skala 1


def find_star(items):
    """Pusat benda "bintang" pertama di set. Planet bawaan diterangi dari titik itu (sisi siang & malamnya benar di
    posisi mana pun pada orbitnya) dan lampu matahari adegan diarahkan dari sana."""
    for it in items or []:
        di = it.get("di") or []
        if it.get("jenis") != "bintang" or not di:
            continue
        sp = di if isinstance(di[0], (int, float)) else di[0]
        sc = it.get("skala", 1.0)
        sc = float(sc[0] if isinstance(sc, (list, tuple)) else sc)
        STAR[0] = Vector((float(sp[0]), float(sp[1]), (float(sp[2]) if len(sp) > 2 else 0.0) + STAR_R * sc))
        return


def aim_sun():
    """Lampu matahari adegan menyinar dari bintang ke tengah benda-benda lain (untuk benda rakitan: satelit, wahana)."""
    sun = bpy.data.objects.get("Matahari")
    if STAR[0] is None or sun is None:
        return
    pts = [Vector((t.base.x, t.base.y, t.base.z + t.h / 2)) for k, t in THINGS.items()
           if k.startswith("_p") and getattr(t, "kind", "") != "bintang"]
    c = sum(pts, Vector((0, 0, 0))) / len(pts) if pts else Vector((0.0, 10.0, 8.0))
    d = c - STAR[0]
    if d.length > 0.5:
        sun.rotation_quaternion = d.normalized().to_track_quat("-Z", "Y")


def space_fill():
    """Luar angkasa: cahaya pengisi lemah dari arah kamera, supaya benda rakitan (satelit, wahana) yang membelakangi
    bintang tidak menjadi siluet hitam. Planet bawaan tidak terpengaruh: siang-malamnya dihitung bahannya sendiri."""
    ld = bpy.data.lights.new("Pengisi", type="SUN")
    ld.energy = 1.2
    ld.color = (0.75, 0.83, 1.0)
    try:
        ld.use_shadow = False
    except AttributeError:
        pass
    ob = bpy.data.objects.new("Pengisi", ld)
    COLL.objects.link(ob)
    ob.rotation_mode = "QUATERNION"
    ob.rotation_quaternion = Vector((0.3, 1.0, -0.35)).normalized().to_track_quat("-Z", "Y")


def _nd_math(nt, op, a, b=None, clamp=False):
    n = nt.nodes.new("ShaderNodeMath")
    n.operation, n.use_clamp = op, clamp
    for i, v in enumerate((a, b)):
        if v is None:
            continue
        if isinstance(v, (int, float)):
            n.inputs[i].default_value = v
        else:
            nt.links.new(v, n.inputs[i])
    return n.outputs[0]


def _nd_range(nt, v, a, b, c=0.0, d=1.0, soft=False):
    n = nt.nodes.new("ShaderNodeMapRange")
    n.clamp = True
    if soft:
        n.interpolation_type = "SMOOTHSTEP"
    n.inputs["From Min"].default_value, n.inputs["From Max"].default_value = a, b
    n.inputs["To Min"].default_value, n.inputs["To Max"].default_value = c, d
    nt.links.new(v, n.inputs["Value"])
    return n.outputs["Result"]


def _nd_mix(nt, fac, a, b, blend="MIX"):
    """Campur dua warna; fac/a/b boleh soket, angka (fac) atau warna heksa."""
    n = nt.nodes.new("ShaderNodeMix")
    n.data_type, n.blend_type = "RGBA", blend
    n.clamp_factor = True
    for idx, v in ((0, fac), (6, a), (7, b)):
        if isinstance(v, (int, float)):
            n.inputs[idx].default_value = v
        elif isinstance(v, str):
            n.inputs[idx].default_value = lin(v)
        else:
            nt.links.new(v, n.inputs[idx])
    return n.outputs[2]


def _nd_noise(nt, vec, scale, detail=4.0, rough=0.55):
    n = nt.nodes.new("ShaderNodeTexNoise")
    n.inputs["Scale"].default_value = scale
    n.inputs["Detail"].default_value = detail
    n.inputs["Roughness"].default_value = rough
    nt.links.new(vec, n.inputs["Vector"])
    return n.outputs["Fac"]


def build_space_world():
    """Langit luar angkasa: hitam kebiruan, dua lapis bintang (rapat-kecil dan jarang-terang) dan nebula tipis."""
    w = bpy.data.worlds.new("Angkasa")
    bpy.context.scene.world = w
    w.use_nodes = True
    nt = w.node_tree
    N, Lk = nt.nodes, nt.links.new
    N.clear()
    tc = N.new("ShaderNodeTexCoord")
    nrm = N.new("ShaderNodeVectorMath")
    nrm.operation = "NORMALIZE"
    Lk(tc.outputs["Generated"], nrm.inputs[0])
    seed = float(SPEC.get("benih", 7))

    def shifted(dx, dy, dz):
        off = N.new("ShaderNodeVectorMath")
        off.operation = "ADD"
        off.inputs[1].default_value = (dx, dy, dz)
        Lk(nrm.outputs["Vector"], off.inputs[0])
        return off.outputs["Vector"]

    sky = _nd_mix(nt, _nd_math(nt, "MULTIPLY", _nd_range(nt, _nd_noise(nt, shifted(seed * 0.7, 1.3, 4.1), 1.3, 6.0, 0.6),
                                                         0.47, 0.8, soft=True), 0.6), "#02030b", "#172768", "ADD")
    sky = _nd_mix(nt, _nd_math(nt, "MULTIPLY", _nd_range(nt, _nd_noise(nt, shifted(9.2, seed * 0.4, 2.7), 2.3, 5.0, 0.6),
                                                         0.52, 0.82, soft=True), 0.42), sky, "#431a52", "ADD")
    for scale, radius, keep, gain in ((95.0, 0.11, 0.62, 1.0), (34.0, 0.065, 0.78, 1.6)):
        vor = N.new("ShaderNodeTexVoronoi")
        vor.inputs["Scale"].default_value = scale
        Lk(shifted(seed * 1.37, scale * 0.11, 3.1), vor.inputs["Vector"])
        dot = _nd_range(nt, vor.outputs["Distance"], 0.0, radius, 1.0, 0.0, soft=True)
        bw = N.new("ShaderNodeRGBToBW")
        Lk(vor.outputs["Color"], bw.inputs[0])
        bright = _nd_math(nt, "POWER", _nd_range(nt, bw.outputs[0], keep, 1.0), 1.6)
        val = _nd_math(nt, "MULTIPLY", _nd_math(nt, "MULTIPLY", dot, bright), gain, clamp=True)
        sky = _nd_mix(nt, val, sky, _nd_mix(nt, 0.3, "#ffffff", vor.outputs["Color"]), "ADD")
    bg_cam = N.new("ShaderNodeBackground")
    Lk(sky, bg_cam.inputs["Color"])
    bg_amb = N.new("ShaderNodeBackground")       # cahaya pantul pada benda: sangat redup (sisi bayangan hampir hitam)
    bg_amb.inputs["Color"].default_value = lin(L["ambient"])
    bg_amb.inputs["Strength"].default_value = L["amb"]
    lp = N.new("ShaderNodeLightPath")
    mix = N.new("ShaderNodeMixShader")
    Lk(lp.outputs["Is Camera Ray"], mix.inputs[0])
    Lk(bg_amb.outputs[0], mix.inputs[1])
    Lk(bg_cam.outputs[0], mix.inputs[2])
    out = N.new("ShaderNodeOutputWorld")
    Lk(mix.outputs[0], out.inputs["Surface"])


def _daylight(nt, normal=None):
    """Faktor siang 0..1 di tiap titik permukaan benda langit: yang menghadap bintang = siang."""
    N, Lk = nt.nodes, nt.links.new
    geo = N.new("ShaderNodeNewGeometry")
    if STAR[0] is not None:
        to = N.new("ShaderNodeVectorMath")
        to.operation = "SUBTRACT"
        to.inputs[0].default_value = STAR[0]
        Lk(geo.outputs["Position"], to.inputs[1])
        nl = N.new("ShaderNodeVectorMath")
        nl.operation = "NORMALIZE"
        Lk(to.outputs["Vector"], nl.inputs[0])
        ldir = nl.outputs["Vector"]
    else:   # tanpa bintang di set: searah matahari adegan
        e, a = math.radians(L.get("elev", 30)), math.radians(L.get("azim", 230))
        cv = N.new("ShaderNodeCombineXYZ")
        for k, v in zip("XYZ", (math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), math.sin(e))):
            cv.inputs[k].default_value = v
        ldir = cv.outputs[0]
    dot = N.new("ShaderNodeVectorMath")
    dot.operation = "DOT_PRODUCT"
    Lk(normal if normal is not None else geo.outputs["Normal"], dot.inputs[0])
    Lk(ldir, dot.inputs[1])
    return _nd_range(nt, dot.outputs["Value"], -0.1, 0.32, soft=True)


def _planet_finish(m, nt, albedo, day, air=None, night=0.03):
    """Warna akhir benda langit: sisi siang = warna aslinya, sisi malam hampir gelap; air = pendar atmosfer di tepi."""
    N, Lk = nt.nodes, nt.links.new
    col = _nd_mix(nt, 1.0, albedo, _nd_range(nt, day, 0.0, 1.0, night, 1.0), "MULTIPLY")
    if air:
        lw = N.new("ShaderNodeLayerWeight")
        lw.inputs["Blend"].default_value = 0.35
        rim = _nd_math(nt, "MULTIPLY", _nd_math(nt, "POWER", lw.outputs["Facing"], 2.2),
                       _nd_math(nt, "MULTIPLY", day, 0.9), clamp=True)
        col = _nd_mix(nt, rim, col, air, "SCREEN")
    em = N.new("ShaderNodeEmission")
    Lk(col, em.inputs["Color"])
    out = N.new("ShaderNodeOutputMaterial")
    Lk(em.outputs[0], out.inputs["Surface"])
    return m


def planet_mat(kind, hex_, R, seed):
    """Bahan planet bawaan (prosedural): gas bergaris, berbatu berkawah, atau mirip Bumi."""
    key = ("planet", kind, hex_, round(R, 2), seed, tuple(STAR[0]) if STAR[0] is not None else None)
    if key in MATS:
        return MATS[key]
    m, nt = _new_mat(f"{kind} {hex_}")
    N, Lk = nt.nodes, nt.links.new
    rng = random.Random(seed * 7 + 1)
    tc = N.new("ShaderNodeTexCoord")

    def mapped(scale, shift=0.0):
        mp = N.new("ShaderNodeMapping")
        mp.inputs["Scale"].default_value = (scale[0] / R, scale[1] / R, scale[2] / R)
        mp.inputs["Location"].default_value = (shift * 1.7, shift * 0.9, shift * 2.3)
        Lk(tc.outputs["Object"], mp.inputs["Vector"])
        return mp.outputs["Vector"]

    unit = mapped((1, 1, 1))                 # titik permukaan pada bola satuan
    pos = mapped((1, 1, 1), 1.0 + seed % 97)  # sama, digeser acak: tiap planet berbeda
    normal, air = None, None
    if kind in ("planet_gas", "planet_cincin"):
        sep = N.new("ShaderNodeSeparateXYZ")
        Lk(unit, sep.inputs[0])
        wob = _nd_noise(nt, mapped((1.2, 1.2, 4.0), 2.0 + seed % 53), 2.0, 5.0, 0.6)   # garis berombak, tidak lurus kaku
        lat = _nd_math(nt, "ADD", _nd_math(nt, "MULTIPLY", sep.outputs["Z"], 0.5),
                       _nd_math(nt, "MULTIPLY", wob, 0.16))
        ramp = N.new("ShaderNodeValToRGB")
        cr = ramp.color_ramp
        tones = [shade_hex(hex_, 0.7), shade_hex(hex_, 1.16), shade_hex(hex_, 0.88), mix_hex(hex_, "#f4e8d4", 0.55),
                 shade_hex(hex_, 0.64), shade_hex(hex_, 1.06), mix_hex(hex_, "#ffffff", 0.4), shade_hex(hex_, 0.78),
                 shade_hex(hex_, 1.0), shade_hex(hex_, 0.6), mix_hex(hex_, "#f4e8d4", 0.35)]
        n = len(tones)
        stops = sorted(min(0.98, max(0.02, (i + 0.5) / n + rng.uniform(-0.3, 0.3) / n)) for i in range(n))
        cr.elements[0].position, cr.elements[0].color = stops[0], lin(tones[0])
        cr.elements[1].position, cr.elements[1].color = stops[-1], lin(tones[-1])
        for p, t in zip(stops[1:-1], tones[1:-1]):
            cr.elements.new(p).color = lin(t)
        Lk(_nd_math(nt, "ADD", lat, 0.42), ramp.inputs["Fac"])
        streak = _nd_range(nt, _nd_noise(nt, mapped((0.7, 0.7, 13.0), 3.0), 7.0, 5.0, 0.6), 0.25, 0.8, 0.86, 1.1)
        albedo = _nd_mix(nt, 1.0, ramp.outputs["Color"], streak, "MULTIPLY")
        air = mix_hex(hex_, "#ffffff", 0.6)
    elif kind == "planet_bumi":
        land = _nd_range(nt, _nd_noise(nt, pos, 2.1, 7.0, 0.62), 0.5, 0.535, soft=True)
        ocean = _nd_mix(nt, _nd_noise(nt, pos, 3.0, 3.0), "#0d3a80", "#1e66b8")
        ground = _nd_mix(nt, _nd_range(nt, _nd_noise(nt, pos, 4.2, 5.0), 0.42, 0.68), "#3d7a36", "#b89c63")
        albedo = _nd_mix(nt, land, ocean, ground)
        sep = N.new("ShaderNodeSeparateXYZ")
        Lk(unit, sep.inputs[0])
        ice = _nd_range(nt, _nd_math(nt, "ABSOLUTE", sep.outputs["Z"]), 0.8, 0.9, soft=True)
        albedo = _nd_mix(nt, ice, albedo, "#f3f7fb")
        cloud = _nd_range(nt, _nd_noise(nt, mapped((1.0, 1.0, 1.9), 5.0 + seed % 31), 3.4, 8.0, 0.66), 0.54, 0.72, 0.0, 0.88,
                          soft=True)
        albedo = _nd_mix(nt, cloud, albedo, "#ffffff")
        air = "#7db4ff"
    else:   # planet_batu: berbatu, berkawah (Bulan, Merkurius, Mars)
        albedo = _nd_mix(nt, _nd_range(nt, _nd_noise(nt, pos, 1.7, 6.0, 0.6), 0.3, 0.72), shade_hex(hex_, 0.7),
                         shade_hex(hex_, 1.14))
        albedo = _nd_mix(nt, _nd_range(nt, _nd_noise(nt, pos, 0.9, 3.0), 0.56, 0.7, 0.0, 0.6, soft=True), albedo,
                         shade_hex(hex_, 0.5))
        heights = []
        for scale, depth in ((5.5, 1.0), (13.0, 0.4)):
            vor = N.new("ShaderNodeTexVoronoi")
            vor.inputs["Scale"].default_value = scale
            Lk(pos, vor.inputs["Vector"])
            bowl = _nd_range(nt, vor.outputs["Distance"], 0.0, 0.34, soft=True)     # kawah: dasar rendah, bibir tinggi
            heights.append(_nd_math(nt, "MULTIPLY", bowl, depth))
            if depth == 1.0:
                albedo = _nd_mix(nt, 1.0, albedo, _nd_range(nt, vor.outputs["Distance"], 0.0, 0.3, 0.8, 1.0), "MULTIPLY")
        hgt = _nd_math(nt, "ADD", _nd_math(nt, "ADD", heights[0], heights[1]),
                       _nd_math(nt, "MULTIPLY", _nd_noise(nt, pos, 22.0, 4.0), 0.12))
        bump = N.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.85
        bump.inputs["Distance"].default_value = 0.05 * R
        Lk(hgt, bump.inputs["Height"])
        normal = bump.outputs["Normal"]
    MATS[key] = _planet_finish(m, nt, albedo, _daylight(nt, normal), air)
    return MATS[key]


def ring_mat(hex_, r0, r1, seed):
    """Cincin planet: pita-pita tembus pandang dengan celah gelap."""
    m, nt = _new_mat(f"cincin {hex_}")
    N, Lk = nt.nodes, nt.links.new
    rng = random.Random(seed * 3 + 5)
    tc = N.new("ShaderNodeTexCoord")
    ln = N.new("ShaderNodeVectorMath")
    ln.operation = "LENGTH"
    Lk(tc.outputs["Object"], ln.inputs[0])
    ramp = N.new("ShaderNodeValToRGB")
    cr = ramp.color_ramp
    gap = rng.uniform(0.52, 0.66)
    rows = [(0.0, 0.0, 0.8), (0.04, 0.55, 0.8), (0.2, 0.8, 1.0), (0.38, 0.6, 0.86), (gap - 0.03, 0.85, 1.08),
            (gap, 0.05, 0.6), (gap + 0.05, 0.75, 0.95), (0.86, 0.5, 0.82), (0.96, 0.25, 0.7), (1.0, 0.0, 0.7)]
    for i, (p, a, k) in enumerate(rows):
        e = cr.elements[i] if i < 2 else cr.elements.new(p)
        e.position = p
        c = lin(shade_hex(hex_, k))
        e.color = (c[0], c[1], c[2], a)
    Lk(_nd_range(nt, ln.outputs["Value"], r0, r1), ramp.inputs["Fac"])
    em = N.new("ShaderNodeEmission")
    Lk(ramp.outputs["Color"], em.inputs["Color"])
    em.inputs["Strength"].default_value = 0.9
    tr = N.new("ShaderNodeBsdfTransparent")
    mix = N.new("ShaderNodeMixShader")
    Lk(ramp.outputs["Alpha"], mix.inputs[0])
    Lk(tr.outputs[0], mix.inputs[1])
    Lk(em.outputs[0], mix.inputs[2])
    out = N.new("ShaderNodeOutputMaterial")
    Lk(mix.outputs[0], out.inputs["Surface"])
    for attr, val in (("surface_render_method", "BLENDED"), ("blend_method", "BLEND"), ("use_backface_culling", False),
                      ("use_transparency_overlap", True), ("show_transparent_back", True)):
        if hasattr(m, attr):
            try:
                setattr(m, attr, val)
            except (TypeError, AttributeError):
                pass
    return m


def star_mat(hex_, R):
    """Permukaan bintang: memancar sendiri, berbutir, tepinya sedikit lebih jingga."""
    key = ("bintang", hex_, round(R, 2))
    if key in MATS:
        return MATS[key]
    m, nt = _new_mat(f"bintang {hex_}")
    N, Lk = nt.nodes, nt.links.new
    tc = N.new("ShaderNodeTexCoord")
    mp = N.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (1 / R, 1 / R, 1 / R)
    Lk(tc.outputs["Object"], mp.inputs["Vector"])
    grain = _nd_range(nt, _nd_noise(nt, mp.outputs["Vector"], 7.0, 6.0, 0.62), 0.3, 0.75)
    col = _nd_mix(nt, grain, shade_hex(hex_, 0.88), mix_hex(hex_, "#ffffff", 0.3))
    lw = N.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = 0.5
    centre = _nd_math(nt, "POWER", _nd_math(nt, "SUBTRACT", 1.0, lw.outputs["Facing"], clamp=True), 2.0)
    col = _nd_mix(nt, _nd_math(nt, "MULTIPLY", centre, 0.5), col, mix_hex(hex_, "#ffffff", 0.8))   # tengah lebih terang
    em = N.new("ShaderNodeEmission")
    Lk(col, em.inputs["Color"])
    em.inputs["Strength"].default_value = 1.12
    out = N.new("ShaderNodeOutputMaterial")
    Lk(em.outputs[0], out.inputs["Surface"])
    MATS[key] = m
    return m


def bm_annulus(r0, r1, seg=96):
    bm = bmesh.new()
    ring = [[bm.verts.new((r * math.cos(2 * math.pi * i / seg), r * math.sin(2 * math.pi * i / seg), 0.0))
             for i in range(seg)] for r in (r0, r1)]
    for i in range(seg):
        j = (i + 1) % seg
        bm.faces.new([ring[0][i], ring[1][i], ring[1][j], ring[0][j]])
    return bm


def _spin(ob, period):
    """Benda langit berputar pelan pada porosnya sepanjang adegan (satu putaran tiap `period` detik)."""
    nf, fps = ANIM
    if nf <= 1:
        return
    ob.keyframe_insert("rotation_euler", frame=1)
    ob.rotation_euler = (0.0, 0.0, 2 * math.pi * (nf / fps) / period)
    ob.keyframe_insert("rotation_euler", frame=nf + 1)
    for fc in _fcurves(ob):
        for kp in fc.keyframe_points:
            kp.interpolation = "LINEAR"


def _body(nm, R, mat, tilt, period, seg=64):
    """Benda langit: titik asal di dasar bola (z = titik terendah), poros miring `tilt` derajat, berputar sendiri."""
    root = empty(nm)
    axis = empty(nm + ".sumbu", root, (0, 0, R))
    axis.rotation_euler = (math.radians(tilt), 0.0, 0.0)
    ball = make(nm + ".bola", bm_sphere(R, seg=seg, rings=seg // 2), mat, axis)
    _spin(ball, period)
    return root, axis


def p_planet_gas(nm, rng, sc, col, it):
    R = 4.0 * sc
    return _body(nm, R, planet_mat("planet_gas", col or "#c9a06a", R, rng.randrange(1000)), rng.uniform(4, 14), 38.0)[0]


def p_planet_cincin(nm, rng, sc, col, it):
    R, hex_ = 3.5 * sc, col or "#d8bf8a"
    root, axis = _body(nm, R, planet_mat("planet_cincin", hex_, R, rng.randrange(1000)), rng.uniform(15, 24), 42.0)
    make(nm + ".cincin", bm_annulus(1.35 * R, 2.3 * R), ring_mat(mix_hex(hex_, "#efe6d2", 0.4), 1.35 * R, 2.3 * R,
                                                                  rng.randrange(1000)), axis, smooth_=False)
    return root


def p_planet_batu(nm, rng, sc, col, it):
    R = 2.5 * sc
    return _body(nm, R, planet_mat("planet_batu", col or "#9c968f", R, rng.randrange(1000)), rng.uniform(2, 9), 70.0)[0]


def p_planet_bumi(nm, rng, sc, col, it):
    R = 3.0 * sc
    return _body(nm, R, planet_mat("planet_bumi", "#1e66b8", R, rng.randrange(1000)), 21.0, 46.0)[0]


def p_bintang(nm, rng, sc, col, it):
    R, hex_ = STAR_R * sc, col or "#ffcf6e"
    root, axis = _body(nm, R, star_mat(hex_, R), 0.0, 120.0, seg=48)
    for k, soft, a in ((1.6, 4.0, 0.8), (2.6, 6.0, 0.32)):   # pendar tipis: bola tembus pandang yang memudar ke tepi
        halo = make(nm + ".pendar", bm_sphere(R * k, seg=32, rings=16),
                    fx_mat(mix_hex(hex_, "#ffffff", 0.2), glow=1.1, soft=soft, alpha=a, lit=False, add=True), axis)
        try:
            halo.visible_shadow = False
        except AttributeError:
            pass
    root["_dim"] = (R, 2 * R)   # ukuran untuk kamera = bolanya saja, bukan pendarnya
    return root


PROPS.update({"planet_gas": p_planet_gas, "planet_cincin": p_planet_cincin, "planet_batu": p_planet_batu,
              "planet_bumi": p_planet_bumi, "bintang": p_bintang})


PROPS.update({"gunung": p_gunung, "pinus": p_pinus, "kelapa": p_kelapa, "ilalang": p_ilalang, "gedung": p_gedung,
              "sungai": p_sungai, "jalan": p_jalan, "jalan_aspal": p_jalan_aspal})
NATURAL = NATURAL + ("gunung", "pinus", "kelapa", "ilalang")


# ---- bahan & bentuk efek udara
def fx_mat(hex_, glow=0.0, soft=1.4, alpha=1.0, lit=True, add=False, cull=True, near=0.0):
    """Bahan efek udara (asap, debu, api, hujan): tembus pandang. Kepekatan tiap objek = alpha warna objeknya
    (dianimasikan), tepi gumpalan memudar (`soft`) supaya tidak tampak seperti bola. glow = pancaran sendiri (asap:
    kecil, supaya sisi gelapnya tidak hitam; api: besar); add = menambah terang latar (api, kilat ledakan); near =
    jarak (m) dari kamera tempat efek mulai memudar, supaya butiran tepat di depan lensa tidak menutupi gambar."""
    key = ("fx", hex_, glow, soft, alpha, lit, add, cull, near)
    if key in MATS:
        return MATS[key]
    m, nt = _new_mat(f"efek {hex_}")
    N, Lk = nt.nodes, nt.links.new
    col = lin(hex_)
    em = N.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = col
    em.inputs["Strength"].default_value = glow
    body = em.outputs[0]
    if lit:
        df = N.new("ShaderNodeBsdfDiffuse")
        df.inputs["Color"].default_value = col
        ad = N.new("ShaderNodeAddShader")
        Lk(df.outputs[0], ad.inputs[0])
        Lk(em.outputs[0], ad.inputs[1])
        body = ad.outputs[0]
    tr = N.new("ShaderNodeBsdfTransparent")
    if add:
        ad2 = N.new("ShaderNodeAddShader")
        Lk(tr.outputs[0], ad2.inputs[0])
        Lk(body, ad2.inputs[1])
        body = ad2.outputs[0]
    else:                        # kabut jarak seperti benda lain
        fog = N.new("ShaderNodeEmission")
        fog.inputs["Color"].default_value = lin(L["horizon"])
        fog.inputs["Strength"].default_value = L.get("sky", 1.0)
        fm = N.new("ShaderNodeMixShader")
        Lk(_fog_fac(nt), fm.inputs[0])
        Lk(body, fm.inputs[1])
        Lk(fog.outputs[0], fm.inputs[2])
        body = fm.outputs[0]
    oi = N.new("ShaderNodeObjectInfo")
    fac = N.new("ShaderNodeMath")
    fac.operation = "MULTIPLY"
    fac.inputs[1].default_value = alpha
    Lk(oi.outputs["Alpha"], fac.inputs[0])
    out_fac = fac.outputs[0]
    if soft > 0:
        lw = N.new("ShaderNodeLayerWeight")
        lw.inputs["Blend"].default_value = 0.5
        inv = N.new("ShaderNodeMath")
        inv.operation = "SUBTRACT"
        inv.inputs[0].default_value = 1.0
        Lk(lw.outputs["Facing"], inv.inputs[1])
        pw = N.new("ShaderNodeMath")
        pw.operation = "POWER"
        pw.inputs[1].default_value = soft
        Lk(inv.outputs[0], pw.inputs[0])
        mu = N.new("ShaderNodeMath")
        mu.operation = "MULTIPLY"
        mu.use_clamp = True
        Lk(out_fac, mu.inputs[0])
        Lk(pw.outputs[0], mu.inputs[1])
        out_fac = mu.outputs[0]
    if near > 0:
        cd = N.new("ShaderNodeCameraData")
        nr = N.new("ShaderNodeMapRange")
        nr.clamp = True
        nr.interpolation_type = "SMOOTHSTEP"
        nr.inputs["From Min"].default_value = near * 0.35
        nr.inputs["From Max"].default_value = near
        Lk(cd.outputs["View Distance"], nr.inputs["Value"])
        mn = N.new("ShaderNodeMath")
        mn.operation = "MULTIPLY"
        Lk(out_fac, mn.inputs[0])
        Lk(nr.outputs["Result"], mn.inputs[1])
        out_fac = mn.outputs[0]
    mix = N.new("ShaderNodeMixShader")
    Lk(out_fac, mix.inputs[0])
    Lk(tr.outputs[0], mix.inputs[1])
    Lk(body, mix.inputs[2])
    out = N.new("ShaderNodeOutputMaterial")
    Lk(mix.outputs[0], out.inputs["Surface"])
    for attr, val in (("surface_render_method", "BLENDED"), ("blend_method", "BLEND"), ("use_backface_culling", cull),
                      ("use_transparency_overlap", True), ("show_transparent_back", True)):
        if hasattr(m, attr):
            try:
                setattr(m, attr, val)
            except (TypeError, AttributeError):
                pass
    MATS[key] = m
    return m


_FX_MESH = {}


def _fx_mesh(kind, i, mat):
    """Bentuk dasar efek (dipakai bersama oleh banyak objek): gumpal, bola, lidah api, serpih, cakram, cincin."""
    key = (kind, i, mat.name)
    if key in _FX_MESH:
        return _FX_MESH[key]
    smooth_ = True
    if kind == "gumpal":
        bm = _rough(bm_ico(1.0, 3), 0.2, 1.6, 7.3 * i + 1.1)
    elif kind == "lidah":       # tetesan terbalik: gemuk di bawah, lancip di atas (alas di z = 0, tinggi 2,6)
        bm = bm_sphere(1.0, seg=12, rings=10)
        for v in bm.verts:
            t = min(1.0, max(0.0, (v.co.z + 1) / 2))
            rr = math.sqrt(t) * (1 - t) / 0.385
            d = Vector((v.co.x, v.co.y))
            d = d.normalized() if d.length > 1e-6 else Vector((0, 0))
            v.co = Vector((d.x * rr + 0.14 * math.sin(3.0 * t + i * 2.1) * t, d.y * rr + 0.14 * math.cos(2.3 * t + i) * t, 2.6 * t))
    elif kind == "serpih":
        bm = _rough(bm_ico(1.0, 1), 0.35, 1.1, 3.3 * i + 0.4)
        smooth_ = False
    elif kind == "cakram":
        bm = bmesh.new()
        bmesh.ops.create_circle(bm, cap_ends=True, cap_tris=True, segments=28, radius=1.0)
    elif kind == "cincin":
        bm = rot(bm_torus(1.0, 0.05, seg=36, seg_r=6), x=math.pi / 2)
    elif kind == "bintang":     # kerlip: tiga duri saling tegak lurus (dari arah mana pun tampak seperti bintang)
        bm = bmesh.new()
        for ax in range(3):
            tip = [0.0, 0.0, 0.0]
            tip[ax] = 1.0
            a, b = (ax + 1) % 3, (ax + 2) % 3
            ring = []
            for k in range(4):
                c = [0.0, 0.0, 0.0]
                c[a], c[b] = 0.075 * math.cos(k * math.pi / 2), 0.075 * math.sin(k * math.pi / 2)
                ring.append(bm.verts.new(c))
            v1, v2 = bm.verts.new(tip), bm.verts.new([-x for x in tip])
            for k in range(4):
                bm.faces.new((ring[k], ring[(k + 1) % 4], v1))
                bm.faces.new((ring[(k + 1) % 4], ring[k], v2))
        smooth_ = False
    elif kind == "kertas":      # sehelai konfeti
        bm = bmesh.new()
        bm.faces.new([bm.verts.new(c) for c in ((-0.5, -0.28, 0.0), (0.5, -0.28, 0.0), (0.5, 0.28, 0.0), (-0.5, 0.28, 0.0))])
        smooth_ = False
    elif kind == "kerucut":     # berkas lampu sorot: puncak di titik asal, alas berjari-jari 1 di z = -1, tanpa tutup
        bm = bmesh.new()
        bmesh.ops.create_cone(bm, cap_ends=False, segments=40, radius1=1.0, radius2=0.0, depth=1.0)
        bmesh.ops.translate(bm, verts=bm.verts, vec=(0.0, 0.0, -0.5))
    elif kind == "sinar":       # semburat sinar pada bidang XZ (menghadap -Y): i = 0 panjang ramping, 1 pendek lebar
        bm = bmesh.new()
        n, w, r0 = 12, math.radians(4.2 if i == 0 else 7.5), 0.07
        for k in range(n):
            a = 2 * math.pi * (k + (0.5 if i else 0.0)) / n
            ln = (1.0 if k % 2 == 0 else 0.84) * (1.0 if i == 0 else 0.7)
            bm.faces.new([bm.verts.new((r0 * math.cos(a - w * 3), 0.0, r0 * math.sin(a - w * 3))),
                          bm.verts.new((r0 * math.cos(a + w * 3), 0.0, r0 * math.sin(a + w * 3))),
                          bm.verts.new((ln * math.cos(a + w * 0.12), 0.0, ln * math.sin(a + w * 0.12))),
                          bm.verts.new((ln * math.cos(a - w * 0.12), 0.0, ln * math.sin(a - w * 0.12)))])
        smooth_ = False
    else:
        bm = bm_ico(1.0, 3)
    me = bpy.data.meshes.new(f"fx_{kind}{i}")
    bm.normal_update()
    bm.to_mesh(me)
    bm.free()
    me.materials.append(mat)
    if smooth_:
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.update()
    _FX_MESH[key] = me
    return me


def _fx_ob(name, me):
    ob = bpy.data.objects.new(name, me)
    COLL.objects.link(ob)
    try:
        ob.visible_shadow = False
    except AttributeError:
        pass
    ob.scale = (1e-4, 1e-4, 1e-4)
    ob.color = (1.0, 1.0, 1.0, 0.0)
    return ob


def _emit(objs, fn, fps, nframes, spin=None):
    """Animasikan objek efek. fn(i, t) -> (posisi, skala [angka atau (x, y, z)], alpha 0..1) atau None (tak terlihat).
    spin(i, t) -> rotasi Euler (opsional)."""
    for i, ob in enumerate(objs):
        locs, scs, cols, rots = [], [], [], []
        last = (0.0, 0.0, -60.0)
        for f in range(nframes + 1):
            t = f / fps
            st = fn(i, t)
            if st is None:
                locs.append(last)
                scs.append((1e-4, 1e-4, 1e-4))
                cols.append((1.0, 1.0, 1.0, 0.0))
            else:
                p, s, a = st
                last = (p[0], p[1], p[2])
                locs.append(last)
                scs.append((s, s, s) if isinstance(s, (int, float)) else tuple(s))
                cols.append((1.0, 1.0, 1.0, max(0.0, min(1.0, a))))
            if spin:
                rots.append(tuple(spin(i, t)))
        _bake(ob, "location", locs)
        _bake(ob, "scale", scs)
        _bake(ob, "color", cols)
        if spin:
            _bake(ob, "rotation_euler", rots)


def _anchor(e):
    """Sumber efek pada detik t: titik `di` [x, y, z]; dengan `ikut` = id benda, `di` adalah jarak dari benda itu dan
    sumbernya ikut bergerak (asap cerobong kereta, debu di belakang truk, api di pesawat)."""
    di = list(e.get("di") or [0, 0, 0])
    off = Vector((float(di[0]), float(di[1]) if len(di) > 1 else 0.0, float(di[2]) if len(di) > 2 else 0.0))
    th = THINGS.get(e.get("ikut") or "")
    if th is None:
        return lambda t: off.copy()

    def src(t):
        p = th.state(max(0.0, t))[0]
        return Vector((p.x, p.y, p.z)) + off
    return src


def _cycle(t, t0, t1, T, ph):
    """Gumpalan berulang: lahir tiap T detik (bergeser fase ph 0..1) selama efek menyala t0..t1. -> (detik lahir,
    umur 0..1) atau None. Efek yang menyala sejak awal adegan sudah "berjalan" (tidak mulai dari kosong)."""
    base = t0 - (T if t0 <= 0.05 else 0.0)
    k = math.floor((t - base) / T - ph)
    tb = base + (k + ph) * T
    if tb < base - 1e-6 or tb > t1:
        return None
    u = (t - tb) / T
    return (tb, u) if 0.0 <= u < 1.0 else None


def _times(e):
    t0 = float(e.get("mulai") or 0.0)
    t1 = float(e.get("selesai") if e.get("selesai") is not None else 1e9)
    return t0, max(t1, t0 + 0.2)


def _ground_hex(tanah, light=0.3):
    """Warna debu yang terangkat dari tanah ini (padang rumput: debu tanah di bawah rumputnya, bukan hijau)."""
    g = TANAH.get(tanah) or TANAH["tanah"]
    base = {"laut": "#eef4fa", "rumput": "#a8946c"}.get(tanah) or g["base"]
    return mix_hex(base, "#ffffff", light)


def fx_asap(e, fps, nframes, rng, tanah, steam=False, thin=1.0):
    """Kolom asap (gelap) atau uap (putih) yang terus membubung dari sumbernya dan condong terbawa angin."""
    s = max(0.15, float(e.get("skala") or 1.0))
    t0, t1 = _times(e)
    src = _anchor(e)
    n = 12 if steam else 20
    T = (2.4 + 0.9 * s ** 0.5) * (0.6 if steam else 1.0)
    rise = (1.7 if steam else 3.4) * s ** 0.85
    wind = L.get("angin", 1.0)
    drift = Vector((0.2 * wind * T, 0.04 * wind * T, 0.0))
    hex_ = "#f2f2ee" if steam else "#3d3a38"
    if (SPEC.get("lokasi") or {}).get("waktu") == "malam":
        hex_ = mix_hex(hex_, "#1a2036", 0.55)
    mats = [fx_mat(hex_, glow=0.3 if steam else 0.14, soft=1.4, alpha=(0.6 if steam else 0.9) * thin),
            fx_mat(shade_hex(hex_, 0.93 if steam else 1.3), glow=0.3 if steam else 0.14, soft=1.4,
                   alpha=(0.6 if steam else 0.9) * thin)]
    puffs, par = [], []
    for i in range(n):
        ob = _fx_ob(f"asap{i}", _fx_mesh("gumpal", i % 4, mats[i % 2]))
        ob.rotation_euler = (rng.uniform(0, 6.283), rng.uniform(0, 6.283), rng.uniform(0, 6.283))
        puffs.append(ob)
        par.append(((i + rng.random()) / n, rng.uniform(0.75, 1.3),
                    Vector((rng.uniform(-1, 1), rng.uniform(-1, 1), 0.0)) * 0.22 * s, rng.uniform(0.85, 1.15)))

    def state(i, t):
        ph, sz, jit, sp = par[i]
        c = _cycle(t, t0, t1, T, ph)
        if c is None:
            return None
        tb, u = c
        p = src(tb) + Vector((0, 0, rise * sp * u ** 0.8)) + drift * (u ** 1.4) + jit * (0.3 + 2.2 * u)
        return p, lerp(0.2, 0.95, u ** 0.65) * s * sz, min(1.0, u / 0.07) * (1 - u) ** 1.2

    _emit(puffs, state, fps, nframes)


def fx_api(e, fps, nframes, rng, tanah):
    """Api: lidah-lidah api yang menjilat naik, bunga api, cahaya jingga yang berkedip, dan asap tipis di atasnya."""
    s = max(0.15, float(e.get("skala") or 1.0))
    t0, t1 = _times(e)
    src = _anchor(e)
    outer = fx_mat("#ff6a12", glow=1.5, soft=1.1, alpha=0.9, lit=False, add=True)
    inner = fx_mat("#ffd45a", glow=1.7, soft=0.9, alpha=0.95, lit=False, add=True)
    flames, par = [], []
    for i in range(13):
        core = i % 3 == 0
        ob = _fx_ob(f"api{i}", _fx_mesh("lidah", i % 3, inner if core else outer))
        ob.rotation_euler.z = rng.uniform(0, 6.283)
        flames.append(ob)
        par.append((rng.random(), rng.uniform(0.5, 0.85),
                    Vector((rng.uniform(-1, 1), rng.uniform(-1, 1), 0.0)) * (0.1 if core else 0.26) * s,
                    rng.uniform(0.75, 1.2) * (0.62 if core else 1.0)))

    def flame(i, t):
        ph, T, off, sz = par[i]
        c = _cycle(t, t0, t1, T, ph)
        if c is None:
            return None
        _tb, u = c
        w, hg = 0.2 * s * sz * (1 - 0.7 * u), 0.3 * s * sz * (0.45 + 0.9 * u)
        return src(t) + off + Vector((0, 0, 0.5 * s * u)), (w, w, hg), min(1.0, u / 0.12) * (1 - u) ** 0.9

    _emit(flames, flame, fps, nframes)
    spark_m = fx_mat("#ffc14a", glow=2.0, soft=0.0, alpha=1.0, lit=False, add=True)
    sparks, sp = [], []
    for i in range(9):
        sparks.append(_fx_ob(f"bunga_api{i}", _fx_mesh("bola", 0, spark_m)))
        sp.append((rng.random(), rng.uniform(0.9, 1.4), rng.uniform(0, 6.283), rng.uniform(0.15, 0.45)))

    def spark(i, t):
        ph, T, a, r = sp[i]
        c = _cycle(t, t0, t1, T, ph)
        if c is None:
            return None
        tb, u = c
        wob = Vector((math.cos(a + 5 * u), math.sin(a + 4 * u), 0.0)) * r * s * (0.3 + u)
        return src(tb) + wob + Vector((0, 0, (0.4 + 1.9 * u) * s)), 0.016 * s ** 0.5, (1 - u) ** 0.7

    _emit(sparks, spark, fps, nframes)
    ld = bpy.data.lights.new("cahaya_api", type="POINT")
    ld.color = (1.0, 0.52, 0.18)
    ld.shadow_soft_size = 0.3 * s
    try:
        ld.use_shadow = False
    except AttributeError:
        pass
    lo = bpy.data.objects.new("cahaya_api", ld)
    COLL.objects.link(lo)
    seed = rng.uniform(0, 9)
    locs, en = [], []
    for f in range(nframes + 1):
        t = f / fps
        on = window(t, t0, t1 + 0.4, 0.3) if t0 > 0.05 else (1.0 if t <= t1 else max(0.0, 1 - (t - t1) / 0.4))
        en.append(260.0 * s ** 1.6 * on * (0.85 + 0.22 * _noise(t, seed, 3.1) + 0.1 * _noise(t, seed + 2, 7.3)))
        locs.append(tuple(src(t) + Vector((0, 0, 0.5 * s))))
    _bake(lo, "location", locs)
    _bake(ld, "energy", en)
    di = list(e.get("di") or [0, 0, 0]) + [0, 0, 0]
    fx_asap({**e, "di": [di[0], di[1], float(di[2]) + 0.7 * s], "skala": 0.65 * s}, fps, nframes, rng, tanah, thin=0.7)


def fx_ledakan(e, fps, nframes, rng, tanah):
    """Ledakan pada detik `mulai`: kilat, bola api, serpihan terlempar, debu tanah, lalu asap hitam yang membubung
    dan bekas hangus di tanah. (Guncangan kamera diatur di camera_track.)"""
    s = max(0.2, float(e.get("skala") or 1.0))
    t0 = float(e.get("mulai") or 0.0)
    c = _anchor(e)(t0)
    c.z = max(c.z, 0.0)
    ground = c.z < 1.0
    wind = L.get("angin", 1.0)
    flash = _fx_ob("kilat", _fx_mesh("bola", 0, fx_mat("#fff3c4", glow=2.2, soft=2.4, alpha=1.0, lit=False, add=True)))

    def st_flash(i, t):
        u = (t - t0) / 0.24
        if not 0.0 <= u < 1.0:
            return None
        return c + Vector((0, 0, 0.5 * s)), 1.7 * s * min(1.0, 0.3 + u / 0.3), (1 - u) ** 1.5

    _emit([flash], st_flash, fps, nframes)
    fire = [fx_mat("#ff7a1c", glow=1.8, soft=0.9, alpha=0.95, lit=False, add=True),
            fx_mat("#ffcf5a", glow=2.0, soft=0.9, alpha=0.95, lit=False, add=True)]

    def _dir(up_min=0.15):
        a, zc = rng.uniform(0, 6.283), rng.uniform(up_min, 1.0)
        r = math.sqrt(max(0.0, 1 - zc * zc))
        return Vector((math.cos(a) * r, math.sin(a) * r, zc))

    balls, bp = [], []
    for i in range(9):
        balls.append(_fx_ob(f"bola_api{i}", _fx_mesh("gumpal", i % 4, fire[i % 2])))
        bp.append((_dir(), rng.uniform(0.45, 0.7), rng.uniform(0.75, 1.25)))

    def st_ball(i, t):
        d, T, sz = bp[i]
        u = (t - t0) / T
        if not 0.0 <= u < 1.0:
            return None
        return (c + Vector((0, 0, 0.45 * s)) + d * 1.35 * s * (1 - (1 - u) ** 3), 0.55 * s * sz * (0.5 + 0.9 * u),
                (1 - u) ** 1.3)

    _emit(balls, st_ball, fps, nframes)
    dark = "#2c2a29" if (SPEC.get("lokasi") or {}).get("waktu") != "malam" else "#191b26"
    sm = [fx_mat(dark, glow=0.1, soft=1.3, alpha=0.95), fx_mat(shade_hex(dark, 1.5), glow=0.1, soft=1.3, alpha=0.95)]
    smoke, spar = [], []
    for i in range(15):
        ob = _fx_ob(f"asap_ledak{i}", _fx_mesh("gumpal", i % 4, sm[i % 2]))
        ob.rotation_euler = (rng.uniform(0, 6.283), rng.uniform(0, 6.283), rng.uniform(0, 6.283))
        smoke.append(ob)
        spar.append((_dir(0.05), rng.uniform(3.2, 4.8), rng.uniform(0.75, 1.3), rng.uniform(0.0, 0.12)))

    def st_smoke(i, t):
        d, T, sz, late = spar[i]
        u = (t - t0 - late) / T
        if not 0.0 <= u < 1.0:
            return None
        age = u * T
        burst = 1 - math.exp(-age / 0.22)                    # terlempar keluar dengan cepat, lalu melambat
        p = (c + Vector((0, 0, 0.5 * s)) + d * 1.6 * s * burst + Vector((0, 0, 0.9 * s ** 0.5 * age))
             + Vector((0.22 * wind * age, 0.04 * wind * age, 0.0)))
        return p, s * sz * lerp(0.55, 1.6, min(1.0, age / 2.2) ** 0.6), min(1.0, u / 0.03) * (1 - u) ** 1.4

    _emit(smoke, st_smoke, fps, nframes)
    if ground:
        dm = fx_mat(_ground_hex(tanah, 0.25), glow=0.12, soft=1.4, alpha=0.7)
        dust, dpar = [], []
        for i in range(11):
            ob = _fx_ob(f"debu_ledak{i}", _fx_mesh("gumpal", i % 4, dm))
            ob.rotation_euler = (rng.uniform(0, 6.283), rng.uniform(0, 6.283), rng.uniform(0, 6.283))
            dust.append(ob)
            dpar.append((2 * math.pi * (i + rng.random()) / 11, rng.uniform(1.3, 2.0), rng.uniform(0.8, 1.25)))

        def st_dust(i, t):
            a, T, sz = dpar[i]
            u = (t - t0) / T
            if not 0.0 <= u < 1.0:
                return None
            r = (0.4 + 2.7 * (1 - (1 - u) ** 2.5)) * s
            return (Vector((c.x + math.cos(a) * r, c.y + math.sin(a) * r, 0.25 * s * (1 + 1.3 * u))),
                    s * sz * lerp(0.4, 1.1, u ** 0.6), 0.75 * min(1.0, u / 0.05) * (1 - u) ** 1.2)

        _emit(dust, st_dust, fps, nframes)
        scorch = _fx_ob("hangus", _fx_mesh("cakram", 0, fx_mat("#1b1917", glow=0.0, soft=0.0, alpha=0.62, cull=False)))

        def st_scorch(i, t):
            if t < t0:
                return None
            k = min(1.0, (t - t0) / 0.15)
            return Vector((c.x, c.y, 0.016)), (1.15 * s * k, 0.95 * s * k, 1.0), k

        _emit([scorch], st_scorch, fps, nframes)
    g = TANAH.get(tanah) or TANAH["tanah"]
    chunk_m = pbr(shade_hex(g.get("var") or g["base"], 0.55), "tanah")
    for i in range(16):
        ob = _fx_ob(f"serpih{i}", _fx_mesh("serpih", i % 3, chunk_m))
        ob.color = (1, 1, 1, 1)
        d = _dir(0.45)
        v0 = d * rng.uniform(4.5, 9.0) * s ** 0.5
        size = (rng.uniform(0.04, 0.12) * s, rng.uniform(0.04, 0.1) * s, rng.uniform(0.03, 0.08) * s)
        spin_v = Vector((rng.uniform(-9, 9), rng.uniform(-9, 9), rng.uniform(-9, 9)))
        disc = v0.z * v0.z + 2 * 9.8 * (c.z + 0.3 * s)
        t_land = (v0.z + math.sqrt(max(disc, 0.0))) / 9.8
        locs, scs, rots = [], [], []
        for f in range(nframes + 1):
            t = f / fps - t0
            if t < 0:
                locs.append((c.x, c.y, c.z))
                scs.append((1e-4, 1e-4, 1e-4))
                rots.append((0.0, 0.0, 0.0))
                continue
            tt = min(t, t_land)
            p = Vector((c.x, c.y, c.z + 0.3 * s)) + v0 * tt + Vector((0, 0, -4.9 * tt * tt))
            p.z = max(p.z, size[2] * 0.4)
            locs.append(tuple(p))
            scs.append(size)
            rots.append(tuple(spin_v * tt))
        _bake(ob, "location", locs)
        _bake(ob, "scale", scs)
        _bake(ob, "rotation_euler", rots)
    ld = bpy.data.lights.new("cahaya_ledakan", type="POINT")
    ld.color = (1.0, 0.62, 0.28)
    ld.shadow_soft_size = 0.6 * s
    try:
        ld.use_shadow = False
    except AttributeError:
        pass
    lo = bpy.data.objects.new("cahaya_ledakan", ld)
    COLL.objects.link(lo)
    lo.location = (c.x, c.y, c.z + 0.9 * s)
    _bake(ld, "energy", [0.0 if f / fps < t0 else 5200.0 * s * s * math.exp(-(f / fps - t0) / 0.16)
                         for f in range(nframes + 1)])


def fx_debu(e, fps, nframes, rng, tanah):
    """Kepulan debu rendah di atas tanah (pasukan berbaris, kendaraan lewat, bangunan runtuh, angin kencang)."""
    s = max(0.2, float(e.get("skala") or 1.0))
    t0, t1 = _times(e)
    src = _anchor(e)
    wind = L.get("angin", 1.0)
    T = 2.4
    dm = fx_mat(_ground_hex(tanah, 0.3), glow=0.14, soft=1.5, alpha=0.5)
    puffs, par = [], []
    for i in range(14):
        ob = _fx_ob(f"debu{i}", _fx_mesh("gumpal", i % 4, dm))
        ob.rotation_euler = (rng.uniform(0, 6.283), rng.uniform(0, 6.283), rng.uniform(0, 6.283))
        puffs.append(ob)
        a, r = rng.uniform(0, 6.283), 0.9 * s * math.sqrt(rng.random())
        par.append(((i + rng.random()) / 14, Vector((math.cos(a) * r, math.sin(a) * r, 0.0)), rng.uniform(0.75, 1.3)))

    def state(i, t):
        ph, off, sz = par[i]
        c = _cycle(t, t0, t1, T, ph)
        if c is None:
            return None
        tb, u = c
        p = src(tb) + off + Vector((0.3 * wind * T * u, 0.05 * wind * T * u, 0.25 * s + 0.7 * s * u))
        p.z = max(p.z, 0.15 * s)
        return p, lerp(0.3, 1.0, u ** 0.7) * s * sz, min(1.0, u / 0.15) * (1 - u) ** 1.1

    _emit(puffs, state, fps, nframes)


def fx_percikan(e, fps, nframes, rng, tanah):
    """Cipratan air pada detik `mulai` (sesuatu jatuh ke air, ombak menghantam): butiran air terlempar, semburan
    putih, dan riak melingkar yang melebar."""
    s = max(0.2, float(e.get("skala") or 1.0))
    t0 = float(e.get("mulai") or 0.0)
    c = _anchor(e)(t0)
    drop_m = fx_mat("#eaf4fb", glow=0.55, soft=0.0, alpha=0.95)
    for i in range(22):
        ob = _fx_ob(f"tetes{i}", _fx_mesh("bola", 0, drop_m))
        a, el = rng.uniform(0, 6.283), math.radians(rng.uniform(50, 86))
        sp = rng.uniform(2.6, 5.6) * s ** 0.5
        v0 = Vector((math.cos(a) * math.cos(el), math.sin(a) * math.cos(el), math.sin(el))) * sp
        r = rng.uniform(0.035, 0.08) * s

        def st(_i, t, v0=v0, r=r):
            tt = t - t0
            if tt < 0:
                return None
            p = c + v0 * tt + Vector((0, 0, -4.9 * tt * tt))
            return None if p.z < c.z - 0.05 else (p, r, 1.0)

        _emit([ob], st, fps, nframes)
    col_m = fx_mat("#f4f9fd", glow=0.5, soft=1.2, alpha=0.85)
    cols = [_fx_ob(f"sembur{i}", _fx_mesh("gumpal", i % 4, col_m)) for i in range(6)]
    cp = [(rng.uniform(0.8, 1.2), Vector((rng.uniform(-1, 1), rng.uniform(-1, 1), 0.0)) * 0.25 * s, rng.uniform(0.9, 1.3))
          for _ in cols]

    def st_col(i, t):
        k, off, T = cp[i]
        u = (t - t0) / T
        if not 0.0 <= u < 1.0:
            return None
        z = 1.5 * s * k * math.sin(math.pi * min(1.0, u * 1.15) * 0.62)
        return c + off * (1 + u) + Vector((0, 0, z)), (0.3 * s * (1 + u), 0.3 * s * (1 + u), 0.55 * s * (0.5 + u)), (1 - u) ** 1.2

    _emit(cols, st_col, fps, nframes)
    ring = _fx_ob("riak", _fx_mesh("cincin", 0, fx_mat("#f2f8fc", glow=0.5, soft=0.0, alpha=0.8, cull=False)))

    def st_ring(i, t):
        u = (t - t0) / 1.4
        if not 0.0 <= u < 1.0:
            return None
        k = (0.3 + 2.3 * u ** 0.7) * s
        return Vector((c.x, c.y, c.z + 0.05)), (k, k, 1.0), (1 - u) ** 1.5

    _emit([ring], st_ring, fps, nframes)


def fx_burung(e, fps, nframes, rng, tanah):
    """Kawanan burung terbang melintasi langit (formasi V, sayap mengepak). `di` = titik awal kawanan; terbang ke sisi
    layar yang berlawanan."""
    n = int(max(3, min(15, round(5 * float(e.get("skala") or 1.0)))))
    di = list(e.get("di") or [])
    x0 = float(di[0]) if len(di) > 0 else -24.0
    y0 = float(di[1]) if len(di) > 1 else 45.0
    z0 = float(di[2]) if len(di) > 2 and float(di[2]) > 2 else 11.0
    t0 = float(e.get("mulai") or 0.0)
    way = 1.0 if x0 <= 0 else -1.0
    speed = rng.uniform(6.5, 8.5)
    mat = pbr("#23252b", "cat")
    body_me = bpy.data.meshes.new("burung")
    bm = bm_sphere(0.17, 0.055, 0.055, 10, 6)
    bm.to_mesh(body_me)
    bm.free()
    body_me.materials.append(mat)
    wing_me = []
    for sgn in (1, -1):
        wb = bmesh.new()
        vs = [wb.verts.new(p) for p in ((0.07, 0, 0), (-0.09, 0, 0), (-0.06, sgn * 0.22, 0), (-0.02, sgn * 0.42, 0),
                                        (0.05, sgn * 0.2, 0))]
        wb.faces.new(vs if sgn > 0 else vs[::-1])
        me = bpy.data.meshes.new("sayap")
        wb.to_mesh(me)
        wb.free()
        me.materials.append(mat)
        wing_me.append(me)
    for i in range(n):
        row = (i + 1) // 2
        side = 1 if i % 2 else -1
        off = Vector((-way * row * 0.75 + rng.uniform(-0.15, 0.15), side * row * 0.7 + rng.uniform(-0.15, 0.15),
                      rng.uniform(-0.25, 0.25)))
        body = bpy.data.objects.new(f"burung{i}", body_me)
        COLL.objects.link(body)
        body.rotation_euler.z = 0.0 if way > 0 else math.pi
        ph, hz = rng.uniform(0, 6.283), rng.uniform(2.8, 3.6)
        locs = []
        for f in range(nframes + 1):
            t = f / fps - t0
            locs.append((x0 + off.x + way * speed * t, y0 + off.y + 0.6 * math.sin(0.4 * t + ph),
                         z0 + off.z + 0.18 * math.sin(2 * math.pi * hz * (f / fps) + ph + 1.2)))
        _bake(body, "location", locs)
        for sgn, me in zip((1, -1), wing_me):
            w = bpy.data.objects.new(f"sayap{i}", me)
            COLL.objects.link(w)
            w.parent = body
            _bake(w, "rotation_euler", [(sgn * math.radians(8 + 38 * math.sin(2 * math.pi * hz * (f / fps) + ph)), 0.0, 0.0)
                                        for f in range(nframes + 1)])
        for o in [body] + list(body.children):
            try:
                o.visible_shadow = False
            except AttributeError:
                pass


# ---- efek promosi: cahaya dan butiran DI SEKITAR produk. Produknya sendiri (gambar / model pengguna) tidak diubah:
# tidak dicerminkan, tidak diwarnai ulang, tidak digeser. Hanya dipakai film berjenis promosi (catalog.EFEK_PROMO).
def _cam_pos(t, fps):
    """Letak kamera pada detik t (dibaca dari kurva animasinya)."""
    cam = bpy.context.scene.camera
    p = list(cam.location)
    for fc in _fcurves(cam):
        if fc.data_path == "location":
            p[fc.array_index] = fc.evaluate(1 + t * fps)
    return Vector(p)


def _produk(e):
    """Benda `ikut` sebuah efek promosi -> (Thing, persegi gambar (W, H, z0, jenis) kalau benda itu papan gambar)."""
    th = THINGS.get(e.get("ikut") or "")
    if th is None:
        raise ValueError("benda `ikut` tidak ada di adegan ini")
    try:
        g = th.ob.get("_gbr")
        papan = (float(g[0]), float(g[1]), float(g[2]), str(th.ob["_gbr_jenis"])) if g is not None else None
    except Exception:   # noqa: BLE001
        papan = None
    return th, papan


def _tengah(th, t):
    """Titik tengah alas benda pada detik t (mengikuti gerak dan putarannya)."""
    t = max(0.0, t)
    m = th.mid(t)
    return Vector((m.x, m.y, th.state(t)[0].z))


def _jari(th):
    """Setengah lebar benda seperti yang tampak (lingkaran yang memuatnya)."""
    return max(0.5 * float(th.wc or 0.0), float(th.r), 0.08)


def _nyala(t, t0, t1, akhir, ramp=0.35):
    """Amplop 0..1 efek yang menyala dari t0 sampai t1: yang menyala sejak awal adegan / sampai akhir adegan tidak
    ikut meredup di ujung itu (adegan berikutnya menyambung tanpa kedip)."""
    if t < t0 - 1e-6 or t > t1 + ramp:
        return 0.0
    a = 1.0 if t0 <= 0.05 else smooth((t - t0) / ramp)
    b = 1.0 if t1 >= akhir - 0.05 else smooth(1.0 - (t - t1) / ramp)
    return max(0.0, min(a, b))


def kilau_mat(kind):
    """Lapisan kilau di atas papan gambar: pita cahaya miring yang HANYA menyala di atas gambarnya sendiri (alpha
    gambar itu menjadi batasnya), jadi guntingan produk berkilau tanpa kotak cahaya di sekelilingnya. Letak pita =
    saluran merah warna objek (0..1 = dari luar kiri sampai luar kanan), kekuatannya = alpha warna objek."""
    key = ("kilau", kind)
    if key in MATS:
        return MATS[key]
    m, nt = _new_mat(f"kilau {kind}")
    N, Lk = nt.nodes, nt.links.new

    def hitung(op, a, b=None, clamp=False):
        n = N.new("ShaderNodeMath")
        n.operation, n.use_clamp = op, clamp
        for k, v in enumerate((a, b)):
            if v is None:
                continue
            if isinstance(v, (int, float)):
                n.inputs[k].default_value = v
            else:
                Lk(v, n.inputs[k])
        return n.outputs[0]

    tex = N.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(str(GAMBAR[kind]["berkas"]), check_existing=True)
    tex.extension = "EXTEND"
    tc = N.new("ShaderNodeTexCoord")
    xyz = N.new("ShaderNodeSeparateXYZ")
    Lk(tc.outputs["UV"], xyz.inputs[0])
    c = hitung("DIVIDE", hitung("ADD", xyz.outputs["X"], hitung("MULTIPLY", xyz.outputs["Y"], 0.3)), 1.3)
    oi = N.new("ShaderNodeObjectInfo")
    rgb = N.new("ShaderNodeSeparateColor")
    Lk(oi.outputs["Color"], rgb.inputs[0])
    pos = hitung("ADD", hitung("MULTIPLY", rgb.outputs[0], 1.6), -0.3)
    d = hitung("ABSOLUTE", hitung("SUBTRACT", c, pos))
    mr = N.new("ShaderNodeMapRange")
    mr.clamp, mr.interpolation_type = True, "SMOOTHSTEP"
    mr.inputs["From Min"].default_value, mr.inputs["From Max"].default_value = 0.0, 0.12
    mr.inputs["To Min"].default_value, mr.inputs["To Max"].default_value = 1.0, 0.0
    Lk(d, mr.inputs["Value"])
    fac = hitung("MULTIPLY", hitung("MULTIPLY", mr.outputs["Result"], tex.outputs["Alpha"]),
                 hitung("MULTIPLY", oi.outputs["Alpha"], 0.55), clamp=True)
    em = N.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = (1.0, 0.97, 0.9, 1.0)
    em.inputs["Strength"].default_value = 1.15
    tr = N.new("ShaderNodeBsdfTransparent")
    ad = N.new("ShaderNodeAddShader")
    Lk(tr.outputs[0], ad.inputs[0])
    Lk(em.outputs[0], ad.inputs[1])
    mix = N.new("ShaderNodeMixShader")
    Lk(fac, mix.inputs[0])
    Lk(tr.outputs[0], mix.inputs[1])
    Lk(ad.outputs[0], mix.inputs[2])
    out = N.new("ShaderNodeOutputMaterial")
    Lk(mix.outputs[0], out.inputs["Surface"])
    for attr, val in (("surface_render_method", "BLENDED"), ("blend_method", "BLEND"), ("use_backface_culling", True),
                      ("use_transparency_overlap", True), ("show_transparent_back", True)):
        if hasattr(m, attr):
            try:
                setattr(m, attr, val)
            except (TypeError, AttributeError):
                pass
    MATS[key] = m
    return m


def _lampu(name, kind="SPOT"):
    ld = bpy.data.lights.new(name, type=kind)
    try:
        ld.use_shadow = False
    except AttributeError:
        pass
    lo = bpy.data.objects.new(name, ld)
    COLL.objects.link(lo)
    lo.rotation_mode = "QUATERNION"
    # Sejak Blender 4.4 data lampu memakai Action yang SAMA dengan objeknya (slot terpisah), dan _fcurves() hanya
    # melihat slot pertama: kurva `energy` tidak akan pernah terisi. Karena itu masing-masing diberi Action sendiri.
    for idb, tag in ((lo, "ob"), (ld, "data")):
        try:
            idb.animation_data_create()
            idb.animation_data.action = bpy.data.actions.new(f"{name}_{tag}")
        except Exception as ex:   # noqa: BLE001
            warn(f"lampu efek '{name}': Action tersendiri gagal dibuat: {ex!r}")
    return lo, ld


def _arah(rows):
    """Deret arah (Vector) -> deret kuaternion "sumbu -Z menunjuk ke arah itu" tanpa lompatan tanda."""
    out, prev = [], None
    for d in rows:
        q = d.to_track_quat("-Z", "Y")
        if prev is not None and q.dot(prev) < 0:
            q.negate()
        prev = q
        out.append((q.w, q.x, q.y, q.z))
    return out


def fx_kilau(e, fps, nframes, rng, tanah):
    """Kilau produk: seberkas cahaya menyapu permukaan benda berulang-ulang + bintang kecil berkelip di tepinya.
    Papan gambar: pita cahaya di atas gambarnya (dibatasi bentuk gambar itu sendiri). Benda 3D: lampu sorot sempit
    yang benar-benar menyapu permukaannya, jadi kilapnya adalah pantulan bahan aslinya."""
    th, papan = _produk(e)
    s = max(0.5, min(3.0, float(e.get("skala") or 1.0)))
    t0, t1 = _times(e)
    akhir = nframes / fps
    T, D = 2.6, 0.8                      # jarak antarsapuan, lama satu sapuan (detik)

    def sapuan(t):
        """-> u 0..1 selama sapuan berlangsung, selain itu None."""
        tk = t - (t0 + 0.3)
        if tk < 0 or t > t1:
            return None
        u = (tk % T) / D
        return u if u < 1.0 else None

    star = fx_mat("#fff4cf", glow=3.2, soft=0.0, alpha=1.0, lit=False, add=True, cull=False)
    n = max(4, min(16, int(round(7 * s))))
    par = [(rng.random(), rng.uniform(1.0, 1.9), rng.uniform(0, 6.283), rng.uniform(0.65, 1.2)) for _ in range(n)]
    life = 0.5
    if papan:
        W, H, z0, kind = papan
        bm = bmesh.new()
        uv = bm.loops.layers.uv.new("UVMap")
        face = bm.faces.new([bm.verts.new(c) for c in ((-W / 2, -0.004, z0), (W / 2, -0.004, z0), (W / 2, -0.004, z0 + H),
                                                       (-W / 2, -0.004, z0 + H))])
        for loop, st_ in zip(face.loops, ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))):
            loop[uv].uv = st_
        lap = make(th.ob.name + ".kilau", bm, kilau_mat(kind), th.ob, smooth_=False)
        try:
            lap.visible_shadow = False
        except AttributeError:
            pass
        rows = []
        for f in range(nframes + 1):
            u = sapuan(f / fps)
            rows.append((0.0, 1.0, 1.0, 0.0) if u is None else (u, 1.0, 1.0, math.sin(math.pi * u) ** 0.6))
        _bake(lap, "color", rows)
        besar = 0.075 * max(W, H) ** 0.7
        stars = []
        for i in range(n):
            ob = _fx_ob(f"kerlip{i}", _fx_mesh("bintang", 0, star))
            ob.parent = th.ob
            stars.append(ob)

        def kerlip(i, t):
            ph, Ti, _a, sz = par[i]
            c = _cycle(t, t0, t1, Ti, ph)
            if c is None or c[1] * Ti >= life:
                return None
            r2 = random.Random(int(c[0] * 1000) * 131 + i)
            if r2.random() < 0.7:        # di tepi kiri/kanan gambar
                x, z = r2.choice((-1, 1)) * W / 2 * r2.uniform(0.8, 1.05), z0 + H * r2.uniform(0.1, 0.98)
            else:                        # di tepi atas
                x, z = W * r2.uniform(-0.48, 0.48), z0 + H * r2.uniform(0.9, 1.03)
            return (x, -0.03, z), besar * sz * math.sin(math.pi * c[1] * Ti / life), 1.0

        _emit(stars, kerlip, fps, nframes, spin=lambda i, t: (0.0, 0.9 * t + par[i][2], 0.0))
        return
    # benda 3D (model pengguna, benda pustaka, benda rancangan): lampu sapu + kerlip di sisi yang menghadap kamera
    rad, h = _jari(th), float(th.h)
    cams = [_cam_pos(f / fps, fps) for f in range(nframes + 1)]
    Z = Vector((0.0, 0.0, 1.0))

    def rangka(f):
        """-> (tengah benda, arah ke kamera, arah kanan layar, jarak kamera) pada frame f."""
        c = _tengah(th, f / fps) + Z * (h * 0.5)
        ke = cams[min(f, nframes)] - c
        jarak = max(ke.length, 0.3)
        ke = ke / jarak
        kanan = Z.cross(ke)
        kanan = kanan.normalized() if kanan.length > 1e-4 else Vector((1.0, 0.0, 0.0))
        return c, ke, kanan, jarak

    lo, ld = _lampu("lampu_kilau")
    ld.color = (1.0, 0.97, 0.9)
    ld.spot_blend = 1.0
    try:                                 # kilap = pantulan: bagian baurnya dikecilkan supaya warna benda tidak memutih
        ld.diffuse_factor = 0.4
    except AttributeError:
        pass
    try:                                 # hanya bendanya yang disinari (bukan meja/alas/tanah di belakangnya)
        kol = bpy.data.collections.new("penerima_kilau")
        for o in [th.ob, *th.ob.children_recursive]:
            kol.objects.link(o)
        lo.light_linking.receiver_collection = kol
    except Exception as ex:   # noqa: BLE001
        info(f"kilau: lampu tidak bisa dibatasi ke bendanya saja ({ex!r})")
    locs, dirs, en, size = [], [], [], []
    for f in range(nframes + 1):
        c, ke, kanan, jarak = rangka(f)
        d = min(max(jarak * 0.6, 1.0), 6.0)
        pos = c + ke * d + Z * (0.35 * h + 0.3 * d)
        u = sapuan(f / fps)
        aim = c + kanan * lerp(-1.3 * rad, 1.3 * rad, u if u is not None else 0.5)
        locs.append(tuple(pos))
        dirs.append(aim - pos)
        size.append(2 * math.atan((0.42 * rad + 0.06) / max((aim - pos).length, 0.2)))
        en.append(0.0 if u is None else 140.0 * (aim - pos).length ** 2 * math.sin(math.pi * u) * th.state(f / fps)[3])
    _bake(lo, "location", locs)
    _bake(lo, "rotation_quaternion", _arah(dirs))
    _bake(ld, "energy", en)
    _bake(ld, "spot_size", size)
    besar = 0.06 * max(2 * rad, h) ** 0.85
    stars = [_fx_ob(f"kerlip{i}", _fx_mesh("bintang", 0, star)) for i in range(n)]

    def kerlip3(i, t):
        ph, Ti, _a, sz = par[i]
        c = _cycle(t, t0, t1, Ti, ph)
        if c is None or c[1] * Ti >= life:
            return None
        k = th.state(max(0.0, t))[3]
        if k < 0.3:
            return None
        r2 = random.Random(int(c[0] * 1000) * 131 + i)
        mid, ke, kanan, _j = rangka(min(nframes, int(round(t * fps))))
        p = mid + kanan * (r2.choice((-1, 1)) * rad * r2.uniform(0.55, 1.0)) + Z * (h * r2.uniform(-0.4, 0.5)) + ke * (rad * 0.6)
        return p, besar * sz * k * math.sin(math.pi * c[1] * Ti / life), 1.0

    _emit(stars, kerlip3, fps, nframes, spin=lambda i, t: (0.7 * t + par[i][2], 0.9 * t, 0.5 * t + i))


def fx_sorot(e, fps, nframes, rng, tanah):
    """Lampu sorot panggung: berkas-berkas cahaya dari tanah di BELAKANG benda menyapu langit pelan-pelan (seperti
    lampu malam peresmian), dan satu lampu sungguhan dari atas-depan menerangi benda serta tanah di bawahnya. Tidak
    ada berkas yang lewat di depan benda, jadi tampilan bendanya tidak ikut memutih."""
    th, _papan = _produk(e)
    s = max(0.5, min(3.0, float(e.get("skala") or 1.0)))
    t0, t1 = _times(e)
    akhir = nframes / fps
    rad, h = _jari(th), float(th.h)
    Z = Vector((0.0, 0.0, 1.0))
    cams = [_cam_pos(f / fps, fps) for f in range(nframes + 1)]

    def belakang(f):
        """-> (tengah alas benda, arah menjauhi kamera di bidang tanah, arah kanan layar) pada frame f."""
        c = _tengah(th, f / fps)
        d = Vector((c.x - cams[f].x, c.y - cams[f].y, 0.0))
        d = d.normalized() if d.length > 1e-3 else Vector((0.0, 1.0, 0.0))
        return c, d, Vector((d.y, -d.x, 0.0))

    beam = fx_mat("#fff1c2", glow=1.5, soft=1.5, alpha=0.34, lit=False, add=True, cull=False)
    kaki = [(-1.0, 0.0), (1.0, 0.0)] + ([(-2.1, 0.6), (2.1, 0.6)] if s >= 1.5 else [])
    panjang, buka = 9.0 + 2.5 * h, 0.075 * (0.85 + 0.15 * s)
    for j, (kx, ky) in enumerate(kaki):
        ph, hz = rng.uniform(0, 6.283), rng.uniform(0.11, 0.17)
        cone = _fx_ob(f"sorot{j}", _fx_mesh("kerucut", 0, beam))
        cone.rotation_mode = "QUATERNION"
        locs, dirs, scs, cols = [], [], [], []
        for f in range(nframes + 1):
            t = f / fps
            c, jauh, kanan = belakang(f)
            kakinya = c + kanan * (kx * (rad + 0.5)) + jauh * (rad + 1.8 + ky)
            miring = math.radians(-9.0 * (1 if kx > 0 else -1) + 15.0 * math.sin(2 * math.pi * hz * t + ph))
            d = (Z * math.cos(miring) - kanan * math.sin(miring) + jauh * 0.12).normalized()
            on = _nyala(t, t0, t1, akhir) * (0.92 + 0.08 * _noise(t, ph, 1.3))
            locs.append((kakinya.x, kakinya.y, c.z + 0.02))
            dirs.append(d)
            scs.append((panjang * buka, panjang * buka, panjang))
            cols.append((1.0, 1.0, 1.0, max(0.0, on)))
        _bake(cone, "location", locs)
        _bake(cone, "rotation_quaternion", _arah(dirs))
        _bake(cone, "scale", scs)
        _bake(cone, "color", cols)
    lo, ld = _lampu("lampu_sorot")     # lampu sungguhan: dari atas, sedikit di depan benda
    ld.color = (1.0, 0.95, 0.82)
    ld.spot_blend = 0.45
    locs, dirs, en, size = [], [], [], []
    lebar = max(1.3 * rad, 0.5) * (0.85 + 0.15 * s)
    daya = 80.0 if _papan else 22.0      # papan gambar tidak ikut tersinari (tampil apa adanya): hanya tanahnya
    for f in range(nframes + 1):
        t = f / fps
        c, jauh, _kanan = belakang(f)
        pos = c - jauh * (1.2 + 0.5 * h) + Z * max(4.0, 2.0 * h + 2.4)
        aim = c + Z * (0.45 * h)
        ln = (aim - pos).length
        locs.append(tuple(pos))
        dirs.append(aim - pos)
        en.append(daya * ln * ln * _nyala(t, t0, t1, akhir))
        size.append(2.2 * math.atan(lebar / ln))
    _bake(lo, "location", locs)
    _bake(lo, "rotation_quaternion", _arah(dirs))
    _bake(ld, "energy", en)
    _bake(ld, "spot_size", size)


def fx_sinar(e, fps, nframes, rng, tanah):
    """Semburat sinar keemasan yang berputar pelan tepat di BELAKANG benda (selalu menghadap kamera)."""
    th, papan = _produk(e)
    s = max(0.5, min(3.0, float(e.get("skala") or 1.0)))
    t0, t1 = _times(e)
    akhir = nframes / fps
    if papan:
        W, H, z0, _kind = papan
        holder, R, mid, back = th.ob, 0.95 * max(W, H) * s, z0 + H / 2, 0.13
    else:
        rad, h = _jari(th), float(th.h)
        holder = empty(f"sinar_{th.name}")
        c = holder.constraints.new("LOCKED_TRACK")
        c.target = bpy.context.scene.camera
        c.track_axis, c.lock_axis = "TRACK_NEGATIVE_Y", "LOCK_Z"
        _bake(holder, "location", [tuple(_tengah(th, f / fps)) for f in range(nframes + 1)])
        R, mid, back = 0.95 * max(2 * rad, h) * s, h / 2, rad + 0.12
    layers = ((_fx_mesh("sinar", 0, fx_mat("#ffd65c", glow=1.3, soft=0.0, alpha=0.4, lit=False, add=True, cull=False)), 0.22, 1.0, 0.0),
              (_fx_mesh("sinar", 1, fx_mat("#fff0b0", glow=1.2, soft=0.0, alpha=0.32, lit=False, add=True, cull=False)), -0.16, 1.0, 0.004),
              (_fx_mesh("cakram", 0, fx_mat("#fff3c9", glow=1.1, soft=0.0, alpha=0.24, lit=False, add=True, cull=False)), 0.0, 0.36, 0.008))
    seed = rng.uniform(0, 9)
    for j, (me, laju, kecil, geser) in enumerate(layers):
        ob = _fx_ob(f"sinar{j}", me)
        ob.parent = holder
        locs, rots, scs, cols = [], [], [], []
        for f in range(nframes + 1):
            t = f / fps
            on = _nyala(t, t0, t1, akhir, 0.45)
            u = 1.0 if t0 <= 0.05 else min(1.0, max(0.0, (t - t0) / 0.5))
            muncul = 1 + 2.70158 * (u - 1) ** 3 + 1.70158 * (u - 1) ** 2     # membesar dengan sedikit pantulan
            k = R * kecil * max(muncul, 1e-4) * (1.0 + 0.03 * math.sin(2 * math.pi * 0.5 * t + j))
            locs.append((0.0, back + geser, mid))
            rots.append((math.pi / 2, 0.0, 0.0) if j == 2 else (0.0, laju * t + j, 0.0))
            scs.append((k, k, k))
            cols.append((1.0, 1.0, 1.0, on * (0.86 + 0.14 * _noise(t, seed + j, 1.1))))
        _bake(ob, "location", locs)
        _bake(ob, "rotation_euler", rots)
        _bake(ob, "scale", scs)
        _bake(ob, "color", cols)


KONFETI = ("#ff3b5c", "#ffc93c", "#2ec4b6", "#4d7cff", "#ff8a3d", "#b05cff", "#ffffff")


def fx_konfeti(e, fps, nframes, rng, tanah):
    """Konfeti: pada detik `mulai` kertas warna-warni menyembur ke atas, lalu melayang turun sambil berputar dan
    tergeletak sebentar di tanah sebelum memudar."""
    s = max(0.3, min(4.0, float(e.get("skala") or 1.0)))
    t0 = float(e.get("mulai") or 0.0)
    th = THINGS.get(e.get("ikut") or "")
    di = list(e.get("di") or []) + [0.0, 0.0, 0.0]
    if th is not None:
        c = _tengah(th, t0)
        src = Vector((c.x + float(di[0]), c.y + float(di[1]), c.z + float(th.h) + 0.25 + float(di[2])))
        zg = c.z if c.z > 0.3 else 0.0
        kecil = min(1.0, max(0.35, max(float(th.h), 2 * _jari(th)) / 1.0))   # produk kecil dibidik dekat: helainya ikut kecil
    else:
        src = Vector((float(di[0]), float(di[1]), max(float(di[2]), 0.2)))
        zg, kecil = 0.0, 1.0
    n = min(170, int(70 * s ** 0.8))
    mats = [fx_mat(hx, glow=0.55, soft=0.0, alpha=1.0, lit=True, add=False, cull=False) for hx in KONFETI]
    k, dt = 1.5, 1.0 / fps
    pcs, par = [], []
    for i in range(n):
        pcs.append(_fx_ob(f"konfeti{i}", _fx_mesh("kertas", 0, mats[i % len(mats)])))
        a = rng.uniform(0, 6.283)
        vh, vz, vt = rng.uniform(0.4, 2.3) * s ** 0.6, rng.uniform(1.8, 4.0) * min(s, 2.0) ** 0.3, rng.uniform(0.9, 1.7)
        tunda = rng.uniform(0.0, 0.25)
        goyang = (rng.uniform(1.5, 3.2), rng.uniform(0, 6.283), rng.uniform(0.06, 0.16))
        putar = (rng.uniform(0, 6.283), rng.uniform(0, 6.283), rng.uniform(0, 6.283),
                 rng.uniform(-9, 9), rng.uniform(-9, 9), rng.uniform(-4, 4))
        tau = 0.0                           # kapan helai ini sampai di tanah
        while tau < 12.0:
            g = (1 - math.exp(-k * tau)) / k
            if tau > 0.3 and src.z + (vz + vt) * g - vt * tau <= zg + 0.012:
                break
            tau += dt
        par.append((a, vh, vz, vt, tunda, goyang, putar, tau, rng.uniform(0.06, 0.1) * s ** 0.15 * kecil))

    def umur(i, t):
        return t - t0 - par[i][4]

    def helai(i, t):
        a, vh, vz, vt, _tunda, (wf, pf, af), _putar, darat, besar = par[i]
        tau = umur(i, t)
        if tau < 0 or tau > darat + 1.6:
            return None
        te = min(tau, darat)
        g = (1 - math.exp(-k * te)) / k
        goy = af * math.sin(wf * te + pf) * (1 - math.exp(-te))
        p = Vector((src.x + math.cos(a) * vh * g + goy * math.sin(a), src.y + math.sin(a) * vh * g - goy * math.cos(a),
                    max(zg + 0.012, src.z + (vz + vt) * g - vt * te)))
        alpha = min(1.0, tau / 0.08) * (1.0 - smooth((tau - darat - 0.9) / 0.7))
        return p, besar, alpha

    def pusing(i, t):
        darat, (a0, b0, c0, wa, wb, wc) = par[i][7], par[i][6]
        tau = max(0.0, umur(i, t))
        if tau >= darat:
            return 0.0, 0.0, c0 + wc * darat
        return a0 + wa * tau, b0 + wb * tau, c0 + wc * tau

    _emit(pcs, helai, fps, nframes, spin=pusing)


EFEK = {"asap": fx_asap, "uap": lambda e, fps, n, rng, tanah: fx_asap(e, fps, n, rng, tanah, steam=True),
        "api": fx_api, "ledakan": fx_ledakan, "debu": fx_debu, "percikan": fx_percikan, "burung": fx_burung,
        "kilau": fx_kilau, "sorot": fx_sorot, "sinar": fx_sinar, "konfeti": fx_konfeti}


def build_effects(items, tanah, fps, nframes, seed):
    """Bangun semua `efek` adegan. Satu efek yang gagal dilewati (tidak boleh menggagalkan render)."""
    done = []
    for n, e in enumerate(items or []):
        fn = EFEK.get((e or {}).get("jenis"))
        if not fn:
            continue
        try:
            fn(e, fps, nframes, random.Random(seed * 31 + n * 101 + 7), tanah)
            done.append(e["jenis"])
        except Exception as ex:   # noqa: BLE001
            warn(f"efek '{e.get('jenis')}' gagal dibuat: {ex!r}")
    if done:
        info(f"efek: {', '.join(done)}")


# ================================================================== koreografi video produk studio (2.28)
# Hanya aktif kalau adegan STUDIO membawa kunci "koreo" (halaman Video Produk). Tanpa kunci itu tidak ada satu baris
# pun di bagian ini yang berjalan. Produknya sendiri tidak pernah diubah: hanya digerakkan, disinari dan dibidik.
#   koreo = {"produk": id aset produknya, "benih": angka,
#            "kamera": [{"mulai", "selesai", "target", "sudut", "sudut_akhir", "naik", "naik_akhir", "jarak",
#                        "jarak_akhir", "lensa", "angkat", "halus", "fokus", "peralihan"}],
#            "gerak":  [{"bagian", "jenis", "mulai", "selesai", "dari", "derajat", "tinggi", "jarak", "jeda"}],
#            "efek":   [{"jenis", "bagian", "mulai", "selesai", "warna", "kuat", "skala"}]}
# target / bagian = id aset yang ditempatkan K.pakai (semua salinannya), "produk", "bahan" (semua selain produk)
# atau "semua". Ukuran (jarak, tinggi) dalam kelipatan ukuran susunannya, jadi buah 5 cm dan lemari 2 m sama saja.
PEMAIN = []            # {"ob", "id", "kel", "akar"}: bagian yang bisa digerakkan sendiri-sendiri
KOREO_AKAR = [None]    # objek benda utamanya (alas + semua pemain)
KOREO_S = {}           # ukuran susunan saat diam: "lo", "hi", "U" (sisi terpanjang), "guncang" [(detik, kuat)]


def koreo_pemain(ob, nm, pid, K, tamu):
    """Bagian-bagian K.pakai dijadikan objek tersendiri (anak benda utamanya) supaya bisa digerakkan satu per satu.
    Benda tanpa K.pakai: benda itu sendiri satu-satunya pemain."""
    if KOREO_AKAR[0] is not None:      # hanya benda pertama adegan yang dikoreografikan
        return
    KOREO_AKAR[0] = ob
    for rec in K._pakai:
        its = tamu.get(rec["kel"]) or []
        if not its:
            continue
        piv = Vector(rec["poros"])
        for bm, _mat, _sm, _ln in its:
            move(bm, -piv.x, -piv.y, -piv.z)
        ch = make_merged(f"{nm}.tamu{rec['kel']}", its, parent=ob, loc=piv)
        PEMAIN.append(dict(ob=ch, id=rec["id"], kel=rec["kel"], akar=False))
    if not PEMAIN:
        PEMAIN.append(dict(ob=ob, id=pid, kel=0, akar=True))


def _kotak_dunia(obs):
    """Kotak pembatas (lo, hi) sekumpulan objek di ruang dunia."""
    import numpy as np
    lo, hi = Vector((1e9, 1e9, 1e9)), Vector((-1e9, -1e9, -1e9))
    for o in obs:
        if o.type != "MESH" or not len(o.data.vertices):
            continue
        co = np.empty(len(o.data.vertices) * 3, dtype=np.float32)
        o.data.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3)
        mn, mx = co.min(0), co.max(0)
        M = o.matrix_world
        for cx in (mn[0], mx[0]):
            for cy in (mn[1], mx[1]):
                for cz in (mn[2], mx[2]):
                    p = M @ Vector((float(cx), float(cy), float(cz)))
                    for k in range(3):
                        lo[k], hi[k] = min(lo[k], p[k]), max(hi[k], p[k])
    return lo, hi


def _koreo_produk():
    pid = str(KOREO.get("produk") or "")
    return pid if any(p["id"] == pid for p in PEMAIN) else (PEMAIN[0]["id"] if PEMAIN else "")


def _koreo_pilih(nama):
    """Pemain yang dimaksud `nama` (id aset, "produk", "bahan", "semua")."""
    nama, produk = str(nama or "semua"), _koreo_produk()
    if nama == "produk":
        nama = produk
    if nama == "bahan":
        ps = [p for p in PEMAIN if p["id"] != produk]
        return ps or list(PEMAIN)
    ps = [p for p in PEMAIN if p["id"] == nama]
    return ps or list(PEMAIN)


def _koreo_kotak(nama):
    """Kotak pembatas diam dari sasaran `nama`; "semua" (atau nama tak dikenal) = seluruh susunan dengan alasnya."""
    nama = str(nama or "semua")
    if nama == "produk":
        nama = _koreo_produk()
    if nama != "bahan" and not any(p["id"] == nama for p in PEMAIN):
        return KOREO_S["lo"].copy(), KOREO_S["hi"].copy()
    lo, hi = Vector((1e9, 1e9, 1e9)), Vector((-1e9, -1e9, -1e9))
    for p in _koreo_pilih(nama):
        for k in range(3):
            lo[k], hi[k] = min(lo[k], p["lo"][k]), max(hi[k], p["hi"][k])
    return lo, hi


def _angka_k(v, lo, hi, bawaan):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return bawaan
    if v != v:
        return bawaan
    return min(hi, max(lo, v))


def koreo_siap(fps, nframes):
    """Ukur susunan saat diam dan susun jadwal gerak tiap pemain (dipanggil setelah benda ditempatkan)."""
    akar = KOREO_AKAR[0]
    if akar is None:
        raise RuntimeError("adegan koreografi tidak punya benda rancangan (kode) untuk dibidik")
    bpy.context.view_layer.update()
    lo, hi = _kotak_dunia([akar, *akar.children_recursive])
    if lo.x > hi.x:
        lo, hi = Vector((-0.1, -0.1, 0.0)), Vector((0.1, 0.1, 0.2))
    KOREO_S.update(lo=lo, hi=hi, U=max(0.02, max(hi[k] - lo[k] for k in range(3))), guncang=[])
    for p in PEMAIN:
        ob = p["ob"]
        p["lo"], p["hi"] = _kotak_dunia([ob, *ob.children_recursive] if p["akar"] else [ob])
        if p["lo"].x > p["hi"].x:
            p["lo"], p["hi"] = lo.copy(), hi.copy()
        p["c"] = (p["lo"] + p["hi"]) / 2
        p["dasar"] = (ob.location.copy(), tuple(ob.rotation_euler), tuple(ob.scale))
        p["gerak"] = []
    U, dur = KOREO_S["U"], nframes / fps
    produk = _koreo_produk()
    pc = _koreo_kotak("produk")
    pc = (pc[0] + pc[1]) / 2
    benih = int(_angka_k(KOREO.get("benih"), 0, 1e6, 11))
    ARAH = {"kiri": (-1, 0, 0), "kanan": (1, 0, 0), "depan": (0, -1, 0), "belakang": (0, 1, 0), "atas": (0, 0, 1)}
    for n, g in enumerate(KOREO.get("gerak") or []):
        if not isinstance(g, dict):
            continue
        jenis = str(g.get("jenis") or "")
        if jenis not in ("jatuh", "terbang", "muncul", "putar", "ayun", "melayang", "pecah", "hilang", "denyut", "jalur"):
            continue
        s = _angka_k(g.get("mulai"), 0.0, dur, 0.0)
        e = _angka_k(g.get("selesai"), s + 0.15, dur + 30.0, s + 1.0)
        ps = sorted(_koreo_pilih(g.get("bagian")), key=lambda p: ((p["c"] - pc).length, p["kel"]))
        jeda = _angka_k(g.get("jeda"), 0.0, 1.0, 0.09 if jenis in ("jatuh", "terbang", "muncul", "hilang") else 0.0)
        for i, p in enumerate(ps):
            r = random.Random(benih * 131 + n * 17 + p["kel"] * 7)
            rec = dict(jenis=jenis, s=s + i * jeda, e=e + i * jeda, tanda=r.choice((-1.0, 1.0)))
            keluar = p["c"] - pc
            keluar.z = 0.0
            if jenis == "jatuh":
                rec["tinggi"] = _angka_k(g.get("tinggi"), 0.2, 4.0, 1.3) * U
                rec["miring"] = r.uniform(-0.22, 0.22)
                besar = max(p["hi"][k] - p["lo"][k] for k in range(3)) / U
                rec["guncang"] = (rec["s"] + 0.7 * (rec["e"] - rec["s"]), min(1.0, 0.35 + besar))
            elif jenis == "terbang":
                a = ARAH.get(str(g.get("dari") or ""))
                if a is None:   # otomatis: dari sisi tempatnya berada (produk: dari atas)
                    a = (keluar.normalized() if keluar.length > 0.02 * U else Vector((0.0, 0.0, 1.0)))
                rec["arah"] = Vector(a)
                rec["jarak"] = _angka_k(g.get("jarak"), 0.2, 5.0, 1.4) * U
                rec["putar"] = math.radians(_angka_k(g.get("derajat"), -1080.0, 1080.0, 200.0)) * rec["tanda"]
            elif jenis == "putar":
                rec["putar"] = math.radians(_angka_k(g.get("derajat"), -1440.0, 1440.0, 360.0))
            elif jenis == "ayun":
                rec["putar"] = math.radians(_angka_k(g.get("derajat"), -80.0, 80.0, 26.0))
            elif jenis == "melayang":
                rec["tinggi"] = _angka_k(g.get("tinggi"), 0.01, 1.5, 0.14) * U
            elif jenis == "jalur":    # jalur bebas: titik-titik kunci (detik, geseran, putaran, skala) dari sutradara
                rec["kunci"] = _jalur_kunci(g.get("kunci"), dur)
                if not rec["kunci"]:
                    continue
                rec["s"], rec["e"] = rec["kunci"][0][0] + i * jeda, rec["kunci"][-1][0] + i * jeda
                rec["kunci"] = [(k[0] + i * jeda,) + tuple(k[1:]) for k in rec["kunci"]]
            elif jenis == "pecah":
                a = keluar.normalized() if (keluar.length > 0.02 * U and p["id"] != produk) else Vector((0.0, 0.0, 0.0))
                rec["arah"] = (a + Vector((0.0, 0.0, 0.55 if a.length else 1.0))).normalized()
                rec["jarak"] = _angka_k(g.get("jarak"), 0.05, 2.5, 0.45) * U * (1.0 if a.length else 0.55)
                rec["putar"] = r.uniform(-0.6, 0.6)
            p["gerak"].append(rec)
    try:      # halaman Video Produk: sutradara perlu tahu benda apa saja yang bisa digerakkan dan di mana letaknya
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "pemain.json").write_text(json.dumps(
            {"lo": list(lo), "hi": list(hi),
             "pemain": [{"id": p["id"], "kel": p["kel"], "lo": list(p["lo"]), "hi": list(p["hi"])} for p in PEMAIN]}),
            encoding="utf-8")
    except OSError:
        pass
    for p in PEMAIN:
        p["gerak"].sort(key=lambda q: q["s"])
        sudah, bersih = False, []
        for q in p["gerak"]:      # satu pemain masuk SATU kali: perintah masuk berikutnya (mis. "semua terbang" sesudah
            if q["jenis"] in ("jatuh", "terbang", "muncul"):     # produknya jatuh) tidak membuatnya menghilang lagi
                if sudah:
                    continue
                sudah = True
            if q.get("guncang"):
                KOREO_S["guncang"].append(q["guncang"])
            bersih.append(q)
        p["gerak"] = bersih
        masuk = [q["s"] for q in p["gerak"] if q["jenis"] in ("jatuh", "terbang", "muncul")]
        p["masuk"] = min(masuk) if masuk else None
    info(f"koreografi: {len(PEMAIN)} pemain ({', '.join(sorted({p['id'] for p in PEMAIN}))}), susunan {U:.3f} m, "
         f"{sum(len(p['gerak']) for p in PEMAIN)} gerak")


def _pemain_keadaan(p, t, hanya=None):
    """(geser, putar xyz, skala xyz) pemain pada detik t terhadap tempat diamnya; None = belum tampil.
    hanya = jenis gerak yang dihitung (untuk kamera yang mengikuti benda melayang)."""
    if hanya is None and p["masuk"] is not None and t < p["masuk"] - 1e-6:
        return None
    off, rot, sk = Vector((0.0, 0.0, 0.0)), [0.0, 0.0, 0.0], [1.0, 1.0, 1.0]
    for g in p["gerak"]:
        if hanya is not None and g["jenis"] not in hanya:
            continue
        s, e = g["s"], g["e"]
        u = 0.0 if t <= s else 1.0 if t >= e else (t - s) / (e - s)
        j = g["jenis"]
        if j == "jatuh":
            tb = 0.7
            if u < tb:      # jatuh bebas, sedikit miring
                w = u / tb
                off.z += g["tinggi"] * (1 - w * w)
                rot[0] += g["miring"] * (1 - w)
            elif u < 1.0:   # mendarat: dua pantulan kecil yang meredam + sedikit memipih
                v = (u - tb) / (1 - tb)
                off.z += g["tinggi"] * 0.05 * abs(math.sin(2 * math.pi * v)) * (1 - v) ** 2
                q = math.exp(-(v / 0.16) ** 2)
                sk[2] *= 1 - 0.06 * q
                sk[0] *= 1 + 0.03 * q
                sk[1] *= 1 + 0.03 * q
        elif j == "terbang":
            k = (1 - u) ** 3
            off += g["arah"] * (g["jarak"] * k)
            if abs(g["arah"].z) < 0.5:
                off.z += 0.2 * g["jarak"] * k
            rot[2] += g["putar"] * k
            rot[0] += 0.5 * g["tanda"] * k
            m = smooth(u / 0.15)
            sk = [v * m for v in sk]
        elif j == "muncul":
            m = 0.0 if u <= 0 else 1 + 2.70158 * (u - 1) ** 3 + 1.70158 * (u - 1) ** 2
            sk = [v * m for v in sk]
        elif j == "putar":
            rot[2] += g["putar"] * smooth(u)
        elif j == "ayun":       # menoleh ke satu sisi, ke sisi lain, lalu kembali menghadap depan
            rot[2] += g["putar"] * 1.3 * math.sin(2 * math.pi * u) * math.sin(math.pi * u)
        elif j == "melayang" and 0.0 < u < 1.0:
            env = smooth(u / 0.22) * smooth((1 - u) / 0.22)
            tt = t - s
            off.z += g["tinggi"] * env * (1 + 0.12 * math.sin(2 * math.pi * 0.45 * tt))
            rot[2] += math.radians(9.0) * math.sin(2 * math.pi * 0.21 * tt) * env
            rot[0] += math.radians(4.0) * math.sin(2 * math.pi * 0.33 * tt + 1.0) * env
        elif j == "pecah" and 0.0 < u < 1.0:
            env = smooth(u / 0.3) * smooth((1 - u) / 0.3)
            off += g["arah"] * (g["jarak"] * env)
            rot[2] += g["putar"] * env
            rot[1] += 0.25 * g["tanda"] * env
        elif j == "hilang":
            m = 1 - smooth(u)
            sk = [v * m for v in sk]
        elif j == "denyut" and 0.0 < u < 1.0:
            m = 1 + 0.08 * math.sin(math.pi * u) ** 2
            sk = [v * m for v in sk]
        elif j == "jalur":
            o_, r_, s_ = _jalur_nilai(g["kunci"], t)
            off += o_
            for k in range(3):
                rot[k] += r_[k]
            sk = [v * s_ for v in sk]
    return off, rot, sk


def _jalur_kunci(kunci, dur):
    """Titik kunci jalur gerak bebas -> [(detik, Vector geseran, (rx, ry, rz) radian, skala)] urut waktu. Skala
    selalu SATU angka (semua sumbu sama: bentuk benda tidak pernah berubah) dan positif (tidak pernah dicerminkan)."""
    out = []
    for k in (kunci if isinstance(kunci, list) else [])[:120]:
        if not isinstance(k, dict):
            continue
        t = _angka_k(k.get("t"), 0.0, dur + 5.0, -1.0)
        if t < 0:
            continue
        g = k.get("geser") if isinstance(k.get("geser"), (list, tuple)) else [0.0, 0.0, 0.0]
        r = k.get("putar") if isinstance(k.get("putar"), (list, tuple)) else [0.0, 0.0, 0.0]
        g = [_angka_k(v, -50.0, 50.0, 0.0) for v in (list(g) + [0, 0, 0])[:3]]
        r = [math.radians(_angka_k(v, -7200.0, 7200.0, 0.0)) for v in (list(r) + [0, 0, 0])[:3]]
        out.append((t, Vector(g), tuple(r), _angka_k(k.get("skala"), 0.0001, 50.0, 1.0)))
    out.sort(key=lambda q: q[0])
    return out


def _catmull(p0, p1, p2, p3, u):
    u2, u3 = u * u, u * u * u
    return 0.5 * ((2 * p1) + (-p0 + p2) * u + (2 * p0 - 5 * p1 + 4 * p2 - p3) * u2 + (-p0 + 3 * p1 - 3 * p2 + p3) * u3)


def _jalur_nilai(kunci, t):
    """Nilai jalur bebas pada detik t: lengkung halus yang melewati semua titik kunci (Catmull-Rom), dan melambat
    lembut di titik pertama & terakhir. Sebelum titik pertama / sesudah titik terakhir: diam di nilai titik itu."""
    if t <= kunci[0][0] or len(kunci) == 1:
        k = kunci[0]
        return k[1].copy(), k[2], k[3]
    if t >= kunci[-1][0]:
        k = kunci[-1]
        return k[1].copy(), k[2], k[3]
    i = max(j for j in range(len(kunci) - 1) if kunci[j][0] <= t)
    a, b = kunci[i], kunci[i + 1]
    u = (t - a[0]) / max(b[0] - a[0], 1e-6)
    if len(kunci) == 2:                    # ujung jalur: mulai dan berhenti pelan
        u = smooth(u)
    elif i == 0:
        u = u * u * (2 - u)
    elif i == len(kunci) - 2:
        u = u * (1 + u - u * u)
    q0, q3 = kunci[max(0, i - 1)], kunci[min(len(kunci) - 1, i + 2)]
    off = Vector([_catmull(q0[1][k], a[1][k], b[1][k], q3[1][k], u) for k in range(3)])
    rot = tuple(_catmull(q0[2][k], a[2][k], b[2][k], q3[2][k], u) for k in range(3))
    s = max(0.0001, _catmull(q0[3], a[3], b[3], q3[3], u))
    return off, rot, s


def koreo_gerak(fps, nframes):
    """Animasikan tiap pemain menurut jadwalnya."""
    for p in PEMAIN:
        if not p["gerak"]:
            continue
        ob = p["ob"]
        l0, r0, s0 = p["dasar"]
        locs, rots, scs = [], [], []
        for f in range(nframes):
            st = _pemain_keadaan(p, f / fps)
            if st is None:
                locs.append(tuple(l0))
                rots.append(tuple(r0))
                scs.append((1e-4, 1e-4, 1e-4))
                continue
            off, rot, sk = st
            if not p["akar"]:      # anak benda utama: geseran dunia -> ruang induknya (induk hanya diputar di Z)
                M = ob.parent.matrix_world.to_3x3().inverted_safe()
                off = M @ off
            locs.append((l0[0] + off.x, l0[1] + off.y, l0[2] + off.z))
            rots.append((r0[0] + rot[0], r0[1] + rot[1], r0[2] + rot[2]))
            scs.append(tuple(max(1e-4, s0[k] * sk[k]) for k in range(3)))
        _bake(ob, "location", locs)
        _bake(ob, "rotation_euler", rots)
        _bake(ob, "scale", scs)


def _halus_k(u, cara):
    u = min(1.0, max(0.0, u))
    if cara == "lurus":
        return u
    if cara == "masuk":        # pelan lalu makin cepat
        return u * u * u
    if cara == "keluar":       # cepat lalu melambat
        return 1 - (1 - u) ** 3
    return smooth(u)


def _muat(lo, hi, az, el, lens):
    """Tengah kotak + jarak kamera supaya kotak itu tepat muat di layar dari arah (az, el)."""
    c = (lo + hi) / 2
    ke = Vector((math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el)))
    kanan = Vector((math.cos(az), math.sin(az), 0.0))
    atas = ke.cross(kanan)
    a = b = dep = 0.0
    for x in (lo.x, hi.x):
        for y in (lo.y, hi.y):
            for z in (lo.z, hi.z):
                d = Vector((x, y, z)) - c
                a, b, dep = max(a, abs(d.dot(kanan))), max(b, abs(d.dot(atas))), max(dep, d.dot(ke))
    d = max(a * 2 * lens / SENSOR_W, b * 2 * lens / SENSOR_H) * 1.06 + dep
    return c, max(d, 0.06), ke, kanan, atas


def koreo_track(fps, nframes):
    """Jalur kamera video produk: tiap bidikan mengitari / mendekati / menjauhi sasarannya."""
    dur = nframes / fps
    shots = []
    for sh in KOREO.get("kamera") or []:
        if isinstance(sh, dict):
            shots.append(dict(sh, _s=_angka_k(sh.get("mulai"), 0.0, dur, 0.0)))
    shots.sort(key=lambda q: q["_s"])
    if not shots:
        shots = [dict(_s=0.0, target="semua", sudut=-25, sudut_akhir=25, naik=14, jarak=1.0)]
    shots[0]["_s"] = 0.0
    for i, sh in enumerate(shots):
        sh["_e"] = shots[i + 1]["_s"] if i + 1 < len(shots) else dur
        sh["_e"] = max(sh["_e"], sh["_s"] + 1.0 / fps)
        a0 = _angka_k(sh.get("sudut"), -720.0, 720.0, 0.0)
        e0 = _angka_k(sh.get("naik"), -4.0, 85.0, 12.0)
        j0 = _angka_k(sh.get("jarak"), 0.25, 4.0, 1.0)
        sh["_az"] = (a0, _angka_k(sh.get("sudut_akhir"), -720.0, 720.0, a0))
        sh["_el"] = (e0, _angka_k(sh.get("naik_akhir"), -4.0, 85.0, e0))
        sh["_jr"] = (j0, _angka_k(sh.get("jarak_akhir"), 0.25, 4.0, j0))
        sh["_lens"] = _angka_k(sh.get("lensa"), 24.0, 135.0, 60.0)
        sh["_angkat"] = _angka_k(sh.get("angkat"), -0.6, 0.6, 0.0)
        sh["_fokus"] = _angka_k(sh.get("fokus"), 0.0, 1.0, 0.0)
        sh["_kotak"] = _koreo_kotak(sh.get("target"))
        nama = _koreo_produk() if str(sh.get("target") or "") == "produk" else str(sh.get("target") or "")
        sh["_ikut"] = [p for p in PEMAIN if p["id"] == nama]     # bidikan satu jenis benda: ikut kalau benda itu melayang
        sh["_luas"] = [] if sh["_ikut"] else list(PEMAIN)        # bidikan susunan: melebar kalau bendanya memencar
        sh["_sapu"] = i > 0 and str(sh.get("peralihan") or "") == "sapu"
        sh["_jalur"] = _kamera_kunci(sh.get("jalur"), sh["_s"], sh["_e"], sh["_lens"], sh["_fokus"])
    W = 0.3           # lama sapuan kamera di tiap sisi potongan (detik)
    track, cur = [], None
    for f in range(1, nframes + 1):
        t = (f - 1) / fps
        i = max(k for k, sh in enumerate(shots) if sh["_s"] <= t + 1e-9)
        sh = shots[i]
        if sh is not cur:
            if cur is not None:
                CUTS.add(f)
            cur = sh
        u = _halus_k((t - sh["_s"]) / max(sh["_e"] - sh["_s"], 1e-3), str(sh.get("halus") or ""))
        if sh["_jalur"]:     # jalur bebas: kamera melewati titik-titik kunci sutradara (posisi, arah pandang, lensa)
            cam, look, lens_, fok = _kamera_nilai(sh["_jalur"], lerp(sh["_s"], sh["_e"], u))
            d = max((cam - look).length, 1e-3)
            maju = (look - cam) / d
            kanan = maju.cross(Vector((0.0, 0.0, 1.0)))
            kanan = kanan.normalized() if kanan.length > 1e-4 else Vector((1.0, 0.0, 0.0))
            atas = kanan.cross(maju)
            for ts, kuat in KOREO_S.get("guncang") or []:
                if 0.0 <= t - ts < 0.9:
                    k = 0.0045 * kuat * d * math.exp(-(t - ts) / 0.2)
                    look = look + atas * (k * math.sin(24.0 * (t - ts))) + kanan * (0.4 * k * math.sin(17.0 * (t - ts) + 1.0))
            if PANG["lantai"]:
                cam.z = max(cam.z, max(PANG["lantai"]) + 0.01 * KOREO_S["U"])
            track.append((cam, look, lens_, fok))
            continue
        az = lerp(sh["_az"][0], sh["_az"][1], u)
        if sh["_sapu"] and t - sh["_s"] < W:                       # masuk: kamera masih menyapu, lalu berhenti
            az -= 46.0 * (1 - smooth((t - sh["_s"]) / W))
        if i + 1 < len(shots) and shots[i + 1]["_sapu"] and sh["_e"] - t <= W:   # keluar: kamera mulai menyapu
            az += 46.0 * (1 - smooth((sh["_e"] - t) / W))
        az, el = math.radians(az), math.radians(lerp(sh["_el"][0], sh["_el"][1], u))
        lo, hi = sh["_kotak"]
        if sh["_luas"]:
            lo, hi = lo.copy(), hi.copy()
            for p in sh["_luas"]:
                o = _pemain_keadaan(p, t, ("melayang", "pecah", "jalur"))[0]
                if o.length > 1e-7:
                    for k in range(3):
                        lo[k], hi[k] = min(lo[k], p["lo"][k] + o[k]), max(hi[k], p["hi"][k] + o[k])
        c, d, ke, kanan, atas = _muat(lo, hi, az, el, sh["_lens"])
        d *= lerp(sh["_jr"][0], sh["_jr"][1], u)
        look = c + Vector((0.0, 0.0, sh["_angkat"] * (hi.z - lo.z)))
        if sh["_ikut"]:
            geser = Vector((0.0, 0.0, 0.0))
            for p in sh["_ikut"]:
                geser += _pemain_keadaan(p, t, ("melayang", "pecah", "jalur"))[0]
            look = look + geser / len(sh["_ikut"])
        cam = look + ke * d
        # gambar tidak pernah benar-benar diam: napas halus
        cam = cam + kanan * (0.004 * d * math.sin(0.9 * t + 0.4)) + atas * (0.003 * d * math.sin(1.1 * t + 1.1))
        for ts, kuat in KOREO_S.get("guncang") or []:              # benda mendarat: kamera berguncang sesaat
            if 0.0 <= t - ts < 0.9:      # (ayunan pelan yang meredam: getaran cepat tampak patah-patah di video)
                k = 0.0045 * kuat * d * math.exp(-(t - ts) / 0.2)
                look = look + atas * (k * math.sin(24.0 * (t - ts))) + kanan * (0.4 * k * math.sin(17.0 * (t - ts) + 1.0))
        if BEBAS:      # panggung bebas: kamera tidak menembus lantai/air yang dibangun kode panggung
            if PANG["lantai"]:
                cam.z = max(cam.z, max(PANG["lantai"]) + 0.01 * KOREO_S["U"])
        else:
            cam.z = max(cam.z, (AIR_S["air"] + 0.03 * KOREO_S["U"]) if AIR_S else (0.012 * KOREO_S["U"] + 0.004))
        track.append((cam, look, sh["_lens"], sh["_fokus"]))
    return track


def _kamera_kunci(kunci, s, e, lens, fokus):
    """Titik kunci jalur kamera bebas -> [(detik, posisi, sasaran pandang, lensa, fokus)] di dalam bidikan [s, e]."""
    out = []
    for k in (kunci if isinstance(kunci, list) else [])[:60]:
        if not isinstance(k, dict):
            continue
        p, q = k.get("posisi"), k.get("lihat")
        if not (isinstance(p, (list, tuple)) and isinstance(q, (list, tuple)) and len(p) >= 3 and len(q) >= 3):
            continue
        t = _angka_k(k.get("t"), s, e, s)
        P_ = Vector([_angka_k(v, -500.0, 500.0, 0.0) for v in p[:3]])
        Q_ = Vector([_angka_k(v, -500.0, 500.0, 0.0) for v in q[:3]])
        if (P_ - Q_).length < 1e-4:
            continue
        out.append((t, P_, Q_, _angka_k(k.get("lensa"), 8.0, 400.0, lens), _angka_k(k.get("fokus"), 0.0, 1.0, fokus)))
    out.sort(key=lambda q: q[0])
    return out


def _kamera_nilai(kunci, t):
    """Kamera pada detik t di sepanjang jalur bebasnya (lengkung halus Catmull-Rom melewati semua titik kunci)."""
    if t <= kunci[0][0] or len(kunci) == 1:
        k = kunci[0]
        return k[1].copy(), k[2].copy(), k[3], k[4]
    if t >= kunci[-1][0]:
        k = kunci[-1]
        return k[1].copy(), k[2].copy(), k[3], k[4]
    i = max(j for j in range(len(kunci) - 1) if kunci[j][0] <= t)
    a, b = kunci[i], kunci[i + 1]
    u = (t - a[0]) / max(b[0] - a[0], 1e-6)
    q0, q3 = kunci[max(0, i - 1)], kunci[min(len(kunci) - 1, i + 2)]
    cam = Vector([_catmull(q0[1][k], a[1][k], b[1][k], q3[1][k], u) for k in range(3)])
    look = Vector([_catmull(q0[2][k], a[2][k], b[2][k], q3[2][k], u) for k in range(3)])
    return cam, look, lerp(a[3], b[3], smooth(u)), lerp(a[4], b[4], smooth(u))


# ---- efek video produk: seukuran produknya (bukan seukuran film), di tempat diam sasarannya
def _koreo_sasaran(e):
    lo, hi = _koreo_kotak(e.get("bagian") or "produk")
    c = (lo + hi) / 2
    return dict(lo=lo, hi=hi, c=c, alas=Vector((c.x, c.y, lo.z)), h=max(hi.z - lo.z, 1e-3),
                rad=max(0.5 * math.hypot(hi.x - lo.x, hi.y - lo.y), 1e-3),
                obs=[o for p in _koreo_pilih(e.get("bagian") or "produk")
                     for o in ([p["ob"], *p["ob"].children_recursive] if p["akar"] else [p["ob"]])])


def _koreo_waktu(e, dur, bawaan=2.0):
    t0 = _angka_k(e.get("mulai"), 0.0, dur, 0.0)
    return t0, _angka_k(e.get("selesai"), t0 + 0.2, dur + 5.0, min(dur, t0 + bawaan))


def _koreo_warna(e, bawaan):
    w = str(e.get("warna") or "")
    return w if re.fullmatch(r"#[0-9a-fA-F]{6}", w) else bawaan


def kx_mat(hex_, glow, bentuk, add=True, alpha=1.0, n=12, tajam=3.0, fase=0.0):
    """Bahan efek LEMBUT video produk: cakram datar yang bentuk cahayanya dihitung per piksel dari letaknya di bidang
    objek (jari-jari cakram = 1), jadi tidak ada tepi tajam sama sekali. bentuk "cincin" = pita melingkar yang memudar
    ke dalam dan ke luar; "sinar" = n berkas yang memudar ke ujung dan ke samping + inti berpendar; "titik" = butir
    cahaya yang memudar ke segala arah; "bintang" = butir cahaya + dua garis kilap tipis yang bersilang. Kepekatan =
    alpha warna objek (dianimasikan)."""
    key = ("kx", hex_, glow, bentuk, add, alpha, n, tajam, fase)
    if key in MATS:
        return MATS[key]
    m, nt = _new_mat(f"efek lembut {bentuk} {hex_}")
    N, Lk = nt.nodes, nt.links.new

    def M(op, a, b=None, clamp=False):
        nd = N.new("ShaderNodeMath")
        nd.operation, nd.use_clamp = op, clamp
        for i, v in enumerate((a, b)):
            if v is None:
                continue
            if isinstance(v, (int, float)):
                nd.inputs[i].default_value = float(v)
            else:
                Lk(v, nd.inputs[i])
        return nd.outputs[0]

    tc = N.new("ShaderNodeTexCoord")
    sp = N.new("ShaderNodeSeparateXYZ")
    Lk(tc.outputs["Object"], sp.inputs[0])
    x, y = sp.outputs["X"], sp.outputs["Z" if bentuk == "sinar" else "Y"]
    r = M("SQRT", M("ADD", M("MULTIPLY", x, x), M("MULTIPLY", y, y)))
    if bentuk == "cincin":
        d = M("DIVIDE", M("SUBTRACT", r, 0.78), 0.085)
        rupa = M("EXPONENT", M("MULTIPLY", M("MULTIPLY", d, d), -1.0))
    elif bentuk in ("titik", "bintang"):
        def gauss(v, lebar):
            q_ = M("DIVIDE", v, lebar)
            return M("EXPONENT", M("MULTIPLY", M("MULTIPLY", q_, q_), -1.0))

        rupa = M("ADD", gauss(r, 0.13), M("MULTIPLY", gauss(r, 0.4), 0.3))
        if bentuk == "bintang":
            silang = M("ADD", M("MULTIPLY", gauss(y, 0.022), gauss(x, 0.5)), M("MULTIPLY", gauss(x, 0.022), gauss(y, 0.5)))
            rupa = M("ADD", rupa, M("MULTIPLY", silang, 0.75))
        mr = N.new("ShaderNodeMapRange")
        mr.clamp = True
        mr.interpolation_type = "SMOOTHSTEP"
        mr.inputs["From Min"].default_value, mr.inputs["From Max"].default_value = 0.7, 1.0
        Lk(r, mr.inputs["Value"])
        rupa = M("MULTIPLY", rupa, M("SUBTRACT", 1.0, mr.outputs["Result"]), clamp=True)
    else:
        th = M("ARCTAN2", y, x)
        berkas = M("POWER", M("ADD", M("MULTIPLY", M("COSINE", M("ADD", M("MULTIPLY", th, float(n)), fase)), 0.5), 0.5), tajam)
        ragam = M("ADD", M("MULTIPLY", M("COSINE", M("ADD", M("MULTIPLY", th, float(max(2, n // 3))), fase * 1.7)), 0.3), 0.7)
        mr = N.new("ShaderNodeMapRange")
        mr.clamp = True
        mr.interpolation_type = "SMOOTHSTEP"
        mr.inputs["From Min"].default_value, mr.inputs["From Max"].default_value = 0.06, 1.0
        Lk(r, mr.inputs["Value"])
        ujung = M("POWER", M("SUBTRACT", 1.0, mr.outputs["Result"]), 1.7)
        q = M("DIVIDE", r, 0.2)
        inti = M("EXPONENT", M("MULTIPLY", M("MULTIPLY", q, q), -1.0))
        rupa = M("ADD", M("MULTIPLY", M("MULTIPLY", berkas, ragam), ujung), M("MULTIPLY", inti, 0.5), clamp=True)
    em = N.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = lin(hex_)
    em.inputs["Strength"].default_value = glow
    tr = N.new("ShaderNodeBsdfTransparent")
    body = em.outputs[0]
    if add:
        ad = N.new("ShaderNodeAddShader")
        Lk(tr.outputs[0], ad.inputs[0])
        Lk(em.outputs[0], ad.inputs[1])
        body = ad.outputs[0]
    oi = N.new("ShaderNodeObjectInfo")
    fac = M("MULTIPLY", M("MULTIPLY", oi.outputs["Alpha"], alpha), rupa, clamp=True)
    mix = N.new("ShaderNodeMixShader")
    Lk(fac, mix.inputs[0])
    Lk(tr.outputs[0], mix.inputs[1])
    Lk(body, mix.inputs[2])
    out = N.new("ShaderNodeOutputMaterial")
    Lk(mix.outputs[0], out.inputs["Surface"])
    for attr, val in (("surface_render_method", "BLENDED"), ("blend_method", "BLEND"), ("use_backface_culling", False),
                      ("use_transparency_overlap", True), ("show_transparent_back", True)):
        if hasattr(m, attr):
            try:
                setattr(m, attr, val)
            except (TypeError, AttributeError):
                pass
    MATS[key] = m
    return m


def _kx_cakram(mat, bidang="xy"):
    """Cakram datar berjari-jari 1 untuk kx_mat: bidang "xy" (rebah di lantai) atau "xz" (berdiri, menghadap -Y)."""
    key = ("kx_cakram", bidang, mat.name)
    if key in _FX_MESH:
        return _FX_MESH[key]
    bm = bmesh.new()
    bmesh.ops.create_circle(bm, cap_ends=True, cap_tris=True, segments=64, radius=1.0)
    if bidang == "xz":
        bm = rot(bm, x=math.pi / 2)
    me = bpy.data.meshes.new(f"fx_cakram_{bidang}")
    bm.normal_update()
    bm.to_mesh(me)
    bm.free()
    me.materials.append(mat)
    me.update()
    _FX_MESH[key] = me
    return me


def _kx_hadap(ob):
    """Cakram efek selalu menghadap kamera (butir cahaya terlihat bulat lembut dari sudut mana pun)."""
    ck = ob.constraints.new("COPY_ROTATION")
    ck.target = bpy.context.scene.camera
    return ob


def kx_kilau(e, fps, nframes, rng):
    """Kilau: lampu sempit menyapu permukaan sasaran berulang-ulang (kilapnya = pantulan bahan aslinya) + bintang
    kecil berkelip di tepinya."""
    S_ = _koreo_sasaran(e)
    dur = nframes / fps
    t0, t1 = _koreo_waktu(e, dur, 3.0)
    kuat = _angka_k(e.get("kuat"), 0.2, 3.0, 1.0)
    T, D = 1.9, 0.75
    rad, h, c = S_["rad"], S_["h"], S_["c"]
    cams = [_cam_pos(f / fps, fps) for f in range(nframes + 1)]
    Z = Vector((0.0, 0.0, 1.0))

    def sapuan(t):
        tk = t - t0
        if tk < 0 or t > t1:
            return None
        u = (tk % T) / D
        return u if u < 1.0 else None

    def rangka(f):
        ke = cams[min(f, nframes)] - c
        jarak = max(ke.length, 1e-3)
        ke = ke / jarak
        kanan = Z.cross(ke)
        kanan = kanan.normalized() if kanan.length > 1e-4 else Vector((1.0, 0.0, 0.0))
        return ke, kanan, jarak

    lo_, ld = _lampu("lampu_kilau_k")
    ld.color = lin(_koreo_warna(e, "#fff6e6"))[:3]
    ld.spot_blend = 1.0
    from mathutils import Quaternion
    lo_.scale = (0.24, 1.0, 1.0)             # kerucut pipih: bukan bulatan cahaya, melainkan pita yang menyapu
    miring = Quaternion((0.0, 0.0, 1.0), math.radians(-22.0))
    besar_k = max(h, 2 * rad)
    try:
        ld.diffuse_factor = 0.35
    except AttributeError:
        pass
    try:
        kol = bpy.data.collections.new("penerima_kilau_k")
        for o in S_["obs"]:
            kol.objects.link(o)
        lo_.light_linking.receiver_collection = kol
    except Exception as ex:   # noqa: BLE001
        info(f"kilau: lampu tidak bisa dibatasi ke sasarannya ({ex!r})")
    locs, dirs, en, size = [], [], [], []
    for f in range(nframes + 1):
        ke, kanan, jarak = rangka(f)
        d = max(jarak * 0.7, 3.0 * rad)
        pos = c + ke * d + Z * (0.3 * h + 0.25 * d)
        u = sapuan(f / fps)
        aim = c + kanan * lerp(-1.25 * rad, 1.25 * rad, u if u is not None else 0.5)
        ln = max((aim - pos).length, 1e-3)
        locs.append(tuple(pos))
        dirs.append(aim - pos)
        size.append(min(2.6, 2 * math.atan(0.8 * besar_k / ln)))
        en.append(0.0 if u is None else 50.0 * kuat * ln * ln * math.sin(math.pi * u) ** 2)
    _bake(lo_, "location", locs)
    _bake(lo_, "rotation_quaternion", [tuple(Quaternion(q) @ miring) for q in _arah(dirs)])
    _bake(ld, "energy", en)
    _bake(ld, "spot_size", size)
    star = kx_mat(_koreo_warna(e, "#fff4cf"), 3.0, "bintang")
    n = 7
    par = [(rng.random(), rng.uniform(1.0, 1.8), rng.uniform(0, 6.283), rng.uniform(0.6, 1.2)) for _ in range(n)]
    stars = [_kx_hadap(_fx_ob(f"kerlip_k{i}", _kx_cakram(star, "xy"))) for i in range(n)]
    besar, life = 0.115 * max(2 * rad, h), 0.9

    def kerlip(i, t):
        ph, Ti, _a, sz = par[i]
        cy = _cycle(t, t0, t1, Ti, ph)
        if cy is None or cy[1] * Ti >= life:
            return None
        r2 = random.Random(int(cy[0] * 1000) * 131 + i)
        ke, kanan, _j = rangka(min(nframes, int(round(t * fps))))
        p = c + kanan * (r2.choice((-1, 1)) * rad * r2.uniform(0.5, 1.0)) + Z * (h * r2.uniform(-0.4, 0.5)) + ke * (rad * 0.7)
        nyala = math.sin(math.pi * cy[1] * Ti / life) ** 2      # menyala dan padam pelan (tidak meletup)
        return p, besar * sz * (0.55 + 0.45 * nyala), nyala

    _emit(stars, kerlip, fps, nframes)


def kx_sinar(e, fps, nframes, rng):
    """Semburat sinar yang berputar pelan tepat di BELAKANG sasaran (selalu menghadap kamera)."""
    S_ = _koreo_sasaran(e)
    dur = nframes / fps
    t0, t1 = _koreo_waktu(e, dur, 3.0)
    s = _angka_k(e.get("skala"), 0.4, 3.0, 1.0)
    kuat = _angka_k(e.get("kuat"), 0.2, 3.0, 1.0)
    rad, h = S_["rad"], S_["h"]
    holder = empty("sinar_k")
    holder.location = S_["alas"]
    ck = holder.constraints.new("LOCKED_TRACK")
    ck.target = bpy.context.scene.camera
    ck.track_axis, ck.lock_axis = "TRACK_NEGATIVE_Y", "LOCK_Z"
    R, mid, back = 1.25 * max(2 * rad, h) * s, h * 0.55, rad * 1.05 + 0.02 * KOREO_S["U"]
    w1, w2 = _koreo_warna(e, "#ffd65c"), mix_hex(_koreo_warna(e, "#ffd65c"), "#ffffff", 0.55)
    gelap = lum(lin(L["horizon"])) < 0.3     # latar gelap: cahaya dijumlahkan (berpendar); latar terang: warna ditimpakan
    if gelap:
        bahan = lambda hx, a, n_, tj, fs: kx_mat(hx, 1.5 * kuat, "sinar", True, a, n_, tj, fs)   # noqa: E731
    else:
        bahan = lambda hx, a, n_, tj, fs: kx_mat(hx, 1.0, "sinar", False, min(1.0, a * 0.9 * kuat), n_, tj, fs)   # noqa: E731
    layers = ((_kx_cakram(bahan(w1, 0.6, 14, 3.4, 0.0), "xz"), 0.15, 1.0, 0.0),
              (_kx_cakram(bahan(w2, 0.5, 9, 2.2, 1.3), "xz"), -0.1, 0.82, 0.002))
    seed = rng.uniform(0, 9)
    for j, (me, laju, kecil, geser) in enumerate(layers):
        ob = _fx_ob(f"sinar_k{j}", me)
        ob.parent = holder
        locs, rots, scs, cols = [], [], [], []
        for f in range(nframes + 1):
            t = f / fps
            on = _nyala(t, t0, t1, dur, 0.8)
            u = 1.0 if t0 <= 0.05 else min(1.0, max(0.0, (t - t0) / 0.9))
            muncul = 0.55 + 0.45 * (1 - (1 - u) ** 3)          # membesar pelan sambil menyala (tanpa meletup)
            k = R * kecil * muncul * (1.0 + 0.03 * math.sin(2 * math.pi * 0.35 * t + j))
            locs.append((0.0, back + geser, mid))
            rots.append((0.0, laju * t + j, 0.0))
            scs.append((k, k, k))
            cols.append((1.0, 1.0, 1.0, on * (0.9 + 0.1 * _noise(t, seed + j, 0.6))))
        _bake(ob, "location", locs)
        _bake(ob, "rotation_euler", rots)
        _bake(ob, "scale", scs)
        _bake(ob, "color", cols)


def kx_sorot(e, fps, nframes, rng):
    """Lampu sorot panggung dari atas-depan: menerangi sasaran dan membuat lingkaran cahaya di lantai sekelilingnya.
    Paling terasa bersama efek "redup"."""
    S_ = _koreo_sasaran(e)
    dur = nframes / fps
    t0, t1 = _koreo_waktu(e, dur, 3.0)
    kuat = _angka_k(e.get("kuat"), 0.2, 4.0, 1.0)
    s = _angka_k(e.get("skala"), 0.5, 3.0, 1.0)
    rad, h, alas = S_["rad"], S_["h"], S_["alas"]
    lo_, ld = _lampu("lampu_sorot_k")
    ld.color = lin(_koreo_warna(e, "#fff3dc"))[:3]
    ld.spot_blend = 0.92
    try:
        ld.use_shadow = True
    except AttributeError:
        pass
    cams = [_cam_pos(f / fps, fps) for f in range(nframes + 1)]
    R = max(2 * rad, h)
    ph = rng.uniform(0, 6.283)
    locs, dirs, en, size = [], [], [], []
    for f in range(nframes + 1):
        t = f / fps
        d = Vector((cams[f].x - alas.x, cams[f].y - alas.y, 0.0))
        d = d.normalized() if d.length > 1e-3 else Vector((0.0, -1.0, 0.0))
        pos = alas + d * (1.1 * R) + Vector((0.0, 0.0, h + 3.2 * R))
        aim = alas + Vector((0.0, 0.0, 0.45 * h)) + Vector((d.y, -d.x, 0.0)) * (0.05 * R * math.sin(0.8 * t + ph))
        ln = (aim - pos).length
        locs.append(tuple(pos))
        dirs.append(aim - pos)
        en.append(55.0 * kuat * ln * ln * _nyala(t, t0, t1, dur, 0.9))
        size.append(2 * math.atan(1.15 * s * R / ln))
    _bake(lo_, "location", locs)
    _bake(lo_, "rotation_quaternion", _arah(dirs))
    _bake(ld, "energy", en)
    _bake(ld, "spot_size", size)
    try:
        ld.shadow_soft_size = 0.1 * R          # bayangan sorot bertepi lembut
    except AttributeError:
        pass


def kx_redup(e, fps, nframes, rng):
    """Seluruh lampu studio meredup (latar dan lantai ikut gelap bersama-sama), lalu menyala lagi."""
    dur = nframes / fps
    t0, t1 = _koreo_waktu(e, dur, 3.0)
    kuat = _angka_k(e.get("kuat"), 0.02, 0.9, 0.12)
    ramp = _angka_k(e.get("ramp"), 0.05, 3.0, 1.0)

    def k(t):
        a = 1.0 if t0 <= 0.02 else smooth((t - t0) / ramp)          # redup sejak awal video: tidak ada "menggelap"
        b = 1.0 if t1 >= dur - 0.02 else smooth((t1 - t) / ramp)
        return lerp(1.0, kuat, min(a, b))

    rows = [k(f / fps) for f in range(nframes + 1)]
    for ld in bpy.data.lights:
        if ld.name.startswith(("Matahari", "Depan", "Pengisi", "Tepi", "Atas", "Panggung")):
            try:
                ld.animation_data_create()
                ld.animation_data.action = bpy.data.actions.new(f"redup_{ld.name}")
                _bake(ld, "energy", [ld.energy * v for v in rows])
            except Exception as ex:   # noqa: BLE001
                warn(f"redup: lampu {ld.name} tidak bisa dianimasikan: {ex!r}")
    w = bpy.context.scene.world
    pohon = [(w.node_tree, "BACKGROUND")] if (w is not None and w.node_tree is not None) else []
    lantai = bpy.data.objects.get("Tanah")       # kabut jarak lantai ikut meredup (kalau tidak, cakrawalanya pita terang)
    for m in (lantai.data.materials if lantai is not None and lantai.type == "MESH" else []):
        if m is not None and m.node_tree is not None:
            pohon.append((m.node_tree, "EMISSION"))
    for nt, jenis in pohon:
        for nd in nt.nodes:
            if nd.type == jenis:
                try:
                    path = f'nodes["{nd.name}"].inputs[1].default_value'
                    _bake(nt, path, [nd.inputs[1].default_value * v for v in rows])
                except Exception as ex:   # noqa: BLE001
                    warn(f"redup: latar tidak bisa dianimasikan: {ex!r}")


def kx_konfeti(e, fps, nframes, rng):
    """Konfeti seukuran produk: menyembur dari atas sasaran, melayang turun sambil berputar, lalu memudar di lantai."""
    S_ = _koreo_sasaran(e)
    U = max(S_["h"], 2 * S_["rad"])        # semburannya seukuran sasaran, supaya tetap di dalam gambar
    t0 = _angka_k(e.get("mulai"), 0.0, nframes / fps, 0.0)
    s = _angka_k(e.get("skala"), 0.3, 3.0, 1.0)
    src = Vector((S_["c"].x, S_["c"].y, S_["hi"].z + 0.1 * U))
    n = min(160, int(80 * s ** 0.8))
    w = str(e.get("warna") or "")
    palet = [w, mix_hex(w, "#ffffff", 0.5), "#ffffff", "#ffd65c"] if re.fullmatch(r"#[0-9a-fA-F]{6}", w) else KONFETI
    mats = [fx_mat(hx, glow=0.6, soft=0.0, alpha=1.0, lit=True, add=False, cull=False) for hx in palet]
    k, dt = 1.6, 1.0 / fps
    pcs, par = [], []
    for i in range(n):
        pcs.append(_fx_ob(f"konfeti_k{i}", _fx_mesh("kertas", 0, mats[i % len(mats)])))
        a = rng.uniform(0, 6.283)
        vh, vz, vt = rng.uniform(0.3, 1.7) * U * s ** 0.5, rng.uniform(1.5, 3.2) * U, rng.uniform(0.6, 1.2) * U
        tunda = rng.uniform(0.0, 0.22)
        goy = (rng.uniform(1.5, 3.2), rng.uniform(0, 6.283), rng.uniform(0.05, 0.13) * U)
        putar = (rng.uniform(0, 6.283), rng.uniform(0, 6.283), rng.uniform(0, 6.283),
                 rng.uniform(-9, 9), rng.uniform(-9, 9), rng.uniform(-4, 4))
        tau = 0.0
        while tau < 12.0:
            g = (1 - math.exp(-k * tau)) / k
            if tau > 0.3 and src.z + (vz + vt) * g - vt * tau <= 0.004 * U:
                break
            tau += dt
        par.append((a, vh, vz, vt, tunda, goy, putar, tau, rng.uniform(0.045, 0.075) * U))

    def helai(i, t):
        a, vh, vz, vt, tunda, (wf, pf, af), _putar, darat, besar = par[i]
        tau = t - t0 - tunda
        if tau < 0 or tau > darat + 1.6:
            return None
        te = min(tau, darat)
        g = (1 - math.exp(-k * te)) / k
        gy = af * math.sin(wf * te + pf) * (1 - math.exp(-te))
        p = Vector((src.x + math.cos(a) * vh * g + gy * math.sin(a), src.y + math.sin(a) * vh * g - gy * math.cos(a),
                    max(0.004 * U, src.z + (vz + vt) * g - vt * te)))
        return p, besar, smooth(tau / 0.22) * (1.0 - smooth((tau - darat - 0.7) / 1.0))

    def pusing(i, t):
        darat, (a0, b0, c0, wa, wb, wc) = par[i][7], par[i][6]
        tau = max(0.0, t - t0 - par[i][4])
        if tau >= darat:
            return 0.0, 0.0, c0 + wc * darat
        return a0 + wa * tau, b0 + wb * tau, c0 + wc * tau

    _emit(pcs, helai, fps, nframes, spin=pusing)


def kx_kerlip(e, fps, nframes, rng):
    """Serbuk cahaya: butir-butir kecil berkelip yang melayang naik pelan di sekitar sasaran."""
    S_ = _koreo_sasaran(e)
    dur = nframes / fps
    t0, t1 = _koreo_waktu(e, dur, 4.0)
    s = _angka_k(e.get("skala"), 0.3, 3.0, 1.0)
    U, c = KOREO_S["U"], S_["c"]
    R, H = max(S_["rad"] * 1.5, 0.3 * U) * s ** 0.5, max(S_["h"] * 1.5, 0.4 * U)
    warna = _koreo_warna(e, "#ffe9a8")
    mat, mat_b = kx_mat(warna, 3.6, "titik"), kx_mat(warna, 3.6, "bintang")
    n = min(90, int(46 * s))
    obs = [_kx_hadap(_fx_ob(f"serbuk_k{i}", _kx_cakram(mat_b if i % 3 == 0 else mat, "xy"))) for i in range(n)]
    par = [(rng.random(), rng.uniform(1.6, 3.2), rng.uniform(0.5, 1.3)) for _ in range(n)]

    def butir(i, t):
        ph, Ti, sz = par[i]
        cy = _cycle(t, t0, t1, Ti, ph)
        if cy is None:
            return None
        r2 = random.Random(int(cy[0] * 1000) * 97 + i * 13)
        a, rr = r2.uniform(0, 6.283), R * math.sqrt(r2.uniform(0.08, 1.0))
        u = cy[1]
        p = Vector((c.x + rr * math.cos(a + 0.5 * u), c.y + rr * math.sin(a + 0.5 * u),
                    S_["lo"].z + H * (r2.uniform(0.0, 0.8) + 0.3 * u)))
        besar = (0.06 if i % 3 == 0 else 0.026) * U * sz
        return p, besar * (0.75 + 0.25 * math.sin(5.0 * t + i)), math.sin(math.pi * u) ** 2

    _emit(obs, butir, fps, nframes)


def kx_cincin(e, fps, nframes, rng):
    """Cincin cahaya di lantai yang melebar dari kaki sasaran lalu memudar (gelombang saat benda mendarat/muncul)."""
    S_ = _koreo_sasaran(e)
    t0 = _angka_k(e.get("mulai"), 0.0, nframes / fps, 0.0)
    s = _angka_k(e.get("skala"), 0.3, 3.0, 1.0)
    U = KOREO_S["U"]
    mat = kx_mat(_koreo_warna(e, "#fff0c0"), 2.4, "cincin")
    obs = [_fx_ob(f"cincin_k{i}", _kx_cakram(mat, "xy")) for i in range(2)]
    r0, r1 = S_["rad"] * 0.8, (S_["rad"] + 0.6 * U) * s
    alas = Vector((S_["alas"].x, S_["alas"].y, S_["lo"].z + 0.003 * U))

    def gelombang(i, t):
        u = (t - t0 - 0.24 * i) / 1.35
        if u < 0 or u > 1:
            return None
        r = lerp(r0, r1, 1 - (1 - u) ** 2.2) / 0.78        # pitanya ada di 0,78 jari-jari cakram
        return alas, (r, r, 1.0), smooth(u / 0.14) * (1 - u) ** 1.7 * (1.0 if i == 0 else 0.55)

    _emit(obs, gelombang, fps, nframes)


KX = {"kilau": kx_kilau, "sinar": kx_sinar, "sorot": kx_sorot, "redup": kx_redup, "konfeti": kx_konfeti,
      "kerlip": kx_kerlip, "cincin": kx_cincin}


def koreo_efek(fps, nframes, seed):
    """Bangun efek video produk. Satu efek yang gagal dilewati (tidak boleh menggagalkan render)."""
    done = []
    for n, e in enumerate(KOREO.get("efek") or []):
        fn = KX.get((e or {}).get("jenis")) if isinstance(e, dict) else None
        if not fn:
            continue
        if AIR and e.get("jenis") in ("cincin", "konfeti"):    # panggung air: tidak ada lantai untuk cincin cahaya
            info(f"efek '{e['jenis']}' dilewati di panggung air (airnya sendiri beriak)")   # dan konfeti
            continue
        try:
            fn(e, fps, nframes, random.Random(seed * 37 + n * 101 + 3))
            done.append(e["jenis"])
        except Exception as ex:   # noqa: BLE001
            warn(f"efek video produk '{e.get('jenis')}' gagal dibuat: {ex!r}")
    if done:
        info(f"efek video produk: {', '.join(done)}")
    ld = bpy.data.lights.get("Matahari")
    if ld is not None:     # pantulan lampu utama di permukaan mengilap (daging buah, kaca) diredam: saat kamera
        ld.specular_factor = 0.12   # mengitari benda, pantulan itu menjadi bercak putih menyilaukan yang muncul tiba-tiba


# ---- panggung "air" (2.31): podium bertingkat di air beriak, lampu studio lembut, bola-bola air bening melayang
def _air_M(nt):
    """Pembuat simpul Math singkat untuk rumus riak air di shader."""
    N, Lk = nt.nodes, nt.links.new

    def M(op, a, b=None):
        nd = N.new("ShaderNodeMath")
        nd.operation = op
        for i, v in enumerate((a, b)):
            if v is None:
                continue
            if isinstance(v, (int, float)):
                nd.inputs[i].default_value = float(v)
            else:
                Lk(v, nd.inputs[i])
        return nd.outputs[0]
    return M


def _air_silinder(nama, r, z0, z1, warna, kasar):
    """Satu tingkat podium: silinder licin bertepi tumpul (tutupnya datar, sisinya halus)."""
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=128, radius1=r, radius2=r, depth=z1 - z0)
    bmesh.ops.translate(bm, verts=bm.verts, vec=(0.0, 0.0, (z0 + z1) / 2))
    tepi = [e for e in bm.edges if len(e.link_faces) == 2
            and abs(e.link_faces[0].normal.z - e.link_faces[1].normal.z) > 0.5]
    bmesh.ops.bevel(bm, geom=tepi, offset=0.032 * r, segments=4, affect="EDGES", profile=0.5)
    bm.normal_update()
    for f in bm.faces:
        f.smooth = abs(f.normal.z) < 0.999
    m, nt = _new_mat(nama)
    sh = _principled(nt, kasar, 0.0, 0.5)
    sh.inputs["Base Color"].default_value = lin(warna)
    return make(nama, bm, _finish(m, nt, sh.outputs[0]), smooth_=False)


def air_panggung(fps, nframes):
    """Podium dua tingkat tepat di bawah susunan (puncaknya = alas susunan) yang berdiri di air luas; air beriak
    pelan terus-menerus dari kaki podium, dan riak besar menyebar tiap kali benda mendarat di podium."""
    lo, hi, U = KOREO_S["lo"], KOREO_S["hi"], KOREO_S["U"]
    pal = air_palet(L["mid"])
    c = Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, lo.z))
    r1 = 1.05 * 0.5 * math.hypot(hi.x - lo.x, hi.y - lo.y) + 0.1 * U
    r2, h1, h2 = 1.2 * r1, 0.2 * r1, 0.4 * r1
    atas, z_air = c.z, c.z - h1 - 0.5 * h2
    AIR_S.update(c=c, r=r1, r2=r2, atas=atas, air=z_air, S=max(2 * r2, hi.z - lo.z))
    a = _air_silinder("podium atas", r1, atas - h1, atas, pal["podium_atas"], 0.4)
    b = _air_silinder("podium bawah", r2, atas - h1 - h2, atas - h1, pal["podium_bawah"], 0.35)
    for ob in (a, b):
        ob.location = (c.x, c.y, 0.0)
    # air: bidang datar luas; riaknya dibuat di shader (tonjolan), jadi tetap halus di jarak berapa pun
    u_ = max(0.05, float((SPEC.get("lokasi") or {}).get("ukuran") or U))
    sisi = max(60.0 * AIR_S["S"], 50.0 * u_)
    _air_bidang(c, r1, r2, z_air, pal["air"], sisi)
    info(f"panggung air: podium {2 * r1:.3f} m, air {z_air:+.3f} m, {len(KOREO_S.get('guncang') or [])} riak pendaratan")


def _air_bidang(c, r1, r2, z_air, warna, sisi, riak=1.0):
    """Permukaan air luas di z_air: riak melingkar pelan dari jarak r2 di sekitar c (panjang gelombangnya mengikuti
    r1) + riak besar tiap kali benda mendarat + derau halus yang bergerak. riak = pengali tinggi riaknya."""
    fps, nframes = ANIM[1], ANIM[0]
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=sisi)
    m, nt = _new_mat("air panggung")
    N, Lk = nt.nodes, nt.links.new
    M = _air_M(nt)
    sh = _principled(nt, 0.035, 0.0, 0.5)
    sh.inputs["Base Color"].default_value = lin(warna)
    sh.inputs["IOR"].default_value = 1.33
    T = N.new("ShaderNodeValue")
    T.name = T.label = "waktu"
    tc = N.new("ShaderNodeTexCoord")
    sp = N.new("ShaderNodeSeparateXYZ")
    Lk(tc.outputs["Object"], sp.inputs[0])
    dx, dy = M("SUBTRACT", sp.outputs["X"], c.x), M("SUBTRACT", sp.outputs["Y"], c.y)
    r = M("SQRT", M("ADD", M("MULTIPLY", dx, dx), M("MULTIPLY", dy, dy)))
    rho = M("MAXIMUM", M("SUBTRACT", r, r2), 0.0)               # jarak dari tepi podium bawah
    t = T.outputs[0]
    # riak tetap: gelombang melingkar kecil yang terus menjauh dari podium dan melemah
    lam, A0, D0 = 0.36 * r1, 0.005 * r1 * riak, 3.6 * r1
    fasa = M("SUBTRACT", M("MULTIPLY", rho, 2 * math.pi / lam), M("MULTIPLY", t, 2 * math.pi * 1.2))
    lemah = M("EXPONENT", M("MULTIPLY", rho, -1.0 / D0))
    masuk = M("MINIMUM", M("DIVIDE", rho, 0.5 * lam), 1.0)
    h = M("MULTIPLY", M("MULTIPLY", M("SINE", fasa), lemah), M("MULTIPLY", masuk, A0))
    # riak pendaratan: paket gelombang yang menyebar dari podium lalu reda
    for ts, kuat in sorted(KOREO_S.get("guncang") or [])[:4]:
        dt = M("SUBTRACT", t, float(ts))
        ada = M("GREATER_THAN", dt, 0.0)
        muka = M("SUBTRACT", rho, M("MULTIPLY", M("MAXIMUM", dt, 0.0), 1.6 * r1))
        q = M("DIVIDE", muka, 0.55 * r1)
        amplop = M("EXPONENT", M("MULTIPLY", M("MULTIPLY", q, q), -1.0))
        reda = M("EXPONENT", M("MULTIPLY", M("MAXIMUM", dt, 0.0), -1.0 / 1.5))
        gel = M("SINE", M("MULTIPLY", muka, 2 * math.pi / (0.3 * r1)))
        A1 = 0.03 * r1 * min(1.0, max(0.3, float(kuat))) * riak
        h = M("ADD", h, M("MULTIPLY", M("MULTIPLY", M("MULTIPLY", gel, amplop), M("MULTIPLY", reda, ada)), A1))
    # permukaan tidak pernah licin sempurna: derau kecil yang bergerak pelan
    nz = N.new("ShaderNodeTexNoise")
    nz.noise_dimensions = "4D"
    nz.inputs["Scale"].default_value = 0.9 / r1
    nz.inputs["Detail"].default_value = 3.0
    Lk(tc.outputs["Object"], nz.inputs["Vector"])
    Lk(M("MULTIPLY", t, 0.25), nz.inputs["W"])
    h = M("ADD", h, M("MULTIPLY", M("SUBTRACT", nz.outputs["Fac"], 0.5), 0.005 * r1 * min(riak, 1.0)))
    bp = N.new("ShaderNodeBump")
    bp.inputs["Distance"].default_value = 1.0
    Lk(h, bp.inputs["Height"])
    Lk(bp.outputs["Normal"], sh.inputs["Normal"])
    ob = make("Tanah", bm, _finish(m, nt, sh.outputs[0]), smooth_=False)
    ob.location = (0.0, 0.0, z_air)
    _bake(nt, f'nodes["{T.name}"].outputs[0].default_value', [f / fps for f in range(nframes + 2)])
    return ob


def air_lampu():
    """Lampu studio panggung air: kotak cahaya besar kiri-depan-atas, dua lampu garis di belakang kiri & kanan
    (tepi produk dan bola air berkilau), satu lampu lebar dari atas. Jarak & kuatnya mengikuti ukuran panggung, jadi
    produk 10 cm dan susunan 50 cm sama terangnya."""
    c, S = AIR_S["c"], AIR_S["S"]
    k = float((SPEC.get("lokasi") or {}).get("terang", 1.0))
    aim = c + Vector((0.0, 0.0, 0.3 * (KOREO_S["hi"].z - KOREO_S["lo"].z)))
    for name, d, jarak, w, h, pw in (
            ("Depan utama", (-0.52, -0.6, 0.6), 4.4, 0.6, 0.6, 34.0),
            ("Tepi kanan", (0.8, 0.52, 0.3), 2.9, 0.17, 1.15, 27.0),
            ("Tepi kiri", (-0.86, 0.46, 0.24), 2.9, 0.17, 1.15, 19.0),
            ("Atas", (0.0, 0.1, 1.0), 3.4, 0.89, 0.89, 24.5)):
        D = jarak * S
        ld = bpy.data.lights.new(name, type="AREA")
        ld.shape = "RECTANGLE"
        ld.size, ld.size_y = w * D, h * D
        ld.energy = pw * D * D * k
        ob = bpy.data.objects.new(name, ld)
        COLL.objects.link(ob)
        dv = Vector(d).normalized()
        ob.location = aim + dv * D
        ob.rotation_mode = "QUATERNION"
        ob.rotation_quaternion = (-dv).to_track_quat("-Z", "Y")


def air_bola_mat(warna=None):
    """Bahan bola air: bening, membiaskan latar di belakangnya (bukan gelembung sabun), sedikit senada latar."""
    key = ("bola air", L["mid"]) if warna is None else ("bola air", L["mid"], warna)
    if key in MATS:
        return MATS[key]
    m, nt = _new_mat("bola air")
    sh = _principled(nt, 0.0, 0.0, 0.5)
    sh.inputs["Base Color"].default_value = lin(warna or air_palet(L["mid"])["bola"])
    sh.inputs["IOR"].default_value = 1.33
    sh.inputs["Transmission Weight"].default_value = 1.0
    for attr, val in (("surface_render_method", "DITHERED"), ("blend_method", "HASHED"),
                      ("use_raytrace_refraction", True), ("use_screen_refraction", True), ("thickness_mode", "SPHERE")):
        if hasattr(m, attr):
            try:
                setattr(m, attr, val)
            except (TypeError, AttributeError):
                pass
    MATS[key] = _finish(m, nt, sh.outputs[0])
    return MATS[key]


def _air_bola_mesh(warna=None):
    key = ("air_bola",) if warna is None else ("air_bola", warna)
    if key not in _FX_MESH:
        bm = bmesh.new()
        bmesh.ops.create_uvsphere(bm, u_segments=48, v_segments=32, radius=1.0)
        me = bpy.data.meshes.new("bola_air")
        bm.to_mesh(me)
        bm.free()
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
        me.materials.append(air_bola_mat(warna))
        me.update()
        _FX_MESH[key] = me
    return _FX_MESH[key]


def _air_bola(nama, warna=None):
    ob = bpy.data.objects.new(nama, _air_bola_mesh(warna))
    COLL.objects.link(ob)
    try:      # bola bening tidak menjatuhkan bayangan gelap di podium/produk
        ob.visible_shadow = False
    except AttributeError:
        pass
    return ob


def air_gelembung(track, fps, nframes, seed, jumlah=21, besar=1.0, warna=None):
    """Bola-bola air bening melayang pelan di sekeliling panggung (besar, sedang, kecil, beberapa dengan tetesan
    kecil yang menempel). Bola yang menutupi produk di bidikan mana pun, atau yang dilewati kamera, tidak dipakai:
    produknya selalu terlihat utuh."""
    rng = random.Random(seed * 53 + 7)
    lo, hi, c = KOREO_S["lo"], KOREO_S["hi"], AIR_S["c"]
    Hs = max(hi.z - lo.z, AIR_S["r"])
    plo, phi = _koreo_kotak("produk")
    pc = (plo + phi) / 2
    sudut = [Vector((x, y, z)) for x in (plo.x, phi.x) for y in (plo.y, phi.y) for z in (plo.z, phi.z)]
    Zv = Vector((0.0, 0.0, 1.0))
    layar_produk = {}

    def layar(fr, p):
        """Letak titik p di layar frame fr: (x, y dalam satuan setengah lebar/tinggi gambar, kedalaman)."""
        cam, look, lens = track[fr][0], track[fr][1], track[fr][2]
        maju = (look - cam).normalized()
        kanan = maju.cross(Zv)
        kanan = kanan.normalized() if kanan.length > 1e-4 else Vector((1.0, 0.0, 0.0))
        atas_ = kanan.cross(maju)
        v = p - cam
        dz = max(v.dot(maju), 1e-4)
        return v.dot(kanan) / dz * lens / (0.5 * SENSOR_W), v.dot(atas_) / dz * lens / (0.5 * SENSOR_H), dz, lens

    def kotak_produk(fr):
        """Persegi produk di layar frame fr (x0, x1, y0, y1) + kedalaman tengahnya."""
        if fr not in layar_produk:
            ps = [layar(fr, q) for q in sudut]
            layar_produk[fr] = (min(q[0] for q in ps), max(q[0] for q in ps), min(q[1] for q in ps),
                                max(q[1] for q in ps), layar(fr, pc)[2])
        return layar_produk[fr]

    def menutupi(fr, p, r, susut):
        """Apakah bola (p, r) di DEPAN produk dan lingkarannya di layar mengenai persegi produk (yang diperkecil
        `susut` dari tiap sisi; negatif = diperbesar)?"""
        x, y, dz, lens = layar(fr, p)
        x0, x1, y0, y1, dp = kotak_produk(fr)
        if dz > dp:
            return False
        rx, ry = r / dz * lens / (0.5 * SENSOR_W), r / dz * lens / (0.5 * SENSOR_H)
        mx, my = susut * (x1 - x0), susut * (y1 - y0)
        x0, x1, y0, y1 = x0 + mx, x1 - mx, y0 + my, y1 - my
        if x0 >= x1 or y0 >= y1:
            return False
        nx, ny = min(max(x, x0), x1), min(max(y, y0), y1)
        return ((x - nx) / rx) ** 2 + ((y - ny) / ry) ** 2 < 1.0
    dur = nframes / fps
    langkah = max(1, nframes // 90)
    mulai_akhir = max([0.0] + [_angka_k(sh.get("mulai"), 0.0, dur, 0.0) for sh in KOREO.get("kamera") or []
                               if isinstance(sh, dict)])
    akhir = min(max(1, int(round(mulai_akhir * fps))), max(1, int(round(nframes * 0.7))))   # bidikan penutup:
    dasar_z = AIR_S["air"] + 0.12 * Hs                                          # produk tidak tertutup sama sekali

    def jalan(par, t):
        x0, y0, z0, r, vz, ph, f = par
        return Vector((x0 + 0.04 * Hs * math.sin(0.5 * t * f + ph), y0 + 0.03 * Hs * math.sin(0.37 * t * f + 2 * ph),
                       z0 + vz * t + 0.05 * Hs * math.sin(0.42 * t * f + 3 * ph)))

    def aman(par):
        r = par[3]
        for fr in range(0, nframes + 1, langkah):
            t = fr / fps
            p = jalan(par, t)
            fr = min(fr, len(track) - 1)
            cam = track[fr][0]
            if (p - cam).length < 1.5 * r + 0.02 * Hs:          # kamera tidak pernah menembus bola
                return False
            # bidikan penutup: kemasan bersih sama sekali; bidikan lain: bagian tengahnya tidak pernah tertutup
            if menutupi(fr, p, r, -0.04 if fr >= akhir else 0.2):
                return False
            # tidak menyentuh susunan & podium
            if p.z - r < AIR_S["atas"] + 0.02 * Hs and math.hypot(p.x - c.x, p.y - c.y) < AIR_S["r2"] + r:
                return False
            if (lo.x - r < p.x < hi.x + r and lo.y - r < p.y < hi.y + r and p.z - r < hi.z + 0.05 * Hs):
                return False
        return True

    # bola diletakkan di tempat yang memang terlihat kamera: separuh untuk bidikan penutup, sisanya tersebar di
    # bidikan lain; ukurannya menurut besarnya di layar (bola besar, sedang, kecil), di depan maupun di belakang produk
    Z = Vector((0.0, 0.0, 1.0))
    semua_f = list(range(0, min(nframes, len(track)), max(1, langkah)))
    akhir_f = [f for f in semua_f if f >= akhir] or semua_f[-1:]
    jenis = [(0.075, 0.12)] * 5 + [(0.035, 0.06)] * 7 + [(0.012, 0.026)] * 9
    if jumlah != 21 or besar != 1.0:     # panggung bebas: banyak & besarnya dari rancangan (perbandingan tetap)
        nb, ns = max(0, round(jumlah * 5 / 21)), max(0, round(jumlah * 7 / 21))
        jenis = ([(0.075, 0.12)] * nb + [(0.035, 0.06)] * ns + [(0.012, 0.026)] * max(0, jumlah - nb - ns))
        jenis = [(a * besar, b * besar) for a, b in jenis]
    pakai, coba = [], 0
    for n_, (lo_r, hi_r) in enumerate(jenis):
        for _k in range(60):
            coba += 1
            fr = rng.choice(akhir_f if n_ % 2 == 0 else semua_f)
            cam, look, lens = track[fr][0], track[fr][1], track[fr][2]
            maju = look - cam
            D = max(maju.length, 1e-3)
            maju = maju / D
            kanan = maju.cross(Z)
            kanan = kanan.normalized() if kanan.length > 1e-4 else Vector((1.0, 0.0, 0.0))
            atas_ = kanan.cross(maju)
            d = D * rng.uniform(0.5, 2.2)
            hw, hh = d * 0.5 * SENSOR_W / lens, d * 0.5 * SENSOR_H / lens
            p = cam + maju * d + kanan * (rng.uniform(-1.0, 1.0) * hw) + atas_ * (rng.uniform(-0.95, 0.95) * hh)
            r = rng.uniform(lo_r, hi_r) * 2 * hh
            if p.z - r < dasar_z:
                continue
            par = (p.x, p.y, p.z, r, rng.uniform(-0.01, 0.03) * Hs, rng.uniform(0, 6.283), rng.uniform(0.8, 1.3))
            if any((Vector(par[:3]) - Vector(q[:3])).length < par[3] + q[3] + 0.3 * min(par[3], q[3]) for q in pakai):
                continue
            if aman(par):
                pakai.append(par)
                break
    bola = 0
    for i, par in enumerate(pakai):
        r, ph, f = par[3], par[5], par[6]
        tempel = i < 5 and rng.random() < 0.6          # tetesan kecil menempel di bola besar
        anak = []
        if tempel:
            a = rng.uniform(-2.6, -0.6)                # di bawah-samping bola induknya
            arah = Vector((math.cos(ph) * math.cos(a), math.sin(ph) * math.cos(a), math.sin(a)))
            anak.append((arah, rng.uniform(0.16, 0.24) * r))
        for j, ob in enumerate([_air_bola(f"bola_air{i}", warna)] + [_air_bola(f"bola_air{i}_{k}", warna)
                                                                      for k in range(len(anak))]):
            locs, scs = [], []
            for fr in range(nframes + 2):
                t = fr / fps
                p = jalan(par, t)
                if j == 0:     # bergoyang seperti air (sedikit memipih dan memanjang bergantian)
                    w = 0.025 * math.sin(2 * math.pi * 0.8 * f * t + ph)
                    locs.append(tuple(p))
                    scs.append((r * (1 + w), r * (1 + w), r * (1 - 1.6 * w)))
                else:
                    arah, rs = anak[j - 1]
                    q = p + arah * (r + 0.82 * rs) * (1 + 0.02 * math.sin(2.3 * t + ph))
                    locs.append(tuple(q))
                    scs.append((rs, rs, rs))
            _bake(ob, "location", locs)
            _bake(ob, "scale", scs)
            bola += 1
    info(f"panggung air: {bola} bola air melayang ({len(pakai)} tempat dari {coba} percobaan), {dur:.1f} dtk")


def kx_gelembung(e, fps, nframes, rng):
    """Gerombolan bola air bening berkumpul rapat mengelilingi sasaran, bergoyang, lalu memencar pelan sambil
    melayang naik dan pecah menghilang (seperti iklan serum: produknya muncul dari balik gelembung)."""
    S_ = _koreo_sasaran(e)
    dur = nframes / fps
    t0, t1 = _koreo_waktu(e, dur, 3.0)
    t1 = max(t1, t0 + 1.2)
    lo, hi, c = S_["lo"], S_["hi"], S_["c"]
    B = max(S_["h"], 2 * S_["rad"])
    R0 = 0.5 * (hi - lo).length
    n = 16
    par = []
    for i in range(n):            # titik-titik rata di permukaan bola (spiral Fibonacci), sedikit diacak
        z = 1 - 2 * (i + 0.5) / n
        a = i * 2.39996 + rng.uniform(-0.2, 0.2)
        k = math.sqrt(max(0.0, 1 - z * z))
        arah = Vector((k * math.cos(a), k * math.sin(a), 0.85 * z)).normalized()
        r = rng.uniform(0.08, 0.17) * B
        par.append((arah, r, rng.uniform(0, 6.283), rng.uniform(0.0, 0.18), rng.uniform(1.6, 2.6)))
    obs = [_air_bola(f"gelembung_k{i}") for i in range(n)]
    for ob in obs:
        ob.scale = (1e-4, 1e-4, 1e-4)
    for i, ob in enumerate(obs):
        arah, r, ph, tunda, jauh = par[i]
        locs, scs = [], []
        for fr in range(nframes + 2):
            t = fr / fps
            u = (t - t0 - tunda) / max(t1 - t0 - tunda, 0.3)
            if u < 0 or u > 1:
                locs.append(tuple(c))
                scs.append((1e-4, 1e-4, 1e-4))
                continue
            tumbuh = min(1.0, u * (t1 - t0) / 0.45)
            besar = 1 + 2.70158 * (tumbuh - 1) ** 3 + 1.70158 * (tumbuh - 1) ** 2      # muncul dengan sedikit melentur
            pencar = smooth((u - 0.35) / 0.65)
            pecah = 1.0 - smooth((u - 0.88) / 0.12)
            d = R0 + 0.92 * r + pencar * jauh * B
            p = c + arah * d + Vector((0.0, 0.0, 0.35 * B * pencar + 0.02 * B * math.sin(2.0 * t + ph)))
            w = 0.03 * math.sin(2 * math.pi * 1.1 * t + ph)
            s = r * besar * pecah
            locs.append(tuple(p))
            scs.append((max(1e-4, s * (1 + w)), max(1e-4, s * (1 + w)), max(1e-4, s * (1 - 1.6 * w))))
        _bake(ob, "location", locs)
        _bake(ob, "scale", scs)


KX["gelembung"] = kx_gelembung


# ---- panggung bebas (2.32): panggung video produk dirancang Claude sebagai KODE dari permintaan pengguna. Kode itu
# memanggil kotak alat `P` (di bawah) dan pemahat `K` (pahat.py), dibatasi kode_aman.py seperti kode benda. Mesin
# hanya menyediakan "kemampuan" realistisnya (air beriak, gelembung, podium, bahan, lampu, kabut, warna kamera);
# bentuk, warna, susunan dan gerak panggungnya sepenuhnya dari rancangan. Produknya sendiri tidak terjangkau kode ini.
P_KUAT = 30.0            # P.lampu kuat=1: seterang lampu utama studio (tetap sama di jarak berapa pun)
P_MAKS_OBJEK = 2500
P_MAKS_TITIK = 6000000


def panggung_dunia(bawah, tengah, atas, kuat=1.0, nama="Panggung"):
    """Dunia gradasi lembut (bawah di cakrawala, atas di langit-langit) yang dilihat kamera, dipantulkan lantai/air,
    dibiaskan benda bening, dan ikut menerangi adegan."""
    w = bpy.data.worlds.new(nama)
    bpy.context.scene.world = w
    w.use_nodes = True
    N, Lk = w.node_tree.nodes, w.node_tree.links.new
    N.clear()
    tc = N.new("ShaderNodeTexCoord")
    nrm = N.new("ShaderNodeVectorMath")
    nrm.operation = "NORMALIZE"
    Lk(tc.outputs["Generated"], nrm.inputs[0])
    sep = N.new("ShaderNodeSeparateXYZ")
    Lk(nrm.outputs["Vector"], sep.inputs[0])
    mr = N.new("ShaderNodeMapRange")
    mr.inputs["From Min"].default_value = -0.05
    mr.inputs["From Max"].default_value = 0.7
    Lk(sep.outputs["Z"], mr.inputs["Value"])
    ramp = N.new("ShaderNodeValToRGB")
    cr = ramp.color_ramp
    cr.elements[0].position, cr.elements[0].color = 0.0, lin(bawah)
    cr.elements[1].position, cr.elements[1].color = 1.0, lin(atas)
    cr.elements.new(0.35).color = lin(tengah)
    Lk(mr.outputs["Result"], ramp.inputs["Fac"])
    bg = N.new("ShaderNodeBackground")
    bg.inputs["Strength"].default_value = float(kuat)
    Lk(ramp.outputs["Color"], bg.inputs["Color"])
    out = N.new("ShaderNodeOutputWorld")
    Lk(bg.outputs[0], out.inputs["Surface"])
    return w


def _p_baris():
    """Nomor baris kode panggung yang sedang memanggil P (untuk pesan kesalahan)."""
    f = sys._getframe(1)
    while f is not None:
        if f.f_code.co_filename == "<panggung>":
            return f.f_lineno
        f = f.f_back
    return 0


def _p_hex(v, apa):
    v = str(v or "")
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", v):
        raise ValueError(f"{apa}: warna harus ditulis '#rrggbb' (bukan {v!r})")
    return v


def _p_num(v, lo, hi, apa):
    if isinstance(v, bool):
        raise ValueError(f"{apa}: harus angka")
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{apa}: harus angka (bukan {v!r})") from None
    if v != v:
        raise ValueError(f"{apa}: harus angka")
    return min(hi, max(lo, v))


def _p_vec(v, apa, n=3):
    if not isinstance(v, (list, tuple)) or len(v) < n:
        raise ValueError(f"{apa}: harus {n} angka, misalnya (0, 0, 0)")
    return tuple(_p_num(x, -1e4, 1e4, apa) for x in v[:n])


def _p_pijar(kuat):
    """Bahan bercahaya (panel lampu, neon, layar): warna per titik dari pemahat dipancarkan sekuat `kuat`."""
    key = ("p_pijar", round(float(kuat), 3))
    if key in MATS:
        return MATS[key]
    m, nt = _new_mat("panggung pijar")
    N, Lk = nt.nodes, nt.links.new
    vc = N.new("ShaderNodeVertexColor")
    vc.layer_name = "c"
    sh = _principled(nt, 0.4, 0.0, 0.5)
    Lk(vc.outputs["Color"], sh.inputs["Base Color"])
    if "Emission Color" in sh.inputs:
        Lk(vc.outputs["Color"], sh.inputs["Emission Color"])
        sh.inputs["Emission Strength"].default_value = float(kuat)
    MATS[key] = _finish(m, nt, sh.outputs[0])
    return MATS[key]


def _p_objek(nama, items, pusat=True):
    """Bagian-bagian (bmesh, bahan, halus) -> satu objek panggung; titik asalnya di tengah kotak pembatasnya, jadi
    berputar dan membesar di tempatnya sendiri."""
    lo, hi = Vector((1e9, 1e9, 1e9)), Vector((-1e9, -1e9, -1e9))
    for bm, _m, _s, _l in items:
        for v in bm.verts:
            for k in range(3):
                lo[k], hi[k] = min(lo[k], v.co[k]), max(hi[k], v.co[k])
    c = (lo + hi) / 2 if (pusat and lo.x <= hi.x) else Vector((0.0, 0.0, 0.0))
    if c.length > 0:
        for bm, _m, _s, _l in items:
            bmesh.ops.translate(bm, verts=bm.verts, vec=-c)
    return make_merged(nama, items, loc=c)


class Panggung:
    """Kotak alat `P` yang dipanggil kode panggung. Perintah dicatat dulu lalu dijalankan berurutan setelah kodenya
    selesai: latar & warna lebih dulu (bahan benda membutuhkannya), lalu benda, lampu dan gerak menurut urutan tulis."""

    def __init__(self, fps, nframes, K):
        lo, hi = KOREO_S["lo"], KOREO_S["hi"]
        self.U = round(float(KOREO_S["U"]), 5)
        self.lebar, self.dalam, self.tinggi = (round(float(hi[k] - lo[k]), 5) for k in range(3))
        self.alas, self.puncak = round(float(lo.z), 5), round(float(hi.z), 5)
        self.tengah = (round(float(lo.x + hi.x) / 2, 5), round(float(lo.y + hi.y) / 2, 5), round(float(lo.z), 5))
        self.durasi, self.fps = nframes / fps, fps
        self.pemain = []
        for p in PEMAIN:
            self.pemain.append({"id": p["id"], "tengah": tuple(round(float(v), 5) for v in p["c"]),
                                "ukuran": tuple(round(float(p["hi"][k] - p["lo"][k]), 5) for k in range(3)),
                                "alas": round(float(p["lo"].z), 5)})
        pl, ph = _koreo_kotak("produk")
        self.produk = {"id": _koreo_produk(), "tengah": tuple(round(float(v), 5) for v in (pl + ph) / 2),
                       "ukuran": tuple(round(float(ph[k] - pl[k]), 5) for k in range(3)), "alas": round(float(pl.z), 5)}
        self.mendarat = [round(float(ts), 3) for ts, _k in sorted(KOREO_S.get("guncang") or [])]
        self._antre, self._nama, self._obj, self._anim = [], set(), {}, {}
        self._fps, self._nf, self._K, self._n, self._titik = fps, nframes, K, 0, 0

    # ------------------------------------------------------------ pembantu
    def _catat(self, urut, fn):
        self._antre.append((urut, len(self._antre), _p_baris(), fn))

    def _beri_nama(self, nama, awal):
        self._n += 1
        nm = str(nama) if nama else f"{awal}{self._n}"
        if nm in self._nama:
            raise ValueError(f"nama '{nm}' sudah dipakai benda/lampu lain")
        self._nama.add(nm)
        return nm

    def campur(self, a, b, k=0.5):
        """Warna di antara a dan b (k 0 = a, 1 = b)."""
        return mix_hex(_p_hex(a, "P.campur"), _p_hex(b, "P.campur"), _p_num(k, 0.0, 1.0, "P.campur k"))

    # ------------------------------------------------------------ dunia
    def latar(self, bawah, atas=None, tengah=None, kuat=1.0, pudar=45.0):
        """Latar/langit gradasi: bawah = warna di cakrawala (lantai jauh memudar ke warna ini), tengah, atas."""
        bawah = _p_hex(bawah, "P.latar bawah")
        atas = _p_hex(atas, "P.latar atas") if atas else bawah
        tengah = _p_hex(tengah, "P.latar tengah") if tengah else mix_hex(bawah, atas, 0.5)
        kuat, pudar = _p_num(kuat, 0.0, 20.0, "P.latar kuat"), _p_num(pudar, 2.0, 2000.0, "P.latar pudar")

        def jalan():
            global FOG
            L.update(horizon=bawah, mid=tengah, top=atas, sky=kuat)
            FOG = (pudar * 0.27 * self.U, pudar * self.U, 1.0)
            panggung_dunia(bawah, tengah, atas, kuat)
        self._catat(0, jalan)

    def kabut(self, kepadatan=0.3, warna="#ffffff"):
        """Udara berkabut/berasap tipis: berkas lampu sorot terlihat di udara."""
        k, w = _p_num(kepadatan, 0.0, 5.0, "P.kabut kepadatan"), _p_hex(warna, "P.kabut warna")
        PANG["kabut"] = (k, w)

        def jalan():
            wd = bpy.context.scene.world
            if wd is None or wd.node_tree is None or k <= 0:
                return
            N, Lk = wd.node_tree.nodes, wd.node_tree.links.new
            out = next((n for n in N if n.type == "OUTPUT_WORLD"), None)
            vs = N.new("ShaderNodeVolumeScatter")
            vs.inputs["Color"].default_value = lin(w)
            vs.inputs["Density"].default_value = k * 0.08 / max(self.U, 0.01)
            if out is not None:
                Lk(vs.outputs[0], out.inputs["Volume"])
        self._catat(1, jalan)

    def tampilan(self, warna="agx_kuat", terang=0.0, pendar=1.0, vinyet=0.0, saturasi=1.0):
        """Warna seperti kamera: warna = agx_kuat | agx | agx_lembut | agx_datar | agx_tajam | filmic | standar |
        hitam_putih; terang = eksposur (-3..3); pendar = cahaya berpendar (0..3); vinyet 0..1; saturasi 0..2."""
        if str(warna) not in ("agx_kuat", "agx", "agx_lembut", "agx_datar", "agx_tajam", "filmic", "standar",
                              "hitam_putih"):
            raise ValueError(f"P.tampilan: warna '{warna}' tidak dikenal")
        PANG["tampilan"].update(warna=str(warna), terang=_p_num(terang, -4.0, 4.0, "P.tampilan terang"),
                                pendar=_p_num(pendar, 0.0, 4.0, "P.tampilan pendar"),
                                vinyet=_p_num(vinyet, 0.0, 1.0, "P.tampilan vinyet"),
                                saturasi=_p_num(saturasi, 0.0, 2.0, "P.tampilan saturasi"))

    def matahari(self, kuat=0.1, azimut=218.0, tinggi=56.0, warna="#ffffff", lembut=14.0):
        """Matahari/cahaya pengisi yang menyinari seluruh adegan sejajar (kuat 0 = mati)."""
        kuat = _p_num(kuat, 0.0, 50.0, "P.matahari kuat")
        az, el = _p_num(azimut, -720, 720, "P.matahari azimut"), _p_num(tinggi, -10, 90, "P.matahari tinggi")
        w, lb = _p_hex(warna, "P.matahari warna"), _p_num(lembut, 0.5, 90.0, "P.matahari lembut")

        def jalan():
            ob = bpy.data.objects.get("Matahari")
            if ob is None:
                return
            ob.data.energy = kuat * P_KUAT / math.pi
            ob.data.color = lin(w)[:3]
            ob.data.angle = math.radians(lb)
            e, a = math.radians(el), math.radians(az)
            d = Vector((math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), math.sin(e)))
            ob.rotation_mode = "QUATERNION"
            ob.rotation_quaternion = (-d).to_track_quat("-Z", "Y")
        self._catat(1, jalan)

    # ------------------------------------------------------------ permukaan
    def lantai(self, warna="#d8d8d8", bahan="cat", z=None, kilap=None, bintik=None, skala_bintik=40.0):
        """Lantai datar tak berujung di ketinggian z (bawaan: alas susunan), memudar ke warna latar di kejauhan."""
        w = _p_hex(warna, "P.lantai warna")
        if str(bahan) not in BAHAN:
            raise ValueError(f"P.lantai: bahan '{bahan}' tidak dikenal")
        zz = self.alas if z is None else _p_num(z, -1e3, 1e3, "P.lantai z")
        kl = None if kilap is None else _p_num(kilap, 0.0, 1.0, "P.lantai kilap")
        bt = _p_hex(bintik, "P.lantai bintik") if bintik else None
        sk = _p_num(skala_bintik, 1.0, 5000.0, "P.lantai skala_bintik")
        PANG["lantai"].append(zz)

        def jalan():
            bm = bmesh.new()
            sisi = max(400.0 * self.U, 60.0)
            bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=sisi)
            lay = bm.verts.layers.float_color.new("c")
            c = alb(w)
            for v in bm.verts:
                v[lay] = (c[0], c[1], c[2], 1.0)
            ob = make("Tanah", bm, rinci(str(bahan), kl, bt, sk), smooth_=False)
            ob.location = (0.0, 0.0, zz)
        self._catat(1, jalan)

    def air(self, z=None, warna=None, riak=1.0, pusat=None, mulai=None):
        """Permukaan air luas di ketinggian z: beriak pelan dari `pusat` (bawaan: tengah susunan) mulai jarak `mulai`
        (bawaan: tepi podium), dan beriak besar tiap kali benda mendarat."""
        zz = (self.alas - 0.2 * self.U) if z is None else _p_num(z, -1e3, 1e3, "P.air z")
        w = _p_hex(warna, "P.air warna") if warna else None
        rk = _p_num(riak, 0.0, 6.0, "P.air riak")
        pc = _p_vec(pusat, "P.air pusat", 2) if pusat is not None else None
        mu = None if mulai is None else _p_num(mulai, 0.0, 1e3, "P.air mulai")
        PANG["lantai"].append(zz)

        def jalan():
            pod = PANG.get("podium")
            c = Vector((pc[0], pc[1], zz)) if pc else (pod[0].copy() if pod else Vector(self.tengah))
            r1 = pod[1] if pod else 0.525 * math.hypot(self.lebar, self.dalam) + 0.1 * self.U
            r2 = mu if mu is not None else (pod[2] if pod else 1.2 * r1)
            _air_bidang(c, r1, r2, zz, w or mix_hex(L["mid"], "#000000", 0.62), max(400.0 * self.U, 60.0), rk)
        self._catat(1, jalan)

    def podium(self, tingkat=None, warna="#eeeeee", bahan="cat", kilap=None, bentuk="bulat", x=None, y=None, z=None,
               tepi=0.032, nama=None):
        """Podium bertingkat tepat di bawah susunan: tingkat = [(jari_jari atau setengah_lebar, tebal), ...] dari atas
        ke bawah; puncaknya di z (bawaan: alas susunan). warna = satu warna atau satu per tingkat."""
        if str(bentuk) not in ("bulat", "kotak", "segi6", "segi8"):
            raise ValueError(f"P.podium: bentuk '{bentuk}' tidak dikenal (bulat, kotak, segi6, segi8)")
        if str(bahan) not in BAHAN:
            raise ValueError(f"P.podium: bahan '{bahan}' tidak dikenal")
        r1 = 0.525 * math.hypot(self.lebar, self.dalam) + 0.1 * self.U
        tk = tingkat if tingkat is not None else [(r1, 0.2 * r1), (1.2 * r1, 0.4 * r1)]
        if not isinstance(tk, (list, tuple)) or not tk:
            raise ValueError("P.podium: tingkat harus daftar [(jari_jari, tebal), ...]")
        tk = [_p_vec(q, "P.podium tingkat", 2) for q in tk][:12]
        tk = [(max(1e-3, a), max(1e-3, b)) for a, b in tk]
        ws = [_p_hex(q, "P.podium warna") for q in (warna if isinstance(warna, (list, tuple)) else [warna])]
        kl = None if kilap is None else _p_num(kilap, 0.0, 1.0, "P.podium kilap")
        cx = self.tengah[0] if x is None else _p_num(x, -1e3, 1e3, "P.podium x")
        cy = self.tengah[1] if y is None else _p_num(y, -1e3, 1e3, "P.podium y")
        top = self.alas if z is None else _p_num(z, -1e3, 1e3, "P.podium z")
        tp = _p_num(tepi, 0.0, 0.3, "P.podium tepi")
        nm = self._beri_nama(nama, "podium")
        PANG["podium"] = (Vector((cx, cy, top)), tk[0][0], max(a for a, _b in tk), top, top - sum(b for _a, b in tk))

        def jalan():
            items, zt = [], top
            seg = {"bulat": 128, "kotak": 4, "segi6": 6, "segi8": 8}[str(bentuk)]
            for i, (r, t) in enumerate(tk):
                bm = bmesh.new()
                rr = r * (math.sqrt(2.0) if seg == 4 else 1.0)
                bmesh.ops.create_cone(bm, cap_ends=True, segments=seg, radius1=rr, radius2=rr, depth=t)
                if seg == 4:
                    bmesh.ops.rotate(bm, verts=bm.verts, cent=(0, 0, 0), matrix=Matrix.Rotation(math.pi / 4, 3, "Z"))
                bmesh.ops.translate(bm, verts=bm.verts, vec=(cx, cy, zt - t / 2))
                if tp > 0:
                    tepi_ = [e for e in bm.edges if len(e.link_faces) == 2
                             and abs(e.link_faces[0].normal.z - e.link_faces[1].normal.z) > 0.5]
                    bmesh.ops.bevel(bm, geom=tepi_, offset=tp * min(r, 2 * t), segments=4, affect="EDGES", profile=0.5)
                bm.normal_update()
                for f in bm.faces:
                    f.smooth = abs(f.normal.z) < 0.999 and seg > 8
                lay = bm.verts.layers.float_color.new("c")
                c = alb(ws[min(i, len(ws) - 1)])
                for v in bm.verts:
                    v[lay] = (c[0], c[1], c[2], 1.0)
                items.append((bm, rinci(str(bahan), kl), False, 0.0))
                zt -= t
            for bm, _m, _s, _l in items:
                for f in bm.faces:
                    f.smooth = abs(f.normal.z) < 0.999 and seg > 8
            self._obj[nm] = _p_objek(nm, items)
        self._catat(1, jalan)
        return nm

    # ------------------------------------------------------------ benda
    def benda(self, bentuk, bahan="cat", warna="#888888", kilap=None, bintik=None, skala_bintik=40.0, pijar=0.0,
              bayangan=True, nama=None):
        """Bentuk buatan K (K.kotak, K.putar, K.lebur, ...) yang sudah ditempatkan -> benda panggung. Mengembalikan
        namanya (untuk P.gerak / P.goyang / P.putar_terus)."""
        bs = pahat._flat([bentuk])
        if not bs:
            raise ValueError("P.benda: bentuk kosong (buat dulu dengan K.bola, K.kotak, K.putar, ...)")
        if any(getattr(b, "_gambar", None) for b in bs):
            raise ValueError("P.benda: lembar bergambar (K.gambar) tidak dipakai di panggung")
        if str(bahan) not in BAHAN:
            raise ValueError(f"P.benda: bahan '{bahan}' tidak dikenal")
        w = _p_hex(warna, "P.benda warna")
        kl = None if kilap is None else _p_num(kilap, 0.0, 1.0, "P.benda kilap")
        bt = _p_hex(bintik, "P.benda bintik") if bintik else None
        sk = _p_num(skala_bintik, 1.0, 5000.0, "P.benda skala_bintik")
        pj = _p_num(pijar, 0.0, 200.0, "P.benda pijar")
        if len(self._nama) >= P_MAKS_OBJEK:
            raise ValueError(f"terlalu banyak benda panggung (batas {P_MAKS_OBJEK}): gabungkan dengan K.gabung")
        salinan = []
        for b in bs:
            c = b.salin()
            c._bake(pahat._rgb(w))
            self._titik += len(c._bm.verts)
            salinan.append((c._bm, b._smooth))
        if self._titik > P_MAKS_TITIK:
            raise ValueError(f"panggung terlalu berat (lebih dari {P_MAKS_TITIK} titik): kurangi halus() atau jumlahnya")
        nm = self._beri_nama(nama, "benda")

        def jalan():
            mat = _p_pijar(pj) if pj > 0 else rinci(str(bahan), kl, bt, sk)
            ob = _p_objek(nm, [(bm, mat, sm, 0.0) for bm, sm in salinan])
            if not bayangan:
                try:
                    ob.visible_shadow = False
                except AttributeError:
                    pass
            self._obj[nm] = ob
        self._catat(1, jalan)
        return nm

    def pakai(self, id, x=0.0, y=0.0, z=0.0, putar=0.0, skala=1.0, nama=None):
        """Aset pustaka (bunga, buah, daun, batu, ...) sebagai hiasan panggung, persis seperti aslinya."""
        pid = str(id)
        if not benda_pustaka(pid):
            raise ValueError(f"P.pakai: aset '{pid}' tidak ada di pustaka")
        args = (_p_num(x, -1e3, 1e3, "P.pakai x"), _p_num(y, -1e3, 1e3, "P.pakai y"), _p_num(z, -1e3, 1e3, "P.pakai z"))
        rot = _p_vec(putar, "P.pakai putar") if isinstance(putar, (list, tuple)) else _p_num(putar, -7200, 7200, "P.pakai putar")
        sk = _p_num(skala, 0.01, 100.0, "P.pakai skala")
        nm = self._beri_nama(nama, "hiasan")

        def jalan():
            import zlib
            K2 = pahat.Alat(benih=zlib.crc32(nm.encode("utf-8")) % 100000)
            K2.pakai(pid, *args, putar=rot, skala=sk)
            items = []
            for part in K2._parts:
                mat = None
                if part.get("gambar"):
                    f = gambar_benda(benda_pustaka(part["dari"]) or {}, part["gambar"])
                    if f is not None:
                        try:
                            mat = cetak_mat(f, part["kilap"])
                        except Exception as e:   # noqa: BLE001
                            warn(f"gambar aset hiasan {pid} tidak bisa dimuat: {e!r}")
                if mat is None:
                    mat = rinci(part["bahan"], part["kilap"], part["bintik"], part["skala"])
                items.append((part["bm"], mat, part["smooth"], 0.0))
            if items:
                self._obj[nm] = _p_objek(nm, items)
        self._catat(1, jalan)
        return nm

    def gelembung(self, jumlah=21, besar=1.0, warna=None):
        """Bola-bola air bening melayang pelan di tempat yang terlihat kamera, tidak pernah menutupi produk."""
        PANG["tunda"].append(("gelembung", dict(jumlah=int(_p_num(jumlah, 1, 200, "P.gelembung jumlah")),
                                                besar=_p_num(besar, 0.1, 5.0, "P.gelembung besar"),
                                                warna=_p_hex(warna, "P.gelembung warna") if warna else None)))

    # ------------------------------------------------------------ lampu
    def lampu(self, jenis="area", dari=(-0.5, -0.6, 0.6), jarak=5.0, kuat=1.0, warna="#ffffff", ukuran=0.5,
              sasaran=None, sudut=35.0, bayangan=True, nama=None):
        """Lampu studio: jenis = area (kotak cahaya) | bulat | garis (lampu tabung tepi) | sorot | titik | matahari.
        dari = arah DARI sasaran ke lampu; jarak dalam ukuran susunan (P.U); kuat 1 = lampu utama biasa (sama terang
        di jarak berapa pun); ukuran = besar lampunya terhadap jaraknya (0.05 keras, 1 sangat lembut)."""
        if str(jenis) not in ("area", "bulat", "garis", "sorot", "titik", "matahari"):
            raise ValueError(f"P.lampu: jenis '{jenis}' tidak dikenal")
        d = Vector(_p_vec(dari, "P.lampu dari"))
        if d.length < 1e-6:
            raise ValueError("P.lampu: arah `dari` tidak boleh (0, 0, 0)")
        D = _p_num(jarak, 0.2, 500.0, "P.lampu jarak") * self.U
        k = _p_num(kuat, 0.0, 500.0, "P.lampu kuat")
        w = _p_hex(warna, "P.lampu warna")
        uk = _p_num(ukuran, 0.005, 5.0, "P.lampu ukuran")
        pc = self.produk["tengah"]
        sas = Vector(_p_vec(sasaran, "P.lampu sasaran")) if sasaran is not None else \
            Vector((pc[0], pc[1], self.produk["alas"] + 0.55 * self.produk["ukuran"][2]))
        sd = _p_num(sudut, 1.0, 175.0, "P.lampu sudut")
        nm = self._beri_nama(nama, "lampu")
        PANG["lampu"] += 1

        def jalan():
            j = str(jenis)
            tipe = {"area": "AREA", "bulat": "AREA", "garis": "AREA", "sorot": "SPOT", "titik": "POINT",
                    "matahari": "SUN"}[j]
            ld = bpy.data.lights.new(f"Panggung {nm}", type=tipe)
            if j == "area":
                ld.shape, ld.size, ld.size_y = "RECTANGLE", uk * D, uk * D
            elif j == "bulat":
                ld.shape, ld.size = "DISK", uk * D
            elif j == "garis":
                ld.shape, ld.size, ld.size_y = "RECTANGLE", 0.25 * uk * D, 2.2 * uk * D
            elif j == "sorot":
                ld.spot_size, ld.spot_blend = math.radians(sd), 0.35
                ld.shadow_soft_size = 0.1 * uk * D
            elif j == "titik":
                ld.shadow_soft_size = 0.2 * uk * D
            if j == "matahari":
                ld.energy = k * P_KUAT / math.pi
                ld.angle = math.radians(min(60.0, 30.0 * uk))
            elif j in ("sorot", "titik"):
                ld.energy = 4.0 * k * P_KUAT * D * D
            else:
                ld.energy = k * P_KUAT * D * D * (0.6 if j == "garis" else 1.0)
            ld.color = lin(w)[:3]
            try:
                ld.use_shadow = bool(bayangan)
            except AttributeError:
                pass
            ob = bpy.data.objects.new(f"Panggung {nm}", ld)
            COLL.objects.link(ob)
            dv = d.normalized()
            ob.location = sas + dv * D
            ob.rotation_mode = "QUATERNION"
            ob.rotation_quaternion = (-dv).to_track_quat("-Z", "Y")
            self._obj[nm] = ob
        self._catat(1, jalan)
        return nm

    def lampu_studio(self, gaya="lembut", kuat=1.0, warna="#ffffff"):
        """Susunan lampu siap pakai: lembut (foto katalog) | iklan (kotak cahaya besar + dua lampu tepi + atas,
        seperti iklan kosmetik) | dramatis (satu lampu keras dari samping + tepi terang, sisanya gelap) | atas (dari
        langit-langit) | jendela (cahaya lebar dari samping seperti jendela)."""
        g = str(gaya)
        k = _p_num(kuat, 0.0, 50.0, "P.lampu_studio kuat")
        rig = {"lembut": (("area", (-0.5, -0.9, 0.42), 4.0, 1.1, 0.75), ("area", (0.95, -0.5, 0.3), 4.2, 0.4, 0.8),
                          ("bulat", (0.45, 0.9, 0.7), 3.8, 1.6, 0.45)),
               "iklan": (("area", (-0.52, -0.6, 0.6), 6.0, 1.13, 0.6), ("garis", (0.8, 0.52, 0.3), 4.0, 1.5, 0.55),
                         ("garis", (-0.86, 0.46, 0.24), 4.0, 1.05, 0.55), ("area", (0.0, 0.1, 1.0), 4.6, 0.82, 0.89)),
               "dramatis": (("area", (-0.95, -0.25, 0.35), 4.0, 1.4, 0.18), ("garis", (0.75, 0.6, 0.25), 3.5, 2.2, 0.4),
                            ("bulat", (0.3, -0.9, 0.2), 6.0, 0.08, 0.6)),
               "atas": (("area", (0.0, -0.15, 1.0), 4.0, 1.3, 1.0), ("garis", (0.85, 0.5, 0.3), 3.6, 1.1, 0.5),
                        ("garis", (-0.85, 0.5, 0.3), 3.6, 1.1, 0.5)),
               "jendela": (("area", (-1.0, -0.35, 0.45), 5.0, 1.5, 1.2), ("bulat", (0.9, -0.4, 0.2), 6.0, 0.2, 1.0),
                           ("garis", (0.4, 0.9, 0.5), 3.5, 0.8, 0.5))}.get(g)
        if rig is None:
            raise ValueError(f"P.lampu_studio: gaya '{g}' tidak dikenal")
        return [self.lampu(j, d, jr, kw * k, warna, uk, nama=f"{g}_{i}") for i, (j, d, jr, kw, uk) in enumerate(rig)]

    # ------------------------------------------------------------ gerak benda panggung
    def _cek_nama(self, nama, apa):
        nm = str(nama)
        if nm not in self._nama:
            raise ValueError(f"{apa}: tidak ada benda/lampu bernama '{nm}' (pakai nama yang dikembalikan P.benda, "
                             f"P.pakai, P.podium atau P.lampu)")
        return nm

    def gerak(self, nama, kunci):
        """Gerak benda panggung melewati titik-titik kunci: [{"t": detik, "geser": (dx, dy, dz) dari tempatnya,
        "putar": (derajat x, y, z), "skala": pengali, "kuat": pengali terang lampu}, ...] (lengkung halus)."""
        nm = self._cek_nama(nama, "P.gerak")
        if not isinstance(kunci, (list, tuple)) or not kunci:
            raise ValueError("P.gerak: kunci harus daftar titik kunci [{'t': 0, ...}, ...]")
        ks = []
        for q in list(kunci)[:400]:
            if not isinstance(q, dict) or "t" not in q:
                raise ValueError("P.gerak: tiap titik kunci adalah {'t': detik, ...}")
            ks.append({"t": _p_num(q["t"], 0.0, self.durasi + 5, "P.gerak t"),
                       "geser": _p_vec(q.get("geser", (0, 0, 0)), "P.gerak geser"),
                       "putar": _p_vec(q.get("putar", (0, 0, 0)), "P.gerak putar"),
                       "skala": _p_num(q.get("skala", 1.0), 0.0001, 100.0, "P.gerak skala"),
                       "kuat": _p_num(q.get("kuat", 1.0), 0.0, 100.0, "P.gerak kuat")})
        self._anim.setdefault(nm, []).append(("kunci", sorted(ks, key=lambda q: q["t"])))

    def goyang(self, nama, geser=(0.0, 0.0, 0.0), putar=(0.0, 0.0, 0.0), hz=0.3, fase=0.0):
        """Ayunan terus-menerus (mengambang, bergoyang ditiup angin): geser/putar = simpangan terbesar."""
        nm = self._cek_nama(nama, "P.goyang")
        self._anim.setdefault(nm, []).append(("goyang", (_p_vec(geser, "P.goyang geser"), _p_vec(putar, "P.goyang putar"),
                                                         _p_num(hz, 0.0, 20.0, "P.goyang hz"),
                                                         _p_num(fase, -100.0, 100.0, "P.goyang fase"))))

    def putar_terus(self, nama, derajat_per_detik=20.0, sumbu="z"):
        """Berputar terus dengan laju tetap mengelilingi sumbunya sendiri."""
        nm = self._cek_nama(nama, "P.putar_terus")
        s = str(sumbu).lower()[:1]
        if s not in "xyz" or not s:
            raise ValueError("P.putar_terus: sumbu harus 'x', 'y' atau 'z'")
        self._anim.setdefault(nm, []).append(("putar", ("xyz".index(s), _p_num(derajat_per_detik, -7200, 7200, "P.putar_terus"))))

    def _animasikan(self):
        fps, nf = self._fps, self._nf
        for nm, daftar in self._anim.items():
            ob = self._obj.get(nm)
            if ob is None:
                continue
            ob.rotation_mode = "XYZ" if ob.type != "LIGHT" else ob.rotation_mode
            l0, s0 = ob.location.copy(), ob.scale.copy()
            r0 = ob.rotation_euler.copy() if ob.rotation_mode == "XYZ" else None
            e0 = ob.data.energy if ob.type == "LIGHT" else None
            locs, rots, scs, ens = [], [], [], []
            for f in range(nf + 2):
                t = f / fps
                off, rot, sk, kk = Vector((0.0, 0.0, 0.0)), [0.0, 0.0, 0.0], 1.0, 1.0
                for jenis, par in daftar:
                    if jenis == "kunci":
                        kn = [(q["t"], Vector(q["geser"]), tuple(math.radians(v) for v in q["putar"]), q["skala"])
                              for q in par]
                        o_, r_, s_ = _jalur_nilai(kn, t)
                        off += o_
                        rot = [rot[i] + r_[i] for i in range(3)]
                        sk *= s_
                        ts = [q["t"] for q in par]
                        if t <= ts[0]:
                            kk *= par[0]["kuat"]
                        elif t >= ts[-1]:
                            kk *= par[-1]["kuat"]
                        else:
                            i = max(j for j in range(len(ts) - 1) if ts[j] <= t)
                            kk *= lerp(par[i]["kuat"], par[i + 1]["kuat"], smooth((t - ts[i]) / max(ts[i + 1] - ts[i], 1e-6)))
                    elif jenis == "goyang":
                        g, r, hz, fs = par
                        w_ = math.sin(2 * math.pi * hz * t + fs)
                        off += Vector(g) * w_
                        rot = [rot[i] + math.radians(r[i]) * math.sin(2 * math.pi * hz * t + fs + 0.7 * i) for i in range(3)]
                    else:
                        ax, laju = par
                        rot[ax] += math.radians(laju) * t
                locs.append(tuple(l0 + off))
                if r0 is not None:
                    rots.append((r0.x + rot[0], r0.y + rot[1], r0.z + rot[2]))
                scs.append(tuple(max(1e-4, s0[i] * sk) for i in range(3)))
                if e0 is not None:
                    ens.append(e0 * kk)
            try:
                ob.animation_data_create()
                ob.animation_data.action = bpy.data.actions.new(f"panggung_{nm}")
                _bake(ob, "location", locs)
                if rots:
                    _bake(ob, "rotation_euler", rots)
                if ob.type != "LIGHT":
                    _bake(ob, "scale", scs)
                if e0 is not None and any(abs(v - e0) > 1e-9 for v in ens):
                    ob.data.animation_data_create()
                    ob.data.animation_data.action = bpy.data.actions.new(f"panggung_{nm}_terang")
                    _bake(ob.data, "energy", ens)
            except Exception as e:   # noqa: BLE001
                warn(f"PANGGUNG_GALAT gerak '{nm}': {e!r}")

    def _jalankan(self):
        for _u, _i, baris, fn in sorted(self._antre, key=lambda q: (q[0], q[1])):
            try:
                fn()
            except Exception as e:   # noqa: BLE001 - satu perintah gagal tidak menggagalkan seluruh panggung
                warn(f"PANGGUNG_GALAT baris {baris}: {type(e).__name__}: {str(e)[:300]}")
        K = self._K
        if K._parts:      # bentuk yang didaftarkan dengan K.bagian (kebiasaan kode benda) juga ditampilkan
            items = [(part["bm"], rinci(part["bahan"], part["kilap"], part["bintik"], part["skala"]), part["smooth"], 0.0)
                     for part in K._parts if not part.get("gambar")]
            if items:
                self._obj["_bagian"] = _p_objek("panggung_bagian", items, pusat=False)
        self._animasikan()


def panggung_bangun(fps, nframes, seed):
    """Jalankan kode panggung rancangan sutradara (setelah ukuran susunan diketahui, sebelum jalur kamera)."""
    import zlib
    kode = str(KOREO.get("panggung_kode") or "")
    pahat.pasang(alb=alb, bm_lathe=bm_lathe, bm_loft=bm_loft, bm_extrude=bm_extrude, coll=COLL, benda=benda_pustaka,
                 pipet=pipet_gambar, warna2=False)
    K = pahat.Alat(benih=zlib.crc32(kode.encode("utf-8")) % 100000)
    P = Panggung(fps, nframes, K)
    try:
        kode_aman.jalankan(kode, K, K._seed, tambahan={"P": P}, nama="<panggung>")
    except Exception as e:   # noqa: BLE001 - perintah yang sempat tercatat tetap dibangun
        import traceback
        line = next((f.lineno for f in reversed(traceback.extract_tb(e.__traceback__)) if f.filename == "<panggung>"), 0)
        warn(f"PANGGUNG_GALAT baris {line}: {type(e).__name__}: {str(e)[:400]}")
    P._jalankan()
    lo, hi, U = KOREO_S["lo"], KOREO_S["hi"], KOREO_S["U"]
    pod = PANG.get("podium")
    r1 = 1.05 * 0.5 * math.hypot(hi.x - lo.x, hi.y - lo.y) + 0.1 * U
    c = pod[0] if pod else Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, lo.z))
    rr = pod[1] if pod else r1
    r2 = pod[2] if pod else 0.0
    AIR_S.update(c=c, r=rr, r2=r2, atas=pod[3] if pod else lo.z,
                 air=max(PANG["lantai"]) if PANG["lantai"] else lo.z - 3.0 * U, S=max(2.4 * r1, hi.z - lo.z))
    info(f"panggung bebas: {len(P._obj)} benda/lampu, {PANG['lampu']} lampu, {len(PANG['lantai'])} lantai/air, "
         f"{P._titik} titik")


def panggung_tunda(track, fps, nframes, seed):
    """Bagian panggung yang butuh jalur kamera (gelembung di tempat yang terlihat) + lampu bawaan bila kode panggung
    tidak memasang lampu sama sekali."""
    for jenis, par in PANG["tunda"]:
        if jenis == "gelembung":
            try:
                air_gelembung(track, fps, nframes, seed, **par)
            except Exception as e:   # noqa: BLE001
                warn(f"PANGGUNG_GALAT gelembung: {e!r}")
    if PANG["lampu"] == 0:
        air_lampu()


def panggung_render(sc):
    """Pengaturan render panggung bebas: eksposur, pendar, vinyet, saturasi, kabut bervolume."""
    T = PANG["tampilan"]
    try:
        sc.view_settings.exposure = float(T.get("terang", 0.0))
    except (TypeError, AttributeError):
        pass
    ee = sc.eevee
    if PANG.get("kabut"):
        U = KOREO_S.get("U", 0.2)
        for attr, val in (("volumetric_start", 0.02 * U), ("volumetric_end", 60.0 * U), ("volumetric_tile_size", "4"),
                          ("volumetric_samples", 96), ("use_volumetric_shadows", True)):
            if hasattr(ee, attr):
                try:
                    setattr(ee, attr, val)
                except (TypeError, AttributeError):
                    pass
    vin, sat, pend = float(T.get("vinyet", 0.0)), float(T.get("saturasi", 1.0)), float(T.get("pendar", 1.0))
    try:      # vinyet dipasang aplikasi di frame hasil render (sama di semua versi Blender)
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "tampilan.json").write_text(json.dumps({"vinyet": vin}), encoding="utf-8")
    except OSError:
        pass
    if abs(sat - 1.0) < 1e-3 and abs(pend - 1.0) < 1e-3:
        return
    try:
        sc.use_nodes = True
        sc.render.use_compositing = True
        nt = sc.node_tree
        N, Lk = nt.nodes, nt.links.new
        comp = next((n for n in N if n.type == "COMPOSITE"), None)
        if comp is None:
            rl = N.new("CompositorNodeRLayers")
            comp = N.new("CompositorNodeComposite")
            Lk(rl.outputs["Image"], comp.inputs["Image"])
        for n in N:
            if n.type == "GLARE" and "Strength" in n.inputs:
                n.inputs["Strength"].default_value = n.inputs["Strength"].default_value * pend
        src = comp.inputs["Image"].links[0].from_socket
        if abs(sat - 1.0) >= 1e-3:
            hs = N.new("CompositorNodeHueSat")
            Lk(src, hs.inputs["Image"])
            hs.inputs["Saturation"].default_value = sat
            src = hs.outputs["Image"]
        Lk(src, comp.inputs["Image"])
    except Exception as e:   # noqa: BLE001 - tanpa olahan warna pun videonya tetap jadi
        warn(f"olahan tampilan panggung dilewati: {e!r}")



# ---- cuaca: hujan, salju, daun/debu tertiup angin, kilat
def _quads_mesh(name, centers, half_u, half_v, mat):
    """Satu mesh berisi N segi empat (pusat, setengah sisi u, setengah sisi v: larik numpy N x 3)."""
    import numpy as np
    n = len(centers)
    v = np.empty((n, 4, 3), dtype=np.float32)
    v[:, 0] = centers - half_u - half_v
    v[:, 1] = centers + half_u - half_v
    v[:, 2] = centers + half_u + half_v
    v[:, 3] = centers - half_u + half_v
    me = bpy.data.meshes.new(name)
    me.from_pydata(v.reshape(-1, 3).tolist(), [], np.arange(4 * n, dtype=np.int32).reshape(-1, 4).tolist())
    me.materials.append(mat)
    me.update()
    return me


def _view_box(track):
    """Kotak di tanah yang mencakup semua yang bisa terlihat kamera sepanjang adegan: (x0, x1, y0, y1)."""
    xs = [c.x for c, _l, _a, _b in track[::4]] + [l.x for _c, l, _a, _b in track[::4]]
    ys = [c.y for c, _l, _a, _b in track[::4]] + [l.y for _c, l, _a, _b in track[::4]]
    if not xs:
        return -20.0, 20.0, -12.0, 40.0
    return min(xs) - 18.0, max(xs) + 18.0, min(ys) - 5.0, max(ys) + 36.0


def _sheet(name, me, rows):
    ob = bpy.data.objects.new(name, me)
    COLL.objects.link(ob)
    try:
        ob.visible_shadow = False
    except AttributeError:
        pass
    ob.color = (1.0, 1.0, 1.0, 1.0)
    _bake(ob, "location", rows)
    return ob


def build_weather(cuaca, tanah, track, fps, nframes, seed):
    """Isi udara dengan cuaca adegan: hujan/badai (garis hujan miring), salju (butiran melayang), berangin (daun dan
    debu terbang), badai (ditambah kilat)."""
    import numpy as np
    if cuaca not in ("hujan", "badai", "salju", "berangin"):
        return
    x0, x1, y0, y1 = _view_box(track)
    dur = nframes / fps
    wind = L.get("angin", 1.0)
    rs = np.random.default_rng(seed * 977 + 5)
    T = [f / fps for f in range(nframes + 1)]
    sky = mix_hex(L["horizon"], "#ffffff", 0.55)
    if cuaca in ("hujan", "badai"):
        heavy = cuaca == "badai"
        vz, vx = 9.5, (0.55 if heavy else 0.28) * wind
        H, fall, side = 13.0, 9.5 * dur, vx * dur
        vol = (x1 - x0 + side) * (y1 - y0) * (H + fall)
        n = int(min(60000, vol * (0.3 if heavy else 0.2)))
        c = np.empty((n, 3), np.float32)
        c[:, 0] = rs.uniform(x0 - side, x1, n)
        c[:, 1] = rs.uniform(y0, y1, n)
        c[:, 2] = rs.uniform(0.0, H + fall, n)
        d = np.array([vx, 0.0, -vz], np.float32)
        d /= np.linalg.norm(d)
        hv = d[None, :] * (rs.uniform(0.28, 0.5, n).astype(np.float32)[:, None] * 0.5)
        w = 0.0045
        hu1 = np.tile(np.array([[-d[2] * w, 0.0, d[0] * w]], np.float32), (n, 1))   # menghadap kamera (sumbu Y)
        hu2 = np.tile(np.array([[0.0, w, 0.0]], np.float32), (n, 1))                 # menghadap samping
        mat = fx_mat(sky, glow=1.0, soft=0.0, alpha=0.5 if heavy else 0.42, lit=False, cull=False, near=4.0)
        me = _quads_mesh("hujan", np.concatenate([c, c]), np.concatenate([hu1, hu2]), np.concatenate([hv, hv]), mat)
        _sheet("hujan", me, [(vx * t, 0.0, -vz * t) for t in T])
        info(f"cuaca {cuaca}: {n} garis hujan")
    elif cuaca == "salju":
        vz, vx = 1.3, 0.35 * wind
        H, fall, side = 11.0, 1.3 * dur, vx * dur + 1.0
        vol = (x1 - x0 + side) * (y1 - y0) * (H + fall)
        n = int(min(36000, vol * 0.3))
        mat = fx_mat(mix_hex(L["horizon"], "#ffffff", 0.85), glow=1.0, soft=0.0, alpha=0.92, lit=False, cull=False, near=2.5)
        for layer in range(2):
            m = n // 2
            c = np.empty((m, 3), np.float32)
            c[:, 0] = rs.uniform(x0 - side, x1, m)
            c[:, 1] = rs.uniform(y0, y1, m)
            c[:, 2] = rs.uniform(0.0, H + fall, m)
            r = rs.uniform(0.007, 0.016, m).astype(np.float32)[:, None]
            z = np.zeros((m, 1), np.float32)
            # belah ketupat (sisi u dan v miring 45 derajat), satu menghadap kamera dan satu menghadap samping
            me = _quads_mesh("salju", np.concatenate([c, c]), np.concatenate([np.hstack([r, z, r]), np.hstack([z, r, r])]),
                             np.concatenate([np.hstack([-r, z, r]), np.hstack([z, -r, r])]), mat)
            ph = 2.1 * layer
            _sheet(f"salju{layer}", me, [(vx * t + 0.28 * math.sin(0.9 * t + ph), 0.2 * math.sin(0.7 * t + 1.3 + ph),
                                          -vz * t) for t in T])
        info(f"cuaca salju: {n} butir salju")
    else:   # berangin: daun (atau butir salju/pasir) beterbangan + garis-garis debu tipis
        sp = 0.8 * wind
        H, side = 4.2, sp * dur * 1.3
        leaf_cols = {"rumput": ("#7f9a3c", "#b7a04a", "#8a6a3a"), "salju": ("#ffffff", "#eef3fa"),
                     "pasir": ("#d9c08a", "#c9ac76"), "laut": ("#ffffff", "#e6f1f8"),
                     "batu": ("#8a6a3a", "#b9a05c", "#d8d2c4")}.get(tanah, ("#8a6a3a", "#b7a04a", "#7f9a3c"))
        n = int(min(2400, (x1 - x0 + side) * (y1 - y0) * 0.5))
        for k, hex_ in enumerate(leaf_cols):
            m = n // len(leaf_cols)
            c = np.empty((m, 3), np.float32)
            c[:, 0] = rs.uniform(x0 - side, x1, m)
            c[:, 1] = rs.uniform(y0, y1, m)
            c[:, 2] = rs.uniform(0.05, H, m) ** 1.0
            a = rs.normal(size=(m, 3)).astype(np.float32)
            b = rs.normal(size=(m, 3)).astype(np.float32)
            a /= np.linalg.norm(a, axis=1, keepdims=True) + 1e-6
            b -= a * np.sum(a * b, axis=1, keepdims=True)
            b /= np.linalg.norm(b, axis=1, keepdims=True) + 1e-6
            me = _quads_mesh("daun_terbang", c, a * 0.05, b * 0.028, fx_mat(hex_, glow=0.25, soft=0.0, alpha=1.0, cull=False, near=2.0))
            ph, kk = 1.9 * k, 1.0 + 0.25 * k
            _sheet(f"daun_terbang{k}", me, [(sp * kk * t, 0.3 * math.sin(1.3 * t + ph),
                                             0.35 * math.sin(1.9 * t + ph) - 0.04 * t) for t in T])
        if tanah in ("tanah", "retak", "pasir", "salju"):
            m = int(min(900, (x1 - x0 + side) * (y1 - y0) * 0.18))
            c = np.empty((m, 3), np.float32)
            c[:, 0] = rs.uniform(x0 - side * 1.5, x1, m)
            c[:, 1] = rs.uniform(y0, y1, m)
            c[:, 2] = rs.uniform(0.05, 1.6, m)
            ln = rs.uniform(0.25, 0.7, m).astype(np.float32)[:, None]
            z = np.zeros((m, 1), np.float32)
            wv = np.full((m, 1), 0.012, np.float32)
            me = _quads_mesh("debu_angin", np.concatenate([c, c]), np.concatenate([np.hstack([ln, z, z])] * 2),
                             np.concatenate([np.hstack([z, z, wv]), np.hstack([z, wv, z])]),
                             fx_mat(_ground_hex(tanah, 0.3), glow=0.2, soft=0.0, alpha=0.1, cull=False, near=3.0))
            _sheet("debu_angin", me, [(sp * 1.5 * t, 0.0, 0.05 * math.sin(1.1 * t)) for t in T])
        info(f"cuaca berangin: {n} daun/butiran terbang")
    if cuaca == "badai":
        ld = bpy.data.lights.get("Matahari")
        r = random.Random(seed * 13 + 3)
        strikes = sorted(r.uniform(0.12, 0.9) * dur for _ in range(1 if dur < 4 else 2))
        if ld is not None:
            base = ld.energy
            rows = []
            for t in T:
                k = 0.0
                for ts in strikes:
                    for dly, amp in ((0.0, 1.0), (0.13, 0.65)):       # kilat berkedip dua kali
                        if t >= ts + dly:
                            k = max(k, amp * math.exp(-(t - ts - dly) / 0.06))
                rows.append(base * (1.0 + 9.0 * k))
            _bake(ld, "energy", rows)


# ================================================================== gaya gambar tambahan
# Bahan, tanah, tokoh, kamera isometrik dan pascaolah untuk gaya-gaya di GAYA_ATUR (clay, isometrik, sinematik, anime,
# komik, kertas, cat_air). Gaya "" (realistis) dan "datar" tidak pernah masuk ke sini.
RES = SPEC.get("resolusi", [1080, 1920])
TIPIS = ("ilalang", "kelapa", "pinus", "pohon_mati")   # benda berhelai/beranting tipis: tanpa garis tepi kompositor


def _tipis(fn):
    """Pembangun benda berhelai tipis: bahannya ditandai supaya kompositor tidak menggarisi tiap helainya."""
    def bangun(nm, rng, sc, col, it):
        HALUS[0] = True
        try:
            return fn(nm, rng, sc, col, it)
        finally:
            HALUS[0] = False
    return bangun


def warna_gaya(hex_, bahan="cat"):
    """Palet gaya: kejenuhan & kecerahan digeser (anime, komik: lebih menyala; cat air, kertas, clay: lebih lembut)."""
    import colorsys
    try:
        h = str(hex_).lstrip("#")
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except (ValueError, TypeError):
        return "#888888"
    hh, ss, vv = colorsys.rgb_to_hsv(r, g, b)
    a = GY.get("angkat", 0.0)
    if bahan == "kaca" and GY["bahan"] == "cel":
        hh, ss, vv = (0.56, 0.3, 0.93) if ss < 0.15 else (hh, min(ss, 0.4), max(vv, 0.88))
    else:
        ss = min(1.0, ss * GY.get("sat", 1.0)) * (1 - 0.6 * a)
        vv = min(1.0, vv * GY.get("val", 1.0))
        vv += (1 - vv) * a
    r, g, b = colorsys.hsv_to_rgb(hh, ss, vv)
    return "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))


def _palet(nt, sock):
    """Palet gaya untuk warna yang datang dari soket (warna per titik benda generasi 2)."""
    N, Lk = nt.nodes, nt.links.new
    a = GY.get("angkat", 0.0)
    hs = N.new("ShaderNodeHueSaturation")
    hs.inputs["Saturation"].default_value = GY.get("sat", 1.0) * (1 - 0.6 * a)
    hs.inputs["Value"].default_value = GY.get("val", 1.0)
    Lk(sock, hs.inputs["Color"])
    if a <= 0:
        return hs.outputs["Color"]
    return _nd_mix(nt, a, hs.outputs["Color"], "#ffffff")


def _warna_tetap(nt, rgba):
    n = nt.nodes.new("ShaderNodeRGB")
    n.outputs[0].default_value = rgba
    return n.outputs[0]


def _liat(nt, base, bahan="cat", kilap=None, pijar=0.0):
    """Bahan gaya clay/isometrik: permukaan doff polos (tanpa pola kayu/batu); clay diberi tonjolan halus seperti
    bekas jari. Logam, air dan kaca hanya dibedakan lewat kilapnya."""
    N, Lk = nt.nodes, nt.links.new
    rough, metal, spec = GY.get("kasar", 0.7), 0.0, 0.3
    if kilap is not None:   # benda generasi 2 yang mengilap (apel, keramik) tetap sedikit mengilap
        rough = min(rough, max(0.25, 1.0 - float(kilap)))
    if bahan in ("logam", "emas"):
        rough, metal = min(rough, 0.4), 0.35
    elif bahan == "besi":
        rough, metal = min(rough, 0.55), 0.2
    elif bahan in ("air", "cairan"):
        rough, spec = 0.12, 0.8
    elif bahan in ("kaca", "keramik", "plastik"):
        rough, spec = min(rough, 0.3), 0.6
    sh = _principled(nt, rough, metal, spec, GY.get("kilau", 0.0))
    Lk(base, sh.inputs["Base Color"])
    if pijar > 0 and "Emission Color" in sh.inputs:   # tokoh di adegan gelap: tetap terbaca (seperti tokoh gaya bawaan)
        Lk(_nd_mix(nt, 1.0, base, _warna_tetap(nt, lin(L["lit"])), "MULTIPLY"), sh.inputs["Emission Color"])
        sh.inputs["Emission Strength"].default_value = pijar
    if GY.get("timbul", 0.0) > 0 and bahan not in ("air", "cairan", "kaca"):
        tc = N.new("ShaderNodeTexCoord")
        bump = N.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = GY["timbul"]
        bump.inputs["Distance"].default_value = 0.02
        Lk(_nd_noise(nt, tc.outputs["Object"], 9.0, 3.0, 0.6), bump.inputs["Height"])
        Lk(bump.outputs["Normal"], sh.inputs["Normal"])
    return sh.outputs[0]


def _titik_raster(nt, radius):
    """Titik raster (halftone) di bidang layar, kisi miring 45°: 1 di dalam titik. radius = soket 0..0,7."""
    N, Lk = nt.nodes, nt.links.new
    tc = N.new("ShaderNodeTexCoord")
    sep = N.new("ShaderNodeSeparateXYZ")
    Lk(tc.outputs["Window"], sep.inputs[0])
    n = 118.0 if RES[1] >= RES[0] else 74.0          # jumlah sel sepanjang tinggi gambar
    x = _nd_math(nt, "MULTIPLY", sep.outputs["X"], n * float(RES[0]) / float(RES[1]))
    y = _nd_math(nt, "MULTIPLY", sep.outputs["Y"], n)
    u = _nd_math(nt, "MULTIPLY", _nd_math(nt, "ADD", x, y), 0.70711)
    v = _nd_math(nt, "MULTIPLY", _nd_math(nt, "SUBTRACT", x, y), 0.70711)
    fu = _nd_math(nt, "SUBTRACT", _nd_math(nt, "FRACT", u), 0.5)
    fv = _nd_math(nt, "SUBTRACT", _nd_math(nt, "FRACT", v), 0.5)
    d = _nd_math(nt, "SQRT", _nd_math(nt, "ADD", _nd_math(nt, "MULTIPLY", fu, fu), _nd_math(nt, "MULTIPLY", fv, fv)))
    return _nd_math(nt, "LESS_THAN", d, radius)


def _bayang_gaya(nt, base, skin=False):
    """Warna akhir bahan "cel" menurut ragam gaya: cahaya adegan -> tingkat warna khas gaya -> dikali warna dasar."""
    N, Lk = nt.nodes, nt.links.new
    ragam = GY.get("ragam")
    if ragam == "anime":      # tiga tingkat warna bertepi tegas + kilau tipis di tepi bentuk
        return _toon_shade(nt, base, skin=skin, rim=True)
    if ragam == "kertas":     # hampir rata + serat kertas
        col = _toon_shade(nt, base, skin=skin, soft=0.6)
        tc = N.new("ShaderNodeTexCoord")
        serat = _nd_range(nt, _nd_noise(nt, tc.outputs["Object"], 70.0, 2.0, 0.7), 0.3, 0.7, 0.92, 1.05)
        return _nd_mix(nt, 1.0, col, serat, "MULTIPLY")
    c_sh, c_mid, c_lit = lin(L["shadow"]), lin(L["midt"]), lin(L["lit"])
    if skin:
        c_sh, c_mid = _mixc(c_sh, lin("#d9a08f"), 0.7), _mixc(c_mid, lin("#f6ddd0"), 0.6)
    diff = N.new("ShaderNodeBsdfDiffuse")
    diff.inputs["Color"].default_value = (1, 1, 1, 1)
    s2r = N.new("ShaderNodeShaderToRGB")
    Lk(diff.outputs[0], s2r.inputs[0])
    hi = min(TH[1], 0.98)
    lo = min(TH[0], hi - 0.12)
    if ragam == "komik":      # dua warna tegas; sisi gelap diisi titik raster yang membesar makin gelap
        bw = N.new("ShaderNodeRGBToBW")
        Lk(s2r.outputs[0], bw.inputs[0])
        dot = _titik_raster(nt, _nd_range(nt, bw.outputs[0], lo * 0.8, hi, 0.66, 0.0))
        gelap = _mixc(c_sh, (0.04, 0.04, 0.09, 1.0), 0.3)
        return _nd_mix(nt, dot, _nd_mix(nt, 1.0, base, _warna_tetap(nt, c_lit), "MULTIPLY"),
                       _nd_mix(nt, 1.0, base, _warna_tetap(nt, gelap), "MULTIPLY"))
    # cat air: peralihan terang-gelap lembut, pigmen tidak rata, warna menggenang lebih pekat di tepi bentuk
    ramp = N.new("ShaderNodeValToRGB")
    cr = ramp.color_ramp
    cr.interpolation = "EASE"
    cr.elements[0].position, cr.elements[0].color = lo * 0.5, _mixc(c_sh, c_lit, 0.3)
    cr.elements[1].position, cr.elements[1].color = hi, c_lit
    cr.elements.new((lo + hi) / 2).color = _mixc(c_mid, c_lit, 0.45)
    Lk(s2r.outputs[0], ramp.inputs["Fac"])
    col = _nd_mix(nt, 1.0, base, ramp.outputs["Color"], "MULTIPLY")
    tc = N.new("ShaderNodeTexCoord")
    pig = _nd_range(nt, _nd_noise(nt, tc.outputs["Object"], 2.6, 4.0, 0.65), 0.28, 0.72, 0.84, 1.1)
    col = _nd_mix(nt, 1.0, col, pig, "MULTIPLY")
    lw = N.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = 0.3
    tepi = _nd_math(nt, "MULTIPLY", _nd_math(nt, "POWER", lw.outputs["Facing"], 2.0), 0.32, clamp=True)
    return _nd_mix(nt, tepi, col, _nd_mix(nt, 1.0, col, _warna_tetap(nt, (0.7, 0.68, 0.76, 1.0)), "MULTIPLY"))


def _akhir_gaya(m, nt, color_socket):
    """Keluaran bahan "cel" untuk BENDA: kabut jarak + memancar sendiri + tanda pengenal garis tepi."""
    N, Lk = nt.nodes, nt.links.new
    emit = N.new("ShaderNodeEmission")
    out = N.new("ShaderNodeOutputMaterial")
    Lk(_fog_cel(nt, color_socket), emit.inputs["Color"])
    Lk(emit.outputs[0], out.inputs["Surface"])
    _aov(nt)
    return m


def bahan_gaya(hex_, bahan="cat", motif=None, hex2=None):
    """Bahan benda & latar untuk gaya tambahan (pengganti pbr): palet gaya + pewarnaan khas gaya, tanpa tekstur."""
    key = ("gaya", hex_, bahan, motif, hex2, HALUS[0])
    if key not in MATS:
        m, nt = _new_mat(f"{GAYA} {bahan} {hex_}")
        c1, c2 = warna_gaya(hex_, bahan), (warna_gaya(hex2, bahan) if hex2 else hex2)
        if GY["bahan"] == "liat":
            base = _motif(nt, c1, c2, motif) if motif else _rgb(nt, c1)
            MATS[key] = _finish(m, nt, _liat(nt, base, bahan))
        else:
            base = _motif(nt, c1, c2, motif, lin) if motif else _rgb_cel(nt, c1)
            MATS[key] = _akhir_gaya(m, nt, _bayang_gaya(nt, base))
    return MATS[key]


def tanah_gaya(kind, g):
    """Tanah gaya tambahan: bercak besar dua warna (tegas: anime/komik/kertas; lembut: cat air, clay, isometrik)."""
    m, nt = _new_mat(f"tanah {GAYA} {kind}")
    N, Lk = nt.nodes, nt.links.new
    liat = GY["bahan"] == "liat"
    lembut = liat or GY.get("ragam") == "cat_air"
    conv = alb if liat else lin
    wet = bool(L.get("basah")) and not g.get("water") and kind != "salju"
    base = warna_gaya(shade_hex(g["base"], 0.84) if wet else g["base"])
    var = warna_gaya(shade_hex(g["var"], 0.84) if wet else g["var"])
    if liat:   # tanah polos tanpa tekstur memantulkan lebih banyak cahaya: digelapkan supaya tidak tampak pucat
        base, var = shade_hex(base, 0.8), shade_hex(var, 0.8)
    geo = N.new("ShaderNodeNewGeometry")
    ramp = N.new("ShaderNodeValToRGB")
    cr = ramp.color_ramp
    cr.interpolation = "EASE" if lembut else "CONSTANT"
    cr.elements[0].position, cr.elements[0].color = (0.36 if lembut else 0.0), conv(base)
    cr.elements[1].position, cr.elements[1].color = (0.7 if lembut else 0.57), conv(mix_hex(base, var, 0.7 if lembut else 0.45))
    Lk(_nd_noise(nt, geo.outputs["Position"], 0.11, 2.0 if lembut else 0.0), ramp.inputs["Fac"])
    if liat:
        return _finish(m, nt, _liat(nt, ramp.outputs["Color"], "air" if g.get("water") else "tanah"))
    return _akhir_gaya(m, nt, _bayang_gaya(nt, ramp.outputs["Color"]))


def tokoh_gaya(hex_, skin=False, motif=None, hex2=None):
    """Bahan TOKOH untuk gaya tambahan. Rancangan tokohnya tetap sama; kulit tidak digeser paletnya."""
    key = ("tokoh_gaya", hex_, skin, motif, hex2)
    if key not in MATS:
        m, nt = _new_mat(f"tokoh {GAYA} {hex_}")
        c1 = hex_ if skin else warna_gaya(hex_)
        c2 = hex2 if (skin or not hex2) else warna_gaya(hex2)
        if GY["bahan"] == "liat":
            base = _motif(nt, c1, c2, motif) if motif else _rgb(nt, c1)
            # malam/senja gelap: tokoh sedikit berpendar supaya wajahnya tidak tenggelam dalam gelap
            MATS[key] = _finish(m, nt, _liat(nt, base, "kulit_orang" if skin else "kain",
                                             pijar=max(0.0, min(0.45, 0.55 - TH[1]))))
        else:
            base = _motif(nt, c1, c2, motif, lin) if motif else _rgb_cel(nt, c1)
            MATS[key] = _finish_cel(m, nt, _bayang_gaya(nt, base, skin=skin))
    return MATS[key]


# ---- kamera isometrik
ISO_ELEV = math.atan(1 / math.sqrt(2))    # 35,26°: sudut pandang isometrik sejati
ISO_SKALA = []                            # lebar gambar (meter) tiap frame


def iso_track(track):
    """Gaya isometrik: kamera biasa -> kamera sejajar (tanpa perspektif). Titik pandang dan lebar gambar tiap bidikan
    dipertahankan. Arah pandangnya 35 derajat dari atas dan, sepanjang satu shot, tetap di salah satu dari empat
    arah diagonal (supaya bangunan tampak dua sisinya): dipilih diagonal yang dekat dengan arah kamera sutradara dan
    paling tidak terhalang benda."""
    n = len(track)
    batas = sorted({1} | {c for c in CUTS if 1 < c <= n}) + [n + 1]
    sc = bpy.context.scene
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    lebar = float(GY.get("lebar", 1.0))

    def arah(az):
        return Vector((math.cos(ISO_ELEV) * math.cos(az), math.cos(ISO_ELEV) * math.sin(az), math.sin(ISO_ELEV)))

    def selisih(x, y):
        return abs((x - y + math.pi) % (2 * math.pi) - math.pi)

    out = []
    for f0, f1 in zip(batas, batas[1:]):
        seg = track[f0 - 1:f1 - 1]
        if not seg:
            continue
        dx, dy = sum((c - l).x for c, l, _z, _b in seg), sum((c - l).y for c, l, _z, _b in seg)
        az0 = math.atan2(dy, dx) if abs(dx) + abs(dy) > 1e-6 else -math.pi / 2
        kandidat = sorted((math.radians(45 + 90 * i) for i in range(4)), key=lambda z: selisih(z, az0))[:2]

        def halangan(az):
            d, kena = arah(az), 0
            for _c, look, _z, _b in seg[::max(1, len(seg) // 4)]:
                for dz in (0.0, 0.7):
                    try:
                        kena += bool(sc.ray_cast(dg, look + Vector((0.0, 0.0, dz)) + d * 1.5, d, distance=200.0)[0])
                    except Exception:   # noqa: BLE001 - tanpa uji halangan pun kamera tetap jadi
                        pass
            return kena

        az = min(kandidat, key=lambda z: (halangan(z), selisih(z, az0)))
        d = arah(az)
        sh = SHOT_FRAME[f0 - 1] if len(SHOT_FRAME) >= f0 else {}
        el = _num_sh(sh or {}, "elevasi")
        elev = math.radians(min(80.0, max(20.0, el))) if (el is not None and el != 0.0) else None
        azs = [math.atan2((c - l).y, (c - l).x) for c, l, _z, _b in seg]
        sapu = max(selisih(x, azs[0]) for x in azs) if azs else 0.0
        putar = (KAMERA_V2 and (sh or {}).get("jenis") in ("orbit", "putar", "jalur", "atas", "lintas")
                 and sapu > math.radians(20))
        if not KAMERA_V2:
            elev = None
        elif elev is None and (sh or {}).get("jenis") == "atas":
            elev = math.radians(80.0)   # "dari atas" di maket isometrik: securam mungkin, tetap kamera sejajar
        geser = az - azs[0] if azs else 0.0
        for i, (cam, look, lens, _blur) in enumerate(seg):
            # aset kecil milik pengguna boleh dibidik lebih dekat dari 1 m (lihat Thing.dekat)
            ISO_SKALA.append(max((cam - look).length, 0.25 if ASET else 1.0) * max(SENSOR_W, SENSOR_H) / lens * lebar)
            if putar or elev is not None:
                # maket berputar (orbit) dan/atau dilihat dari ketinggian lain: tetap kamera sejajar
                z_ = (azs[i] + geser) if putar else az
                e_ = elev if elev is not None else ISO_ELEV
                dd = Vector((math.cos(e_) * math.cos(z_), math.cos(e_) * math.sin(z_), math.sin(e_)))
                out.append((look + dd * 150.0, look, lens, 0.0))
            else:
                out.append((look + d * 150.0, look, lens, 0.0))
    return out


# ---- pascaolah (kompositor)
def _gambar_derau(nama, w, h, fn):
    """Gambar abu-abu buatan untuk kompositor: fn(np, derau, w, h) -> larik h x w bernilai 0..1.
    derau(sig) = derau halus (derau putih disaring gauss selebar `sig` piksel), simpangan baku 1."""
    import numpy as np
    rs = np.random.RandomState(int(SPEC.get("benih", 7)) * 31 + len(nama))

    def derau(sig):
        f = np.fft.rfft2(rs.standard_normal((h, w)))
        fy = np.fft.fftfreq(h)[:, None]
        fx = np.fft.rfftfreq(w)[None, :]
        n = np.fft.irfft2(f * np.exp(-2.0 * (np.pi * sig) ** 2 * (fx * fx + fy * fy)), s=(h, w))
        return n / (n.std() + 1e-9)

    a = np.clip(fn(np, derau, w, h), 0.0, 1.0).astype(np.float32)
    img = bpy.data.images.new(nama, w, h, alpha=False, float_buffer=True)
    img.colorspace_settings.name = "Non-Color"
    px = np.empty((h, w, 4), np.float32)
    px[..., 0] = px[..., 1] = px[..., 2] = a
    px[..., 3] = 1.0
    img.pixels.foreach_set(px.ravel())
    return img


def pasca_gaya(sc):
    """Pascaolah gaya lewat kompositor: garis tepi (anime, komik, cat air), kertas, sapuan cat air, warna film.
    Gambar milik pengguna (AOV "asli") dikembalikan APA ADANYA di akhir: foto produk tidak pernah ikut diolah."""
    jenis = GY.get("pasca")
    if not jenis:
        return
    r = sc.render
    w, h = r.resolution_x, r.resolution_y
    k = min(w, h) / 720.0
    vl = bpy.context.view_layer
    for nama, tp in (("gid", "COLOR"), ("gok", "VALUE"), ("asli", "VALUE")):
        a = vl.aovs.add()
        a.name, a.type = nama, tp
    vl.use_pass_z = True
    sc.use_nodes = True
    r.use_compositing = True
    nt = sc.node_tree
    N, Lk = nt.nodes, nt.links.new
    N.clear()
    rl = N.new("CompositorNodeRLayers")
    asal = rl.outputs["Image"]

    def pasang(sock, v):
        if isinstance(v, (int, float, tuple, list)):
            sock.default_value = v
        else:
            Lk(v, sock)

    def cmix(blend, fac, a, b):
        n = N.new("CompositorNodeMixRGB")
        n.blend_type = blend
        for i, v in enumerate((fac, a, b)):
            pasang(n.inputs[i], v)
        return n.outputs[0]

    def cmath(op, a, b=None, clamp=False):
        n = N.new("CompositorNodeMath")
        n.operation, n.use_clamp = op, clamp
        pasang(n.inputs[0], a)
        if b is not None:
            pasang(n.inputs[1], b)
        return n.outputs[0]

    def crange(v, a, b, c=0.0, d=1.0):
        n = N.new("CompositorNodeMapRange")
        n.use_clamp = True
        Lk(v, n.inputs["Value"])
        for nm, x in (("From Min", a), ("From Max", b), ("To Min", c), ("To Max", d)):
            n.inputs[nm].default_value = x
        return n.outputs[0]

    def tepi(v, kind):
        n = N.new("CompositorNodeFilter")
        n.filter_type = kind
        Lk(v, n.inputs["Image"])
        bw = N.new("CompositorNodeRGBToBW")
        Lk(n.outputs[0], bw.inputs[0])
        return bw.outputs[0]

    def tebal(v, px):
        if px == 0:
            return v
        n = N.new("CompositorNodeDilateErode")
        n.mode = "DISTANCE"
        Lk(v, n.inputs["Mask"])
        n.inputs["Size"].default_value = int(px)
        return n.outputs[0]

    def gambar(img):
        n = N.new("CompositorNodeImage")
        n.image = img
        return n.outputs["Image"]

    def tepi_bentuk(px):
        """Tepi tiap bentuk: perbatasan warna pengenal benda (AOV gid) + lompatan kedalaman (benda di depan benda),
        dilebarkan px piksel; dekat helai tipis (rumput) dan gambar pengguna tidak ada tepi."""
        e1 = crange(tepi(rl.outputs["gid"], "SOBEL"), 0.08, 0.35)
        inv = cmath("DIVIDE", 1.0, rl.outputs["Depth"])          # 1/z: bidang datar -> linear di layar -> tanpa tepi
        rel = cmath("MULTIPLY", cmath("ABSOLUTE", tepi(inv, "LAPLACE")), cmath("MINIMUM", rl.outputs["Depth"], 3000.0))
        e = tebal(cmath("MAXIMUM", e1, crange(rel, 0.012, 0.04)), px)
        langit = cmath("GREATER_THAN", rl.outputs["Depth"], 5000.0)   # langit tidak punya tanda: tetap boleh bertepi
        boleh = tebal(cmath("MAXIMUM", rl.outputs["gok"], langit), -(px + 2))
        return cmath("MULTIPLY", e, boleh)

    def garis(img):
        """Garis tepi semua benda, menipis bersama jarak."""
        g = GY["garis"]
        e = tepi_bentuk(max(0, int(round(g["px"] * k - 1.0))))
        jauh = crange(rl.outputs["Depth"], 45.0, 220.0, 1.0, 0.3)   # benda jauh: garis menipis bersama kabut
        alpha = cmath("MULTIPLY", e, cmath("MULTIPLY", jauh, float(g["kuat"])), clamp=True)
        return cmix("MIX", alpha, img, tuple(lin(L["line"])))

    def kertas(kasar):
        return _gambar_derau("kertas", w, h, lambda np, derau, w_, h_: (
            0.965 - kasar * (0.022 * np.clip(derau(0.7 * k), -2, 2) + 0.018 * derau(3.0 * k) + 0.008 * derau(22.0 * k))))

    if jenis == "garis":
        hasil = garis(asal)
    elif jenis == "kertas":   # tiap bentuk seperti guntingan kertas yang ditumpuk: bayangan tipis di tepinya + serat kertas
        bl = N.new("CompositorNodeBlur")
        bl.filter_type = "GAUSS"
        Lk(tepi_bentuk(max(1, int(round(1.6 * k)))), bl.inputs["Image"])
        ukur = bl.inputs["Size"].default_value
        for i in range(min(2, len(ukur))):
            ukur[i] = 3.5 * k
        tr = N.new("CompositorNodeTranslate")
        Lk(bl.outputs[0], tr.inputs["Image"])
        tr.inputs["X"].default_value, tr.inputs["Y"].default_value = 2.6 * k, -2.6 * k
        bw = N.new("CompositorNodeRGBToBW")
        Lk(tr.outputs[0], bw.inputs[0])
        x = cmix("MIX", cmath("MULTIPLY", bw.outputs[0], 0.5, clamp=True), asal, (0.07, 0.06, 0.09, 1.0))
        hasil = cmix("MULTIPLY", 1.0, x, gambar(kertas(1.0)))
    elif jenis == "cat_air":
        ku = N.new("CompositorNodeKuwahara")
        ku.variation = "CLASSIC"
        Lk(asal, ku.inputs["Image"])
        ku.inputs["Size"].default_value = max(2.0, 3.0 * k)
        x = garis(ku.outputs[0])
        x = cmix("MULTIPLY", 1.0, x, gambar(kertas(1.35)))

        def pinggir(np, derau, w_, h_):   # kertas kosong di pinggir gambar, tepinya tidak rata seperti sapuan kuas
            yy, xx = np.mgrid[0:h_, 0:w_]
            d = np.minimum(np.minimum(xx, w_ - 1 - xx), np.minimum(yy, h_ - 1 - yy)) / float(min(w_, h_))
            return (d + 0.012 * derau(14.0 * k) + 0.006 * derau(3.0 * k) - 0.022) / 0.03

        hasil = cmix("MIX", gambar(_gambar_derau("pinggir", w, h, pinggir)), (0.94, 0.92, 0.86, 1.0), x)
    else:   # film: pendar di bagian terang, bayangan kebiruan & terang kehangatan, kontras, tepi gambar meredup
        x = asal
        try:
            gl = N.new("CompositorNodeGlare")
            gl.glare_type = "BLOOM"
            Lk(x, gl.inputs["Image"])
            for nm, v in (("Threshold", 0.9), ("Strength", 0.22), ("Size", 0.45)):
                if nm in gl.inputs:
                    gl.inputs[nm].default_value = v
            x = gl.outputs["Image"]
        except Exception as e:   # noqa: BLE001 - tanpa pendar pun tetap jadi
            warn(f"pendar film dilewati: {e!r}")
        try:   # kontras lembut berporos di nada tengah (bagian gelap tidak tenggelam jadi hitam)
            gm = N.new("CompositorNodeGamma")
            Lk(x, gm.inputs["Image"])
            gm.inputs["Gamma"].default_value = 1.1
            x, naik = gm.outputs[0], 0.4 ** -0.1
        except Exception as e:   # noqa: BLE001
            naik = 1.0
            warn(f"kontras film dilewati: {e!r}")
        cb = N.new("CompositorNodeColorBalance")
        cb.correction_method = "LIFT_GAMMA_GAIN"
        Lk(x, cb.inputs["Image"])
        for sk in cb.inputs:   # terang sedikit hangat, bayangan sedikit kebiruan
            if sk.type == "RGBA" and sk.name in ("Lift", "Gain"):
                sk.default_value = {"Lift": (1.0, 1.002, 1.007, 1.0),
                                    "Gain": (1.03 * naik, 1.0 * naik, 0.93 * naik, 1.0)}[sk.name]
        x = cb.outputs[0]

        def redup(np, derau, w_, h_):
            yy, xx = np.mgrid[0:h_, 0:w_]
            rr = np.sqrt(((xx - w_ / 2) / (w_ / 2)) ** 2 + ((yy - h_ / 2) / (h_ / 2)) ** 2)
            return 1.0 - 0.34 * np.clip((rr - 0.55) / 0.85, 0.0, 1.0) ** 1.6

        hasil = cmix("MULTIPLY", 1.0, x, gambar(_gambar_derau("redup", w, h, redup)))
    akhir = cmix("MIX", rl.outputs["asli"], hasil, asal)     # gambar pengguna: kembali ke hasil render apa adanya
    comp = N.new("CompositorNodeComposite")
    Lk(akhir, comp.inputs["Image"])


def pasca_koreo(sc):
    """Video produk: pendar lembut di sekeliling cahaya efek (kerlip, cincin, sinar, kilau, sorot). Hanya bagian yang
    lebih terang daripada putih kertas yang berpendar, jadi cetakan produk sendiri tidak diolah."""
    kuat = _angka_k(KOREO.get("pendar"), 0.0, 2.0, 1.0)
    if kuat <= 0:
        return
    try:
        sc.use_nodes = True
        sc.render.use_compositing = True
        nt = sc.node_tree
        N, Lk = nt.nodes, nt.links.new
        N.clear()
        rl = N.new("CompositorNodeRLayers")
        gl = N.new("CompositorNodeGlare")
        gl.glare_type = "BLOOM"
        Lk(rl.outputs["Image"], gl.inputs["Image"])
        for nm, v in (("Threshold", 1.8), ("Strength", 0.4 * kuat), ("Size", 0.45), ("Smoothness", 0.5),
                      ("Maximum", 12.0)):
            if nm in gl.inputs:
                gl.inputs[nm].default_value = v
        comp = N.new("CompositorNodeComposite")
        Lk(gl.outputs["Image"], comp.inputs["Image"])
    except Exception as e:   # noqa: BLE001 - tanpa pendar pun videonya tetap jadi
        warn(f"pendar video produk dilewati: {e!r}")


# ------------------------------------------------------------------ render
def setup_render(fps, nframes, frames_dir):
    sc = bpy.context.scene
    for eng in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        try:
            sc.render.engine = eng
            break
        except TypeError:
            continue
    if CYCLES:
        try:
            sc.render.engine = "CYCLES"
            cy = sc.cycles
            cy.device = "CPU"
            cy.samples = max(8, min(1024, int(SPEC.get("sampel_cycles") or (32 if PREVIEW else 128))))
            for attr, val in (("use_adaptive_sampling", True), ("adaptive_threshold", 0.02), ("use_denoising", True),
                              ("denoiser", "OPENIMAGEDENOISE"), ("max_bounces", 10), ("transparent_max_bounces", 24),
                              ("transmission_bounces", 10), ("glossy_bounces", 6), ("diffuse_bounces", 4),
                              ("caustics_reflective", False), ("caustics_refractive", False),
                              ("sample_clamp_indirect", 8.0)):
                try:
                    setattr(cy, attr, val)
                except (TypeError, AttributeError):
                    pass
        except Exception as e:   # noqa: BLE001 - tanpa Cycles tetap jadi (EEVEE)
            warn(f"mesin Cycles tidak bisa dipakai ({e!r}); memakai EEVEE")
    ee = sc.eevee
    ee.taa_render_samples = 8 if PREVIEW else int(SPEC.get("sampel", Q["sampel"]))
    for attr, val in (("use_shadows", True), ("use_gtao", False),
                      ("shadow_ray_count", 1), ("shadow_step_count", int(SPEC.get("_shadow_steps", Q["steps"]))),
                      ("shadow_resolution_scale", float(SPEC.get("_shadow_scale", Q["shadow"])))):
        if hasattr(ee, attr):
            try:
                setattr(ee, attr, val)
            except (TypeError, AttributeError):
                pass
    r = sc.render
    res = SPEC.get("resolusi", [1080, 1920])
    # resolusi = ukuran video akhir; render boleh lebih kecil lalu diperbesar FFmpeg (gaya kartun tetap tajam)
    k = 0.5 if PREVIEW else float(SPEC.get("_skala") or Q["skala"])
    r.resolution_x, r.resolution_y = int(round(res[0] * k / 2) * 2), int(round(res[1] * k / 2) * 2)
    r.resolution_percentage = 100
    r.fps = int(fps)
    # blur gerak seperti kamera film: gerakan cepat (langkah, roda, tangan) tidak tampak patah-patah di 24 fps.
    # Bawaan: aktif di render akhir, mati di cuplikan (lebih cepat); scene["blur_gerak"] = true/false memaksa.
    blur = SPEC.get("blur_gerak")
    r.use_motion_blur = (not PREVIEW) if blur is None else bool(blur)
    if STUDIO and STILLS and blur is None:
        r.use_motion_blur = False   # foto studio: gambar diam, tajam
    if r.use_motion_blur:
        r.motion_blur_shutter = float(SPEC.get("rana", 0.4))
        if hasattr(r, "motion_blur_position"):
            r.motion_blur_position = "START"   # rana terbuka mulai tepat di frame: tidak menyeberang ke shot sebelumnya
        for attr, val in (("motion_blur_steps", int(SPEC.get("_blur_langkah", 1))), ("motion_blur_max", 24),
                          ("motion_blur_depth_scale", 100.0)):
            if hasattr(ee, attr):
                try:
                    setattr(ee, attr, val)
                except (TypeError, AttributeError):
                    pass
    r.film_transparent = False
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGB"
    r.image_settings.compression = 15
    r.filepath = str(frames_dir / "f_")
    sc.frame_start, sc.frame_end = 1, nframes
    # (studio foto: pembiasan air/kaca butuh pelacakan sinar, juga di klip pratinjau)
    for attr, val in (("use_raytracing", (bool(Q.get("ao")) and not PREVIEW) or STUDIO),):
        if hasattr(ee, attr):
            try:
                setattr(ee, attr, val)
            except (TypeError, AttributeError):
                pass
    if AIR or BEBAS:   # panggung air/bebas: pantulan air & pembiasan bola air dilacak di layar, lalu dihaluskan
        try:
            ee.ray_tracing_method = "SCREEN"
            ee.ray_tracing_options.use_denoise = True
        except (TypeError, AttributeError) as ex:
            warn(f"pelacakan sinar panggung air tidak bisa diatur: {ex!r}")
    looks = (("Filmic", "Medium High Contrast"), ("AgX", "AgX - Medium High Contrast"), ("Standard", "None"))
    if STUDIO:   # foto studio: respons warna seperti kamera (sorotan lampu tidak terbakar putih)
        looks = {"agx": looks[1:], "filmic": looks, "standar": looks[2:], "agx_kuat": (("AgX", "AgX - Punchy"),) + looks[2:],
                 "agx_lembut": (("AgX", "AgX - Medium Low Contrast"),) + looks[1:],
                 "agx_datar": (("AgX", "AgX - Base Contrast"),) + looks[1:],
                 "agx_tajam": (("AgX", "AgX - Very High Contrast"),) + looks[1:],
                 "hitam_putih": (("AgX", "AgX - Greyscale"),) + looks[1:],
                 }.get(str(PANG["tampilan"].get("warna") or SPEC.get("tampilan") or ""), looks[2:])
    for vt, look in (looks if (HUMAN or STUDIO) else looks[2:]):
        try:   # respons warna seperti kamera: sorotan terang tidak "terbakar" putih
            sc.view_settings.view_transform = vt
            sc.view_settings.look = look
            break
        except TypeError:
            continue
    if GY:
        if GY.get("garis") or GY.get("lapis"):   # garis tepi digambar dari bentuk yang tajam: tanpa blur gerak (seperti animasi gambar tangan)
            r.use_motion_blur = False
        pasca_gaya(sc)
    elif KOREO:
        pasca_koreo(sc)
    if BEBAS:
        panggung_render(sc)


def text_anchors(frames, actors, fps):
    """Titik tempel teks di layar (balon kata, label): posisi layar puncak kepala tiap tokoh utama dan puncak tiap
    benda bernama pada frame-frame itu -> jangkar.json {"fps", "frame": {nomor: {id: [x, y, kedalaman]}}};
    x, y = 0..1 dari kiri-atas gambar; kedalaman <= 0 = di belakang kamera."""
    from bpy_extras.object_utils import world_to_camera_view
    sc = bpy.context.scene
    out = {}
    for f in frames:
        sc.frame_set(int(f))
        row = {}
        for aid, a in actors.items():
            if aid.startswith("fig"):
                continue
            v = world_to_camera_view(sc, sc.camera, a.rig["head"].matrix_world @ a.rig["top"])
            row[aid] = [round(v.x, 4), round(1 - v.y, 4), round(v.z, 2)]
        for key, th in THINGS.items():
            if key.startswith("_p") or key in row:
                continue
            v = world_to_camera_view(sc, sc.camera, th.ob.matrix_world.translation + Vector((0, 0, th.h)))
            row[key] = [round(v.x, 4), round(1 - v.y, 4), round(v.z, 2)]
        out[int(f)] = row
    sc.frame_set(1)
    (OUT / "jangkar.json").write_text(json.dumps({"fps": fps, "frame": out}), encoding="utf-8")


# --- duduk di kursi (2.38, naskah latar_v 2): kursi tepat di bawah tokoh yang duduk, meja kerjanya di depannya,
# dan tokoh tetap duduk sampai benar-benar berdiri/berjalan lagi
KATA_KURSI = re.compile(r"kursi|bangku|sofa|dingklik|jok|lincak|bale|balai|dipan|ranjang|kasur|tempat_tidur|tunggul|"
                        r"pelana|sadel|chair|bench|stool")
KATA_MEJA = re.compile(r"meja|desk|konter|counter|kasir|piano|mesin_jahit|kios|lapak")
AKSI_BERDIRI = {"jalan", "lari", "lompat", "menari", "jatuh", "jongkok", "membungkuk", "menebang", "menggali",
                "mendorong", "menendang", "berpelukan", "berlindung", "angkat_benda", "taruh"}
DUDUK_TITIK = []   # titik tempat tokoh akan duduk (dari naskah, sebelum benda ditempatkan)


def _gerak_duduk(gid):
    """Gerak bebas pustaka yang seluruhnya dikerjakan sambil DUDUK di kursi (paha mendatar, lutut sekitar siku-siku
    di semua kuncinya)? Berjongkok/berlutut/bersila (lutut tertekuk jauh, atau disebut begitu) bukan duduk di kursi."""
    data = gerak_pustaka(gid)
    kunci = (data or {}).get("kunci") or []
    if not kunci or re.search(r"jongkok|berlutut|bersila|squat|kneel|crouch", str(data.get("deskripsi") or ""), re.I):
        return False
    for k in kunci:
        pose = k.get("pose") or {}
        try:
            paha = [float(pose.get("paha_kanan", 0)), float(pose.get("paha_kiri", 0))]
            lutut = [float(pose.get("lutut_kanan", 0)), float(pose.get("lutut_kiri", 0))]
        except (TypeError, ValueError):
            return False
        if not (all(65 <= x <= 115 for x in paha) and all(55 <= x <= 108 for x in lutut)):
            return False
    return True


def _aksi_duduk(act):
    kind = act.get("jenis")
    return kind == "duduk" or (kind == "gerak_bebas" and _gerak_duduk(act.get("gerak")))


def rentang_duduk(aksi, dur):
    """[(mulai, selesai)] masa duduk seorang tokoh: aksi duduk berurutan digabung selama di antaranya tidak ada aksi
    yang perlu berdiri; masa duduk terakhir berlanjut sampai aksi berdiri berikutnya (atau akhir adegan)."""
    aksi = sorted(aksi or [], key=lambda a: float(a.get("mulai", 0)))
    out = []
    for i, a in enumerate(aksi):
        if not _aksi_duduk(a):
            continue
        s = float(a.get("mulai", 0))
        e = float(a.get("selesai", s + 1))
        nxt = dur + 1.0
        for b in aksi[i + 1:]:
            bs = float(b.get("mulai", 0))
            if bs < e - 1e-3 and not _aksi_duduk(b) and (b.get("jenis") in AKSI_BERDIRI or b.get("ke")):
                nxt = min(nxt, bs)   # berdiri di tengah aksi duduk: duduknya berakhir di situ
            if bs >= e - 1e-3 and not _aksi_duduk(b) and (
                    b.get("jenis") in AKSI_BERDIRI or b.get("sasaran") or b.get("ke") or b.get("jenis") == "gerak_bebas"):
                nxt = min(nxt, bs)
                break
        e = max(e, nxt if nxt <= dur else dur + 1.0)
        if out and s <= out[-1][1] + 1e-3:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


def titik_duduk(data, dur):
    """Titik lantai tempat tokoh (data naskah) duduk, untuk tiap masa duduknya."""
    out = []
    for s, _e in rentang_duduk(data.get("aksi"), dur):
        p = v2(data.get("posisi", [0, 0]))
        for a in sorted(data.get("aksi") or [], key=lambda x: float(x.get("mulai", 0))):
            if a.get("jenis") in ("jalan", "lari") and a.get("ke") and float(a.get("selesai", 0)) <= s + 0.3:
                p = v2(a["ke"])
        out.append(p)
    return out


def _tinggi_dudukan(ob, titik):
    """Tinggi permukaan teratas benda `ob` (dan anak-anaknya) di titik-titik dunia (x, y) -> z terbesar, atau None."""
    bpy.context.view_layer.update()
    best = None
    objs = [ob] + [o for o in ob.children_recursive]
    for o in objs:
        if o.type != "MESH" or not len(o.data.polygons):
            continue
        Mi = o.matrix_world.inverted()
        for x, y in titik:
            org = Mi @ Vector((x, y, 50.0))
            dst = Mi @ Vector((x, y, -1.0))
            ok, loc, _n, _i = o.ray_cast(org, (dst - org).normalized())
            if ok:
                z = (o.matrix_world @ loc).z
                best = z if best is None else max(best, z)
    return best


def _pindah_benda(th, p, facing, k, solid=True):
    """Pindahkan benda tetap `th` ke `p` (menghadap `facing`, skala dikali `k`) dan perbarui tapaknya."""
    ob = th.ob
    lama = [th.base.xy + o for o in (th.fp or [Vector((0, 0))])]
    FOOT[:] = [(c, r_) for c, r_ in FOOT if not any((c - q).length < 1e-4 for q in lama)]
    FLAT[:] = [(c, r_) for c, r_ in FLAT if not any((c - q).length < 1e-4 for q in lama)]
    SOLID[:] = [x for x in SOLID if x[0] != th.name]
    ob.scale = ob.scale * k
    ob.location = (p.x, p.y, th.base.z)
    ob.rotation_euler.z = facing
    th.base, th.facing = Vector((p.x, p.y, th.base.z)), facing
    th.r, th.h, th.w = th.r * k, th.h * k, th.w * k
    pts, rr, _top = footprint(ob, p, facing)
    th.fp, th.fr = [c - p for c in pts], rr
    FOOT.extend((c, rr) for c in pts)
    if solid:
        SOLID.append((th.name, pts, rr))


def tata_kursi(actors, dur):
    """Tokoh yang duduk: kursi terdekat dipindah tepat ke bawahnya (menghadap arah tokoh, tingginya disesuaikan),
    meja yang dihadapinya ditaruh di depannya setinggi tangan, dan tokoh tetap duduk sepanjang masa duduknya."""
    benda = list({id(x): x for x in THINGS.values()}.values())
    dipakai = set()
    for a in actors.values():
        if a.id.startswith("fig"):
            continue
        kursi_a = []
        for s0, e1 in rentang_duduk(a.aksi, dur):
            t = s0 + 0.01
            p = a.pos(t)
            S = a.s
            # meja yang dihadapi: `hadap` tokoh, atau meja terdekat di depannya
            meja = THINGS.get(a.hadap) if isinstance(a.hadap, str) else None
            if meja is not None and not KATA_MEJA.search(f"{meja.name} {getattr(meja, 'kind', '')}"):
                meja = None
            if meja is None:
                calon = [x for x in benda if KATA_MEJA.search(f"{x.name} {getattr(x, 'kind', '')}") and not x.acts
                         and id(x) not in dipakai and (x.base.xy - p).length < 1.8]
                meja = min(calon, key=lambda x: (x.base.xy - p).length) if calon else None
            if meja is not None:
                d = meja.base.xy - p
                h = math.atan2(d.x, -d.y) if d.length > 1e-3 else a.facing_target(t, actors, None) or 0.0
            else:
                h = a.facing_target(t, actors, None)
                h = 0.0 if h is None else h
            f = Vector((math.sin(h), -math.cos(h)))
            # kursi: yang terdekat dengan titik duduk
            calon = [x for x in benda if KATA_KURSI.search(f"{x.name} {getattr(x, 'kind', '')}") and not x.acts
                     and id(x) not in dipakai and (x.base.xy - p).length < 1.6]
            kursi = min(calon, key=lambda x: (x.base.xy - p).length) if calon else None
            lift = 0.0
            if kursi is not None:
                dipakai.add(id(kursi))
                _pindah_benda(kursi, p + f * (0.05 * S), h, 1.0, solid=False)
                c = kursi.base.xy
                seat = _tinggi_dudukan(kursi.ob, [(c.x, c.y), (c.x + f.x * 0.08 * S, c.y + f.y * 0.08 * S)])
                if seat is None or seat > 0.9 * kursi.h:
                    seat = 0.42 * kursi.h
                pantat = 0.28 * S
                lift = min(max(0.8 * seat - pantat, 0.0), 0.22 * S)
                k = min(max((pantat + lift) / max(seat, 1e-3), 0.6), 1.15)
                _pindah_benda(kursi, p + f * (0.05 * S), h, k, solid=False)
                info(f"kursi '{kursi.name}' dipasang di bawah '{a.id}' (dudukan {seat * k:.2f} m)")
            else:   # tanpa kursi: duduknya seperti sebelumnya (tidak ditahan, badan tidak diangkat, meja tidak ditata)
                warn(f"tokoh '{a.id}' duduk tanpa kursi/bangku di dekatnya")
                continue
            if meja is not None:
                dipakai.add(id(meja))
                x0, x1, y0, y1, _top = extent(meja.ob)
                sx = meja.ob.scale.x or 1.0
                y0, cx = y0, (x0 + x1) / 2
                # tinggi permukaan meja di depan tokoh (bagian depan meja, tempat tangan bekerja)
                _pindah_benda(meja, p + f * 1.0, h + math.pi, 1.0)
                b = meja.base.xy
                depan = Vector((-f.x, -f.y))
                atas = _tinggi_dudukan(meja.ob, [(b.x + depan.x * (-y0 - 0.12) - f.y * cx, b.y + depan.y * (-y0 - 0.12) + f.x * cx)])
                if atas is None or atas < 0.2:
                    atas = 0.72 * meja.h
                kd = min(max((0.56 * S + lift + 0.04) / atas, 0.7), 1.15)
                jarak = 0.22 * S + (-y0) * kd
                _pindah_benda(meja, p + f * jarak, h + math.pi, kd)
                info(f"meja '{meja.name}' ditaruh di depan '{a.id}' (permukaan {atas * kd:.2f} m)")
            kursi_a.append((s0, e1, lift))
            # tetap duduk sepanjang masa duduknya: satu aksi duduk panjang di bawah aksi-aksi lain
            mulai = -1.0 if s0 <= 0.05 else s0
            selesai = dur + 1.0 if e1 >= dur - 0.05 else e1
            sisa = [x for x in a.aksi if not (x.get("jenis") == "duduk" and s0 - 1e-3 <= float(x.get("mulai", 0)) <= e1)]
            a.aksi = sorted([{"jenis": "duduk", "mulai": mulai, "selesai": selesai, "_kursi": True}] + sisa,
                            key=lambda x: float(x.get("mulai", 0)))
        a.kursi = [(-1.0 if s <= 0.05 else s, dur + 1.0 if e >= dur - 0.05 else e, lf) for s, e, lf in kursi_a]



def main():
    global L, TH, FOG, COLL, SENSOR_W, SENSOR_H
    t_start = time.time()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    COLL = sc.collection
    fps = int(SPEC.get("fps", 24))
    dur = float(SPEC.get("durasi", 5))
    nframes = max(1, int(round(dur * fps)))
    ANIM[0], ANIM[1] = nframes, fps
    lok = SPEC.get("lokasi") or {}
    L = dict(WAKTU.get(lok.get("waktu")) or WAKTU["senja"])
    cuaca = lok.get("cuaca") if lok.get("cuaca") in CUACA else "cerah"
    if SPACE:   # luar angkasa: cahaya sendiri, tanpa cuaca
        L, cuaca = dict(ANGKASA), "cerah"
    if STUDIO:  # studio foto: latar polos + lampu studio, tanpa cuaca
        L, cuaca = studio_preset(lok), "cerah"
    mendung = weather_light(cuaca, lok.get("waktu"))   # hujan/badai/salju: langit tertutup, matahari redup
    if not HUMAN and not STUDIO:   # tokoh kartun: warna tampil apa adanya (Standard), jadi cahaya diturunkan supaya benda tidak silau
        L["energy"], L["amb"], L["sky"] = L["energy"] * 0.86, L["amb"] * 1.0, min(L["sky"], 1.0)
    if GY:   # gaya tambahan: kuat cahaya & warna garis tepi menurut gaya
        L["energy"], L["amb"] = L["energy"] * GY.get("energi_k", 1.0), L["amb"] * GY.get("amb_k", 1.0)
        if GY.get("warna_garis"):
            L["line"] = GY["warna_garis"]
    amb = L["amb"] * lum(lin(L["ambient"]))
    smax = L["energy"] * lum(lin(L["sun"])) / math.pi
    TH = (amb + 0.1 * smax, amb + 0.42 * smax)
    kabut = min(0.9, float(lok.get("kabut", 0.6)) + 0.18 * mendung)
    # kabut jarak (perspektif udara): tipis di cuaca cerah supaya bidikan jauh tetap kontras, tebal bila berkabut
    FOG = (12.0 + 30 * (1 - kabut), 300.0 - 170 * kabut, min(0.9, 0.1 + 0.55 * kabut))
    if SPACE:   # tidak ada udara: benda jauh tidak memudar
        FOG = (1.0e5, 2.0e5, 0.0)
    if STUDIO:  # lantai memudar ke warna latar di kejauhan: tidak ada garis cakrawala
        u_ = max(0.05, float(lok.get("ukuran") or 1.0))
        FOG = (12.0 * u_, 45.0 * u_, 1.0)
    iso = bool(GY and GY.get("iso")) and not SPACE
    if iso:     # kamera sejajar berdiri jauh dari adegan: kabut jarak tidak dipakai
        FOG = (1.0e5, 2.0e5, 0.0)
    seed = int(SPEC.get("benih", 7))
    res = SPEC.get("resolusi", [1080, 1920])
    aspect = float(res[0]) / float(res[1])
    SENSOR_W, SENSOR_H = 36.0 * min(1.0, aspect), 36.0 * min(1.0, 1 / aspect)

    props = SPEC.get("properti") or []
    find_star(props)   # sebelum benda dibangun: bahan planet perlu tahu letak bintangnya
    build_world(nframes, fps)
    build_sun()
    if SPACE:
        space_fill()
    else:
        build_ground(lok.get("tanah", "tanah"))

    # 1. jalur tokoh utama (dari data) -> benda bertitik pasti menghindarinya
    cast = list(SPEC.get("tokoh") or [])
    paths = []
    for data in cast:
        pts = [v2(data.get("posisi", [0, 0]))] + [v2(a["ke"]) for a in (data.get("aksi") or [])
                                                    if a.get("jenis") in ("jalan", "lari") and a.get("ke")]
        paths += list(zip(pts, pts[1:] or pts))
    SASARAN.update(str(x.get("sasaran")) for d_ in cast for x in (d_.get("aksi") or []) if x.get("sasaran"))
    if LATAR_V2:
        DUDUK_TITIK.extend(q for d_ in cast for q in titik_duduk(d_, dur))
    place_fixed(props, seed, paths)
    aim_sun()

    # 2. tokoh utama + kerumunan
    cast += crowd_data(SPEC.get("figuran"), dur, seed, [a for a, _b in paths], paths)
    actors = {}
    for i, data in enumerate(cast):
        spec = complete_spec(data.get("_spec") or load_character(data.get("karakter") or data["id"]))
        rig = build_character(data["id"], spec, lod=bool(data.get("_lod")))
        a = Actor(data, rig, i)
        actors[a.id] = a
        if data.get("pegang"):
            attach_item(a, data["pegang"], seed + i)
        pts = a.path()
        for p, q in zip(pts, pts[1:] or pts):
            CLEAR.append((p, q, 0.9 if data.get("_lod") else 1.1))
        FOOT.append((pts[-1], 0.3))
    if LATAR_V2:
        tata_kursi(actors, dur)
    siapkan_interaksi(actors, dur)   # sasaran interaksi: mendekat, mitra, bola melambung, serah-terima
    siapkan_bawa(actors, {d.get("id"): d for d in cast}, seed)   # cara membawa benda, angkat & taruh

    # 3. kamera -> jalur & garis pandangnya juga bebas benda sebaran
    if KOREO:
        koreo_siap(fps, nframes)
        if AIR:
            air_panggung(fps, nframes)
        elif BEBAS:
            panggung_bangun(fps, nframes, seed)
        track, plan = koreo_track(fps, nframes), []
    else:
        track, plan = camera_track(SPEC.get("kamera"), actors, fps, nframes)
    for cam, look, _lens, _blur in track[::6]:
        CLEAR.append((cam.xy, cam.xy, 0.9))
        CLEAR.append((cam.xy, look.xy, 0.5))
    place_scatter(props, seed)
    if AIR:
        air_lampu()
        try:
            air_gelembung(track, fps, nframes, seed)
        except Exception as e:   # noqa: BLE001 - tanpa bola air pun videonya tetap jadi
            warn(f"bola air melayang gagal dibuat: {e!r}")
    elif BEBAS:
        panggung_tunda(track, fps, nframes, seed)
    elif STUDIO:
        studio_lights()
    if LATAR_V2 and not SPACE and not STUDIO:   # naskah baru: hanya isi latar yang disebut lokasinya (relevan)
        latar_belakang(lok, track, seed, actors)
        info(f"latar belakang: {sum(1 for o in bpy.data.objects if o.name.startswith('latar_') and o.parent is None)} "
             f"benda, {GAGAL_LATAR[0]} tidak dapat tempat")
        latar_depan(lok, track, actors, iso)
        tabur(lok, random.Random(seed + 5), actors, track)
    elif lok.get("hiasan", True) and not SPACE and not STUDIO:
        HALUS[0] = True
        dress(lok.get("tanah", "tanah"), lok.get("waktu"), random.Random(seed + 5),
              [cam.xy for cam, _look, _lens, _blur in track[::8]])
        HALUS[0] = False
    build_camera(iso_track(track) if iso else track)
    if LATAR_V2 and not iso:   # bidikan sudut pandang tokoh: tokoh si "mata kamera" tidak dirender (kamera di kepalanya)
        sembunyi = {}
        for sh in SPEC.get("kamera") or []:
            tg = sh.get("target") or []
            if sh.get("jenis") == "pov" and tg and tg[0] in actors:
                f0 = int(round(float(sh.get("mulai") or 0) * fps)) + 1
                f1 = int(round(float(sh.get("selesai") or dur) * fps)) + 1
                sembunyi.setdefault(tg[0], []).append((f0, f1))
        for aid, rentang in sembunyi.items():
            root = actors[aid].rig.get("root")
            if root is None:
                continue
            for o in [root] + list(root.children_recursive):
                for f in range(1, nframes + 2):
                    h = any(f0 <= f < f1 for f0, f1 in rentang)
                    if f == 1 or h != any(f0 <= f - 1 < f1 for f0, f1 in rentang):
                        o.hide_render = h
                        o.keyframe_insert("hide_render", frame=f)
                if o.animation_data and o.animation_data.action:
                    for fc in o.animation_data.action.fcurves:
                        if fc.data_path == "hide_render":
                            for kp in fc.keyframe_points:
                                kp.interpolation = "CONSTANT"
    face_camera()
    animate(actors, track, fps, nframes)
    serah_terima(fps, nframes)
    for th in {id(x): x for x in THINGS.values()}.values():
        th.animate(fps, nframes)
    animate_joints(fps, nframes)
    if KOREO:
        koreo_gerak(fps, nframes)
    try:   # tumbuhan bergoyang ditiup angin
        animate_sway(fps, nframes)
    except Exception as e:   # noqa: BLE001 - hiasan gerak tidak boleh menggagalkan adegan
        warn(f"goyangan tumbuhan gagal dibuat: {e!r}")

    frames_dir = OUT / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    setup_render(fps, nframes, frames_dir)
    try:   # pemeriksaan: apakah isi naskah benar-benar tampak di layar
        rep = audit(actors, plan, fps, nframes)
    except Exception as e:   # pemeriksaan tidak boleh menggagalkan render
        rep = REPORT
        warn(f"pemeriksaan adegan gagal dijalankan: {e!r}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "laporan.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    info(f"pemeriksaan: {len(rep['serius'])} masalah serius, {len(rep['peringatan'])} peringatan, figuran "
         f"{sum(g['ditempatkan'] for g in rep['figuran'])}/{sum(g['diminta'] for g in rep['figuran'])} ditempatkan")
    if AUDIT_ONLY:
        return
    if SPEC.get("jangkar"):   # film dengan teks di layar: catat titik tempelnya (tiap 2 frame; disisipkan saat dipakai)
        try:
            text_anchors(STILLS or sorted(set(range(1, nframes + 1, 2)) | {nframes}), actors, fps)
        except Exception as e:   # noqa: BLE001 - teks tanpa titik tempel masih lebih baik daripada adegan gagal
            warn(f"titik tempel teks gagal dicatat: {e!r}")
    # cuaca & efek udara dibangun SETELAH pemeriksaan: hujan/asap tidak boleh dihitung "menutupi wajah" tokoh
    try:
        if not SPACE and not STUDIO:
            build_weather(cuaca, lok.get("tanah", "tanah"), track, fps, nframes, seed)
    except Exception as e:   # noqa: BLE001
        warn(f"cuaca '{cuaca}' gagal dibuat: {e!r}")
    efek = [e for e in SPEC.get("efek") or []   # luar angkasa: tidak ada burung, debu tanah atau cipratan air
            if not (SPACE and isinstance(e, dict) and e.get("jenis") in ("burung", "debu", "percikan"))]
    build_effects(efek, lok.get("tanah", "tanah"), fps, nframes, seed)
    if KOREO:
        koreo_efek(fps, nframes, seed)
    info(f"adegan siap dalam {time.time() - t_start:.1f} dtk: {len(bpy.data.objects)} objek, {len(actors)} tokoh, "
         f"{nframes} frame, mesin {sc.render.engine}")

    def _progress(scene, *_):
        print(f"PROGRESS {scene.frame_current} {scene.frame_end}", flush=True)

    t_render = time.time()
    if STILLS:  # hanya beberapa frame (cek cepat tampilan / gambar sampul)
        for f in STILLS:
            sc.frame_set(min(max(1, f), nframes))
            sc.render.filepath = str(frames_dir / f"f_{f:04d}.png")
            bpy.ops.render.render(write_still=True)
            print(f"PROGRESS {f} {nframes}", flush=True)
    else:
        bpy.app.handlers.render_post.append(_progress)
        bpy.ops.render.render(animation=True)
    info(f"render selesai dalam {time.time() - t_render:.1f} dtk")


main()
