"""UI Flask untuk pipeline video:
Halaman /film3d (halaman utama): Film 3D (Claude menyutradarai, ElevenLabs mengisi suara dan efek suara, Blender
merender) + tata ulang berdasarkan catatan penonton. Halaman /panduan: penjelasan tiap isian formulirnya.
Halaman /channel: Channel Harian (peristiwa masa lampau pada tanggal ini → auto upload YouTube).
Video satuan 2D (Claude → OpenAI Image → ElevenLabs / OpenAI TTS → Whisper + Remotion + FFmpeg): halamannya
dihilangkan sejak 2.22 (VIDEO_SATUAN=1 di .env menampilkannya lagi); mesinnya masih dipakai Channel Harian jenis 2D.

Jalankan:  .venv\\Scripts\\python app.py   lalu buka http://127.0.0.1:5000
"""
import datetime as dt
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, abort, jsonify, redirect, render_template, request, send_from_directory, url_for

import channel
import config
import films
import jobs
import kunci
import promosi
import pustaka
from agents import assets as assets_store
from agents import blender_agent, elevenlabs, image_agent, renderer, script_agent, youtube_agent
from agents.script_agent import claude_status, clean_script
from config import (ART_STYLES, ASSETS_DIR, DEFAULT_IMAGE_QUALITY, DEFAULT_VOICE, FFMPEG,
                    IMAGE_QUALITIES, NODE,
                    OPENAI_IMAGE_MODEL, OPENAI_TTS_MODEL, OPENAI_VOICES, find_claude_cli)
from projects_store import list_projects, new_project, project_dir, read_json, write_json

# Naikkan setiap kali UI/JS berubah (samakan dengan APP_VERSION di static/project.js),
# supaya halaman bisa mendeteksi kalau yang menjawab masih server versi lama.
APP_VERSION = "2.38"

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 ** 3  # total upload per request (klip video asli untuk Film 3D bisa besar)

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
    """Ringkasan kunci untuk deretan chip di kepala halaman (akun teratas tiap layanan; +N = ada cadangan)."""
    def lebih(layanan: str) -> str:
        n = kunci.jumlah(layanan)
        return f" +{n - 1}" if n > 1 else ""

    akun = kunci.utama("claude")
    if not akun:
        claude = {"ok": False, "label": "Claude ✗ belum diatur"}
    elif akun["jenis"] == "api":
        claude = {"ok": True, "label": "Claude API ✓" + lebih("claude")}
    else:
        st = claude_status(akun)
        if not st["found"]:
            claude = {"ok": False, "label": "Claude ✗ Claude Code belum terpasang"}
        elif not st["logged_in"]:
            claude = {"ok": False, "label": "Claude ✗ belum login"}
        else:
            claude = {"ok": True, "label": f"Claude ✓ {st['plan']}".strip() + lebih("claude")}
    return {"claude": claude, "openai": kunci.ada("openai"), "elevenlabs": kunci.ada("elevenlabs"),
            "lebih": {"openai": lebih("openai"), "elevenlabs": lebih("elevenlabs")}}


def youtube_on() -> bool:
    """Bagian upload YouTube tampil? (halaman Channel Harian, panel "Upload ke YouTube", status YouTube di Pengaturan)

    Bawaan: disembunyikan di aplikasi desktop, tampil kalau aplikasinya dibuka lewat start.bat di browser.
    YOUTUBE_UPLOAD=1 di .env = selalu tampil, YOUTUBE_UPLOAD=0 = selalu disembunyikan. Tidak ada data yang dihapus:
    pengaturan channel, riwayat, dan login YouTube tetap di folder channel/."""
    if config.YOUTUBE_UPLOAD in ("0", "1"):
        return config.YOUTUBE_UPLOAD == "1"
    return not app.config.get("DESKTOP")


def single_on() -> bool:
    """Halaman "Video satuan" tampil? Bawaan: tidak (dihilangkan sejak 2.22). VIDEO_SATUAN=1 di .env = tampil lagi.
    Tidak ada data yang dihapus: proyek lama tetap di folder projects/, dan halaman proyek buatan Channel Harian
    jenis 2D tetap bisa dibuka dari halaman Channel Harian."""
    return config.VIDEO_SATUAN == "1"


LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


@app.before_request
def _local_only():
    """Server ini hanya untuk halaman aplikasinya sendiri di komputer ini.

    - Host harus alamat komputer ini sendiri. Situs luar yang mengarahkan namanya ke 127.0.0.1 (DNS rebinding) datang
      dengan Host berisi nama situs itu, jadi ditolak sebelum bisa membaca apa pun.
    - Permintaan yang mengubah sesuatu (POST/PUT/PATCH/DELETE) harus berasal dari halaman aplikasi sendiri. Browser
      selalu menyertakan Origin pada permintaan semacam itu, jadi formulir atau skrip situs lain ditolak dan tidak
      bisa diam-diam memulai pekerjaan yang memakai kredit. Program lokal tanpa Origin (uji, skrip) tetap dilayani."""
    try:
        host = (urlsplit("//" + (request.host or "")).hostname or "").lower()
    except ValueError:
        host = ""
    if host not in LOCAL_HOSTS:
        abort(403)
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        origin = request.headers.get("Origin")
        if origin is not None:
            try:
                o = urlsplit(origin)
            except ValueError:
                abort(403)
            if o.scheme not in ("http", "https") or o.netloc.lower() != (request.host or "").lower():
                abort(403)
        elif request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
            abort(403)


@app.after_request
def _own_frame_only(resp):
    """Halaman dan berkas aplikasi tidak boleh ditampilkan di dalam situs lain (bingkai, gambar, video sisipan)."""
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")   # hanya laci Panduan milik aplikasi ini sendiri
    resp.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    return resp


@app.before_request
def _youtube_gate():
    """Selama bagian upload YouTube disembunyikan, alamat-alamatnya juga tidak melayani apa pun."""
    p = request.path
    if (p == "/channel" or p.startswith(("/api/channel/", "/api/youtube/"))
            or (p.startswith(("/api/p/", "/api/film3d/")) and p.endswith("/youtube"))) and not youtube_on():
        abort(404)


@app.context_processor
def inject_globals():
    return {
        "youtube": youtube_on(),
        "single": single_on(),
        "voices": OPENAI_VOICES,
        "el_voices": elevenlabs.list_voices(),
        "el_voices_error": elevenlabs.voices_error(),
        "el_models": elevenlabs.MODELS,
        "default_el_model": elevenlabs.DEFAULT_MODEL,
        "default_voice_provider": kunci.penyedia_suara(),
        "languages": LANGUAGES,
        "durations": DURATIONS,
        "art_styles": ART_STYLES,
        "image_qualities": IMAGE_QUALITIES,
        "default_image_quality": DEFAULT_IMAGE_QUALITY,
        "default_voice": DEFAULT_VOICE,
        "claude_model": kunci.opsi()["claude_model"],
        "desktop": bool(app.config.get("DESKTOP")),
        "embed": request.args.get("embed") == "1",     # halaman Panduan di dalam laci: tanpa kerangka aplikasi
        "tts_model": OPENAI_TTS_MODEL,
        "image_model": OPENAI_IMAGE_MODEL,
        "app_version": APP_VERSION,
        "keys": keys_status(),
        "yt_categories": youtube_agent.CATEGORIES,
        "yt_privacy": youtube_agent.PRIVACY,
    }


# tanda folder aplikasi ini: desktop.py memakainya untuk mengenali server start.bat milik folder yang sama
FOLDER_ID = hashlib.sha1(str(Path(__file__).resolve().parent).lower().encode("utf-8")).hexdigest()[:16]


@app.get("/api/_version")
def api_version():
    return jsonify({"app": "studio-video-ai", "version": APP_VERSION, "pid": os.getpid(), "folder": FOLDER_ID})


# Aplikasi desktop: jendela mengabari server bahwa ia masih terbuka (desktop.py memakainya untuk tahu kapan
# jendela ditutup). "pamit" dikirim saat halaman ditinggalkan; kalau tidak ada kabar lagi sesudahnya = ditutup.
window_state = {"ping": 0.0, "bye": 0.0}


@app.get("/api/_aktivitas")
def api_activity():
    """Bilah status aplikasi: pekerjaan yang sedang berjalan di server ini."""
    return jsonify({"aktif": busy_jobs()})


@app.post("/api/_hidup")
def api_alive():
    window_state["ping"] = time.time()
    return ("", 204)


@app.post("/api/_pamit")
def api_bye():
    window_state["bye"] = time.time()
    return ("", 204)


def busy_jobs() -> list[str]:
    """Pekerjaan yang sedang berjalan di server ini (dipakai aplikasi desktop sebelum menutup)."""
    out = []
    if films.busy():
        out.append("Film 3D")
    if pustaka.busy():
        out.append("pembuatan aset")
    if promosi.busy():
        out.append("video produk")
    if jobs.running_any():
        out.append("video 2D")
    ch = channel.running()
    if ch and ch.get("proc") == os.getpid():
        out.append("Channel Harian")
    return out


# ----------------------------------------------------------------------------- Pengaturan API
def _own_page() -> None:
    """Rute yang mengubah atau mengeluarkan kunci hanya menerima permintaan dari halaman aplikasi sendiri: kepala
    X-Studio tidak bisa dikirim formulir situs lain, dan dari skrip situs lain ditolak browser (CORS)."""
    if request.headers.get("X-Studio") != "1":
        abort(403)


def _components() -> list[dict]:
    blender = blender_agent.find_blender()
    ffmpeg_ok = bool(shutil.which(FFMPEG)) or Path(FFMPEG).exists()
    node_ok = bool(shutil.which(NODE)) or Path(NODE).exists()
    remotion_ok = renderer.REMOTION_CLI.exists()
    return [
        {"nama": "Blender", "ok": bool(blender), "ket": "mesin Film 3D" if blender else
         "tidak ditemukan: Film 3D tidak bisa dirender (folder blender/ harus ikut bersama aplikasi)"},
        {"nama": "FFmpeg", "ok": ffmpeg_ok, "ket": "penggabung video dan suara" if ffmpeg_ok else
         "tidak ditemukan: video tidak bisa digabung"},
        {"nama": "Node + Remotion", "ok": node_ok and remotion_ok, "ket": "render video 2D" if node_ok and remotion_ok
         else "tidak lengkap: video 2D (Channel Harian jenis 2D) tidak bisa dirender (Film 3D tidak terpengaruh)"},
    ]


def _settings_state(fresh: bool = False) -> dict:
    rows = kunci.tampil()
    for r in rows["claude"]:
        if r["jenis"] == "login":
            r["login"] = claude_status(kunci.cari("claude", r["id"]), fresh=fresh)
    yt = youtube_agent.status()
    return {
        "ok": True,
        "layanan": {name: {"nama": info["nama"], "guna": info["guna"], "kunci": rows[name]}
                    for name, info in kunci.LAYANAN.items()},
        "opsi": kunci.opsi(), "models": kunci.MODELS, "efforts": kunci.EFFORTS,
        "claude_cli": {"terpasang": bool(find_claude_cli()), "versi": script_agent.cli_version()},
        "youtube": {"connected": yt["connected"], "channel": (yt.get("channel") or {}).get("title", "")},
        "komponen": _components(), "peristiwa": kunci.peristiwa(),
    }


@app.get("/pengaturan")
def settings_page():
    return render_template("pengaturan.html")


@app.get("/api/pengaturan")
def api_settings():
    return jsonify(_settings_state(fresh=request.args.get("segar") == "1"))


@app.post("/api/pengaturan/kunci")
def api_settings_add():
    _own_page()
    body = request.get_json(silent=True) or {}
    try:
        kunci.tambah(str(body.get("layanan", "")), str(body.get("nama", "")), str(body.get("nilai", "")),
                     str(body.get("jenis", "")))
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify(_settings_state())


def _key_or_404(layanan: str, eid: str) -> dict:
    e = kunci.cari(layanan, eid) if layanan in kunci.LAYANAN else None
    if not e:
        abort(404)
    return e


@app.post("/api/pengaturan/kunci/<layanan>/<eid>")
def api_settings_change(layanan, eid):
    _own_page()
    _key_or_404(layanan, eid)
    body = request.get_json(silent=True) or {}
    try:
        kunci.ubah(layanan, eid, nama=body.get("nama") if isinstance(body.get("nama"), str) else None,
                   aktif=body.get("aktif") if isinstance(body.get("aktif"), bool) else None,
                   arah=body.get("arah") if body.get("arah") in ("naik", "turun") else None)
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify(_settings_state())


@app.delete("/api/pengaturan/kunci/<layanan>/<eid>")
def api_settings_delete(layanan, eid):
    _own_page()
    e = _key_or_404(layanan, eid)
    kunci.hapus(layanan, eid)
    if e["jenis"] == "login":
        script_agent.forget_login(e)     # hanya folder login tersendiri; login Claude Code bawaan PC tidak disentuh
    return jsonify(_settings_state())


@app.post("/api/pengaturan/kunci/<layanan>/<eid>/tes")
def api_settings_test(layanan, eid):
    """Uji satu kunci tanpa memakai kredit: daftar model (Claude API, OpenAI), sisa kredit (ElevenLabs), status login."""
    _own_page()
    e = _key_or_404(layanan, eid)
    try:
        if layanan == "elevenlabs":
            msg = elevenlabs.check(e["nilai"])
        elif layanan == "openai":
            msg = image_agent.check(e["nilai"])
        elif e["jenis"] == "api":
            msg = script_agent.check_api(e["nilai"])
        else:
            st = claude_status(e, fresh=True)
            if not st["found"]:
                raise RuntimeError("Claude Code belum terpasang di PC ini. Klik 'Pasang Claude Code'.")
            if not st["logged_in"]:
                raise RuntimeError("Akun ini belum login. Klik Login, selesaikan di jendela yang terbuka, lalu Tes lagi.")
            msg = "Sudah login" + (f" ({', '.join(x for x in (st['plan'], st['akun']) if x)})" if st["plan"] or st["akun"] else "") + "."
    except RuntimeError as err:
        return jsonify({"ok": False, "error": str(err)}), 400
    kunci.lupakan(eid)     # terbukti bisa dipakai: kembali ke urutannya (tidak menunggu jeda)
    return jsonify({"ok": True, "pesan": msg})


@app.post("/api/pengaturan/kunci/claude/<eid>/login")
def api_settings_login(eid):
    _own_page()
    e = _key_or_404("claude", eid)
    if e["jenis"] != "login":
        abort(404)
    try:
        script_agent.open_login(e)
    except (RuntimeError, OSError) as err:
        return jsonify({"ok": False, "error": str(err)}), 400
    return jsonify({"ok": True, "pesan": "Jendela login Claude dibuka. Selesaikan login di browser, tutup jendela itu, "
                                         "lalu klik Tes pada akun ini."})


@app.post("/api/pengaturan/pasang-claude")
def api_settings_install():
    _own_page()
    try:
        script_agent.open_install()
    except OSError as err:
        return jsonify({"ok": False, "error": f"Tidak bisa membuka PowerShell: {err}"}), 400
    return jsonify({"ok": True, "pesan": "Pemasang Claude Code berjalan di jendela PowerShell. Setelah selesai, klik "
                                         "Muat ulang di halaman ini, lalu Login pada akun Claude."})


@app.post("/api/pengaturan/opsi")
def api_settings_options():
    _own_page()
    body = request.get_json(silent=True) or {}
    try:
        kunci.atur_opsi(model=str(body.get("claude_model", "")), effort=str(body.get("claude_effort", "")))
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify(_settings_state())


@app.post("/api/pengaturan/ekspor")
def api_settings_export():
    _own_page()
    data = kunci.ekspor()
    n = sum(len(v) for v in data["kunci"].values())
    if not n:
        return jsonify({"ok": False, "error": "Belum ada API key untuk diekspor."}), 400
    return jsonify({"ok": True, "berkas": data, "jumlah": n})


@app.post("/api/pengaturan/impor")
def api_settings_import():
    _own_page()
    try:
        res = kunci.impor((request.get_json(silent=True) or {}).get("berkas"))
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify({**_settings_state(), "pesan": f"{res['baru']} kunci baru diimpor"
                    + (f", {res['sama']} sudah ada." if res["sama"] else ".")})


@app.get("/")
def index():
    if not single_on():   # halaman Video satuan dihilangkan: halaman utama = Film 3D
        return redirect(url_for("film3d_page"))
    return render_template("index.html", projects=list_projects(), bgms=bgm_files())


@app.get("/panduan")
def guide_page():
    """Penjelasan tiap isian formulir Film 3D (dulu deretan paragraf di bawah formulirnya)."""
    return render_template("panduan.html", sounds=films.EFEK_SUARA)


@app.post("/projects")
def create_project():
    if not single_on():
        abort(404)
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


# ----------------------------------------------------------------------------- Channel Harian
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_bg = {"error": ""}


def _background(fn, *args, **kw) -> None:
    """Jalankan proses channel di thread terpisah (error juga tercatat di riwayat tanggal itu)."""
    def work():
        _bg["error"] = ""
        try:
            fn(*args, **kw)
        except Exception as e:  # noqa: BLE001
            _bg["error"] = str(e)
    threading.Thread(target=work, daemon=True).start()


def _parse_date(value: str | None) -> dt.date | None:
    try:
        return dt.date.fromisoformat(value) if value else dt.date.today()
    except ValueError:
        return None


def _films_done(limit: int = 15) -> list[dict]:
    """Film 3D yang videonya sudah jadi (terbaru dulu), untuk jalan pintas upload di halaman Channel Harian."""
    out = []
    for f in films.list_films():
        if not f["has_video"]:
            continue
        yt = films.youtube_state(f["id"])
        done = yt.get("state") == "done"
        out.append({"id": f["id"], "judul": f["judul"],
                    "bentuk": films.FORMATS[films.view_format(f["id"])].split(" — ")[0],
                    "url": yt.get("url", "") if done else "", "terjadwal": bool(done and yt.get("publish_at"))})
        if len(out) >= limit:
            break
    return out


@app.get("/channel")
def channel_page():
    return render_template("channel.html", ch=channel.load_settings(), bgms=bgm_files(), modes=channel.MODES,
                           films_done=_films_done(), film_sounds=films.EFEK_SUARA,
                           film_musics=films.music_files(),
                           placeholders=channel.PLACEHOLDERS, engines=channel.ENGINES,
                           film_seconds=[(d, films.duration_label(d)) for d in films.SECONDS],
                           film_formats=films.FORMATS, film_qualities=films.QUALITIES, sets_max=films.SETS_MAX,
                           film_styles=films.GAYA, film_library=pustaka.pilihan(), film_motions=films.GERAK_TOKOH)


def _entry_view(e: dict) -> dict:
    v = dict(e)
    v["status_label"] = channel.STATUS_LABEL.get(e.get("status", ""), e.get("status", ""))
    fid = e.get("fid")
    if fid:   # video hari itu dibuat sebagai Film 3D
        try:
            f = films.final_video(fid)
            v["video_url"] = f"/film3d/{fid}/file/{f.name}?v={int(f.stat().st_mtime)}" if f else None
            v["project_url"] = url_for("film3d_film", fid=fid)
            v["is_film"] = True
            v["wide"] = films.view_format(fid) == "mendatar"
            if e.get("status") == "running":
                st = films.status(fid)
                v["progress"], v["job_message"] = st.get("progress", 0), st.get("message", "")
        except (ValueError, OSError):
            pass
        return v
    pid = e.get("pid")
    if pid:
        try:
            d = project_dir(pid)
        except ValueError:
            return v
        if d.exists():
            f = d / "final.mp4"
            v["video_url"] = f"/files/{pid}/final.mp4?v={int(f.stat().st_mtime)}" if f.exists() else None
            v["project_url"] = url_for("project_page", pid=pid)
            if e.get("status") == "running":
                st = jobs.status(pid)
                v["progress"], v["job_message"] = st.get("progress", 0), st.get("message", "")
    return v


@app.get("/api/channel/state")
def api_channel_state():
    channel.heal()
    return jsonify({
        "today": dt.date.today().isoformat(),
        "settings": channel.load_settings(),
        "running": channel.running(),
        "youtube": youtube_agent.status(),
        "schedule": channel.schedule_status(),
        "history": [_entry_view(e) for e in channel.history_list()],
        "bg_error": _bg["error"],
        "log": channel.log_tail(30),
    })


@app.post("/api/channel/settings")
def api_channel_settings():
    s, f = channel.load_settings(), request.form
    for key in ["title_template", "description_template", "tags", "playlist_id", "pick_notes", "script_notes"]:
        if key in f:
            s[key] = f.get(key, "").strip()
    for key in ["run_time", "publish_time"]:
        m = channel.TIME_RE.match(f.get(key, "").strip())
        if m:
            s[key] = f"{int(m.group(1)):02d}:{m.group(2)}"
    for key, allowed in [("mode", channel.MODES), ("privacy", youtube_agent.PRIVACY),
                         ("category_id", youtube_agent.CATEGORIES)]:
        if f.get(key) in allowed:
            s[key] = f.get(key)
    for key in ["synthetic", "made_for_kids", "notify", "avoid_tragedy"]:
        s[key] = key in f
    s["video"] = settings_from_form(f, s["video"])
    if f.get("engine") in channel.ENGINES:
        s["video"]["engine"] = f.get("engine")
    try:
        s["video"]["film_detik"] = min(max(int(f.get("film_detik", s["video"].get("film_detik", 60))), 20), 600)
    except (TypeError, ValueError):
        pass
    if f.get("film_format") in films.FORMATS:
        s["video"]["film_format"] = f.get("film_format")
    if f.get("film_kualitas") in films.QUALITIES:
        s["video"]["film_kualitas"] = f.get("film_kualitas")
    if "film_latar_min" in f:   # kosong = Claude yang menentukan jumlah latarnya
        s["video"]["film_latar_min"] = films.director3d.min_sets(f.get("film_latar_min"))
    if f.get("film_gaya") in films.GAYA:   # gaya gambar film 3D (daftar yang sama dengan formulir Film 3D)
        s["video"]["film_gaya"] = f.get("film_gaya")
    if "film_gaya" in f:   # formulir yang memuat isian ini: kotak centang kosong tidak ikut terkirim
        s["video"]["film_teks_layar"] = "film_teks_layar" in f
    if "film_gerak_tokoh" in f:   # formulir versi 2.24+: gerak tokoh + aset pustaka (kotak centang, seperti di atas)
        s["video"]["film_gerak_tokoh"] = f.get("film_gerak_tokoh") if f.get("film_gerak_tokoh") in films.GERAK_TOKOH else ""
        ada = {a["kunci"] for a in pustaka.pilihan()}
        s["video"]["film_pustaka"] = [k for k in f.getlist("film_pustaka") if k in ada]
    if f.get("film_efek_suara") in films.EFEK_SUARA:   # efek suara film 3D ("" = tanpa)
        s["video"]["film_efek_suara"] = f.get("film_efek_suara")
    if "film_musik" in f:   # backsound film 3D: nama berkas di folder musik ("" = tanpa) + volume 0..100
        s["video"]["film_musik"] = f.get("film_musik") if f.get("film_musik") in films.music_files() else ""
        s["video"]["film_musik_volume"] = films.bunyi.volume_musik(f.get("film_musik_volume"))
    channel.save_settings(s)
    if s["enabled"]:  # jam proses mungkin berubah → perbarui jadwal Windows
        try:
            channel.schedule_enable(s["run_time"])
        except RuntimeError as e:
            return jsonify({"ok": False, "error": str(e)}), 500
    return jsonify({"ok": True})


@app.post("/api/channel/schedule")
def api_channel_schedule():
    on = bool((request.get_json(silent=True) or {}).get("enabled"))
    s = channel.load_settings()
    try:
        st = channel.schedule_enable(s["run_time"]) if on else channel.schedule_disable()
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    s["enabled"] = on and bool(st.get("registered"))
    channel.save_settings(s)
    return jsonify({"ok": True, "schedule": st})


@app.post("/api/channel/run")
def api_channel_run():
    body = request.get_json(silent=True) or {}
    date = _parse_date(body.get("date"))
    if not date:
        return jsonify({"ok": False, "error": "Tanggal tidak valid."}), 400
    if channel.running():
        return jsonify({"ok": False, "error": "Channel Harian masih memproses video lain. Tunggu selesai."}), 409
    _background(channel.run_day, date, force=bool(body.get("force")), only_key=body.get("key") or None)
    return jsonify({"ok": True})


@app.get("/api/channel/candidates")
def api_channel_candidates():
    date = _parse_date(request.args.get("date"))
    if not date:
        return jsonify({"ok": False, "error": "Tanggal tidak valid."}), 400
    try:
        return jsonify({"ok": True, "items": channel.candidates(date)})
    except RuntimeError as e:
        return jsonify({"ok": False, "error": str(e)}), 502


@app.post("/api/channel/entry/<ds>")
def api_channel_entry(ds):
    """Simpan judul/deskripsi/tag hasil editan sebelum upload."""
    if not DATE_RE.match(ds) or not channel.entry(ds):
        abort(404)
    body = request.get_json(silent=True) or {}
    meta = {"title": youtube_agent.clean_title(str(body.get("title", ""))),
            "description": str(body.get("description", ""))[:5000], "tags": str(body.get("tags", ""))[:600]}
    channel.update(ds, meta=meta)
    return jsonify({"ok": True, "meta": meta})


@app.post("/api/channel/entry/<ds>/<action>")
def api_channel_action(ds, action):
    if not DATE_RE.match(ds):
        abort(404)
    channel.heal()
    e = channel.entry(ds)
    if not e:
        abort(404)
    if e.get("status") in ("running", "uploading"):
        return jsonify({"ok": False, "error": "Masih diproses. Tunggu selesai."}), 409
    if action == "upload":
        if channel.running():
            return jsonify({"ok": False, "error": "Channel Harian masih memproses video lain. Tunggu selesai."}), 409
        if not youtube_agent.status()["connected"]:
            return jsonify({"ok": False, "error": "Hubungkan YouTube dulu (tombol di atas)."}), 400
        _background(channel.upload_day, ds)
    elif action == "skip":
        channel.update(ds, status="skipped", step="", message="")
    elif action == "manual":
        url = str((request.get_json(silent=True) or {}).get("url", "")).strip()[:300]
        channel.update(ds, status="uploaded", step="", message="", youtube={"id": "", "url": url, "manual": True})
    elif action == "remeta":
        if not (e.get("pid") or e.get("fid")):
            return jsonify({"ok": False, "error": "Belum ada video."}), 400
        channel.update(ds, meta=channel.build_meta(ds))
    else:
        abort(404)
    return jsonify({"ok": True})


@app.post("/api/youtube/connect")
def api_youtube_connect():
    body = request.get_json(silent=True) or {}
    try:
        return jsonify({"ok": True, "connect": youtube_agent.connect(restart=bool(body.get("restart")))})
    except RuntimeError as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.post("/api/youtube/client")
def api_youtube_client():
    """Client ID + Client secret diketik di halaman: disimpan, lalu login Google langsung dimulai. Refresh token-nya
    diambil dan disimpan aplikasi sendiri begitu pengguna mengizinkan di halaman Google."""
    body = request.get_json(silent=True) or {}
    try:
        saved = youtube_agent.save_client(str(body.get("client_id", "")), str(body.get("client_secret", "")))
        youtube_agent.connect(restart=True)
    except RuntimeError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify({"ok": True, "message": saved + " Halaman login Google dibuka di browser: pilih akun dan "
                                                   "channel-nya, lalu klik Izinkan."})


@app.post("/api/youtube/check")
def api_youtube_check():
    """Uji sambungan: baca channel dari YouTube dengan login yang tersimpan (mis. setelah mengaktifkan API-nya)."""
    try:
        return jsonify({"ok": True, "channel": youtube_agent.check()})
    except RuntimeError as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.post("/api/youtube/disconnect")
def api_youtube_disconnect():
    youtube_agent.disconnect()
    return jsonify({"ok": True})


@app.post("/api/youtube/file")
def api_youtube_file():
    """Unggah berkas kredensial yang sudah dimiliki: client secret (kind=client) atau berkas token (kind=tokens)."""
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"ok": False, "error": "Pilih berkasnya dulu."}), 400
    raw = f.read(2_000_001)
    if len(raw) > 2_000_000:
        return jsonify({"ok": False, "error": "Berkas terlalu besar untuk berkas kredensial."}), 400
    try:
        return jsonify({"ok": True, "message": youtube_agent.save_file(request.form.get("kind", ""), raw)})
    except RuntimeError as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.post("/api/youtube/use")
def api_youtube_use():
    """Pakai salah satu channel dari berkas token (tanpa login ulang)."""
    try:
        ch = youtube_agent.use_account(str((request.get_json(silent=True) or {}).get("id", "")))
    except RuntimeError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify({"ok": True, "channel": ch})


# ----------------------------------------------------------------------------- upload video satuan ke YouTube
@app.get("/api/p/<pid>/youtube")
def api_project_youtube_state(pid):
    return jsonify(read_json(_pdir(pid) / "youtube.json", {}) or {})


@app.post("/api/p/<pid>/youtube")
def api_project_youtube(pid):
    d = _pdir(pid)
    if not (d / "final.mp4").exists():
        return jsonify({"ok": False, "error": "Render videonya dulu."}), 400
    if (read_json(d / "youtube.json", {}) or {}).get("state") == "uploading":
        return jsonify({"ok": False, "error": "Masih mengunggah."}), 409
    if not youtube_agent.status()["connected"]:
        return jsonify({"ok": False, "error": "Hubungkan YouTube dulu di halaman Channel Harian."}), 400
    body = request.get_json(silent=True) or {}
    settings = read_json(d / "settings.json", {})
    title = youtube_agent.clean_title(str(body.get("title", "")))
    privacy = body.get("privacy") if body.get("privacy") in youtube_agent.PRIVACY else "public"
    category = body.get("category_id") if body.get("category_id") in youtube_agent.CATEGORIES else "22"
    state_file = d / "youtube.json"
    last = [0.0]

    def prog(pct, msg):
        if time.time() - last[0] > 1.5:
            last[0] = time.time()
            write_json(state_file, {"state": "uploading", "progress": pct, "message": msg})

    def work():
        try:
            res = youtube_agent.upload(
                d / "final.mp4", title, str(body.get("description", "")), str(body.get("tags", "")), category,
                privacy, None, False, bool(body.get("synthetic", True)),
                channel.LANG_CODE.get(settings.get("language", ""), "id"), "", True, prog)
            write_json(state_file, {"state": "done", "title": title, **res, "time": time.time()})
        except Exception as e:  # noqa: BLE001
            write_json(state_file, {"state": "error", "message": str(e)})

    write_json(state_file, {"state": "uploading", "progress": 0, "message": "Menyiapkan upload..."})
    threading.Thread(target=work, daemon=True).start()
    return jsonify({"ok": True})


# ----------------------------------------------------------------------------- Film 3D
VOICE_ID = re.compile(r"^[A-Za-z0-9]{0,40}$")


def _fdir(fid: str):
    try:
        d = films.film_dir(fid)
    except ValueError:
        abort(404)
    if not d.exists():
        abort(404)
    return d


@app.get("/film3d")
def film3d_page():
    return _film3d_form()


def _film3d_form(errors=None, form=None):
    return render_template("film3d.html", films=films.list_films(), qualities=films.QUALITIES,
                           seconds=[(d, films.duration_label(d)) for d in films.SECONDS], formats=films.FORMATS,
                           blender=bool(blender_agent.find_blender()), busy=films.busy(), sets_max=films.SETS_MAX,
                           styles=films.GAYA, kinds=films.JENIS, images_max=films.IMAGES_MAX,
                           videos_max=films.VIDEO_MAX, video_sounds=films.VIDEO_SUARA, video_fits=films.VIDEO_TAMPILAN,
                           blends_max=films.BLEND_MAX, blend_roles=films.BLEND_PERAN, sounds=films.EFEK_SUARA,
                           musics=films.music_files(), music_ext=films.MUSIK_EKSTENSI, music_max=films.MUSIK_MAKS_MB,
                           library=pustaka.pilihan(), motions=films.GERAK_TOKOH, queue=films.queue_view(),
                           picked=set(form.getlist("pustaka")) if hasattr(form, "getlist") else set(),
                           errors=errors or [], form=form or {})


@app.post("/film3d")
def film3d_create():
    f = request.form
    cerita = f.get("cerita", "").strip()
    if not cerita:
        return redirect(url_for("film3d_page"))
    try:
        detik = min(max(int(f.get("detik", 40)), 15), 600)
    except ValueError:
        detik = 40
    kualitas = f.get("kualitas") if f.get("kualitas") in films.QUALITIES else "standar"
    suara = f.get("suara", "").strip()
    model = f.get("model") if f.get("model") in elevenlabs.MODELS else ""
    bahasa = f.get("bahasa") if f.get("bahasa") in LANGUAGES else LANGUAGES[0]
    bentuk = f.get("format") if f.get("format") in films.FORMATS else "tegak"
    # gambar milik pengguna (foto produk, logo) diperiksa DULU: kalau ada yang tidak terbaca, film belum dibuat
    notes = f.getlist("catatan_gambar")
    uploads = [(up.filename or "", up.read(), notes[i] if i < len(notes) else "")
               for i, up in enumerate(request.files.getlist("gambar")) if up and (up.filename or "").strip()]
    pictures, errors = films.read_images(uploads)
    # klip video asli (rekaman produk, testimoni): disimpan ke folder sementara, diperiksa, baru dipindah ke folder film
    tmp = Path(tempfile.mkdtemp(prefix="svai_klip_"))
    try:
        extra = [f.getlist(k) for k in ("catatan_video", "suara_video", "tampilan_video")]
        vids = []
        for i, up in enumerate(request.files.getlist("video")):
            if not (up and (up.filename or "").strip()):
                continue
            ext = Path(up.filename).suffix.lower()
            path = tmp / f"v{i}{ext if ext in films.VIDEO_EXT else '.bin'}"
            up.save(path)
            vids.append((up.filename, path, *[x[i] if i < len(x) else "" for x in extra]))
        clips, bad = films.read_videos(vids)
        errors += bad
        # aset Blender buatan sendiri (.blend): disimpan sementara, diperiksa Blender, baru dipindah ke folder film
        extra = [f.getlist(k) for k in ("catatan_aset", "peran_aset", "tinggi_aset")]
        blends = []
        for i, up in enumerate(request.files.getlist("aset")):
            if not (up and (up.filename or "").strip()):
                continue
            path = tmp / (f"a{i}.glb" if (up.filename or "").lower().endswith(".glb") else f"a{i}.blend")
            up.save(path)
            blends.append((up.filename, path, *[x[i] if i < len(x) else "" for x in extra]))
        models, bad = films.read_assets(blends) if not errors else ([], [])
        errors += bad
        # backsound: musik dari folder musik, atau berkas baru yang diunggah di formulir ini (diperiksa dulu; baru
        # disimpan ke folder musik kalau tidak ada isian lain yang salah)
        musik, lagu = f.get("musik") or "", None
        up = request.files.get("musik_baru")
        if up and (up.filename or "").strip():
            ext = Path(up.filename).suffix.lower()
            lagu = tmp / f"musik{ext if ext in films.MUSIK_EKSTENSI else '.bin'}"
            up.save(lagu)
            try:
                films.check_music(lagu, up.filename)
            except ValueError as e:
                errors.append(str(e))
        if errors:
            return _film3d_form(errors, f), 400
        if lagu:
            musik = films.save_music(lagu, up.filename)
        fid = films.create(f.get("nama", "")[:60], cerita[:60000], detik, kualitas,
                           suara if VOICE_ID.match(suara) else "", model, bahasa, bentuk, f.get("latar_min"),
                           gaya=f.get("gaya") or "", teks_layar=f.get("teks_layar") == "1", jenis=f.get("jenis") or "",
                           efek_suara=f.get("efek_suara") or "", musik=musik,
                           musik_volume=f.get("musik_volume", films.bunyi.MUSIK_VOLUME),
                           aset_pustaka=f.getlist("pustaka"), gerak_tokoh=f.get("gerak_tokoh") or "",
                           otomatis=f.get("otomatis") == "1", efek_promosi=f.get("efek_promosi") == "1")
        films.save_images(fid, pictures)
        films.save_videos(fid, clips)
        films.save_assets(fid, models)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    err = films.start(fid, "buat")
    if err and f.get("otomatis") == "1" and films.queue_on() and films.busy():
        films.note(fid, "Masuk antrean: film ini dimulai sendiri setelah film yang sedang diproses selesai (mode Lanjut "
                        "otomatis aktif).")
    elif err:
        films.note(fid, f"Belum dimulai: {err} Klik Lanjutkan setelah itu.")
    return redirect(url_for("film3d_film", fid=fid))


@app.get("/api/antrean")
def api_queue():
    """Keadaan mode Lanjut otomatis: aktif atau tidak, film yang menunggu, film yang sedang diproses."""
    return jsonify(films.queue_view())


@app.post("/api/antrean")
def api_queue_set():
    """Nyalakan / matikan mode Lanjut otomatis ("aktif"), atau mulai film berikutnya sekarang ("mulai")."""
    _own_page()
    body = request.get_json(silent=True) or {}
    if "aktif" in body:
        films.set_queue(bool(body["aktif"]))
    started = films.kick() if (body.get("mulai") or body.get("aktif")) else None
    return jsonify({"ok": True, "mulai": started, **films.queue_view()})


@app.post("/api/film3d/<fid>/jeda")
def api_film3d_pause(fid):
    """Jeda film yang sedang diproses ("batal": true = batalkan permintaan jeda yang belum terlaksana).
    Meneruskannya lagi = tombol Lanjutkan (mode "lanjut")."""
    _own_page()
    _fdir(fid)
    err = films.pause(fid, batal=bool((request.get_json(silent=True) or {}).get("batal")))
    if err:
        return jsonify({"ok": False, "error": err}), 409
    st = films.status(fid)
    return jsonify({"ok": True, "menjeda": bool(st.get("pausing")), "running": st["running"]})


@app.post("/api/film3d/<fid>/otomatis")
def api_film3d_auto(fid):
    """Izinkan / larang film ini diteruskan sendiri oleh mode Lanjut otomatis."""
    _own_page()
    _fdir(fid)
    on = bool((request.get_json(silent=True) or {}).get("izin"))
    films.set_auto(fid, on)
    started = films.kick() if on else None
    return jsonify({"ok": True, "otomatis": on, "mulai": started})


# ----------------------------------------------------------------------------- Aset (pustaka tokoh & benda)
def _aset(jenis: str, aid: str) -> dict:
    try:
        view = pustaka.lihat(jenis, aid)
    except ValueError:
        abort(404)
    if view is None:
        abort(404)
    return view


def _aset_form(errors=None, form=None):
    return render_template("aset.html", assets=pustaka.daftar(), others=pustaka.lainnya(), kinds=pustaka.JENIS,
                           motions=pustaka.GERAK, blender=bool(blender_agent.find_blender()), busy=pustaka.busy(),
                           errors=errors or [], form=form or {}, sides=pustaka.S.SISI)


@app.get("/aset")
def aset_page():
    return _aset_form()


@app.post("/aset")
def aset_create():
    f = request.form
    jenis = f.get("jenis") or ""
    realis = jenis == "benda" and f.get("tampilan") == "realis"
    up, tmp = (request.files.get("acuan") if realis else None), None
    sisi: dict = {}
    vid_up, vid_tmp = (request.files.get("video") if realis else None), None

    def sementara(berkas, label):
        """Gambar unggahan disimpan sementara (isinya diperiksa pustaka)."""
        ext = Path(berkas.filename).suffix.lower()
        if ext not in (".png", ".jpg", ".jpeg", ".webp"):
            raise ValueError(f"{label} harus berkas PNG, JPG atau WebP.")
        fd, nama_tmp = tempfile.mkstemp(suffix=ext, prefix="acuan_")
        os.close(fd)
        p = Path(nama_tmp)
        berkas.save(p)
        return p

    try:
        if up is not None and up.filename:      # gambar acuan aset realistis
            tmp = sementara(up, "Gambar acuan")
        for k, label in (pustaka.S.SISI.items() if realis else ()):      # foto sisi lain produknya (2.28)
            s_up = request.files.get(f"sisi_{k}")
            if s_up is not None and s_up.filename:
                sisi[k] = sementara(s_up, f"Foto sisi {label.lower()}")
        if vid_up is not None and vid_up.filename:      # video produk berkeliling (2.30)
            ext = Path(vid_up.filename).suffix.lower()
            if ext not in pustaka.VS.VIDEO_EKSTENSI:
                raise ValueError("Video produk harus berkas MP4, MOV, M4V, WebM, MKV, AVI atau 3GP.")
            fd, nama_tmp = tempfile.mkstemp(suffix=ext, prefix="video_produk_")
            os.close(fd)
            vid_tmp = Path(nama_tmp)
            vid_up.save(vid_tmp)
        aid = pustaka.buat(jenis, f.get("prompt", ""), f.get("nama", ""), f.get("gerak") or "bergerak",
                           f.get("gerakan", ""), realis=realis, acuan=tmp,
                           susunan=realis and f.get("lingkup") == "susunan", **({"sisi": sisi} if sisi else {}),
                           **({"video": vid_tmp} if vid_tmp else {}))
    except ValueError as e:
        return _aset_form([str(e)], f), 400
    finally:
        for p in [tmp, vid_tmp, *sisi.values()]:
            if p is not None:
                p.unlink(missing_ok=True)
    err = pustaka.mulai(jenis, aid, "buat")
    if err:
        pustaka.catat(jenis, aid, f"Belum dimulai: {err}")
    return redirect(f"/aset/{jenis}/{aid}")


@app.get("/aset/<jenis>/<aid>")
def aset_satu(jenis, aid):
    from studio3d import catalog
    return render_template("aset_satu.html", a=_aset(jenis, aid), kat=catalog, motions=pustaka.GERAK, assets=pustaka.daftar())


@app.get("/api/aset/<jenis>/<aid>")
def api_aset(jenis, aid):
    return jsonify(_aset(jenis, aid))


@app.post("/api/aset/ambil")
def api_aset_take():
    """Jadikan tokoh/benda pustaka buatan film sebagai aset halaman Aset (supaya bisa diubah dan dipilih di film)."""
    _own_page()
    body = request.get_json(silent=True) or {}
    try:
        pustaka.ambil(str(body.get("jenis") or ""), str(body.get("id") or ""))
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify({"ok": True, "url": f"/aset/{body['jenis']}/{body['id']}"})


@app.post("/api/aset/<jenis>/<aid>/<aksi>")
def api_aset_do(jenis, aid, aksi):
    _own_page()
    _aset(jenis, aid)
    body = request.get_json(silent=True) or {}
    err = None
    try:
        if aksi == "buat":            # coba lagi membuat aset yang tadi gagal / belum dimulai
            err = pustaka.mulai(jenis, aid, "buat")
        elif aksi == "ubah":          # Claude mengubah rancangannya menurut catatan
            catatan = str(body.get("catatan") or "").strip()
            if not catatan:
                return jsonify({"ok": False, "error": "Tulis dulu apa yang ingin diubah."}), 400
            err = pustaka.mulai(jenis, aid, "ubah", catatan=catatan, gerak=body.get("gerak"),
                                gerakan=body.get("gerakan"))
        elif aksi == "pratinjau":     # render ulang klip pratinjau (tanpa Claude)
            err = pustaka.mulai(jenis, aid, "pratinjau", coba=str(body.get("coba") or ""))
        elif aksi == "atur":          # pengaturan langsung: gerak benda, bentuk & gerak tokoh
            pustaka.atur(jenis, aid, body)
            if body.get("pratinjau"):
                err = pustaka.mulai(jenis, aid, "pratinjau", coba=str(body.get("coba") or ""))
        elif aksi == "kembali":
            try:
                n = int(body.get("versi"))
            except (TypeError, ValueError):
                return jsonify({"ok": False, "error": "Versi tidak dikenal."}), 400
            pustaka.kembali(jenis, aid, n)
            err = pustaka.mulai(jenis, aid, "pratinjau")
        elif aksi == "hapus":
            pustaka.hapus(jenis, aid)
            return jsonify({"ok": True, "hapus": True})
        else:
            abort(404)
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    if err:
        return jsonify({"ok": False, "error": err, "aset": pustaka.lihat(jenis, aid)}), 409
    return jsonify({"ok": True, "aset": pustaka.lihat(jenis, aid)})


@app.get("/aset/<jenis>/<aid>/file/<name>")
def aset_file(jenis, aid, name):
    try:
        ok = pustaka.servable(jenis, aid, name)
    except ValueError:
        abort(404)
    if not ok:
        abort(404)
    return send_from_directory(pustaka.kerja(jenis, aid), name, max_age=0)


# ----------------------------------------------------------------------------- Video Produk (aset realistis -> video)
def _promosi(vid: str) -> dict:
    try:
        view = promosi.lihat(vid)
    except ValueError:
        abort(404)
    if view is None:
        abort(404)
    return view


def _promosi_form(errors=None, form=None):
    from agents import promosi_studio
    return render_template("promosi.html", assets=promosi.aset_pilihan(), videos=promosi.daftar(),
                           shapes=promosi_studio.BENTUK, qualities=promosi_studio.MUTU, fpss=promosi_studio.FPS_PILIH,
                           durations=promosi_studio.DURASI, blender=bool(blender_agent.find_blender()),
                           busy=promosi.busy(), errors=errors or [], form=form or {})


@app.get("/promosi")
def promosi_page():
    form = {}
    dari = request.args.get("dari") or ""
    if promosi.ID_RE.match(dari):          # "Buat versi lain": isian video itu dipakai lagi
        m = promosi.read_json(promosi.kerja(dari) / "minta.json") or {}
        form = {k: str(m.get(k) or "") for k in ("aset", "durasi", "bentuk", "catatan", "fps")}   # mutu: bawaan (Halus)
    if request.args.get("aset"):
        form["aset"] = request.args["aset"]
    return _promosi_form(form=form)


@app.post("/promosi")
def promosi_create():
    f = request.form
    try:
        vid = promosi.buat(f.get("aset", ""), f.get("durasi"), f.get("bentuk") or "tegak", f.get("mutu") or promosi.P.MUTU_BAWAAN,
                           f.get("catatan", ""), f.get("fps"))
    except ValueError as e:
        return _promosi_form([str(e)], f), 400
    err = promosi.mulai(vid, "buat")
    if err:
        promosi.catat(vid, f"Belum dimulai: {err}")
    return redirect(f"/promosi/{vid}")


@app.get("/promosi/<vid>")
def promosi_satu(vid):
    from agents import promosi_studio
    return render_template("promosi_satu.html", v=_promosi(vid), qualities=promosi_studio.MUTU, fpss=promosi_studio.FPS_PILIH,
                           videos=promosi.daftar(),
                           durations=promosi_studio.DURASI, shapes=promosi_studio.BENTUK)


@app.get("/api/promosi/<vid>")
def api_promosi(vid):
    return jsonify(_promosi(vid))


@app.post("/api/promosi/<vid>/<aksi>")
def api_promosi_do(vid, aksi):
    _own_page()
    _promosi(vid)
    body = request.get_json(silent=True) or {}
    err = None
    try:
        if aksi == "buat":            # coba lagi (Claude menulis koreografinya kalau belum ada, lalu render)
            err = promosi.mulai(vid, "buat" if not promosi.lihat(vid)["koreo"] else "render")
        elif aksi == "render":        # render ulang koreografi yang sama (tanpa Claude), boleh dengan mutu lain
            err = promosi.mulai(vid, "render", mutu=str(body.get("mutu") or ""), fps=body.get("fps"))
        elif aksi == "batal":
            promosi.batal(vid)
        elif aksi == "hapus":
            promosi.hapus(vid)
            return jsonify({"ok": True, "hapus": True})
        else:
            abort(404)
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    if err:
        return jsonify({"ok": False, "error": err, "video": promosi.lihat(vid)}), 409
    return jsonify({"ok": True, "video": promosi.lihat(vid)})


@app.get("/promosi/<vid>/file/<name>")
def promosi_file(vid, name):
    try:
        ok = promosi.servable(vid, name)
    except ValueError:
        abort(404)
    if not ok:
        abort(404)
    return send_from_directory(promosi.kerja(vid), name, max_age=0)


@app.post("/api/aset3d/pratinjau")
def aset3d_pratinjau():
    """Pratinjau satu aset 3D (.blend / .glb) di formulir Film 3D, sebelum film dibuat: gambarnya dari semua sisi,
    ukurannya, gerakannya, atau alasan kenapa berkasnya tidak bisa dipakai. Tidak ada yang disimpan."""
    _own_page()
    up = request.files.get("aset")
    if not (up and (up.filename or "").strip()):
        return jsonify({"ok": False, "pesan": "tidak ada berkas yang dikirim"}), 400
    tmp = Path(tempfile.mkdtemp(prefix="svai_lihat_"))
    try:
        path = tmp / ("a.glb" if up.filename.lower().endswith(".glb") else "a.blend")
        up.save(path)
        return jsonify(films.preview_asset(up.filename, path))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@app.get("/film3d/<fid>")
def film3d_film(fid):
    d = _fdir(fid)
    if not films.status(fid)["running"]:
        films.posters(d)   # film buatan terminal: gambar kecil adegan dibuat saat pertama dibuka
    return render_template("film3d_film.html", fid=fid, film=films.view(fid), qualities=films.QUALITIES,
                           sounds=films.EFEK_SUARA, musics=films.music_files(), music_ext=films.MUSIK_EKSTENSI,
                           music_max=films.MUSIK_MAKS_MB, films=films.list_films(), queue=films.queue_view())


@app.get("/musik/<path:name>")
def music_file(name):
    """Satu berkas musik dari folder musik, untuk didengarkan dulu di formulir / halaman film."""
    if name not in films.music_files():
        abort(404)
    return send_from_directory(films.MUSIK_DIR, name, max_age=0)


@app.post("/api/musik")
def api_music_upload():
    """Unggah satu berkas musik ke folder musik (dari halaman film). Menjawab nama berkasnya + daftar terbaru."""
    _own_page()
    up = request.files.get("musik")
    if not (up and (up.filename or "").strip()):
        return jsonify({"ok": False, "error": "Tidak ada berkas yang dikirim."}), 400
    tmp = Path(tempfile.mkdtemp(prefix="svai_musik_"))
    try:
        ext = Path(up.filename).suffix.lower()
        path = tmp / f"musik{ext if ext in films.MUSIK_EKSTENSI else '.bin'}"
        up.save(path)
        try:
            name = films.save_music(path, up.filename)
        except ValueError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        return jsonify({"ok": True, "nama": name, "daftar": films.music_files()})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@app.get("/api/film3d/<fid>")
def api_film3d(fid):
    _fdir(fid)
    return jsonify(films.view(fid))


@app.post("/api/film3d/<fid>/run/<mode>")
def api_film3d_run(fid, mode):
    d = _fdir(fid)
    body = request.get_json(silent=True) or {}
    view = films.view(fid)
    params = {}
    if mode == "lanjut":
        if not view["scenes"] and not view["settings"]["cerita"]:
            return jsonify({"ok": False, "error": "Cerita film ini kosong."}), 400
    elif mode == "tata_ulang":
        if not view["video"] or not view["video"]["lengkap"]:
            return jsonify({"ok": False, "error": "Tata ulang bisa dipakai setelah render pertama selesai. "
                                                  "Kalau prosesnya terhenti, klik Lanjutkan dulu."}), 400
        per_scene = body.get("adegan") if isinstance(body.get("adegan"), dict) else {}
        params["catatan"] = films.compose_notes(str(body.get("umum") or ""), per_scene, films._script(d))
        params["izinkan_narasi"] = bool(body.get("izinkan_narasi"))
        if not params["catatan"]:
            return jsonify({"ok": False, "error": "Tulis dulu bagian mana yang perlu dibenahi."}), 400
    elif mode == "render_ulang":
        if not view["scenes"]:
            return jsonify({"ok": False, "error": "Naskah film ini belum ada."}), 400
        if body.get("kualitas") in films.QUALITIES:
            write_json(d / "film.json", {**films.settings(fid), "kualitas": body["kualitas"]})
    elif mode == "bunyi":   # efek suara / backsound diubah (atau film lama diberi keduanya): tanpa merender ulang
        if body.get("tingkat") not in films.EFEK_SUARA:
            return jsonify({"ok": False, "error": "Pilihan efek suara tidak dikenal."}), 400
        if "musik" in body and body["musik"] and body["musik"] not in films.music_files():
            return jsonify({"ok": False, "error": "Berkas backsound itu tidak ada (lagi) di folder musik. Pilih "
                                                  "musik lain atau unggah lagi."}), 400
        if not view["video"] or not view["video"]["lengkap"]:
            return jsonify({"ok": False, "error": "Efek suara dan backsound bisa diubah setelah videonya jadi. "
                                                  "Kalau prosesnya terhenti, klik Lanjutkan dulu."}), 400
        if films.busy() or films.status(fid)["running"]:
            return jsonify({"ok": False, "error": "Masih ada film yang diproses. Tunggu sampai selesai dulu."}), 409
        if films.stale_code():
            return jsonify({"ok": False, "error": films.RESTART.format(name=films.stale_code())}), 409
        films.set_sound(fid, body["tingkat"])
        if "musik" in body:   # halaman versi lama tidak mengirimnya: backsound film itu tidak diubah
            films.set_music(fid, body["musik"] or "", body.get("musik_volume", view["musik_volume"]))
    else:
        abort(404)
    err = films.start(fid, mode, **params)
    if err:
        return jsonify({"ok": False, "error": err}), 409
    return jsonify({"ok": True})


@app.post("/api/film3d/<fid>/youtube")
def api_film3d_youtube(fid):
    """Upload video jadi sebuah film ke channel YouTube yang terhubung; publish_at (waktu setempat) = dijadwalkan."""
    d = _fdir(fid)
    video = films.final_video(fid)
    if not video:
        return jsonify({"ok": False, "error": "Videonya belum jadi."}), 400
    if films.status(fid)["running"]:
        return jsonify({"ok": False, "error": "Film ini masih diproses. Tunggu selesai dulu."}), 409
    if films.youtube_state(fid).get("state") == "uploading":
        return jsonify({"ok": False, "error": "Masih mengunggah."}), 409
    if not youtube_agent.status()["connected"]:
        return jsonify({"ok": False, "error": "Hubungkan YouTube dulu di halaman Channel Harian."}), 400
    body = request.get_json(silent=True) or {}
    title = youtube_agent.clean_title(str(body.get("title", "")))
    privacy = body.get("privacy") if body.get("privacy") in youtube_agent.PRIVACY else "public"
    category = body.get("category_id") if body.get("category_id") in youtube_agent.CATEGORIES else "27"
    publish_at, when = None, str(body.get("publish_at") or "").strip()
    if when:   # jam setempat dari halaman -> UTC untuk YouTube
        try:
            local = dt.datetime.fromisoformat(when).astimezone()
        except ValueError:
            return jsonify({"ok": False, "error": "Jadwal tayang tidak valid."}), 400
        if local - dt.datetime.now().astimezone() < dt.timedelta(minutes=15):
            return jsonify({"ok": False, "error": "Jadwal tayang minimal 15 menit dari sekarang."}), 400
        publish_at = local.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    state_file = d / "youtube.json"
    last = [0.0]

    def prog(pct, msg):
        if time.time() - last[0] > 1.5:
            last[0] = time.time()
            write_json(state_file, {"state": "uploading", "progress": pct, "message": msg})

    def work():
        try:
            res = youtube_agent.upload(
                video, title, str(body.get("description", "")), str(body.get("tags", "")), category, privacy,
                publish_at, False, bool(body.get("synthetic", True)),
                channel.LANG_CODE.get(films.settings(fid)["bahasa"], "id"), "", True, prog, shorts=films.is_short(fid))
            write_json(state_file, {"state": "done", "title": title, **res, "time": time.time()})
        except Exception as e:  # noqa: BLE001
            write_json(state_file, {"state": "error", "message": str(e)})

    write_json(state_file, {"state": "uploading", "progress": 0, "message": "Menyiapkan upload..."})
    threading.Thread(target=work, daemon=True).start()
    return jsonify({"ok": True})


@app.get("/film3d/<fid>/file/<path:name>")
def film3d_file(fid, name):
    d = _fdir(fid)
    if not films.servable(fid, name):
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
