"""Dijalankan DI DALAM Blender: model 3D .glb (glTF biner) milik pengguna -> berkas .blend, supaya bisa dipakai film
seperti aset Blender lain (lalu diperiksa periksa_aset.py dan dipasang aset.py).

  blender -b --factory-startup --disable-autoexec --python-exit-code 1 -P ubah_glb.py -- <model.glb> <hasil.blend> <laporan.json>

Modelnya dibuka dengan pengimpor glTF bawaan Blender dan disimpan APA ADANYA: bentuk, bahan, tekstur, ukuran, dan
gerakannya tidak diubah; gambar teksturnya dikemas ke dalam berkas .blend. Arah mengikuti aturan glTF: depan model
(+Z glTF) menjadi depan aset di film (-Y Blender), sumbu tegak (+Y glTF) menjadi Z. Berkas .glb-nya hanya dibaca.

Laporan (JSON): {"ok": true} atau {"ok": false, "pesan": "alasan yang bisa dibaca pengguna"}
"""
import json
import os
import sys
from pathlib import Path

import bpy

ARGS = sys.argv[sys.argv.index("--") + 1:]
SUMBER, HASIL, LAPORAN = Path(ARGS[0]), Path(ARGS[1]), Path(ARGS[2])


def selesai(data: dict) -> None:
    tmp = LAPORAN.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, LAPORAN)
    print("UBAH_GLB", "ok" if data.get("ok") else "tolak: " + str(data.get("pesan")))
    sys.stdout.flush()
    sys.exit(0)


def tolak(pesan: str) -> None:
    selesai({"ok": False, "pesan": pesan})


def impor() -> None:
    try:        # tanpa bola bantu bentuk tulang (bukan bagian model)
        bpy.ops.import_scene.gltf(filepath=str(SUMBER), disable_bone_shape=True)
    except TypeError:
        bpy.ops.import_scene.gltf(filepath=str(SUMBER))


def gambar_kosong() -> list[str]:
    """Tekstur yang dipakai bahan model tetapi isinya tidak ada (berkas gambar di luar .glb, atau jenis gambar yang
    tidak dikenal Blender)."""
    kosong = []
    for img in bpy.data.images:
        if img.source not in ("FILE", "SEQUENCE", "MOVIE") or not img.users:
            continue
        ada = img.packed_file is not None
        if not ada:
            try:
                img.pack()
                ada = img.packed_file is not None
            except RuntimeError:
                ada = False
        if not ada or not (img.size[0] and img.size[1]):
            kosong.append(img.name)
    return kosong


try:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if not hasattr(bpy.ops.import_scene, "gltf"):
        import addon_utils
        addon_utils.enable("io_scene_gltf2")
    try:
        impor()
    except Exception as e:  # noqa: BLE001 - berkas rusak / fitur glTF yang tidak dikenal: alasan untuk pengguna
        tolak("model .glb ini tidak bisa dibuka (berkasnya rusak, atau memakai fitur glTF yang belum didukung): "
              + " ".join(str(e).split())[:160])
    if not any(o.type == "MESH" for o in bpy.context.scene.objects):
        tolak("model .glb ini tidak berisi bentuk 3D apa pun")
    hilang = gambar_kosong()
    if hilang:
        tolak("Gambar tekstur model ini tidak ikut di dalam berkas .glb-nya (" + ", ".join(hilang[:4]) + "). Ekspor "
              "ulang modelnya sebagai .glb dengan tekstur tertanam (PNG/JPEG), lalu unggah lagi.")
    try:
        bpy.ops.file.pack_all()
    except RuntimeError:
        pass
    bpy.ops.wm.save_as_mainfile(filepath=str(HASIL), compress=True, check_existing=False)
    selesai({"ok": True})
except SystemExit:
    raise
except Exception as e:  # noqa: BLE001
    tolak("model .glb ini tidak bisa diubah menjadi aset film: " + " ".join(str(e).split())[:160])
