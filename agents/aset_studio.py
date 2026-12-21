"""Perancang ASET untuk halaman 🧱 Aset: tokoh, benda diam dan benda bergerak yang dibuat dari PROMPT lalu dipakai lagi
di film-film berikutnya.

Alurnya sama dengan benda film: Claude merancang -> Blender merender -> Claude MELIHAT hasilnya dan memperbaikinya.
  - TOKOH   = tokoh kartun bersendi yang sama dengan tokoh film (bisa berjalan, bicara, ±40 aksi), tetapi LUWES:
              bentuk kepala, proporsi badan, mata/hidung/telinga bisa dipilih, dan bagian PAHATAN (kode pemahat yang
              ditempel ke sendi badan) membuat apa pun yang tidak ada di pilihan: kepala hewan/robot, helm, tanduk,
              sayap, ekor, jubah. Tiap tokoh juga punya pengaturan gerak sendiri (kehalusan, tempo, ayunan, langkah).
  - BENDA   = benda generasi 2 (kode pemahat, lihat blender_agent.PROP2_SYSTEM). "diam" = tanpa bagian bergerak;
              "bergerak" = bagian yang bergerak dinyatakan sebagai sendi (roda, kaki, ekor, baling-baling, daun, ...).
Rancangan dicoba di berkas sementara (props/zz_calon_<id>.json); pemanggil (pustaka.py) yang menyimpannya ke pustaka.
Kode rancangan hanya pernah dijalankan di dalam Blender lewat kode_aman.jalankan (lihat studio3d/kode_aman.py)."""
import copy
import json
import math
import re
import shutil
import subprocess
import sys
from pathlib import Path

from agents import blender_agent as B
from config import FFMPEG
from studio3d import catalog

CALON = "zz_calon_"          # awalan berkas benda sementara selama dirancang (tidak pernah tampil sebagai aset)
PUTARAN = 1                  # berapa kali Claude melihat hasil render lalu memperbaikinya
TOKOH_TITIK = 60000          # batas titik bagian pahatan satu tokoh
AKSI_COBA = ("lambai", "tunjuk", "tepuk_tangan", "sorak", "menari", "berpikir", "tertawa", "hormat", "lompat",
             "membungkuk", "duduk", "jongkok", "minum", "makan", "mengaduk", "memukul", "sedih", "marah", "kaget")
NUM = {"type": "number"}
STR = {"type": "string"}
HEX = {"type": "string", "description": "warna hex #rrggbb"}
HEX_RE = re.compile(r"#[0-9a-fA-F]{6}")
JALAN_RE = re.compile(r"""K\.sendi\(\s*[^,()]+,\s*["'](?:roda|kaki)["']""")   # rancangan beroda / berkaki


def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def _enum(options) -> dict:
    return {"type": "string", "enum": list(options)}


# ------------------------------------------------------------------ skema & aturan: TOKOH
TOKOH_SCHEMA = copy.deepcopy(B.CHARACTER_SCHEMA)
TOKOH_SCHEMA["properties"].update({
    "bentuk": _obj({"kepala": _enum(catalog.KEPALA_BENTUK), **{k: NUM for k in catalog.BENTUK_ANGKA}}),
    "mata": _obj({"gaya": _enum(catalog.MATA_GAYA), "warna": HEX, "ukuran": NUM}),
    "hidung": _enum(catalog.HIDUNG_BENTUK),
    "telinga": _enum(catalog.TELINGA_BENTUK),
    "sembunyi": {"type": "array", "items": _enum(catalog.SEMBUNYI)},
    "gerak": _obj({k: NUM for k in catalog.GERAK_TOKOH}),
    "pahatan": {"type": "string", "description": "sculpting program for extra parts, or \"\" when none is needed"},
})
TOKOH_SCHEMA["required"] = list(TOKOH_SCHEMA["properties"])
TOKOH_UBAH_SCHEMA = copy.deepcopy(TOKOH_SCHEMA)
TOKOH_UBAH_SCHEMA["properties"]["ringkasan"] = {"type": "array", "items": STR}
TOKOH_UBAH_SCHEMA["required"] = list(TOKOH_UBAH_SCHEMA["properties"])
BENDA_UBAH_SCHEMA = copy.deepcopy(B.PROP2_SCHEMA)
BENDA_UBAH_SCHEMA["properties"]["ringkasan"] = {"type": "array", "items": STR}
BENDA_UBAH_SCHEMA["required"] = list(BENDA_UBAH_SCHEMA["properties"])


def _list(d: dict) -> str:
    return "\n".join(f"  - {k}: {v if isinstance(v, str) else v[-1]}" for k, v in d.items())


# kotak alat pemahat: bagian aturan perancang benda yang menjelaskan K (bentuk, pengubah, warna), dipakai apa adanya
_ALAT = "THE PROGRAM" + B.PROP2_SYSTEM.split("THE PROGRAM", 1)[1].split("REGISTER every shape", 1)[0].rstrip()
_ALAT = _ALAT.replace("THE PROGRAM (`kode`)", "THE PROGRAM (`pahatan`)")

TOKOH_SYSTEM = """You design ONE character for a 3D cartoon film. The character is a jointed cartoon figure (hips, chest,
neck, head, shoulders, elbows, wrists, legs, knees, ankles) that the film engine animates by itself: it walks, runs,
talks, blinks, smiles and performs about 40 actions. It is cel-shaded with dark outlines and acts in realistic sets.
You decide its LOOK with (1) parameters and (2) an optional sculpting program for whatever the parameters cannot do.

VARIETY IS THE POINT. The client is tired of characters that all share one oval head on one standard body. Give THIS
character its own silhouette, readable from far away: choose the head shape and size, neck, shoulders, hips, limb
length and thickness, eyes, nose and ears that fit who it is (a tough dock worker is not built like a shy librarian or
a small child). Leave everything at 1.0 with a "lonjong" head only when the description asks for a plain ordinary
person. Use `pahatan` freely for what makes the character special.

PARAMETERS (pick the closest option for anything not available; `nama` and `deskripsi` in Indonesian)
__PILIHAN__
bentuk.kepala (head shape):
__KEPALA__
bentuk numbers are multipliers of the standard figure (1 = standard). Stay inside the range:
__ANGKA__
  A big head with short legs reads as cute or childlike; a small head with long legs as tall and elegant; thick limbs
  with wide shoulders as strong; thin limbs with a long neck as lanky.
mata.gaya (eyes):
__MATA__
  mata.warna = iris colour (only used by "besar"), mata.ukuran 0.6-1.7.
hidung: __HIDUNG__
telinga: __TELINGA__
gerak = how this character MOVES (the client can change it later):
__GERAK__
  Typical: halus 0.3 for a snappy energetic child or soldier, 0.6 for a natural adult, 0.9 for a slow, gentle or
  elderly character; tempo below 1 for calm characters; ayun and langkah near 1.
sembunyi = built-in parts to leave out because your sculpt replaces them:
__SEMBUNYI__
  IMPORTANT: the built-in face is the only one that blinks, talks and smiles. Keep it for every human-like character
  (sculpt hair, hats, beards, horns, masks AROUND it). Hide "kepala" or "wajah" only for a non-human head (animal,
  robot, monster, full helmet) and then sculpt the eyes and the mouth yourself.

SCULPTED PARTS (`pahatan`): "" when the parameters are enough, otherwise a short Python program that calls the
sculpting toolkit `K`. Use it for: animal, robot or monster heads, muzzles, big or unusual hair, beards, hats and
helmets that are not in the list, horns, antennae, wings, tails, capes, cloaks, armour, shoulder pads, belts with
pouches, backpacks, tools on the belt, paws, hooves, gloves, boots.
FRAME: the character standing upright with its arms hanging straight down: meters, Z up, the origin on the ground
between its feet, it faces -Y, its LEFT hand is at +X. A standard adult is about 1.45 m tall.
`K.ukur` holds the measured landmarks of THIS character (they already follow your parameters, so use them instead of
guessing): K.ukur["tinggi"] top of the built-in head; ["kepala"] = (x, y, z) centre of the head; ["kepala_r"] = (half
width, half depth, half height) of the head; ["mata_z"] eye height; ["leher_z"] base of the neck; ["bahu_z"] and
["bahu_x"]: the shoulder joints are at (+-bahu_x, 0, bahu_z); ["dada_r"] = (half width, half depth) of the chest;
["siku_z"] elbow height; ["tangan_z"] wrist height (arms hang at x = +-bahu_x); ["pinggul_z"] hip height;
["pinggul_r"] = (half width, half depth) of the hips; ["kaki_x"]: the legs are at x = +-kaki_x; ["lutut_z"] knee
height; ["tumit_z"] ankle height.
ATTACH every shape to the body part it must move with:
  K.bagian(shape, colour, bahan="cat", sendi="<body part>", kilap=None, bintik=None, skala_bintik=40)
  body parts:
__SENDI__
  L is the character's LEFT = +X. A shape without `sendi` follows the chest. Model each shape exactly where it sits in
  the standing pose; the engine moves it with that body part afterwards. bahan = the surface: __BAHAN__.
OWN MOVING PARTS (they move by themselves, all the time):
  K.sendi(id, jenis, poros=(x, y, z), sumbu="y", induk="<body part>", derajat=None, hz=None, fase=None)
  jenis: "ekor" (a tail swishing) | "telinga" (an ear flicking now and then) | "goyang" (swaying and never still: cape,
  cloak, long hair, ponytail, scarf ends, feathers, antennae; derajat 4-10) | "ayun" (swinging steadily: a pendant, a
  lantern) | "putar" (spinning: a propeller hat; hz = turns per second) | "naik_turun" (bobbing up and down).
  poros = where the part is attached. Then register its shapes with sendi=<that id>.
__ALAT__
RULES FOR THE SCULPT
- Flat cartoon colours with gentle gradients (gradasi, sisi) and a few markings (noda): the body is cel-shaded, so
  keep the parts as clean and readable as the body, not photo-realistic.
- A sculpted head must cover K.ukur["kepala"] +- K.ukur["kepala_r"] and sit on the neck; nothing may float away from
  the body or sink deep into it. Hair, hats and helmets start slightly outside the skull (factor 1.03-1.1).
- Sleeves, gloves, boots and armour pieces go on the matching limb part (lengan / siku / tangan / kaki / lutut / tumit)
  on BOTH sides (use a loop over (-1, "R"), (1, "L")).
- Keep it light: at most 40 registered parts and __TITIK__ points in total; .halus(1) at most.
- Nothing below z = 0.
""".replace("__PILIHAN__", B._options_text()).replace("__KEPALA__", _list(catalog.KEPALA_BENTUK)) \
    .replace("__ANGKA__", "\n".join(f"  - bentuk.{k}: {lo}-{hi} ({ket})" for k, (lo, hi, ket) in catalog.BENTUK_ANGKA.items())) \
    .replace("__MATA__", _list(catalog.MATA_GAYA)).replace("__HIDUNG__", ", ".join(catalog.HIDUNG_BENTUK)) \
    .replace("__TELINGA__", ", ".join(catalog.TELINGA_BENTUK)) \
    .replace("__GERAK__", "\n".join(f"  - gerak.{k}: {lo}-{hi}, {ket}" for k, (lo, hi, _d, ket) in catalog.GERAK_TOKOH.items())) \
    .replace("__SEMBUNYI__", _list(catalog.SEMBUNYI)).replace("__SENDI__", _list(catalog.SENDI_BADAN)) \
    .replace("__BAHAN__", B.BAHAN2).replace("__ALAT__", _ALAT).replace("__TITIK__", f"{TOKOH_TITIK:,}")

TOKOH_LIHAT = """{ask}

Your current design (JSON):
{spec}

It was built in the engine. {ukur}{galat}
The three images show the character from the back-left, the front-left and the front. Be a strict art director:
- Is the silhouette clearly its OWN (not the standard oval-headed figure)? Does it match the description?
- Sculpted parts: are they exactly where they belong (on the head, around the neck, on the limbs), the right size,
  not floating, not buried inside the body, not hiding the face? Does a sculpted head sit on the neck?
- Do the colours read well against each other and against the skin?
Return the COMPLETE improved JSON with the same id (return it unchanged only if it is already convincing)."""

TOKOH_UBAH = """{ask}

The character below already exists and the CLIENT has looked at it. Apply the client's change request and leave
everything else exactly as it is (same id; keep parameters, colours and sculpted parts the request does not mention).

CLIENT'S CHANGE REQUEST (it has priority over everything else):
{catatan}

Current design (JSON):
{spec}

The images show the current character from the back-left, the front-left and the front.
Return the COMPLETE updated JSON, and in `ringkasan` 1-4 short Indonesian sentences saying what you changed (or why a
request could not be done)."""

# ------------------------------------------------------------------ aturan: BENDA
DIAM = ("\nThe client wants this object STATIC: nothing on it ever moves by itself. Declare NO joint at all (no K.sendi, "
        "no sendi= on any part), even for parts that would move in real life.")
BERGERAK = ("\nThe client wants this object to MOVE: every part that moves in real life must be declared as a joint and "
            "its shapes registered with sendi=<that id>, so the film engine animates it by itself.")
GERAKAN = "\nThe client describes the motion they want like this: {teks}"
BENDA_LIHAT = """{ask}

Your current program:
{kode}

It was run in the engine. {ukur}{galat}
The three images show the result from the front-left, the front and the front-right (seen slightly from above). Be a
strict art director and compare it with the REAL thing:
- Would a viewer name it within a second? Are the proportions and the silhouette right?
- Is it DETAILED: organic curves where the real thing is curved, 2-3 hues per main part, markings, the small parts
  that make it recognisable? Plain single-colour shapes look like plastic toys: add gradasi / noda / sisi.
- Anything floating, sunk into the ground, misplaced, wrongly rotated, hidden inside another part, or far too
  big or small compared with the size in the description?
- {sendi}
Return the COMPLETE improved program with the same id (return it unchanged only if it is already convincing)."""
LIHAT_GERAK = ("Does everything that moves in real life have a joint (legs, head, tail, ears, wheels, leaves \"goyang\", "
               "liquid surfaces \"riak\", spinning parts \"putar\")? It is shown while moving: a part that detaches, sinks "
               "into the body or turns around the wrong point has a wrong `poros` or `sumbu`.")
LIHAT_DIAM = "It must stay STATIC: remove every joint (K.sendi) and every sendi= argument that is still there."
BENDA_UBAH = """{ask}

The object below already exists and the CLIENT has looked at it. Apply the client's change request and leave
everything else exactly as it is (same id; keep the shapes, colours and joints the request does not mention).

CLIENT'S CHANGE REQUEST (it has priority over everything else):
{catatan}

Current program:
{kode}

{ukur}The images show the current object from the front-left, the front and the front-right.
Return the COMPLETE updated program, and in `ringkasan` 1-4 short Indonesian sentences saying what you changed (or why
a request could not be done)."""


# ------------------------------------------------------------------ perapian jawaban
def _angka(v, lo, hi, bawaan=1.0) -> float:
    try:
        return round(min(hi, max(lo, float(v))), 3)
    except (TypeError, ValueError):
        return bawaan


def _periksa_kode(kode: str) -> list[str]:
    if str(B.STUDIO3D) not in sys.path:
        sys.path.insert(0, str(B.STUDIO3D))
    import kode_aman
    return kode_aman.periksa(kode)


def rapikan_tokoh(ans: dict, cid: str | None = None) -> dict:
    """Jawaban perancang tokoh -> isi berkas tokoh yang aman dipakai mesin (angka dibatasi, pilihan diperiksa, kode
    pahatan lolos pemeriksa keamanan). Melempar ValueError kalau kode pahatannya melanggar aturan."""
    spec = {"id": B._slug(cid or ans.get("id") or ans.get("nama") or "tokoh"),
            "nama": str(ans.get("nama") or "").strip()[:80], "deskripsi": str(ans.get("deskripsi") or "").strip()[:600],
            "usia": ans.get("usia") if ans.get("usia") in catalog.USIA else "dewasa",
            "badan": ans.get("badan") if ans.get("badan") in catalog.BADAN else "sedang",
            "tinggi": _angka(ans.get("tinggi"), 0.8, 1.2)}
    spec["kulit"] = ans.get("kulit") if HEX_RE.fullmatch(str(ans.get("kulit") or "")) else "#d9a27a"

    def warna(v, bawaan):
        return v if HEX_RE.fullmatch(str(v or "")) else bawaan

    r = ans.get("rambut") if isinstance(ans.get("rambut"), dict) else {}
    spec["rambut"] = {"model": r.get("model") if r.get("model") in catalog.RAMBUT else "pendek",
                      "warna": warna(r.get("warna"), "#2b1d16")}
    h = ans.get("penutup_kepala") if isinstance(ans.get("penutup_kepala"), dict) else {}
    spec["penutup_kepala"] = {"model": h.get("model") if h.get("model") in catalog.PENUTUP_KEPALA else "tidak_ada",
                              "warna": warna(h.get("warna"), "#1c1c1f")}
    b = ans.get("baju") if isinstance(ans.get("baju"), dict) else {}
    spec["baju"] = {"warna": warna(b.get("warna"), "#3f7fbf"),
                    "lengan": b.get("lengan") if b.get("lengan") in catalog.LENGAN else "pendek",
                    "motif": b.get("motif") if b.get("motif") in catalog.MOTIF else "polos", "kancing": bool(b.get("kancing"))}
    spec["aksesori"] = [a for a in ans.get("aksesori") or [] if a in catalog.AKSESORI][:3]
    w = ans.get("bawahan") if isinstance(ans.get("bawahan"), dict) else {}
    spec["bawahan"] = {"model": w.get("model") if w.get("model") in catalog.BAWAHAN else "celana",
                       "warna": warna(w.get("warna"), "#3b4252")}
    spec["sepatu"] = warna(ans.get("sepatu"), "#3a3a3a")
    f = ans.get("wajah") if isinstance(ans.get("wajah"), dict) else {}
    spec["wajah"] = {k: bool(f.get(k)) for k in ("kumis", "jenggot", "kacamata", "pipi_merah")}
    # --- isian tokoh luwes
    bt = ans.get("bentuk") if isinstance(ans.get("bentuk"), dict) else {}
    spec["bentuk"] = {"kepala": bt.get("kepala") if bt.get("kepala") in catalog.KEPALA_BENTUK else "lonjong",
                      **{k: _angka(bt.get(k), lo, hi) for k, (lo, hi, _ket) in catalog.BENTUK_ANGKA.items()}}
    m = ans.get("mata") if isinstance(ans.get("mata"), dict) else {}
    spec["mata"] = {"gaya": m.get("gaya") if m.get("gaya") in catalog.MATA_GAYA else "titik",
                    "warna": warna(m.get("warna"), "#4a3526"), "ukuran": _angka(m.get("ukuran"), 0.6, 1.7)}
    spec["hidung"] = ans.get("hidung") if ans.get("hidung") in catalog.HIDUNG_BENTUK else "kecil"
    spec["telinga"] = ans.get("telinga") if ans.get("telinga") in catalog.TELINGA_BENTUK else "biasa"
    spec["sembunyi"] = [x for x in dict.fromkeys(ans.get("sembunyi") or []) if x in catalog.SEMBUNYI]
    g = ans.get("gerak") if isinstance(ans.get("gerak"), dict) else {}
    spec["gerak"] = {k: _angka(g.get(k), lo, hi, d) for k, (lo, hi, d, _ket) in catalog.GERAK_TOKOH.items()}
    ph = ans.get("pahatan")
    kode = str((ph.get("kode") if isinstance(ph, dict) else ph) or "").replace("\r\n", "\n").strip()
    if kode:
        bad = _periksa_kode(kode)
        if bad:
            raise ValueError("; ".join(bad))
        spec["pahatan"] = {"kode": kode + "\n"}
    return spec


def _untuk_claude(spec: dict) -> str:
    """Rancangan tokoh dalam bentuk yang dijawab Claude (`pahatan` = teks kode, tanpa catatan halaman Aset)."""
    d = {k: v for k, v in spec.items() if k in TOKOH_SCHEMA["properties"]}
    d["pahatan"] = (spec.get("pahatan") or {}).get("kode", "") if isinstance(spec.get("pahatan"), dict) else ""
    for k in ("bentuk", "mata", "gerak", "sembunyi", "hidung", "telinga"):   # tokoh lama yang diambil ke halaman Aset
        d.setdefault(k, rapikan_tokoh({})[k])
    return json.dumps(d, ensure_ascii=False, indent=1)


def _tanya_tokoh(ask: str, cid: str, images=None, schema=None) -> tuple[dict, list[str]]:
    """(rancangan tokoh, ringkasan perubahan). Kode pahatan yang melanggar aturan dikembalikan sekali untuk diperbaiki."""
    from agents import script_agent
    schema = schema or TOKOH_SCHEMA
    ans = script_agent.ask(ask, schema, TOKOH_SYSTEM, images=images)
    try:
        return rapikan_tokoh(ans, cid), _ringkasan(ans)
    except ValueError as e:
        ans = script_agent.ask(f"{ask}\n\nYour previous `pahatan` program was REJECTED by the safety check: {e}. Rewrite it "
                               "within the rules (no import, while, try, class, with, underscore names).\n\nPrevious "
                               f"program:\n{ans.get('pahatan')}", schema, TOKOH_SYSTEM, images=images)
        try:
            return rapikan_tokoh(ans, cid), _ringkasan(ans)
        except ValueError as e2:
            raise RuntimeError(f"Kode pahatan tokoh ditolak pemeriksa keamanan: {e2}") from e2


def _ringkasan(ans: dict) -> list[str]:
    return [str(x).strip()[:300] for x in ans.get("ringkasan") or [] if str(x).strip()][:6]


def _tanya_benda(ask: str, pid: str, images=None, schema=None, system: str | None = None) -> tuple[dict, list[str]]:
    from agents import script_agent
    schema = schema or B.PROP2_SCHEMA
    system = system or B.PROP2_SYSTEM
    waktu = 900 if system is B.PROP2_SYSTEM else 1500      # aset realistis: kodenya lebih panjang

    def rapi(ans):
        spec = B._clean_kode(ans, pid)
        if HEX_RE.fullmatch(str(ans.get("latar") or "")):   # aset realistis: warna latar studio pilihan perancang
            spec["latar"] = ans["latar"]
        return spec, _ringkasan(ans)

    ans = script_agent.ask(ask, schema, system, images=images, timeout=waktu)
    try:
        return rapi(ans)
    except ValueError as e:
        ans = script_agent.ask(f"{ask}\n\nYour previous program was REJECTED by the safety check: {e}. Rewrite it within "
                               f"the rules (no import, while, try, class, with, underscore names).\n\nPrevious "
                               f"program:\n{ans.get('kode')}", schema, system, images=images, timeout=waktu)
        try:
            return rapi(ans)
        except ValueError as e2:
            raise RuntimeError(f"Kode rancangan benda ditolak pemeriksa keamanan: {e2}") from e2


# ------------------------------------------------------------------ adegan pameran
def adegan_tokoh(spec: dict, detik: float = 4.0, aksi: list | None = None, putar: tuple = (-150, 0)) -> dict:
    """Adegan pameran tokoh: kamera mengitarinya. aksi = [] berdiri tenang (untuk diperiksa Claude)."""
    cid = spec["id"]
    return {
        "id": f"aset_{cid}", "fps": 24, "durasi": detik, "resolusi": [1080, 1920], "benih": 3,
        "lokasi": {"tanah": "rumput", "waktu": "pagi", "kabut": 0.4, "hiasan": False},
        "properti": [{"jenis": "bukit", "di": [[-60, 170], [90, 190]]}],
        "tokoh": [{"id": cid, "karakter": cid, "_spec": spec, "posisi": [0, 0], "hadap": 0, "aksi": aksi or []}],
        "kamera": [{"mulai": 0, "selesai": detik, "jenis": "putar", "target": [cid], "jarak": 3.3, "sudut": putar[0],
                    "sudut_akhir": putar[1], "tinggi": 1.0, "lensa": 40, "blur": 0, "goyang": 0}],
    }


def aksi_pratinjau(coba: str = "") -> tuple[list[dict], float]:
    """Urutan aksi klip pratinjau tokoh: menyapa, berjalan, berbalik, bicara, lalu satu aksi pilihan pengguna."""
    coba = coba if coba in AKSI_COBA else "tepuk_tangan"
    aksi = [{"jenis": "lambai", "mulai": 0.3, "selesai": 1.7},
            {"jenis": "jalan", "ke": [0, -2.2], "mulai": 1.9, "selesai": 3.7},
            {"jenis": "bicara", "mulai": 3.9, "selesai": 5.5},
            {"jenis": coba, "mulai": 5.6, "selesai": 7.6}]
    return aksi, 8.0


def adegan_benda(nama: str, spec: dict, frames: int = 96, keliling: bool = False) -> dict:
    """Adegan pameran benda (seperti blender_agent.prop_scene); keliling=True = kamera mengitari penuh 360 derajat
    untuk klip pratinjau. nama = nama berkas bendanya di props/ (berkas calon atau id aslinya)."""
    scene = B.prop_scene(nama, spec, frames)
    scene["_catat_sendi"] = True
    atur = spec.get("atur") if isinstance(spec.get("atur"), dict) else {}
    if JALAN_RE.search(spec.get("kode") or "") and not atur.get("diam"):
        # beroda / berkaki: digerakkan pelan ke arah depannya (+X), jadi roda terlihat berputar & kaki melangkah
        w, _h = B.prop_size(spec)
        d = min(1.2, max(0.3, w * 0.25))
        item = scene["properti"][0]
        item["di"] = [[-d, 0]]
        item["aksi"] = [{"jenis": "gerak", "ke": [d, 0, 0], "mulai": 0.0, "selesai": frames / 24, "halus": False}]
    if keliling:
        cam = scene["kamera"][0]
        cam["sudut"], cam["sudut_akhir"] = -180, 180
    return scene


# ------------------------------------------------------------------ render & ukur
def _galat(lines: list[str]) -> str:
    return next((ln.split("KODE_GALAT", 1)[1].split(":", 1)[1].strip() for ln in lines if "KODE_GALAT" in ln), "")


def _tulis_calon(spec: dict) -> str:
    """Tulis rancangan benda ke berkas sementara di props/ (id di dalamnya tetap id aslinya, supaya bentuk acaknya
    sama dengan yang nanti disimpan). Mengembalikan nama berkasnya (tanpa .json)."""
    nama = CALON + spec["id"]
    B.PROP_DIR.mkdir(parents=True, exist_ok=True)
    (B.PROP_DIR / f"{nama}.json").write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return nama


def buang_calon(pid: str = "") -> None:
    for p in B.PROP_DIR.glob(f"{CALON}{pid or '*'}.json"):
        p.unlink(missing_ok=True)


def _sendi(out_dir: Path) -> list[dict]:
    try:
        rows = json.loads((out_dir / "sendi.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [{"id": str(r.get("id")), "jenis": str(r.get("jenis"))} for r in rows if isinstance(r, dict) and r.get("id")]


def lihat_benda(spec: dict, out_dir: Path) -> dict:
    """Render tiga gambar benda (depan-kiri, depan, depan-kanan) + ukur. Mengembalikan {"gambar", "ukur", "galat",
    "sendi", "berat"}; ukuran hasil ukur mesin dituliskan ke spec ("lebar", "tinggi")."""
    nama = _tulis_calon(spec)
    lines: list[str] = []
    (out_dir / "sendi.json").unlink(missing_ok=True)
    realis = bool(spec.get("realis"))
    keliling = realis and any(k in SISI for k in (spec.get("gambar") or {}))
    try:
        if keliling:      # depan, kanan, belakang, kiri (kamera mengitari penuh; sudutnya melaju lembut)
            res = B.render(adegan_studio(nama, spec, mesin="cycles", sampel=48, sudut=(-180, 180)), out_dir,
                           preview=True, stills=[1, 32, 49, 66], log=lines.append)
            g = list(res["images"])
            if len(g) == 4:
                res["images"] = [g[2], g[3], g[0], g[1]]
            if "atas" in spec["gambar"]:
                sc2 = adegan_studio(nama, spec, mesin="cycles", sampel=48, sudut=(0, 0))
                cam = sc2["kamera"][0]
                cam["tinggi"] = cam["lihat_tinggi"] + 0.95 * cam["jarak"]
                atas = B.render(sc2, out_dir / "atas", preview=True, stills=[48], log=lines.append)
                res["images"] = list(res["images"]) + list(atas["images"])
        elif realis:
            res = B.render(adegan_studio(nama, spec, mesin="cycles", sampel=48), out_dir, preview=True,
                           stills=[1, 48, 96], log=lines.append)
        else:
            res = B.render(adegan_benda(nama, spec), out_dir, preview=True, stills=[1, 48, 96], log=lines.append)
    finally:
        buang_calon(spec["id"])
    m = next((re.search(r"lebar ([\d.]+) dalam ([\d.]+) tinggi ([\d.]+) alas_z (-?[\d.]+) m, (\d+) bagian, (\d+) titik", ln)
              for ln in lines if "UKURAN" in ln), None)
    ukur, berat = "", False
    if m:
        w, d, h, z0 = (float(v) for v in m.groups()[:4])
        spec["lebar"], spec["tinggi"] = round(max(w, d), 3), round(h, 3)
        if realis:
            spec["tapak"] = [round(w, 3), round(d, 3)]     # lebar X dan dalam Y: untuk membingkai foto studionya
        ukur = (f"Measured: {w:.2f} m along X, {d:.2f} m along Y, top at z = {h:.2f} m, lowest point at z = {z0:.2f} m; "
                f"{m[5]} parts, {int(m[6]):,} points. ")
        batas = (REALIS_TITIK_SUSUNAN if "K.pakai" in (spec.get("kode") or "") else REALIS_TITIK) if realis else 120000
        berat = int(m[6]) > batas * 1.25
        if berat:
            ukur += (f"That is TOO HEAVY: bring it under {batas:,} points (fewer .halus levels on small pieces, coarser "
                     "K.lebur, lower segi) without losing the look. ")
    pipet = list(dict.fromkeys(ln.split("PIPET", 1)[1].strip() for ln in lines if "PIPET " in ln))[:30]
    if pipet:
        ukur += ("Colours your program measured from the client's picture with K.warna_acuan (name (x, y) ambil = "
                 "result): " + "; ".join(pipet) + ". ")
    out = {"gambar": res["images"], "ukur": ukur, "galat": _galat(lines), "sendi": _sendi(out_dir), "berat": berat}
    if keliling:
        out["keliling"] = True
    return out


def lihat_tokoh(spec: dict, out_dir: Path) -> dict:
    """Render tiga gambar tokoh berdiri (belakang-kiri, depan-kiri, depan). {"gambar", "ukur", "galat"}."""
    lines: list[str] = []
    res = B.render(adegan_tokoh(spec), out_dir, preview=True, stills=[1, 58, 96], log=lines.append)
    m = next((re.search(r"puncak pahatan ([\d.]+) m, (\d+) bagian, (\d+) titik", ln) for ln in lines if "UKURAN_TOKOH" in ln), None)
    ukur = ""
    if m:
        ukur = f"Sculpted parts: {m[2]} parts, {int(m[3]):,} points, highest point at z = {float(m[1]):.2f} m. "
        if int(m[3]) > TOKOH_TITIK * 1.5:
            ukur += f"That is TOO HEAVY: bring the sculpt under {TOKOH_TITIK:,} points. "
    return {"gambar": res["images"], "ukur": ukur, "galat": _galat(lines)}


def _galat_teks(err: str) -> str:
    return (f"IT FAILED while running: {err}. Everything after that line is missing from the images. Fix the error "
            "first. ") if err else ""


# ------------------------------------------------------------------ merancang
def _ask_benda(prompt: str, mode: str, gerakan: str) -> str:
    ask = f"Object to build: {prompt.strip()}"
    if mode == "diam":
        return ask + DIAM
    ask += BERGERAK
    return ask + (GERAKAN.format(teks=gerakan.strip()) if gerakan.strip() else "")


def rancang_benda(prompt: str, pid: str, mode: str, gerakan: str, out_dir: Path, log=print, tahap=None,
                  realis: bool = False, acuan: dict | None = None, tambahan: str = "", putaran_maks: int | None = None) -> dict:
    """Claude merancang benda baru dari prompt. mode = "diam" | "bergerak"; gerakan = keterangan gerak dari pengguna.
    realis=True = aset REALISTIS untuk foto studio (aturan, bahan dan pemeriksaan tersendiri); acuan = gambar acuan
    pengguna (lihat siapkan_acuan), tambahan = keterangan tambahan untuk perancang (mis. daftar aset yang boleh
    dipakai K.pakai). Mengembalikan {"spec", "sendi"}; spec belum disimpan ke pustaka."""
    if realis:
        return _rancang_realis(prompt, pid, mode, gerakan, out_dir, log, tahap, acuan, tambahan, putaran_maks)
    tahap = tahap or (lambda *_a: None)
    ask = _ask_benda(prompt, mode, gerakan)
    tahap(0.05, "Claude merancang bendanya ...")
    spec, _r = _tanya_benda(ask, pid)
    baik, sendi = None, []
    putaran, n = (PUTARAN if B.find_blender() else 0), 0
    while n < putaran:
        n += 1
        tahap(0.3 + 0.3 * (n - 1), f"Blender merender rancangan (putaran {n}) ...")
        try:
            lihat = lihat_benda(spec, out_dir)
        except Exception as e:   # noqa: BLE001 - koreksi hanya bonus; rancangan terakhir tetap dipakai
            log(f"WARNING pemeriksaan visual benda dilewati: {str(e).strip().splitlines()[-1][:200]}")
            break
        if not lihat["galat"]:
            baik, sendi = copy.deepcopy(spec), lihat["sendi"]
        tahap(0.45 + 0.3 * (n - 1), "Claude melihat hasilnya dan memperbaiki ...")
        try:
            spec, _r = _tanya_benda(BENDA_LIHAT.format(
                ask=ask, kode=spec["kode"], ukur=lihat["ukur"], galat=_galat_teks(lihat["galat"]),
                sendi=LIHAT_DIAM if mode == "diam" else LIHAT_GERAK), pid, images=lihat["gambar"])
        except Exception as e:   # noqa: BLE001
            log(f"WARNING perbaikan benda dilewati: {str(e).strip().splitlines()[0][:200]}")
            break
        if lihat["galat"] and n == putaran and putaran < PUTARAN + 2:
            putaran += 1      # kode yang tadi gagal: perbaikannya harus ikut dilihat sekali lagi
    return _akhir_benda(spec, baik, sendi, out_dir, log)


def _akhir_benda(spec: dict, baik: dict | None, sendi: list, out_dir: Path, log) -> dict:
    """Ukur rancangan akhir; kalau gagal dijalankan, rancangan terakhir yang utuh dipakai."""
    if not B.find_blender():
        return {"spec": spec, "sendi": sendi}
    try:
        lihat = lihat_benda(spec, out_dir)
    except Exception as e:   # noqa: BLE001
        if baik is None:
            raise
        log(f"WARNING rancangan akhir tidak bisa dirender ({str(e).strip().splitlines()[-1][:160]}); rancangan "
            "sebelumnya dipakai")
        return {"spec": baik, "sendi": sendi}
    if lihat["galat"]:
        if baik is not None:
            log("INFO perbaikan terakhir gagal dijalankan, rancangan sebelumnya dipakai")
            return {"spec": baik, "sendi": sendi}
        log(f"WARNING kode rancangan masih gagal sebagian: {lihat['galat'][:200]}")
    return {"spec": spec, "sendi": lihat["sendi"]}


def ubah_benda(lama: dict, catatan: str, mode: str, gerakan: str, out_dir: Path, log=print, tahap=None) -> dict:
    """Ubah benda yang sudah ada menurut catatan pengguna. Mengembalikan {"spec", "sendi", "ringkasan"}."""
    tahap = tahap or (lambda *_a: None)
    prompt = (lama.get("studio") or {}).get("prompt") or lama.get("deskripsi") or lama["id"].replace("_", " ")
    ask = _ask_benda(prompt, mode, gerakan)
    dasar = {k: lama[k] for k in ("id", "nama", "deskripsi", "versi", "kode", "lebar", "tinggi", "warna_v") + REALIS_KUNCI
             if k in lama}
    acuan = acuan_benda(lama) if dasar.get("realis") else None
    if acuan and not acuan.get("tempel", True):
        dasar["lihat_acuan"] = acuan["nama"]      # gambar acuan yang hanya dilihat (bagian susunan): ikut tersimpan
    tahap(0.05, "Blender merender benda saat ini ...")
    lihat = lihat_benda(dasar, out_dir)
    tahap(0.3, "Claude mengubah rancangannya ...")
    if dasar.get("realis"):
        tambah = str((lama.get("studio") or {}).get("tambahan") or "")
        teks = BENDA_UBAH.format(ask=_ask_realis(prompt, mode, gerakan, acuan, tambah), catatan=catatan.strip(),
                                 kode=dasar["kode"], ukur=lihat["ukur"])
        if lihat.get("keliling"):     # benda berfoto banyak sisi dirender dari keempat sisinya
            teks = teks.replace(UBAH_TIGA, UBAH_KELILING.format(
                atas=", and the fifth from above" if len(lihat["gambar"]) > 4 else ""))
        spec, ringkasan = _tanya_benda(
            teks + ((UBAH_ACUAN_SISI if acuan.get("sisi") else UBAH_ACUAN) if acuan else ""),
            lama["id"], images=list(lihat["gambar"]) + _gambar_acuan(acuan),
            schema=REALIS_UBAH_SCHEMA, system=REALIS_SYSTEM)
        _bawa_realis(spec, dasar)
    else:
        spec, ringkasan = _tanya_benda(BENDA_UBAH.format(ask=ask, catatan=catatan.strip(), kode=dasar["kode"],
                                                         ukur=lihat["ukur"]),
                                       lama["id"], images=lihat["gambar"], schema=BENDA_UBAH_SCHEMA)
    tahap(0.7, "Blender merender hasil perubahannya ...")
    hasil = _akhir_benda(spec, dasar, lihat["sendi"], out_dir, log)
    if hasil["spec"] is dasar:
        ringkasan = ["Perubahan gagal dijalankan mesin, jadi rancangan sebelumnya dipertahankan."] + ringkasan
    return dict(hasil, ringkasan=ringkasan)


def rancang_tokoh(prompt: str, cid: str, out_dir: Path, log=print, tahap=None) -> dict:
    """Claude merancang tokoh luwes baru dari prompt. Mengembalikan {"spec"}; belum disimpan ke pustaka."""
    tahap = tahap or (lambda *_a: None)
    ask = f"Character request: {prompt.strip()}"
    tahap(0.05, "Claude merancang tokohnya ...")
    spec, _r = _tanya_tokoh(ask, cid)
    baik = None
    putaran, n = (PUTARAN if B.find_blender() else 0), 0
    while n < putaran:
        n += 1
        tahap(0.3 + 0.3 * (n - 1), f"Blender merender tokoh (putaran {n}) ...")
        try:
            lihat = lihat_tokoh(spec, out_dir)
        except Exception as e:   # noqa: BLE001
            log(f"WARNING pemeriksaan visual tokoh dilewati: {str(e).strip().splitlines()[-1][:200]}")
            break
        if not lihat["galat"]:
            baik = copy.deepcopy(spec)
        tahap(0.45 + 0.3 * (n - 1), "Claude melihat hasilnya dan memperbaiki ...")
        try:
            spec, _r = _tanya_tokoh(TOKOH_LIHAT.format(ask=ask, spec=_untuk_claude(spec), ukur=lihat["ukur"],
                                                       galat=_galat_teks(lihat["galat"])), cid, images=lihat["gambar"])
        except Exception as e:   # noqa: BLE001
            log(f"WARNING perbaikan tokoh dilewati: {str(e).strip().splitlines()[0][:200]}")
            break
        if lihat["galat"] and n == putaran and putaran < PUTARAN + 2:
            putaran += 1
    return {"spec": _akhir_tokoh(spec, baik, out_dir, log)}


def _akhir_tokoh(spec: dict, baik: dict | None, out_dir: Path, log) -> dict:
    if not B.find_blender() or not spec.get("pahatan"):
        return spec
    try:
        lihat = lihat_tokoh(spec, out_dir)
    except Exception as e:   # noqa: BLE001
        if baik is None:
            raise
        log(f"WARNING rancangan akhir tidak bisa dirender ({str(e).strip().splitlines()[-1][:160]}); rancangan "
            "sebelumnya dipakai")
        return baik
    if lihat["galat"]:
        if baik is not None:
            log("INFO perbaikan terakhir gagal dijalankan, rancangan sebelumnya dipakai")
            return baik
        log(f"WARNING kode pahatan masih gagal sebagian: {lihat['galat'][:200]}")
    return spec


def ubah_tokoh(lama: dict, catatan: str, out_dir: Path, log=print, tahap=None) -> dict:
    """Ubah tokoh yang sudah ada menurut catatan pengguna. Mengembalikan {"spec", "ringkasan"}."""
    tahap = tahap or (lambda *_a: None)
    prompt = (lama.get("studio") or {}).get("prompt") or lama.get("deskripsi") or lama.get("nama") or lama["id"]
    ask = f"Character request: {prompt.strip()}"
    dasar = {k: v for k, v in lama.items() if k != "studio"}
    tahap(0.05, "Blender merender tokoh saat ini ...")
    lihat = lihat_tokoh(dasar, out_dir)
    tahap(0.3, "Claude mengubah rancangannya ...")
    spec, ringkasan = _tanya_tokoh(TOKOH_UBAH.format(ask=ask, catatan=catatan.strip(), spec=_untuk_claude(dasar)),
                                   lama["id"], images=lihat["gambar"], schema=TOKOH_UBAH_SCHEMA)
    for k in ("kelamin", "ras"):   # isian gaya realistis milik tokoh lama ikut dibawa
        if lama.get(k):
            spec[k] = lama[k]
    tahap(0.7, "Blender merender hasil perubahannya ...")
    akhir = _akhir_tokoh(spec, dasar, out_dir, log)
    if akhir is dasar:
        ringkasan = ["Perubahan gagal dijalankan mesin, jadi rancangan sebelumnya dipertahankan."] + ringkasan
    return {"spec": akhir, "ringkasan": ringkasan}


# ------------------------------------------------------------------ klip pratinjau
def pratinjau(jenis: str, spec: dict, out_dir: Path, coba: str = "", log=print, progress=None) -> dict:
    """Render klip pratinjau aset (kamera mengitarinya; benda bergerak & tokoh beraksi) + gambar sampulnya.
    Mengembalikan {"video": Path, "sampul": Path | None, "sendi": [...], "galat": str}."""
    lines: list[str] = []

    def catat(line):
        lines.append(line)
        if line.startswith("WARNING") and "KODE_GALAT" not in line:
            log(line)

    if jenis == "tokoh":
        aksi, detik = aksi_pratinjau(coba)
        # kamera mengitari dari kiri-belakang ke kanan-belakang: semua sisi tokoh terlihat
        scene = adegan_tokoh({k: v for k, v in spec.items() if k != "studio"}, detik, aksi, (-135, 135))
        res = B.render(scene, out_dir, preview=True, progress=progress, log=catat)
        sendi = []
    elif spec.get("realis"):
        (out_dir / "sendi.json").unlink(missing_ok=True)
        res = B.render(adegan_studio(spec["id"], spec, 120, keliling=True), out_dir, preview=True, progress=progress,
                       log=catat)
        sendi = _sendi(out_dir)
    else:
        (out_dir / "sendi.json").unlink(missing_ok=True)
        res = B.render(adegan_benda(spec["id"], spec, 120, keliling=True), out_dir, preview=True, progress=progress,
                       log=catat)
        sendi = _sendi(out_dir)
    video = out_dir / "putar.mp4"
    shutil.move(str(res["video"]), str(video))
    shutil.rmtree(out_dir / "frames", ignore_errors=True)
    sampul = out_dir / "lihat.jpg"
    try:
        subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-ss", "0.6" if jenis == "tokoh" else "1.6", "-i", str(video),
                        "-frames:v", "1", "-q:v", "3", str(sampul)], check=True, creationflags=B.NO_WINDOW, timeout=60)
    except (OSError, subprocess.SubprocessError):
        sampul = None
    foto = None
    if jenis != "tokoh" and spec.get("realis"):
        try:
            foto = foto_studio(spec, out_dir, log=catat, progress=progress)
        except Exception as e:   # noqa: BLE001 - tanpa foto studio, klip pratinjaunya tetap ada
            log(f"WARNING foto studio gagal dibuat: {str(e).strip().splitlines()[-1][:200]}")
    if foto and sisi_benda(spec.get("gambar")):    # produk berfoto banyak sisi: putarannya mulai dari belakang, jadi
        try:                                       # sampulnya diambil dari foto studio (tampak depan)
            from PIL import Image
            with Image.open(foto) as im:
                im = im.convert("RGB")
                im.thumbnail((540, 960))
                im.save(out_dir / "lihat.jpg", "JPEG", quality=88)
            sampul = out_dir / "lihat.jpg"
        except OSError:
            pass
    return {"video": video, "sampul": sampul if sampul and sampul.exists() else None, "sendi": sendi,
            "galat": _galat(lines), "foto": foto}


# ====================================================================== ASET REALISTIS (2.27)
# Aset untuk FOTO PRODUK: dirancang dengan aturan realisme (bentuk tak sempurna, bahan tembus cahaya, lapisan bening),
# boleh menempel gambar milik pengguna apa adanya (K.gambar: desain kemasan, label), boleh menyusun aset lain
# (K.pakai), diperiksa Claude dari render studio (Cycles), dan difoto di studio (latar polos + lampu studio).
REALIS_TITIK = 250000            # batas titik satu aset realistis
REALIS_TITIK_SUSUNAN = 2400000   # batas titik benda yang menyusun aset lain (K.pakai)
REALIS_PUTARAN = 2               # berapa kali Claude melihat hasil render studio lalu memperbaikinya
REALIS_KUNCI = ("realis", "latar", "gambar", "rasio", "tapak", "lihat_acuan")     # isian berkas benda milik aset realistis
ACUAN_EKSTENSI = {".png": "png", ".jpg": "jpg", ".jpeg": "jpg", ".webp": "webp"}
ACUAN_MAKS = 25 * 1024 * 1024
ACUAN_SISI = 8192                # sisi terpanjang gambar acuan (px)
# foto sisi LAIN produk (2.28); gambar acuan utamanya = sisi depan. Nama ini juga nama gambarnya di berkas benda.
SISI = {"belakang": "Belakang", "kiri": "Samping kiri", "kanan": "Samping kanan", "atas": "Atas", "bawah": "Bawah"}
SISI_INGGRIS = {"belakang": "the BACK of the product", "kiri": "its LEFT side (the side at the viewer's left when the front faces the viewer)", "kanan": "its RIGHT side (at the viewer's right)", "atas": "its TOP, seen from above", "bawah": "its BOTTOM, seen from below"}
BAHAN_REALIS = (
    "karton (printed and laminated packaging board), plastik_kilap (glossy plastic), emas_kilap (polished metal: give "
    "it the metal's own colour, e.g. #d4af6a for gold), logam_sikat (brushed metal), kristal (real glass: it "
    "refracts), air_jernih (clear water: drops, splashes, a clear liquid), gel (translucent wet pulp: aloe vera "
    "flesh, jelly, a peeled grape), daun_segar (fresh leaf: light shines through), buah_segar (fresh fruit skin or "
    "flesh with a soft glow under the surface), buah_basah (wet, sticky, glossy fruit: prunes, dates, raisins), "
    "kulit_kering (dry matte shell: tamarind pod, nut shell, bark, cinnamon), kelopak (flower petal)")
REALIS_ATURAN = """

STUDIO REALISM. This object is a PHOTOREALISTIC asset for product photography: it will be photographed from 30-60 cm
away under soft studio lights by a path tracer, next to a real product, and compared with a real photo. Everything
above still applies, but the bar is a PHOTO, not a film prop:
- TRUE SCALE to the millimetre (a tamarind pod: 0.10-0.14 m long, 0.02 m thick; a prune: 0.035 m; a capsule box:
  about 0.075 x 0.125 x 0.022 m). `lebar` and `tinggi` must be the real size.
- FORM. Nothing in nature is a perfect sphere, cylinder or mirror copy. Bend, bulge, pinch and dent every organic
  piece, and make every sibling different (acak for size, bend, rotation, tint). Hero shapes get segi 48-64 and
  .halus(2); the fine relief you cannot model comes from .derau at TWO scales (a gentle large one and a fine one).
- COLOUR is where most fakes fail. MEASURE, do not guess: when a client picture is attached, read the colours with
  K.warna_acuan (below) instead of inventing hex codes. Then paint how the colour CHANGES across the real thing, the
  way the picture shows it, never one flat colour per piece and never a hard border where nature has a soft one:
    - along a piece (base to tip of a leaf or pod, stem end to far end of a fruit): .gradasi with 3-5 stops,
      e.g. .gradasi([K.warna_acuan(.., ambil="gelap"), K.warna_acuan(..), K.warna_acuan(.., ambil="terang")], sumbu="y")
    - from the centre to the rim (a cut fruit's flesh pale in the middle and reddish near the skin, an aloe slice
      with clear gel and a green rim, a flower's eye): .melingkar([centre, middle, rim], sumbu=<axis across the cut>)
    - creases, pits and wrinkles darker (.lekuk), ridges and worn edges lighter (.tonjol): prunes, bark, pods, skin
    - then two or three noda at different scales, a sisi blush, a few blemishes, and bintik speckles for pores.
  Real colours are rarely pure: K.campur and K.atur_warna derive in-between, lighter, darker, paler tones from the
  measured ones. A cut face is a SEPARATE piece painted with .melingkar; the skin keeps its own colours.
- MATERIALS decide realism. Besides the surfaces listed above you have: __BAHAN_REALIS__.
  Use them: a leaf is daun_segar, a petal kelopak, cut aloe gel, a water drop air_jernih, a prune buah_basah.
- STILL-LIFE details: cut faces showing the inside, a broken piece, a few fallen crumbs, seeds or leaves, tiny water
  drops (small flattened spheres of air_jernih) on fresh things. Pieces REST on the ground or on each other the way
  gravity leaves them: touching, sunk in by half a millimetre, never floating, never deeply intersecting.
- BUDGET: up to 400 registered parts and 250,000 points in total (the engine reports the count). .halus(2) on the
  hero shapes, .halus(1) on repeated pieces, nothing on the tiny ones.
- `latar`: the hex colour of a plain studio backdrop that flatters this object (light and soft, e.g. #e6e1f0; when
  a client picture is attached, the dominant backdrop colour of that picture).

MEASURING COLOURS (whenever a client picture is attached, also when K.gambar is not available):
  K.warna_acuan(x, y, r=0.012, nama="acuan", ambil="tengah")
  returns the "#rrggbb" colour of the client's picture around the point (x, y), read off the coordinate grid
  ((0, 0) = top-left), averaged over a circle of radius r (fraction of the picture). ambil = "tengah" (its typical
  colour), "terang" (its lit side, without the shine), "gelap" (its shadowed side / deepest tone). Aim at a clean
  spot INSIDE the thing (not its outline, not a reflection, not text): take several readings per piece (skin, flesh
  near the skin, flesh in the middle, stone, leaf base, leaf tip) and build the gradients from them. The engine
  reports every reading back to you, so you can check that each point hit what you meant.
  K.campur(a, b, t=0.5)  a colour between two colours       K.atur_warna(c, terang=1.0, jenuh=1.0)  lighter/darker,
  more/less saturated version of a colour (both return "#rrggbb").

CLIENT PICTURES ON THE OBJECT (only when a client picture is attached to the request):
  K.gambar(lebar, tinggi, potong, nama="acuan", segmen=16)
  returns a paper-thin sheet of lebar x tinggi meters that shows a region of the client's picture EXACTLY as it is.
  The sheet stands upright, centred at the origin and facing -Y (the picture's left side is at -X). potong = the
  region in fractions of the picture, (0, 0) = its TOP-LEFT corner: either (x0, y0, x1, y1), or the four corners
  [(x, y) top-left, top-right, bottom-right, bottom-left] of a flat face that was photographed at an angle (it is
  straightened for you). Move it 0.15 mm in front of the surface it belongs to with .geser, rotate it together with
  the body, bend it with .tekuk for a round bottle (segmen 32). Register it with
  K.bagian(sheet, "#ffffff", bahan="karton"); kilap sets its gloss. A sheet can NEVER be mirrored (no .cermin, no
  negative .skala) and cannot go into K.gabung or K.lebur.
  USE IT for every printed face the picture shows: package fronts, labels, logos, screens. Printed text, logos and
  artwork are NEVER rebuilt from shapes and colours. Give the sheet the same aspect ratio as the region, cut the
  region 2-3 pixels INSIDE the face so that no background shows, and make the sheet 0.5 mm smaller than the face.
  Faces the picture does not show get the package's plain base colour (never invented text).

OTHER LIBRARY ASSETS INSIDE THIS OBJECT (only when the request lists assets you may place):
  K.pakai(id, x=0, y=0, z=0, putar=0, skala=1.0)
  places that finished asset with its base centre at (x, y, z). putar = degrees around Z, or (rx, ry, rz) to lay it
  down or tilt it. It returns its size (dx, dy, dz) before rotation. The asset appears exactly as it was made; you
  cannot edit it, only place it (several copies with different putar and skala are fine). Build the rest (plinths,
  trays, backdrop pieces, extra leaves, water drops) with the toolkit as usual."""
REALIS_SYSTEM = B.PROP2_SYSTEM + REALIS_ATURAN.replace("__BAHAN_REALIS__", BAHAN_REALIS)
REALIS_SCHEMA = copy.deepcopy(B.PROP2_SCHEMA)
REALIS_SCHEMA["properties"]["latar"] = HEX
REALIS_SCHEMA["required"] = list(REALIS_SCHEMA["properties"])
REALIS_UBAH_SCHEMA = copy.deepcopy(REALIS_SCHEMA)
REALIS_UBAH_SCHEMA["properties"]["ringkasan"] = {"type": "array", "items": STR}
REALIS_UBAH_SCHEMA["required"] = list(REALIS_UBAH_SCHEMA["properties"])
ACUAN_TEKS = ("\nCLIENT PICTURE: the client's picture `acuan` ({w} x {h} px) is attached as the FIRST image, and again as "
              "the SECOND image with a coordinate grid drawn over it (a line every 0.05, labelled every 0.1; x runs "
              "left to right and y top to bottom, both from 0 to 1). Build the object the way it looks THERE: same "
              "shape, proportions, colours and materials. The picture may show other things as well: build only "
              "what the request names. Read the coordinates for K.gambar off the grid.")
ACUAN_LIHAT = ("\nCLIENT PICTURE: the client's picture ({w} x {h} px) is attached as the FIRST image, and again as the "
               "SECOND image with a coordinate grid drawn over it. It shows a whole arrangement; build ONLY the object "
               "the request names, the way it looks there (shape, proportions, colours, materials). The picture is a "
               "visual reference only: K.gambar is NOT available for this object, but K.warna_acuan IS: measure the "
               "colours of this object from the picture.")
UBAH_ACUAN = "\nThe last two images are the client's picture and the same picture with the coordinate grid."
UBAH_TIGA = "The images show the current object from the front-left, the front and the front-right."
UBAH_KELILING = ("The first four images show the current object from the front, the right side, the back and the "
                 "left side{atas}.")
UBAH_ACUAN_SISI = ("\nThe last images are the client's pictures in the order listed above (each one plain, then with "
                   "the coordinate grid).")
SISI_TEKS = """
MORE CLIENT PICTURES of the SAME product, photographed from its other sides. After the first picture (the FRONT, named
`acuan`) each of them is attached twice in the same way (plain, then with the coordinate grid), in this order:
{daftar}
Build ONE product that is right from every photographed side:
- Read its true proportions (width : height : depth) from the pictures TOGETHER: the side and top pictures show its
  depth, which the front picture cannot show.
- Every photographed side gets its printed face from ITS OWN photo:
    K.gambar(lebar, tinggi, potong, nama="<name>", hadap="<name>")
  returns the sheet already turned to face that side, the right way round (never mirrored): hadap "belakang" faces
  +Y, "kiri" faces -X, "kanan" faces +X, "atas" faces up (the picture's top edge toward the back), "bawah" faces
  down. It is centred at the origin: move it 0.15 mm outside the face it belongs to with .geser (e.g. the back
  sheet of a box D deep: .geser(y=D / 2 + 0.00015), raised to the same height as the front sheet). Give each sheet
  the aspect ratio of its own region, cut 2-3 pixels inside the face.
- Sides the client did not photograph stay plain in the package's base colour."""
LIHAT_KELILING = ("Images 1-4 show the result in the photo studio from the FRONT, the RIGHT side, the BACK and the "
                  "LEFT side{atas}.")
LIHAT_ACUAN_SISI = (" The images after those are the client's pictures in the order listed above (each one plain, "
                    "then with the coordinate grid): the result must match them on EVERY photographed side. Is each "
                    "print on the right face, upright, the right way round, complete?")
REALIS_LIHAT = """{ask}

Your current program:
{kode}

It was run in the engine. {ukur}{galat}
Images 1-3 show the result in the photo studio from the front-left, the front and the front-right.{acuan}
Be a strict product photographer and compare it with a REAL PHOTO of the real thing:
- Shape: true proportions and real size? Still any perfect spheres, straight tubes, identical copies, flat cut-outs?
- Surface: does every material read correctly (wet, waxy, dry, translucent, printed, metal)? Enough colour layers,
  blemishes and fine relief, or does it still look like clean plastic?
- Colour, side by side with the client's picture (when attached): is every part the same hue and brightness? Does
  the colour change across it the same way (skin to flesh, rim to centre, base to tip, ripe cheek, dark creases), or
  are there flat areas and hard borders the real thing does not have? Did each K.warna_acuan reading hit the part you
  meant (the readings are listed above)? Re-measure and repaint what is off.
- Resting: anything floating, sunk in, intersecting, or standing in a way gravity would not allow?
- Client picture sheets (K.gambar): is the print complete and straight, the right way round, without slivers of
  background at the edges and without missing strips? Correct the `potong` corners if not.
- {sendi}
Return the COMPLETE improved program with the same id (return it unchanged only if it already looks photographed)."""
LIHAT_TIGA = "Images 1-3 show the result in the photo studio from the front-left, the front and the front-right."
LIHAT_ACUAN = (" Images 4-5 are the client's picture and the same picture with the coordinate grid: the result must "
               "match what that picture shows.")


def _ask_realis(prompt: str, mode: str, gerakan: str, acuan: dict | None, tambahan: str = "") -> str:
    ask = _ask_benda(prompt, mode, gerakan)
    if acuan:
        ask += (ACUAN_TEKS if acuan.get("tempel", True) else ACUAN_LIHAT).format(w=acuan["w"], h=acuan["h"])
        if acuan.get("sisi") and acuan.get("tempel", True):
            ask += SISI_TEKS.format(daftar="\n".join(
                f"- `{s['sisi']}` ({s['w']} x {s['h']} px): {SISI_INGGRIS[s['sisi']]}" for s in acuan["sisi"]))
    return ask + (("\n" + tambahan.strip()) if tambahan.strip() else "")


def _gambar_acuan(acuan: dict | None) -> list:
    """Gambar klien untuk dilampirkan ke Claude: gambar utama (polos + berkisi), lalu tiap foto sisi (polos + berkisi)."""
    if not acuan:
        return []
    out = [acuan["berkas"], acuan["kisi"]]
    if acuan.get("tempel", True):
        for s in acuan.get("sisi") or []:
            out += [s["berkas"], s["kisi"]]
    return out


def sisi_benda(gambar) -> list[dict]:
    """Foto sisi lain milik benda (dari kunci `gambar` berkasnya atau permintaannya): [{"sisi", "nama", "berkas",
    "kisi", "w", "h"}] menurut urutan SISI; yang berkasnya tidak ada dilewati."""
    out = []
    for sisi in SISI:
        nama = (gambar or {}).get(sisi) if isinstance(gambar, dict) else None
        if not nama or not re.fullmatch(r"[a-z0-9_]{1,40}\.(?:png|jpg|jpeg)", str(nama)):
            continue
        f = B.PROP_DIR / "gambar" / nama
        if not f.is_file():
            continue
        try:
            out.append(dict(_acuan(f), sisi=sisi))
        except (OSError, ValueError):
            continue
    return out


def _bawa_realis(spec: dict, dasar: dict) -> dict:
    """Isian aset realistis yang bukan bagian jawaban Claude ikut dibawa ke rancangan baru."""
    spec["realis"] = True
    if dasar.get("rasio"):
        spec["rasio"] = dasar["rasio"]
    if dasar.get("gambar"):
        spec["gambar"] = copy.deepcopy(dasar["gambar"])
    if dasar.get("lihat_acuan") and not (spec.get("gambar") or {}).get("acuan"):
        spec["lihat_acuan"] = dasar["lihat_acuan"]
    if not spec.get("latar") and dasar.get("latar"):
        spec["latar"] = dasar["latar"]
    return spec


def siapkan_acuan(sumber: Path, pid: str, sisi: str = "") -> dict:
    """Simpan gambar acuan pengguna sebagai gambar milik benda `pid` (props/gambar/<pid>.<ext>, isinya tidak diubah)
    dan buat salinan berkisi koordinat untuk Claude. Mengembalikan {"nama", "berkas", "kisi", "w", "h"}.
    Melempar ValueError kalau berkasnya bukan gambar yang bisa dipakai."""
    from PIL import Image
    sumber = Path(sumber)
    if sumber.suffix.lower() not in ACUAN_EKSTENSI or not sumber.is_file():
        raise ValueError("Gambar acuan harus berkas PNG, JPG atau WebP.")
    if sumber.stat().st_size > ACUAN_MAKS:
        raise ValueError("Gambar acuan terlalu besar (paling besar 25 MB).")
    folder = B.PROP_DIR / "gambar"
    if sisi:          # foto sisi lain produk: <id>__<sisi>.<ext>
        if sisi not in SISI:
            raise ValueError("Sisi foto tidak dikenal.")
        pid = f"{pid}__{sisi}"
    try:
        with Image.open(sumber) as im:
            im.load()
            w, h = im.size
            ext = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}.get(im.format or "")
            if not ext:
                raise ValueError("isinya bukan PNG, JPG atau WebP")
            if min(w, h) < 64:
                raise ValueError("gambarnya terlalu kecil (paling kecil 64 px)")
            if max(w, h) > ACUAN_SISI:
                raise ValueError(f"gambarnya terlalu besar (sisi terpanjang paling besar {ACUAN_SISI} px)")
            folder.mkdir(parents=True, exist_ok=True)
            if ext == "webp":      # Blender tidak selalu bisa membaca WebP: disimpan ulang tanpa mengubah gambarnya
                ext = "png"
                im.save(folder / f"{pid}.png")
            else:
                shutil.copy2(sumber, folder / f"{pid}.{ext}")
    except Exception as e:   # noqa: BLE001 - berkas rusak, bukan gambar, atau terlalu besar untuk dibuka
        raise ValueError(f"Gambar acuan tidak bisa dibuka: {str(e).splitlines()[0][:160]}") from e
    return _acuan(folder / f"{pid}.{ext}")


def _acuan(berkas: Path) -> dict:
    """Keterangan gambar acuan + salinan kecil (untuk Claude) dan salinan berkisi koordinat di sebelahnya."""
    from PIL import Image, ImageDraw
    berkas = Path(berkas)
    sim = B.OUT_DIR / "acuan"
    sim.mkdir(parents=True, exist_ok=True)
    lihat, kisi = sim / (berkas.stem + ".lihat.jpg"), sim / (berkas.stem + ".kisi.jpg")
    with Image.open(berkas) as im:
        w, h = im.size
        if not (lihat.exists() and kisi.exists() and lihat.stat().st_mtime >= berkas.stat().st_mtime):
            kecil = im.convert("RGBA")
            alas = Image.new("RGBA", kecil.size, (255, 255, 255, 255))
            kecil = Image.alpha_composite(alas, kecil).convert("RGB")
            k = min(1.0, 1568.0 / max(w, h))
            if k < 1.0:
                kecil = kecil.resize((max(1, round(w * k)), max(1, round(h * k))), Image.LANCZOS)
            kecil.save(lihat, "JPEG", quality=92)
            g = kecil.copy()
            d = ImageDraw.Draw(g, "RGBA")
            W, H = g.size
            for i in range(1, 20):
                tebal = i % 2 == 0
                col = (255, 0, 0, 150) if tebal else (255, 0, 0, 70)
                x, y = round(W * i / 20), round(H * i / 20)
                d.line([(x, 0), (x, H)], fill=col, width=2 if tebal else 1)
                d.line([(0, y), (W, y)], fill=col, width=2 if tebal else 1)
                if tebal:
                    for xy, teks in (((x + 3, 2), f"x {i / 20:.1f}"), ((x + 3, H - 14), f"{i / 20:.1f}"),
                                     ((2, y + 2), f"y {i / 20:.1f}"), ((W - 30, y + 2), f"{i / 20:.1f}")):
                        d.rectangle([xy[0] - 1, xy[1] - 1, xy[0] + 6 * len(teks) + 2, xy[1] + 11], fill=(255, 255, 255, 200))
                        d.text(xy, teks, fill=(170, 0, 0, 255))
            g.save(kisi, "JPEG", quality=90)
    return {"nama": berkas.name, "berkas": lihat, "kisi": kisi, "w": w, "h": h}


def acuan_benda(spec: dict) -> dict | None:
    """Gambar acuan milik benda ini (dari kunci `gambar` berkasnya), atau None. Bagian susunan (dibuat dari gambar
    yang hanya dilihat): gambar `lihat_acuan`, atau gambar acuan susunan induknya; hasilnya bertanda tempel=False."""
    nama = (spec.get("gambar") or {}).get("acuan") if isinstance(spec.get("gambar"), dict) else None
    if not nama:
        return _acuan_lihat(spec)
    if not re.fullmatch(r"[a-z0-9_]{1,40}\.(?:png|jpg|jpeg)", str(nama)):
        return None
    f = B.PROP_DIR / "gambar" / nama
    if not f.is_file():
        return None
    try:
        a = _acuan(f)
    except (OSError, ValueError):
        return None
    sisi = sisi_benda(spec.get("gambar"))
    if sisi:
        a["sisi"] = sisi
    return a


def _acuan_lihat(spec: dict) -> dict | None:
    """Gambar acuan yang hanya DILIHAT (tidak ditempel): kunci `lihat_acuan`, atau gambar acuan susunan induknya."""
    nama = str(spec.get("lihat_acuan") or "")
    if not nama:
        induk = str((spec.get("studio") or {}).get("induk") or "")
        if re.fullmatch(r"[a-z0-9_]{1,40}", induk):
            try:
                ind = json.loads((B.PROP_DIR / f"{induk}.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                ind = {}
            nama = str(((ind.get("gambar") or {}) if isinstance(ind.get("gambar"), dict) else {}).get("acuan") or "")
    if not re.fullmatch(r"[a-z0-9_]{1,40}\.(?:png|jpg|jpeg)", nama) or not (B.PROP_DIR / "gambar" / nama).is_file():
        return None
    try:
        return dict(_acuan(B.PROP_DIR / "gambar" / nama), tempel=False)
    except (OSError, ValueError):
        return None


def adegan_studio(nama: str, spec: dict, frames: int = 96, keliling: bool = False, mesin: str = "",
                  sampel: int = 0, fokus: float = 0.0, sudut: tuple | None = None) -> dict:
    """Adegan STUDIO FOTO untuk aset realistis: latar polos, lampu studio, kamera lensa panjang mengitari benda.
    mesin="cycles" = pelacak cahaya (foto); bawaan EEVEE (klip pratinjau). nama = berkas bendanya di props/.
    sudut = (awal, akhir) derajat kamera mengitari benda (0 = tepat dari depan); bawaan -32..32, keliling = satu
    putaran penuh (susunan foto produk: hanya berayun di depannya, karena belakangnya bukan untuk dilihat)."""
    lebar, tinggi = B.prop_size(spec)
    susunan = "K.pakai(" in str(spec.get("kode") or "")
    a0, a1 = sudut or ((-40, 40) if susunan else (-180, 180)) if (sudut or keliling) else (-32, 32)
    try:
        w, d = (max(0.01, float(v)) for v in spec["tapak"])
    except (KeyError, TypeError, ValueError):
        w, d = lebar, lebar * 0.7
    lebar_t = dalam_t = 0.0      # lebar dan dalam benda seperti terlihat kamera, terbesar sepanjang ayunannya
    for i in range(13):
        a = math.radians(a0 + (a1 - a0) * i / 12)
        lebar_t = max(lebar_t, w * abs(math.cos(a)) + d * abs(math.sin(a)))
        dalam_t = max(dalam_t, w * abs(math.sin(a)) + d * abs(math.cos(a)))
    try:
        rasio = min(1.8, max(0.6, float(spec.get("rasio"))))
    except (TypeError, ValueError):
        rasio = 1.25 if lebar > 1.25 * tinggi else 0.8
    # (kelipatan 4: klip pratinjau dirender setengah ukuran dan pengode video butuh ukuran genap)
    res = [1352, 4 * round(338 / rasio)] if rasio >= 1 else [4 * round(338 * rasio), 1352]
    # lensa 70 mm, sensor 36 mm di sisi panjang gambar: tangen setengah sudut pandang mendatar / tegak
    h_tan, v_tan = (0.2571, 0.2571 / rasio) if rasio >= 1 else (0.2571 * rasio, 0.2571)
    # kamera sedikit menunduk (dalamnya ikut terlihat tegak) dan bagian terdekat tampak lebih besar: diberi kelonggaran
    jarak = max((tinggi + 0.19 * dalam_t) / (2 * v_tan), lebar_t / (2 * h_tan)) * 1.04 + 0.3 * dalam_t
    naik = 0.2 * jarak
    scene = {
        "id": f"studio_{spec['id']}", "fps": 24, "durasi": frames / 24, "resolusi": res, "benih": 5, "kualitas": "tinggi",
        "lokasi": {"tanah": "studio", "latar": spec.get("latar") or "#e6e1f0", "ukuran": max(lebar, tinggi),
                   "hiasan": False},
        "properti": [{"jenis": nama, "id": nama, "di": [[0, 0]], "putar": 0}], "tokoh": [], "_catat_sendi": True,
        "kamera": [{"mulai": 0, "selesai": frames / 24, "jenis": "putar", "target": [nama], "jarak": jarak,
                    "sudut": a0, "sudut_akhir": a1,
                    "tinggi": tinggi * 0.46 + naik, "lihat_tinggi": tinggi * 0.46, "lensa": 70, "blur": fokus,
                    "goyang": 0}],
    }
    if mesin == "cycles":
        scene["mesin"] = "cycles"
        if sampel:
            scene["sampel_cycles"] = int(sampel)
    return scene


def foto_studio(spec: dict, out_dir: Path, log=print, progress=None, sampel: int = 160) -> Path:
    """FOTO studio aset realistis (Cycles, ukuran penuh) -> out_dir/foto.jpg. Kamera di depan-kiri benda."""
    kerja = out_dir / "foto"
    a = 0 if "K.pakai(" in str(spec.get("kode") or "") else -14     # susunan foto produk: tepat dari depan
    scene = adegan_studio(spec["id"], spec, 96, mesin="cycles", sampel=sampel, fokus=0.0, sudut=(a, a))
    res = B.render(scene, kerja, stills=[48], log=log, progress=progress)
    foto = out_dir / "foto.jpg"
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-i", str(res["images"][0]), "-q:v", "2", str(foto)], check=True,
                   creationflags=B.NO_WINDOW, timeout=120)
    shutil.rmtree(kerja, ignore_errors=True)
    return foto


def _rancang_realis(prompt, pid, mode, gerakan, out_dir, log, tahap, acuan, tambahan, putaran_maks=None) -> dict:
    """Claude merancang aset realistis: rancang -> render studio -> Claude melihat & memperbaiki (REALIS_PUTARAN kali)."""
    tahap = tahap or (lambda *_a: None)
    ask = _ask_realis(prompt, mode, gerakan, acuan, tambahan)
    gbr = _gambar_acuan(acuan)
    dasar = {"realis": True, "gambar": {"acuan": acuan["nama"]} if acuan and acuan.get("tempel", True) else None,
             "rasio": (acuan or {}).get("rasio"),
             "lihat_acuan": acuan["nama"] if acuan and not acuan.get("tempel", True) else None}
    keliling = bool(acuan and acuan.get("tempel", True) and acuan.get("sisi"))
    if keliling:
        dasar["gambar"].update({s["sisi"]: s["nama"] for s in acuan["sisi"]})
    tahap(0.05, "Claude merancang aset realistisnya ...")
    spec, _r = _tanya_benda(ask, pid, images=gbr or None, schema=REALIS_SCHEMA, system=REALIS_SYSTEM)
    _bawa_realis(spec, dasar)
    baik, sendi = None, []
    maks = REALIS_PUTARAN if putaran_maks is None else int(putaran_maks)
    putaran, n = (maks if B.find_blender() else 0), 0
    while n < putaran:
        n += 1
        tahap(0.2 + 0.6 * (n - 1) / max(1, putaran), f"Blender merender rancangan di studio (putaran {n}) ...")
        try:
            lihat = lihat_benda(spec, out_dir)
        except Exception as e:   # noqa: BLE001 - koreksi hanya bonus; rancangan terakhir tetap dipakai
            log(f"WARNING pemeriksaan visual aset dilewati: {str(e).strip().splitlines()[-1][:200]}")
            break
        if not lihat["galat"]:
            baik, sendi = copy.deepcopy(spec), lihat["sendi"]
        tahap(0.2 + 0.6 * (n - 0.5) / max(1, putaran), "Claude melihat hasilnya dan memperbaiki ...")
        try:
            teks = REALIS_LIHAT.format(
                ask=ask, kode=spec["kode"], ukur=lihat["ukur"], galat=_galat_teks(lihat["galat"]),
                acuan=(LIHAT_ACUAN_SISI if keliling else LIHAT_ACUAN) if acuan else "",
                sendi=LIHAT_DIAM if mode == "diam" else LIHAT_GERAK)
            if lihat.get("keliling"):
                teks = teks.replace(LIHAT_TIGA, LIHAT_KELILING.format(
                    atas=", and image 5 from above" if len(lihat["gambar"]) > 4 else ""))
            baru, _r = _tanya_benda(teks, pid, images=list(lihat["gambar"]) + gbr, schema=REALIS_SCHEMA,
                                    system=REALIS_SYSTEM)
            spec = _bawa_realis(baru, spec)
        except Exception as e:   # noqa: BLE001
            log(f"WARNING perbaikan aset dilewati: {str(e).strip().splitlines()[0][:200]}")
            break
        if lihat["galat"] and n == putaran and putaran < maks + 2:
            putaran += 1      # kode yang tadi gagal: perbaikannya harus ikut dilihat sekali lagi
    return _akhir_benda(spec, baik, sendi, out_dir, log)


# ---------------------------------------------------------------------- SUSUNAN: seluruh isi gambar acuan
RENCANA_SYSTEM = """You are the art director of a product photo studio. A client sent ONE picture (an advert, a poster or a
product photo) and wants it rebuilt as a real 3D still life and photographed in the studio. List the separate
real-world objects that have to be built as 3D assets, and describe how they are arranged.

RULES
- One entry per KIND of object: the product itself, each kind of fruit, plant, ingredient or accessory. Things of the
  same kind that lie together (three tamarind pods with their leaves, a handful of prunes) are ONE entry: a small
  ready-made group, described with its count and pose.
- A kind that appears in two clearly different forms (whole prunes AND a halved fresh plum) gets two entries.
- The PRODUCT comes first. Its printed faces are copied from the picture itself, so set `cetak` true for it and
  describe only its body: what it is (box, bottle, jar, pouch, tube), its real size in millimetres (estimate it from
  the kind of product and its proportions in the picture), base colour, finish, and which faces the picture shows.
  Never retype or describe the printed text. `cetak` is false for everything that has no print on it.
- Do NOT list: text, slogans, badges, icons, price tags, banners and other graphics laid over the picture; the
  backdrop; the floor; plinths, podiums and pedestals (the set dresser builds those); glows, sparkles, light rays.
- Liquid frozen in the air (a water splash, a crown of drops) IS an object when the picture shows one.
- 2 to 9 entries. Leave out tiny things nobody would miss.
- `prompt`: the complete brief for the modeller, who sees the same picture: what it is, where it is in the picture
  (left, right, front, behind the product), how many pieces, their pose, the real size, colours, surface (wet, matte,
  waxy, translucent), cut faces and what the inside looks like. English, 60-140 words.
- `susunan`: the arrangement, for the set dresser: what stands in the centre and on what (describe the plinth: shape,
  size relative to the product, colours, materials), then for every entry where it lies relative to the product
  (left or right, in front or behind, how far, how many copies, standing, leaning or lying), and what the backdrop
  looks like. English, 100-220 words.
- `latar`: the hex colour of the picture's backdrop.
- Each entry's `nama`: a short Indonesian name (2-3 words); `id`: the same in snake_case ASCII (a-z, 0-9, _)."""
RENCANA_SCHEMA = _obj({
    "latar": HEX, "susunan": STR,
    "benda": {"type": "array", "items": _obj({"id": STR, "nama": STR, "prompt": STR, "cetak": {"type": "boolean"}})},
})
SUSUNAN_TEKS = """
THIS OBJECT IS THE WHOLE ARRANGEMENT of the client's picture: one still life, ready to be photographed.
The art director's notes on the arrangement:
{susunan}

FINISHED ASSETS you place with K.pakai (they are already built to match the picture; NEVER rebuild them from shapes,
never leave one out):
{daftar}
What you build yourself with the toolkit: the plinth or podium the product stands on, and small extras that tie the
scene together (a few loose leaves or petals, water drops on the floor). No backdrop wall and no floor: the studio
provides them. No text, badges or graphics.
COMPOSE IT LIKE THE PICTURE: the product in the centre on its plinth, upright, its printed front facing -Y (turn it at
most 12 degrees); the other assets around it where the picture shows them, most of them in FRONT of and beside the
plinth, closer to the camera (smaller y) than the product, so nothing hides the product's front. Things rest on the
floor (z = 0) or on the plinth top; lean or lay them with putar=(rx, ry, rz); use several copies with different
putar and skala where the picture shows many.
PROPORTIONS FOLLOW THE PICTURE: the assets are built at their true sizes, but adverts often show the ingredients
smaller or larger next to the product. Give every ingredient the skala (0.3 to 1.6) that makes its size RELATIVE TO THE
PRODUCT what the picture shows; never scale the product. Keep it compact like the picture: the product must stay the
biggest, clearest thing, and the whole arrangement should be about {lebar:.2f} m wide and at most {dalam:.2f} m deep."""


def rencana_susunan(prompt: str, acuan: dict) -> dict:
    """Claude melihat gambar acuan lalu mendaftar benda-benda yang harus dibuat + cara menyusunnya.
    Mengembalikan {"latar", "susunan", "benda": [{"id", "nama", "prompt", "cetak"}]} (sudah dirapikan)."""
    from agents import script_agent
    ask = (f"The client's request: {prompt.strip()}\n\nThe client's picture ({acuan['w']} x {acuan['h']} px) is attached. "
           "List the objects to build and describe the arrangement.")
    ans = script_agent.ask(ask, RENCANA_SCHEMA, RENCANA_SYSTEM, images=[acuan["berkas"]], timeout=600)
    benda, pakai = [], set()
    for it in ans.get("benda") or []:
        if not isinstance(it, dict) or not str(it.get("prompt") or "").strip():
            continue
        kid = B._slug(str(it.get("id") or it.get("nama") or ""))[:24].strip("_") or f"bagian_{len(benda) + 1}"
        while kid in pakai:
            kid += "_2"
        pakai.add(kid)
        benda.append({"id": kid, "nama": str(it.get("nama") or kid.replace("_", " ")).strip()[:60],
                      "prompt": str(it["prompt"]).strip()[:2000], "cetak": bool(it.get("cetak"))})
        if len(benda) == 9:
            break
    if not benda:
        raise RuntimeError("Claude tidak menemukan benda yang bisa dibuat dari gambar itu.")
    if not any(b["cetak"] for b in benda):
        benda[0]["cetak"] = True
    latar = ans.get("latar") if HEX_RE.fullmatch(str(ans.get("latar") or "")) else "#e6e1f0"
    return {"latar": latar, "susunan": str(ans.get("susunan") or "").strip()[:3000], "benda": benda,
            "rasio": round(min(1.8, max(0.6, acuan["w"] / max(1, acuan["h"]))), 3)}


def teks_susunan(rencana: dict, bagian: list[dict]) -> str:
    """Keterangan tambahan untuk perancang susunan: catatan penata + daftar aset jadi yang ditempatkan K.pakai.
    bagian = rancangan (spec) tiap aset bagian yang sudah tersimpan di pustaka."""
    baris, produk = [], 0.0
    for i, sp in enumerate(bagian):
        w, h = B.prop_size(sp)
        if i == 0:
            produk = max(w, h)       # bagian pertama = produknya
        baris.append(f"- K.pakai(\"{sp['id']}\", ...): {sp.get('nama') or sp['id']}, about {w:.3f} m wide and {h:.3f} m "
                     f"tall. {str(sp.get('deskripsi') or '')[:260]}")
    rasio = min(1.8, max(0.6, float(rencana.get("rasio") or 1.0)))     # lebar : tinggi gambar acuannya
    lebar = max(0.2, produk * 1.9 * rasio)
    return SUSUNAN_TEKS.format(susunan=rencana.get("susunan") or "(none)", daftar="\n".join(baris), lebar=lebar,
                               dalam=lebar * 0.7)
