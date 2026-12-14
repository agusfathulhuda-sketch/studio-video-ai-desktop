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
HOOK = {}      # diisi build.py: alb (warna hex -> linear), bm_lathe, bm_loft, bm_extrude, coll (koleksi adegan)


def pasang(**hooks):
    HOOK.update(hooks)


def _rgb(warna):
    c = HOOK["alb"](warna)
    return (c[0], c[1], c[2])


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
        return b

    def cermin(self, sumbu="x"):
        """Salinan yang dicerminkan terhadap bidang tegak lurus sumbu (kaki kiri dari kaki kanan)."""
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

    def gradasi(self, warna_awal, warna_akhir, sumbu="z", dari=0.0, sampai=1.0, lengkung=1.0):
        """Warna berangsur dari `warna_awal` (ujung bawah sumbu) ke `warna_akhir` (ujung atas); `dari`/`sampai` =
        rentang 0..1 tempat peralihannya; lengkung > 1 = warna awal lebih luas."""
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
                    v[lay] = (ca[0] + (cb[0] - ca[0]) * f, ca[1] + (cb[1] - ca[1]) * f, ca[2] + (cb[2] - ca[2]) * f, 1.0)
                    continue
                if kind == "noda":
                    _k, _n, col, kuat, sk, seed, sharp = op
                    n = noise.noise(p * sk + Vector((seed * 5.3 + 2.1, seed * 3.7 + 6.4, seed * 9.1 + 0.8)))
                    f = min(1.0, max(0.0, 0.5 + n * 1.4)) ** max(sharp, 0.05) * kuat
                else:                                # sisi
                    _k, _n, col, d, kuat, sharp = op
                    q = p - mid
                    f = (max(0.0, q.normalized().dot(d)) if q.length > 1e-6 else 0.0) ** max(sharp, 0.05) * kuat
                f = min(1.0, max(0.0, f))
                v[lay] = (r + (col[0] - r) * f, g + (col[1] - g) * f, b + (col[2] - b) * f,
                          1.0 if base is not None or a >= 0.999 else max(a, f))
        self._ops = []
        if base is not None:                          # titik yang belum diwarnai memakai warna bagian
            for v in bm.verts:
                c = v[lay]
                a = c[3]
                if a < 0.999:
                    v[lay] = (base[0] * (1 - a) + c[0] * a, base[1] * (1 - a) + c[1] * a, base[2] * (1 - a) + c[2] * a, 1.0)


class Alat:
    """Kotak alat `K` yang dipanggil kode perancang benda."""

    def __init__(self, benih=0):
        self._parts, self._joints, self._seed, self._count = [], [], float(benih), 0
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

    def gabung(self, *bentuk):
        """Beberapa bentuk dijadikan satu bentuk (tanpa dilebur): warna tiap bentuk tetap."""
        out, tmp = bmesh.new(), bpy.data.meshes.new("_g")
        smooth = True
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
            if len(self._parts) >= MAX_PARTS:
                raise RuntimeError(f"terlalu banyak bagian (batas {MAX_PARTS}): gabungkan dulu dengan K.gabung")
            c = b.salin()                 # bentuk aslinya tetap bisa dipakai lagi (disalin, digeser, didaftarkan ulang)
            c._bake(_rgb(warna))
            bm = c._bm
            self._count += len(bm.verts)
            if self._count > MAX_VERTS:
                raise RuntimeError(f"benda terlalu berat (lebih dari {MAX_VERTS} titik): kurangi halus() atau lebur()")
            self._parts.append(dict(bm=bm, smooth=b._smooth, bahan=str(bahan or "cat"), sendi=str(sendi or ""),
                                    kilap=None if kilap is None else float(kilap),
                                    bintik=str(bintik) if bintik else None, skala=float(skala_bintik)))

    def sendi(self, id, jenis, poros, sumbu="y", induk=None, derajat=None, hz=None, fase=None, radius=None,
              ikut=None, ujung=None):
        """Nyatakan sendi (bagian yang bergerak sendiri). poros = titik putarnya (x, y, z)."""
        self._joints.append(dict(id=str(id), jenis=str(jenis), poros=[float(v) for v in poros][:3], sumbu=str(sumbu),
                                 induk=str(induk or ""), derajat=derajat, hz=hz, fase=fase, radius=radius,
                                 ikut=str(ikut or ""), ujung=list(ujung) if ujung else []))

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


def _flat(items):
    out = []
    for x in items:
        if isinstance(x, Bentuk):
            out.append(x)
        elif isinstance(x, (list, tuple)):
            out += _flat(x)
    return out
