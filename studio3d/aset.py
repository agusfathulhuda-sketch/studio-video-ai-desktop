"""Aset Blender milik pengguna (.blend buatan sendiri: produk, tokoh/maskot, benda) di dalam film.

Dipakai DI DALAM Blender oleh dua skrip:
- periksa_aset.py : memeriksa berkas yang diunggah (isi, ukuran, gerakan) dan membuat gambar cuplikannya;
- build.py        : memasang aset itu ke adegan film sebagai benda (lihat p_aset).

Aturannya sama dengan gambar milik pengguna: aset ditampilkan APA ADANYA. Bentuk, bahan, dan warnanya tidak diubah
dan tidak pernah dicerminkan; yang diatur hanya ukuran (seragam ke semua arah), letak, dan arah hadapnya. Kode Python
yang tersimpan di dalam berkas .blend tidak pernah dijalankan.
"""
import math
import re

import bpy
from mathutils import Matrix, Vector

BUKAN = {"CAMERA", "LIGHT", "LIGHT_PROBE", "SPEAKER"}          # tidak pernah ikut ke film
BENTUK = {"MESH", "CURVE", "SURFACE", "META", "FONT", "VOLUME", "POINTCLOUD", "CURVES", "GREASEPENCIL", "GPENCIL"}
JALAN = re.compile(r"jalan|walk|lari|run|langkah|step|jog", re.I)
DIAM = re.compile(r"diam|idle|berdiri|stand|napas|nafas|breath|rest|santai|tunggu|wait", re.I)
ANIMASI_MAKS = 16         # gerakan bernama terbanyak yang ditawarkan ke sutradara
BAUR = 5                  # frame peralihan antara dua gerakan


def tanpa_skrip() -> None:
    """Kode Python di dalam berkas .blend (driver, skrip otomatis) tidak dijalankan."""
    try:
        bpy.context.preferences.filepaths.use_scripts_auto_execute = False
    except AttributeError:
        pass


# ------------------------------------------------------------------ gerakan (action)
def kurva(act):
    """Semua kurva gerak sebuah action (bentuk berlapis Blender 4.4+ maupun bentuk lama)."""
    out = []
    try:
        for layer in act.layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    out.extend(bag.fcurves)
    except (AttributeError, TypeError):
        out = []
    if not out:
        try:
            out = list(act.fcurves)
        except (AttributeError, TypeError):
            out = []
    return out


def tulang_gerak(act) -> set:
    """Nama tulang yang digerakkan action ini (kosong = gerakan objek biasa, bukan rangka)."""
    names = set()
    for fc in kurva(act):
        m = re.match(r'pose\.bones\["((?:[^"\\]|\\.)*)"\]', fc.data_path or "")
        if m:
            names.add(m.group(1).replace('\\"', '"'))
    return names


def rentang(act) -> tuple[float, float]:
    """(frame awal, frame akhir) satu putaran gerakan."""
    try:
        a, b = act.frame_range
    except (AttributeError, TypeError, ValueError):
        a, b = 1.0, 1.0
    return float(a), float(b)


def _slot(strip, act, ob) -> None:
    """Blender 4.4+: action punya 'slot' per jenis datanya; strip harus menunjuk slot yang cocok dengan pemiliknya."""
    try:
        if strip.action_slot is not None:
            return
        slots = list(act.slots)
    except (AttributeError, TypeError):
        return
    tipe = getattr(ob, "id_type", "OBJECT")
    cocok = ([s for s in slots if getattr(s, "target_id_type", "") == tipe]
             or [s for s in slots if getattr(s, "target_id_type", "") == "UNSPECIFIED"] or slots)
    if cocok:
        try:
            strip.action_slot = cocok[0]
        except (AttributeError, TypeError, RuntimeError):
            pass


def lapis(ob, act, awal: float, akhir: float, skala: float, nama: str, dasar: bool) -> bool:
    """Putar action `act` berulang-ulang di objek `ob` dari frame `awal` sampai `akhir` (lapisan NLA baru di atas
    lapisan sebelumnya). dasar = lapisan terbawah (bertahan di luar rentangnya); selain itu membaur masuk dan keluar."""
    f0, f1 = rentang(act)
    panjang = (f1 - f0) * max(skala, 1e-3)
    if panjang < 0.5 or akhir - awal < 1:
        return False
    ad = ob.animation_data or ob.animation_data_create()
    tr = ad.nla_tracks.new()
    tr.name = nama
    try:
        st = tr.strips.new(act.name[:60], int(round(awal)), act)
    except RuntimeError:
        ad.nla_tracks.remove(tr)
        return False
    _slot(st, act, ob)
    st.action_frame_start, st.action_frame_end = f0, f1
    st.scale = max(skala, 1e-3)
    st.repeat = max(0.05, (akhir - awal) / panjang)
    st.blend_type = "REPLACE"
    st.extrapolation = "HOLD" if dasar else "NOTHING"
    st.use_auto_blend = False
    if not dasar:
        st.blend_in = st.blend_out = min(BAUR, max(0.0, (akhir - awal) / 3))
    return True


def gerakkan(baru: list, spec: dict, actions: dict, aksi: list, fps: float, nframes: int,
             awal=None, tinggi: float = 0.0) -> list[str]:
    """Hidupkan gerakan bawaan aset selama adegan (frame 1..nframes).

    - Tiap objek yang punya gerakan di berkasnya terus memutar gerakan itu berulang-ulang (kipas tetap berputar,
      maskot tetap bernapas), bukan hanya sekali lalu membeku.
    - Rangka (armature): gerakan "diam" sebagai dasar; selama asetnya berpindah tempat (`gerak`) dipakai gerakan
      "jalan" kalau ada; `animasi` memutar gerakan bernama pada waktunya.
    spec = keterangan aset dari periksa_aset (fps, diam, jalan, animasi); actions = {nama asli: action hasil muat};
    aksi = daftar aksi benda itu di adegan (waktu dalam detik); awal = titik [x, y] aset di awal adegan dan tinggi =
    tingginya di adegan (meter): dipakai supaya langkahnya mengikuti laju perpindahannya (pelan = langkah pelan).
    -> catatan untuk laporan."""
    notes = []
    skala = float(fps) / max(float(spec.get("fps") or fps), 1.0)
    aksi = sorted(aksi or [], key=lambda a: float(a.get("mulai", 0)))
    laju = {}       # id(aksi gerak) -> pengali kecepatan langkah (None = tidak benar-benar berpindah)
    pos = [float(awal[0]), float(awal[1])] if awal is not None and len(awal) >= 2 else None
    for a in aksi:
        ke = a.get("ke") or []
        if a.get("jenis") != "gerak" or len(ke) < 2:
            continue
        if pos is not None:
            jarak = math.hypot(float(ke[0]) - pos[0], float(ke[1]) - pos[1])
            lama = max(float(a.get("selesai", 0)) - float(a.get("mulai", 0)), 0.1)
            wajar = 0.9 * tinggi if tinggi > 0 else 0.0      # laju jalan santai ±0,9 x tinggi badan per detik
            laju[id(a)] = None if jarak < 0.15 else (min(1.7, max(0.6, jarak / lama / wajar)) if wajar > 0 else 1.0)
        pos = [float(ke[0]), float(ke[1])]
    for ob in baru:
        ad = ob.animation_data
        aktif = ad.action if ad else None
        if ob.type == "ARMATURE":
            tulang = {b.name for b in ob.data.bones}
            milik = {n: a for n, a in actions.items() if tulang_gerak(a) & tulang}
            diam = milik.get(spec.get("diam") or "") or (aktif if aktif is not None and tulang_gerak(aktif) & tulang else None)
            jalan = milik.get(spec.get("jalan") or "")
            if not (diam or jalan or milik):
                continue
            if ad:
                ad.action = None            # gerakan aktif akan mengalahkan lapisan NLA: pindahkan ke lapisan
            if diam:
                lapis(ob, diam, 1, nframes + 1, skala, "diam", True)
            for a in aksi or []:
                s, e = float(a.get("mulai", 0)) * fps + 1, float(a.get("selesai", 0)) * fps + 1
                if a.get("jenis") == "gerak" and jalan:
                    k = laju.get(id(a), 1.0)
                    if k is not None:
                        lapis(ob, jalan, s, e, skala / k, "jalan", False)
                elif a.get("jenis") == "animasi":
                    act = milik.get(str(a.get("nama") or ""))
                    if act is None:
                        notes.append(f"gerakan '{a.get('nama')}' tidak ada di aset ini")
                    else:
                        lapis(ob, act, s, e, skala, str(a.get("nama"))[:40], False)
        elif aktif is not None and ad:
            ad.action = None
            if not lapis(ob, aktif, 1, nframes + 1, skala, "bawaan", True):
                ad.action = aktif
        kunci = getattr(ob.data, "shape_keys", None) if ob.data is not None else None
        kad = kunci.animation_data if kunci is not None else None
        if kad is not None and kad.action is not None:      # gerakan bentuk (shape key): ikut berulang
            act = kad.action
            kad.action = None
            if not lapis(kunci, act, 1, nframes + 1, skala, "bawaan", True):
                kad.action = act
    return notes


# ------------------------------------------------------------------ memasang aset ke adegan (build.py)
def _tandai_asli(mats) -> None:
    """Gaya gambar berpascaolah: tandai bahan aset (AOV "asli" = 1) supaya kompositor mengembalikan pikselnya apa adanya."""
    for m in mats:
        try:
            if not m.use_nodes:
                warna = tuple(m.diffuse_color)
                logam, kasar = float(m.metallic), float(m.roughness)
                m.use_nodes = True
                b = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
                if b is not None:       # tampilannya dipertahankan: warna, kilap logam, dan kekasaran bahan polosnya
                    b.inputs["Base Color"].default_value = warna
                    b.inputs["Metallic"].default_value = logam
                    b.inputs["Roughness"].default_value = kasar
            nodes = m.node_tree.nodes
            if any(n.bl_idname == "ShaderNodeOutputAOV" and n.aov_name == "asli" for n in nodes):
                continue
            av = nodes.new("ShaderNodeOutputAOV")
            av.aov_name = "asli"
            av.inputs["Value"].default_value = 1.0
        except (AttributeError, KeyError, RuntimeError, TypeError):
            continue


def muat(spec: dict, nama: str, coll, tinggi: float, asli: bool = False):
    """Pasang aset ke adegan. -> (root, objek baru, {nama gerakan: action}).

    root = objek kosong di titik pusat adegan: alas aset tepat di z = 0, tengahnya di sumbu tegak root, tingginya
    `tinggi` meter. Seluruh isi berkas berada di bawah `.poros` (bertanda `_isi_aset`), tanpa diubah susunannya."""
    tanpa_skrip()
    lama_ob = {o.as_pointer() for o in bpy.data.objects}
    lama_mat = {m.as_pointer() for m in bpy.data.materials}
    mau = list(spec.get("objek") or [])
    perlu = {str(a.get("nama")) for a in spec.get("animasi") or []} | {str(spec.get("diam") or ""), str(spec.get("jalan") or "")}
    with bpy.data.libraries.load(str(spec["berkas"]), link=False) as (src, dst):
        dst.objects = [n for n in mau if n in src.objects]
        nama_aksi = [n for n in src.actions if n in perlu]
        dst.actions = list(nama_aksi)
    actions = {n: a for n, a in zip(nama_aksi, dst.actions) if a is not None}
    diminta = {o.as_pointer() for o in dst.objects if o is not None}
    baru = [o for o in bpy.data.objects if o.as_pointer() not in lama_ob]
    if not diminta:
        raise RuntimeError("isi aset tidak ditemukan di berkasnya")
    (mn, mx) = spec["kotak"]
    w, d, h = (float(mx[i]) - float(mn[i]) for i in range(3))
    k = float(tinggi) / max(h, 1e-6)
    root = bpy.data.objects.new(nama, None)
    root.empty_display_size = 0.1
    coll.objects.link(root)
    poros = bpy.data.objects.new(nama + ".poros", None)
    coll.objects.link(poros)
    poros.parent = root
    poros.location = (-(float(mn[0]) + float(mx[0])) / 2, -(float(mn[1]) + float(mx[1])) / 2, -float(mn[2]))
    poros["_isi_aset"] = 1
    for o in baru:
        lepas = not o.users_collection      # False = isi koleksi yang dipakai sebagai instans: dibiarkan di koleksinya
        if lepas:
            coll.objects.link(o)
            if o.parent is None:            # letak, putaran, dan gerakannya sendiri tetap; hanya diberi induk
                o.parent = poros
                o.matrix_parent_inverse = Matrix.Identity(4)
        if o.type in BUKAN or (lepas and o.as_pointer() not in diminta):
            o.hide_render = True            # kamera/lampu berkas, dan yang ikut hanya karena menjadi induk/acuan
    # kotak ukuran (tidak dirender): dipakai mesin film untuk tapak, jarak antarbenda, dan bingkai kamera
    me = bpy.data.meshes.new(nama + ".kotak")
    hx, hy = max(w, 1e-4) / 2, max(d, 1e-4) / 2
    verts = [(sx * hx, sy * hy, z) for z in (0.0, max(h, 1e-4)) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    me.from_pydata(verts, [], [(0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)])
    kotak = bpy.data.objects.new(nama + ".kotak", me)
    coll.objects.link(kotak)
    kotak.parent = root
    kotak.hide_render = True
    kotak.display_type = "BOUNDS"
    root.scale = (k, k, k)
    root["_dim"] = (max(math.hypot(hx, hy) * k * 0.85, 0.02), max(h * k, 0.02))
    if asli:
        mats = [m for m in bpy.data.materials if m.as_pointer() not in lama_mat]
        _tandai_asli(mats)
        polos = None
        for o in baru:                      # bagian tanpa bahan: beri bahan polos bertanda, supaya ikut dikembalikan
            if o.type == "MESH" and not any(s.material for s in o.material_slots):
                if polos is None:
                    polos = bpy.data.materials.new("aset polos")
                    polos.use_nodes = True
                    _tandai_asli([polos])
                o.data.materials.append(polos)
    return root, baru, actions


# ------------------------------------------------------------------ memeriksa berkas (periksa_aset.py)
def _koleksi_tampil(scene) -> set:
    """Penunjuk koleksi yang ikut dirender (tidak dikecualikan dari lapisan tampilan, tidak disembunyikan dari render)."""
    ok = set()

    def turun(lc, hidup):
        hidup = hidup and not lc.exclude and not lc.collection.hide_render
        if hidup:
            ok.add(lc.collection.as_pointer())
        for ch in lc.children:
            turun(ch, hidup)

    turun(bpy.context.view_layer.layer_collection if bpy.context.view_layer else scene.view_layers[0].layer_collection, True)
    return ok


def pilih(scene) -> list:
    """Objek yang ikut ke film: semua yang dirender di adegan aktif berkas itu, tanpa kamera dan lampu."""
    tampil = _koleksi_tampil(scene)
    out = []
    for o in scene.objects:
        if o.type in BUKAN or o.hide_render or o.library is not None:
            continue
        if not any(c.as_pointer() in tampil for c in o.users_collection):
            continue
        out.append(o)
    return out


def berbentuk(o) -> bool:
    return o.type in BENTUK or (o.type == "EMPTY" and o.instance_type == "COLLECTION" and o.instance_collection is not None)


def kotak_dunia(objs: list) -> tuple[Vector, Vector, int]:
    """Kotak pembatas (dunia) semua bentuk yang dirender + jumlah segitiganya."""
    ptr = {o.as_pointer() for o in objs}
    mn, mx, tris = Vector((1e18,) * 3), Vector((-1e18,) * 3), 0

    def luas(M, corners):
        for c in corners:
            p = M @ Vector(c)
            for i in range(3):
                mn[i], mx[i] = min(mn[i], p[i]), max(mx[i], p[i])

    dg = bpy.context.evaluated_depsgraph_get()
    terlihat = set()
    for inst in dg.object_instances:
        ob = inst.object
        asal = inst.parent.original if (inst.is_instance and inst.parent) else ob.original
        if asal.as_pointer() not in ptr or ob.type not in BENTUK:
            continue
        terlihat.add(asal.as_pointer())
        luas(inst.matrix_world.copy(), ob.bound_box)
        if ob.type == "MESH":
            try:
                ob.data.calc_loop_triangles()
                tris += len(ob.data.loop_triangles)
            except (AttributeError, RuntimeError):
                pass
    for o in objs:      # yang tidak dievaluasi (tersembunyi di layar kerja): pakai titik-titik bentuknya sendiri
        if o.as_pointer() in terlihat or o.type not in BENTUK:
            continue
        if o.type == "MESH" and len(o.data.vertices):
            import numpy as np
            co = np.empty(len(o.data.vertices) * 3, dtype=np.float32)
            o.data.vertices.foreach_get("co", co)
            co = co.reshape(-1, 3)
            a, b = co.min(axis=0), co.max(axis=0)
            luas(o.matrix_world.copy(), [(x, y, z) for x in (a[0], b[0]) for y in (a[1], b[1]) for z in (a[2], b[2])])
            tris += sum(max(len(p.vertices) - 2, 0) for p in o.data.polygons)
        elif o.type != "MESH":
            luas(o.matrix_world.copy(), o.bound_box)
    return mn, mx, tris


def gambar_hilang(objs: list) -> list[str]:
    """Gambar tekstur yang dipakai bahan aset tetapi tidak tersimpan di dalam berkas dan berkas luarnya tidak ada."""
    import os
    hilang, sudah = [], set()

    def pohon(nt):
        if nt is None or nt.as_pointer() in sudah:
            return
        sudah.add(nt.as_pointer())
        for n in nt.nodes:
            if n.type == "GROUP" and n.node_tree is not None:
                pohon(n.node_tree)
            img = getattr(n, "image", None)
            if img is None or img.packed_file is not None or img.source not in ("FILE", "SEQUENCE", "MOVIE"):
                continue
            path = bpy.path.abspath(img.filepath, library=img.library) if img.filepath else ""
            if not path or not os.path.isfile(path):
                nm = os.path.basename(img.filepath.replace("\\", "/")) or img.name
                if nm not in hilang:
                    hilang.append(nm)

    def bahan(o):
        for s in getattr(o, "material_slots", []):
            if s.material is not None and s.material.use_nodes:
                pohon(s.material.node_tree)

    for o in objs:
        bahan(o)
        if o.type == "EMPTY" and o.instance_collection is not None:
            for x in o.instance_collection.all_objects:
                bahan(x)
    return hilang


def daftar_gerakan(objs: list, fps: float) -> dict:
    """Gerakan yang bisa dipakai film. -> {"animasi": [{nama, detik}], "diam": nama, "jalan": nama, "tulang": bool,
    "bergerak": jumlah objek bukan rangka yang punya gerakan sendiri}"""
    rangka = [o for o in objs if o.type == "ARMATURE"]
    tulang = set()
    for o in rangka:
        tulang |= {b.name for b in o.data.bones}
    rows = []
    for act in bpy.data.actions:
        if act.library is not None or not (tulang_gerak(act) & tulang):
            continue
        f0, f1 = rentang(act)
        if f1 - f0 >= 2:
            rows.append({"nama": act.name, "detik": round((f1 - f0) / max(fps, 1.0), 2)})
    rows.sort(key=lambda r: r["nama"].lower())
    aktif = ""
    for o in rangka:
        a = o.animation_data.action if o.animation_data else None
        if a is not None and any(r["nama"] == a.name for r in rows):
            aktif = a.name
            break
    names = [r["nama"] for r in rows]
    jalan = next((n for n in names if JALAN.search(n)), "")
    diam = next((n for n in names if DIAM.search(n)), "") or (aktif if aktif != jalan else "")
    lain = sum(1 for o in objs if o.type != "ARMATURE" and o.animation_data and o.animation_data.action is not None)
    return {"animasi": rows[:ANIMASI_MAKS], "diam": diam, "jalan": jalan, "tulang": bool(rangka), "bergerak": lain}
