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
Hanya SATU film yang diproses dalam satu waktu (Blender memakai seluruh prosesor).
"""
import os
import re
import shutil
import subprocess
import threading
import time
import traceback
from pathlib import Path

from agents import blender_agent as B
from agents import director3d, klip_asli, youtube_agent
from config import FFMPEG
from projects_store import process_alive, read_json, write_json

FID_RE = re.compile(r"^[a-z0-9_]{1,40}$")
POSTER_RE = re.compile(r"^adegan_\d{2,3}/poster\.jpg$")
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
MODES = {"buat": "Membuat film", "lanjut": "Melanjutkan", "tata_ulang": "Tata ulang", "render_ulang": "Render ulang"}
DEFAULTS = {"nama": "", "cerita": "", "detik": 40, "kualitas": "standar", "suara": "", "model": "",
            "bahasa": "Bahasa Indonesia", "format": "tegak", "latar_min": 0, "gaya": "", "teks_layar": False,
            "jenis": ""}
GAYA = director3d.GAYA       # gaya gambar: "" = realistis (bawaan), "auto" = Claude memilih, "datar", "clay", ...
JENIS = director3d.JENIS     # jenis video: "" = cerita/penjelasan | "promosi"
IMAGES_MAX = director3d.IMAGES_MAX
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
IMAGE_SIDE = 2160            # gambar lebih besar dari ini diperkecil (cukup untuk video 1080p)
VIDEO_EXT = klip_asli.EXT    # klip video asli milik pengguna (rekaman produk, testimoni) yang disisipkan ke film
VIDEO_MAX = klip_asli.MAKS
VIDEO_SUARA = klip_asli.SUARA          # "narator" = narator bicara di atasnya | "asli" = suara videonya sendiri
VIDEO_TAMPILAN = klip_asli.TAMPILAN    # "utuh" = seluruh gambar tampil | "penuh" = memenuhi layar (tepi terpotong)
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
    files = [_ROOT / n for n in ("app.py", "films.py", "channel.py", "jobs.py", "config.py")]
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
_active: dict = {"fid": None}
_status: dict[str, dict] = {}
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


def film_options(fid: str) -> dict:
    """Pilihan film untuk sutradara: gaya gambar, teks di layar, jenis video, gambar & klip video pengguna."""
    info = settings(fid)
    return director3d.options({"gaya": info.get("gaya"), "teks_layar": info.get("teks_layar"),
                               "jenis": info.get("jenis"), "gambar": images(fid), "klip": videos(fid)})


def create(nama: str, cerita: str, detik: int, kualitas: str, suara: str, model: str, bahasa: str,
           bentuk: str = "tegak", latar_min=0, gaya: str = "", teks_layar: bool = False, jenis: str = "") -> str:
    """Buat folder film baru + film.json. Mengembalikan id film. bentuk = "tegak" (9:16) | "mendatar" (16:9).
    latar_min = jumlah latar (lokasi) minimal yang diminta pengguna; 0 / kosong = Claude yang menentukan.
    gaya = gaya gambar (kunci GAYA: "" realistis, "auto" = Claude memilih, "datar", "anime", ...); teks_layar = balon kata/label/kartu angka di atas gambar;
    jenis = "" cerita/penjelasan | "promosi". Gambar pengguna disimpan sesudahnya dengan save_images(), klip video
    asli dengan save_videos()."""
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
                                 "jenis": jenis if jenis in JENIS else "", "dibuat": time.time()})
    return fid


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
    """Berkas yang boleh diberikan ke halaman: video jadi, versi lama, dan gambar kecil tiap adegan."""
    d = film_dir(fid)
    script = _script(d)
    final = director3d.final_path(d, script).name if script else ""
    return bool(POSTER_RE.match(name)) or name == final or name in versions(d, script)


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
        out.append({"id": fid, "judul": (script or {}).get("judul") or info.get("nama") or fid,
                    "has_video": bool(final), "running": status(fid)["running"],
                    "waktu": final.stat().st_mtime if final else info.get("dibuat") or d.stat().st_mtime})
    return sorted(out, key=lambda f: f["waktu"], reverse=True)


# ------------------------------------------------------------------ status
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
        if kw.get("state") not in ("done", "error", "running") and now - _last_write.get(fid, 0) < WRITE_EVERY:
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
        _active["fid"] = fid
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
        "gambar": [{"id": g["id"], "nama": g.get("nama") or "", "catatan": g.get("catatan") or ""} for g in images(fid)],
        "klip": [{"id": k["id"], "nama": k.get("nama") or "", "catatan": k.get("catatan") or "",
                  "durasi": float(k.get("durasi") or 0), "asli": k.get("suara") == "asli",
                  "adegan": [s["n"] for s in scenes if s["klip"] and s["klip"]["id"] == k["id"]]} for k in videos(fid)],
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
    }


# ------------------------------------------------------------------ pekerjaan
def start(fid: str, mode: str, **params) -> str | None:
    """Mulai pekerjaan di latar belakang. Mengembalikan pesan kesalahan, atau None kalau berhasil dimulai."""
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
        _active["fid"] = fid
        _status.pop(fid, None)   # pekerjaan baru: log mulai dari kosong
    threading.Thread(target=_run, args=(fid, mode, params), daemon=True).start()
    return None


def _run(fid: str, mode: str, params: dict) -> None:
    d = film_dir(fid)
    info = settings(fid)
    try:
        detik = int(info["detik"])
    except (TypeError, ValueError):
        detik = 40
    new_table = "baru_panjang" if detik >= director3d.LONG_FROM else "baru"
    table = STAGES["tata_ulang" if mode == "tata_ulang" else ("ada" if _script(d) else new_table)]
    _set(fid, state="running", mode=mode, progress=0, started=time.time(), message=f"Mulai: {MODES.get(mode, mode)}")
    top = [0]   # batang progres tidak pernah mundur (di video panjang beberapa tahap berjalan berselang-seling)

    def log(msg) -> None:
        _set(fid, message=str(msg))

    def prog(stage: str, frac: float, msg: str = "") -> None:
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
            res = director3d.restage(d, log, notes=notes, allow_narration=allow, only_changed=True, progress=prog)
            entry.update(ringkasan=res["ringkasan"], berubah=res["berubah"], benda=res["benda"], narasi=res["narasi"])
            entry["teks"] = res.get("teks") or []
            if not res["berubah"] and not res.get("teks"):
                entry["status"] = "tanpa_perubahan"
                _set(fid, state="done", progress=100,
                     message="Selesai: tidak ada adegan yang berubah (lihat ringkasan Claude di riwayat).")
                return
            entry["versi"] = _keep_version(d)
            # rencana sudah diperbarui; tinggal merender adegan yang berubah (kalau hanya teks layar yang berubah:
            # tidak ada yang dirender, videonya cukup digabung ulang)
            entry["status"] = "render"
            _history_put(d, entry)
        elif mode == "render_ulang":
            _keep_version(d)
            for x in d.glob("adegan_*"):
                (x / "selesai").unlink(missing_ok=True)
        director3d.make(info["cerita"], d, detik, voice=info["suara"], model=info["model"],
                        quality=info["kualitas"], language=info["bahasa"], log=log, progress=prog,
                        fmt=info["format"] if info["format"] in FORMATS else "tegak",
                        sets=director3d.min_sets(info.get("latar_min")), opts=film_options(fid))
        posters(d)
        if entry:
            entry["status"] = "selesai"
        else:   # "Lanjutkan" setelah tata ulang yang rendernya terputus: tandai tata ulang itu selesai
            for h in history(d):
                if h.get("status") == "render":
                    _history_put(d, {**h, "status": "selesai"})
        _set(fid, state="done", progress=100, message="Selesai ✓")
    except Exception as e:  # noqa: BLE001 - kesalahan apa pun ditampilkan di halaman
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
            _active["fid"] = None
