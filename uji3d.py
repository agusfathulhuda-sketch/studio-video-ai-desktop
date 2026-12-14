"""Uji coba mesin 3D (Blender) — tanpa gambar AI, tanpa biaya.

  .venv\\Scripts\\python uji3d.py                     render adegan uji coba (kualitas penuh 1080x1920)
  .venv\\Scripts\\python uji3d.py --preview           render cepat (setengah resolusi)
  .venv\\Scripts\\python uji3d.py --adegan NAMA       render studio3d/scenes/NAMA.json
  .venv\\Scripts\\python uji3d.py --pamer raka        video pameran tokoh yang sudah ada
  .venv\\Scripts\\python uji3d.py --karakter "nenek penjual jamu berkebaya ungu"
                                                     Claude mendesain tokoh baru + video pamerannya
  .venv\\Scripts\\python uji3d.py --benda "kapal layar kayu"
                                                     Claude merancang benda baru + video pamerannya
  .venv\\Scripts\\python uji3d.py --daftar            daftar tokoh

Benda yang disebut di adegan tetapi belum ada di koleksi otomatis dirancang Claude saat render.

Hasil video: studio3d/out/<nama>/<nama>.mp4
"""
import argparse
import json
import sys

from agents import blender_agent as B


def _bar(i, n):
    w = 30
    k = int(w * i / max(n, 1))
    print(f"\r  render [{'#' * k}{'.' * (w - k)}] {i}/{n} frame", end="", flush=True)


def run(scene: dict, preview: bool):
    out = B.OUT_DIR / scene["id"]
    print(f"Merender '{scene['id']}' ({scene.get('durasi')} dtk, {scene.get('fps', 24)} fps)"
          f"{' — mode cepat' if preview else ''} ...")
    res = B.render(scene, out, preview=preview, progress=_bar, log=lambda s: print("\n  " + s))
    print(f"\nSelesai: {res['video']}")
    print(f"  {res['frames']} frame dalam {res['seconds']:.0f} dtk  (~{res['per_frame']:.2f} dtk/frame, "
          f"termasuk menyiapkan adegan)")
    est = res["per_frame"] * 60 * scene.get("fps", 24)
    print(f"  Perkiraan video 60 dtk dengan pengaturan ini: ~{est / 60:.0f} menit")


def main():
    ap = argparse.ArgumentParser(description="Uji coba mesin 3D")
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--adegan", default="uji_coba")
    ap.add_argument("--pamer")
    ap.add_argument("--karakter")
    ap.add_argument("--benda", help='rancang benda baru, mis. --benda "kapal layar kayu"')
    ap.add_argument("--daftar", action="store_true")
    a = ap.parse_args()
    if not B.find_blender():
        sys.exit("Blender belum ada di folder 'blender' proyek ini.")
    if a.daftar:
        for c in B.characters():
            print(f"- {c['id']:<16} {c.get('nama', '')}: {c.get('deskripsi', '')}")
        return
    if a.karakter:
        print("Claude sedang mendesain tokoh ...")
        spec = B.design_character(a.karakter)
        print(json.dumps(spec, ensure_ascii=False, indent=2))
        print(f"Tersimpan: {B.CHAR_DIR / (spec['id'] + '.json')}")
        run(B.showcase_scene(spec["id"]), a.preview)
        return
    if a.benda:
        print("Claude sedang merancang benda (lalu memeriksa hasil rendernya) ...")
        spec = B.design_prop(a.benda)
        print(f"Tersimpan: {B.PROP_DIR / (spec['id'] + '.json')}  ({len(spec['bagian'])} bagian) — "
              f"pakai di adegan dengan \"jenis\": \"{spec['id']}\"")
        run(B.prop_scene(spec["id"], spec), a.preview)
        return
    if a.pamer:
        run(B.showcase_scene(a.pamer), a.preview)
        return
    scene = json.loads((B.SCENE_DIR / f"{a.adegan}.json").read_text(encoding="utf-8"))
    run(scene, a.preview)


if __name__ == "__main__":
    main()
