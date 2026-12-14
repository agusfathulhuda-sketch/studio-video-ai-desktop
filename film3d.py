"""Film 3D lengkap dari sebuah cerita: naskah (Claude) + suara (ElevenLabs) + render (Blender) + teks.

  .venv\\Scripts\\python film3d.py NAMA "cerita / topik / bahan" [--detik 40] [--kualitas cepat|standar|tinggi]
                                     [--mendatar]   layar 16:9 untuk YouTube (bawaan: tegak 9:16)
  --detik 120 sampai 600 = video panjang (2-10 menit): naskahnya ditulis per bab.

Hasil di studio3d/out/film_NAMA/. Menjalankan ulang perintah yang sama MELANJUTKAN (naskah, suara, dan adegan
yang sudah jadi tidak dibuat ulang). Hapus foldernya untuk mengulang dari nol.

  .venv\\Scripts\\python film3d.py NAMA --render-ulang      render ulang semua adegan (naskah & suara tetap)
  .venv\\Scripts\\python film3d.py NAMA --tata-ulang        Claude memeriksa & menata ulang adegan dengan mesin terbaru
                                                           (narasi & suara tetap, tanpa biaya suara), lalu render ulang

Film yang sama juga tampil di aplikasi (menu "Film 3D"). Di sana tata ulang dijalankan berdasarkan CATATANMU setelah
menonton hasilnya, dan hanya adegan yang berubah yang dirender ulang.
"""
import argparse
import sys

from agents import blender_agent as B
from agents import director3d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("nama")
    ap.add_argument("cerita", nargs="?", default="")
    ap.add_argument("--detik", type=int, default=40)
    ap.add_argument("--kualitas", default="standar")
    ap.add_argument("--mendatar", action="store_true", help="layar mendatar 16:9 (YouTube); bawaan tegak 9:16")
    ap.add_argument("--latar", type=int, default=0,
                    help="jumlah latar (lokasi) minimal untuk film baru; 0 = Claude yang menentukan")
    ap.add_argument("--suara", default="", help="voice ID ElevenLabs (kosong = suara default)")
    ap.add_argument("--render-ulang", action="store_true", help="render ulang semua adegan film yang sudah ada")
    ap.add_argument("--tata-ulang", action="store_true",
                    help="periksa & tata ulang adegan film yang sudah ada (narasi & suara tetap), lalu render ulang")
    a = ap.parse_args()
    if not B.find_blender():
        sys.exit("Blender belum ada di folder 'blender' proyek ini.")
    out = B.OUT_DIR / f"film_{B._slug(a.nama)}"
    log = lambda s: print(s, flush=True)  # noqa: E731
    exists = (out / "naskah.json").exists()
    if (a.render_ulang or a.tata_ulang) and not exists:
        sys.exit(f"Film '{a.nama}' belum ada ({out}).")
    if not exists and not a.cerita:
        sys.exit("Tulis ceritanya: film3d.py NAMA \"cerita / topik / bahan\"")
    if a.tata_ulang:
        director3d.restage(out, log)
    elif a.render_ulang:
        for d in out.glob("adegan_*"):
            (d / "selesai").unlink(missing_ok=True)
    director3d.make(a.cerita, out, a.detik, voice=a.suara, quality=a.kualitas, log=log,
                    fmt="mendatar" if a.mendatar else "tegak", sets=a.latar)


if __name__ == "__main__":
    main()
