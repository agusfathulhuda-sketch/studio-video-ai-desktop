"""Aset milik user (foto produk, screenshot, logo, klip video) per proyek.

Disimpan di projects/<id>/media/assets/ dengan nama aman (a1.png, a2.mp4, ...), daftarnya
di projects/<id>/assets.json. Folder media/ juga dipakai Remotion sebagai "public dir".
"""
import base64
import io
import re
import subprocess
from pathlib import Path

from config import FFMPEG
from projects_store import read_json, write_json

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
VIDEO_EXT = {".mp4", ".mov", ".webm", ".m4v"}
MAX_SIDE = 2160  # gambar lebih besar dari ini diperkecil (cukup untuk video 1080x1920)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def media_dir(pdir: Path) -> Path:
    return pdir / "media"


def assets_dir(pdir: Path) -> Path:
    d = media_dir(pdir) / "assets"
    d.mkdir(parents=True, exist_ok=True)
    return d


def load(pdir: Path) -> list[dict]:
    return read_json(pdir / "assets.json", []) or []


def by_id(pdir: Path) -> dict[str, dict]:
    return {a["id"]: a for a in load(pdir)}


def _next_id(assets: list[dict]) -> str:
    nums = [int(a["id"][1:]) for a in assets if re.fullmatch(r"a\d+", a.get("id", ""))]
    return f"a{max(nums, default=0) + 1}"


def _save_image(src: bytes, dest_stem: Path) -> dict:
    from PIL import Image, ImageOps

    try:
        img = Image.open(io.BytesIO(src))
        img.seek(0)  # GIF animasi: ambil frame pertama
        img = ImageOps.exif_transpose(img)  # foto HP sering tersimpan miring
    except Exception as e:  # noqa: BLE001
        raise ValueError("file gambar tidak bisa dibaca") from e
    has_alpha = img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info)
    if has_alpha:
        img = img.convert("RGBA")
        lo, _hi = img.getchannel("A").getextrema()
        has_alpha = lo < 250  # benar-benar ada bagian transparan
    if not has_alpha:
        img = img.convert("RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    if has_alpha:
        path = dest_stem.with_suffix(".png")
        img.save(path, "PNG", optimize=True)
    else:
        path = dest_stem.with_suffix(".jpg")
        img.save(path, "JPEG", quality=92)
    thumb = img.copy()
    thumb.thumbnail((480, 480))
    thumb_path = dest_stem.with_name(dest_stem.name + "_thumb.png" if has_alpha else dest_stem.name + "_thumb.jpg")
    thumb.save(thumb_path)
    return {"kind": "image", "file": path.name, "thumb": thumb_path.name, "w": img.width, "h": img.height,
            "alpha": has_alpha, "duration": 0}


def probe_video(path: Path) -> dict:
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", str(path)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    info = r.stderr
    m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", info)
    duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0
    w = h = 0
    for line in info.splitlines():
        if "Video:" in line:
            dm = re.search(r"\b(\d{2,5})x(\d{2,5})\b", line)
            if dm:
                w, h = int(dm.group(1)), int(dm.group(2))
                break
    if re.search(r"rotation of -?90", info):
        w, h = h, w
    if not duration or not w:
        raise ValueError("file video tidak bisa dibaca")
    return {"duration": round(duration, 2), "w": w, "h": h}


def _save_video(src: bytes, dest_stem: Path, ext: str) -> dict:
    path = dest_stem.with_suffix(ext)
    path.write_bytes(src)
    try:
        meta = probe_video(path)
    except ValueError:
        path.unlink(missing_ok=True)
        raise
    thumb_path = dest_stem.with_name(dest_stem.name + "_thumb.jpg")
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-ss", str(min(1.0, meta["duration"] / 2)), "-i", str(path),
                    "-frames:v", "1", "-vf", "scale='min(480,iw)':-2", str(thumb_path)],
                   capture_output=True, creationflags=NO_WINDOW)
    return {"kind": "video", "file": path.name, "thumb": thumb_path.name if thumb_path.exists() else "",
            "w": meta["w"], "h": meta["h"], "alpha": False, "duration": meta["duration"]}


def add(pdir: Path, filename: str, data: bytes, note: str = "") -> dict:
    ext = Path(filename or "").suffix.lower()
    if ext in (".heic", ".heif"):
        raise ValueError(f"{filename}: format HEIC belum didukung, ubah ke JPG/PNG dulu")
    if ext not in IMAGE_EXT | VIDEO_EXT:
        raise ValueError(f"{filename}: format tidak didukung (pakai PNG/JPG/WEBP atau MP4/MOV/WEBM)")
    if not data:
        raise ValueError(f"{filename}: file kosong")
    assets = load(pdir)
    aid = _next_id(assets)
    stem = assets_dir(pdir) / aid
    try:
        meta = _save_image(data, stem) if ext in IMAGE_EXT else _save_video(data, stem, ext)
    except ValueError as e:
        raise ValueError(f"{filename}: {e}") from e
    asset = {"id": aid, "name": Path(filename).name[:120], "note": note.strip()[:500], **meta}
    assets.append(asset)
    write_json(pdir / "assets.json", assets)
    return asset


def update_note(pdir: Path, aid: str, note: str) -> None:
    assets = load(pdir)
    for a in assets:
        if a["id"] == aid:
            a["note"] = note.strip()[:500]
    write_json(pdir / "assets.json", assets)


def remove(pdir: Path, aid: str) -> None:
    assets = load(pdir)
    keep = []
    for a in assets:
        if a["id"] == aid:
            for name in (a.get("file"), a.get("thumb")):
                if name:
                    (assets_dir(pdir) / name).unlink(missing_ok=True)
        else:
            keep.append(a)
    write_json(pdir / "assets.json", keep)


def describe(a: dict) -> str:
    if a["kind"] == "video":
        kind = f"video clip, {a['duration']:.1f} s, {a['w']}x{a['h']} (the image below is one frame of it)"
    else:
        kind = f"image, {a['w']}x{a['h']}, transparent background: {'yes' if a.get('alpha') else 'no'}"
    note = a.get("note") or "-"
    return f"Asset {a['id']}: {kind}. Original filename: '{a.get('name', '')}'. User note: {note}"


def for_claude(pdir: Path, limit: int = 12) -> list[tuple[str, str, str]]:
    """[(keterangan, media_type, base64)] — gambar diperkecil supaya hemat token."""
    from PIL import Image

    out = []
    for a in load(pdir)[:limit]:
        src = assets_dir(pdir) / (a["file"] if a["kind"] == "image" else a.get("thumb") or "")
        b64, media_type = "", ""
        if src.is_file():
            try:
                img = Image.open(src)
                img.thumbnail((1024, 1024))
                buf = io.BytesIO()
                if img.mode == "RGBA":
                    img.save(buf, "PNG")
                    media_type = "image/png"
                else:
                    img.convert("RGB").save(buf, "JPEG", quality=85)
                    media_type = "image/jpeg"
                b64 = base64.b64encode(buf.getvalue()).decode()
            except Exception:  # noqa: BLE001 - tanpa gambar pun Claude masih dapat keterangannya
                b64 = ""
        out.append((describe(a), media_type, b64))
    return out
