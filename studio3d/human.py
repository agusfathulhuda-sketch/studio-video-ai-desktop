"""Manusia realistis untuk mesin 3D — dijalankan DI DALAM Blender (dipakai build.py).

Bentuk badan, kerangka, kulit, rambut, mata, dan pakaian jadi berasal dari data MakeHuman (lisensi CC0, bebas dipakai
komersial) di folder studio3d/manusia/ (lihat siapkan_manusia.py). TIDAK memakai pengaya Blender apa pun: berkas data
(.obj, .target, .mhclo, .mhmat, kerangka .json) dibaca langsung oleh modul ini.

  dasar/3dobjs/base.obj            badan dasar (19 ribu titik; termasuk "helper" untuk pakaian & kubus sendi)
  dasar/targets/...                target bentuk: kelamin, usia, berat, otot, ras, tinggi, + unit ekspresi wajah
  dasar/rigs/standard/*.default.*  kerangka (tulang) + bobot kulit
  aset/{hair,eyes,eyebrows,...}    bagian badan & pakaian jadi (.mhclo = cara menempelkan mesh ke badan dasar)

Satuan di modul ini: meter, sumbu Blender (Z atas, tokoh menghadap -Y, kiri tokoh = +X).
"""
import gzip
import json
import math
import pickle
import re
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector

HERE = Path(__file__).resolve().parent
ROOT = HERE / "manusia"
BASE = ROOT / "dasar"
ASET = ROOT / "aset"
CACHE = ROOT / "cache"
SKALA = 0.1   # satuan MakeHuman = desimeter


def available():
    return (BASE / "3dobjs" / "base.obj").exists() and (ASET / "skins").exists()


# ------------------------------------------------------------------ pembaca berkas (dengan cache)
_MEM = {}


def _cached(path, fn, tag=""):
    """Hasil parse berkas teks disimpan (pickle) di manusia/cache: membaca ulang 19 ribu baris tiap tokoh itu lambat."""
    path = Path(path)
    key = (str(path), tag)
    if key in _MEM:
        return _MEM[key]
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(path.relative_to(ROOT))) + (("." + tag) if tag else "") + ".pkl"
    cp = CACHE / name
    val = None
    try:
        if cp.exists() and cp.stat().st_mtime >= path.stat().st_mtime:
            val = pickle.loads(cp.read_bytes())
    except Exception:
        val = None
    if val is None:
        val = fn(path)
        try:
            CACHE.mkdir(parents=True, exist_ok=True)
            cp.write_bytes(pickle.dumps(val, protocol=4))
        except OSError:
            pass
    _MEM[key] = val
    return val


def _mh2bl(a):
    """Koordinat MakeHuman (Y atas, menghadap +Z, desimeter) -> Blender (Z atas, menghadap -Y, meter)."""
    a = np.asarray(a, dtype=np.float32)
    return np.stack([a[:, 0], -a[:, 2], a[:, 1]], axis=1) * SKALA


def _parse_obj(path):
    v, vt, faces, fuv, grp = [], [], [], [], []
    g = ""
    with open(path, encoding="utf-8", errors="replace") as fh:
        for ln in fh:
            if ln.startswith("v "):
                p = ln.split()
                v.append((float(p[1]), float(p[2]), float(p[3])))
            elif ln.startswith("vt "):
                p = ln.split()
                vt.append((float(p[1]), float(p[2])))
            elif ln.startswith("g "):
                g = ln.split()[1] if len(ln.split()) > 1 else ""
            elif ln.startswith("f "):
                vi, ti = [], []
                for tok in ln.split()[1:]:
                    a = tok.split("/")
                    vi.append(int(a[0]) - 1)
                    ti.append(int(a[1]) - 1 if len(a) > 1 and a[1] else 0)
                faces.append(tuple(vi))
                fuv.append(tuple(ti))
                grp.append(g)
    return dict(v=_mh2bl(v), uv=np.asarray(vt or [(0, 0)], dtype=np.float32), faces=faces, fuv=fuv, grp=grp)


def obj(path):
    return _cached(path, _parse_obj)


def base():
    return obj(BASE / "3dobjs" / "base.obj")


def groups():
    """Kelompok titik badan dasar: 'body', 'helper-tights', 'joint-l-knee', ... -> indeks titik."""
    if "groups" not in _MEM:
        raw = json.loads((BASE / "mesh_metadata" / "basemesh_vertex_groups.json").read_text(encoding="utf-8"))
        out = {}
        for name, ranges in raw.items():
            idx = []
            for a, b in ranges:
                idx.extend(range(int(a), int(b) + 1))
            out[name] = np.asarray(idx, dtype=np.int32)
        _MEM["groups"] = out
    return _MEM["groups"]


def _parse_target(path):
    idx, d = [], []
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as fh:
        for ln in fh:
            p = ln.split()
            if len(p) == 4 and p[0][0].isdigit():
                idx.append(int(p[0]))
                d.append((float(p[1]), float(p[2]), float(p[3])))
    if not idx:
        return np.zeros(0, np.int32), np.zeros((0, 3), np.float32)
    return np.asarray(idx, dtype=np.int32), _mh2bl(d)


def target(rel):
    """Target bentuk (pergeseran titik). rel contoh: 'macrodetails/asian-male-young'. None kalau berkasnya tidak ada."""
    p = BASE / "targets" / (rel + ".target.gz")
    if not p.exists():
        return None
    return _cached(p, _parse_target)


# ------------------------------------------------------------------ bentuk badan: target makro
def _components(cfg, name, value):
    out = []
    for part in cfg["macrotargets"][name]["parts"]:
        lo, hi = part["lowest"], part["highest"]
        if lo < value < hi:
            u = (value - lo) / (hi - lo)
            if part["low"]:
                out.append((part["low"], 1 - u))
            if part["high"]:
                out.append((part["high"], u))
    return out


def macro_stack(m, cutoff=0.01):
    """Daftar (target, bobot) dari nilai makro 0..1: gender (0 wanita, 1 pria), age, muscle, weight, height,
    proportions, cupsize, firmness, dan race {asian, caucasian, african} yang jumlahnya 1."""
    if "macro" not in _MEM:
        _MEM["macro"] = json.loads((BASE / "targets" / "macrodetails" / "macro.json").read_text(encoding="utf-8"))
    cfg = _MEM["macro"]
    c = {k: _components(cfg, k, float(m[k])) for k in ("gender", "age", "muscle", "weight", "proportions", "height",
                                                        "cupsize", "firmness")}
    out = []
    for race, rw in m["race"].items():
        if rw > 1e-4:
            for an, aw in c["age"]:
                for gn, gw in c["gender"]:
                    out.append((f"macrodetails/{race}-{gn}-{an}", rw * gw * aw))
    for gn, gw in c["gender"]:
        for an, aw in c["age"]:
            for mn, mw in c["muscle"]:
                for wn, ww in c["weight"]:
                    k = gw * aw * mw * ww
                    out.append((f"macrodetails/universal-{gn}-{an}-{mn}-{wn}", k))
                    for hn, hw in c["height"]:
                        out.append((f"macrodetails/height/{gn}-{an}-{mn}-{wn}-{hn}", k * hw))
                    if an != "baby":
                        for pn, pw in c["proportions"]:
                            out.append((f"macrodetails/proportions/{gn}-{an}-{mn}-{wn}-{pn}", k * pw))
                    if gn == "female" and an != "baby":
                        for cn, cw in c["cupsize"]:
                            for fn_, fw in c["firmness"]:
                                if cn == "averagecup" and fn_ == "averagefirmness":
                                    continue
                                out.append((f"breast/female-{an}-{mn}-{wn}-{cn}-{fn_}", aw * mw * ww * cw * fw))
    return [(n, w) for n, w in out if w > cutoff]


def morph(stack):
    """Titik badan dasar setelah semua target diterapkan."""
    v = base()["v"].copy()
    for rel, w in stack:
        t = target(rel)
        if t is None:
            continue
        idx, d = t
        v[idx] += d * np.float32(w)
    return v


# ------------------------------------------------------------------ kerangka
FOLD = ("levator", "oculi", "orbicularis", "oris", "risorius", "special", "temporalis", "tongue", "toe", "jaw",
        "breast")


def rig_def():
    if "rig" not in _MEM:
        raw = json.loads((BASE / "rigs" / "standard" / "rig.default.json").read_text(encoding="utf-8"))
        keep = {}
        for name, info in raw.items():
            if not name.startswith(FOLD):
                keep[name] = info
        order, seen = [], set()

        def add(n):
            if n in seen or n not in keep:
                return
            par = keep[n]["parent"]
            while par and par not in keep:
                par = raw[par]["parent"]
            if par:
                add(par)
            seen.add(n)
            order.append((n, par))
        for n in keep:
            add(n)
        fold = {}
        for name in raw:      # tulang yang dibuang: bobotnya dilimpahkan ke leluhur terdekat yang dipakai
            par = name
            while par and par not in keep:
                par = raw[par]["parent"]
            fold[name] = par or "root"
        _MEM["rig"] = dict(raw=raw, order=order, fold=fold, index={n: i for i, (n, _p) in enumerate(order)})
    return _MEM["rig"]


def base_weights():
    """Bobot kulit badan dasar: matriks rapat (titik, tulang) untuk tulang yang dipakai."""
    if "weights" not in _MEM:
        def build(path):
            rd = rig_def()
            raw = json.loads(Path(path).read_text(encoding="utf-8"))["weights"]
            W = np.zeros((len(base()["v"]), len(rd["order"])), dtype=np.float32)
            for bone, pairs in raw.items():
                tgt = rd["fold"].get(bone)
                if tgt is None or not pairs:
                    continue
                a = np.asarray(pairs, dtype=np.float64)
                np.add.at(W[:, rd["index"][tgt]], a[:, 0].astype(np.int64), a[:, 1].astype(np.float32))
            s = W.sum(1, keepdims=True)
            W[s[:, 0] < 1e-6, rd["index"]["root"]] = 1.0
            return W / np.maximum(W.sum(1, keepdims=True), 1e-6)
        _MEM["weights"] = _cached(BASE / "rigs" / "standard" / "weights.default.json", build, "rapat")
    return _MEM["weights"]


def _joint(info, v):
    s = info.get("strategy")
    try:
        if s == "CUBE":
            return v[groups()[info["cube_name"]]].mean(0)
        if s == "VERTEX":
            return v[int(info["vertex_index"])]
        if s == "MEAN":
            return v[np.asarray(info["vertex_indices"], dtype=np.int64)].mean(0)
    except (KeyError, IndexError):
        pass
    return np.asarray(info["default_position"], dtype=np.float32)


def build_armature(name, v, coll):
    """Kerangka dari posisi sendi badan yang sudah dibentuk. Mengembalikan objek armature (mode objek)."""
    rd = rig_def()
    arm = bpy.data.armatures.new(name)
    ob = bpy.data.objects.new(name, arm)
    coll.objects.link(ob)
    bpy.context.view_layer.objects.active = ob
    bpy.ops.object.mode_set(mode="EDIT")
    for bn, par in rd["order"]:
        info = rd["raw"][bn]
        eb = arm.edit_bones.new(bn)
        eb.head = [float(x) for x in _joint(info["head"], v)]
        tail = [float(x) for x in _joint(info["tail"], v)]
        if (Vector(tail) - eb.head).length < 1e-4:
            tail[2] += 0.01
        eb.tail = tail
        eb.roll = float(info.get("roll", 0.0))
        if par:
            eb.parent = arm.edit_bones[par]
    bpy.ops.object.mode_set(mode="OBJECT")
    arm.display_type = "STICK"
    return ob


# ------------------------------------------------------------------ aset (.mhclo / .proxy) & bahan (.mhmat)
def _parse_mhclo(path):
    path = Path(path)
    d = dict(name=path.stem, material=None, obj=None, scale={}, delete=[], weights=None)
    ref, w, off = [], [], []
    mode = "head"
    with open(path, encoding="utf-8", errors="replace") as fh:
        for ln in fh:
            s = ln.strip()
            if not s or s[0] == "#":
                continue
            p = s.split()
            k = p[0]
            if k == "verts":
                mode = "verts"
                continue
            if k == "delete_verts":
                mode = "delete"
                continue
            if mode == "verts" and re.match(r"^-?\d", k):
                if len(p) >= 9:
                    ref.append((int(p[0]), int(p[1]), int(p[2])))
                    w.append((float(p[3]), float(p[4]), float(p[5])))
                    off.append((float(p[6]), float(p[7]), float(p[8])))
                else:
                    i = int(p[0])
                    ref.append((i, i, i))
                    w.append((1.0, 0.0, 0.0))
                    off.append((0.0, 0.0, 0.0))
                continue
            if mode == "delete" and re.match(r"^\d", k):
                toks = s.replace("-", " - ").split()
                i = 0
                while i < len(toks):
                    if i + 2 < len(toks) and toks[i + 1] == "-":
                        d["delete"].extend(range(int(toks[i]), int(toks[i + 2]) + 1))
                        i += 3
                    else:
                        d["delete"].append(int(toks[i]))
                        i += 1
                continue
            mode = "head" if mode != "verts" else mode
            if k == "name":
                d["name"] = " ".join(p[1:])
            elif k == "obj_file":
                d["obj"] = p[1]
            elif k == "material":
                d["material"] = p[1]
            elif k in ("x_scale", "y_scale", "z_scale") and len(p) >= 4:
                d["scale"][k[0]] = (int(p[1]), int(p[2]), float(p[3]))
            elif k == "vertexboneweights_file":
                d["weights"] = p[1]
    d["ref"] = np.asarray(ref, dtype=np.int32)
    d["w"] = np.asarray(w, dtype=np.float32)
    d["off"] = np.asarray(off, dtype=np.float32)
    d["delete"] = np.asarray(sorted(set(d["delete"])), dtype=np.int32)
    return d


def asset(path):
    path = Path(path)
    a = dict(_cached(path, _parse_mhclo))
    a["dir"] = path.parent
    a["mesh"] = obj(path.parent / a["obj"])
    return a


def find_asset(kind, name):
    """Berkas .mhclo/.proxy aset `name` di aset/<kind>/<name>/ (None kalau tidak ada)."""
    d = ASET / kind / name
    for ext in ("*.mhclo", "*.proxy"):
        hit = sorted(d.glob(ext))
        if hit:
            return hit[0]
    return None


def fit(a, v):
    """Posisi titik aset di badan yang sudah dibentuk `v` (aturan MakeHuman: 3 titik acuan + geseran berskala)."""
    ref, w, off = a["ref"], a["w"], a["off"]
    n = min(len(ref), len(a["mesh"]["v"]))
    ref, w, off = ref[:n], w[:n], off[:n]
    pos = (v[ref] * w[:, :, None]).sum(1)
    sc = {}
    for ax, col in (("x", 0), ("y", 2), ("z", 1)):   # sumbu MakeHuman -> kolom Blender
        if ax in a["scale"]:
            i, j, den = a["scale"][ax]
            sc[ax] = abs(float(v[i, col] - v[j, col])) / max(den, 1e-6)
        else:
            sc[ax] = SKALA
    pos = pos + np.stack([off[:, 0] * sc["x"], -off[:, 2] * sc["z"], off[:, 1] * sc["y"]], axis=1)
    return pos.astype(np.float32)


def fit_weights(a, W):
    ref, w = a["ref"], a["w"]
    n = min(len(ref), len(a["mesh"]["v"]))
    out = (W[ref[:n]] * w[:n, :, None]).sum(1)
    return np.maximum(out, 0.0)


def fit_delta(a, delta):
    """Pergeseran (mis. ekspresi wajah) badan dasar -> pergeseran titik aset yang menempel di sana."""
    ref, w = a["ref"], a["w"]
    n = min(len(ref), len(a["mesh"]["v"]))
    return (delta[ref[:n]] * w[:n, :, None]).sum(1)


def mhmat(path):
    out = dict(dir=Path(path).parent, diffuse=None, normal=None, color=(1.0, 1.0, 1.0), transparent=False)
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for ln in lines:
        p = ln.strip().split()
        if len(p) < 2:
            continue
        if p[0] == "diffuseTexture":
            out["diffuse"] = out["dir"] / p[1]
        elif p[0] == "normalmapTexture":
            out["normal"] = out["dir"] / p[1]
        elif p[0] == "diffuseColor" and len(p) >= 4:
            out["color"] = tuple(float(x) for x in p[1:4])
        elif p[0] == "transparent":
            out["transparent"] = p[1].lower() == "true"
    return out


def image(path, non_color=False):
    path = Path(path)
    key = ("img", str(path), non_color)
    if key not in _MEM:
        img = bpy.data.images.load(str(path), check_existing=True)
        if non_color:
            img.colorspace_settings.name = "Non-Color"
        _MEM[key] = img
    return _MEM[key]


# ------------------------------------------------------------------ bagian mesh & perakitan
class Part:
    """Satu bagian tokoh (badan, mata, rambut, baju ...): titik, sisi, UV per sudut, bahan, bobot tulang."""

    def __init__(self, name, v, faces, uv, mat, W, keys=None, smooth=True):
        self.name, self.v, self.faces, self.uv, self.mat, self.W = name, v, faces, uv, mat, W
        self.keys = keys or {}
        self.smooth = smooth


def part_from_asset(name, a, v, W, mat, keys=None):
    m = a["mesh"]
    pos = fit(a, v)
    n = len(pos)
    faces = [f for f in m["faces"] if max(f) < n]
    uv = np.concatenate([m["uv"][list(t)] for f, t in zip(m["faces"], m["fuv"]) if max(f) < n]) if faces else np.zeros((0, 2))
    kd = {k: fit_delta(a, d) for k, d in (keys or {}).items()}
    return Part(name, pos, faces, uv, mat, fit_weights(a, W), kd)


def part_from_base(name, v, W, mat, face_ok, keys=None, uv=True):
    """Bagian dari sisi-sisi badan dasar yang lolos `face_ok(indeks_sisi)` (titik dipadatkan ulang)."""
    b = base()
    sel = [i for i in range(len(b["faces"])) if face_ok(i)]
    used = np.unique(np.concatenate([np.asarray(b["faces"][i]) for i in sel])) if sel else np.zeros(0, np.int64)
    remap = -np.ones(len(v), dtype=np.int64)
    remap[used] = np.arange(len(used))
    faces = [tuple(int(remap[j]) for j in b["faces"][i]) for i in sel]
    uvs = np.concatenate([b["uv"][list(b["fuv"][i])] for i in sel]) if (sel and uv) else np.zeros((sum(len(f) for f in faces), 2))
    kd = {k: d[used] for k, d in (keys or {}).items()}
    p = Part(name, v[used].copy(), faces, uvs, mat, W[used].copy(), kd)
    p.src = used
    return p


def assemble(name, parts, arm, coll, key_names=()):
    """Gabungkan semua bagian menjadi SATU mesh berkerangka (1 objek per tokoh = ringan dianimasikan)."""
    rd = rig_def()
    verts, faces, uvs, midx, smooth = [], [], [], [], []
    mats, base_i = [], 0
    spans = []
    for p in parts:
        if p.mat not in mats:
            mats.append(p.mat)
        mi = mats.index(p.mat)
        verts.append(np.asarray(p.v, dtype=np.float32))
        faces.extend(tuple(i + base_i for i in f) for f in p.faces)
        uvs.append(np.asarray(p.uv, dtype=np.float32).reshape(-1, 2))
        midx.extend([mi] * len(p.faces))
        smooth.extend([p.smooth] * len(p.faces))
        spans.append((base_i, base_i + len(p.v), p))
        base_i += len(p.v)
    V = np.concatenate(verts)
    me = bpy.data.meshes.new(name)
    me.from_pydata(V.tolist(), [], faces)
    for m in mats:
        me.materials.append(m)
    me.polygons.foreach_set("material_index", midx)
    me.polygons.foreach_set("use_smooth", smooth)
    uvl = me.uv_layers.new(name="UV")
    flat = np.concatenate(uvs).ravel()
    if len(flat) == len(uvl.data) * 2:
        uvl.data.foreach_set("uv", flat)
    me.update()
    ob = bpy.data.objects.new(name, me)
    coll.objects.link(ob)
    # bobot tulang (maks 4 tulang per titik)
    vgs = [ob.vertex_groups.new(name=bn) for bn, _p in rd["order"]]
    for a, b, p in spans:
        W = np.asarray(p.W, dtype=np.float32)
        if W.shape[1] > 4:
            thr = np.partition(W, -4, axis=1)[:, -4][:, None]
            W = np.where(W >= thr, W, 0.0)
        W = W / np.maximum(W.sum(1, keepdims=True), 1e-6)
        rows, cols = np.nonzero(W > 0.004)
        vals = W[rows, cols]
        for r, c, val in zip((rows + a).tolist(), cols.tolist(), vals.tolist()):
            vgs[c].add((r,), val, "REPLACE")
    if key_names:
        ob.shape_key_add(name="Basis")
        for kn in key_names:
            sk = ob.shape_key_add(name=kn)
            co = V.copy()
            for a, b, p in spans:
                d = p.keys.get(kn)
                if d is not None:
                    co[a:b] += d
            sk.data.foreach_set("co", co.ravel())
            sk.value = 0.0
    mod = ob.modifiers.new("Rangka", "ARMATURE")
    mod.object = arm
    ob.parent = arm
    return ob
