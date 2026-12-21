"""Film 3D di aplikasi (halaman /film3d): daftar film, pekerjaan di latar belakang, status, dan TATA ULANG
berdasarkan catatan penonton.

Satu film = satu folder studio3d/out/film_<id>/ — folder yang sama dengan buatan film3d.py, jadi film yang dibuat lewat
terminal ikut tampil di halaman. Berkas tambahan yang dipakai halaman:
  film.json      pengaturan saat film dibuat (cerita, durasi, bentuk layar, kualitas, suara)
  status.json    status pekerjaan terakhir (cadangan kalau server di-restart)
  riwayat.json   catatan tata ulang yang pernah diminta + ringkasan perubahan dari Claude
  versi_NN.mp4   video sebelum tata ulang / render ulang ke-NN (pembanding)
  youtube.json   status upload film ini ke YouTube (dari panel "Upload ke YouTube" di halaman film)
  gambar.json    gambar milik pengguna (foto produk, logo) yang ditampilkan di film: aset/foto_N.png
  video.json     klip video ASLI milik pengguna yang disisipkan di antara adegan animasi: aset/video_N.<ext>
  blend.json     aset Blender milik pengguna (.blend buatan sendiri: produk, tokoh/maskot) yang dipakai di adegan:
                 aset/blend_N.blend + gambar cuplikannya aset/blend_N_lihat.jpg
  bunyi.json     rencana efek suara tiap adegan (agents/bunyi.py); efek.wav + suara_efek.wav = hasil campurannya
Hanya SATU film yang diproses dalam satu waktu (Blender memakai seluruh prosesor).
"""
import hashlib
import os
import re
import shutil
import subprocess
import threading
import time
import traceback
from pathlib import Path

from agents import blender_agent as B
import pustaka
from agents import aset_blender, bunyi, director3d, klip_asli, youtube_agent
from config import ASSETS_DIR, FFMPEG
from projects_store import process_alive, read_json, write_json

FID_RE = re.compile(r"^[a-z0-9_]{1,40}$")
POSTER_RE = re.compile(r"^adegan_\d{2,3}/poster\.jpg$")
BLEND_LOOK_RE = re.compile(r"^aset/blend_\d{1,2}_lihat\.jpg$")   # gambar cuplikan aset Blender pengguna
QUALITIES = {
    "cepat": "Cepat — untuk mencoba (bayangan lebih kasar)",
    "standar": "Standar — seimbang (disarankan)",
    "tinggi": "Tinggi — paling tajam (render ±2,5× lebih lama)",
}
SECONDS = [20, 30, 40, 50, 60, 90, 120, 180, 240, 300, 420, 600]   # dari 120 detik = video panjang (ditulis per bab)
FORMATS = {
    "tegak": "Tegak 9:16 — Shorts / Reels / TikTok",
    "mendatar": "Mendatar 16:9 — video YouTube biasa",
}
MODES = {"buat": "Membuat film", "lanjut": "Melanjutkan", "tata_ulang": "Tata ulang", "render_ulang": "Render ulang",
         "bunyi": "Efek suara & backsound"}
DEFAULTS = {"nama": "", "cerita": "", "detik": 40, "kualitas": "standar", "suara": "", "model": "",
            "bahasa": "Bahasa Indonesia", "format": "tegak", "latar_min": 0, "gaya": "", "teks_layar": False,
            "jenis": "", "efek_promosi": False, "efek_suara": "", "musik": "", "musik_volume": bunyi.MUSIK_VOLUME,
            # pustaka = aset dari halaman Aset yang dipakai film ini (["tokoh:<id>", "benda:<id>", ...]);
            # gerak_tokoh = kunci GERAK_TOKOH; otomatis = film ini boleh diteruskan sendiri oleh mode Lanjut otomatis
            "pustaka": [], "gerak_tokoh": "", "otomatis": False}
GERAK_TOKOH = director3d.GERAK_TOKOH   # gerak tokoh: "" = biasa | "halus" | "sangat_halus"
EFEK_SUARA = bunyi.TINGKAT   # efek suara di bawah narasi: "" = tanpa (film lama), "pelan" | "sedang" | "keras"
# backsound: berkas musik milik pengguna di folder assets/ (folder yang sama dengan musik latar video 2D);
# film menyimpan NAMA berkasnya ("" = tanpa backsound) + volume 0..100 (50 = takaran otomatis)
MUSIK_DIR = ASSETS_DIR
MUSIK_EKSTENSI = bunyi.MUSIK_EKSTENSI
MUSIK_MAKS_MB = 100
GAYA = director3d.GAYA       # gaya gambar: "" = realistis (bawaan), "auto" = Claude memilih, "datar", "clay", ...
JENIS = director3d.JENIS     # jenis video: "" = cerita/penjelasan | "promosi"
IMAGES_MAX = director3d.IMAGES_MAX
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
IMAGE_SIDE = 2160            # gambar lebih besar dari ini diperkecil (cukup untuk video 1080p)
VIDEO_EXT = klip_asli.EXT    # klip video asli milik pengguna (rekaman produk, testimoni) yang disisipkan ke film
VIDEO_MAX = klip_asli.MAKS
VIDEO_SUARA = klip_asli.SUARA          # "narator" = narator bicara di atasnya | "asli" = suara videonya sendiri
VIDEO_TAMPILAN = klip_asli.TAMPILAN    # "utuh" = seluruh gambar tampil | "penuh" = memenuhi layar (tepi terpotong)
BLEND_EXT = aset_blender.EXT     # aset Blender milik pengguna (.blend buatan sendiri) yang dipakai di adegan
BLEND_MAX = director3d.ASET_MAKS
BLEND_PERAN = aset_blender.PERAN       # "benda" = produk / benda | "tokoh" = tokoh / maskot
SETS_MAX = director3d.SETS_MAX   # jumlah latar minimal terbesar yang bisa diisi di formulir
NOTES_MAX = 12000

# Pembagian batang progres per tahap (awal %, akhir %). Tahap yang makan waktu paling lama diberi porsi terbesar.
STAGES = {
    "baru": {"naskah": (0, 24), "storyboard": (24, 44), "koreksi": (44, 56), "periksa": (56, 62), "suara": (62, 64),
             "render": (64, 98), "gabung": (98, 100)},
    # video panjang: hampir seluruh waktunya dipakai render
    "baru_panjang": {"naskah": (0, 9), "storyboard": (9, 15), "koreksi": (15, 21), "periksa": (21, 24),
                     "suara": (24, 25), "render": (25, 98), "gabung": (98, 100)},
    "ada": {"suara": (0, 2), "render": (2, 97), "gabung": (97, 100)},
    "tata_ulang": {"storyboard": (0, 12), "koreksi": (12, 36), "benda": (36, 44), "periksa": (44, 50),
                   "suara": (50, 52), "render": (52, 98), "gabung": (98, 100)},
    # hanya efek suara yang dikerjakan (tingkatnya diubah / film lama diberi efek suara): tidak ada yang dirender
    "bunyi": {"suara": (0, 4), "bunyi": (4, 70), "render": (70, 72), "gabung": (72, 100)},
}

# Server yang masih memegang kode LAMA di memori tidak boleh mengerjakan film: isian naskah yang belum dikenalnya
# (cuaca, efek, jumlah latar, ...) terbuang diam-diam dan latar bawaan baru malah dirancang ulang oleh Claude.
# Jadi kalau ada berkas kode yang berubah setelah proses ini mulai, pekerjaan baru ditolak sampai server dijalankan ulang.
_BOOT = time.time()
_ROOT = Path(__file__).resolve().parent
RESTART = ("Kode aplikasi sudah diperbarui setelah server ini dijalankan ({name}). Tutup jendela hitam start.bat, "
           "jalankan start.bat lagi, tekan Ctrl+F5 di halaman ini, lalu klik Lanjutkan.")


def stale_code() -> str | None:
    """Nama berkas kode (server, sutradara, katalog) yang berubah SETELAH proses ini mulai; None kalau tidak ada.
    studio3d/build.py tidak dihitung: mesin 3D dimuat baru oleh setiap proses Blender."""
    files = [_ROOT / n for n in ("app.py", "films.py", "channel.py", "jobs.py", "config.py", "pustaka.py",
                                   "promosi.py")]
    files += sorted((_ROOT / "agents").glob("*.py")) + [_ROOT / "studio3d" / "catalog.py"]
    for f in files:
        try:
            if f.stat().st_mtime > _BOOT + 2:
                return f.name
        except OSError:
            continue
    return None


_lock = threading.Lock()
_write_lock = threading.Lock()
# sync = dikerjakan Channel Harian di thread-nya sendiri (run_sync); tunda = Claude sedang menata ulang dan rencananya
# belum tersimpan, jadi jeda belum boleh memotong
_active: dict = {"fid": None, "sync": False, "tunda": False}
_status: dict[str, dict] = {}
_pause: set[str] = set()   # film yang diminta dijeda; pekerjaannya berhenti di titik aman berikutnya


class Jeda(BaseException):
    """Pengguna menekan Jeda. Bukan turunan Exception supaya tidak tertelan `except Exception` di tengah alur
    (yang menganggapnya langkah gagal lalu meneruskan filmnya)."""
_last_write: dict[str, float] = {}
WRITE_EVERY = 2.0
LOG_KEEP = 300


# ------------------------------------------------------------------ folder & pengaturan
def film_dir(fid: str) -> Path:
    if not FID_RE.match(fid or ""):
        raise ValueError("ID film tidak valid")
    return B.OUT_DIR / f"film_{fid}"


def settings(fid: str) -> dict:
    return {**DEFAULTS, **(read_json(film_dir(fid) / "film.json", {}) or {})}


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")[:28].strip("_")


def duration_label(detik: int) -> str:
    """Tulisan durasi untuk pilihan di halaman: di bawah 2 menit dalam detik, selebihnya dalam menit."""
    detik = int(detik)
    if detik < 120:
        return f"{detik} detik"
    return f"{detik // 60} menit" if detik % 60 == 0 else f"{detik / 60:.1f} menit".replace(".", ",")


def read_images(uploads: list[tuple[str, bytes, str]]) -> tuple[list[dict], list[str]]:
    """Periksa gambar unggahan pengguna (foto produk, logo, tangkapan layar) SEBELUM film dibuat.

    uploads = [(nama berkas, isi, keterangan)]. Mengembalikan (gambar siap simpan, daftar kesalahan). Isi gambar tidak
    diubah: hanya ditegakkan menurut tanda kamera (EXIF), diperkecil kalau sisinya di atas IMAGE_SIDE, dan disimpan
    sebagai PNG (tanpa kompresi yang mengubah warna). Tidak pernah dicerminkan, dipotong, atau diwarnai ulang."""
    import io

    from PIL import Image, ImageOps
    out, errors = [], []
    for name, data, note in uploads:
        name = Path(name or "").name
        if not name and not data:
            continue
        if len(out) >= IMAGES_MAX:
            errors.append(f"{name}: paling banyak {IMAGES_MAX} gambar per film")
            continue
        if Path(name).suffix.lower() not in IMAGE_EXT:
            errors.append(f"{name}: format tidak didukung (pakai PNG, JPG, atau WEBP)")
            continue
        try:
            img = Image.open(io.BytesIO(data))
            img.seek(0)
            img = ImageOps.exif_transpose(img)
            alpha = img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info)
            if alpha:
                img = img.convert("RGBA")
                alpha = img.getchannel("A").getextrema()[0] < 250   # benar-benar ada bagian tembus pandang
            if not alpha:
                img = img.convert("RGB")
            if min(img.size) < 64:
                raise ValueError("gambar terlalu kecil (sisi terpendek minimal 64 piksel)")
            img.thumbnail((IMAGE_SIDE, IMAGE_SIDE), Image.LANCZOS)
        except ValueError as e:
            errors.append(f"{name}: {e}")
            continue
        except Exception:   # noqa: BLE001 - berkas rusak / bukan gambar
            errors.append(f"{name}: berkas gambar tidak bisa dibaca")
            continue
        out.append({"nama": name[:120], "catatan": " ".join((note or "").split())[:500], "img": img, "alpha": alpha})
    return out, errors


def save_images(fid: str, images: list[dict]) -> list[dict]:
    """Simpan gambar hasil read_images ke folder film (aset/foto_N.png + versi kecil untuk dilihat Claude) dan catat
    di gambar.json. Mengembalikan daftar gambarnya (bentuk yang dipakai sutradara)."""
    d = film_dir(fid)
    rows = []
    if images:
        (d / "aset").mkdir(exist_ok=True)
    for n, g in enumerate(images, start=1):
        img = g["img"]
        full = d / "aset" / f"foto_{n}.png"
        img.save(full, "PNG")
        small = img.copy()
        small.thumbnail((1024, 1024))
        look = d / "aset" / (f"foto_{n}_lihat.png" if g["alpha"] else f"foto_{n}_lihat.jpg")
        if g["alpha"]:
            small.save(look, "PNG")
        else:
            small.save(look, "JPEG", quality=88)
        rows.append({"id": f"foto_{n}", "nama": g["nama"], "catatan": g["catatan"], "berkas": str(full),
                     "lihat": str(look), "w": img.width, "h": img.height, "alpha": bool(g["alpha"])})
    if rows:
        write_json(d / "gambar.json", rows)
    return rows


def images(fid: str) -> list[dict]:
    """Gambar milik pengguna yang disimpan bersama film (hanya yang berkasnya masih ada)."""
    rows = read_json(film_dir(fid) / "gambar.json", []) or []
    return [g for g in rows if isinstance(g, dict) and Path(str(g.get("berkas") or "")).is_file()]


def read_videos(uploads: list[tuple]) -> tuple[list[dict], list[str]]:
    """Periksa klip video unggahan pengguna SEBELUM film dibuat.

    uploads = [(nama berkas, path berkas sementara, keterangan, suara, tampilan)]. Mengembalikan (klip siap simpan,
    daftar kesalahan). Berkas videonya tidak diubah sama sekali: film memutar potongan dari berkas aslinya."""
    out, errors = [], []
    for name, path, note, suara, tampilan in uploads:
        name = Path(name or "").name
        if not name:
            continue
        if len(out) >= VIDEO_MAX:
            errors.append(f"{name}: paling banyak {VIDEO_MAX} video per film")
            continue
        ext = Path(name).suffix.lower()
        if ext not in VIDEO_EXT:
            errors.append(f"{name}: format tidak didukung (pakai MP4, MOV, atau WEBM)")
            continue
        try:
            info = klip_asli.baca(path)
        except ValueError as e:
            errors.append(f"{name}: {e}")
            continue
        out.append({"nama": name[:120], "catatan": " ".join((note or "").split())[:500], "path": str(path), "ext": ext,
                    "info": info, "suara": "asli" if suara == "asli" and info["audio"] else "narator",
                    "tampilan": "penuh" if tampilan == "penuh" else "utuh"})
    return out, errors


def save_videos(fid: str, clips: list[dict]) -> list[dict]:
    """Pindahkan klip hasil read_videos ke folder film (aset/video_N.<ext>, berkas ASLI) + lembar cuplikannya untuk
    dilihat Claude, dan catat di video.json. Mengembalikan daftar klipnya (bentuk yang dipakai sutradara)."""
    d = film_dir(fid)
    rows = []
    if clips:
        (d / "aset").mkdir(exist_ok=True)
    for n, v in enumerate(clips, start=1):
        full = d / "aset" / f"video_{n}{v['ext']}"
        shutil.move(v["path"], full)
        look = d / "aset" / f"video_{n}_lihat.jpg"
        try:
            klip_asli.lembar(full, v["info"], look, f"video_{n}")
        except Exception:   # noqa: BLE001 - tanpa lembar cuplikan klipnya tetap bisa dipakai (Claude hanya tak melihatnya)
            look = None
        rows.append({"id": f"video_{n}", "nama": v["nama"], "catatan": v["catatan"], "berkas": str(full),
                     "lihat": str(look) if look else "", "durasi": v["info"]["durasi"], "w": v["info"]["w"],
                     "h": v["info"]["h"], "audio": v["info"]["audio"], "hdr": v["info"]["hdr"], "suara": v["suara"],
                     "tampilan": v["tampilan"]})
    if rows:
        write_json(d / "video.json", rows)
    return rows


def videos(fid: str) -> list[dict]:
    """Klip video asli yang disimpan bersama film (hanya yang berkasnya masih ada)."""
    rows = read_json(film_dir(fid) / "video.json", []) or []
    return [v for v in rows if isinstance(v, dict) and Path(str(v.get("berkas") or "")).is_file()]


def _bukan_aset(ext: str) -> str:
    return ("yang bisa dipakai hanya berkas Blender (.blend) atau model .glb"
            + (" — model .gltf terdiri dari beberapa berkas: ekspor ulang sebagai .glb (satu berkas)" if ext == ".gltf" else ""))


PUTAR_ARAH = 12                       # pratinjau aset di formulir: dirender dari sekian arah mengelilinginya
_PRATINJAU = threading.Lock()         # satu pratinjau sekaligus (tiap pratinjau menjalankan Blender)


def preview_asset(name: str, path: Path) -> dict:
    """Pratinjau satu aset 3D di formulir, SEBELUM film dibuat. Berkasnya diperiksa persis seperti saat film dibuat
    (model .glb diubah dulu ke .blend), lalu dirender dari PUTAR_ARAH arah supaya bisa dilihat dari semua sisi.
    Tidak ada yang disimpan: semua berkas sementaranya dihapus pemanggil (folder `path`).

    -> {"ok": True, "nama", "ukuran_cm": [lebar, dalam, tinggi], "ukuran_wajar": bool, "segitiga", "animasi": [nama],
        "diam", "jalan", "tulang", "bergerak", "peringatan": [...], "putar": [data URL gambar JPEG, ...]}
       atau {"ok": False, "pesan": alasan yang bisa dibaca pengguna}."""
    import base64
    name = Path(name or "").name
    ext = Path(name).suffix.lower()
    if ext not in BLEND_EXT:
        return {"ok": False, "pesan": _bukan_aset(ext)}
    path = Path(path)
    look, spin = Path(str(path) + "_lihat.jpg"), Path(str(path) + "_putar")
    try:
        with _PRATINJAU:
            if ext in aset_blender.GLB:
                asal, path = path, Path(str(path) + ".blend")
                aset_blender.ubah_glb(asal, path)
            info = aset_blender.periksa(path, look, spin, PUTAR_ARAH)
    except ValueError as e:
        return {"ok": False, "pesan": str(e)}
    shots = sorted(spin.glob("putar_*.jpg")) if spin.is_dir() else []
    if len(shots) != PUTAR_ARAH:      # gambar putarnya tidak lengkap: cukup satu gambar cuplikan
        shots = [look] if look.is_file() else []
    views = []
    for p in shots:
        try:
            views.append("data:image/jpeg;base64," + base64.b64encode(p.read_bytes()).decode("ascii"))
        except OSError:
            continue
    lo, hi = aset_blender.WAJAR["benda"]
    return {"ok": True, "nama": name[:120], "ukuran_cm": [round(float(v) * 100, 1) for v in info["ukuran"]],
            "ukuran_wajar": lo <= float(info["ukuran"][2]) <= hi, "segitiga": int(info.get("segitiga") or 0),
            "animasi": [str(x.get("nama")) for x in info.get("animasi") or [] if isinstance(x, dict)],
            "diam": info.get("diam") or "", "jalan": info.get("jalan") or "", "tulang": bool(info.get("tulang")),
            "bergerak": int(info.get("bergerak") or 0), "peringatan": [str(x) for x in info.get("catatan") or []],
            "putar": views}


def read_assets(uploads: list[tuple]) -> tuple[list[dict], list[str]]:
    """Periksa aset 3D unggahan pengguna (.blend, atau model .glb yang diubah dulu ke .blend) SEBELUM film dibuat
    (Blender membukanya di latar belakang; beberapa detik per berkas).

    uploads = [(nama berkas, path berkas sementara, keterangan, peran, tinggi di film dalam cm atau "")].
    Mengembalikan (aset siap simpan, daftar kesalahan). Berkasnya tidak diubah sama sekali."""
    out, errors = [], []
    for name, path, note, peran, tinggi in uploads:
        name = Path(name or "").name
        if not name:
            continue
        if len(out) >= BLEND_MAX:
            errors.append(f"{name}: paling banyak {BLEND_MAX} aset Blender per film")
            continue
        ext = Path(name).suffix.lower()
        if ext not in BLEND_EXT:
            errors.append(f"{name}: {_bukan_aset(ext)}")
            continue
        peran = peran if peran in BLEND_PERAN else "benda"
        look = Path(str(path) + "_lihat.jpg")
        asal = ""
        try:
            if ext in aset_blender.GLB:     # model .glb: diubah dulu ke .blend (apa adanya); aslinya ikut disimpan
                asal, path = str(path), Path(str(path) + ".blend")
                aset_blender.ubah_glb(asal, path)
            info = aset_blender.periksa(path, look)
        except ValueError as e:
            errors.append(f"{name}: {e}")
            continue
        meter, ket = aset_blender.tinggi_film(info, peran, tinggi)
        out.append({"nama": name[:120], "catatan": " ".join((note or "").split())[:500], "path": str(path),
                    "ukuran_dari": aset_blender.sumber_tinggi(info, peran, tinggi),
                    "look": str(look) if look.is_file() else "", "peran": peran, "tinggi": meter, "info": info,
                    **({"asal": asal} if asal else {}),
                    "peringatan": [str(x) for x in info.get("catatan") or []] + ([ket] if ket else [])})
    return out, errors


def save_assets(fid: str, assets: list[dict]) -> list[dict]:
    """Pindahkan aset hasil read_assets ke folder film (aset/blend_N.blend, berkas ASLI + gambar cuplikannya) dan
    catat di blend.json. Mengembalikan daftar asetnya (bentuk yang dipakai sutradara)."""
    d = film_dir(fid)
    rows = []
    if assets:
        (d / "aset").mkdir(exist_ok=True)
    for n, a in enumerate(assets, start=1):
        full = d / "aset" / f"blend_{n}.blend"
        shutil.move(a["path"], full)
        if a.get("asal"):                   # model .glb asli pengguna disimpan di samping hasil ubahannya
            shutil.move(a["asal"], d / "aset" / f"blend_{n}.glb")
        look = d / "aset" / f"blend_{n}_lihat.jpg"
        if a["look"]:
            shutil.move(a["look"], look)
        info = a["info"]
        rows.append({"id": f"blend_{n}", "nama": a["nama"], "catatan": a["catatan"], "berkas": str(full),
                     "lihat": str(look) if a["look"] else "", "peran": a["peran"], "tinggi": a["tinggi"],
                     "ukuran_dari": a.get("ukuran_dari") or "berkas",
                     "objek": info["objek"], "kotak": info["kotak"], "ukuran": info["ukuran"], "fps": info["fps"],
                     "animasi": info.get("animasi") or [], "diam": info.get("diam") or "",
                     "jalan": info.get("jalan") or "", "tulang": bool(info.get("tulang")),
                     "bergerak": int(info.get("bergerak") or 0), "segitiga": int(info.get("segitiga") or 0),
                     "peringatan": a["peringatan"], **({"sumber": f"blend_{n}.glb"} if a.get("asal") else {})})
    if rows:
        write_json(d / "blend.json", rows)
    return rows


def assets(fid: str) -> list[dict]:
    """Aset Blender yang disimpan bersama film (hanya yang berkasnya masih ada). Folder film yang dipindahkan tetap
    terbaca: berkasnya dicari lagi di folder aset film itu."""
    d = film_dir(fid)
    out = []
    for a in read_json(d / "blend.json", []) or []:
        if not isinstance(a, dict):
            continue
        a = dict(a)
        for key in ("berkas", "lihat"):
            p = Path(str(a.get(key) or ""))
            if a.get(key) and not p.is_file() and (d / "aset" / p.name).is_file():
                a[key] = str(d / "aset" / p.name)
        if Path(str(a.get("berkas") or "")).is_file():
            out.append(a)
    return out


def film_options(fid: str) -> dict:
    """Pilihan film untuk sutradara: gaya gambar, teks di layar, jenis video, gambar, klip video & aset Blender
    pengguna."""
    info = settings(fid)
    return director3d.options({"gaya": info.get("gaya"), "teks_layar": info.get("teks_layar"),
                               "jenis": info.get("jenis"), "efek_promosi": info.get("efek_promosi"),
                               "gambar": images(fid), "klip": videos(fid),
                               "aset": assets(fid), "pustaka": pustaka.untuk_film(info.get("pustaka")),
                               "gerak_tokoh": info.get("gerak_tokoh")})


def create(nama: str, cerita: str, detik: int, kualitas: str, suara: str, model: str, bahasa: str,
           bentuk: str = "tegak", latar_min=0, gaya: str = "", teks_layar: bool = False, jenis: str = "",
           efek_suara: str = "", musik: str = "", musik_volume=bunyi.MUSIK_VOLUME, aset_pustaka=None,
           gerak_tokoh: str = "", otomatis: bool = False, efek_promosi: bool = False) -> str:
    """Buat folder film baru + film.json. Mengembalikan id film. bentuk = "tegak" (9:16) | "mendatar" (16:9).
    aset_pustaka = aset dari halaman Aset yang dipakai film ini (["tokoh:<id>", "benda:<id>", ...]);
    gerak_tokoh = "" biasa | "halus" | "sangat_halus"; otomatis = boleh diteruskan mode Lanjut otomatis.
    Prompt awalnya (cerita) juga disimpan sekali di prompt_awal.txt dan tidak pernah diubah lagi.
    efek_suara = "" tanpa efek suara | "pelan" | "sedang" | "keras" (kunci EFEK_SUARA).
    musik = nama berkas backsound di folder musik (music_files(); "" = tanpa), musik_volume = 0..100.
    latar_min = jumlah latar (lokasi) minimal yang diminta pengguna; 0 / kosong = Claude yang menentukan.
    gaya = gaya gambar (kunci GAYA: "" realistis, "auto" = Claude memilih, "datar", "anime", ...); teks_layar = balon kata/label/kartu angka di atas gambar;
    jenis = "" cerita/penjelasan | "promosi"; efek_promosi = video promosi diberi efek visual di sekitar produk (kilau,
    lampu sorot, sinar, konfeti) dan peralihan antaradegan. Gambar pengguna disimpan sesudahnya dengan save_images(), klip video
    asli dengan save_videos(), aset Blender dengan save_assets()."""
    first = (cerita.strip().splitlines() or [""])[0]
    base = _slug(nama) or _slug(first) or "film"
    fid, k = base, 2
    while (B.OUT_DIR / f"film_{fid}").exists():
        fid, k = f"{base[:25]}_{k}", k + 1
    d = film_dir(fid)
    d.mkdir(parents=True)
    write_json(d / "film.json", {"nama": nama.strip() or first[:60], "cerita": cerita.strip(), "detik": detik,
                                 "kualitas": kualitas, "suara": suara, "model": model, "bahasa": bahasa,
                                 "format": bentuk if bentuk in FORMATS else "tegak",
                                 "latar_min": director3d.min_sets(latar_min),
                                 "gaya": gaya if gaya in GAYA else "", "teks_layar": bool(teks_layar),
                                 "jenis": jenis if jenis in JENIS else "",
                                 "efek_promosi": bool(efek_promosi) and jenis == "promosi",
                                 "efek_suara": efek_suara if efek_suara in bunyi.TINGKAT_DB else "",
                                 "musik": musik if musik in music_files() else "",
                                 "musik_volume": bunyi.volume_musik(musik_volume),
                                 "pustaka": [a["kunci"] for a in pustaka.pilihan()
                                             if a["kunci"] in {str(k) for k in aset_pustaka or []}][:director3d.PUSTAKA_MAKS],
                                 "gerak_tokoh": gerak_tokoh if gerak_tokoh in GERAK_TOKOH else "",
                                 "otomatis": bool(otomatis),
                                 "dibuat": time.time()})
    try:
        (d / "prompt_awal.txt").write_text(cerita.strip(), encoding="utf-8")
    except OSError:
        pass
    return fid


def prompt_awal(fid: str) -> str:
    """Prompt (cerita) yang ditulis pengguna saat film dibuat: dari prompt_awal.txt, atau film.json (film lama)."""
    try:
        text = (film_dir(fid) / "prompt_awal.txt").read_text(encoding="utf-8")
    except OSError:
        text = ""
    return text or str(settings(fid).get("cerita") or "")


def music_files() -> list[str]:
    """Berkas musik yang bisa dipakai sebagai backsound (nama berkas di folder musik, urut abjad)."""
    try:
        return sorted((p.name for p in MUSIK_DIR.iterdir()
                       if p.is_file() and p.suffix.lower() in MUSIK_EKSTENSI and not p.name.startswith(".")),
                      key=str.lower)
    except OSError:
        return []


def music_name(name) -> str:
    """Nama backsound yang tersimpan -> nama itu kalau masih berupa nama berkas musik yang wajar, selain itu "".
    (Berkasnya sendiri boleh sudah tidak ada: itu dilaporkan saat filmnya digabung.)"""
    name = str(name or "")
    ok = name and Path(name).name == name and Path(name).suffix.lower() in MUSIK_EKSTENSI and not name.startswith(".")
    return name if ok else ""


def check_music(src: Path, original: str) -> str:
    """Periksa satu berkas musik unggahan (sudah ada di `src`) tanpa menyimpannya. Mengembalikan namanya yang
    sudah dirapikan (tanpa ekstensi); ValueError (pesan untuk pengguna) kalau bukan musik yang bisa dipakai."""
    label = Path(str(original or "").replace("\\", "/")).name or "musik"
    ext = Path(label).suffix.lower()
    if ext not in MUSIK_EKSTENSI:
        raise ValueError(f"Backsound \"{label[:60]}\": jenis berkas ini tidak didukung. Pakai "
                         + ", ".join(e.lstrip(".").upper() for e in MUSIK_EKSTENSI) + ".")
    size = src.stat().st_size
    if size > MUSIK_MAKS_MB * 1024 * 1024:
        raise ValueError(f"Backsound \"{label[:60]}\": berkasnya {size / 1048576:.0f} MB, paling besar "
                         f"{MUSIK_MAKS_MB} MB.")
    try:
        bunyi.periksa_musik(src)
    except ValueError as e:
        raise ValueError(f"Backsound \"{label[:60]}\": {e}.") from e
    stem = re.sub(r"\s+", " ", re.sub(r"[^\w \-]+", " ", Path(label).stem)).strip(" -_")[:60].strip(" -_") or "musik"
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", stem):
        stem = "musik " + stem
    return stem


def save_music(src: Path, original: str) -> str:
    """Simpan satu berkas musik unggahan (sudah ada di `src`) ke folder musik. Mengembalikan nama berkasnya di sana.
    ValueError (pesan untuk pengguna) kalau bukan berkas musik yang bisa dipakai. Berkas yang isinya sama dengan
    yang sudah ada tidak disimpan dua kali; nama yang sama dengan isi lain mendapat akhiran angka."""
    stem = check_music(src, original)
    ext = Path(str(original or "")).suffix.lower()
    size = src.stat().st_size

    def digest(p: Path) -> str:
        h = hashlib.sha1()
        with open(p, "rb") as fh:
            for part in iter(lambda: fh.read(1 << 20), b""):
                h.update(part)
        return h.hexdigest()

    MUSIK_DIR.mkdir(exist_ok=True)
    mine, name, k = None, stem + ext, 2
    while (MUSIK_DIR / name).exists():
        old = MUSIK_DIR / name
        if old.is_file() and old.stat().st_size == size:
            mine = mine or digest(src)
            if digest(old) == mine:
                return name
        name, k = f"{stem}-{k}{ext}", k + 1
    tmp = MUSIK_DIR / (name + ".tmp_unggah")
    shutil.copyfile(src, tmp)
    os.replace(tmp, MUSIK_DIR / name)
    return name


def set_music(fid: str, name, volume) -> None:
    """Ubah backsound film ("" = tanpa) dan volumenya. Berlaku saat videonya digabung lagi (mode "bunyi")."""
    write_json(film_dir(fid) / "film.json", {**(read_json(film_dir(fid) / "film.json", {}) or {}),
                                             "musik": name if name in music_files() else "",
                                             "musik_volume": bunyi.volume_musik(volume)})


def music_of(info: dict) -> dict | None:
    """Backsound film dari pengaturannya: {"berkas", "volume"} untuk sutradara, None = tanpa backsound."""
    name, volume = music_name(info.get("musik")), bunyi.volume_musik(info.get("musik_volume"))
    return {"berkas": MUSIK_DIR / name, "volume": volume} if name and volume > 0 else None


def set_sound(fid: str, level: str) -> None:
    """Ubah tingkat efek suara film ("" = tanpa). Berlaku saat videonya digabung lagi (mode "bunyi")."""
    write_json(film_dir(fid) / "film.json", {**(read_json(film_dir(fid) / "film.json", {}) or {}),
                                             "efek_suara": level if level in bunyi.TINGKAT_DB else ""})


def _script(d: Path) -> dict | None:
    s = read_json(d / "naskah.json")
    return s if isinstance(s, dict) and s.get("adegan") else None


def _final(d: Path, script: dict | None) -> Path | None:
    f = director3d.final_path(d, script) if script else None
    return f if f and f.exists() else None


def versions(d: Path, script: dict | None) -> list[str]:
    """Video lain di folder film (versi sebelum tata ulang), terbaru dulu."""
    final = director3d.final_path(d, script).name if script else ""
    files = [p for p in d.glob("*.mp4") if p.name != final]
    return [p.name for p in sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)]


def servable(fid: str, name: str) -> bool:
    """Berkas yang boleh diberikan ke halaman: video jadi, versi lama, gambar kecil tiap adegan, dan gambar cuplikan
    aset Blender pengguna."""
    d = film_dir(fid)
    script = _script(d)
    final = director3d.final_path(d, script).name if script else ""
    return (bool(POSTER_RE.match(name)) or bool(BLEND_LOOK_RE.match(name)) or name == final
            or name in versions(d, script))


def list_films() -> list[dict]:
    out = []
    if not B.OUT_DIR.exists():
        return out
    for d in B.OUT_DIR.glob("film_*"):
        fid = d.name[5:]
        if not d.is_dir() or not FID_RE.match(fid):
            continue
        script, info = _script(d), read_json(d / "film.json", {}) or {}
        if not script and not info:
            continue
        final = _final(d, script)
        pst = d / "adegan_01" / "poster.jpg"     # gambar kecil di daftar film (adegan pertama)
        out.append({"id": fid, "judul": (script or {}).get("judul") or info.get("nama") or fid,
                    "has_video": bool(final), **_run_state(fid),
                    "poster": f"/film3d/{fid}/file/adegan_01/poster.jpg?v={int(pst.stat().st_mtime)}" if pst.exists() else "",
                    "otomatis": bool(info.get("otomatis")),
                    "waktu": final.stat().st_mtime if final else info.get("dibuat") or d.stat().st_mtime})
    return sorted(out, key=lambda f: f["waktu"], reverse=True)


# ------------------------------------------------------------------ status
def _run_state(fid: str) -> dict:
    """Untuk daftar film: sedang diproses? dijeda? sedang menuju jeda? boleh dijeda?"""
    st = status(fid)
    return {"running": st["running"], "jeda": st.get("state") == "paused",
            "menjeda": bool(st["running"] and st.get("pausing")), "bisa_jeda": can_pause(fid)}


def can_pause(fid: str) -> bool:
    """Film ini sedang diproses server INI dan bukan pekerjaan Channel Harian: tombol Jeda berlaku."""
    with _lock:
        return _active["fid"] == fid and not _active.get("sync")


def pause(fid: str, batal: bool = False) -> str | None:
    """Minta film yang sedang diproses dijeda; batal=True membatalkan permintaan yang belum terlaksana.
    Mengembalikan pesan kesalahan, atau None kalau diterima. Pekerjaannya berhenti di titik aman berikutnya:
    render Blender dihentikan saat itu juga, sedangkan langkah Claude / suara yang sedang berjalan diselesaikan dan
    disimpan dulu supaya hasilnya tidak terbuang. Yang sudah jadi (naskah, suara, adegan) tidak dibuat ulang saat
    dilanjutkan; adegan yang sedang dirender saat dijeda dirender lagi dari awal adegannya."""
    film_dir(fid)
    with _lock:
        if _active["fid"] != fid:
            return "Film ini tidak sedang diproses, jadi tidak ada yang dijeda."
        if _active.get("sync"):
            return "Film ini sedang dikerjakan Channel Harian. Jeda hanya untuk film yang kamu jalankan dari halaman ini."
        if batal:
            _pause.discard(fid)
        else:
            _pause.add(fid)
        tunda = bool(_active.get("tunda"))
    if batal:
        _set(fid, pausing=False, message="Jeda dibatalkan: film diteruskan.")
        return None
    _set(fid, pausing=True, message="Jeda diminta: berhenti di titik aman berikutnya (render dihentikan segera; "
                                    "langkah Claude atau suara yang sedang berjalan diselesaikan dulu supaya "
                                    "hasilnya tidak terbuang).")
    if not tunda:   # Blender film ini dihentikan sekarang juga, tidak menunggu frame berikutnya selesai
        try:
            B.stop_renders(film_dir(fid))
        except Exception:  # noqa: BLE001 - kalau gagal, jeda tetap terlaksana di baris kemajuan berikutnya
            pass
    return None


def busy() -> str | None:
    """Id film yang sedang diproses server ini (None kalau tidak ada)."""
    with _lock:
        return _active["fid"]


def status(fid: str) -> dict:
    with _lock:
        st = dict(_status[fid]) if fid in _status else None
        here = _active["fid"] == fid
    if st is None:
        st = read_json(film_dir(fid) / "status.json") or {"state": "idle", "progress": 0, "message": "", "log": []}
    st.pop("plog", None)
    st["running"] = here
    if not here:
        st.pop("pausing", None)
    if st.get("state") == "running" and not here:
        proc = st.get("proc")
        if proc and proc != os.getpid() and process_alive(proc):
            st["running"] = True
            st["external"] = True   # dikerjakan proses lain (server lain yang masih hidup)
        else:
            st["state"] = "error"
            st["message"] = ("Proses terhenti karena server ditutup atau di-restart. Klik Lanjutkan "
                             "(kalau yang terhenti tata ulang dan tombolnya tidak ada: klik Tata ulang lagi).")
    return st


def _set(fid: str, collapse: bool = False, **kw) -> None:
    """Perbarui status. `message` ikut dicatat di log; collapse=True = pesan progres beruntun cukup satu baris."""
    with _lock:
        st = dict(_status.get(fid) or {})
        log = list(st.get("log", []))
        msg = kw.get("message")
        if msg:
            line = f"{time.strftime('%H:%M:%S')}  {msg.rstrip()}"
            if collapse and st.get("plog") and log and log[-1][10:22] == msg.rstrip()[:12]:
                log[-1] = line
            else:
                log.append(line)
            st["plog"] = collapse
            kw["message"] = msg.strip().splitlines()[0][:300] if msg.strip() else ""
        st.update(kw)
        st["log"] = log[-LOG_KEEP:]
        st["updated"] = time.time()
        st["proc"] = os.getpid()
        _status[fid] = st
        now = time.time()
        if kw.get("state") not in ("done", "error", "running", "paused") and now - _last_write.get(fid, 0) < WRITE_EVERY:
            return
        _last_write[fid] = now
        snapshot = dict(st)
    with _write_lock:   # status.json hanya cadangan; kalau Windows sedang memegang berkasnya, lewati saja
        try:
            write_json(film_dir(fid) / "status.json", snapshot)
        except OSError as e:
            print(f"[film3d] gagal menyimpan status.json ({e.__class__.__name__}), dilewati")


def note(fid: str, msg: str) -> None:
    """Tampilkan pesan di halaman film tanpa menjalankan apa pun (mis. film baru belum bisa dimulai)."""
    _set(fid, state="idle", progress=0, message=msg)


# ------------------------------------------------------------------ riwayat tata ulang
def history(d: Path) -> list[dict]:
    h = read_json(d / "riwayat.json", [])
    return h if isinstance(h, list) else []


def _history_put(d: Path, entry: dict) -> dict:
    """Simpan satu entri riwayat (baru, atau memperbarui entri dengan `id` yang sama)."""
    h = history(d)
    if "id" not in entry:
        entry["id"] = len(h) + 1
        h.append(entry)
    else:
        h = [entry if x.get("id") == entry["id"] else x for x in h]
    write_json(d / "riwayat.json", h)
    return entry


def compose_notes(umum: str, per_scene: dict, script: dict) -> str:
    """Gabungkan catatan umum + catatan per adegan menjadi satu teks untuk Claude (dan untuk riwayat)."""
    lines = []
    for i, sc in enumerate(script["adegan"]):
        note = str(per_scene.get(str(i + 1)) or "").strip()
        if note:
            lines.append(f"Adegan {i + 1}: {note}")
    if (umum or "").strip():
        lines.append(("Umum: " if lines else "") + umum.strip())
    return "\n".join(lines)[:NOTES_MAX]


# ------------------------------------------------------------------ berkas pelengkap
def _poster(clip: Path) -> Path | None:
    """Gambar kecil satu adegan (diambil dari tengah klipnya); dibuat ulang kalau klipnya lebih baru."""
    out = clip.with_name("poster.jpg")
    try:
        if not (out.exists() and out.stat().st_mtime >= clip.stat().st_mtime):
            dur = float((read_json(clip.with_name("scene.json"), {}) or {}).get("durasi") or 3.0)
            subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-ss", f"{max(0.0, dur * 0.5):.2f}", "-i", str(clip),
                            "-frames:v", "1", "-vf", "scale=216:-2", "-q:v", "5", str(out)],
                           check=True, creationflags=B.NO_WINDOW, timeout=30)
    except (subprocess.SubprocessError, OSError, ValueError):
        pass
    return out if out.exists() else None


def posters(d: Path) -> None:
    """Gambar kecil semua adegan yang klipnya sudah ada (untuk daftar adegan di halaman)."""
    for clip in sorted(d.glob("adegan_*/adegan_*.mp4")):
        _poster(clip)


def view_format(fid: str) -> str:
    """Bentuk layar film: dari naskahnya kalau sudah ada, kalau belum dari pengaturannya."""
    script = _script(film_dir(fid))
    bentuk = (script.get("format") or "tegak") if script else settings(fid)["format"]
    return bentuk if bentuk in FORMATS else "tegak"


def final_video(fid: str) -> Path | None:
    """Berkas video jadi sebuah film (None kalau belum ada)."""
    d = film_dir(fid)
    return _final(d, _script(d))


def is_short(fid: str) -> bool:
    """Film ini memenuhi syarat YouTube Shorts? (layar tegak dan tidak lebih dari 3 menit)"""
    d = film_dir(fid)
    script = _script(d) or {}
    if (script.get("format") or settings(fid)["format"]) == "mendatar":
        return False
    times = director3d.scene_times(d, len(script["adegan"])) if script else None
    try:
        seconds = times[-1][1] if times else float(settings(fid)["detik"])
    except (TypeError, ValueError, IndexError):
        seconds = 60.0
    return seconds <= 180


def youtube_defaults(fid: str) -> dict:
    """Isi awal judul, deskripsi, dan tag untuk mengunggah film ini (boleh diedit di halaman sebelum upload)."""
    script = _script(film_dir(fid)) or {}
    short = is_short(fid)
    story = " ".join((a.get("narasi") or "").strip() for a in script.get("adegan") or []).strip()
    return {
        "title": ((script.get("judul") or settings(fid)["nama"] or fid)[:90] + (" #shorts" if short else "")).strip(),
        "description": (story[:3500] + "\n\nNarasi, animasi, dan suara video ini dibuat dengan bantuan AI.").strip(),
        "tags": "animasi 3D, cerita, sejarah" + (", shorts" if short else ""),
        "shorts": short,
    }


def youtube_state(fid: str) -> dict:
    return read_json(film_dir(fid) / "youtube.json", {}) or {}


def busy_elsewhere() -> str | None:
    """Id film yang sedang dikerjakan PROSES LAIN (server aplikasi atau proses harian), None kalau tidak ada."""
    for p in B.OUT_DIR.glob("film_*/status.json"):
        st = read_json(p) or {}
        proc = st.get("proc")
        if st.get("state") == "running" and proc and proc != os.getpid() and process_alive(proc):
            return p.parent.name[5:]
    return None


def run_sync(fid: str, mode: str = "buat", **params) -> dict:
    """Kerjakan film di thread INI sampai selesai (dipakai Channel Harian). Mengembalikan status akhirnya."""
    film_dir(fid)
    old = stale_code()
    if old:
        raise RuntimeError(RESTART.format(name=old))
    with _lock:
        if _active["fid"]:
            raise RuntimeError(f"Film lain ({_active['fid']}) masih diproses. Tunggu sampai selesai dulu.")
        _active["fid"], _active["sync"] = fid, True
        _status.pop(fid, None)
    _run(fid, mode, params)
    return status(fid)


def _keep_version(d: Path) -> str:
    """Salin video jadi saat ini sebagai versi_NN.mp4 (pembanding) sebelum dirender ulang. '' kalau belum ada video."""
    final = _final(d, _script(d))
    if not final:
        return ""
    n = 1
    while (d / f"versi_{n:02d}.mp4").exists():
        n += 1
    shutil.copy2(final, d / f"versi_{n:02d}.mp4")
    return f"versi_{n:02d}.mp4"


# ------------------------------------------------------------------ tampilan untuk halaman
def _assets_view(fid: str, script: dict | None) -> list[dict]:
    """Aset Blender film ini untuk halaman film: nama, peran, ukuran di film, gerakan, dan di adegan mana tampil."""
    rows = assets(fid)
    if not rows:
        return []
    where: dict[str, list[int]] = {}
    if script:
        sets = {x.get("id"): {p.get("jenis") for p in x.get("properti") or []} for x in script.get("lokasi") or []}
        first = next(iter(sets.values()), set())
        for i, sc in enumerate(script.get("adegan") or []):
            v = sc.get("video") if isinstance(sc.get("video"), dict) else {}
            if v.get("id"):
                continue
            for kind in sets.get(sc.get("lokasi"), first):
                where.setdefault(kind, []).append(i + 1)
    out = []
    for a in rows:
        look = Path(str(a.get("lihat") or ""))
        out.append({"id": a["id"], "nama": a.get("nama") or "", "catatan": a.get("catatan") or "",
                    "peran": "tokoh / maskot" if a.get("peran") == "tokoh" else "produk / benda",
                    "tinggi_cm": round(float(a.get("tinggi") or 0) * 100, 1), "kira": a.get("ukuran_dari") == "bawaan",
                    "animasi": [str(x.get("nama")) for x in a.get("animasi") or [] if isinstance(x, dict)],
                    "peringatan": [str(x) for x in a.get("peringatan") or []],
                    "lihat": f"/film3d/{fid}/file/aset/{look.name}?v={int(look.stat().st_mtime)}" if look.is_file() else None,
                    "adegan": where.get(a["id"], []), "ada_naskah": bool(script)})
    return out


def view(fid: str) -> dict:
    d = film_dir(fid)
    script = _script(d)
    scenes, total = [], 0.0
    info = settings(fid)
    # bentuk layar & pembagian bab: dari naskah kalau sudah ada (film lama tanpa keterangan = tegak, satu bab)
    bentuk = ((script.get("format") or "tegak") if script else info["format"])
    bentuk = bentuk if bentuk in FORMATS else "tegak"
    chapters = director3d.chapter_ranges(script) if script else []
    heads = {a: k for k, (a, _b) in enumerate(chapters)} if len(chapters) > 1 else {}
    klip = {k["id"]: k for k in director3d.options(script)["klip"]} if script else {}
    if script:
        times = director3d.scene_times(d, len(script["adegan"]))
        sounds = bunyi.nama_adegan(d, len(script["adegan"]))
        for i, a in enumerate(script["adegan"]):
            v = a.get("video") if isinstance(a.get("video"), dict) else {}
            k = klip.get(v.get("id"))
            sd = d / f"adegan_{i + 1:02d}"
            clip = sd / f"adegan_{i + 1:02d}.mp4"
            done = clip.exists() and (sd / "selesai").exists()
            poster = _poster(clip) if done else (sd / "poster.jpg" if (sd / "poster.jpg").exists() else None)
            rep = read_json(sd / "laporan.json", {}) or {}
            fig = rep.get("figuran") or []
            scenes.append({
                "n": i + 1, "narasi": a.get("narasi", ""), "bukti": a.get("bukti_visual", ""),
                "mulai": times[i][0] if times else None, "selesai": times[i][1] if times else None,
                "jadi": done,
                "poster": f"/film3d/{fid}/file/adegan_{i + 1:02d}/poster.jpg?v={int(poster.stat().st_mtime)}"
                          if poster else None,
                "figuran": sum(int(g.get("ditempatkan", 0)) for g in fig),
                "catatan_mesin": [str(m) for m in (rep.get("serius") or []) + (rep.get("peringatan") or [])][:6],
                "bunyi": sounds[i],   # nama efek suara adegan ini ([] = belum dirancang / tanpa efek suara)
                # adegan yang memutar klip video asli pengguna (None = adegan animasi)
                "klip": {"id": k["id"], "nama": k["nama"], "dari": v.get("dari") or 0, "sampai": v.get("sampai") or 0,
                         "asli": k["suara"] == "asli"} if k else None,
                # adegan pertama sebuah bab (video panjang) membawa nomor & judul babnya
                "bab": heads[i] + 1 if i in heads else None,
                "bab_judul": director3d.chapter_title(script, heads[i]) if i in heads else "",
            })
        total = times[-1][1] if times else 0.0
    final = _final(d, script)
    complete = bool(final) and bool(scenes) and all(s["jadi"] for s in scenes)
    if complete:   # video jadi harus lebih baru daripada semua klip adegannya (kalau tidak: penggabungan belum jalan)
        clips = [d / f"adegan_{s['n']:02d}" / f"adegan_{s['n']:02d}.mp4" for s in scenes]
        complete = final.stat().st_mtime >= max(c.stat().st_mtime for c in clips) - 1
    return {
        "id": fid,
        "judul": (script or {}).get("judul") or info["nama"] or fid,
        "settings": {k: info[k] for k in DEFAULTS},
        "format": bentuk,
        "format_label": FORMATS[bentuk],
        "bab": len(chapters) if len(chapters) > 1 else 0,
        "latar": len(director3d.sets_used(script)) if script else 0,   # tempat berbeda yang dipakai adegan
        # pilihan film: dari naskahnya kalau sudah ada (itu yang dipakai), kalau belum dari pengaturannya
        "gaya_label": GAYA.get((script if script else info).get("gaya") or "", GAYA[""]).split(" — ")[0],
        "teks_layar": bool((script if script else info).get("teks_layar")),
        "jenis_label": JENIS.get((script if script else info).get("jenis") or "", JENIS[""]),
        "efek_promosi": director3d.options(script if script else info)["efek_promosi"],
        "efek_suara": info["efek_suara"] if info.get("efek_suara") in bunyi.TINGKAT_DB else "",
        "musik": music_name(info.get("musik")),
        "musik_volume": bunyi.volume_musik(info.get("musik_volume")),
        "musik_ada": bool(music_name(info.get("musik"))) and (MUSIK_DIR / music_name(info.get("musik"))).is_file(),
        "gambar": [{"id": g["id"], "nama": g.get("nama") or "", "catatan": g.get("catatan") or ""} for g in images(fid)],
        "klip": [{"id": k["id"], "nama": k.get("nama") or "", "catatan": k.get("catatan") or "",
                  "durasi": float(k.get("durasi") or 0), "asli": k.get("suara") == "asli",
                  "adegan": [s["n"] for s in scenes if s["klip"] and s["klip"]["id"] == k["id"]]} for k in videos(fid)],
        "aset": _assets_view(fid, script),
        "durasi_label": duration_label(info["detik"]),
        "scenes": scenes,
        "durasi": total,
        "video": {"url": f"/film3d/{fid}/file/{final.name}", "v": int(final.stat().st_mtime),
                  "lengkap": complete} if final else None,
        "versi": [{"nama": n, "url": f"/film3d/{fid}/file/{n}"} for n in versions(d, script)],
        "riwayat": list(reversed(history(d)))[:20],
        "youtube": youtube_state(fid),
        "youtube_awal": youtube_defaults(fid) if script else None,
        "youtube_channel": ((youtube_agent.status().get("channel") or {}).get("title") or "")
                           if youtube_agent.TOKEN_FILE.exists() else None,   # None = belum terhubung
        "status": status(fid),
        "sibuk": busy(),
        "blender": bool(B.find_blender()),
        "prompt_awal": prompt_awal(fid),
        "otomatis": bool(info.get("otomatis")),
        "bisa_jeda": can_pause(fid),
        "antrean": _queue_of(fid),
        "pustaka": [{"jenis": a["jenis"], "id": a["id"], "nama": a["nama"]}
                    for a in (director3d.options(script)["pustaka"] if script
                              else pustaka.untuk_film(info.get("pustaka")))],
        "gerak_tokoh_label": GERAK_TOKOH.get((script if script else info).get("gerak_tokoh") or "", GERAK_TOKOH[""]).split(" — ")[0],
    }


# ------------------------------------------------------------------ pekerjaan
# ------------------------------------------------------------------ lanjut otomatis (antrean film)
# Mode "Lanjut otomatis": begitu satu film selesai (atau gagal), server mencari film lain yang BELUM selesai dan
# DIIZINKAN (film.json "otomatis"), lalu langsung meneruskannya (sama dengan klik Lanjutkan). Film yang gagal
# dilewati sampai pengguna menanganinya sendiri. Keadaannya di studio3d/out/antrean.json.
ANTREAN = B.OUT_DIR / "antrean.json"
_queue_lock = threading.RLock()


def queue_state() -> dict:
    q = read_json(ANTREAN, {}) or {}
    return {"aktif": bool(q.get("aktif")), "gagal": [str(x) for x in q.get("gagal") or [] if FID_RE.match(str(x))],
            "pesan": str(q.get("pesan") or "")}


def _queue_save(**kw) -> dict:
    with _queue_lock:
        q = {**queue_state(), **kw}
        B.OUT_DIR.mkdir(parents=True, exist_ok=True)
        write_json(ANTREAN, q)
        return q


def queue_on() -> bool:
    return queue_state()["aktif"]


def set_queue(on: bool) -> None:
    """Nyalakan / matikan mode Lanjut otomatis (tanda film yang pernah gagal dihapus: mulai dari awal)."""
    _queue_save(aktif=bool(on), gagal=[], pesan="")


def set_auto(fid: str, on: bool) -> None:
    """Izinkan / larang film ini diteruskan sendiri oleh mode Lanjut otomatis. Isian lain film.json tidak berubah."""
    d = film_dir(fid)
    write_json(d / "film.json", {**(read_json(d / "film.json", {}) or {}), "otomatis": bool(on)})
    with _queue_lock:
        q = queue_state()
        if fid in q["gagal"]:
            _queue_save(gagal=[x for x in q["gagal"] if x != fid])


def _complete(d: Path, script: dict | None) -> bool:
    """Film ini sudah utuh (semua adegan jadi dan video akhirnya lebih baru daripada klip adegannya)?"""
    final = _final(d, script) if script else None
    if not final:
        return False
    clips = [d / f"adegan_{i + 1:02d}" / f"adegan_{i + 1:02d}.mp4" for i in range(len(script.get("adegan") or []))]
    try:
        if not clips or not all(c.exists() and (c.parent / "selesai").exists() for c in clips):
            return False
        return final.stat().st_mtime >= max(c.stat().st_mtime for c in clips) - 1
    except OSError:
        return False


def waiting() -> list[dict]:
    """Film yang diizinkan lanjut otomatis dan belum selesai, urut dari yang paling lama dibuat."""
    out, gagal = [], set(queue_state()["gagal"])
    if not B.OUT_DIR.exists():
        return out
    for d in B.OUT_DIR.glob("film_*"):
        fid = d.name[5:]
        if not d.is_dir() or not FID_RE.match(fid):
            continue
        info = read_json(d / "film.json", {}) or {}
        if not info.get("otomatis"):
            continue
        script = _script(d)
        if (not script and not str(info.get("cerita") or "").strip()) or _complete(d, script):
            continue
        st = status(fid)
        out.append({"id": fid, "judul": (script or {}).get("judul") or info.get("nama") or fid,
                    "dibuat": info.get("dibuat") or d.stat().st_mtime, "running": st["running"],
                    "jeda": st.get("state") == "paused",   # dijeda pengguna: menunggu tombol Lanjutkan
                    "gagal": fid in gagal, "pesan": (st.get("message") or "") if st.get("state") == "error" else ""})
    return sorted(out, key=lambda f: f["dibuat"])


def queue_view() -> dict:
    q = queue_state()
    return {"aktif": q["aktif"], "pesan": q["pesan"], "menunggu": waiting(), "sibuk": busy()}


def _queue_of(fid: str) -> dict:
    q = queue_state()
    return {"aktif": q["aktif"], "gagal": fid in q["gagal"]}


def kick() -> str | None:
    """Mode Lanjut otomatis aktif dan tidak ada film yang diproses: mulai film berikutnya yang menunggu.
    Mengembalikan id film yang dimulai (None kalau tidak ada yang dimulai)."""
    with _queue_lock:
        if not queue_on() or busy() or busy_elsewhere():
            return None
        old = stale_code()
        if old:
            _queue_save(pesan=f"Antrean berhenti karena kode aplikasi diperbarui ({old}). Tutup aplikasinya lalu buka "
                              "lagi, kemudian klik Mulai antrean.")
            return None
        for f in waiting():
            if f["gagal"] or f["running"] or f["jeda"]:
                continue
            if start(f["id"], "lanjut", auto=True) is None:
                _queue_save(pesan="")
                return f["id"]
    return None


def _job(fid: str, mode: str, params: dict) -> None:
    """Pekerjaan film di thread latar; sesudahnya mode Lanjut otomatis meneruskan film berikutnya."""
    _run(fid, mode, params)
    try:
        if status(fid).get("state") == "paused":
            return   # dijeda pengguna: antrean tidak langsung memulai film lain (jeda = semuanya tenang dulu)
        with _queue_lock:
            q = queue_state()
            gagal = [x for x in q["gagal"] if x != fid]
            if status(fid).get("state") == "error":
                gagal.append(fid)   # film gagal dilewati antrean sampai dijalankan lagi oleh pengguna
            elif params.get("_otomatis") and any(f["id"] == fid for f in waiting()):
                # diteruskan antrean, berakhir tanpa galat, tetapi filmnya tetap belum utuh: jangan diulang terus
                gagal.append(fid)
            if gagal != q["gagal"]:
                _queue_save(gagal=gagal)
        kick()
    except Exception:  # noqa: BLE001 - antrean tidak boleh menjatuhkan thread pekerjaan
        try:
            traceback.print_exc()
        except UnicodeError:
            pass


def start(fid: str, mode: str, auto: bool = False, **params) -> str | None:
    """Mulai pekerjaan di latar belakang. Mengembalikan pesan kesalahan, atau None kalau berhasil dimulai.
    auto=True = dimulai oleh mode Lanjut otomatis (dicatat di log film)."""
    if auto:
        params["_otomatis"] = True
    film_dir(fid)
    if status(fid).get("external"):
        return "Film ini sedang dikerjakan proses lain."
    old = stale_code()
    if old:
        return RESTART.format(name=old)
    with _lock:
        if _active["fid"]:
            return ("Film ini masih diproses." if _active["fid"] == fid
                    else f"Film lain ({_active['fid']}) masih diproses. Tunggu sampai selesai dulu.")
        _active["fid"], _active["sync"] = fid, False
        _pause.discard(fid)
        _status.pop(fid, None)   # pekerjaan baru: log mulai dari kosong
    threading.Thread(target=_job, args=(fid, mode, params), daemon=True).start()
    return None


def _run(fid: str, mode: str, params: dict) -> None:
    d = film_dir(fid)
    info = settings(fid)
    try:
        detik = int(info["detik"])
    except (TypeError, ValueError):
        detik = 40
    new_table = "baru_panjang" if detik >= director3d.LONG_FROM else "baru"
    table = STAGES[mode if mode in ("tata_ulang", "bunyi") else ("ada" if _script(d) else new_table)]
    sfx = info["efek_suara"] if info.get("efek_suara") in bunyi.TINGKAT_DB else ""
    _set(fid, state="running", mode=mode, progress=0, started=time.time(), message=f"Mulai: {MODES.get(mode, mode)}")
    if params.get("_otomatis"):
        _set(fid, message="Lanjut otomatis: film ini diteruskan sendiri oleh aplikasi karena tidak ada film lain yang "
                          "sedang diproses.")
    top = [0]   # batang progres tidak pernah mundur (di video panjang beberapa tahap berjalan berselang-seling)

    def cek_jeda() -> None:
        # titik aman: tiap baris log / kemajuan. Selama Claude masih menata ulang (rencana belum tersimpan) jeda
        # ditunda sampai rencananya tersimpan, supaya catatan tata ulang tidak hilang di tengah jalan.
        if fid in _pause and not _active["tunda"]:
            raise Jeda()

    def dijeda() -> None:
        _set(fid, state="paused", pausing=False,
             message="Dijeda. Klik Lanjutkan untuk meneruskan: yang sudah jadi tidak dibuat ulang.")

    def log(msg) -> None:
        cek_jeda()
        _set(fid, message=str(msg))

    def prog(stage: str, frac: float, msg: str = "") -> None:
        cek_jeda()
        kw = {"message": msg} if msg else {}
        if stage in table:
            lo, hi = table[stage]
            top[0] = max(top[0], int(lo + (hi - lo) * min(max(frac, 0.0), 1.0)))
            kw["progress"] = top[0]
        if kw:
            _set(fid, collapse=True, **kw)

    entry = None
    try:
        if not B.find_blender():
            raise RuntimeError("Blender belum ada. Unduh Blender portable (zip) dan ekstrak ke folder 'blender' proyek ini.")
        if mode == "tata_ulang":
            notes = str(params.get("catatan") or "").strip()
            allow = bool(params.get("izinkan_narasi"))
            entry = _history_put(d, {"waktu": time.time(), "catatan": notes, "izinkan_narasi": allow,
                                     "status": "berjalan"})
            _active["tunda"] = True   # sampai rencana baru tersimpan (status "render") atau tata ulangnya berakhir
            # film berefek suara: permintaan tentang bunyi dikerjakan perancang bunyi (tanpa merender apa pun);
            # kalau SEMUA catatannya tentang bunyi, gambarnya tidak ditata ulang sama sekali
            sound, old = None, _script(d)
            if sfx and notes and old and bunyi.ada(d):
                prog("storyboard", 0.0, "Claude memeriksa permintaan tentang efek suara ...")
                try:
                    sound = bunyi.ubah(old, d, notes, director3d.scene_times(d, len(old["adegan"])), log)
                except Exception as e:   # noqa: BLE001 - permintaan lain tetap dikerjakan
                    log(f"   WARNING permintaan tentang efek suara dilewati: {str(e).strip().splitlines()[0][:200]}")
            if sound and not sound["lain"]:
                log("Catatanmu hanya tentang efek suara: gambar tidak ditata ulang.")
                res = {"ringkasan": [], "berubah": [], "benda": [], "narasi": [], "teks": []}
            else:
                res = director3d.restage(d, log, notes=notes + (bunyi.CATATAN_SUTRADARA if sound else ""),
                                         allow_narration=allow, only_changed=True, progress=prog)
            entry.update(ringkasan=(sound["ringkasan"] if sound else []) + res["ringkasan"], berubah=res["berubah"],
                         benda=res["benda"], narasi=res["narasi"])
            entry["teks"] = res.get("teks") or []
            entry["bunyi"] = sound["berubah"] if sound else []
            if not res["berubah"] and not res.get("teks") and not entry["bunyi"]:
                entry["status"] = "tanpa_perubahan"
                _set(fid, state="done", progress=100,
                     message="Selesai: tidak ada adegan yang berubah (lihat ringkasan Claude di riwayat).")
                return
            entry["versi"] = _keep_version(d)
            # rencana sudah diperbarui; tinggal merender adegan yang berubah (kalau hanya teks layar yang berubah:
            # tidak ada yang dirender, videonya cukup digabung ulang)
            entry["status"] = "render"
            _history_put(d, entry)
            _active["tunda"] = False
        elif mode == "render_ulang":
            _keep_version(d)
            for x in d.glob("adegan_*"):
                (x / "selesai").unlink(missing_ok=True)
        elif mode == "bunyi":   # efek suara / backsound diubah: video lama disimpan sebagai pembanding, lalu digabung ulang
            _keep_version(d)
        director3d.make(info["cerita"], d, detik, voice=info["suara"], model=info["model"],
                        quality=info["kualitas"], language=info["bahasa"], log=log, progress=prog,
                        fmt=info["format"] if info["format"] in FORMATS else "tegak",
                        sets=director3d.min_sets(info.get("latar_min")), opts=film_options(fid), sfx=sfx,
                        music=music_of(info))
        posters(d)
        if entry:
            entry["status"] = "selesai"
        else:   # "Lanjutkan" setelah tata ulang yang rendernya terputus: tandai tata ulang itu selesai
            for h in history(d):
                if h.get("status") == "render":
                    _history_put(d, {**h, "status": "selesai"})
        _set(fid, state="done", progress=100, message="Selesai ✓")
    except Jeda:
        dijeda()
    except Exception as e:  # noqa: BLE001 - kesalahan apa pun ditampilkan di halaman
        if fid in _pause and not _active["tunda"]:
            dijeda()   # Blender dihentikan oleh tombol Jeda: itu bukan kegagalan render
            return
        text = str(e).strip() or e.__class__.__name__
        if entry and entry.get("status") == "berjalan":
            entry.update(status="gagal", galat=text.splitlines()[0][:300])
        if "\n" in text:
            _set(fid, message=text[-3000:])
        _set(fid, state="error", message=f"Error: {text.splitlines()[0][:300]}")
        try:
            traceback.print_exc()
        except UnicodeError:
            pass
    finally:
        if entry:
            try:
                _history_put(d, entry)
            except OSError:
                pass
        with _lock:
            _active["fid"], _active["sync"], _active["tunda"] = None, False, False
            _pause.discard(fid)
