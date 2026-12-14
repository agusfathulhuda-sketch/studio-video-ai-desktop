"""Unduh data manusia realistis untuk Film 3D (sekali saja, ±330 MB) ke studio3d/manusia/.

  .venv\\Scripts\\python siapkan_manusia.py

Yang diunduh (keduanya gratis; isinya berlisensi CC0 = bebas dipakai, termasuk komersial):
  1. Data dasar MakeHuman dari paket "MPFB" di extensions.blender.org: bentuk badan, target (usia, kelamin, berat,
     ras, ekspresi wajah), kerangka. HANYA folder data yang diambil; kode pengayanya tidak dipasang dan tidak dipakai.
  2. "MakeHuman system assets": kulit, rambut, mata, alis, gigi, sepatu.

Tanpa data ini Film 3D tetap jalan, tetapi tokohnya memakai bentuk sederhana (bukan manusia realistis).
"""
import hashlib
import json
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "studio3d" / "manusia"
TMP = ROOT / "_unduhan"
UA = {"User-Agent": "Mozilla/5.0 (studio-video-ai)"}
MPFB_API = "https://extensions.blender.org/api/v1/extensions/"
MPFB_URL = ("https://extensions.blender.org/download/sha256:c075b3e9b94b8e5556a5f03f4653602d02ea306de08126e8f55ed6dee28a2dad/"
            "add-on-mpfb-v2.0.18.zip")
ASSET_URLS = [
    "https://files.makehumancommunity.org/asset_packs/makehuman_system_assets/makehuman_system_assets_cc0.zip",
    "https://files2.makehumancommunity.org/asset_packs/makehuman_system_assets/makehuman_system_assets_cc0.zip",
]
# bagian data dasar yang dipakai mesin (sisanya tidak perlu disalin)
BASE_KEEP = ("data/3dobjs/", "data/mesh_metadata/", "data/rigs/standard/rig.default.json",
             "data/rigs/standard/weights.default.json", "data/targets/macrodetails/", "data/targets/breast/",
             "data/targets/expression/")


def ready() -> bool:
    return (ROOT / "dasar" / "3dobjs" / "base.obj").exists() and (ROOT / "aset" / "skins").is_dir()


def download(url: str, dest: Path) -> None:
    print(f"  mengunduh {url.rsplit('/', 1)[-1]} ...", flush=True)
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as fh:
        total = int(r.headers.get("Content-Length") or 0)
        done, last = 0, -1
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            fh.write(chunk)
            done += len(chunk)
            pct = int(done * 100 / total) if total else -1
            if pct >= last + 10:
                last = pct
                print(f"    {done >> 20} MB" + (f" ({pct}%)" if total else ""), flush=True)


def safe_extract(zf: zipfile.ZipFile, member: zipfile.ZipInfo, target: Path) -> None:
    """Tulis satu isi zip ke `target` (jalur sudah ditentukan pemanggil: tidak bisa keluar dari folder tujuan)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with zf.open(member) as src, open(target, "wb") as dst:
        shutil.copyfileobj(src, dst)


def clean_parts(name: str):
    parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".")]
    if any(p == ".." or ":" in p for p in parts):
        return None
    return parts


def mpfb_archive() -> str:
    """Alamat paket MPFB terbaru dari daftar ekstensi resmi Blender (kalau gagal: versi yang sudah diuji)."""
    try:
        req = urllib.request.Request(MPFB_API, headers=UA)
        with urllib.request.urlopen(req, timeout=40) as r:
            for e in json.load(r).get("data", []):
                if e.get("id") == "mpfb" and str(e.get("archive_url", "")).startswith("https://extensions.blender.org/"):
                    return e["archive_url"]
    except Exception as e:   # tidak ada internet / format berubah
        print(f"  (daftar ekstensi tidak terbaca: {e}; memakai versi yang sudah diuji)")
    return MPFB_URL


def main() -> int:
    if ready() and "--ulang" not in sys.argv:
        print(f"Data manusia sudah ada di {ROOT}. (Pakai --ulang untuk mengunduh ulang.)")
        return 0
    TMP.mkdir(parents=True, exist_ok=True)
    print("1/2 Data dasar MakeHuman (±46 MB)")
    url = mpfb_archive()
    z1 = TMP / "mpfb.zip"
    download(url, z1)
    if "sha256:" in url:    # alamatnya memuat sidik jari berkas: cocokkan
        want = url.split("sha256:")[1].split("/")[0]
        got = hashlib.sha256(z1.read_bytes()).hexdigest()
        if want != got:
            print("  GAGAL: sidik jari berkas tidak cocok, unduhan rusak. Coba lagi.")
            return 1
    n = 0
    with zipfile.ZipFile(z1) as zf:
        for m in zf.infolist():
            if m.is_dir() or not m.filename.startswith(BASE_KEEP):
                continue
            parts = clean_parts(m.filename)
            if not parts:
                continue
            safe_extract(zf, m, ROOT / "dasar" / Path(*parts[1:]))
            n += 1
    print(f"  {n} berkas data disalin (kode pengaya tidak diambil).")

    print("2/2 Aset MakeHuman: kulit, rambut, mata, sepatu (±270 MB)")
    z2 = TMP / "aset.zip"
    err = None
    for u in ASSET_URLS:
        try:
            download(u, z2)
            err = None
            break
        except Exception as e:
            err = e
            print(f"  gagal dari sumber ini: {e}")
    if err is not None:
        print("  GAGAL mengunduh aset. Periksa internet lalu jalankan lagi.")
        return 1
    n = 0
    with zipfile.ZipFile(z2) as zf:
        for m in zf.infolist():
            if m.is_dir():
                continue
            parts = clean_parts(m.filename)
            if not parts:
                continue
            safe_extract(zf, m, ROOT / "aset" / Path(*parts))
            n += 1
    print(f"  {n} berkas aset disalin.")
    shutil.rmtree(TMP, ignore_errors=True)
    if not ready():
        print("GAGAL: data belum lengkap.")
        return 1
    print(f"Selesai. Data manusia siap di {ROOT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
