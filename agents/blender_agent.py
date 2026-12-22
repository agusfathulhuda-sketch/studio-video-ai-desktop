"""Agent 3D: menjalankan Blender (tanpa jendela) untuk membangun & merender adegan dari DATA.

Tanpa gambar AI: tokoh = file JSON di studio3d/characters/, adegan = naskah sutradara (JSON).
  - render(scene, out_dir)            -> MP4 (Blender merender frame, FFmpeg merangkai)
  - design_character("deskripsi")     -> Claude mendesain tokoh baru dari kalimat biasa, disimpan sebagai JSON
  - characters() / load_character()   -> daftar & isi tokoh
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from config import BASE_DIR, FFMPEG
from studio3d import catalog

STUDIO3D = BASE_DIR / "studio3d"
CHAR_DIR = STUDIO3D / "characters"
PROP_DIR = STUDIO3D / "props"
SCENE_DIR = STUDIO3D / "scenes"
OUT_DIR = STUDIO3D / "out"
BUILD = STUDIO3D / "build.py"
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def find_blender() -> str | None:
    """Blender portable di folder blender/ proyek, BLENDER_PATH di .env, atau yang terpasang di PATH."""
    cands = [os.getenv("BLENDER_PATH", ""), str(BASE_DIR / "blender" / "blender.exe")]
    cands += [str(p) for p in sorted((BASE_DIR / "blender").glob("*/blender.exe"))]
    for c in cands:
        if c and Path(c).exists():
            return c
    return shutil.which("blender")


# ------------------------------------------------------------------ render
def read_report(out_dir: Path) -> dict:
    """Laporan pemeriksaan adegan (laporan.json) yang ditulis build.py: figuran, tiap shot, peringatan, masalah serius."""
    try:
        return json.loads((out_dir / "laporan.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"figuran": [], "peringatan": [], "serius": [], "shot": []}


def _stop_stale(pidf: Path) -> None:
    """Blender dari proses sebelumnya yang MASIH merender folder ini (server ditutup di tengah render) dihentikan dulu,
    supaya tidak ada dua Blender yang menulis frame yang sama."""
    try:
        pid = int(pidf.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return
    try:
        if sys.platform == "win32":
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True,
                                 text=True, errors="replace", creationflags=NO_WINDOW).stdout
            if "blender" in out.lower():   # hanya kalau PID itu memang masih Blender
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, creationflags=NO_WINDOW)
                time.sleep(1.0)
    except OSError:
        pass
    pidf.unlink(missing_ok=True)


_AKTIF: dict[int, tuple[Path, subprocess.Popen]] = {}   # render yang sedang berjalan: pid -> (folder keluaran, proses)
_AKTIF_LOCK = threading.Lock()


def stop_renders(folder: Path) -> int:
    """Hentikan Blender yang sedang merender ke `folder` atau ke subfoldernya (tombol Jeda film). Render lain, misalnya
    pratinjau aset yang berjalan bersamaan, tidak disentuh. Mengembalikan jumlah proses yang dihentikan."""
    try:
        root = Path(folder).resolve()
    except OSError:
        return 0
    with _AKTIF_LOCK:
        items = list(_AKTIF.values())
    n = 0
    for out, proc in items:
        try:
            here = out.resolve()
        except OSError:
            continue
        if (here == root or root in here.parents) and proc.poll() is None:
            try:
                proc.kill()
                n += 1
            except OSError:
                pass
    return n


def render(scene: dict, out_dir: Path, preview: bool = False, progress=None, log=print,
           stills: list[int] | None = None, audit: bool = False) -> dict:
    """Render adegan jadi MP4. stills=[frame,...] = hanya gambar diam (cek cepat), tanpa MP4.

    audit=True = hanya menyusun adegan dan memeriksanya (tanpa merender); hasilnya di kunci "report".
    """
    exe = find_blender()
    if not exe:
        raise RuntimeError("Blender belum terpasang. Unduh Blender portable (zip) dan ekstrak ke folder 'blender' "
                           "di proyek ini, atau isi BLENDER_PATH di .env.")
    ensure_props(scene, log=log)  # benda yang belum ada di koleksi dirancang Claude dulu
    from agents import gerak_agent   # (di sini: gerak_agent memakai modul ini)
    gerak_agent.ensure_moves(scene, log=log)   # gerak bebas yang belum ada di pustaka gerak dirancang Claude dulu
    out_dir.mkdir(parents=True, exist_ok=True)
    frames = out_dir / "frames"
    shutil.rmtree(frames, ignore_errors=True)
    sp = out_dir / "scene.json"
    sp.write_text(json.dumps(scene, ensure_ascii=False, indent=1), encoding="utf-8")
    cmd = [exe, "-b", "--factory-startup", "--python-exit-code", "1", "-P", str(BUILD), "--", str(sp), str(out_dir)]
    if preview:
        cmd.append("--preview")
    if stills:
        cmd += ["--stills", ",".join(str(int(f)) for f in stills)]
    if audit:
        cmd.append("--audit")
        (out_dir / "laporan.json").unlink(missing_ok=True)
    t0 = time.time()
    pidf = out_dir / "blender.pid"
    _stop_stale(pidf)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                            errors="replace", creationflags=NO_WINDOW)
    tail: list[str] = []
    with _AKTIF_LOCK:
        _AKTIF[proc.pid] = (out_dir, proc)
    try:
        pidf.write_text(str(proc.pid), encoding="utf-8")
        for line in proc.stdout:
            line = line.rstrip()
            tail = (tail + [line])[-80:]
            m = re.match(r"PROGRESS (\d+) (\d+)", line)
            if m:
                if progress:
                    progress(int(m[1]), int(m[2]))
            elif log and line.startswith(("INFO", "WARNING", "Error", "Traceback")):
                log(line)
        rc = proc.wait()
    finally:
        if proc.poll() is None:   # berhenti di tengah jalan (kesalahan di pemanggil): jangan tinggalkan Blender berjalan
            proc.kill()
        with _AKTIF_LOCK:
            _AKTIF.pop(proc.pid, None)
        pidf.unlink(missing_ok=True)
    seconds = time.time() - t0
    pngs = sorted(frames.glob("f_*.png"))
    if audit:
        if rc != 0 or not (out_dir / "laporan.json").exists():
            raise RuntimeError("Blender gagal memeriksa adegan:\n" + "\n".join(tail[-30:]))
        return {"report": read_report(out_dir), "seconds": seconds}
    if rc != 0 or not pngs:
        raise RuntimeError("Blender gagal merender:\n" + "\n".join(tail[-30:]))
    if stills:
        return {"images": pngs, "frames": len(pngs), "seconds": seconds, "per_frame": seconds / len(pngs),
                "report": read_report(out_dir)}
    fps = int(scene.get("fps", 24))
    w, h = scene.get("resolusi", [1080, 1920])
    if preview:
        w, h = w // 2, h // 2
    mp4 = out_dir / f"{scene.get('id', 'adegan')}.mp4"
    # frame dirender lebih kecil (kualitas cepat/standar) lalu diperbesar ke ukuran akhir di sini
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-framerate", str(fps), "-i", str(frames / "f_%04d.png"),
                    "-vf", f"scale={w}:{h}:flags=lanczos", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18",
                    "-movflags", "+faststart", str(mp4)], check=True, creationflags=NO_WINDOW)
    return {"video": mp4, "frames": len(pngs), "seconds": seconds, "per_frame": seconds / len(pngs),
            "report": read_report(out_dir)}


# ------------------------------------------------------------------ tokoh
def characters() -> list[dict]:
    out = []
    for p in sorted(CHAR_DIR.glob("*.json")):
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out


def load_character(cid: str) -> dict:
    return json.loads((CHAR_DIR / f"{cid}.json").read_text(encoding="utf-8"))


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return s[:30] or "tokoh"


def save_character(spec: dict) -> Path:
    spec["id"] = _slug(spec.get("id") or spec.get("nama") or "tokoh")
    CHAR_DIR.mkdir(parents=True, exist_ok=True)
    path = CHAR_DIR / f"{spec['id']}.json"
    path.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


HEX = {"type": "string", "description": "warna hex #rrggbb"}


def _enum(options: dict) -> dict:
    return {"type": "string", "enum": list(options)}


CHARACTER_SCHEMA = {
    "type": "object",
    "properties": {
        "id": {"type": "string", "description": "id pendek huruf kecil/angka/garis bawah, mis. nenek_jamu"},
        "nama": {"type": "string"},
        "deskripsi": {"type": "string", "description": "1 kalimat bahasa Indonesia"},
        "usia": _enum(catalog.USIA),
        "badan": _enum(catalog.BADAN),
        "tinggi": {"type": "number", "description": "pengali tinggi 0.85-1.15 (1 = normal untuk usianya)"},
        "kulit": HEX,
        "rambut": {"type": "object", "properties": {"model": _enum([k for k in catalog.RAMBUT if k not in ("bob", "kepang")]),
                                                    "warna": HEX},
                   "required": ["model", "warna"], "additionalProperties": False},
        "penutup_kepala": {"type": "object", "properties": {"model": _enum(catalog.PENUTUP_KEPALA), "warna": HEX},
                           "required": ["model", "warna"], "additionalProperties": False},
        "baju": {"type": "object", "properties": {"warna": HEX, "lengan": _enum(catalog.LENGAN),
                                                  "motif": _enum(catalog.MOTIF), "kancing": {"type": "boolean"}},
                 "required": ["warna", "lengan", "motif", "kancing"], "additionalProperties": False},
        "aksesori": {"type": "array", "items": _enum(catalog.AKSESORI)},
        "bawahan": {"type": "object", "properties": {"model": _enum(catalog.BAWAHAN), "warna": HEX},
                    "required": ["model", "warna"], "additionalProperties": False},
        "sepatu": HEX,
        "wajah": {"type": "object",
                  "properties": {k: {"type": "boolean"} for k in ("kumis", "jenggot", "kacamata", "pipi_merah")},
                  "required": ["kumis", "jenggot", "kacamata", "pipi_merah"], "additionalProperties": False},
    },
    "required": ["id", "nama", "deskripsi", "usia", "badan", "tinggi", "kulit", "rambut", "penutup_kepala", "baju",
                 "aksesori", "bawahan", "sepatu", "wajah"],
    "additionalProperties": False,
}


def _options_text() -> str:
    def block(title, d):
        return f"{title}:\n" + "\n".join(f"  - {k}: {v}" for k, v in d.items())
    rambut = {k: v for k, v in catalog.RAMBUT.items() if k not in ("bob", "kepang")}   # dua ini hanya gaya realistis
    return "\n".join([block("usia", catalog.USIA), block("badan", catalog.BADAN), block("rambut.model", rambut),
                      block("penutup_kepala.model", catalog.PENUTUP_KEPALA), block("baju.lengan", catalog.LENGAN),
                      block("baju.motif", catalog.MOTIF), block("aksesori (0-2 buah)", catalog.AKSESORI),
                      block("bawahan.model", catalog.BAWAHAN)])


DESIGN_SYSTEM = """You design characters for a 3D cartoon film: friendly stylized cartoon people (about 3 heads
tall, oval head with dot eyes, neck, shoulders, long arms and legs, flat toon colors with dark outlines) who act in
REALISTIC sets among realistic objects.
Turn the user's description (usually Indonesian) into the JSON parameters. Only the listed options exist,
so pick the closest one for anything not available. Choose pleasant, readable colors that contrast with each other
and with the skin (avoid pure black/white clothing unless asked). Skin tones should be natural.
Write `nama` and `deskripsi` in Indonesian. Options:
""" + _options_text()


def design_character(description: str, cid: str | None = None) -> dict:
    """Minta Claude mengubah kalimat biasa menjadi desain tokoh, lalu simpan ke studio3d/characters/."""
    from agents import script_agent
    spec = script_agent.ask(f"Character request: {description}", CHARACTER_SCHEMA, DESIGN_SYSTEM)
    if cid:
        spec["id"] = cid
    spec["tinggi"] = max(0.8, min(1.2, float(spec.get("tinggi") or 1.0)))
    for key in ("kulit", "sepatu"):
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(spec.get(key, ""))):
            spec[key] = "#d9a27a" if key == "kulit" else "#3a3a3a"
    save_character(spec)
    return spec


def showcase_scene(cid: str) -> dict:
    """Adegan pameran 4 detik: tokoh menyapa, kamera mengitari pelan."""
    return {
        "id": f"pamer_{cid}", "fps": 24, "durasi": 4.0, "resolusi": [1080, 1920], "benih": 3,
        "lokasi": {"tanah": "rumput", "waktu": "pagi", "kabut": 0.5},
        "properti": [
            {"jenis": "bukit", "di": [[-40, 140], [70, 160]]},
            {"jenis": "pohon", "di": [[-4.5, 7], [5.5, 10], [-9, 18]]},
            {"jenis": "semak", "jumlah": 10, "area": [-7, 7, 1.5, 12]},
            {"jenis": "rumah", "di": [3.5, 16], "putar": -15},
        ],
        "tokoh": [{"id": cid, "karakter": cid, "posisi": [0, 0], "hadap": "kamera",
                   "aksi": [{"jenis": "lambai", "mulai": 0.4, "selesai": 2.0},
                            {"jenis": "bicara", "mulai": 2.0, "selesai": 3.6},
                            {"jenis": "angguk", "mulai": 3.0, "selesai": 3.6}]}],
        "kamera": [{"mulai": 0, "selesai": 4, "jenis": "putar", "target": cid, "jarak": 3.0, "sudut": -35,
                    "sudut_akhir": 25, "tinggi": 1.0, "lensa": 40, "blur": 0.6}],
    }


# ------------------------------------------------------------------ benda (properti) tanpa batas
# Benda bawaan ada di catalog.PROPERTI. Benda lain dirancang Claude dari bentuk dasar, disimpan di
# studio3d/props/<id>.json, lalu bisa dipakai ulang di adegan mana pun (jenis = id-nya).
SHAPES = ["kotak", "bola", "silinder", "kerucut", "prisma", "cincin", "ekstrusi", "putar", "lambung"]
# bagian bergerak (digerakkan otomatis oleh studio3d/build.py: animate_joints)
JOINTS = ["roda", "kaki", "betis", "kepala", "ekor", "telinga", "ayun", "putar", "naik_turun", "engkol", "batang"]
ROWS = {"type": "array", "items": {"type": "array", "items": {"type": "number"}}}
VEC3 = {"type": "array", "items": {"type": "number"}}
NUM = {"type": "number"}
PROP_SCHEMA = {
    "type": "object",
    "properties": {
        "id": {"type": "string", "description": "id pendek huruf kecil/garis bawah, mis. kapal_layar"},
        "nama": {"type": "string"},
        "deskripsi": {"type": "string", "description": "1 kalimat bahasa Indonesia"},
        "alas": {"type": "boolean", "description": "true hanya untuk alas datar yang diinjak/ditumpangi: rel, jalan, "
                                                   "jembatan, lantai, karpet, ladang"},
        "bagian": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "bentuk": {"type": "string", "enum": SHAPES},
                "pos": VEC3, "ukuran": VEC3, "rotasi": VEC3,
                "puncak": {"type": "number"},
                "profil": ROWS, "penampang": ROWS,
                "penampang_bentuk": {"type": "string", "enum": ["bulat", "kotak", "u"]},
                "warna": HEX,
                "bahan": {"type": "string", "enum": list(catalog.BAHAN)},
                "sendi": {"type": "string", "description": "id sendi pemilik bagian ini; kosong = badan yang diam"},
            },
            "required": ["bentuk", "pos", "ukuran", "rotasi", "puncak", "profil", "penampang", "penampang_bentuk",
                         "warna", "bahan", "sendi"], "additionalProperties": False}},
        "sendi": {"type": "array", "description": "bagian yang bergerak sendiri; [] untuk benda kaku", "items": {
            "type": "object",
            "properties": {
                "id": {"type": "string"}, "jenis": {"type": "string", "enum": JOINTS},
                "poros": VEC3, "sumbu": {"type": "string", "enum": ["x", "y", "z"]},
                "radius": NUM, "fase": NUM, "derajat": NUM, "hz": NUM,
                "induk": {"type": "string"}, "ikut": {"type": "string"}, "ujung": VEC3,
            },
            "required": ["id", "jenis", "poros", "sumbu", "radius", "fase", "derajat", "hz", "induk", "ikut", "ujung"],
            "additionalProperties": False}},
    },
    "required": ["id", "nama", "deskripsi", "alas", "bagian", "sendi"],
    "additionalProperties": False,
}

PROP_SYSTEM = """You are a 3D prop modeler for a 3D film with REALISTIC sets and objects (physically based
materials, soft sunlight and shadows); only the people are stylized cartoon characters. Build the requested object from 14 to 90 parts so
that its silhouette, proportions AND construction details are believable, like a carefully made film prop: besides the
main body, model the parts that make the real thing recognizable (frames, planks, panels, doors and window frames,
railings, wheels with hubs and spokes, axles, handles, hinges, ropes, chimneys, trims, legs, rivet bands). Model only
the object itself (no ground patch, no base plate, no scenery).

Coordinates: meters, Z is up, the ground is z = 0 (the object must rest on the ground unless it flies/floats),
the object's FRONT faces -Y, X is left/right. Keep it centered on x = 0, y = 0. Use realistic real-world size
(the characters are about 1.45 m tall, so a door is about 1.8 m and a table 0.7 m).
`alas`: true ONLY for flat ground-like things that people and vehicles stand ON or ride over (railway track, road,
path, bridge deck, floor, carpet, field, stage floor); false for everything else, including water, pits and fire.

Each part:
- bentuk: kotak (box) | bola (ellipsoid) | silinder (cylinder, axis along Z) | kerucut (cone/frustum, axis Z, base at
  the bottom; `puncak` = top radius as a fraction of the base, 0 = pointed, 0.5 = frustum) | prisma (triangular roof
  prism: flat base, ridge along X at the top) | cincin (flat ring/torus lying in the XY plane; ukuran z = tube thickness)
- FREE-FORM shapes for anything curved or irregular. Use them for the main body whenever a box would look wrong:
  * lambung (loft): a body running along X, defined by `penampang` = cross-sections [[x, width, height, z_bottom], ...]
    (4 to 9 rows, x increasing, meters relative to pos). `penampang_bentuk`: "u" = open-top hull with thick walls
    (boats, canoes, carts, tubs: narrow and raised at bow/stern, wide in the middle), "bulat" = elliptical (aircraft
    fuselage, animal body, fish, rocket, tree trunk lying down), "kotak" = rounded box (car body, train car, bus).
    Width/height near 0 at an end makes a pointed tip. Rotate with `rotasi` to run along another axis.
  * putar (lathe): `profil` = [[radius, z], ...] from bottom to top, revolved around Z (domes, stupas, jars, bells,
    towers, bottles, mushrooms, rounded tree crowns, wheels when rotated). Radius 0 closes a tip.
  * ekstrusi: `profil` = a closed 2D outline [[x, z], ...] (6 to 24 points, no self-crossing) in the XZ plane, given
    thickness ukuran[1] along Y (sails, wings, fins, gears, animal legs, arches, signs, stairs seen from the side).
  For these three, pos is the local origin and `ukuran` is a scale multiplier (normally [1, 1, 1]; for ekstrusi
  ukuran[1] is the thickness in meters). For all other shapes `profil` and `penampang` are [].
- pos [x, y, z]: the CENTER of the part.
- ukuran [x, y, z]: full size along each axis BEFORE rotation (never 0; thin plates use about 0.05).
- rotasi [x, y, z]: degrees, applied around the part's center in X, then Y, then Z order. A cylinder lying along X
  uses rotasi [0, 90, 0]; along Y uses [90, 0, 0].
- puncak: only meaningful for kerucut, otherwise 0.
- warna: #rrggbb, the REAL color of that material (weathered wood browns, iron greys, painted surfaces slightly
  muted; no toy-bright colors unless the real object is brightly painted). Put details (windows, doors, wheels,
  stripes, frames) as separate thin parts that stick out about 0.03 m so they are visible.
- bahan: the surface material of the part; it decides gloss, texture and fine relief, so choose it per part:
""" + "\n".join(f"    {k}: {v}" for k, v in catalog.BAHAN.items()) + """

- sendi: "" for the fixed body, or the id of the joint (below) that this part belongs to.

MOVING PARTS (`sendi`): the film engine animates them automatically, so a vehicle must not slide on frozen wheels
and an animal must not glide like a statue. List every part group that moves in real life as a joint and tag ALL its
parts with that joint id. A rigid object has `sendi`: [] and "" on every part. Each joint has `id`, `jenis`, `poros`
[x, y, z] = the pivot (axle center / hinge / hip, in the same coordinates as `pos`) and `sumbu` = the axis it turns
around ("x", "y" or "z"). Unused numbers are 0, unused strings "", unused `ujung` [].
- roda: a wheel that rolls exactly as far as the object travels. `poros` = wheel center, `sumbu` = its axle,
  `radius` = wheel radius (m). One joint per wheel; rim, spokes, hub and tire are parts of that joint (give wheels
  visible spokes or markings, otherwise the rotation cannot be seen).
- kaki: a leg that steps when the object travels. Model every leg as its own parts from hip/shoulder down to the
  ground (hoof, paw or foot included), not fused into the body. `poros` = hip/shoulder at the top of the leg, `sumbu`
  = the creature's left-right axis, `derajat` = swing 15-25, `fase` = step order 0..1 (four legs: hind-left 0,
  front-left 0.75, hind-right 0.5, front-right 0.25; two legs: 0 and 0.5).
- betis: optional lower leg that folds while its leg swings forward: `induk` = id of its kaki joint, `poros` = knee.
- kepala: head with everything on it (horns, eyes, muzzle, beak). Nods with the steps and looks around when
  standing. `poros` = where the neck meets the head, `sumbu` = the left-right axis, `derajat` about 4.
- telinga: an ear that flicks now and then; `poros` = ear root, `induk` = the head joint id, `derajat` about 24.
- ekor: a tail that swishes; `poros` = tail root, `sumbu` = the creature's front-back axis, `derajat` about 12.
- ayun: swings back and forth all the time (flag, hanging lantern, pendulum, flapping wing, swing door):
  `derajat` = amplitude, `hz` = swings per second, `fase` 0..1 to offset joints from each other.
- putar: spins all the time (propeller, windmill sails, fan, water wheel): `hz` = turns per second.
- naik_turun: slides back and forth along `sumbu` (piston, bobbing float): `radius` = travel in m, `hz`.
- engkol: a coupling rod between the crank pins of two equal wheels; `ikut` = id of one of those roda joints,
  `poros` = that wheel's crank pin point. batang: a piston/connecting rod; `ikut` = roda joint id, `poros` = its end
  on that wheel's crank pin, `ujung` = [x, y, z] of its other end, which slides horizontally.
`induk` = id of a joint this joint is mounted on (ears on the head, lower leg on the leg), else "".

Parts should overlap slightly instead of floating apart. Every part must have a purpose; no random decoration.
Write `nama` and `deskripsi` in Indonesian."""


REVIEW_ROUNDS = 2  # berapa kali Claude melihat hasil render lalu memperbaiki rancangannya


def props() -> list[dict]:
    out = []
    for f in sorted(PROP_DIR.glob("*.json")):
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out


def prop_known(kind: str) -> bool:
    """Benda bawaan, gambar milik pengguna (foto_1, foto_2, ...) atau aset Blender milik pengguna (blend_1, ...):
    keduanya tidak pernah dirancang Claude; atau benda koleksi."""
    return (kind in catalog.PROPERTI or bool(re.fullmatch(r"(?:foto|blend)_\d+", kind or ""))
            or (PROP_DIR / f"{kind}.json").exists())


def prop_current(kind: str) -> bool:
    """Benda ini sudah rinci (bawaan mesin, gambar pengguna, atau rancangan generasi 2 berupa kode pemahat)?
    Rancangan generasi 1 (susunan bentuk dasar) dianggap usang: film baru merancangnya ulang."""
    if kind in catalog.PROPERTI or re.fullmatch(r"(?:foto|blend)_\d+", kind or ""):
        return True
    try:
        return bool(json.loads((PROP_DIR / f"{kind}.json").read_text(encoding="utf-8")).get("kode"))
    except (OSError, ValueError):
        return False


def prop_locked(kind: str) -> bool:
    """Benda ini aset buatan halaman Aset (berkasnya bercatatan `studio`)? Aset itu hanya diubah di halaman Aset:
    film (termasuk Tata ulang) tidak pernah merancangnya ulang."""
    try:
        m = json.loads((PROP_DIR / f"{kind}.json").read_text(encoding="utf-8")).get("studio")
    except (OSError, ValueError):
        return False
    return isinstance(m, dict) and m.get("asal") == "aset"


def prop_size(spec: dict) -> tuple[float, float]:
    """(lebar terbesar, tinggi) kira-kira, untuk mengatur kamera pameran."""
    if spec.get("kode"):   # generasi 2: ukuran dinyatakan perancangnya (dan dikoreksi dari hasil ukur mesin)
        try:
            return max(0.02, float(spec.get("lebar") or 0.5)), max(0.02, float(spec.get("tinggi") or 0.5))
        except (TypeError, ValueError):
            return 0.5, 0.5
    w = h = 0.5
    for b in spec.get("bagian", []):
        try:
            px, py, pz = b["pos"]
            sx, sy, sz = b["ukuran"]
            if b.get("bentuk") == "lambung":
                rows = b.get("penampang") or [[0, 1, 1, 0]]
                r = max(max(abs(q[0]) for q in rows), max(q[1] for q in rows) / 2) * max(sx, sy)
                top = max(q[3] + q[2] for q in rows) * sz
            elif b.get("bentuk") in ("ekstrusi", "putar"):
                rows = b.get("profil") or [[0.5, 0.5]]
                r = max(abs(q[0]) for q in rows) * max(sx, sy if b["bentuk"] == "putar" else sx)
                top = max(q[1] for q in rows) * sz
            elif any(abs(float(a)) > 1 for a in (b.get("rotasi") or [0, 0, 0])[:2]):
                r = top = max(sx, sy, sz) / 2      # bagian dimiringkan: ambil ukuran terbesarnya
            else:
                r, top = max(sx, sy) / 2, sz / 2   # bagian tegak: tinggi = setengah ukuran z (bukan panjangnya)
        except (KeyError, ValueError, TypeError, IndexError):
            continue
        w = max(w, abs(px) + r, abs(py) + r)
        h = max(h, pz + top)
    return 2 * w, h


def prop_scene(pid: str, spec: dict, frames: int = 96) -> dict:
    """Adegan pameran benda: kamera mengitari benda."""
    width, height = prop_size(spec)
    wide = width > 1.2 * height     # benda melebar (kapal, kereta, jembatan): gambar mendatar supaya terlihat besar
    small = max(width, height) < 1.3   # benda kecil (buah, botol, alat): difoto dari dekat supaya rinciannya terlihat
    if small:   # dari dekat: benda memenuhi gambar supaya rinciannya bisa dinilai
        dist = max(width * (0.95 if wide else 1.5), height * (1.5 if wide else 1.1), 0.2)
    else:
        dist = max(width * (1.15 if wide else 1.9), height * (1.9 if wide else 1.25), 2.5)
    item = {"jenis": pid, "id": pid, "di": [[0, 0]], "putar": 0}
    mover = next((j for j in spec.get("sendi") or [] if j.get("jenis") in ("roda", "kaki") and j.get("sumbu") != "z"), None)
    if mover:   # beroda/berkaki: digerakkan pelan searah jalannya, jadi roda terlihat berputar & kaki melangkah
        d = min(1.2, max(0.5, width * 0.2))
        ax = 1 if mover.get("sumbu") == "x" else 0
        item["di"] = [[-d if ax == 0 else 0, -d if ax == 1 else 0]]
        item["aksi"] = [{"jenis": "gerak", "ke": [d if ax == 0 else 0, d if ax == 1 else 0, 0], "mulai": 0.0,
                         "selesai": frames / 24, "halus": False}]
    return {
        "id": f"benda_{pid}", "fps": 24, "durasi": frames / 24, "resolusi": [1920, 1080] if wide else [1080, 1920],
        "benih": 5,
        "lokasi": {"tanah": "batu" if small else "rumput", "waktu": "pagi", "kabut": 0.35, "hiasan": not small},
        # benda diberi id & dijadikan TARGET kamera: tanpa target, kamera membidik benda pertama di daftar (bukit),
        # sehingga gambar pemeriksaan tidak memuat bendanya sama sekali
        "properti": [item, {"jenis": "bukit", "di": [[-60, 170], [90, 190]]}],
        "tokoh": [],
        "kamera": [{"mulai": 0, "selesai": frames / 24, "jenis": "putar", "target": [pid], "jarak": dist, "sudut": -40,
                    "sudut_akhir": 40, "tinggi": max(height * 0.95, dist * 0.42) if small else max(1.4, height * 0.75),
                    "lihat_tinggi": height * 0.42,
                    "lensa": 35, "blur": 0, "goyang": 0}],
    }


def _clean_prop(spec: dict, pid: str | None) -> dict:
    spec["id"] = _slug(pid or spec.get("id") or spec.get("nama") or "benda")
    parts = []
    for b in (spec.get("bagian") or [])[:90]:
        try:
            b["pos"] = [float(v) for v in b["pos"]][:3]
            b["ukuran"] = [max(0.01, abs(float(v))) for v in b["ukuran"]][:3]
            b["rotasi"] = [float(v) for v in (b.get("rotasi") or [0, 0, 0])][:3]
        except (KeyError, TypeError, ValueError):
            continue
        b["profil"] = [[float(v) for v in row[:2]] for row in (b.get("profil") or []) if len(row) >= 2]
        b["penampang"] = [[float(v) for v in row[:4]] for row in (b.get("penampang") or []) if len(row) >= 4]
        if len(b["pos"]) == 3 and len(b["ukuran"]) == 3 and len(b["rotasi"]) == 3 and b.get("bentuk") in SHAPES:
            parts.append(b)
    if not parts:
        raise RuntimeError("Claude tidak menghasilkan bentuk yang bisa dipakai. Coba lagi.")
    spec["bagian"] = parts
    spec["alas"] = bool(spec.get("alas"))
    joints = []
    for j in spec.get("sendi") or []:
        try:
            j = dict(j, id=str(j.get("id") or "").strip(), poros=[float(v) for v in j["poros"]][:3])
            for key in ("radius", "fase", "derajat", "hz"):
                j[key] = float(j.get(key) or 0)
            tip = [float(v) for v in (j.get("ujung") or [])][:3]
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        j["ujung"] = tip if len(tip) == 3 else []
        j["sumbu"] = j.get("sumbu") if j.get("sumbu") in ("x", "y", "z") else "y"
        j["induk"], j["ikut"] = str(j.get("induk") or ""), str(j.get("ikut") or "")
        if j["id"] and j.get("jenis") in JOINTS and len(j["poros"]) == 3 and all(x["id"] != j["id"] for x in joints):
            joints.append(j)
    known = {j["id"] for j in joints}
    for j in joints:
        j["induk"] = j["induk"] if j["induk"] in known and j["induk"] != j["id"] else ""
        j["ikut"] = j["ikut"] if j["ikut"] in known and j["ikut"] != j["id"] else ""
    for b in parts:
        b["sendi"] = b.get("sendi") if b.get("sendi") in known else ""
    spec["sendi"] = joints
    return spec


def save_prop(spec: dict) -> Path:
    PROP_DIR.mkdir(parents=True, exist_ok=True)
    path = PROP_DIR / f"{spec['id']}.json"
    if spec.get("kode") and path.exists():   # rancangan generasi 1 dicadangkan sekali sebelum diganti generasi 2
        try:
            if not json.loads(path.read_text(encoding="utf-8")).get("kode"):
                (PROP_DIR / "lama").mkdir(exist_ok=True)
                shutil.copy2(path, PROP_DIR / "lama" / path.name)
        except (OSError, ValueError):
            pass
    path.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return path


HANDHELD = (" This is a HANDHELD item carried in a character's fist: model it standing upright along +Z with the "
            "grip at the origin (the hand holds it at z = 0 to 0.12), its working end/head at the top, its front toward "
            "-Y. Real size (a character is 1.45 m tall), no stand, nothing below z = -0.15.")


PROP2_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["id", "nama", "deskripsi", "lebar", "tinggi", "kode"],
    "properties": {"id": {"type": "string"}, "nama": {"type": "string"}, "deskripsi": {"type": "string"},
                   "lebar": NUM, "tinggi": NUM, "kode": {"type": "string"}},
}
BAHAN2 = ("cat, kayu, papan, bambu, jerami, logam, besi, emas, batu, bata, tembok, genteng, kain, tali, kulit, kertas, "
          "karet, plastik, kaca (dark window glass), kaca_bening (see-through glass or clear plastic: what is inside "
          "stays visible), air, cairan (milk, honey, syrup, paint: glossy opaque liquid), daun, tanah, salju, "
          "kulit_buah (waxy skin of fruit and vegetables), daging_buah (cut fruit, cake, dough), bulu (short animal "
          "fur), keramik (glazed pottery, porcelain), tembikar (unglazed clay), lilin (soap, wax, chocolate), busa "
          "(foam, cream, cotton)")
PROP2_SYSTEM = """You are a 3D modeler for a film whose sets and objects must look REALISTIC and DETAILED (the people
in it are cartoon characters, the things are not). You build ONE object by writing a short Python program that calls
the sculpting toolkit `K`. A viewer must recognise the object within a second AND see its real details: true
proportions, organic curves, colour gradients, surface markings, small parts. A pile of boxes and balls is rejected.

WORLD: meters, Z up. (0, 0, 0) is the middle of the object's base ON THE GROUND: nothing below z = 0. The front faces
-Y. Animals and vehicles: length along X, head/front at +X. Real size (people in the film are 1.45 m tall).
NO REAL BRANDS: never reproduce a real company's logo, name, mascot or signature colour scheme (screens, packaging,
signs, vehicles): a search page, a shop sign or a can gets a made-up generic mark of your own.

THE PROGRAM (`kode`): plain Python statements. Available names: `K`, `math`, pi sin cos tan asin acos atan atan2 sqrt
radians degrees floor ceil exp log hypot, `acak` (seeded random: acak.uniform(a, b), acak.random(), acak.choice(list))
and abs min max round len range enumerate zip sum sorted reversed list tuple dict set float int bool str any all
isinstance. Nothing else exists: any other built-in name (type, getattr, open, ...) makes the program fail.
`def`, `for`, `if` and comprehensions are allowed. NOT allowed: import, while, try, class, with, names or attributes
that start with "_", any file or system access, bpy or bmesh. Comments are welcome.

SHAPES (sizes in meters; each call returns a shape):
  K.bola(r=0.5, rx=None, ry=None, rz=None, segi=32)   sphere / ellipsoid centred at the origin
  K.kotak(x, y, z, bulat=0.0)                          box centred at the origin; bulat = edge rounding radius
  K.silinder(r, t, r_atas=None, segi=28)               upright cylinder or cone frustum: base at z = 0, top at z = t
  K.kerucut(r, t)                                      cone, base at z = 0
  K.putar(profil, segi=36)                             lathe: outline [(r, z), ...] spun around Z (bottles, bowls,
                                                       vases, pots, cups, bells, wheels, round fruit)
  K.lambung(penampang, bentuk="bulat")                 body along X from cross-sections [(x, width, height,
                                                       z_bottom), ...]; bentuk bulat|kotak|u (hulls, fuselages, loaves)
  K.tabung(titik, jari, segi=12)                       smooth curved tube through 3D points [(x, y, z), ...]; jari = one
                                                       radius or a list, one per point (tapering): stems, legs, tails,
                                                       roots, horns, handles, ropes, pipes, fingers
  K.daun(panjang, lebar, lengkung=0.15, lipat=0.2, ujung=0.5, segmen=12)
                                                       leaf / petal / blade / feather / ear: base at the origin, tip
                                                       toward +Y, upper face +Z. lengkung = how far the tip droops
                                                       (negative curls up), lipat = V fold, ujung 0 round .. 1 pointed
  K.lempeng(garis, tebal)                              flat plate from a front outline [(x, z), ...], thickness along Y
  K.cincin(r, tebal)                                   horizontal ring (torus) centred at the origin
  K.gabung(a, b, ...)                                  several shapes become one shape (skins stay separate)
  K.lebur(a, b, ..., rapat=None, halus=5)              several OVERLAPPING shapes melt into ONE smooth skin: an animal
                                                       body with neck, head and upper legs; knobby roots and rhizomes;
                                                       dough; rocks. Paint it AFTER melting.
SHAPE METHODS (each returns the shape, so they chain). Deform first, in the shape's own frame, then place:
  .runcing(akhir=0.5, awal=1.0, sumbu="z")  taper        .tekuk(derajat, sumbu="z", arah="x")  bend like a banana
  .puntir(derajat, sumbu="z")  twist                     .gembung(kuat, pusat=0.5, lebar=0.4, sumbu="z")  bulge (or
                                                          pinch with kuat < 0) around a position 0..1 along the axis
  .derau(kuat, skala=4, benih=0)   natural unevenness: kuat in meters, skala = bumps per meter
  .halus(tingkat=1)                subdivide and round (1 or 2): turns coarse shapes organic
  .ratakan(z=0)                    flatten everything below z (things that sit on the ground)
  .tajam()                         faceted look (crystals, cut stone)
  .geser(x, y, z)    .putar(x, y, z)  degrees about the origin: x, then y, then z    .skala(x, y=None, z=None)
  .salin()    .cermin("x")  mirrored copy    .ukuran() -> (dx, dy, dz)    .batas() -> ((x0, y0, z0), (x1, y1, z1))
COLOUR is painted per point of a shape. Paint BEFORE placing (gradients follow the shape's own axes):
  .cat("#rrggbb")                                              one flat colour
  .gradasi(c_start, c_end, sumbu="z", dari=0, sampai=1)       smooth change along an axis (ripening fruit, dusty base)
  .noda(colour, kuat=0.5, skala=6, benih=0, tajam=1)          irregular patches (animal markings, rust, moss, bruises,
                                                               ripeness); skala = patches per meter; tajam > 3 = crisp
  .sisi(colour, arah=(x, y, z), kuat=0.6, tajam=1.5)          a blush on the side facing `arah` (red cheek of a fruit,
                                                               dark back and pale belly of an animal)
  .gradasi([c1, c2, c3, ...], sumbu="z")                       several stops along the axis; [(0.0, c1), (0.7, c2), ...]
                                                               places them (ripe fruit, a leaf dark at the base)
  .melingkar(c_centre, c_rim, sumbu="z", dari=0, sampai=1)    centre-to-rim change across `sumbu` (a cut fruit's
                                                               flesh, a tree ring, a flower's eye); a list of colours
                                                               in place of c_centre = several rings
  .lekuk(colour, kuat=0.5)   colour in creases, pits, wrinkles    .tonjol(colour, kuat=0.4)   colour on ridges, edges
  K.campur(a, b, t=0.5)  a colour between two colours      K.atur_warna(c, terang=1.0, jenuh=1.0)  lighter/darker,
                                                           more/less saturated (both return "#rrggbb")
REGISTER every shape that should appear (nothing shows until registered):
  K.bagian(shape, colour, bahan="cat", sendi=None, kilap=None, bintik=None, skala_bintik=40)
    colour = base colour of the points you did not paint. bahan = the surface: __BAHAN__.
    kilap 0..1 overrides the gloss. bintik = colour of fine speckles sprinkled over the surface (pores, freckles,
    grains); skala_bintik = speckles per meter: 300-900 for objects smaller than 0.5 m, 40-150 for big ones.
MOVING PARTS. Everything that moves in real life MUST move in the film. Declare a joint, then register the moving
shapes with sendi=<its id>:
  K.sendi(id, jenis, poros=(x, y, z), sumbu="y", induk=None, derajat=None, hz=None, fase=None, radius=None)
  jenis: "kaki" (a leg: swings around `sumbu` at `poros` = the hip and steps by itself when the object travels; fase
  0..1 = stepping order; radius = leg length) | "betis" (lower leg, induk = its kaki) | "kepala" (head and neck nod and
  look around) | "ekor" (tail swishes) | "telinga" (ear flicks) | "roda" (wheel rolls with the distance travelled;
  poros = axle centre, radius = wheel radius) | "putar" (spins forever: fan, propeller, mill; hz = turns per second)
  | "ayun" (swings forever: pendulum, hanging sign, swing; derajat, hz) | "naik_turun" (moves up and down along
  sumbu: piston, float; radius = travel in meters) | "goyang" (sways in the wind and is never still: leaves, stalks,
  branches, cloth, hair, feathers, ropes; poros = where it is attached, derajat 4-10) | "riak" (the surface of a
  liquid gently rising and tilting: milk, water, honey, soup; poros = centre of that surface).
  Animals: body, neck and upper legs melted with K.lebur; every leg is its own "kaki" (lower leg "betis"), the head
  "kepala", the tail "ekor", the ears "telinga". Vehicles: every wheel "roda". Plants: leaves and branches in 2-4
  "goyang" groups with different fase and hz. A container with a liquid: the liquid surface is "riak". Fire, smoke
  and steam are effects of the film, not objects: never model them.
QUALITY RULES
- Start from the real silhouette (K.putar, K.lebur, K.tabung, K.daun), round what is round with .halus().
- Colour like the real thing: 2-3 hues on every main part (gradasi plus noda or sisi), darker creases, lighter
  highlights. An object in one flat colour looks like a plastic toy.
- Add the small parts that make it recognisable: stem and leaf of a fruit, label and cap of a bottle, handle, rim,
  stitching, veins, spikes, seeds, eyes, nostrils, hooves, knots, cut faces showing the inside.
- Repeat with `for` loops and vary sizes, angles and tints with `acak`: the leaves of a plant, the pieces on a tray,
  the planks of a crate. Real things are never perfectly regular.
- Keep it light: 10-150 registered parts and at most 120,000 points in total (the engine reports the count).
  Use .halus(2) only on one or two main shapes, .halus(1) or nothing on small repeated pieces, and K.lebur with
  the default rapat.
- The object stands on z = 0: use .ratakan(0) or shape.geser(z=-shape.batas()[0][2]).
- `lebar` and `tinggi` = the real overall width (largest horizontal size) and height in meters of what you built.
- `id`: short lowercase with underscores. `nama` and `deskripsi` in Indonesian.

EXAMPLE (a ripe mango lying on the ground, 0.14 m long):
badan = K.bola(rx=0.044, ry=0.037, rz=0.065, segi=48)          # the long axis is Z while it is being shaped
badan.gembung(0.2, pusat=0.66, lebar=0.33)                     # broad shoulder near the stem
badan.runcing(akhir=1.0, awal=0.72)                            # slimmer far end
badan.tekuk(16, sumbu="z", arah="x")                           # the body curves a little
badan.derau(0.0012, skala=28, benih=3)
badan.gradasi("#f0b41c", "#6c962a", sumbu="z", dari=0.42, sampai=0.98)   # yellow-orange far end, green near the stem
badan.sisi("#d6402a", arah=(1.0, -0.35, 0.25), kuat=0.6, tajam=1.2)       # red blush where the sun hit it
badan.noda("#e9891a", kuat=0.28, skala=22, benih=5)
badan.noda("#3e2a14", kuat=0.2, skala=75, benih=9, tajam=6.0)             # small brown marks of ripe skin
buah = badan.putar(y=78).putar(z=-15)                          # lay it down: the stem end now points to +X
buah.geser(z=-buah.batas()[0][2])
K.bagian(buah, "#f0b41c", bahan="kulit_buah", bintik="#f6e3a2", skala_bintik=520)
sx, sz = buah.batas()[1][0] - 0.006, 0.05                      # where the stem leaves the fruit
tangkai = K.tabung([(sx - 0.01, 0, sz), (sx + 0.012, 0, sz + 0.012), (sx + 0.03, -0.004, sz + 0.03)],
                   jari=[0.0046, 0.0034, 0.0026], segi=10)
K.bagian(tangkai.gradasi("#5b4024", "#7a6a3a", sumbu="x"), "#5b4024", bahan="kayu")
K.sendi("daun", "goyang", (sx + 0.03, -0.004, sz + 0.03), sumbu="x", derajat=7, hz=0.45)
for i, (arah, panjang, naik) in enumerate(((-70, 0.15, 14), (-150, 0.12, 30))):
    helai = K.daun(panjang, 0.04, lengkung=0.3, lipat=0.22, ujung=0.8, segmen=16)
    helai.gradasi("#2f6a22", "#4e8f2c", sumbu="y").noda("#7fae3c", kuat=0.22, skala=40, benih=i)
    helai.putar(x=naik).putar(z=arah).geser(sx + 0.03, -0.004, sz + 0.03)
    K.bagian(helai, "#2f6a22", bahan="daun", sendi="daun", kilap=0.55)
(lebar 0.26, tinggi 0.11)""".replace("__BAHAN__", BAHAN2)
HANDHELD2 = (" This is a HANDHELD item carried in a character's fist: model it standing upright along +Z with the grip "
             "at the origin (the hand holds it at z = 0 to 0.12), its working end at the top, its front toward -Y. "
             "Real size, no stand, nothing below z = -0.15 (this is the one case where a little may be below z = 0).")
REVIEW2 = """{ask}

Your current program:
{kode}

It was run in the engine. {measure}{error}
The three images show the result from the front-left, the front and the front-right (seen slightly from above). Be a
strict art director and compare it with the REAL thing:
- Would a viewer name it within a second? Are the proportions and the silhouette right?
- Is it DETAILED: organic curves where the real thing is curved, 2-3 hues per main part, markings, the small parts
  that make it recognisable? Plain single-colour shapes look like plastic toys: add gradasi / noda / sisi.
- Anything floating, sunk into the ground, misplaced, wrongly rotated, hidden inside another part, or far too
  big or small compared with the size in the description?
- Does everything that moves in real life have a joint (legs, head, tail, ears, wheels, leaves "goyang", liquid
  surfaces "riak")?
Return the COMPLETE improved program with the same id (return it unchanged only if it is already convincing)."""


def _clean_kode(spec: dict, pid: str | None) -> dict:
    """Rapikan jawaban perancang generasi 2 dan pastikan kodenya lolos pemeriksa keamanan (kode_aman.py)."""
    import sys
    if str(STUDIO3D) not in sys.path:
        sys.path.insert(0, str(STUDIO3D))
    import kode_aman
    kode = str(spec.get("kode") or "").replace("\r\n", "\n").strip()
    bad = kode_aman.periksa(kode)
    if bad:
        raise ValueError("; ".join(bad))
    out = {"id": _slug(pid or spec.get("id") or spec.get("nama") or "benda"),
           "nama": str(spec.get("nama") or "").strip()[:80], "deskripsi": str(spec.get("deskripsi") or "").strip()[:600],
           "versi": 2, "kode": kode + "\n",
           "warna_v": 2}      # 2.34: warna dicampur seperti yang dilihat mata (OKLab), titik dipadatkan untuk gradasi
    for key in ("lebar", "tinggi"):
        try:
            out[key] = round(min(400.0, max(0.02, float(spec.get(key) or 0.5))), 3)
        except (TypeError, ValueError):
            out[key] = 0.5
    return out


def _ask_kode(ask: str, pid: str | None, images=None) -> dict:
    """Minta kode rancangan ke Claude; kode yang melanggar aturan dikembalikan sekali untuk diperbaiki."""
    from agents import script_agent
    ans = script_agent.ask(ask, PROP2_SCHEMA, PROP2_SYSTEM, images=images)
    try:
        return _clean_kode(ans, pid)
    except ValueError as e:
        ans = script_agent.ask(f"{ask}\n\nYour previous program was REJECTED by the safety check: {e}. Rewrite it within "
                               f"the rules (no import, while, try, class, with, underscore names).\n\nPrevious "
                               f"program:\n{ans.get('kode')}", PROP2_SCHEMA, PROP2_SYSTEM, images=images)
        try:
            return _clean_kode(ans, pid)
        except ValueError as e2:
            raise RuntimeError(f"Kode rancangan benda ditolak pemeriksa keamanan: {e2}") from e2


def design_prop(description: str, pid: str | None = None, context: str = "", review: bool = True, log=print,
                handheld: bool = False) -> dict:
    """Claude merancang benda baru sebagai KODE PEMAHAT (generasi 2: bentuk organik, gradasi warna, bagian bergerak).
    review=True: hasilnya dirender dari dekat lalu DIPERLIHATKAN ke Claude untuk diperbaiki (REVIEW_ROUNDS kali);
    kode yang gagal dijalankan dikembalikan bersama pesan kesalahannya."""
    ask = f"Object to build: {description}" + (HANDHELD2 if handheld else "")
    if context:
        ask += f"\nIt will appear in this film: {context}"
    spec = _ask_kode(ask, pid)
    save_prop(spec)
    rounds = REVIEW_ROUNDS if (review and find_blender()) else 0
    n = 0
    good = None    # rancangan terakhir yang terbukti berjalan tanpa kesalahan (cadangan kalau perbaikan terakhir gagal)
    while n < rounds:
        n += 1
        try:
            lines: list[str] = []
            res = render(prop_scene(spec["id"], spec), OUT_DIR / f"benda_{spec['id']}", preview=True,
                         stills=[1, 48, 96], log=lines.append)
            err = next((ln.split("KODE_GALAT", 1)[1].split(":", 1)[1].strip() for ln in lines if "KODE_GALAT" in ln), "")
            m = next((re.search(r"lebar ([\d.]+) dalam ([\d.]+) tinggi ([\d.]+) alas_z (-?[\d.]+) m, (\d+) bagian, (\d+) titik", ln)
                      for ln in lines if "UKURAN" in ln), None)
            measure = ""
            if m:
                w, d, h, z0 = (float(v) for v in m.groups()[:4])
                spec["lebar"], spec["tinggi"] = round(max(w, d), 3), round(h, 3)
                measure = (f"Measured: {w:.2f} m along X, {d:.2f} m along Y, top at z = {h:.2f} m, lowest point at "
                           f"z = {z0:.2f} m; {m[5]} parts, {int(m[6]):,} points. ")
                if int(m[6]) > 150000:
                    measure += ("That is TOO HEAVY: bring it under 120,000 points (fewer .halus levels on small "
                                "pieces, coarser K.lebur, lower segi) without losing the look. ")
            if not err:
                good = dict(spec)
            fixed = _ask_kode(REVIEW2.format(
                ask=ask, kode=spec["kode"], measure=measure,
                error=(f"IT FAILED while running: {err}. Everything after that line is missing from the images. Fix "
                       "the error first. ") if err else ""), spec["id"], images=res["images"])
            if err and n == rounds and rounds < REVIEW_ROUNDS + 2:
                rounds += 1          # kode yang tadi gagal: perbaikannya harus ikut dilihat sekali lagi
            spec = fixed
            save_prop(spec)
        except Exception as e:  # koreksi hanya bonus; rancangan terakhir tetap dipakai
            if log:
                log(f"WARNING koreksi visual benda '{spec['id']}' (putaran {n}) dilewati: {e}")
            break
    if rounds:   # ukuran akhir (untuk kamera pameran & pemeriksaan) dari hasil ukur mesin
        try:
            lines = []
            render(prop_scene(spec["id"], spec), OUT_DIR / f"benda_{spec['id']}", preview=True, stills=[1, 48, 96],
                   log=lines.append)
            m = next((re.search(r"lebar ([\d.]+) dalam ([\d.]+) tinggi ([\d.]+)", ln) for ln in lines if "UKURAN" in ln), None)
            if m:
                spec["lebar"], spec["tinggi"] = round(max(float(m[1]), float(m[2])), 3), round(float(m[3]), 3)
                save_prop(spec)
            bad = next((ln for ln in lines if "KODE_GALAT" in ln), "")
            if bad and good is not None:   # perbaikan terakhir malah gagal dijalankan: pakai rancangan sebelumnya yang utuh
                spec = good
                save_prop(spec)
                if log:
                    log(f"INFO benda '{spec['id']}': perbaikan terakhir gagal dijalankan, rancangan sebelumnya dipakai")
            elif bad and log:
                log(f"WARNING benda '{spec['id']}': kode akhirnya masih gagal sebagian ({bad[-160:]})")
        except Exception:  # noqa: BLE001
            pass
    return spec


def design_prop_v1(description: str, pid: str | None = None, context: str = "", review: bool = True, log=print,
                   handheld: bool = False) -> dict:
    """(Cara lama, generasi 1.) Claude merancang benda baru dari bentuk dasar. review=True: hasilnya dirender lalu
    DIPERLIHATKAN ke Claude untuk dikoreksi satu kali (posisi meleset, bagian melayang, kurang dikenali)."""
    from agents import script_agent
    ask = f"Object to build: {description}" + (HANDHELD if handheld else "")
    if context:
        ask += f"\nIt will appear in this story/scene: {context}"
    spec = _clean_prop(script_agent.ask(ask, PROP_SCHEMA, PROP_SYSTEM), pid)
    save_prop(spec)
    for n in range(REVIEW_ROUNDS if (review and find_blender()) else 0):
        try:
            res = render(prop_scene(spec["id"], spec), OUT_DIR / f"benda_{spec['id']}", preview=True,
                         stills=[1, 48, 96], log=None)
            fixed = script_agent.ask(
                f"{ask}\n\nYour current design (JSON):\n{json.dumps(spec, ensure_ascii=False)}\n\n"
                "The images show it rendered from the front-left, the front and the front-right (seen slightly from "
                "above). Be a strict art director: would a viewer name this object within a second? Compare it to "
                "the real thing: overall proportions, the main body shape (replace boxy bodies with lambung/putar/"
                "ekstrusi where the real object is curved), misplaced, floating or wrongly rotated parts, missing "
                "signature features and construction details (frames, planks, wheels, railings, handles), parts hidden inside "
                "others, wrong `bahan` (material) or unrealistic colors for a part. If the object has `sendi`, it is shown "
                "while travelling, so wheels have turned and legs are mid-stride: a moving part that detaches, sinks "
                "into the body/ground or swings around the wrong point has a wrong `poros`/`sumbu`; also add joints "
                "for wheels, legs, head, tail or other moving parts that are still rigid. "
                "Return the complete improved JSON (return it unchanged only if it is already convincing).",
                PROP_SCHEMA, PROP_SYSTEM, images=res["images"])
            spec = _clean_prop(fixed, spec["id"])
            save_prop(spec)
        except Exception as e:  # koreksi hanya bonus; rancangan terakhir tetap dipakai
            if log:
                log(f"WARNING koreksi visual benda '{spec['id']}' (putaran {n + 1}) dilewati: {e}")
            break
    return spec


def ensure_props(scene: dict, context: str = "", log=print) -> list[str]:
    """Sebelum render: benda di adegan yang belum ada di koleksi dirancang otomatis. Tidak ada batasan jenis benda.

    Mencakup benda di `properti` dan benda genggam (`pegang`) tokoh & figuran. Deskripsi & tanda genggam diambil dari
    scene["benda_info"] = {id: {"deskripsi": ..., "genggam": bool}} kalau ada.
    """
    info = scene.get("benda_info") or {}
    wanted = [(it, "jenis", False) for it in scene.get("properti") or []]
    wanted += [(a, "pegang", True) for a in (scene.get("tokoh") or []) + (scene.get("figuran") or []) if a.get("pegang")]
    wanted += [(a, "pegang_kedua", True) for a in (scene.get("tokoh") or []) if a.get("pegang_kedua")]
    lok = scene.get("lokasi") or {}
    latar = {key: [{"jenis": k} for k in lok.get(key) or []] for key in ("latar_belakang", "latar_depan")}
    wanted += [(h, "jenis", False) for hs in latar.values() for h in hs]
    made = []
    for owner, key, held in wanted:
        kind = owner.get(key) or ""
        if not kind or prop_known(kind):
            continue
        slug = _slug(kind)
        if not prop_known(slug):
            meta = info.get(kind) or info.get(slug) or {}
            desc = meta.get("deskripsi") or owner.get("deskripsi") or kind.replace("_", " ")
            if log:
                log(f"INFO benda baru '{kind}': Claude sedang merancang ...")
            design_prop(desc, slug, context or scene.get("judul", ""), log=log,
                        handheld=bool(meta.get("genggam", held)))
            made.append(slug)
        owner[key] = slug
    for key, hs in latar.items():   # isi latar (daftar nama benda): nama hasil rancangan ditulis kembali
        if hs:
            lok[key] = [h["jenis"] for h in hs]
    return made


def design_many(items: list[dict], context: str = "", log=print, workers: int = 4, force: bool = False,
                upgrade: bool = False) -> list[str]:
    """Rancang beberapa benda SEKALIGUS (tiap benda ±3-6 menit; bersamaan jauh lebih cepat daripada bergantian).

    items: [{"id": ..., "deskripsi": ..., "genggam": bool}]. Benda yang sudah ada di koleksi dilewati, kecuali
    force=True (rancang ULANG benda yang sudah ada dari deskripsi barunya; benda bawaan tidak bisa dirancang ulang).
    Mengembalikan id benda yang berhasil dirancang.
    """
    from concurrent.futures import ThreadPoolExecutor
    if force:
        kunci = [it["id"] for it in items if it.get("id") and prop_locked(_slug(it["id"]))]
        if kunci and log:
            log(f"INFO benda {', '.join(kunci)} adalah aset dari halaman Aset: tidak dirancang ulang oleh film "
                "(ubah di halaman 🧱 Aset)")
        todo = [it for it in items if it.get("id") and _slug(it["id"]) not in catalog.PROPERTI
                and _slug(it["id"]) not in {_slug(k) for k in kunci}]
    elif upgrade:   # film baru: rancangan generasi 1 (bentuk dasar) ikut dirancang ulang supaya rinci
        todo = [it for it in items if it.get("id") and not prop_current(_slug(it["id"]))]
    else:
        todo = [it for it in items if it.get("id") and not prop_known(_slug(it["id"]))]
    if not todo:
        return []
    if log:
        log(f"INFO benda {'dirancang ulang' if force else 'baru'} ({len(todo)}): {', '.join(it['id'] for it in todo)} "
            "— Claude merancang bersamaan ...")

    def work(it):
        try:
            design_prop(it.get("deskripsi") or it["id"].replace("_", " "), _slug(it["id"]), context, log=None,
                        handheld=bool(it.get("genggam")))
            return _slug(it["id"])
        except Exception as e:  # satu benda gagal tidak menggagalkan yang lain; nanti dicoba lagi saat render
            if log:
                log(f"WARNING benda '{it['id']}' gagal dirancang: {e}")
            return None

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return [x for x in pool.map(work, todo) if x]
