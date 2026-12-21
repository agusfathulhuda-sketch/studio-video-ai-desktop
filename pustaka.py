"""Pustaka aset (halaman 🧱 Aset): tokoh, benda diam dan benda bergerak yang dibuat dari PROMPT, bisa diubah, lalu
dipakai lagi di film-film berikutnya.

Aset disimpan di pustaka yang sama dengan tokoh dan benda buatan film:
  studio3d/characters/<id>.json   tokoh (isian tokoh film + isian tokoh luwes: bentuk, mata, pahatan, gerak, ...)
  studio3d/props/<id>.json        benda generasi 2 (kode pemahat) + `atur` (pengaturan gerak dari halaman Aset)
Aset milik halaman ini membawa catatan `studio` di berkasnya: {"asal": "aset", "jenis", "gerak" (benda: "diam" |
"bergerak"), "prompt" (prompt AWAL, tidak pernah diubah), "gerakan", "dibuat", "diubah", "sendi", "riwayat"}.
Benda bercatatan itu tidak pernah dirancang ulang oleh film (lihat blender_agent.prop_locked).
Folder kerja tiap aset: studio3d/out/aset_<jenis>_<id>/
  aset.json      permintaan saat aset dibuat (prompt awal, pilihan)
  status.json    status pekerjaan terakhir
  putar.mp4      klip pratinjau (kamera mengitari aset), lihat.jpg = gambar sampulnya
  foto.jpg       aset REALISTIS: foto studionya (Cycles); susunan.json = rencana + bagian yang sudah jadi
Aset realistis (benda, 2.27): berkasnya membawa "realis": true, "latar" (warna latar studio) dan, kalau memakai gambar
acuan pengguna, "gambar": {"acuan": "<berkas>"} (berkasnya di studio3d/props/gambar/, isinya tidak pernah diubah).
  versi/NN.json  rancangan sebelum tiap perubahan (bisa dikembalikan)
Satu pekerjaan aset dalam satu waktu; boleh berjalan bersamaan dengan film (hanya lebih lambat)."""
import copy
import json
import os
import re
import shutil
import threading
import time
import traceback
from pathlib import Path

from agents import aset_studio as S
from agents import blender_agent as B
from agents import video_sisi as VS
from projects_store import process_alive, read_json, write_json
from studio3d import catalog

JENIS = {"tokoh": "Tokoh", "benda": "Benda"}
GERAK = {"diam": "Benda diam", "bergerak": "Benda bergerak"}
MODES = {"buat": "Membuat aset", "ubah": "Mengubah aset", "pratinjau": "Membuat pratinjau"}
ID_RE = re.compile(r"^[a-z0-9_]{1,30}$")
BERKAS = ("putar.mp4", "lihat.jpg", "foto.jpg", "dari_video.jpg")   # berkas folder kerja yang boleh dibuka halaman
PROMPT_MAKS = 4000
CATATAN_MAKS = 3000
VERSI_MAKS = 40
RIWAYAT_MAKS = 40
LOG_KEEP = 200
SENDI_LABEL = {"kaki": "kaki melangkah", "betis": "betis", "kepala": "kepala menoleh", "ekor": "ekor mengibas",
               "telinga": "telinga bergerak", "roda": "roda berputar", "putar": "berputar terus",
               "ayun": "berayun", "naik_turun": "naik turun", "goyang": "bergoyang", "riak": "permukaan beriak"}
# isian tokoh yang bisa diubah langsung di halaman (tanpa Claude)
TOKOH_LANGSUNG = ("nama", "usia", "badan", "tinggi", "kulit", "rambut", "penutup_kepala", "baju", "bawahan", "sepatu",
                  "wajah", "bentuk", "mata", "hidung", "telinga", "gerak")

_lock = threading.Lock()
_tulis = threading.Lock()
_aktif: dict = {"kunci": None}
_status: dict[str, dict] = {}


# ------------------------------------------------------------------ berkas
def _cek(jenis: str, aid: str) -> None:
    if jenis not in JENIS or not ID_RE.match(aid or "") or aid.startswith(S.CALON):
        raise ValueError("Aset tidak dikenal")


def berkas(jenis: str, aid: str) -> Path:
    _cek(jenis, aid)
    return (B.CHAR_DIR if jenis == "tokoh" else B.PROP_DIR) / f"{aid}.json"


def kerja(jenis: str, aid: str) -> Path:
    _cek(jenis, aid)
    return B.OUT_DIR / f"aset_{jenis}_{aid}"


def muat(jenis: str, aid: str) -> dict | None:
    """Isi berkas pustaka aset ini (None kalau belum ada / rusak)."""
    d = read_json(berkas(jenis, aid))
    return d if isinstance(d, dict) else None


def milik_aset(spec: dict | None) -> bool:
    return isinstance(spec, dict) and isinstance(spec.get("studio"), dict) and spec["studio"].get("asal") == "aset"


def _simpan(jenis: str, spec: dict) -> None:
    """Tulis aset ke pustaka (berkas diganti sekaligus, tidak pernah setengah tertulis)."""
    path = berkas(jenis, spec["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(spec, ensure_ascii=False, indent=2 if jenis == "tokoh" else 1) + "\n", encoding="utf-8")
    for n in range(20):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if n == 19:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.05 * (n + 1))


def _catat_versi(jenis: str, aid: str, ket: str) -> int:
    """Simpan rancangan saat ini sebagai versi (sebelum diubah). Mengembalikan nomornya (0 kalau belum ada isi)."""
    spec = muat(jenis, aid)
    if not spec:
        return 0
    vd = kerja(jenis, aid) / "versi"
    vd.mkdir(parents=True, exist_ok=True)
    ada = sorted(int(p.stem) for p in vd.glob("*.json") if p.stem.isdigit())
    n = (ada[-1] if ada else 0) + 1
    write_json(vd / f"{n:03d}.json", {"waktu": time.time(), "ket": ket[:200], "isi": spec})
    for lama in ada[:max(0, len(ada) + 1 - VERSI_MAKS)]:
        (vd / f"{lama:03d}.json").unlink(missing_ok=True)
    return n


def versi(jenis: str, aid: str) -> list[dict]:
    out = []
    for p in sorted((kerja(jenis, aid) / "versi").glob("*.json"), reverse=True):
        v = read_json(p) or {}
        if p.stem.isdigit() and isinstance(v.get("isi"), dict):
            out.append({"n": int(p.stem), "waktu": v.get("waktu") or 0, "ket": str(v.get("ket") or "")})
    return out


# ------------------------------------------------------------------ status pekerjaan
def _kunci(jenis: str, aid: str) -> str:
    return f"{jenis}:{aid}"


def busy() -> str | None:
    """Kunci aset ("jenis:id") yang sedang dikerjakan server ini (None kalau tidak ada)."""
    with _lock:
        return _aktif["kunci"]


def status(jenis: str, aid: str) -> dict:
    k = _kunci(jenis, aid)
    with _lock:
        st = dict(_status[k]) if k in _status else None
        here = _aktif["kunci"] == k
    if st is None:
        st = read_json(kerja(jenis, aid) / "status.json") or {"state": "idle", "progress": 0, "message": "", "log": []}
    st.pop("plog", None)
    st["running"] = here
    if st.get("state") == "running" and not here:
        proc = st.get("proc")
        if proc and proc != os.getpid() and process_alive(proc):
            st["running"] = st["external"] = True
        else:
            st["state"] = "error"
            st["message"] = "Proses terhenti karena aplikasi ditutup atau dijalankan ulang. Klik tombolnya lagi."
    return st


def _set(jenis: str, aid: str, collapse: bool = False, **kw) -> None:
    k = _kunci(jenis, aid)
    with _lock:
        st = dict(_status.get(k) or {})
        log = list(st.get("log", []))
        msg = kw.get("message")
        if msg:
            line = f"{time.strftime('%H:%M:%S')}  {str(msg).rstrip()}"
            if collapse and st.get("plog") and log and log[-1][10:22] == str(msg).rstrip()[:12]:
                log[-1] = line
            else:
                log.append(line)
            st["plog"] = collapse
            kw["message"] = str(msg).strip().splitlines()[0][:300] if str(msg).strip() else ""
        st.update(kw)
        st["log"] = log[-LOG_KEEP:]
        st["updated"] = time.time()
        st["proc"] = os.getpid()
        _status[k] = st
        snapshot = dict(st)
    with _tulis:
        try:
            d = kerja(jenis, aid)
            d.mkdir(parents=True, exist_ok=True)
            write_json(d / "status.json", snapshot)
        except OSError:
            pass


def catat(jenis: str, aid: str, msg: str) -> None:
    """Tampilkan pesan di halaman aset tanpa menjalankan apa pun (mis. pekerjaan belum bisa dimulai)."""
    _set(jenis, aid, state="idle", progress=0, message=msg)


# ------------------------------------------------------------------ daftar
def _gambar(jenis: str, aid: str) -> str | None:
    p = kerja(jenis, aid) / "lihat.jpg"
    return f"/aset/{jenis}/{aid}/file/lihat.jpg?v={int(p.stat().st_mtime)}" if p.exists() else None


def _baris(jenis: str, spec: dict) -> dict:
    m = spec.get("studio") or {}
    aid = spec["id"]
    return {"jenis": jenis, "id": aid, "kunci": _kunci(jenis, aid), "nama": spec.get("nama") or aid,
            "deskripsi": spec.get("deskripsi") or "", "gerak": m.get("gerak") or "", "gambar": _gambar(jenis, aid),
            "waktu": m.get("diubah") or m.get("dibuat") or 0, "jadi": True,
            "running": status(jenis, aid)["running"], "realis": bool(spec.get("realis"))}


def _pustaka(jenis: str) -> list[dict]:
    out = []
    folder = B.CHAR_DIR if jenis == "tokoh" else B.PROP_DIR
    for p in sorted(folder.glob("*.json")):
        if p.stem.startswith(S.CALON) or not ID_RE.match(p.stem):
            continue
        d = read_json(p)
        if isinstance(d, dict) and d.get("id") == p.stem:
            out.append(d)
    return out


def daftar() -> list[dict]:
    """Aset milik halaman Aset (terbaru dulu), termasuk yang masih dibuat atau gagal dibuat."""
    out, ada = [], set()
    for jenis in JENIS:
        for spec in _pustaka(jenis):
            if milik_aset(spec):
                out.append(_baris(jenis, spec))
                ada.add(_kunci(jenis, spec["id"]))
    if B.OUT_DIR.exists():
        for p in B.OUT_DIR.glob("aset_*/aset.json"):
            r = read_json(p) or {}
            jenis, aid = r.get("jenis"), r.get("id")
            if jenis not in JENIS or not ID_RE.match(str(aid or "")) or _kunci(jenis, aid) in ada:
                continue
            if p.parent.name != f"aset_{jenis}_{aid}":
                continue
            st = status(jenis, aid)
            out.append({"jenis": jenis, "id": aid, "kunci": _kunci(jenis, aid), "nama": r.get("nama") or aid,
                        "deskripsi": str(r.get("prompt") or "")[:160], "gerak": r.get("gerak") or "", "gambar": None,
                        "waktu": r.get("dibuat") or 0, "jadi": False, "running": st["running"],
                        "gagal": st.get("state") == "error"})
    return sorted(out, key=lambda a: a["waktu"], reverse=True)


def lainnya() -> list[dict]:
    """Tokoh dan benda pustaka buatan film (belum dikelola halaman Aset): bisa diambil supaya bisa diubah di sini."""
    out = []
    for jenis in JENIS:
        for spec in _pustaka(jenis):
            if milik_aset(spec) or (jenis == "benda" and not spec.get("kode")):
                continue
            out.append({"jenis": jenis, "id": spec["id"], "nama": spec.get("nama") or spec["id"],
                        "deskripsi": str(spec.get("deskripsi") or "")[:140]})
    return out


def pilihan() -> list[dict]:
    """Aset yang sudah jadi, untuk dipilih di formulir film."""
    return [a for a in daftar() if a["jenis"] in JENIS and a.get("jadi")]


def untuk_film(kunci_kunci) -> list[dict]:
    """Aset pilihan pengguna dalam bentuk yang dipakai sutradara (director3d.options): tokoh membawa rancangannya
    (film tidak berubah kalau asetnya diubah belakangan), benda membawa ukuran dan gerakannya."""
    out, seen = [], set()
    for k in kunci_kunci or []:
        jenis, _, aid = str(k).partition(":")
        if jenis not in JENIS or not ID_RE.match(aid) or (jenis, aid) in seen:
            continue
        spec = muat(jenis, aid)
        if not spec:
            continue
        seen.add((jenis, aid))
        m = spec.get("studio") or {}
        item = {"jenis": jenis, "id": aid, "nama": str(spec.get("nama") or aid)[:80],
                "deskripsi": str(spec.get("deskripsi") or "")[:400]}
        if jenis == "tokoh":
            item["spec"] = {key: val for key, val in spec.items() if key != "studio"}
        else:
            if not spec.get("kode"):
                continue
            diam = bool((spec.get("atur") or {}).get("diam")) or not m.get("sendi")
            mati = {j for j, a in ((spec.get("atur") or {}).get("sendi") or {}).items() if isinstance(a, dict) and a.get("mati")}
            item.update(lebar=float(spec.get("lebar") or 0.5), tinggi=float(spec.get("tinggi") or 0.5),
                        sendi=[] if diam else sorted({str(j.get("jenis")) for j in m.get("sendi") or []
                                                      if isinstance(j, dict) and j.get("id") not in mati}))
        out.append(item)
    return out


# ------------------------------------------------------------------ tampilan satu aset
def _sendi_view(spec: dict) -> list[dict]:
    m = spec.get("studio") or {}
    per = (spec.get("atur") or {}).get("sendi") or {}
    out = []
    for j in m.get("sendi") or []:
        if not (isinstance(j, dict) and j.get("id")):
            continue
        a = per.get(j["id"]) if isinstance(per.get(j["id"]), dict) else {}
        out.append({"id": j["id"], "jenis": j.get("jenis") or "", "label": SENDI_LABEL.get(j.get("jenis"), j.get("jenis") or ""),
                    "mati": bool(a.get("mati")), "kuat": _angka(a.get("kuat"), 0.0, 4.0), "cepat": _angka(a.get("cepat"), 0.1, 5.0)})
    return out


def _angka(v, lo, hi, bawaan=1.0) -> float:
    if v is None or v == "" or isinstance(v, bool):
        return bawaan
    try:
        return round(min(hi, max(lo, float(v))), 3)
    except (TypeError, ValueError):
        return bawaan


def lihat(jenis: str, aid: str) -> dict | None:
    """Semua yang ditampilkan halaman satu aset. None kalau aset itu tidak ada sama sekali."""
    spec, d = muat(jenis, aid), kerja(jenis, aid)
    minta = read_json(d / "aset.json") or {}
    if not spec and not minta:
        return None
    m = (spec or {}).get("studio") or {}
    video, sampul = d / "putar.mp4", d / "lihat.jpg"
    diubah = m.get("diubah") or m.get("dibuat") or 0
    out = {
        "jenis": jenis, "id": aid, "jenis_label": JENIS[jenis], "ada": bool(spec), "dikelola": milik_aset(spec),
        "nama": (spec or minta).get("nama") or aid, "deskripsi": (spec or {}).get("deskripsi") or "",
        "prompt": m.get("prompt") or minta.get("prompt") or "", "gerakan": m.get("gerakan") or minta.get("gerakan") or "",
        "gerak": m.get("gerak") or minta.get("gerak") or "",
        "dibuat": m.get("dibuat") or minta.get("dibuat") or 0, "diubah": diubah,
        "video": {"url": f"/aset/{jenis}/{aid}/file/putar.mp4", "v": int(video.stat().st_mtime)} if video.exists() else None,
        "sampul": _gambar(jenis, aid),
        "usang": bool(spec) and video.exists() and video.stat().st_mtime + 1 < diubah,
        "riwayat": list(reversed(m.get("riwayat") or []))[:20],
        "versi": versi(jenis, aid)[:20],
        "status": status(jenis, aid), "sibuk": busy(), "blender": bool(B.find_blender()),
        "aksi_coba": [a for a in S.AKSI_COBA if a in catalog.AKSI],
    }
    if jenis == "benda" and (spec or minta).get("realis"):
        foto = d / "foto.jpg"
        out["realis"] = True
        out["susunan"] = bool(m.get("bagian") or minta.get("susunan"))
        out["foto"] = ({"url": f"/aset/{jenis}/{aid}/file/foto.jpg", "v": int(foto.stat().st_mtime)}
                       if foto.exists() else None)
        out["acuan"] = bool(((spec or {}).get("gambar") or {}).get("acuan") or minta.get("acuan"))
        sisi = [S.SISI[k] for k in S.SISI if k in ((spec or {}).get("gambar") or minta.get("sisi") or {})]
        if sisi:
            out["sisi"] = sisi
        dv = d / "dari_video.jpg"
        if minta.get("video"):       # dibuat dari video produk (2.30)
            out["dari_video"] = {"url": f"/aset/{jenis}/{aid}/file/dari_video.jpg", "v": int(dv.stat().st_mtime),
                                 "sisi": [VS.SISI_SEMUA[k] for k in VS.SISI_SEMUA if k in (minta.get("video_sisi") or [])]
                                 } if dv.exists() else {"url": None, "sisi": []}
        out["bagian"] = [{"id": b, "nama": (muat("benda", b) or {}).get("nama") or b}
                         for b in m.get("bagian") or [] if ID_RE.match(str(b)) and berkas("benda", b).exists()]
        out["induk"] = m.get("induk") if ID_RE.match(str(m.get("induk") or "")) else None
    if spec and jenis == "benda":
        atur = spec.get("atur") if isinstance(spec.get("atur"), dict) else {}
        sendi = _sendi_view(spec)
        out["benda"] = {"lebar": spec.get("lebar"), "tinggi": spec.get("tinggi"), "sendi": sendi,
                        "diam": bool(atur.get("diam")) or not sendi, "bisa_gerak": bool(sendi),
                        "cepat": _angka(atur.get("cepat"), 0.1, 5.0)}
    if spec and jenis == "tokoh":
        penuh = S.rapikan_tokoh({**spec, "pahatan": ""}, aid)   # isian lengkap (tokoh lama: isian luwes bawaan)
        out["tokoh"] = {k: penuh[k] for k in TOKOH_LANGSUNG if k in penuh}
        out["tokoh"]["sembunyi"] = penuh["sembunyi"]
        out["pahatan"] = bool((spec.get("pahatan") or {}).get("kode")) if isinstance(spec.get("pahatan"), dict) else False
        out["luwes"] = any(spec.get(k) for k in ("bentuk", "mata", "hidung", "telinga", "sembunyi", "pahatan", "gerak"))
    return out


def servable(jenis: str, aid: str, name: str) -> bool:
    return name in BERKAS and (kerja(jenis, aid) / name).is_file()


# ------------------------------------------------------------------ membuat & mengubah
def _id_baru(jenis: str, nama: str, prompt: str) -> str:
    kata = re.findall(r"[a-z0-9]+", (prompt or "").lower())[:4]
    base = B._slug(nama or "") if (nama or "").strip() else B._slug(" ".join(kata))
    base = (base if ID_RE.match(base) else jenis)[:24].strip("_") or jenis
    if base.startswith(S.CALON) or re.fullmatch(r"(?:foto|blend|video)_\d+", base) or base in ("figuran", "kamera"):
        base = f"{jenis}_{base}"[:24]

    def dipakai(x: str) -> bool:
        return (x in catalog.PROPERTI or (B.CHAR_DIR / f"{x}.json").exists() or (B.PROP_DIR / f"{x}.json").exists()
                or any((B.OUT_DIR / f"aset_{j}_{x}").exists() for j in JENIS))

    aid, k = base, 2
    while dipakai(aid):
        aid, k = f"{base}_{k}", k + 1
    return aid


def buat(jenis: str, prompt: str, nama: str = "", gerak: str = "bergerak", gerakan: str = "", realis: bool = False,
         acuan=None, susunan: bool = False, sisi: dict | None = None, video=None) -> str:
    """Daftarkan aset baru (folder kerja + aset.json). Mengembalikan id-nya; pekerjaannya dimulai dengan mulai().
    realis = benda REALISTIS untuk foto studio; acuan = berkas gambar acuan pengguna (disalin ke pustaka apa adanya);
    susunan = seluruh isi gambar acuan dibuat (produk + benda di sekitarnya) lalu disusun jadi satu benda."""
    if jenis not in JENIS:
        raise ValueError("Jenis aset tidak dikenal")
    prompt = (prompt or "").strip()[:PROMPT_MAKS]
    if not prompt and not (video and realis and jenis == "benda"):
        raise ValueError("Tulis dulu aset apa yang ingin dibuat.")
    realis = bool(realis) and jenis == "benda"
    susunan = realis and bool(susunan)
    sisi = {k: v for k, v in (sisi or {}).items() if k in S.SISI and v} if realis else {}
    video = Path(video) if (video and realis) else None
    if video is not None:        # video produk berkeliling (2.30): sisi yang tidak difoto diambil dari videonya
        if susunan:
            raise ValueError("Video produk hanya untuk \"Satu benda\", bukan \"Seluruh isi gambar\".")
        VS.periksa(video)         # ValueError kalau videonya tidak bisa dipakai
        prompt = prompt or "Produk dari video"
    if sisi and not acuan and video is None:
        raise ValueError("Foto sisi lain butuh gambar acuan: isi dulu Gambar acuan dengan foto DEPAN produknya.")
    if susunan and not acuan:
        raise ValueError("Pilihan \"Seluruh isi gambar\" butuh gambar acuan. Unggah gambarnya dulu.")
    aid = _id_baru(jenis, nama, prompt)
    minta = {"id": aid, "jenis": jenis, "nama": (nama or "").strip()[:80], "prompt": prompt,
             "gerak": (gerak if gerak in GERAK else "bergerak") if jenis == "benda" else "",
             "gerakan": (gerakan or "").strip()[:1000] if jenis == "benda" else "",
             "dibuat": time.time()}
    if realis:
        minta["realis"] = True
        if acuan:
            minta["acuan"] = S.siapkan_acuan(Path(acuan), aid)["nama"]    # ValueError kalau bukan gambar
        if sisi:          # foto sisi lain produknya (belakang, kiri, kanan, atas, bawah)
            minta["sisi"] = {}
            try:
                for k in S.SISI:
                    if k in sisi:
                        minta["sisi"][k] = S.siapkan_acuan(Path(sisi[k]), aid, k)["nama"]
            except ValueError as e:      # satu foto ditolak: yang sudah tersalin untuk aset ini dibuang lagi
                for n_ in [minta.get("acuan"), *minta["sisi"].values()]:
                    _buang_gambar(n_)
                raise ValueError(f"Foto sisi {S.SISI[k].lower()}: {e}") from e
        if susunan:
            minta.update(susunan=True, gerak="diam", gerakan="")
    d = kerja(jenis, aid)
    d.mkdir(parents=True)
    if video is not None:
        minta["video"] = "video_produk" + video.suffix.lower()
        try:
            shutil.copy2(video, d / minta["video"])
        except OSError as e:
            shutil.rmtree(d, ignore_errors=True)
            for n_ in [minta.get("acuan"), *(minta.get("sisi") or {}).values()]:
                _buang_gambar(n_)
            raise ValueError(f"Video produknya tidak bisa disimpan: {e}") from e
    write_json(d / "aset.json", minta)
    return aid


def _dari_video(aid: str, minta: dict, d: Path, log, tahap) -> None:
    """Langkah video produk sebelum asetnya dirancang: gambar tiap sisi diambil dari video (2 panggilan Claude),
    diluruskan, lalu dicatat sebagai gambar acuan (depan) dan foto sisi. Foto unggahan pengguna tetap diutamakan.
    Sekali berhasil tidak diulang (minta["video_sisi"])."""
    if not minta.get("video") or "video_sisi" in minta:
        return
    video = d / str(minta["video"])
    if not video.is_file():
        raise RuntimeError("Video produk aset ini tidak ditemukan lagi. Buat asetnya lagi dari halaman Aset.")
    punya = set(minta.get("sisi") or {}) | ({"depan"} if minta.get("acuan") else set())
    hasil = VS.dari_video(video, d / "video", "" if minta.get("prompt") == "Produk dari video" else minta["prompt"],
                          punya, log, tahap)
    baru = []
    try:
        for k, v in hasil["sisi"].items():
            if k == "depan":
                minta["acuan"] = S.siapkan_acuan(v["berkas"], aid)["nama"]
            else:
                minta.setdefault("sisi", {})[k] = S.siapkan_acuan(v["berkas"], aid, k)["nama"]
            baru.append(k)
    except ValueError as e:
        raise RuntimeError(f"Gambar sisi dari video tidak bisa dipakai: {e}") from e
    if hasil.get("lembar"):
        shutil.copy2(hasil["lembar"], d / "dari_video.jpg")
    if minta.get("prompt") == "Produk dari video" and hasil.get("deskripsi"):
        minta["prompt"] = hasil["deskripsi"]
    if not minta.get("nama") and hasil.get("nama"):
        minta["nama"] = hasil["nama"]
    minta["video_sisi"] = baru
    write_json(d / "aset.json", minta)


def mulai(jenis: str, aid: str, mode: str, **params) -> str | None:
    """Mulai pekerjaan aset di latar belakang. Mengembalikan pesan kesalahan, atau None kalau berhasil dimulai."""
    import films   # (diimpor di sini: films juga mengimpor modul ini)
    _cek(jenis, aid)
    if mode not in MODES:
        return "Pekerjaan tidak dikenal."
    if status(jenis, aid).get("external"):
        return "Aset ini sedang dikerjakan proses lain."
    old = films.stale_code()
    if old:
        return films.RESTART.format(name=old).replace("lalu klik Lanjutkan", "lalu klik tombolnya lagi")
    if not B.find_blender():
        return "Blender belum ada. Unduh Blender portable (zip) dan ekstrak ke folder 'blender' proyek ini."
    k = _kunci(jenis, aid)
    with _lock:
        if _aktif["kunci"]:
            return ("Aset ini masih dikerjakan." if _aktif["kunci"] == k
                    else f"Aset lain ({_aktif['kunci'].split(':', 1)[1]}) masih dikerjakan. Tunggu sampai selesai dulu.")
        _aktif["kunci"] = k
        _status.pop(k, None)
    threading.Thread(target=_run, args=(jenis, aid, mode, params), daemon=True).start()
    return None


def _meta_baru(jenis: str, minta: dict) -> dict:
    now = time.time()
    m = {"asal": "aset", "jenis": jenis, "prompt": minta.get("prompt") or "", "dibuat": minta.get("dibuat") or now,
         "diubah": now, "riwayat": []}
    if jenis == "benda":
        m.update(gerak=minta.get("gerak") or "bergerak", gerakan=minta.get("gerakan") or "", sendi=[])
    return m


def _acuan_minta(nama: str | None, tempel: bool = True, sisi: dict | None = None) -> dict | None:
    """Gambar acuan sebuah permintaan aset realistis (None kalau permintaannya tanpa gambar)."""
    if not nama:
        return None
    a = S.acuan_benda({"gambar": {"acuan": nama}})
    if a is None:
        raise RuntimeError("Gambar acuan aset ini tidak ditemukan lagi. Buat asetnya lagi dari halaman Aset.")
    a = dict(a, tempel=tempel)
    if sisi:
        a["sisi"] = S.sisi_benda(sisi)
    return a


def _buat_realis(aid: str, minta: dict, d: Path, log, tahap) -> dict:
    """Aset REALISTIS. Satu benda: langsung dirancang. Susunan (seluruh isi gambar acuan): Claude mendaftar benda di
    gambar, tiap benda dibuat sebagai aset sendiri (tersimpan di pustaka, bisa dipakai lagi), lalu semuanya disusun
    menjadi satu benda. Yang sudah jadi tidak dibuat ulang kalau pekerjaan diulang (susunan.json)."""
    gerak, gerakan = minta.get("gerak") or "bergerak", minta.get("gerakan") or ""
    if not minta.get("susunan"):
        return S.rancang_benda(minta["prompt"], aid, gerak, gerakan, d / "periksa", log, tahap, realis=True,
                               acuan=_acuan_minta(minta.get("acuan"), sisi=minta.get("sisi")))
    acuan = _acuan_minta(minta.get("acuan"), sisi=minta.get("sisi"))
    if acuan is None:
        raise RuntimeError("Susunan butuh gambar acuan.")
    cat = read_json(d / "susunan.json") or {}
    if not (isinstance(cat.get("rencana"), dict) and cat["rencana"].get("benda")):
        tahap(0.01, "Claude mempelajari gambar acuan ...")
        cat = {"rencana": S.rencana_susunan(minta["prompt"], acuan), "selesai": {}}
        write_json(d / "susunan.json", cat)
    rencana = cat["rencana"]
    daftar = rencana["benda"]
    log("Benda di gambar: " + ", ".join(it["nama"] for it in daftar))
    porsi, bagian = 0.72 / len(daftar), []
    for i, it in enumerate(daftar):
        sid = (cat.get("selesai") or {}).get(it["id"])
        sp = muat("benda", sid) if sid and ID_RE.match(str(sid)) else None
        if not sp:
            sid = _id_baru("benda", it["nama"], it["prompt"])

            def sub(frac, msg="", awal=0.03 + porsi * i, label=f"[{i + 1}/{len(daftar)} {it['nama']}] "):
                tahap(awal + porsi * min(max(frac, 0.0), 1.0), (label + msg) if msg else "")

            hasil = S.rancang_benda(it["prompt"], sid, "diam", "", d / "periksa", log, sub, realis=True,
                                    acuan=dict(acuan, tempel=bool(it.get("cetak")),
                                               sisi=(acuan.get("sisi") or []) if it.get("cetak") else []))
            sp = dict(hasil["spec"], id=sid, nama=it["nama"], latar=rencana["latar"])
            sp["studio"] = dict(_meta_baru("benda", {"prompt": it["prompt"], "gerak": "diam"}), sendi=hasil["sendi"],
                                induk=aid)
            if hasil["sendi"]:
                sp["atur"] = {"diam": True}
            _simpan("benda", sp)
            S.buang_calon(sid)
            cat.setdefault("selesai", {})[it["id"]] = sid
            write_json(d / "susunan.json", cat)
            log(f"Bagian '{it['nama']}' tersimpan di pustaka.")
            try:      # foto studio kecil sebagai sampulnya di halaman Aset
                kd = kerja("benda", sid)
                kd.mkdir(parents=True, exist_ok=True)
                sub(0.97, "Blender memotret hasilnya ...")
                shutil.copy2(S.foto_studio(sp, kd, log=lambda _m: None, sampel=96), kd / "lihat.jpg")
            except Exception as e:   # noqa: BLE001 - tanpa sampul pun bagiannya tetap terpakai
                log(f"WARNING sampul '{it['nama']}' gagal dibuat: {str(e).strip().splitlines()[-1][:160]}")
        bagian.append(sp)
    tambahan = S.teks_susunan(rencana, bagian)
    hasil = S.rancang_benda(minta["prompt"], aid, "diam", "", d / "periksa", log,
                            lambda frac, msg="": tahap(0.75 + 0.25 * min(max(frac, 0.0), 1.0),
                                                       ("[susunan] " + msg) if msg else ""),
                            realis=True, acuan=dict(acuan, sisi=[], rasio=rencana.get("rasio") or 1.0),
                            tambahan=tambahan)
    hasil["spec"].update(latar=rencana["latar"], rasio=rencana.get("rasio") or 1.0)
    hasil.update(tambahan=tambahan, bagian=[sp["id"] for sp in bagian])
    return hasil


def _buang_gambar(nama: str | None) -> None:
    """Hapus gambar acuan dari pustaka kalau tidak ada benda lain yang masih memakainya."""
    if not nama or not re.fullmatch(r"[a-z0-9_]{1,40}\.(?:png|jpg|jpeg)", str(nama)):
        return
    for f in B.PROP_DIR.glob("*.json"):
        dd = read_json(f)
        if isinstance(dd, dict) and isinstance(dd.get("gambar"), dict) and nama in dd["gambar"].values():
            return
        if isinstance(dd, dict) and dd.get("lihat_acuan") == nama:      # bagian susunan masih memakainya
            return
    (B.PROP_DIR / "gambar" / nama).unlink(missing_ok=True)
    for ekor in (".lihat.jpg", ".kisi.jpg"):
        (B.OUT_DIR / "acuan" / (Path(nama).stem + ekor)).unlink(missing_ok=True)


def _riwayat(m: dict, catatan: str, ringkasan: list[str], cara: str) -> None:
    m["riwayat"] = (list(m.get("riwayat") or []) + [{"waktu": time.time(), "cara": cara, "catatan": catatan[:CATATAN_MAKS],
                                                      "ringkasan": [str(x)[:300] for x in ringkasan][:6]}])[-RIWAYAT_MAKS:]
    m["diubah"] = time.time()


def _rapikan_atur(spec: dict) -> None:
    """Buang pengaturan sendi yang sudah tidak ada di rancangan; `atur` kosong dihapus."""
    atur = spec.get("atur") if isinstance(spec.get("atur"), dict) else {}
    ada = {j["id"] for j in (spec.get("studio") or {}).get("sendi") or [] if isinstance(j, dict) and j.get("id")}
    per = {j: a for j, a in (atur.get("sendi") or {}).items() if j in ada and isinstance(a, dict) and a}
    baru = {}
    if atur.get("diam"):
        baru["diam"] = True
    if _angka(atur.get("cepat"), 0.1, 5.0) != 1.0:
        baru["cepat"] = _angka(atur.get("cepat"), 0.1, 5.0)
    if per:
        baru["sendi"] = per
    if baru:
        spec["atur"] = baru
    else:
        spec.pop("atur", None)


def _run(jenis: str, aid: str, mode: str, params: dict) -> None:
    d = kerja(jenis, aid)
    d.mkdir(parents=True, exist_ok=True)
    _set(jenis, aid, state="running", mode=mode, progress=0, started=time.time(), message=f"Mulai: {MODES[mode]}")
    rancang = mode in ("buat", "ubah")
    batas = (0, 72) if rancang else (0, 0)

    def log(msg) -> None:
        _set(jenis, aid, message=str(msg))

    def tahap(frac: float, msg: str = "") -> None:
        kw = {"progress": int(batas[0] + (batas[1] - batas[0]) * min(max(frac, 0.0), 1.0))}
        if msg:
            kw["message"] = msg
        _set(jenis, aid, collapse=True, **kw)

    try:
        if mode == "buat":
            minta = read_json(d / "aset.json") or {}
            if not minta.get("prompt"):
                raise RuntimeError("Permintaan aset ini tidak ditemukan. Buat lagi dari halaman Aset.")
            if muat(jenis, aid):
                raise RuntimeError("Aset dengan id ini sudah ada di pustaka.")
            if jenis == "tokoh":
                spec = S.rancang_tokoh(minta["prompt"], aid, d / "periksa", log, tahap)["spec"]
                if minta.get("nama"):
                    spec["nama"] = minta["nama"]
                spec["studio"] = _meta_baru(jenis, minta)
            else:
                if minta.get("realis"):
                    if minta.get("video") and "video_sisi" not in minta:
                        _dari_video(aid, minta, d, log,
                                    lambda frac, msg="": tahap(0.12 * min(max(frac, 0.0), 1.0), msg))
                        tahap_awal = tahap

                        def tahap(frac, msg="", _t=tahap_awal):   # noqa: F811 - sisa pekerjaan sesudah langkah video
                            _t(0.12 + 0.88 * min(max(frac, 0.0), 1.0), msg)
                    hasil = _buat_realis(aid, minta, d, log, tahap)
                else:
                    hasil = S.rancang_benda(minta["prompt"], aid, minta.get("gerak") or "bergerak",
                                            minta.get("gerakan") or "", d / "periksa", log, tahap)
                spec = hasil["spec"]
                if minta.get("nama"):
                    spec["nama"] = minta["nama"]
                spec["studio"] = dict(_meta_baru(jenis, minta), sendi=hasil["sendi"])
                if hasil.get("bagian"):
                    spec["studio"].update(tambahan=hasil["tambahan"], bagian=hasil["bagian"])
                if minta.get("gerak") == "diam" and hasil["sendi"]:
                    spec["atur"] = {"diam": True}   # diminta diam: sendi yang terlanjur dibuat tidak digerakkan
            spec["id"] = aid
            if muat(jenis, aid):
                raise RuntimeError("Aset dengan id ini sudah ada di pustaka.")
            _simpan(jenis, spec)
            log(f"Aset '{spec.get('nama') or aid}' tersimpan di pustaka.")
        elif mode == "ubah":
            lama = muat(jenis, aid)
            if not lama:
                raise RuntimeError("Aset ini belum ada di pustaka.")
            catatan = str(params.get("catatan") or "").strip()[:CATATAN_MAKS]
            m = copy.deepcopy(lama.get("studio") or _meta_baru(jenis, {"prompt": lama.get("deskripsi") or ""}))
            if jenis == "tokoh":
                hasil = S.ubah_tokoh(lama, catatan, d / "periksa", log, tahap)
                spec = hasil["spec"]
            else:
                gerak = params.get("gerak") if params.get("gerak") in GERAK else (m.get("gerak") or "bergerak")
                gerakan = str(params.get("gerakan") if params.get("gerakan") is not None else m.get("gerakan") or "")[:1000]
                hasil = S.ubah_benda(lama, catatan, gerak, gerakan, d / "periksa", log, tahap)
                spec = dict(hasil["spec"])
                m.update(gerak=gerak, gerakan=gerakan, sendi=hasil["sendi"])
                if isinstance(lama.get("atur"), dict):
                    spec["atur"] = copy.deepcopy(lama["atur"])
                    if gerak == "bergerak":
                        spec["atur"].pop("diam", None)
                if gerak == "diam" and hasil["sendi"]:
                    spec.setdefault("atur", {})["diam"] = True
            spec = {k: v for k, v in spec.items() if k != "studio"}
            spec["id"] = aid
            _riwayat(m, catatan, hasil.get("ringkasan") or [], "claude")
            spec["studio"] = m
            if jenis == "benda":
                _rapikan_atur(spec)
            _catat_versi(jenis, aid, f"sebelum: {catatan[:120]}")
            _simpan(jenis, spec)
            log("Perubahan tersimpan di pustaka.")
        spec = muat(jenis, aid)
        if not spec:
            raise RuntimeError("Aset ini belum ada di pustaka.")
        batas = (72, 100) if rancang else (0, 100)
        tahap(0.0, "Blender merender klip pratinjau ...")
        hasil = S.pratinjau(jenis, spec, d, str(params.get("coba") or ""), log,
                            lambda a, b: tahap(a / max(1, b), f"Blender merender klip pratinjau {a}/{b} ..."))
        if jenis == "benda" and hasil["sendi"] != ((spec.get("studio") or {}).get("sendi") or []) and milik_aset(spec):
            baru = muat(jenis, aid) or spec          # daftar sendi menurut mesin (dipakai pengaturan gerak di halaman)
            baru["studio"]["sendi"] = hasil["sendi"]
            _rapikan_atur(baru)
            _simpan(jenis, baru)
        shutil.rmtree(d / "periksa", ignore_errors=True)
        pesan = "Selesai ✓"
        if hasil.get("galat"):
            pesan = f"Selesai, tetapi sebagian kode rancangannya gagal dijalankan: {hasil['galat'][:160]}"
        _set(jenis, aid, state="done", progress=100, message=pesan)
    except Exception as e:  # noqa: BLE001 - kesalahan apa pun ditampilkan di halaman
        text = str(e).strip() or e.__class__.__name__
        if "\n" in text:
            _set(jenis, aid, message=text[-2000:])
        _set(jenis, aid, state="error", message=f"Error: {text.splitlines()[0][:300]}")
        try:
            traceback.print_exc()
        except UnicodeError:
            pass
    finally:
        try:
            S.buang_calon(aid if jenis == "benda" else "")
        except OSError:
            pass
        with _lock:
            _aktif["kunci"] = None


# ------------------------------------------------------------------ perubahan langsung (tanpa Claude)
def _boleh_ubah(jenis: str, aid: str) -> dict:
    spec = muat(jenis, aid)
    if not spec:
        raise ValueError("Aset ini belum ada di pustaka.")
    if not milik_aset(spec):
        raise ValueError("Aset ini belum dikelola halaman Aset. Klik \"Ambil ke halaman Aset\" dulu.")
    if status(jenis, aid)["running"]:
        raise ValueError("Aset ini masih dikerjakan. Tunggu sampai selesai dulu.")
    return spec


def atur(jenis: str, aid: str, body: dict) -> dict:
    """Simpan pengaturan yang diubah langsung di halaman: benda = gerak (diam, kecepatan, tiap bagian bergerak),
    tokoh = bentuk, wajah, warna dan gerak. Mengembalikan tampilan aset terbaru."""
    spec = _boleh_ubah(jenis, aid)
    body = body if isinstance(body, dict) else {}
    baru = copy.deepcopy(spec)
    if isinstance(body.get("nama"), str) and body["nama"].strip():
        baru["nama"] = body["nama"].strip()[:80]
    if jenis == "benda":
        ada = {j["id"]: j for j in (spec.get("studio") or {}).get("sendi") or [] if isinstance(j, dict) and j.get("id")}
        a = {}
        dulu = spec.get("atur") if isinstance(spec.get("atur"), dict) else {}   # isian yang tidak dikirim tetap
        diam = bool(body.get("diam")) if "diam" in body else bool(dulu.get("diam"))
        if diam and ada:
            a["diam"] = True
        if not diam and not ada:
            raise ValueError("Rancangan benda ini belum punya bagian yang bisa bergerak. Tulis gerakan yang kamu mau "
                             "di kotak \"Ubah dengan Claude\" supaya Claude menambahkannya.")
        a["cepat"] = _angka(body.get("cepat") if "cepat" in body else dulu.get("cepat"), 0.1, 5.0)
        per = {}
        kirim = body.get("sendi") if isinstance(body.get("sendi"), dict) else (dulu.get("sendi") or {})
        for jid, v in kirim.items():
            if jid not in ada or not isinstance(v, dict):
                continue
            x = {}
            if v.get("mati"):
                x["mati"] = True
            if _angka(v.get("kuat"), 0.0, 4.0) != 1.0:
                x["kuat"] = _angka(v.get("kuat"), 0.0, 4.0)
            if _angka(v.get("cepat"), 0.1, 5.0) != 1.0:
                x["cepat"] = _angka(v.get("cepat"), 0.1, 5.0)
            if x:
                per[jid] = x
        a["sendi"] = per
        baru["atur"] = a
        baru["studio"]["gerak"] = "diam" if (diam or not ada) else "bergerak"
        _rapikan_atur(baru)
        ket = "pengaturan gerak"
    else:
        gabung = {k: v for k, v in baru.items() if k != "studio"}
        for k in TOKOH_LANGSUNG:
            if k not in body or k == "nama":
                continue
            v = body[k]
            if isinstance(v, dict):
                dasar = gabung.get(k) if isinstance(gabung.get(k), dict) else {}
                gabung[k] = {**dasar, **v}
            else:
                gabung[k] = v
        if isinstance(body.get("sembunyi"), list):
            gabung["sembunyi"] = body["sembunyi"]
        rapi = S.rapikan_tokoh(gabung, aid)      # angka dibatasi, pilihan diperiksa; kode pahatan lama tetap
        for k in ("kelamin", "ras"):
            if spec.get(k):
                rapi[k] = spec[k]
        rapi["studio"] = baru["studio"]
        baru = rapi
        ket = "pengaturan bentuk & gerak"
    tanpa = lambda s: {k: v for k, v in s.items() if k != "studio"}   # noqa: E731
    if tanpa(baru) == tanpa(spec) and baru["studio"].get("gerak") == (spec.get("studio") or {}).get("gerak"):
        return lihat(jenis, aid)
    _riwayat(baru["studio"], "", [f"Diubah langsung di halaman: {ket}."], "langsung")
    _catat_versi(jenis, aid, f"sebelum {ket}")
    _simpan(jenis, baru)
    return lihat(jenis, aid)


def kembali(jenis: str, aid: str, n: int) -> dict:
    """Kembalikan rancangan ke versi nomor n (rancangan saat ini disimpan dulu sebagai versi baru)."""
    spec = _boleh_ubah(jenis, aid)
    v = read_json(kerja(jenis, aid) / "versi" / f"{int(n):03d}.json") or {}
    isi = v.get("isi")
    if not (isinstance(isi, dict) and isi.get("id") == aid):
        raise ValueError("Versi itu tidak ada (lagi).")
    isi = copy.deepcopy(isi)
    m = copy.deepcopy(spec["studio"])
    lama = isi.get("studio") if isinstance(isi.get("studio"), dict) else {}
    for k in ("gerak", "gerakan", "sendi"):
        if k in lama:
            m[k] = lama[k]
    _riwayat(m, "", [f"Dikembalikan ke versi {int(n)}."], "kembali")
    isi["studio"] = m
    _catat_versi(jenis, aid, f"sebelum kembali ke versi {int(n)}")
    _simpan(jenis, isi)
    return lihat(jenis, aid)


def ambil(jenis: str, aid: str) -> None:
    """Jadikan tokoh/benda pustaka buatan film sebagai aset halaman ini (isinya tidak diubah, hanya diberi catatan)."""
    spec = muat(jenis, aid)
    if not spec:
        raise ValueError("Tokoh/benda itu tidak ada di pustaka.")
    if milik_aset(spec):
        return
    if jenis == "benda" and not spec.get("kode"):
        raise ValueError("Benda rancangan lama (generasi 1) tidak bisa diambil. Buat benda baru dari prompt saja.")
    d = kerja(jenis, aid)
    d.mkdir(parents=True, exist_ok=True)
    _catat_versi(jenis, aid, "sebelum diambil ke halaman Aset")
    spec["studio"] = _meta_baru(jenis, {"prompt": spec.get("deskripsi") or spec.get("nama") or aid.replace("_", " ")})
    spec["studio"]["diambil"] = True
    _simpan(jenis, spec)


def hapus(jenis: str, aid: str) -> None:
    """Hapus aset dari pustaka dan folder kerjanya (salinan terakhirnya disimpan di studio3d/out/aset_terhapus)."""
    if status(jenis, aid)["running"]:
        raise ValueError("Aset ini masih dikerjakan. Tunggu sampai selesai dulu.")
    spec, path = muat(jenis, aid), berkas(jenis, aid)
    if spec and not milik_aset(spec):
        raise ValueError("Tokoh/benda ini dibuat oleh film, bukan halaman Aset, jadi tidak dihapus dari sini.")
    gambar, sisi = None, []
    if jenis == "benda":
        minta = read_json(kerja(jenis, aid) / "aset.json") or {}
        punya = (spec or {}).get("gambar") if isinstance((spec or {}).get("gambar"), dict) else {}
        gambar = punya.get("acuan") or minta.get("acuan")
        sisi = [n for k, n in {**(minta.get("sisi") if isinstance(minta.get("sisi"), dict) else {}), **punya}.items()
                if k in S.SISI]
    if spec:
        keep = B.OUT_DIR / "aset_terhapus"
        keep.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, keep / f"{jenis}_{aid}_{int(time.time())}.json")
        path.unlink(missing_ok=True)
    shutil.rmtree(kerja(jenis, aid), ignore_errors=True)
    _buang_gambar(gambar)
    for n_ in sisi:
        _buang_gambar(n_)
    with _lock:
        _status.pop(_kunci(jenis, aid), None)
