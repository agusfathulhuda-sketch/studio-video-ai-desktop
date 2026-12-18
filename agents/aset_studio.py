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


def _tanya_benda(ask: str, pid: str, images=None, schema=None) -> tuple[dict, list[str]]:
    from agents import script_agent
    schema = schema or B.PROP2_SCHEMA
    ans = script_agent.ask(ask, schema, B.PROP2_SYSTEM, images=images)
    try:
        return B._clean_kode(ans, pid), _ringkasan(ans)
    except ValueError as e:
        ans = script_agent.ask(f"{ask}\n\nYour previous program was REJECTED by the safety check: {e}. Rewrite it within "
                               f"the rules (no import, while, try, class, with, underscore names).\n\nPrevious "
                               f"program:\n{ans.get('kode')}", schema, B.PROP2_SYSTEM, images=images)
        try:
            return B._clean_kode(ans, pid), _ringkasan(ans)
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
    try:
        res = B.render(adegan_benda(nama, spec), out_dir, preview=True, stills=[1, 48, 96], log=lines.append)
    finally:
        buang_calon(spec["id"])
    m = next((re.search(r"lebar ([\d.]+) dalam ([\d.]+) tinggi ([\d.]+) alas_z (-?[\d.]+) m, (\d+) bagian, (\d+) titik", ln)
              for ln in lines if "UKURAN" in ln), None)
    ukur, berat = "", False
    if m:
        w, d, h, z0 = (float(v) for v in m.groups()[:4])
        spec["lebar"], spec["tinggi"] = round(max(w, d), 3), round(h, 3)
        ukur = (f"Measured: {w:.2f} m along X, {d:.2f} m along Y, top at z = {h:.2f} m, lowest point at z = {z0:.2f} m; "
                f"{m[5]} parts, {int(m[6]):,} points. ")
        berat = int(m[6]) > 150000
        if berat:
            ukur += ("That is TOO HEAVY: bring it under 120,000 points (fewer .halus levels on small pieces, coarser "
                     "K.lebur, lower segi) without losing the look. ")
    return {"gambar": res["images"], "ukur": ukur, "galat": _galat(lines), "sendi": _sendi(out_dir), "berat": berat}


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


def rancang_benda(prompt: str, pid: str, mode: str, gerakan: str, out_dir: Path, log=print, tahap=None) -> dict:
    """Claude merancang benda baru dari prompt. mode = "diam" | "bergerak"; gerakan = keterangan gerak dari pengguna.
    Mengembalikan {"spec", "sendi"}; spec belum disimpan ke pustaka."""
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
    dasar = {k: lama[k] for k in ("id", "nama", "deskripsi", "versi", "kode", "lebar", "tinggi") if k in lama}
    tahap(0.05, "Blender merender benda saat ini ...")
    lihat = lihat_benda(dasar, out_dir)
    tahap(0.3, "Claude mengubah rancangannya ...")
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
    return {"video": video, "sampul": sampul if sampul and sampul.exists() else None, "sendi": sendi,
            "galat": _galat(lines)}
