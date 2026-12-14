"""Koordinator: menjalankan agent di background thread dan mencatat progres ke status.json."""
import os
import threading
import time
import traceback

from agents import image_agent, renderer, script_agent, timeline, voice_agent
from projects_store import process_alive, project_dir, read_json, write_json

_running: set[str] = set()
_lock = threading.Lock()
_write_lock = threading.Lock()  # satu penulisan status.json dalam satu waktu
_status: dict[str, dict] = {}  # status terkini di memori (file hanya cadangan saat restart)
_last_write: dict[str, float] = {}
WRITE_EVERY = 2.0  # detik; update progres biasa tidak perlu ditulis ke disk tiap saat

STEP_LABELS = {
    "script": "Agent Naskah (Claude)",
    "revise": "Agent Naskah (revisi)",
    "images": "Agent Ilustrasi (OpenAI Image)",
    "voice": "Agent Suara (ElevenLabs/OpenAI)",
    "render": "Render (Whisper + Remotion + FFmpeg)",
    "all": "Pipeline lengkap",
}


def running_any() -> bool:
    """Ada proyek video satuan yang sedang diproses server ini?"""
    with _lock:
        return bool(_running)


def status(pid: str) -> dict:
    with _lock:
        st = dict(_status[pid]) if pid in _status else None
        here = pid in _running
    if not here:
        # Proyek bisa sedang dikerjakan proses lain (Channel Harian lewat Task Scheduler): pakai file yang lebih baru.
        disk = read_json(project_dir(pid) / "status.json")
        if disk and (st is None or disk.get("updated", 0) > st.get("updated", 0)):
            st = disk
    if st is None:
        st = {"state": "idle", "progress": 0, "message": "", "log": []}
    st["running"] = here
    if st.get("state") == "running" and not here:
        proc = st.get("proc")
        if proc and proc != os.getpid() and process_alive(proc):
            st["running"] = True
            st["external"] = True  # dikerjakan proses harian di luar server ini
        else:
            st["state"] = "error"
            st["message"] = "Proses terhenti (server di-restart?). Jalankan lagi."
    return st


def _set(pid: str, **kw) -> None:
    with _lock:
        st = _status.get(pid) or read_json(project_dir(pid) / "status.json", {}) or {}
        st = dict(st)
        log = list(st.get("log", []))
        msg = kw.get("message")
        if msg:
            line = f"{time.strftime('%H:%M:%S')}  {msg}"
            # Pesan progres beruntun ("Render frame 10/900", "Render frame 11/900") cukup 1 baris.
            prev = log[-1][10:] if log else ""
            if prev == msg or (prev[:12] == msg[:12] and any(ch.isdigit() for ch in msg)):
                log[-1] = line
            else:
                log.append(line)
        st.update(kw)
        st["log"] = log[-40:]
        st["updated"] = time.time()
        st["proc"] = os.getpid()
        _status[pid] = st
        now = time.time()
        final = kw.get("state") in ("done", "error", "running")
        if not final and now - _last_write.get(pid, 0) < WRITE_EVERY:
            return
        _last_write[pid] = now
        snapshot = dict(st)
    # status.json hanya cadangan (UI membaca status dari memori). Kalau Windows/antivirus sedang
    # memegang file itu, lewati saja — jangan sampai proses render ikut gagal.
    with _write_lock:
        try:
            write_json(project_dir(pid) / "status.json", snapshot)
        except OSError as e:
            print(f"[status] gagal menyimpan status.json ({e.__class__.__name__}), dilewati")


def voice_is_stale(pid: str) -> bool:
    d = project_dir(pid)
    script, voice = read_json(d / "script.json"), read_json(d / "voice.json")
    if not script or not voice:
        return True
    return voice.get("narrations") != [s["narration"] for s in script["scenes"]]


def start(pid: str, step: str, **params) -> bool:
    if status(pid).get("external"):
        return False
    with _lock:
        if pid in _running:
            return False
        _running.add(pid)
    threading.Thread(target=_run, args=(pid, step, params), daemon=True).start()
    return True


def run_sync(pid: str, step: str, **params) -> dict:
    """Jalankan langkah di thread ini sampai selesai (dipakai Channel Harian). Mengembalikan status akhir."""
    with _lock:
        if pid in _running:
            raise RuntimeError("Proyek ini sedang diproses.")
        _running.add(pid)
    _run(pid, step, params)
    return status(pid)


def note(pid: str, msg: str) -> None:
    """Tambahkan catatan ke log proyek (mis. file aset yang ditolak)."""
    _set(pid, message=msg)


def _run(pid: str, step: str, params: dict) -> None:
    d = project_dir(pid)
    _set(pid, state="running", step=step, progress=0, message=f"Mulai: {STEP_LABELS.get(step, step)}")
    try:
        settings = read_json(d / "settings.json", {})

        def prog(base: int, span: int):
            return lambda pct, msg: _set(pid, progress=base + int(span * pct / 100), message=msg)

        # Pembagian progress bar untuk "Semua": naskah 0-15, ilustrasi 15-45, suara 45-55, render 55-100.
        if step in ("script", "revise") or (step == "all" and not (d / "script.json").exists()):
            if step == "revise":
                _set(pid, progress=10, message="Claude merevisi naskah...")
                script = script_agent.revise_script(settings, read_json(d / "script.json"), params.get("feedback", ""), d)
            else:
                _set(pid, progress=5, message="Claude menyusun scene, narasi, ilustrasi & penempatan aset...")
                script = script_agent.write_script(settings, d)
            write_json(d / "script.json", script)
            _set(pid, progress=100 if step != "all" else 15, message=f"Naskah siap: {len(script['scenes'])} scene")

        script = script_agent.clean_script(read_json(d / "script.json"))  # juga mengubah naskah format lama
        if step == "images":
            only = None
            scene = params.get("scene")
            if isinstance(scene, int) and 0 <= scene < len(script["scenes"]):
                # "Gambar ulang" untuk satu scene: naikkan versinya supaya dapat gambar baru.
                sc = script["scenes"][scene]
                sc["image_variant"] = int(sc.get("image_variant", 0)) + 1
                write_json(d / "script.json", script)
                only = [scene]
            sprite = params.get("sprite")
            member = next((m for m in script.get("cast", []) if m["name"] == sprite), None)
            if member:
                # "Gambar ulang" untuk satu pemeran animasi
                member["sprite_variant"] = int(member.get("sprite_variant", 0)) + 1
                write_json(d / "script.json", script)
                image_agent.generate(d, script, settings, prog(0, 100), required=True, only_sprites=[sprite])
            else:
                image_agent.generate(d, script, settings, prog(0, 100), only=only, required=True)
        elif step == "all":
            image_agent.generate(d, script, settings, prog(15, 30), required=False)

        if step in ("voice", "all"):
            old_voice = read_json(d / "voice.json") or {}
            settings_changed = old_voice.get("signature") != voice_agent.signature(script, settings)
            if step == "voice" or voice_is_stale(pid) or settings_changed:
                base, span = (45, 10) if step == "all" else (0, 100)
                voice = voice_agent.generate(d, script, settings, prog(base, span))
                write_json(d / "voice.json", voice)

        if step in ("render", "all"):
            if not (d / "voice.json").exists():
                raise RuntimeError("Suara belum dibuat. Klik 'Suara' dulu.")
            if voice_is_stale(pid):
                raise RuntimeError("Narasi berubah sejak suara dibuat. Klik 'Suara' dulu.")
            if step == "render":  # prompt yang baru diedit → gambarnya dibuat dulu
                image_agent.generate(d, script, settings, prog(0, 10), required=False)
            base, span = (55, 45) if step == "all" else (10, 90)
            sub = prog(base, span)
            voice = read_json(d / "voice.json")
            props = timeline.build(d, script, voice, settings, lambda p, m: sub(p * 0.2, m))
            silent = renderer.render_video(d, props, sub)
            renderer.mux(d, silent, settings, sub)
            silent.unlink(missing_ok=True)

        _set(pid, state="done", progress=100, message="Selesai ✓")
    except Exception as e:  # noqa: BLE001 - tampilkan error apa pun ke UI
        _set(pid, state="error", message=f"Error: {e}")
        try:
            traceback.print_exc()
        except UnicodeError:
            pass
    finally:
        with _lock:
            _running.discard(pid)
