"""Pembangun tokoh manusia realistis dari desain tokoh (JSON) — dijalankan DI DALAM Blender, dipakai build.py.

  desain tokoh (usia, badan, kulit, rambut, baju, bawahan, ...)  ->  badan MakeHuman + pakaian + kerangka + ekspresi

Pakaian TIDAK dibatasi daftar aset: baju/celana/rok/sarung dibentuk dari "helper" badan (tights & rok) sehingga
selalu pas di badan apa pun (anak, gemuk, kurus) dan warnanya bebas. Lihat human.py untuk pembaca datanya.
"""
import json
import math

import bpy
import numpy as np
from mathutils import Euler, Matrix, Quaternion, Vector
from mathutils.kdtree import KDTree

import human as H

FINISH = None     # diisi build.py: fungsi (material, node_tree, soket_shader) -> pasang kabut + keluaran
_MATS = {}
D2R = math.radians


def _finish(m, nt, shader):
    if FINISH is not None:
        FINISH(m, nt, shader)
    else:
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        nt.links.new(shader, out.inputs["Surface"])
    return m


def _lin(hex_):
    h = str(hex_ or "").lstrip("#")
    try:
        c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    except ValueError:
        c = [0.5, 0.5, 0.5]
    return [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]


def _alb(hex_, cap=0.8):
    """Warna linear dengan kecerahan dibatasi: benda nyata paling putih pun memantulkan < 85% cahaya."""
    c = _lin(hex_)
    m = max(c)
    return [x * cap / m for x in c] if m > cap else c


def _shade(hex_, k):
    h = str(hex_ or "").lstrip("#")
    try:
        c = [int(h[i:i + 2], 16) for i in (0, 2, 4)]
    except ValueError:
        return "#888888"
    c = [v * k if k <= 1 else v + (255 - v) * (k - 1) for v in c]
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(v))) for v in c)


# ------------------------------------------------------------------ desain -> parameter badan
PRIA = ("pria", "laki", "male", "cowok", "l")
WANITA = ("wanita", "perempuan", "female", "cewek", "p")
KATA_WANITA = ("ibu", "bu ", "nenek", "wanita", "perempuan", "gadis", "putri", "ratu", "nyonya", "nona", "istri",
               "perawat", "permaisuri", "janda", "bidan", "mbok", "mbak", "siti", "dewi")


def sex(spec):
    k = str(spec.get("kelamin") or "").strip().lower()
    if k in PRIA or k.startswith(("pria", "laki")):
        return "pria"
    if k in WANITA or k.startswith(("wanita", "perempuan")):
        return "wanita"
    face = spec.get("wajah") or {}
    if face.get("kumis") or face.get("jenggot"):
        return "pria"
    if (spec.get("penutup_kepala") or {}).get("model") in ("hijab",):
        return "wanita"
    if (spec.get("penutup_kepala") or {}).get("model") in ("peci", "blangkon"):
        return "pria"
    if (spec.get("rambut") or {}).get("model") in ("sanggul", "kuncir", "panjang"):
        return "wanita"
    if (spec.get("bawahan") or {}).get("model") in ("rok", "rok_panjang"):
        return "wanita"
    text = f" {spec.get('nama', '')} {spec.get('deskripsi', '')} ".lower()
    return "wanita" if any(w in text for w in KATA_WANITA) else "pria"


def race(spec):
    r = str(spec.get("ras") or "").strip().lower()
    for key, names in (("asian", ("asia", "asian", "melayu", "jawa", "indonesia", "tionghoa", "jepang")),
                       ("caucasian", ("eropa", "kaukasia", "caucasian", "barat", "arab", "india", "timur_tengah")),
                       ("african", ("afrika", "african", "papua", "melanesia"))):
        if r in names or any(r.startswith(n) for n in names if r):
            return key
    h = str(spec.get("kulit") or "#c99a72").lstrip("#")
    try:
        avg = sum(int(h[i:i + 2], 16) for i in (0, 2, 4)) / 3
    except ValueError:
        avg = 170
    return "caucasian" if avg > 200 else ("african" if avg < 105 else "asian")


USIA = {"anak": 0.21, "remaja": 0.37, "dewasa": 0.56, "lansia": 0.92}
BERAT = {"kurus": (0.28, 0.42), "sedang": (0.5, 0.55), "gemuk": (0.92, 0.42)}


def macro_of(spec):
    g = sex(spec)
    age = USIA.get(spec.get("usia"), USIA["dewasa"])
    try:
        yrs = float(spec.get("umur"))
        age = (yrs / 10 * 0.1875 if yrs < 10 else 0.1875 + (yrs - 10) / 15 * 0.3125 if yrs < 25
               else 0.5 + min(1.0, (yrs - 25) / 65) * 0.5)
    except (TypeError, ValueError):
        pass
    wt, mus = BERAT.get(spec.get("badan"), BERAT["sedang"])
    rc = race(spec)
    return dict(gender=1.0 if g == "pria" else 0.0, age=age, muscle=mus, weight=wt, height=0.5, proportions=0.5,
                cupsize=0.45, firmness=0.6, race={k: (1.0 if k == rc else 0.0) for k in ("asian", "caucasian", "african")})


# ------------------------------------------------------------------ bahan (PBR)
def _new(name):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    return m, nt


def _bsdf(nt, rough=0.6, spec=0.5, sheen=0.0):
    b = nt.nodes.new("ShaderNodeBsdfPrincipled")
    b.inputs["Roughness"].default_value = rough
    if "Specular IOR Level" in b.inputs:
        b.inputs["Specular IOR Level"].default_value = spec
    if sheen and "Sheen Weight" in b.inputs:
        b.inputs["Sheen Weight"].default_value = sheen
    return b


_AVG = None


def avg_color(path, alpha_only=False, dark=0.0):
    """Warna rata-rata tekstur (linear) — untuk menyesuaikan warna kulit/rambut dengan desain. Disimpan di cache."""
    global _AVG
    cp = H.CACHE / "warna.json"
    if _AVG is None:
        try:
            _AVG = json.loads(cp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _AVG = {}
    key = str(path.relative_to(H.ROOT)).replace("\\", "/") + ("|a" if alpha_only else "") + (f"|d{dark}" if dark else "")
    if key not in _AVG:
        img = H.image(path)
        n = img.size[0] * img.size[1]
        px = np.empty(n * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        px = px.reshape(-1, 4)[::7]
        if alpha_only:
            px = px[px[:, 3] > 0.6]
        if dark:
            px = px[(0.2126 * px[:, 0] + 0.7152 * px[:, 1] + 0.0722 * px[:, 2]) < dark]
        c = px[:, :3].mean(0) if len(px) else np.array([0.3, 0.3, 0.3])
        _AVG[key] = [float(x) for x in c]
        try:
            H.CACHE.mkdir(parents=True, exist_ok=True)
            cp.write_text(json.dumps(_AVG), encoding="utf-8")
        except OSError:
            pass
    return _AVG[key]


def _tex(nt, path, non_color=False):
    t = nt.nodes.new("ShaderNodeTexImage")
    t.image = H.image(path, non_color)
    return t


def _mul(nt, sock, color):
    m = nt.nodes.new("ShaderNodeMix")
    m.data_type, m.blend_type = "RGBA", "MULTIPLY"
    m.inputs[0].default_value = 1.0
    nt.links.new(sock, m.inputs[6])
    m.inputs[7].default_value = (*color, 1.0)
    return m.outputs[2]


def _clip(nt, alpha_sock, thr=0.3):
    gt = nt.nodes.new("ShaderNodeMath")
    gt.operation = "GREATER_THAN"
    gt.inputs[1].default_value = thr
    nt.links.new(alpha_sock, gt.inputs[0])
    return gt.outputs[0]


def skin_mat(spec):
    g, rc = sex(spec), race(spec)
    age = "old" if spec.get("usia") == "lansia" else "young"
    folder = H.ASET / "skins" / f"{age}_{rc}_{'male' if g == 'pria' else 'female'}"
    mm = sorted(folder.glob("*.mhmat"))
    info = H.mhmat(mm[0]) if mm else {}
    skin = spec.get("kulit") or "#c99a72"
    key = ("kulit", str(info.get("diffuse")), skin)
    if key in _MATS:
        return _MATS[key]
    m, nt = _new(f"kulit {skin}")
    b = _bsdf(nt, rough=0.52, spec=0.35)
    if info.get("diffuse") and info["diffuse"].exists():
        t = _tex(nt, info["diffuse"])
        avg = avg_color(info["diffuse"])
        want = _alb(skin, 0.56)
        k = [max(0.25, min(1.5, w / max(a, 1e-3))) for w, a in zip(want, avg)]
        nt.links.new(_mul(nt, t.outputs["Color"], k), b.inputs["Base Color"])
    else:
        b.inputs["Base Color"].default_value = (*_alb(skin, 0.56), 1.0)
    _MATS[key] = _finish(m, nt, b.outputs[0])
    return _MATS[key]


def recolor_mat(name, diffuse, hex_, alpha=False, rough=0.55, normal=None, keep=0.0, gain=1.0, keep_light=0.0):
    """Tekstur aset diwarnai ulang: kecerahan tekstur dipertahankan (helai rambut, lipatan), warnanya dari desain."""
    key = ("recolor", str(diffuse), hex_, alpha, round(keep, 2), keep_light)
    if key in _MATS:
        return _MATS[key]
    m, nt = _new(name)
    b = _bsdf(nt, rough=rough, spec=0.3)
    t = _tex(nt, diffuse)
    avg = avg_color(diffuse, alpha_only=alpha, dark=keep_light)
    lum = max(0.02, 0.2126 * avg[0] + 0.7152 * avg[1] + 0.0722 * avg[2])
    bw = nt.nodes.new("ShaderNodeRGBToBW")
    nt.links.new(t.outputs["Color"], bw.inputs[0])
    sc = nt.nodes.new("ShaderNodeMath")
    sc.operation = "MULTIPLY"
    sc.inputs[1].default_value = gain / lum
    nt.links.new(bw.outputs[0], sc.inputs[0])
    cl = nt.nodes.new("ShaderNodeClamp")
    cl.inputs["Max"].default_value = 2.2
    nt.links.new(sc.outputs[0], cl.inputs[0])
    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type, mix.blend_type = "RGBA", "MULTIPLY"
    mix.inputs[0].default_value = 1.0
    mix.inputs[6].default_value = (*_alb(hex_), 1.0)
    nt.links.new(cl.outputs[0], mix.inputs[7])
    col = mix.outputs[2]
    if keep_light > 0:      # bagian terang tekstur (kaus kaki putih pada aset sepatu) tidak ikut diwarnai
        kl = nt.nodes.new("ShaderNodeMapRange")
        kl.clamp = True
        kl.inputs["From Min"].default_value = keep_light
        kl.inputs["From Max"].default_value = keep_light + 0.12
        nt.links.new(bw.outputs[0], kl.inputs["Value"])
        km = nt.nodes.new("ShaderNodeMix")
        km.data_type = "RGBA"
        nt.links.new(kl.outputs["Result"], km.inputs[0])
        nt.links.new(col, km.inputs[6])
        nt.links.new(t.outputs["Color"], km.inputs[7])
        col = km.outputs[2]
    if keep > 0:
        k = nt.nodes.new("ShaderNodeMix")
        k.data_type = "RGBA"
        k.inputs[0].default_value = keep
        nt.links.new(col, k.inputs[6])
        nt.links.new(t.outputs["Color"], k.inputs[7])
        col = k.outputs[2]
    nt.links.new(col, b.inputs["Base Color"])
    if normal is not None and normal.exists():
        tn = _tex(nt, normal, non_color=True)
        nm = nt.nodes.new("ShaderNodeNormalMap")
        nt.links.new(tn.outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs[0], b.inputs["Normal"])
    if alpha:
        nt.links.new(_clip(nt, t.outputs["Alpha"]), b.inputs["Alpha"])
        m.use_backface_culling = False
    _MATS[key] = _finish(m, nt, b.outputs[0])
    return _MATS[key]


def tex_mat(name, diffuse, alpha=False, rough=0.5, normal=None, spec=0.5, gain=1.0):
    key = ("tex", str(diffuse), alpha, gain)
    if key in _MATS:
        return _MATS[key]
    m, nt = _new(name)
    b = _bsdf(nt, rough=rough, spec=spec)
    t = _tex(nt, diffuse)
    nt.links.new(t.outputs["Color"] if gain == 1.0 else _mul(nt, t.outputs["Color"], (gain, gain, gain)),
                 b.inputs["Base Color"])
    if normal is not None and normal.exists():
        tn = _tex(nt, normal, non_color=True)
        nm = nt.nodes.new("ShaderNodeNormalMap")
        nt.links.new(tn.outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs[0], b.inputs["Normal"])
    if alpha:
        nt.links.new(_clip(nt, t.outputs["Alpha"]), b.inputs["Alpha"])
        m.use_backface_culling = False
    _MATS[key] = _finish(m, nt, b.outputs[0])
    return _MATS[key]


def cloth_mat(hex_, motif=None, hex2=None, bands=(), kind="kain"):
    """Kain: warna + motif (garis/kotak/bintik/batik) + tenunan halus + kerutan; `bands` = [(z0, z1, warna)] pita
    mendatar di koordinat diam tokoh (sabuk, lis bawah, manset). kind: kain | kulit (sepatu/sabuk) | rambut."""
    if motif in (None, "polos"):
        motif = hex2 = None
    key = ("kain", hex_, motif, hex2, tuple((round(a, 3), round(b, 3), c) for a, b, c in bands), kind)
    if key in _MATS:
        return _MATS[key]
    m, nt = _new(f"{kind} {hex_}")
    N, Lk = nt.nodes, nt.links.new
    rest = N.new("ShaderNodeAttribute")
    rest.attribute_name = "diam"
    sep = N.new("ShaderNodeSeparateXYZ")
    Lk(rest.outputs["Vector"], sep.inputs[0])

    def band(sock, freq):
        a = N.new("ShaderNodeMath")
        a.operation = "MULTIPLY"
        a.inputs[1].default_value = freq
        Lk(sock, a.inputs[0])
        f = N.new("ShaderNodeMath")
        f.operation = "FRACT"
        Lk(a.outputs[0], f.inputs[0])
        g = N.new("ShaderNodeMath")
        g.operation = "GREATER_THAN"
        g.inputs[1].default_value = 0.5
        Lk(f.outputs[0], g.inputs[0])
        return g.outputs[0]

    def rgb(h):
        n = N.new("ShaderNodeRGB")
        n.outputs[0].default_value = (*_alb(h), 1.0)
        return n.outputs[0]

    col = rgb(hex_)
    if motif:
        if motif == "garis":
            fac = band(sep.outputs["X"], 22.0)
        elif motif == "kotak":
            a, b_ = band(sep.outputs["Z"], 16.0), band(sep.outputs["X"], 16.0)
            d = N.new("ShaderNodeMath")
            d.operation = "SUBTRACT"
            Lk(a, d.inputs[0])
            Lk(b_, d.inputs[1])
            ab = N.new("ShaderNodeMath")
            ab.operation = "ABSOLUTE"
            Lk(d.outputs[0], ab.inputs[0])
            fac = ab.outputs[0]
        else:
            vor = N.new("ShaderNodeTexVoronoi")
            vor.inputs["Scale"].default_value = 42.0 if motif == "bintik" else 26.0
            Lk(rest.outputs["Vector"], vor.inputs["Vector"])
            if motif == "bintik":
                lt = N.new("ShaderNodeMath")
                lt.operation = "LESS_THAN"
                lt.inputs[1].default_value = 0.28
                Lk(vor.outputs["Distance"], lt.inputs[0])
                fac = lt.outputs[0]
            else:
                fac = band(vor.outputs["Distance"], 3.4)
        mx = N.new("ShaderNodeMix")
        mx.data_type = "RGBA"
        Lk(fac, mx.inputs[0])
        Lk(col, mx.inputs[6])
        mx.inputs[7].default_value = (*_alb(hex2 or _shade(hex_, 0.7)), 1.0)
        col = mx.outputs[2]
    for z0, z1, bc in bands:
        a = N.new("ShaderNodeMath")
        a.operation = "GREATER_THAN"
        a.inputs[1].default_value = z0
        Lk(sep.outputs["Z"], a.inputs[0])
        b_ = N.new("ShaderNodeMath")
        b_.operation = "LESS_THAN"
        b_.inputs[1].default_value = z1
        Lk(sep.outputs["Z"], b_.inputs[0])
        ab = N.new("ShaderNodeMath")
        ab.operation = "MULTIPLY"
        Lk(a.outputs[0], ab.inputs[0])
        Lk(b_.outputs[0], ab.inputs[1])
        mx = N.new("ShaderNodeMix")
        mx.data_type = "RGBA"
        Lk(ab.outputs[0], mx.inputs[0])
        Lk(col, mx.inputs[6])
        mx.inputs[7].default_value = (*_alb(bc), 1.0)
        col = mx.outputs[2]
    # variasi warna halus (kain tidak pernah rata sempurna) + tenunan + kerutan
    big = N.new("ShaderNodeTexNoise")
    big.inputs["Scale"].default_value = 9.0
    big.inputs["Detail"].default_value = 3.0
    Lk(rest.outputs["Vector"], big.inputs["Vector"])
    var = N.new("ShaderNodeMapRange")
    var.inputs["To Min"].default_value = 0.82
    var.inputs["To Max"].default_value = 1.1
    Lk(big.outputs["Fac"], var.inputs["Value"])
    vm = N.new("ShaderNodeMix")
    vm.data_type, vm.blend_type = "RGBA", "MULTIPLY"
    vm.inputs[0].default_value = 1.0
    Lk(col, vm.inputs[6])
    Lk(var.outputs["Result"], vm.inputs[7])
    col = vm.outputs[2]
    b = _bsdf(nt, rough=0.42 if kind == "kulit" else 0.86, spec=0.45 if kind == "kulit" else 0.25,
              sheen=0.0 if kind == "kulit" else 0.35)
    Lk(col, b.inputs["Base Color"])
    if kind == "rambut":
        wave = N.new("ShaderNodeTexWave")
        wave.inputs["Scale"].default_value = 90.0
        wave.inputs["Distortion"].default_value = 3.0
        Lk(rest.outputs["Vector"], wave.inputs["Vector"])
        hgt, strength, dist = wave.outputs["Fac"], 0.6, 0.004
        b.inputs["Roughness"].default_value = 0.5
    else:
        weave = N.new("ShaderNodeTexNoise")
        weave.inputs["Scale"].default_value = 60.0 if kind == "kulit" else 900.0
        weave.inputs["Detail"].default_value = 2.0
        Lk(rest.outputs["Vector"], weave.inputs["Vector"])
        add = N.new("ShaderNodeMath")
        add.operation = "MULTIPLY_ADD"
        add.inputs[1].default_value = 0.0 if kind == "kulit" else 3.0
        Lk(big.outputs["Fac"], add.inputs[0])
        Lk(weave.outputs["Fac"], add.inputs[2])
        hgt, strength, dist = add.outputs[0], 0.22, 0.002
    bump = N.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = strength
    bump.inputs["Distance"].default_value = dist
    Lk(hgt, bump.inputs["Height"])
    if kind == "kain":        # lipatan/kerutan kain: derau besar yang ditarik mendatar
        mp = N.new("ShaderNodeMapping")
        mp.inputs["Scale"].default_value = (1.0, 1.0, 2.6)
        Lk(rest.outputs["Vector"], mp.inputs["Vector"])
        wr = N.new("ShaderNodeTexNoise")
        wr.inputs["Scale"].default_value = 9.0
        wr.inputs["Detail"].default_value = 1.5
        wr.inputs["Distortion"].default_value = 1.2
        Lk(mp.outputs["Vector"], wr.inputs["Vector"])
        b1 = N.new("ShaderNodeBump")
        b1.inputs["Strength"].default_value = 0.32
        b1.inputs["Distance"].default_value = 0.01
        Lk(wr.outputs["Fac"], b1.inputs["Height"])
        Lk(b1.outputs["Normal"], bump.inputs["Normal"])
    Lk(bump.outputs["Normal"], b.inputs["Normal"])
    _MATS[key] = _finish(m, nt, b.outputs[0])
    return _MATS[key]


# ------------------------------------------------------------------ pakaian dari helper badan
_SEG = {}


def _cols(*prefixes, side=None):
    rd = H.rig_def()
    out = []
    for bn, i in rd["index"].items():
        if bn.startswith(prefixes) and (side is None or bn.endswith("." + side)):
            out.append(i)
    return out


def _nearest_tights():
    """Untuk tiap titik badan: titik 'tights' terdekat (bentuk dasar) — dipakai untuk menyembunyikan kulit di bawah
    pakaian supaya tidak pernah menembus kain."""
    if "near" not in _SEG:
        def build(_p):
            g, v = H.groups(), H.base()["v"]
            ti = g["helper-tights"]
            kd = KDTree(len(ti))
            for k, i in enumerate(ti):
                kd.insert(Vector(v[i]), k)
            kd.balance()
            near = np.zeros(len(v), dtype=np.int32) - 1
            for i in g["body"]:
                _co, k, dist = kd.find(Vector(v[i]))
                if dist < 0.035:
                    near[i] = ti[k]
            return near
        _SEG["near"] = H._cached(H.BASE / "3dobjs" / "base.obj", build, "tights")
    return _SEG["near"]


class Shape:
    """Ukuran & penanda badan tokoh yang sudah dibentuk (posisi sendi, tinggi pinggang, parameter lengan/kaki)."""

    def __init__(self, v, W):
        g = H.groups()
        self.v, self.W = v, W
        J = lambda n: v[g[n]].mean(0)   # noqa: E731
        self.J = J
        self.neck, self.headj = J("joint-neck"), J("joint-head")
        self.pelvis = J("joint-pelvis")
        self.sh = {"L": J("joint-l-shoulder"), "R": J("joint-r-shoulder")}
        self.el = {"L": J("joint-l-elbow"), "R": J("joint-r-elbow")}
        self.wr = {"L": J("joint-l-hand"), "R": J("joint-r-hand")}
        self.hip = {"L": J("joint-l-upper-leg"), "R": J("joint-r-upper-leg")}
        self.kn = {"L": J("joint-l-knee"), "R": J("joint-r-knee")}
        self.an = {"L": J("joint-l-ankle"), "R": J("joint-r-ankle")}
        body = v[g["body"]]
        self.floor = float(body[:, 2].min())
        self.top = float(body[:, 2].max())
        self.height = self.top - self.floor
        ti = g["helper-tights"]
        mid = ti[np.abs(v[ti, 0]) < 0.012]
        self.crotch = float(v[mid, 2].min())
        hipz = float((self.hip["L"][2] + self.hip["R"][2]) / 2)
        self.waist = hipz + 0.2 * (float(self.neck[2]) - hipz)
        self.k = self.height / 1.63    # pengali ukuran relatif terhadap orang dewasa rata-rata
        # parameter lengan (0 bahu .. 1 siku .. 2 pergelangan) & kaki (0 pinggul .. 1 lutut .. 2 mata kaki)
        self.wa, self.wl, self.ta, self.tl = (np.zeros(len(v), np.float32) for _ in range(4))
        self.axis = np.zeros((len(v), 3), np.float32)
        # arah (menjauhi badan) & panjang ruas lengan/kaki di tiap titik: untuk garis potong lengan baju / kaki celana
        self.adir, self.ldir = np.zeros((len(v), 3), np.float32), np.zeros((len(v), 3), np.float32)
        self.alen, self.llen = np.ones(len(v), np.float32), np.ones(len(v), np.float32)
        for s in ("L", "R"):
            wa = W[:, _cols("upperarm", "lowerarm", "wrist", "metacarpal", "finger", side=s)].sum(1)
            wl = W[:, _cols("upperleg", "lowerleg", "foot", side=s)].sum(1)
            for wgt, a, b, c, tw, tt in ((wa, self.sh[s], self.el[s], self.wr[s], self.wa, self.ta),
                                         (wl, self.hip[s], self.kn[s], self.an[s], self.wl, self.tl)):
                m = wgt > tw
                u1 = ((v - a) @ (b - a)) / max(float((b - a) @ (b - a)), 1e-9)
                u2 = ((v - b) @ (c - b)) / max(float((c - b) @ (c - b)), 1e-9)
                t = np.where(u2 > 0, 1 + u2, u1)
                ax = np.where((u2 > 0)[:, None], b + (c - b) * np.clip(u2, 0, 1.3)[:, None],
                              a + (b - a) * np.clip(u1, -0.3, 1)[:, None])
                tt[m] = t[m]
                tw[m] = wgt[m]
                l1, l2 = float(np.linalg.norm(b - a)), float(np.linalg.norm(c - b))
                dirs = np.where((u2 > 0)[:, None], (c - b) / max(l2, 1e-6), (b - a) / max(l1, 1e-6))
                lens = np.where(u2 > 0, l2, l1)
                if wgt is wa:
                    self.adir[m], self.alen[m] = dirs[m], lens[m]
                else:
                    self.ldir[m], self.llen[m] = dirs[m], lens[m]
                if wgt is wa:
                    self.axis[m & (wa > 0.5)] = ax[m & (wa > 0.5)]
                else:
                    self.axis[m & (wl > 0.5)] = ax[m & (wl > 0.5)]


def surface_y(sh, x, z, front=True, r=0.03):
    """Y permukaan badan (helper tights) di sekitar (x, z): sisi depan (y terkecil) atau belakang. -> (y, indeks titik)"""
    ti = H.groups()["helper-tights"]
    p = sh.v[ti]
    d = np.abs(p[:, 0] - x) + np.abs(p[:, 2] - z)
    side = p[:, 1] < float(sh.neck[1]) if front else p[:, 1] >= float(sh.neck[1])
    d = np.where(side & (sh.wa[ti] < 0.5), d, d + 10.0)
    j = int(np.argmin(d))
    near = np.nonzero(d < d[j] + r)[0]
    k = near[np.argmin(p[near, 1])] if front else near[np.argmax(p[near, 1])]
    return float(p[k, 1]), int(ti[k])


def ribbon(name, rows, mat, sh, off=0.012, front=True):
    """Pita mengikuti permukaan badan: rows = [(x_tengah, z, setengah_lebar), ...] dari atas ke bawah."""
    vs, Ws, fs = [], [], []
    sg = -1.0 if front else 1.0
    for x, z, hw in rows:
        y, j = surface_y(sh, x, z, front)
        for sx in (-1, 1):
            vs.append((x + sx * hw, y + sg * off, z))
            Ws.append(sh.W[j])
    for i in range(len(rows) - 1):
        a = 2 * i
        fs.append((a, a + 1, a + 3, a + 2) if front else (a + 1, a, a + 2, a + 3))
    return H.Part(name, np.asarray(vs, np.float32), fs, np.zeros((len(fs) * 4, 2), np.float32), mat,
                  np.asarray(Ws, np.float32), smooth=False)


def _normals(v, faces):
    n = np.zeros_like(v)
    for f in faces:
        a, b, c = v[f[0]], v[f[1]], v[f[2]]
        fn = np.cross(b - a, c - a)
        for i in f:
            n[i] += fn
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    return n / np.maximum(ln, 1e-9)


def _rim(v, faces, n, depth):
    """Tepi kain: tiap tepi terbuka diberi lipatan ke dalam (kain tampak tebal, celah ke kulit tertutup)."""
    cnt = {}
    for f in faces:
        for i in range(len(f)):
            e = (f[i], f[(i + 1) % len(f)])
            cnt[e] = cnt.get(e, 0) + 1
    border = [e for e in cnt if (e[1], e[0]) not in cnt]
    if not border:
        return v, faces, np.arange(len(v))
    bidx = sorted({i for e in border for i in e})
    new = {i: len(v) + k for k, i in enumerate(bidx)}
    v2 = np.concatenate([v, v[bidx] - n[bidx] * depth])
    f2 = list(faces) + [(b, a, new[a], new[b]) for a, b in border]
    src = np.concatenate([np.arange(len(v)), np.asarray(bidx)])
    return v2, f2, src


def _relax(p, faces, mask, iters=4, lam=0.6):
    """Ratakan permukaan kain (rata-rata tetangga): lekuk anatomi badan tidak tercetak di kain."""
    edges = set()
    for f in faces:
        for i in range(len(f)):
            a, b = f[i], f[(i + 1) % len(f)]
            edges.add((a, b) if a < b else (b, a))
    e = np.asarray(sorted(edges), dtype=np.int64)
    cnt = np.zeros(len(p), np.float32)
    np.add.at(cnt, e[:, 0], 1)
    np.add.at(cnt, e[:, 1], 1)
    for _ in range(iters):
        acc = np.zeros_like(p)
        np.add.at(acc, e[:, 0], p[e[:, 1]])
        np.add.at(acc, e[:, 1], p[e[:, 0]])
        avg = acc / np.maximum(cnt, 1)[:, None]
        p[mask] += (avg[mask] - p[mask]) * lam
    return p


def garment(sh, mat, ok, cuts=(), inflate=0.008, loose=None, group="helper-tights", rim=0.012, name="pakaian",
            relax=None, over=None, spine_axis=False):
    """Satu potong pakaian dari sisi-sisi helper badan.

    ok    : bool per titik badan dasar — titik yang boleh dipakai (mis. bukan lengan untuk celana).
    cuts  : [(d, g), ...] garis potong rapi: d (per titik) >= 0 berarti di dalam pakaian, g (per titik, vektor satuan)
            arah bertambahnya d. Sisi yang melintasi garis potong tetap dipakai dan titik luarnya DIGESER ke garis itu,
            sehingga tepi kain lurus (bukan bergerigi mengikuti sisi mesh).
    loose : loose(t_lengan, t_kaki, z, di_lengan, di_kaki) -> pengali jarak dari sumbu lengan/kaki/badan (kain longgar).
    Mengembalikan (Part, titik_helper_yang_dipakai, titik_dalam) atau None kalau kosong.
    """
    b = H.base()
    v, W = sh.v, sh.W
    nv = len(v)
    if over is not None:      # aksesori di atas pakaian lain: pakai permukaan pakaian itu yang sudah jadi
        ok = ok & np.isfinite(over[:, 0])
    dmin = np.full(nv, 1e9, np.float32)
    for d, _g in cuts:
        dmin = np.minimum(dmin, d)
    inside = ok & (dmin >= 0)
    usable = ok & (dmin > -0.07)
    fid = [i for i, gname in enumerate(b["grp"]) if gname == group and all(usable[j] for j in b["faces"][i])
           and any(inside[j] for j in b["faces"][i])]
    if not fid:
        return None
    used = np.unique(np.concatenate([np.asarray(b["faces"][i]) for i in fid]))
    remap = -np.ones(nv, dtype=np.int64)
    remap[used] = np.arange(len(used))
    faces = [tuple(int(remap[j]) for j in b["faces"][i]) for i in fid]
    p = (over[used] if over is not None else v[used]).astype(np.float32).copy()
    edge = np.zeros(len(used), bool)
    for d, g in cuts:                      # geser titik luar ke garis potong
        du = d[used]
        out = du < 0
        if out.any():
            p[out] -= g[used][out] * du[out][:, None]
            edge |= out
    n = _normals(p, faces)
    if loose is not None and over is None:
        ta, tl, wa, wl = sh.ta[used], sh.tl[used], sh.wa[used], sh.wl[used]
        limb = ((wa > 0.5) | (wl > 0.5)) & (not spine_axis)
        ax = sh.axis[used].copy()
        u = np.clip((p[:, 2] - sh.pelvis[2]) / max(float(sh.neck[2] - sh.pelvis[2]), 1e-6), 0, 1)
        spine = sh.pelvis[None, :] + (sh.neck - sh.pelvis)[None, :] * u[:, None]
        spine[:, 2] = p[:, 2]
        ax[~limb] = spine[~limb]
        kf = np.asarray([loose(float(a), float(l), float(z), bool(ia), bool(il))
                         for a, l, z, ia, il in zip(ta, tl, p[:, 2], wa > 0.5, wl > 0.5)], dtype=np.float32)
        p = ax + (p - ax) * kf[:, None]
    if relax is not None and over is None:     # relax(z, t_lengan, t_kaki, di_lengan, di_kaki) -> titik diratakan
        rm = np.asarray([bool(relax(float(zz), float(a), float(l), bool(ia), bool(il))) for zz, a, l, ia, il in
                         zip(p[:, 2], sh.ta[used], sh.tl[used], sh.wa[used] > 0.5, sh.wl[used] > 0.5)]) & ~edge
        if rm.any():
            p = _relax(p, faces, rm, 7, 0.6)
            n = _normals(p, faces)
            p[rm] += n[rm] * 0.006
    p += n * inflate
    inner = ~edge
    cnt = {}
    for f in faces:
        for i in range(len(f)):
            cnt[(f[i], f[(i + 1) % len(f)])] = 1
    for (a_, b_) in cnt:
        if (b_, a_) not in cnt:
            inner[a_] = inner[b_] = False
    src = np.arange(len(used))
    posmap = np.full((nv, 3), np.nan, np.float32)
    posmap[used] = p
    if rim:
        p, faces, src = _rim(p, faces, n, rim)
    part = H.Part(name, p, faces, np.zeros((sum(len(f) for f in faces), 2), np.float32), mat, W[used][src])
    return part, used, inner, posmap


# ------------------------------------------------------------------ bentuk kecil kaku (sanggul, kancing, gesper)
def blob(name, center, radii, mat, bone, seg=12, rings=8, smooth=True):
    """Elipsoid kecil yang menempel penuh pada satu tulang."""
    rd = H.rig_def()
    vs, fs = [(0.0, 0.0, 1.0)], []
    for r in range(1, rings):
        ph = math.pi * r / rings
        for s in range(seg):
            th = 2 * math.pi * s / seg
            vs.append((math.sin(ph) * math.cos(th), math.sin(ph) * math.sin(th), math.cos(ph)))
    vs.append((0.0, 0.0, -1.0))
    for s in range(seg):
        fs.append((0, 1 + s, 1 + (s + 1) % seg))
    for r in range(rings - 2):
        a, b = 1 + r * seg, 1 + (r + 1) * seg
        for s in range(seg):
            fs.append((a + s, b + s, b + (s + 1) % seg, a + (s + 1) % seg))
    last = len(vs) - 1
    a = 1 + (rings - 2) * seg
    for s in range(seg):
        fs.append((last, a + (s + 1) % seg, a + s))
    v = np.asarray(vs, np.float32) * np.asarray(radii, np.float32) + np.asarray(center, np.float32)
    W = np.zeros((len(v), len(rd["order"])), np.float32)
    W[:, rd["index"][bone]] = 1.0
    return H.Part(name, v, fs, np.zeros((sum(len(f) for f in fs), 2), np.float32), mat, W, smooth=smooth)


def box(name, center, size, mat, W_row):
    c, s = np.asarray(center, np.float32), np.asarray(size, np.float32) / 2
    v = np.asarray([(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)], np.float32) * s + c
    fs = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    W = np.repeat(np.asarray(W_row, np.float32)[None, :], 8, axis=0)
    return H.Part(name, v, fs, np.zeros((24, 2), np.float32), mat, W, smooth=False)


# ------------------------------------------------------------------ merakit tokoh
RAMBUT = {   # model di desain -> (aset untuk pria, aset untuk wanita)
    "pendek": ("short02", "short03"), "cepak": ("short01", "short01"), "panjang": ("long01", "long01"),
    "kuncir": ("ponytail01", "ponytail01"), "sanggul": ("short04", "short04"), "keriting": ("afro01", "afro01"),
    "bob": ("bob01", "bob01"), "kepang": ("braid01", "braid01"), "botak_tepi": ("short01", "short01"),
    "botak": (None, None),
}
KEYS = ("eye-left-closure", "eye-right-closure", "eye-left-opened-up", "eye-right-opened-up",
        "eyebrows-left-down", "eyebrows-right-down", "eyebrows-left-up", "eyebrows-right-up",
        "eyebrows-left-inner-up", "eyebrows-right-inner-up", "mouth-open", "mouth-corner-puller",
        "mouth-depression", "mouth-compression")
KEYS_LOD = ("eye-left-closure", "eye-right-closure", "mouth-open")
SLEEVE = {"panjang": 1.9, "pendek": 0.6, "tanpa": 0.02}


def _smooth(u):
    u = max(0.0, min(1.0, u))
    return u * u * (3 - 2 * u)


def _dress(sh, spec, g, lod):
    """Pakaian dari desain: bawahan (celana/rok/sarung) lalu atasan. -> (daftar Part, titik badan yang tertutup)."""
    v = sh.v
    z = v[:, 2]
    nv = len(v)
    grp = H.groups()
    tights = np.zeros(nv, bool)
    tights[grp["helper-tights"]] = True
    skirt_g = np.zeros(nv, bool)
    skirt_g[grp["helper-skirt"]] = True
    arm, leg = sh.wa > 0.5, sh.wl > 0.5
    k = sh.k
    UP = np.zeros((nv, 3), np.float32)
    UP[:, 2] = 1.0
    INF = np.full(nv, 1e9, np.float32)
    baju, bawah = spec.get("baju") or {}, spec.get("bawahan") or {}
    shirt, lengan = baju.get("warna", "#3f7fbf"), baju.get("lengan", "pendek")
    motif = baju.get("motif") or "polos"
    shirt2 = baju.get("warna2") or _shade(shirt, 0.72)
    bmodel, bcol = bawah.get("model", "celana"), bawah.get("warna", "#3b4252")
    skirt = bmodel in ("rok", "rok_panjang", "sarung")
    parts, inner_all = [], np.zeros(nv, bool)
    covered = np.zeros(nv, bool)
    shirt_pos = skirt_pos = None
    hat_m = (spec.get("penutup_kepala") or {}).get("model", "tidak_ada")
    knee = float((sh.kn["L"][2] + sh.kn["R"][2]) / 2)
    ankle = float((sh.an["L"][2] + sh.an["R"][2]) / 2)

    def above(zz):          # di dalam = di atas ketinggian zz
        return z - zz, UP

    def below(zz):
        return zz - z, -UP

    def arm_cut(t_end):     # di dalam = lengan sampai parameter t_end (0 bahu, 1 siku, 2 pergelangan)
        return np.where(arm, (t_end - sh.ta) * sh.alen, INF).astype(np.float32), -sh.adir

    def leg_cut(t_end):
        return np.where(leg, (t_end - sh.tl) * sh.llen, INF).astype(np.float32), -sh.ldir

    def add(res):
        if res is None:
            return None
        part, used, inner, posmap = res
        parts.append(part)
        if part.name != "rok":
            inner_all[used[inner]] = True
        return posmap

    # --- bawahan
    if skirt:
        hem = knee - 0.03 * k if bmodel == "rok" else ankle + 0.07 * k
        mat = cloth_mat(bcol, "kotak" if bmodel == "sarung" else None, _shade(bcol, 0.7),
                        bands=[(sh.waist - 0.01 * k, sh.waist + 0.06 * k, _shade(bcol, 0.75))])
        skirt_pos = add(garment(sh, mat, skirt_g, [above(hem)], inflate=0.003, group="helper-skirt", rim=0.01,
                                name="rok"))
        low = np.zeros(nv, bool)
        low[grp["body"]] = True
        covered |= low & ~arm & (z < sh.waist - 0.04 * k) & (z > hem + 0.1 * k)
    else:
        end = 1.9 if bmodel == "celana" else 0.82
        bands = [] if lod else [(sh.waist - 0.035 * k, sh.waist + 0.012 * k, "#3a2a20")]   # sabuk kulit

        def loose_p(ta, tl, zz, ia, il):
            if not il:
                return 1.02
            return 1.05 + 0.1 * _smooth(tl / 0.6) + 0.08 * _smooth((tl - 1.0) / 0.9)
        add(garment(sh, cloth_mat(bcol, bands=bands), tights & ~arm, [below(sh.waist + 0.01 * k), leg_cut(end)],
                    inflate=0.005, loose=loose_p, name="celana",
                    relax=lambda zz, ta, tl, ia, il: sh.crotch - 0.13 * k < zz < sh.waist - 0.04 * k))

    # --- atasan (wanita selalu berbaju)
    if baju.get("model") != "tanpa" or g == "wanita":
        sleeve = SLEEVE.get(lengan, 0.6)
        length = baju.get("panjang") or ("paha" if (baju.get("kancing") and lengan == "panjang" and not skirt)
                                         else "pinggul")
        tucked = bool(baju.get("masuk")) or (skirt and length == "pinggul")   # blus dimasukkan ke rok
        jacket = (not tucked) and length in ("paha", "lutut")     # jas/beskap/kebaya/seragam: menutup pinggul
        hem_z = (sh.waist - 0.05 * k) if tucked else ((sh.waist - 0.02 * k) if jacket else (sh.crotch + 0.085 * k))
        neck_z = float(sh.neck[2]) + 0.012 * k

        def loose_s(ta, tl, zz, ia, il):
            if ia:
                kk = 1.0 + 0.09 * _smooth((ta - 0.15) / 0.5)
                if ta > 1.5:
                    kk -= 0.05 * _smooth((ta - 1.5) / 0.4)
                return kk
            u = (zz - sh.waist) / max(float(sh.neck[2]) - sh.waist, 1e-6)
            return 1.0 + 0.05 * (1 - _smooth(u / 0.6))
        sbands = ([(sh.waist - 0.034 * k, sh.waist + 0.016 * k, "#3a2a20")]      # sabuk kulit di luar jas
                  if (jacket and not lod and not skirt) else [])                   # (kebaya di atas kain: tanpa sabuk)
        smat = cloth_mat(shirt, motif, shirt2, bands=sbands)
        shirt_pos = add(garment(sh, smat, tights, [above(hem_z), below(neck_z), arm_cut(sleeve)],
                                inflate=0.007, loose=loose_s, name="baju",
                                relax=lambda zz, ta, tl, ia, il: (not ia) and zz < neck_z - 0.07 * k))
        if jacket:      # bagian bawah jas: dari helper rok (satu tabung mengelilingi kedua kaki), longgar di luar celana
            tail = (sh.crotch - 0.07 * k) if length == "paha" else (knee + 0.03 * k)
            res = garment(sh, smat, skirt_g, [above(tail), below(sh.waist + 0.012 * k)], inflate=0.012,
                          loose=lambda ta, tl, zz, ia, il: 1.05 + 0.05 * _smooth((sh.waist - zz) / (0.2 * k)),
                          spine_axis=True, group="helper-skirt", rim=0.008, name="rok")
            if res is not None:
                parts.append(res[0])
        shirt_part = next((p_ for p_ in reversed(parts) if p_.name == "baju"), None)
        has_tie = "dasi" in (spec.get("aksesori") or [])
        if not lod and baju.get("kancing") and shirt_part is not None and not has_tie:
            pv = shirt_part.v
            front = np.nonzero((np.abs(pv[:, 0]) < 0.03 * k) & (pv[:, 1] < float(sh.neck[1])))[0]
            if len(front):
                top, bot = float(sh.neck[2]) - 0.055 * k, hem_z + 0.07 * k
                bmat = cloth_mat("#d8c27a" if sum(_lin(shirt)) < 0.6 else "#f0ebdc", kind="kulit")
                nb = 4 if jacket else 5
                for i in range(nb):
                    zz = top + (bot - top) * i / (nb - 1)
                    near_ = front[np.abs(pv[front, 2] - zz) < 0.025 * k]
                    if not len(near_):
                        continue
                    j = near_[np.argmin(np.abs(pv[near_, 0]))]
                    p = np.array([0.0, float(pv[near_, 1].min()) - 0.003 * k, zz], np.float32)
                    bt = blob("kancing", p, (0.008 * k, 0.004 * k, 0.008 * k), bmat, "root", 8, 4)
                    bt.W = np.repeat(shirt_part.W[j][None, :], len(bt.v), axis=0)
                    parts.append(bt)
        if not lod and (baju.get("kancing") or baju.get("kerah")):   # kerah: pita kain lebih terang di pangkal leher
            res = garment(sh, cloth_mat(_shade(shirt, 1.25), motif, shirt2), tights & ~arm,
                          [above(neck_z - 0.034 * k), below(neck_z + 0.014 * k)], inflate=0.005, name="kerah",
                          over=shirt_pos)
            if res is not None:
                parts.append(res[0])
    bj = spec.get("baju") or {}
    no_shirt = bj.get("model") == "tanpa" and g != "wanita"
    belt_out = no_shirt or bool(bj.get("masuk")) or (bj.get("panjang") or ("paha" if (bj.get("kancing") and bj.get(
        "lengan") == "panjang") else "pinggul")) in ("paha", "lutut")
    if not skirt and not lod and belt_out:      # gesper: hanya bila sabuknya memang terlihat
        y, j = surface_y(sh, 0.0, sh.waist - 0.012 * k)
        if not no_shirt and not bool(bj.get("masuk")):
            y -= 0.02 * k          # sabuk di luar jas
        parts.append(box("gesper", (0.0, y - 0.011 * k, sh.waist - 0.012 * k), (0.042 * k, 0.012 * k, 0.034 * k),
                         cloth_mat("#c9a23a", kind="kulit"), sh.W[j]))
    torso = tights & ~arm
    spine_y = float(sh.neck[1])
    X = np.zeros((nv, 3), np.float32)
    X[:, 0] = 1.0
    Y = np.zeros((nv, 3), np.float32)
    Y[:, 1] = 1.0
    sx_ = np.sign(v[:, 0]).astype(np.float32)

    def within_x(hw):      # di dalam = |x| < hw
        return hw - np.abs(v[:, 0]), -X * sx_[:, None]

    def front_half(margin=0.0):
        return (spine_y - margin) - v[:, 1], -Y

    def band(p0, nrm, hw):  # di dalam = jarak ke garis (melalui p0, tegak lurus nrm di bidang XZ) < hw
        nvec = np.zeros((nv, 3), np.float32)
        nvec[:, 0], nvec[:, 2] = nrm[0], nrm[2]
        dist = (v[:, 0] - p0[0]) * nrm[0] + (v[:, 2] - p0[2]) * nrm[2]
        return [(hw - dist, -nvec), (hw + dist, nvec)]

    for acc in ([] if lod else list(spec.get("aksesori") or [])):
        if acc == "celemek":
            white = cloth_mat("#f2ede0")
            res = garment(sh, white, torso, [within_x(0.1 * k), front_half(0.02 * k), above(sh.waist - 0.03 * k),
                                             below(float(sh.neck[2]) - 0.1 * k)], inflate=0.006, rim=0.004,
                          name="celemek", over=shirt_pos)
            if res is not None:
                parts.append(res[0])
            if skirt:
                res = garment(sh, white, skirt_g, [within_x(0.17 * k), front_half(0.0), above(knee - 0.12 * k),
                                                   below(sh.waist + 0.03 * k)], inflate=0.007, group="helper-skirt",
                              rim=0.004, name="rok", over=skirt_pos)
                if res is not None:
                    parts.append(res[0])
        elif acc == "epolet":
            for side in ("L", "R"):
                p = sh.sh[side]
                top = sh.v[H.groups()["helper-tights"]]
                near_ = top[(np.abs(top[:, 0] - p[0] * 0.86) < 0.03 * k)]
                zt = float(near_[:, 2].max()) if len(near_) else float(p[2]) + 0.04
                _y, j = surface_y(sh, float(p[0]) * 0.8, zt)
                parts.append(box("epolet", (float(p[0]) * 0.86, float(p[1]), zt + 0.004 * k),
                                 (0.085 * k, 0.055 * k, 0.012 * k), cloth_mat("#d9b23f", kind="kulit"), sh.W[j]))
        elif acc == "dasi":
            top, bot = float(sh.neck[2]) - 0.012 * k, sh.waist + 0.01 * k
            rows = [(0.0, top, 0.02 * k), (0.0, top - 0.03 * k, 0.017 * k)]
            for i in range(1, 7):
                u = i / 6
                rows.append((0.0, top - 0.03 * k + (bot - top + 0.03 * k) * u, (0.013 + 0.02 * u) * k if i < 6 else 0.002))
            parts.append(ribbon("dasi", rows, cloth_mat("#9c2226"), sh, off=0.015 * k))
        elif acc in ("selempang", "tas"):
            a_ = np.array([float(sh.sh["L"][0]) * 0.55, 0, float(sh.neck[2]) + 0.01])
            b_ = np.array([-float(sh.hip["L"][0]) * 1.5, 0, sh.waist - 0.06 * k])
            dvec = (b_ - a_) / np.linalg.norm(b_ - a_)
            nrm = np.array([-dvec[2], 0, dvec[0]])
            wide = 0.036 * k if acc == "selempang" else 0.016 * k
            col = "#c9a23a" if acc == "selempang" else "#5a3b22"
            res = garment(sh, cloth_mat(col, kind="kain" if acc == "selempang" else "kulit"), torso,
                          band(a_, nrm, wide) + [above(sh.waist - 0.09 * k)], inflate=0.006, rim=0.003,
                          name="selempang", over=shirt_pos)
            if res is not None:
                parts.append(res[0])
            if acc == "tas":
                hx = -float(sh.hip["L"][0]) * 1.5
                ti = H.groups()["helper-tights"]
                j = int(ti[np.argmin(np.abs(v[ti, 0] - hx) + np.abs(v[ti, 2] - (sh.waist - 0.1 * k)) + sh.wa[ti] * 9)])
                parts.append(box("tas", (float(v[j, 0]) - 0.055 * k, float(v[j, 1]), float(v[j, 2]) - 0.05 * k),
                                 (0.09 * k, 0.24 * k, 0.2 * k), cloth_mat("#7a5230", kind="kulit"), sh.W[j]))
        elif acc == "ransel":
            zc = sh.waist + 0.62 * (float(sh.neck[2]) - sh.waist)
            y, j = surface_y(sh, 0.0, zc, front=False)
            b = blob("ransel", (0.0, y + 0.065 * k, zc - 0.03 * k), (0.15 * k, 0.085 * k, 0.21 * k),
                     cloth_mat("#3f6b4a"), "spine02", 14, 10)
            b.W = np.repeat(sh.W[j][None, :], len(b.v), axis=0)
            parts.append(b)
            for sxx in (-1, 1):
                x = sxx * float(sh.sh["L"][0]) * 0.6
                rows = [(x, float(sh.neck[2]) - 0.02 * k - i * 0.05 * k, 0.018 * k) for i in range(6)]
                parts.append(ribbon("tali_ransel", rows, cloth_mat("#2f5238"), sh, off=0.013 * k))
        elif acc == "syal":
            red = cloth_mat("#c8432f")
            nz = float(sh.neck[2])
            res = garment(sh, red, torso, [above(nz - 0.06 * k), below(nz + 0.02 * k)], inflate=0.014, rim=0.006,
                          name="syal", over=shirt_pos)
            if res is not None:
                parts.append(res[0])
            rows = [(0.05 * k, nz - 0.03 * k - i * 0.05 * k, 0.035 * k) for i in range(5)]
            parts.append(ribbon("syal_ujung", rows, red, sh, off=0.024 * k))
    if hat_m == "hijab":
        hcol = (spec.get("penutup_kepala") or {}).get("warna", "#6b4f8a")
        cloth = cloth_mat(hcol)
        bodym = np.zeros(nv, bool)
        bodym[grp["body"]] = True
        hw = sh.W[:, _cols("head", "neck")].sum(1)
        eye = sh.J("joint-l-eye")
        ez, exx = float(eye[2]), abs(float(eye[0]))
        hv = v[bodym & (hw > 0.6)]
        midf = hv[(np.abs(hv[:, 0]) < 0.012) & (hv[:, 1] < float(sh.headj[1]))]
        nose_y = float(midf[:, 1].min())
        low = midf[(midf[:, 2] < ez - 0.05 * k) & (midf[:, 1] < nose_y + 0.05)]
        chin_z = float(low[:, 2].min()) if len(low) else ez - 0.11 * k
        top_o, bot_o = ez + 0.038 * k, chin_z - 0.004 * k
        zc, a_, b_ = (top_o + bot_o) / 2, exx * 2.05, (top_o - bot_o) / 2
        cy = float(hv[:, 1].mean())
        dx_, dz_ = v[:, 0] / a_, (v[:, 2] - zc) / b_
        r_ = np.sqrt(dx_ * dx_ + dz_ * dz_)
        gvec = np.zeros((nv, 3), np.float32)
        gvec[:, 0], gvec[:, 2] = dx_ / a_, dz_ / b_
        gvec /= np.maximum(np.linalg.norm(gvec, axis=1, keepdims=True), 1e-6)
        oval = np.where(v[:, 1] < cy - 0.01, (r_ - 1.0) * min(a_, b_), INF).astype(np.float32)
        res = garment(sh, cloth, bodym & (hw > 0.5), [(oval, gvec), above(float(sh.neck[2]) - 0.01 * k)],
                      inflate=0.009, group="body", rim=0.006, name="hijab")
        if res is not None:
            parts.append(res[0])
            covered[res[1][res[2]]] = True
        base_pos = shirt_pos if shirt_pos is not None else None
        res = garment(sh, cloth, tights, [above(float(sh.neck[2]) - 0.2 * k), below(float(sh.neck[2]) + 0.02 * k),
                                          arm_cut(0.34)], inflate=0.011 if base_pos is not None else 0.02, rim=0.006,
                      name="hijab_dada", over=base_pos)
        if res is not None:
            parts.append(res[0])
    near = _nearest_tights()
    ok = near >= 0
    covered[ok] |= inner_all[near[ok]]
    return parts, covered


def _keep_faces(part, keepf):
    """Buang sisi yang tidak dipakai dari sebuah Part (UV per sudut ikut disesuaikan)."""
    if len(keepf) == len(part.faces):
        return
    uv = np.asarray(part.uv).reshape(-1, 2)
    offs = np.cumsum([0] + [len(f) for f in part.faces])
    part.uv = np.concatenate([uv[offs[i]:offs[i + 1]] for i in keepf]) if keepf else np.zeros((0, 2), np.float32)
    part.faces = [part.faces[i] for i in keepf]


def build(aid, spec, coll, lod=False):
    """Bangun satu tokoh manusia. Mengembalikan dict berisi objek & ukuran yang dibutuhkan build.py (lihat pose())."""
    g = sex(spec)
    rc = race(spec)
    v = H.morph(H.macro_stack(macro_of(spec)))
    v[:, 2] -= float(v[H.groups()["body"]][:, 2].min())     # telapak kaki di z = 0: titik asal tokoh = tanah
    W = H.base_weights()
    sh = Shape(v, W)
    b = H.base()
    key_names = KEYS_LOD if lod else KEYS
    keys = {}
    for kn in key_names:
        t = H.target(f"expression/units/{rc}/{kn}")
        if t is not None:
            d = np.zeros_like(v)
            d[t[0]] = t[1]
            keys[kn] = d
    parts, deleted = [], np.zeros(len(v), bool)
    hair = spec.get("rambut") or {}
    hmodel, hcol = hair.get("model", "pendek"), hair.get("warna", "#2b1d16")
    hat = (spec.get("penutup_kepala") or {}).get("model", "tidak_ada")

    def add_asset(kind, name, mat, with_keys=False, cut=None):
        p = H.find_asset(kind, name)
        if p is None:
            return None
        a = H.asset(p)
        part = H.part_from_asset(kind, a, v, W, mat, keys if with_keys else None)
        if cut is not None:
            _keep_faces(part, [i for i, f in enumerate(part.faces) if cut(part.v[list(f)])])
        parts.append(part)
        dl = a["delete"]
        deleted[dl[dl < len(v)]] = True
        return a

    # mata, alis, bulu mata, gigi
    eye = "brown" if rc != "caucasian" else ("brown", "deepblue", "brownlight", "green")[sum(map(ord, aid)) % 4]
    eye = str(spec.get("mata") or eye)
    eye_tex = H.ASET / "eyes" / "materials" / f"{eye}_eye.png"
    if not eye_tex.exists():
        eye_tex = H.ASET / "eyes" / "materials" / "brown_eye.png"
    add_asset("eyes", "low-poly", tex_mat("mata " + eye, eye_tex, rough=0.3, spec=0.25, gain=0.8))
    brow = "eyebrow001" if g == "pria" else "eyebrow006"
    bt = H.ASET / "eyebrows" / brow / f"{brow}.png"
    brow_c = hcol if hmodel != "botak" else "#2b1d16"
    if bt.exists():
        add_asset("eyebrows", brow, recolor_mat("alis", bt, _shade(brow_c, 0.75), alpha=True, rough=0.7), with_keys=True)
    if not lod:
        lt = H.ASET / "eyelashes" / "eyelashes02" / "eyelashes02.png"
        if g == "wanita" and lt.exists():
            add_asset("eyelashes", "eyelashes02", tex_mat("bulu mata", lt, alpha=True, rough=0.7), with_keys=True)
        tt = H.ASET / "teeth" / "teeth_base" / "teeth.png"
        if tt.exists():
            add_asset("teeth", "teeth_base", tex_mat("gigi", tt, rough=0.3), with_keys=True)
    # rambut
    hname = RAMBUT.get(hmodel, RAMBUT["pendek"])[0 if g == "pria" else 1]
    if hname and hat != "hijab":
        d = H.ASET / "hair" / hname
        tex = sorted(d.glob("*diffuse*.png")) or sorted(d.glob("*.png"))
        if tex:
            cut = None
            frac = 0.62 if hmodel == "botak_tepi" else {"peci": 0.6, "topi": 0.58, "blangkon": 0.56,
                                                        "caping": 0.86}.get(hat)
            if frac is not None:
                zc = float(sh.headj[2]) + frac * (sh.top - float(sh.headj[2]))
                cut = lambda fv: float(fv[:, 2].max()) < zc   # noqa: E731
            add_asset("hair", hname, recolor_mat("rambut " + hcol, tex[0], hcol, alpha=True, rough=0.5, keep=0.12,
                                                  gain=0.9), cut=cut)
        if hmodel == "sanggul":
            bv = v[H.groups()["body"]]
            hz = float(sh.headj[2]) + 0.55 * (sh.top - float(sh.headj[2]))
            back = float(bv[:, 1][bv[:, 2] > hz].max())
            parts.append(blob("sanggul", (0.0, back + 0.005, hz), (0.055 * sh.k, 0.05 * sh.k, 0.055 * sh.k),
                              cloth_mat(_shade(hcol, 0.9), kind="rambut"), "head", 16, 10))
    # sepatu
    shoe_c = spec.get("sepatu") or "#2d2d2d"
    rural = hat in ("caping", "blangkon") or (spec.get("bawahan") or {}).get("model") == "sarung"
    foot = str(spec.get("alas_kaki") or ("sandal" if rural else "sepatu"))
    if foot == "sandal":
        fi = _cols("foot")
        isb = np.zeros(len(v), bool)
        isb[H.groups()["body"]] = True
        smat = cloth_mat(shoe_c if str(shoe_c) != "tanpa" else "#5a3a22", kind="kulit")
        rd_i = H.rig_def()["index"]
        for side, sgn in (("L", 1), ("R", -1)):
            fv = v[isb & (W[:, [rd_i[f"foot.{side}"]]].sum(1) > 0.6) & (v[:, 2] < 0.09 * sh.k)]
            if not len(fv):
                continue
            x0, x1, y0, y1 = float(fv[:, 0].min()), float(fv[:, 0].max()), float(fv[:, 1].min()), float(fv[:, 1].max())
            row = np.zeros(len(H.rig_def()["order"]), np.float32)
            row[rd_i[f"foot.{side}"]] = 1.0
            parts.append(box("sandal", ((x0 + x1) / 2, (y0 + y1) / 2, 0.004), ((x1 - x0) * 1.06, (y1 - y0) * 1.03, 0.016),
                             smat, row))
            ys = y0 + 0.42 * (y1 - y0)
            band_v = fv[np.abs(fv[:, 1] - ys) < 0.012]
            zt = float(band_v[:, 2].max()) if len(band_v) else 0.05
            parts.append(box("tali_sandal", ((x0 + x1) / 2, ys, zt / 2 + 0.004), ((x1 - x0) * 1.08, 0.022, zt + 0.006),
                             smat, row))
        del fi
    elif foot != "tanpa" and str(shoe_c) != "tanpa":
        sname = "shoes03" if foot in ("bot", "sepatu_bot") else "shoes04"
        d = H.ASET / "clothes" / sname
        if (d / f"{sname}_diffuse.png").exists():
            add_asset("clothes", sname, recolor_mat("sepatu " + shoe_c, d / f"{sname}_diffuse.png", shoe_c, rough=0.4,
                                                    normal=d / f"{sname}_normal.png", gain=1.0,
                                                    keep_light=0.3 if sname == "shoes04" else 0.0))
    # pakaian
    cloth_parts, covered = _dress(sh, spec, g, lod)
    hidden = deleted | covered
    faces, grp = b["faces"], b["grp"]
    proxy = H.find_asset("proxymeshes", "male1591" if g == "pria" else "female1605") if lod else None
    if proxy is not None:      # kerumunan: badan 1.600 titik (bukan 13.000) — jauh lebih ringan dirender
        a = H.asset(proxy)
        body = H.part_from_asset("badan", a, v, W, skin_mat(spec), keys)
        hv = hidden[a["ref"][:len(body.v)]].all(1)
        _keep_faces(body, [i for i, f in enumerate(body.faces) if not all(hv[j] for j in f)])
    else:
        body = H.part_from_base("badan", v, W, skin_mat(spec),
                                lambda i: grp[i] == "body" and not all(hidden[j] for j in faces[i]), keys)
    arm = H.build_armature(aid, v, coll)
    ob = H.assemble(aid + ".badan", [body] + parts + cloth_parts, arm, coll,
                    key_names=[kn for kn in key_names if kn in keys])
    me = ob.data
    at = me.attributes.new("diam", "FLOAT_VECTOR", "POINT")   # posisi diam: koordinat motif kain (ikut bergerak)
    co = np.empty(len(me.vertices) * 3, np.float32)
    me.vertices.foreach_get("co", co)
    at.data.foreach_set("vector", co)
    return finish(aid, spec, ob, arm, sh, lod)


def _E(x=0.0, y=0.0, z=0.0):
    return Euler((x, y, z), "XYZ").to_matrix()


DOWN = Vector((0, 0, -1))


def finish(aid, spec, ob, arm, sh, lod):
    """Siapkan data pose: arah diam tiap tulang, putaran 'netral' (lengan tergantung), ukuran, titik tempel."""
    s = float(spec.get("tinggi") or 1.0)
    bones = arm.data.bones
    R = {bn.name: bn.matrix_local.to_3x3() for bn in bones}
    A = {}
    for side in ("L", "R"):
        for bn in ("upperarm01", "lowerarm01", "wrist", "upperleg01", "lowerleg01"):
            b_ = bones[f"{bn}.{side}"]
            d = (b_.tail_local - b_.head_local).normalized()
            A[f"{bn}.{side}"] = d.rotation_difference(DOWN).to_matrix()
    thigh = (Vector(sh.kn["L"]) - Vector(sh.hip["L"])).length
    shin = (Vector(sh.an["L"]) - Vector(sh.kn["L"])).length
    palm = {}
    for side in ("L", "R"):
        i2, i5 = bones[f"finger2-1.{side}"].head_local, bones[f"finger5-1.{side}"].head_local
        wr, mid = bones[f"wrist.{side}"].head_local, bones[f"finger3-1.{side}"].head_local
        n = (i5 - i2).cross(mid - wr).normalized()
        if n.z > 0:
            n = -n
        palm[side] = n
    hi = H.rig_def()["index"]["head"]
    isbody = np.zeros(len(sh.v), bool)
    isbody[H.groups()["body"]] = True
    hv = sh.v[(sh.W[:, hi] > 0.85) & isbody]
    origin = Vector(sh.headj)
    hmin, hmax = hv.min(0), hv.max(0)
    Rh = float(hmax[0] - hmin[0]) / 2
    RZ = float(hmax[2] - float(sh.headj[2])) / 2
    C = Vector((0.0, float((hmin[1] + hmax[1]) / 2) - origin.y, RZ))
    ex = bones["eye.L"].head_local
    face = Vector((0.0, float(hmin[1]) - origin.y, ex.z - origin.z))
    rel = hv - np.asarray(origin, np.float32)
    ez = float(ex.z - origin.z)
    up = rel[rel[:, 2] > ez]
    ztop = float(rel[:, 2].max())
    cz = ez + (ztop - ez) * 0.4
    skull = dict(c=Vector((0.0, float((up[:, 1].min() + up[:, 1].max()) / 2), cz)), rx=float(np.abs(up[:, 0]).max()),
                 ry=float((up[:, 1].max() - up[:, 1].min()) / 2), rz=ztop - cz, top=ztop)
    mid = rel[np.abs(rel[:, 0]) < 0.012]
    nose = mid[np.argmin(mid[:, 1])]
    lowf = mid[(mid[:, 1] < nose[1] + 0.05) & (mid[:, 2] < nose[2] - 0.03)]
    chin = lowf[np.argmin(lowf[:, 2])] if len(lowf) else nose - np.array([0, -0.02, 0.07], np.float32)
    mouth_z, mouth_w = float(nose[2] + (chin[2] - nose[2]) * 0.42), 0.024 * sh.k
    t = H.target(f"expression/units/{race(spec)}/mouth-corner-puller")
    if t is not None and len(t[0]):
        mv = np.linalg.norm(t[1], axis=1)
        top_i = t[0][np.argsort(mv)[-12:]]
        cp = sh.v[top_i] - np.asarray(origin, np.float32)
        mouth_z, mouth_w = float(cp[:, 2].mean()), float(np.abs(cp[:, 0]).mean())

    def front_at(x, z, tol=0.008):
        sel = rel[(np.abs(rel[:, 0] - x) < tol) & (np.abs(rel[:, 2] - z) < tol)]
        return float(sel[:, 1].min()) if len(sel) else float(nose[1]) + 0.02

    lm = dict(skull=skull, eye_x=float(abs(ex.x)), eye_z=ez, eye_y=front_at(float(abs(ex.x)), ez, 0.012),
              bridge_y=front_at(0.0, ez), nose=Vector([float(c) for c in nose]),
              chin=Vector([float(c) for c in chin]), mouth_z=mouth_z, mouth_w=mouth_w,
              lip_y=front_at(0.0, mouth_z + 0.012 * sh.k), ear_x=float(np.abs(rel[np.abs(rel[:, 2] - ez) < 0.02][:, 0]).max()))
    rig = dict(kind="manusia", root=arm, mesh=ob, s=s, hr=1.0, R=Rh, RZ=RZ, C=C, rest=R, A=A, palm=palm, lm=lm,
               thigh=thigh, shin=shin, k=(thigh + shin) / 0.57, floor=sh.floor, lod=lod,
               hip=float(sh.hip["L"][2]) - sh.floor, height=sh.height,
               top=C + Vector((0, 0, RZ * 1.04)), face=face, brim=False,
               skirt=(spec.get("bawahan") or {}).get("model") in ("rok_panjang", "sarung"),
               hunch=0.16 if spec.get("usia") == "lansia" else 0.0, last={}, keys=ob.data.shape_keys,
               h=sh.height * s, w=0.62 * sh.k * s, sex=sex(spec), shape=sh)
    arm.scale = (s, s, s)
    for pb in arm.pose.bones:
        pb.rotation_mode = "QUATERNION"
    return rig


def attach_points(rig, coll):
    """Titik tempel (kepala, dada, genggaman tangan): dibuat SETELAH tokoh diberi pose netral."""
    arm = rig["root"]
    bpy.context.view_layer.update()

    def emp(name, bone, loc, rot=(0, 0, 0)):
        e = bpy.data.objects.new(name, None)
        e.empty_display_size = 0.05
        coll.objects.link(e)
        pb = arm.pose.bones[bone]
        e.parent, e.parent_type, e.parent_bone = arm, "BONE", bone
        e.matrix_parent_inverse = (pb.matrix @ Matrix.Translation((0, pb.bone.length, 0))).inverted()
        e.location, e.rotation_euler = loc, rot
        return e

    rig["head"] = emp(arm.name + ".kepala", "head", arm.pose.bones["head"].head.copy())
    rig["chest"] = emp(arm.name + ".dada", "spine02", arm.pose.bones["spine02"].head.copy())
    rig["hand"] = {}
    for side in ("L", "R"):
        wr = arm.pose.bones[f"wrist.{side}"]
        mid = arm.pose.bones[f"finger3-1.{side}"]
        # telapak: di antara pergelangan & buku jari tengah, sedikit ke arah telapak
        n = (wr.matrix.to_3x3() @ rig["rest"][f"wrist.{side}"].inverted()) @ rig["palm"][side]
        p = wr.head.lerp(mid.head, 0.75) + n * 0.022
        rig["hand"][side] = emp(f"{arm.name}.genggam_{side}", f"wrist.{side}", p, (math.radians(90), 0, 0))
    return rig


def _set(rig, bone, M, f, key=True):
    """Putaran tulang dari matriks 3x3 di sumbu armature (relatif gerak induknya)."""
    pb = rig["root"].pose.bones[bone]
    R = rig["rest"][bone]
    q = (R.inverted() @ M @ R).to_quaternion()
    last = rig["last"].get(bone)
    if last is not None and last.dot(q) < 0:
        q.negate()
    rig["last"][bone] = q.copy()
    pb.rotation_quaternion = q
    if key:
        pb.keyframe_insert("rotation_quaternion", frame=f)


def fingers(rig, side, curl, frame=None):
    """Tekukan jari: curl 0 = lurus, 0.2 = santai, 1 = menggenggam."""
    arm = rig["root"]
    n = rig["palm"][side]
    for fi in range(1, 6):
        for seg in range(1, 4):
            name = f"finger{fi}-{seg}.{side}"
            pb = arm.pose.bones.get(name)
            if pb is None:
                continue
            d = (pb.bone.tail_local - pb.bone.head_local).normalized()
            ang = D2R(78) * curl * (0.55 if seg == 1 else 1.0)
            if fi == 1:
                ang = D2R(42) * curl * (0.3 if seg == 1 else 1.0)
            ax = d.cross(n)
            if ax.length < 1e-4:
                continue
            _set(rig, name, Quaternion(ax.normalized(), ang).to_matrix(), frame or 1, key=frame is not None)


def pose(rig, P, f):
    """Terapkan pose P (kamus sudut dari build.py) pada frame f dan pasang keyframe."""
    arm, A = rig["root"], rig["A"]
    k = rig["k"]
    rest_out = D2R(6)
    arm.location = (P["x"], P["y"], P["jump"] * k * rig["s"])
    arm.rotation_euler = (P["fall"], 0, P["heading"])
    arm.keyframe_insert("location", frame=f)
    arm.keyframe_insert("rotation_euler", frame=f)
    root = arm.pose.bones["root"]
    root.location = rig["rest"]["root"].inverted() @ Vector((P["dx"] * k, 0, P["bz"]))
    root.keyframe_insert("location", frame=f)
    _set(rig, "spine05", _E(P["lean"] * 0.38, P["tilt"] * 0.5, P["twist"]), f)
    half = _E(P["lean"] * 0.31, P["tilt"] * 0.25, P.get("ctw", 0.0) * 0.5)
    _set(rig, "spine03", half, f)
    _set(rig, "spine02", half, f)
    nk = _E(P["nod"] * 0.15, P["htilt"] * 0.15, P["hturn"] * 0.15)
    for bn in ("neck01", "neck02", "neck03"):
        _set(rig, bn, nk, f)
    _set(rig, "head", _E(P["nod"] * 0.55, P["htilt"] * 0.55, P["hturn"] * 0.55), f)
    for side, sg in (("L", -1), ("R", 1)):
        Au, Af, Ah = A[f"upperarm01.{side}"], A[f"lowerarm01.{side}"], A[f"wrist.{side}"]
        Eu = _E(P[f"a{side}x"], sg * (rest_out + P[f"a{side}y"]), 0)
        Ef = _E(-P[f"e{side}x"], sg * P[f"e{side}y"], 0)
        _set(rig, f"upperarm01.{side}", Eu @ Au, f)
        _set(rig, f"lowerarm01.{side}", Au.inverted() @ Ef @ Af, f)
        if f == 1:
            _set(rig, f"wrist.{side}", Af.inverted() @ Ah, f)
        At, As = A[f"upperleg01.{side}"], A[f"lowerleg01.{side}"]
        hx, kx = P[f"h{side}x"], P[f"k{side}"]
        _set(rig, f"upperleg01.{side}", _E(hx, 0, 0) @ At, f)
        _set(rig, f"lowerleg01.{side}", At.inverted() @ _E(kx, 0, 0) @ As, f)
        comp = max(D2R(-40), min(D2R(48), hx + kx))
        _set(rig, f"foot.{side}", As.inverted() @ _E(-comp, 0, 0), f)
    kb = rig["keys"].key_blocks if rig["keys"] else None
    if kb is None:
        return
    blink = P.get("_blink", 1.0)
    eye, m = P["eye"], P["mouth"]
    close = (0.1 if eye <= 1.02 else 0.0) + max(0.0, 1 - blink) + max(0.0, 1 - eye) * 0.8   # 0.1: kelopak santai
    vals = {"eye-left-closure": close, "eye-right-closure": close, "mouth-open": m * 0.75}
    if not rig["lod"]:
        up, angry, sad = max(0.0, P["brow"]), max(0.0, -P["brow"]), P["sad"]
        smile = P["smile"] if m < 0.5 else P["smile"] * 0.5
        vals.update({
            "eye-left-opened-up": max(0.0, eye - 1) * 2.4, "eye-right-opened-up": max(0.0, eye - 1) * 2.4,
            "eyebrows-left-down": angry, "eyebrows-right-down": angry,
            "eyebrows-left-up": up * 0.9, "eyebrows-right-up": up * 0.9,
            "eyebrows-left-inner-up": sad, "eyebrows-right-inner-up": sad,
            "mouth-corner-puller": max(0.0, smile) * 0.32 + P["grin"] * 0.5,
            "mouth-depression": max(0.0, -smile) * 0.8, "mouth-compression": angry * 0.5})
    for name, val in vals.items():
        blk = kb.get(name)
        if blk is None:
            continue
        val = max(0.0, min(1.0, float(val)))
        prev = rig["last"].get("k:" + name)      # (nilai, frame keyframe terakhir)
        if prev is not None and abs(prev[0] - val) < 1e-4:
            continue                               # nilai tetap: tidak perlu keyframe baru
        if prev is not None and prev[1] < f - 1:   # tahan nilai lama sampai frame sebelumnya (tanpa interpolasi panjang)
            blk.value = prev[0]
            blk.keyframe_insert("value", frame=f - 1)
        blk.value = val
        blk.keyframe_insert("value", frame=f)
        rig["last"]["k:" + name] = (val, f)


NETRAL = dict(x=0.0, y=0.0, heading=0.0, jump=0.0, fall=0.0, dx=0.0, bz=0.0, lean=0.0, tilt=0.0, twist=0.0, ctw=0.0,
              hLx=0.0, hRx=0.0, kL=0.0, kR=0.0, aLx=0.0, aRx=0.0, aLy=0.0, aRy=0.0, eLx=0.0, eRx=0.0, eLy=0.0, eRy=0.0,
              nod=0.0, htilt=0.0, hturn=0.0, mouth=0.0, smile=1.0, brow=0.0, sad=0.0, eye=1.0, grin=0.0)
