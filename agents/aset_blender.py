"""Aset 3D milik pengguna: berkas .blend buatan sendiri (produk, tokoh/maskot, benda) yang dipakai di Film 3D, atau
model .glb (glTF biner) yang lebih dulu diubah menjadi .blend apa adanya (studio3d/ubah_glb.py).

Berkas unggahan diperiksa oleh Blender di latar belakang (studio3d/periksa_aset.py): apa isinya, berapa ukurannya,
gerakan apa yang dibawanya, dan seperti apa rupanya (gambar cuplikan untuk Claude dan halaman film). Di film, asetnya
dipasang mesin 3D apa adanya (studio3d/aset.py, build.py: p_aset).

Keamanan: berkasnya hanya dibaca. Kode Python yang tersimpan di dalam .blend (skrip otomatis, driver) TIDAK
dijalankan: Blender dipanggil dengan --disable-autoexec dan berkas dibuka dengan use_scripts=False.
"""
import json
import subprocess
from pathlib import Path

from agents import blender_agent as B

SCRIPT = Path(__file__).resolve().parent.parent / "studio3d" / "periksa_aset.py"
GLB_SCRIPT = SCRIPT.with_name("ubah_glb.py")
EXT = {".blend", ".glb"}
GLB = {".glb"}                   # model glTF biner: diubah dulu menjadi .blend (ubah_glb), lalu diperiksa seperti biasa
MAKS_BYTE = 700 * 1024 ** 2      # berkas terbesar yang diterima
TIMEOUT = 300                    # detik: batas waktu memeriksa satu berkas
PERAN = {"benda": "Produk / benda — ditampilkan sebagai benda di adegan",
         "tokoh": "Tokoh / maskot — berdiri di adegan seperti tokoh"}
# tinggi di film (meter) yang masih wajar kalau diambil langsung dari ukuran di berkasnya
WAJAR = {"benda": (0.01, 60.0), "tokoh": (0.3, 3.0)}
BAWAAN = {"benda": 1.0, "tokoh": 1.45}


def ubah_glb(src: Path, dst: Path) -> None:
    """Model .glb milik pengguna -> berkas .blend di `dst`, apa adanya (lihat studio3d/ubah_glb.py). Berkas .glb-nya
    hanya dibaca. Model yang tidak bisa dipakai -> ValueError dengan alasan yang bisa dibaca pengguna."""
    src, dst = Path(src), Path(dst)
    try:
        with open(src, "rb") as fh:
            head = fh.read(12)
        size = src.stat().st_size
    except OSError:
        raise ValueError("berkasnya tidak bisa dibaca") from None
    if head[:4] != b"glTF":
        raise ValueError("ini bukan berkas model .glb (glTF biner)")
    if int.from_bytes(head[4:8], "little") != 2:
        raise ValueError("berkas .glb ini memakai glTF versi lama; ekspor ulang sebagai glTF 2.0 (.glb)")
    if size > MAKS_BYTE:
        raise ValueError(f"berkasnya terlalu besar ({size / 1048576:.0f} MB; batasnya {MAKS_BYTE // 1048576} MB)")
    exe = B.find_blender()
    if not exe:
        raise ValueError("Blender belum terpasang di program ini, jadi modelnya belum bisa dibuka")
    out = Path(str(dst) + ".json")
    out.unlink(missing_ok=True)
    dst.unlink(missing_ok=True)
    cmd = [exe, "-b", "--factory-startup", "--disable-autoexec", "--python-exit-code", "1", "-P", str(GLB_SCRIPT), "--",
           str(src), str(dst), str(out)]
    try:
        subprocess.run(cmd, capture_output=True, timeout=TIMEOUT, creationflags=B.NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise ValueError("membuka modelnya terlalu lama (modelnya terlalu berat)") from None
    except OSError:
        raise ValueError("Blender tidak bisa dijalankan untuk membuka model ini") from None
    try:
        data = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError("model .glb ini tidak bisa dibuka Blender (berkasnya rusak?)") from None
    finally:
        out.unlink(missing_ok=True)
    if not (isinstance(data, dict) and data.get("ok") and dst.is_file()):
        raise ValueError(str(data.get("pesan") or "model .glb ini tidak bisa dipakai") if isinstance(data, dict)
                         else "model .glb ini tidak bisa dipakai")


def periksa(path: Path, look: Path, putar: Path | None = None, arah: int = 0) -> dict:
    """Periksa satu berkas .blend dan buat gambar cuplikannya di `look`. Mengembalikan keterangan asetnya (lihat
    studio3d/periksa_aset.py). Berkas yang tidak bisa dipakai -> ValueError dengan alasan yang bisa dibaca pengguna.
    putar + arah (opsional) = folder untuk gambar pratinjau dari `arah` sisi mengelilingi aset (putar_NN.jpg)."""
    path, look = Path(path), Path(look)
    try:
        with open(path, "rb") as fh:
            head = fh.read(12)
        size = path.stat().st_size
    except OSError:
        raise ValueError("berkasnya tidak bisa dibaca") from None
    # berkas .blend: "BLENDER" di awal, atau terkompresi (gzip: Blender lama; zstd: Blender 3.0+)
    if not (head.startswith(b"BLENDER") or head.startswith(b"\x1f\x8b") or head.startswith(b"\x28\xb5\x2f\xfd")):
        raise ValueError("ini bukan berkas Blender (.blend)")
    if size > MAKS_BYTE:
        raise ValueError(f"berkasnya terlalu besar ({size / 1048576:.0f} MB; batasnya {MAKS_BYTE // 1048576} MB)")
    exe = B.find_blender()
    if not exe:
        raise ValueError("Blender belum terpasang di program ini, jadi asetnya belum bisa diperiksa")
    out = look.with_suffix(".json")
    out.unlink(missing_ok=True)
    cmd = [exe, "-b", "--factory-startup", "--disable-autoexec", "--python-exit-code", "1", "-P", str(SCRIPT), "--",
           str(path), str(out), str(look)]
    if putar is not None and arah > 1:
        cmd += [str(putar), str(int(arah))]
    try:
        subprocess.run(cmd, capture_output=True, timeout=TIMEOUT, creationflags=B.NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise ValueError("pemeriksaannya terlalu lama (asetnya terlalu berat)") from None
    except OSError:
        raise ValueError("Blender tidak bisa dijalankan untuk memeriksa aset ini") from None
    try:
        data = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError("berkasnya tidak bisa dibuka Blender (rusak, atau dari Blender yang jauh lebih baru)") from None
    finally:
        out.unlink(missing_ok=True)
    if not isinstance(data, dict) or not data.get("ok"):
        raise ValueError(str((data or {}).get("pesan") or "berkasnya tidak bisa dipakai") if isinstance(data, dict)
                         else "berkasnya tidak bisa dipakai")
    return data


def tinggi_film(info: dict, peran: str, isian) -> tuple[float, str]:
    """Tinggi aset di film pada skala 1 (meter) + keterangan untuk pengguna ("" kalau tidak ada yang perlu diketahui).
    isian = tinggi dalam cm yang diketik pengguna (kosong = pakai ukuran di berkasnya kalau masih wajar)."""
    peran = peran if peran in PERAN else "benda"
    asli = float(info["ukuran"][2])
    try:
        cm = float(str(isian or "").strip().replace(",", ".") or 0)
    except ValueError:
        cm = 0.0
    if cm > 0:
        return round(min(max(cm / 100.0, 0.01), 100.0), 4), ""
    lo, hi = WAJAR[peran]
    if lo <= asli <= hi:
        return round(asli, 4), ""
    pakai = BAWAAN[peran]
    return pakai, (f"Tinggi di berkasnya {asli:.4g} m, tampaknya bukan ukuran asli {'tokoh' if peran == 'tokoh' else 'benda'} "
                   f"ini; sutradara yang menentukan ukurannya di adegan (dari perkiraan {pakai:g} m). Isi \"Tinggi asli\" "
                   "saat mengunggah kalau mau memastikan ukurannya.")


def sumber_tinggi(info: dict, peran: str, isian) -> str:
    """Dari mana tinggi_film mengambil tingginya: "pengguna" (diketik), "berkas" (ukuran di berkasnya), atau "bawaan"
    (ukuran di berkasnya tidak wajar, jadi dipakai perkiraan). Sutradara diberi tahu, supaya tahu seberapa bisa
    dipercaya ukuran itu saat menentukan ukuran aset di adegan."""
    peran = peran if peran in PERAN else "benda"
    try:
        cm = float(str(isian or "").strip().replace(",", ".") or 0)
    except ValueError:
        cm = 0.0
    if cm > 0:
        return "pengguna"
    lo, hi = WAJAR[peran]
    return "berkas" if lo <= float(info["ukuran"][2]) <= hi else "bawaan"
