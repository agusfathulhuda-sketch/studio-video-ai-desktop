"""Channel Harian: "Peristiwa masa lampau yang terjadi pada tanggal ini".

Setiap hari: Wikipedia → Claude memilih peristiwa → video dibuat → judul/deskripsi dari template → upload ke
YouTube (otomatis, atau menunggu persetujuan). Mesin videonya (pengaturan `video.engine`):
  - "film3d" (bawaan): Film 3D — animasi Blender, sama dengan menu 🧊 Film 3D. Filmnya tampil juga di menu itu,
    jadi bisa ditata ulang dari catatanmu sebelum diupload. Entri riwayat menyimpan `fid`.
  - "2d": proyek video biasa (ilustrasi/animasi 2D, pipeline video satuan). Entri riwayat menyimpan `pid`.
Dipakai oleh daily.py (Windows Task Scheduler) dan halaman /channel di UI.
Semua data ada di folder channel/ (tidak di-commit).
"""
import datetime as dt
import os
import re
import subprocess
import threading
import time
from contextlib import contextmanager

import films
import jobs
from agents import history_agent, youtube_agent
from agents.history_agent import BULAN, HARI, year_label, years_ago
from config import BASE_DIR, CHANNEL_DIR, pythonw
from projects_store import new_project, process_alive, project_dir, read_json, write_json

SETTINGS_FILE = CHANNEL_DIR / "settings.json"
HISTORY_FILE = CHANNEL_DIR / "history.json"
LOCK_FILE = CHANNEL_DIR / "run.lock"
LOG_FILE = CHANNEL_DIR / "daily.log"
TASK_NAME = "StudioVideoAI-ChannelHarian"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

MODES = {
    "approval": "Tunggu persetujuanku (video dibuat otomatis, aku klik Upload)",
    "auto": "Otomatis penuh (langsung upload / jadwalkan tayang)",
    "manual": "Hanya siapkan video & judul (aku upload sendiri)",
}
ENGINES = {
    "film3d": "🧊 Animasi 3D (Blender): tokoh kartun di dunia 3D, tanpa gambar AI",
    "2d": "🖼️ Ilustrasi / animasi 2D (gambar AI, perlu kunci OpenAI)",
}
STATUS_LABEL = {
    "running": "sedang dibuat", "ready": "siap diupload", "uploading": "mengunggah", "uploaded": "terupload",
    "scheduled": "terjadwal tayang", "skipped": "dilewati", "error": "gagal",
}

DEFAULTS = {
    "enabled": False,
    "run_time": "06:00",       # jam proses harian (Task Scheduler)
    "publish_time": "17:00",   # jam tayang di YouTube
    "mode": "approval",
    "title_template": "{tanggal} {bulan} {tahun}: {judul} #shorts",
    "description_template": (
        "{tanggal_lengkap}, {tahun_lalu} tahun yang lalu. {peristiwa}\n\n"
        "{caption}\n\n"
        "Sumber: {sumber}\n"
        "Narasi, ilustrasi, dan suara video ini dibuat dengan bantuan AI.\n\n"
        "#sejarah #hariinidalamsejarah #faktasejarah #shorts"
    ),
    "tags": "sejarah, sejarah dunia, hari ini dalam sejarah, peristiwa bersejarah, fakta sejarah, {tahun}, shorts",
    "category_id": "27",
    "privacy": "public",
    "playlist_id": "",
    "synthetic": True,
    "made_for_kids": False,
    "notify": True,
    "avoid_tragedy": True,
    "pick_notes": "",
    "script_notes": ("Buka dengan hook yang bikin penasaran. Ceritakan seperti bercerita ke teman: siapa, apa, "
                     "di mana, dan kenapa peristiwa ini penting. Tutup dengan ajakan follow untuk peristiwa besok."),
    "video": {
        "duration": 60, "language": "Bahasa Indonesia", "narration_mode": "rewrite",
        "style": "bercerita, santai, pakai aku-kamu, bikin penasaran",
        "visual_mode": "mixed", "art_style": "auto", "image_quality": "hemat",
        # mesin video + pengaturan khusus Film 3D (suara & bahasa memakai el_voice, el_model, language)
        "engine": "film3d", "film_detik": 60, "film_format": "tegak", "film_kualitas": "standar",
        "film_latar_min": 0,   # jumlah latar minimal tiap film 3D (0 = Claude yang menentukan)
        "film_gaya": "", "film_teks_layar": False,   # gaya gambar (kunci films.GAYA) + teks di layar
        "film_efek_suara": "sedang",                 # efek suara di bawah narasi (kunci films.EFEK_SUARA; "" = tanpa)
        "film_musik": "", "film_musik_volume": 50,   # backsound: nama berkas di folder musik ("" = tanpa) + volume
        "film_pustaka": [],        # aset dari halaman Aset yang dipakai tiap film (["tokoh:<id>", "benda:<id>", ...])
        "film_gerak_tokoh": "",    # gerak tokoh (kunci films.GERAK_TOKOH; "" = biasa)
    },
}

PLACEHOLDERS = {
    "tanggal": "tanggal (21)", "bulan": "nama bulan (November)", "tahun": "tahun peristiwa (1783)",
    "tahun_lalu": "berapa tahun lalu (243)", "tanggal_lengkap": "21 November 1783", "hari": "hari tayang (Jumat)",
    "tahun_ini": "tahun sekarang (2026)", "judul": "judul dari Claude", "peristiwa": "ringkasan 1 kalimat",
    "caption": "caption dari Claude", "sumber": "link Wikipedia", "brand": "nama akun/brand",
}
TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
LANG_CODE = {"Bahasa Indonesia": "id", "English": "en", "Bahasa Melayu": "ms", "Basa Jawa": "jv"}


# ----------------------------------------------------------------------------- pengaturan
def load_settings() -> dict:
    saved = read_json(SETTINGS_FILE, {}) or {}
    s = {**DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS}}
    s["video"] = {**DEFAULTS["video"], **(saved.get("video") or {})}
    return s


def save_settings(s: dict) -> None:
    write_json(SETTINGS_FILE, s)


# ----------------------------------------------------------------------------- riwayat
_hlock = threading.Lock()


def history() -> dict:
    return read_json(HISTORY_FILE, {}) or {}


def entry(ds: str) -> dict | None:
    return history().get(ds)


def update(ds: str, **kw) -> dict:
    with _hlock:
        h = history()
        e = dict(h.get(ds) or {"date": ds})
        e.update(kw)
        e["updated"] = time.time()
        h[ds] = e
        write_json(HISTORY_FILE, h)
        return e


def history_list(limit: int = 60) -> list[dict]:
    return [e for _, e in sorted(history().items(), reverse=True)][:limit]


def heal() -> None:
    """Entri yang tertinggal berstatus 'sedang dibuat/mengunggah' padahal tidak ada proses yang jalan
    (komputer mati, server ditutup) → tandai supaya bisa dilanjutkan."""
    if running():
        return
    for ds, e in history().items():
        if e.get("status") == "running":
            update(ds, status="error", step="",
                   message="Proses terhenti sebelum selesai (komputer mati / aplikasi ditutup?). Klik 'Lanjutkan'.")
        elif e.get("status") == "uploading":
            update(ds, status="ready", step="", message="Upload terhenti sebelum selesai. Klik Upload lagi.")


# ----------------------------------------------------------------------------- kunci (satu proses harian)
_run_lock = threading.Lock()


def running() -> dict | None:
    info = read_json(LOCK_FILE)
    if info and process_alive(int(info.get("proc") or 0)):
        if info.get("proc") != os.getpid() or _run_lock.locked():
            return info
    return None


@contextmanager
def _guard(what: str):
    if not _run_lock.acquire(blocking=False):
        raise RuntimeError("Channel Harian sedang memproses sesuatu. Tunggu sampai selesai.")
    try:
        other = running()
        if other and other.get("proc") != os.getpid():
            raise RuntimeError(f"Channel Harian sedang berjalan di proses lain ({other.get('what', '')}).")
        write_json(LOCK_FILE, {"proc": os.getpid(), "what": what, "since": time.time()})
        try:
            yield
        finally:
            LOCK_FILE.unlink(missing_ok=True)
    finally:
        _run_lock.release()


# ----------------------------------------------------------------------------- template judul/deskripsi
def placeholders(e: dict, script: dict | None = None, s: dict | None = None) -> dict:
    date = dt.date.fromisoformat(e["date"])
    ev = e.get("event") or {}
    year = int(ev.get("year", date.year))
    return {
        "tanggal": str(date.day), "bulan": BULAN[date.month - 1], "tahun": year_label(year),
        "tahun_lalu": str(years_ago(year, date)), "tahun_ini": str(date.year), "hari": HARI[date.weekday()],
        "tanggal_lengkap": f"{date.day} {BULAN[date.month - 1]} {year_label(year)}",
        "judul": ev.get("headline", ""), "peristiwa": ev.get("summary", ""),
        "caption": (script or {}).get("social_caption", ""), "sumber": ev.get("source_url") or ev.get("page", {}).get("url", ""),
        "brand": ((s or {}).get("video") or {}).get("brand", ""),
    }


def fill(template: str, values: dict) -> str:
    out = re.sub(r"\{(\w+)\}", lambda m: str(values.get(m.group(1), m.group(0))), template or "")
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def video_file(e: dict):
    """Berkas video jadi sebuah entri riwayat (film 3D atau proyek 2D); None kalau belum ada."""
    if e.get("fid"):
        return films.final_video(e["fid"])
    if e.get("pid"):
        f = project_dir(e["pid"]) / "final.mp4"
        return f if f.exists() else None
    return None


def is_short(e: dict) -> bool:
    """Video entri ini Shorts? Proyek 2D selalu tegak & pendek; film 3D tergantung bentuk layar dan panjangnya."""
    return films.is_short(e["fid"]) if e.get("fid") else True


def _no_shorts(text: str) -> str:
    return re.sub(r"[ \t]*#shorts\b", "", text or "", flags=re.IGNORECASE).strip()


def build_meta(ds: str) -> dict:
    s, e = load_settings(), entry(ds) or {}
    if e.get("fid"):   # film 3D tidak punya "caption": pakai narasinya sebagai cerita singkat di deskripsi
        naskah = read_json(films.film_dir(e["fid"]) / "naskah.json", {}) or {}
        story = " ".join((a.get("narasi") or "").strip() for a in naskah.get("adegan") or []).strip()
        script = {"social_caption": story[:3000]}
    else:
        script = read_json(project_dir(e["pid"]) / "script.json", {}) if e.get("pid") else {}
    vals = placeholders(e, script, s)
    title, desc, tags = fill(s["title_template"], vals), fill(s["description_template"], vals), fill(s["tags"], vals)
    if not is_short(e):   # video mendatar / panjang bukan Shorts: tanda #shorts dibuang
        title, desc = _no_shorts(title), _no_shorts(desc)
        tags = ", ".join(t for t in tags.split(",") if t.strip().lower() != "shorts")
    return {"title": youtube_agent.clean_title(title), "description": desc,
            "tags": ", ".join(youtube_agent.clean_tags(tags))}


def publish_at_for(date: dt.date, s: dict) -> str | None:
    """Waktu tayang (UTC, RFC 3339) kalau masih di masa depan; None = tayang sekarang."""
    m = TIME_RE.match(s.get("publish_time") or "")
    if s.get("privacy") != "public" or not m:
        return None
    local = dt.datetime.combine(date, dt.time(int(m.group(1)), int(m.group(2)))).astimezone()
    if local - dt.datetime.now().astimezone() < dt.timedelta(minutes=15):
        return None
    return local.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def brief_notes(s: dict, ev: dict, date: dt.date) -> str:
    return (
        f"This is an 'on this day in history' video. Early in the narration, say that it happened on {date.day} "
        f"{BULAN[date.month - 1]} {year_label(ev['year'])}, {years_ago(ev['year'], date)} years ago. Accuracy matters: "
        "use only facts from the source article, no invented names, numbers, quotes or dates. Illustrations must match "
        "the era and place (clothing, architecture, vehicles and technology of that time). "
        f"Channel owner's directions: {s.get('script_notes', '').strip()}"
    )


# ----------------------------------------------------------------------------- alur harian
DONE_STATES = ("ready", "uploading", "uploaded", "scheduled")


def run_day(date: dt.date, force: bool = False, only_key: str | None = None, log=print) -> dict:
    """Buat video untuk tanggal ini (dan upload kalau mode otomatis).
    force = buat ulang dengan peristiwa lain; only_key = pakai peristiwa pilihan pengguna."""
    ds = date.isoformat()
    with _guard(f"video {ds}"):
        s = load_settings()
        e = entry(ds) or {}
        if e.get("status") in DONE_STATES + ("skipped",) and not (force or only_key):
            log(f"{ds}: sudah ada ({STATUS_LABEL.get(e['status'], e['status'])}), dilewati.")
            return e
        try:
            has_film = bool(e.get("fid")) and films.film_dir(e["fid"]).exists()
            has_project = bool(e.get("pid")) and project_dir(e["pid"]).exists()
            resume = (e.get("status") in ("error", "running") and e.get("event") and not (force or only_key)
                      and (has_film or has_project))
            fid = pid = None
            if resume:  # lanjutkan film/proyek yang kemarin gagal di tengah jalan (mis. kredit suara habis)
                ev, fid, pid = e["event"], (e["fid"] if has_film else None), (None if has_film else e["pid"])
                log(f"{ds}: melanjutkan {'film ' + fid if fid else 'proyek ' + pid}")
            else:
                used = {x["event"]["key"] for x in history().values() if x.get("event")}
                update(ds, status="running", step="Memilih peristiwa dari Wikipedia...", message="", meta=None,
                       youtube=None)
                log(f"{ds}: memilih peristiwa...")
                ev = history_agent.pick(date, used, bool(s["avoid_tragedy"]), s.get("pick_notes", ""), only_key)
                log(f"{ds}: {year_label(ev['year'])} — {ev['headline']}")
                update(ds, event=ev, step=f"Membaca sumber: {ev['page']['title']}")
                content, src = history_agent.source_material(ev, date)
                ev["source_url"] = src
                v = s["video"]
                if v.get("engine") == "film3d":
                    fid = films.create(f"{ds} {ev['headline']}"[:60],
                                       f"{content}\n\nDIRECTIONS FROM THE CHANNEL:\n{brief_notes(s, ev, date)}",
                                       _int(v.get("film_detik"), 60), v.get("film_kualitas") or "standar",
                                       v.get("el_voice") or "", v.get("el_model") or "",
                                       v.get("language") or "Bahasa Indonesia", v.get("film_format") or "tegak",
                                       v.get("film_latar_min"), gaya=v.get("film_gaya") or "",
                                       teks_layar=bool(v.get("film_teks_layar")),
                                       efek_suara=v.get("film_efek_suara") or "",
                                       musik=v.get("film_musik") or "",
                                       musik_volume=v.get("film_musik_volume", 50),
                                       aset_pustaka=v.get("film_pustaka") or [],
                                       gerak_tokoh=v.get("film_gerak_tokoh") or "")
                else:
                    settings = {**v, "topic": ev["headline"], "content": content, "narration_mode": "rewrite",
                                "brief_notes": brief_notes(s, ev, date),
                                "channel": {"date": ds, "event_key": ev["key"]}}
                    pid = new_project(settings)
            if fid:
                update(ds, status="running", event=ev, fid=fid, pid=None, message="",
                       step="Membuat film 3D: naskah → benda → suara → render (±1 jam untuk 1 menit video)")
                _wait_films(ds, log)
                st = films.run_sync(fid, "lanjut" if resume else "buat")
            else:
                update(ds, status="running", event=ev, pid=pid, fid=None, message="",
                       step="Membuat video: naskah → ilustrasi → suara → render")
                st = jobs.run_sync(pid, "all")
            if st.get("state") != "done":
                raise RuntimeError(st.get("message") or "Pembuatan video gagal.")
            update(ds, status="ready", step="", meta=build_meta(ds), message="")
            log(f"{ds}: video siap ({fid or pid})")
        except Exception as ex:  # noqa: BLE001
            update(ds, status="error", step="", message=str(ex).removeprefix("Error: "))
            raise
        if s["mode"] == "auto":
            return _upload(ds, log)
        return entry(ds) or {}


def _int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _wait_films(ds: str, log=print, limit: float = 6 * 3600) -> None:
    """Film 3D dirender satu per satu (Blender memakai seluruh kartu grafis): tunggu kalau ada film lain yang sedang
    diproses, di proses ini maupun di proses lain (server aplikasi)."""
    t0, told = time.time(), False
    while True:
        other = films.busy() or films.busy_elsewhere()
        if not other:
            return
        if time.time() - t0 > limit:
            raise RuntimeError(f"Film lain ({other}) masih diproses sejak lama. Coba lagi setelah film itu selesai.")
        if not told:
            log(f"{ds}: menunggu film lain ({other}) selesai dirender ...")
            told = True
        update(ds, step=f"Menunggu film lain ({other}) selesai dirender ...")
        time.sleep(30)


def upload_day(ds: str, log=print) -> dict:
    with _guard(f"upload {ds}"):
        return _upload(ds, log)


def _upload(ds: str, log=print) -> dict:
    s, e = load_settings(), entry(ds) or {}
    video = video_file(e)
    if not video:
        raise RuntimeError("Belum ada video untuk tanggal ini.")
    if e.get("status") in ("uploaded", "scheduled"):
        raise RuntimeError("Video tanggal ini sudah diupload.")
    meta = e.get("meta") or build_meta(ds)
    publish_at = publish_at_for(dt.date.fromisoformat(ds), s)
    update(ds, status="uploading", step="Mengunggah ke YouTube...", message="")
    last = [0.0]

    def prog(pct, msg):
        if time.time() - last[0] > 2 or pct >= 100:
            last[0] = time.time()
            update(ds, step=msg)

    try:
        res = youtube_agent.upload(
            video, meta["title"], meta["description"], meta["tags"],
            s["category_id"], s["privacy"], publish_at, bool(s["made_for_kids"]), bool(s["synthetic"]),
            LANG_CODE.get(s["video"].get("language", ""), "id"), s.get("playlist_id", ""), bool(s["notify"]), prog,
            shorts=is_short(e))
    except Exception as ex:  # noqa: BLE001 - video tetap siap, upload bisa dicoba lagi
        update(ds, status="ready", step="", message=f"Upload gagal: {ex}")
        log(f"{ds}: upload gagal: {ex}")
        raise
    e = update(ds, status="scheduled" if publish_at else "uploaded", step="", youtube=res,
               message=res.get("warning", ""))
    log(f"{ds}: terupload {res['url']}" + (f" (tayang {publish_at})" if publish_at else ""))
    return e


def candidates(date: dt.date) -> list[dict]:
    used = {x["event"]["key"] for x in history().values() if x.get("event")}
    return [{"key": ev["key"], "year": year_label(ev["year"]), "text": ev["text"], "selected": ev["selected"],
             "pages": [p["title"] for p in ev["pages"]], "url": ev["pages"][0]["url"] if ev["pages"] else "",
             "used": ev["key"] in used}
            for ev in history_agent.events_on(date.month, date.day) if ev["pages"]]


# ----------------------------------------------------------------------------- Windows Task Scheduler
def _ps(script: str) -> subprocess.CompletedProcess:
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                          text=True, errors="replace", timeout=60, creationflags=NO_WINDOW)


_sched_cache: dict = {"t": 0.0, "value": None}


def schedule_status(fresh: bool = False) -> dict:
    if os.name != "nt":
        return {"supported": False, "registered": False}
    if not fresh and _sched_cache["value"] and time.time() - _sched_cache["t"] < 30:
        return _sched_cache["value"]
    r = _ps(
        f"$t = Get-ScheduledTask -TaskName '{TASK_NAME}' -ErrorAction SilentlyContinue; "
        "if ($t) { $i = $t | Get-ScheduledTaskInfo; $ci = [Globalization.CultureInfo]::InvariantCulture; "
        "$n = if ($i.NextRunTime) { $i.NextRunTime.ToString('yyyy-MM-dd HH:mm', $ci) } else { '' }; "
        "$l = if ($i.LastRunTime -and $i.LastRunTime.Year -gt 2000) { $i.LastRunTime.ToString('yyyy-MM-dd HH:mm', $ci) } else { '' }; "
        "Write-Output ('OK|' + [string]$t.State + '|' + $n + '|' + $l + '|' + [string]$i.LastTaskResult) }"
    )
    line = next((x for x in r.stdout.splitlines() if x.startswith("OK|")), "")
    if line:
        _, state, nxt, last, result = (line.split("|") + [""] * 5)[:5]
        value = {"supported": True, "registered": True, "state": state, "next": nxt, "last": last, "result": result}
    else:
        value = {"supported": True, "registered": False}
    _sched_cache.update(t=time.time(), value=value)
    return value


def schedule_enable(run_time: str) -> dict:
    if not TIME_RE.match(run_time or ""):
        raise RuntimeError("Jam proses tidak valid (format HH:MM).")
    pyw = pythonw()   # venv saat pengembangan, runtime/python di paket aplikasi desktop
    if not pyw.exists():
        raise RuntimeError(f"Python tidak ditemukan di {pyw}. Pasang ulang aplikasinya.")

    def q(p) -> str:
        return str(p).replace("'", "''")

    r = _ps(
        f"$a = New-ScheduledTaskAction -Execute '{q(pyw)}' -Argument '\"{q(BASE_DIR / 'daily.py')}\" --scheduled' "
        f"-WorkingDirectory '{q(BASE_DIR)}'; "
        f"$t = New-ScheduledTaskTrigger -Daily -At '{run_time}'; "
        "$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -AllowStartIfOnBatteries "
        "-DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 12) -MultipleInstances IgnoreNew; "
        f"Register-ScheduledTask -TaskName '{TASK_NAME}' -Action $a -Trigger $t -Settings $s "
        "-Description 'Studio Video AI: video harian Peristiwa masa lampau yang terjadi pada tanggal ini' -Force | Out-Null"
    )
    st = schedule_status(fresh=True)
    if not st.get("registered"):
        raise RuntimeError(f"Gagal membuat jadwal Windows: {(r.stderr or r.stdout).strip()[:300]}")
    return st


def schedule_disable() -> dict:
    _ps(f"Unregister-ScheduledTask -TaskName '{TASK_NAME}' -Confirm:$false -ErrorAction SilentlyContinue")
    return schedule_status(fresh=True)


def log_tail(lines: int = 40) -> str:
    try:
        return "\n".join(LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except FileNotFoundError:
        return ""
