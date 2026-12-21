"""Kotak alat PEMAHAT BENDA (generasi 2) — dijalankan DI DALAM Blender oleh studio3d/build.py.

Benda generasi 2 dirancang Claude sebagai kode pendek yang memanggil kotak alat ini (`K`): bentuk organik yang halus
(bola lonjong, benda putar, tabung melengkung, daun, lembaran), pengubah bentuk (runcing, tekuk, puntir, gembung,
derau, halus), peleburan beberapa bentuk menjadi satu badan utuh (hewan, buah, akar), dan warna per titik (gradasi,
noda, semburat) — jauh lebih rinci daripada susunan kotak-bola-silinder generasi 1 (p_rakitan).

Kodenya sendiri diperiksa dan dibatasi oleh kode_aman.py: hanya boleh menghitung dan memanggil `K`.
Satuan meter, Z ke atas, depan benda = -Y, titik (0, 0, 0) = tengah alas benda di tanah.
"""
import math

import bmesh
import bpy
from mathutils import Matrix, Vector, noise

AX = {"x": 0, "y": 1, "z": 2}
MAX_VERTS = 700000
MAX_PARTS = 900
MAX_VERTS_SUSUNAN = 3000000   # benda yang memuat aset lain (K.pakai): jumlah titik seluruh susunan
MAX_PARTS_SUSUNAN = 4000
HOOK = {}      # diisi build.py: alb (warna hex -> linear), bm_lathe, bm_loft, bm_extrude, coll (koleksi adegan)


def pasang(**hooks):
    HOOK.update(hooks)


def _rgb(warna):
    c = HOOK["alb"](warna)
    return (c[0], c[1], c[2])


# ---------------------------------------------------------------- warna: campuran seperti yang dilihat mata (OKLab)
def _ke_lab(c):
    """RGB linear -> OKLab (Björn Ottosson). Peralihan dihitung di sini supaya ungu -> merah tidak lewat warna kusam
    dan gelap -> terang berangsur rata seperti yang dilihat mata."""
    r, g, b = (max(0.0, float(x)) for x in c[:3])
    l_ = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m_ = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s_ = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return (0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_,
            1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_,
            0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_)


def _dari_lab(L, a, b):
    l_ = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m_ = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s_ = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3
    return (max(0.0, 4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_),
            max(0.0, -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_),
            max(0.0, -0.0041960863 * l_ - 0.7034186147 * m_ + 1.7076147010 * s_))


def _campur_lab(c1, c2, f):
    p, q = _ke_lab(c1), _ke_lab(c2)
    return _dari_lab(*(p[i] + (q[i] - p[i]) * f for i in range(3)))


def _campur_rgb(c1, c2, f):
    return tuple(c1[i] + (c2[i] - c1[i]) * f for i in range(3))


def _campur(c1, c2, f):
    """Campuran dua warna linear. Rancangan baru (warna_v 2) memakai OKLab; rancangan lama tetap seperti dulu."""
    return _campur_lab(c1, c2, f) if HOOK.get("warna2") else _campur_rgb(c1, c2, f)


def _hex_lin(h):
    """'#rrggbb' -> RGB linear TANPA batas kecerahan (untuk menghitung warna, bukan untuk bahan)."""
    s = str(h).strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    try:
        c = [int(s[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    except (ValueError, IndexError):
        raise RuntimeError(f"warna tidak dikenal: {h!r} (tulis '#rrggbb')") from None
    return tuple(x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c)


def _lin_hex(c):
    out = []
    for x in c[:3]:
        x = min(1.0, max(0.0, float(x)))
        x = x * 12.92 if x <= 0.0031308 else 1.055 * x ** (1 / 2.4) - 0.055
        out.append(round(min(1.0, max(0.0, x)) * 255))
    return "#%02x%02x%02x" % tuple(out)


def _henti(daftar):
    """Daftar warna bertingkat -> [(posisi 0..1, rgb linear)]. Unsurnya "#rrggbb" (rata) atau (posisi, "#rrggbb")."""
    if not isinstance(daftar, (list, tuple)) or len(daftar) < 2:
        raise RuntimeError("daftar warna bertingkat butuh paling sedikit 2 warna")
    out = []
    for i, w in enumerate(list(daftar)[:12]):
        if isinstance(w, (list, tuple)) and len(w) == 2:
            out.append((min(1.0, max(0.0, float(w[0]))), _rgb(w[1])))
        else:
            out.append((i / (len(daftar[:12]) - 1), _rgb(w)))
    out.sort(key=lambda t: t[0])
    return out


def _warna_di(henti, t):
    if t <= henti[0][0]:
        return henti[0][1]
    for (t0, c0), (t1, c1) in zip(henti, henti[1:]):
        if t <= t1:
            return _campur_lab(c0, c1, (t - t0) / max(t1 - t0, 1e-6))
    return henti[-1][1]


def _padatkan(bm, sasaran=0.035, tambah_maks=6000):
    """Bidang lebar (tutup bulat, potongan buah, sisi datar) hanya punya titik di tepinya, padahal warna disimpan per
    titik: gradasi di bidang itu tidak terlihat. Bidang bersisi banyak diberi titik tengah, sisi yang panjang dibagi,
    sampai cukup rapat (bentuknya tidak berubah)."""
    n0 = len(bm.verts)
    besar = [f for f in bm.faces if len(f.verts) > 5]
    if besar:
        bmesh.ops.poke(bm, faces=besar)
    lo = Vector((min(v.co.x for v in bm.verts), min(v.co.y for v in bm.verts), min(v.co.z for v in bm.verts)))
    hi = Vector((max(v.co.x for v in bm.verts), max(v.co.y for v in bm.verts), max(v.co.z for v in bm.verts)))
    batas = max((hi - lo).length * sasaran, 1e-5)
    for _ in range(3):
        panjang = [e for e in bm.edges if e.calc_length() > batas]
        if not panjang or len(bm.verts) - n0 + len(panjang) > tambah_maks:
            break
        bmesh.ops.subdivide_edges(bm, edges=panjang, cuts=1, use_grid_fill=True)
        bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4])


def _axis(name):
    return AX.get(str(name).lower()[:1], 2)


def _via_object(bm, setup):
    """bmesh -> objek sementara + modifier -> mesh hasilnya -> bmesh baru (atribut warna ikut kalau modifier menjaganya)."""
    me = bpy.data.meshes.new("_pahat")
    bm.to_mesh(me)
    ob = bpy.data.objects.new("_pahat", me)
    HOOK["coll"].objects.link(ob)
    try:
        setup(ob)
        bpy.context.view_layer.update()
        ev = ob.evaluated_get(bpy.context.evaluated_depsgraph_get())
        m2 = bpy.data.meshes.new_from_object(ev)
        out = bmesh.new()
        out.from_mesh(m2)
        bpy.data.meshes.remove(m2)
    finally:
        bpy.data.objects.remove(ob)
        bpy.data.meshes.remove(me)
    return out


class Bentuk:
    """Satu bentuk yang masih bisa diubah. Semua pengubah mengembalikan bentuk itu sendiri (bisa dirangkai)."""

    def __init__(self, bm, halus=True):
        self._bm = bm
        self._smooth = halus
        self._M = Matrix.Identity(4)   # penempatan sejak dibuat (dipakai pewarnaan: warna dihitung di ruang asal bentuk)
        self._ops = []

    # ---------------------------------------------------------------- ukuran
    def _bounds(self):
        lo, hi = Vector((1e9, 1e9, 1e9)), Vector((-1e9, -1e9, -1e9))
        for v in self._bm.verts:
            for k in range(3):
                lo[k], hi[k] = min(lo[k], v.co[k]), max(hi[k], v.co[k])
        if lo.x > hi.x:
            lo = hi = Vector((0, 0, 0))
        return lo, hi

    def ukuran(self):
        lo, hi = self._bounds()
        return (hi.x - lo.x, hi.y - lo.y, hi.z - lo.z)

    def tengah(self):
        lo, hi = self._bounds()
        return ((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, (lo.z + hi.z) / 2)

    def batas(self):
        lo, hi = self._bounds()
        return ((lo.x, lo.y, lo.z), (hi.x, hi.y, hi.z))

    # ---------------------------------------------------------------- penempatan
    def _xf(self, M):
        bmesh.ops.transform(self._bm, matrix=M, verts=self._bm.verts)
        self._M = M @ self._M
        return self

    def geser(self, x=0.0, y=0.0, z=0.0):
        return self._xf(Matrix.Translation((float(x), float(y), float(z))))

    def putar(self, x=0.0, y=0.0, z=0.0):
        """Putar terhadap titik (0, 0, 0): x lalu y lalu z, dalam derajat."""
        M = (Matrix.Rotation(math.radians(z), 4, "Z") @ Matrix.Rotation(math.radians(y), 4, "Y")
             @ Matrix.Rotation(math.radians(x), 4, "X"))
        return self._xf(M)

    def skala(self, x=1.0, y=None, z=None):
        y = x if y is None else y
        z = x if z is None else z
        if x * y * z < 0 and getattr(self, "_gambar", None):
            raise RuntimeError("lembar bergambar tidak boleh dicerminkan (skala negatif): gambar pengguna harus "
                               "tampil apa adanya")
        if x * y * z < 0:
            bmesh.ops.reverse_faces(self._bm, faces=self._bm.faces[:])
        return self._xf(Matrix.Diagonal((float(x), float(y), float(z), 1.0)))

    # ---------------------------------------------------------------- pengubah bentuk (pakai SEBELUM ditempatkan)
    def _span(self, sumbu):
        a = _axis(sumbu)
        lo, hi = self._bounds()
        return a, lo, hi, max(hi[a] - lo[a], 1e-6)

    def runcing(self, akhir=0.5, awal=1.0, sumbu="z"):
        """Penampang mengecil/membesar sepanjang sumbu: di ujung bawah x `awal`, di ujung atas x `akhir`."""
        a, lo, hi, span = self._span(sumbu)
        b, c = [k for k in range(3) if k != a]
        cb, cc = (lo[b] + hi[b]) / 2, (lo[c] + hi[c]) / 2
        for v in self._bm.verts:
            k = awal + (akhir - awal) * (v.co[a] - lo[a]) / span
            v.co[b], v.co[c] = cb + (v.co[b] - cb) * k, cc + (v.co[c] - cc) * k
        return self

    def tekuk(self, derajat=30.0, sumbu="z", arah="x"):
        """Lengkungkan bentuk sepanjang `sumbu` ke arah `arah` (seperti membengkokkan batang)."""
        th = math.radians(derajat)
        if abs(th) < 1e-4:
            return self
        a, lo, hi, span = self._span(sumbu)
        b = _axis(arah)
        if b == a:
            return self
        cb, R = (lo[b] + hi[b]) / 2, span / th
        for v in self._bm.verts:
            ph, d = th * (v.co[a] - lo[a]) / span, v.co[b] - cb
            v.co[a], v.co[b] = lo[a] + (R - d) * math.sin(ph), cb + R - (R - d) * math.cos(ph)
        return self

    def puntir(self, derajat=45.0, sumbu="z"):
        a, lo, hi, span = self._span(sumbu)
        b, c = [k for k in range(3) if k != a]
        cb, cc = (lo[b] + hi[b]) / 2, (lo[c] + hi[c]) / 2
        for v in self._bm.verts:
            ang = math.radians(derajat) * (v.co[a] - lo[a]) / span
            x, y = v.co[b] - cb, v.co[c] - cc
            v.co[b], v.co[c] = cb + x * math.cos(ang) - y * math.sin(ang), cc + x * math.sin(ang) + y * math.cos(ang)
        return self

    def gembung(self, kuat=0.3, pusat=0.5, lebar=0.4, sumbu="z"):
        """Menggembung (kuat > 0) atau mengempis (kuat < 0) di sekitar posisi `pusat` (0..1) sepanjang sumbu."""
        a, lo, hi, span = self._span(sumbu)
        b, c = [k for k in range(3) if k != a]
        cb, cc = (lo[b] + hi[b]) / 2, (lo[c] + hi[c]) / 2
        for v in self._bm.verts:
            t = (v.co[a] - lo[a]) / span
            k = 1.0 + kuat * math.exp(-2.0 * ((t - pusat) / max(lebar, 1e-3)) ** 2)
            v.co[b], v.co[c] = cb + (v.co[b] - cb) * k, cc + (v.co[c] - cc) * k
        return self

    def derau(self, kuat=0.01, skala=4.0, benih=0):
        """Permukaan tak rata alami: tiap titik digeser derau sepanjang arah permukaannya (kuat dalam meter)."""
        self._bm.normal_update()
        off = Vector((benih * 13.1 + 1.7, benih * 7.7 + 4.2, benih * 3.3 + 9.1))
        for v in self._bm.verts:
            n = noise.noise(v.co * skala + off) + 0.5 * noise.noise(v.co * skala * 2.3 + off)
            v.co += v.normal * (n * kuat)
        return self

    def ratakan(self, z=0.0):
        """Bagian di bawah ketinggian z diratakan (alas benda yang duduk di tanah atau meja)."""
        for v in self._bm.verts:
            if v.co.z < z:
                v.co.z = z
        return self

    def halus(self, tingkat=1):
        """Perhalus permukaan (menambah bidang dan membulatkan sudut): bentuk jadi organik, bukan bersegi."""
        lv = max(1, min(3, int(tingkat)))
        if len(self._bm.verts) * (4 ** lv) > 250000:
            lv = 1
        self._bake(None)

        def setup(ob):
            md = ob.modifiers.new("h", "SUBSURF")
            md.levels = md.render_levels = lv

        new = _via_object(self._bm, setup)
        self._bm.free()
        self._bm, self._smooth = new, True
        return self

    def tajam(self):
        """Permukaan berbidang tegas (kristal, batu potong, logam bersudut)."""
        self._smooth = False
        return self

    def salin(self):
        b = Bentuk(self._bm.copy(), self._smooth)
        b._M, b._ops = self._M.copy(), list(self._ops)
        if getattr(self, "_gambar", None):
            b._gambar = self._gambar
        return b

    def cermin(self, sumbu="x"):
        """Salinan yang dicerminkan terhadap bidang tegak lurus sumbu (kaki kiri dari kaki kanan)."""
        if getattr(self, "_gambar", None):
            raise RuntimeError("lembar bergambar tidak boleh dicerminkan: gambar pengguna harus tampil apa adanya")
        b = self.salin()
        s = [1.0, 1.0, 1.0]
        s[_axis(sumbu)] = -1.0
        return b.skala(*s)

    # ---------------------------------------------------------------- warna per titik
    def _op(self, *data):
        self._ops.append((self._M.copy(),) + data)
        return self

    def cat(self, warna):
        """Satu warna rata untuk seluruh bentuk."""
        return self._op("cat", _rgb(warna))

    def gradasi(self, warna_awal, warna_akhir=None, sumbu="z", dari=0.0, sampai=1.0, lengkung=1.0):
        """Warna berangsur dari `warna_awal` (ujung bawah sumbu) ke `warna_akhir` (ujung atas); `dari`/`sampai` =
        rentang 0..1 tempat peralihannya; lengkung > 1 = warna awal lebih luas. warna_awal boleh DAFTAR warna
        bertingkat ["#..", "#..", "#.."] atau [(posisi, "#.."), ...] (warna_akhir lalu dikosongkan)."""
        if warna_akhir is None or isinstance(warna_awal, (list, tuple)):
            henti = _henti(warna_awal if warna_akhir is None else list(warna_awal) + [warna_akhir])
            return self._op("bertingkat", henti, _axis(sumbu), float(dari), float(sampai), float(lengkung))
        return self._op("gradasi", _rgb(warna_awal), _rgb(warna_akhir), _axis(sumbu), float(dari), float(sampai),
                        float(lengkung))

    def noda(self, warna, kuat=0.5, skala=6.0, benih=0, tajam=1.0):
        """Bercak warna tak beraturan (belang, bintik matang, karat, lumut); tajam > 1 = tepi bercak lebih tegas."""
        return self._op("noda", _rgb(warna), float(kuat), float(skala), float(benih), float(tajam))

    def sisi(self, warna, arah=(0.0, -1.0, 0.0), kuat=0.6, tajam=1.5):
        """Semburat warna di satu sisi bentuk (pipi merah buah yang kena matahari, sisi gelap, bagian bawah pucat)."""
        d = Vector([float(v) for v in arah][:3])
        return self._op("sisi", _rgb(warna), (d.normalized() if d.length > 1e-6 else Vector((0, 0, 1))), float(kuat),
                        float(tajam))

    def melingkar(self, warna_tengah, warna_tepi=None, sumbu="z", dari=0.0, sampai=1.0, lengkung=1.0):
        """Warna berangsur dari TENGAH ke TEPI, diukur melintang `sumbu` (daging buah yang dibelah: kuning di tengah,
        kemerahan dekat kulit; penampang batang; bunga; mata). warna_tengah boleh daftar warna bertingkat
        ["#..", "#..", ...] dari tengah ke tepi (warna_tepi lalu dikosongkan)."""
        henti = _henti(warna_tengah if warna_tepi is None else [warna_tengah, warna_tepi])
        return self._op("lingkar", henti, _axis(sumbu), float(dari), float(sampai), float(lengkung))

    def lekuk(self, warna, kuat=0.5, tajam=1.5):
        """Warna di LEKUKAN (kerut, celah, alur, pangkal): biasanya lebih gelap. Kerut prem, celah kulit kayu, alur
        daun, lipatan kain."""
        return self._op("lekuk", _rgb(warna), float(kuat), float(tajam), 1.0)

    def tonjol(self, warna, kuat=0.4, tajam=1.5):
        """Warna di TONJOLAN dan tepi yang menonjol (punggung kerut, rusuk, tepi aus): biasanya lebih terang/pudar."""
        return self._op("lekuk", _rgb(warna), float(kuat), float(tajam), -1.0)

    def _bake(self, base):
        """Tuliskan warna ke titik-titik. Lapisan "c": rgb + alfa (0 = belum diwarnai, memakai warna bagian)."""
        bm = self._bm
        lay = bm.verts.layers.float_color.get("c")
        if lay is None:
            if not self._ops and base is None:
                return
            lay = bm.verts.layers.float_color.new("c")
            for v in bm.verts:
                v[lay] = (0.0, 0.0, 0.0, 0.0)
        cur_inv = self._M.inverted_safe()
        # lekuk dihitung dari bentuk ASLI: titik tambahan pemadatan duduk di bidang datar, sedikit di bawah permukaan
        # lengkung, dan akan terbaca sebagai alur palsu berpola kotak
        lekuk = _lekukan(bm) if any(op[1] == "lekuk" for op in self._ops) else None   # lapisan titik "lk"
        if HOOK.get("warna2") and any(op[1] != "cat" for op in self._ops) and len(bm.verts) >= 3:
            # titik tambahan mendapat nilai "lk" rata-rata titik asalnya; sebelum .halus() lebih hemat (subsurf
            # mengalikan semua titik dengan empat dan menghaluskan warnanya sendiri)
            _padatkan(bm, *((0.035, 6000) if base is not None else (0.07, 1500)))
        for op in self._ops:
            T = op[0] @ cur_inv                      # koordinat sekarang -> koordinat saat pewarnaan itu diminta
            pts = [T @ v.co for v in bm.verts]
            kind = op[1]
            if kind == "cat":
                for v in bm.verts:
                    v[lay] = (*op[2], 1.0)
                continue
            if not pts:
                continue
            lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
            hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
            mid = (lo + hi) / 2
            for v, p in zip(bm.verts, pts):
                c = v[lay]
                r, g, b, a = (c[0], c[1], c[2], c[3])
                if a < 0.999 and base is not None:   # belum diwarnai penuh: alasnya warna bagian
                    r, g, b = base[0] * (1 - a) + r * a, base[1] * (1 - a) + g * a, base[2] * (1 - a) + b * a
                if kind == "gradasi":
                    _k, _n, ca, cb, ax, t0, t1, pw = op
                    t = (p[ax] - lo[ax]) / max(hi[ax] - lo[ax], 1e-6)
                    f = min(1.0, max(0.0, (t - t0) / max(t1 - t0, 1e-6))) ** pw
                    v[lay] = (*_campur(ca, cb, f), 1.0)
                    continue
                if kind in ("bertingkat", "lingkar"):
                    _k, _n, henti, ax, t0, t1, pw = op
                    if kind == "bertingkat":
                        t = (p[ax] - lo[ax]) / max(hi[ax] - lo[ax], 1e-6)
                    else:                            # jarak dari sumbu tengah, dibagi setengah lebar bentuk (elips)
                        q2 = 0.0
                        for k in range(3):
                            if k != ax:
                                q2 += ((p[k] - mid[k]) / max((hi[k] - lo[k]) / 2, 1e-6)) ** 2
                        t = min(1.0, math.sqrt(q2))
                    f = min(1.0, max(0.0, (t - t0) / max(t1 - t0, 1e-6))) ** pw
                    v[lay] = (*_warna_di(henti, f), 1.0)
                    continue
                if kind == "lekuk":
                    _k, _n, col, kuat, sharp, arah = op
                    f = max(0.0, v[lekuk] * arah) ** max(sharp, 0.05) * kuat
                elif kind == "noda":
                    _k, _n, col, kuat, sk, seed, sharp = op
                    n = noise.noise(p * sk + Vector((seed * 5.3 + 2.1, seed * 3.7 + 6.4, seed * 9.1 + 0.8)))
                    f = min(1.0, max(0.0, 0.5 + n * 1.4)) ** max(sharp, 0.05) * kuat
                else:                                # sisi
                    _k, _n, col, d, kuat, sharp = op
                    q = p - mid
                    f = (max(0.0, q.normalized().dot(d)) if q.length > 1e-6 else 0.0) ** max(sharp, 0.05) * kuat
                f = min(1.0, max(0.0, f))
                v[lay] = (*_campur((r, g, b), col, f), 1.0 if base is not None or a >= 0.999 else max(a, f))
        self._ops = []
        if lekuk is not None:
            bm.verts.layers.float.remove(lekuk)
        if base is not None:                          # titik yang belum diwarnai memakai warna bagian
            for v in bm.verts:
                c = v[lay]
                a = c[3]
                if a < 0.999:
                    v[lay] = (base[0] * (1 - a) + c[0] * a, base[1] * (1 - a) + c[1] * a, base[2] * (1 - a) + c[2] * a, 1.0)


def _lekukan(bm):
    """Seberapa cekung (+) atau cembung (-) tiap titik, kira-kira -1..1, dinormalkan terhadap bentuknya sendiri;
    lengkung bentuk secara keseluruhan tidak dihitung. Disimpan di lapisan titik sementara "lk" (dikembalikan)."""
    bm.verts.index_update()
    bm.normal_update()
    nilai = {}
    for v in bm.verts:
        if not v.link_edges:
            continue
        s = 0.0
        for e in v.link_edges:
            d = e.other_vert(v).co - v.co
            if d.length > 1e-9:
                s += v.normal.dot(d.normalized())
        nilai[v.index] = s / len(v.link_edges)
    tetangga = [(v.index, [e.other_vert(v).index for e in v.link_edges]) for v in bm.verts if v.link_edges]

    def ratakan(d, kali):
        for _ in range(kali):
            d = {i: 0.5 * d.get(i, 0.0) + 0.5 * sum(d.get(j, 0.0) for j in nb) / len(nb) for i, nb in tetangga}
        return d

    # sedikit diratakan (tidak berbintik per titik); lengkung bentuk secara keseluruhan (bola selalu cembung) dibuang,
    # jadi yang tersisa hanya kerut/alur/tonjolan setempat
    dekat = ratakan(nilai, 1)
    luas = ratakan(dekat, 10)
    nilai = {i: dekat[i] - luas.get(i, 0.0) for i in dekat}
    lk = bm.verts.layers.float.get("lk") or bm.verts.layers.float.new("lk")
    urut = sorted(abs(x) for x in nilai.values()) or [0.0]
    skala = max(urut[min(len(urut) - 1, int(len(urut) * 0.95))], 1e-6)
    for v in bm.verts:
        v[lk] = max(-1.0, min(1.0, nilai.get(v.index, 0.0) / skala))
    return lk


class Alat:
    """Kotak alat `K` yang dipanggil kode perancang benda."""

    def __init__(self, benih=0):
        self._parts, self._joints, self._seed, self._count = [], [], float(benih), 0
        self._anak, self._tamu = False, 0     # _anak: alat ini sedang membangun aset yang dipakai aset lain
        self._pakai = []                      # tiap K.pakai: {"id", "kel" (nomor urut 1..), "poros"}
        self._sumber = None                   # rancangan (spec) benda ini: sumber gambar acuan untuk K.warna_acuan
        self._pipet = []                      # hasil K.warna_acuan (dilaporkan ke perancang)
        import random
        self._rng = random.Random(int(benih))

    # ---------------------------------------------------------------- bentuk
    def bola(self, r=0.5, rx=None, ry=None, rz=None, segi=32):
        """Bola / bola lonjong berpusat di (0,0,0). r = jari-jari; rx, ry, rz = jari-jari per sumbu."""
        bm = bmesh.new()
        seg = max(8, min(64, int(segi)))
        bmesh.ops.create_uvsphere(bm, u_segments=seg, v_segments=max(6, seg // 2), radius=1.0)
        bmesh.ops.scale(bm, vec=(rx or r, ry or r, rz or r), verts=bm.verts)
        return Bentuk(bm)

    def kotak(self, x=1.0, y=1.0, z=1.0, bulat=0.0):
        """Kotak berpusat di (0,0,0); bulat = jari-jari pembulatan tepinya (meter)."""
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.scale(bm, vec=(x, y, z), verts=bm.verts)
        r = min(float(bulat), 0.49 * min(x, y, z))
        if r > 1e-4:
            bmesh.ops.bevel(bm, geom=bm.edges[:], offset=r, segments=3, profile=0.5, affect="EDGES")
        return Bentuk(bm, halus=r > 1e-4)

    def silinder(self, r=0.5, t=1.0, r_atas=None, segi=28):
        """Silinder/kerucut terpancung BERDIRI: alas (jari-jari r) di z = 0, puncak (jari-jari r_atas) di z = t."""
        bm = bmesh.new()
        top = r if r_atas is None else max(0.0, float(r_atas))
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=max(6, min(64, int(segi))),
                              radius1=max(r, 1e-4), radius2=max(top, 1e-4), depth=t)
        bmesh.ops.translate(bm, vec=(0, 0, t / 2), verts=bm.verts)
        return Bentuk(bm)

    def kerucut(self, r=0.5, t=1.0, segi=28):
        return self.silinder(r, t, 0.0, segi)

    def putar(self, profil, segi=36):
        """Benda putar (vas, botol, buah, mangkuk, lonceng): garis profil [(r, z), ...] diputar mengelilingi sumbu Z."""
        pts = [(max(0.0, float(p[0])), float(p[1])) for p in profil if len(p) >= 2]
        return Bentuk(HOOK["bm_lathe"](pts)) if len(pts) >= 2 else self.bola(0.1)

    def lambung(self, penampang, bentuk="bulat"):
        """Badan memanjang sepanjang X dari irisan-irisan [(x, lebar, tinggi, z_bawah), ...]; bentuk bulat|kotak|u."""
        rows = [[float(v) for v in row[:4]] for row in penampang if len(row) >= 4]
        return Bentuk(HOOK["bm_loft"](rows, bentuk)) if len(rows) >= 2 else self.bola(0.1)

    def lempeng(self, garis, tebal=0.02):
        """Lembaran dari garis tepi [(x, z), ...] (tampak depan), setebal `tebal` ke arah Y."""
        pts = [[float(p[0]), float(p[1])] for p in garis if len(p) >= 2]
        return Bentuk(HOOK["bm_extrude"](pts, tebal), halus=False) if len(pts) >= 3 else self.kotak(0.1, tebal, 0.1)

    def cincin(self, r=0.5, tebal=0.05, segi=36):
        """Cincin/donat mendatar (sumbu Z) berpusat di (0,0,0): r = jari-jari ke tengah pipa, tebal = garis tengah pipa."""
        bm = bmesh.new()
        n, m, rr = max(8, min(72, int(segi))), 10, max(1e-4, tebal / 2)
        rings = [[bm.verts.new(((r + rr * math.cos(2 * math.pi * j / m)) * math.cos(2 * math.pi * i / n),
                                (r + rr * math.cos(2 * math.pi * j / m)) * math.sin(2 * math.pi * i / n),
                                rr * math.sin(2 * math.pi * j / m))) for j in range(m)] for i in range(n)]
        for i in range(n):
            a, b = rings[i], rings[(i + 1) % n]
            for j in range(m):
                bm.faces.new((a[j], b[j], b[(j + 1) % m], a[(j + 1) % m]))
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        return Bentuk(bm)

    def tabung(self, titik, jari=0.05, segi=12, tutup=True):
        """Batang melengkung melewati titik-titik [(x, y, z), ...] (tangkai, kaki, ekor, akar, pegangan, tali, tanduk).
        jari = jari-jari, satu angka atau daftar angka per titik (boleh mengecil ke ujung). Jalurnya dihaluskan."""
        pts = [Vector([float(v) for v in p[:3]]) for p in titik if len(p) >= 3]
        if len(pts) < 2:
            return self.bola(0.05)
        rad = [float(jari)] * len(pts) if isinstance(jari, (int, float)) else [float(v) for v in jari]
        rad = (rad + [rad[-1]] * len(pts))[:len(pts)]
        path, radii = [], []
        if len(pts) >= 3:                       # jalur dihaluskan (Catmull-Rom), 4 ruas di antara tiap dua titik
            ext = [pts[0] * 2 - pts[1]] + pts + [pts[-1] * 2 - pts[-2]]
            for i in range(len(pts) - 1):
                p0, p1, p2, p3 = ext[i], ext[i + 1], ext[i + 2], ext[i + 3]
                for k in range(4):
                    t = k / 4
                    path.append(0.5 * ((2 * p1) + (-p0 + p2) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t * t
                                       + (-p0 + 3 * p1 - 3 * p2 + p3) * t ** 3))
                    radii.append(rad[i] + (rad[i + 1] - rad[i]) * t)
            path.append(pts[-1])
            radii.append(rad[-1])
        else:
            path, radii = pts, rad
        seg = max(5, min(32, int(segi)))
        bm = bmesh.new()
        rings, ref = [], None
        for i, (p, r) in enumerate(zip(path, radii)):
            d = (path[min(i + 1, len(path) - 1)] - path[max(i - 1, 0)])
            d = d.normalized() if d.length > 1e-9 else Vector((0, 0, 1))
            if ref is None:
                ref = Vector((1, 0, 0)) if abs(d.x) < 0.9 else Vector((0, 1, 0))
            u = (ref - d * ref.dot(d))
            u = u.normalized() if u.length > 1e-6 else d.orthogonal().normalized()
            w, ref = d.cross(u), u               # kerangka diteruskan dari cincin ke cincin: tabung tidak terpuntir
            rings.append([bm.verts.new(p + (u * math.cos(2 * math.pi * k / seg) + w * math.sin(2 * math.pi * k / seg))
                                       * max(r, 1e-4)) for k in range(seg)])
        for a, b in zip(rings, rings[1:]):
            for k in range(seg):
                j = (k + 1) % seg
                bm.faces.new((a[k], a[j], b[j], b[k]))
        if tutup:
            for ring, p, r, sgn in ((rings[0], path[0], radii[0], -1.0), (rings[-1], path[-1], radii[-1], 1.0)):
                d = (path[1] - path[0]) if sgn < 0 else (path[-1] - path[-2])
                d = d.normalized() if d.length > 1e-9 else Vector((0, 0, 1))
                tip = bm.verts.new(p + d * sgn * r * 0.6)   # ujung membulat
                for k in range(seg):
                    j = (k + 1) % seg
                    bm.faces.new((ring[j], ring[k], tip) if sgn < 0 else (ring[k], ring[j], tip))
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        return Bentuk(bm)

    def daun(self, panjang=0.3, lebar=0.1, lengkung=0.15, lipat=0.2, ujung=0.5, segmen=12):
        """Helai daun/kelopak: pangkal di (0,0,0), ujung ke arah +Y, permukaan menghadap +Z.
        lengkung = ujungnya merunduk (pecahan panjang; negatif = melengkung ke atas), lipat = tepi terangkat membentuk V,
        ujung 0..1 = dari bulat ke runcing panjang."""
        n, m = max(4, min(40, int(segmen))), 3
        bm = bmesh.new()
        rows = []
        for i in range(n + 1):
            u = i / n
            w = 0.5 * lebar * math.sin(math.pi * u ** (0.75 + 0.5 * ujung)) ** (0.65 + 0.9 * ujung)
            row = []
            for j in range(-m, m + 1):
                s = j / m
                row.append(bm.verts.new((s * w, panjang * u, lipat * abs(s) * w * 1.2 - lengkung * panjang * u * u)))
            rows.append(row)
        for a, b in zip(rows, rows[1:]):
            for j in range(2 * m):
                try:
                    bm.faces.new((a[j], a[j + 1], b[j + 1], b[j]))
                except ValueError:
                    pass
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-6)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        return Bentuk(bm)

    def gambar(self, lebar=0.1, tinggi=0.1, potong=None, nama="acuan", segmen=16, hadap="depan"):
        """LEMBAR BERGAMBAR: selembar tipis berukuran lebar x tinggi (meter) yang menampilkan gambar milik pengguna
        (desain kemasan, label, logo) APA ADANYA. Berdiri tegak berpusat di (0,0,0), menghadap -Y (depan); kiri
        gambar = -X. potong = bagian gambar yang dipakai, dalam pecahan gambar dengan (0,0) = pojok kiri ATAS:
        (x0, y0, x1, y1) = persegi, atau empat pojok [(x, y) kiri-atas, kanan-atas, kanan-bawah, kiri-bawah] dari
        sebuah bidang yang difoto miring (diluruskan otomatis). Bisa ditekuk (.tekuk) untuk label botol. Daftarkan
        dengan K.bagian seperti bentuk lain; tidak bisa dicerminkan.
        hadap = arah lembarnya menghadap: "depan" (-Y), "belakang" (+Y), "kiri" (-X), "kanan" (+X), "atas" (+Z),
        "bawah" (-Z). Lembarnya DIPUTAR (bukan dicerminkan) sehingga gambar yang difoto dari sisi itu tampil benar."""
        arah = {"depan": None, "belakang": ("Z", 180.0), "kiri": ("Z", -90.0), "kanan": ("Z", 90.0), "atas": ("X", -90.0),
                "bawah": ("X", 90.0)}
        if str(hadap or "depan") not in arah:
            raise RuntimeError("K.gambar: hadap harus \"depan\", \"belakang\", \"kiri\", \"kanan\", \"atas\" atau \"bawah\"")
        n = max(1, min(48, int(segmen)))
        w, h = max(1e-4, float(lebar)), max(1e-4, float(tinggi))
        quad = _pojok(potong)
        bm = bmesh.new()
        lay = bm.loops.layers.uv.new("uv")
        grid, uvs = [], {}
        for j in range(n + 1):
            row = []
            for i in range(n + 1):
                s, t_ = i / n, j / n
                v = bm.verts.new((w * (s - 0.5), 0.0, h * (0.5 - t_)))
                px, py = _proyeksi(quad, s, t_)
                uvs[v] = (px, 1.0 - py)
                row.append(v)
            grid.append(row)
        for j in range(n):
            for i in range(n):
                f = bm.faces.new((grid[j][i], grid[j + 1][i], grid[j + 1][i + 1], grid[j][i + 1]))   # menghadap -Y
                for lp in f.loops:
                    lp[lay].uv = uvs[lp.vert]
        if arah[str(hadap or "depan")]:
            sumbu, derajat = arah[str(hadap or "depan")]
            bmesh.ops.rotate(bm, verts=bm.verts, cent=(0.0, 0.0, 0.0), matrix=Matrix.Rotation(math.radians(derajat), 3, sumbu))
        b = Bentuk(bm)
        b._gambar = str(nama or "acuan")
        return b

    def pakai(self, id, x=0.0, y=0.0, z=0.0, putar=0.0, skala=1.0):
        """Tempatkan ASET LAIN dari pustaka di dalam benda ini (susunan foto produk: kotak produk + bahan-bahannya).
        Titik (0,0,0) aset itu (tengah alasnya) diletakkan di (x, y, z); putar = derajat mengelilingi Z, atau
        (rx, ry, rz) untuk merebahkan/memiringkannya; skala = pengali ukuran (> 0). Aset itu tampil persis seperti
        aslinya (bagian bergeraknya diam). Mengembalikan ukurannya (lebar X, dalam Y, tinggi Z) sebelum diputar."""
        import zlib
        import kode_aman
        if self._anak:
            raise RuntimeError("aset yang dipakai aset lain tidak boleh memakai aset lagi (K.pakai bertingkat)")
        pid = str(id)
        spec = HOOK["benda"](pid) if "benda" in HOOK else None
        if not spec:
            raise RuntimeError(f"aset '{pid}' tidak ada di pustaka (K.pakai)")
        s = float(skala)
        if not 0.01 <= s <= 100.0:
            raise RuntimeError("K.pakai: skala harus antara 0.01 dan 100 (tidak boleh negatif: aset tidak dicerminkan)")
        rot = [float(v) for v in putar][:3] if isinstance(putar, (list, tuple)) else [0.0, 0.0, float(putar)]
        rot = (rot + [0.0, 0.0, 0.0])[:3]
        K2 = Alat(benih=zlib.crc32(pid.encode("utf-8")) % 100000)
        K2._anak, K2._sumber = True, spec
        lama = HOOK.get("warna2")
        try:
            v = int(spec.get("warna_v") or 1)
        except (TypeError, ValueError):
            v = 1
        HOOK["warna2"] = v >= 2          # aset di dalam aset: campuran warnanya mengikuti rancangan aset itu sendiri
        try:
            kode_aman.jalankan(spec.get("kode") or "", K2, K2._seed)
        finally:
            HOOK["warna2"] = lama
        M = (Matrix.Translation((float(x), float(y), float(z))) @ Matrix.Rotation(math.radians(rot[2]), 4, "Z")
             @ Matrix.Rotation(math.radians(rot[1]), 4, "Y") @ Matrix.Rotation(math.radians(rot[0]), 4, "X")
             @ Matrix.Diagonal((s, s, s, 1.0)))
        lo, hi = Vector((1e9, 1e9, 1e9)), Vector((-1e9, -1e9, -1e9))
        kel = len(self._pakai) + 1
        self._pakai.append(dict(id=pid, kel=kel, poros=(float(x), float(y), float(z))))
        for part in K2._parts:
            bm = part["bm"]
            for v in bm.verts:
                for k in range(3):
                    lo[k], hi[k] = min(lo[k], v.co[k]), max(hi[k], v.co[k])
            bmesh.ops.transform(bm, matrix=M, verts=bm.verts)
            self._tamu += len(bm.verts)
            if self._count + self._tamu > MAX_VERTS_SUSUNAN or len(self._parts) >= MAX_PARTS_SUSUNAN:
                raise RuntimeError("susunan terlalu berat: kurangi jumlah aset yang dipakai atau salinannya")
            part["sendi"], part["dari"], part["kel"] = "", pid, kel
            self._parts.append(part)
        if lo.x > hi.x:
            return (0.0, 0.0, 0.0)
        return ((hi.x - lo.x) * s, (hi.y - lo.y) * s, (hi.z - lo.z) * s)

    def gabung(self, *bentuk):
        """Beberapa bentuk dijadikan satu bentuk (tanpa dilebur): warna tiap bentuk tetap."""
        out, tmp = bmesh.new(), bpy.data.meshes.new("_g")
        smooth = True
        if any(getattr(b, "_gambar", None) for b in _flat(bentuk)):
            raise RuntimeError("lembar bergambar (K.gambar) tidak bisa digabung/dilebur: daftarkan sendiri dengan K.bagian")
        for b in _flat(bentuk):
            b._bake(None)
            if b._bm.verts.layers.float_color.get("c") is None:
                lay = b._bm.verts.layers.float_color.new("c")
                for v in b._bm.verts:
                    v[lay] = (0.0, 0.0, 0.0, 0.0)
            b._bm.to_mesh(tmp)
            out.from_mesh(tmp)
            smooth = smooth and b._smooth
        bpy.data.meshes.remove(tmp)
        return Bentuk(out, smooth)

    def lebur(self, *bentuk, rapat=None, halus=5):
        """Beberapa bentuk yang saling menembus DILEBUR menjadi satu badan berkulit mulus (badan hewan dengan leher,
        kepala dan pangkal kakinya; buah berbonggol; akar; adonan). rapat = ukuran butir (meter; bawaan: ukuran/60).
        Warna harus diberikan SETELAH dilebur."""
        g = self.gabung(*bentuk)
        size = max(g.ukuran()) or 0.1
        vox = max(size / 150.0, min(size / 20.0, float(rapat) if rapat else size / 60.0))

        def setup(ob):
            md = ob.modifiers.new("r", "REMESH")
            md.mode, md.voxel_size, md.use_smooth_shade = "VOXEL", vox, True
            sm = ob.modifiers.new("s", "SMOOTH")
            sm.factor, sm.iterations = 0.6, max(0, min(20, int(halus)))

        new = _via_object(g._bm, setup)
        g._bm.free()
        return Bentuk(new)

    # ---------------------------------------------------------------- daftar bagian & sendi
    def bagian(self, bentuk, warna="#888888", bahan="cat", sendi=None, kilap=None, bintik=None, skala_bintik=40.0):
        """Daftarkan bentuk sebagai bagian benda. warna = warna dasar (dipakai titik yang belum diwarnai);
        bahan = sifat permukaan; sendi = id sendi kalau bagian ini bergerak; kilap 0..1 (kosong = bawaan bahan);
        bintik = warna bintik halus yang ditaburkan di permukaan (pori buah, karat, pasir)."""
        for b in _flat([bentuk]):
            if len([q for q in self._parts if not q.get("dari")]) >= MAX_PARTS:
                raise RuntimeError(f"terlalu banyak bagian (batas {MAX_PARTS}): gabungkan dulu dengan K.gabung")
            c = b.salin()                 # bentuk aslinya tetap bisa dipakai lagi (disalin, digeser, didaftarkan ulang)
            c._bake(_rgb(warna))
            bm = c._bm
            self._count += len(bm.verts)
            if self._count > MAX_VERTS:
                raise RuntimeError(f"benda terlalu berat (lebih dari {MAX_VERTS} titik): kurangi halus() atau lebur()")
            self._parts.append(dict(bm=bm, smooth=b._smooth, bahan=str(bahan or "cat"), sendi=str(sendi or ""),
                                    gambar=getattr(b, "_gambar", None),
                                    kilap=None if kilap is None else float(kilap),
                                    bintik=str(bintik) if bintik else None, skala=float(skala_bintik)))

    def sendi(self, id, jenis, poros, sumbu="y", induk=None, derajat=None, hz=None, fase=None, radius=None,
              ikut=None, ujung=None):
        """Nyatakan sendi (bagian yang bergerak sendiri). poros = titik putarnya (x, y, z)."""
        self._joints.append(dict(id=str(id), jenis=str(jenis), poros=[float(v) for v in poros][:3], sumbu=str(sumbu),
                                 induk=str(induk or ""), derajat=derajat, hz=hz, fase=fase, radius=radius,
                                 ikut=str(ikut or ""), ujung=list(ujung) if ujung else []))

    # ---------------------------------------------------------------- warna
    def warna_acuan(self, x, y, r=0.012, nama="acuan", ambil="tengah"):
        """PIPET: warna ASLI di gambar acuan pengguna pada titik (x, y) (pecahan gambar, (0, 0) = pojok kiri atas,
        dibaca dari kisi koordinat), dirata-rata dalam lingkaran berjari-jari r (pecahan sisi terpanjang gambar).
        ambil = "tengah" (warna khasnya), "terang" (sisi yang kena cahaya), "gelap" (sisi bayangan / nada tergelap).
        Mengembalikan "#rrggbb"."""
        if ambil not in ("tengah", "terang", "gelap"):
            raise RuntimeError('K.warna_acuan: ambil harus "tengah", "terang" atau "gelap"')
        gb = HOOK["pipet"](self._sumber, str(nama)) if "pipet" in HOOK else None
        if gb is None:
            raise RuntimeError(f"K.warna_acuan: benda ini tidak punya gambar acuan '{nama}'")
        W, H, px = gb
        x, y, r = min(1.0, max(0.0, float(x))), min(1.0, max(0.0, float(y))), min(0.1, max(0.002, float(r)))
        cx, cy, rr = x * (W - 1), y * (H - 1), max(1.0, r * max(W, H))
        isi = []
        for j in range(max(0, int(cy - rr)), min(H, int(cy + rr) + 1)):
            for i in range(max(0, int(cx - rr)), min(W, int(cx + rr) + 1)):
                if (i - cx) ** 2 + (j - cy) ** 2 <= rr * rr:
                    isi.append(px[j][i])
        if not isi:
            isi = [px[min(H - 1, int(round(cy)))][min(W - 1, int(round(cx)))]]
        isi.sort(key=lambda c: 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2])
        n = len(isi)
        a, b = {"tengah": (0.25, 0.75), "terang": (0.72, 0.95), "gelap": (0.05, 0.28)}[ambil]
        pil = isi[int(a * (n - 1)):max(int(a * (n - 1)) + 1, int(b * (n - 1)) + 1)]
        c = tuple(sum(p[k] for p in pil) / len(pil) for k in range(3))
        hasil = _lin_hex(c)
        self._pipet.append((str(nama), round(x, 3), round(y, 3), ambil, hasil))
        return hasil

    def campur(self, warna_a, warna_b, t=0.5):
        """Warna di antara dua warna (t = 0 -> warna_a, 1 -> warna_b), dicampur seperti yang dilihat mata."""
        return _lin_hex(_campur_lab(_hex_lin(warna_a), _hex_lin(warna_b), min(1.0, max(0.0, float(t)))))

    def atur_warna(self, warna, terang=1.0, jenuh=1.0):
        """Warna yang sama, lebih terang/gelap (terang > 1 / < 1) dan lebih pekat/pudar (jenuh > 1 / < 1)."""
        L, a, b = _ke_lab(_hex_lin(warna))
        k = max(0.0, float(jenuh))
        return _lin_hex(_dari_lab(min(1.0, max(0.0, L * max(0.0, float(terang)))), a * k, b * k))

    # ---------------------------------------------------------------- pembantu
    def acak(self, a=0.0, b=1.0):
        return self._rng.uniform(a, b)

    def pilih(self, daftar):
        return self._rng.choice(list(daftar))

    def derau(self, x=0.0, y=0.0, z=0.0):
        """Derau halus kira-kira -1..1 pada titik (x, y, z): untuk ketidakteraturan yang tampak alami."""
        return noise.noise(Vector((float(x), float(y), float(z)))) * 2.0

    def lingkar(self, n, r=1.0, z=0.0, awal=0.0):
        """n titik rata di lingkaran berjari-jari r: daftar (x, y, z, sudut_derajat)."""
        n = max(1, int(n))
        return [(r * math.cos(math.radians(awal + 360.0 * i / n)), r * math.sin(math.radians(awal + 360.0 * i / n)), z,
                 awal + 360.0 * i / n) for i in range(n)]


def _pojok(potong):
    """`potong` -> empat pojok [(x, y)] kiri-atas, kanan-atas, kanan-bawah, kiri-bawah (pecahan gambar)."""
    try:
        if potong and len(potong) == 4 and all(isinstance(v, (int, float)) for v in potong):
            x0, y0, x1, y1 = [min(1.0, max(0.0, float(v))) for v in potong]
            return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        if potong and len(potong) == 4:
            return [(min(1.0, max(0.0, float(p[0]))), min(1.0, max(0.0, float(p[1])))) for p in potong]
    except (TypeError, ValueError, IndexError):
        pass
    return [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]


def _proyeksi(q, u, v):
    """Titik (u, v) persegi satuan -> titik pada segi empat q (pemetaan perspektif: bidang yang difoto miring
    diluruskan dengan benar, bukan sekadar ditarik)."""
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = q
    dx1, dx2, sx = x1 - x2, x3 - x2, x0 - x1 + x2 - x3
    dy1, dy2, sy = y1 - y2, y3 - y2, y0 - y1 + y2 - y3
    den = dx1 * dy2 - dx2 * dy1
    if abs(den) < 1e-12 or (abs(sx) < 1e-12 and abs(sy) < 1e-12):
        g = h = 0.0
    else:
        g, h = (sx * dy2 - dx2 * sy) / den, (dx1 * sy - sx * dy1) / den
    a, b, c = x1 - x0 + g * x1, x3 - x0 + h * x3, x0
    d, e, f = y1 - y0 + g * y1, y3 - y0 + h * y3, y0
    k = g * u + h * v + 1.0
    k = k if abs(k) > 1e-9 else 1e-9
    return (a * u + b * v + c) / k, (d * u + e * v + f) / k


def _flat(items):
    out = []
    for x in items:
        if isinstance(x, Bentuk):
            out.append(x)
        elif isinstance(x, (list, tuple)):
            out += _flat(x)
    return out
