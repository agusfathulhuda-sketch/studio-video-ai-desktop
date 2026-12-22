"""Gerak bebas: gerakan tokoh yang tidak ada di daftar aksi bawaan (mengikat tali sepatu, menyapu, mendayung, ...).

Sutradara menulis aksi "gerak_bebas" dengan `gerak` = id dari pustaka gerak, atau "id_baru: uraian singkat".
Sebelum render, ensure_moves() memastikan setiap gerak itu ada di pustaka studio3d/gerak/<id>.json:
gerak baru dirancang Claude sebagai urutan pose-kunci (1 panggilan), diuji render dari depan-samping dan dari
samping, lalu diperiksa & dibetulkan Claude dari lembar gambarnya (1 panggilan). Gerak yang sudah ada dipakai lagi
tanpa biaya. Pose-kunci dihaluskan dan dipegaskan oleh mesin (studio3d/build.py, _gerak_bebas).
"""
from __future__ import annotations

import json
import re
import shutil
import threading
from pathlib import Path

from agents import blender_agent as B
from agents import script_agent

GERAK_DIR = B.STUDIO3D / "gerak"
_LOCK = threading.Lock()
ID_RE = re.compile(r"^[a-z0-9_]{1,40}$")

NUM = {"type": "number"}
KANAL = ("badan_condong", "badan_miring", "badan_putar", "dada_putar", "dada_miring",
         "kepala_angguk", "kepala_toleh", "kepala_miring",
         "lengan_kanan_depan", "lengan_kanan_samping", "siku_kanan", "siku_kanan_putar", "pergelangan_kanan",
         "lengan_kiri_depan", "lengan_kiri_samping", "siku_kiri", "siku_kiri_putar", "pergelangan_kiri",
         "paha_kanan", "lutut_kanan", "telapak_kanan", "paha_kiri", "lutut_kiri", "telapak_kiri",
         "lompat", "senyum", "mulut", "mata", "alis")
TITIK = {"type": "array", "items": NUM, "minItems": 3, "maxItems": 3}
POSE = {"type": "object", "additionalProperties": False,
        "properties": {**{k: NUM for k in KANAL}, "tangan_kanan_ke": TITIK, "tangan_kiri_ke": TITIK}}
GERAK_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["id", "nama", "deskripsi", "durasi", "ulang", "kunci"],
    "properties": {
        "id": {"type": "string"}, "nama": {"type": "string"}, "deskripsi": {"type": "string"},
        "durasi": NUM, "ulang": {"type": "boolean"},
        "kunci": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["u", "pose"],
                                             "properties": {"u": NUM, "pose": POSE}}},
    },
}
PERIKSA_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["sudah_benar", "catatan", "gerak"],
    "properties": {"sudah_benar": {"type": "boolean"}, "catatan": {"type": "string"}, "gerak": GERAK_SCHEMA},
}

SYSTEM = """You are the animator of a 3D cartoon film. You design ONE body motion for the film's characters as a
short sequence of key poses. The engine interpolates smoothly between your keys (spline), adds springy follow-through,
keeps the feet on the ground, breathes and blinks by itself, and blends the motion in and out of the character's
other actions. Your job is the choreography: the right joints, the right amounts, the right timing.

THE BODY (a standard adult, metres): feet on the ground at z 0, hip joint at z 0.62, waist 0.72, shoulders at z 0.96
and 0.17 to each side, neck 1.06, the head is a big cartoon head (centre about z 1.30, top about z 1.50).
Upper arm 0.235 + forearm 0.215 (+ hand 0.08), thigh 0.30 + shin 0.27. The character stands at the origin facing
+y (forward); +x is the character's RIGHT side. Smaller or larger characters are scaled automatically.

A KEY = {"u": 0..1 (time as a fraction of `durasi`), "pose": {joint: value}}. Each key is a COMPLETE pose: every
joint NOT written in a key is 0 in that key = standing straight, arms hanging down, head looking forward. So repeat
a held value in every key that keeps it. Angles in degrees:
- badan_condong: bend the whole upper body forward at the hips (+ forward, - backward), -30..90
- badan_miring: bend sideways (+ toward the character's right), -40..40
- badan_putar: turn the hips and body (+ to the character's right), -60..60
- dada_putar, dada_miring: the same for the chest only (on top of the body), -45..45
- kepala_angguk: + looks down, - looks up, -40..50; kepala_toleh: + turns the head to its right, -80..80;
  kepala_miring: + tilts the head toward its right shoulder, -30..30
- lengan_kanan_depan / lengan_kiri_depan: raise the arm FORWARD (0 hanging, 90 horizontal in front, 180 straight up,
  -40 swung backward)
- lengan_kanan_samping / lengan_kiri_samping: raise the arm SIDEWAYS away from the body (0 hanging, 90 horizontal
  out to the side), -10..170
- siku_kanan / siku_kiri: elbow bend, 0 straight .. 150 fully bent (the forearm folds up toward the front)
- siku_kanan_putar / siku_kiri_putar: turn the forearm, -90..90; pergelangan_kanan / pergelangan_kiri: wrist, -60..60
- paha_kanan / paha_kiri: raise the thigh FORWARD (0 standing, 90 horizontal = knee up, -30 leg back)
- lutut_kanan / lutut_kiri: knee bend, 0 straight .. 150; telapak_kanan / telapak_kiri: foot (+ toes up), -40..40
- To CROUCH or SQUAT bend BOTH legs the same way (paha 60-100 with lutut 100-140): the engine lowers the body so the
  feet stay on the ground. One leg lifted while the other stays straight = standing on one leg.
- To SIT on a chair, stool or bench (typing, sewing, eating at a table, driving): paha 85-95 and lutut 85-95 in
  EVERY key; the film puts the seat under the character and the table in front of it (hands at z 0.56-0.70).
- lompat: 0..1 hop height; senyum 0..1, mulut 0..1 (mouth open), mata 0..1 (1 = eyes closed), alis -1..1 (frown..raised)
HANDS AT A POINT (better than arm angles whenever a hand must touch or hold something: the ground, the foot, the
face, a tool in front of the body): "tangan_kanan_ke" / "tangan_kiri_ke" = [x, y, z] metres, from the ground point
between the feet (x right, y forward, z up). The engine bends the arm to reach it (IK), taking the body bend of that
key into account. Examples: [0.2, 0.35, 1.0] = right hand in front of the chest; [0.15, 0.25, 0.08] while crouching
deeply = at the shoes; [0.12, 0.12, 1.32] = at the face. A point only acts between the first and the last key that
writes it; use it in every key of that stretch. Within reach: at most about 0.5 m from the shoulder.

`durasi` = seconds of one run of the motion (0.6-6). `ulang` = true when it is a repeating activity (sweeping,
rowing, hammering, digging, stirring): the run repeats for as long as the action lasts, so the LAST key must equal
the FIRST key. ulang = false for a one-off movement (bowing, tying a shoelace, throwing): it plays once at its own
speed and then holds the last key; usually start and end at a natural rest pose.
Use 4-10 keys. Real movement has anticipation (a small move the other way first), a main move, follow-through and
settling; keep everything else of the body slightly alive (a bit of body bend and head movement with the arms).
The character may hold an object in the right hand (a broom, a hammer, a pen): do not draw the object, just move the
hand as if holding it. Do not walk: walking/turning is done by other actions.
`id` = the snake_case id you were given; `nama` = short Indonesian name; `deskripsi` = one Indonesian sentence
describing the motion (used to choose it again later)."""

ASK = """Design this motion: {desc}
Use the id "{gid}".{ctx}"""

PERIKSA = """Here is the motion you designed (JSON) and contact sheets of a test render: the TOP row seen from the
front, a little from the character's right, the BOTTOM row seen from the character's right side, left to right at the times {times} of one run.
The motion should show: {desc}

Check every picture like an animation director: are the right joints moving, the right way (front/back, left/right),
far enough, do the hands reach where they should, does it read clearly as that activity, is anything bent impossibly
or passing through the body or the ground? If it is right, return sudah_benar true and the motion unchanged. If not,
return sudah_benar false, say in `catatan` (Indonesian, one sentence) what you fixed, and return the corrected motion
(same id).

{json}"""


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")
    return s[:40].strip("_")


def path(gid: str) -> Path:
    return GERAK_DIR / f"{gid}.json"


def kenal(gid: str) -> bool:
    return bool(ID_RE.match(gid or "")) and path(gid).is_file()


def daftar() -> list[dict]:
    """Isi pustaka gerak: [{id, nama, deskripsi, ulang}] (berkas yang rusak dilewati)."""
    out = []
    for f in sorted(GERAK_DIR.glob("*.json")) if GERAK_DIR.is_dir() else []:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(d, dict) and d.get("kunci"):
            out.append({"id": f.stem, "nama": str(d.get("nama") or f.stem), "deskripsi": str(d.get("deskripsi") or ""),
                        "ulang": bool(d.get("ulang"))})
    return out


def urai(teks: str) -> tuple[str, str]:
    """`gerak` dari naskah -> (id, uraian). "menyapu" / "menyapu_lantai: menyapu lantai dengan sapu ijuk"."""
    teks = str(teks or "").strip()
    if ":" in teks:
        a, b = teks.split(":", 1)
        gid = _slug(a)
        return (gid or _slug(b)), (b.strip() or a.strip())
    return _slug(teks), teks.replace("_", " ")


def _rapikan(data: dict, gid: str) -> dict:
    """Jawaban Claude -> berkas gerak yang aman (angka dibatasi, kunci diurutkan)."""
    def angka(v, lo, hi, d):
        try:
            return max(lo, min(hi, float(v)))
        except (TypeError, ValueError):
            return d
    kunci = []
    for k in data.get("kunci") or []:
        if not isinstance(k, dict):
            continue
        pose = {}
        for nama, val in (k.get("pose") or {}).items():
            if nama in KANAL and isinstance(val, (int, float)):
                pose[nama] = round(angka(val, -180, 180, 0.0), 2)
            elif nama in ("tangan_kanan_ke", "tangan_kiri_ke") and isinstance(val, list) and len(val) == 3:
                pose[nama] = [round(angka(v, -1.5, 2.5, 0.0), 3) for v in val]
        kunci.append({"u": round(angka(k.get("u"), 0.0, 1.0, 0.0), 3), "pose": pose})
    kunci.sort(key=lambda k: k["u"])
    if len(kunci) < 2:
        raise ValueError("gerak harus punya sedikitnya 2 pose-kunci")
    return {"id": gid, "nama": str(data.get("nama") or gid.replace("_", " "))[:60],
            "deskripsi": str(data.get("deskripsi") or "")[:300], "durasi": round(angka(data.get("durasi"), 0.6, 6.0, 2.0), 2),
            "ulang": bool(data.get("ulang")), "kunci": kunci}


def _simpan(data: dict) -> None:
    GERAK_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path(data["id"]).with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path(data["id"]))


def _adegan_uji(gid: str, data: dict, spec: dict | None, sisi: bool) -> tuple[dict, list[int]]:
    """Adegan uji: satu tokoh memainkan geraknya sekali; kamera diam (depan-kiri atau samping kiri)."""
    dur = float(data["durasi"])
    mulai, fps = 0.4, 24
    total = mulai + dur + 0.8
    cid = (spec or {}).get("id") or "budi"
    tokoh = {"id": cid, "karakter": cid, "posisi": [0, 0], "hadap": 0, "ekspresi": "netral",
             "aksi": [{"jenis": "gerak_bebas", "gerak": gid, "mulai": mulai, "selesai": round(mulai + dur, 2)}]}
    if spec:
        tokoh["_spec"] = spec
    sudut = -90 if sisi else -35
    scene = {
        "id": f"gerak_{gid}", "fps": fps, "durasi": round(total, 2), "resolusi": [720, 1080], "benih": 3,
        "kualitas": "cepat",
        "lokasi": {"tanah": "rumput", "waktu": "pagi", "kabut": 0.3, "hiasan": False},
        "properti": [{"jenis": "bukit", "di": [[-60, 170], [90, 190]]}],
        "tokoh": [tokoh],
        "kamera": [{"mulai": 0, "selesai": total, "jenis": "putar", "target": [cid], "jarak": 3.6, "sudut": sudut,
                    "sudut_akhir": sudut, "tinggi": 1.0, "lensa": 40, "blur": 0, "goyang": 0}],
    }
    # u (pecahan satu putaran) -> frame; untuk gerak sekali jalan, pose di tengah-tengah juga terlihat
    times = [0.0, 0.2, 0.4, 0.6, 0.8, 1.0]
    frames = [int(round((mulai + u * dur) * fps)) + 1 for u in times]
    return scene, frames


def _lembar(baris: list[list[Path]], out: Path) -> Path:
    from PIL import Image
    ims = [[Image.open(p).convert("RGB") for p in row] for row in baris]
    w, h = ims[0][0].size
    tw, th = 240, int(240 * h / w)
    gap = 6
    cols = max(len(r) for r in ims)
    sheet = Image.new("RGB", (cols * tw + (cols + 1) * gap, len(ims) * th + (len(ims) + 1) * gap), (18, 20, 26))
    for r, row in enumerate(ims):
        for c, im in enumerate(row):
            sheet.paste(im.resize((tw, th)), (gap + c * (tw + gap), gap + r * (th + gap)))
    sheet.save(out, quality=88)
    return out


def _uji(gid: str, data: dict, spec: dict | None, log=None) -> Path | None:
    """Render uji (2 sudut pandang) -> lembar gambar; None kalau render gagal (gerak tetap disimpan)."""
    kerja = B.OUT_DIR / f"gerak_{gid}"
    baris = []
    try:
        for sisi in (False, True):
            scene, frames = _adegan_uji(gid, data, spec, sisi)
            res = B.render(scene, kerja / ("samping" if sisi else "depan"), preview=True, stills=frames, log=None)
            imgs = [Path(p) for p in res.get("images") or []]
            if len(imgs) < len(frames):
                return None
            baris.append(imgs[:len(frames)])
        return _lembar(baris, kerja / "lembar.jpg")
    except Exception as e:   # render uji gagal: geraknya tetap dipakai, hanya tidak diperiksa
        if log:
            log(f"WARNING render uji gerak '{gid}' gagal: {e}")
        return None


def design(desc: str, gid: str, spec: dict | None = None, context: str = "", log=print, periksa: bool = True) -> dict:
    """Rancang satu gerak baru (1 panggilan Claude), uji render, periksa & betulkan (1 panggilan lagi), simpan."""
    ctx = f"\nFilm context (for the style of the motion only): {context}" if context else ""
    data = _rapikan(script_agent.ask(ASK.format(desc=desc, gid=gid, ctx=ctx), GERAK_SCHEMA, SYSTEM), gid)
    _simpan(data)
    if periksa:
        if log:
            log(f"INFO gerak '{gid}': render uji & pemeriksaan ...")
        sheet = _uji(gid, data, spec, log)
        if sheet:
            ans = script_agent.ask(PERIKSA.format(times="0, 0.2, 0.4, 0.6, 0.8, 1", desc=desc,
                                                  json=json.dumps(data, ensure_ascii=False)),
                                   PERIKSA_SCHEMA, SYSTEM, images=[sheet])
            if not ans.get("sudah_benar") and isinstance(ans.get("gerak"), dict):
                try:
                    data = _rapikan(ans["gerak"], gid)
                    _simpan(data)
                    if log:
                        log(f"INFO gerak '{gid}' dibetulkan: {str(ans.get('catatan') or '')[:200]}")
                except ValueError:
                    pass
        shutil.rmtree(B.OUT_DIR / f"gerak_{gid}", ignore_errors=True)
    return data


def ensure_moves(scene: dict, context: str = "", log=print) -> list[str]:
    """Sebelum render: setiap aksi gerak_bebas tokoh menunjuk gerak yang ADA di pustaka (gerak baru dirancang dulu).

    `gerak` diubah menjadi id pustakanya. Aksi tanpa uraian gerak dibuang. Mengembalikan id gerak yang baru dibuat."""
    made = []
    for a in scene.get("tokoh") or []:
        keep = []
        for act in a.get("aksi") or []:
            if act.get("jenis") != "gerak_bebas":
                keep.append(act)
                continue
            gid, desc = urai(act.get("gerak"))
            if not gid:
                if log:
                    log("WARNING aksi gerak_bebas tanpa uraian gerak dilewati")
                continue
            if not kenal(gid):
                with _LOCK:          # beberapa adegan bisa meminta gerak yang sama bersamaan
                    if not kenal(gid):
                        if log:
                            log(f"INFO gerak baru '{gid}' ({desc}): Claude sedang merancang ...")
                        try:
                            design(desc, gid, a.get("_spec"), context or scene.get("judul", ""), log=log)
                            made.append(gid)
                        except Exception as e:
                            if log:
                                log(f"WARNING gerak '{gid}' gagal dirancang ({e}); tokohnya berdiri biasa")
                            continue
            act["gerak"] = gid
            keep.append(act)
        a["aksi"] = keep
    return made
