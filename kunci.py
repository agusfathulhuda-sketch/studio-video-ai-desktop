"""Gudang kunci API: beberapa kunci/akun untuk tiap layanan AI, berurutan, dengan pindah otomatis.

Diatur dari halaman "⚙️ Pengaturan API" di aplikasi. Disimpan di pengaturan/kunci.json (tidak di-commit dan tidak ikut
paket aplikasi; perlakukan seperti .env). Yang disimpan di sini:

- claude      : akun "login" (Claude Code yang sudah login di PC ini; kredensialnya disimpan Claude Code sendiri, BUKAN
                di berkas ini) dan/atau "api" (API key Anthropic dari platform.claude.com, bayar per pemakaian).
- elevenlabs  : API key ElevenLabs (suara).
- openai      : API key OpenAI (ilustrasi dan suara cadangan).

Urutan = prioritas. Kalau kunci teratas ditolak atau kuotanya habis, pemanggil otomatis mencoba kunci berikutnya
(lihat `jalankan`). Kunci yang baru saja gagal ditaruh di belakang antrean untuk sementara (lihat JEDA).

Pertama kali dijalankan, kunci yang ada di .env (cara lama) disalin ke sini satu kali. Sesudah itu halaman Pengaturan
API yang berlaku; .env tetap dipakai untuk pengaturan lain (model gambar, Whisper, dsb.).
"""
import datetime as dt
import os
import re
import secrets
import threading
import time
from pathlib import Path

from config import BASE_DIR, CLAUDE_EFFORT, CLAUDE_MODEL, SCRIPT_PROVIDER
from projects_store import read_json, write_json

DIR = BASE_DIR / "pengaturan"
FILE = DIR / "kunci.json"
STATE_FILE = DIR / "keadaan.json"             # keadaan terakhir tiap kunci (berhasil / kuota habis / ditolak) + peristiwa
IMPORT_FILE = BASE_DIR / "kunci_impor.json"   # berkas ekspor yang ditaruh di folder aplikasi: diimpor lalu dihapus
# Login Claude Code tambahan (akun kedua dst.) disimpan Claude Code di folder pengguna Windows, di LUAR folder aplikasi,
# supaya tidak pernah ikut tersalin saat folder aplikasi dibagikan ke orang lain.
PROFILES = Path.home() / ".studio-video-ai" / "claude"

LAYANAN = {
    "claude": {"nama": "Claude", "guna": "naskah, sutradara 3D, perancang benda", "jenis": ("login", "api")},
    "elevenlabs": {"nama": "ElevenLabs", "guna": "suara narasi", "jenis": ("api",)},
    "openai": {"nama": "OpenAI", "guna": "ilustrasi video satuan dan suara cadangan", "jenis": ("api",)},
}
KOSONG = {
    "claude": "Belum ada akun Claude yang aktif. Buka ⚙️ Pengaturan API: login Claude Code di PC ini atau tambahkan API key.",
    "elevenlabs": "Belum ada API key ElevenLabs yang aktif. Tambahkan di ⚙️ Pengaturan API.",
    "openai": "Belum ada API key OpenAI yang aktif. Tambahkan di ⚙️ Pengaturan API.",
}
EFFORTS = ["low", "medium", "high", "xhigh", "max"]
MODELS = {"claude-opus-5-5": "Claude Opus 5.5 (bawaan)", "claude-fable-5-2": "Claude Fable 5.2 (paling mampu, paling mahal)",
          "claude-sonnet-5-5": "Claude Sonnet 5.5 (lebih cepat dan hemat)", "claude-haiku-5-5": "Claude Haiku 5.5 (paling hemat)"}
# Berapa lama kunci yang gagal ditaruh di belakang antrean (detik). Sesudah itu dicoba lagi sesuai urutannya.
JEDA = {"kuota": 3600, "salah": 6 * 3600}
SEBAB_LABEL = {"ok": "berhasil dipakai", "kuota": "kuota/batas pemakaian habis", "salah": "ditolak (kunci salah atau belum login)",
               "lain": "tidak bisa dipakai untuk permintaan terakhir"}

_lock = threading.RLock()
_cache: dict = {"mtime": None, "data": None}
_state_cache: dict = {"mtime": None, "data": None}


class Ganti(Exception):
    """Kunci ini tidak bisa dipakai untuk permintaan ini: coba kunci berikutnya.

    sebab: "kuota" (kuota/batas habis), "salah" (ditolak: kunci salah, dicabut, belum login), atau "lain" (kunci sah
    tetapi permintaan ini tidak bisa dilayani akun itu, mis. suara hanya ada di akun lain)."""

    def __init__(self, sebab: str, pesan: str):
        super().__init__(pesan)
        self.sebab = sebab if sebab in ("kuota", "salah", "lain") else "lain"
        self.pesan = str(pesan)[:400]


# ----------------------------------------------------------------------------- simpan & muat
def _entry(nama: str, jenis: str, nilai: str, aktif: bool = True) -> dict:
    return {"id": secrets.token_hex(4), "nama": nama, "jenis": jenis, "nilai": nilai, "aktif": aktif}


def _from_env() -> dict:
    """Isi awal: kunci dari .env (cara lama) + login Claude Code di PC ini."""
    env = lambda k: (os.getenv(k) or "").strip()   # noqa: E731
    claude = [_entry("Claude Code di PC ini", "login", "")]
    if env("ANTHROPIC_API_KEY"):
        api = _entry("API key (dari .env)", "api", env("ANTHROPIC_API_KEY"))
        claude = [api] + claude if SCRIPT_PROVIDER == "api" else claude + [api]
    return {
        "versi": 1,
        "kunci": {
            "claude": claude,
            "elevenlabs": [_entry("Kunci dari .env", "api", env("ELEVENLABS_API_KEY"))] if env("ELEVENLABS_API_KEY") else [],
            "openai": [_entry("Kunci dari .env", "api", env("OPENAI_API_KEY"))] if env("OPENAI_API_KEY") else [],
        },
        "opsi": {},
    }


def _clean(data) -> dict:
    """Bentuk berkas yang pasti benar (berkas yang rusak/diubah tangan tidak boleh membuat aplikasi gagal dibuka)."""
    out = {"versi": 1, "kunci": {k: [] for k in LAYANAN}, "opsi": {}}
    if not isinstance(data, dict):
        return out
    seen = set()
    for name in LAYANAN:
        for e in (data.get("kunci") or {}).get(name) or []:
            if not isinstance(e, dict):
                continue
            jenis = e.get("jenis") if e.get("jenis") in LAYANAN[name]["jenis"] else LAYANAN[name]["jenis"][-1]
            nilai = str(e.get("nilai") or "")
            if jenis == "api" and not nilai:
                continue
            eid = str(e.get("id") or "")
            if not re.fullmatch(r"[0-9a-f]{8}", eid) or eid in seen:
                eid = secrets.token_hex(4)
            seen.add(eid)
            out["kunci"][name].append({"id": eid, "nama": str(e.get("nama") or LAYANAN[name]["nama"])[:60], "jenis": jenis,
                                       "nilai": nilai, "aktif": bool(e.get("aktif", True))})
    opsi = data.get("opsi") if isinstance(data.get("opsi"), dict) else {}
    out["opsi"] = {k: str(v) for k, v in opsi.items() if k in ("claude_model", "claude_effort") and v}
    return out


def _load() -> dict:
    with _lock:
        try:
            mtime = FILE.stat().st_mtime_ns
        except OSError:
            mtime = None
        if mtime is None:
            data = _from_env()
            _save(data)
        elif _cache["mtime"] == mtime and _cache["data"] is not None:
            data = _cache["data"]
        else:
            data = _clean(read_json(FILE))
            _cache.update(mtime=mtime, data=data)
        if IMPORT_FILE.exists():
            _auto_import()
            data = _cache["data"]
        return data


def _save(data: dict) -> None:
    with _lock:
        DIR.mkdir(exist_ok=True)
        data = _clean(data)
        write_json(FILE, data)
        _cache.update(mtime=FILE.stat().st_mtime_ns, data=data)


def _auto_import() -> None:
    """Berkas kunci_impor.json di folder aplikasi (hasil Ekspor dari PC lain): digabungkan, lalu berkasnya dihapus."""
    raw = read_json(IMPORT_FILE)
    try:
        IMPORT_FILE.unlink()
    except OSError:
        return                      # tidak bisa dihapus: jangan diimpor berulang-ulang
    if raw:
        try:
            res = impor(raw)
            _event(f"Berkas kunci_impor.json diimpor: {res['baru']} kunci baru, {res['sama']} sudah ada")
        except ValueError:
            pass


# ----------------------------------------------------------------------------- keadaan tiap kunci
def _state() -> dict:
    with _lock:
        try:
            mtime = STATE_FILE.stat().st_mtime_ns
        except OSError:
            return _state_cache["data"] or {}
        if _state_cache["mtime"] != mtime or _state_cache["data"] is None:
            data = read_json(STATE_FILE)
            _state_cache.update(mtime=mtime, data=data if isinstance(data, dict) else {})
        return _state_cache["data"]


def _state_write(st: dict) -> None:
    try:
        DIR.mkdir(exist_ok=True)
        write_json(STATE_FILE, st)
        _state_cache.update(mtime=STATE_FILE.stat().st_mtime_ns, data=st)
    except OSError:
        _state_cache.update(data=st)     # keadaan hanya pelengkap: gagal menulis tidak boleh menggagalkan pekerjaan


def _event(text: str) -> None:
    with _lock:
        st = dict(_state())
        st["_peristiwa"] = (list(st.get("_peristiwa") or []) + [{"t": time.time(), "teks": text[:300]}])[-30:]
        _state_write(st)


def catat(eid: str, sebab: str, pesan: str = "") -> None:
    """Catat hasil pemakaian terakhir sebuah kunci. Hasil "ok" yang beruntun hanya ditulis ke disk tiap 5 menit."""
    with _lock:
        st = dict(_state())
        old = st.get(eid) or {}
        if sebab == "ok" and old.get("sebab") == "ok" and time.time() - float(old.get("t") or 0) < 300:
            return
        st[eid] = {"sebab": sebab, "pesan": str(pesan)[:300], "t": time.time()}
        _state_write(st)


def _tertunda(eid: str, st: dict, now: float) -> bool:
    s = st.get(eid) or {}
    jeda = JEDA.get(s.get("sebab"), 0)
    return bool(jeda) and now - float(s.get("t") or 0) < jeda


# ----------------------------------------------------------------------------- dipakai agent
def daftar(layanan: str) -> list[dict]:
    """Kunci AKTIF sebuah layanan, urut prioritas; yang baru saja gagal (kuota habis / ditolak) ditaruh di belakang."""
    items = [dict(e) for e in _load()["kunci"].get(layanan, []) if e.get("aktif", True)]
    st, now = _state(), time.time()
    return [e for e in items if not _tertunda(e["id"], st, now)] + [e for e in items if _tertunda(e["id"], st, now)]


def ada(layanan: str) -> bool:
    return bool(daftar(layanan))


def penyedia_suara() -> str:
    """Penyedia suara bawaan proyek baru: ElevenLabs kalau ada kuncinya, kalau tidak OpenAI."""
    return os.getenv("VOICE_PROVIDER") or ("elevenlabs" if ada("elevenlabs") else "openai")


def utama(layanan: str) -> dict | None:
    items = daftar(layanan)
    return items[0] if items else None


def jumlah(layanan: str) -> int:
    return len(daftar(layanan))


def jalankan(layanan: str, fn):
    """Jalankan fn(kunci) dengan kunci teratas; kalau fn melempar `Ganti`, coba kunci berikutnya.

    Kesalahan lain (permintaan ditolak isinya, jaringan putus, dsb.) diteruskan apa adanya tanpa berpindah kunci.
    Kalau semua kunci gagal: RuntimeError berisi alasan tiap kunci (satu kunci saja = pesan kunci itu)."""
    items = daftar(layanan)
    if not items:
        raise RuntimeError(KOSONG[layanan])
    gagal: list[tuple[dict, Ganti]] = []
    for e in items:
        try:
            out = fn(e)
        except Ganti as g:
            catat(e["id"], g.sebab, g.pesan)
            gagal.append((e, g))
            continue
        catat(e["id"], "ok")
        if gagal:
            lewat = ", ".join(f"'{x['nama']}' ({SEBAB_LABEL[g.sebab]})" for x, g in gagal)
            _event(f"{LAYANAN[layanan]['nama']}: {lewat} dilewati, memakai '{e['nama']}'")
        return out
    if len(gagal) == 1:
        raise RuntimeError(gagal[0][1].pesan) from gagal[0][1]
    detail = "; ".join(f"'{e['nama']}': {g.pesan}" for e, g in gagal)
    raise RuntimeError(f"Semua {len(gagal)} kunci {LAYANAN[layanan]['nama']} gagal dipakai. {detail}"[:900]) from gagal[-1][1]


def profil(e: dict) -> Path | None:
    """Folder login Claude Code milik akun "login" ini (None = login bawaan PC, di ~/.claude)."""
    if e.get("jenis") != "login" or not e.get("nilai"):
        return None
    return PROFILES / re.sub(r"[^a-z0-9_]", "", str(e["nilai"]).lower())[:40]


def opsi() -> dict:
    o = _load()["opsi"]
    return {"claude_model": o.get("claude_model") or CLAUDE_MODEL, "claude_effort": o.get("claude_effort") or CLAUDE_EFFORT}


def atur_opsi(model: str | None = None, effort: str | None = None) -> dict:
    with _lock:
        data = _load()
        o = dict(data["opsi"])
        if model is not None:
            if not re.fullmatch(r"claude-[a-z0-9.\-]{3,60}", model):
                raise ValueError("Nama model Claude tidak dikenali (contoh: claude-opus-5-5).")
            o["claude_model"] = model
        if effort is not None:
            if effort not in EFFORTS:
                raise ValueError("Tingkat ketelitian tidak dikenali.")
            o["claude_effort"] = effort
        _save({**data, "opsi": o})
    return opsi()


# ----------------------------------------------------------------------------- halaman Pengaturan API
def samaran(nilai: str) -> str:
    """Kunci yang aman ditampilkan: awal + akhir saja."""
    return f"{nilai[:6]}…{nilai[-4:]}" if len(nilai) >= 16 else "…"


def _when(t: float) -> str:
    d = dt.datetime.fromtimestamp(t)
    return d.strftime("%H:%M") if d.date() == dt.date.today() else d.strftime("%d %b %H:%M")


def tampil() -> dict:
    """Isi gudang untuk halaman (TANPA nilai kunci): per layanan daftar {id, nama, jenis, samaran, aktif, keadaan}."""
    data, st, now = _load(), _state(), time.time()
    out = {}
    for name, items in data["kunci"].items():
        rows = []
        for e in items:
            s = st.get(e["id"]) or {}
            keadaan = None
            if s.get("sebab"):
                keadaan = {"sebab": s["sebab"], "label": SEBAB_LABEL.get(s["sebab"], s["sebab"]), "pesan": s.get("pesan", ""),
                           "waktu": _when(float(s.get("t") or 0)), "tertunda": _tertunda(e["id"], st, now)}
            rows.append({"id": e["id"], "nama": e["nama"], "jenis": e["jenis"], "aktif": e["aktif"],
                         "samaran": samaran(e["nilai"]) if e["jenis"] == "api" else "",
                         "bawaan": e["jenis"] == "login" and not e["nilai"], "keadaan": keadaan})
        out[name] = rows
    return out


def peristiwa(limit: int = 12) -> list[dict]:
    ev = list(_state().get("_peristiwa") or [])[-limit:]
    return [{"waktu": _when(float(x.get("t") or 0)), "teks": str(x.get("teks") or "")} for x in reversed(ev)]


def cari(layanan: str, eid: str) -> dict | None:
    return next((dict(e) for e in _load()["kunci"].get(layanan, []) if e["id"] == eid), None)


def _bersih(nilai: str) -> str:
    """Kunci yang ditempel sering ikut membawa spasi, tanda kutip, atau awalan NAMA=: ambil nilainya saja."""
    v = re.sub(r"\s+", "", nilai or "")
    v = re.sub(r"^[A-Z_]+=", "", v)
    return v.strip("\"',;")


def tambah(layanan: str, nama: str = "", nilai: str = "", jenis: str = "") -> dict:
    """Tambah kunci/akun di urutan terakhir. ValueError (pesan untuk pengguna) kalau isinya tidak masuk akal."""
    if layanan not in LAYANAN:
        raise ValueError("Layanan tidak dikenal.")
    nilai = _bersih(nilai)
    with _lock:
        data = _load()
        items = list(data["kunci"][layanan])
        if layanan == "claude" and (jenis == "login" or (not nilai and jenis != "api")):
            e = _entry("", "login", "")
            e["nilai"] = f"akun_{e['id']}"       # folder login tersendiri; diisi saat tombol Login diklik
            e["nama"] = (nama or "").strip()[:60] or f"Akun Claude {sum(1 for x in items if x['jenis'] == 'login') + 1}"
        else:
            if layanan == "claude":
                if nilai.startswith("sk-ant-oat"):
                    raise ValueError(
                        "Itu token langganan (hasil `claude setup-token`), bukan API key. Aturan Anthropic tidak "
                        "mengizinkan token langganan disimpan atau diteruskan aplikasi lain. Pakai tombol "
                        "'Tambah login Claude' (tiap orang login dengan akunnya sendiri) atau API key dari "
                        "platform.claude.com.")
                if not nilai.startswith("sk-ant-"):
                    raise ValueError("API key Anthropic berawalan sk-ant-. Salin ulang dari platform.claude.com → API keys.")
            if not 16 <= len(nilai) <= 400 or not re.fullmatch(r"[\x21-\x7e]+", nilai):
                raise ValueError("Kunci itu tidak terlihat benar (terlalu pendek, terlalu panjang, atau berisi karakter "
                                 "yang tidak semestinya). Salin ulang dari situs layanannya.")
            same = next((x for x in items if x["jenis"] == "api" and x["nilai"] == nilai), None)
            if same:
                raise ValueError(f"Kunci itu sudah ada di daftar (nama: {same['nama']}).")
            n = sum(1 for x in items if x["jenis"] == "api") + 1
            e = _entry((nama or "").strip()[:60] or f"{'API key' if layanan == 'claude' else 'Kunci'} {n}", "api", nilai)
        items.append(e)
        _save({**data, "kunci": {**data["kunci"], layanan: items}})
    return e


def ubah(layanan: str, eid: str, nama: str | None = None, aktif: bool | None = None, arah: str | None = None) -> None:
    """Ganti nama, aktif/nonaktifkan, atau geser urutan (arah = "naik" | "turun")."""
    with _lock:
        data = _load()
        items = [dict(e) for e in data["kunci"].get(layanan, [])]
        i = next((k for k, e in enumerate(items) if e["id"] == eid), None)
        if i is None:
            raise ValueError("Kunci itu sudah tidak ada. Muat ulang halaman.")
        if nama is not None and nama.strip():
            items[i]["nama"] = nama.strip()[:60]
        if aktif is not None:
            items[i]["aktif"] = bool(aktif)
        j = i + {"naik": -1, "turun": 1}.get(arah or "", 0)
        if j != i and 0 <= j < len(items):
            items[i], items[j] = items[j], items[i]
        _save({**data, "kunci": {**data["kunci"], layanan: items}})
    if aktif:      # diaktifkan lagi oleh pengguna: langsung kembali ke urutannya (tidak menunggu jeda)
        lupakan(eid)


def hapus(layanan: str, eid: str) -> None:
    with _lock:
        data = _load()
        items = [e for e in data["kunci"].get(layanan, []) if e["id"] != eid]
        _save({**data, "kunci": {**data["kunci"], layanan: items}})
    lupakan(eid)


def lupakan(eid: str) -> None:
    """Hapus catatan gagal sebuah kunci (mis. setelah diuji dan ternyata sudah bisa dipakai lagi)."""
    with _lock:
        st = dict(_state())
        if st.pop(eid, None) is not None:
            _state_write(st)


def ekspor() -> dict:
    """Semua API key (nilai ASLI) untuk dipindahkan ke PC lain. Login Claude Code tidak ikut: itu milik tiap PC/orang."""
    data = _load()
    return {"aplikasi": "studio-video-ai", "isi": "kunci-api", "versi": 1,
            "dibuat": dt.datetime.now().isoformat(timespec="seconds"), "opsi": dict(data["opsi"]),
            "kunci": {name: [{"nama": e["nama"], "nilai": e["nilai"], "aktif": e["aktif"]}
                             for e in items if e["jenis"] == "api"] for name, items in data["kunci"].items()}}


def impor(raw) -> dict:
    """Gabungkan berkas hasil `ekspor` ke gudang ini (kunci yang sudah ada dilewati). -> {"baru": n, "sama": n}."""
    if not isinstance(raw, dict) or raw.get("aplikasi") != "studio-video-ai" or not isinstance(raw.get("kunci"), dict):
        raise ValueError("Berkas itu bukan berkas ekspor kunci Studio Video AI.")
    baru = sama = 0
    with _lock:
        data = _load()
        kunci = {k: list(v) for k, v in data["kunci"].items()}
        for name in LAYANAN:
            have = {e["nilai"] for e in kunci[name] if e["jenis"] == "api"}
            for e in raw["kunci"].get(name) or []:
                nilai = _bersih(str((e or {}).get("nilai") or "")) if isinstance(e, dict) else ""
                if not 16 <= len(nilai) <= 400 or (
                        name == "claude" and (not nilai.startswith("sk-ant-") or nilai.startswith("sk-ant-oat"))):
                    continue
                if nilai in have:
                    sama += 1
                    continue
                have.add(nilai)
                kunci[name].append(_entry(str(e.get("nama") or "Kunci impor")[:60], "api", nilai, bool(e.get("aktif", True))))
                baru += 1
        opsi_baru = dict(data["opsi"])
        if isinstance(raw.get("opsi"), dict):
            for k, v in raw["opsi"].items():
                opsi_baru.setdefault(k, v)       # pilihan model di PC ini tidak ditimpa
        _save({**data, "kunci": kunci, "opsi": opsi_baru})
    return {"baru": baru, "sama": sama}
