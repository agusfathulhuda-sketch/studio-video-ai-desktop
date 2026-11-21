"""Penyimpanan proyek: satu folder per proyek di ./projects/<id>/."""
import json
import re
import secrets
import threading
import time
from pathlib import Path

from config import PROJECTS_DIR

ID_RE = re.compile(r"^[a-z0-9-]{4,64}$")


def project_dir(pid: str) -> Path:
    if not ID_RE.match(pid):
        raise ValueError("ID proyek tidak valid")
    return PROJECTS_DIR / pid


def new_project(settings: dict) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", settings.get("topic", "video").lower()).strip("-")[:32] or "video"
    pid = f"{time.strftime('%Y%m%d')}-{slug}-{secrets.token_hex(2)}"
    d = project_dir(pid)
    d.mkdir(parents=True)
    write_json(d / "settings.json", settings)
    return pid


def list_projects() -> list[dict]:
    out = []
    for d in sorted(PROJECTS_DIR.iterdir(), reverse=True):
        if not d.is_dir() or not ID_RE.match(d.name):
            continue
        settings = read_json(d / "settings.json", {})
        script = read_json(d / "script.json", {})
        out.append({
            "id": d.name,
            "topic": settings.get("topic", d.name),
            "title": script.get("title", ""),
            "has_video": (d / "final.mp4").exists(),
        })
    return out


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + f".{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    # Di Windows, rename gagal kalau file tujuan sedang dibuka proses lain / antivirus:
    # coba lagi dengan jeda yang makin panjang (total ±5 detik).
    delay = 0.05
    for attempt in range(20):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if attempt == 19:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(delay)
            delay = min(delay * 1.5, 0.3)
