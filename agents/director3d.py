"""Sutradara 3D: cerita -> naskah + arahan 3D (Claude) -> suara (ElevenLabs) -> render Blender -> video jadi.

Alur `make(topik, out_dir)`:
  1. Claude menulis naskah: tokoh, benda, lokasi, dan per adegan: narasi + bukti visual, aksi tokoh, kerumunan,
     gerak benda, shot kamera. Waktu ditulis sebagai pecahan 0..1 dari panjang adegan.
  2. PEMERIKSAAN STORYBOARD: tiap adegan dirender 2 gambar cepat, lalu Claude MELIHAT hasilnya dan mengoreksi
     arahannya sendiri (ruang kosong, jumlah orang tidak sesuai narasi, benda bertumpuk, tokoh membelakangi kamera).
  3. ElevenLabs membuat suara tiap adegan + waktu tiap kata. Panjang adegan = panjang suaranya.
  4. Blender merender tiap adegan (benda yang belum ada di koleksi dirancang Claude dulu).
  5. FFmpeg menggabungkan klip + suara + teks 1-3 kata menjadi satu MP4.
Aturan di system_prompt() berlaku untuk naskah apa pun, bukan hanya satu cerita.

BENTUK LAYAR: "tegak" 9:16 (Shorts/Reels) atau "mendatar" 16:9 (YouTube). Disimpan di naskah.json (`format`); aturan
penataan, ukuran render, cuplikan pemeriksaan, dan teks menyesuaikan.

VIDEO PANJANG (mulai LONG_FROM detik, sampai ±10 menit): satu jawaban Claude tidak cukup untuk puluhan adegan, jadi
naskahnya dikerjakan per BAB (plan_long):
  a. KERANGKA: Claude menulis judul, semua tokoh, benda, lokasi, dan narasi SELURUH adegan yang dibagi ke dalam bab.
  b. Tiap bab ditata sendiri (posisi, aksi, figuran, kamera) — beberapa bab sekaligus, bersamaan dengan perancangan
     benda baru.
  c. Tiap bab dirender cuplikannya lalu dikoreksi Claude; tokoh/benda/lokasi tidak berubah lagi di tahap ini karena
     dipakai bersama oleh semua bab.
  d. Pemeriksaan mesin atas semua adegan; bab yang masih bermasalah serius diperbaiki sendiri-sendiri.
Kemajuan disimpan di naskah_draf.json, jadi kalau terhenti (kuota Claude, listrik) "Lanjutkan" meneruskan dari bab
terakhir. Di naskah.json adegannya tetap satu daftar lurus (`adegan`); pembagian bab ada di `bab` [{judul, jumlah}].
Tata ulang video panjang juga per bab: satu panggilan membagi catatan penonton (perubahan tokoh/benda/lokasi
dikerjakan di situ), lalu hanya bab yang disebut yang ditata ulang.
"""
import copy
import json
import math
import re
import subprocess
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agents import blender_agent as B
from agents import bunyi, elevenlabs, klip_asli, script_agent, teks_layar
from config import FFMPEG
from studio3d import catalog

FPS = 24
RATE = 24000          # PCM ElevenLabs: 24 kHz, 16-bit, mono
TAIL = 0.3            # jeda napas setelah narasi tiap adegan (detik)
WORDS_PER_SEC = 1.75     # kecepatan bicara ElevenLabs bahasa Indonesia (diukur: 92 kata = 53 dtk)
WALK_MIN, RUN_MIN = 1.4, 3.0   # kecepatan minimum (m/dtk) supaya gerakan tidak terasa lambat
REVIEW_ROUNDS = 1
FORMATS = ("tegak", "mendatar")   # 9:16 (Shorts/Reels) | 16:9 (YouTube)
LONG_FROM = 120       # detik: mulai dari sini naskah ditulis per bab (video panjang)
MAX_SECONDS = 600     # video terpanjang: 10 menit
SETS_MAX = 40         # jumlah latar minimal terbesar yang bisa diminta pengguna
CHAPTER_SEC = 50      # panjang satu bab video panjang (±6-7 adegan = satu panggilan Claude)
CHAPTER_MAX = 8       # adegan terbanyak dalam satu bab (lebih dari ini: bab dipecah)
# Batas waktu satu panggilan Claude per bab. Beberapa panggilan berjalan bersamaan (bab lain, perancangan benda)
# dan saat itu tiap jawaban jauh lebih lambat: terukur 10-15 menit per bab, padahal sendirian 3-4 menit.
CHAPTER_TIMEOUT = 1800
XY = {"type": "array", "items": {"type": "number"}}
NUM = {"type": "number"}
STR = {"type": "string"}


def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def _enum(options) -> dict:
    return {"type": "string", "enum": list(options)}


SCRIPT_SCHEMA = _obj({
    "judul": STR,
    "tokoh": {"type": "array", "items": B.CHARACTER_SCHEMA},
    "benda": {"type": "array", "items": _obj({"id": STR, "deskripsi": STR, "genggam": {"type": "boolean"}})},
    "lokasi": {"type": "array", "items": _obj({
        "id": STR, "ruang": _enum(catalog.RUANG), "tanah": _enum(catalog.TANAH), "waktu": _enum(catalog.WAKTU),
        "kabut": NUM,
        "tabur": {"type": "array", "items": _enum(catalog.TABUR)},
        "latar_belakang": {"type": "array", "items": STR}, "latar_depan": {"type": "array", "items": STR},
        "properti": {"type": "array", "items": _obj({
            "jenis": STR, "id": STR, "di": {"type": "array", "items": XY}, "jumlah": NUM, "area": XY,
            "pola": _enum(["", "baris"]), "skala": NUM, "putar": NUM, "warna": STR,
        })},
    })},
    "adegan": {"type": "array", "items": _obj({
        "lokasi": STR,
        "waktu": _enum([""] + list(catalog.WAKTU)),
        "cuaca": _enum(catalog.CUACA),
        "narasi": STR,
        "bukti_visual": STR,
        "tokoh": {"type": "array", "items": _obj({
            "id": STR, "posisi": XY, "hadap": STR, "ekspresi": _enum(catalog.EKSPRESI), "pegang": STR,
            "cara_pegang": _enum([""] + list(catalog.CARA_PEGANG)), "berat_pegang": _enum([""] + list(catalog.BERAT_BENDA)),
            "pegang_kedua": STR, "cara_pegang_kedua": _enum([""] + list(catalog.CARA_PEGANG)),
            "aksi": {"type": "array", "items": _obj({
                "jenis": _enum(catalog.AKSI), "ke": XY, "ke_hadap": STR, "sasaran": STR, "gerak": STR,
                "cara": _enum([""] + list(catalog.CARA_PEGANG)), "mulai": NUM, "selesai": NUM,
            })},
        })},
        "figuran": {"type": "array", "items": _obj({
            "dasar": STR, "jumlah": NUM, "area": XY, "aksi": _enum([k for k in catalog.AKSI if k not in catalog.AKSI_TOKOH_SAJA] + ["diam"]),
            "hadap": STR, "pegang": STR,
        })},
        "gerak_benda": {"type": "array", "items": _obj({
            "id": STR, "jenis": _enum(catalog.AKSI_BENDA), "ke": XY, "derajat": NUM, "mulai": NUM, "selesai": NUM,
        })},
        "efek": {"type": "array", "items": _obj({
            "jenis": _enum(catalog.EFEK), "di": XY, "ikut": STR, "skala": NUM, "mulai": NUM, "selesai": NUM,
        })},
        "teks": {"type": "array", "items": _obj({
            "jenis": _enum(teks_layar.KINDS), "teks": STR, "sub": STR, "ikut": STR, "mulai": NUM, "selesai": NUM,
        })},
        "kamera": {"type": "array", "items": _obj({
            "jenis": _enum(catalog.KAMERA), "target": {"type": "array", "items": STR},
            "bidikan": _enum(catalog.BIDIKAN), "bidikan_akhir": _enum(catalog.BIDIKAN),
            "sudut": NUM, "sudut_akhir": NUM, "ketinggian": _enum(catalog.KETINGGIAN),
            "elevasi": NUM, "elevasi_akhir": NUM, "lensa": NUM, "lensa_akhir": NUM, "miring": NUM, "miring_akhir": NUM,
            "jalur": {"type": "array", "items": _obj({"u": NUM, "sudut": NUM, "elevasi": NUM, "jarak": NUM,
                                                       "lensa": NUM, "miring": NUM})},
            "mulai": NUM, "selesai": NUM,
        })},
    })},
})


# jawaban tata ulang atas catatan penonton: rencana lengkap + benda yang harus dirancang ulang + ringkasan perubahan
RESTAGE_SCHEMA = _obj({
    "rencana": SCRIPT_SCHEMA,
    "rancang_ulang_benda": {"type": "array", "items": STR},
    "ringkasan": {"type": "array", "items": STR},
})

# ---- video panjang (ditulis per bab) ----
_P = SCRIPT_SCHEMA["properties"]
# kerangka: dunia film + narasi seluruh adegan, dibagi ke dalam bab (penataan adegan menyusul per bab)
OUTLINE_SCHEMA = _obj({
    "judul": STR, "tokoh": _P["tokoh"], "benda": _P["benda"], "lokasi": _P["lokasi"],
    "bab": {"type": "array", "items": _obj({
        "judul": STR,
        "adegan": {"type": "array", "items": _obj({
            "lokasi": STR, "waktu": _enum([""] + list(catalog.WAKTU)), "cuaca": _enum(catalog.CUACA), "narasi": STR,
            "bukti_visual": STR})},
    })},
})
CHAPTER_SCHEMA = _obj({"adegan": _P["adegan"]})                      # penataan / koreksi / perbaikan satu bab
CHAPTER_RESTAGE_SCHEMA = _obj({"adegan": _P["adegan"], "ringkasan": {"type": "array", "items": STR}})
# pembagian catatan penonton: dunia film yang sudah diubah + adegan mana yang harus ditata ulang
ROUTE_SCHEMA = _obj({
    "tokoh": _P["tokoh"], "benda": _P["benda"], "lokasi": _P["lokasi"],
    "rancang_ulang_benda": {"type": "array", "items": STR},
    "adegan": {"type": "array", "items": _obj({"nomor": NUM, "permintaan": STR})},
    "ringkasan": {"type": "array", "items": STR},
})


# ---- klip video asli milik pengguna: film berpindah antara animasi dan rekaman asli ----
# Isian `video` tiap adegan HANYA ada di skema film yang punya klip; film tanpa klip memakai skema yang sama persis
# seperti sebelumnya (lihat _schema).
VIDEO_PROP = _obj({"id": STR, "dari": NUM, "sampai": NUM})
NO_VIDEO = {"id": "", "dari": 0, "sampai": 0}
_SCHEMAS: dict = {}


def _schema(base: dict, src: dict | None) -> dict:
    """Skema jawaban Claude untuk film `src` (pilihan film atau naskahnya): skema dasarnya, ditambah isian `video` di
    tiap adegan kalau film itu punya klip video asli, aksi benda "animasi" (+ isian `nama`) kalau film itu punya
    aset Blender yang membawa gerakan bernama, dan jenis efek promosi + isian `peralihan` tiap adegan kalau film itu
    video promosi dengan pilihan "Efek promosi"."""
    o = options(src)
    klip, anim, promo = bool(o["klip"]), any(a["animasi"] for a in o["aset"]), bool(o["efek_promosi"])
    if not klip and not anim and not promo:
        return base
    ck = (id(base), klip, anim, promo)
    if ck not in _SCHEMAS:
        new = copy.deepcopy(base)

        def walk(node):
            if isinstance(node, dict):
                p = node.get("properties")
                if klip and isinstance(p, dict) and "narasi" in p and "bukti_visual" in p and "video" not in p:
                    q = {}
                    for key, val in p.items():
                        q[key] = val
                        if key == "bukti_visual":
                            q["video"] = VIDEO_PROP
                    node["properties"], node["required"] = q, list(q)
                    p = q
                if (anim and isinstance(p, dict) and "derajat" in p and "nama" not in p
                        and isinstance(p.get("jenis"), dict) and p["jenis"].get("enum") == list(catalog.AKSI_BENDA)):
                    q = {}
                    for key, val in p.items():
                        q[key] = val
                        if key == "jenis":
                            q["jenis"] = _enum(list(catalog.AKSI_BENDA) + ["animasi"])
                            q["nama"] = STR
                    node["properties"], node["required"] = q, list(q)
                p = node.get("properties")
                if promo and isinstance(p, dict):
                    j = p.get("jenis")
                    if isinstance(j, dict) and j.get("enum") == list(catalog.EFEK) and "ikut" in p:
                        p["jenis"] = _enum(list(catalog.EFEK) + list(catalog.EFEK_PROMO))
                    if "kamera" in p and "narasi" in p and "peralihan" not in p:
                        q = {}
                        for key, val in p.items():
                            q[key] = val
                            if key == "cuaca":
                                q["peralihan"] = _enum(catalog.PERALIHAN)
                        node["properties"], node["required"] = q, list(q)
                for val in list(node.values()):
                    walk(val)
            elif isinstance(node, list):
                for val in node:
                    walk(val)

        walk(new)
        _SCHEMAS[ck] = new
    return _SCHEMAS[ck]


def _list(d: dict) -> str:
    return "\n".join(f"  - {k}: {v}" for k, v in d.items())


FRAME_TALL = """The screen is tall and narrow. Frame like a well-made animated short: TIGHT and FULL.
   Most shots are "medium", "closeup" or "detail" (a face, hands at work, or a small thing filling the picture);
   use "full" when the whole body matters (walking, carrying, lifting, kicking, falling: then show it head to feet)
   and "lebar" only to open a new place (1-1.5 s) or to count a crowd. Never cut a character or the hero object
   awkwardly at the frame edge, and never leave a character small in empty ground or empty sky. When a character interacts with an object, target BOTH so both
   stay in frame. Put scenery right behind the action (y 3-12), not only far away.
   STAGE TIGHTLY: the frame is only as wide as 56% of its height, so a group spread 3 m across makes everybody tiny
   with dead ground below. Characters who share a shot stand 0.9-1.2 m apart and STAGGERED IN DEPTH (different y,
   like a triangle), never in a long line across the screen. A "medium"/"full" shot targets at most 2 characters (3
   only if they stand within 2 m); for more people use one short "lebar" shot, then cut to 1-2 of them."""
FRAME_WIDE = """The screen is WIDE (16:9). Frame like a well-made animated short: TIGHT and FULL.
   Most shots are "medium", "closeup" or "detail" (a face, hands at work, or a small thing filling the picture);
   use "full" when the whole body matters (walking, carrying, lifting, kicking, falling: then show it head to feet)
   and "lebar" only to open a new place (1-1.5 s) or to count a crowd. Never cut a character or the hero object
   awkwardly at the frame edge, and never leave a character small in empty ground or empty sky. When a character interacts with an object, target BOTH so both
   stay in frame. Put scenery right behind the action (y 3-12), not only far away.
   FILL THE WIDTH: the frame is 1.8 times as wide as it is tall, so one character alone in the middle leaves two
   thirds of the picture empty. Stage SIDE BY SIDE: characters who share a shot stand 1.0-1.6 m apart ACROSS the
   screen (different x) with only a small stagger in depth, and the object they use or talk about stands BESIDE them
   (not behind them), so that one shot shows people and object together. A "medium"/"full" shot targets 2-3
   characters, or 1-2 characters plus the object (4 characters only if they stand within 4.5 m); a shot of ONE
   character alone is only for a short reaction, with scenery or other people visible to the left and right. For
   more people use one short "lebar" shot, then cut to 2-3 of them. Captions cover the lowest tenth of the picture:
   nothing important lies on the ground right in front of the characters' feet."""
RULE5 = '''5. KEEP IT FRESH. The picture must keep changing like a film that travels; a video whose scenes all look alike is
   rejected.
   PLACES: {places} Never stage more than 2 scenes in a row in the same set with the same `waktu` and `cuaca`. Sets
   must look clearly different from each other: another ground, another landscape (mountains, river, road, forest,
   city, coast), another dominant structure, other colours; not the same few props rearranged. Extra sets cost
   nothing: build them from built-ins, the ground, the time of day and objects you already declared. When the story
   stays in one place, show that place CHANGING from scene to scene: another time of day (`waktu` of the scene),
   other weather (`cuaca`), fire, smoke or damage (`efek`), or another corner of it (a separate set).
   NO EMPTY SPACE: every set is DENSE around the action with things that BELONG in that kind of place (see
   LOCATIONS). Put 15-40 set pieces within 1-4 m around and behind the characters (outdoors: plants, crops, fences,
   stalls, crates, vehicles, tools; indoors: furniture, shelves full of things, appliances, objects on tables, wall
   decorations), give the set `tabur`, `latar_belakang` and `latar_depan` that fit it, so no shot shows a wide empty
   floor or plain sky. A place may be ANYTHING at
   ANY scale: a garden bed between plants, a tabletop, the inside of a drawer or a bag, the surface of a leaf (a
   huge leaf object as the floor, insects on it), a market lane, a rooftop, a train carriage. Small worlds work:
   the camera goes as close as needed ("detail", ketinggian "tanah").
   LIFE: every scene has something moving besides the main characters: extras at work, a vehicle, animal or boat
   passing (`gerak_benda`), smoke, fire, dust or birds (`efek`), rain, snow or wind (`cuaca`). Battles, fires,
   disasters, storms, crashes and eruptions MUST be shown with `efek` and `cuaca` (explosions where shells land,
   smoke over what burns, dust where things fall), never as people standing and nodding.
   SHOTS: cut often, like the best short-form animation: a new shot every 1.5-3 seconds of narration. Two shots in a
   row never use the same `jenis`, and two scenes in a row never open alike. Use the whole camera vocabulary with
   imagination: orbit around a character at work, "lintas" past a busy scene, a quick "zoom" or "vertigo" on a
   surprise, "pov" when a character looks at or reaches for something (always in first-person stories), "bahu"
   between two people, "atas" over a table or a fallen person, "kejar" in front of someone walking or running,
   "jalur" for a free move you design (fly in from high and wide to a face, swing down to a hand, rise from the
   ground). Tilt the camera (`miring` 8-20) for comedy, panic or tension; vary `lensa` (18-24 wide and dynamic,
   70-100 compressed) and `elevasi`. Use "detail" often: faces reacting, hands doing the work, the named thing.
   At most a quarter of the shots may be "dorong". Open a new place with a short "lebar" or a "jalur"/"atas" that
   flies in. Give the thing the narration is about its own shot (target = that object's id alone).
   CARRYING: whoever carries something does it the way the thing really is carried: set `cara_pegang` (jinjing a
   bag or bucket, kepit a folder, dua_tangan a box, peluk a sack, gendong a baby, panggul a gas cylinder or a sack
   of rice, junjung a basket, punggung a backpack, seret something too heavy) and `berat_pegang` ("berat" makes the
   body strain: leaning against the load, bent knees, short steps, a straining face). Show picking up and putting
   down for real with "angkat_benda" and "taruh", and switch the way of carrying mid-scene with "bawa" (from the
   hands to the shoulder, up over the head in triumph with "mengangkat_tinggi"). Two things at once: `pegang` +
   `pegang_kedua` (each with its own way; the engine gives every hand only one thing).
   ACTIONS: nodding, pointing and looking are fillers. Prefer actions that DO what the narration says (dig, carry,
   run, throw, fall, cheer, push, write, shoot, take cover, fight, wash the face, rub the hands, drink, eat, smell,
   apply to the skin, pour, stir, pick, stroke) and let extras do them too. A sentence about HOW something is used
   or done (wet the soap, rub it on the face, rinse; pick the fruit, peel it, eat it) is staged step by step with
   the action that really shows each step, the object in the hand (`pegang`) or within reach.
'''
_SYSTEM: dict = {}
# ---- pilihan film (bukan tulisan Claude): tersimpan di film.json dan ikut di naskah.json ----
OPT_KEYS = ("gaya", "teks_layar", "jenis", "gambar", "klip", "aset", "pustaka", "gerak_tokoh", "efek_promosi")
# gaya gambar: "" = bawaan; "auto" = Claude memilih salah satu gaya saat film dibuat (tidak pernah sampai ke mesin
# render); sisanya dikerjakan mesin render (studio3d/build.py, GAYA_ATUR). Urutan & namanya mengikuti daftar "Gaya
# ilustrasi" video 2D (config.ART_STYLES) supaya pilihannya sama di semua menu.
GAYA = {"": "Realistis — tokoh kartun di dunia & benda realistis (bawaan)",
        "auto": "Biar Claude yang pilih — gaya dipilih sesuai isi videonya",
        "datar": "Ilustrasi flat modern — warna rata tanpa tekstur, seperti animasi penjelasan",
        "clay": "3D lembut (clay) — seperti mainan tanah liat, warna lembut, bayangan halus",
        "sinematik": "Foto sinematik — dunia realistis berwarna film, latar kabur, tepi gambar meredup",
        "anime": "Anime — warna cerah bertingkat dengan garis tepi",
        "cat_air": "Cat air — seperti lukisan cat air di atas kertas",
        "isometrik": "Isometrik — dilihat dari atas-samping tanpa perspektif, seperti maket",
        "komik": "Komik / pop art — garis tebal, warna menyala, bayangan titik-titik",
        "kertas": "Kertas potong — seperti guntingan kertas yang ditumpuk"}
GAYA_RENDER = tuple(k for k in GAYA if k not in ("", "auto"))   # gaya yang dikerjakan mesin render
STYLE_SCHEMA = _obj({"gaya": {"type": "string", "enum": ["realistis", *GAYA_RENDER]}, "alasan": STR})
STYLE_PICK = """You choose the picture style of a 3D animated video. Its people are always the same friendly cartoon
characters; the style only changes how the world, the objects and the colours are drawn. Read the brief and pick the
ONE style that fits its subject, mood and audience best:
- "realistis": cartoon people in a world with realistic materials and light. The safe choice when the real look of
  things matters: nature, animals, food, science, places, history told as fact.
- "datar": flat modern illustration, plain colours without textures. Explainers, tips, business, money, technology,
  health advice, step-by-step guides.
- "clay": soft toy-like clay world in gentle colours. Children, family, light and cute stories, everyday life.
- "sinematik": the realistic world graded like a film: warm highlights, blurred backgrounds, dark corners. Drama,
  mystery, true stories with tension, emotional or epic moments.
- "anime": bright cel-shaded colours with outlines. Adventure, action, youth, school, sport, fantasy, pop culture.
- "cat_air": a watercolour painting on paper. Folk tales, legends, history long ago, calm, nostalgic or reflective
  topics, religion and wisdom.
- "isometrik": a diorama seen from above without perspective; faces are small and there is no sky or far scenery.
  Only for topics about how a place or a system is laid out or works: cities, traffic, factories, logistics, farms,
  games, maps.
- "komik": comic / pop art with thick outlines, loud colours and halftone dots. Humour, superheroes, surprising
  facts, loud and playful promotions.
- "kertas": layered paper cut-outs. Children's education, fairy tales, crafts, gentle explainers.
A product promotion needs the product to look attractive and trustworthy: prefer "realistis", "datar", "clay" or
"sinematik" for it unless the brief clearly asks for a playful look, and never "isometrik". If no style is clearly
better, answer "realistis". `alasan`: one short sentence in Indonesian that says why."""
ISO_RULE = """

ISOMETRIC STYLE: this film is drawn as an isometric diorama. The engine replaces every shot of yours by a parallel
camera (no perspective) that looks down from about 35 degrees, from the diagonal nearest to your camera direction; it
keeps your `target` and how much of the scene is in the picture. Orbiting shots ("orbit", "putar", "jalur",
"atas", "lintas" sweeping more than 20 degrees) turn the whole diorama, and `elevasi` 20-80 makes it flatter or
steeper; `ketinggian` alone and low angles make no difference, the sky, the horizon and everything far behind the target are never in the picture, and faces are seen
from above. Stage for that view: put every object that matters within a few metres of the characters (beside or
behind them, never between them and the camera), tell the story with whole bodies, actions and objects rather than
with facial expressions ("medium", "full" and "lebar" work best), and never rely on distant scenery (mountains, a
skyline, a sunset) to show where a scene is: use the ground, nearby objects and the weather for that. The preview
images you get for review already show this view."""
JENIS = {"": "Cerita / penjelasan", "promosi": "Promosi produk / jasa"}
IMAGES_MAX = 8
# aset pustaka (dibuat di halaman 🧱 Aset) yang dipilih pengguna untuk film ini: tokoh membawa rancangannya, benda
# dipakai lewat id-nya
PUSTAKA_MAKS = 16
# gerak tokoh film: "" = seperti biasa; selain itu semua tokoh utama digerakkan lebih lembut (isian `gerak` tokoh
# luwes di studio3d/build.py). Tokoh dari halaman Aset memakai pengaturan geraknya sendiri.
GERAK_TOKOH = {"": "Biasa", "halus": "Halus — gerak lebih mengalir", "sangat_halus": "Sangat halus — lembut dan tenang"}
GERAK_SPEC = {"halus": {"halus": 0.65, "tempo": 1.0, "ayun": 1.0, "langkah": 1.0},
              "sangat_halus": {"halus": 1.0, "tempo": 0.88, "ayun": 0.9, "langkah": 1.0}}
SENDI_KATA = {"kaki": "its legs step when it travels", "roda": "its wheels roll when it travels",
              "kepala": "its head looks around", "ekor": "its tail swishes", "telinga": "its ears flick",
              "putar": "a part spins all the time", "ayun": "a part swings all the time",
              "naik_turun": "a part moves up and down", "goyang": "parts sway in the wind",
              "riak": "its liquid surface ripples", "betis": ""}
PUSTAKA = """

LIBRARY ASSETS: the client made these assets beforehand and wants them IN this video. They are finished: you cannot
change how they look, you only direct them.{tokoh}{benda}
Show every listed asset clearly in at least one scene whose narration fits it."""
PUSTAKA_TOKOH = """
Characters (use them as the cast wherever they fit; when the brief allows, the main character is one of them):
{list}
Put each one you use in `tokoh` with EXACTLY that id and name. The engine replaces every other field of that entry
with the client's design, so fill those fields with any valid values, and never design another character that copies
it. In the scenes they act, walk, talk and hold things like every other character."""
PUSTAKA_BENDA = """
Objects (ready-made: use the id as `jenis` in the `properti` of a set, and give the item an `id` so the camera can
frame it and characters can face it; do NOT declare them in `benda` and never use them as `pegang`):
{list}
An object that moves animates by itself; legs and wheels only move while you move the object with `gerak_benda`."""
TEKS_OFF = "this video has NO on-screen text: always []."
TEKS_ON = """ON-SCREEN TEXT drawn over the picture (explainer style). Give most scenes 1-2 items ([] for a scene
  that speaks for itself). Each item has `jenis`, `teks`, `sub` ("" if none), `ikut` ("" if none), `mulai`, `selesai`:
  - "balon": a speech bubble above a character (`ikut` = id of a character who is IN this scene, on screen at that
    time and facing the camera): 2-7 words that the character says, in the character's own words.
  - "label": a name tag pointing at an object or a character (`ikut` = its id; an object needs an `id` in its set):
    its name in 1-3 words; `sub` = one fact about it in 2-5 words.
  - "kartu": a big number or key term in the middle of the screen with the picture dimmed behind it: `teks` = the
    number, date, price or term itself, at most 12 characters ("27 NOV 2001", "150 TAHUN", "Rp 25.000"); `sub` = what
    it is, in 3-8 words. Use it when the narration states a number, a date or a price, or names a key term. At most
    one per scene, lasting 0.25-0.45 of the scene, never together with another item.
  - "pita": a banner at the top of the picture: a headline of 2-6 words; `sub` = one more line. For the topic of a
    new part, an offer, or a call to action.
  Text is in the narration language, without emoji, hashtags or quote marks, and states only what the narration
  states (same facts, numbers and spelling). Show an item while the narration says it and keep it for at least a
  third of the scene; at most 2 items at the same time, never two on the same `ikut`. Frame the shot so that there
  is free room above the head or object an item is attached to (use "medium", "full" or "lebar", not "closeup")."""
IMAGES = """

CLIENT IMAGES: the client supplied these pictures (product photos, logos, screenshots); in the first request they
are attached in this order:
{list}
Each one is a ready-made built-in object: use its id as `jenis` in the `properti` of a set. Never declare it in
`benda`, never rebuild what it shows as a 3D object, and never use it as `pegang`. The engine shows the picture
EXACTLY as supplied on a flat panel that always faces the camera: never mirrored, never recoloured, never stretched
or cropped (`putar` and `warna` are ignored). `skala` 1 = about 1.6 m tall (a wide picture: about 2.2 m wide); the
usual range is 0.8-2. Place it with ONE explicit point in `di`: [x, y] = standing on the ground (a picture with a
background stands on a slim post, a picture with a transparent background stands by itself like a cut-out), or
[x, y, z] = floating with its lower edge at z. Give it an `id`, so that the camera can frame it, characters can face
it and a "label" can name it. Keep its centre at least 1.3 m away from every character and crowd area, put nothing
in front of it, and when the narration is about it give it a shot of its own (`target` = its id alone, bidikan
"full" or "medium"). The same picture may stand in several sets (each set lists it in its own `properti`)."""
PROMO = """

THIS VIDEO IS A PROMOTION. The brief describes a product, a service or an offer, and the video must make the viewer
want it. Where this paragraph differs from STORY above, this paragraph wins.
- Structure: (1) the first sentence is a hook: the buyer's problem, wish or question; (2) the product as the answer,
  named exactly as in the brief; (3) 2-4 concrete benefits, each one SHOWN (people using or enjoying it, the result,
  the difference before and after); (4) the offer, if the brief gives one (price, discount, bonus, deadline); (5) the
  last scene is the call to action exactly as the brief gives it (where to order, which account, which number).
- Use ONLY names, claims, prices, numbers and contact details that are in the brief. Never invent a price, a
  discount, a guarantee, a testimonial, an award, a certificate or a health claim; never name competitors; do not
  promise results that the brief does not promise.
- Narration: warm and energetic, speaks to the viewer directly, short sentences. Characters are ordinary buyers and
  users, never real persons.
- If CLIENT IMAGES are listed below, they show the product. The product's picture must be on screen in at least half
  of the scenes, including the first scene that names the product and the LAST scene, where it stands large in the
  middle and has a shot of its own while the narration gives the call to action. People near it look at it, face
  it, point at it, cheer or nod; nobody stands in front of it. Scenes about the product show its picture, never a
  3D imitation of the product.{teks}"""
PROMO_TEKS = """
- On-screen text: a "label" with the product name on the product's picture the first time it appears, a "kartu" for
  the price or the main number if the brief gives one, and a "pita" with the call to action in the last scene."""
PROMO_FX = """

PROMO EFFECTS are ON for this video: light and particles AROUND the product that make it look new and desirable.
They never change the product itself (its picture or model stays exactly as supplied). Besides the ordinary kinds,
`efek` may use these:
{list}
  For kilau, sorot and sinar, `ikut` is the id of the product item: a client image, a client 3D model, a library
  object or a declared object that has an `id` in the set of THAT scene; `di` is []. They last from `mulai` to
  `selesai` (0 and 1 = the whole scene).
- Use them where the narration is about the product, the offer or the call to action, and nowhere else. Every scene
  in which the product has a shot of its own gets "kilau". The FIRST scene that shows the product and the LAST scene
  (the call to action) also get "sinar". The scene that states the price, the discount, the bonus or the deadline,
  and the last scene, get "konfeti" at the moment the narration says it. "sorot" fits a product that stands in an
  evening or night set (at most 2 scenes). A scene about the buyer's problem, or one that does not show the product,
  gets none of them. Never more than 3 of these in one scene, and always frame the product so that there is free
  room around it for them (bidikan "full" or "medium", not "closeup").
- Let the product ARRIVE: in the first scene that shows it, it may pop in with `gerak_benda` "muncul" during the first
  0.15 of the scene, with "kilau" starting right after.
- `peralihan` of a scene = how the picture changes INTO that scene from the scene before it:
{peralihan}
  The first scene is always "". Use a transition on at most half of the scenes (count them: a video of 6 scenes has
  at most 3), where the video moves to a new part
  (problem -> product, one benefit -> the next, benefits -> offer, offer -> call to action): "kilat" or "buka" into
  the scene that reveals the product; every other cut stays "". Never the same transition twice in a row."""
IMG_ASK = ("\n\nThe {n} client image(s) listed in your rules are attached below in that order. Look at them before "
           "you write, so that the narration and the staging fit what they really show.")
ASET_MAKS = 6          # aset Blender (.blend) terbanyak per film
ASET_SKALA = {"benda": (0.01, 100.0), "tokoh": (0.2, 5.0)}   # batas `skala` aset di adegan
ASET_TINGGI = {"benda": (0.01, 60.0), "tokoh": (0.3, 4.0)}   # batas tinggi aset di adegan (meter) setelah diskala
ASET_UKURAN = {"pengguna": "real size stated by the client", "berkas": "size as built in the file",
               "bawaan": "the file's own size is unusable (wrong unit), so this size is only a guess"}
ASSETS = """

CLIENT 3D ASSETS: the client supplied these 3D models, made by the client's own artists in Blender. In the first
request one picture of each model is attached (after the client images, if there are any), in this order; a picture
shows the model as the film camera sees it with `putar` 0:
{list}
Each one is a ready-made built-in object: use its id as `jenis` in the `properti` of a set. Never declare it in
`benda`, never rebuild or imitate what it is with a declared object or another built-in, and never use it as
`pegang`. The engine shows the model EXACTLY as the client made it, in every picture style: same shape, materials and
colours, never mirrored (`warna` is ignored). Place it with ONE explicit point in `di` and `jumlah` 0: [x, y] =
standing on the ground, or [x, y, z] = its lowest point at height z (on a table or pedestal: state the height of that
top in the table's `deskripsi` and use the same number as z). `skala` 1 = the size listed above; `putar` in degrees
(0 = its front toward the camera, as in its picture). Give it an `id`, so that the camera can frame it, characters can
face it, `gerak_benda` can animate it and a "label" can name it. Put nothing in front of it and keep every character
and crowd area at least 0.6 m away from its edge. The same model may stand in several sets (each set lists it in its
own `properti`). Use every listed model in at least one scene.
- SIZE IS YOUR JOB. The client does not set how big a model appears: you do, with `skala`, in every set, so that it
  looks right beside the other objects and the people there (a character is 1.45 m tall, a table top is at 0.75 m, a
  door is 2 m high). `skala` 1 = the size listed above. A "real size stated by the client" is the true size of the
  thing. A "size as built in the file" is usually the true size as well, but 3D files are sometimes built in the
  wrong unit: look at the picture and the client note to see what the thing is, and when the listed size is clearly
  not the size such a thing really has (a face-wash tube 14 m tall, a car 3 cm long), first correct it with `skala`
  to the true size of such a thing (`skala` may be 0.01-100 for a PRODUCT/OBJECT, 0.2-5 for a CHARACTER). Starting
  from the true size, give it the size the scene needs: its true size when it is used as the real thing among other
  things (standing on a table or shelf, beside other products, in a close shot of its own); enlarged when it is a
  showcase that must be readable in a shot together with people (see below); a CHARACTER model usually between a
  child and an adult (1.0-1.6 m tall) unless the client note says how big it is. Client models that belong together
  (two variants of one product, a product and its box) get the SAME `skala` when they stand in the same set, so that
  their true size difference is kept; and one model keeps one size throughout a set.
- A model listed as PRODUCT/OBJECT is the client's real product or prop. A scene about it shows THIS model, never an
  imitation. When the narration is about it, give it a shot of its own (`target` = its id alone, bidikan "medium")
  and let it turn slowly so that it is seen from all sides (`gerak_benda` "putar", 60-120 degrees over the scene).
  A product smaller than 0.6 m cannot be seen on the ground beside people. Either keep its real size on a table or
  pedestal at hand height (z 0.75-1.0) and show it in shots of its own: for a client model alone the camera comes
  as close as it needs, so even a 10 cm product fills a good part of the picture; or SHOWCASE it as rule 1 says,
  enlarged with `skala` so that it appears 0.6-1 m big (use this when it must be readable in a shot together with
  people). Every `gerak_benda` kind works on it.
- A model listed as CHARACTER is the client's own character or mascot. It stands on the ground like a person but it
  is NOT one of the `tokoh`: never list it in `tokoh` or `figuran`. It cannot hold things, move its mouth or perform
  `aksi`; it moves only the way its own animations allow (see the list). People in the scene treat it as somebody:
  they face it (`hadap` = its id), wave at it, cheer, walk beside it.
  With a walk animation: `gerak_benda` "gerak" makes it WALK to `ke` (the engine plays the walk, turns it toward
  where it goes and turns it back when it arrives); move it at walking pace, about 0.9 times its own height per
  second. WITHOUT a walk animation it must stay where it stands: never use "gerak" or "keliling" on it (it would
  slide like a statue); a slow "putar" of 20-60 degrees, "muncul" and "hilang" are fine.
- Animations stored in a model: the one marked "idle" plays by itself during the whole scene, and so do the model's
  own moving parts.{anim}"""
ASSET_ANIM = """ The other listed animations are played with `gerak_benda`: `jenis` "animasi", `nama` =
  the animation's name exactly as listed, from `mulai` to `selesai` (`ke` [] and `derajat` 0). An animation repeats
  when the time is longer than its length, so give it one or two lengths. Choose the animation whose name fits what
  the narration says at that moment (a wave when it greets, a jump when it cheers) and never invent a name. In every
  other `gerak_benda` entry `nama` is ""."""
ASSET_PROMO = """
- THIS IS A PROMOTION and a PRODUCT/OBJECT model above is the product itself: it must be on screen in at least half
  of the scenes, including the first scene that names the product and the LAST scene, where it stands large in the
  middle and has a shot of its own while the narration gives the call to action. People near it look at it, face it,
  point at it, cheer or nod; nobody stands in front of it."""
AST_ASK = ("\n\nThe picture(s) of the {n} client 3D asset(s) listed in your rules are attached {where}, in that order. "
           "Look at them before you write, so that the narration and the staging fit what the models really are.")
VIDEOS = """

REAL VIDEO CLIPS: this film CUTS BETWEEN 3D ANIMATION AND REAL FOOTAGE. The client supplied the video clips below
(their own recordings: the product, how it is used, real people, the place). In the first request one contact sheet
per clip is attached, in this order; a sheet shows frames of the clip in order, each marked with its time in seconds:
<<LIST>>
Every scene has a field `video` = {"id", "dari", "sampai"}. An ANIMATED scene has {"id": "", "dari": 0, "sampai": 0}
and is staged as usual. A VIDEO scene plays one clip full screen instead of animation: `id` = the id of the clip and
`dari` = the second of the clip where the scene starts (choose it from the contact sheet and the client's note, so
that the viewer sees what the narration of that scene talks about).
- The footage is shown exactly as recorded: nothing can be added to it. In a video scene `tokoh`, `figuran`,
  `gerak_benda`, `efek` and `kamera` are [] and `lokasi` is the id of any existing set (it is not used).
  `bukti_visual` says what the footage shows during the scene.
- A clip with sound "narrator": write a `narasi` that fits what the footage REALLY shows from `dari` on; never
  describe something the footage does not show. The clip plays for as long as that narration lasts, so keep it short
  enough: at most 1.6 words for every second of footage left after `dari` (6 seconds left = at most 9 words).
  `sampai` = 0.
- A clip with OWN SOUND: someone speaks or something is heard in it, and the narrator is silent. `narasi` = "" and
  the scene lasts from `dari` to `sampai` (3-15 seconds; the client's note tells you what is said). Every second of
  such a scene uses up <<WPS>> words of your word budget. The narration of the scenes around it leads into it and
  picks up after it, without repeating what is said in the clip.
- Use EVERY clip in at least one scene. A long clip may be used in two or three scenes with stretches that do not
  overlap; never show the same stretch twice.
- The film must visibly switch between the two kinds of picture: spread the video scenes over the film, never more
  than 2 video scenes in a row, and keep at least a third of the scenes animated (the hook, explanations, feelings,
  everything the footage cannot show). The scene after a video scene continues the same thought.
- Video scenes do not count as sets (rule 5 and the client's requirement about sets are about the animated scenes).
  In a promotion, a video scene whose footage shows the product counts as a scene with the product on screen.
- On-screen text in a video scene (only if this video has on-screen text): "kartu" and "pita" only.
- The preview images you get for review show a video scene as two frames of its footage, exactly as it will appear."""
VID_ASK = ("\n\nThe contact sheet(s) of the {n} client video clip(s) listed in your rules are attached {where}, in that "
           "order. Study them before you write: choose the stretch of footage of every video scene from them.")
CLIP_NOTE = ("\n\nAfter the scene images, {n} more image(s) are attached: the contact sheets of the client's video "
             "clips ({ids}), for checking and choosing the footage of video scenes.")
OWN_MIN, OWN_STD, OWN_MAX = 2.0, 6.0, 30.0   # adegan klip bersuara asli: paling pendek, bawaan, paling panjang (detik)


def options(src: dict | None) -> dict:
    """Pilihan film dari pengaturan film (film.json) atau dari naskahnya: gaya gambar (kunci GAYA), teks di layar
    (bool), jenis video ("" | "promosi"), efek promosi (bool; hanya untuk jenis "promosi"), gambar pengguna [{id
    "foto_N", nama, catatan, berkas, lihat, w, h, alpha}],
    klip video asli pengguna [{id "video_N", nama, catatan, berkas, lihat (lembar cuplikan), durasi, w, h, audio,
    hdr, suara "narator" | "asli", tampilan "utuh" | "penuh"}], dan aset Blender pengguna [{id "blend_N", nama,
    catatan, berkas (.blend), lihat (gambar cuplikan), peran "benda" | "tokoh", tinggi (meter pada skala 1), objek,
    kotak, fps, animasi [{nama, detik}], diam, jalan, bergerak, ukuran_dari "pengguna" | "berkas" | "bawaan"}] (isi
    berkasnya dibaca studio3d/periksa_aset.py). Ukuran aset di tiap adegan ditentukan sutradara lewat `skala`."""
    src = src if isinstance(src, dict) else {}
    assets = []
    for a in src.get("aset") or []:
        if not (isinstance(a, dict) and re.fullmatch(r"blend_\d+", str(a.get("id") or "")) and a.get("berkas")):
            continue
        try:
            kotak = [[float(v) for v in a["kotak"][0]], [float(v) for v in a["kotak"][1]]]
            tinggi, fps = float(a.get("tinggi") or 0), float(a.get("fps") or 24)
            anim = [{"nama": str(x["nama"])[:60], "detik": round(float(x.get("detik") or 0), 2)}
                    for x in a.get("animasi") or [] if isinstance(x, dict) and x.get("nama")]
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        if len(kotak[0]) != 3 or len(kotak[1]) != 3 or kotak[1][2] - kotak[0][2] < 1e-6 or not 0.001 <= tinggi <= 500:
            continue
        names = {x["nama"] for x in anim}
        assets.append({"id": a["id"], "nama": str(a.get("nama") or "")[:120], "catatan": str(a.get("catatan") or "")[:500],
                       "berkas": str(a["berkas"]), "lihat": str(a.get("lihat") or ""),
                       "peran": "tokoh" if a.get("peran") == "tokoh" else "benda", "tinggi": round(tinggi, 4),
                       "objek": [str(n) for n in a.get("objek") or []], "kotak": kotak, "fps": fps, "animasi": anim,
                       "diam": a.get("diam") if a.get("diam") in names else "",
                       "jalan": a.get("jalan") if a.get("jalan") in names else "",
                       "bergerak": int(a.get("bergerak") or 0),
                       "ukuran_dari": a.get("ukuran_dari") if a.get("ukuran_dari") in ASET_UKURAN else "berkas"})
    clips = []
    for k in src.get("klip") or []:
        if not (isinstance(k, dict) and re.fullmatch(r"video_\d+", str(k.get("id") or "")) and k.get("berkas")):
            continue
        try:
            dur = float(k.get("durasi") or 0)
        except (TypeError, ValueError):
            continue
        if dur < klip_asli.MIN_DETIK:
            continue
        clips.append({"id": k["id"], "nama": str(k.get("nama") or "")[:120], "catatan": str(k.get("catatan") or "")[:500],
                      "berkas": str(k["berkas"]), "lihat": str(k.get("lihat") or ""), "durasi": round(dur, 2),
                      "w": int(k.get("w") or 0), "h": int(k.get("h") or 0), "audio": bool(k.get("audio")),
                      "hdr": bool(k.get("hdr")),
                      "suara": "asli" if k.get("suara") == "asli" and k.get("audio") else "narator",
                      "tampilan": "penuh" if k.get("tampilan") == "penuh" else "utuh"})
    imgs = []
    for g in src.get("gambar") or []:
        if isinstance(g, dict) and re.fullmatch(r"foto_\d+", str(g.get("id") or "")) and g.get("berkas"):
            imgs.append({"id": g["id"], "nama": str(g.get("nama") or "")[:120], "catatan": str(g.get("catatan") or "")[:500],
                         "berkas": str(g["berkas"]), "lihat": str(g.get("lihat") or g["berkas"]),
                         "w": int(g.get("w") or 0), "h": int(g.get("h") or 0), "alpha": bool(g.get("alpha"))})
    gaya = str(src.get("gaya") or "")
    lib = []
    for a in src.get("pustaka") or []:
        if not (isinstance(a, dict) and a.get("jenis") in ("tokoh", "benda")
                and re.fullmatch(r"[a-z0-9_]{1,30}", str(a.get("id") or ""))):
            continue
        item = {"jenis": a["jenis"], "id": a["id"], "nama": str(a.get("nama") or a["id"])[:80],
                "deskripsi": str(a.get("deskripsi") or "")[:400]}
        if a["jenis"] == "tokoh":
            if not isinstance(a.get("spec"), dict):
                continue
            item["spec"] = a["spec"]
        else:
            try:
                item["lebar"], item["tinggi"] = round(float(a.get("lebar") or 0.5), 3), round(float(a.get("tinggi") or 0.5), 3)
            except (TypeError, ValueError):
                item["lebar"] = item["tinggi"] = 0.5
            item["sendi"] = [str(j) for j in a.get("sendi") or [] if str(j) in SENDI_KATA]
        lib.append(item)
    gerak = str(src.get("gerak_tokoh") or "")
    promo = src.get("jenis") == "promosi"
    return {"gaya": gaya if gaya in GAYA else "", "teks_layar": bool(src.get("teks_layar")),
            "jenis": "promosi" if promo else "", "gambar": imgs[:IMAGES_MAX],
            "klip": clips[:klip_asli.MAKS], "aset": assets[:ASET_MAKS], "pustaka": lib[:PUSTAKA_MAKS],
            "gerak_tokoh": gerak if gerak in GERAK_SPEC else "",
            # efek promosi (kilau, sorot, sinar, konfeti, peralihan): hanya ada artinya di video promosi
            "efek_promosi": bool(promo and src.get("efek_promosi"))}


def _gerak_rule() -> str:
    """Daftar pustaka gerak (gerak_bebas yang sudah pernah dirancang) untuk sutradara."""
    from agents import gerak_agent
    rows = [f'    - "{g["id"]}"{" (repeating)" if g["ulang"] else ""}: {g["deskripsi"] or g["nama"]}'
            for g in gerak_agent.daftar()][:200]
    return ("\n  MOTION LIBRARY (ready gerak_bebas motions):\n" + "\n".join(rows)) if rows else \
        "\n  MOTION LIBRARY: still empty."


def _pustaka_rule(lib: list[dict]) -> str:
    """Aturan sutradara tentang aset pustaka pilihan pengguna (tokoh dan benda dari halaman Aset)."""
    tokoh = [f'  - id "{a["id"]}", name "{a["nama"]}": {a["deskripsi"] or a["nama"]}' for a in lib if a["jenis"] == "tokoh"]
    benda = []
    for a in lib:
        if a["jenis"] != "benda":
            continue
        gerak = "; ".join(k for k in dict.fromkeys(SENDI_KATA[j] for j in a["sendi"]) if k)
        benda.append(f'  - "{a["id"]}" ({a["nama"]}): {a["deskripsi"] or a["nama"]} About {a["lebar"]:g} m wide and '
                     f'{a["tinggi"]:g} m tall. ' + (f"It moves: {gerak}." if gerak else "It is static."))
    return PUSTAKA.format(tokoh=PUSTAKA_TOKOH.format(list="\n".join(tokoh)) if tokoh else "",
                          benda=PUSTAKA_BENDA.format(list="\n".join(benda)) if benda else "")


def cast_specs(script: dict) -> dict:
    """Rancangan tiap tokoh film: dari naskahnya; tokoh pustaka pilihan pengguna memakai rancangan dari halaman Aset;
    film bergerak halus memberi tokoh lain pengaturan gerak halus. Film tanpa keduanya: persis isi naskahnya."""
    specs = {c["id"]: c for c in script["tokoh"]}
    o = options(script)
    lib = {a["id"]: a["spec"] for a in o["pustaka"] if a["jenis"] == "tokoh"}
    halus = GERAK_SPEC.get(o["gerak_tokoh"])
    if not lib and not halus:
        return specs
    out = {}
    for cid, c in specs.items():
        c = dict(lib[cid], id=cid) if cid in lib else c
        if halus and not isinstance(c.get("gerak"), dict):
            c = dict(c, gerak=dict(halus))
        out[cid] = c
    return out


def _apply_options(script: dict, opts: dict | None) -> dict:
    """Catat pilihan film di naskah (hanya yang bukan bawaan, supaya naskah film lama tidak berubah)."""
    o = options(opts)
    if o["gaya"] == "auto":   # belum diputuskan (lihat make): naskah tidak pernah menyimpan "auto"
        o["gaya"] = ""
    for key in OPT_KEYS:
        if o[key]:
            script[key] = o[key]
        else:
            script.pop(key, None)
    return script


def pick_style(brief: str, opts: dict | None = None) -> tuple[str, str]:
    """Gaya gambar "Biar Claude yang pilih": Claude memilih satu gaya dari isi bahan videonya.
    Mengembalikan (kunci gaya: "" = realistis atau salah satu GAYA_RENDER, alasan singkat)."""
    o = options(opts)
    ask = (f"BRIEF:\n{str(brief)[:4000]}\n\nKind of video: "
           f"{'product promotion' if o['jenis'] == 'promosi' else 'story / explainer'}."
           + (f" The client supplied {len(o['gambar'])} picture(s) of the product, which are shown as they are in "
              f"every style." if o["gambar"] else ""))
    ans = script_agent.ask(ask, STYLE_SCHEMA, STYLE_PICK, timeout=300)
    gaya = str(ans.get("gaya") or "")
    return (gaya if gaya in GAYA_RENDER else ""), str(ans.get("alasan") or "").strip()[:200]


def _auto_style(brief: str, out_dir: Path, opts: dict | None, log=print) -> str:
    """Putuskan gaya untuk pilihan "auto" SEKALI per film (tersimpan di gaya_pilihan.json, supaya film yang
    dilanjutkan tidak berganti gaya di tengah jalan). Claude gagal menjawab -> gaya realistis."""
    gp = out_dir / "gaya_pilihan.json"
    try:
        gaya = json.loads(gp.read_text(encoding="utf-8")).get("gaya")
        if gaya == "" or gaya in GAYA_RENDER:
            return gaya
    except (OSError, ValueError, AttributeError):
        pass
    try:
        gaya, why = pick_style(brief, opts)
    except Exception as e:  # noqa: BLE001 - tanpa pilihan Claude pun film tetap dibuat
        log(f"   WARNING gaya gambar tidak bisa dipilih Claude ({e}); memakai gaya realistis")
        return ""
    gp.write_text(json.dumps({"gaya": gaya, "alasan": why}, ensure_ascii=False), encoding="utf-8")
    log(f"   Gaya gambar pilihan Claude: {GAYA[gaya].split(' — ')[0]}" + (f" ({why})" if why else ""))
    return gaya


def _images_text(imgs: list[dict]) -> str:
    lines = []
    for g in imgs:
        shape = "wide" if g["w"] > 1.25 * g["h"] else ("tall" if g["h"] > 1.25 * g["w"] else "about square")
        lines.append(f'  - {g["id"]}: {g["w"]}x{g["h"]} px ({shape}), transparent background: '
                     f'{"yes" if g["alpha"] else "no"}; file "{g["nama"]}"; client note: {g["catatan"] or "-"}')
    return "\n".join(lines)


def _image_files(opts: dict | None) -> list[str]:
    """Berkas gambar pengguna (versi kecil) untuk diperlihatkan ke Claude saat menulis naskah."""
    return [g["lihat"] for g in options(opts)["gambar"] if Path(g["lihat"]).is_file()]


# ------------------------------------------------------------------ aset Blender milik pengguna
def _assets_text(assets: list[dict]) -> str:
    lines = []
    for a in assets:
        (x0, y0, z0), (x1, y1, z1) = a["kotak"]
        k = a["tinggi"] / max(z1 - z0, 1e-6)
        size = (f'{ASET_UKURAN[a["ukuran_dari"]]}: {a["tinggi"]:.3g} m tall, {(x1 - x0) * k:.3g} m wide, '
                f'{(y1 - y0) * k:.3g} m deep at `skala` 1')
        other = [x for x in a["animasi"] if x["nama"] not in (a["diam"], a["jalan"])]
        anim = (f'idle animation: {"yes" if a["diam"] else "no"}; walk animation: {"yes" if a["jalan"] else "NO"}; '
                f'other animations: ' + (", ".join(f'"{x["nama"]}" ({x["detik"]:g} s)' for x in other) or "none"))
        if a["bergerak"]:
            anim += "; has moving parts of its own"
        lines.append(f'  - {a["id"]}: {"CHARACTER" if a["peran"] == "tokoh" else "PRODUCT/OBJECT"}; {size}; {anim}; '
                     f'file "{a["nama"]}"; client note: {a["catatan"] or "-"}')
    return "\n".join(lines)


def _assets_rule(o: dict) -> str:
    """Aturan aset Blender untuk Claude (o = hasil options())."""
    named = any(x["nama"] not in (a["diam"], a["jalan"]) for a in o["aset"] for x in a["animasi"])
    rule = ASSETS.format(list=_assets_text(o["aset"]), anim=ASSET_ANIM if named else "")
    if o["jenis"] == "promosi" and any(a["peran"] == "benda" for a in o["aset"]):
        rule += ASSET_PROMO
    return rule


def _asset_files(opts: dict | None) -> list[str]:
    """Gambar cuplikan aset Blender pengguna untuk diperlihatkan ke Claude saat menulis naskah."""
    return [a["lihat"] for a in options(opts)["aset"] if a["lihat"] and Path(a["lihat"]).is_file()]


def _attach(opts: dict | None) -> tuple[str, list[str]]:
    """Lampiran untuk permintaan naskah pertama: gambar pengguna, cuplikan aset Blender, lalu lembar cuplikan klip
    -> (kalimat tambahan untuk Claude, daftar berkas gambar berurutan)."""
    shown, models, clips = _image_files(opts), _asset_files(opts), _clip_files(opts)
    ask = IMG_ASK.format(n=len(shown)) if shown else ""
    ask += AST_ASK.format(n=len(models), where="after the client images" if shown else "below") if models else ""
    ask += VID_ASK.format(n=len(clips), where=("after the pictures of the client's 3D assets" if models else
                                               "after the client images" if shown else "below")) if clips else ""
    return ask, shown + models + clips


# ------------------------------------------------------------------ klip video asli milik pengguna
def _clips_text(clips: list[dict], wide: bool) -> str:
    lines = []
    for k in clips:
        shape = "wide" if k["w"] > 1.25 * k["h"] else ("tall" if k["h"] > 1.25 * k["w"] else "about square")
        same = abs((k["w"] / max(k["h"], 1)) / ((16 / 9) if wide else (9 / 16)) - 1.0) < 0.015
        fit = ("fills the screen" if same else
               "fills the screen, its edges are cropped" if k["tampilan"] == "penuh" else
               "shown whole in the middle of the screen, the rest of the screen is a blurred copy of it")
        sound = ("OWN SOUND (the narrator is silent while it plays)" if k["suara"] == "asli"
                 else "narrator (its own sound is muted)")
        lines.append(f'  - {k["id"]}: {k["durasi"]:.1f} s long, {k["w"]}x{k["h"]} px ({shape}; {fit}); sound: {sound}; '
                     f'file "{k["nama"]}"; client note: {k["catatan"] or "-"}')
    return "\n".join(lines)


def _clip_files(opts: dict | None) -> list[str]:
    """Lembar cuplikan klip video pengguna untuk diperlihatkan ke Claude."""
    return [k["lihat"] for k in options(opts)["klip"] if k["lihat"] and Path(k["lihat"]).is_file()]


def _with_clips(script: dict, sheets: list) -> tuple[list, str]:
    """Gambar untuk koreksi/tata ulang: cuplikan adegan + lembar cuplikan klip (dengan keterangannya untuk Claude)."""
    extra = _clip_files(script)
    if not extra:
        return list(sheets or []), ""
    return list(sheets or []) + extra, CLIP_NOTE.format(n=len(extra), ids=", ".join(k["id"] for k in options(script)["klip"]))


def _is_video(sc: dict) -> bool:
    return bool(isinstance((sc or {}).get("video"), dict) and sc["video"].get("id"))


def _own_sound(sc: dict) -> bool:
    """Adegan klip bersuara asli (setelah tidy_videos): potongannya punya akhir; narator diam."""
    try:
        return _is_video(sc) and float(sc["video"].get("sampai") or 0) > float(sc["video"].get("dari") or 0)
    except (TypeError, ValueError):
        return False


def scene_clip(script: dict, idx: int) -> dict | None:
    """Klip video asli yang diputar adegan ini (None = adegan animasi)."""
    sc = script["adegan"][idx]
    if not _is_video(sc):
        return None
    return next((k for k in options(script)["klip"] if k["id"] == sc["video"]["id"]), None)


def tidy_videos(script: dict, scenes: list | None = None) -> dict:
    """Rapikan isian `video` tiap adegan (atau hanya `scenes`). Film tanpa klip tidak disentuh sama sekali.

    Adegan video: id klip harus dikenal, potongannya dijepit ke panjang klip, penataan 3D-nya dikosongkan (tidak
    dipakai), teks layarnya hanya kartu/pita. Klip bersuara asli: narasinya dikosongkan dan potongannya punya akhir
    (`sampai`); klip bernarator: `sampai` = 0 (panjangnya mengikuti narasi)."""
    if not isinstance(script, dict):
        return script
    clips = {k["id"]: k for k in options(script)["klip"]}
    if not clips:
        return script

    def num(x):
        try:
            return float(x or 0)
        except (TypeError, ValueError):
            return 0.0

    for sc in (script.get("adegan") or []) if scenes is None else scenes:
        v = sc.get("video") if isinstance(sc.get("video"), dict) else {}
        k = clips.get(str(v.get("id") or "").strip())
        if not k:
            sc["video"] = dict(NO_VIDEO)
            continue
        total = k["durasi"]
        dari, sampai = min(max(num(v.get("dari")), 0.0), max(total - 1.0, 0.0)), 0.0
        if k["suara"] == "asli":
            sampai = num(v.get("sampai"))
            if sampai < dari + OWN_MIN:
                sampai = dari + OWN_STD
            sampai = min(sampai, total, dari + OWN_MAX)
            dari = max(0.0, min(dari, sampai - OWN_MIN))
            sc["narasi"] = ""
        sc["video"] = {"id": k["id"], "dari": round(dari, 2), "sampai": round(sampai, 2)}
        for key in ("tokoh", "figuran", "gerak_benda", "efek", "kamera"):
            if key in sc:
                sc[key] = []
        if "teks" in sc:
            sc["teks"] = [t for t in sc.get("teks") or [] if isinstance(t, dict) and t.get("jenis") in ("kartu", "pita")]
    return script


def _keep_videos(new: dict, old: dict) -> dict:
    """Koreksi PENATAAN tidak mengganti adegan mana yang memutar video asli: isian `video` ikut dari rencana lama."""
    if (isinstance(new, dict) and options(old)["klip"]
            and len(new.get("adegan") or []) == len(old.get("adegan") or [])):
        for a, b in zip(new["adegan"], old["adegan"]):
            a["video"] = copy.deepcopy(b.get("video") or NO_VIDEO)
    return new


def _scene_tag(script: dict, idx: int) -> str:
    """Keterangan untuk Claude di daftar adegan: adegan ini memutar video asli ("" untuk adegan animasi)."""
    k = scene_clip(script, idx)
    if not k:
        return ""
    v = script["adegan"][idx]["video"]
    if k["suara"] == "asli":
        return f" [REAL VIDEO {k['id']}, seconds {v['dari']:g}-{v['sampai']:g}, own sound, no narration]"
    return f" [REAL VIDEO {k['id']} from second {v['dari']:g}, clip is {k['durasi']:g} s long]"


def _spoken(script: dict) -> int:
    """Jumlah kata narasi + setara-kata adegan klip bersuara asli (detiknya ikut memakai jatah durasi film).
    Film tanpa klip: sama dengan jumlah kata narasinya."""
    extra = sum(_est_duration(sc) for sc in script["adegan"] if _own_sound(sc))
    return _count_words(script) + int(extra * WORDS_PER_SEC)


def video_notes(script: dict, first: int = 0, last: int | None = None) -> list[str]:
    """Pemeriksaan otomatis pemakaian klip video asli (teks Inggris untuk Claude); [] untuk film tanpa klip."""
    clips = {k["id"]: k for k in options(script)["klip"]}
    if not clips:
        return []
    scenes = script["adegan"]
    last = len(scenes) if last is None else last
    vid = [i for i in range(len(scenes)) if scene_clip(script, i)]
    notes = []
    if first == 0 and last == len(scenes):
        unused = [c for c in clips if not any(scenes[i]["video"]["id"] == c for i in vid)]
        if unused:
            notes.append(f"The client's video clip(s) {', '.join(unused)} are not used in any scene: every clip must be "
                         "played by at least one video scene (set the `video` of a fitting scene, or add a scene).")
        if len(scenes) > 2 and len(scenes) - len(vid) < len(scenes) / 3:
            notes.append(f"Only {len(scenes) - len(vid)} of {len(scenes)} scenes are animated: the film must cut between "
                         "animation and real footage, keep at least a third of the scenes animated.")
    i = first
    while i < last:
        j = i
        while i in vid and j + 1 < last and (j + 1) in vid:
            j += 1
        if j - i >= 2:
            notes.append(f"Scenes {i + 1}-{j + 1} are {j - i + 1} video scenes in a row: put an animated scene between "
                         "them (never more than 2 video scenes in a row).")
        i = j + 1
    spans = []
    for i in vid:
        k, v = clips[scenes[i]["video"]["id"]], scenes[i]["video"]
        need = _est_duration(scenes[i])
        a, b = float(v["dari"]), float(v["dari"]) + need
        if k["suara"] != "asli" and first <= i < last and need > k["durasi"] - a + 0.3:
            if k["durasi"] >= need:
                notes.append(f"Scene {i + 1}: its narration needs about {need:.0f} s, but only {k['durasi'] - a:.0f} s of "
                             f"{k['id']} are left after second {a:.0f}: start earlier (`dari` at most "
                             f"{max(k['durasi'] - need, 0):.0f}) or shorten the narration.")
            else:
                notes.append(f"Scene {i + 1}: its narration needs about {need:.0f} s, but {k['id']} is only "
                             f"{k['durasi']:.0f} s long: shorten the narration to at most {int(k['durasi'] * 1.6)} words, "
                             "or split it over this video scene and an animated scene.")
        for j, cid, c, d in spans:
            if cid == k["id"] and min(b, d) - max(a, c) > 1.0 and (first <= i < last or first <= j < last):
                notes.append(f"Scenes {j + 1} and {i + 1} show the same stretch of {cid} (seconds {max(a, c):.0f}-"
                             f"{min(b, d):.0f}): give them stretches that do not overlap.")
        spans.append((i, k["id"], a, min(b, k["durasi"])))
    return notes


def _render(scene: dict, out_dir: Path, **kw) -> dict:
    """Satu adegan -> gambar / klip / laporan: adegan animasi dikerjakan Blender, adegan video asli dipotong dari
    klip pengguna (agents/klip_asli.py; bentuk keluarannya sama)."""
    return (klip_asli if scene.get("klip_asli") else B).render(scene, out_dir, **kw)


def system_prompt(wide: bool = False, long: bool = False, opts: dict | None = None) -> str:
    """Aturan sutradara untuk Claude. wide = layar mendatar 16:9 (YouTube); long = video panjang yang ditulis per bab;
    opts = pilihan film (atau naskahnya): teks di layar, video promosi, gambar pengguna."""
    o = options(opts)
    teks_rule = TEKS_ON if o["teks_layar"] else TEKS_OFF
    extra = PROMO.format(teks=PROMO_TEKS if o["teks_layar"] else "") if o["jenis"] == "promosi" else ""
    if o["efek_promosi"]:
        extra += PROMO_FX.format(list=_list(catalog.EFEK_PROMO),
                                 peralihan=_list({f'"{k}"': v for k, v in catalog.PERALIHAN.items()}))
    if o["gambar"]:
        extra += IMAGES.format(list=_images_text(o["gambar"]))
    if o["aset"]:
        extra += _assets_rule(o)
    if o["klip"]:
        extra += VIDEOS.replace("<<LIST>>", _clips_text(o["klip"], wide)).replace("<<WPS>>", f"{WORDS_PER_SEC:g}")
    if o["gaya"] == "isometrik":   # satu-satunya gaya yang mengubah sudut pandang: sutradara harus tahu
        extra += ISO_RULE
    if o["pustaka"]:
        extra += _pustaka_rule(o["pustaka"])
    gerak_lib = _gerak_rule()
    key = (bool(wide), bool(long), teks_rule, extra, gerak_lib)
    if key in _SYSTEM:
        return _SYSTEM[key]
    kind = "long (several minutes)" if long else "short"
    shape = "horizontal (16:9) 3D video for YouTube" if wide else "vertical (9:16) 3D video for Reels/Shorts"
    frame = FRAME_WIDE if wide else FRAME_TALL
    cast_n = "1-8" if long else "1-5"
    places = ("use at least one set for every 3-4 scenes (a video of 25 scenes needs 7 sets or more)." if long else
              "use at least 3 different sets (4-5 sets for 8-9 scenes).")
    rule5 = RULE5.format(places=places)
    stage_x = "-4.5..4.5" if wide else "-2.5..2.5"
    if wide:
        dress = ("Dress the middle ground densely ACROSS THE WHOLE WIDTH of the picture (trees, bushes, houses, fences,\n"
                 "  rocks at y 4-25 from x -16 to 16: the wide screen shows far to the left and right) and add 3-5 \"bukit\" far\n"
                 "  away (y 120-170, spread over x -110..110). Every scene starts from this base layout. Indoors\n"
                 "  (`ruang` \"dalam\") build the room instead: floor and back/side walls as declared objects, furniture\n"
                 "  and the things on it, no landscape.")
        crowd = ("The screen is WIDE:\n"
                 "  make a crowd area wider than deep (x span 6-9 m, y span 4-6 m) so the crowd fills the frame from left to\n"
                 "  right instead of becoming a small far-away cluster.")
    else:
        dress = ("Dress the middle ground densely (trees, bushes, houses, fences, rocks at\n"
                 "  y 4-25) and add 1-3 \"bukit\" far away (y 120-170). Every scene starts from this base layout.\n"
                 "  Indoors (`ruang` \"dalam\") build the room instead: floor and back/side walls as declared objects,\n"
                 "  furniture and the things on it, no landscape.")
        crowd = ("The screen is TALL:\n"
                 "  make a crowd area DEEP rather than wide (x span at most 5 m, y span 4-10 m) so the crowd fills the frame from\n"
                 "  bottom to top instead of becoming a thin row of tiny people.")
    scenes = ("the video is long, so it is written in CHAPTERS (`bab`) of 5-8 scenes each; the user message says\n"
              "which part to write now." if long else "6-9 scenes.")
    _SYSTEM[key] = f"""You are the writer AND director of a {kind} {shape}.
ONE narrator voice tells the story and the picture shows what the narration is ABOUT: stylized 3D cartoon people
(about 1.45 m tall, 3 heads high, with real shoulders, arms and legs) acting it out, or, when the narration is about a
THING, a place or a phenomenon, that thing ITSELF with nobody in the picture. Sets and objects are REALISTIC and
detailed (real materials: wood, metal, stone, cloth, water), all built by code. You output the complete plan as
JSON. The viewer must be
able to follow the story with the sound OFF. After you answer, the engine builds every scene and CHECKS it
automatically (are all extras placed, is every character and crowd actually on screen, are faces visible, does a
moving object hit someone); plans that fail the check are sent back, so follow the rules below exactly.

THE FIVE RULES (a plan that breaks them is rejected):
1. SHOW WHAT IS SAID. Every scene must literally depict its narration: the things named are on screen, the verbs
   are performed with the matching `aksi`, tools are in hands (`pegang`), things that move use `gerak_benda`.
   NUMBERS MATTER: if the narration says 5 witnesses, show exactly 5 extras; "200 workers", "an army", "a crowd"
   means `figuran` with 24-40 people. Never let two characters stand in for a crowd. Whenever a scene has `figuran`,
   at least ONE shot must target "figuran" (bidikan "lebar", ketinggian "tinggi") at the moment the narration
   mentions them, so the whole crowd is counted on screen. In `bukti_visual` state in one sentence what the viewer
   sees that proves the narration (who or what, how many, doing what, with what).
   SUBJECT FIRST: before you stage a scene, decide what its narration is ABOUT. About people (somebody does, says,
   discovers or feels something): characters act it out. About a THING, a PLACE or a PHENOMENON (a planet, a star,
   the Moon, a volcano, a river, an animal, a machine, a ship, a building, a storm): show THAT THING ITSELF, big, in
   the place where it really is and moving the way it really moves (`gerak_benda`, `efek`, `cuaca`), with `tokoh` []
   and `figuran` []. A scene does NOT need people. Never stage people who stand beside a model, globe, poster or
   board of the thing and point at it: narration about a planet shows the planet in space (a set with tanah
   "angkasa"), narration about a volcano shows the volcano erupting, narration about a locomotive shows the
   locomotive running. Bring people in only for the sentences that are about people (who found it, who announced
   it, who was hurt, who cheered). A video about things may play many scenes in a row, or all of them, without a
   single person; if nobody ever appears, `tokoh` of the plan is [].
   NAMED THINGS ARE SHOWN, BIG AND REAL: every thing the narration names (a mango, a horse, turmeric, a jar of
   honey, a tool, a machine, an ingredient) is its own object and gets a shot of its own in which it fills the
   picture: `target` = that id alone, bidikan "medium" or "full". When the narration LISTS several things, show
   them ONE AFTER ANOTHER, one short shot per thing in the order they are named; a wide shot of all of them
   together is at most a 1-second opening and never the only view. Things smaller than 0.6 m (fruit, vegetables,
   bottles, jars, tools, food, small products) are shown at their REAL size where they really are (on a table, a
   crate, a plant, the ground, in a hand) and the camera goes close: bidikan "detail" (macro) makes them fill the
   picture, ketinggian "tanah" or "rendah" for things on the ground. Only when there is no natural place may you
   showcase one floating (point [x, y, z] at z 0.9-1.3, `skala` up to 3, turning slowly). Never leave a named
   thing as a tiny dot in a field.
2. FRAME IT RIGHT: NOT TOO FAR, NOT TOO CLOSE. {frame}
3. KEEP IT MOVING. Scenes are short (narration of 8-18 words). Every character does 2-4 different actions per scene
   with no idle gaps; actions last 15-45% of the scene. Walks cover 2-5 m; use "lari" for urgency or joy. Cut the
   camera every 1.5-3 seconds (3-6 shots per scene). Give every character an `ekspresi` that fits the moment.
   In a scene WITHOUT characters the things carry the motion: at least one thing moves during the whole scene
   (`gerak_benda` "gerak", "keliling" or "putar", or `efek`/`cuaca`), the camera itself travels ("putar", "dorong",
   "naik", "turun", "ikuti") in 2-3 shots, and every shot names the object ids it frames in `target` (never []): the
   hero object whole and large, never cut by the frame edge and never tiny in an empty picture.
4. KEEP IT CLEAR. Each object stands on its own spot, nothing overlaps, hero objects are fully visible and big enough
   to recognize. Characters face the camera or are "cheated" toward it; show backs only briefly. Faces stay visible:
   a held object is never raised in front of a face, and a character wearing a wide hat ("caping") is not filmed from
   above. Extras need free ground: do not put a crowd `area` on top of a solid object (house, cart, train); flat
   things people can stand on (rails, road, floor) are fine. A moving object (train, cart, boat, plane on the ground)
   must never pass through people: keep its whole path at least 1.5 m away from every character and crowd area.
{rule5}
STORY: narration in the requested language, a hook in the first sentence, one idea per scene, a satisfying ending.
Use only facts from the brief; never invent dates or numbers. An IMAGINED story (a "what if", a day in someone's life,
fiction) may invent its everyday situations, people and places freely, but never fake statistics, dates or real
names. `narasi` is plain text (no stage directions, emoji or quote marks). Respect the word budget given by the user.
NARRATIVE VOICE: choose the voice that fits the brief (follow the brief when it asks for one):
- STORYTELLER (third person): the usual choice for history, explainers and tales about other people.
- FIRST PERSON ("aku"): the main character tells what happens to them; the narration is their inner voice, honest
  and personal. The words "POV" or "sudut pandang" in a brief mean this (or second person).
- SECOND PERSON ("kamu"): puts the viewer in the main character's shoes ("Kamu bangun, mau beli kopi, ...").
With first or second person the main character is on screen in nearly every scene and the camera follows THEM:
what happens to them, what they try, how they react. There is still only one voice: what other people say is
reported by the narration ("kasirnya cuma menggeleng") and shown by their actions, not performed as dialogue.
SHOW LIFE, NOT TALK: tell the story through what people DO: everyday tasks with objects in their hands (paying,
queueing, cooking, repairing, carrying, counting money), the interactions (memberi, bersalaman, ...), gerak_bebas
for anything specific, and honest reactions (kaget, sedih, marah, tertawa, lari). Do NOT fill scenes with people
who stand facing each other nodding, pointing and talking: "bicara" only while the narration reports that someone
speaks, and never as the main action of two scenes in a row. In a "what if" or consequence story every scene is a
NEW concrete situation in a NEW place (the cashier, the petrol station, the market, the ATM queue, home), and the
trouble grows from scene to scene.

CHARACTERS (`tokoh`): only the people the narration really needs ([] when the video shows no people at all, see
SUBJECT FIRST). Design every named character ({cast_n}) plus one generic template for each kind of extra
(e.g. "pekerja", "warga", "prajurit"). Options:
{B._options_text()}
  Give them clearly different silhouettes, colors, motifs and accessories that fit their role and era.

OBJECTS (`benda`): every object that is not a built-in, declared ONCE: `id` (short lowercase with underscores) and
`deskripsi` (precise English: what it is, its parts and construction details, the material and real color of each
part, real size in meters; the characters are 1.45 m tall). Set `genggam` true for items held
in a hand (axe, shovel, torch, flag, sword, map, telescope, book, hammer). A `genggam` object is built STANDING UPRIGHT
(long axis vertical, grip at the bottom): in a fist it points up, and placed in a set it stands on end like a post. So
when the story also needs that thing LYING on the ground, laid in a row or stacked (sleepers on a track bed, planks,
logs, pipes), declare a SECOND object for it with `genggam` false whose description says it lies flat with its long
axis along X (e.g. `bantalan_rebah`), and use that one in sets. There is NO limit on the number of objects: declare
every object the story needs so that each thing the narration names is really shown, and never leave out, drop or
merge an object because of how many there already are. Declare each thing once and reuse it wherever it appears
again (every NEW object takes a few minutes to build). Smoke, steam, fire, explosions, dust, splashes, rain, snow
and birds are NOT objects: never declare them in `benda`; use `efek` and `cuaca` of the scene, which really move.
Every object is placed with its own z = 0 on the ground
(the engine never lifts one object onto another), so when one thing rides or stands on another (train on a track, cart
on a bridge, boat on a water surface) state the shared height in BOTH descriptions with the same number, e.g. track:
"rail tops at z = 0.28", train: "the bottom of every wheel is at z = 0.28". Anything people walk on (track bed, road,
floor, carpet) must be at most 0.1 m thick. Animals and vehicles are objects too, and the engine animates them by
itself when `gerak_benda` moves them (legs step, wheels roll, head, tail and ears move; propellers, flags and
pendulums always move): so in `deskripsi` name the parts that move in real life (four legs, head, tail, ears, wheels
with spokes, propeller) and say which way the thing faces ("its length along the X axis, head/front at +X"), and move
it at a believable speed (ox cart about 0.5-1 m/s, walking animal 1-1.5, horse trot 3-4, car or train 6-15).
Objects are SCULPTED IN DETAIL from `deskripsi`, so describe what makes the thing look real, not just its name: the
true shape and proportions, the colours and how they change over the surface (a ripe mango: green near the stem
turning yellow-orange, a red blush on one side, small brown specks), the surface (glossy, waxy, furry, rough), the
small parts that make it recognisable (stem and leaves, label and cap, handle, seeds, a cut face showing the
inside), and EVERYTHING ON IT THAT MOVES in real life: leaves and stalks sway, a tail swishes, ears flick, the
surface of a liquid ripples, wheels roll, blades spin. Whatever moves in reality must move in the film: the object's
own parts move by themselves, you move the whole object with `gerak_benda`, and smoke, steam, fire, splashes and
dust come from `efek`.
Built-ins (no declaration needed):
{_list(catalog.PROPERTI)}

WORLD: meters, Z up. The camera stands on the -Y side looking toward +Y: +Y is "into the distance", +X is screen
right. The acting area is x {stage_x}, y -0.5..3.5. Clouds are added automatically; NOTHING else is added unless you list it.
LOCATIONS (`lokasi`): the sets (how many: see rule 5), each with `id`, kind of place `ruang`, ground, its usual time of
day (one scene can show it at another time with its own `waktu`) and haze `kabut` (0.3 clear .. 0.8 hazy):
  ruang:
{_list(catalog.RUANG)}
  EVERY THING IN A SET MUST BELONG THERE. Fill each set as densely as a real place of that kind, but only with what
  really is in such a place: an office has desks, chairs, computers, files, shelves, a water dispenser, potted plants,
  never grass, fallen leaves, pebbles or soil; a kitchen has a stove, pots, shelves, jars; a papaya garden has rows of
  papaya trees, beds of soil, fallen leaves, a fence and houses behind. Each set also lists:
  `tabur`: small things lying on the ground that the engine scatters thickly around the action and wherever the
  camera looks, ONLY those that occur in this place ([] when none fits; indoors at most "sampah_kertas" for a messy
  storeroom):
{_list(catalog.TABUR)}
  `latar_belakang`: 2-6 kinds of objects (built-ins or declared objects) that fill the distance in EVERY direction
  the camera looks, so no shot shows bare ground or empty horizon (village: "pohon", "rumah", "pagar", "kelapa",
  "semak"; city: "gedung", "pohon", "tiang"; coast: "kelapa", "perahu"; small world: big leaves or stalks). [] for
  `ruang` "dalam": a room is closed by its own walls, which you declare as objects and place in `properti`.
  `latar_depan`: 0-3 kinds of SMALL objects that may appear close to the lens at a lower corner of close shots as a
  natural frame (garden: "semak" or a declared leafy plant; office: a declared potted plant or a coffee cup); [] if
  nothing fits.
  tanah:
{_list(catalog.TANAH)}
  waktu:
{_list(catalog.WAKTU)}
  `properti`: what stands in the set. `jenis` = a built-in or a declared object id. Give an `id` ("" if none) to any
  item that the camera targets, characters face, or that moves. Placement: explicit points `di` [[x, y], ...] (or
  [x, y, z] to float) with `jumlah` 0, OR scattering with `jumlah` > 0 inside `area` [x_min, x_max, y_min, y_max] and
  `di` []. `pola` "baris" lines the scattered items up in neat rows inside `area` (an orchard, a field of crops, rows
  of desks or chairs, market stalls), "" = scattered naturally. `skala` 1 = real size, `putar` degrees (0 = front
  faces the camera). `warna`: "" = the item's own
  colours, or "#rrggbb" to recolour a built-in that has one main colour (planets, "bintang", the leaves of "pohon",
  "semak" and "pinus", the walls of "rumah" and "gedung"); it is ignored for declared objects. Scattered items
  automatically avoid characters, the camera and other objects. {dress}
  SMALL WORLDS (`ruang` "kecil"): the camera is the size of an insect. Declare the big surface (a leaf, a tabletop,
  the cut face of a fruit) as an object and lay it as the floor under the acting area at a size that fills the
  shots (several metres wide), and the small things on it (insects, seeds, drops, crumbs) as declared objects sized
  so they fill a "detail" or "closeup" shot; `latar_belakang` = huge blurred stalks, leaves or table things.
  BIG things need distance: the centre of an item must lie at least half its own width behind the acting area
  (a hill 70 m wide belongs at y 45 or more, a building 14 m deep at y 14 or more). Placed nearer, it swallows the
  stage: the actors stand inside it and the camera sees only its wall.
  Give every set its own landscape: vary the far background ("gunung", "bukit", a row of "gedung", a forest of
  "pinus" or "pohon", "kelapa" on a coast) and lay a "sungai", "jalan" or "jalan_aspal" through the middle ground
  where it fits; scatter "ilalang" along water and field edges.
  SPACE SETS (tanah "angkasa"): outer space, for scenes about planets, stars, moons, asteroids, comets, satellites
  and spacecraft. There is no ground, no weather (`cuaca` "cerah") and nobody stands there (`tokoh` and `figuran`
  of its scenes are []). The rules above about dressing the middle ground and adding hills do NOT apply: use no
  hills, trees, buildings or other landscape built-ins. EVERYTHING floats: give every item explicit points
  [x, y, z] with z 3-40 (z = the lowest point of the item). Compose in depth: the hero body at y 14-35, a "bintang"
  (the star; planets are lit from it, so place it where the light should come from: off to one side at the same
  depth for a half-lit planet, far behind at y 60-140 for a silhouette or a transit) and other planets or moons
  smaller and farther away; scatter "batu" (skala 1-5, `jumlah` + `area`) as an asteroid field: scattered items
  float at random heights. Real distances and sizes cannot be shown: compress them so that all the bodies the
  narration names are in the picture, clearly different in size and `warna`. Let things MOVE during the whole
  scene: a planet circles its star with `gerak_benda` "keliling" (`ke` = [x, y] of the star, `derajat` 20-90 per
  scene; in a transit the planet passes between the camera and the star), moons circle planets, a spacecraft
  travels with "gerak". Bodies not covered by the built-ins (a comet, a satellite, a telescope in orbit, a rocket)
  are declared in `benda` like any other object. Two space sets must look different too: another hero body, another
  star colour, rings, moons, an asteroid field. Sentences about people (astronomers announcing, a crowd cheering)
  play in normal sets on the ground.

SCENES (`adegan`): {scenes} All times `mulai`/`selesai` are FRACTIONS of the scene length (0 start, 1 end).
- `waktu`: "" = the set's own time of day; or another one, to show the same set at dawn, dusk, night or under clouds.
- `cuaca`: the weather of this scene:
{_list(catalog.CUACA)}
- `tokoh`: who is in the scene. `posisi` [x, y]; `hadap` = facing when not walking: "kamera", an id (character or
  object), or degrees as a string ("0" toward camera, "90" screen right, "-90" screen left). `pegang` = id of a
  carried object or "" (declare it in `benda`). `cara_pegang` = how it is carried ("" = in one hand):
{_list(catalog.CARA_PEGANG)}
  `berat_pegang` = how heavy it feels ("" = light): {", ".join(catalog.BERAT_BENDA)}. `pegang_kedua` +
  `cara_pegang_kedua` = a second carried object ("" if none). `cara` of an aksi is only for angkat_benda and bawa
  (else ""). `aksi` (fill `ke` only for jalan/lari/menendang, `ke_hadap` only for hadap, `sasaran` only
  for the interactions and tunjuk, `gerak` only for gerak_bebas, else [] and ""):
{_list(catalog.AKSI)}
  INTERACTIONS (menendang, bersalaman, berpelukan, tos, memberi, menepuk_bahu, meraih, tunjuk at something):
  `sasaran` = the id of the other character or of the object. The engine itself walks the character to the right
  distance and turns both toward each other, so no jalan/hadap is needed before it; the partner of bersalaman,
  berpelukan, tos and memberi joins in automatically (do not write the matching action for the partner). Give
  bersalaman/berpelukan/memberi at least 1.5 s and the others at least 1 s. menendang: `sasaran` = a small object
  lying on the ground in the set with an `id` (a ball: "bola_sepak"); `ke` = [x, y] where it should roll ([] =
  straight ahead). memberi: the giver holds the object (`pegang`); afterwards the receiver holds it.
  Make interactions and gerak_bebas readable: put the two characters (or the character and the object) side by side
  across the screen (different x, about the same y) so the camera sees them in profile, target both, "full" or
  "medium", `sudut` within -30..30 (a character doing gerak_bebas while facing "kamera" turns three-quarter by
  itself, so its hands stay visible). Never shoot them from behind.
  SITTING ("duduk", or a gerak_bebas done sitting such as typing or sewing): declare a seat object (chair, stool,
  bench, sofa) at the character's spot and, for desk work, the desk/table it works at; set the character's `hadap`
  to the desk id. The engine puts the seat right under the character, the desk in front of it at hand height, and
  keeps the character seated until it walks or stands for an action. A worker behind a desk is hidden by the
  monitor from the front: film desk work from the side or three-quarter (`sudut` 50..90 or -50..-90), over the
  shoulder ("bahu") or POV at the screen.
  SHOW WHAT THE NARRATION SAYS PEOPLE DO, in detail: pick the matching action; when nothing in the list fits
  (tying shoelaces, sweeping, rowing, hammering, hanging laundry, praying, bowing, ...) use "gerak_bebas" with
  `gerak` = an id from the MOTION LIBRARY, or for a new motion "new_id: short precise description of the body
  movement" (new_id = snake_case, 1-3 words). A new motion is designed once (it costs extra time) and saved for
  later films, so reuse library motions when they fit.{gerak_lib}
  Use "bicara" while the narration quotes or describes that character speaking.
- `figuran`: crowds/extras. `dasar` = id of the template character (colors and builds are varied automatically),
  `jumlah` up to 40, spread inside `area` (about 1 m2 per person; keep it near the action, e.g. y 3-12), all doing
  `aksi` out of sync, facing `hadap`, optionally holding `pegang`. [] if the scene has no extras. {crowd}
- `gerak_benda`: animate a location item by its `id`:
{_list(catalog.AKSI_BENDA)}
  `ke` = [x, y, z] for gerak, [x, y] of the centre for keliling (else []); `derajat` for putar and keliling (else
  0). [] if nothing moves.
- `efek`: things in the air that move by themselves ([] if none):
{_list(catalog.EFEK)}
  `di` = [x, y, z] where it comes from (z = height above the ground, e.g. the top of a chimney). `ikut` = id of a
  location item that the effect is attached to ("" if none): `di` is then the offset from that item's own origin and
  the effect travels with it (smoke from the chimney of a moving locomotive, dust behind a truck, fire on a falling
  plane). asap/uap/api/debu/burung last from `mulai` to `selesai` (0 and 1 = the whole scene); ledakan and percikan
  happen at `mulai`. Keep fire and explosions at least 2.5 m away from characters and extras unless the narration
  says they are hit, and let the people nearby react right after an explosion (kaget, lari, jongkok, jatuh).
- `teks`: {teks_rule}
- `kamera`: 3-6 shots covering 0..1 without gaps (one every 1.5-3 s of narration). `target` = ids of characters and/or objects to frame (the camera
  frames them automatically; [] = all main characters, so in a scene without characters always list object ids).
  Add the word "figuran" to frame the whole crowd too: do
  this whenever the narration is about the crowd or its number.
  jenis:
{_list(catalog.KAMERA)}
  bidikan (how much the target fills the screen) and `bidikan_akhir` (same value = no zoom):
{_list(catalog.BIDIKAN)}
  `sudut` -> `sudut_akhir`: degrees around the target (0 front, negative from screen left, positive from the right;
  orbit and jalur may go all the way round, but faces of people who act or react stay visible). ketinggian:
{_list(catalog.KETINGGIAN)}
  Optional fine control (0 = automatic): `elevasi` -> `elevasi_akhir` = camera height angle in degrees (-20 looking
  up from below .. 89 straight down; overrides ketinggian), `lensa` -> `lensa_akhir` = focal length in mm (18-120),
  `miring` -> `miring_akhir` = camera roll in degrees (-25..25). `jalur` only for jenis "jalur" (else []).{extra}"""
    return _SYSTEM[key]


SYSTEM = system_prompt()   # aturan film pendek tegak (nama lama; pakai system_prompt() untuk bentuk lain)


def _stills(text: str, wide: bool) -> str:
    """Cuplikan adegan layar mendatar ditumpuk atas-bawah (bukan kiri-kanan): keterangannya ikut diganti."""
    if not wide:
        return text
    return (text.replace("(left = early in the scene, right = late)", "(top = early in the scene, bottom = late)")
            .replace("(left = early, right = late)", "(top = early, bottom = late)"))

REVIEW = """You are now reviewing your own plan. Below is the plan (JSON) and, for each scene, one image holding two
rendered stills (left = early in the scene, right = late). Judge them like a strict director against the five rules:
1. SHOW WHAT IS SAID: does each scene visibly depict its narration, including how many people there are? SUBJECT
   FIRST: is a scene whose narration is about a THING (a planet, a machine, a volcano, an animal) showing that thing
   itself, big and moving, in the place where it really is? If it shows people standing beside a model, board or
   globe of it, restage it without people (`tokoh` [], `figuran` []) in a fitting set.
2. FRAME IT RIGHT: is anything too close (heads, hats, hands, feet or the hero object cut by the frame edge)?
   is anything too far (tiny characters, dead empty space)?
3. KEEP IT MOVING: enough distinct actions, expressions and camera changes?
4. KEEP IT CLEAR: anything overlapping, cut off at the frame edge, hidden, facing away, or unrecognizable?
5. KEEP IT FRESH: does the picture change from scene to scene (place, time of day, weather, effects, kind of shot),
   and is there life in every scene besides the main characters? Do the stills of different scenes look alike?
6. ON-SCREEN TEXT (only if your rules give this video on-screen text): is every item short, readable, attached to
   the right character or object, clear of faces and of the hero object, and saying only what the narration says?
Also keep the narration within the word budget ({words} words now, budget {budget}).
Below the scene list is the AUTOMATIC CHECK of each built scene (measured by the engine, in Indonesian): how many
extras were placed and seen, per-shot visibility of each character (di_layar = share of the shot on screen, wajah =
share with the face visible, tinggi_layar = character height as a share of the screen height), and problems found.
Every line marked [SERIUS] MUST be fixed; fix the other warnings too unless the story truly needs them.
After it comes the VARIETY CHECK (automatic): fix every line of it as well.
Fix every problem you see by changing positions, actions, extras, objects, `waktu`, `cuaca`, `efek`, camera
`jenis`/targets/bidikan/sudut/ketinggian, or the narration. Do not move a crowd `area` onto a solid object and do not break what already works.
Return the COMPLETE corrected plan in the same JSON format (unchanged parts stay as they are)."""

REVISE = """The video made from your plan is FINISHED and the client has watched it. Below are: the client's requests
(in Indonesian), the scene list, the AUTOMATIC CHECK of each built scene (measured by the engine, in Indonesian:
extras placed and seen, per-shot visibility of each character — di_layar = share of the shot on screen, wajah = share
with the face visible, tinggi_layar = character height as a share of the screen height — and problems found), the
plan (JSON), and one image per scene holding two rendered stills of the current plan (left = early, right = late).

THE CLIENT'S REQUESTS HAVE TOP PRIORITY. Carry out every one of them so that the change is clearly visible in the
scene(s) it refers to. "Adegan 3" means Scene 3; a time such as "detik 12" is a moment in the finished video (the
time range of each scene is in the scene list). How to make each kind of change:
- staging, extras, actions, expressions, held items, moving objects, camera: change that scene (the five rules still
  apply to everything you change).
- weather, the time of day of one scene, smoke, fire, explosions, dust, splashes, birds: `cuaca`, `waktu` and `efek`
  of that scene.
- on-screen text (speech bubbles, labels, number cards, banners): `teks` of that scene, if your rules give this video
  on-screen text; if they do not, leave `teks` [] and say in `ringkasan` that this film was made without it.
- how a character looks (clothes, colors, hair, hat, build): edit that character in `tokoh`.
- how an object looks: rewrite its `deskripsi` in `benda` completely (precise English: its parts, colors, real size
  in meters) and put its id in `rancang_ulang_benda`; the object is then rebuilt from the new description. A built-in
  object cannot be rebuilt: declare a new object in `benda` (new id) and use it in its place.
- the set (ground, time of day, scenery): edit that location in `lokasi`.
- something new that the client asks for (an object, a held item, a character, a kind of extra, a set): declare it in
  `benda`, `tokoh` or `lokasi` and use it in the scene; new objects are built automatically. There is NO limit on how
  many objects, characters or sets the video has, and the usual counts in your rules do not apply to a client's
  request: never remove, replace or refuse one thing to make room for another.
<<NARASI>>
Everything the client did NOT ask about stays EXACTLY as it is (copy it unchanged), except lines that the automatic
check marks [SERIUS], which you also fix. Do not move a crowd `area` onto a solid object.

Answer with:
- `rencana`: the COMPLETE plan in the same JSON format, with the changes applied.
- `rancang_ulang_benda`: ids of the objects whose `deskripsi` you rewrote ([] if none).
- `ringkasan`: in Indonesian, one short line per change you made, each starting with its scene ("Adegan 3: ...").
  If a request could not be carried out, say so plainly in its own line, with the reason."""

NARASI_LOCKED = ("- narration: the voice-over is ALREADY RECORDED. Keep every `narasi` exactly as it is and keep the same "
                 "scenes in the same order. If the client asks to change the narration, do not do it and say so in "
                 "`ringkasan`.")
NARASI_OPEN = ("- narration: the client allows it to change. Rewrite `narasi` ONLY in the scenes where the client asks for "
               "it (same language, about the same number of words, plain text); every other `narasi` stays exactly as "
               "it is. Keep the same scenes in the same order (do not add or remove scenes).")

REPAIR = """The engine built your corrected plan and its automatic check still reports the problems listed below (in
Indonesian). Fix ONLY these problems with the smallest possible changes (positions, crowd areas, object paths, camera
targets/bidikan/sudut/ketinggian, `hadap`); do not change the narration or anything that is not involved.
Return the COMPLETE plan in the same JSON format."""


# ------------------------------------------------------------------ 1. naskah
def _count_words(script: dict) -> int:
    return sum(len(a["narasi"].split()) for a in script["adegan"])


def _wide(script: dict) -> bool:
    """Film berlayar mendatar 16:9? (naskah lama tanpa `format` = tegak)"""
    return (script or {}).get("format") == "mendatar"


def _chapters(script: dict) -> list[tuple[int, int]]:
    """Rentang indeks adegan [awal, akhir) tiap bab. Film pendek = satu bab berisi semua adegan."""
    n, out, a = len(script["adegan"]), [], 0
    for c in script.get("bab") or []:
        m = int(c.get("jumlah") or 0)
        if m > 0:
            out.append((a, a + m))
            a += m
    return out if out and a == n else [(0, n)]


def _is_long(script: dict) -> bool:
    """Video panjang = naskahnya dibagi ke dalam beberapa bab (dikerjakan Claude bab demi bab)."""
    return len(_chapters(script)) > 1


def _title(script: dict, k: int) -> str:
    bab = [c for c in script.get("bab") or [] if int(c.get("jumlah") or 0) > 0]
    return str(bab[k].get("judul") or "").strip() if k < len(bab) else ""


chapter_ranges, chapter_title = _chapters, _title   # dipakai halaman film (films.py)


def _carry(old: dict, new: dict) -> dict:
    """Keterangan film yang bukan tulisan Claude (bentuk layar, pembagian bab, jumlah latar minimal permintaan
    pengguna) ikut ke rencana hasil koreksinya."""
    if isinstance(new, dict):
        for key in ("format", "bab", "latar_min", "benda_v2", "kamera_v", "latar_v") + OPT_KEYS:
            if key in old:
                new[key] = old[key]
    return new


def _sub(script: dict, a: int, b: int) -> dict:
    """Rencana satu bab: dunia film (tokoh, benda, lokasi) + adegan a..b-1 (objek adegannya sama, bukan salinan)."""
    sub = {k: script[k] for k in ("judul", "tokoh", "benda", "lokasi")}
    sub["adegan"] = script["adegan"][a:b]
    return _carry({"format": script.get("format") or "tegak",
                   **{k: script[k] for k in OPT_KEYS + ("benda_v2", "kamera_v", "latar_v") if k in script}}, sub)


def _plan_json(script: dict) -> str:
    """Rencana untuk dibaca Claude: hanya bagian yang ia tulis (tanpa keterangan bentuk layar / pembagian bab)."""
    return json.dumps({k: script[k] for k in ("judul", "tokoh", "benda", "lokasi", "adegan") if k in script},
                      ensure_ascii=False)


def _world_json(script: dict) -> str:
    return json.dumps({k: script[k] for k in ("tokoh", "benda", "lokasi")}, ensure_ascii=False)


SETS_ASK = ("\n\nCLIENT REQUIREMENT ABOUT SETS: the scenes of this video must play in AT LEAST {n} different sets. "
            "Declare at least {n} `lokasi` that look clearly different from each other (rule 5: another ground, another "
            "landscape, another dominant structure, other colours) and stage at least one scene in every one of them. "
            "This number replaces the number of sets named in rule 5. If the video has fewer than {n} scenes, give "
            "every scene its own set.")
MORE_SETS = """The client requires that the scenes of this video play in at least {need} different sets, but your plan
uses only {have} ({ids}). Add {more} more: declare new `lokasi` that look clearly different from the existing ones and
from each other (rule 5: another ground, another landscape, another dominant structure, other colours; build them
from built-ins and objects that are already declared, or declare new objects if the story needs them) and move scenes
into them where the narration allows it: another place the story mentions, or another corner of the same place.
Restage every scene you move completely for its new set (positions, extras, moving objects, effects and camera targets
must use ids that exist there; the five rules apply). Keep every `narasi` exactly as it is, keep the same scenes in the
same order, and do not change the scenes that stay where they are. Return the COMPLETE plan in the same JSON format."""


def min_sets(value) -> int:
    """Jumlah latar minimal permintaan pengguna. 0 = terserah Claude (aturan 5); paling banyak SETS_MAX.
    Angka di bawah 2 tidak membatasi apa pun, jadi dianggap 0."""
    try:
        n = int(float(str(value).strip() or 0)) if value is not None else 0
    except (TypeError, ValueError):
        return 0
    return min(n, SETS_MAX) if n >= 2 else 0


def sets_used(script: dict) -> list[str]:
    """Id latar yang benar-benar dipakai adegan, urut kemunculan (lokasi tak dikenal = lokasi pertama, seperti mesin)."""
    known = [x.get("id") for x in script.get("lokasi") or [] if x.get("id")]
    out = []
    for sc in script.get("adegan") or []:
        if _is_video(sc):   # adegan video asli tidak bermain di latar mana pun
            continue
        loc = sc.get("lokasi") if sc.get("lokasi") in known else (known[0] if known else None)
        if loc and loc not in out:
            out.append(loc)
    return out


def sets_short(script: dict) -> tuple[int, int]:
    """(jumlah latar yang dipakai, jumlah yang wajib). Yang wajib = permintaan pengguna, tetapi tidak pernah melebihi
    jumlah adegan (satu adegan hanya bisa bermain di satu latar); 0 kalau pengguna tidak meminta apa-apa."""
    return len(sets_used(script)), min(min_sets(script.get("latar_min")),
                                        sum(1 for sc in script.get("adegan") or [] if not _is_video(sc)))


def write_script(brief: str, seconds: int = 40, language: str = "Bahasa Indonesia", wide: bool = False,
                 sets: int = 0, opts: dict | None = None) -> dict:
    """sets = jumlah latar minimal permintaan pengguna (0 = terserah Claude); tersimpan di naskah sebagai latar_min.
    opts = pilihan film (gaya gambar, teks di layar, video promosi, gambar pengguna); ikut tersimpan di naskah."""
    budget = int(seconds * WORDS_PER_SEC)
    need = min_sets(sets)
    more, files = _attach(opts)
    ask = (f"BRIEF:\n{brief}\n\nLanguage of the narration: {language}. Word budget: {budget} words of narration in "
           f"total (about {seconds} seconds). Do not exceed it.") + (SETS_ASK.format(n=need) if need else "")
    ask += more
    script = script_agent.ask(ask, _schema(SCRIPT_SCHEMA, opts), system_prompt(wide, False, opts),
                              images=files or None)
    script["format"] = "mendatar" if wide else "tegak"
    script["benda_v2"] = True   # film baru: benda rancangan lama (bentuk dasar) dirancang ulang supaya rinci
    script["kamera_v"] = 2      # film baru: bingkai rapat & kamera bebas (adegan film lama tetap seperti semula)
    script["latar_v"] = 2       # film baru: isi latar menurut jenis tempatnya (ruang, tabur, latar belakang/depan)
    if need:
        script["latar_min"] = need
    return tidy_videos(_apply_options(script, opts))


def add_sets(script: dict) -> dict:
    """Jumlah latar permintaan pengguna belum terpenuhi: Claude menambah latar dan memindahkan adegan ke sana.
    Narasi, jumlah dan urutan adegan tetap."""
    have, need = sets_short(script)
    ask = (MORE_SETS.format(need=need, have=have, ids=", ".join(sets_used(script)), more=need - have) +
           "\n\nPLAN:\n" + _plan_json(script))
    fixed = script_agent.ask(ask, _schema(SCRIPT_SCHEMA, script), system_prompt(_wide(script), False, script))
    if len(fixed.get("adegan") or []) != len(script["adegan"]):
        raise RuntimeError("jumlah adegan berubah")
    for new, prev in zip(fixed["adegan"], script["adegan"]):
        new["narasi"] = prev["narasi"]
    return tidy_videos(_keep_videos(_carry(script, fixed), script))


def _facing(val):
    val = str(val or "").strip()
    try:
        return float(val)
    except ValueError:
        return val or 0


def scene_for_blender(script: dict, idx: int, duration: float, words: list[dict], quality: str) -> dict:
    """Ubah satu adegan naskah (waktu pecahan) menjadi adegan build.py (waktu detik). Adegan VIDEO ASLI menjadi
    adegan klip (kunci `klip_asli`) yang dikerjakan agents/klip_asli.py, bukan Blender (lihat _render)."""
    sc = script["adegan"][idx]
    klip = scene_clip(script, idx)
    if klip:
        v = sc["video"]
        return {"id": f"adegan_{idx + 1:02d}", "judul": script.get("judul", ""), "fps": FPS, "durasi": duration,
                "resolusi": [1920, 1080] if _wide(script) else [1080, 1920],
                "klip_asli": {"id": klip["id"], "berkas": klip["berkas"], "dari": float(v.get("dari") or 0),
                              "sampai": float(v.get("sampai") or 0), "durasi_klip": klip["durasi"], "w": klip["w"],
                              "h": klip["h"], "hdr": klip["hdr"], "audio": klip["audio"], "suara": klip["suara"],
                              "tampilan": klip["tampilan"]}}
    loc = next((x for x in script["lokasi"] if x["id"] == sc["lokasi"]), script["lokasi"][0])
    cast = {c["id"] for c in script["tokoh"]}
    specs = cast_specs(script)   # rancangan tokoh ikut di dalam adegan (film tidak bergantung koleksi)
    held = {b["id"] for b in script.get("benda", []) if b.get("genggam")}
    imgs = {g["id"]: g for g in options(script)["gambar"]}   # gambar pengguna (foto produk): benda siap pakai
    models = {a["id"]: a for a in options(script)["aset"]}   # aset Blender pengguna: benda siap pakai, apa adanya
    shown, used = set(), set()
    moves = {}
    for g in sc.get("gerak_benda") or []:
        s, e = float(g["mulai"]) * duration, float(g["selesai"]) * duration
        act = {"jenis": g["jenis"], "mulai": round(s, 2), "selesai": round(max(e, s + 0.3), 2)}
        if g["jenis"] == "animasi":   # gerakan bernama milik aset Blender (hanya dipakai kalau asetnya punya)
            if not g.get("nama"):
                continue
            act["nama"] = str(g["nama"])
        if g["jenis"] in ("gerak", "keliling"):
            if len(g.get("ke") or []) < 2:
                continue
            act["ke"] = g["ke"][:3]
        if g["jenis"] in ("putar", "keliling"):
            act["derajat"] = g.get("derajat") or 360
        moves.setdefault(g["id"], []).append(act)
    props, prop_ids = [], set()
    for p in loc["properti"]:
        if p["jenis"] in imgs:   # gambar pengguna: satu titik pasti; tidak diputar, tidak diwarnai, tidak disebar
            pts = [d for d in (p.get("di") or []) if len(d) >= 2][:1]
            if not pts:
                continue
            try:
                size = min(max(float(p.get("skala") or 1.0), 0.3), 4.0)
            except (TypeError, ValueError):
                size = 1.0
            item = {"jenis": p["jenis"], "skala": size, "di": pts}
            if p.get("id"):
                item["id"] = p["id"]
                if p["id"] in moves:
                    item["aksi"] = moves[p["id"]]
            shown.add(p["jenis"])
            prop_ids.update(filter(None, [item.get("id"), p["jenis"]]))
            props.append(item)
            continue
        if p["jenis"] in models:   # aset Blender pengguna: satu titik pasti; tidak diwarnai, tidak disebar
            m = models[p["jenis"]]
            pts = [d[:3] for d in (p.get("di") or []) if len(d) >= 2][:1]
            if not pts:
                continue
            lo, hi = ASET_SKALA[m["peran"]]
            t0, t1 = ASET_TINGGI[m["peran"]]      # ukuran akhirnya juga dibatasi (skala x tinggi aset)
            lo, hi = max(lo, t0 / m["tinggi"]), min(hi, t1 / m["tinggi"])
            try:
                size = min(max(float(p.get("skala") or 1.0), lo), max(hi, lo))
                turn = float(p.get("putar") or 0)
            except (TypeError, ValueError):
                size, turn = 1.0, 0.0
            item = {"jenis": p["jenis"], "skala": size, "di": pts, "putar": turn}
            if p.get("id"):
                item["id"] = p["id"]
                names = {x["nama"] for x in m["animasi"]}
                acts = [x for x in moves.get(p["id"], [])
                        if not (x["jenis"] == "animasi" and x.get("nama") not in names)
                        # aset tokoh tanpa gerakan jalan tidak dipindahkan: ia akan meluncur seperti patung
                        and not (x["jenis"] in ("gerak", "keliling") and m["peran"] == "tokoh" and not m["jalan"])]
                if acts:
                    item["aksi"] = acts
            used.add(p["jenis"])
            prop_ids.update(filter(None, [item.get("id"), p["jenis"]]))
            props.append(item)
            continue
        if re.fullmatch(r"blend_\d+", str(p["jenis"])):   # aset yang tidak ada di film ini
            continue
        item = {"jenis": p["jenis"], "skala": p.get("skala") or 1.0}
        if p.get("id"):
            item["id"] = p["id"]
        if p["jenis"] in catalog.PROPERTI and re.fullmatch(r"#[0-9a-fA-F]{6}", str(p.get("warna") or "")):
            item["warna"] = p["warna"].lower()   # hanya benda bawaan yang bisa diwarnai ulang
        if p.get("jumlah") and len(p.get("area") or []) == 4:
            item.update(jumlah=int(p["jumlah"]), area=p["area"])
            if p.get("pola") == "baris" and script.get("latar_v") == 2:
                item["pola"] = "baris"
        elif p.get("di"):
            item["di"] = [d for d in p["di"] if len(d) >= 2]
            if p["jenis"] not in ("batu", "pohon", "pohon_mati", "semak", "bukit", "gunung", "pinus", "kelapa", "ilalang"):
                item["putar"] = p.get("putar") or 0
            if item.get("id") in moves:
                acts = [x for x in moves[item["id"]] if x["jenis"] != "animasi"]
                if acts:
                    item["aksi"] = acts
            prop_ids.update(filter(None, [item.get("id"), p["jenis"]]))
        else:
            continue
        props.append(item)
    actors = []
    for a in sc["tokoh"]:
        if a["id"] not in cast or len(a.get("posisi") or []) < 2:
            continue
        acts, pos = [], a["posisi"][:2]
        for x in sorted(a["aksi"], key=lambda q: float(q["mulai"])):
            s, e = float(x["mulai"]) * duration, float(x["selesai"]) * duration
            act = {"jenis": x["jenis"], "mulai": round(s, 2), "selesai": round(max(e, s + 0.3), 2)}
            if x["jenis"] in ("jalan", "lari"):
                if len(x.get("ke") or []) < 2:
                    continue
                act["ke"] = x["ke"][:2]
                dist = ((act["ke"][0] - pos[0]) ** 2 + (act["ke"][1] - pos[1]) ** 2) ** 0.5
                vmin = RUN_MIN if x["jenis"] == "lari" else WALK_MIN
                if dist / max(act["selesai"] - act["mulai"], 0.1) < vmin:   # terlalu lambat -> tiba lebih cepat
                    act["selesai"] = round(act["mulai"] + max(dist / vmin, 0.25), 2)
                pos = act["ke"]
            elif x["jenis"] == "hadap":
                act["ke"] = _facing(x.get("ke_hadap"))
            elif x["jenis"] == "gerak_bebas":
                if not str(x.get("gerak") or "").strip():
                    continue
                act["gerak"] = str(x["gerak"]).strip()[:300]
            elif x["jenis"] in ("angkat_benda", "bawa", "taruh"):   # membawa benda (studio3d/build.py: Bawaan)
                sas = str(x.get("sasaran") or "").strip()
                cara = x.get("cara") if x.get("cara") in catalog.CARA_PEGANG else ""
                if x["jenis"] == "angkat_benda":
                    if not sas:
                        continue
                    act["sasaran"] = sas
                    act["berat"] = a.get("berat_pegang") or "sedang"
                elif x["jenis"] == "bawa":
                    if not cara:
                        continue
                    if sas:
                        act["benda"] = sas
                elif sas:
                    act["sasaran"] = sas
                if cara:
                    act["cara"] = cara
            if x["jenis"] in catalog.AKSI_SASARAN:
                sas = str(x.get("sasaran") or "").strip()
                if sas:
                    act["sasaran"] = sas
                elif x["jenis"] != "tunjuk":
                    continue        # interaksi tanpa sasaran tidak bisa dimainkan
                if x["jenis"] == "menendang" and len(x.get("ke") or []) >= 2:
                    act["ke"] = x["ke"][:2]
            elif x["jenis"] == "bicara":
                act["kata"] = [[w["start"], w["end"]] for w in words if s - 0.05 <= w["start"] <= e]
            acts.append(act)
        actor = {"id": a["id"], "karakter": a["id"], "_spec": specs[a["id"]], "posisi": a["posisi"][:2],
                 "hadap": _facing(a["hadap"]), "ekspresi": a.get("ekspresi") or "netral", "aksi": acts}
        if a.get("pegang") and a["pegang"] not in imgs and a["pegang"] not in models:
            actor["pegang"] = a["pegang"]
            if a.get("cara_pegang") in catalog.CARA_PEGANG and a["cara_pegang"] != "genggam":
                actor["cara_pegang"] = a["cara_pegang"]
        if a.get("berat_pegang") in catalog.BERAT_BENDA:
            actor["berat_pegang"] = a["berat_pegang"]
        if a.get("pegang_kedua") and a["pegang_kedua"] not in imgs and a["pegang_kedua"] not in models:
            actor["pegang_kedua"] = a["pegang_kedua"]
            if a.get("cara_pegang_kedua") in catalog.CARA_PEGANG:
                actor["cara_pegang_kedua"] = a["cara_pegang_kedua"]
        actors.append(actor)
    space = loc["tanah"] == "angkasa"
    if space:   # luar angkasa: tidak ada tanah untuk berdiri, jadi tidak ada orang
        actors = []
    ids = {a["id"] for a in actors}
    crowd = []
    for g in sc.get("figuran") or []:
        if space or g.get("dasar") not in cast or len(g.get("area") or []) != 4 or not g.get("jumlah"):
            continue
        item = {"dasar": g["dasar"], "_spec": specs[g["dasar"]], "jumlah": int(min(40, g["jumlah"])), "area": g["area"],
                "aksi": g.get("aksi") or "diam", "hadap": _facing(g.get("hadap") or "kamera")}
        if g.get("pegang") and g["pegang"] not in imgs and g["pegang"] not in models:
            item["pegang"] = g["pegang"]
        crowd.append(item)
    shots = []
    for c in sc["kamera"]:
        shot = {k: c[k] for k in ("jenis", "bidikan", "bidikan_akhir", "sudut", "sudut_akhir", "ketinggian")}
        for k in ("elevasi", "elevasi_akhir", "lensa", "lensa_akhir", "miring", "miring_akhir"):
            try:   # kendali halus kamera: hanya ditulis kalau diisi (adegan film lama tetap sama persis)
                v = float(c.get(k) or 0.0)
            except (TypeError, ValueError):
                continue
            if v:
                shot[k] = round(max(-89.0, min(v, 200.0 if "lensa" in k else 89.0)), 2)
        if c.get("jenis") == "jalur" and c.get("jalur"):
            shot["jalur"] = [p for p in c["jalur"] if isinstance(p, dict)][:6]
        shot["mulai"], shot["selesai"] = float(c["mulai"]) * duration, float(c["selesai"]) * duration
        shot["target"] = [t for t in c.get("target", []) if t in ids or t in prop_ids or (t == "figuran" and crowd)]
        shots.append(shot)
    efek = []
    promo_fx = options(script)["efek_promosi"]
    for e in sc.get("efek") or []:   # asap, api, ledakan, debu, ...: dibuat mesin, waktunya pecahan -> detik
        if e.get("jenis") not in catalog.EFEK and not (promo_fx and e.get("jenis") in catalog.EFEK_PROMO):
            continue
        try:
            di = [float(v) for v in (e.get("di") or [])[:3]]
            s, t = float(e.get("mulai") or 0.0), float(e.get("selesai") if e.get("selesai") is not None else 1.0)
            size = float(e.get("skala") or 1.0)
        except (TypeError, ValueError):
            continue
        ikut = e.get("ikut") if e.get("ikut") in prop_ids else ""
        if e["jenis"] in ("kilau", "sorot", "sinar") and not ikut:   # efek yang menempel pada produk: wajib ada bendanya
            continue
        if len(di) < 2 and not ikut and e["jenis"] != "burung":
            continue
        fx = {"jenis": e["jenis"], "di": di, "skala": round(min(max(size, 0.2), 12.0), 2),
              "mulai": round(max(0.0, min(s, 1.0)) * duration, 2),
              "selesai": round(max(0.0, min(max(t, s), 1.0)) * duration, 2)}
        if ikut:
            fx["ikut"] = ikut
        efek.append(fx)
    waktu = sc.get("waktu") if sc.get("waktu") in catalog.WAKTU else loc["waktu"]
    cuaca = sc.get("cuaca") if sc.get("cuaca") in catalog.CUACA else "cerah"
    if space:
        cuaca = "cerah"
    scene = {"id": f"adegan_{idx + 1:02d}", "judul": script.get("judul", ""), "fps": FPS, "durasi": duration,
             "resolusi": [1920, 1080] if _wide(script) else [1080, 1920], "kualitas": quality, "benih": 11,
             "lokasi": {"tanah": loc["tanah"], "waktu": waktu, "kabut": loc["kabut"], "cuaca": cuaca}, "efek": efek,
             "benda_info": {b["id"]: {"deskripsi": b["deskripsi"], "genggam": b.get("genggam", False)}
                            for b in script.get("benda", []) if b.get("id") not in imgs and b.get("id") not in models},
             "properti": props, "tokoh": actors, "figuran": crowd, "kamera": shots}
    if script.get("kamera_v") == 2:   # film baru: bingkai rapat, maket isometrik boleh berputar (studio3d/build.py)
        scene["kamera_v"] = 2
    if script.get("latar_v") == 2 and not space:   # film baru: isi latar menurut jenis tempatnya (relevan saja)
        scene["latar_v"] = 2
        ruang = loc.get("ruang") if loc.get("ruang") in catalog.RUANG else "luar"
        tabur = [k for k in dict.fromkeys(loc.get("tabur") or []) if k in catalog.TABUR]
        if ruang == "dalam":   # di dalam ruangan tidak ada rumput, daun gugur, atau tanah
            tabur = [k for k in tabur if k in catalog.TABUR_DALAM]
        lists = {k: [str(x).strip() for x in dict.fromkeys(loc.get(k) or []) if str(x).strip()
                     and str(x).strip() not in imgs and str(x).strip() not in models][:6]
                 for k in ("latar_belakang", "latar_depan")}
        if ruang == "dalam":
            lists["latar_belakang"] = []
        scene["lokasi"].update(ruang=ruang, tabur=tabur, **lists)
    # pilihan film: hanya ditulis kalau dipakai, supaya adegan film lama tetap sama persis (tidak dirender ulang)
    if script.get("gaya") in GAYA_RENDER:
        scene["gaya"] = script["gaya"]
    if shown:
        scene["gambar"] = {k: {"berkas": imgs[k]["berkas"], "w": imgs[k]["w"], "h": imgs[k]["h"],
                               "alpha": imgs[k]["alpha"]} for k in sorted(shown)}
    if used:   # aset Blender yang tampil di adegan ini (lihat studio3d/aset.py)
        scene["aset"] = {k: {key: models[k][key] for key in ("berkas", "objek", "kotak", "tinggi", "fps", "animasi",
                                                             "diam", "jalan", "peran")} for k in sorted(used)}
    if script.get("teks_layar"):
        scene["jangkar"] = True   # mesin mencatat titik tempel teks (kepala tokoh, puncak benda) -> jangkar.json
    return scene


def scene_texts(script: dict, idx: int) -> list[dict]:
    """Butir teks di layar satu adegan, sudah dirapikan ([] kalau film ini dibuat tanpa teks di layar). Balon kata
    hanya untuk tokoh yang ada di adegan itu; label untuk tokoh atau benda ber-id di latarnya."""
    if not script.get("teks_layar"):
        return []
    sc = script["adegan"][idx]
    if scene_clip(script, idx):   # di atas video asli: hanya kartu angka & pita (tidak ada tokoh/benda untuk ditempeli)
        return [it for it in teks_layar.clean_items(sc.get("teks"), set()) if it["jenis"] in ("kartu", "pita")]
    loc = next((x for x in script["lokasi"] if x["id"] == sc["lokasi"]), script["lokasi"][0])
    cast = set() if loc["tanah"] == "angkasa" else {a.get("id") for a in sc.get("tokoh") or []}
    things = {p.get("id") for p in loc["properti"] if p.get("id")} | {p["jenis"] for p in loc["properti"] if p.get("di")}
    items = teks_layar.clean_items(sc.get("teks"), {x for x in cast | things if x})
    return [it for it in items if it["jenis"] != "balon" or it["ikut"] in cast]


def _png_size(path) -> tuple[int, int]:
    with open(path, "rb") as f:
        head = f.read(24)
    return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")


# ------------------------------------------------------------------ 2. pemeriksaan storyboard
def _est_duration(sc: dict) -> float:
    if _own_sound(sc):   # klip bersuara asli: adegannya sepanjang potongan klipnya
        return float(sc["video"]["sampai"]) - float(sc["video"]["dari"])
    return max(2.5, len(sc["narasi"].split()) * 0.42 + TAIL)


def storyboard(script: dict, out_dir: Path, log=print, progress=None, idxs=None) -> tuple[list[Path], list[dict]]:
    """Render 2 gambar cepat per adegan (perkiraan durasi dari jumlah kata) dan gabungkan berdampingan (layar tegak)
    atau atas-bawah (layar mendatar).

    idxs = indeks adegan yang dikerjakan (bawaan: semua). Mengembalikan (lembar gambar, laporan pemeriksaan otomatis)
    untuk adegan-adegan itu, berurutan. progress(pecahan 0..1, pesan) opsional.
    """
    prog = progress or (lambda frac, msg="": None)
    sb = out_dir / "storyboard"
    sb.mkdir(exist_ok=True)
    up = bool(script.get("benda_v2"))   # film baru: benda rancangan lama ikut dirancang ulang (rinci)
    new = [b for b in script.get("benda") or []
           if b.get("id") and not (B.prop_current if up else B.prop_known)(B._slug(b["id"]))]
    if new:
        prog(0.0, f"Claude merancang {len(new)} benda secara rinci (±10-20 menit) ...")
    B.design_many(script.get("benda") or [], script.get("judul", ""), log, upgrade=up)   # dirancang bersamaan
    sheets, reports = [], []
    idxs = list(range(len(script["adegan"]))) if idxs is None else list(idxs)
    n_sc, base = len(script["adegan"]), (0.6 if new else 0.0)
    stack = "vstack" if _wide(script) else "hstack"
    for j, i in enumerate(idxs):
        sc = script["adegan"][i]
        prog(base + (1 - base) * j / max(len(idxs), 1), f"Cuplikan adegan {i + 1}/{n_sc} ...")
        dur = _est_duration(sc)
        scene = scene_for_blender(script, i, dur, [], "cepat")
        n = round(dur * FPS)
        f1, f2 = max(1, int(n * 0.3)), max(2, int(n * 0.8))
        res = _render(scene, sb / f"a{i + 1:02d}", preview=True, stills=[f1, f2],
                       log=lambda s: log("   " + s) if s.startswith(("INFO benda", "INFO gerak", "WARNING gerak")) else None)
        texts = scene_texts(script, i)
        if texts:   # Claude harus melihat teks layarnya juga (menutupi wajah? salah tempel?)
            try:
                anchors = teks_layar.read_anchors(sb / f"a{i + 1:02d}")
                for j, fr in enumerate((f1, f2)):
                    img = Path(res["images"][j])
                    ass = teks_layar.still(texts, anchors, fr, n, *_png_size(img))
                    if ass:
                        res["images"][j] = teks_layar.burn_still(FFMPEG, img, ass, img.with_name("t_" + img.name))
            except Exception as e:   # noqa: BLE001 - cuplikan tanpa teks masih berguna
                log(f"   WARNING teks layar cuplikan adegan {i + 1} dilewati: {e}")
        sheet = sb / f"adegan_{i + 1:02d}.jpg"
        subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-i", str(res["images"][0]), "-i", str(res["images"][1]),
                        "-filter_complex", f"[0][1]{stack}=inputs=2,scale=760:-2", "-q:v", "4", str(sheet)],
                       check=True, creationflags=B.NO_WINDOW)
        sheets.append(sheet)
        reports.append(res.get("report") or {})
    return sheets, reports


def check_text(reports: list[dict], first: int = 0) -> str:
    """Laporan pemeriksaan otomatis sebagai teks ringkas untuk Claude. first = indeks adegan dari laporan pertama."""
    out = []
    for i, r in enumerate(reports, start=first):
        out.append(f"Scene {i + 1}:")
        for g in r.get("figuran") or []:
            out.append(f"  figuran {g['dasar']}: diminta {g['diminta']}, ditempatkan {g['ditempatkan']}, di luar area "
                       f"{g['di_luar_area']}")
        if r.get("jumlah_figuran"):
            out.append(f"  figuran terlihat di layar paling banyak {r.get('figuran_terlihat_maks', 0)} dari {r['jumlah_figuran']}")
        for s in r.get("shot") or []:
            who = "; ".join(f"{k} di_layar {v['di_layar']} wajah {v['wajah']} tinggi_layar {v['tinggi_layar']}"
                            for k, v in (s.get("tokoh") or {}).items()) or "tidak ada tokoh utama di layar"
            out.append(f"  shot {s['shot']} ({s.get('bidikan')}, target {s.get('target')}): {who}; figuran di layar "
                       f"{s.get('figuran_di_layar', 0)}")
        out += [f"  [SERIUS] {m}" for m in r.get("serius") or []]
        out += [f"  peringatan: {m}" for m in r.get("peringatan") or []]
    return "\n".join(out)


def problems(reports: list[dict], serious_only: bool = True, first: int = 0) -> list[str]:
    out = []
    for i, r in enumerate(reports, start=first):
        out += [f"adegan {i + 1}: {m}" for m in r.get("serius") or []]
        if not serious_only:
            out += [f"adegan {i + 1}: (peringatan) {m}" for m in r.get("peringatan") or []]
    return out


def variety_notes(script: dict, first: int = 0, last: int | None = None) -> list[str]:
    """Pemeriksaan variasi otomatis (teks Inggris untuk Claude) atas adegan first..last-1: jumlah latar yang
    diminta pengguna (hanya kalau seluruh film diperiksa), deretan adegan yang latarnya sama persis, bidikan yang
    itu-itu saja, dan adegan tanpa kehidupan selain tokoh utama."""
    scenes = script["adegan"]
    last = len(scenes) if last is None else last
    locs = {x.get("id"): x for x in script.get("lokasi") or []}

    def look(i):
        sc = scenes[i]
        if _is_video(sc):   # adegan video asli: gambarnya selalu lain dari adegan animasi di sekitarnya
            return ("video", i, "")
        return (sc.get("lokasi"), sc.get("waktu") or (locs.get(sc.get("lokasi")) or {}).get("waktu"),
                sc.get("cuaca") or "cerah")

    notes, i = [], first
    if first == 0 and last == len(scenes):   # seluruh film: jumlah latar permintaan pengguna
        have, need = sets_short(script)
        if have < need:
            notes.append(f"The client requires at least {need} different sets, but the scenes play in only {have} "
                         f"({', '.join(sets_used(script))}): declare {need - have} more `lokasi` that look clearly "
                         "different (another ground, landscape, dominant structure) and move scenes into them, so that "
                         f"at least {need} sets are each used by at least one scene.")
    while i < last:
        j = i
        while j + 1 < last and look(j + 1) == look(i):
            j += 1
        if j - i >= 2:
            notes.append(f"Scenes {i + 1}-{j + 1} all play in set '{look(i)[0]}' with the same time of day and weather, "
                         f"so the picture does not change for {j - i + 1} scenes: give some of them another `waktu` or "
                         "`cuaca`, add `efek`, or use another set.")
        i = j + 1
    staged = [k for k in range(first, last) if scenes[k].get("kamera")]
    shots = [c for k in staged for c in scenes[k]["kamera"]]
    n = len(shots)
    if n >= 6:
        kinds = [c.get("jenis") for c in shots]
        few = [str(k + 1) for k in staged if len(scenes[k].get("kamera") or []) < 3]
        if few and script.get("kamera_v") == 2:
            notes.append("Scenes with fewer than 3 shots: " + ", ".join(few) + ". Cut every 1.5-3 seconds.")
        rep = sum(1 for k in staged for x, y in zip(scenes[k]["kamera"], scenes[k]["kamera"][1:])
                  if x.get("jenis") == y.get("jenis"))
        if rep and script.get("kamera_v") == 2:
            notes.append(f"{rep} times a shot repeats the `jenis` of the shot right before it: change one of them.")
        if kinds.count("dorong") > 0.5 * n:
            notes.append(f"{kinds.count('dorong')} of {n} camera shots are \"dorong\": replace some with \"putar\", "
                         "\"naik\", \"turun\", \"ikuti\" or \"genggam\".")
        heights = [c.get("ketinggian") for c in shots]
        if heights.count("normal") > 0.7 * n:
            notes.append(f"{heights.count('normal')} of {n} shots are at eye level (\"normal\"): use \"rendah\", "
                         "\"tinggi\" and \"burung\" as well.")
        unused = [k for k in catalog.KAMERA if k not in kinds]
        if n >= 12 and unused:
            notes.append("Camera moves never used: " + ", ".join(unused) + ".")
    same = [f"{b + 1}" for a, b in zip(staged, staged[1:]) if b == a + 1 and all(
        scenes[a]["kamera"][0].get(key) == scenes[b]["kamera"][0].get(key) for key in ("jenis", "bidikan", "ketinggian"))]
    if same:
        notes.append("These scenes open with exactly the same kind of shot as the scene before them: "
                     + ", ".join(same) + ". Open them differently.")
    if script.get("latar_v") == 2:   # film baru: isi latar harus cocok dengan jenis tempatnya
        for loc in script.get("lokasi") or []:
            luar_saja = [k for k in loc.get("tabur") or [] if k not in catalog.TABUR_DALAM]
            if loc.get("ruang") == "dalam" and luar_saja:
                notes.append(f"Set '{loc.get('id')}' is indoors but its `tabur` lists outdoor things "
                             f"({', '.join(luar_saja)}): remove them; they will not be shown.")
            if loc.get("ruang") != "dalam" and loc.get("tanah") != "angkasa" and not loc.get("latar_belakang"):
                notes.append(f"Set '{loc.get('id')}' has no `latar_belakang`: list 2-6 kinds of objects that fill "
                             "its distance (only things that belong there).")
    if script.get("kamera_v") == 2:   # film baru: latar harus padat di sekitar tempat tokoh beraksi
        for lid, n_dekat, jenis in _sepi(script, staged, 14 if script.get("latar_v") == 2 else 10):
            notes.append(f"Set '{lid}' looks empty: only {n_dekat} set pieces within 5 m of where the characters act "
                         f"({', '.join(jenis) or 'none'}). Add 8-15 more pieces of at least 4 kinds 1-4 m around and "
                         "behind the action and a few on the camera side (plants, crates, stalls, furniture, vehicles, "
                         "tools, signs, small clutter), so no shot shows bare ground.")
    dead = [str(k + 1) for k in staged if not (scenes[k].get("figuran") or scenes[k].get("gerak_benda")
                                                or scenes[k].get("efek") or (scenes[k].get("cuaca") or "cerah") != "cerah")]
    if staged and len(dead) > 0.34 * len(staged):
        notes.append("Nothing moves besides the main characters in scenes " + ", ".join(dead) + ": add extras at work, "
                     "a passing vehicle or animal (`gerak_benda`), `efek` or `cuaca` where the story allows it.")
    return notes + video_notes(script, first, last)


def _sepi(script: dict, staged: list[int], batas: int = 10) -> list[tuple[str, int, list[str]]]:
    """Latar yang sepi: [(id lokasi, jumlah benda dalam 5 m dari tempat tokoh beraksi, jenisnya)] untuk lokasi
    yang benda dekatnya kurang dari `batas`."""
    tempat = {}
    for k in staged:
        sc = script["adegan"][k]
        for a in sc.get("tokoh") or []:
            for p in [a.get("posisi")] + [x.get("ke") for x in a.get("aksi") or []]:
                if isinstance(p, list) and len(p) >= 2:
                    tempat.setdefault(sc.get("lokasi"), []).append((float(p[0]), float(p[1])))
    out = []
    for loc in script.get("lokasi") or []:
        titik = tempat.get(loc.get("id"))
        if not titik:
            continue
        n, jenis = 0, set()
        for pr in loc.get("properti") or []:
            dekat = 0
            for d in pr.get("di") or []:
                if isinstance(d, list) and len(d) >= 2 and min(math.hypot(d[0] - x, d[1] - y) for x, y in titik) <= 5:
                    dekat += 1
            ar = pr.get("area") or []
            if int(pr.get("jumlah") or 0) and len(ar) == 4:
                cx, cy = (ar[0] + ar[1]) / 2, (ar[2] + ar[3]) / 2
                if min(math.hypot(cx - x, cy - y) for x, y in titik) <= 5 + max(ar[1] - ar[0], ar[3] - ar[2]) / 2:
                    dekat += int(pr["jumlah"])
            if dekat:
                n += dekat
                jenis.add(str(pr.get("jenis")))
        if n < batas:
            out.append((loc.get("id"), n, sorted(jenis)))
    return out


def _variety_text(script: dict, first: int = 0, last: int | None = None) -> str:
    return "\n".join(f"- {x}" for x in variety_notes(script, first, last)) or "(nothing to report)"


LOCKED = ("\nIMPORTANT: the voice-over is ALREADY RECORDED. Keep every `narasi` exactly as it is, keep the same scenes "
          "in the same order, and only improve the staging (positions, actions, extras, objects, camera).")


def review_script(script: dict, sheets: list[Path], budget: int, reports: list[dict] | None = None,
                  locked: bool = False) -> dict:
    lines = [f"Scene {i + 1}{_scene_tag(script, i)}: \"{a['narasi']}\" (image {i + 1})"
             for i, a in enumerate(script["adegan"])]
    wide = _wide(script)
    images, clip_note = _with_clips(script, sheets)
    ask = (_stills(REVIEW, wide).format(words=_spoken(script), budget=budget) + (LOCKED if locked else "") + clip_note +
           "\n\nSCENES:\n" + "\n".join(lines) +
           "\n\nAUTOMATIC CHECK:\n" + (check_text(reports) if reports else "(not available)") +
           "\n\nVARIETY CHECK:\n" + _variety_text(script) +
           "\n\nPLAN:\n" + _plan_json(script))
    fixed = _carry(script, script_agent.ask(ask, _schema(SCRIPT_SCHEMA, script), system_prompt(wide, False, script),
                                            images=images))
    # suara sudah direkam (locked): adegan mana yang memutar video asli tidak berubah
    return tidy_videos(_keep_videos(fixed, script) if locked else fixed)


def transitions(script: dict, frames: list[int]) -> list[tuple[str, float] | None]:
    """Peralihan MASUK tiap adegan film berefek promosi: (nama peralihan FFmpeg, lama detik) atau None = potong
    langsung. frames = jumlah frame tiap adegan. Film lain: semuanya None (digabung persis seperti sebelumnya)."""
    out: list = [None] * len(frames)
    if not options(script)["efek_promosi"]:
        return out
    for i, sc in enumerate(script.get("adegan") or []):
        ff = catalog.PERALIHAN_FF.get(str(sc.get("peralihan") or ""))
        if i == 0 or i >= len(frames) or not ff:
            continue
        lama = min(ff[1], 0.4 * frames[i - 1] / FPS, 0.4 * frames[i] / FPS)
        if lama >= 0.15:
            out[i] = (ff[0], round(lama, 3))
    return out


def transition_graph(frames: list[int], trans: list, tail: str) -> str:
    """Graf filter FFmpeg yang menggabungkan klip (masukan 0..n-1) dengan peralihan `trans`, lalu menerapkan filter
    `tail` (teks). Panjang videonya TIDAK berubah: frame terakhir adegan lama ditahan selama peralihan dan peralihan
    berlangsung di atas awal adegan baru, jadi suara, teks, dan efek suara tetap tepat waktu. Keluaran: [v]."""
    groups, cur = [], [0]
    for i in range(1, len(frames)):
        if trans[i]:
            groups.append(cur)
            cur = [i]
        else:
            cur.append(i)
    groups.append(cur)
    norm = f"fps={FPS},format=yuv420p,setsar=1,settb=AVTB"
    parts = []
    for g, idxs in enumerate(groups):
        src = "".join(f"[{i}:v]" for i in idxs)
        parts.append(f"{src}concat=n={len(idxs)}:v=1:a=0,{norm}[g{g}]" if len(idxs) > 1 else f"{src}{norm}[g{g}]")
    last, length = "g0", sum(frames[i] for i in groups[0]) / FPS
    for g in range(1, len(groups)):
        name, lama = trans[groups[g][0]]
        parts.append(f"[{last}]tpad=stop_mode=clone:stop_duration={lama:.3f}[p{g}]")
        parts.append(f"[p{g}][g{g}]xfade=transition={name}:duration={lama:.3f}:offset={length:.6f}[x{g}]")
        last, length = f"x{g}", length + sum(frames[i] for i in groups[g]) / FPS
    parts.append(f"[{last}]{tail}[v]")
    return ";".join(parts)


def final_path(out_dir: Path, script: dict) -> Path:
    """Berkas video jadi sebuah film (namanya dari judul)."""
    return out_dir / f"{B._slug(script.get('judul', ''))[:40] or 'film'}.mp4"


def scene_times(out_dir: Path, n: int) -> list[tuple[float, float]] | None:
    """Rentang waktu (mulai, selesai) tiap adegan di video jadi, dihitung dari panjang suaranya.
    None kalau suaranya belum lengkap."""
    out, t = [], 0.0
    for i in range(n):
        raw = out_dir / "audio" / f"adegan_{i + 1:02d}.pcm"
        if not raw.exists():
            return None
        tail = 0.0 if raw.with_suffix(".asli").exists() else TAIL   # klip bersuara asli: tanpa jeda napas narator
        dur = round((raw.stat().st_size // 2 / RATE + tail) * FPS) / FPS
        out.append((round(t, 2), round(t + dur, 2)))
        t += dur
    return out


def _used_props(script: dict, idx: int) -> set[str]:
    """Jenis benda yang tampil di satu adegan (di lokasinya atau dipegang tokoh/figuran)."""
    sc = script["adegan"][idx]
    loc = next((x for x in script["lokasi"] if x["id"] == sc["lokasi"]), script["lokasi"][0])
    used = {p["jenis"] for p in loc["properti"]}
    used |= set(loc.get("latar_belakang") or []) | set(loc.get("latar_depan") or [])
    used |= {a.get("pegang") for a in (sc.get("tokoh") or []) + (sc.get("figuran") or [])}
    used |= {a.get("pegang_kedua") for a in (sc.get("tokoh") or [])}
    return {u for u in used if u}


def _signature(script: dict, idx: int) -> str:
    """Sidik jari satu adegan: berubah kalau ada APA PUN yang memengaruhi gambarnya (penataan, tokoh, benda yang
    dipakai, lokasi, narasi). Dipakai untuk merender ulang hanya adegan yang benar-benar berubah."""
    sc = scene_for_blender(copy.deepcopy(script), idx, 10.0, [], "cepat")
    if "klip_asli" not in sc:
        used = _used_props(script, idx)
        sc["benda_info"] = {k: v for k, v in sc["benda_info"].items() if k in used}
    sc.pop("judul", None)
    sc["narasi"] = script["adegan"][idx]["narasi"]
    return json.dumps(sc, ensure_ascii=False, sort_keys=True)


def revise_script(script: dict, sheets: list[Path], reports: list[dict], notes: str, allow_narration: bool = False,
                  times: list[tuple[float, float]] | None = None) -> dict:
    """Claude menata ulang rencana berdasarkan catatan penonton. Mengembalikan jawaban berbentuk RESTAGE_SCHEMA."""
    lines = []
    for i, a in enumerate(script["adegan"]):
        when = f", {times[i][0]:.1f}-{times[i][1]:.1f} s of the video" if times else ""
        lines.append(f"Scene {i + 1}{_scene_tag(script, i)} (image {i + 1}{when}): \"{a['narasi']}\"")
    wide = _wide(script)
    sheets, clip_note = _with_clips(script, sheets)
    ask = (_stills(REVISE, wide).replace("<<NARASI>>", NARASI_OPEN if allow_narration else NARASI_LOCKED) + clip_note +
           "\n\nCLIENT REQUESTS:\n" + notes.strip() +
           "\n\nSCENES:\n" + "\n".join(lines) +
           "\n\nAUTOMATIC CHECK:\n" + (check_text(reports) if reports else "(not available)") +
           "\n\nPLAN:\n" + _plan_json(script))
    return script_agent.ask(ask, _schema(RESTAGE_SCHEMA, script), system_prompt(wide, False, script), images=sheets)


def restage(out_dir: Path, log=print, notes: str = "", allow_narration: bool = False, only_changed: bool = False,
            progress=None) -> dict:
    """Tata ulang film yang SUDAH ada. Narasi & suara tetap (kecuali allow_narration), jumlah & urutan adegan tetap.

    Tanpa `notes`: Claude memeriksa lagi semua adegan dengan mesin terbaru dan mengoreksi penataannya.
    Dengan `notes` (catatan penonton setelah menonton videonya): Claude mengerjakan catatan itu — penataan, tokoh,
    lokasi, dan benda (benda yang deskripsinya ditulis ulang dirancang ulang) — dan tidak menyentuh yang lain.
    only_changed=True: hanya adegan yang rencananya berubah yang ditandai untuk dirender ulang (kalau False: semua).
    Kalau Claude gagal menjawab saat ada `notes`, film TIDAK diubah dan kesalahannya dilempar ke pemanggil.

    Mengembalikan {"script", "berubah": [nomor adegan], "ringkasan": [baris], "benda": [id benda dirancang ulang],
    "narasi": [nomor adegan yang narasinya berubah]}.
    """
    prog = progress or (lambda stage, frac, msg="": None)
    sp = out_dir / "naskah.json"
    script = json.loads(sp.read_text(encoding="utf-8"))
    old = copy.deepcopy(script)
    notes = (notes or "").strip()
    n_sc = len(old["adegan"])
    long = _is_long(script)
    n = 1
    while (out_dir / f"naskah_sebelum_tata_ulang_{n}.json").exists():
        n += 1
    summary, redo = [], []
    if long:   # video panjang: dikerjakan per bab, hanya bab yang disebut catatan yang dirender cuplikannya
        log(f"Tata ulang video panjang ({n_sc} adegan, {len(_chapters(script))} bab): Claude "
            f"{'memilah catatanmu, lalu menata ulang bab yang disebut' if notes else 'mengoreksi tiap bab'} ...")
        script, summary, redo = _restage_long(script, out_dir, notes, allow_narration, n, log, prog)
    else:
        log(f"Tata ulang: render cuplikan {n_sc} adegan + pemeriksaan otomatis, lalu Claude "
            f"{'mengerjakan catatanmu' if notes else 'mengoreksi'} ...")
        sheets, reports = storyboard(script, out_dir, log, lambda f, m="": prog("storyboard", f, m))
        for m in problems(reports, serious_only=False):
            log("   temuan pemeriksaan: " + m)
    if long:
        pass
    elif notes:
        prog("koreksi", 0.0, "Claude membaca catatanmu & menata ulang adegan (±5-10 menit) ...")
        ans = revise_script(script, sheets, reports, notes, allow_narration, scene_times(out_dir, n_sc))
        fixed = ans.get("rencana") or {}
        if not (fixed.get("lokasi") and fixed.get("tokoh") and len(fixed.get("adegan") or []) == n_sc):
            raise RuntimeError("Jawaban Claude tidak lengkap (rencana kosong atau jumlah adegannya berubah). "
                               "Film tidak diubah; coba klik Tata Ulang lagi.")
        script = _carry(old, fixed)
        summary = [str(x).strip() for x in ans.get("ringkasan") or [] if str(x).strip()]
        for line in summary:
            log("   perubahan: " + line)
        wanted = {str(x) for x in ans.get("rancang_ulang_benda") or []}
        redo = [b for b in script.get("benda") or [] if b.get("id") in wanted and B.prop_known(B._slug(b["id"]))
                and B._slug(b["id"]) not in catalog.PROPERTI]
    else:
        prog("koreksi", 0.0, "Claude melihat cuplikan & mengoreksi penataan (±5-10 menit) ...")
        try:
            fixed = review_script(script, sheets, _count_words(script), reports, locked=True)
            if fixed.get("lokasi") and fixed.get("tokoh") and len(fixed.get("adegan") or []) == n_sc:
                script = fixed
        except Exception as e:
            log(f"   WARNING koreksi Claude dilewati: {e}")
    prog("koreksi", 1.0)

    # narasi yang berlaku: yang lama (suara sudah direkam), kecuali penonton mengizinkan narasinya diubah
    script["judul"] = old["judul"]
    narr = [(a.get("narasi") or "").strip() if allow_narration and notes else "" for a in script["adegan"]]
    narr = [x or b["narasi"] for x, b in zip(narr, old["adegan"])]

    def lock(s):
        s["judul"] = old["judul"]
        for a, text in zip(s["adegan"], narr):
            a["narasi"] = text
        return tidy_videos(s)   # adegan klip bersuara asli tidak punya narasi

    if not long:   # (video panjang: benda sudah dirancang sebelum cuplikan bab dirender)
        redo = _design_changes(script, redo, out_dir, n, log, prog)

    prog("periksa", 0.0, "Mesin memeriksa rencana baru ...")
    script = lock(verify(lock(script), out_dir, log))
    prog("periksa", 1.0)

    redo_ids = {b["id"] for b in redo}
    changed = [i for i in range(n_sc)
               if _signature(old, i) != _signature(script, i) or (_used_props(script, i) & redo_ids)]
    new_voice = [i for i in range(n_sc) if script["adegan"][i]["narasi"] != old["adegan"][i]["narasi"]]
    # teks di layar ditempel saat penggabungan: kalau hanya teksnya yang berubah, adegannya tidak dirender ulang
    new_text = [i for i in range(n_sc) if scene_texts(old, i) != scene_texts(script, i)]
    (out_dir / f"naskah_sebelum_tata_ulang_{n}.json").write_text(json.dumps(old, ensure_ascii=False, indent=1),
                                                                encoding="utf-8")
    sp.write_text(json.dumps(script, ensure_ascii=False, indent=1), encoding="utf-8")
    for i in new_voice:   # narasi berubah: suara adegan itu dibuat ulang saat make()
        for ext in ("pcm", "json"):
            (out_dir / "audio" / f"adegan_{i + 1:02d}.{ext}").unlink(missing_ok=True)
    for i in (changed if only_changed else range(n_sc)):
        (out_dir / f"adegan_{i + 1:02d}" / "selesai").unlink(missing_ok=True)
    log("   adegan yang berubah: " + (", ".join(str(i + 1) for i in changed) or "tidak ada") +
        (f"; narasi berubah di adegan {', '.join(str(i + 1) for i in new_voice)}" if new_voice else "") +
        (f"; teks layar berubah di adegan {', '.join(str(i + 1) for i in new_text)}" if new_text else ""))
    return {"script": script, "berubah": [i + 1 for i in changed], "ringkasan": summary,
            "benda": sorted(redo_ids), "narasi": [i + 1 for i in new_voice], "teks": [i + 1 for i in new_text]}


def _props_ready(script: dict) -> bool:
    """Semua benda yang dipakai film sudah ada di koleksi (tidak ada yang harus dirancang saat adegan disusun)?"""
    kinds = {p.get("jenis") for loc in script.get("lokasi") or [] for p in loc.get("properti") or []}
    kinds |= {k for loc in script.get("lokasi") or [] for key in ("latar_belakang", "latar_depan")
              for k in loc.get(key) or []}
    kinds |= {a.get("pegang") for sc in script["adegan"] for a in (sc.get("tokoh") or []) + (sc.get("figuran") or [])}
    kinds |= {a.get("pegang_kedua") for sc in script["adegan"] for a in (sc.get("tokoh") or [])}
    return all(B.prop_known(k) or B.prop_known(B._slug(k)) for k in kinds if k)


def audit_script(script: dict, out_dir: Path, log=print, idxs=None) -> list[dict]:
    """Susun tiap adegan di Blender TANPA merender dan kembalikan laporan pemeriksaannya (beberapa detik per adegan).

    idxs = indeks adegan yang diperiksa (bawaan: semua); laporannya berurutan sesuai idxs. Kalau adegannya banyak
    (video panjang) dan semua benda sudah ada, tiga adegan diperiksa sekaligus."""
    idxs = list(range(len(script["adegan"]))) if idxs is None else list(idxs)

    def one(i):
        scene = scene_for_blender(script, i, _est_duration(script["adegan"][i]), [], "cepat")
        try:
            return _render(scene, out_dir / "periksa" / f"a{i + 1:02d}", preview=True, audit=True,
                            log=lambda s: None)["report"]
        except Exception as e:
            log(f"   WARNING adegan {i + 1} gagal diperiksa: {str(e)[-300:]}")
            return {}

    if len(idxs) > 12 and _props_ready(script):
        with ThreadPoolExecutor(max_workers=3) as pool:
            return list(pool.map(one, idxs))
    return [one(i) for i in idxs]


def auto_repair(script: dict, reports: list[dict], log=print) -> int:
    """Perbaikan pasti (tanpa Claude) untuk masalah yang jawabannya jelas. Mengembalikan jumlah perbaikan."""
    n = 0
    for sc, r in zip(script["adegan"], reports):
        shots = sc.get("kamera") or []
        if not shots:
            continue
        wide = next((s for s in shots if s.get("bidikan") == "lebar"), shots[0])
        for m in r.get("serius") or []:
            if "tidak pernah terlihat di layar" in m:      # tokoh ada di adegan tapi tak pernah dibidik
                cid = m.split("'")[1]
                if cid not in wide["target"]:
                    wide["target"] = list(wide["target"]) + [cid]
                    n += 1
            elif m.startswith("kerumunan") and "figuran" not in wide["target"]:
                wide["target"] = list(wide["target"]) + ["figuran"]
                wide["bidikan"] = wide["bidikan_akhir"] = "lebar"
                wide["ketinggian"] = "tinggi"
                n += 1
            elif m.startswith("benda besar '") and " (y = " in m:   # benda raksasa menelan panggung: geser ke belakang
                name = m.split("'")[1]
                try:
                    y = float(m.split(" (y = ")[1].split(")")[0])
                except ValueError:
                    continue
                loc = next((x for x in script.get("lokasi") or [] if x.get("id") == sc.get("lokasi")), None)
                items = [p for p in (loc or {}).get("properti") or [] if p.get("di") and len(p["di"][0]) >= 2]
                item = (next((p for p in items if p.get("id") == name), None)
                        or next((p for p in items if p.get("jenis") == name), None))
                if item and float(item["di"][0][1]) < y:
                    item["di"][0] = [item["di"][0][0], y] + list(item["di"][0][2:])
                    n += 1
    if n:
        log(f"   {n} masalah diperbaiki otomatis (target kamera ditambah / benda besar digeser ke belakang)")
    return n


def verify(script: dict, out_dir: Path, log=print) -> dict:
    """Pemeriksaan akhir rencana SETELAH dikoreksi Claude: perbaikan otomatis, lalu (kalau masih ada masalah serius)
    satu putaran perbaikan oleh Claude. Rencana yang lebih buruk daripada sebelumnya tidak dipakai."""
    reports = audit_script(script, out_dir, log)
    if auto_repair(script, reports, log):
        reports = audit_script(script, out_dir, log)
    long = _is_long(script)
    system = system_prompt(_wide(script), long, script)
    # film pendek: satu "bab" = seluruh rencana (Claude boleh mengubah apa pun). Video panjang: tiap bab yang
    # bermasalah diperbaiki sendiri; tokoh/benda/lokasi tidak berubah karena dipakai bab lain juga.
    for k, (a, b) in enumerate(_chapters(script)):
        bad = problems(reports[a:b], first=a)
        if not bad:
            continue
        log(f"   pemeriksaan otomatis: masih ada {len(bad)} masalah serius{f' di bab {k + 1}' if long else ''} — "
            "Claude memperbaiki ...")
        for m in bad:
            log("     - " + m)
        try:
            sub = _sub(script, a, b) if long else script
            ask = (REPAIR + (_chapter_note(script, k) if long else "") + "\n\nPROBLEMS:\n" + "\n".join(bad) +
                   "\n\nAUTOMATIC CHECK (full):\n" + check_text(reports[a:b], a) + "\n\nPLAN:\n" + _plan_json(sub))
            if long:
                scenes = _chapter_scenes(script_agent.ask(ask, _schema(CHAPTER_SCHEMA, script), system,
                                                          timeout=CHAPTER_TIMEOUT), sub["adegan"], script)
                fixed = dict(script, adegan=script["adegan"][:a] + scenes + script["adegan"][b:])
            else:
                fixed = script_agent.ask(ask, _schema(SCRIPT_SCHEMA, script), system)
                if not (fixed.get("adegan") and fixed.get("lokasi") and fixed.get("tokoh") and
                        len(fixed["adegan"]) == len(script["adegan"])):
                    continue
                _save_cast(tidy_videos(_keep_videos(_carry(script, fixed), script)))
            idxs = list(range(a, b))
            r2 = audit_script(fixed, out_dir, log, idxs)
            if auto_repair({"adegan": fixed["adegan"][a:b]}, r2, log):
                r2 = audit_script(fixed, out_dir, log, idxs)
            if len(problems(r2, first=a)) < len(bad):
                script, reports = fixed, reports[:a] + r2 + reports[b:]
        except Exception as e:
            log(f"   WARNING perbaikan oleh Claude dilewati: {e}")
    left = problems(reports)
    warn = sum(len(r.get("peringatan") or []) for r in reports)
    placed = sum(g["ditempatkan"] for r in reports for g in r.get("figuran") or [])
    asked = sum(g["diminta"] for r in reports for g in r.get("figuran") or [])
    log(f"   pemeriksaan otomatis: {len(left)} masalah serius, {warn} peringatan, figuran {placed}/{asked} ditempatkan")
    for m in left:
        log("     - [SERIUS] " + m)
    (out_dir / "pemeriksaan.json").write_text(json.dumps(reports, ensure_ascii=False, indent=1), encoding="utf-8")
    return script


# ------------------------------------------------------------------ video panjang: kerangka + penataan per bab
OUTLINE = """BRIEF:
{brief}

Language of the narration: {language}. This is a LONG video of about {minutes} ({seconds} seconds). Word budget: {budget}
words of narration in total. Write at least {low} words, otherwise the video ends up too short; do not exceed the budget.

STEP 1 OF 2: THE OUTLINE. Write now:
- `judul`, `tokoh`, `benda`, `lokasi`: the complete cast, objects and sets of the WHOLE video. They are final: the next
  step can only use what you declare here. Declare everything the story needs (every named character, every kind of
  extra, every tool, vehicle, animal and building the narration mentions) and nothing it does not need.
- `bab`: about {n} chapters, each with a short `judul` and {lo}-{hi} scenes (about {total} scenes in the whole video).
  For every scene: `lokasi` (id of its set), `waktu` ("" = the set's usual time of day, or another one), `cuaca`,
  `narasi` (8-18 words) and `bukti_visual` (one sentence: who OR WHAT is on screen, how many, doing what, with what,
  and what else moves: smoke, fire, explosions, rain, vehicles, crowds). Every scene must be something that the
  declared characters, extras, objects and that location can literally show. SUBJECT FIRST (rule 1) is decided HERE:
  for every scene about a thing rather than about people, give it the set where that thing really is (outer space
  for planets and stars) and a `bukti_visual` without people.
  Rule 5 (KEEP IT FRESH) is decided HERE: declare enough clearly different sets, travel between them, and never
  write more than 2 scenes in a row with the same `lokasi`, `waktu` and `cuaca`.
Do NOT write positions, actions or camera shots yet: step 2 stages the scenes, one chapter at a time.

A long video must hold attention to the end: open with a hook in the first two scenes; give every chapter one clear
stage of the story with its own small turn or question; change the location, the time of day or the weather between
chapters when the story allows it (the same set at another time of day does not need a second location: give those
scenes their own `waktu`); close by returning to the opening image or question. Do not repeat the same sentence pattern or the same picture twice. If
the brief has too few facts for this length, tell what happens in more concrete steps (what people do, see, carry,
build, feel) instead of inventing dates, names or numbers."""

STAGE = """This is a long video written in chapters. Its story, narration, characters, objects and locations are FINAL
(below). STEP 2: stage chapter {k} of {n} ("{title}"), scenes {a}-{b} of the video.
Answer with `adegan` holding exactly {m} scenes in the order given. For every scene copy `lokasi`, `waktu`, `cuaca`
and `narasi` exactly as given, write `bukti_visual`, and stage it with `tokoh`, `figuran`, `gerak_benda`, `efek`,
`teks` and `kamera` following THE FIVE RULES. Use only the declared characters (also as `dasar` of extras), objects and location items, by their ids: nothing
new can be added and the locations cannot be changed.
Continuity: when the next scene plays in the same location right after, characters start where they ended, holding
the same things. Variety: this is one chapter of a long video, so vary shot sizes, camera angles, who is in the shot
and what they do from scene to scene; never stage two scenes in a row the same way."""

CHAPTER_NOTE = ("\nIMPORTANT: this plan is chapter {k} of {n} of a longer video (scenes {a}-{b}). `tokoh`, `benda` and "
                "`lokasi` are shared with the other chapters and FINAL: they are in the plan for reference only and you "
                "cannot change them. Answer with `adegan` alone: all {m} scenes of this chapter, complete, in the same "
                "order.")

ROUTE = """The video made from this plan is FINISHED and the client has watched it. It is a long video, so its plan is
kept as a shared WORLD (`tokoh`, `benda`, `lokasi`) plus scenes that are staged chapter by chapter. Below are the
client's requests (in Indonesian), the scene list of the whole video (number, location, time range in the finished
video, narration) and the WORLD (JSON). The work is split in two:

A. YOU, NOW: the WORLD. Carry out every request about
- how a character looks (clothes, colors, hair, hat, build): edit that character in `tokoh`;
- how an object looks: rewrite its `deskripsi` in `benda` completely (precise English: its parts, colors, real size
  in meters) and put its id in `rancang_ulang_benda`; the object is then rebuilt from the new description. A built-in
  object cannot be rebuilt: declare a new object in `benda` (new id) and use it in its place in the location;
- the set (ground, time of day, haze, scenery, where things stand): edit that location in `lokasi`;
- something new that a scene needs (a new object, a held item, a new character or kind of extra, a new set): declare
  it here and place new objects in the location, because step B cannot add anything to the world. There is NO limit
  on how many objects, characters or sets the video has, and the usual counts in your rules do not apply to a
  client's request: never remove, replace or refuse one thing to make room for another.
Return the COMPLETE `tokoh`, `benda` and `lokasi`. Everything the client did not ask about stays EXACTLY as it is
(copy it unchanged). Never rename or remove an existing id: the scenes refer to them.

B. LATER, scene by scene: the STAGING (positions, actions, expressions, extras, held items, moving objects, weather
and time of day of a scene, smoke/fire/explosions/dust, camera, narration). You do not do this now. List in `adegan` every scene that has to be restaged: `nomor` (the scene number)
and `permintaan` (what must change in that scene: the client's request in their own words, plus anything you changed
or added in the world that this scene must now use, with its id). "Adegan 12" means scene 12; a time such as
"detik 95" or "menit 2:10" means the scene whose time range contains it. A general staging request ("kamera terlalu
jauh") is listed for every scene it applies to. Scenes that only need the new look of a character, object or set are
NOT listed: they are re-rendered automatically.

`ringkasan`: in Indonesian, one short line per change you made to the WORLD ("Tokoh kusir: ...", "Benda pedati: ...",
"Lokasi desa: ..."), [] if none. If a request cannot be carried out, say so plainly in its own line, with the reason."""

REVISE_CHAPTER = """The video made from this plan is FINISHED and the client has watched it. This plan is chapter {k} of {n}
of a long video (scenes {a}-{b}). Below are: the client's requests for scenes of this chapter (in Indonesian), the
scene list, the AUTOMATIC CHECK of each built scene (measured by the engine, in Indonesian: extras placed and seen,
per-shot visibility of each character — di_layar = share of the shot on screen, wajah = share with the face visible,
tinggi_layar = character height as a share of the screen height — and problems found), the plan (JSON), and one image
per scene holding two rendered stills of the current plan (left = early, right = late).

THE CLIENT'S REQUESTS HAVE TOP PRIORITY. Carry out every one of them so that the change is clearly visible in the
scene it refers to, by changing that scene's staging: positions, actions, expressions, extras, held items, moving
objects, weather (`cuaca`), time of day (`waktu`), effects (`efek`), camera (the five rules still apply to everything
you change).
`tokoh`, `benda` and `lokasi` are shared with the other chapters and FINAL: requests about how characters, objects or
sets look have ALREADY been applied to them; they are in the plan for reference only and you cannot change them. Use
the new objects or extras that a request names by their ids.
<<NARASI>>
Every scene and every detail the client did NOT ask about stays EXACTLY as it is (copy it unchanged), except lines
that the automatic check marks [SERIUS], which you also fix. Do not move a crowd `area` onto a solid object.

Answer with:
- `adegan`: all {m} scenes of this chapter, complete, in the same order.
- `ringkasan`: in Indonesian, one short line per change you made, each starting with its scene number as written in
  the scene list ("Adegan 12: ..."). If a request could not be carried out, say so plainly in its own line, with the
  reason."""


def n_chapters(seconds: int) -> int:
    """Jumlah bab video panjang: ±7 adegan (±13 kata per adegan) per bab."""
    return max(2, -(-int(seconds * WORDS_PER_SEC) // (13 * 7)))


def _chapter_note(script: dict, k: int) -> str:
    chapters = _chapters(script)
    a, b = chapters[k]
    return CHAPTER_NOTE.format(k=k + 1, n=len(chapters), a=a + 1, b=b, m=b - a)


def _story_text(script: dict) -> str:
    """Seluruh narasi per bab (konteks cerita untuk Claude saat menata satu bab)."""
    out = []
    for k, (a, b) in enumerate(_chapters(script)):
        out.append(f"Chapter {k + 1}" + (f": {_title(script, k)}" if _title(script, k) else ""))
        out += [f"  {i + 1}. {script['adegan'][i]['narasi']}" for i in range(a, b)]
    return "\n".join(out)


def _chapter_scenes(ans: dict, old: list[dict], script: dict, keep_narration: bool = True,
                    keep_video: bool = True) -> list[dict]:
    """Jawaban Claude untuk satu bab -> adegannya. Jumlah adegan harus sama; narasi (kecuali diizinkan berubah) dan
    lokasi yang tidak dikenal dikembalikan ke yang lama. Film berklip video asli: adegan mana yang memutar video
    ikut dari yang lama (kecuali keep_video=False: tata ulang atas permintaan penonton)."""
    scenes = (ans or {}).get("adegan") or []
    if len(scenes) != len(old):
        raise RuntimeError(f"jawaban Claude berisi {len(scenes)} adegan, seharusnya {len(old)}")
    locs = {x.get("id") for x in script["lokasi"]}
    if options(script)["klip"]:
        for new, prev in zip(scenes, old):
            if keep_video or not isinstance(new.get("video"), dict):
                new["video"] = copy.deepcopy(prev.get("video") or NO_VIDEO)
    for new, prev in zip(scenes, old):
        if keep_narration or not (new.get("narasi") or "").strip():
            new["narasi"] = prev["narasi"]
        if keep_narration or new.get("lokasi") not in locs:
            new["lokasi"] = prev["lokasi"]
        if not (new.get("bukti_visual") or "").strip():
            new["bukti_visual"] = prev.get("bukti_visual") or ""
    tidy_videos(script, scenes)
    return scenes


def _retry(fn, what: str, log, tries: int = 2):
    """Panggilan Claude yang gagal dicoba sekali lagi (kecuali kuota habis / belum login: percuma diulang)."""
    for n in range(tries):
        try:
            return fn()
        except Exception as e:
            text = str(e)
            if n + 1 == tries or "Kuota Claude" in text or "belum login" in text or "tidak ditemukan" in text:
                raise
            log(f"   WARNING {what} gagal ({text.splitlines()[0][:160]}), dicoba sekali lagi ...")


def write_outline(brief: str, seconds: int, language: str = "Bahasa Indonesia", wide: bool = False,
                  sets: int = 0, opts: dict | None = None) -> dict:
    """Kerangka video panjang: dunia film + narasi SEMUA adegan, dibagi ke dalam bab.

    sets = jumlah latar minimal permintaan pengguna (0 = terserah Claude). Latar video panjang diputuskan DI SINI
    (penataan per bab tidak bisa menambah lokasi), jadi kerangka yang latarnya kurang diminta sekali lagi.
    Mengembalikan naskah yang adegannya BELUM ditata: tiap adegan baru berisi lokasi, narasi, bukti_visual."""
    budget = int(seconds * WORDS_PER_SEC)
    need = min_sets(sets)
    minutes = f"{seconds / 60:.1f}".rstrip("0").rstrip(".") + " minutes"
    ask = OUTLINE.format(brief=brief, language=language, minutes=minutes, seconds=seconds, budget=budget,
                         low=int(budget * 0.88), n=n_chapters(seconds), lo=5, hi=CHAPTER_MAX, total=round(budget / 13))
    ask += SETS_ASK.format(n=need) if need else ""
    more, files = _attach(opts)
    ask += more

    def lack(x):   # berapa latar yang masih kurang dari permintaan pengguna
        have, want = sets_short(x)
        return max(0, want - have)

    best = None
    for attempt in range(2):   # narasi jauh di bawah target (video kependekan) atau latarnya kurang: minta sekali lagi
        note = ""
        if best is not None and _spoken(best) < 0.8 * budget:
            note += (f"\n\nIMPORTANT: your previous outline had only {_spoken(best)} words of narration in "
                     f"{len(best['adegan'])} scenes, far below the budget, so the video would be much too short. This "
                     f"time write about {round(budget / 13)} scenes and at least {int(budget * 0.88)} words of narration.")
        if best is not None and lack(best):
            note += (f"\n\nIMPORTANT: the scenes of your previous outline play in only {len(sets_used(best))} different "
                     f"sets ({', '.join(sets_used(best))}), but the client requires at least {need}. This time declare "
                     f"at least {need} clearly different `lokasi` and give every one of them at least one scene.")
        try:
            script = tidy_videos(_apply_options(_outline_script(script_agent.ask(
                ask + note, _schema(OUTLINE_SCHEMA, opts), system_prompt(wide, True, opts),
                images=files or None, timeout=1500), wide), opts))
        except Exception:
            if best is None:
                raise
            break
        if need:
            script["latar_min"] = need
        if best is None or (-lack(script), _spoken(script)) > (-lack(best), _spoken(best)):
            best = script
        if _spoken(best) >= 0.8 * budget and not lack(best):
            break
    return best


def _outline_script(out: dict, wide: bool) -> dict:
    """Jawaban kerangka Claude -> naskah berdaftar adegan lurus + pembagian bab (adegannya belum ditata)."""
    locs = [x.get("id") for x in out.get("lokasi") or [] if x.get("id")]
    chapters = []
    for c in out.get("bab") or []:
        scenes = [{"lokasi": x.get("lokasi") if x.get("lokasi") in locs else (locs[0] if locs else ""),
                   "waktu": x.get("waktu") if x.get("waktu") in catalog.WAKTU else "",
                   "cuaca": x.get("cuaca") if x.get("cuaca") in catalog.CUACA else "cerah",
                   "narasi": (x.get("narasi") or "").strip(), "bukti_visual": (x.get("bukti_visual") or "").strip(),
                   **({"video": x["video"]} if isinstance(x.get("video"), dict) else {})}
                  for x in c.get("adegan") or [] if (x.get("narasi") or "").strip() or _is_video(x)]
        parts = -(-len(scenes) // CHAPTER_MAX)
        for j in range(parts):   # bab yang terlalu panjang dipecah rata supaya penataannya muat dalam satu jawaban
            chunk = scenes[len(scenes) * j // parts:len(scenes) * (j + 1) // parts]
            chapters.append({"judul": str(c.get("judul") or "").strip(), "jumlah": len(chunk), "adegan": chunk})
    if not (out.get("tokoh") and locs and chapters):
        raise RuntimeError("Jawaban Claude tidak lengkap (kerangka tanpa tokoh, lokasi, atau adegan). Coba lagi.")
    return {"judul": out.get("judul") or "Film", "format": "mendatar" if wide else "tegak", "benda_v2": True,
            "kamera_v": 2, "latar_v": 2,
            "tokoh": out["tokoh"], "benda": out.get("benda") or [], "lokasi": out["lokasi"],
            "adegan": [x for c in chapters for x in c["adegan"]],
            "bab": [{"judul": c["judul"], "jumlah": c["jumlah"]} for c in chapters]}


def stage_chapter(script: dict, k: int) -> list[dict]:
    """Penataan satu bab video panjang: posisi, aksi, figuran, gerak benda, dan kamera tiap adegannya."""
    chapters = _chapters(script)
    a, b = chapters[k]
    todo = "\n".join(f"Scene {i + 1}{_scene_tag(script, i)} [lokasi: {script['adegan'][i]['lokasi']}, waktu: "
                     f"\"{script['adegan'][i].get('waktu') or ''}\", cuaca: {script['adegan'][i].get('cuaca') or 'cerah'}]: "
                     f"\"{script['adegan'][i]['narasi']}\"\n"
                     f"   must show: {script['adegan'][i].get('bukti_visual') or '(decide yourself)'}"
                     for i in range(a, b))
    ask = (STAGE.format(k=k + 1, n=len(chapters), title=_title(script, k), a=a + 1, b=b, m=b - a) +
           "\n\nTHE WHOLE STORY (for context):\n" + _story_text(script) +
           "\n\nWORLD (final):\n" + _world_json(script) + "\n\nSCENES TO STAGE:\n" + todo)
    ans = script_agent.ask(ask, _schema(CHAPTER_SCHEMA, script), system_prompt(_wide(script), True, script),
                           timeout=CHAPTER_TIMEOUT)
    scenes = _chapter_scenes(ans, script["adegan"][a:b], script)
    for new, prev in zip(scenes, script["adegan"][a:b]):   # waktu & cuaca sudah diputuskan di kerangka (kesinambungan)
        for key in ("waktu", "cuaca"):
            if key in prev:
                new[key] = prev[key]
    return scenes


def review_chapter(script: dict, k: int, sheets: list[Path], reports: list[dict]) -> list[dict]:
    """Koreksi satu bab video panjang: Claude melihat cuplikan adegan bab itu dan memperbaiki penataannya."""
    a, b = _chapters(script)[k]
    sub = _sub(script, a, b)
    lines = [f"Scene {a + i + 1}{_scene_tag(script, a + i)}: \"{x['narasi']}\" (image {i + 1})"
             for i, x in enumerate(sub["adegan"])]
    words = _spoken(sub)
    ask = (_stills(REVIEW, _wide(script)).format(words=words, budget=words) + LOCKED + _chapter_note(script, k) +
           "\n\nSCENES:\n" + "\n".join(lines) +
           "\n\nAUTOMATIC CHECK:\n" + (check_text(reports, a) if reports else "(not available)") +
           "\n\nVARIETY CHECK:\n" + _variety_text(script, a, b) +
           "\n\nPLAN:\n" + _plan_json(sub))
    ans = script_agent.ask(ask, _schema(CHAPTER_SCHEMA, script), system_prompt(_wide(script), True, script),
                           images=sheets, timeout=CHAPTER_TIMEOUT)
    return _chapter_scenes(ans, sub["adegan"], script)


def revise_chapter(script: dict, k: int, sheets: list[Path], reports: list[dict], requests: str,
                   allow_narration: bool = False, times=None) -> tuple[list[dict], list[str]]:
    """Tata ulang satu bab video panjang menurut catatan penonton. Mengembalikan (adegan bab itu, ringkasan)."""
    chapters = _chapters(script)
    a, b = chapters[k]
    sub = _sub(script, a, b)
    lines = []
    for i, x in enumerate(sub["adegan"]):
        when = f", {times[a + i][0]:.1f}-{times[a + i][1]:.1f} s of the video" if times else ""
        lines.append(f"Scene {a + i + 1}{_scene_tag(script, a + i)} (image {i + 1}{when}): \"{x['narasi']}\"")
    sheets, clip_note = _with_clips(script, sheets)
    ask = (_stills(REVISE_CHAPTER, _wide(script)).format(k=k + 1, n=len(chapters), a=a + 1, b=b, m=b - a)
           .replace("<<NARASI>>", NARASI_OPEN if allow_narration else NARASI_LOCKED) + clip_note +
           "\n\nCLIENT REQUESTS:\n" + requests.strip() +
           "\n\nSCENES:\n" + "\n".join(lines) +
           "\n\nAUTOMATIC CHECK:\n" + (check_text(reports, a) if reports else "(not available)") +
           "\n\nPLAN:\n" + _plan_json(sub))
    ans = script_agent.ask(ask, _schema(CHAPTER_RESTAGE_SCHEMA, script), system_prompt(_wide(script), True, script),
                           images=sheets, timeout=CHAPTER_TIMEOUT)
    scenes = _chapter_scenes(ans, sub["adegan"], script, keep_narration=not allow_narration, keep_video=False)
    return scenes, [str(x).strip() for x in ans.get("ringkasan") or [] if str(x).strip()]


def route_notes(script: dict, notes: str, times=None) -> dict:
    """Video panjang: catatan penonton dipilah menjadi perubahan DUNIA film (langsung dikerjakan Claude di sini) dan
    daftar adegan yang penataannya harus diubah. Mengembalikan jawaban berbentuk ROUTE_SCHEMA."""
    lines = []
    for k, (a, b) in enumerate(_chapters(script)):
        lines.append(f"Chapter {k + 1}" + (f": {_title(script, k)}" if _title(script, k) else ""))
        for i in range(a, b):
            sc = script["adegan"][i]
            when = f", {times[i][0]:.1f}-{times[i][1]:.1f} s" if times else ""
            lines.append(f"  Scene {i + 1}{_scene_tag(script, i)} ({sc['lokasi']}{when}): \"{sc['narasi']}\"")
    ask = (ROUTE + "\n\nCLIENT REQUESTS:\n" + notes.strip() + "\n\nSCENES:\n" + "\n".join(lines) +
           "\n\nWORLD:\n" + _world_json(script))
    return script_agent.ask(ask, ROUTE_SCHEMA, system_prompt(_wide(script), True, script), timeout=1200)


def _review_chapters(script: dict, out_dir: Path, ks: list[int], log, prog, lock=None, on_done=None) -> None:
    """Cuplikan + koreksi Claude untuk bab-bab `ks`. Cuplikan dirender bergantian (Blender), koreksinya berjalan
    bersamaan (sampai 3 bab). Bab yang koreksinya gagal memakai penataan yang sudah ada."""
    lock = lock or threading.RLock()
    chapters = _chapters(script)
    count = [0]

    def finish(k):
        with lock:
            count[0] += 1
            if on_done:
                on_done(k)
        prog("koreksi", count[0] / len(ks), f"Claude mengoreksi penataan: {count[0]}/{len(ks)} bab selesai ...")

    def review(k, sheets, reports):
        a, b = chapters[k]
        try:
            scenes = _retry(lambda: review_chapter(script, k, sheets, reports), f"koreksi bab {k + 1}", log)
            with lock:
                script["adegan"][a:b] = scenes
        except Exception as e:
            log(f"   WARNING koreksi bab {k + 1} dilewati: {str(e).splitlines()[0][:200]}")
        finish(k)

    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = []
        for j, k in enumerate(ks):
            a, b = chapters[k]
            prog("storyboard", j / len(ks), f"Cuplikan bab {k + 1}/{len(chapters)} (adegan {a + 1}-{b}) ...")
            try:
                sheets, reports = storyboard(script, out_dir, log, None, idxs=range(a, b))
            except Exception as e:
                log(f"   WARNING cuplikan bab {k + 1} gagal ({str(e).splitlines()[0][:200]}); bab ini tidak dikoreksi")
                finish(k)
                continue
            for m in problems(reports, first=a):
                log("   temuan pemeriksaan: " + m)
            futs.append(pool.submit(review, k, sheets, reports))
        prog("storyboard", 1.0)
        for f in futs:
            f.result()
    prog("koreksi", 1.0)


def plan_long(brief: str, out_dir: Path, seconds: int, language: str = "Bahasa Indonesia", wide: bool = False,
              log=print, progress=None, sets: int = 0, opts: dict | None = None) -> dict:
    """Naskah video panjang, dikerjakan per bab (lihat keterangan di awal berkas). Kemajuannya disimpan di
    naskah_draf.json: {"script": naskah, "bab": [0 = baru kerangka, 1 = sudah ditata, 2 = sudah dikoreksi]}."""
    prog = progress or (lambda stage, frac, msg="": None)
    dp = out_dir / "naskah_draf.json"
    lock = threading.RLock()
    script = state = None
    try:
        draft = json.loads(dp.read_text(encoding="utf-8")) if dp.exists() else {}
        if (draft.get("script") or {}).get("adegan") and len(draft.get("bab") or []) == len(_chapters(draft["script"])):
            script, state = draft["script"], [int(x) for x in draft["bab"]]
            log(f"Naskah: melanjutkan kerangka yang sudah ada ({sum(1 for x in state if x >= 1)}/{len(state)} bab sudah "
                f"ditata, {sum(1 for x in state if x >= 2)} sudah dikoreksi)")
    except (OSError, ValueError, TypeError, KeyError):
        script = None
    if script is None:
        log("1/5 Claude menulis kerangka: tokoh, benda, lokasi & narasi seluruh video ...")
        prog("naskah", 0.0, "Claude menulis kerangka & narasi seluruh video (±5-10 menit) ...")
        script = write_outline(brief, seconds, language, wide, sets, opts)
        (out_dir / "naskah_awal.json").write_text(json.dumps(script, ensure_ascii=False, indent=1), encoding="utf-8")
        state = [0] * len(_chapters(script))
    chapters = _chapters(script)
    n = len(chapters)

    def save():
        with lock:
            dp.write_text(json.dumps({"script": script, "bab": state}, ensure_ascii=False, indent=1), encoding="utf-8")

    _save_cast(script)
    save()
    words, budget = _spoken(script), int(seconds * WORDS_PER_SEC)
    log(f"   kerangka '{script['judul']}': {n} bab, {len(script['adegan'])} adegan, {words} kata (target {budget}), "
        f"{len(script['tokoh'])} tokoh, {len(script.get('benda') or [])} benda, {len(script['lokasi'])} lokasi")
    if words < 0.75 * budget:
        log(f"   WARNING narasi lebih pendek daripada target: video akan sekitar {words / WORDS_PER_SEC / 60:.1f} menit")
    have, need = sets_short(script)
    if have < need:
        log(f"   WARNING kerangka hanya memakai {have} latar, padahal kamu meminta minimal {need}")

    # b. penataan tiap bab (dua bab sekaligus) bersamaan dengan perancangan benda baru
    up = bool(script.get("benda_v2"))
    new = [x for x in script.get("benda") or []
           if x.get("id") and not (B.prop_current if up else B.prop_known)(B._slug(x["id"]))]
    todo = [k for k in range(n) if state[k] < 1]

    def stage(k):
        a, b = chapters[k]
        scenes = _retry(lambda: stage_chapter(script, k), f"penataan bab {k + 1}", log)
        with lock:
            script["adegan"][a:b] = scenes
            state[k] = max(state[k], 1)
            save()
            done = sum(1 for x in state if x >= 1)
        log(f"   bab {k + 1}/{n} selesai ditata ({b - a} adegan)")
        prog("naskah", 0.25 + 0.75 * done / n, f"Claude menata adegan: {done}/{n} bab selesai ...")

    if todo or new:
        log(f"2/5 Claude menata {len(todo)} bab" + (f" dan merancang {len(new)} benda baru" if new else "") + " ...")
        prog("naskah", 0.25, f"Claude menata adegan {len(todo)} bab" +
             (f" & merancang {len(new)} benda baru" if new else "") + " (±3-5 menit per bab) ...")
        errors = []
        with ThreadPoolExecutor(max_workers=3) as pool:
            props = (pool.submit(B.design_many, script.get("benda") or [], script.get("judul", ""), log, 2, False, up)
                     if new else None)
            for k, f in [(k, pool.submit(stage, k)) for k in todo]:
                try:
                    f.result()
                except Exception as e:
                    errors.append(f"bab {k + 1}: {str(e).splitlines()[0][:200]}")
            if props:
                try:
                    props.result()
                except Exception as e:   # benda yang gagal dirancang dicoba lagi saat cuplikan / render
                    log(f"   WARNING perancangan benda: {str(e).splitlines()[0][:200]}")
        if errors:
            raise RuntimeError("Penataan adegan belum selesai (" + "; ".join(errors) + "). Klik Lanjutkan: bab yang "
                               "sudah jadi tidak diulang.")

    # c. cuplikan + koreksi per bab
    todo = [k for k in range(n) if state[k] < 2]
    if todo:
        log(f"2/5 Pemeriksaan storyboard per bab: cuplikan {sum(chapters[k][1] - chapters[k][0] for k in todo)} adegan, "
            "lalu Claude mengoreksi ...")

        def done(k):
            state[k] = 2
            save()

        _review_chapters(script, out_dir, todo, log, prog, lock, done)

    # d. pemeriksaan akhir semua adegan (bab yang masih bermasalah serius diperbaiki sendiri-sendiri)
    try:
        prog("periksa", 0.0, f"Mesin memeriksa {len(script['adegan'])} adegan ...")
        script = verify(script, out_dir, log)
    except Exception as e:
        log(f"   WARNING pemeriksaan akhir dilewati: {e}")
    prog("periksa", 1.0)
    return script


def _design_changes(script: dict, redo: list[dict], out_dir: Path, n: int, log, prog) -> list[dict]:
    """Tata ulang: benda yang diminta diperbaiki dirancang ULANG dari deskripsi barunya (rancangan lama disimpan di
    benda_sebelum_tata_ulang_<n>), benda yang baru dideklarasikan dirancang. Mengembalikan benda yang berhasil
    dirancang ulang."""
    new = [b for b in script.get("benda") or [] if b.get("id") and not B.prop_known(B._slug(b["id"]))]
    if redo:
        prog("benda", 0.0, f"Claude merancang ulang {len(redo)} benda: {', '.join(b['id'] for b in redo)} (±5-10 menit) ...")
        keep = out_dir / f"benda_sebelum_tata_ulang_{n}"
        keep.mkdir(exist_ok=True)
        for b in redo:
            src = B.PROP_DIR / f"{B._slug(b['id'])}.json"
            if src.exists():
                (keep / src.name).write_bytes(src.read_bytes())
        done = set(B.design_many(redo, script.get("judul", ""), log, force=True))
        redo = [b for b in redo if B._slug(b["id"]) in done]
    if new:    # benda yang baru dideklarasikan dirancang bersamaan (bukan satu per satu saat pemeriksaan)
        prog("benda", 0.5 if redo else 0.0, f"Claude merancang {len(new)} benda baru (±5-10 menit) ...")
        B.design_many(new, script.get("judul", ""), log)
    prog("benda", 1.0)
    return redo


def _restage_long(script: dict, out_dir: Path, notes: str, allow_narration: bool, n: int, log, prog):
    """Tata ulang video panjang. Mengembalikan (naskah baru, ringkasan perubahan, benda yang dirancang ulang).

    Tanpa catatan: semua bab dikoreksi lagi. Dengan catatan: satu panggilan memilah catatan (perubahan tokoh, benda,
    lokasi dikerjakan di situ), lalu hanya bab yang adegannya disebut yang ditata ulang (dengan cuplikan gambarnya)."""
    chapters = _chapters(script)
    n_sc = len(script["adegan"])
    lock = threading.RLock()
    if not notes:
        _review_chapters(script, out_dir, list(range(len(chapters))), log, prog, lock)
        prog("benda", 1.0)
        return script, [], []
    prog("koreksi", 0.0, "Claude membaca catatanmu & memilah adegan yang perlu ditata ulang (±3-6 menit) ...")
    times = scene_times(out_dir, n_sc)
    ans = route_notes(script, notes, times)

    def ids(items):
        return {x.get("id") for x in items or [] if x.get("id")}

    if not (ans.get("tokoh") and ans.get("lokasi") and ids(script["tokoh"]) <= ids(ans["tokoh"])
            and ids(script["lokasi"]) <= ids(ans["lokasi"])):
        raise RuntimeError("Jawaban Claude tidak lengkap (ada tokoh atau lokasi yang hilang). Film tidak diubah; "
                           "coba klik Tata Ulang lagi.")
    benda = list(ans.get("benda") or [])
    benda += [b for b in script.get("benda") or [] if b.get("id") not in ids(benda)]   # benda lama tidak boleh hilang
    script["tokoh"], script["benda"], script["lokasi"] = ans["tokoh"], benda, ans["lokasi"]
    _save_cast(script)
    summary = [str(x).strip() for x in ans.get("ringkasan") or [] if str(x).strip()]
    wanted = {str(x) for x in ans.get("rancang_ulang_benda") or []}
    redo = [b for b in benda if b.get("id") in wanted and B.prop_known(B._slug(b["id"]))
            and B._slug(b["id"]) not in catalog.PROPERTI]
    asks = {}   # indeks adegan -> permintaan penataan
    for item in ans.get("adegan") or []:
        try:
            i = int(round(float(item.get("nomor")))) - 1
        except (TypeError, ValueError):
            continue
        text = str(item.get("permintaan") or "").strip()
        if 0 <= i < n_sc and text:
            asks[i] = (asks.get(i, "") + " " + text).strip()
    for line in summary:
        log("   perubahan: " + line)
    log("   adegan yang penataannya diminta berubah: " + (", ".join(str(i + 1) for i in sorted(asks)) or "tidak ada"))
    redo = _design_changes(script, redo, out_dir, n, log, prog)   # benda harus siap sebelum cuplikan bab dirender

    ks = [k for k, (a, b) in enumerate(chapters) if any(a <= i < b for i in asks)]
    count, failed, world_changes = [0], [], len(summary)

    def revise(k, sheets, reports):
        a, b = chapters[k]
        req = "\n".join(f"Adegan {i + 1}: {asks[i]}" for i in range(a, b) if i in asks)
        try:
            scenes, lines = _retry(lambda: revise_chapter(script, k, sheets, reports, req, allow_narration, times),
                                   f"tata ulang bab {k + 1}", log)
            with lock:
                script["adegan"][a:b] = scenes
                summary.extend(lines)
            for line in lines:
                log("   perubahan: " + line)
        except Exception as e:
            reason = str(e).splitlines()[0][:200]
            with lock:
                failed.append(k)
                summary.append(f"Adegan {a + 1}-{b}: tata ulang GAGAL ({reason}); adegan-adegan ini tidak berubah. "
                               "Coba tata ulang lagi untuk adegan ini.")
            log(f"   WARNING tata ulang bab {k + 1} gagal: {reason}")
        with lock:
            count[0] += 1
        prog("koreksi", count[0] / len(ks), f"Claude menata ulang: {count[0]}/{len(ks)} bab selesai ...")

    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = []
        for j, k in enumerate(ks):
            a, b = chapters[k]
            prog("storyboard", j / len(ks), f"Cuplikan bab {k + 1}/{len(chapters)} (adegan {a + 1}-{b}) ...")
            sheets, reports = storyboard(script, out_dir, log, None, idxs=range(a, b))
            futs.append(pool.submit(revise, k, sheets, reports))
        for f in futs:
            f.result()
    if ks and len(failed) == len(ks) and not world_changes and not redo:
        raise RuntimeError("Claude gagal menata ulang semua bab yang diminta. Film tidak diubah; coba klik Tata Ulang lagi.")
    return script, summary, redo


# ------------------------------------------------------------------ 5. teks (ASS)
def _ass_time(t: float) -> str:
    t = max(0.0, t)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def captions_ass(words: list[dict], path: Path, wide: bool = False) -> None:
    """Teks 1-3 kata per tampilan, huruf besar tebal, kata terpanjang berwarna kuning.

    Layar mendatar: sampai 4 kata per tampilan, huruf lebih kecil, di tepi bawah gambar (seperti teks film)."""
    max_words, max_len = (4, 22) if wide else (3, 14)
    res_x, res_y = (1920, 1080) if wide else (1080, 1920)
    style = ("Arial Black,60,&H00FFFFFF,&H00FFFFFF,&H00101010,&H80000000,-1,0,0,0,100,100,1,0,1,5,2,2,160,160,54,1" if wide
             else "Arial Black,82,&H00FFFFFF,&H00FFFFFF,&H00101010,&H80000000,-1,0,0,0,100,100,1,0,1,7,3,2,60,60,500,1")
    chunks, cur = [], []
    for w in words:
        clean = re.sub(r"[^\w\-%']+", "", w["text"], flags=re.UNICODE)
        if not clean:
            continue
        cur.append({**w, "clean": clean.upper()})
        length = sum(len(x["clean"]) for x in cur) + len(cur) - 1
        if len(cur) >= max_words or length >= max_len or re.search(r"[.,!?;:]$", w["text"]):
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {res_x}
PlayResY: {res_y}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Teks,{style}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    for i, ch in enumerate(chunks):
        start = ch[0]["start"]
        end = chunks[i + 1][0]["start"] if i + 1 < len(chunks) else ch[-1]["end"] + 0.3
        end = min(end, ch[-1]["end"] + 0.6)
        hl = max(range(len(ch)), key=lambda k: len(ch[k]["clean"])) if len(ch) > 1 else -1
        text = " ".join(("{\\c&H00D4FF&}" + w["clean"] + "{\\c&HFFFFFF&}") if k == hl else w["clean"]
                        for k, w in enumerate(ch))
        pop = "{\\fscx82\\fscy82\\t(0,90,\\fscx100\\fscy100)}"
        lines.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Teks,,0,0,0,,{pop}{text}")
    path.write_text(head + "\n".join(lines) + "\n", encoding="utf-8")


# ------------------------------------------------------------------ alur lengkap
def _save_cast(script: dict) -> None:
    """Tokoh baru ditambahkan ke koleksi (studio3d/characters) supaya bisa dipakai lagi; tokoh yang SUDAH ada di
    koleksi tidak pernah ditimpa. Film sendiri memakai rancangan di naskahnya (`_spec` di tiap adegan)."""
    for c in script["tokoh"]:
        c["id"] = B._slug(c["id"])
        if not (B.CHAR_DIR / f"{c['id']}.json").exists():
            B.save_character(copy.deepcopy(c))


def _draf_pendek(path: Path) -> tuple[dict | None, int]:
    """Titik simpan naskah film pendek: (naskah, putaran koreksi yang sudah selesai), atau (None, 0) kalau tidak ada."""
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        s, n = d["script"], int(d["tahap"])
    except (OSError, ValueError, KeyError, TypeError):
        return None, 0
    if not (isinstance(s, dict) and s.get("adegan") and s.get("lokasi") and s.get("tokoh")):
        return None, 0
    return s, max(0, min(n, REVIEW_ROUNDS))


def _simpan_draf_pendek(path: Path, script: dict, tahap: int) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"script": script, "tahap": tahap}, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def make(brief: str, out_dir: Path, seconds: int = 40, voice: str = "", model: str = "", quality: str = "standar",
         language: str = "Bahasa Indonesia", log=print, progress=None, fmt: str = "tegak", sets: int = 0,
         opts: dict | None = None, sfx: str = "", music: dict | None = None) -> Path:
    """progress(tahap, pecahan 0..1, pesan) opsional; tahap: naskah, storyboard, koreksi, periksa, suara, bunyi,
    render, gabung.

    sfx = efek suara ("" = tanpa; "pelan" | "sedang" | "keras" = dicampur di bawah narasi, lihat agents/bunyi.py).
    Tanpa efek suara film dibuat persis seperti sebelumnya.
    music = backsound: {"berkas": berkas musik pengguna, "volume": 0..100} atau None (tanpa backsound); dipasang di
    belakang narasi dan efek suara, kerasnya menyesuaikan narasi (agents/bunyi.py). Naskah tidak ikut berubah.

    fmt = bentuk layar film BARU: "tegak" (9:16) atau "mendatar" (16:9); film yang naskahnya sudah ada memakai bentuk
    yang tersimpan di naskahnya. sets = jumlah latar minimal permintaan pengguna untuk film BARU (0 = terserah Claude).
    opts = pilihan film BARU: {"gaya": kunci GAYA, "teks_layar": bool, "jenis": "" | "promosi", "gambar": [...],
    "efek_promosi": bool}
    (lihat options()); film yang naskahnya sudah ada memakai pilihan yang tersimpan di naskahnya.
    seconds >= LONG_FROM = video panjang (naskah ditulis per bab, lihat plan_long)."""
    prog = progress or (lambda stage, frac, msg="": None)
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    seconds = min(int(seconds), MAX_SECONDS)
    budget = int(seconds * WORDS_PER_SEC)
    wide = fmt == "mendatar"

    # 1-2. naskah + pemeriksaan storyboard (dipakai ulang kalau sudah ada: melanjutkan tidak mengulang dari nol)
    sp = out_dir / "naskah.json"
    if not sp.exists() and options(opts)["gaya"] == "auto":   # "Biar Claude yang pilih": diputuskan sebelum naskah
        prog("naskah", 0.0, "Claude memilih gaya gambar ...")
        opts = dict(opts or {}, gaya=_auto_style(brief, out_dir, opts, log))
    if sp.exists():
        script = json.loads(sp.read_text(encoding="utf-8"))
        log("Naskah: memakai naskah.json yang sudah ada")
    elif seconds >= LONG_FROM:   # video panjang: kerangka dulu, lalu ditata & dikoreksi per bab
        script = plan_long(brief, out_dir, seconds, language, wide, log, prog, sets, opts)
        sp.write_text(json.dumps(script, ensure_ascii=False, indent=1), encoding="utf-8")
        (out_dir / "naskah_draf.json").unlink(missing_ok=True)
    else:
        # titik simpan film pendek (naskah_jeda.json): kalau film dijeda atau terhenti sebelum naskah.json jadi,
        # naskah yang SUDAH ditulis / dikoreksi Claude dipakai lagi saat dilanjutkan, tidak ditulis dari nol
        dj = out_dir / "naskah_jeda.json"
        script, mulai = _draf_pendek(dj)
        if script:
            log("Naskah: melanjutkan naskah yang sudah ditulis sebelum film ini dijeda atau terhenti")
            prog("naskah", 1.0)
        else:
            log("1/5 Claude menulis naskah & arahan 3D ...")
            prog("naskah", 0.0, "Claude menulis naskah & arahan 3D (±10-15 menit) ...")
            script = write_script(brief, seconds, language, wide, sets, opts)
            _simpan_draf_pendek(dj, script, 0)
            prog("naskah", 1.0)
            (out_dir / "naskah_awal.json").write_text(json.dumps(script, ensure_ascii=False, indent=1), encoding="utf-8")
        _save_cast(script)
        for n in range(mulai, REVIEW_ROUNDS):
            log(f"2/5 Pemeriksaan storyboard: render cuplikan {len(script['adegan'])} adegan, lalu Claude mengoreksi ...")
            try:
                sheets, reports = storyboard(script, out_dir, log, lambda f, m="": prog("storyboard", f, m))
                for m in problems(reports):
                    log("   temuan pemeriksaan: " + m)
                prog("koreksi", 0.0, "Claude melihat cuplikan & mengoreksi arahannya (±5-10 menit) ...")
                fixed = review_script(script, sheets, budget, reports)
                if fixed.get("adegan") and fixed.get("lokasi") and fixed.get("tokoh"):
                    script = fixed
                    _save_cast(script)
                _simpan_draf_pendek(dj, script, n + 1)
                prog("koreksi", 1.0)
            except Exception as e:  # pemeriksaan gagal: naskah awal tetap dipakai
                log(f"   WARNING pemeriksaan storyboard dilewati: {e}")
                break
        have, need = sets_short(script)
        if have < need:   # jumlah latar permintaan pengguna belum terpenuhi: Claude diminta sekali lagi, khusus itu
            log(f"   latar yang dipakai baru {have}, kamu meminta minimal {need}: Claude menambah latar ...")
            prog("koreksi", 1.0, "Claude menambah latar supaya sesuai permintaanmu (±5 menit) ...")
            try:
                fixed = add_sets(script)
                if fixed.get("lokasi") and fixed.get("tokoh") and sets_short(fixed)[0] > have:
                    script = fixed
                    _save_cast(script)
                    _simpan_draf_pendek(dj, script, REVIEW_ROUNDS)
            except Exception as e:
                log(f"   WARNING penambahan latar dilewati: {e}")
        # pemeriksaan akhir: rencana yang SUDAH dikoreksi disusun lagi dan dicek mesin (figuran lengkap? semua terlihat?)
        try:
            prog("periksa", 0.0, "Mesin memeriksa rencana akhir ...")
            script = verify(script, out_dir, log)
        except Exception as e:
            log(f"   WARNING pemeriksaan akhir dilewati: {e}")
        sp.write_text(json.dumps(script, ensure_ascii=False, indent=1), encoding="utf-8")
        dj.unlink(missing_ok=True)
        prog("periksa", 1.0)
    _save_cast(script)
    tidy_videos(script)
    scenes = script["adegan"]
    log(f"   '{script['judul']}': {len(scenes)} adegan, {_count_words(script)} kata, tokoh: "
        f"{', '.join(c['nama'] for c in script['tokoh'])}"
        + ("; layar mendatar 16:9" if _wide(script) else "")
        + (f"; gaya {GAYA[script['gaya']].split(' — ')[0].lower()}" if script.get("gaya") in GAYA_RENDER else "")
        + ("; teks di layar" if script.get("teks_layar") else "")
        + ("; video promosi" if script.get("jenis") == "promosi" else "")
        + (f"; {len(options(script)['gambar'])} gambar pengguna" if options(script)["gambar"] else "")
        + (f"; {len(options(script)['aset'])} aset Blender pengguna" if options(script)["aset"] else "")
        + (f"; {len(options(script)['pustaka'])} aset pustaka" if options(script)["pustaka"] else "")
        + (f"; gerak tokoh {GERAK_TOKOH[script['gerak_tokoh']].split(' — ')[0].lower()}"
           if script.get("gerak_tokoh") in GERAK_SPEC else "")
        + (f"; {sum(1 for sc in scenes if _is_video(sc))} adegan video asli dari {len(options(script)['klip'])} klip"
           if options(script)["klip"] else "")
        + (f"; {len(_chapters(script))} bab" if _is_long(script) else ""))
    unused = [k["id"] for k in options(script)["klip"]
              if not any(_is_video(sc) and sc["video"]["id"] == k["id"] for sc in scenes)]
    if unused:
        log(f"   WARNING klip {', '.join(unused)} tidak dipakai di adegan mana pun. Minta lewat catatan Tata ulang, "
            "misalnya: \"pakai video_2 di adegan 4\".")
    idle = [a["id"] for a in options(script)["aset"] if not any(a["id"] in _used_props(script, i)
                                                                for i, sc in enumerate(scenes) if not _is_video(sc))]
    if idle:
        log(f"   WARNING aset {', '.join(idle)} tidak dipakai di adegan mana pun. Minta lewat catatan Tata ulang, "
            "misalnya: \"tampilkan blend_1 di adegan 2\".")
    have, need = sets_short(script)
    log(f"   latar: {have} tempat berbeda" + (f" (kamu meminta minimal {min_sets(script.get('latar_min'))})" if need else "")
        + (" — WARNING belum terpenuhi; minta tambahannya lewat catatan Tata ulang" if have < need else ""))

    # 3. suara per adegan
    voice = voice or elevenlabs.default_voice()
    model = model or elevenlabs.DEFAULT_MODEL
    audio = out_dir / "audio"
    audio.mkdir(exist_ok=True)
    timing = []
    log("3/5 ElevenLabs membuat suara ...")
    for i, sc in enumerate(scenes):
        raw, wj = audio / f"adegan_{i + 1:02d}.pcm", audio / f"adegan_{i + 1:02d}.json"
        mark = raw.with_suffix(".asli")   # tanda: suara adegan ini = suara asli klipnya (isinya: potongan yang dipakai)
        klip = scene_clip(script, i) if _own_sound(sc) else None
        if klip:   # klip bersuara asli: narator diam, suaranya diambil dari klip sepanjang potongannya
            v = sc["video"]
            key = f"{klip['id']}:{v['dari']:.2f}-{v['sampai']:.2f}"
            if not (raw.exists() and wj.exists() and mark.exists() and mark.read_text(encoding="utf-8") == key):
                prog("suara", i / len(scenes), f"Mengambil suara asli klip adegan {i + 1}/{len(scenes)} ...")
                raw.write_bytes(klip_asli.suara(klip, v["dari"], max(1, round((v["sampai"] - v["dari"]) * FPS)) / FPS))
                wj.write_text("[]", encoding="utf-8")
                mark.write_text(key, encoding="utf-8")
        else:
            if mark.exists():   # dulu bersuara asli, sekarang tidak: suaranya dibuat ulang
                for f in (raw, wj, mark):
                    f.unlink(missing_ok=True)
            if not (raw.exists() and wj.exists()):
                if sc["narasi"].strip():
                    prog("suara", i / len(scenes), f"ElevenLabs membuat suara adegan {i + 1}/{len(scenes)} ...")
                    pcm, words = elevenlabs.tts(sc["narasi"], voice, model, 1.0,
                                                "id" if "indonesia" in language.lower() else None,
                                                scenes[i - 1]["narasi"] if i else "",
                                                scenes[i + 1]["narasi"] if i + 1 < len(scenes) else "")
                else:   # adegan tanpa narasi (mis. video asli yang diputar tanpa kata-kata): hening sejenak
                    pcm, words = klip_asli.senyap(2.2), []
                raw.write_bytes(pcm[:len(pcm) // 2 * 2])
                wj.write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
        words = json.loads(wj.read_text(encoding="utf-8"))
        nframes = round((len(raw.read_bytes()) / 2 / RATE + (0.0 if klip else TAIL)) * FPS)
        timing.append({"frames": nframes, "dur": nframes / FPS, "words": words})
    log(f"   total {sum(t['dur'] for t in timing):.1f} dtk")

    pcm_all, all_words, offset = bytearray(), [], 0.0
    for i, t in enumerate(timing):
        pcm = (audio / f"adegan_{i + 1:02d}.pcm").read_bytes()
        pcm_all += pcm + b"\x00" * (round(t["dur"] * RATE) * 2 - len(pcm))
        all_words += [{"text": w["text"], "start": w["start"] + offset, "end": w["end"] + offset} for w in t["words"]]
        offset += t["dur"]
    with wave.open(str(out_dir / "suara.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(pcm_all))
    captions_ass(all_words, out_dir / "teks.ass", _wide(script))

    # 3b. efek suara: dirancang dari naskah jadi, dicampur di bawah narasi. Gagal = video memakai narasinya saja.
    mixed = None
    if sfx:
        try:
            mixed = bunyi.kerjakan(script, out_dir, [t["dur"] for t in timing], sfx, log,
                                   lambda f, m="": prog("bunyi", f, m))
        except Exception as e:   # noqa: BLE001 - efek suara hanya pelengkap: film tidak boleh gagal karenanya
            why = str(e).strip().splitlines()[0][:300] if str(e).strip() else e.__class__.__name__
            log(f"   WARNING efek suara dilewati: {why}")

    # 3c. backsound: musik milik pengguna di belakang narasi (dan efek suara). Gagal = video tanpa backsound.
    if music and music.get("berkas"):
        try:
            prog("bunyi", 0.95, "Memasang backsound ...")
            mixed = bunyi.backsound(out_dir, sum(t["dur"] for t in timing), music["berkas"], music.get("volume"),
                                    (out_dir / "efek.wav") if mixed else None, log) or mixed
        except Exception as e:   # noqa: BLE001 - backsound hanya pelengkap: film tidak boleh gagal karenanya
            why = str(e).strip().splitlines()[0][:300] if str(e).strip() else e.__class__.__name__
            log(f"   WARNING backsound dilewati: {why}")
    else:
        (out_dir / "suara_musik.wav").unlink(missing_ok=True)

    # 4. render tiap adegan
    log("4/5 Blender merender adegan ...")
    clips = []
    total, done = sum(t["frames"] for t in timing) or 1, 0
    prog("suara", 1.0)
    for i, t in enumerate(timing):
        d = out_dir / f"adegan_{i + 1:02d}"
        mp4 = d / f"adegan_{i + 1:02d}.mp4"
        clips.append(mp4)
        if mp4.exists() and (d / "selesai").exists():
            done += t["frames"]
            continue
        scene = scene_for_blender(copy.deepcopy(script), i, t["dur"], t["words"], quality)
        ts = time.time()
        real = (scene.get("klip_asli") or {}).get("id")
        label = (f"Menyiapkan video asli adegan {i + 1}/{len(timing)}" if real
                 else f"Blender merender adegan {i + 1}/{len(timing)}")
        prog("render", done / total, label + " ...")
        res = _render(scene, d, log=lambda s: log("   " + s) if s.startswith(("INFO benda", "INFO gerak", "WARNING gerak")) else None,
                       progress=lambda fr, n, base=done, label=label: prog(
                           "render", (base + min(fr, n)) / total, f"{label}: frame {fr}/{n}"))
        done += t["frames"]
        (d / "selesai").write_text("ok", encoding="utf-8")
        rep = res.get("report") or {}
        fig = rep.get("figuran") or []
        note = (f", figuran {sum(g['ditempatkan'] for g in fig)}/{sum(g['diminta'] for g in fig)}" if fig else "")
        note += f", video asli {real}" if real else ""
        log(f"   adegan {i + 1}/{len(timing)} selesai ({t['dur']:.1f} dtk video, render {time.time() - ts:.0f} dtk{note})")
        for m in rep.get("serius") or []:
            log(f"     [SERIUS] {m}")
        for m in rep.get("peringatan") or []:
            log(f"     peringatan: {m}")

    # 5. gabung: klip + suara + teks
    log("5/5 Menggabungkan video, suara, dan teks ...")
    prog("gabung", 0.0, "Menggabungkan video, suara, dan teks ...")
    (out_dir / "daftar.txt").write_text("".join(f"file '{c.relative_to(out_dir).as_posix()}'\n" for c in clips),
                                        encoding="utf-8")
    final = final_path(out_dir, script)
    layar, offs, rows = "", 0.0, []
    for i, t in enumerate(timing):   # teks di layar (balon kata, label, kartu angka, pita): ditempel di sini
        items = scene_texts(script, i)
        if items:
            rows.append({"mulai": offs, "durasi": t["dur"], "teks": items,
                         "jangkar": teks_layar.read_anchors(out_dir / f"adegan_{i + 1:02d}")})
        offs += t["dur"]
    if rows:
        try:
            layar = teks_layar.build(rows, *((1920, 1080) if _wide(script) else (1080, 1920)))
        except Exception as e:   # noqa: BLE001 - video tanpa teks layar masih lebih baik daripada gagal total
            log(f"   WARNING teks di layar dilewati: {e}")
    if layar:
        (out_dir / "layar.ass").write_text(layar, encoding="utf-8")
        log(f"   teks di layar: {sum(len(r['teks']) for r in rows)} butir di {len(rows)} adegan")
    else:
        (out_dir / "layar.ass").unlink(missing_ok=True)
    tail = ("ass=layar.ass," if layar else "") + "ass=teks.ass"
    enc = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18",
           "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", final.name]
    audio = mixed.name if mixed else "suara.wav"
    trans = transitions(script, [t["frames"] for t in timing])
    joined = False
    if any(trans):   # film berefek promosi: klip digabung dengan peralihan (panjang video tetap sama)
        cmd = [FFMPEG, "-y", "-loglevel", "error"]
        for c in clips:
            cmd += ["-i", c.relative_to(out_dir).as_posix()]
        cmd += ["-i", audio, "-filter_complex", transition_graph([t["frames"] for t in timing], trans, tail),
                "-map", "[v]", "-map", f"{len(clips)}:a"] + enc
        try:
            subprocess.run(cmd, check=True, cwd=str(out_dir), creationflags=B.NO_WINDOW)
            joined = True
            log(f"   peralihan antaradegan: {sum(1 for x in trans if x)}")
        except (subprocess.CalledProcessError, OSError) as e:   # video tanpa peralihan lebih baik daripada gagal
            log(f"   WARNING peralihan antaradegan dilewati: {e}")
    if not joined:
        subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", "daftar.txt",
                        "-i", audio, "-vf", tail] + enc,
                       check=True, cwd=str(out_dir), creationflags=B.NO_WINDOW)
    prog("gabung", 1.0)
    log(f"Selesai dalam {(time.time() - t0) / 60:.1f} menit: {final}")
    return final
