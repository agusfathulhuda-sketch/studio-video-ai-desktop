"""Dijalankan DI DALAM Blender: memeriksa berkas .blend milik pengguna sebelum dipakai di film.

  blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P periksa_aset.py -- <aset.blend> <hasil.json> <cuplikan.jpg> [<folder putar> <jumlah>]

Dua isian terakhir (opsional) = pratinjau untuk pengguna: aset dirender dari <jumlah> arah mengelilinginya
(putar_00.jpg = arah yang sama dengan cuplikan, yaitu seperti dilihat kamera film pada `putar` 0; berikutnya asetnya
seolah diputar di depan kamera) supaya di formulir bisa dilihat dari semua sisi sebelum dipakai.

Hasil (JSON):
  {"ok": true, "objek": [...], "kotak": [[x0,y0,z0],[x1,y1,z1]], "ukuran": [lebar, dalam, tinggi] (meter),
   "segitiga": n, "fps": n, "tulang": bool, "animasi": [{"nama", "detik"}], "diam": nama, "jalan": nama,
   "bergerak": n, "versi": "4.5", "catatan": [...]}
  {"ok": false, "pesan": "alasan yang bisa dibaca pengguna"}

Berkasnya hanya DIBACA: tidak pernah disimpan ulang, dan kode Python di dalamnya tidak dijalankan.
"""
import json
import math
import os
import sys
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aset as A  # noqa: E402

ARGS = sys.argv[sys.argv.index("--") + 1:]
SUMBER, HASIL, CUPLIKAN = Path(ARGS[0]), Path(ARGS[1]), Path(ARGS[2])
PUTAR = Path(ARGS[3]) if len(ARGS) >= 5 else None                      # folder gambar putar (pratinjau), atau None
N_PUTAR = min(max(int(ARGS[4]), 2), 36) if len(ARGS) >= 5 and ARGS[4].isdigit() else 0
PUTAR_PX = 420
SEGITIGA_MAKS = 5_000_000
SEGITIGA_BERAT = 1_500_000
OBJEK_MAKS = 4000


def selesai(data: dict) -> None:
    tmp = HASIL.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, HASIL)
    print("PERIKSA_ASET", "ok" if data.get("ok") else "tolak: " + str(data.get("pesan")))
    sys.stdout.flush()
    sys.exit(0)


def tolak(pesan: str) -> None:
    selesai({"ok": False, "pesan": pesan})


def versi(v) -> str:
    return ".".join(str(int(x)) for x in tuple(v)[:2])


def terhubung(objs: list) -> list[str]:
    """Nama berkas .blend lain yang dipakai aset ini (linked library): tidak ikut terunggah."""
    names = []

    def cek(idb):
        lib = getattr(idb, "library", None) if idb is not None else None
        if lib is not None:
            nm = os.path.basename((lib.filepath or lib.name).replace("\\", "/")) or lib.name
            if nm not in names:
                names.append(nm)

    for o in objs:
        cek(o)
        cek(o.data)
        cek(o.instance_collection if o.type == "EMPTY" else None)
        for s in getattr(o, "material_slots", []):
            cek(s.material)
    return names


def tampakkan(scene, objs: list) -> None:
    """Yang dirender tetapi disembunyikan di layar kerja ikut dihitung dan ikut tampak di cuplikan
    (hanya di memori; berkasnya tidak disimpan)."""
    def turun(lc):
        try:
            lc.hide_viewport = False
            lc.collection.hide_viewport = False
        except (AttributeError, RuntimeError):
            pass
        for ch in lc.children:
            turun(ch)

    turun(bpy.context.view_layer.layer_collection)
    for o in objs:
        try:
            o.hide_viewport = False
            o.hide_set(False)
        except (AttributeError, RuntimeError):
            pass
    bpy.context.view_layer.update()


def cuplikan(scene, objs: list, mn: Vector, mx: Vector) -> bool:
    """Gambar aset seperti dilihat kamera film pada putar 0 (kamera di sisi -Y, sedikit dari kanan-atas)."""
    for o in scene.objects:
        if o.type in A.BUKAN:
            o.hide_render = True
    for eng in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        try:
            scene.render.engine = eng
            break
        except TypeError:
            continue
    try:
        scene.eevee.taa_render_samples = 16
    except AttributeError:
        pass
    w = bpy.data.worlds.new("cuplikan")
    w.use_nodes = True
    bg = w.node_tree.nodes.get("Background")
    if bg is not None:
        bg.inputs["Color"].default_value = (0.42, 0.44, 0.47, 1)
        bg.inputs["Strength"].default_value = 1.0
    scene.world = w
    try:
        bpy.context.view_layer.material_override = None
    except AttributeError:
        pass
    scene.use_nodes = False
    r = scene.render
    r.use_compositing = False
    r.use_sequencer = False
    r.use_border = False
    r.use_motion_blur = False
    r.film_transparent = False
    r.resolution_x = r.resolution_y = 640
    r.resolution_percentage = 100
    r.pixel_aspect_x = r.pixel_aspect_y = 1.0
    r.use_multiview = False
    for vt, look in (("Standard", "None"),):
        try:
            scene.view_settings.view_transform = vt
            scene.view_settings.look = look
        except TypeError:
            pass
    scene.view_settings.exposure, scene.view_settings.gamma = 0.0, 1.0
    r.image_settings.file_format = "JPEG"
    r.image_settings.color_mode = "RGB"
    r.image_settings.quality = 88
    pusat = (mn + mx) / 2
    jari = max((mx - mn).length / 2, 1e-4)
    sun_data = bpy.data.lights.new("cuplikan", "SUN")
    sun_data.energy = 3.2
    sun = bpy.data.objects.new("cuplikan.lampu", sun_data)
    scene.collection.objects.link(sun)
    sun.rotation_euler = (math.radians(52), 0.0, math.radians(-32))
    cam_data = bpy.data.cameras.new("cuplikan")
    cam_data.lens, cam_data.sensor_width, cam_data.sensor_fit = 60.0, 36.0, "HORIZONTAL"
    cam = bpy.data.objects.new("cuplikan.kamera", cam_data)
    scene.collection.objects.link(cam)
    az, el = math.radians(24), math.radians(11)
    jarak = jari / math.sin(math.atan(18.0 / 60.0)) * 1.08
    arah = Vector((math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el)))
    cam.location = pusat + arah * jarak
    cam.rotation_euler = (pusat - cam.location).to_track_quat("-Z", "Y").to_euler()
    cam_data.clip_start, cam_data.clip_end = max(jarak / 500, 1e-4), jarak * 6 + jari * 4
    scene.camera = cam
    r.filepath = str(CUPLIKAN)
    try:
        bpy.ops.render.render(write_still=True)
    except RuntimeError as e:
        print("CUPLIKAN_GAGAL", repr(e))
        return False
    if PUTAR is not None and N_PUTAR:
        putar(scene, cam, sun, pusat)
    return CUPLIKAN.is_file() and CUPLIKAN.stat().st_size > 500


def putar(scene, cam, sun, pusat: Vector) -> int:
    """Gambar pratinjau dari N_PUTAR arah: kamera dan lampunya mengelilingi aset (sama dengan asetnya berputar di depan
    kamera dan lampu yang diam, seperti aksi `putar` di film). Gambar ke-0 = arah cuplikan. -> jumlah gambar jadi."""
    poros = bpy.data.objects.new("cuplikan.poros", None)
    scene.collection.objects.link(poros)
    poros.location = pusat
    bpy.context.view_layer.update()
    for o in (cam, sun):
        dunia = o.matrix_world.copy()
        o.parent = poros
        o.matrix_parent_inverse = poros.matrix_world.inverted()
        o.matrix_world = dunia
    r = scene.render
    r.resolution_x = r.resolution_y = PUTAR_PX
    r.image_settings.quality = 84
    try:
        scene.eevee.taa_render_samples = 8
    except AttributeError:
        pass
    PUTAR.mkdir(parents=True, exist_ok=True)
    jadi = 0
    for i in range(N_PUTAR):
        # aset berputar +i/N putaran (depannya bergeser ke kanan layar) = kamera mengelilinginya ke arah sebaliknya
        poros.rotation_euler = (0.0, 0.0, -2 * math.pi * i / N_PUTAR)
        r.filepath = str(PUTAR / f"putar_{i:02d}.jpg")
        try:
            bpy.ops.render.render(write_still=True)
            jadi += 1
        except RuntimeError as e:
            print("PUTAR_GAGAL", i, repr(e))
            break
    return jadi


def main() -> None:
    A.tanpa_skrip()
    if not SUMBER.is_file():
        tolak("Berkasnya tidak ditemukan.")
    try:
        bpy.ops.wm.open_mainfile(filepath=str(SUMBER), load_ui=False, use_scripts=False)
    except RuntimeError as e:
        teks = str(e).lower()
        if "newer" in teks or "version" in teks:
            tolak(f"Berkas ini disimpan dengan Blender yang lebih baru daripada Blender di program ini ({versi(bpy.app.version)}). "
                  "Simpan ulang dari Blender 4.5 atau yang lebih lama, lalu unggah lagi.")
        tolak("Berkas ini tidak bisa dibuka sebagai berkas Blender (.blend). Pastikan berkasnya utuh dan disimpan dari Blender.")
    if not bpy.data.filepath or Path(bpy.data.filepath).resolve() != SUMBER.resolve():
        tolak("Berkas ini tidak bisa dibuka sebagai berkas Blender (.blend). Pastikan berkasnya utuh dan disimpan dari Blender.")
    A.tanpa_skrip()
    scene = bpy.context.scene or (bpy.data.scenes[0] if bpy.data.scenes else None)
    if scene is None:
        tolak("Berkas ini tidak berisi adegan.")
    catatan = []
    v_berkas, v_kita = tuple(bpy.data.version)[:2], tuple(bpy.app.version)[:2]
    if v_berkas > v_kita:
        catatan.append(f"Berkas disimpan dengan Blender {versi(bpy.data.version)}, lebih baru daripada Blender di program ini "
                       f"({versi(bpy.app.version)}): periksa gambar cuplikannya; kalau ada yang hilang, simpan ulang dari Blender 4.5.")
    objs = A.pilih(scene)
    if len(objs) > OBJEK_MAKS:
        tolak(f"Isi berkas terlalu banyak ({len(objs)} objek). Simpan hanya aset yang mau dipakai ke berkas tersendiri.")
    if not any(A.berbentuk(o) for o in objs):
        ada_lain = any(o.library is not None for o in scene.objects)
        tolak("Tidak ada benda yang bisa dirender di berkas ini" + (" (isinya menunjuk ke berkas .blend lain)." if ada_lain else
              ". Pastikan asetnya ada di adegan yang aktif dan tidak disembunyikan dari render (ikon kamera)."))
    lain = terhubung(objs) + [os.path.basename((o.library.filepath or "").replace("\\", "/")) or o.name
                              for o in scene.objects if o.library is not None and not o.hide_render and o.type not in A.BUKAN]
    lain = list(dict.fromkeys(n for n in lain if n))
    if lain:
        tolak("Aset ini mengambil isi dari berkas .blend lain yang tidak ikut terunggah (" + ", ".join(lain[:4]) +
              "). Di Blender: Object → Relations → Make Local → All, simpan, lalu unggah lagi.")
    hilang = A.gambar_hilang(objs)
    if hilang:
        tolak("Gambar tekstur aset ini tidak tersimpan di dalam berkasnya (" + ", ".join(hilang[:5]) +
              (", …" if len(hilang) > 5 else "") + "). Di Blender: File → External Data → Pack Resources, simpan, lalu unggah lagi.")
    tampakkan(scene, objs)
    mn, mx, tris = A.kotak_dunia(objs)
    ukuran = [mx[i] - mn[i] for i in range(3)]
    if min(mx[i] - mn[i] for i in range(3)) < -1e-9 or max(ukuran) < 1e-6 or not all(math.isfinite(v) for v in (*mn, *mx)):
        tolak("Ukuran aset tidak bisa dibaca (bentuknya kosong).")
    if ukuran[2] < 1e-5:
        tolak("Aset ini tidak punya tinggi (rata dengan lantai). Di Blender sumbu tegak adalah Z: pastikan asetnya berdiri ke arah Z.")
    if tris > SEGITIGA_MAKS:
        tolak(f"Aset ini terlalu berat ({tris:,} segitiga; batasnya {SEGITIGA_MAKS:,}). Kurangi kerapatannya (Decimate) lalu unggah lagi."
              .replace(",", "."))
    if tris > SEGITIGA_BERAT:
        catatan.append(f"Aset ini berat ({tris:,} segitiga): render adegan yang memakainya akan lebih lama.".replace(",", "."))
    fps = float(scene.render.fps) / max(float(scene.render.fps_base), 1e-6)
    gerak = A.daftar_gerakan(objs, fps)
    data = {"ok": True, "objek": [o.name for o in objs],
            "kotak": [[round(v, 6) for v in mn], [round(v, 6) for v in mx]],
            "ukuran": [round(v, 5) for v in ukuran], "segitiga": int(tris), "fps": round(fps, 3),
            "versi": versi(bpy.data.version), "catatan": catatan, **gerak}
    try:
        data["cuplikan"] = bool(cuplikan(scene, objs, mn, mx))
    except Exception as e:  # noqa: BLE001 - cuplikan hanya untuk dilihat; asetnya tetap bisa dipakai
        print("CUPLIKAN_GAGAL", repr(e))
        data["cuplikan"] = False
    selesai(data)


main()
