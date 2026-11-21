"""UI Flask untuk pipeline video:
Claude (sutradara: scene, narasi, prompt ilustrasi, penempatan aset) → OpenAI Image (ilustrasi)
→ OpenAI TTS (suara) → Whisper + Remotion + FFmpeg (video).

Jalankan:  .venv\\Scripts\\python app.py   lalu buka http://127.0.0.1:5000
"""
import os
import re
import subprocess
import time
from pathlib import Path

from flask import Flask, abort, jsonify, redirect, render_template, request, send_from_directory, url_for

import jobs
from agents import assets as assets_store
from agents import elevenlabs, image_agent
from agents.script_agent import claude_max_status, clean_script
from config import (ART_STYLES, ASSETS_DIR, CLAUDE_MODEL, DEFAULT_IMAGE_QUALITY, DEFAULT_VOICE, DEFAULT_VOICE_PROVIDER,
                    IMAGE_QUALITIES,
                    OPENAI_IMAGE_MODEL, OPENAI_TTS_MODEL, OPENAI_VOICES, SCRIPT_PROVIDER)
from projects_store import list_projects, new_project, project_dir, read_json, write_json

# Naikkan setiap kali UI/JS berubah (samakan dengan APP_VERSION di static/project.js),
# supaya halaman bisa mendeteksi kalau yang menjawab masih server versi lama.
APP_VERSION = "2.3"

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 600 * 1024 * 1024  # total upload per request (video aset bisa besar)

LANGUAGES = ["Bahasa Indonesia", "English", "Bahasa Melayu", "Basa Jawa"]
DURATIONS = [30, 45, 60, 90]
SERVABLE = re.compile(
    r"^(voice\.wav|final\.mp4|cover\.jpg|audio/scene_\d{2}\.wav"
    r"|media/assets/a\d+(_thumb)?\.(png|jpg|jpeg|webp|gif|bmp|mp4|mov|webm|m4v)"
    r"|media/images/[0-9a-f]{12}\.jpg|media/sprites/[0-9a-z_]{4,40}\.png)$"
)
AID = re.compile(r"^a\d+$")


def bgm_files() -> list[str]:
    return sorted(p.name for p in ASSETS_DIR.iterdir() if p.suffix.lower() in {".mp3", ".wav", ".m4a", ".aac"})


def settings_from_form(form, base: dict | None = None) -> dict:
    s = dict(base or {})
    for key in ["topic", "content", "language", "style", "art_notes", "voice_provider", "voice",
                "voice_notes", "brand", "bgm", "el_voice", "el_model"]:
        if key in form:
            s[key] = form.get(key, "").strip()
    for key, allowed in [("narration_mode", ["rewrite", "verbatim"]), ("art_style", list(ART_STYLES)),
                         ("visual_mode", ["animation", "mixed", "illustration"]),
                         ("image_quality", IMAGE_QUALITIES)]:
        if form.get(key) in allowed:
            s[key] = form.get(key)
    for key, cast, lo, hi in [("duration", int, 15, 180), ("speed", float, 0.5, 2.0), ("bgm_volume", float, 0.0, 1.0)]:
        if key in form:
            try:
                s[key] = min(max(cast(form.get(key)), lo), hi)
            except (TypeError, ValueError):
                pass
    if not s.get("topic") and s.get("content"):
        first = s["content"].strip().splitlines()[0]
        s["topic"] = first[:60] + ("…" if len(first) > 60 else "")
    return s


def save_uploads(pid: str, files, notes: list[str]) -> list[str]:
    """Simpan file aset yang di-upload. Mengembalikan pesan error untuk file yang ditolak."""
    d = project_dir(pid)
    errors = []
    for i, f in enumerate(files):
        if not f or not f.filename:
            continue
        try:
            assets_store.add(d, f.filename, f.read(), notes[i] if i < len(notes) else "")
        except ValueError as e:
            errors.append(str(e))
    return errors


def keys_status() -> dict:
    if SCRIPT_PROVIDER == "api":
        ok = bool(os.getenv("ANTHROPIC_API_KEY"))
        claude = {"ok": ok, "label": "Claude API ✓" if ok else "Claude API ✗ key belum diisi"}
    else:
        st = claude_max_status()
        if not st["found"]:
            claude = {"ok": False, "label": "Claude Max ✗ Claude Code tidak ditemukan"}
        elif not st["logged_in"]:
            claude = {"ok": False, "label": "Claude Max ✗ belum login"}
        else:
            claude = {"ok": True, "label": f"Claude Max ✓ {st['plan']}".strip()}
    return {"claude": claude, "openai": bool(os.getenv("OPENAI_API_KEY")), "elevenlabs": bool(elevenlabs.api_key())}


@app.context_processor
def inject_globals():
    return {
        "voices": OPENAI_VOICES,
        "el_voices": elevenlabs.list_voices(),
        "el_voices_error": elevenlabs.voices_error(),
        "el_models": elevenlabs.MODELS,
        "default_el_model": elevenlabs.DEFAULT_MODEL,
        "default_voice_provider": DEFAULT_VOICE_PROVIDER,
        "languages": LANGUAGES,
        "durations": DURATIONS,
        "art_styles": ART_STYLES,
        "image_qualities": IMAGE_QUALITIES,
        "default_image_quality": DEFAULT_IMAGE_QUALITY,
        "default_voice": DEFAULT_VOICE,
        "claude_model": CLAUDE_MODEL,
        "tts_model": OPENAI_TTS_MODEL,
        "image_model": OPENAI_IMAGE_MODEL,
        "app_version": APP_VERSION,
        "keys": keys_status(),
    }


@app.get("/api/_version")
def api_version():
    return jsonify({"app": "studio-video-ai", "version": APP_VERSION, "pid": os.getpid()})


@app.get("/")
def index():
    return render_template("index.html", projects=list_projects(), bgms=bgm_files())


@app.post("/projects")
def create_project():
    settings = settings_from_form(request.form)
    if not settings.get("content"):
        return redirect(url_for("index"))
    pid = new_project(settings)
    for err in save_uploads(pid, request.files.getlist("assets"), request.form.getlist("asset_note")):
        jobs.note(pid, f"Aset dilewati: {err}")
    if request.form.get("autorun") == "all":
        jobs.start(pid, "all")
    else:
        jobs.start(pid, "script")
    return redirect(url_for("project_page", pid=pid))


def _pdir(pid: str):
    try:
        d = project_dir(pid)
    except ValueError:
        abort(404)
    if not d.exists():
        abort(404)
    return d


@app.get("/p/<pid>")
def project_page(pid):
    d = _pdir(pid)
    return render_template("project.html", pid=pid, settings=read_json(d / "settings.json", {}), bgms=bgm_files())


@app.get("/api/p/<pid>")
def api_project(pid):
    d = _pdir(pid)
    files = {name: int((d / name).stat().st_mtime) for name in ["voice.wav", "final.mp4", "cover.jpg"] if (d / name).exists()}
    script = read_json(d / "script.json")
    images, sprites = [], {}
    if script:
        try:
            script = clean_script(script)  # naskah format lama ikut diubah ke format baru
            images = [image_agent.image_rel(d, script, sc) for sc in script["scenes"]]
            for m in script.get("cast", []):
                sp = image_agent.sprite_path(d, script, m["name"])
                sprites[m["name"]] = f"/files/{pid}/media/sprites/{sp.name}" if sp else None
        except RuntimeError:
            pass
    return jsonify({
        "settings": read_json(d / "settings.json", {}),
        "script": script,
        "images": [f"/files/{pid}/media/{p}" if p else None for p in images],
        "sprites": sprites,
        "assets": [
            {**a, "url": f"/files/{pid}/media/assets/{a['file']}",
             "thumb_url": f"/files/{pid}/media/assets/{a['thumb'] or a['file']}"}
            for a in assets_store.load(d)
        ],
        "voice": read_json(d / "voice.json"),
        "voice_stale": jobs.voice_is_stale(pid),
        "status": jobs.status(pid),
        "files": files,
    })


@app.post("/api/p/<pid>/script")
def api_save_script(pid):
    d = _pdir(pid)
    data = request.get_json(silent=True) or {}
    try:
        script = clean_script(data, [a["id"] for a in assets_store.load(d)])
    except RuntimeError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    write_json(d / "script.json", script)
    return jsonify({"ok": True, "voice_stale": jobs.voice_is_stale(pid)})


@app.post("/api/p/<pid>/settings")
def api_save_settings(pid):
    d = _pdir(pid)
    settings = settings_from_form(request.form, read_json(d / "settings.json", {}))
    write_json(d / "settings.json", settings)
    return jsonify({"ok": True, "settings": settings})


@app.post("/api/p/<pid>/run/<step>")
def api_run(pid, step):
    _pdir(pid)
    if step not in jobs.STEP_LABELS:
        abort(404)
    params = {}
    if step == "images":
        body = request.get_json(silent=True) or {}
        if isinstance(body.get("scene"), int):
            params["scene"] = body["scene"]
        if isinstance(body.get("sprite"), str):
            params["sprite"] = body["sprite"]
    if step == "revise":
        params["feedback"] = (request.get_json(silent=True) or {}).get("feedback", "").strip()
        if not params["feedback"]:
            return jsonify({"ok": False, "error": "Tulis dulu feedback revisinya."}), 400
    if step in ("images", "voice", "render", "revise") and not (_pdir(pid) / "script.json").exists():
        return jsonify({"ok": False, "error": "Naskah belum ada."}), 400
    if not jobs.start(pid, step, **params):
        return jsonify({"ok": False, "error": "Masih ada proses yang berjalan."}), 409
    return jsonify({"ok": True})


@app.post("/api/p/<pid>/assets")
def api_upload_assets(pid):
    _pdir(pid)
    if jobs.status(pid).get("running"):
        return jsonify({"ok": False, "error": "Tunggu proses yang sedang berjalan selesai dulu."}), 409
    errors = save_uploads(pid, request.files.getlist("assets"), request.form.getlist("asset_note"))
    return jsonify({"ok": True, "errors": errors})


@app.post("/api/p/<pid>/assets/<aid>")
def api_update_asset(pid, aid):
    d = _pdir(pid)
    if not AID.match(aid):
        abort(404)
    assets_store.update_note(d, aid, str((request.get_json(silent=True) or {}).get("note", "")))
    return jsonify({"ok": True})


@app.delete("/api/p/<pid>/assets/<aid>")
def api_delete_asset(pid, aid):
    d = _pdir(pid)
    if not AID.match(aid):
        abort(404)
    if jobs.status(pid).get("running"):
        return jsonify({"ok": False, "error": "Tunggu proses yang sedang berjalan selesai dulu."}), 409
    assets_store.remove(d, aid)
    return jsonify({"ok": True})


@app.get("/files/<pid>/<path:name>")
def project_file(pid, name):
    d = _pdir(pid)
    if not SERVABLE.match(name):
        abort(404)
    return send_from_directory(d, name, as_attachment=request.args.get("download") == "1")


def port_in_use(port: int) -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _listening_pids(port: int) -> set[int]:
    out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True,
                         errors="replace", creationflags=NO_WINDOW).stdout
    pids = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(f":{port}") and parts[3].upper() == "LISTENING":
            pids.add(int(parts[4]))
    return pids


def _cmdline(pid: int) -> str:
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine"],
                       capture_output=True, text=True, errors="replace", creationflags=NO_WINDOW)
    return r.stdout.strip()


def _is_our_app(port: int) -> bool:
    """Yang menjawab di port ini benar-benar Studio Video AI (versi berapa pun)?"""
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as r:
            return b"Studio Video AI" in r.read(20000)
    except Exception:  # noqa: BLE001
        return False


def replace_old_server(port: int) -> bool:
    """Hentikan server Studio Video AI lama yang masih memakai port ini. False = port dipakai program lain."""
    if os.name != "nt" or not _is_our_app(port):
        return False
    for pid in _listening_pids(port) - {os.getpid()}:
        cmd = _cmdline(pid).lower()
        if "python" in cmd and "app.py" in cmd:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, creationflags=NO_WINDOW)
            print(f"Server lama (PID {pid}) dihentikan.")
    for _ in range(50):
        if not port_in_use(port):
            return True
        time.sleep(0.1)
    return False


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    if port_in_use(port):
        # Di Windows beberapa server bisa "berbagi" port yang sama dan saling rebutan request,
        # jadi server lama dihentikan dulu supaya yang jalan pasti versi terbaru.
        print("Ada server lama yang masih berjalan, menggantinya dengan versi terbaru...")
        if not replace_old_server(port):
            print(f"Port {port} dipakai program lain. Tutup program itu atau jalankan dengan PORT lain "
                  f"(mis. set PORT=5050).")
            raise SystemExit(1)
    print(f"Buka http://127.0.0.1:{port}   (versi {APP_VERSION}, folder {Path(__file__).resolve().parent})")
    app.run(host="127.0.0.1", port=port, debug=False, threaded=True)
