"""Efek suara Film 3D: dirancang Claude dari naskah yang SUDAH jadi, dibuat ElevenLabs (Sound Effects), disimpan di
pustaka bunyi (studio3d/bunyi) supaya film berikutnya memakainya lagi tanpa biaya, lalu dicampur di bawah narasi.

Naskah film (naskah.json) tidak disentuh: rencana bunyi disimpan sendiri di <film>/bunyi.json. Jadi film tanpa efek
suara berjalan persis seperti sebelumnya, dan mengubah bunyi tidak pernah merender ulang gambar.

  <film>/bunyi.json      {"versi": 1, "adegan": [{"sidik", "bunyi": [butir], "pesan": [permintaan penonton]} | null]}
  <film>/efek.wav        lajur efek suara saja (44,1 kHz stereo)
  <film>/suara_efek.wav  narasi + efek suara (ini yang masuk ke video jadi)
  <film>/suara_musik.wav narasi + efek suara (kalau ada) + backsound (film ber-backsound: ini yang masuk ke video)
  studio3d/bunyi/<nama>.mp3 + <nama>.json   pustaka bunyi (dipakai ulang semua film)

Butir bunyi: {"jenis": "suasana" | "terus" | "sekali", "nama", "deskripsi", "detik", "mulai", "selesai", "keras"};
mulai/selesai = pecahan panjang adegan (0 awal, 1 akhir), sama seperti waktu lain di naskah.

Backsound = berkas musik milik pengguna (bukan buatan AI, tanpa biaya): diputar di belakang sepanjang film, kerasnya
diukur lalu ditaruh terhadap kerasnya narasi dan otomatis mengecil selama narator bicara (lihat lajur_musik).
"""
import hashlib
import json
import re
import subprocess
import time
import wave
from collections import Counter
from pathlib import Path

from agents import elevenlabs, script_agent
from config import FFMPEG

DIR = Path(__file__).resolve().parent.parent / "studio3d" / "bunyi"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SR = 44100                     # lajur efek suara: 44,1 kHz stereo (seperti MP3 dari ElevenLabs)

# pilihan di formulir ("" = tanpa efek suara); yang pertama = bawaan formulir
TINGKAT = {"sedang": "Sedang — disarankan", "pelan": "Pelan — hanya di latar", "keras": "Keras — lebih terasa",
           "": "Tanpa efek suara"}
TINGKAT_DB = {"pelan": -6.0, "sedang": 0.0, "keras": 6.0}
JENIS = ("suasana", "terus", "sekali")
# kerasnya tiap jenis bunyi terhadap kerasnya narasi saat bicara (dB): narasi selalu paling jelas.
# Dikalibrasi dengan bunyi ElevenLabs sungguhan (film contoh 8 adegan): narasi rata-rata 12-20 dB di atas efeknya.
JENIS_DB = {"suasana": -18.0, "terus": -12.0, "sekali": -6.0}
KERAS_DB = {"pelan": -4.0, "sedang": 0.0, "keras": 4.0}
PANJANG = {"suasana": 10.0, "terus": 6.0}     # detik bunyi BARU yang diputar berulang
SEKALI = (0.5, 5.0, 2.0)                      # detik bunyi baru sekali bunyi: paling pendek, paling panjang, bawaan
PER_ADEGAN = 6                                # butir terbanyak per adegan
BAGIAN = 40                                   # adegan terbanyak per pertanyaan ke Claude
NARASI_DB = -21.0                             # kerasnya narasi kalau tidak bisa diukur (film tanpa narasi)
LEBUR = 0.6                                   # detik: suasana lama dilebur ke suasana baru di pergantian adegan

# backsound (musik milik pengguna). Kerasnya terhadap kerasnya narasi saat bicara (dB), di volume 50:
MUSIK_EKSTENSI = (".mp3", ".wav", ".m4a", ".aac")
MUSIK_DB = -20.0          # selama narator bicara: musik jauh di bawah suaranya
MUSIK_JEDA_DB = -12.0     # selama narator diam (jeda panjang, adegan tanpa kata): musik naik mengisi
MUSIK_SENDIRI_DB = -18.0  # film tanpa narasi sama sekali: kerasnya musik (dBFS)
MUSIK_VOLUME = 50         # bawaan penggeser volume (0..100): 100 = +12 dB, 25 = -12 dB, 0 = tanpa musik
MUSIK_MASUK, MUSIK_KELUAR = 0.8, 2.0          # detik: musik masuk di awal film, menghilang di akhir film
MUSIK_SAMBUNG = 3.0                           # detik: akhir musik dilebur ke awalnya kalau musiknya diulang
MUSIK_MENDAHULUI, MUSIK_TAHAN, MUSIK_LANDAI = 0.30, 0.45, 0.50   # detik: lihat _selubung

STR, NUM = {"type": "string"}, {"type": "number"}


def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


BUTIR = _obj({"jenis": {"type": "string", "enum": list(JENIS)}, "nama": STR, "deskripsi": STR, "detik": NUM,
              "mulai": NUM, "selesai": NUM, "keras": {"type": "string", "enum": list(KERAS_DB)}})
SKEMA = _obj({"adegan": {"type": "array", "items": _obj({"nomor": NUM, "bunyi": {"type": "array", "items": BUTIR}})}})
SKEMA_UBAH = _obj({
    "adegan": {"type": "array", "items": _obj({"nomor": NUM, "permintaan": STR,
                                               "bunyi": {"type": "array", "items": BUTIR}})},
    "ringkasan": {"type": "array", "items": STR},
    "lain": {"type": "boolean"},
})

ATURAN = """You are the sound designer of a narrated 3D animated video. A narrator speaks during almost the whole video
and must stay perfectly clear, so your sound effects sit UNDER the voice: one quiet bed of ambience per scene plus a
few accents for what is seen happening. There is no music. You get the finished shooting plan scene by scene (what
the picture shows, with the time of every action as a FRACTION of the scene: 0 = start, 1 = end) and the SOUND
LIBRARY of this studio. For every scene you are asked about, you answer with its list of sounds (`bunyi`).

Each sound:
- `jenis`: "suasana" = the ambience of the place: a continuous bed during the whole scene (`mulai` 0, `selesai` 1).
  "terus" = a sound that keeps going WHILE something visible happens, from `mulai` to `selesai`: an engine while the
  vehicle drives, hooves while the horse runs, hammering, digging, sawing, a cheering or murmuring crowd, a crackling
  fire, running water, frying. "sekali" = one sound that happens once, at `mulai` (`selesai` = the same number): an
  explosion, a splash, a door, a gunshot, a bell, a cap clicking shut, something falling.
- `nama`: the id of the sound. Take one from the SOUND LIBRARY whenever one fits (it is ready and free). Otherwise
  invent a new id: short, lowercase with underscores, naming the sound itself ("hujan_deras", "pasar_ramai",
  "ledakan_jauh", "pintu_kayu_berderit").
- `deskripsi`: only for a NEW sound: what a sound-effect generator must produce, in precise English, one sentence:
  the source, the material, the manner, the place and the distance ("Steady heavy tropical rain on leaves and wet
  ground, no thunder"; "A busy traditional market, murmuring crowd and distant vendors, no distinct words"; "One deep
  distant explosion with a rumbling tail"). Never music, singing, a melody, speech or words that can be understood.
  "" for a library sound.
- `detik`: only for a NEW "sekali" sound: how long it lasts, 0.5-5 seconds (a click 0.5, a splash 1.5, an explosion
  3-4). 0 otherwise.
- `keras`: "pelan" | "sedang" | "keras": how present the sound is compared with other sounds of its kind (a distant
  event or a calm bed "pelan"; the event the narration is about "keras"). Use "sedang" unless there is a reason.

RULES
1. Every scene gets exactly ONE "suasana" that fits its set, time of day and weather: rain or a storm when the
   weather says so, crickets at night, birds on a forest morning, wind on a mountain, surf on a coast, traffic in a
   city street, a quiet room tone indoors, a low deep hum in outer space. Scenes that play in the same set at the
   same time of day and in the same weather use the SAME `nama`, so that the bed runs on without a break.
2. Add 0-3 "terus"/"sekali" sounds per scene, ONLY for things the plan shows happening in that scene (an effect, a
   moving object, an action of a character or of the crowd, the weather). Take `mulai`/`selesai` from the plan: an
   explosion sounds at the start of its effect, an engine runs while its object moves, a crowd cheers while it
   cheers. A scene in which nothing audible happens gets only its ambience. A few well-placed sounds are better than
   many.
3. Nothing for the narrator, the camera, cuts or on-screen text: no whooshes, risers or musical stings, no voices
   that speak words, and no laughter or screams unless the plan shows people doing exactly that.
4. REUSE. Every NEW sound is generated once (it costs the client credits) and then joins the library. Use the same
   `nama` every time the same sound occurs in the video and never invent two sounds for the same thing. Describe a
   new sound (`deskripsi`, `detik`) at its FIRST use; later uses of the same `nama` leave `deskripsi` "" and `detik`
   0.
5. A scene marked REAL VIDEO plays the client's own footage: its `bunyi` is [].
Answer with `adegan`: one entry per scene you were asked about, with its number (`nomor`) and its `bunyi`."""

ATURAN_UBAH = """

THIS TIME the video is FINISHED and the client has watched it. Below are the client's requests (in Indonesian), the
scenes with their time in the finished video, and the CURRENT sounds of every scene. Some requests may be about the
SOUND EFFECTS (louder, quieter, remove a sound, add a sound, another sound, no sound in a scene, everywhere or in one
scene). Carry out exactly those, changing nothing else. Requests about the picture, the staging, objects, on-screen
text or the narrator's voice and words are handled by somebody else: ignore them here. "Adegan 3" means Scene 3; a
time such as "detik 12" is a moment in the finished video.
The background MUSIC of the video ("backsound", "musik", "lagu") is not a sound effect and not yours to change: for a
request about the music or its volume change no sound, do not count it for `lain`, and put this one line in
`ringkasan`: "Backsound: musik dan volumenya diubah di panel Efek suara & backsound di halaman film ini (pilih
musiknya atau geser volumenya, lalu klik Terapkan)."
Answer with:
- `adegan`: ONLY the scenes whose sounds you change, each with its complete new `bunyi` list and, in `permintaan`,
  the client's sound request for that scene in one English sentence (it is remembered if the scene is restaged later).
  Scenes you do not list keep their sounds. [] if no request is about sound.
- `ringkasan`: in Indonesian, one short line per sound change, each starting with its scene ("Adegan 3: suara hujan
  dipelankan"). If a sound request could not be carried out, say so in its own line, with the reason. [] if no
  request is about sound.
- `lain`: true if at least one request is about something OTHER than sound effects (picture, staging, objects, text,
  narration); false if ALL requests are about sound effects only."""

# dititipkan ke catatan penonton yang dibaca sutradara gambar, supaya ia tidak menjawab permintaan tentang bunyi
CATATAN_SUTRADARA = ("\n\n(Requests about SOUND EFFECTS are carried out by the sound designer in a separate step: "
                     "ignore them here, change nothing for them and do not mention them in `ringkasan`.)")


# ------------------------------------------------------------------ pustaka bunyi
def _slug(name) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(name or "").lower()).strip("_")[:40].strip("_")


def pustaka() -> dict[str, dict]:
    """Bunyi yang sudah ada: {nama: {"jenis", "deskripsi", "detik", "berkas": Path}} (hanya yang berkas MP3-nya ada)."""
    out = {}
    if not DIR.is_dir():
        return out
    for j in sorted(DIR.glob("*.json")):
        mp3 = j.with_suffix(".mp3")
        try:
            info = json.loads(j.read_text(encoding="utf-8"))
            if not (isinstance(info, dict) and mp3.is_file() and mp3.stat().st_size > 400 and _slug(j.stem) == j.stem):
                continue
            out[j.stem] = {"jenis": info.get("jenis") if info.get("jenis") in JENIS else "sekali",
                           "deskripsi": str(info.get("deskripsi") or "")[:400],
                           "detik": float(info.get("detik") or 0), "berkas": mp3}
        except (OSError, ValueError, TypeError):
            continue
    return out


def _simpan_bunyi(nama: str, mp3: bytes, info: dict) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    for path, data in ((DIR / f"{nama}.mp3", mp3),
                       (DIR / f"{nama}.json", json.dumps(info, ensure_ascii=False, indent=1).encode("utf-8"))):
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)


def _teks_pustaka(lib: dict) -> str:
    if not lib:
        return "  (empty: every sound of this video is new)"
    return "\n".join(f"  - {n} ({v['jenis']}" + (f", {v['detik']:g} s" if v["jenis"] == "sekali" and v["detik"] else "")
                     + f"): {v['deskripsi']}" for n, v in lib.items())


# ------------------------------------------------------------------ naskah -> ringkasan adegan untuk perancang bunyi
def _video(sc: dict) -> bool:
    return bool(isinstance((sc or {}).get("video"), dict) and sc["video"].get("id"))


def _lokasi(script: dict, sc: dict) -> dict:
    sets = [x for x in script.get("lokasi") or [] if isinstance(x, dict)]
    return next((x for x in sets if x.get("id") == sc.get("lokasi")), sets[0] if sets else {})


def _t(v) -> str:
    try:
        return f"{min(max(float(v), 0.0), 1.0):.2f}"
    except (TypeError, ValueError):
        return "0.00"


def _kepala(script: dict, i: int) -> str:
    sc = script["adegan"][i]
    if _video(sc):
        return "REAL VIDEO"
    loc = _lokasi(script, sc)
    return (f'set "{loc.get("id") or ""}", ground {loc.get("tanah") or "?"}, time {sc.get("waktu") or loc.get("waktu") or "?"}, '
            f'weather {sc.get("cuaca") or "cerah"}')


def ringkas(script: dict, i: int) -> str:
    """Apa yang tampak & terjadi di satu adegan, untuk perancang bunyi (teks; waktu = pecahan adegan)."""
    sc = script["adegan"][i]
    if _video(sc):
        return "  REAL VIDEO (the client's own footage): no sound effects."
    loc = _lokasi(script, sc)
    lines = [_kepala(script, i), f'narration: "{" ".join(str(sc.get("narasi") or "").split())}"']
    if str(sc.get("bukti_visual") or "").strip():
        lines.append("the picture shows: " + " ".join(str(sc["bukti_visual"]).split()))
    kinds, ids = Counter(), {}
    for p in loc.get("properti") or []:
        if not isinstance(p, dict) or not p.get("jenis"):
            continue
        try:
            n = max(len(p.get("di") or []), int(float(p.get("jumlah") or 0)), 1)
        except (TypeError, ValueError):
            n = 1
        kinds[str(p["jenis"])] += n
        if p.get("id"):
            ids[str(p["id"])] = str(p["jenis"])
    if kinds:
        lines.append("in the set: " + ", ".join(f"{k} x{n}" if n > 1 else k for k, n in kinds.items()))
    for t in sc.get("tokoh") or []:
        acts = ", ".join(f'{a.get("jenis")} {_t(a.get("mulai"))}-{_t(a.get("selesai"))}' for a in t.get("aksi") or []
                         if isinstance(a, dict))
        lines.append(f'character {t.get("id")}' + (f' holding {t["pegang"]}' if t.get("pegang") else "")
                     + (f": {acts}" if acts else ""))
    for g in sc.get("figuran") or []:
        lines.append(f'crowd of {g.get("jumlah")} "{g.get("dasar")}": {g.get("aksi")}'
                     + (f' holding {g["pegang"]}' if g.get("pegang") else ""))
    for m in sc.get("gerak_benda") or []:
        lines.append(f'moving object {m.get("id")} ({ids.get(str(m.get("id")), "?")}): {m.get("jenis")}'
                     + (f' "{m["nama"]}"' if m.get("nama") else "") + f' {_t(m.get("mulai"))}-{_t(m.get("selesai"))}')
    for e in sc.get("efek") or []:
        lines.append(f'effect {e.get("jenis")} {_t(e.get("mulai"))}-{_t(e.get("selesai"))}'
                     + (f' on {e["ikut"]}' if e.get("ikut") else ""))
    return "\n".join("  " + x for x in lines)


def sidik(script: dict, i: int) -> str:
    """Sidik jari adegan untuk bunyinya: berubah kalau yang tampak/terjadi di adegan itu berubah."""
    return hashlib.sha1(ringkas(script, i).encode("utf-8")).hexdigest()[:16]


def _benda(script: dict) -> str:
    rows = [f'  - {b.get("id")}: {" ".join(str(b.get("deskripsi") or "").split())[:110]}'
            for b in script.get("benda") or [] if isinstance(b, dict) and b.get("id")]
    return "\n".join(rows) or "  (none)"


# ------------------------------------------------------------------ rencana bunyi (bunyi.json)
def rapikan(cues, video: bool = False) -> list[dict]:
    """Butir bunyi satu adegan dari jawaban Claude -> butir yang sah (adegan video asli: selalu [])."""
    if video:
        return []

    def num(v):
        try:
            return float(v or 0)
        except (TypeError, ValueError):
            return 0.0

    out, bed = [], False
    for c in cues if isinstance(cues, list) else []:
        if not isinstance(c, dict) or c.get("jenis") not in JENIS or not _slug(c.get("nama")):
            continue
        kind = c["jenis"]
        a, b = min(max(num(c.get("mulai")), 0.0), 1.0), min(max(num(c.get("selesai")), 0.0), 1.0)
        if kind == "suasana":
            if bed:
                continue
            bed, a, b = True, 0.0, 1.0
        elif kind == "terus":
            if a >= 0.97:
                continue
            if b <= a:
                b = min(1.0, a + 0.5)
        else:
            b = a
        secs = min(max(num(c.get("detik")) or SEKALI[2], SEKALI[0]), SEKALI[1]) if kind == "sekali" else 0.0
        out.append({"jenis": kind, "nama": _slug(c["nama"]),
                    "deskripsi": " ".join(str(c.get("deskripsi") or "").split())[:400], "detik": round(secs, 1),
                    "mulai": round(a, 3), "selesai": round(b, 3),
                    "keras": c.get("keras") if c.get("keras") in KERAS_DB else "sedang"})
    return out[:PER_ADEGAN]


def ada(out_dir: Path) -> bool:
    return (Path(out_dir) / "bunyi.json").is_file()


def muat(out_dir: Path, n: int | None = None) -> list:
    """Baris rencana per adegan ([{"sidik", "bunyi", "pesan"} | None]); n = jumlah adegan film (daftar disesuaikan)."""
    try:
        data = json.loads((Path(out_dir) / "bunyi.json").read_text(encoding="utf-8"))
        rows = data.get("adegan") if isinstance(data, dict) else None
    except (OSError, ValueError):
        rows = None
    out = []
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict) and isinstance(r.get("bunyi"), list):
            out.append({"sidik": str(r.get("sidik") or ""), "bunyi": rapikan(r["bunyi"]),
                        "pesan": [str(x)[:300] for x in r.get("pesan") or [] if str(x).strip()][:6]})
        else:
            out.append(None)
    if n is not None:
        out = (out + [None] * n)[:n]
    return out


def _tulis(out_dir: Path, rows: list) -> None:
    path = Path(out_dir) / "bunyi.json"
    tmp = path.with_name("bunyi.json.tmp")
    tmp.write_text(json.dumps({"versi": 1, "adegan": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def nama_adegan(out_dir: Path, n: int) -> list[list[str]]:
    """Nama bunyi tiap adegan (untuk halaman film): [] kalau belum dirancang."""
    return [[c["nama"] for c in r["bunyi"]] if r else [] for r in muat(out_dir, n)]


def _baris_lain(script: dict, rows: list, skip: set) -> str:
    out = []
    for i, r in enumerate(rows):
        if i in skip or not r or not r["bunyi"]:
            continue
        out.append(f"  Scene {i + 1} [{_kepala(script, i)}]: "
                   + ", ".join(f'{c["nama"]} ({c["jenis"]})' for c in r["bunyi"]))
    return "\n".join(out) or "  (none yet)"


def _baru(rows: list, lib: dict) -> dict[str, dict]:
    """Bunyi BARU (belum ada di pustaka) yang sudah punya keterangan di rencana: {nama: butir pertamanya}."""
    new = {}
    for r in rows:
        for c in (r or {}).get("bunyi") or []:
            if c["nama"] not in lib and c["nama"] not in new and c["deskripsi"]:
                new[c["nama"]] = c
    return new


def _jawaban(ans: dict, allowed: set) -> dict[int, dict]:
    out = {}
    for item in (ans or {}).get("adegan") or []:
        try:
            i = int(round(float(item.get("nomor")))) - 1
        except (TypeError, ValueError, AttributeError):
            continue
        if i in allowed and i not in out:
            out[i] = item
    return out


def rencanakan(script: dict, out_dir: Path, durs: list[float], log=print, prog=None) -> list:
    """Pastikan tiap adegan punya rencana bunyi yang cocok dengan naskah sekarang; yang belum ada / adegannya sudah
    berubah dirancang Claude. Mengembalikan baris rencananya (adegan yang gagal dirancang = None)."""
    n = len(script["adegan"])
    rows = muat(out_dir, n)
    marks = [sidik(script, i) for i in range(n)]
    need = []
    for i in range(n):
        if rows[i] and rows[i]["sidik"] == marks[i]:
            continue
        if _video(script["adegan"][i]):
            rows[i] = {"sidik": marks[i], "bunyi": [], "pesan": []}
        else:
            need.append(i)
    if not need:
        _tulis(out_dir, rows)
        return rows
    log(f"   Claude merancang efek suara {len(need)} adegan ...")
    lib = pustaka()
    for k in range(0, len(need), BAGIAN):
        part = need[k:k + BAGIAN]
        if prog:
            prog(k / len(need), f"Claude merancang efek suara (adegan {part[0] + 1}-{part[-1] + 1}) ...")
        new = _baru([r for j, r in enumerate(rows) if j not in part], lib)
        blocks = []
        for i in part:
            old = rows[i] or {}
            blocks.append(f"Scene {i + 1} ({durs[i]:.1f} s):\n{ringkas(script, i)}"
                          + "".join(f"\n  STANDING CLIENT REQUEST about the sound of this scene: {p}"
                                    for p in old.get("pesan") or []))
        ask = (f'VIDEO: "{script.get("judul") or ""}", {n} scenes.\n\nSOUND LIBRARY (ready, free):\n{_teks_pustaka(lib)}'
               "\n\nNEW SOUNDS ALREADY DESCRIBED FOR OTHER SCENES OF THIS VIDEO (use these ids for the same sounds and "
               'leave `deskripsi` "" and `detik` 0):\n'
               + ("\n".join(f'  - {m} ({c["jenis"]}): {c["deskripsi"]}' for m, c in new.items()) or "  (none)")
               + f"\n\nSOUNDS OF THE OTHER SCENES (keep the ambience of a set consistent):\n{_baris_lain(script, rows, set(part))}"
               + f"\n\nOBJECTS OF THIS VIDEO:\n{_benda(script)}"
               + "\n\nSCENES TO DESIGN:\n" + "\n\n".join(blocks))
        try:
            got = _jawaban(script_agent.ask(ask, SKEMA, ATURAN, timeout=900), set(part))
        except Exception as e:   # noqa: BLE001 - film tetap jadi; adegan ini dicoba lagi pada kesempatan berikutnya
            log(f"   WARNING efek suara adegan {part[0] + 1}-{part[-1] + 1} belum dirancang ({str(e).splitlines()[0][:200]})")
            continue
        for i in part:
            if i in got:
                rows[i] = {"sidik": marks[i], "bunyi": rapikan(got[i].get("bunyi")),
                           "pesan": list((rows[i] or {}).get("pesan") or [])}
        _tulis(out_dir, rows)
    left = [i + 1 for i in need if not (rows[i] and rows[i]["sidik"] == marks[i])]
    if left:
        log(f"   WARNING adegan {', '.join(map(str, left))} belum punya efek suara; klik Lanjutkan / Terapkan untuk "
            "mencobanya lagi.")
    _tulis(out_dir, rows)
    return rows


def ubah(script: dict, out_dir: Path, notes: str, times: list | None = None, log=print) -> dict:
    """Catatan penonton (tata ulang) tentang EFEK SUARA dikerjakan di sini, tanpa menyentuh gambar.

    Mengembalikan {"berubah": [nomor adegan yang bunyinya berubah], "ringkasan": [baris], "lain": bool}; lain = ada
    permintaan yang BUKAN tentang efek suara (itu dikerjakan sutradara gambar)."""
    n = len(script["adegan"])
    rows = muat(out_dir, n)
    lib = pustaka()
    lines = []
    for i in range(n):
        when = f", {times[i][0]:.1f}-{times[i][1]:.1f} s of the video" if times else ""
        cur = json.dumps((rows[i] or {}).get("bunyi") or [], ensure_ascii=False)
        body = ringkas(script, i) if n <= BAGIAN else ("  " + _kepala(script, i) + "\n  narration: \""
                                                       + " ".join(str(script["adegan"][i].get("narasi") or "").split()) + '"')
        lines.append(f"Scene {i + 1}{when}:\n{body}\n  CURRENT SOUNDS: {cur}")
    ask = (f'VIDEO: "{script.get("judul") or ""}", {n} scenes.\n\nCLIENT REQUESTS:\n{notes.strip()}'
           f"\n\nSOUND LIBRARY (ready, free):\n{_teks_pustaka(lib)}"
           f"\n\nOBJECTS OF THIS VIDEO:\n{_benda(script)}\n\nSCENES:\n" + "\n\n".join(lines))
    ans = script_agent.ask(ask, SKEMA_UBAH, ATURAN + ATURAN_UBAH, timeout=900)
    changed = []
    for i, item in sorted(_jawaban(ans, set(range(n))).items()):
        new = rapikan(item.get("bunyi"), _video(script["adegan"][i]))
        old = rows[i] or {"sidik": sidik(script, i), "bunyi": [], "pesan": []}
        want = " ".join(str(item.get("permintaan") or "").split())[:300]
        if new != old["bunyi"]:
            changed.append(i + 1)
        rows[i] = {"sidik": old["sidik"], "bunyi": new,
                   "pesan": (old.get("pesan") or []) + ([want] if want and want not in (old.get("pesan") or []) else [])}
        rows[i]["pesan"] = rows[i]["pesan"][-6:]
    if changed:
        _tulis(out_dir, rows)
    summary = [str(x).strip()[:300] for x in ans.get("ringkasan") or [] if str(x).strip()][:40]
    for line in summary:
        log("   perubahan efek suara: " + line)
    return {"berubah": changed, "ringkasan": summary, "lain": bool(ans.get("lain", True))}


# ------------------------------------------------------------------ membuat bunyi baru (ElevenLabs)
def siapkan(rows: list, log=print, prog=None) -> dict[str, dict]:
    """Bunyi yang dipakai rencana ini dan belum ada di pustaka dibuat ElevenLabs (sekali; setelah itu milik pustaka).
    Mengembalikan pustaka terbaru. Bunyi yang gagal dibuat dilewati (film tetap jadi, tanpa bunyi itu)."""
    lib = pustaka()
    used = {c["nama"] for r in rows for c in (r or {}).get("bunyi") or []}
    new = _baru(rows, lib)
    lost = sorted(used - set(lib) - set(new))
    if lost:
        log(f"   WARNING bunyi tanpa keterangan dilewati: {', '.join(lost)}")
    limit = 12 + 2 * len(rows)           # pengaman biaya: bunyi baru terbanyak per film
    made, cost, fails = 0, 0, 0
    for k, (name, c) in enumerate(new.items()):
        if made >= limit:
            log(f"   WARNING bunyi baru dibatasi {limit} per film; {len(new) - made} bunyi dilewati")
            break
        secs = PANJANG.get(c["jenis"]) or c["detik"] or SEKALI[2]
        if prog:
            prog(k / len(new), f"ElevenLabs membuat efek suara {k + 1}/{len(new)}: {name} ...")
        try:
            mp3, credit = elevenlabs.sound(c["deskripsi"], secs, loop=c["jenis"] != "sekali")
            if not len(_baca_mp3(mp3)):
                raise RuntimeError("audionya kosong")
        except Exception as e:   # noqa: BLE001
            fails += 1
            log(f"   WARNING bunyi '{name}' tidak bisa dibuat: {str(e).splitlines()[0][:200]}")
            if fails >= 2 and not made:   # kunci/kredit/jaringan bermasalah: tidak ada gunanya mencoba sisanya
                log("   WARNING pembuatan efek suara dihentikan; film dilanjutkan dengan bunyi yang ada")
                break
            continue
        _simpan_bunyi(name, mp3, {"nama": name, "jenis": c["jenis"], "deskripsi": c["deskripsi"], "detik": secs,
                                  "kredit": credit, "dibuat": time.strftime("%Y-%m-%d %H:%M")})
        made, cost = made + 1, cost + credit
    reused = len(used & set(lib))
    if used:
        log(f"   efek suara: {len(used)} bunyi dipakai ({reused} dari pustaka, {made} baru dibuat ElevenLabs"
            + (f" = {cost} kredit" if cost else "") + ")")
    return pustaka()


# ------------------------------------------------------------------ lajur efek suara (numpy)
def _baca_mp3(data: bytes):
    import numpy as np
    r = subprocess.run([FFMPEG, "-v", "error", "-i", "pipe:0", "-f", "s16le", "-ac", "2", "-ar", str(SR), "pipe:1"],
                       input=data, capture_output=True, creationflags=NO_WINDOW, timeout=120)
    return np.frombuffer(r.stdout[:len(r.stdout) // 4 * 4], dtype="<i2").reshape(-1, 2).astype(np.float32) / 32768.0


def _db(power: float) -> float:
    import math
    return 10.0 * math.log10(max(float(power), 1e-12))


def keras_narasi(wav: Path) -> float:
    """Kerasnya narasi saat bicara (dBFS, RMS bagian yang bersuara); NARASI_DB kalau tidak ada yang bisa diukur."""
    import numpy as np
    try:
        with wave.open(str(wav), "rb") as w:
            rate, ch = w.getframerate(), w.getnchannels()
            a = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
    except (OSError, wave.Error, EOFError):
        return NARASI_DB
    if ch > 1:
        a = a[:len(a) // ch * ch].reshape(-1, ch).mean(axis=1)
    step = max(int(rate * 0.05), 1)
    m = len(a) // step
    if not m:
        return NARASI_DB
    p = (a[:m * step].reshape(m, step) ** 2).mean(axis=1)
    act = p[p > 10 ** (-45 / 10)]
    return _db(act.mean()) if len(act) else NARASI_DB


def _keras_sumber(a, once: bool) -> float:
    """Kerasnya satu bunyi (dBFS). Bunyi sekali = bagian 0,25 detik terkerasnya. Bunyi berulang = bagian-bagian
    kerasnya (persentil 90 dari daya per 0,2 detik), tetapi tidak lebih dari 8 dB di bawah 0,05 detik terkerasnya:
    bunyi yang berdetak (menggali, langkah kaki, kicau) diukur pada detaknya, supaya detak itu tidak melonjak di atas
    narasi; bunyi yang rata (angin, mesin) = rata-ratanya."""
    import numpy as np
    mono = a.mean(axis=1) ** 2
    if not len(mono):
        return -90.0
    c = np.concatenate(([0.0], np.cumsum(mono, dtype=np.float64)))
    win = min(int(SR * (0.25 if once else 0.2)), len(mono))
    p = (c[win:] - c[:-win]) / win
    if once:
        return _db(float(p.max()))
    w2 = min(int(SR * 0.05), len(mono))
    top = float(((c[w2:] - c[:-w2]) / w2).max())
    return max(_db(float(np.percentile(p[::max(int(SR * 0.05), 1)], 90))), _db(top) - 8.0)


def _awal(a):
    """Buang hening di depan bunyi sekali, supaya bunyinya jatuh tepat pada waktunya."""
    import numpy as np
    loud = np.flatnonzero(np.abs(a).max(axis=1) > 10 ** (-40 / 20))
    return a[max(int(loud[0]) - int(SR * 0.005), 0):] if len(loud) else a


def _putar(a):
    """Bunyi -> putaran tanpa sambungan terdengar: ekornya dilebur ke awalnya (sama daya)."""
    import numpy as np
    x = min(int(SR * 1.0), len(a) // 4)
    if x < 64:
        return a
    t = np.linspace(0.0, np.pi / 2, x, dtype=np.float32)[:, None]
    out = a[:len(a) - x].copy()
    out[:x] = a[:x] * np.sin(t) + a[len(a) - x:] * np.cos(t)
    return out


def susun(rows: list, durs: list[float]) -> list[dict]:
    """Rencana per adegan -> potongan di garis waktu film (detik). Suasana yang sama di adegan berurutan disambung
    jadi satu potongan, supaya tidak terputus di tiap pergantian adegan."""
    cuts, t0, bed = [], 0.0, None
    for row, dur in zip(rows, durs):
        here = None
        for c in (row or {}).get("bunyi") or []:
            if c["jenis"] == "suasana":
                if bed and bed["nama"] == c["nama"] and bed["keras"] == c["keras"] and abs(bed["b"] - t0) < 0.05:
                    bed["b"] = t0 + dur
                else:
                    bed = {"jenis": "suasana", "nama": c["nama"], "keras": c["keras"], "a": t0, "b": t0 + dur}
                    cuts.append(bed)
                here = bed
            elif c["jenis"] == "terus":
                a, b = t0 + c["mulai"] * dur, t0 + c["selesai"] * dur
                cuts.append({"jenis": "terus", "nama": c["nama"], "keras": c["keras"], "a": a, "b": max(b, a + 0.6)})
            else:
                cuts.append({"jenis": "sekali", "nama": c["nama"], "keras": c["keras"], "a": t0 + c["mulai"] * dur,
                             "b": None})
        if here is None:
            bed = None
        t0 += dur
    return cuts


def lajur(rows: list, durs: list[float], lib: dict, narasi: Path, out: Path, tingkat: str, log=print) -> int:
    """Tulis lajur efek suara film (WAV 44,1 kHz stereo, sepanjang film). Mengembalikan jumlah potongan bunyi yang
    masuk (0 = tidak ada yang bisa dicampur; berkasnya tidak ditulis)."""
    import numpy as np
    total = int(round(sum(durs) * SR))
    base = keras_narasi(narasi) + TINGKAT_DB.get(tingkat, 0.0)
    src: dict[tuple, tuple] = {}

    def sumber(name: str, kind: str):
        key = (name, kind != "sekali")
        if key not in src:
            a = _baca_mp3(lib[name]["berkas"].read_bytes())
            if kind == "sekali":
                a = _awal(a)
            if len(a) < SR // 20:
                src[key] = (None, 0.0)
            else:
                level = _keras_sumber(a, kind == "sekali")
                src[key] = (_putar(a) if kind != "sekali" else a, level)
        return src[key]

    plan = []
    cuts = [c for c in susun(rows, durs) if c["nama"] in lib]
    beds = [c for c in cuts if c["jenis"] == "suasana"]
    for c in cuts:
        a, level = sumber(c["nama"], c["jenis"])
        if a is None:
            continue
        gain = 10 ** ((base + JENIS_DB[c["jenis"]] + KERAS_DB[c["keras"]] - level) / 20)
        gain = min(gain, 0.8 / max(float(np.abs(a).max()), 1e-6))     # tidak pernah sampai pecah
        fin, fout = {"suasana": (0.5, 0.5), "terus": (0.15, 0.35), "sekali": (0.004, 0.08)}[c["jenis"]]
        ta, tb = c["a"], c["b"]
        if c["jenis"] == "suasana":   # suasana berganti tepat di pergantian adegan: dilebur, tidak diputus hening
            if any(o is not c and abs(o["b"] - ta) < 0.05 for o in beds):
                ta, fin = ta - LEBUR / 2, LEBUR
            if any(o is not c and abs(o["a"] - tb) < 0.05 for o in beds):
                tb, fout = tb + LEBUR / 2, LEBUR
        s = max(int(round(ta * SR)), 0)
        e = s + len(a) if tb is None else int(round(tb * SR))
        e = min(e, total)
        if e - s < SR // 20:
            continue
        plan.append((s, e, a, c["jenis"] != "sekali", gain, max(int(fin * SR), 1), max(int(fout * SR), 1)))
    if not plan or total <= 0:
        return 0
    step = SR * 20
    with wave.open(str(out), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        for c0 in range(0, total, step):
            c1 = min(c0 + step, total)
            buf = np.zeros((c1 - c0, 2), dtype=np.float32)
            for s, e, a, loop, gain, fin, fout in plan:
                lo, hi = max(s, c0), min(e, c1)
                if hi <= lo:
                    continue
                idx = np.arange(lo - s, hi - s)
                env = np.minimum(np.minimum((idx + 1) / fin, (e - s - idx) / fout), 1.0).astype(np.float32) * gain
                buf[lo - c0:hi - c0] += a[idx % len(a) if loop else idx] * env[:, None]
            w.writeframes((np.clip(buf, -1.0, 1.0) * 32767.0).astype("<i2").tobytes())
    return len(plan)


def campur(narasi: Path, efek, out: Path) -> None:
    """Narasi (apa adanya, tidak dipelankan) + lajur efek suara dan/atau musik (satu berkas atau daftar berkas,
    semuanya 44,1 kHz stereo sepanjang film) -> satu berkas suara film."""
    tracks = [efek] if isinstance(efek, (str, Path)) else list(efek)
    ins = [x for t in tracks for x in ("-i", str(t))]
    labels = "".join(f"[{i + 1}:a]" for i in range(len(tracks)))
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-i", str(narasi), *ins, "-filter_complex",
                    f"[0:a]aresample={SR},pan=stereo|c0=c0|c1=c0[n];[n]{labels}amix=inputs={len(tracks) + 1}"
                    ":duration=first:normalize=0,"
                    "alimiter=limit=0.95:level=0:latency=1[a]", "-map", "[a]", "-c:a", "pcm_s16le", str(out)],
                   check=True, creationflags=NO_WINDOW, timeout=1800)


def kerjakan(script: dict, out_dir: Path, durs: list[float], tingkat: str, log=print, prog=None) -> Path | None:
    """Efek suara satu film dari awal sampai akhir: rancang (Claude) -> buat yang baru (ElevenLabs) -> lajur -> campur
    dengan narasi (<film>/suara.wav). Mengembalikan berkas suara gabungannya, atau None kalau film ini tanpa efek
    suara / tidak ada bunyi yang bisa dipakai (video lalu memakai narasinya saja)."""
    out_dir = Path(out_dir)
    if tingkat not in TINGKAT_DB:
        return None
    rows = rencanakan(script, out_dir, durs, log, (lambda f, m="": prog(0.5 * f, m)) if prog else None)
    lib = siapkan(rows, log, (lambda f, m="": prog(0.5 + 0.4 * f, m)) if prog else None)
    if prog:
        prog(0.9, "Mencampur efek suara dengan narasi ...")
    n = lajur(rows, durs, lib, out_dir / "suara.wav", out_dir / "efek.wav", tingkat, log)
    if not n:
        log("   WARNING tidak ada efek suara yang bisa dicampur; video memakai narasi saja")
        return None
    final = out_dir / "suara_efek.wav"
    campur(out_dir / "suara.wav", out_dir / "efek.wav", final)
    log(f"   efek suara: {n} potongan bunyi dicampur di bawah narasi (tingkat {tingkat})")
    return final


# ------------------------------------------------------------------ backsound (musik milik pengguna)
def volume_musik(v) -> int:
    """Isian penggeser volume -> bilangan bulat 0..100 (bukan angka = bawaan)."""
    try:
        v = int(round(float(v)))
    except (TypeError, ValueError, OverflowError):
        return MUSIK_VOLUME
    return min(max(v, 0), 100)


def _geser_db(volume: int) -> float:
    """Penggeser volume -> dB di sekitar takaran otomatis: 50 = 0 dB, 100 = +12 dB, 25 = -12 dB, 10 = -28 dB."""
    import math
    return 40.0 * math.log10(max(int(volume), 1) / 50.0)


def periksa_musik(path: Path) -> float:
    """Panjang berkas musik (detik, paling banyak 1800 yang dihitung); ValueError kalau bukan suara yang bisa dibaca
    FFmpeg, terlalu pendek, atau hening. Tanpa ffprobe (tidak ikut di paket aplikasi)."""
    import numpy as np
    try:
        r = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-map", "0:a:0", "-t", "1800", "-f", "s16le",
                            "-ac", "1", "-ar", "8000", "pipe:1"], capture_output=True, creationflags=NO_WINDOW,
                           timeout=600)
    except (OSError, subprocess.SubprocessError) as e:
        raise ValueError("berkasnya tidak bisa dibaca") from e
    a = np.frombuffer(r.stdout[:len(r.stdout) // 2 * 2], dtype="<i2")
    if len(a) < 8000 * 3:
        raise ValueError("bukan berkas suara yang bisa dibaca, atau lebih pendek dari 3 detik")
    if int(a.max()) < 104 and int(a.min()) > -104:
        raise ValueError("berkasnya hening (tidak ada suara di dalamnya)")
    return len(a) / 8000.0


def _baca_musik(path: Path, seconds: float):
    """Musik pengguna -> int16 stereo 44,1 kHz, paling panjang `seconds` detik (10 menit = ±100 MB di memori)."""
    import numpy as np
    r = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-map", "0:a:0", "-t", f"{max(seconds, 1.0):.3f}",
                        "-f", "s16le", "-ac", "2", "-ar", str(SR), "pipe:1"], capture_output=True,
                       creationflags=NO_WINDOW, timeout=900)
    return np.frombuffer(r.stdout[:len(r.stdout) // 4 * 4], dtype="<i2").reshape(-1, 2)


def _keras_musik(a) -> float:
    """Kerasnya musik (dBFS): rata-rata daya bagian-bagiannya yang bersuara (per 0,4 detik; bagian yang lebih dari
    10 dB di bawah rata-rata, seperti intro senyap dan jeda, tidak ikut dihitung)."""
    import numpy as np
    step = int(SR * 0.4)
    m = len(a) // step
    if not m:
        return -90.0
    p = np.empty(m, dtype=np.float64)
    for k in range(m):
        blk = a[k * step:(k + 1) * step].astype(np.float32) / 32768.0
        p[k] = float((blk * blk).mean())          # daya rata-rata kedua kanal (bukan campuran mononya)
    act = p[p > 1e-6]
    if not len(act):
        return -90.0
    act = act[act > act.mean() * 0.1]
    return _db(float(act.mean()))


def _selubung(narasi: Path, detik: float, level: float, hop: float = 0.02):
    """Kapan narator bicara -> (s, ada_bicara): s[k] per `hop` detik, 1 = musik ditekan, 0 = musik naik, landai di
    antaranya. Musik sudah turun penuh sebelum kata pertama (mulai turun ±0,55 detik sebelumnya) dan baru naik
    lagi kalau narator diam lebih lama dari jeda antarkalimat (mulai naik 0,2 detik setelah kata terakhir, penuh
    0,7 detik setelahnya): jeda napas tidak membuat musik naik-turun."""
    import numpy as np
    n = max(int(np.ceil(detik / hop)), 1)
    m = np.zeros(n, dtype=bool)
    try:
        with wave.open(str(narasi), "rb") as w:
            rate, ch = w.getframerate(), w.getnchannels()
            a = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
        if ch > 1:
            a = a[:len(a) // ch * ch].reshape(-1, ch).mean(axis=1)
        step = max(int(round(rate * hop)), 1)
        k = min(len(a) // step, n)
        if k:
            p = (a[:k * step].reshape(k, step) ** 2).mean(axis=1)
            m[:k] = p > 10 ** (max(level - 25.0, -55.0) / 10)
    except (OSError, wave.Error, EOFError):
        pass
    if not m.any():
        return np.zeros(n, dtype=np.float32), False
    c = np.concatenate(([0], np.cumsum(m)))
    i = np.arange(n)
    ahead, hold = int(round(MUSIK_MENDAHULUI / hop)), int(round(MUSIK_TAHAN / hop))
    d = (c[np.minimum(i + ahead + 1, n)] - c[np.maximum(i - hold, 0)] > 0).astype(np.float64)
    half = max(int(round(MUSIK_LANDAI / hop / 2)), 1)
    c = np.concatenate(([0.0], np.cumsum(np.pad(d, half, mode="edge"))))
    return ((c[2 * half + 1:] - c[:n]) / (2 * half + 1)).astype(np.float32), True


def lajur_musik(berkas: Path, narasi: Path, out: Path, detik: float, volume: int = MUSIK_VOLUME) -> dict:
    """Tulis lajur backsound film (WAV 44,1 kHz stereo, sepanjang film) dari berkas musik pengguna.

    Volume otomatis: kerasnya musik diukur, lalu ditaruh terhadap kerasnya narasi film ini: MUSIK_DB selama narator
    bicara, MUSIK_JEDA_DB selama ia diam; `volume` (0..100, 50 = takaran itu) menggeser keduanya. Musik mulai dari
    awal berkasnya, masuk dan keluar dengan halus, dan diulang (dilebur, tanpa hening di sambungan) kalau lebih
    pendek dari filmnya. Mengembalikan {"keras", "bicara", "jeda" (dBFS), "ulang", "narasi"}."""
    import math

    import numpy as np
    total = int(round(detik * SR))
    volume = volume_musik(volume)
    if total <= 0 or volume <= 0:
        raise ValueError("tidak ada yang perlu dipasang")
    a = _baca_musik(berkas, detik + 20.0)
    whole = len(a) < int((detik + 19.0) * SR)          # seluruh berkasnya terbaca (lebih pendek dari yang diminta)
    loud = np.flatnonzero((a.max(axis=1) > 104) | (a.min(axis=1) < -104))   # di atas -50 dBFS
    if len(a) < SR or not len(loud):
        raise RuntimeError("berkas musiknya tidak bisa dibaca atau hening")
    # hening di depan dibuang (musik langsung terdengar); di belakang juga kalau musiknya akan diulang
    a = a[max(int(loud[0]) - SR // 200, 0):(min(int(loud[-1]) + SR // 2, len(a)) if whole else len(a))]
    if len(a) < SR:
        raise RuntimeError("musiknya terlalu pendek (kurang dari 1 detik suara)")
    x, head, loop = 0, None, None
    if len(a) < total:   # lebih pendek dari film: diulang; putaran pertama mulai dari awal musik yang asli
        x = min(int(SR * MUSIK_SAMBUNG), len(a) // 4)
        t = np.linspace(0.0, np.pi / 2, x, dtype=np.float32)[:, None]
        head = a[:x].copy()
        loop = a[:len(a) - x].copy()
        loop[:x] = np.clip(np.rint(a[:x].astype(np.float32) * np.sin(t) + a[len(a) - x:].astype(np.float32)
                                   * np.cos(t)), -32768, 32767).astype("<i2")
    used = a if loop is not None else a[:total]
    src = _keras_musik(used)
    peak = max(int(used.max()), -int(used.min()), 1) / 32768.0
    level = keras_narasi(narasi)
    s, talk = _selubung(narasi, detik, level)
    shift = _geser_db(volume)
    lo, hi = (level + MUSIK_DB + shift, level + MUSIK_JEDA_DB + shift) if talk else (MUSIK_SENDIRI_DB + shift,) * 2
    g_hi = min(hi - src, 20.0 * math.log10(0.8 / peak))       # tidak pernah sampai pecah
    g_lo = min(lo - src, g_hi)
    g = (g_hi + (g_lo - g_hi) * s).astype(np.float64)
    hop = detik / len(s) if len(s) * 0.02 > detik + 0.02 else 0.02
    tk = (np.arange(len(s)) + 0.5) * hop
    fin = max(int(min(MUSIK_MASUK, detik / 4) * SR), 1)
    fout = max(int(min(MUSIK_KELUAR, detik / 3) * SR), 1)
    step = SR * 20
    with wave.open(str(out), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        for c0 in range(0, total, step):
            c1 = min(c0 + step, total)
            idx = np.arange(c0, c1)
            if loop is None:
                seg = a[c0:c1].astype(np.float32)
            else:
                seg = loop[idx % len(loop)].astype(np.float32)
                if c0 < x:
                    seg[:x - c0] = head[c0:min(x, c1)]
            env = 10.0 ** (np.interp(idx / SR, tk, g) / 20.0)
            env *= np.minimum(np.minimum((idx + 1) / fin, (total - idx) / fout), 1.0)
            w.writeframes(np.clip(seg * env[:, None].astype(np.float32), -32768.0, 32767.0).astype("<i2").tobytes())
    return {"keras": src, "bicara": src + g_lo, "jeda": src + g_hi, "ulang": loop is not None, "narasi": talk}


def backsound(out_dir: Path, detik: float, berkas, volume=MUSIK_VOLUME, efek: Path | None = None,
              log=print) -> Path | None:
    """Pasang backsound satu film: lajur musik -> dicampur dengan narasi (<film>/suara.wav) dan lajur efek suara
    (`efek`, kalau film ini berefek suara). Mengembalikan berkas suara gabungannya, atau None kalau film ini tanpa
    backsound / berkas musiknya tidak ada (video lalu memakai suara yang sudah ada)."""
    out_dir = Path(out_dir)
    final = out_dir / "suara_musik.wav"
    final.unlink(missing_ok=True)
    volume = volume_musik(volume)
    if not berkas or volume <= 0:
        return None
    berkas = Path(berkas)
    if not berkas.is_file():
        log(f"   WARNING backsound \"{berkas.name}\" tidak ada lagi di folder musik; video dibuat tanpa backsound")
        return None
    track = out_dir / "musik.wav"
    try:
        info = lajur_musik(berkas, out_dir / "suara.wav", track, detik, volume)
        campur(out_dir / "suara.wav", ([efek] if efek else []) + [track], final)
    finally:
        track.unlink(missing_ok=True)   # lajur sementara (±10 MB per menit); dibuat lagi tiap kali digabung
    how = (f"{info['bicara'] - info['jeda']:+.0f} dB selama narator bicara" if info["narasi"]
           else "film tanpa narasi: musik di depan")
    log(f"   backsound: {berkas.name}, volume {volume} ({how}{', diulang' if info['ulang'] else ''})")
    return final
